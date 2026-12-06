# Plan 078: Never fabricate a timestamp — store `NULL` end-to-end

> **Executor instructions**: Follow this plan step by step. Run every
> verification command and confirm the expected result before moving to the
> next step. If anything in the "STOP conditions" section occurs, stop and
> report — do not improvise. When done, update the status row for this plan
> in `plans/README.md` — unless a reviewer dispatched you and told you they
> maintain the index.
>
> **Drift check (run first)**:
> `git diff --stat 6baa9c4c..HEAD -- src/common/activity_signal/ src/api/api/activity/ src/api/db/ src/api/alembic/versions/ src/connectors/consumers/ src/connectors/producers/ src/connectors/neo4j_db/models.py src/ui/pages/timeline/ docs/design/spec-activity-signal.md tests/`
>
> If any in-scope file changed since this plan was written, compare the
> "Current state" excerpts against the live code before proceeding; on a
> mismatch, treat it as a STOP condition.
>
> Pre-checked while reviewing: the only change since the stamp is
> `src/connectors/neo4j_db/models.py` (+31/-2, the `_ordered_timestamp_bounds`
> datetime-comparison fix) and its new test `tests/test_edge_timestamp_ordering.py`.
> Both are out of scope and no excerpt below has drifted, so a non-empty diff
> from this one file is expected — do not treat it as drift.

## Status

- **Priority**: P1
- **Effort**: XL
- **Risk**: HIGH
- **Depends on**: none. Plan 073 is DONE (landed in `aef4ef54`).
- **Supersedes**: plans/076 (deleted — see "Relationship to plan 076" below).
- **Category**: migration
- **Planned at**: commit `6baa9c4c`, 2026-12-06

## Why this matters

Two rules govern every timestamp a producer writes:

1. **Absent means absent.** If a date or time is not available, the value is
   `None` and it is stored as `NULL`. Never substitute a value.
2. **Never fabricate.** A missing timestamp is never replaced by the epoch
   sentinel (`1970-01-01T00:00:00Z`) or by `datetime.now()`. If a timestamp that
   should always be present is missing, the producer logs at ERROR level and
   continues with `None` — the alarm is the product, not a replacement value.

Today the code breaks both rules. It substitutes a fabricated instant, and that
instant is stored as if it were real data — Postgres `activity_events` /
`activity_actions`, the Elasticsearch `event_time` date field, the Neo4j edge
`timestamp` properties, and the API response. The UI renders the epoch as
"56 years ago"; nothing downstream can distinguish it from a genuinely old
record, and every `duration.between(date(i.created_at), date())` analytics query
silently computes a ~20,000-day age.

`datetime.now()` is worse per instance because it is not merely wrong but
*plausible*: a fabricated current time looks like a legitimate recent event and
never trips a sanity check.

## Relationship to plan 076

An earlier plan (076) proposed classifying a failed lookup into a
`TimestampStatus` enum (`OBSERVED` / `ABSENT_BY_CONTRACT` / `MISSING_UNEXPECTED`)
and keeping the sentinel as the emitted value, adding only an alarm.

**076 has been dropped** — it is over-engineering. The classification collapses
to a one-bit decision per site that determines the **log level**, not a type:

- the source API has no such field → `None`, no log (absence is honest);
- the source API always returns the field → `None`, log ERROR (absence is a bug).

That table is in Step 5. Nothing on the wire changes to carry a status, and no
new module or enum is introduced. `src/common/activity_signal/timestamp_status.py`
is **not** to be created.

## Current state

### The schema

`src/api/db/models/activity_event.py:23-45`:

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

The Alembic head is `d4e5f6a7b8c9`
(`2026_11_22_1200-d4e5f6a7b8c9_drop_connectors_enabled.py`).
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

### The attribute models that must also accept a missing date

The producer builders construct `*Attributes` models with a `created_at` /
`last_updated_at` taken from the same source field as `event_time`. Seven of
those fields are **required `str`** and take an empty string today:

| Model | Field | Current |
|---|---|---|
| `CommitAttributes` | `created_at` | required `str` |
| `PullRequestAttributes` | `created_at` | required `str` |
| `IssueAttributes` | `created_at` | required `str` |
| `EpicAttributes` | `created_at` | required `str` |
| `InitiativeAttributes` | `created_at` | required `str` |
| `PageAttributes` | `created_at` | required `str` |
| `BlogpostAttributes` | `created_at` | required `str` |

(`RepositoryAttributes.created_at`, `FileAttributes.last_updated_at`,
`IssueAttributes.updated_at`, `SprintAttributes` dates, `PersonAttributes` and
`ProjectAttributes` dates are **already** `Optional` — no change.)

### The ordering and pagination

`src/api/api/activity/v1/query.py` — four `order_by` sites use `.desc()` with no
null placement, and two keyset predicates use a `tuple_` row-value comparison:

- `:102` `.order_by(ActivityEvent.event_time.desc())`
- `:116` `tuple_(ActivityAction.event_time, ActivityAction.id)`
- `:120` `ActivityAction.event_time.desc(), ActivityAction.id.desc()`
- `:163` `tuple_(ActivityEvent.event_time, ActivityEvent.id)`
- `:167` `ActivityEvent.event_time.desc(), ActivityEvent.id.desc()`
- `:207` `.order_by(ActivityEvent.event_time.desc())`

The `tuple_` import is at `:14`; the module docstring at `:5-6` describes the
row-value comparison. Both become stale once the predicate is rewritten.

### The cursor

`src/api/api/activity/v1/service.py:77-119` — `_encode_cursor(event_time:
datetime, row_id: int)` calls `event_time.tzinfo` (`:83`) unconditionally, which
raises `AttributeError` on `None`. `_decode_cursor` returns
`tuple[datetime, int]`. Called at `:332`.

`src/api/api/activity/v1/mock_data.py:140` has a duplicate `_encode_cursor`
with the same flaw — fix both.

`src/api/api/activity/v1/service.py:136-150` — `_build_event(*, event_time:
datetime, ...)`; its callers `_action_to_event` (`:199-201`) and
`_event_to_event` (`:228-230`) pass the now-nullable ORM column.

### The UI

`src/ui/pages/timeline/helpers.py:231-233`:

```python
            parsed = _parse_event_time(event.get("event_time"))
            if parsed is None:
                continue
```

A `NULL`/absent `event_time` therefore causes the event to be **dropped from the
timeline grid entirely** (not merely shown without a duration). This is
acceptable for a truly unknown date — the event still appears in the raw API
response — but confirm it is intentional and note it. `helpers.py:250` sorts
with `key=lambda event: event.get("event_time") or ""`, which tolerates `None`
without raising.

### The producers — every fabricated timestamp (verified)

**Epoch-sentinel sites** (`_EPOCH`, or a local equivalent):

| Site | Field | In the "always present" set? |
|---|---|---|
| `github/build_repository_signal.py:18` `_repo_event_time` | `created_at` | yes |
| `github/build_commit_signal.py:28` `_commit_event_time` | `created_at` | yes |
| `github/build_pull_request_signal.py:24` `_pr_event_time` | state-conditional | yes — see Step 5 |
| `github/build_issue_signal.py:258` `_parse_event_time` | `updated_at`→`created_at` | yes |
| `github/build_file_signal.py:31` `_file_event_time` | `created_at` (commit) | yes |
| `jira/main.py:114` `_event_time_from` | `updated_at`→`created_at` | yes |
| `jira/main.py:135` `_sprint_event_time` | ordered date fields | yes |
| `confluence/main.py:216` `_content_event_time` | ordered candidate list | yes |
| `confluence/main.py:234` `_space_event_time` | ordered candidate list | yes |
| `confluence/main.py:298` `_comment_timestamp` | ordered candidate list | yes |
| `confluence/main.py:396` (`build_person_signal`) | none — API has no timestamp | **no** |
| `jira/main.py:188` (Project) | none — API has no timestamp | **no** |
| `jira/main.py:222` (Person) | none — API has no timestamp | **no** |
| `github/build_team_signal.py:23` `_team_event_time` | none — not in the list payload | **no** |
| `github/build_person_signal.py:20` `_person_event_time` | none — API has no timestamp | **no** |

**`datetime.now()` sites — the same bug, and 076 did not cover these at all:**

| Site | Log today |
|---|---|
| `github/map_github.py:97` — commit author date → commit `created_at` → commit and file `event_time` | **none, silent** |
| `github/process_issues.py:191` — comment timestamp → `COMMENTED_ON` edge `timestamp` | **none, silent** |
| `github/process_single_pr.py:263` — comment timestamp → `COMMENTED_ON` edge `timestamp` | warning |

`map_github.py:97` is the worst: `datetime.now()` **naive**, so the commit date
is local-time-with-no-offset and shifts by the host's UTC offset.

**Every other `datetime.now()` / `time.time()` in `src/connectors/producers/` is
legitimate and must NOT be changed** — it records when *we* observed something,
not what the source claims: the lookback windows (`jira/fetch_jira.py:38`,
`github/fetch_github.py:401,418,437`, `confluence/main.py:716`), scan bookkeeping
(`*_started_at`, `daemon_common.py` run status, `sync_cursor.py:12`,
`process_repo_signals.py:43`), and `retry_with_backoff.py:213,225`.

### What does NOT need to change (verified)

- **Neo4j *node* properties** — `_has_value`
  (`src/connectors/neo4j_db/models.py:17-28`) drops `None`/`""`/`[]`, and the
  edge aggregation filters truthy timestamps (`models.py:1933-1938`), so a
  `None` never reaches `datetime()`. Node dataclasses already type these
  `Optional[str]`. No change. **This does not extend to relationship
  `properties`** — those are interpolated inline into `MERGE`, where a null
  value raises rather than dropping the key. See Step 8.
- **Elasticsearch** — `elasticsearch_sink.py:62` already writes `None` for a
  falsy `event_time`. No change.
- **`ActivityWriter`** — passes `signal.event_time` straight through
  (`activity_writer.py:128`, `:299`); SQLAlchemy renders `None` as `NULL`. No
  change.
- **`content_hash`** (`activity_writer.py:56`) is computed from `attributes` +
  `relationships`, neither of which contains `event_time` — so making
  `event_time` `None` does not change dedup identity beyond the constraint
  itself.
- **Job/scan bookkeeping** — `scan_started_at`, `started_at`, `completed_at`
  are correct as `now()`.

### Repo conventions

- Migrations go through Alembic; `cd src/api && alembic upgrade head`.
- Import new/changed models in `src/api/db/models/__init__.py`.
- **Spec freshness gate**: changing `ActivitySignal` or any `*Attributes` model
  in `src/common/activity_signal/models.py` regenerates
  `docs/design/spec-activity-signal.md` — the generator marks a field `✓` from
  `field.is_required()` (`scripts/generate_signal_activity_spec.py:152`), and it
  documents the attribute models too, not just the envelope. CI fails if the
  committed file differs. The regenerated doc must ship in the same change. Run
  `PYTHONPATH=src python scripts/generate_signal_activity_spec.py`.
- mypy is strict — every new function needs full annotations.

## Commands you will need

Activate the virtualenv (`source .venv/bin/activate`). `PYTHONPATH=src` is
required for anything importing app code.

**Alembic needs an explicit `DATABASE_URL` from the host shell.** The repo's
`.env` points `DATABASE_URL` at the Compose-internal host `postgres`, which does
not resolve from the host — alembic fails to connect unless you override it with
the published host port:

```bash
cd src/api && DATABASE_URL=postgresql+asyncpg://postgres:postgres@localhost:5432/postgres alembic upgrade head
```

Use that form for every alembic command in this plan. If the override is wrong
for your environment, `docker compose config` / `.env` shows the real values —
do not guess a password.

| Purpose | Command | Expected on success |
|---|---|---|
| Migrations | `cd src/api && alembic upgrade head` | exit 0 |
| Migration round-trip | `cd src/api && alembic downgrade -1 && alembic upgrade head` | exit 0 both ways |
| Unit tests | `pytest -m unit tests -q` | all pass |
| Producer tests | `pytest tests/producers/ -q` | all pass |
| Integration tests | `docker compose up -d` then `pytest -m "integration and server" tests -q` | all pass |
| Regenerate spec | `PYTHONPATH=src python scripts/generate_signal_activity_spec.py` | file rewritten |
| Typecheck | `mypy src/` | exit 0 |
| Lint | `pylint src --score=y` | score ≥ 10.0 |
| Style | `flake8` | exit 0 |

## Scope

**In scope** (the only files you should modify):

*Schema and API*
- `src/common/activity_signal/models.py`
- `src/api/api/activity/v1/model.py`
- `src/api/api/activity/v1/query.py`
- `src/api/api/activity/v1/service.py`
- `src/api/api/activity/v1/mock_data.py`
- `src/api/db/models/activity_event.py`
- `src/api/db/models/activity_action.py`
- `src/connectors/consumers/activity_writer.py` (one annotation line only — Step 4b(b))
- `src/api/alembic/versions/<new>_null_event_time.py` (create)
- `docs/design/spec-activity-signal.md` (regenerated)

*Producers*
- `src/connectors/producers/github/constants.py` (delete `_EPOCH` — Step 9, after its seven importers are cleaned up in the same step)
- `src/connectors/producers/github/build_repository_signal.py`
- `src/connectors/producers/github/build_commit_signal.py`
- `src/connectors/producers/github/build_pull_request_signal.py`
- `src/connectors/producers/github/build_issue_signal.py`
- `src/connectors/producers/github/build_file_signal.py`
- `src/connectors/producers/github/build_team_signal.py`
- `src/connectors/producers/github/build_person_signal.py`
- `src/connectors/producers/github/map_github.py`
- `src/connectors/producers/github/process_issues.py`
- `src/connectors/producers/github/process_single_pr.py`
- `src/connectors/producers/jira/main.py`
- `src/connectors/producers/confluence/main.py`
- `src/connectors/producers/simulator/generate/corpus.py` (one line only — Step 3b)

*Tests*
- `tests/producers/jira/test_event_time.py`
- `tests/producers/github/test_github_event_time.py`
- `tests/producers/confluence/test_event_time.py`
- `tests/test_jira_producer_phase4.py`
- `tests/test_activity_api_integration.py`
- `tests/test_activity_cursor_null.py` (create)
- `tests/test_activity_null_event_time.py` (create)

**Out of scope** (do NOT touch, even though they look related):
- `src/connectors/producers/simulator/**` — **except** the single line in
  `generate/corpus.py` named in Step 3b. The simulator never writes an epoch
  sentinel or `now()`; it samples `event_time` from `time/profiles.py` and
  derives every other date from it. It writes no fabricated *source* date, so it
  needs no behavioural change. It is touched only because Step 3's type widening
  reaches its sort key and `mypy src/` checks it.
- `src/connectors/consumers/sinks/neo4j_sink.py`,
  `src/connectors/consumers/sinks/elasticsearch_sink.py` — already
  `None`-correct. `src/connectors/consumers/activity_writer.py` is
  `None`-correct at *runtime* too (it passes `signal.event_time` straight
  through), but its `_decompose_relationships` needs one type annotation to
  satisfy mypy after Step 3's widening — Step 4b(b) is that single line and is
  the only permitted edit to the file.
- `src/connectors/neo4j_db/models.py` — no Neo4j schema change.
- `src/ui/pages/timeline/**` — the grid's existing `None` handling (dropping the
  event) is acceptable; do not add an "unknown date" bucket here.
- `src/common/activity_signal/timestamp_status.py` — dropped with plan 076. Do
  not create it. Likewise do not create
  `src/common/activity_signal/sentinel.py`.
- **`event_time` of the dateless entities** (Confluence Person
  `confluence/main.py:396`, Jira Project `:188`, Jira Person `:222`, GitHub Team,
  GitHub Person) — these become `None`, **not** ERROR. They are in scope to
  *edit* (Step 7) but are explicitly **not** bug-signal sites.
- The lookback-window / scan-bookkeeping `now()` calls listed above.
- Other Postgres tables' datetime columns — unrelated.

## Git workflow

- Branch: `feature/null-event-time` (or continue on the current branch if the
  operator says so).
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
    """Allow NULL event_time and keep dedup working under NULLs.

    Downgrade restores NOT NULL and the default NULLS DISTINCT constraint; it
    fails if any NULL-time rows exist, which is intentional and lossy.
    """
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

**Capability note (verified at plan-writing time — do not re-derive):**
`postgresql_nulls_not_distinct=True` is accepted by both Alembic's
`op.create_unique_constraint` and SQLAlchemy's `UniqueConstraint`, and compiles
to `UNIQUE NULLS NOT DISTINCT (…)`. `inspect.signature()` does **not** show it —
both take `(*args, **kw)`. Installed: alembic 1.20.1, SQLAlchemy 2.1.9.

**Verify**: `cd src/api && alembic upgrade head && alembic downgrade -1 && alembic upgrade head` → exits 0 all three times

### Step 2: Mirror the nullability in the SQLAlchemy models

- `src/api/db/models/activity_event.py:45` → `event_time: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)`
- `src/api/db/models/activity_action.py:50` → same change
- In `activity_event.py`'s `__table_args__`, add
  `postgresql_nulls_not_distinct=True` to the `uq_activity_events_dedup`
  `UniqueConstraint` so the model matches the migration.

**Verify**: `PYTHONPATH=src python -c "from api.db.models.activity_event import ActivityEvent; print(ActivityEvent.__table__.c.event_time.nullable)"` → prints `True`

### Step 3: Make the envelope and API models accept `None`

- `src/common/activity_signal/models.py:490` → `event_time: datetime | None = Field(default=None, description=...)`. Update the description to say `None` means the source supplied no usable timestamp.
- `src/api/api/activity/v1/model.py:54` → `event_time: datetime | None = Field(default=None, description=...)`.

Widen the **internal** annotation, or mypy strict will reject the callers:

- `src/api/api/activity/v1/service.py:136-150` — `_build_event(*, event_time: datetime, ...)`
  → `event_time: datetime | None`. Its callers `_action_to_event` (`:199-201`)
  and `_event_to_event` (`:228-230`) both pass a now-nullable column and will
  error until this signature is widened.

Check the `ActivitySignal` docstring examples (`models.py:453`, `:468`, `:545`)
— they already use `datetime.utcnow()`; leave them unless the type change makes
them invalid.

**Verify**: `PYTHONPATH=src python -c "from common.activity_signal.models import ActivitySignal; print(ActivitySignal.model_fields['event_time'].is_required())"` → prints `False`

Do **not** run `mypy src/` yet — Step 3b and Step 4b close the call sites the
widening breaks. Run it once after Step 4b.

### Step 3b: Keep the simulator corpus sort type-clean

`src/connectors/producers/simulator/generate/corpus.py:53` sorts signals by
`event_time`, which Step 3 just widened to `datetime | None`. mypy strict
rejects a `sort` key that can return `None`:

```
error: Argument "key" to "sort" of "list" has incompatible type
"Callable[[ActivitySignal], datetime | None]"; expected
"Callable[..., SupportsDunderLT[Any] | SupportsDunderGT[Any]]"
```

`mypy.ini` does not exclude the simulator (its `exclude` is only
`__pycache__|\.mypy_cache|\.venv|build|dist`), so this file is checked by the
`mypy src/` gate and must compile. The simulator itself stays out of scope — it
never fabricates a source date — but this one line must be made type-clean.

Current line 53:

```python
    corpus.sort(key=lambda signal: signal.event_time)
```

The simulator never actually produces a `None` `event_time`, so the change is
purely for the type checker and must not alter ordering. Replace with:

```python
    corpus.sort(
        key=lambda signal: signal.event_time
        or datetime.min.replace(tzinfo=timezone.utc)
    )
```

That module currently has **no** `datetime` import, so add one at the top
(after the docstring, before the `common.activity_signal` import, to keep the
first-party import block together):

```python
from datetime import datetime, timezone
```

A `# type: ignore` comment is an acceptable alternative, but note mypy emits
**two** errors for this expression (`arg-type` on the `key` argument and
`return-value` on the lambda), so the bare `# type: ignore` form is needed —
`# type: ignore[arg-type]` alone leaves the `return-value` error and fails the
gate. Prefer the explicit-`or` form above. Do **not** touch anything else under
`simulator/**`.

**Verify**: `mypy src/connectors/producers/simulator/generate/corpus.py` → exit 0

### Step 4: Make the seven required attribute dates Optional

In `src/common/activity_signal/models.py`, change each required `created_at: str`
to `created_at: Optional[str] = None`:

- `CommitAttributes.created_at`
- `PullRequestAttributes.created_at`
- `IssueAttributes.created_at`
- `EpicAttributes.created_at`
- `InitiativeAttributes.created_at`
- `PageAttributes.created_at`
- `BlogpostAttributes.created_at`

Do **not** change `RepositoryAttributes`, `FileAttributes`, `SprintAttributes`,
`PersonAttributes`, `ProjectAttributes` — already `Optional`.

**This is load-bearing, not cosmetic.** If it is skipped, every producer site
that now passes `None` fails Pydantic validation, `build_*_signal` catches the
error, logs "Skipping … signal (validation error)", and returns `None` — so the
**entire signal is dropped**, silently converting a missing date into a missing
entity. The exception would be caught by the builders' broad `except Exception`.

**Verify**: `PYTHONPATH=src python -c "
from common.activity_signal.models import (
    CommitAttributes, PullRequestAttributes, IssueAttributes,
    EpicAttributes, InitiativeAttributes, PageAttributes, BlogpostAttributes,
)
for m in (CommitAttributes, PullRequestAttributes, IssueAttributes, EpicAttributes,
          InitiativeAttributes, PageAttributes, BlogpostAttributes):
    assert not m.model_fields['created_at'].is_required(), m.__name__
print('ok')"` → prints `ok`

Do **not** run `mypy src/` yet — it will still report the five widening errors
enumerated in Step 4b, three of which no later step fixes. Run it once after
Step 4b.

### Step 4b: Close the remaining mypy widening errors

`mypy --no-incremental src/` (clean cache) after Steps 3–4 reports **exactly**
these five errors in three files. Re-run it and confirm the list matches before
editing anything — a different list means the tree has drifted and is a STOP
condition.

```
src/connectors/consumers/activity_writer.py:139: error: Incompatible return value type (got "list[dict[str, datetime | str | None]]", expected "list[dict[str, object]]")  [return-value]
src/api/api/activity/v1/mock_data.py:371: error: Argument "key" to "sort" ... "Callable[[TimelineEvent], datetime | None]" ...  [arg-type]
src/api/api/activity/v1/mock_data.py:371: error: Incompatible return value type (got "datetime | None", expected ...)  [return-value]
src/api/api/activity/v1/mock_data.py:388: error: Argument 1 to "_encode_cursor" has incompatible type "datetime | None"; expected "datetime"  [arg-type]
src/api/api/activity/v1/service.py:332: error: Argument 1 to "_encode_cursor" has incompatible type "datetime | None"; expected "datetime"  [arg-type]
```

Three of these are closed by later steps already: `service.py:332` and
`mock_data.py:388` by Step 12 (the cursor widening), and `mock_data.py:371` by
Step 11+12's sibling treatment below. The remaining two need edits this step
describes. Fix them now so the gate is clean as soon as Step 12 lands.

**(a) `src/api/api/activity/v1/mock_data.py:371` — the mock event sort.**
This is the same `datetime | None` sort-key problem Step 3b solved for
`corpus.py`, in a file the plan names in scope but never called out. The
module already imports `datetime, timedelta, timezone` (`mock_data.py:33`), so
no import change is needed. Current line 371:

```python
    events.sort(key=lambda event: event.event_time, reverse=True)
```

Replace with:

```python
    events.sort(
        key=lambda event: event.event_time
        or datetime.min.replace(tzinfo=timezone.utc),
        reverse=True,
    )
```

`TimelineEvent.event_time` is `datetime | None` (`model.py:54-56`), and mock
data always sets it, so this is type-only and must not alter ordering.

**(b) `src/connectors/consumers/activity_writer.py:139` — the actions list.**
This file is listed out of scope ("already `None`-correct"), but that claim is
about *runtime* `None` handling, not about mypy's inference — and the widening
in Step 3 does break its annotation. The error is a **typing** violation, not a
behaviour change: `_decompose_relationships` (`activity_writer.py:106`) declares
`-> list[dict[str, object]]` and builds `actions = []` unannotated, so mypy
infers the literal's element type from its values. With `event_time` widening
from `datetime` to `datetime | None`, the join of `datetime | None` with the
other `str | None` values is `datetime | str | None`, which `list`'s
invariance rejects against `dict[str, object]`.

The fix is one annotation on the local, at `activity_writer.py:122` — no
behaviour change, no other line touched:

```python
    actions: list[dict[str, object]] = []
```

This is the minimal correct fix and it is **in scope for this step by
exception**: the plan's out-of-scope note for this file is a runtime claim, and
without this one line the `mypy src/` gate cannot pass. Do **not** restructure
`_decompose_relationships`, change its return type, or alter any runtime value
in the file. The runtime `None`-correctness the out-of-scope note refers to is
already present (`signal.event_time` is passed straight through to the
`activity_events` insert at `:299` and the `activity_actions` insert at `:344`,
where SQLAlchemy renders `None` as `NULL`); this step changes nothing about
that.

**Verify**: `mypy --no-incremental src/` → exactly 2 errors remain
(`service.py:332`, `mock_data.py:388`), both closed by Step 12

### Step 5: Route the epoch sites through a shared "expected vs. absent" resolver

Create `src/common/activity_signal/timestamps.py` with exactly two functions —
**no enum, no status type**:

```python
"""Timestamp resolution for producers.

A producer must never invent a timestamp.  A value it cannot find is ``None``,
and whether that is a bug or expected is decided by *which* resolver it called,
not by a value returned here.
"""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Any, Optional

from common.logger import logger

__all__ = ["parse_source_timestamp", "resolve_expected_timestamp"]


def parse_source_timestamp(raw: Any) -> Optional[datetime]:
    """Parse *raw* ISO-8601 text into a UTC-aware datetime, or ``None``.

    Returns ``None`` for a value that is absent, blank, or unparseable — the
    caller decides whether that is a bug.
    """
    if isinstance(raw, datetime):
        return raw if raw.tzinfo else raw.replace(tzinfo=timezone.utc)
    if not isinstance(raw, str) or not raw.strip():
        return None
    try:
        parsed = datetime.fromisoformat(raw.replace("Z", "+00:00"))
    except (ValueError, TypeError):
        return None
    return parsed if parsed.tzinfo else parsed.replace(tzinfo=timezone.utc)


def resolve_expected_timestamp(
    raw: Any,
    *,
    entity_label: str,
    field: str,
) -> Optional[datetime]:
    """Parse *raw*, logging at ERROR when it is missing.

    Use this for entities whose source API always returns *field*.  A missing
    or unparseable value means the integration broke or the upstream schema
    changed, not that the entity is dateless — so it is logged at ERROR (which
    is alertable) while the caller continues with ``None``.
    """
    parsed = parse_source_timestamp(raw)
    if parsed is None:
        logger.error(
            f"Expected timestamp missing: {entity_label!r} has no usable {field} "
            f"(got {raw!r}). The source API is expected to always supply this field — "
            f"check the request parameters and the upstream schema."
        )
    return parsed
```

`common.logger` imports only stdlib and `requests` — no cycle with
`common.activity_signal` (verified).

Confirm at each call site that the **absent-by-contract** entities call
`parse_source_timestamp` (silent) and the **always-present** entities call
`resolve_expected_timestamp` (ERROR).

**Verify**: `mypy src/common/activity_signal/timestamps.py && pylint src/common/activity_signal/timestamps.py --score=y` → exit 0, score ≥ 10.0

### Step 6: Convert the candidate-list sites

For each site below, parse each candidate in order with
`parse_source_timestamp`, return the first that is **not** `None`, and only when
the whole list is exhausted call `resolve_expected_timestamp` **once** on the
field that should always exist. Do **not** emit one ERROR per candidate.

- `github/build_pull_request_signal.py:24` `_pr_event_time` — **read carefully.**
  Its candidate list is *state-conditional*: `merged_at` is appended only when
  `state == "merged"`, `closed_at` only when `state == "closed"`, and
  `updated_at` is always appended last. `merged_at`/`closed_at` are **optional
  by state** — an open PR legitimately has no `merged_at` — so they must never
  be treated as violations. Only `updated_at` is the always-present field.
- `github/build_issue_signal.py:258` `_parse_event_time` — candidates
  `updated_at` then `created_at`; classify against `updated_at`.
- `jira/main.py:114` `_event_time_from` — candidates `updated_at` then
  `created_at`; classify against `updated_at`.
- `jira/main.py:135` `_sprint_event_time` — the existing ordered field list
  (`complete_date_iso` → … → `end_date`); classify against the **first** field,
  `complete_date_iso`, since that is the one Jira always returns on a completed
  sprint. If you judge that no single field is unconditionally present, STOP and
  report rather than guessing.
- `confluence/main.py:216` `_content_event_time`, `:234` `_space_event_time`,
  `:298` `_comment_timestamp` — each uses the existing candidate list; classify
  against the first candidate in the list.

### Step 7: Convert the single-field and dateless sites

Replacing each inline parse + `logger.warning` + `return _EPOCH`:

- `github/build_repository_signal.py:18` `_repo_event_time` — `resolve_expected_timestamp(repo_data.get("created_at"), entity_label=f"Repository '{repo_data.get('full_name')}'", field="created_at")`.
- `github/build_commit_signal.py:28` `_commit_event_time` — field `created_at`, label includes the sha.
- `github/build_file_signal.py:31` `_file_event_time` — field `created_at` from the commit dict, label includes the sha.
- `github/build_issue_signal.py` — the candidate loop is Step 6.

**Dateless-by-contract sites — `None` with NO ERROR log:**

- `github/build_team_signal.py:23` `_team_event_time` → `return None`.
- `github/build_person_signal.py:20` `_person_event_time` → `return None`.
- `confluence/main.py:396` — this is inside `build_person_signal`; it is the
  Confluence **Person**, not a Page/Blogpost. Set `event_time=None` and keep the
  comment — it is accurate.
- `jira/main.py:188` (Project) → `event_time=None`.
- `jira/main.py:222` (Jira Person) → `event_time=None`.

These five must not log at ERROR. A warning here would be noise on every scan,
and would train operators to ignore the alert that Step 5 exists to raise.

### Step 8: Fix the three `datetime.now()` sites

- `github/map_github.py:94-98` — replace
  `commit.commit.author.date.isoformat() if … else datetime.now().isoformat()`
  with `commit.commit.author.date.isoformat() if commit.commit.author.date else None`.
  This is a **silent** fabrication today; adding the ERROR belongs in
  `_commit_event_time` (Step 7), which sees the resulting `None`.
- `github/process_issues.py:185-192` — drop the `else: ts = datetime.now(...)`
  branch and append `{"login": login, "timestamp": ts}` with `ts = None`. Add a
  `logger.error` naming the comment id, since this path currently logs nothing
  at all.
- `github/process_single_pr.py:255-264` — same, converting the existing
  `logger.warning` to `logger.error` and setting `ts = None`.

**Downstream contract change you must also honour.** Today `ts` is always a
`str`, so two consumers read it unconditionally:

- `github/build_issue_signal.py:226` — `"timestamp": comment.get("timestamp")`
  (already `.get`, so a `None` value passes straight through);
- `github/build_pull_request_signal.py:174` — `properties={"timestamp": comment["timestamp"]}`.

Once `ts` may be `None`, **do not pass `None` as the property value.** An inline
`MERGE` property with a null value is a hard server error, not a no-op — Neo4j
rejects it with:

```
ClientError: Cannot merge the following relationship because of null property
value for 'timestamp'
```

(verified on Neo4j 5.26.33). `merge_relationship`
(`src/connectors/neo4j_db/models.py:1829`) sends the property inline via
`MERGE (from)-[r:TYPE {timestamp: $timestamp}]->(to)` and `_execute` consumes the
result, so the error surfaces to the caller. The consumer's handler
(`src/connectors/consumers/main.py:193-197`) catches it, logs
`nacking to DLQ`, and calls `message.nack(requeue=False)` — so the **entire
signal is dropped from Neo4j** (the entity and every one of its edges), and the
Elasticsearch and timeline writes below it never run.

**Omit the key instead of setting it to `None`**, mirroring the existing
`_edge_timestamp_properties` guard (`confluence/main.py:322`, which Step 9
rewrites). In both builders, build the property dict conditionally:

```python
props: dict[str, Any] = {"timestamp": ts} if ts else {}
```

then pass `properties=props` (or omit the `properties` argument entirely when
empty). Apply the same rule to any other `properties={"timestamp": ...}` site
whose value can become `None`.

`ts` is `comment.get("timestamp")` / `comment["timestamp"]` — the key itself must
still be present in `comments_data`, so keep the producer-side dict shape
(`{"login": ..., "timestamp": None}`) unchanged; only the Neo4j property dict is
conditional.

**Scope of "any other site" — read this before grepping.** Only *these two*
github sites can supply `None`. The Jira producer's
`properties={"timestamp": comment.get("timestamp", "")}` sites
(`jira/main.py:321`, `:481`, `:729`) default to the empty string, and its
`"timestamp": c.get("created", "")` (`:918`) does the same, so their property
value is `""` — never `None`. An empty string is a *different* problem (a
junk-but-present property, out of scope here) and does **not** raise the Neo4j
error. Leave all four alone; do not "fix" them as part of this step. The plan's
list for Step 8 is exhaustive, so if a grep still turns up a
`properties={"timestamp": ...}` site whose value genuinely can be `None`, that
is the STOP condition — report it, don't broaden the step.

Simulator sites (`simulator/generate/*.py`) are out of scope and interpolate a
non-null `iso(event_time)`.

### Step 9: Delete the sentinel constants

Once no site returns a sentinel:

- `src/connectors/producers/github/constants.py:7` — remove `_EPOCH`.
- `src/connectors/producers/jira/main.py:111` — remove `_EPOCH`.
- `src/connectors/producers/confluence/main.py:65` — remove `_EPOCH`.

**`confluence/main.py:322` is a trap.** `_edge_timestamp_properties(when, **extra)`
guards with `if when != _EPOCH:` to keep the epoch out of the edge aggregation.
With `when: datetime | None` the comparison becomes `None != _EPOCH` → always
`True`, so it would write `"timestamp": None` on every sentinel edge — the exact
opposite of the post-073 intent. Rewrite the guard as `if when is not None:` and
widen the parameter to `when: Optional[datetime]`.

**Delete the now-orphaned imports.** The three removals above are only the
*definitions*. Each of the seven github builders still does
`from connectors.producers.github.constants import (... _EPOCH ...)` and used it
in the `return _EPOCH` that Step 7 replaced — so `_EPOCH` is now an unused import
in every one of them. Remove the `_EPOCH,` line from the
`from connectors.producers.github.constants import (...)` block in each of:

- `github/build_team_signal.py`
- `github/build_repository_signal.py`
- `github/build_pull_request_signal.py`
- `github/build_person_signal.py`
- `github/build_issue_signal.py`
- `github/build_file_signal.py`
- `github/build_commit_signal.py`

Deleting `constants.py`'s definition while these imports remain would raise
`ImportError` at producer startup, and leaving the imports in place fails the
`pylint src --score=y` ≥ 10.0 gate on `unused-import` (×7).

**Sweep the phrase "epoch sentinel" too.** It appears 18 times in `src/`
(`jira/main.py` 4, `confluence/main.py` 3, the seven github builders 11), split
**9 docstrings and 9 log strings**. Step 7 rewrites the log *calls* but not their
message text, and no step touches the docstrings at all — so the criterion below
cannot pass until every one is rewritten to describe returning `None`.

Two of those docstrings describe **dateless-by-contract** sites
(`github/build_team_signal.py:23`, `github/build_person_signal.py:23`) whose
behaviour Step 7 deliberately leaves silent. For those, word it as "never
fabricates a timestamp" — do **not** promise an ERROR log the code intentionally
does not emit.

**Verify**: `rtk proxy grep -rn "_EPOCH" src/ --include="*.py"` → no matches;
`rtk proxy grep -rn "epoch sentinel" src/ --include="*.py"` → no matches.

The `--include="*.py"` matters. `src/` contains 82 `__pycache__` directories
holding stale `.pyc` copies of the pre-change modules, and a bare `grep -r`
searches those too. It reports them as `binary file matches` **on stderr**, and
crucially **exits 0** — so a stale `.pyc` makes the bare command look like it
found something even after every `.py` is clean. Since the criterion here is
"no matches" (exit 1), scope both checks to `--include="*.py"`.

Do not try to "fix" the bytecode by hand: `__pycache__/` is gitignored, so those
files are regenerated from source on the next import and are not part of the
change under review.

### Step 10: Regenerate the spec doc

`scripts/generate_signal_activity_spec.py:152` derives the required column from
`field.is_required()`, and the generator documents the `*Attributes` models as
well as the envelope — so **both** Step 3 and Step 4 change the committed spec.

```bash
PYTHONPATH=src python scripts/generate_signal_activity_spec.py
```

Confirm the `event_time` row no longer shows `✓`, and that `created_at` is no
longer marked required for Commit, PullRequest, Issue, Epic, Initiative, Page
and Blogpost.

**Verify**: `git diff --stat docs/design/spec-activity-signal.md` → non-empty; re-running the generator leaves `git diff --quiet docs/design/spec-activity-signal.md` at exit 0 (idempotent)

### Step 11: Add `NULLS LAST` to every activity ordering

In `src/api/api/activity/v1/query.py`, append `.nulls_last()` to each
`event_time` order term at `:102`, `:120`, `:167`, `:207`. For example:

```python
    stmt = stmt.order_by(
        ActivityAction.event_time.desc().nulls_last(), ActivityAction.id.desc()
    )
```

SQLAlchemy supports `.nulls_last()` on a `UnaryExpression` (verified); the
composite at `:120`/`:167` needs it on the `event_time` term only (`id` is never
null).

**Verify**: `rtk proxy grep -c 'nulls_last' src/api/api/activity/v1/query.py` → `4`

### Step 12: Make the cursor encode/decode NULL-safe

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
(the pipe `|` was chosen for the same reason — see `service.py:34-36`). Apply the
identical change to the duplicate `_encode_cursor` in
`src/api/api/activity/v1/mock_data.py:140`.

At the call site `service.py:332`, `last_row.event_time` may now be `None`, which
the new signature accepts; no guard needed.

**Verify**: `PYTHONPATH=src python -c "
from api.api.activity.v1.service import _encode_cursor, _decode_cursor
c = _encode_cursor(None, 7)
print(_decode_cursor(c))
"` → prints `(None, 7)`

### Step 13: Fix the keyset predicate for NULL cursors

The row-value comparison at `query.py:116` and `:163` is wrong in **both**
directions once `NULL` times exist:

- With a `NULL` cursor time, `(t, id) < (NULL, id)` is `NULL` — **zero rows**, so
  pagination ends mid-timeline.
- With a **non-null** cursor time, `(t, id) < (cursor_time, id)` **excludes every
  `NULL`-time row**, because comparing `NULL` to anything yields `NULL` (not
  true). Since `NULLS LAST` puts those rows at the *end*, they can never be
  reached — the tail of the timeline becomes permanently unreachable.

Replace each with an explicit disjunction mirroring the `NULLS LAST` ordering.
For the `ActivityEvent` variant (`:161-168`):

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

- **Remove the now-unused `tuple_` import** (`query.py:14`) — it is used *only*
  at `:116` and `:163`.
- **Update the module docstring** (`query.py:5-6`), which still says the cursor
  is expressed via `sqlalchemy.tuple_`.

**Verify**: `rtk proxy grep -c 'tuple_' src/api/api/activity/v1/query.py` → `0`

### Step 14: Update the existing tests that assert the old behaviour

**This step is mandatory — the suite fails without it.**

**(a) Keyset-predicate assertions** — `tests/test_activity_api_integration.py`,
two sites, one per query function:

- `:445-446` (`test_second_page_sends_keyset_predicate`) asserts
  `"(activity_actions.event_time,activity_actions.id)<(" in sql`
- `:502` asserts `"(activity_events.event_time,activity_events.id)<(" in sql`

Rewrite both to assert the new disjunction carries the NULL branch:

```python
        sql = _compiled_sql(fake_db.statements[-1])
        # Keyset predicate must include the NULL-time branch (NULLS LAST) or the
        # tail of the timeline is unreachable.
        assert "activity_actions.event_time IS NULL" in sql
```

`_compiled_sql` strips **all** whitespace (`re.sub(r"\s+", "", ...)`, `:199`),
so write the expected substring **without spaces**. Get the exact rendering by
running the test and reading the failure output rather than hand-normalising.

**(b) Producer event-time assertions** — the message text changes:

- `tests/producers/github/test_github_event_time.py` — the tests asserting
  `"epoch sentinel" in caplog.text` (around `:55-66`, `:81-89`, `:100-109`,
  `:120-128`) must assert the value is now `None` **and** that the log mentions
  `"Expected timestamp missing"`.
- `tests/producers/jira/test_event_time.py` — same.
- `tests/producers/confluence/test_event_time.py` — same, for
  `_content_event_time`, `_space_event_time`, `_comment_timestamp`.- `tests/test_jira_producer_phase4.py:410-412` —
  `test_returns_epoch_on_empty` asserts `_event_time_from("", "") == _EPOCH`.
  Rename it and assert `is None`. This file **does** carry
  `pytestmark = pytest.mark.unit` (`:34`), so it runs in the CI gate.

**All four of those test files import `_EPOCH` at module level** — Step 9 deletes
the constant, so each import must be removed in the same change or the file
raises `ImportError` at collection:

- `tests/producers/github/test_github_event_time.py:14` —
  `from connectors.producers.github.constants import _EPOCH` (whole line)
- `tests/producers/jira/test_event_time.py:17` — the `_EPOCH,` entry in the
  `from connectors.producers.jira.main import (...)` block
- `tests/producers/confluence/test_event_time.py:17` — same, in its import block
- `tests/test_jira_producer_phase4.py:20` — same

The `pylint`/`flake8` gates cannot catch this: `.flake8` sets
`extend-exclude = .venv,tests`, and `pylint src` never sees `tests/`. The failing
signal is the test run itself.

### Step 15: Close the marker gap in the Jira producer tests

`tests/producers/jira/test_event_time.py` has **no** `pytestmark` and no
decorator on its tests (verified) — CI's `pytest -m unit tests` gate silently
skips the whole file. Add directly under the imports:

```python
pytestmark = pytest.mark.unit
```

**Verify**: `pytest -m unit tests/producers/jira/test_event_time.py -q` → tests are collected and run

### Step 16: Add the new tests

**Unit — `tests/test_activity_cursor_null.py`** (`pytestmark = [pytest.mark.unit, pytest.mark.asyncio]`).
Model it on `tests/test_activity_api_integration.py`, which drives the real
endpoint through ASGI with a **fake `AsyncSession`** and asserts on generated SQL
via `_compiled_sql(...)` — no database required. Cover:

- `_encode_cursor(None, n)` / `_decode_cursor` round-trips to `(None, n)`, and a
  real timestamp still round-trips unchanged (guards the `~` token).
- The compiled `ORDER BY` contains `NULLS LAST` on `event_time`.
- The compiled page-2 predicate contains an `IS NULL` branch.
- A `NULL`-time event serialises in the response without raising.

**Unit — producer contract tests.** Extend the three producer event-time files:

- A missing expected field logs at **ERROR** level (`caplog` with
  `caplog.at_level(logging.ERROR)`), not WARNING.
- The returned value is `None` — not `_EPOCH`, not `now()`.
- A **dateless** entity does **not** log an ERROR: Jira `build_person_signal`
  and `build_project_signal`, GitHub `_team_event_time` / `_person_event_time`,
  and `confluence/main.py:396`. This is the negative test that pins the
  distinction the whole plan exists to draw.
- `map_commit` returns `created_at is None` when the author date is absent
  (replacing the `datetime.now()` path).

**Integration — `tests/test_activity_null_event_time.py`**
(`pytestmark = [pytest.mark.integration, pytest.mark.server]`) for the two
assertions that genuinely need the live stack:

- **Dedup survives NULLs** (the regression this plan exists for): write the same
  signal twice with `event_time = None` through `ActivityWriter`; assert exactly
  one `activity_events` row. This is the assertion that catches a regression to
  default `NULLS DISTINCT`. Use `tests/test_auth_integration.py` as the pattern
  for a live-stack test.
- **A `None` relationship property is rejected, and the omitted-key form works** —
  two assertions that pin Step 8's contract:
  1. Build a `COMMENTED_ON` relationship with `properties={"timestamp": None}`,
     run `merge_relationship`, and assert it **raises** (Neo4j
     `Cannot merge the following relationship because of null property value`).
     This pins the hazard Step 8 exists to avoid, so a future edit that
     reintroduces the direct `None` fails here.
  2. Build the same relationship **without** the key (the `props` conditional
     from Step 8) and assert the edge is created and carries no `timestamp`
     property.

  Both go through the real `merge_relationship`, since no unit test can prove
  this — it is a server-side semantic. Use a scratch node pair and delete both
  nodes at the end of the test so the graph is left clean.

**Verify**: `pytest -m unit tests/test_activity_cursor_null.py tests/test_activity_api_integration.py -q`
→ all pass; then with the stack up,
`pytest -m "integration and server" tests/test_activity_null_event_time.py -q` → all pass.

### Step 17: Sweep `docs/design/` for stale statements

`docs/design/` is the long-term reference; the plans never list it in scope, and
a deleted plan leaves the stale doc as the only record. Update:

- `docs/design/producer-development-guide.md:203-204` — the checklist says
  `event_time` is a tz-aware datetime produced by `datetime.fromisoformat(...)`
  **or `datetime.now(timezone.utc)`**. That is now wrong: `event_time` may be
  `None`, and `now()` must never be used for a source timestamp. Restate the two
  rules.
- `docs/design/activity-timeline-design.md` — the `event_time` column is
  documented `NOT NULL` and the dedup constraint is quoted at `:123`. Add the
  nullability, `NULLS NOT DISTINCT`, `NULLS LAST`, and the NULL branch of the
  keyset predicate (`:614` describes the keyset as a plain `(event_time, id)`
  comparison).
- `docs/design/spec-activity-signal.md` — regenerated in Step 10; no manual edit.

**Verify**: `rtk proxy grep -n "datetime.now" docs/design/producer-development-guide.md` → no guidance recommending it for `event_time`

## Test plan

- **Unit** (`tests/test_activity_cursor_null.py`, fake session + compiled SQL):
  cursor NULL round-trip; `NULLS LAST` in the ordering; `IS NULL` branch in the
  keyset predicate; a NULL-time event serialises.
- **Updated** (`tests/test_activity_api_integration.py`): the two row-value
  keyset assertions rewritten for the new predicate (Step 14a).
- **Updated** (three producer event-time files + `test_jira_producer_phase4.py`):
  the epoch assertions become `is None` plus an ERROR-level log assertion.
- **New** (producer files): one ERROR-on-missing test per site family, plus the
  dateless-entity negative tests.
- **Integration** (`tests/test_activity_null_event_time.py`, live stack): NULL
  dedup via `ActivityWriter`; a direct `None` relationship property rejected by
  Neo4j, and the omitted-key form accepted (both the Step 8 contract).
- **Structural patterns**: `tests/test_activity_api_integration.py` (fake
  session + `_compiled_sql`), `tests/test_auth_integration.py` (live stack).
- **Verification**: `pytest -m unit tests -q` → no regressions;
  `pytest tests/producers/ -q` → no regressions;
  `pytest -m "integration and server" tests -q` → all pass.

## Done criteria

Machine-checkable. ALL must hold:

- [ ] `cd src/api && alembic upgrade head && alembic downgrade -1 && alembic upgrade head` exits 0
- [ ] `PYTHONPATH=src python -c "from api.db.models.activity_event import ActivityEvent; print(ActivityEvent.__table__.c.event_time.nullable)"` prints `True`
- [ ] `rtk proxy grep -c 'nulls_last' src/api/api/activity/v1/query.py` prints `4`
- [ ] `rtk proxy grep -c 'tuple_' src/api/api/activity/v1/query.py` prints `0`
- [ ] `PYTHONPATH=src python -c "
from api.api.activity.v1.service import _encode_cursor,_decode_cursor
assert _decode_cursor(_encode_cursor(None, 7)) == (None, 7)
print('ok')"` prints `ok`
- [ ] `rtk proxy grep -rn "_EPOCH" src/ --include="*.py"` returns no matches (the three definitions are gone **and** the seven github builders no longer import it)
- [ ] `rtk proxy grep -rn "epoch sentinel" src/ --include="*.py"` returns no matches (the 18 docstring/log-string occurrences are rewritten)
- [ ] `test ! -f src/common/activity_signal/timestamp_status.py` (the 076 enum module was NOT created)
- [ ] `test ! -f src/common/activity_signal/sentinel.py` (no shared sentinel)
- [ ] `rtk proxy grep -rn "datetime.now()" src/connectors/producers/github/map_github.py` returns no match
- [ ] `rtk proxy grep -n "when is not None" src/connectors/producers/confluence/main.py` returns a match (the `_EPOCH` comparison guard is rewritten)
- [ ] `git diff --quiet docs/design/spec-activity-signal.md` after re-running the generator (spec is current)
- [ ] The `event_time` row in `docs/design/spec-activity-signal.md` no longer shows `✓`
- [ ] No `*Attributes` model requires `created_at`: the seven in Step 4 report `is_required() == False`
- [ ] `pytest -m unit tests -q` exits 0
- [ ] `pytest tests/producers/ -q` exits 0
- [ ] `pytest -m unit tests/producers/jira/test_event_time.py -q` collects tests (marker added)
- [ ] `rtk proxy grep -rn 'activity_actions.id)<(\|activity_events.id)<(' tests/` returns no matches
- [ ] `pytest -m "integration and server" tests -q` exits 0 (stack up)
- [ ] `mypy src/` exits 0
- [ ] `pylint src --score=y` reports ≥ 10.0
- [ ] `flake8` exits 0
- [ ] `rtk proxy grep -rn 'nulls_not_distinct' src/api/db/models/activity_event.py src/api/alembic/versions/` shows matches in both
- [ ] The dateless sites return `None` with **no** ERROR log (Jira Project/Person, Confluence Person `:396`, GitHub Team/Person)
- [ ] No relationship passes a `None` property value to `merge_relationship`: the two sites in Step 8 (`build_issue_signal.py`, `build_pull_request_signal.py`) build their property dict conditionally and omit the `timestamp` key when it is falsy
- [ ] The seven github builders no longer import `_EPOCH`
  (`rtk proxy grep -rln "_EPOCH" src/connectors/producers/github/ --include="*.py"` lists no `build_*_signal.py`)
- [ ] `rtk proxy grep -rn "_EPOCH" tests/ --include="*.py"` returns no matches (the four test files no longer import the deleted constant)
- [ ] No files outside the in-scope list are modified (`git status`)
- [ ] `plans/README.md` status row updated

## STOP conditions

Stop and report back (do not improvise) if:

- The `uq_activity_events_dedup` constraint name or column list does not match
  the excerpt, or `activity_actions` turns out to have a dedup constraint too.
- `alembic upgrade` fails because the DB is older than Postgres 15 (it is 17.12
  per `docker-compose.yml`, but confirm the target environment) —
  `NULLS NOT DISTINCT` does not exist before 15.
- Any `*Attributes` field other than the seven in Step 4 turns out to be
  required and to receive a possibly-`None` value — list it rather than editing
  it.
- A producer test fails on an assertion this plan does not describe — list the
  test and its assertion rather than rewriting it speculatively.
- The two keyset assertions in `tests/test_activity_api_integration.py` are not
  the only ones: if `rtk proxy grep -rn 'event_time,activity' tests/` still
  returns matches after Step 14a, a third site exists — report it.
- The `~` cursor token collides with an existing value — report rather than
  picking a different token.
- You find a bug-signal site whose source API is **not** documented to always
  return the field (i.e. it belongs in the dateless set) — report it rather than
  adding the ERROR.
- No single Sprint field is unconditionally present in `_sprint_event_time`
  (Step 6) — report rather than choosing one.
- You find a `properties={"timestamp": ...}` site other than the two named in
  Step 8 whose value can become `None` and that Step 8 does not already make
  conditional — list it rather than leaving the direct `None` in place. (The
  Neo4j behaviour is settled: a null inline property raises, so omitting the key
  is the fix, not a workaround.)
- `mypy --no-incremental src/` reports an optional-`event_time` error at any
  site **not** named in this plan — Steps 3b and 4b cover all five known cases
  (`corpus.py`, `mock_data.py:371`, `mock_data.py:388`, `service.py:332`,
  `activity_writer.py:139`). Run it **with `--no-incremental`**: an incremental
  cache can hide a newly-broken file, and a stale cache reports a list that does
  not match Step 4b's. Any other site means the list is not exhaustive — report
  it rather than editing it.
- After Step 9, `rtk proxy grep -rn "_EPOCH" src/ --include="*.py"` still returns
  matches — the plan's list of ten files (three definitions + seven github
  builders) is exhaustive as of writing, so a match means a file it does not name
  holds one: list the file and line rather than deleting the constant anyway.
- Making `event_time` optional breaks `_build_event` / `TimelineEvent`
  construction anywhere you did not expect — report the call site.
- You find that the UI timeline *must* render `NULL`-time events rather than
  dropping them (i.e. dropping is a regression, not a decision) — stop and
  report; that is a product decision.

## Maintenance notes

- **The `NULLS NOT DISTINCT` constraint is the load-bearing part.** If a future
  migration recreates `uq_activity_events_dedup` without that flag, dedup
  silently stops working for NULL-time rows and duplicates accumulate. The
  integration test in Step 16 is the guard.
- **Postgres ≥ 15 is now a hard requirement** for this schema. Note it wherever
  the minimum supported version is documented.
- **The two rules are the durable artifact**, not this migration: a value that
  is absent is `None`; a value that should be present but is missing is an ERROR
  and still `None`. The ERROR text `"Expected timestamp missing"` is the
  intended operational alert hook — a log-based alert on that substring is the
  signal, and no metric or counter is emitted (if dashboards are wanted later, a
  counter belongs in the consumer, not the producer).
- **The distinction is a call-site decision, not a type.** Which resolver a site
  calls encodes "expected" vs "absent by contract". A reviewer should check that
  the five dateless sites call `parse_source_timestamp` (or return `None`
  directly) and log nothing, and that `merged_at`/`closed_at` are not classified
  as violations for open PRs.
- **Legacy rows are not converted.** Rows already stored with a 1970 value stay
  as they are; a backfill that converts them to `NULL` is a separate change, as
  is the UI "unknown date" bucket.
- **Downgrade is lossy**: it fails if NULL rows exist, and it cannot restore the
  sentinel. Rollback means dropping unknown-date rows or backfilling them first.
- **A relationship property must never be set to `None`.** Absence in Neo4j
  edge properties is expressed by **omitting the key**, never by assigning
  `None`: `merge_relationship` interpolates properties inline into
  `MERGE ... {k: $k}`, and a null value there is a server error that fails the
  whole signal to the DLQ. This is the one place where "store `NULL`" — the
  rule everywhere else in this plan — does not apply.
- **Reviewer should scrutinise**: that `NULLS LAST` (Step 11) and
  `NULLS NOT DISTINCT` (Step 1) are both present — either alone leaves a subtle
  bug (reordering, or silent duplicates) that unit tests would not catch; that
  Step 4 was not skipped, since its failure mode is dropped signals rather
  than an error; and that Step 8 omits the `timestamp` key rather than passing
  `None`, since its failure mode is a DLQ'd signal.
