# Plan 073: Stop Confluence persisting the epoch sentinel as entity data

> **Executor instructions**: Follow this plan step by step. Run every
> verification command and confirm the expected result before moving to the
> next step. If anything in the "STOP conditions" section occurs, stop and
> report — do not improvise. When done, update the status row for this plan
> in `plans/README.md` — unless a reviewer dispatched you and told you they
> maintain the index.
>
> **Drift check (run first)**: `git diff --stat 304132ff..HEAD -- src/connectors/producers/confluence/main.py tests/producers/confluence/test_event_time.py tests/producers/confluence/test_confluence_main.py`
> If any of those three changed since this plan was written, compare the
> "Current state" excerpts against the live code before proceeding; on a
> mismatch, treat it as a STOP condition. (Verified clean at plan-writing time —
> the command returns no output.)
>
> Also worth a glance, though **not** in scope to modify — the plan's reasoning
> depends on these and a change to any of them invalidates part of it:
> `src/connectors/neo4j_db/models.py` (`_has_value`; the edge aggregation),
> `src/common/activity_signal/models.py` (`PageAttributes.created_at`),
> `src/api/scripts/create_es_indexes.py` (the `date` mappings):
> `git diff --stat 304132ff..HEAD -- src/connectors/neo4j_db/models.py src/common/activity_signal/models.py src/api/scripts/create_es_indexes.py`
> If that is non-empty, re-read the matching "Current state" subsection before
> proceeding.

## Status

- **Priority**: P1
- **Effort**: M
- **Risk**: MED
- **Depends on**: none
- **Category**: bug
- **Planned at**: commit `304132ff`, 2026-12-05

## Why this matters

The Confluence producer fabricates the Unix epoch (`1970-01-01`) whenever a
page, blogpost or space has no usable date field. For Confluence this is not
confined to the signal's `event_time` — the epoch **string**
(`"1970-01-01T00:00:00+00:00"`) is also written into the entity's own
`created_at` / `last_updated_at` attributes. Those attributes become real Neo4j
node properties (`p.created_at = datetime($created_at)`) and real Elasticsearch
`date` fields.

So a page with no date metadata acquires a **fabricated 1970 creation date
indistinguishable from a genuinely old record**. It renders in the graph
properties panel as "56 years ago", it is returned by date-range search, and it
silently corrupts every `duration.between(date(i.created_at), date())` analytics
query in `queries_catalog/` — which compute ~20,000-day ages.

The fix is to stop writing the sentinel as entity data. The correct state for
"no date known" on an attribute is **absent**, which the sinks already handle:
`_has_value` (`src/connectors/neo4j_db/models.py:15-26`) skips empty strings, so
returning `""` means the property is simply not set.

This plan changes the **attribute** accessors and the **relationship-edge
timestamp** properties only — not the `event_time` returned by
`_content_event_time`. Those stay on the epoch sentinel for now: retiring the
sentinel from `event_time` is the separate producer change that plan 078 (which
makes a `NULL` `event_time` storable) is a prerequisite for. Until that lands,
this plan detects the sentinel by comparing against the producer's own
`_EPOCH` constant — no shared module is involved.

## Current state

`src/connectors/producers/confluence/main.py:181-198`:

```python
def _content_created_at(content: Dict[str, Any]) -> str:
    result = _first_string(
        content, [("history", "createdDate"), ("createdAt",), ("version", "createdAt")]
    )
    if result:
        return result
    content_id = _content_id(content) or "unknown"
    logger.warning(
        f"No created_at found for content id={content_id!r} — using epoch sentinel string."
    )
    return _EPOCH.isoformat()


def _content_last_updated_at(content: Dict[str, Any]) -> str:
    return (
        _first_string(content, [("version", "when"), ("updatedAt",), ("version", "createdAt")])
        or _content_created_at(content)
    )
```

Both feed `PageAttributes` / `BlogpostAttributes`
(`src/connectors/producers/confluence/main.py:427-440`):

```python
    common_kwargs: Dict[str, Any] = {
        "title": title,
        "created_at": _content_created_at(content),
        "last_updated_at": _content_last_updated_at(content),
        ...
```

The epoch string is also written onto relationship edges
(`src/connectors/producers/confluence/main.py:500`, `:518`, `:563`):

```python
                properties={"timestamp": _content_event_time(content).isoformat()},
```

```python
                properties={
                    "timestamp": _comment_timestamp(comment).isoformat(),
                    "status": _comment_status(comment),
                },
```

Those edge `timestamp` values are aggregated downstream at
`src/connectors/neo4j_db/models.py:1896-1905` with **string** `min()`/`max()`:

```python
    for (from_id, from_type, rel_type), rels in groups.items():
        timestamps = [
            r.properties.get("timestamp") or r.properties.get(
                "last_interaction_at")
            for r in rels
            if r.properties.get("timestamp") or r.properties.get("last_interaction_at")
        ]
        count = len(rels)
        first_at = min(timestamps) if timestamps else None  # type: ignore[type-var]
        last_at = max(timestamps) if timestamps else None  # type: ignore[type-var]
```

Because `"1970-01-01T00:00:00+00:00"` sorts lexicographically before every real
ISO timestamp, a single sentinel pins `first_interaction_at` to 1970 for the
whole aggregated edge. (The string comparison is *also* offset-sensitive, which
is why the real fix is to compare parsed datetimes — that is plan 075. This plan
removes the sentinel so the lexicographic bug is no longer *triggered* by the
epoch; plan 075 fixes the comparison itself.)

### Attribute field types (do not break the contract)

`created_at` is a **required** `str` on both attribute models
(`src/common/activity_signal/models.py:362` for `PageAttributes`, `:377` for
`BlogpostAttributes`); `last_updated_at` is `Optional[str]`. So `""` is a valid
`created_at` and the schema is unchanged — do not make it `Optional` and do not
touch `models.py` (that would regenerate the spec and trip CI's
spec-freshness gate).

`_has_value` treats `""` as unset:

```python
# src/connectors/neo4j_db/models.py:15-26
def _has_value(props: Dict[str, Any], key: str) -> bool:
    """Return True when a property exists and is meaningfully populated."""
    if key not in props:
        return False
    value = props.get(key)
    if value is None:
        return False
    if value == "":
        return False
    if value == []:
        return False
    return True
```

### Why `""` is the right unset value (verified against all three stores)

Verified live on 2026-12-05 — returning `""` is safe on every path the value
takes, which is why it is preferred over `None` (`created_at` is a **required**
`str` on both attribute models, so `None` is not even valid there):

- **Postgres**: these fields live inside the `attributes` JSONB column, not a
  typed date column, so there is no `NOT NULL` constraint to satisfy.
- **Neo4j**: `_has_value("")` returns `False` (`src/connectors/neo4j_db/models.py:15-26`),
  so the `SET p.created_at = datetime($created_at)` clause is never emitted and
  the property is simply absent. (Without that guard, Neo4j would raise
  `Text cannot be parsed to a DateTime` on `datetime("")`.)
- **Elasticsearch**: `created_at` and `last_updated_at` are mapped
  `{"type":"date","ignore_malformed":true}` (`src/api/scripts/create_es_indexes.py:121,131`),
  so `""` is accepted and simply not indexed. The field is still present in
  `_source` as `""` — that is the intended "unset" state.

**Caveat the executor should not trip over**: the cross-provider Person enrich
path filters `{k: v for k, v in attr_dict.items() if v is not None}`
(`src/connectors/consumers/sinks/elasticsearch_sink.py:140`), so an empty string
would pass that filter. It is harmless here only because Person attributes carry
no `created_at`/`last_updated_at` — do not copy this `""` pattern into a Person
field without checking that filter.

### Consequence for the incremental scan (plan 074 covers this)

`_content_last_updated_at` is also the input to the body-fetch gate at
`src/connectors/producers/confluence/main.py:772-788`. Returning `""` instead of
the epoch string changes that gate's behaviour (an empty string parses to `None`,
which the gate treats as "unknown" rather than "old"). **This is intended** —
plan 074 adds the regression test that pins the new behaviour. Do not "fix" the
gate in this plan.

## Commands you will need

| Purpose | Command | Expected on success |
|---|---|---|
| Unit tests (regression gate) | `pytest -m unit tests -q` | all pass |
| Confluence producer tests | `pytest tests/producers/confluence/ -q` | all pass |
| Typecheck | `mypy src/` | exit 0, no errors |
| Lint | `pylint src --score=y` | score ≥ 10.0 |
| Style | `flake8` | exit 0 |

Note: `tests/producers/confluence/test_event_time.py` currently has **no**
`unit` marker, so `pytest -m unit tests` does not run it. This plan adds the
marker (Step 4) — do not skip that step.

## Scope

**In scope** (the only files you should modify):
- `src/connectors/producers/confluence/main.py`
- `tests/producers/confluence/test_event_time.py`
- `tests/producers/confluence/test_confluence_main.py` (Step 6 adds one test)
- `plans/README.md` — the status-row update only (see Done criteria)

**Out of scope** (do NOT touch, even though they look related):
- `_content_event_time`, `_space_event_time`, `_comment_timestamp` — these return
  the sentinel as a `datetime` for `event_time`. They keep doing so; retiring the
  sentinel from `event_time` is the separate producer change that plan 078 is a
  prerequisite for. Do not change their return values here.
- `src/connectors/neo4j_db/models.py` — the string `min()`/`max()` fix is
  plan 075. Do not change it here.
- `src/common/activity_signal/models.py` — do not change field types.
- `src/connectors/producers/simulator/**` — excluded from this work.
- The body-fetch gate at `main.py:786-789` — plan 074 owns it.
- Jira / GitHub producers — they do not write the sentinel into attributes.

## Git workflow

- Branch: `advisor/073-confluence-stop-storing-epoch`
- Commit messages: plain imperative sentences (match `git log`).
- Do NOT push or open a PR unless the operator instructed it.

## Steps

### Step 1: Return an empty string instead of the epoch string for `created_at`

In `src/connectors/producers/confluence/main.py`, change `_content_created_at`
to return `""` on the fallback path. Keep the warning log — but correct its
wording so it no longer claims a sentinel is being written:

```python
def _content_created_at(content: Dict[str, Any]) -> str:
    result = _first_string(
        content, [("history", "createdDate"), ("createdAt",), ("version", "createdAt")]
    )
    if result:
        return result
    content_id = _content_id(content) or "unknown"
    logger.warning(
        f"No created_at found for content id={content_id!r} — leaving created_at unset."
    )
    return ""
```

**Verify**: `PYTHONPATH=src python -c "from connectors.producers.confluence.main import _content_created_at; print(repr(_content_created_at({'id':'p1'})))"` → prints `''`

### Step 2: Make `last_updated_at` fall back to "unset", not the epoch

`_content_last_updated_at` currently falls back to `_content_created_at`, which
after Step 1 returns `""` — so it already returns `""`. Make that explicit so the
intent is clear and a future edit to `_content_created_at` cannot reintroduce the
sentinel here:

```python
def _content_last_updated_at(content: Dict[str, Any]) -> str:
    return (
        _first_string(content, [("version", "when"), ("updatedAt",), ("version", "createdAt")])
        or _content_created_at(content)
        or ""
    )
```

**Verify**: `PYTHONPATH=src python -c "from connectors.producers.confluence.main import _content_last_updated_at; print(repr(_content_last_updated_at({'id':'p1'})))"` → prints `''`

### Step 3: Omit the edge `timestamp` property when the time is the sentinel

Three sites write `"timestamp": <datetime>.isoformat()` onto a relationship's
`properties`. Add a small module-level helper near the other private helpers in
`main.py` and use it at all three sites so a sentinel contributes **no**
`timestamp` key — which keeps it out of the downstream `min()`/`max()` entirely.

Add the helper **immediately after `_comment_timestamp`** (which ends at
`main.py:311`), so it sits with the other timestamp helpers and before its first
use at line 500. No import is needed — `main.py` already defines the module-level
`_EPOCH` constant (`main.py:65`), and `datetime`, `Any` and `Dict` are all
already imported (`main.py:23-24`: `from datetime import datetime, timedelta, timezone`,
`from typing import Any, Dict, ...`), so `mypy src/` will accept it as written:

```python
def _edge_timestamp_properties(when: datetime, **extra: Any) -> Dict[str, Any]:
    """Relationship properties carrying *when*, or just *extra* for a sentinel.

    Omitting the key keeps the epoch out of the downstream first/last
    interaction aggregation, which compares these values.
    """
    props: Dict[str, Any] = dict(extra)
    if when != _EPOCH:
        props["timestamp"] = when.isoformat()
    return props
```

Then replace the three sites:

- `main.py:500` (CREATED edge):
  `properties=_edge_timestamp_properties(_content_event_time(content))`
- `main.py:518` (MODIFIED edge):
  `properties=_edge_timestamp_properties(_content_event_time(content))`
- `main.py:563` (COMMENTED_ON edge):
  `properties=_edge_timestamp_properties(_comment_timestamp(comment), status=_comment_status(comment))`

Note the third site previously also carried `"status"`; the `**extra` parameter
preserves it. Keep the resulting dict shape identical for non-sentinel values —
`{"timestamp": ..., "status": ...}`.

**Verify**: `mypy src/ && pylint src --score=y && flake8` → all exit 0

### Step 4: Add the `unit` marker AND fix the two tests it will break

**Do these two edits together — the marker cannot be added on its own without
turning the suite red.** Steps 1-2 changed `_content_created_at` to return `""`,
but `tests/producers/confluence/test_event_time.py:214-224` still asserts it
returns the epoch string. The file currently escapes CI (`pytest.ini` has
`markers = … unit: …`, and CI runs `pytest -q -m unit tests`; this file carries
no marker, so it is silently skipped). Adding the marker makes those two stale
assertions fail.

**(a)** Add a module-level marker directly under the imports — this is what
brings the file into the CI gate:

```python
pytestmark = pytest.mark.unit
```

**(b)** Rewrite the two stale tests in class `TestContentCreatedAt`
(`test_returns_epoch_isoformat_and_warns_when_absent` at line 214 and
`test_never_returns_now_string` at line 221):

```python
    def test_returns_empty_string_and_warns_when_absent(self, caplog):
        content = {"id": "page-007"}
        with caplog.at_level(logging.WARNING):
            result = _content_created_at(content)
        assert result == ""
        assert "page-007" in caplog.text

    def test_never_returns_epoch_string(self):
        """Fallback must leave the attribute unset, never a 1970 date."""
        assert _content_created_at({}) == ""
```

The `caplog` and `logging` names are already available — `logging` is imported
at line 12 and `caplog` is a pytest fixture, both already used by the class.

**Verify**: `pytest -m unit tests/producers/confluence/test_event_time.py -q` → tests are **collected and run** (not "no tests ran") and **all pass**.

If any *other* test in this file fails, that is a **pre-existing** failure the
missing marker was hiding — the file has ~30 tests across `TestContentEventTime`,
`TestSpaceEventTime`, `TestCommentTimestamp`, `TestContentCreatedAt` and
`TestBuildPersonSignalEventTime`, none of which has ever run in CI. Report it
with its output; do not fix it, and do not remove the marker to silence it.

### Step 5: Cover the `last_updated_at` fallback with a test

The code change for `_content_last_updated_at` is already made in Step 2 — do not
repeat it. This step adds the regression test that pins it: the assertion that
would catch a future edit reintroducing the epoch sentinel on this path, which is
what protects Neo4j and Elasticsearch from a fabricated 1970 date.

**There is no existing test class for
`_content_last_updated_at`** (verified: the file has `TestContentEventTime`,
`TestSpaceEventTime`, `TestCommentTimestamp`, `TestContentCreatedAt`,
`TestBuildPersonSignalEventTime`). Add a new class immediately after
`TestContentCreatedAt`:

```python
class TestContentLastUpdatedAt:
    def test_returns_empty_string_when_all_fields_absent(self):
        assert _content_last_updated_at({"id": "page-008"}) == ""
```

You must also **add `_content_last_updated_at` to the import block** at
`tests/producers/confluence/test_event_time.py:16-23`, which currently imports
only `_EPOCH, _content_event_time, _space_event_time, _comment_timestamp,
_content_created_at, build_person_signal`. Without this the new test raises
`NameError`. The surrounding classes use plain `def test_*(self):` methods with
no fixtures — match that.

Also update the **module docstring** at the top of the file
(`tests/producers/confluence/test_event_time.py:7`). It currently reads
``- ``_content_created_at``: attribute fallback → epoch string``, which becomes
wrong after this change — reword it to say the fallback is now an empty string
(the attribute is left unset).

Leave the `_content_event_time` / `_space_event_time` / `_comment_timestamp`
epoch assertions **unchanged** — those functions still correctly return the
sentinel `datetime` for `event_time`.

**Verify**: `pytest -m unit tests/producers/confluence/test_event_time.py -q` → all pass, including the new class

### Step 6: Add a signal-level regression test

Add a test asserting that a built content signal with no date fields carries
`created_at == ""` and `last_updated_at == ""` in its attributes — i.e. the
sentinel string never reaches the attribute payload that the sinks persist.

**Put it in `tests/producers/confluence/test_confluence_main.py`, not
`test_event_time.py`.** That file already imports `build_content_signal`
(`:13-19`) and already carries `pytestmark = pytest.mark.unit` (`:22`), so it is
already in the CI gate and needs no import or marker change.

Copy the shape of the **existing** `test_build_content_signal` in that file
(`tests/producers/confluence/test_confluence_main.py:114-131`), which already
demonstrates the three-argument call with `[]` for relationships. Your test is
that same call with the date fields removed:

```python
def test_build_content_signal_leaves_dates_unset_when_absent() -> None:
    signal = build_content_signal(
        {"id": "page-001", "type": "page", "title": "Undated Page"},
        "https://example.atlassian.net",
        [],
    )
    assert signal is not None
    assert signal.attributes.created_at == ""       # type: ignore[union-attr]
    assert signal.attributes.last_updated_at == ""  # type: ignore[union-attr]
```

Three details, all verified:

- `build_content_signal` takes **three** positional parameters
  (`main.py:415-419`). Omitting `relationships` raises
  `TypeError: missing 1 required positional argument: 'relationships'`.
- The `type` key is correct: `_content_type` reads `content.get("type")` and
  defaults to `"page"` (`main.py:163-164`).
- Both `id` and `title` must be non-empty or the function returns `None`
  (`main.py:420-423`) — a "minimal" dict that omits `title` yields `None` and
  the assertions never run.

**Verify**: `pytest -m unit tests/producers/confluence/test_confluence_main.py -q` → all pass, including the new test; then `pytest -m unit tests -q` → no regressions

## Test plan

- **In `tests/producers/confluence/test_event_time.py`** (Step 4-5):
  - Rewrite `test_returns_epoch_isoformat_and_warns_when_absent` →
    `_content_created_at` returns `""` and warns when absent.
  - Rewrite `test_never_returns_now_string` → never returns an epoch string.
  - New `TestContentLastUpdatedAt.test_returns_empty_string_when_all_fields_absent`.
  - Add the missing `pytestmark = pytest.mark.unit` and the
    `_content_last_updated_at` import.
- **In `tests/producers/confluence/test_confluence_main.py`** (Step 6):
  - `test_build_content_signal_leaves_dates_unset_when_absent`.
- **Structural patterns**: the existing `TestContentCreatedAt` class (same file)
  and the existing `test_build_content_signal` at
  `tests/producers/confluence/test_confluence_main.py:114-131`.
- **Verification**: `pytest -m unit tests/producers/confluence/test_event_time.py -q`
  → all pass; `pytest -m unit tests/producers/confluence/test_confluence_main.py -q`
  → all pass; then `pytest -m unit tests -q` → no regressions.

## Done criteria

Machine-checkable. ALL must hold:

- [ ] `pytest -m unit tests -q` exits 0
- [ ] `pytest -m unit tests/producers/confluence/test_event_time.py -q` exits 0 and collects tests
      (this also proves the untouched `_content_event_time` / `_space_event_time` /
      `_comment_timestamp` epoch behaviour still holds — `TestContentEventTime`,
      `TestSpaceEventTime` and `TestCommentTimestamp` all assert it)
- [ ] `pytest -m unit tests/producers/confluence/test_confluence_main.py -q` exits 0
- [ ] `mypy src/` exits 0
- [ ] `pylint src --score=y` reports ≥ 10.0
- [ ] `flake8` exits 0
- [ ] `grep -n 'pytestmark = pytest.mark.unit' tests/producers/confluence/test_event_time.py` returns a match
- [ ] `grep -rn '_EPOCH.isoformat()' src/connectors/producers/confluence/` returns **no** matches
- [ ] `grep -A12 'def _content_created_at' src/connectors/producers/confluence/main.py | grep -c '_EPOCH'` prints `0`
      (prints `1` before the change — the window must be at least `-A12` because the
      fallback `return` sits 10 lines below the `def`)
- [ ] `grep -c 'def _edge_timestamp_properties' src/connectors/producers/confluence/main.py` prints `1`
- [ ] `grep -c '_edge_timestamp_properties(' src/connectors/producers/confluence/main.py` prints `4` (one definition + three call sites)
- [ ] No files outside the in-scope list are modified (`git status` — the only
      non-source change permitted is the `plans/README.md` status row)
- [ ] `plans/README.md` status row updated

## STOP conditions

Stop and report back (do not improvise) if:

- The code at the locations in "Current state" doesn't match the excerpts.
- A step's verification fails twice after a reasonable fix attempt.
- Making `created_at` `""` fails Pydantic validation on `PageAttributes` or
  `BlogpostAttributes` — report it; do not "fix" it by editing
  `src/common/activity_signal/models.py` (that regenerates the spec and trips a
  CI gate).
- `pytest -m unit tests/producers/confluence/test_event_time.py -q` reveals
  *additional* tests beyond lines 214-224 that assert the epoch-string behaviour
  — list them in your report rather than guessing at intent.
- After adding the `unit` marker (Step 4), a test **this plan does not touch**
  fails — e.g. in `TestContentEventTime`, `TestSpaceEventTime`,
  `TestCommentTimestamp` or `TestBuildPersonSignalEventTime`. That is a
  pre-existing failure that the missing marker was hiding. Report it with the
  failure output; do **not** fix it, and do **not** undo the marker.
- Removing the `timestamp` property from an edge causes an existing test to fail
  in a way that suggests the edge property is required.

## Maintenance notes

- **Interaction with plan 074**: `_content_last_updated_at` now returns `""`
  where it used to return the epoch string. That changes the body-fetch gate at
  `main.py:786-789` from "always skip" to "always fetch" for undated pages. That
  is the intended fix; plan 074 pins it with a test. If you are executing this
  plan without 074, flag the behaviour change in your report.
- **Interaction with plan 075**: this plan stops the epoch reaching the edge
  aggregation; plan 075 fixes the string-vs-datetime comparison in that
  aggregation so a non-UTC offset cannot swap first/last. Both are needed.
- **Reviewer should scrutinise**: that no attribute path can still yield the
  epoch string — `grep -rn '_EPOCH' src/connectors/producers/confluence/` should
  show the sentinel used only for `event_time` values.
- **This deliberately contradicts a producer-guide checklist line.**
  `docs/design/producer-development-guide.md:201` says *"All mandatory `str`
  fields are non-empty — use `or ""` / `or "Unknown"` as fallbacks"*. The two
  halves of that sentence disagree (it endorses `or ""` while calling for
  non-empty), and this plan takes the `or ""` reading: an absent date is
  genuinely unknown, so an empty string is the honest value. A reviewer may
  cite that line against the change — the answer is that the guide's own
  suggested fallback produces exactly this value, and "Unknown" would be
  equally wrong for a date field. If the reviewer disagrees, that is a stop
  condition, not something to work around.
- **Effect on the relationship-edge aggregation.** Removing the `timestamp`
  property means a group of Confluence edges whose timestamps were all sentinels
  now yields an empty `timestamps` list at `neo4j_db/models.py:1904-1905`, so
  `first_interaction_at` / `last_interaction_at` are simply not set on the
  aggregated edge. Checked: this is not a regression. `_build_person_activity_cypher`
  filters on `r.last_interaction_at >= datetime() - duration(...)`, and a 1970
  value failed that filter just as an unset property does — the edge is excluded
  from activity windows either way.
- **Deferred**: existing rows already written with a 1970 `created_at` are not
  repaired by this plan. A data-repair script is deliberately out of scope;
  note in the PR that a backfill may be wanted.
