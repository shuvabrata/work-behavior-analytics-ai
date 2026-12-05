# Plan 070: Stop silently dropping Neo4j writes — accept ISO datetimes and surface merge errors

> **Executor instructions**: Follow this plan step by step. Run every
> verification command and confirm the expected result before moving to the
> next step. If anything in the "STOP conditions" section occurs, stop and
> report — do not improvise. When done, update the status row for this plan
> in `plans/README.md` — unless a reviewer dispatched you and told you they
> maintain the index.
>
> **Drift check (run first)**: `git diff --stat 897aa479..HEAD -- src/connectors/neo4j_db/models.py src/connectors/commons/person_merge.py src/connectors/consumers/main.py src/connectors/producers/github/build_repository_signal.py tests/`
> If any in-scope file changed since this plan was written, compare the
> "Current state" excerpts against the live code before proceeding; on a
> mismatch, treat it as a STOP condition.

## Status

- **Priority**: P1
- **Effort**: M
- **Risk**: LOW
- **Depends on**: none
- **Category**: bug
- **Planned at**: commit `897aa479`, 2026-12-03

## Why this matters

Two separate failures combine into silent data loss in the consumer:

1. `merge_repository` writes `r.created_at = date($created_at)`, but the real
   GitHub producer passes the GitHub API's full ISO datetime
   (`"2026-09-03T09:00:00+00:00"`). Neo4j raises `22007 Text cannot be parsed to
   a Date`.
2. Every `merge_*` function calls `session.run(...)` without consuming the
   result. A runtime error is therefore reported by the driver only when the
   session closes, where it is **logged and discarded** — the consumer then
   acks the message as if the write succeeded.

The combination is why 11 of 317 Repository nodes in a recent run have no
`created_at`, and why the consumer logged `Upserted ... entity_type=Repository`
immediately after each parse error. With real GitHub data this would happen on
every Repository signal. Fixing (2) makes every merge failure visible and
nackable; fixing (1) stops the specific failure at its source.

## Current state

### The failing conversion

```python
# src/connectors/neo4j_db/models.py — merge_repository
props = repository.to_neo4j_properties()
set_clauses = []
if _has_value(props, 'name'):
    set_clauses.append("r.name = $name")
if _has_value(props, 'created_at'):
    set_clauses.append("r.created_at = date($created_at)")
...
if set_clauses:
    query = f"""
    MERGE (r:Repository {{id: $id}})
    SET {', '.join(set_clauses)}
    RETURN r
    """
else:
    query = """
    MERGE (r:Repository {id: $id})
    RETURN r
    """
session.run(query, **props)
```

The value comes straight from the GitHub API through the real producer:

```python
# src/connectors/producers/github/build_repository_signal.py
attrs = RepositoryAttributes(
    name=repo_data["name"],
    ...
    created_at=repo_data.get("created_at"),
    updated_at=repo_data.get("updated_at"),
)
```

GitHub returns `created_at` as a full ISO datetime, e.g.
`"2023-11-10T14:30:00Z"`. The simulator mirrors this and is not the bug.

### The swallowing

`src/connectors/neo4j_db/models.py` contains 21 `session.run(...)` calls and
zero `.consume()` calls. A representative site:

```python
# src/connectors/neo4j_db/models.py — merge_person (same shape in every merge_*)
session.run(query, **props)
```

The consumer acks only after `_sync_upsert` returns:

```python
# src/connectors/consumers/main.py
canonical_wba_id = await asyncio.to_thread(_sync_upsert, driver, signal, person_cache)
await message.ack()
...
except Exception as exc:
    logger.error(f"Failed to upsert signal_id={signal.signal_id}: {exc} — nacking to DLQ", exc_info=True)
    await message.nack(requeue=False)
```

Because the error surfaces at `with driver.session()` exit (inside
`_sync_upsert`) as a driver log line rather than an exception from
`upsert_signal`, the `except` never fires. Observed log:

```
Failed to consume outstanding auto-commit transaction result before closing session:
{neo4j_code: Neo.ClientError.Statement.SyntaxError} {message: Text cannot be parsed to a Date
"2026-09-03T09:00:00+00:00"
 ^} {gql_status: 22007}
[INFO] Upserted to neo4j signal_id=... entity_type=Repository id=smallco/core-1 queue=github_queue
```

Also in `src/connectors/commons/person_merge.py`:

```python
session.run(
    "MATCH (stale:Person {id: $stale_id}) DETACH DELETE stale",
    stale_id=stale_person_id,
)
```

(That one is also unconsumed.)

### Repository conventions

- `mypy src/` is strict: annotate every function (`session: Session`,
  `**params: Any`).
- `from common.logger import logger` — never `print()`; no "what" comments.
- Unit tests: module-level `pytestmark = pytest.mark.unit`; fake sessions are
  built with `unittest.mock.MagicMock` (see `tests/test_person_cache.py`).
- Neo4j integration tests: `pytestmark = [pytest.mark.integration,
  pytest.mark.neo4j]`; connection pattern in `tests/test_timestamp_properties.py`
  (`neo4j.GraphDatabase.driver(settings.NEO4J_URI, ...)`).
- `neo4j==6.4.1` is installed; unittest fakes do not need the driver.

## Commands you will need

| Purpose | Command | Expected on success |
|---|---|---|
| Unit tests | `pytest -m unit tests -q` | 0 failed |
| New unit tests | `pytest -m unit tests/test_neo4j_merge_write_errors.py -q` | all pass |
| Neo4j integration | `pytest -m "integration and neo4j" tests/test_neo4j_repository_created_at.py -q` | all pass (stack up) |
| Typecheck | `mypy src/` | exit 0 |
| Lint | `pylint src --score=y` | ≥ 10.0 |
| Security | `bandit -c .bandit.yml -r src/ -lll` | exit 0 |

## Scope

**In scope**:
- `src/connectors/neo4j_db/models.py`
- `src/connectors/commons/person_merge.py`
- `tests/test_neo4j_merge_write_errors.py` (create)
- `tests/test_neo4j_repository_created_at.py` (create)

**Out of scope**:
- `src/connectors/producers/**` — do not change what the producers emit. The
  consumer must accept the value the real GitHub API supplies.
- `src/connectors/commons/person_cache.py` — plan 069 handles the Person race.
- `src/connectors/consumers/main.py` — the ack/nack logic is correct once errors
  propagate; do not change it.
- `src/common/activity_signal/models.py` — the schema stays `str`.
- Do not drop or weaken the Neo4j constraints.

## Steps

### Step 1: Add a consuming execution helper and use it everywhere in `models.py`

In `src/connectors/neo4j_db/models.py`, add near `_has_value`:

```python
def _execute(session: Session, query: str, **params: Any) -> None:
    session.run(query, **params).consume()
```

Replace **every** bare `session.run(...)` in this file with `_execute(...)`:
the single-line `session.run(query, **props)` sites and the multi-line ones
(including the loops in `replace_snapshot_interaction_relationships` and the
forward/reverse edges in `merge_relationship`). Do not change the queries.

In `src/connectors/commons/person_merge.py`, append `.consume()` to the
`DETACH DELETE` `session.run(...)` call (or import and use `_execute`).

**Verify**:
`grep -c "session.run(" src/connectors/neo4j_db/models.py` → `1` (the call
inside `_execute`). `grep -n "session.run(" src/connectors/commons/person_merge.py`
→ three calls: the two reads at lines 23 and 31 terminate in `.data()` (already
consumed — do not touch), and the bare `DETACH DELETE` at line 75 is the only
one needing `.consume()` (or routing through `_execute`).

### Step 2: Accept ISO datetimes for Repository.created_at

In `merge_repository`, change the conversion to normalize to the first ten
characters, which accepts both a full datetime and a date-only string:

```python
if _has_value(props, 'created_at'):
    set_clauses.append("r.created_at = date(substring($created_at, 0, 10))")
```

Then audit the other `date($...)` conversions in the same file and leave them
unchanged unless the audit shows a producer can pass a datetime. The audit has
already been done — the executor should confirm each of these three checks
returns no matches and then move on, not re-investigate:

- `p.hire_date` (merge_person): `PersonAttributes` has no `hire_date` field, and
  `grep -rn "hire_date=" src/connectors/producers/` returns nothing. This
  conversion is dead code — leave unchanged.
- `t.created_at` (merge_team): `TeamAttributes` has no `created_at` field and
  `build_team_signal.py` never sets one. Dead code — leave unchanged.
- `i.duedate`, `e.start_date`, `e.due_date`, `s.start_date`, `s.end_date` — the
  Jira producer truncates these to `YYYY-MM-DD` via `_date()` in
  `map_jira.py` before emitting, so they are date-only. Leave unchanged.

If any of these checks unexpectedly shows a producer passing a full datetime,
apply the same `substring(...)` normalization there and say so in your report.

**Verify**: a live Neo4j check (stack up) confirming the expression is valid.
Either substitute the real values into
`docker exec <neo4j-container> cypher-shell -u <user> -p <password>
"RETURN date(substring('2026-09-03T09:00:00+00:00', 0, 10)) AS d;"`
→ `2026-09-03`, or run the same expression through the app's own driver
(`api.settings.settings` + `neo4j.GraphDatabase.driver`), which needs no
container name or credentials.

### Step 3: Unit tests that prove errors propagate

Create `tests/test_neo4j_merge_write_errors.py` (`pytestmark = pytest.mark.unit`):

- Build a fake session whose `run(...)` returns an object with a `consume()`
  method. Make `consume()` raise a `neo4j.exceptions.ClientError` subclass
  (construct one, or raise `Neo4jError("boom")` — any exception works for this
  contract test).
- Assert `merge_repository(session, Repository(...))` **raises** rather than
  returning silently.
- Assert the same for `merge_person` and for `merge_relationship`
  (`_execute` is reached by each).
- Add one test asserting `consume()` was called exactly once on a successful
  fake run (`consume()` records the call and returns `None`).

Use the `Repository` dataclass from `connectors.neo4j_db.models`. It has **seven**
required fields with no defaults — `id`, `name`, `url`, `language`, `is_private`,
`topics`, `created_at` — so pass all of them, e.g.
`Repository(id="r1", name="my/repo", url="https://github.com/my/repo",
language="Python", is_private=False, topics=[],
created_at="2026-09-03T09:00:00+00:00")`. Also build a minimal `Relationship`
(`type`, `from_id`, `to_id`, `from_type`, `to_type`).

**Verify**: `pytest -m unit tests/test_neo4j_merge_write_errors.py -q` → 4+ pass.

### Step 4: Live Repository date test

Create `tests/test_neo4j_repository_created_at.py` with
`pytestmark = [pytest.mark.integration, pytest.mark.neo4j]`:

- Connect to Neo4j via `api.settings.settings` as in
  `tests/test_timestamp_properties.py`.
- Import `Date` explicitly — `from neo4j.time import Date` (or `import neo4j`
  and use `neo4j.time.Date`). The exemplar imports only
  `from neo4j import GraphDatabase`, which does **not** bind the name `neo4j`,
  so `neo4j.time.Date(...)` alone raises `NameError`.
- With a unique repository id (`repo-<uuid4>`), call `merge_repository` inside a
  session twice: once with `created_at="2026-09-03T09:00:00+00:00"`, once with
  `created_at="2025-01-15"`.
- Assert after each call that
  `MATCH (r:Repository {id: $id}) RETURN r.created_at AS d` equals
  `neo4j.time.Date(2026, 9, 3)` and `neo4j.time.Date(2025, 1, 15)`.
- Clean up with `DETACH DELETE` in a `finally`.

**Verify**: `pytest -m "integration and neo4j" tests/test_neo4j_repository_created_at.py -q`
→ 1 passed.

### Step 5: Prove the unit test catches the bug

Temporarily revert `_execute` to a non-consuming `session.run(...)` in
`merge_repository` only; run the new unit test and confirm it FAILS (no
exception raised). Restore `_execute`; it passes. Report both observations.

**Verify**: `grep -c "_execute(session, query" src/connectors/neo4j_db/models.py`
→ greater than 0 and the unit tests pass.

## Test plan

- `tests/test_neo4j_merge_write_errors.py` — propagation contract for the
  consumed-result helper (unit, no DB).
- `tests/test_neo4j_repository_created_at.py` — the real parse fix against a
  live Neo4j (integration + neo4j).
- Existing suite must stay green; consuming results must not break any caller.

## Done criteria

- [x] `grep -c "session.run(" src/connectors/neo4j_db/models.py` returns `1`
- [x] `merge_repository` uses `date(substring($created_at, 0, 10))`
- [ ] `pytest -m unit tests -q` exits 0 with the same or a higher passed count
      — not met as written: 2945 passed / 2 skipped / **1 failed**. The lone
      failure is `tests/test_person_cache.py::test_conflict_adopts_the_winning_email_owner`,
      which does not exist at `HEAD` and belongs to the unrelated plan-069 WIP
      (its source `person_cache.py` is unmodified, so the new test runs ahead of
      its implementation). It mocks `person_cache.merge_person`, so nothing this
      plan changed is on its path. Left unticked until 069 lands; no regression
      from this change.
- [x] `pytest -m "integration and neo4j" tests/test_neo4j_repository_created_at.py -q`
      passes with the stack up
- [x] The unit test fails when the consume is reverted (non-vacuousness confirmed)
- [x] `mypy src/` exits 0; `pylint src --score=y` ≥ 10.0;
      `bandit -c .bandit.yml -r src/ -lll` exits 0
- [x] No file outside the in-scope list is modified
- [ ] `plans/README.md` status row updated

## Execution record

### Step 1 — consuming `_execute` helper (2026-12-04)

- `src/connectors/neo4j_db/models.py`: added `_execute(session, query, **params)`
  next to `_has_value`; routed all 21 write sites through it.
- `src/connectors/commons/person_merge.py`: appended `.consume()` to the
  `DETACH DELETE` call (the two reads already consume via `.data()`).

Evidence:

| Check | Command | Result |
|---|---|---|
| Helper is the only raw call | `grep -c "session.run(" src/connectors/neo4j_db/models.py` | `1` (line 35, inside `_execute`) |
| Call sites routed | `grep -c "_execute(" src/connectors/neo4j_db/models.py` | `22` = 1 definition + 21 call sites |
| Reads untouched | `grep -n -A3 "session.run(" src/connectors/commons/person_merge.py` | lines 23/31 end `.data()`; line 75 now `.consume()` |
| Compiles | `python -m py_compile` on both files | OK |
| Types | `mypy` on both files | Success, no issues |
| Lint | `pylint src/connectors/neo4j_db/models.py --score=y` | 10.00/10 |
| Regression | `pytest -m unit tests/test_neo4j_sink_confluence.py tests/test_neo4j_sink_resolution.py tests/test_neo4j_node_base.py -q` | 47 passed |

`tests/test_person_cache.py` is excluded from this step's regression run: it is
modified in the working tree by unrelated plan-069 work, so its result would not
be attributable to this change.

### Step 2 — ISO datetime normalization (2026-12-04)

- `src/connectors/neo4j_db/models.py` (`merge_repository`): `date($created_at)`
  → `date(substring($created_at, 0, 10))`.

Audit (the three checks below each returned no matches, so no other `date($...)`
conversion needed the same treatment):

| Check | Command | Result |
|---|---|---|
| `hire_date` producer | `grep -rn "hire_date=" src/connectors/producers/` | no matches — dead code |
| `hire_date` schema | `grep -n "hire_date" src/common/activity_signal/models.py` | no matches — field absent |
| Team `created_at` | `grep -n "created_at=" .../build_team_signal.py` | no matches — field absent |
| Jira dates | `_date()` in `map_jira.py:144-147` returns `value[:10]` | already date-only |

Evidence — live Neo4j round-trip through the app driver with a throwaway repo id
(`Repository` built with all seven required fields, cleaned up in `finally`):

| Input `created_at` | Stored `r.created_at` |
|---|---|
| `2026-09-03T09:00:00+00:00` (real GitHub shape) | `Date(2026, 9, 3)` |
| `2025-01-15` | `Date(2025, 1, 15)` |

- Pre-fix expression still fails, confirming the bug was real:
  `date('2026-09-03T09:00:00+00:00')` → `CypherSyntaxError ... Text cannot be parsed to a Date`.
- `mypy` on both files → Success; `pylint models.py` → 10.00/10;
  targeted unit regression → 47 passed.

### Step 3 — unit contract test (2026-12-04)

- Created `tests/test_neo4j_merge_write_errors.py` (`pytestmark = pytest.mark.unit`).
- Fake `Result` objects (`_ConsumeRaises`, `_ConsumeRecords`) rather than bare
  `MagicMock`, so an unconsumed result genuinely fails instead of passing
  silently: a `MagicMock` would auto-create a no-op `.consume()`.
- `Repository` built with all seven required fields; minimal `Relationship`.

| Test | Asserts |
|---|---|
| `test_merge_repository_propagates_consume_error` | `merge_repository` raises `Neo4jError` |
| `test_merge_person_propagates_consume_error` | `merge_person` raises `Neo4jError` |
| `test_merge_relationship_propagates_consume_error` | `merge_relationship` raises `Neo4jError` |
| `test_merge_repository_consumes_the_result_exactly_once` | one `run`, one `consume()` |

Evidence: `pytest -m unit tests/test_neo4j_merge_write_errors.py -q` → **4 passed**.

### Step 4 — live Repository date test (2026-12-04)

- Created `tests/test_neo4j_repository_created_at.py`
  (`pytestmark = [integration, neo4j]`), modelled on
  `tests/test_timestamp_properties.py`'s driver fixture (skips if Neo4j is down).
- Imports `Date` from `neo4j.time` (not `neo4j.time.Date` — the exemplar never
  binds the `neo4j` name).
- Unique id `github::Repository::plan070-<uuid4>`; merged twice in one session
  (full ISO datetime, then date-only), asserting the stored value after each;
  `DETACH DELETE` cleanup in `finally`.

Evidence:

| Check | Result |
|---|---|
| `pytest -m "integration and neo4j" tests/test_neo4j_repository_created_at.py -q` | **1 passed** |
| Non-vacuity: temporarily reverted to `date($created_at)` and re-ran | **1 failed** (`GqlError … data exception`), then restored |
| Cleanup | 0 `plan070` nodes left in Neo4j after the run |

### Step 5 — non-vacuity of the unit test (2026-12-04)

Temporarily reverted `merge_repository`'s call to a non-consuming
`session.run(query, **props)` (that one call site only) and re-ran the unit
file:

```
FAILED test_merge_repository_propagates_consume_error
       E  Failed: DID NOT RAISE Neo4jError
FAILED test_merge_repository_consumes_the_result_exactly_once
       E  assert 0 == 1
```

Both `merge_repository` tests fail; the `merge_person` / `merge_relationship`
tests keep passing (they still go through `_execute`). Restored `_execute`:
unit file back to **4 passed**; `grep -c "_execute(session, query, \*\*props)"`
→ 14; no `TEMP` marker left; `grep -c "session.run("` → 1.

### Final gate (2026-12-04)

| Gate | Command | Result |
|---|---|---|
| Types | `mypy src/` | Success, 375 files |
| Lint | `pylint src --score=y` | 10.00/10 |
| Security | `bandit -c .bandit.yml -r src/ -lll` | exit 0 (severity High 0) |
| Unit suite | `pytest -m unit tests -q` | 2945 passed, 2 skipped, 1 failed — failure is pre-existing plan-069 WIP, see Done criteria |
| Integration | `pytest -m "integration and neo4j" tests/test_neo4j_repository_created_at.py -q` | 1 passed |

Files changed (all in scope): `src/connectors/neo4j_db/models.py`,
`src/connectors/commons/person_merge.py`, plus new
`tests/test_neo4j_merge_write_errors.py` and
`tests/test_neo4j_repository_created_at.py`.

## STOP conditions

Stop and report if:

- `substring($created_at, 0, 10)` is rejected by the running Neo4j version.
- Some `session.run(...)` in `models.py` relies on lazy execution (e.g. the
  result is used later) — the plan assumes all are fire-and-forget.
- Consuming results makes an existing unit test fail in a way that indicates a
  caller expected the error to be swallowed; report the test and the caller.
- The fix appears to require touching a producer or the ActivitySignal schema.
- Two attempts at a failing verification do not converge.

## Maintenance notes

- Any future `session.run` added to `models.py` must go through `_execute`, or
  the same silent-ack failure returns. A reviewer should reject bare calls.
- `substring(..., 0, 10)` assumes an ISO-8601 date prefix. If a producer ever
  emits a human-formatted date, this will now fail loudly — which is the point;
  fix the producer rather than loosening the sink.
- The consumer's DLQ check becomes trustworthy only after this lands: before,
  runtime Neo4j errors were acked. Do not treat an empty DLQ as proof of a
  clean run until this plan is done.