# Plan 071: Make simulated Confluence page versions chronological

> **Executor instructions**: Follow this plan step by step. Run every
> verification command and confirm the expected result before moving to the
> next step. If anything in the "STOP conditions" section occurs, stop and
> report — do not improvise. When done, update the status row for this plan
> in `plans/README.md` — unless a reviewer dispatched you and told you they
> maintain the index.
>
> **Drift check (run first)**: `git diff --stat HEAD -- src/connectors/producers/simulator/generate/confluence.py tests/test_simulation_generate.py`
> If either file changed since this plan was written, compare the "Current
> state" excerpts against the live code before proceeding; on a mismatch,
> treat it as a STOP condition.

## Status

- **Priority**: P2
- **Effort**: S
- **Risk**: LOW
- **Depends on**: none
- **Category**: bug
- **Planned at**: commit `f6074b5e`, 2026-12-05

## Why this matters

The simulator gives a Confluence page (or blogpost) several version signals.
Each version's `event_time` is drawn independently, so version 3 can land
*before* version 2. The corpus is then published in `event_time` order, and the
consumer's `merge_page` / `merge_blogpost` are last-writer-wins, so the node
ends up stored at the **lower** version with an earlier `last_updated_at`.

Measured on `acme-small`: **27 of 396 multi-version pages (6.8%)** have an
inverted version order. This is not a pipeline defect — real Confluence version
history is chronological — so the simulator is emitting data that cannot occur
naturally, which is exactly what it exists to avoid. The affected node also
feeds the `page_edit_churn_hotspots` catalog query, which ranks pages by
`p.version`.

## Current state

`src/connectors/producers/simulator/generate/confluence.py`:

```python
_VERSION_PATTERN: tuple[int, ...] = (1, 1, 1, 1, 1, 1, 2, 2, 2, 3)


def _update_time(
    rng: random.Random, context: GenerationContext, created: datetime, version: int
) -> datetime:
    candidate = created + timedelta(days=rng.randint(2, 45) * version)
    limit = structural_time(context.org.window_end)
    return min(candidate, limit)
```

Both `_page_signals` and `_blog_signals` call it the same way, once per version:

```python
        rng = context.rng("page-signal", definition.page_id)
        for version in range(1, definition.versions + 1):
            event_time = (
                definition.created
                if version == 1
                else _update_time(rng, context, definition.created, version)
            )
```

The multiplier `* version` does not make the result monotonic, because
`rng.randint(2, 45)` is a fresh independent draw per version: version 2 can draw
40 (created + 80 days) while version 3 draws 5 (created + 15 days).

The consumer confirms the harm — `merge_page` sets the node unconditionally:

```python
    if _has_value(props, 'last_updated_at'):
        set_clauses.append("p.last_updated_at = datetime($last_updated_at)")
    ...
    if _has_value(props, 'version'):
        set_clauses.append("p.version = $version")
```

`generate/corpus.py` sorts the whole corpus by `event_time` before publishing,
so the lower version is applied last and wins.

Repo conventions: `from common.logger import logger`; no "what" comments;
module-level `pytestmark = pytest.mark.unit` on tests; mypy strict.

## Commands you will need

| Purpose | Command | Expected on success |
|---|---|---|
| New/related unit tests | `pytest -m unit tests/test_simulation_generate.py -q` | all pass |
| Full unit suite | `pytest -m unit tests -q` | 0 failed, ≥ the pre-change passed count |
| Typecheck | `mypy src/` | exit 0 |
| Lint | `pylint src --score=y` | ≥ 10.0 |
| Style | `flake8 src/connectors/producers/simulator/` | exit 0 |

## Scope

**In scope**:
- `src/connectors/producers/simulator/generate/confluence.py`
- `tests/test_simulation_generate.py`

**Out of scope** (do NOT touch):
- `src/connectors/neo4j_db/models.py` — last-writer-wins is the pipeline's
  documented behaviour; the fix is to emit chronological data, not to add an
  ordering guard to the sink.
- `src/connectors/consumers/**` — the consumer is correct as written.
- `_VERSION_PATTERN` and `_version_count` — the version *counts* are fine; only
  the timestamps are wrong.
- Any other generator (`github.py`, `jira.py`) — they do not emit versions.

## Steps

### Step 1: Advance each version from the previous one

Two changes are needed. The first removes the inversion caused by independent
per-version draws; the second removes the inversion caused by the window cap
sitting *before* a last-day page's creation time.

**1a — step forward from the previous version.** Change `_update_time` to take
the previous version's timestamp and add a single non-negative step, with a
floor that guarantees the result is never earlier than `previous`:

```python
def _update_time(
    rng: random.Random, context: GenerationContext, previous: datetime
) -> datetime:
    candidate = previous + timedelta(days=rng.randint(2, 45))
    limit = _window_limit(context)
    return max(previous, min(candidate, limit))
```

Then in both `_page_signals` and `_blog_signals`, carry the timestamp forward
instead of recomputing from `definition.created`:

```python
        current = definition.created
        for version in range(1, definition.versions + 1):
            if version > 1:
                current = _update_time(rng, context, current)
            event_time = current
```

**1b — raise the cap to end-of-day, and floor the result at `previous`.** The
09:00 sentinel from `structural_time(day)` is *before* the latest possible
creation time on the window's last day. `sample_event_time` draws any hour, and
in a positive-offset timezone a late local hour converts past midnight UTC, so a
page can be created after the window's final day ends. Measured on
`acme-default`: one Page with `created = 2026-07-01 00:01:46 UTC` against a
window ending `2026-06-30`. With a cap below `created`, `min(created + n, limit)`
returns `limit < created`, so version 2 lands **before** version 1.

Add a module-level helper next to `_update_time` and use it as the cap:

```python
def _window_limit(context: GenerationContext) -> datetime:
    return datetime.combine(
        context.org.window_end, time(23, 59, 59), tzinfo=timezone.utc
    )
```

`time` and `timezone` are **not** currently imported in this module — only
`datetime` and `timedelta` are. Add them to the existing `from datetime import
...` line. Leave `structural_time` itself alone; it is still used for
`window_start` in `_structural_signals`.

The end-of-day cap alone is not sufficient, because of the past-midnight case
above; that is what the `max(previous, ...)` floor in 1a covers. Together,
`v1 <= v2 <= v3 <= ...` holds unconditionally: each step is `previous +` a
non-negative number of days, and the floor means the cap can never move a
timestamp earlier than its predecessor — including when `previous` is already
past the window. Keep everything else — the `rng` stream, the relationship
building, the `build_signal` call — unchanged.

**Verify**: `mypy src/` exit 0; `pylint src --score=y` ≥ 10.0;
`flake8 src/connectors/producers/simulator/` exit 0.

**Verify**: `grep -c "structural_time(context.org.window_end)" src/connectors/producers/simulator/generate/confluence.py`
→ `0` (the 09:00 cap is no longer used for page versions).

### Step 2: Regression test that fails on the old behaviour

Add to `tests/test_simulation_generate.py` (it already has `pytestmark =
pytest.mark.unit` and a pinned-window `_small()` helper; reuse them):

- **Versions are chronological per entity**: build the corpus, group `Page` and
  `Blogpost` signals by `(source, entity_type, id)`, and assert that sorting by
  `attributes.version` yields `event_time` values in non-decreasing order. Cover
  both entity types.
- **Multi-version entities exist in the fixture**: assert at least one grouped
  entity has more than one version, so the test cannot pass by having nothing to
  check.
- **Version 1 is the earliest**: for each multi-version entity, the
  `version == 1` signal's `event_time` is the minimum of that entity's times.

**Verify**: `pytest -m unit tests/test_simulation_generate.py -q` → all pass.

### Step 2b: Direct test for the `previous > limit` case

The corpus-based tests above cannot be relied on to exercise a page created after
the window ends — that happens roughly once in 600,000 signals on `acme-default`,
and never in the `acme-small` fixture. Test `_update_time` directly instead, so
the guard is covered deterministically and fast (do **not** generate an
`acme-default` corpus in a test: it takes ~93 seconds).

Add to `tests/test_simulation_generate.py`:

- Build a minimal `GenerationContext` (or the smallest stand-in the function
  needs — it only reads `context.org.window_end`).
- Call `_update_time` with a `previous` **after** `_window_limit(context)` (e.g.
  one minute past the window end) and assert the result is `>= previous`, not
  clamped below it.
- Call it with a normal `previous` inside the window and assert the result is
  `>= previous` and `<= _window_limit(context)`.
- Loop several times and assert the sequence is non-decreasing, so the test
  would fail against the `min(candidate, limit)`-only body.

**Verify**: `pytest -m unit tests/test_simulation_generate.py -q` → all pass,
including the new direct tests.

### Step 3: Confirm the test actually catches the bug

Temporarily restore the old `_update_time` body (`created + timedelta(days=
rng.randint(2, 45) * version)`) and the old call sites, run the new test, and
confirm it **fails**. Restore the fix and re-run → passes. Report both
observations with the failure message.

**Verify**: `grep -n "days=rng.randint(2, 45)" src/connectors/producers/simulator/generate/confluence.py`
→ exactly one match, with no `* version` multiplier.

## Test plan

New tests in `tests/test_simulation_generate.py` as described in Step 2. The
"multi-version entities exist" assertion is what keeps the chronological check
honest — without it a corpus with only single-version pages would pass
vacuously.

## Done criteria

- [ ] `grep -c "randint(2, 45) \* version" src/connectors/producers/simulator/generate/confluence.py` returns `0`
- [ ] `grep -c "structural_time(context.org.window_end)" src/connectors/producers/simulator/generate/confluence.py` returns `0`
- [ ] The count of multi-version Page/Blogpost entities with an inverted version order is `0`
      (check `acme-small`; `acme-default` is the slow cross-check, ~93 s to generate — run it
      once at the end if time allows, expecting `0`)
- [ ] `pytest -m unit tests/test_simulation_generate.py -q` exits 0 with the new tests present
- [ ] The new chronological test fails against the old `_update_time` (non-vacuousness confirmed)
- [ ] `pytest -m unit tests -q` exits 0 with 0 failed
- [ ] `mypy src/` exits 0; `pylint src --score=y` ≥ 10.0;
      `flake8 src/connectors/producers/simulator/` exits 0
- [ ] No file outside the in-scope list is modified (`git status`)
- [ ] `plans/README.md` status row updated

## STOP conditions

Stop and report if:

- `_update_time` or its call sites do not match the excerpts above.
- `structural_time(context.org.window_end)` is not a fixed per-org value (the
  monotonicity argument depends on `limit` being constant within a run).
- The existing `test_simulation_histogram.py` golden histogram changes as a
  result of this fix — that would mean version timestamps feed the histogram,
  which this plan assumes they do not; report the diff rather than updating the
  golden file.
- Making versions chronological appears to require changing the corpus sort or
  the sink.
- After both 1a and 1b, any multi-version entity still has an inverted order.
  Report the entity, its version timestamps, and its `created` value — do not
  loosen the test or add further caps on your own initiative.

## Maintenance notes

- The invariant to preserve: for any entity with multiple versions, the signal
  with the higher `attributes.version` is published later. If a future change
  makes version timestamps independent again, the last-writer-wins sink will
  silently store the wrong version.
- A reviewer should check the tests assert both entity types and that the
  multi-version precondition is asserted, not assumed.
- Deferred: nothing. The `min(..., limit)` cap can make several versions share
  `limit`; the corpus sort is stable, so the highest version is still applied
  last.
## Execution record

### 2026-12-05 — COMPLETE, after two plan revisions

Two rounds of the plan were wrong before the third held, and the executor's
tests caught both. Recorded here because the reasoning matters for anyone
touching `_update_time` again.

**Round 1 — plan's fix was incomplete.** The prescribed body
(`previous + timedelta(days=rng.randint(2, 45))`, capped at
`structural_time(window_end)`) took inversions from 27 to 4 on acme-small, not
to 0. The cap is `09:00 UTC` on the window's last day, and pages can be created
later that day, so `created > limit` and the cap moved v2 *before* v1. The
executor stopped rather than improvise, which was correct.

**Round 2 — still incomplete.** Raising the cap to end-of-day fixed acme-small
(0/396) but not acme-default, where one Page was created at
`2026-07-01 00:01:46 UTC` — past the window, because a late local hour on the
last day converts past midnight UTC in a positive-offset timezone. Found by
re-measuring acme-default rather than trusting the acme-small result.

**Round 3 — the fix that holds.** `max(previous, min(candidate, limit))`. The
floor makes the sequence non-decreasing by construction, independent of where
`created` lands, so no timestamp the sampler can produce will invert it.

Final state, verified by the reviewer:

- `_update_time` returns `max(previous, min(candidate, limit))`; the cap is
  `_window_limit` (end of the window's last day, UTC).
- Both `_page_signals` and `_blog_signals` carry the timestamp forward.
- 0 inverted on acme-small (396 multi-version entities) and acme-default
  (4141), re-measured independently.
- Seven new tests: corpus-level chronological and v1-earliest checks for Page
  and Blogpost (each asserting multi-version entities exist), and three direct
  `_update_time` tests including the past-window case. The direct tests are the
  only deterministic coverage of that case — it is ~1 in 621k signals on
  acme-default and absent from acme-small, and an acme-default corpus takes
  ~93 s, so it cannot be a test.
- Gates: mypy clean, pylint 10.00/10, scoped flake8 clean, `pytest -m unit
  tests -q` 2953 passed / 2 skipped, golden histogram unchanged.

**Known, not fixed here:** `sample_event_time` can emit timestamps outside the
window in positive-offset timezones. Only the page/blogpost version path clamps
against the window, so this is currently confined to it, but any future clamp
added to another generator needs the same `max(previous, ...)` shape.
