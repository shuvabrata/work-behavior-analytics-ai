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
A `+05:30` value and a `+00:00` value for the same instant compare as different
strings, so `first_interaction_at` and `last_interaction_at` can be **swapped** —
silently, with no error. Those two properties are surfaced in the UI
(`src/ui/pages/search.py` renders `last_interaction_at`), so the user sees the
wrong "last interacted" date.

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

- The file already has module-level helpers with full annotations and a
  `logger` import. Match that style.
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

Add a module-level helper near the other private helpers at the top of
`src/connectors/neo4j_db/models.py` (the file already imports `datetime`; if
`timezone` is not imported, add it to that import):

```python
def _ordered_timestamp_bounds(values: list[Any]) -> tuple[Optional[str], Optional[str]]:
    """Return ``(earliest, latest)`` ISO strings from *values*, chronologically.

    Compares parsed instants, not raw strings: ISO-8601 text only sorts
    chronologically when every value shares one UTC offset.

    Unparseable values are **dropped**, not returned — the result is fed to
    Cypher's ``datetime($x)``, which raises on text it cannot parse.  Dropping
    is safe: a malformed edge simply does not contribute a bound.
    Returns ``(None, None)`` when *values* is empty or nothing parses.
    """
    parsed_values: list[tuple[float, str]] = []
    for value in values:
        text = str(value)
        try:
            parsed = datetime.fromisoformat(text.replace("Z", "+00:00"))
        except (ValueError, TypeError):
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

Note the deliberate behaviour change: an unparseable value is no longer passed
through to Cypher. Today `min()` over strings would return it and
`datetime($x)` would raise, failing the whole aggregation — dropping it is
strictly safer.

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

Cover:
- **The regression this plan fixes**: two values for the *same instant* with
  different offsets — e.g. `"2026-03-01T10:00:00+00:00"` and
  `"2026-03-01T15:30:00+05:30"` — must not reorder a third, genuinely later
  value. Assert that `first_at` is the chronologically earliest and `last_at`
  the latest, and demonstrate the case where naive string `min()`/`max()` would
  have chosen differently (add an assertion on the *raw string* ordering in a
  comment or a separate test to document why the fix is needed).
- A mixed-offset list where the correct earliest is **not** the string-smallest.
- A list of one value returns that value for both bounds.
- An empty list returns `(None, None)`.
- A mixed list containing an unparseable value (`"not-a-date"`) returns the
  parseable bounds and **never** returns the unparseable text — this is the
  guarantee that `datetime($x)` in Cypher can never receive text it would reject.
- A list where *every* value is unparseable returns `(None, None)`.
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
- [ ] The `datetime($first_at)` / `datetime($last_at)` Cypher writes are unchanged (`git diff` shows only the comparison lines and the new helper)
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

## Maintenance notes

- **Relationship to plan 073**: 073 stops the epoch sentinel reaching these
  values (its lexicographic position made it always the minimum). This plan
  fixes the comparison so a mixed-offset value cannot swap the bounds. Both are
  needed; neither alone is sufficient.
- **Why the parameters stay strings**: the Cypher uses `datetime($first_at)`,
  which parses ISO text. Converting the Python side to `datetime` objects would
  require a different Neo4j parameter type and is unnecessary for correct
  ordering.
- **Reviewer should scrutinise**: that the sort is total (the `str` tiebreaker
  is present) and that unparseable values sort *last* rather than first — the
  latter would silently pin `first_at` to garbage.
- **Deferred**: existing aggregated edges with swapped bounds are not recomputed
  by this plan. A re-aggregation pass is out of scope; note in the PR whether a
  backfill is wanted.
