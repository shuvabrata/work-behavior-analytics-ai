# Plan 078: Accept a NULL `event_time` end-to-end instead of the epoch sentinel

> **Executor instructions**: Follow this plan step by step. Run every
> verification command and confirm the expected result before moving to the
> next step. If anything in the "STOP conditions" section occurs, stop and
> report — do not improvise. When done, update the status row for this plan
> in `plans/README.md` — unless a reviewer dispatched you and told you they
> maintain the index.
>
> **Drift check (run first)**: `git diff --stat 304132ff..HEAD -- src/common/activity_signal/ src/api/api/activity/ src/api/db/ src/api/alembic/versions/ src/connectors/consumers/activity_writer.py src/ui/pages/timeline/ docs/design/spec-activity-signal.md`
> If any in-scope file changed since this plan was written, compare the
> "Current state" excerpts against the live code before proceeding; on a
> mismatch, treat it as a STOP condition.

## Status

- **Priority**: P2
- **Effort**: L
- **Risk**: HIGH
- **Depends on**: none (see "Relationship to the deleted plan 072" below)
- **Category**: migration
- **Planned at**: commit `304132ff`, 2026-12-05

## Why this matters

Today a producer that cannot find a timestamp substitutes the epoch sentinel
(`1970-01-01T00:00:00Z`), and that value is stored as if it were real data:
Postgres `activity_events`/`activity_actions`, the Elasticsearch `event_time`
date field, and the API response. The UI renders it as "56 years ago", and
nothing downstream can distinguish it from a genuinely old record.

The semantically correct representation for "this event has no known time" is
`NULL`. Storing `NULL` also makes the analytics self-correcting — a
`duration.between(date(i.created_at), date())` query returns `null` for an
unknown date rather than a fabricated ~20,000-day age.

**This is not just a nullability flip.** Two verified behaviours make the naive
change actively harmful, and both are handled below:

1. **`NULL` defeats the dedup constraint.** `uq_activity_events_dedup` is a
   unique constraint whose column list **includes `event_time`**
   (`src/api/db/models/activity_event.py:25-32`). Postgres treats `NULL` as
   distinct in a unique index by default, so `ON CONFLICT … DO NOTHING` would
   stop matching and every re-scan would insert a **duplicate row**. Verified
   live: two identical rows with a `NULL` `event_time` both inserted (`count = 2`).
   The fix is `UNIQUE NULLS NOT DISTINCT`, which Postgres 17 (this repo pins
   `postgres:17.12`) supports — verified it restores dedup *and* that
   `ON CONFLICT (cols) DO NOTHING` still infers the index correctly.
2. **`NULL` sorts first in `DESC`.** Postgres orders `NULL`s first under
   `ORDER BY … DESC`, so unknown-date events would float to the **top** of the
   timeline — the opposite of the current behaviour where the sentinel sorts
   last. Every ordering in the activity query needs an explicit `NULLS LAST`.

And two more that would raise at runtime:

3. **Keyset pagination stops dead at a `NULL`.** The cursor predicate is a
   row-value comparison `(event_time, id) < (cursor_time, cursor_id)`. In SQL,
   any comparison with `NULL` yields `NULL` (not true), so once the cursor lands
   on a `NULL`-time row, **zero rows are returned** — pagination silently ends
   mid-timeline. Verified live.
4. **Cursor encoding crashes.** `_encode_cursor` calls `event_time.tzinfo`
   (`src/api/api/activity/v1/service.py:83`), which raises `AttributeError` on
   `None`.

### Relationship to the deleted plan 072

An earlier plan (072) proposed the opposite approach: keep the epoch sentinel and
render it "date unknown" in the UI, with no schema change. **That plan has been
dropped** — storing `NULL` is the chosen model, and this plan is the
implementation of it.

Two consequences for the reader:

- **Do not** reintroduce a shared sentinel constant
  (`src/common/activity_signal/sentinel.py`) or a `humanize_duration` branch keyed
  on it. `None` is the representation of "unknown" now.
- Rows already stored with a 1970 value are **not** converted by this plan. If
  legacy rows need to render as "unknown", that is a follow-on (a backfill, which
  is out of scope — see Maintenance notes).

This plan makes `NULL` *possible and safe* end-to-end. The follow-on change —
producers emitting `None` instead of the sentinel, per entity — is **out of scope
here** because it depends on the per-entity classification in plan 076 (some
entities are dateless by contract, others are a bug signal). Record that as the
next step in your report.

## Current state

### The schema

`src/api/db/models/activity_event.py:25-45`:

```python
    __table_args__ = (
        # Required so activity_actions.signal_id can FK-reference this column.
        UniqueConstraint("signal_id", name="uq_activity_events_signal_id"),
        # Dedup guard — same entity + same content at the same instant is idempotent.
        UniqueConstraint(
            "source",
            "entity_type",
            "entity_id",
            "event_time",
            "content_hash",
            name="uq_activity_events_dedup",
        ),
        ...
    )
    event_time: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
```

`src/api/db/models/activity_action.py:50`:

```python
    event_time: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
```

The Alembic head is `d4e5f6a7b8c9` (`2026_11_22_1200-d4e5f6a7b8c9_drop_connectors_enabled.py`).
`activity_actions` has **no** dedup constraint — only `activity_events` does.

### The Pydantic models

`src/common/activity_signal/models.py:490-493`:

```python
    event_time: datetime = Field(
        ...,
        description="Timestamp of the event in the source system (updated_at / created_at).",
    )
```

`src/api/api/activity/v1/model.py:54`:

```python
    event_time: datetime = Field(..., description="When the event happened in the source system.")
```

### The ordering and pagination

`src/api/api/activity/v1/query.py` — four `order_by` sites use
`.desc()` with no null placement:

- `:102` `.order_by(ActivityEvent.event_time.desc())`
- `:120` `ActivityAction.event_time.desc(), ActivityAction.id.desc()`
- `:167` `ActivityEvent.event_time.desc(), ActivityEvent.id.desc()`
- `:207` `.order_by(ActivityEvent.event_time.desc())`

and two keyset predicates:

- `:116` `tuple_(ActivityAction.event_time, ActivityAction.id) < (cursor_time, cursor_id)`
- `:163` `tuple_(ActivityEvent.event_time, ActivityEvent.id) < (cursor_time, cursor_id)`

### The cursor

`src/api/api/activity/v1/service.py:77-88`:

```python
def _encode_cursor(event_time: datetime, row_id: int) -> str:
    if event_time.tzinfo is None:
        event_time = event_time.replace(tzinfo=timezone.utc)
    utc_time = event_time.astimezone(timezone.utc)
    payload = f"{utc_time.isoformat()}{_CURSOR_SEPARATOR}{row_id}"
```

Called at `service.py:332`: `_encode_cursor(last_row.event_time, last_row.id)`,
guarded only by `if last_row is not None and offset == 0:`-style checks that do
not consider a `NULL` time.

`src/api/api/activity/v1/mock_data.py:140-144` has a duplicate `_encode_cursor`
with the same flaw — fix both.

### The UI

`src/ui/pages/timeline/helpers.py:231-233`:

```python
            parsed = _parse_event_time(event.get("event_time"))
            if parsed is None:
                continue
```

A `NULL`/absent `event_time` therefore causes the event to be **dropped from the
timeline grid entirely** (not merely shown without a duration). This is the
desired behaviour for a truly unknown date, but confirm it is intentional and
note it — the event still appears in the raw API response.

### What does NOT need to change (verified)

- **Neo4j**: `event_time` is never written as a node property — the sink writes
  `_last_seen_at` from `ingestion_time` (`neo4j_sink.py:119-124`). No Neo4j
  change.
- **Elasticsearch**: `event_time` is `{"type":"date"}` and already accepts
  `null`. ES sorts missing values **last** in `desc` (verified) — the opposite
  of Postgres, which is why Step 5's `NULLS LAST` also *aligns* the two engines.
- **`elasticsearch_sink.py:62`** already writes `None` for a falsy `event_time`:
  `signal.event_time.isoformat() if signal.event_time else None`.

### Repo conventions

- Migrations go through Alembic; `cd src/api && alembic upgrade head`.
- Import new/changed models in `src/api/db/models/__init__.py`.
- **Spec freshness gate**: changing `ActivitySignal` in
  `src/common/activity_signal/models.py` regenerates
  `docs/design/spec-activity-signal.md`, and CI fails if the committed file
  differs. The regenerated doc must ship in the same change. Run
  `PYTHONPATH=src python scripts/generate_signal_activity_spec.py`.
- mypy is strict — every new function needs full annotations.

## Commands you will need

Activate the virtualenv (`source .venv/bin/activate`). `PYTHONPATH=src` is
required for anything importing app code.

| Purpose | Command | Expected on success |
|---|---|---|
| Migrations | `cd src/api && alembic upgrade head` | exit 0 |
| Migration round-trip | `cd src/api && alembic downgrade -1 && alembic upgrade head` | exit 0 both ways |
| Unit tests | `pytest -m unit tests -q` | all pass |
| Integration tests | `docker compose up -d` then `pytest -m "integration and server" tests -q` | all pass |
| Regenerate spec | `PYTHONPATH=src python scripts/generate_signal_activity_spec.py` | file rewritten |
| Typecheck | `mypy src/` | exit 0 |
| Lint | `pylint src --score=y` | score ≥ 10.0 |
| Style | `flake8` | exit 0 |

## Scope

**In scope** (the only files you should modify):
- `src/common/activity_signal/models.py`
- `src/api/api/activity/v1/model.py`
- `src/api/api/activity/v1/query.py`
- `src/api/api/activity/v1/service.py`
- `src/api/api/activity/v1/mock_data.py`
- `src/api/db/models/activity_event.py`
- `src/api/db/models/activity_action.py`
- `src/api/alembic/versions/<new>_null_event_time.py` (create)
- `docs/design/spec-activity-signal.md` (regenerated)
- `tests/test_activity_api_integration.py` (update one existing test — see Step 9)
- `tests/test_activity_null_event_time.py` (create)

**Out of scope** (do NOT touch, even though they look related):
- **Producers** — do not change any `src/connectors/producers/**` file. Deciding
  which entities emit `None` depends on plan 076's classification. This plan only
  makes `None` storable and safe.
- `src/connectors/consumers/sinks/elasticsearch_sink.py` — already handles `None`.
- `src/connectors/consumers/sinks/neo4j_sink.py` — `event_time` is not a node property.
- `src/connectors/neo4j_db/models.py` — no Neo4j schema change.
- `src/connectors/producers/simulator/**` — excluded from this work.
- `src/ui/pages/timeline/**` — the grid's existing `None` handling (dropping the
  event) is acceptable; do not add an "unknown date" bucket here.
- Other Postgres tables' datetime columns — they are unrelated and correctly
  nullable or not.

## Git workflow

- Branch: `advisor/078-accept-null-event-time`
- Commit per step. Messages: plain imperative sentences (match `git log`).
- Do NOT push or open a PR unless the operator instructed it.

## Steps

### Step 1: Make the Postgres columns nullable and fix the dedup constraint

Create the migration:

```bash
cd src/api && alembic revision -m "null event_time"
```

Edit the generated file. Use revision parent
`down_revision: Union[str, None] = 'd4e5f6a7b8c9'` (the current head — Alembic
fills this in; verify it).

```python
def upgrade() -> None:
    """Allow NULL event_time and keep dedup working under NULLs."""
    # Drop NOT NULL on both activity tables.
    op.alter_column(
        "activity_events", "event_time",
        existing_type=sa.DateTime(timezone=True), nullable=True,
    )
    op.alter_column(
        "activity_actions", "event_time",
        existing_type=sa.DateTime(timezone=True), nullable=True,
    )
    # The dedup constraint includes event_time.  Postgres treats NULL as
    # distinct by default, which would stop ON CONFLICT from matching and
    # let every re-scan insert a duplicate row.  NULLS NOT DISTINCT restores
    # dedup (Postgres 15+; this repo pins 17).
    op.drop_constraint("uq_activity_events_dedup", "activity_events", type_="unique")
    op.create_unique_constraint(
        "uq_activity_events_dedup",
        "activity_events",
        ["source", "entity_type", "entity_id", "event_time", "content_hash"],
        postgresql_nulls_not_distinct=True,
    )


def downgrade() -> None:
    """Restore NOT NULL and the default NULLS DISTINCT dedup constraint."""
    op.drop_constraint("uq_activity_events_dedup", "activity_events", type_="unique")
    op.create_unique_constraint(
        "uq_activity_events_dedup",
        "activity_events",
        ["source", "entity_type", "entity_id", "event_time", "content_hash"],
    )
    op.alter_column(
        "activity_actions", "event_time",
        existing_type=sa.DateTime(timezone=True), nullable=False,
    )
    op.alter_column(
        "activity_events", "event_time",
        existing_type=sa.DateTime(timezone=True), nullable=False,
    )
```

**Downgrade will fail if any NULL rows exist** — that is acceptable, but say so
in the docstring so an operator is not surprised.

**Verify**: `cd src/api && alembic upgrade head && alembic downgrade -1 && alembic upgrade head` → exits 0 all three times

### Step 2: Mirror the nullability in the SQLAlchemy models

- `src/api/db/models/activity_event.py:45` → `event_time: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)`
- `src/api/db/models/activity_action.py:50` → same change
- In `activity_event.py`'s `__table_args__`, add
  `postgresql_nulls_not_distinct=True` to the `uq_activity_events_dedup`
  `UniqueConstraint` so the model matches the migration.

**Verify**: `PYTHONPATH=src python -c "from api.db.models.activity_event import ActivityEvent; print(ActivityEvent.__table__.c.event_time.nullable)"` → prints `True`

### Step 3: Make the Pydantic models accept `None`

- `src/common/activity_signal/models.py:490` → `event_time: datetime | None = Field(default=None, description=...)`. Update the description to say `None` means the source supplied no usable timestamp.
- `src/api/api/activity/v1/model.py:54` → `event_time: datetime | None = Field(default=None, description=...)`.

Also widen the **internal** annotation, or mypy strict will reject the callers
that now pass a possibly-`None` value:

- `src/api/api/activity/v1/service.py:136-150` — `_build_event(*, event_time: datetime, ...)`
  → `event_time: datetime | None`. Its callers `_action_to_event` (`:201`,
  passes `action.event_time`) and `_event_to_event` (passes the ORM row's
  `event_time`) both pass a now-nullable column, so both will error until this
  signature is widened.

Check the `ActivitySignal` docstring examples (`models.py:453,468,545`) — they
already use `datetime.utcnow()`; leave them unless the type change makes them
invalid. Note `with_ingestion_time()` at `:541` is unaffected.

**Verify**: `PYTHONPATH=src python -c "from common.activity_signal.models import ActivitySignal; print(ActivitySignal.model_fields['event_time'].is_required())"` → prints `False`; then `mypy src/` → exit 0

### Step 4: Regenerate the spec doc

The `ActivitySignal` field table derives the required column from
`field.is_required()` (`scripts/generate_signal_activity_spec.py:152`), so this
change *will* alter the committed spec. Regenerate it:

```bash
PYTHONPATH=src python scripts/generate_signal_activity_spec.py
```

Then confirm the `event_time` row in `docs/design/spec-activity-signal.md` no
longer shows `✓` in the required column.

**Verify**: `git diff --stat docs/design/spec-activity-signal.md` → non-empty; `PYTHONPATH=src python scripts/generate_signal_activity_spec.py && git diff --quiet docs/design/spec-activity-signal.md` → exit 0 (idempotent)

### Step 5: Add `NULLS LAST` to every activity ordering

In `src/api/api/activity/v1/query.py`, append `.nulls_last()` to each
`event_time` order term at lines `:102`, `:120`, `:167`, `:207`. For example:

```python
    stmt = stmt.order_by(
        ActivityAction.event_time.desc().nulls_last(), ActivityAction.id.desc()
    )
```

SQLAlchemy supports `.nulls_last()` on a `UnaryExpression`; the composite at
`:120`/`:167` needs it on the `event_time` term only (`id` is never null).

**Verify**: `grep -c 'nulls_last' src/api/api/activity/v1/query.py` → `4`

### Step 6: Make the cursor encode/decode NULL-safe

In `src/api/api/activity/v1/service.py`, change `_encode_cursor` to accept
`datetime | None` and emit a sentinel token for the null case:

```python
_NULL_TIME_TOKEN = "~"

def _encode_cursor(event_time: datetime | None, row_id: int) -> str:
    """Encode a keyset position.  ``None`` time is encoded as the null token."""
    if event_time is None:
        time_part = _NULL_TIME_TOKEN
    else:
        if event_time.tzinfo is None:
            event_time = event_time.replace(tzinfo=timezone.utc)
        time_part = event_time.astimezone(timezone.utc).isoformat()
    payload = f"{time_part}{_CURSOR_SEPARATOR}{row_id}"
    ...
```

`_decode_cursor` returns `tuple[datetime | None, int]` and maps the token back to
`None`. **`~` is safe as a token** because ISO-8601 timestamps never contain it
(the pipe `|` was chosen for the same reason — see the comment at
`service.py:34-36`). Apply the identical change to the duplicate
`_encode_cursor` in `src/api/api/activity/v1/mock_data.py:140`.

At the call site `service.py:332`, pass `last_row.event_time` — it may now be
`None`, which the new signature accepts; no guard needed.

**Verify**: `PYTHONPATH=src python -c "
from api.api.activity.v1.service import _encode_cursor, _decode_cursor
c = _encode_cursor(None, 7)
print(_decode_cursor(c))
"` → prints `(None, 7)`

### Step 7: Fix the keyset predicate for NULL cursors

The row-value comparison at `query.py:116` and `:163` is wrong in **both**
directions once `NULL` times exist, and both were confirmed by running the SQL:

- With a `NULL` cursor time, `(t, id) < (NULL, id)` is `NULL` — **zero rows**,
  so pagination ends mid-timeline.
- With a **non-null** cursor time, `(t, id) < (cursor_time, id)` **excludes every
  `NULL`-time row**, because comparing `NULL` to anything yields `NULL` (not
  true). Since `NULLS LAST` puts those rows at the *end*, they can never be
  reached — the tail of the timeline becomes permanently unreachable.

Replace each with an explicit disjunction that mirrors the `NULLS LAST`
ordering. For `fetch_event_history` (`:161-168`):

```python
    if cursor_time is not None and cursor_id is not None:
        # Rows after the cursor under (event_time DESC NULLS LAST, id DESC):
        # strictly older, or same instant with a smaller id, or the NULL group
        # (which sorts after every real timestamp).
        stmt = stmt.where(
            or_(
                ActivityEvent.event_time < cursor_time,
                and_(
                    ActivityEvent.event_time == cursor_time,
                    ActivityEvent.id < cursor_id,
                ),
                ActivityEvent.event_time.is_(None),
            )
        )
    elif cursor_time is None and cursor_id is not None:
        # Inside the NULL group — tiebreak on id only.
        stmt = stmt.where(
            and_(
                ActivityEvent.event_time.is_(None),
                ActivityEvent.id < cursor_id,
            )
        )
```

Apply the equivalent to the `ActivityAction` variant at `:114-118`.

Two follow-ups in the same file, or CI lint will fail:

- **Remove the now-unused `tuple_` import** (`query.py:14`). It is used *only* at
  lines `:116` and `:163` — both of which you are replacing — so it becomes an
  unused import that `flake8` and `pylint` both flag.
- **Update the module docstring** (`query.py:5-6`), which currently says the
  cursor "is a `(event_time, id)` row-value comparison … expressed via
  `sqlalchemy.tuple_`". That is no longer true.

**Verified working** against live Postgres with rows
`(2026-03-01, 1), (2026-02-01, 2), (NULL, 3), (NULL, 4)`: page 1 under
`NULLS LAST` returns `[1, 2]`; the corrected predicate with cursor
`(2026-02-01, 2)` returns `[4, 3]` — the NULL tail is now reachable. The old
row-value form returned `[]` in both the NULL-cursor and non-null-cursor cases.

**Verify**: covered by the compiled-SQL unit assertions in Step 9 and the
integration pagination test.

### Step 8: Update the existing test that asserts the OLD predicate

**This step is mandatory — the current suite will fail without it.** There are
**two** sites in `tests/test_activity_api_integration.py`, one per query
function Step 7 touches. Verified by grep — these are the only two in the suite.

**(a)** `tests/test_activity_api_integration.py:445-446`
(`test_second_page_sends_keyset_predicate`), for the `activity_actions` variant:

```python
        sql = _compiled_sql(fake_db.statements[-1])
        # Row-value comparison: (event_time, id) < (cursor_time, cursor_id).
        assert "(activity_actions.event_time,activity_actions.id)<(" in sql
```

**(b)** `tests/test_activity_api_integration.py:502`
(`test_...` history scope, docstring at `:480` "History scope sends the
row-value predicate against `activity_events`"):

```python
        assert "(activity_events.event_time,activity_events.id)<(" in sql
```

Rewrite **both** to assert the new disjunction carries the NULL branch, e.g. for
(a):

```python
        sql = _compiled_sql(fake_db.statements[-1])
        # Keyset predicate must include the NULL-time branch (NULLS LAST) or the
        # tail of the timeline is unreachable.
        assert "activity_actions.event_time IS NULL" in sql
```

and for (b) the equivalent with `activity_events`.

Keep each test's intent (a page-2 request carries the keyset predicate to the
query); only the shape assertion changes. Note `_compiled_sql` strips **all**
whitespace (`re.sub(r"\s+", "", ...)`, `tests/test_activity_api_integration.py:199`),
so write the expected substring **without spaces**. Confirm the exact rendering
by running the test and reading the failure output rather than guessing — do not
hand-normalise the SQL in your head.

**Verify**: `pytest -m unit tests/test_activity_api_integration.py -q` → all pass

### Step 9: Add tests

**Unit tests** — create `tests/test_activity_cursor_null.py` with
`pytestmark = [pytest.mark.unit, pytest.mark.asyncio]`. Model it on
`tests/test_activity_api_integration.py`, which drives the real endpoint through
ASGI with a **fake `AsyncSession`** and asserts on the *generated SQL* via
`_compiled_sql(...)` — no database required. Reuse that pattern so these run in
the CI unit gate.

Cover:
- `_encode_cursor(None, n)` / `_decode_cursor` round-trips to `(None, n)`, and a
  real timestamp still round-trips unchanged (guards the `~` token).
- The compiled `ORDER BY` for the timeline contains `NULLS LAST` on
  `event_time`.
- The compiled page-2 predicate contains an `IS NULL` branch.
- A `NULL`-time event serialises in the response without raising (the
  `TimelineEvent.event_time` optional change) and the lane still returns 200.

**Integration test** — create `tests/test_activity_null_event_time.py` with
`pytestmark = [pytest.mark.integration, pytest.mark.server]` for the one
assertion that genuinely needs live Postgres, because it is a database
*constraint* behaviour that no SQL-string check can prove:

- **Dedup survives NULLs** (the regression this plan exists for): write the same
  signal twice with `event_time = None` through `ActivityWriter`; assert exactly
  one `activity_events` row exists. This is the assertion that catches a
  regression to default `NULLS DISTINCT`.

Use `tests/test_auth_integration.py` as the pattern for a live-stack test (it
connects over the published host ports), and the `FakeSession` machinery in
`tests/test_activity_api_integration.py` for the fake-session unit tests.

**Verify**: `pytest -m unit tests/test_activity_cursor_null.py tests/test_activity_api_integration.py -q`
→ all pass; then with the stack up,
`pytest -m "integration and server" tests/test_activity_null_event_time.py -q` → all pass.

## Test plan

- **Unit** (`tests/test_activity_cursor_null.py`, fake session + compiled SQL):
  cursor NULL round-trip; `NULLS LAST` present in the ordering; `IS NULL` branch
  present in the keyset predicate; a NULL-time event serialises.
- **Updated** (`tests/test_activity_api_integration.py`):
  `test_second_page_sends_keyset_predicate` — the row-value assertion must be
  rewritten for the new predicate (Step 8).
- **Integration** (`tests/test_activity_null_event_time.py`, live Postgres):
  NULL dedup via `ActivityWriter` — the constraint behaviour that strings cannot
  prove.
- **Structural patterns**: `tests/test_activity_api_integration.py` (fake session
  + `_compiled_sql`), `tests/test_auth_integration.py` (live stack).
- **Verification**: `pytest -m unit tests -q` → no regressions;
  `pytest -m "integration and server" tests -q` → all pass.

## Done criteria

Machine-checkable. ALL must hold:

- [ ] `cd src/api && alembic upgrade head && alembic downgrade -1 && alembic upgrade head` exits 0
- [ ] `PYTHONPATH=src python -c "from api.db.models.activity_event import ActivityEvent; print(ActivityEvent.__table__.c.event_time.nullable)"` prints `True`
- [ ] `grep -c 'nulls_last' src/api/api/activity/v1/query.py` prints `4`
- [ ] `grep -c 'tuple_' src/api/api/activity/v1/query.py` prints `0` (import removed with its last use)
- [ ] `PYTHONPATH=src python -c "
from api.api.activity.v1.service import _encode_cursor,_decode_cursor
assert _decode_cursor(_encode_cursor(None, 7)) == (None, 7)
print('ok')"` prints `ok`
- [ ] `PYTHONPATH=src python scripts/generate_signal_activity_spec.py && git diff --quiet docs/design/spec-activity-signal.md` exits 0 (spec is current)
- [ ] The `event_time` row in `docs/design/spec-activity-signal.md` no longer shows `✓`
- [ ] `pytest -m unit tests -q` exits 0
- [ ] `pytest -m unit tests/test_activity_api_integration.py -q` exits 0 (the rewritten keyset assertion passes)
- [ ] `grep -rn 'activity_actions.id)<(\|activity_events.id)<(' tests/` returns no matches (both old predicate assertions rewritten)
- [ ] `pytest -m "integration and server" tests -q` exits 0 (stack up)
- [ ] `mypy src/` exits 0
- [ ] `pylint src --score=y` reports ≥ 10.0
- [ ] `flake8` exits 0
- [ ] `grep -rn 'nulls_not_distinct' src/api/db/models/activity_event.py src/api/alembic/versions/` shows matches in both
- [ ] No files outside the in-scope list are modified (`git status`)
- [ ] `plans/README.md` status row updated

## STOP conditions

Stop and report back (do not improvise) if:

- The `uq_activity_events_dedup` constraint name or column list does not match
  the excerpt, or `activity_actions` turns out to have a dedup constraint too.
- `alembic upgrade` fails because the DB is older than Postgres 15 (it is
  17.12 per `docker-compose.yml`, but confirm the target environment) —
  `NULLS NOT DISTINCT` does not exist before 15.
- Any existing test asserts `event_time` is non-nullable or required — list it
  rather than editing it. (The two keyset-predicate assertions at
  `tests/test_activity_api_integration.py:446` and `:502` are already covered by
  Step 8; report anything **else** that breaks.)
- `grep -rn 'event_time,activity\|,activity_events.id)<(' tests/` after Step 8
  still returns matches — that means a third assertion site exists that this
  plan did not anticipate; report it rather than rewriting it speculatively.
- The `~` cursor token collides with an existing value — report rather than
  picking a different token.
- Making `event_time` optional breaks `_build_event` / `TimelineEvent`
  construction anywhere you did not expect — report the call site.
- You find that the UI timeline *must* render `NULL`-time events rather than
  dropping them (i.e. dropping is a regression, not a decision) — stop and
  report; that is a product decision, not an implementation detail.

## Maintenance notes

- **The `NULLS NOT DISTINCT` constraint is the load-bearing part.** If a future
  migration recreates `uq_activity_events_dedup` without that flag, dedup
  silently stops working for NULL-time rows and duplicates accumulate. The
  integration test in Step 8 is the guard.
- **Postgres ≥ 15 is now a hard requirement** for this schema. Note it wherever
  the minimum supported version is documented.
- **Producers are deliberately untouched.** Until a follow-on changes them, they
  still emit the sentinel, so the new `NULL` path is exercised only by tests.
  The follow-on should use plan 076's classification to decide *which* entities
  emit `None`.
- **Reviewer should scrutinise**: that the `NULLS LAST` in Step 5 and the
  `NULLS NOT DISTINCT` in Step 1 are both present — either alone leaves a subtle
  bug (reordering, or silent duplicates) that unit tests would not catch.
- **Downgrade is lossy**: it fails if NULL rows exist, and it cannot restore the
  sentinel. Rollback means dropping unknown-date rows or backfilling them first.
- **Deferred**: retiring the sentinel from producers; a backfill that converts
  existing 1970 rows to `NULL`; and whether the UI should show an "unknown date"
  bucket instead of dropping such events from the grid.
