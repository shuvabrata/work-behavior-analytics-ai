# Plan 076: Tell "the source has no date" apart from "we asked for the wrong field"

> **Executor instructions**: Follow this plan step by step. Run every
> verification command and confirm the expected result before moving to the
> next step. If anything in the "STOP conditions" section occurs, stop and
> report — do not improvise. When done, update the status row for this plan
> in `plans/README.md` — unless a reviewer dispatched you and told you they
> maintain the index.
>
> **Drift check (run first)**: `git diff --stat 304132ff..HEAD -- src/connectors/producers/ src/common/activity_signal/ tests/producers/`
> If any in-scope file changed since this plan was written, compare the
> "Current state" excerpts against the live code before proceeding; on a
> mismatch, treat it as a STOP condition.

## Status

- **Priority**: P1
- **Effort**: M
- **Risk**: MED
- **Depends on**: plans/073-confluence-stop-storing-epoch.md
- **Category**: bug
- **Planned at**: commit `304132ff`, 2026-12-05

## Why this matters

When a producer cannot find a timestamp it substitutes the epoch sentinel and
logs a warning that reads like a statement of fact:

```
Repository 'org/repo' has no created_at — using epoch sentinel.
```

But the code has not established that. It only knows that a particular dict key
was falsy. Three very different situations produce that same line and the same
sentinel value:

| Situation | Example | Whose fault |
|---|---|---|
| **Absent by contract** | Jira's user API returns no creation timestamp at all | Nobody's — the sentinel is honest |
| **Not requested** | a wrong `expand`/`fields` list, or a different endpoint that omits the field | **Our bug** |
| **Not parsed** | the field returned but we looked for the wrong key path or format | **Our bug** |

Because all three collapse into one value with one message, an operator cannot
tell a real integration break from a legitimately dateless entity. A field
silently renamed by an upstream API would look exactly like "this entity has no
date" — forever, with no alarm.

This plan makes the distinction explicit **for the entities where the timestamp
is documented as always present** (so its absence is a bug), and leaves the
genuinely-dateless anchors alone. It does not change what is stored — the
sentinel fallback value stays exactly as it is today. It adds a
**classification** and an **alertable signal** so a broken integration is
visible.

The **value** a failed lookup produces is unchanged — each producer keeps its own
existing fallback (the epoch sentinel). This plan does not create or import any
shared sentinel constant; the resolver takes the producer's fallback as a
parameter. Retiring the sentinel from `event_time` is the separate producer
change that plan 078 is a prerequisite for, and it is out of scope here.

## Current state

The GitHub builders each parse a field and fall back to the epoch. The pattern
is identical across files. Examples:

`src/connectors/producers/github/build_repository_signal.py:18-35`:

```python
def _repo_event_time(repo_data: Dict[str, Any]) -> datetime:
    """Parse ``created_at`` from *repo_data* into a UTC datetime.

    Repository ``event_time`` uses ``created_at`` because the repo node is a
    structural anchor — its identity doesn't change when content is pushed.
    Falls back to the epoch sentinel with a warning if the field is absent.
    """
    raw = repo_data.get("created_at") or ""
    if raw:
        try:
            ts = datetime.fromisoformat(raw.replace("Z", "+00:00"))
            return ts if ts.tzinfo else ts.replace(tzinfo=timezone.utc)
        except (ValueError, TypeError):
            pass
    logger.warning(
        f"Repository '{repo_data.get('full_name')}' has no created_at — using epoch sentinel."
    )
    return _EPOCH
```

`src/connectors/producers/github/build_issue_signal.py:262-285` — same shape,
with `updated_at` preferred and `created_at` as fallback.

Jira, `src/connectors/producers/jira/main.py:114-132`:

```python
def _event_time_from(updated_at: str, created_at: str, entity_label: str = "") -> datetime:
    raw = updated_at or created_at
    if raw:
        try:
            ts = datetime.fromisoformat(raw.replace("Z", "+00:00"))
            return ts if ts.tzinfo else ts.replace(tzinfo=timezone.utc)
        except ValueError:
            pass
    logger.warning(
        f"No valid event timestamp for {entity_label!r} — using epoch sentinel. "
        f"(updated_at={updated_at!r}, created_at={created_at!r})"
    )
    return _EPOCH
```

Confluence content, `src/connectors/producers/confluence/main.py:215-230` —
same shape over a candidate list.

### Which entities are "date always present" (the bug-signal set)

These are the sites where the source API is documented to always return the
field, so its absence means our request was wrong or the API changed. **Only
these get the new classification:**

- GitHub **Repository** `created_at` — `build_repository_signal.py`
- GitHub **Commit** author date — `build_commit_signal.py`
- GitHub **PullRequest** `updated_at`/`merged_at`/`closed_at` — `build_pull_request_signal.py`
- GitHub **Issue** `updated_at`/`created_at` — `build_issue_signal.py`
- GitHub **File** (inherits the commit date) — `build_file_signal.py`
- Jira **Issue/Epic/Initiative** `updated`/`created` — `jira/main.py:_event_time_from`
- Jira **Sprint** date fields — `jira/main.py:_sprint_event_time`
- Confluence **Page/Blogpost** — `confluence/main.py:_content_event_time`
- Confluence **Space** — `confluence/main.py:_space_event_time`
- Confluence **Comment** — `confluence/main.py:_comment_timestamp`

### Which entities are genuinely dateless (leave as-is)

These have no timestamp field in their source API — the sentinel is honest and
must NOT raise a bug alert:

- Jira **Project** (`jira/main.py:188`), Jira **Person** (`:222`)
- Confluence **Person** (`confluence/main.py:383`)
- GitHub **Team** (`build_team_signal.py`), GitHub **Person** (`build_person_signal.py`)

For these, keep the existing silent/plain epoch fallback. Do not add
classification.

### A concrete example of the bug this catches

`src/connectors/producers/github/process_teams.py:47-53`:

```python
            team_created_at = ""
            raw_created = getattr(team, "created_at", None)
            if raw_created is not None:
                try:
                    team_created_at = raw_created.isoformat()
                except (AttributeError, TypeError, ValueError):
                    pass  # stays "" — builder will fall back to epoch
```

The GitHub "list repository teams" endpoint's payload does not include
`created_at`; PyGithub lazily fetches it via a second request when the attribute
is accessed. A failure of that second request and a genuinely absent field are
indistinguishable here. (Team is in the "dateless" set above — its absence is
not treated as a bug — but it illustrates why the classification matters.)

## Commands you will need

| Purpose | Command | Expected on success |
|---|---|---|
| Unit tests (regression gate) | `pytest -m unit tests -q` | all pass |
| Producer tests | `pytest tests/producers/ -q` | all pass |
| Typecheck | `mypy src/` | exit 0, no errors |
| Lint | `pylint src --score=y` | score ≥ 10.0 |
| Style | `flake8` | exit 0 |

Note: `tests/producers/jira/test_event_time.py` currently has **no** `unit`
marker, so `pytest -m unit tests` does not run it. Step 4 adds the marker.

## Scope

**In scope** (the only files you should modify):
- `src/common/activity_signal/timestamp_status.py` (create)
- `src/connectors/producers/github/build_repository_signal.py`
- `src/connectors/producers/github/build_commit_signal.py`
- `src/connectors/producers/github/build_pull_request_signal.py`
- `src/connectors/producers/github/build_issue_signal.py`
- `src/connectors/producers/github/build_file_signal.py`
- `src/connectors/producers/jira/main.py`
- `src/connectors/producers/confluence/main.py`
- `tests/producers/jira/test_event_time.py` (add marker + new tests)
- `tests/producers/github/test_github_event_time.py` (add new tests)
- `tests/producers/confluence/test_event_time.py` (add new tests)

**Out of scope** (do NOT touch, even though they look related):
- The **dateless** entities listed above (Jira Project/Person, Confluence
  Person, GitHub Team/Person) — their epoch fallback is correct and must not
  raise an alert.
- Any change to what is stored — the sentinel value is unchanged; this plan
  adds classification and logging only.
- `src/common/activity_signal/models.py` — do NOT add a field to
  `ActivitySignal`; that regenerates `docs/design/spec-activity-signal.md` and
  trips CI's spec-freshness gate. The classification stays in-process (a return
  value and a log), not on the wire.
- `src/connectors/producers/simulator/**` — excluded from this work.
- The sinks and the UI — this plan is producer-side only.

## Git workflow

- Branch: `advisor/076-timestamp-contract-validation`
- Commit messages: plain imperative sentences (match `git log`).
- Do NOT push or open a PR unless the operator instructed it.

## Steps

### Step 1: Create a classification module

Create `src/common/activity_signal/timestamp_status.py`:

```python
"""Why a producer's timestamp lookup produced the value it did.

`ABSENT_BY_CONTRACT` is honest — the source API has no such field.
`MISSING_UNEXPECTED` means the field is documented as always present but was not
found or did not parse, which is a bug or an upstream change and is logged at
ERROR so it is alertable.
"""

from __future__ import annotations

from enum import Enum


class TimestampStatus(str, Enum):
    """Outcome of a producer timestamp lookup."""

    OBSERVED = "observed"
    ABSENT_BY_CONTRACT = "absent_by_contract"
    MISSING_UNEXPECTED = "missing_unexpected"


__all__ = ["TimestampStatus"]
```

This is a **new** module. Do not create or import
`src/common/activity_signal/sentinel.py` — the shared sentinel was dropped in
favour of each producer keeping its own fallback value.

**Verify**: `PYTHONPATH=src python -c "from common.activity_signal.timestamp_status import TimestampStatus; print(TimestampStatus.MISSING_UNEXPECTED.value)"` → prints `missing_unexpected`

### Step 2: Add a shared resolver that classifies

Add a helper to the same new module so the ten bug-signal sites do not each
re-implement the parse-and-classify logic. The resolver takes the producer's
existing fallback as a parameter, so no producer has to change the value it
emits:

```python
def resolve_expected_timestamp(
    raw: Any,
    *,
    entity_label: str,
    field: str,
    fallback: datetime,
) -> tuple[datetime, TimestampStatus]:
    """Parse *raw*, classifying a miss as a contract violation.

    Use this for entities whose source API always returns *field*.  A missing or
    unparseable value is ``MISSING_UNEXPECTED`` and is logged at ERROR, because
    it means the integration broke rather than the entity being dateless.

    Returns *fallback* (the caller's existing sentinel) with
    ``MISSING_UNEXPECTED`` when *raw* is absent or unparseable, so callers keep
    today's value while gaining an alarm.
    """
    if isinstance(raw, str) and raw.strip():
        try:
            parsed = datetime.fromisoformat(raw.replace("Z", "+00:00"))
            if parsed.tzinfo is None:
                parsed = parsed.replace(tzinfo=timezone.utc)
            return parsed, TimestampStatus.OBSERVED
        except ValueError:
            pass
    logger.error(
        f"Timestamp contract violation: {entity_label!r} has no usable {field} "
        f"(got {raw!r}). The source API is expected to always supply this field — "
        f"check the request parameters and the upstream schema."
    )
    return fallback, TimestampStatus.MISSING_UNEXPECTED
```

The module now needs `from datetime import datetime, timezone`,
`from typing import Any` and `from common.logger import logger`. Confirm
`common.activity_signal` importing `common.logger` introduces no cycle
(`common.logger` imports only stdlib and `requests` — verify with
`grep -n 'import' src/common/logger.py`).

Export both names via `__all__`.

**Verify**: `mypy src/common/activity_signal/timestamp_status.py && pylint src/common/activity_signal/timestamp_status.py --score=y` → exit 0, score ≥ 10.0

### Step 3: Route the ten bug-signal sites through the resolver

For each site, replace the inline parse + `logger.warning` + `return _EPOCH`
with a call to `resolve_expected_timestamp`, keeping the returned datetime as the
function's return value. The function signatures must not change.

Add this import to each of the three producer modules you touch (GitHub builders
individually, `jira/main.py`, `confluence/main.py`):

```python
from common.activity_signal.timestamp_status import resolve_expected_timestamp
```

Each site passes its own existing sentinel as `fallback=` — GitHub builders
import `_EPOCH` from `connectors.producers.github.constants`; `jira/main.py` and
`confluence/main.py` already define it locally (`jira/main.py:111`,
`confluence/main.py:65`). **Do not** introduce a new shared sentinel constant.

Example — `src/connectors/producers/github/build_repository_signal.py`:

```python
def _repo_event_time(repo_data: Dict[str, Any]) -> datetime:
    """Resolve the Repository event_time, flagging a missing created_at as a bug.

    GitHub always returns ``created_at`` for a repository, so its absence is a
    contract violation, not a dateless entity.
    """
    event_time, _status = resolve_expected_timestamp(
        repo_data.get("created_at"),
        entity_label=f"Repository '{repo_data.get('full_name')}'",
        field="created_at",
        fallback=_EPOCH,          # each producer passes its own existing sentinel
    )
    return event_time
```

Apply the same transformation at:

- `build_commit_signal.py:_commit_event_time` — field `created_at`, label includes the sha
- `build_pull_request_signal.py:_pr_event_time` — **read this one carefully.**
  Its candidate list is *state-conditional*: `merged_at` is appended only when
  `state == "merged"`, `closed_at` only when `state == "closed"`, and
  `updated_at` is always appended last. So `merged_at`/`closed_at` are
  **optional by state** and must never be classified as violations — an open PR
  legitimately has no `merged_at`. Only `updated_at` is the
  always-present field, and it is the *last* candidate, so the resolver must
  flag only when the list is exhausted. Resolve each candidate in order,
  return the first `OBSERVED`, and if none is observed classify against
  `updated_at` (the field that should always exist) — not against the
  state-conditional ones.
- `build_issue_signal.py:_parse_event_time` — candidates `updated_at` then `created_at`
- `build_file_signal.py:_file_event_time` — field `created_at` from the commit dict
- `jira/main.py:_event_time_from` — candidates `updated_at` then `created_at`
- `jira/main.py:_sprint_event_time` — the existing ordered field list; same "first observed wins" rule
- `confluence/main.py:_content_event_time` — the existing candidate list
- `confluence/main.py:_space_event_time` — the existing candidate list
- `confluence/main.py:_comment_timestamp` — the existing candidate list

For the candidate-list sites, add a small local loop that calls the resolver per
candidate and returns the first `OBSERVED` value; do **not** emit one ERROR per
candidate.

**Do not** change the dateless sites (Jira Project/Person, Confluence Person,
GitHub Team/Person) — leave their `_EPOCH` returns untouched.

**Verify**: `mypy src/ && pylint src --score=y && flake8` → all exit 0

### Step 4: Add the missing `unit` marker to the Jira event-time tests

`tests/producers/jira/test_event_time.py` has no marker, so CI's
`pytest -m unit tests` gate skips it. Add directly under the imports:

```python
pytestmark = pytest.mark.unit
```

**Verify**: `pytest -m unit tests/producers/jira/test_event_time.py -q` → tests are collected and run

### Step 5: Update and extend the producer tests

Existing tests assert the old warning text. They will fail once Step 3 changes
the message. Update each file to assert the new contract instead:

- `tests/producers/github/test_github_event_time.py` — the tests asserting
  `"epoch sentinel" in caplog.text` (e.g. lines 55-66, 81-89, 100-109, 120-128)
  should assert the sentinel **value** is still returned, and that the log
  mentions the contract violation (match on a stable substring such as
  `"contract violation"`).
- `tests/producers/jira/test_event_time.py` — same updates.
- `tests/producers/confluence/test_event_time.py` — same updates for
  `_content_event_time`, `_space_event_time`, `_comment_timestamp`.

Add new tests proving the classification:
- A missing expected field logs at **ERROR** level (assert via `caplog` and
  `caplog.at_level(logging.ERROR)`), not WARNING.
- The returned value is still the sentinel (`== _EPOCH`) — behaviour is
  unchanged, only the alarm is new.
- A dateless entity (e.g. Jira `build_person_signal`) does **not** log an ERROR.

**Verify**: `pytest -m unit tests -q` → all pass

## Test plan

- **Updated tests**: the three producer event-time files, for the new log level
  and message. Assert on a stable substring, not the whole sentence.
- **New tests**: one per bug-signal site family asserting ERROR-level logging on
  a missing expected field, plus a negative test that a dateless entity does not
  raise an ERROR.
- **Structural pattern**: the existing classes in
  `tests/producers/github/test_github_event_time.py` (plain asserts, `caplog`
  for log assertions).
- **Verification**: `pytest -m unit tests -q` → all pass.

## Done criteria

Machine-checkable. ALL must hold:

- [ ] `pytest -m unit tests -q` exits 0
- [ ] `pytest tests/producers/ -q` exits 0
- [ ] `pytest -m unit tests/producers/jira/test_event_time.py -q` collects tests (marker added)
- [ ] `mypy src/` exits 0
- [ ] `pylint src --score=y` reports ≥ 10.0
- [ ] `flake8` exits 0
- [ ] `grep -n 'TimestampStatus' src/common/activity_signal/timestamp_status.py` returns matches
- [ ] `test -f src/common/activity_signal/sentinel.py` fails (the shared sentinel was NOT created)
- [ ] The dateless sites still return `_EPOCH` with no ERROR log (Jira Project/Person, Confluence Person, GitHub Team/Person)
- [ ] `grep -rn 'MISSING_UNEXPECTED' src/connectors/producers/` shows the ten bug-signal sites use the resolver
- [ ] No files outside the in-scope list are modified (`git status`)
- [ ] `plans/README.md` status row updated

## STOP conditions

Stop and report back (do not improvise) if:

- Importing `common.logger` into `common.activity_signal.timestamp_status`
  creates a circular import — report the cycle rather than moving the logger
  call.
- Creating `src/common/activity_signal/timestamp_status.py` turns out to collide
  with an existing module of that name — report it rather than overwriting.
- Any producer test fails because it asserts the exact old warning string in a
  way the guidance above does not cover — list the test and its assertion rather
  than rewriting it speculatively.
- You find a bug-signal site whose source API is **not** documented to always
  return the field (i.e. it belongs in the dateless set) — report it rather than
  adding the classification.
- A candidate-list site has a candidate that is *optional by design* (e.g.
  `merged_at` is legitimately absent for an open PR) — that candidate must be
  skipped, not classified as a violation. Report if the existing list mixes
  optional and required candidates.

## Maintenance notes

- **This is the answer to "how do we know a date doesn't exist vs our bug".**
  The classification is the durable artifact: `MISSING_UNEXPECTED` is
  alertable; `ABSENT_BY_CONTRACT` is not. A log-based alert on
  `"contract violation"` is the intended operational hook.
- **Interaction with plan 078**: this plan does not change the *value* any
  producer stores — each still emits its own epoch sentinel. Plan 078 makes a
  `NULL` `event_time` storable, which is the prerequisite for a follow-on that
  switches producers from the sentinel to `None`. When that follow-on lands,
  the `fallback=` argument at each site becomes `None` and the `_EPOCH`
  constants can go. The classification and the ERROR log are unaffected either
  way — the value of this plan is the *alarm*, not the display.
- **Why the classification is not on the wire**: adding a field to
  `ActivitySignal` regenerates the spec doc and trips CI's freshness gate. If a
  future change wants the provenance to travel to the UI, it must add the field
  and regenerate `docs/design/spec-activity-signal.md` in the same commit.
- **Reviewer should scrutinise**: that `merged_at`/`closed_at` (optional by
  state) are not classified as violations for PRs where they are legitimately
  absent, and that the dateless entities were left alone.
- **Deferred**: no metric/counter is emitted — the ERROR log is the signal. If
  the team wants dashboards, a counter belongs in the consumer, not here.
