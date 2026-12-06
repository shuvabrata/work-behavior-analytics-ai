# Plan 080: Drop the redundant `Z`-to-`+00:00` replace from ISO parsing

> **Executor instructions**: Follow this plan step by step. Run every
> verification command and confirm the expected result before moving to the
> next step. If anything in the "STOP conditions" section occurs, stop and
> report — do not improvise. When done, update the status row for this plan
> in `plans/README.md` — unless a reviewer dispatched you and told you they
> maintain the index.
>
> **Drift check (run first)**:
> `git diff --stat 0dec6c68..HEAD -- src/common/activity_signal/timestamps.py
> src/connectors/producers/confluence/confluence_helpers.py
> src/connectors/producers/confluence/main.py src/ui/pages/connectors/
> src/ui/pages/timeline/ src/ui/pages/graph/callbacks/catalog.py
> src/ui/pages/search.py src/ui/components/common.py
> tests/producers/confluence/test_event_time.py`
>
> Any file appearing in that output has changed since this plan was written —
> compare the "Current state" excerpts against the live code, and on a mismatch
> treat it as a STOP condition. A clean tree (no output) means the excerpts are
> current.

## Status

- **Priority**: P3
- **Effort**: S
- **Risk**: LOW
- **Depends on**: plans/075-edge-timestamp-datetime-comparison.md (DONE) and
  plans/078-null-event-time-end-to-end.md (DONE — landed in `384568ad`). 078
  removed ten of the sites this plan originally listed and created one new one;
  see "Why this matters".
- **Category**: tech-debt
- **Planned at**: commit `0dec6c68`, 2026-12-06

## Why this matters

Twenty-two call sites wrapped `datetime.fromisoformat` in
`.replace("Z", "+00:00")`. The replace exists to make a trailing `Z` (Zulu /
UTC designator) parseable, and it was needed on **Python 3.10 and earlier**,
where `fromisoformat` rejected `Z`. Support for `Z` landed in **3.11**.

Every runtime in this repository is **3.14**: all seven Dockerfiles build from
`python:3.14.2-slim`, and all five CI jobs pin `python-version: "3.14"`. On
3.14 the replace is a **provable no-op** — verified on every input shape these
sites actually receive, with zero divergences (see "The proof" below). It is
dead code that reads as though it were load-bearing.

Plan 078 has already taken ten of those sites: the producers it rewrote now
parse through `src/common/activity_signal/timestamps.py`, which carries a
single copy of the same replace. **14 sites across 10 files remain**, and one
of them is that new module — so this plan closes the sweep and prevents the
next one re-finding a 15th.

One comment still states the now-false rationale explicitly, which is worse
than the dead line alone: a reader trusts the comment and concludes the shim is
required. (The second such comment, in `jira/main.py`, went with its site in
078.)

What improves when this lands: the parse call reads as what it is, the last
misleading comment goes, and a future reader cannot mistake a 3.10 shim for a
correctness requirement. No behaviour changes on any supported runtime.

## Current state

### The proof (do not re-derive; verify it once yourself if you wish)

Run on this repo's interpreter (`.venv`, 3.14.2), comparing
`fromisoformat(x)` against `fromisoformat(x.replace("Z", "+00:00"))`:

| Input | Result |
|---|---|
| `2024-03-15T10:30:00Z` | SAME |
| `2024-03-15T10:30:00.000Z` | SAME |
| `2024-03-15T10:30:00+00:00` | SAME |
| `2024-03-15T10:30:00+05:30` | SAME |
| `2024-03-15T10:30:00` (naive) | SAME |
| `2024-03-15` (date only) | SAME |
| `not-a-date` | SAME (`ValueError` both ways) |
| `""` | SAME (`ValueError` both ways) |

**Zero divergences.** The replace is behaviour-preserving on 3.14.

A reprex you can run to confirm the mechanism:

```python
from datetime import datetime
datetime.fromisoformat("2026-03-01T10:00:00Z")   # 3.14 -> 2026-03-01 10:00:00+00:00
```

### The sites

14 occurrences across 10 files, all under `src/`. Regenerate this list with:

```bash
grep -rn --include='*.py' 'replace("Z", "+00:00")' src/
```

**Shared timestamp module — `src/common/activity_signal/` (1 file, 1 occurrence):**

| File | Line(s) |
|---|---|
| `src/common/activity_signal/timestamps.py` | 29 |

This is the module plan 078 created. `parse_source_timestamp` is now the
canonical ISO parse for every producer, so it is the highest-value single site
in this sweep: leaving it means the next sweep re-finds a 15th site.

**Producers — `src/connectors/` (2 files, 2 occurrences):**

| File | Line(s) |
|---|---|
| `src/connectors/producers/confluence/confluence_helpers.py` | 25 |
| `src/connectors/producers/confluence/main.py` | 105 |

Eight producer files that an earlier revision of this plan listed are **already
clean** — plan 078 routed their parsing through
`common.activity_signal.timestamps`, deleting the replace at each. This
includes all seven `github/build_*_signal.py` files and
`src/connectors/producers/jira/main.py`. Do not go looking for them; if a
`replace("Z"` appears in any of them, the tree has drifted (STOP).

**UI — `src/ui/` (6 files, 10 occurrences):**

| File | Line(s) |
|---|---|
| `src/ui/pages/connectors/callbacks.py` | 527 |
| `src/ui/pages/connectors/components/scan_status.py` | 70, 109, 110 |
| `src/ui/pages/timeline/helpers.py` | 155 |
| `src/ui/pages/timeline/layout.py` | 607, 618 |
| `src/ui/pages/graph/callbacks/catalog.py` | 96 |
| `src/ui/pages/search.py` | 194, 235 |
| `src/ui/components/common.py` | 1003 |

**Line numbers are a lead, not a fact — locate every site by content.**

### Three edit shapes

Most sites are shape A. Two files use shape B and one uses shape C; do not
blindly apply A to all of them.

**Shape A — replace inline in the call (the common case):**

```python
            ts = datetime.fromisoformat(raw.replace("Z", "+00:00"))
```

becomes

```python
            ts = datetime.fromisoformat(raw)
```

**Shape B — assigned to a variable first, then parsed.** Removing the replace
makes the variable pointless; inline it so no dead local is left behind.

`src/ui/pages/graph/callbacks/catalog.py:96-97`:

```python
        normalized = timestamp.replace("Z", "+00:00")
        parsed = datetime.fromisoformat(normalized)
```

becomes

```python
        parsed = datetime.fromisoformat(timestamp)
```

The same shape appears at `src/ui/pages/connectors/callbacks.py:527-528`
(`dt_str`) and `src/ui/pages/connectors/components/scan_status.py:70-71`
(`dt_str`). Both become a single line parsing the original variable.

**Shape C — wrapped in `str()`.** `src/ui/pages/connectors/components/scan_status.py:109-110`:

```python
            s = datetime.fromisoformat(str(start_dt).replace("Z", "+00:00"))
            e = datetime.fromisoformat(str(end_dt).replace("Z", "+00:00"))
```

becomes

```python
            s = datetime.fromisoformat(str(start_dt))
            e = datetime.fromisoformat(str(end_dt))
```

**Keep the `str(...)` wrapper.** `start_dt` / `end_dt` come from a dict and may
not be strings; the wrapper is what makes them parseable, and it is unrelated
to the `Z` handling.

### One comment to delete

This is the only comment left adjacent to any site, and it states a rationale
that no longer holds. Delete the comment line along with the replace — leaving
it in place is a false statement about the code.

`src/ui/pages/connectors/callbacks.py:526`:

```python
                    # Replace 'Z' with '+00:00' for compatible ISO parsing in Python 3.10 and older
```

Do **not** replace it with a new comment. The line is self-evident once the
replace is gone.

(The other such comment, `jira/main.py`'s "Python 3.11+" line, was deleted by
plan 078 together with the site it annotated. There is no comment at
`timestamps.py:29` or at either Confluence site.)

### Repo conventions to follow

- **Do not add comments that describe what the code does.** This repo's rule:
  comments explain *why* only, and a bare `fromisoformat(x)` needs no gloss.
  If you are tempted to write "Python 3.11+ handles Z natively", do not — that
  is exactly the narration this plan removes.
- Match the surrounding indentation and the existing local variable names
  (`ts`, `dt`, `parsed`, `s`, `e`). Do not rename anything.
- Do not reformat untouched lines. Keep the diff to the mechanical removal
  plus the four dead locals in shape B/C.

## Commands you will need

Activate the virtualenv first: `source .venv/bin/activate`.

| Purpose | Command | Expected on success |
|---|---|---|
| Unit tests (regression gate) | `pytest -m unit tests -q` | all pass |
| Targeted event-time tests | `pytest -m unit tests/producers tests/test_activity_signal_models.py -q` | all pass |
| Typecheck | `mypy src/` | exit 0 |
| Lint | `pylint src --score=y` | score ≥ 10.0 |
| Style (informational) | `flake8 <file>` | no NEW violations — see note |

**On `flake8`:** it is **not a CI gate** in this repo (`.github/workflows/pr_checks.yml`
runs pytest, mypy, pylint, bandit and spec-freshness only), and several
in-scope files carry pre-existing violations. Do not attempt to make `flake8`
exit 0, and do not fix violations you did not introduce. If you run it, compare
before/after codes and confirm you added none.

## Scope

**In scope** (the only files you should modify):
- The 10 files listed in "The sites" above.
- `tests/producers/confluence/test_event_time.py` (extend — see Test plan)
- `tests/test_activity_signal_models.py` (extend — see Test plan)

**Out of scope** (do NOT touch, even though they look related):
- `src/connectors/neo4j_db/models.py` — its instance was already removed by
  plan 075. If a `replace("Z"` still appears there, STOP and report; do not
  "finish the job".
- **The eight producer files plan 078 already cleaned** — `jira/main.py` and all
  seven `github/build_*_signal.py` files (`build_commit`, `build_file`,
  `build_issue`, `build_person`, `build_pull_request`, `build_repository`,
  `build_team`). They no longer contain the pattern. Do not restore the replace
  anywhere.
- **`except (ValueError, TypeError)` clauses.** Among the in-scope sites every
  handler catches `ValueError` only, so this question does not arise here. The
  one remaining `except (ValueError, TypeError)` in the producers
  (`jira/map_jira.py:465`) is outside this plan's scope. Leave every `except`
  clause exactly as it is.
- `str(...)` wrappers, `.strip()` calls, and the naive-to-UTC normalization
  (`ts if ts.tzinfo else ts.replace(tzinfo=timezone.utc)`) — all load-bearing,
  all unrelated to `Z`.
- Any change to a function signature, return type, or variable name.

## Git workflow

- Branch: `advisor/080-remove-redundant-z-replace`
- Commit messages: plain imperative sentences (match `git log`, e.g.
  "Time bug for fetch page fixed").
- Do NOT push or open a PR unless the operator instructed it.

## Steps

One implementation section — every edit here is verifiable by command, so
there are no intermediate approval gates. Make the edits in the order below
(shared module and producers, then UI, then the comment, then tests) so a
failure is easy to localize.

### 1. Remove the replace from the shared module and the two producer sites

Apply shape A to the two producer occurrences (`confluence_helpers.py:25`,
`confluence/main.py:105`) and to `src/common/activity_signal/timestamps.py:29`.

At `timestamps.py:29`, the two guards immediately above the call already
establish that `raw` is a non-blank `str`, so the removal is the same proven
no-op — do not add or keep any defensive coercion for it.

There is **no** comment to delete at the producer sites: the `jira/main.py`
"Python 3.11+" comment this plan originally named was deleted by plan 078 along
with the site it annotated.

**Verify**: `grep -rn --include='*.py' 'replace("Z", "+00:00")' src/connectors/ src/common/` → no matches

### 2. Remove the replace from the UI sites

Apply shape A to the single-line sites, and shape B / C where described in
"Three edit shapes":

- shape B (inline the dead local): `catalog.py:96-97`, `callbacks.py:527-528`,
  `scan_status.py:70-71`
- shape C (keep the `str()` wrapper): `scan_status.py:109-110`
- shape A: `timeline/helpers.py:155`, `timeline/layout.py:607` and `:618`,
  `search.py:194` and `:235`, `components/common.py:1003`

Delete the `callbacks.py:526` comment at the same time.

**Verify**: `grep -rn --include='*.py' 'replace("Z", "+00:00")' src/` → no matches
**Verify** (dead locals, run both): 
`grep -rn --include='*.py' -E '^\s*(dt_str|normalized) = (ts|updated_at|timestamp)\.replace' src/ui/` → no matches
`grep -rn --include='*.py' -E 'fromisoformat\((dt_str|normalized)\)' src/ui/` → no matches

Those two greps are deliberately narrow, and both currently return exactly 3
hits (the three sites you are about to change). Do **not** widen them to a bare
`grep 'normalized'` — that is **unsatisfiable** in this codebase and would send
you chasing unrelated code. `src/ui/pages/connectors/callbacks.py` alone uses
`normalized_key` / `normalized_value` / `normalized` at lines 410-414 and
1348-1355 for filter normalization, `src/ui/components/common.py` contains the
literal text `normalized = log(weight + 1) / log(...)` inside a docstring, and
`normalized_weight` appears across the collaboration-network and graph pages.
None of those are in scope.

### 3. Confirm no site was missed

**Verify**: `grep -rn --include='*.py' 'replace("Z"' src/` → no matches
**Verify**: `grep -rn --include='*.py' 'replace("Z"' . --exclude-dir=.venv --exclude-dir=.git` → no matches outside `src/` too (this should already hold; confirm it)

## Test plan

The removal is a proven no-op, so these tests do not "prove the change" — they
**pin that `Z` still parses**, which is the only way this change could
regress. Two sites change code that has **no direct test at all**, so a
regression there would be silent:

- `src/common/activity_signal/timestamps.py` → `parse_source_timestamp`
  (`grep -rn --include='*.py' 'parse_source_timestamp' tests/` → no matches, so
  it is currently untested directly).
- `src/connectors/producers/confluence/confluence_helpers.py` →
  `_parse_last_modified` (likewise no matches under `tests/`).

**Already covered — do not duplicate.** Every `github/build_*_signal.py` helper
and every Jira helper now delegates to `parse_source_timestamp`, and
`tests/producers/github/test_github_event_time.py` (plus the Jira and Confluence
event-time files) already feed `Z`-suffixed input through them. In particular
`TestDatelessEntityEventTime` in the GitHub file already covers
`_team_event_time` and `_person_event_time`, so do **not** add tests for those.

**Add two tests, extending existing files:**

- `tests/test_activity_signal_models.py` — add a class covering
  `parse_source_timestamp` with a `Z`-suffixed input, asserting it returns the
  expected UTC-aware `datetime`; plus one asserting an absent/blank input
  returns `None`. Import it as
  `from common.activity_signal.timestamps import parse_source_timestamp`. That
  file has **no** module-level `pytestmark`; it decorates each test with
  `@pytest.mark.unit`. Match that style — put `@pytest.mark.unit` on each new
  test — and match its import style.
- `tests/producers/confluence/test_event_time.py` — add a class with two tests
  for `_parse_last_modified`: a `Z`-suffixed `version.when` returns the expected
  aware `datetime`, and a missing `version.when` returns `None`. The function
  takes a content dict — pass `{"version": {"when": "..."}}`. That file
  already has `pytestmark = pytest.mark.unit`; add no decorator.

Every new test needs a unit marker (or the module's existing `pytestmark`).
Unmarked tests are silently skipped by `pytest -m unit tests`.

**Verify**: `pytest -m unit tests/producers/confluence/test_event_time.py tests/test_activity_signal_models.py -q` → all pass, including the new tests

## Done criteria

Machine-checkable. ALL must hold:

- [ ] `grep -rn --include='*.py' 'replace("Z"' src/` returns no matches
- [ ] `pytest -m unit tests -q` exits 0
- [ ] `pytest -m unit tests/producers/confluence/test_event_time.py tests/test_activity_signal_models.py -q` exits 0 and the new tests exist and pass
- [ ] `mypy src/` exits 0
- [ ] `pylint src --score=y` reports ≥ 10.0
- [ ] The comment named in "One comment to delete" is gone
- [ ] No `except` clause was modified: `git diff` shows no changed line containing `except`
- [ ] `git diff` shows no change to any `str(...)` wrapper or `.strip()` call
- [ ] No files outside the in-scope list are modified (`git status`)
- [ ] `plans/README.md` status row updated

## STOP conditions

Stop and report back (do not improvise) if:

- Any in-scope file's content does not match the excerpts (the codebase has
  drifted, or line numbers have moved enough that you cannot locate a site by
  content).
- A `replace("Z"` still appears in `src/connectors/neo4j_db/models.py` — that
  would mean plan 075 was reverted; report it rather than editing it.
- A test fails after removing the replace. **This would mean the replace was
  not a no-op at that site** — report the exact input and the two different
  results. Do not re-add the replace and do not weaken the test.
- Removing a shape-B local leaves a variable that is used somewhere else in
  the function (the grep in step 2 will catch this) — report the site.
- You find a site where the replace is applied to something other than a plain
  ISO string variable (e.g. a composed f-string), so the removal is not
  obviously equivalent.
- `mypy` or `pylint` reports a new error you cannot clear without touching an
  out-of-scope file.

## Maintenance notes

- **Why this is safe on this repo and not universally.** `Z` support in
  `fromisoformat` is a 3.11+ feature. This plan is correct *because* every
  runtime here is 3.14. If the project ever supports 3.10 again, the naive
  parse breaks for `Z`-suffixed input — but note the failure mode is safe and
  visible, not silent corruption: a producer would fall to
  `parse_source_timestamp`'s `None`, and `resolve_expected_timestamp` would log
  at **ERROR** ("Expected timestamp missing") while returning `None`; the UI
  helpers return `None` or `""`. Plan 078 retired the epoch sentinel, so no
  fabricated date would be written.
- **Reviewer should scrutinise:** that the diff is purely mechanical — no
  reflowed lines, no renamed variables, no touched `except` clause. The only
  non-mechanical edits permitted are the four dead locals inlined in shape B/C
  and the one deleted comment.
- **Deferred:** `docs/` was swept — no design doc states that the `Z` replace
  is required, so no documentation change accompanies this plan.
