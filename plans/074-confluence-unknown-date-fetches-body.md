# Plan 074: Treat an unknown Confluence last-modified date as "fetch the body"

> **Executor instructions**: Follow this plan step by step. Run every
> verification command and confirm the expected result before moving to the
> next step. If anything in the "STOP conditions" section occurs, stop and
> report — do not improvise. When done, update the status row for this plan
> in `plans/README.md` — unless a reviewer dispatched you and told you they
> maintain the index.
>
> **Drift check (run first)**: `git diff --stat 304132ff..HEAD -- src/connectors/producers/confluence/main.py tests/producers/confluence/`
> If any in-scope file changed since this plan was written, compare the
> "Current state" excerpts against the live code before proceeding; on a
> mismatch, treat it as a STOP condition.

## Status

- **Priority**: P1
- **Effort**: S
- **Risk**: MED
- **Depends on**: plans/073-confluence-stop-storing-epoch.md
- **Category**: bug
- **Planned at**: commit `304132ff`, 2026-12-05

## Why this matters

On an incremental Confluence scan, the producer skips fetching a page's body
when the page's last-modified date is older than the sync cursor — a deliberate
optimization, since an unmodified page cannot have new mentions. But when a page
has **no** date metadata, `_content_last_updated_at` falls back to the epoch
sentinel, so the comparison is always true and the body is **never** fetched —
on this scan or any future one. Body-derived `MENTIONS` and `REFERENCES` edges
are therefore permanently absent for that page.

The root cause is that the gate cannot distinguish "this page is old" from
"we don't know this page's age". An unknown age must be treated as **fetch the
body** (the safe, correct default), not as "old".

This plan is small because plan 073 already changes
`_content_last_updated_at` to return `""` (rather than the epoch string) when
no date is known. This plan makes the gate's *intent* explicit and pins the
behaviour with a regression test, so a future edit cannot silently reintroduce
the permanent skip.

## Current state

`src/connectors/producers/confluence/main.py:768-789` (inside the per-content
loop):

```python
        for content in space_items:
            if not isinstance(content, dict):
                continue  # type: ignore[unreachable]

            last_mod_str = _content_last_updated_at(content)
            last_mod_dt = _parse_datetime(last_mod_str)

            # If the page was modified after our sync cursor, we fetch the full body.
            # Otherwise, we skip the body fetch and only process its comments/likes.
            #
            # NOTE (known limitation): On incremental scans we skip the body fetch
            # for pages whose last-modified date is before the sync cursor, so
            # body-derived relationships (MENTIONS, REFERENCES) are NOT re-emitted
            # for unmodified pages. On the FIRST incremental scan after a full scan
            # this produces a signal whose content_hash differs from the full-scan
            # signal (body relationships dropped), which the activity timeline
            # writer treats as a new event/action set. Subsequent incremental scans
            # are stable because the stored signal already reflects the reduced set.
            fetch_body = True
            if last_mod_dt and last_mod_dt < body_last_synced_at:
                fetch_body = False
                logger.debug(f"Skipping body fetch for content {content.get('id')} because its last modified date {last_mod_dt} is before the body sync cursor {body_last_synced_at}")
```

`_parse_datetime` (`src/connectors/producers/confluence/main.py:97-106`) returns
`None` for an empty string:

```python
def _parse_datetime(value: Any) -> Optional[datetime]:
    if isinstance(value, datetime):
        return value if value.tzinfo else value.replace(tzinfo=timezone.utc)
    if isinstance(value, str) and value.strip():
        try:
            parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
            return parsed if parsed.tzinfo else parsed.replace(tzinfo=timezone.utc)
        except ValueError:
            return None
    return None
```

So after plan 073, `last_mod_str == ""` → `last_mod_dt is None` → the `if
last_mod_dt and ...` guard is False → `fetch_body` stays `True`. The correct
behaviour already falls out. This plan's job is to make that **explicit and
tested** rather than an accident of falsy-string handling.

## Commands you will need

| Purpose | Command | Expected on success |
|---|---|---|
| Unit tests (regression gate) | `pytest -m unit tests -q` | all pass |
| Confluence producer tests | `pytest tests/producers/confluence/ -q` | all pass |
| Typecheck | `mypy src/` | exit 0, no errors |
| Lint | `pylint src --score=y` | score ≥ 10.0 |
| Style | `flake8` | exit 0 |

## Scope

**In scope** (the only files you should modify):
- `src/connectors/producers/confluence/main.py`
- `tests/producers/confluence/test_event_time.py` (add the regression test here;
  it already owns the Confluence date-logic tests)

**Out of scope** (do NOT touch, even though they look related):
- `_content_last_updated_at` / `_content_created_at` — plan 073 already changed
  them; do not re-edit.
- The `content_hash` behaviour described in the in-code NOTE — it is documented
  and deliberate. Do not attempt to "fix" the first-incremental-scan hash change.
- The full-space-scan requirement in `fetch_space_pages` — deliberate; see
  `src/connectors/producers/confluence/confluence_helpers.py:49-55`.
- `src/connectors/producers/simulator/**` — excluded from this work.

## Git workflow

- Branch: `advisor/074-confluence-unknown-date-fetches-body`
- Commit messages: plain imperative sentences (match `git log`).
- Do NOT push or open a PR unless the operator instructed it.

## Steps

### Step 1: Make the "unknown date" case explicit in the gate

Rewrite the gate so the three cases are named: unknown date → fetch; older than
cursor → skip; otherwise → fetch. Replace the `fetch_body = True` /
`if last_mod_dt and ...` block with:

```python
            # An unknown last-modified date means we cannot prove the page is
            # unchanged, so we must fetch its body.  Treating unknown as "old"
            # would permanently drop body-derived MENTIONS/REFERENCES edges.
            fetch_body = True
            if last_mod_dt is not None and last_mod_dt < body_last_synced_at:
                fetch_body = False
                logger.debug(f"Skipping body fetch for content {content.get('id')} because its last modified date {last_mod_dt} is before the body sync cursor {body_last_synced_at}")
```

The only change is `if last_mod_dt and` → `if last_mod_dt is not None and`. This
is behaviour-preserving for every current input (a `datetime` is always truthy)
but states the intent: only a **known** date can justify skipping.

Keep the existing multi-line NOTE comment above it unchanged — it documents a
different, still-valid limitation.

**Verify**: `grep -n 'if last_mod_dt is not None and last_mod_dt < body_last_synced_at' src/connectors/producers/confluence/main.py` → one match

### Step 2: Add the regression test

Add a test to `tests/producers/confluence/test_event_time.py` proving the gate
fetches the body when the date is unknown.

The gate lives inline inside a long async loop, so do **not** try to unit-test
the loop directly. Instead test the two pure pieces the gate is built from, and
assert the decision they imply:

```python
class TestUnknownDateFetchesBody:
    def test_unknown_last_modified_parses_to_none(self):
        """An unset last_updated_at must parse to None, not to a sentinel date."""
        from connectors.producers.confluence.main import (
            _content_last_updated_at,
            _parse_datetime,
        )
        content = {"id": "page-unknown"}
        assert _content_last_updated_at(content) == ""
        assert _parse_datetime(_content_last_updated_at(content)) is None

    def test_none_date_does_not_justify_skipping(self):
        """The gate's guard must be False for an unknown date."""
        from connectors.producers.confluence.main import _parse_datetime
        from datetime import datetime, timezone
        body_last_synced_at = datetime(2026, 1, 1, tzinfo=timezone.utc)
        last_mod_dt = _parse_datetime("")
        assert last_mod_dt is None
        assert not (last_mod_dt is not None and last_mod_dt < body_last_synced_at)
```

Import the symbols at module top alongside the existing imports if that matches
the file's style; the inline imports above are acceptable only if the module top
already imports from the same path (it does — see lines 16-23).

**Verify**: `pytest -m unit tests/producers/confluence/test_event_time.py -q` → all pass, including the two new tests

## Test plan

- **New tests** in `tests/producers/confluence/test_event_time.py`, class
  `TestUnknownDateFetchesBody`:
  - An unset `last_updated_at` yields `""` and parses to `None`.
  - `None` does not satisfy the skip guard.
- **Structural pattern**: the existing `TestContentEventTime` class in the same
  file (plain asserts, no fixtures).
- **Verification**: `pytest -m unit tests/producers/confluence/test_event_time.py -q`
  → all pass; then `pytest -m unit tests -q` → no regressions.

## Done criteria

Machine-checkable. ALL must hold:

- [ ] `pytest -m unit tests -q` exits 0
- [ ] `pytest -m unit tests/producers/confluence/test_event_time.py -q` exits 0 and includes the new tests
- [ ] `grep -n 'if last_mod_dt is not None and last_mod_dt < body_last_synced_at' src/connectors/producers/confluence/main.py` returns a match
- [ ] `mypy src/` exits 0
- [ ] `pylint src --score=y` reports ≥ 10.0
- [ ] `flake8` exits 0
- [ ] No files outside the in-scope list are modified (`git status`)
- [ ] `plans/README.md` status row updated

## STOP conditions

Stop and report back (do not improvise) if:

- The code at `main.py:768-789` doesn't match the excerpt (the codebase has
  drifted, or plan 073 was not applied — this plan **depends on** 073; if
  `_content_last_updated_at` still returns `_EPOCH.isoformat()`, stop and report
  that 073 is a prerequisite).
- A step's verification fails twice after a reasonable fix attempt.
- You find a second place that gates on `_content_last_updated_at` and would
  also need the same treatment — report it rather than editing it.
- The regression test passes but for the wrong reason (e.g. `_parse_datetime`
  starts returning the epoch instead of `None`) — report the discrepancy.

## Maintenance notes

- **This plan is a test-and-clarify change on top of plan 073.** If 073 is
  reverted, the gate reverts to permanently skipping undated pages; the new test
  will fail, which is the intended alarm.
- **Cost implication**: undated pages now always have their bodies fetched on
  every scan. If a real Confluence instance has many undated pages this raises
  scan cost — that is the correct trade (correct edges over a silent drop), but
  it is worth watching the scan duration metric after deploy.
- **Reviewer should scrutinise**: that the change is genuinely
  `and` → `is not None and`, with no other logic altered.
- **Deferred**: pages already processed under the old behaviour will only gain
  their body-derived edges on the next scan after this lands.
