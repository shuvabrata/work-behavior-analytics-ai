# Plan 020: Stop the integration suite leaking `command_status` rows

> **Executor instructions**: Follow this plan step by step. Run every
> verification command and confirm the expected result before moving to the
> next step. If anything in the "STOP conditions" section occurs, stop and
> report — do not improvise. Gate 3 deletes rows from the live database and
> needs explicit approval before you run it. When done, update the status row
> for this plan in `plans/README.md` — unless a reviewer dispatched you and
> told you they maintain the index.

> **Drift check (run first)**: `git diff --stat e74d084a..HEAD -- tests/producers/test_daemon_integration.py tests/producers/conftest.py`
> If either file changed since this plan was written, compare the cited code
> against the live tree before proceeding; on a mismatch, treat it as a STOP
> condition. Locate every symbol by name, never by the line numbers quoted here.

## Status

- **Priority**: P2 (raised from P3 on 2026-12-01 — the leak now fails the integration suite, see below)
- **Effort**: S
- **Risk**: LOW
- **Depends on**: none
- **Category**: tests
- **Planned at**: commit `e74d084a`, 2026-12-01 (refreshed; originally written against `34d4bea3`)

## Why this matters

The integration suite's cleanup is written to delete exactly the `command_status`
rows it creates, but the delete cannot connect and its failure is swallowed.
Every run therefore leaks rows. Measured on 2026-12-01, one
`pytest -m "integration and server" tests/producers/test_daemon_integration.py -q`
moved the table from **812 to 815 rows** (2 `accepted`, 1 `completed`).

Since plan 019 landed (commit `e74d084a`), the leaked `accepted` rows are no
longer merely cosmetic. Plan 019's duplicate-scan 409 refuses a scan POST while
any scan for the same target is `pending`/`accepted`/`running`. The finalizer that
would delete each test's row runs **between** tests, so when it silently fails,
one test's `accepted` row is still in flight when the next test POSTs a scan for
the same target — and that POST is rejected. **The suite currently fails: 5 of the
8 `TestScanEndToEnd` tests error on `assert 409 == 201`.** The leak and the 409
are coupled; fixing the cleanup is what makes the integration suite pass again.

The 242 `accepted` rows this plan was originally written against have since been
cleared by hand (the table now holds 0 `accepted` rows), so the residue purge
(Gate 3) is no longer needed. The leak itself is unchanged and still live. The
fix is small and confined to `tests/`.

## Current state

**The suite that leaks.** `tests/producers/test_daemon_integration.py`,
class `TestScanEndToEnd` (declared near the class docstring reading "Full flow:
API POST → RabbitMQ → daemon → child → status completed"). Its autouse fixture
`ensure_topology` appends every command id it creates to
`self._created_command_ids`; eight tests append. Its finalizer `_cleanup` is
supposed to delete those rows.

**Why the delete silently does nothing.** `_cleanup` builds its session from the
application's session factory:

```python
async def _clean_db() -> None:
    from api.db.session import ASYNC_SESSION_LOCAL, engine
    ...
    async with ASYNC_SESSION_LOCAL() as session:
        await session.execute(
            sqlalchemy.delete(CommandStatus).where(
                CommandStatus.command_id.in_(command_ids)
            )
        )
        await session.commit()
try:
    asyncio.run(_clean_db())
except Exception:  # pylint: disable=broad-except
    pass  # Best-effort cleanup
```

`ASYNC_SESSION_LOCAL` is bound to an engine built from `settings.DATABASE_URL`
(`src/api/db/session.py`), whose host is the **compose service name** `postgres`.
These tests are `server`-marked and run **from the host** (see `CLAUDE.md`:
`pytest -m "integration and server" tests -q`, against `https://localhost`). The
host has no `postgres` DNS entry, so the connection raises, and the bare
`except Exception: … pass` discards it. Verified on this machine:

- `settings.DATABASE_URL` → host `postgres:5432`.
- `socket.gethostbyname("postgres")` from the host → `[Errno -2] Name or service
  not known`; `getent hosts postgres` → exit 2.
- The host **can** reach the database on `127.0.0.1:5432` — `docker-compose.yml`
  publishes postgres as `5432:5432`.

**Verified non-issue, so you do not go hunting.** `_purge_control_queues_sync()`
in the same cleanup uses `settings.RABBITMQ_URL`, whose host is `localhost`;
that resolves from the host (`127.0.0.1:5672`) and works. Only the DB path is
broken.

**The residue, as measured on 2026-12-01.** The table holds **812 rows total, 0 of
them `accepted`** (`completed` 631, `failed` 157, `cancelled` 24). The 242
`accepted` rows this plan originally cited have been cleared by hand, so the
one-time purge (Gate 3) is **no longer applicable** — do not run it. The payload
`{"since": "2026-06-01", "force_full": true}` still appears in the source only in
this test file's `test_message_with_parameters` and `test_scan_command_with_parameters`.

**The leak is live and reproduces on demand.** A single run of
`pytest -m "integration and server" tests/producers/test_daemon_integration.py -q`
on 2026-12-01 took the table from 812 → 815 rows (2 `accepted`, 1 `completed`),
confirming the broken cleanup still leaks. The same run **failed 5 of its 8
`TestScanEndToEnd` tests** with `assert 409 == 201`: plan 019's duplicate-scan 409
sees the previous test's leaked `accepted` row still in flight and rejects the
next scan POST. So this plan is now a prerequisite for the integration suite
being green at all, not just for a tidy table.

## Commands you will need

Activate the virtualenv first (`source .venv/bin/activate`). The stack must be
up for the integration runs (`docker compose up -d`).

| Purpose | Command | Expected on success |
|---|---|---|
| Unit tests (targeted) | `pytest -m unit tests/producers/test_daemon_integration.py -q` | all pass (the file has no `unit`-marked tests today; the new part-C test is the first) |
| Full unit suite | `pytest -q -m unit tests --cov=src` | exit 0 |
| Typecheck (CI gate) | `mypy src/` | exit 0, no errors — **do not run `mypy tests/`**; that file has 19 pre-existing errors and CI does not gate on it |
| Lint (CI gate) | `pylint src --score=y` | score ≥ 10.0 — **do not lint the test file**; `.pylintrc`'s `ignore-patterns=^test_` skips it entirely, so linting it is a no-op |
| Residue count (before/after) | `docker compose exec -T postgres psql -U postgres -d postgres -c "select status, count(*) from command_status group by 1 order by 2 desc;"` | see Gates |
| Integration suite | `pytest -m "integration and server" tests/producers/test_daemon_integration.py -q` | suite runs, row count returned to its prior value afterwards |

## Scope

**In scope**:

- `tests/producers/test_daemon_integration.py`
- `tests/producers/conftest.py` (only if a shared helper belongs there)
- `plans/README.md` (this plan's status row only)

**Out of scope** (do NOT touch):

- Any file under `src/`. The application's DB configuration is correct for the
  containers; only the **test process** needs a host-resolvable URL.
- `src/api/settings.py` / `api.settings` — do not change `DATABASE_URL`'s
  meaning, and do not add application-level configuration for a test concern.
- The `accepted` rows' app-side handling. That is plan 019's subject; do not
  change scan status semantics here.
- Any migration or schema change.

## Implementation

### A. Give the cleanup a host-reachable database URL

In `tests/producers/test_daemon_integration.py`, the cleanup must not dial
`settings.DATABASE_URL` verbatim. Add a small helper next to `_cleanup` and use it
there:

1. Read `TEST_DATABASE_URL` from the environment when set; otherwise fall back to
   `settings.DATABASE_URL`.
2. If the URL's host does not resolve from the test process
   (`socket.gethostbyname`), rewrite host to `127.0.0.1` and port to the
   published Postgres port (default `5432`). Use SQLAlchemy's
   `make_url` / `url.set(...)` so credentials and the `postgresql+asyncpg`
   scheme survive untouched; never hand-format the URL.
3. Build a **local** `create_async_engine` for that URL inside `_clean_db`, use
   it for the delete, and `dispose()` it — do not reuse
   `api.db.session`'s engine, which is bound to the wrong host.

Document the helper's purpose in one line: the tests run from the host, the
compose service name is not resolvable there, so the cleanup dials the published
port.

### B. Make a broken cleanup visible

Replace the bare `pass` in `_cleanup`'s `except Exception:` with a log line that
names the exception (`common.logger.logger` is already the repo's logger; import
it at module level if it is not already imported). Keep the run green — cleanup
failure must not fail the suite — but it must not be silent either.

### C. Leave the row-count invariant checkable

Add a test (or a helper the tests call) asserting that the URL the cleanup would
use resolves from the test process, so a future change to `DATABASE_URL`'s
container hostname fails a unit test rather than silently reopening the leak.

## Gates

Gates are review points, not work boundaries. Do not advance past one without an
explicit go.

**Gate 1 — the helper and the logging (after A, B and C).**
`pytest -m unit tests/producers/test_daemon_integration.py -q` green, plus the new
unit test proving the cleanup URL resolves from the host while
`settings.DATABASE_URL` itself does not. This gate is command-verifiable; no
browser needed.

**Gate 2 — the leak is actually closed (manual; the stack and a live DB).**
1. Record the baseline: `select status, count(*) from command_status group by 1`.
   On 2026-12-01 this was 812 total, 0 `accepted`.
2. Run `pytest -m "integration and server" tests/producers/test_daemon_integration.py -q`
   and confirm the suite passes. **Before this plan's fix, 5 of 8 tests fail with
   `assert 409 == 201`** (plan 019's 409 tripping over the previous test's leaked
   `accepted` row); after the fix they must all pass. Treat a still-failing
   `409 == 201` as evidence the cleanup did not run, not as an unrelated flake.
3. Re-run the same count query and confirm the total is **unchanged** (the suite's
   own rows were deleted). A count that grows means the fix did not take effect —
   STOP and report with both numbers.
4. Repeat once more to confirm it is stable across runs.

**Gate 3 — purge the existing residue: NOT APPLICABLE as of 2026-12-01.**
The 242 `accepted` rows this gate was written for have already been cleared; the
table holds 0 `accepted` rows. **Do not run a delete.** If, at execution time, the
count from Gate 2 step 1 shows `accepted` rows again, take this gate only on an
explicit go:
1. `SELECT` the candidates and show the count before deleting anything:
   `select count(*) from command_status where status='accepted' and created_at < <the date the fix landed>;`
2. Delete that same predicate, in `command_status` only. No other table.
3. Re-run the count and confirm the `accepted` count is now 0 (or only rows
   created after the fix). Show the before/after counts in the gate report.

## Done criteria

ALL must hold:

- [ ] `pytest -q -m unit tests` exits 0, including the new cleanup-URL test.
- [ ] `pytest -m "integration and server" tests/producers/test_daemon_integration.py -q`
      passes all 8 `TestScanEndToEnd` tests (it fails 5 of 8 before this fix), and
      two consecutive runs leave the `command_status` row count unchanged
      (Gate 2), with both counts recorded.
- [ ] Gate 3 is recorded as not applicable (0 `accepted` rows) unless the count
      shows otherwise.
- [ ] `git status --short` shows no file under `src/` modified.
- [ ] The cleanup's failure path logs the exception rather than discarding it —
      `grep -n "Best-effort cleanup" tests/producers/test_daemon_integration.py`
      shows a log line, not a bare `pass`.
- [ ] `plans/README.md` has this plan's status row.

## STOP conditions

Stop and report back (do not improvise) if:

- The cleanup's DSN cannot be made host-reachable without changing a `src/` file,
  or without altering `DATABASE_URL`'s meaning for the containers.
- The Postgres port is not published to the host in this environment, so no
  host-side connection is possible at all — the fix then needs a different
  mechanism (e.g. running the delete inside the `api` container), which is a
  design decision.
- The integration suite leaves rows behind even after the fix, or fails for a
  reason unrelated to cleanup.
- The residue query in Gate 3 matches rows that are **not** test residue (for
  example rows whose `parameters` look like an operator's UI press) — do not
  delete anything; show the rows and stop.

## Maintenance notes

- **What future changes interact with this.** Anything that changes
  `DATABASE_URL`'s host (a new compose service name, a `.env` switch to
  `localhost`) interacts with the URL rewrite. The new unit test in part C is the
  guard; keep it.
- **What a reviewer should scrutinise.** That the rewrite touches only the test
  process, that the scheme and credentials survive (`postgresql+asyncpg`), that
  Gate 3's predicate is `command_status`-only, and that the failure path logs
  without failing the suite.
- **Related.** `plans/019-prevent-duplicate-connector-scans.md` — independent of
  this plan, but the stale rows this leaks are why 019's duplicate-scan 409
  refuses Run Scan on a dev box. Land either order.
