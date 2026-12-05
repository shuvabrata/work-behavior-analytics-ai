# Plan 075: Compare interaction timestamps as datetimes, not strings

> **Executor instructions**: Follow this plan step by step. Run every
> verification command and confirm the expected result before moving to the
> next step. If anything in the "STOP conditions" section occurs, stop and
> report — do not improvise. When done, update the status row for this plan
> in `plans/README.md` — unless a reviewer dispatched you and told you they
> maintain the index.
>
> **Drift check (run first)**: `git diff --stat 304132ff..HEAD -- src/connectors/neo4j_db/models.py tests/`
> If any in-scope file changed since this plan was written, compare the
> "Current state" excerpts against the live code before proceeding; on a
> mismatch, treat it as a STOP condition.

## Status

- **Priority**: P2
- **Effort**: S
- **Risk**: LOW
- **Depends on**: plans/073-confluence-stop-storing-epoch.md
- **Category**: bug
- **Planned at**: commit `304132ff`, 2026-12-05

## Why this matters

When the consumer aggregates many individual interaction edges into one
summarised edge, it computes the earliest and latest interaction time by taking
`min()` and `max()` over the raw `timestamp` property **strings**. Lexicographic
ordering of ISO-8601 strings equals chronological ordering **only when every
string shares the same UTC offset and format**.

The Confluence producer writes these timestamps with `.isoformat()` on a
timezone-aware datetime, which preserves whatever offset the source supplied.
Two values for the same instant with different offsets compare as different
strings, so a set whose raw-string order is the reverse of its chronological
order is reported wrongly — `first_interaction_at` and `last_interaction_at`
come out **swapped**, silently, with no error.

The affected values are consumed as *data*, not as display text. Every
consumer orders or buckets by `last_interaction_at`, so a swap is an incorrect
ordering or a wrong `date()` bucket, not merely a wrong label:

- `queries_catalog/person/commented_on.yaml:26-27` — selects
  `r.last_interaction_at AS last_comment` and `ORDER BY r.last_interaction_at DESC`;
- `queries_catalog/person/reacted_to.yaml:25-26` — same, `last_reaction`;
- `queries_catalog/confluence/comment_resolution_trend.yaml:15` — buckets by
  `date(c.first_interaction_at)`, so a swapped first moves the comment to the
  wrong day;
- `src/ui/pages/search.py:318` — the Person "activity window" buttons filter on
  `r.last_interaction_at >= datetime() - duration(...)`, so a swapped bound
  changes which neighbours the window returns. (Note: this is a Cypher filter,
  not a rendered field — the query catalog entries above are where the values
  are actually *displayed*.)

Plan 073 stops the epoch sentinel reaching these values, which removes the most
common trigger. This plan fixes the comparison itself so any mixed-offset data is
ordered correctly.

## Current state

`src/connectors/neo4j_db/models.py:1896-1917`:

```python
    # Write new aggregated edges.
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

        set_clauses = ["r.count = $count"]
        params: Dict[str, Any] = {
            "from_id": from_id,
            "to_id": page_id,
            "count": count,
        }
        if first_at:
            set_clauses.append("r.first_interaction_at = datetime($first_at)")
            params["first_at"] = first_at
        if last_at:
            set_clauses.append("r.last_interaction_at = datetime($last_at)")
            params["last_at"] = last_at
        set_str = ", ".join(set_clauses)
```

The `# type: ignore[type-var]` comments are a tell: the type checker already
objects to `min()` over `Any`, and the authors suppressed it rather than pinning
the element type.

The values written back are consumed as Neo4j `datetime($first_at)` /
`datetime($last_at)`, so the parameters may remain ISO **strings** — only the
*comparison* needs to be chronological. That keeps the change small: parse for
comparison, write back the original string.

### Repo conventions to follow

- The file has module-level private helpers with full annotations. Match that
  style. It has **no** `logger` import today — its dataclasses print via
  `print_cli` — so you must add one (Step 1); see the import-ordering note there.
- Logging here must go through `from common.logger import logger`, never
  `print()` (repo rule). This is safe in this module: `src/common/` is copied
  into every image, and `models.py` is imported only by consumer-side modules
  (`consumers/sinks/neo4j_sink.py`, `commons/*`), all of which already run with
  `common` on the path.
- Timestamps arriving here are ISO-8601 strings produced by
  `.isoformat()` on timezone-aware datetimes, but defensive code must tolerate
  a naive value or an unparseable one without raising — the consumer must not
  crash on one bad edge.

## Commands you will need

| Purpose | Command | Expected on success |
|---|---|---|
| Unit tests (regression gate) | `pytest -m unit tests -q` | all pass |
| Targeted tests | `pytest -m unit tests tests/test_edge_timestamp_ordering.py -q` | all pass |
| Typecheck | `mypy src/` | exit 0, no errors |
| Lint | `pylint src --score=y` | score ≥ 10.0 |
| Style | `flake8` | exit 0 |

## Scope

**In scope** (the only files you should modify):
- `src/connectors/neo4j_db/models.py`
- `tests/test_edge_timestamp_ordering.py` (create)

**Out of scope** (do NOT touch, even though they look related):
- `src/connectors/producers/confluence/main.py` — the producer-side change is
  plan 073.
- The Cypher `datetime($first_at)` write statements — they correctly accept an
  ISO string; do not convert the parameters to `datetime` objects.
- Any other `min()`/`max()` over timestamps elsewhere in the file — this plan
  fixes only the aggregated-edge block at lines 1896-1917. If you find another
  instance, report it.
- `src/connectors/producers/simulator/**` — excluded from this work.

## Git workflow

- Branch: `advisor/075-edge-timestamp-datetime-comparison`
- Commit messages: plain imperative sentences (match `git log`).
- Do NOT push or open a PR unless the operator instructed it.

## Steps

### Step 1: Add a comparison helper

`src/connectors/neo4j_db/models.py` imports **neither** `datetime`, `timezone`,
nor a `logger`. Its only import block is lines 4-12; the 45 `datetime(...)`
occurrences in the file are inside Cypher query strings, not Python imports.
Add these **two** lines, keeping the alphabetical order pylint and flake8
enforce:

```python
from datetime import datetime, timezone
from common.logger import logger
```

Place `from datetime import datetime, timezone` between `from dataclasses import
dataclass, asdict, field` and `from typing import Optional, List, Dict, Any`.
Place `from common.logger import logger` after `from connectors.neo4j_db.node_base
import GraphNode` (pylint's `wrong-import-order` ranks `common` and `connectors`
as first-party, so both go in that final block; `datetime` is stdlib and must
precede them).

Then add a module-level helper near the other private helpers at the top of the
file (`_has_value`, `_execute`):

```python
def _ordered_timestamp_bounds(values: list[Any]) -> tuple[Optional[str], Optional[str]]:
    """Return ``(earliest, latest)`` ISO strings from *values*, chronologically.

    Compares parsed instants, not raw strings: ISO-8601 text only sorts
    chronologically when every value shares one UTC offset.

    Unparseable values are **dropped** and logged, not returned — the result is
    fed to Cypher's ``datetime($x)``, which raises on text it cannot parse.
    Dropping is safe for the request: a malformed edge simply does not
    contribute a bound.  It is *not* invisible — the warning exists so the bad
    data can be found.  Returns ``(None, None)`` when *values* is empty or
    nothing parses.
    """
    parsed_values: list[tuple[float, str]] = []
    for value in values:
        text = str(value).strip()
        if not text:
            continue
        try:
            parsed = datetime.fromisoformat(text.replace("Z", "+00:00"))
        except (ValueError, TypeError):
            logger.warning(f"Dropping unparseable interaction timestamp {value!r}")
            continue
        if parsed.tzinfo is None:
            parsed = parsed.replace(tzinfo=timezone.utc)
        parsed_values.append((parsed.timestamp(), text))

    if not parsed_values:
        return None, None

    parsed_values.sort()
    return parsed_values[0][1], parsed_values[-1][1]
```

Sorting on `(timestamp, text)` makes the order **deterministic** when two
values share an instant, and returning the original `text` keeps the parameter
an ISO string for `datetime($first_at)`.

Note the two deliberate behaviour changes, both justified. First, an unparseable
value is no longer passed through to Cypher. What the old `min()`/`max()` did
with one depended on the value: a value like `"not-a-date"` was non-empty and
lexicographically large, so it was **returned** and `datetime($x)` then raised,
nacking the whole signal to the DLQ (see the consumer's write path at
`src/connectors/consumers/main.py:193`); an **empty string** was falsy, so no
bound was written at all. Dropping is strictly better than both — the signal
still lands — and the warning makes the drop observable. Second, the
`text.strip()` + `if not text: continue` guard means a whitespace-only value is
skipped silently rather than logged as unparseable; that is intentional
(whitespace is not "bad data", it is "no data"), and it is why the empty-string
test in the test plan expects no warning.

**Verify**: `mypy src/connectors/neo4j_db/models.py` → exit 0

### Step 2: Use the helper in the aggregation block

Replace the `min()`/`max()` pair:

```python
        count = len(rels)
        first_at = min(timestamps) if timestamps else None  # type: ignore[type-var]
        last_at = max(timestamps) if timestamps else None  # type: ignore[type-var]
```

with:

```python
        count = len(rels)
        first_at, last_at = _ordered_timestamp_bounds(timestamps)
```

Leave the surrounding `set_clauses` / `params` construction and the
`if first_at:` / `if last_at:` guards unchanged. The guards still read
correctly: the helper returns `None` for an empty list (as the old expression
did) and also for a list where nothing parses — in which case skipping the
`SET` is the right outcome, since `datetime($x)` would raise on that text.

**Verify**: `grep -n 'type: ignore\[type-var\]' src/connectors/neo4j_db/models.py` → no matches in the aggregated-edge block; `mypy src/` → exit 0

### Step 3: Confirm no other call site needs the helper

Search for other timestamp comparisons in the same file:

**Verify**: `grep -n 'min(timestamps)\|max(timestamps)' src/connectors/neo4j_db/models.py` → no matches

If matches remain elsewhere, report them in your summary rather than editing
them (they are out of scope).

## Test plan

Create `tests/test_edge_timestamp_ordering.py` with
`pytestmark = pytest.mark.unit`.

Model the structure on `tests/producers/github/test_github_event_time.py`
(module docstring, `_UTC = timezone.utc`, plain asserts, no fixtures).

Import the helper directly:
`from connectors.neo4j_db.models import _ordered_timestamp_bounds`.

For the warning tests, use pytest's `caplog` at `WARNING` level with
`propagate` left on; the shared logger in `common.logger` writes through
Python's `logging`, and `tests/producers/github/test_github_event_time.py`
already asserts on log records (`caplog`) — follow that pattern.

Cover:
- **The regression this plan fixes**: a list whose string order is the
  *reverse* of its chronological order. Use
  `["2026-03-01T10:00:00+00:00", "2026-03-01T15:00:00+05:30"]` — the second
  value is the *earlier* instant (`15:00+05:30` == `09:30Z`) but the
  lexicographically *larger* string. Assert `first_at` is the `+05:30` value
  and `last_at` is the `+00:00` value. This example is mandatory in the test
  suite, because it is the only shape that **fails under the old
  `min()`/`max()` implementation**: verify that by eye — naive `min()`/`max()`
  return these two in the opposite order, so a helper that forgot to parse
  would fail the test.
  Do **not** substitute two values for the *same instant* (e.g. `10:00+00:00`
  and `15:30+05:30`) as the regression case: they are inherently
  indistinguishable by any comparison rule, so both the old and new code pass
  — such a pair tests determinism, not ordering.
- **Determinism**: a same-instant pair with different offsets, e.g.
  `["2026-03-01T10:00:00+00:00", "2026-03-01T15:30:00+05:30"]`, must return a
  stable result across repeated calls (the `(timestamp, text)` sort key
  guarantees this). This is a separate test from the regression above.
- A mixed-offset list already covered by the regression case above; no separate
  fixture needed.
- A list of one value returns that value for both bounds.
- An empty list returns `(None, None)`.
- A mixed list containing an unparseable value (`"not-a-date"`) returns the
  parseable bounds and **never** returns the unparseable text — this is the
  guarantee that `datetime($x)` in Cypher can never receive text it would reject.
  Assert with `caplog.at_level(logging.WARNING)` that exactly one
  `"Dropping unparseable interaction timestamp"` record was emitted.
- A value that is whitespace-only or `""` is skipped, and **emits no warning**
  (it is "no data", not "bad data") — assert `caplog` recorded nothing and the
  other bounds are returned unchanged.
- A list where *every* value is unparseable returns `(None, None)` and logs one
  warning per bad value.
- A naive ISO value (`"2026-03-01T10:00:00"`) is treated as UTC.

**Verify**: `pytest -m unit tests/test_edge_timestamp_ordering.py -q` → all pass;
then `pytest -m unit tests -q` → no regressions.

## Done criteria

Machine-checkable. ALL must hold:

- [ ] `pytest -m unit tests -q` exits 0
- [ ] `pytest -m unit tests tests/test_edge_timestamp_ordering.py -q` exits 0 and the new file exists
- [ ] `grep -n 'min(timestamps)\|max(timestamps)' src/connectors/neo4j_db/models.py` returns no matches
- [ ] `mypy src/` exits 0
- [ ] `pylint src --score=y` reports ≥ 10.0
- [ ] `flake8` exits 0
- [ ] The `datetime($first_at)` / `datetime($last_at)` Cypher writes are unchanged, and `git diff` shows only four things: the two new import lines, the new helper, the two replaced comparison lines, and the `plans/README.md` status row
- [ ] No files outside the in-scope list are modified (`git status`)
- [ ] `plans/README.md` status row updated

## STOP conditions

Stop and report back (do not improvise) if:

- The code at `src/connectors/neo4j_db/models.py:1896-1917` doesn't match the
  excerpt (the codebase has drifted since this plan was written).
- A step's verification fails twice after a reasonable fix attempt.
- The `timestamps` list can contain non-string, non-`Any` values that break the
  `str(value)` coercion in a way that changes existing behaviour — report what
  the actual types are.
- You find that `first_interaction_at` / `last_interaction_at` are written
  anywhere else with a different ordering assumption.
- `mypy src/` objects to the helper's return type — report the exact error
  rather than widening it to `Any` everywhere.
- `pylint` reports an import-order violation (`wrong-import-order`) for the new
  `from common.logger import logger` line — report the exact message instead of
  guessing at the ordering; the precedent is `src/connectors/commons/person_cache.py`
  (stdlib, then `common.*`, then `connectors.*`).
- Importing `models.py` in a *test* fails with `ModuleNotFoundError: common` —
  that means the runner is missing `PYTHONPATH=src`; check `pytest.ini` rather
  than adding a `sys.path` hack.

## Maintenance notes

- **Relationship to plan 073**: 073 stops the epoch sentinel reaching these
  values (its lexicographic position made it always the minimum). This plan
  fixes the comparison so a mixed-offset value cannot swap the bounds. Both are
  needed; neither alone is sufficient.
- **Why the parameters stay strings**: the Cypher uses `datetime($first_at)`,
  which parses ISO text. Converting the Python side to `datetime` objects would
  require a different Neo4j parameter type and is unnecessary for correct
  ordering.
- **Reviewer should scrutinise**: that the sort key is the tuple
  `(timestamp, text)`, not a bare float — the `text` tiebreaker is what makes
  two same-instant values deterministic. Unparseable values are **dropped**
  before the sort, so they can never pin `first_at`; do not "improve" this by
  making them sort last — Cypher's `datetime($x)` would then raise on them.
- **Deferred**: existing aggregated edges with swapped bounds are not recomputed
  by this plan. A re-aggregation pass is out of scope; note in the PR whether a
  backfill is wanted.
