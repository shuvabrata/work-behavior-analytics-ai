# Plan 019: Stop accidental duplicate connector scans

> **Executor instructions**: Follow this plan step by step. Run every
> verification command and confirm the expected result before moving to the
> next step. If anything in the "STOP conditions" section occurs, stop and
> report — do not improvise. When done, update the status row for this plan
> in `plans/README.md` — unless a reviewer dispatched you and told you they
> maintain the index.

> **Drift check (run first)**: `git diff --stat 34d4bea3..HEAD -- src/api/api/commands/v1/service.py src/api/api/commands/v1/router.py src/api/scheduler.py src/connectors/producers/daemon_common.py src/ui/pages/connectors/layout.py src/ui/pages/connectors/callbacks.py tests/test_commands_api.py tests/test_scheduler.py tests/producers/test_daemon_common.py tests/test_connectors_scan_ui.py docs/design/scan-scheduler-design.md`
> If any in-scope file changed since this plan was written, compare the
> cited code against the live tree before proceeding; on a mismatch, treat it
> as a STOP condition. Locate every symbol by name, never by the line numbers
> quoted here.

## Status

- **Priority**: P2
- **Effort**: S
- **Risk**: LOW
- **Depends on**: none
- **Category**: bug
- **Planned at**: commit `34d4bea3`, 2026-11-30

PLANNED — nothing implemented. Decisions were settled in an interview; the
alternatives and why they lost are recorded so they are not re-litigated.

Scope was deliberately cut after the first draft: the escape hatch the interview
specified (a force-clear API with its own UI) was roughly half the plan and
bought machinery disproportionate to the risk. See **Considered and rejected**.

## Why this matters

One press of **Run Scan** on a connector detail page occasionally produces two
scan rows and two running child processes. It is intermittent, so it survives
casual testing. On 2026-11-29 and 2026-11-30 it happened twice to the same
operator, who had to notice the duplicate and cancel one by hand.

The duplication is not corrupting — the Neo4j sink is idempotent (`MERGE` plus
additive `SET`, `src/connectors/neo4j_db/models.py`) — but two children read the
same sync cursor and re-process the same window
(`src/connectors/producers/github/main.py`), so it doubles GitHub API calls
against the rate limit and re-publishes the same signals.

## What the evidence established

Verified independently, not carried over from the earlier analysis:

- **Four rows in `command_status`, two per incident.** All `command_type=scan`,
  `target=github-producer`, `parameters={}`. Created 1.10s apart (11-29) and
  1.77s apart (11-30). All four reached `started_at`, so both members of each
  pair were genuinely dispatched and both children ran.
- **One UI code path creates a scan command**: `handle_run_scan`
  (`src/ui/pages/connectors/callbacks.py`). It is registered **exactly once** in
  `app.callback_map`, so it is not a double registration.
- **The callback cannot retrigger itself.** The rendered GitHub detail layout
  contains exactly one Run Scan button, and none of `handle_run_scan`'s three
  outputs is an ancestor of it.
- **No transport retry.** Each POST returned 200 in 49/107 ms and each carried a
  distinct `command_id`; a retried request replays the same body.
- **Not the scheduler.** Both requests were authenticated as `app-admin`; the
  scheduler fires in-process and logs `Scheduler firing scan`.
- **The UI log carries no callback names** (zero occurrences of
  `handle_run_scan` in `logs/ui/`). Attributing a POST to a callback is
  inference from the API timestamps, and should be described that way.

So the evidence proves two separate browser press events 1.1–1.8s apart. That gap
is far too long for a mouse double-click (<0.5s) and inconsistent between
incidents, so it is not a fixed programmatic double-fire either. The evidence
cannot tell us whether the second press was deliberate — which is why the fix
guards the press rather than trying to explain it.

The most plausible cause of the second press is that **nothing changes at the
point of the click**: the button does not move or disable, and the new row reads
"Pending"/"Accepted" rather than something that reads as *started*. Removing that
feedback gap is part of the fix, not a nicety.

## Adjacent defects this analysis surfaced

All three are fixed here because the chosen design depends on them.

1. **An in-flight scan can fall out of the Recent Actions panel.** The panel
   shows the newest `RECENT_ACTIONS_LIMIT` rows (default **5**,
   `src/domain/settings.py`) for a target, across *all* command types, ordered
   `created_at DESC` — so a long-running scan drops off the list, and with it its
   Cancel button. It is easy to push out: every Cancel press and every test
   creates its own row for the same target, so an operator repeatedly trying to
   clear a stuck scan actively hides it. Pre-existing, but decision 4 makes the
   panel the escape hatch's only affordance, so it becomes load-bearing.
2. **Cancelling a queued scan is a lie.** If the scan envelope is still in
   RabbitMQ, `_cancel_scan` finds no PID, marks the row `failed`, and returns —
   the message is consumed later and the scan runs anyway. The child then
   PATCHes `failed → running` and gets a 422, so a scan executes while its row
   says `failed`.
3. **The scheduler overlaps a manual scan.** `_get_due_connectors` anchors on
   `MAX(created_at)` regardless of status (`src/api/scheduler.py`), so it will
   fire a scan on top of one already running.

## The design (settled in the interview)

**1. Two layers, neither state-based.** A UI lockout prevents the accidental
second press; an API invariant covers everything else. Run Scan is deliberately
**not** disabled as a function of scan state — a state-derived disable can strand
the UI.

**2. The 409 keys on `(target, command_type='scan')`.** In-flight means
`accepted` or `running`. `pending` is included in the predicate as a cheap guard
against a future writer, but no committed row is ever `pending`:
`create_and_publish_command` sets `accepted` or `failed` before its single
`commit()`, so `pending` exists only inside that transaction. `parameters` is
**not** part of the key: for scans it is inert
(`run_scan(parameters=...)` is annotated `# pylint: disable=unused-argument`),
and including it would actively break the check — the scheduler sends `None`
while the UI sends `{}`, so the scheduler-overlap case (defect 3) would slip
through. `test` commands use a separate daemon pool, so they must not block a
scan; hence the `command_type` in the key.

**3. The 409 body is a minimal structured detail: `{"error": "scan_in_flight",
"message": ...}`.** The discriminator matters — `ApiError.detail_error` exists as
"the short discriminator a caller switches on", and `_describe` already parses
this exact shape (`src/ui/api_client.py`). The scan fields the earlier draft
carried (`command_id`, `status`, `started_at`) are dropped: the alert does not
need to name the blocking scan, because the list merge (decision 4) keeps that
scan visible in the panel the alert opens, and Cancel already renders for it.

**4. The Recent Actions list always includes in-flight rows, within a bound.**
The panel is the escape hatch's only affordance, so a stuck scan that falls out
of it is unreachable — and the row is easy to push out, because every Cancel
press and every test creates its own row for the same target (defect 1).
`list_commands` therefore additionally returns the newest non-terminal rows for
the target, whenever no explicit `status` filter is supplied. That is also the
correct semantics for a panel whose job is to show what is happening, and it
fixes the pre-existing gap where a running scan scrolled out of view was already
uncancellable. The addition is **capped at `limit`** so the panel stays bounded
whatever the table holds. The daemon's startup reconciliation passes an explicit
`status=running`, so it is unaffected; `total` is read by no caller.

**5. The daemon refuses to spawn a scan whose row is already terminal.** Without
this, cancelling a queued scan stays a lie (defect 2) — the row clears while the
queued message still spawns a child.

**6. The lockout is a one-shot 5s `dcc.Interval`, and the disabled button is the
guard.** A disabled `dbc.Button` cannot fire `n_clicks`, so the lockout *is* the
prevention — no store, no clientside, no dependency on the collapse poll. It
clears itself at 5s, so there is no disabled state to strand. Re-enabling from the
existing 5s poll was rejected because that poll stops when Recent Actions is
collapsed, which would leave the button disabled indefinitely.

**7. The check lives in `create_and_publish_command`.** `src/api/scheduler.py`
calls that function directly, so the scheduler inherits the protection — closing
defect 3 for the cost of one `except` clause. The scheduler's broad
`except Exception` logs at ERROR with a traceback, so the skip needs its own
branch or every tick during a manual scan would read as a scheduler failure.

**8. The read-then-write race window is accepted, not engineered away.** Two
requests landing in the same millisecond could both pass the check and both
insert. Reaching it needs two near-simultaneous requests, and the outcome is the
same idempotent-but-wasteful duplicate we already tolerate.

**9. The lockout duration is a named module constant.** It is a UI debounce, not
an operational knob — unlike `CONNECTOR_SCAN_POLL_INTERVAL`, which genuinely
trades freshness against load. No migration, no settings-model field, no Settings
UI entry. 5s is a judgement, not a derived value: it covers the observed 1.1–1.8s
gaps with margin, and being a constant it is cheap to revise.

**10. Optional, and the one separable item: a cancelled queued scan should read
"Cancelled", not "Failed".** Today `_cancel_scan`'s orphaned-scan paths route
through `_finalize_if_active`, which hardcodes `status="failed"` — so a deliberate
cancel of a not-yet-started scan lands as a red "Failed — Scan process not found —
orphaned" row, and `load_recent_scans` auto-expands the panel on a `failed` row as
if an error had occurred. Fixing the label needs an optional `terminal_status`
parameter on `_finalize_if_active` (defaulting to `"failed"`, so the SIGCHLD,
startup-orphan and shutdown callers are untouched) passed as `"cancelled"` from
**both** of `_cancel_scan`'s orphaned-scan call sites — the no-PID branch and the
`ProcessLookupError` branch, since both are cancel-initiated. No transition-table
change is needed: a not-yet-started scan is `accepted`, and `accepted → cancelled`
is already legal. **Dropping this item costs only the label** — the escape hatch
still works — so the operator may choose to skip it rather than pay for
cosmetics.

## Considered and rejected

- **A force-clear API (`POST /api/v1/commands/force-clear`) with a confirm
  dialog and a button surfaced from the 409 alert.** The first draft specified
  this and it was roughly half the plan: a new endpoint, two models, an
  authz-matrix entry, a `cancel_all` parameter with a daemon reaping branch, a
  `ConfirmDialog`, and two more UI callbacks. It is strictly more capable than
  the chosen escape hatch — it clears *every* in-flight row for a connector in
  one action, and it does the table cleanup API-side, so it works even when the
  daemon is down. Rejected because the operator's stated goal is only to stop an
  *accidental* double press, and the risk it covers (a permanently blocked
  button) is rare and coincides with the connector already being unusable. The
  existing Cancel button covers the same requirement with no code change; its
  one limitation is that Cancel is a command too, so it needs the daemon alive
  (see Residual gaps).
- **Showing Cancel on `pending` rows as the escape hatch.** Rejected on
  verification: `pending` is never committed (see decision 2), so the change
  would be dead code whose test passes regardless, and it cannot be exercised.
- **Disabling Run Scan from scan state.** Rejected: the states that would strand
  the button are exactly the ones with no clear path, and the goal is only the
  accidental press.
- **Keying the 409 on scan `parameters`.** Rejected: the parameters are inert for
  scans, and keying on them would break the check, since the scheduler sends
  `None` and the UI sends `{}`.
- **Race-proofing the 409 with a partial unique index** on `(target,
  command_type) WHERE status IN (...)`. Rejected: it would also govern the
  daemon's status PATCHes, adding a failure mode to a path that cannot fail this
  way today, to prevent a millisecond-wide duplicate whose outcome is wasteful
  rather than corrupting.
- **Granting `admin` on `PATCH /api/v1/commands/{command_id}/status`** so the UI
  could clear a stuck row without the daemon. Rejected: it is the producer
  *callback* endpoint, so widening it lets an admin write any status to any
  command, including marking a running scan completed. See Residual gaps.
- **Implementing the documented-but-inert `force_full` / `since` scan
  parameters.** They are a real gap — `src/common/command_n_control/publisher.py`'s
  docstring advertises `force_full` — but nothing reads them, and making them real
  is a producer change with its own tests.
- **A new `docs/design/` document for the command-and-control vocabulary.** The
  command bus is documented only in a completed project-plan file, and no
  `docs/design/` file describes it. Creating one is a separate decision.

## Residual gaps

Known, accepted, recorded so a later reader does not read them as oversights.

- **A millisecond-wide race in the 409** (decision 8).
- **A hardware double-click against a slow API.** The lockout only prevents a
  second press once the first response has rendered the `disabled` prop, so a
  double-click inside that window (roughly the round-trip time, ~50ms when
  healthy) still produces two requests. This is the case the 409 exists for — the
  two layers are complementary, not redundant — and it is exactly the case the
  accepted race above can let through if both requests arrive together.
- **The escape hatch needs the daemon to be alive.** Cancel is a *command*, so an
  `accepted` row that the daemon has not yet consumed cannot be cleared until the
  daemon returns. This is the price of not building the API-side force-clear, and
  it is bounded: a row nobody has consumed means no scan is running, so the
  state resolves when the daemon returns (the queued scan runs, or the queued
  cancel clears it). The alternative — the `admin` grant rejected above — trades
  this for a widened callback endpoint, which is a security decision rather than
  a UI one.
- **An orphaned child after a daemon `SIGKILL`.** If the daemon is killed
  outright, its children keep running and no command can reach them; the row can
  be cleared but the process keeps running invisibly. Pre-existing, and reachable
  only via `SIGKILL`; the daemon's own `SIGTERM` handler and
  `_reconcile_startup_orphans` cover the normal paths.

## Commands you will need

Activate the virtualenv first (`source .venv/bin/activate`). Run pytest from the
repo root; `pytest.ini` supplies `PYTHONPATH`.

| Purpose | Command | Expected on success |
|---|---|---|
| API + scheduler unit tests | `pytest -m unit tests/test_commands_api.py tests/test_scheduler.py -q` | all pass |
| Daemon unit tests | `pytest -m unit tests/producers/test_daemon_common.py -q` | all pass |
| UI unit tests | `pytest -m unit tests/test_connectors_scan_ui.py -q` | all pass |
| Full unit suite | `pytest -q -m unit tests --cov=src` | exit 0 |
| Typecheck | `mypy src/` | exit 0, no errors |
| Lint | `pylint src --score=y` | score ≥ 10.0 |
| Security scan | `bandit -c .bandit.yml -r src/ -lll` | no High severity |
| Spec freshness | `git diff --stat docs/design/spec-activity-signal.md` | empty output |

## Scope

**In scope** (the only files you should modify):

- `src/api/api/commands/v1/service.py`
- `src/api/api/commands/v1/router.py`
- `src/api/scheduler.py`
- `src/connectors/producers/daemon_common.py`
- `src/ui/pages/connectors/layout.py`
- `src/ui/pages/connectors/callbacks.py`
- `tests/test_commands_api.py`
- `tests/test_scheduler.py`
- `tests/producers/test_daemon_common.py`
- `tests/test_connectors_scan_ui.py`
- `docs/design/scan-scheduler-design.md`
- `plans/README.md` (this plan's status row only)

**Out of scope** (do NOT touch, even though they look related):

- `src/ui/pages/connectors/components/scan_status.py` — the Cancel-button status
  tuple is deliberately unchanged (see **Considered and rejected**).
- `_VALID_TRANSITIONS` in `src/api/api/commands/v1/service.py` — no transition
  change is needed (decision 10).
- `src/api/db/` and Alembic — no schema change, no migration.
- `src/common/command_n_control/` — the command envelope and the
  `force_full` / `since` parameters are untouched.
- Any other `docs/design/` file, and `docs/design/rabbitmq-design.md` in
  particular (see **Docs**).
- `tests/producers/test_daemon_integration.py` — a known cleanup leak there is
  tracked separately (see **Maintenance notes**).

## Implementation

### A. API — the duplicate check and the visible list

`src/api/api/commands/v1/service.py`

- Add `ScanAlreadyInFlightError`. A dedicated type, not a `ValueError`, because
  the router and the scheduler must tell it apart from "unknown target".
- In `create_and_publish_command`, **before** `db.add(cmd)`: when
  `request.command_type == "scan"`, select the newest row matching `target`,
  `command_type == "scan"`, `status.in_(("pending", "accepted", "running"))` and
  raise if one exists. The order matters — inserting first would make the new row
  match itself.
- In `list_commands`, when `status is None` and `offset == 0`: after building the
  newest-`limit` query, additionally select the rows matching the same `target` /
  `command_type` filters whose `status` is in `("pending", "accepted", "running")`,
  **ordered `created_at` DESC and limited to `limit`**; then merge, de-dupe by
  `command_id`, and re-sort the whole list by `created_at` DESC. The returned
  list may therefore exceed `limit` but never exceeds `2 × limit`. `total` is
  read by no caller, so define it as the merged length for coherence. The
  `offset == 0` guard keeps paging from repeating in-flight rows on every page.
  Update the endpoint's docstring: a status-filtered call returns exactly that
  status, an unfiltered one returns the newest `limit` rows plus at most `limit`
  in-flight rows.

`src/api/api/commands/v1/router.py`

- In `create_command`, catch `ScanAlreadyInFlightError` **before** `ValueError`
  and raise `HTTPException(409, detail={"error": "scan_in_flight", "message":
  ...})`. No new route, so `src/api/auth/matrix.py` is untouched.

### B. Scheduler — skip instead of erroring

`src/api/scheduler.py`

- In the per-connector loop, add `except ScanAlreadyInFlightError:` before the
  broad `except Exception`, logging at INFO ("skipping, a scan is already in
  flight") and continuing. The anchor is `created_at`-based and unchanged, so the
  connector is retried on the next tick once the in-flight scan finishes.

### C. Daemon — no zombie spawns

`src/connectors/producers/daemon_common.py`

- `_spawn_scan`: at the top, GET the command's status (reuse the existing
  `_get_command_status`); if it is terminal, log and return `None` so the consume
  loop acks without spawning. Treat an unreadable status (`None`) as
  non-terminal and spawn, matching `_get_command_status`'s "unreadable means do
  not guess" convention. Non-atomic by a few milliseconds — the same tradeoff
  `_finalize_if_active` already documents and accepts.
  **Do not PATCH a status on this path.** The function's other early return — the
  max-concurrency rejection — PATCHes the row `failed`, so mirroring it here would
  rewrite a row the operator deliberately cleared, or a scan that already
  completed, back to `failed`. The point of the guard is to leave a terminal row
  alone.
- If decision 10 is taken, add an optional `terminal_status: str = "failed"`
  parameter to `_finalize_if_active` and pass `"cancelled"` from **both** of
  `_cancel_scan`'s orphaned-scan call sites — the no-PID branch and the
  `ProcessLookupError` branch. Every other caller keeps the default.

### D. UI — feedback at the click

`src/ui/pages/connectors/layout.py`

- Add `SCAN_LOCKOUT_MS = 5000` as a module constant, beside `_MONO_FONT`.
- Add `dcc.Interval(id="run-scan-lockout", interval=SCAN_LOCKOUT_MS,
  n_intervals=0, disabled=True)` beside `connector-scans-poll` in the detail
  layout. Leave `max_intervals` at its default: the interval must be able to fire
  again on a later click, and a finite cap is documented only as "number of times
  the interval will be fired", with no statement that a re-enable resets the
  counter — so a cap is a lockout that silently works once.
  Placement verified: `connector-scans-poll`, the single run-scan button and
  `connector-scans-list` all live in the **detail** layout only; the index page
  renders none of them.

`src/ui/pages/connectors/callbacks.py`

- New `lock_run_scan` callback: `Input` the run-scan buttons' `n_clicks`; outputs
  `disabled=True` for every button and `disabled=False` for `run-scan-lockout`.
  Separate from `handle_run_scan` so that function's three-slot return shape
  stays untouched. `prevent_initial_call=True`.
  **The lock is unconditional, and that is a deliberate trade.** A callback driven
  by `n_clicks` cannot know whether the POST it races succeeded, so a press that
  ends in a 409 also locks the button for 5s. Acceptable: the lockout self-clears,
  and the escape hatch is a different control in the expanded list.
- New `release_run_scan_lock` callback: `Input("run-scan-lockout",
  "n_intervals")`; outputs `disabled=False` for the buttons and `disabled=True`
  for the interval. `prevent_initial_call=True`, so the initial `n_intervals=0`
  does not fire a spurious release. This is the definitive reset: no API call, and
  it cannot fail.
- The two callbacks write the same two outputs as each other, so those outputs
  need `allow_duplicate=True`, following the existing pattern in this file.
- `handle_run_scan`: add a branch **before** the generic `ApiError` branch for
  `exc.status_code == 409 and exc.detail_error == "scan_in_flight"`, rendering a
  persistent danger alert carrying the API's message. It must also return `True`
  for `recent-actions-collapse.is_open`, which this callback already outputs —
  that is what makes the blocking scan visible together with its Cancel button.

## Gates

Gates are review points, not work boundaries. Do not advance past one without an
explicit go.

**Gate 1 — API invariant, visible list, and scheduler (after A and B).**
`pytest -m unit tests/test_commands_api.py tests/test_scheduler.py -q` green,
after the existing tests listed under **Tests → Existing tests this breaks** are
updated. Must include: a new test proving a second `scan` for the same target is
rejected while in-flight; a new test proving a `cancel` or `test` command for the
same target is **not** rejected; a new test proving an unfiltered `list_commands`
returns a non-terminal row that sits **outside** the newest `limit` (create
`limit` newer terminal rows for the target, then assert the older in-flight row
is still present) while a `status`-filtered call returns only that status; a new
test proving the merge is **bounded** (create more than `limit` in-flight rows
and assert the returned length is `≤ 2 × limit`); and a scheduler test asserting
the in-flight skip logs at INFO and inserts **no** row. Re-check test counts live
rather than trusting any number written here.

**Gate 2 — daemon (after C).** `pytest -m unit
tests/producers/test_daemon_common.py -q` green, plus a new test asserting
`_spawn_scan` does not spawn when the row is terminal **and does not PATCH it**,
and that an unreadable status still spawns. Note the `tests/producers/conftest.py`
autouse fixture stubs `_get_command_status` to return `None`; the terminal-case
test must patch it explicitly. If decision 10 is taken, add a test asserting
`_cancel_scan` clears a queued scan as `cancelled`, from both orphaned-scan call
sites, with the existing "Cancel without cancel_command_id should PATCH failed"
case still passing.

**Gate 3 — UI (after D).** `pytest -m unit tests/test_connectors_scan_ui.py -q`
green, covering: the lockout callback disables the button and enables the
interval; the release callback reverses both; the 409 branch returns the alert
and opens the panel. Then a browser pass on a spare host port, in this order:

1. Press Run Scan once and confirm the button greys out and returns at 5s.
2. Press again inside the window and confirm only one POST reaches the API.
3. Press again after the window with the scan still running, confirm the 409
   alert appears and the panel opens.
4. **Then push the running scan off the newest `RECENT_ACTIONS_LIMIT` rows** —
   fire at least five test or cancel commands for the same connector — and
   confirm the running scan is **still listed** with its Cancel button, and that
   Cancel clears it so Run Scan works again. This step is what makes decision 4
   verifiable; without it the earlier steps pass even when the row has scrolled
   out of view, because in a fresh test the running scan is the newest row.

**This gate must confirm the plan's one unverified assumption first**: that
`dbc.Button` renders a real `disabled` attribute so the browser suppresses the
click event entirely. It is standard behaviour, and this app already leans on it —
`toggle_sending_state` (`src/ui/pages/chat.py`) disables `send-button` while a
request is in flight, which would double-send if a disabled button still emitted
`n_clicks`. But the whole lockout rests on it, so if a disabled button did still
fire, the design needs the store-based guard instead. **Stop and report rather
than improvising that guard.**

**Gate 4 — CI.** The four gates in `.github/workflows/pr_checks.yml`:
`pytest -q -m unit tests --cov=src`, `mypy src/`, `pylint src` (score must stay
≥ 10.0), `bandit -c .bandit.yml -r src/ -lll`. The spec-freshness check is
unaffected: no `ActivitySignal` model changes, so
`docs/design/spec-activity-signal.md` must come back byte-identical.

## Tests

| Area | File |
|---|---|
| 409 rejection, bounded list merge | `tests/test_commands_api.py` |
| scheduler skip | `tests/test_scheduler.py` |
| pre-spawn guard, cancel-of-queued label (if decision 10) | `tests/producers/test_daemon_common.py` |
| lockout callbacks, 409 alert | `tests/test_connectors_scan_ui.py` |

Every new test needs its marker (`@pytest.mark.unit` or a module-level
`pytestmark`), or `pytest -m unit` silently skips it. `tests/test_connectors_scan_ui.py`
already has the harness these need: `pytestmark = pytest.mark.unit` and classes
that patch `ui.pages.connectors.callbacks.callback_context` and drive the real
callback.

### Existing tests this breaks

Two of this plan's edits change behaviour that current tests pin down. Update
them in the same change; Gate 1 is green only afterwards.

- `tests/test_commands_api.py` — the 409's SELECT is a new `db.execute` call in
  `create_and_publish_command`, and `mock_db` returns a truthy `MagicMock` for it
  by default, so the check raises. Three tests must be taught to return "no
  in-flight row" (set the result's `scalar_one_or_none()` to `None`):
  `test_wildcard_target_accepted`, `test_publish_success_sets_accepted`,
  `test_publish_failure_sets_failed`.
- `tests/test_commands_api.py` — `test_no_filters` and `test_filter_by_target`
  build `mock_db.execute` with a 2-item `AsyncMock(side_effect=[...])`. The
  in-flight query adds a second `execute` (and the count query a third for the
  unfiltered shape), so each `side_effect` list must be extended to match the new
  call order, and `test_no_filters`'s `total` assertion must follow the merged
  length.
- `tests/test_connectors_scan_ui.py` — **no change needed.** The pending-Cancel
  change that would have flipped `test_cancel_button_hidden_for_pending` was cut
  (see **Considered and rejected**); that test must still pass untouched. If it
  fails, you have edited `scan_status.py`, which is out of scope.

## Done criteria

ALL must hold:

- [ ] `pytest -q -m unit tests` exits 0, including the new tests above and the
      updated existing ones.
- [ ] `pytest -m unit tests/test_connectors_scan_ui.py -q` is green with
      `scan_status.py` unmodified (`git diff --stat
      src/ui/pages/connectors/components/scan_status.py` is empty).
- [ ] `mypy src/` exits 0.
- [ ] `pylint src --score=y` reports ≥ 10.0.
- [ ] `bandit -c .bandit.yml -r src/ -lll` reports no High severity.
- [ ] `git diff --stat docs/design/spec-activity-signal.md` is empty.
- [ ] `grep -rn "_VALID_TRANSITIONS" src/api/api/commands/v1/service.py` still
      shows `"pending": {"accepted", "failed"}` — the transition table is
      unchanged.
- [ ] No file outside the **Scope** list is modified (`git status --short`).
- [ ] `docs/design/scan-scheduler-design.md` no longer claims the scheduler fires
      unconditionally (`grep -n "unconditional" docs/design/scan-scheduler-design.md`
      returns no match).
- [ ] The status row for this plan in `plans/README.md` is updated.

## STOP conditions

Stop and report back (do not improvise) if:

- A disabled `dbc.Button` still fires `n_clicks` (Gate 3's first check). The
  lockout design rests on the opposite; the store-based alternative is a design
  change, not an executor decision.
- `create_and_publish_command` no longer sets `accepted` / `failed` before its
  `commit()`, or any code path can commit a `pending` row — the in-flight
  predicate and the escape-hatch reasoning both need re-deriving.
- `list_commands` has gained a caller that reads `total`, or relies on the
  returned list being no longer than `limit`; the bounded merge would break it.
- A cited symbol or code shape doesn't match the live tree (drift check), or a
  step's verification fails twice after a reasonable fix attempt.
- The fix appears to require touching an out-of-scope file — in particular
  `scan_status.py`, `_VALID_TRANSITIONS`, the command envelope, or a migration.

## Docs

One `docs/design/` file goes stale and must be updated in the same change:
`docs/design/scan-scheduler-design.md`. Two passages claim the scheduler fires
unconditionally and both become false — state the in-flight exception in each:

- `## Design Decisions` row 5: "Concurrent scans | Fire unconditionally | The
  producer owns concurrency via `MAX_CONCURRENT_SCANS`".
- `## Failure & Concurrency Behavior`: "**Concurrent scans**: the scheduler fires
  scans unconditionally; the producer is responsible for limiting concurrent
  scans".

The due determination and the numbered "Fires scans" step stay correct as
written — the scheduler's due check is unchanged; only firing gains the
exception. Write the doc as facts about the system: no plan numbers, no
"planned"/"will" phrasing.

Nothing else in `docs/design/` describes the command bus, the cancel command's
parameters, or the connectors page's scan controls, so nothing else goes stale.
`docs/design/rabbitmq-design.md` covers the ActivitySignal entity queues, not the
`command_n_control` exchange — do not add anything there.

Also update the index: the row for this plan in `plans/README.md`.

## Maintenance notes

- **What future changes interact with this.** The 409's in-flight predicate and
  `list_commands`'s merge share one definition of "in-flight" — if either gains a
  status, both must. If a second UI path ever creates a scan command, it inherits
  the 409 but not the lockout (the lockout is keyed on the Run Scan button's
  `n_clicks`). And if the Recent Actions panel ever gains paging, the
  `offset == 0` guard on the merge is what keeps in-flight rows from repeating on
  every page.
- **What a reviewer should scrutinise.** That the merge is genuinely bounded and
  the whole list still re-sorts `created_at DESC` (`load_recent_scans` reads
  `commands[0]` as the newest row); that the daemon's pre-spawn guard leaves
  terminal rows untouched (no PATCH); and that the 409's key excludes
  `parameters`.
- **Deferred on purpose.** The force-clear API (rejected above), the `force_full`
  / `since` parameters (inert), and a `docs/design/` document for the command
  bus.
- **Recorded separately.** The integration suite's DB cleanup leak —
  `TestScanEndToEnd._cleanup` in `tests/producers/test_daemon_integration.py`
  dials `settings.DATABASE_URL`'s container hostname from the host, which cannot
  resolve, and swallows the failure — leaks rows into the shared DB and is what
  leaves stale `accepted` scan rows behind. It is tracked as its own plan and is
  deliberately **not** in this plan's scope.

## Related

- `plans/double-scan-bug-analysis.md` — the original analysis. Its root-cause
  section is sound on the missing guards; two of its claims need correcting when
  read as a record. The log excerpts label callbacks `→ handle_run_scan`, which the
  UI logs cannot support. And its recommended fix #2 assumes a `pending` state
  that is never committed, so it does not apply as written.
- `docs/design/scan-scheduler-design.md` — the due-check logic decision 7 amends.
- `docs/project-plan/completed/command-and-control-scan-triggering.md` — the
  historical record of the command bus.
