# Plan 021: Show every scan row's command id on hover

> **Executor instructions**: Follow this plan step by step. Run every
> verification command and confirm the expected result before moving to the
> next step. If anything in the "STOP conditions" section occurs, stop and
> report — do not improvise. When done, update the status row for this plan
> in `plans/README.md` — unless a reviewer dispatched you and told you they
> maintain the index.

> **Drift check (run first)**: `git diff --stat e74d084a..HEAD -- src/ui/pages/connectors/components/scan_status.py tests/test_connectors_scan_ui.py plans/README.md`
> If any in-scope file changed since this plan was written, compare the
> "Current state" excerpts against the live tree before proceeding; on a
> mismatch, treat it as a STOP condition. Locate every symbol by name, never
> by the line numbers quoted here.

## Status

- **Priority**: P2
- **Effort**: S
- **Risk**: LOW
- **Depends on**: none (builds on the already-landed plan 019, commit `e74d084a`)
- **Category**: bug
- **Planned at**: commit `e74d084a`, 2026-12-01

## Why this matters

Plan 019 made a duplicate Run Scan press fail with a 409 whose body names the
blocking scan:

```
A scan for 'github-producer' is already in flight
(command_id=5aa8f5fd-3191-4922-96b1-3f7048a093fc, status=running).
```

That message is only actionable if the operator can find `5aa8f5fd…` in the
Recent Actions panel. Today they cannot. The panel's `</>` (fa-code) affordance
— the only thing on a row that reveals its `command_id` — is rendered **only
when `result_summary is not None`**, and a `running` or `accepted` scan has no
summary yet. So the one row the 409 points at is exactly the row with no way to
read its id. Worse, the popover that does appear shows the `result_summary`
JSON, not the `command_id`, so even a completed row never actually displayed the
id the 409 quotes.

After this lands, every scan row carries the `</>` affordance, and hovering it
shows that row's `command_id` (plus the existing result summary when there is
one), so the operator can match the id in the 409 alert to the row in the list
and cancel it.

## Current state

`src/ui/pages/connectors/components/scan_status.py` — the sole renderer for one
Recent Actions row. `render_scan_item(command: dict) -> html.Div` is called from
two places, both in `src/ui/pages/connectors/callbacks.py`
(`handle_run_scan`'s success path and `load_recent_scans`), and is the only
function that builds a scan row.

The affordance is built at the bottom of `render_scan_item`, gated on
`result_summary`:

```python
command_id = str(command.get("command_id", ""))

# Raw result_summary hover — expose the full JSON for any scan result
# that carries one (completed, failed, cancelled, test, etc.).
raw_summary_part: list[Any] = []
if result_summary is not None:
    tooltip_id = f"scan-summary-json-{command_id}"
    try:
        raw_json = json.dumps(result_summary, indent=2, sort_keys=True)
    except (TypeError, ValueError):
        raw_json = str(result_summary)
    raw_summary_part = [
        html.I(
            className="fas fa-code",
            id=tooltip_id,
            style={
                "cursor": "help",
                "marginLeft": SPACING_XSMALL,
                "color": COLOR_INFO,
                "fontSize": FONT_SIZE_XSMALL,
            },
        ),
        dbc.Popover(
            dbc.PopoverBody(
                html.Pre(
                    raw_json,
                    style={
                        "fontFamily": "monospace",
                        "fontSize": "11px",
                        "margin": "0",
                        "whiteSpace": "pre-wrap",
                        "wordBreak": "break-word",
                    },
                )
            ),
            target=tooltip_id,
            trigger="hover focus",
            placement="auto",
            style={"maxWidth": "560px"},
            class_name="popover-inverted",
        ),
    ]
```

`raw_summary_part` is then spliced into the row's detail line:

```python
detail_line = html.Span(
    [detail_prefix + " | ", error_part] + raw_summary_part
    if detail_prefix
    else [error_part] + raw_summary_part,
    style={...},
)
```

`result_summary` is read earlier in the function as
`result_summary = command.get("result_summary")`, and `command_id` as
`str(command.get("command_id", ""))`. `json` and `Any` are already imported.

`CommandResponse` (`src/api/api/commands/v1/models.py`) always carries a
non-null `command_id: uuid.UUID`, so `command.get("command_id")` is present for
every row the API returns; the `""` default is defensive only.

**Repo conventions that apply.** This file already uses `dbc.Popover` with
`class_name="popover-inverted"`, `trigger="hover focus"`, and inline styles
drawn from the `ui.styles` tokens (`COLOR_INFO`, `FONT_SIZE_XSMALL`,
`SPACING_XSMALL`). Match that; do not introduce new tokens or a new popover
style. `html.Pre` is already the body component here — keep it.

## Commands you will need

Activate the virtualenv first (`source .venv/bin/activate`). Run pytest from the
repo root; `pytest.ini` supplies `PYTHONPATH`.

| Purpose | Command | Expected on success |
|---|---|---|
| Scan UI unit tests | `pytest -m unit tests/test_connectors_scan_ui.py -q` | all pass |
| Full unit suite | `pytest -q -m unit tests --cov=src` | exit 0 |
| Typecheck | `mypy src/` | exit 0, no errors |
| Lint | `pylint src --score=y` | score ≥ 10.0 |
| Security scan | `bandit -c .bandit.yml -r src/ -lll` | no High severity |

## Scope

**In scope** (the only files you should modify):

- `src/ui/pages/connectors/components/scan_status.py`
- `tests/test_connectors_scan_ui.py`
- `plans/README.md` (this plan's status row only)

**Out of scope** (do NOT touch, even though they look related):

- `src/ui/pages/connectors/callbacks.py` — the two `render_scan_item` call
  sites need no change; the row renderer owns this.
- The 409 alert text in `handle_run_scan` and the 409 body in
  `src/api/api/commands/v1/router.py` — the message stays as it is; this plan
  makes the id it quotes findable, it does not change the message.
- The Cancel button, `STATUS_CONFIG`, and the status/cancel logic in
  `scan_status.py` — untouched.
- Any `docs/design/` file. No design doc describes the Recent Actions panel or
  the scan-row affordance (`docs/design/scan-scheduler-design.md` covers the
  scheduler's due logic; `docs/project-plan/completed/connector-detail-ui-improvement.md`
  is a dated implementation record, not a living reference). Nothing goes stale.

## Implementation

All edits are in `src/ui/pages/connectors/components/scan_status.py`, inside
`render_scan_item`.

Replace the gated `raw_summary_part` block with an **unconditional** affordance
whose popover body carries the `command_id`, plus the result summary when one
exists. Target shape:

```python
command_id = str(command.get("command_id", ""))

# The `</>` affordance is on every row, not only rows with a result summary:
# the 409 "scan already in flight" alert quotes a command_id, and the row it
# names is usually a running/accepted scan that has no summary yet.
details_part: list[Any] = []
if command_id:
    tooltip_id = f"scan-details-{command_id}"
    body_lines = [f"command_id: {command_id}"]
    if result_summary is not None:
        try:
            raw_json = json.dumps(result_summary, indent=2, sort_keys=True)
        except (TypeError, ValueError):
            raw_json = str(result_summary)
        body_lines += ["", raw_json]
    details_part = [
        html.I(
            className="fas fa-code",
            id=tooltip_id,
            style={
                "cursor": "help",
                "marginLeft": SPACING_XSMALL,
                "color": COLOR_INFO,
                "fontSize": FONT_SIZE_XSMALL,
            },
        ),
        dbc.Popover(
            dbc.PopoverBody(
                html.Pre(
                    "\n".join(body_lines),
                    style={
                        "fontFamily": "monospace",
                        "fontSize": "11px",
                        "margin": "0",
                        "whiteSpace": "pre-wrap",
                        "wordBreak": "break-word",
                    },
                )
            ),
            target=tooltip_id,
            trigger="hover focus",
            placement="auto",
            style={"maxWidth": "560px"},
            class_name="popover-inverted",
        ),
    ]
```

Then splice `details_part` into `detail_line` where `raw_summary_part` was used:

```python
detail_line = html.Span(
    [detail_prefix + " | ", error_part] + details_part
    if detail_prefix
    else [error_part] + details_part,
    style={...},  # unchanged
)
```

Notes on the shape:

- The `if command_id:` guard is what keeps the popover target id unique. With an
  empty id the target would collapse to `scan-details-` and two such rows would
  collide; rendering nothing for a row the API cannot identify is the safe
  behaviour. Do not drop this guard.
- The tooltip id is renamed from `scan-summary-json-<id>` to `scan-details-<id>`
  because the body is no longer only the summary JSON. Nothing outside this
  function references the old id (verified: the only occurrence in the repo is
  the one being replaced), so the rename is safe.
- Keep the `html.Pre` body and its existing style verbatim — only its text
  content changes.

## Test plan

Add tests to `tests/test_connectors_scan_ui.py`, in the existing
`TestRenderScanItem` class (which already has `_flatten_text` and
`_collect_icons` helpers — reuse them; model the new tests on
`test_running_status_renders_spinner`). The file is already
`pytestmark = pytest.mark.unit`.

Add these cases:

1. **The affordance is present on a row with no result summary.** Build a
   `running` command with no `result_summary`, assert
   `"fas fa-code"` is in `_collect_icons(result)`. This is the regression the
   plan fixes — it fails on the current code.
2. **The affordance is present on an `accepted` and a `pending` row** (no
   summary) — the other two in-flight states the 409 can name.
3. **The popover body carries the command_id.** With a known
   `command_id`, assert that id appears in `_flatten_text(result)`.
4. **The summary is still shown when present.** A `completed` row with a
   `result_summary` → both the `command_id` and a summary value appear in
   `_flatten_text(result)`.
5. **No summary → no stray blank block.** A row with no `result_summary` →
   `_flatten_text(result)` contains the `command_id` and does not raise.

Verification: `pytest -m unit tests/test_connectors_scan_ui.py -q` → all pass,
including the new cases.

### Existing tests this breaks

None expected. No existing test asserts the absence of the `</>` icon (verified:
`tests/test_connectors_scan_ui.py` has no `fa-code` reference and no negative
icon assertion), and every existing `render_scan_item` test supplies a
`command_id`, so the `if command_id:` guard does not change their output. If an
existing test fails, read it before changing anything — a failure here most
likely means the guard was dropped or the summary block was restructured, not
that the test was wrong.

## Done criteria

ALL must hold:

- [ ] `pytest -m unit tests/test_connectors_scan_ui.py -q` exits 0, including
      the five new cases above.
- [ ] `pytest -q -m unit tests` exits 0.
- [ ] `mypy src/` exits 0.
- [ ] `pylint src --score=y` reports ≥ 10.0.
- [ ] `bandit -c .bandit.yml -r src/ -lll` reports no High severity.
- [ ] The old summary-only target id is gone and the new one is present:
      `grep -c "scan-summary-json-" src/ui/pages/connectors/components/scan_status.py`
      → `0`, and
      `grep -c "scan-details-" src/ui/pages/connectors/components/scan_status.py`
      → `1`.
- [ ] The "affordance is unconditional" property is proven by a test, not by a
      grep: new test case 1 (a `running` row with no `result_summary` still
      renders `fas fa-code`) passes. Confirm it **fails** on the pre-change code
      (`git stash` is not available to you — instead reason from the current
      source: the `html.I` is inside `if result_summary is not None`, so a
      summary-less row cannot render it). If that test passes before your edit,
      it is not testing the fix.
- [ ] No file outside the **Scope** list is modified (`git status --short`).
- [ ] The status row for this plan in `plans/README.md` is updated.

## STOP conditions

Stop and report back (do not improvise) if:

- `render_scan_item` no longer builds the `</>` affordance and popover in the
  shape shown under **Current state** (the file has drifted).
- A `dbc.Popover` target id collision appears — e.g. two rows render the same
  `scan-details-<id>`, or the app raises on duplicate component ids at startup.
  The `if command_id:` guard exists to prevent this; if it does not, the
  assumption that `command_id` is unique per row is false and the design needs
  re-deriving.
- The change appears to require touching `callbacks.py`, the 409 body, or a
  `docs/` file.
- A step's verification fails twice after a reasonable fix attempt.

## Verification the executor cannot do

The hover behaviour is only observable in a browser. After the unit tests pass,
a human reviewer runs this against a source-built UI (the Compose images carry
no source mount):

1. Open a connector detail page and expand **Recent Actions**.
2. Hover the `</>` icon on a **running** scan row and confirm the popover shows
   that row's `command_id`.
3. Keep it open across at least one 5-second poll tick and confirm it does not
   close. The row's relative timestamps ("5m ago") re-render each tick, so this
   checks the popover survives a patch to a sibling node. If the popover *does*
   close on a tick, the fix needs a stable id on the row container — that is a
   design change, so report it rather than improvising.
4. Trigger a duplicate scan to get the 409 alert, and confirm the id quoted in
   the alert matches a row that is visible in the panel.

## Maintenance notes

- **What future changes interact with this.** The popover body is now the single
  place a row exposes its `command_id`; if the 409 alert ever quotes a different
  field (a target, a status), that field needs adding here too. The
  `scan-details-<id>` target id is derived from `command_id`, so any future
  change that renders a row without a unique id must keep the `if command_id:`
  guard or Dash will reject duplicate ids.
- **What a reviewer should scrutinise.** That the affordance is genuinely
  unconditional (a running row has no summary — that is the whole point); that
  the `if command_id:` guard is intact; and that the summary JSON is unchanged
  for rows that have one.
- **Deferred on purpose.** A click-to-copy action on the affordance was
  considered and rejected by the operator in favour of hover-only — the graph
  context menu (`src/ui/pages/graph/callbacks/context_menu.py`) has a
  clientside clipboard-copy precedent if it is ever wanted. Shortening the 409
  message was also rejected: the id in the message is useful once rows expose
  it.
- **Recorded separately.** Plan 019 (commit `e74d084a`) introduced the 409 that
  motivated this plan; the operator's browser pass for plan 019's Gate 3 is
  still outstanding.

## Related

- `plans/019-prevent-duplicate-connector-scans.md` — the 409 this plan makes
  actionable. Its decision 4 keeps the blocking scan visible in the panel; this
  plan makes that row identifiable.
- `src/ui/pages/connectors/components/scan_status.py` — the file under change.
