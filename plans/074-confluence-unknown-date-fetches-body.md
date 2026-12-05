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

`src/connectors/producers/confluence/main.py:780-801` (inside the per-content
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
- `tests/producers/confluence/test_confluence_main.py` (add the regression test
  here; it already drives `process_account` end-to-end — see Step 2)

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

Add a test to `tests/producers/confluence/test_confluence_main.py` proving the
gate **fetches the body when the date is unknown**, and that it still **skips**
the body for a page whose date is known and older than the sync cursor.

Do **not** test the pure helpers in isolation. A test that just asserts
`_parse_datetime("") is None` (or restates the gate's own `if` expression) passes
whether or not Step 1's edit is present, so it protects nothing. The gate's
decision is observable directly: `process_account` calls `_publish_content_signal`,
which calls the module-global `fetch_page_body` (see `main.py:663`). That global
is monkeypatchable, so counting its calls is an exact read of the gate's verdict.

The existing `test_process_account_publishes_space_content_and_person_signals`
(`tests/producers/confluence/test_confluence_main.py:145-252`) already drives the
whole scan end-to-end and stubs every dependency. Copy its shape, and note two
things it establishes that your test relies on:

- `monkeypatch.setattr(confluence_main, "fetch_page_body", Mock(return_value="<p>Hello</p>"))`
  (line 194) — keep a handle on that `Mock` so you can inspect `call_count`.
- `get_sync_cursor` is stubbed with `AsyncMock(return_value=None)`
  (line 153), i.e. no prior cursor. To exercise the *skip* path you must instead
  return a **recent** cursor so `body_last_synced_at` is well-defined.

Add this test to `tests/producers/confluence/test_confluence_main.py` (the file
already carries `pytestmark = pytest.mark.unit` at line 22 and imports
`process_account`, so no marker or import change is needed):

```python
@pytest.mark.asyncio
async def test_process_account_fetches_body_for_undated_page_but_skips_old_dated_page(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The body-fetch gate must treat an unknown date as "fetch", not "old"."""
    from connectors.producers.confluence import main as confluence_main

    cursor = datetime(2026, 6, 1, tzinfo=timezone.utc)

    publisher = Mock()
    publisher.publish = AsyncMock()
    monkeypatch.setattr(confluence_main, "get_sync_cursor", AsyncMock(return_value=cursor))
    monkeypatch.setattr(confluence_main, "set_sync_cursor", AsyncMock())
    monkeypatch.setattr(
        confluence_main,
        "get_spaces",
        AsyncMock(return_value=[{"key": "ENG", "name": "Engineering", "type": "global"}]),
    )
    monkeypatch.setattr(
        confluence_main,
        "get_space_pages",
        AsyncMock(
            return_value=[
                {
                    "id": "undated-1",
                    "type": "page",
                    "title": "Undated Page",
                    "status": "current",
                    "space": {"key": "ENG"},
                },
                {
                    "id": "old-1",
                    "type": "page",
                    "title": "Old Dated Page",
                    "status": "current",
                    "space": {"key": "ENG"},
                    "version": {"number": 1, "when": "2026-01-01T00:00:00Z"},
                },
            ]
        ),
    )
    fetch_body = Mock(return_value="<p>Hello</p>")
    monkeypatch.setattr(confluence_main, "fetch_page_body", fetch_body)
    monkeypatch.setattr(confluence_main, "get_comments", AsyncMock(return_value=[]))
    monkeypatch.setattr(confluence_main, "get_likes", AsyncMock(return_value=[]))
    monkeypatch.setattr(confluence_main, "get_user_details_async", AsyncMock(return_value={}))

    await process_account(
        publisher,
        Mock(),
        {
            "id": 7,
            "url": "https://example.atlassian.net",
            "email": "test@example.com",
            "api_token": "token123",
            "include_spaces": [],
            "exclude_spaces": [],
            "enabled": True,
        },
    )

    # Undated page: gate must fetch. Old dated page: gate must skip.
    assert fetch_body.call_count == 1
    assert fetch_body.call_args.args[1] == "undated-1"
```

Three details, all verified against the live tree:

- The cursor `2026-06-01` is *after* `version.when = 2026-01-01`, so the dated
  page satisfies `last_mod_dt < body_last_synced_at` and is skipped. The undated
  page parses to `None`, so it is fetched. The count `1` therefore fails if the
  gate regresses to treating unknown as old (it would become `0`).
- `fetch_page_body(confluence, content_id)` — the content id is the **second**
  positional arg (`main.py:664` calls it as `fetch_page_body, confluence, content_id`
  inside `asyncio.to_thread`), hence `call_args.args[1]`.
- Do not assert on `get_lookback_days`; the cursor stub above overrides the
  lookback-derived default, so the test does not depend on that env var.

**Verify**: `pytest -m unit tests/producers/confluence/test_confluence_main.py -q` → all pass, including the new test

## Test plan

- **New test** in `tests/producers/confluence/test_confluence_main.py`:
  `test_process_account_fetches_body_for_undated_page_but_skips_old_dated_page`.
  It drives the real `process_account` loop with a recent sync cursor and two
  pages — one undated, one dated older than the cursor — and asserts
  `fetch_page_body.call_count == 1` (undated fetched) plus which content id was
  fetched. That single assertion is what catches a reintroduced permanent skip;
  it fails with `0` if the gate ever treats an unknown date as "old".
- **Structural pattern**: the existing
  `test_process_account_publishes_space_content_and_person_signals` at
  `tests/producers/confluence/test_confluence_main.py:145-252` — same monkeypatch
  set, same three-argument `process_account` call.
- **Verification**: `pytest -m unit tests/producers/confluence/test_confluence_main.py -q`
  → all pass; then `pytest -m unit tests -q` → no regressions.

## Done criteria

Machine-checkable. ALL must hold:

- [ ] `pytest -m unit tests -q` exits 0
- [ ] `pytest -m unit tests/producers/confluence/test_confluence_main.py -q` exits 0 and includes the new test
- [ ] The new test genuinely guards the gate: temporarily forcing
      `fetch_body = False` when `last_mod_dt is None` must make
      `fetch_body.call_count == 1` fail. Confirm this by hand once, then restore.
      (Reverting Step 1's `is not None` alone will **not** fail the test — that
      edit is a behaviour-preserving no-op; see Step 1.)
- [ ] `grep -n 'if last_mod_dt is not None and last_mod_dt < body_last_synced_at' src/connectors/producers/confluence/main.py` returns a match
- [ ] `mypy src/` exits 0
- [ ] `pylint src --score=y` reports ≥ 10.0
- [ ] `flake8` exits 0
- [ ] No files outside the in-scope list are modified (`git status`)
- [ ] `plans/README.md` status row updated

## STOP conditions

Stop and report back (do not improvise) if:

- The code at `main.py:780-801` doesn't match the excerpt (the codebase has
  drifted, or plan 073 was not applied — this plan **depends on** 073; if
  `_content_last_updated_at` still returns `_EPOCH.isoformat()`, stop and report
  that 073 is a prerequisite).
- A step's verification fails twice after a reasonable fix attempt.
- The new test's `fetch_body.call_count` is `2` (both pages fetched) — that means
  the dated page is not being skipped, and the test is not exercising the skip
  path; report the observed `version.when` parsing rather than loosening the
  assertion.
- You find a second place that gates on `_content_last_updated_at` and would
  also need the same treatment — report it rather than editing it.

## Maintenance notes

- **This plan is a test-and-clarify change on top of plan 073.** If 073 is
  reverted, the gate reverts to permanently skipping undated pages; the new test
  will fail, which is the intended alarm.
- **Cost implication**: undated pages now always have their bodies fetched on
  every scan. If a real Confluence instance has many undated pages this raises
  scan cost — that is the correct trade (correct edges over a silent drop), but
  it is worth watching the scan duration metric after deploy.
- **Reviewer should scrutinise**: that the gate fetches when `last_mod_dt is
  None` and skips only for a known date older than the cursor, and that the new
  test's `fetch_body.call_count == 1` assertion is what pins it. Note the Step 1
  `and` → `is not None and` edit is behaviour-preserving on its own; the real
  protection is the test.
- **Deferred**: pages already processed under the old behaviour will only gain
  their body-derived edges on the next scan after this lands.
