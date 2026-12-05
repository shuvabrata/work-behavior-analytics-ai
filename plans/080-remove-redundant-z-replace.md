# Plan 080: Drop the redundant `Z`-to-`+00:00` replace from ISO parsing

> **Executor instructions**: Follow this plan step by step. Run every
> verification command and confirm the expected result before moving to the
> next step. If anything in the "STOP conditions" section occurs, stop and
> report — do not improvise. When done, update the status row for this plan
> in `plans/README.md` — unless a reviewer dispatched you and told you they
> maintain the index.
>
> **Drift check (run first)**: `git diff --stat 6baa9c4c..HEAD -- src/`
> **One expected result, not drift:** `src/connectors/neo4j_db/models.py` will
> appear in that output — plan 075 landed after this plan's `Planned at` SHA and
> changed that file. It is **out of scope** for this plan; ignore it. Any *other*
> file appearing means the tree drifted — then compare the "Current state"
> excerpts against the live code before proceeding, and on a mismatch treat it as
> a STOP condition.

## Status

- **Priority**: P3
- **Effort**: S
- **Risk**: LOW
- **Depends on**: plans/075-edge-timestamp-datetime-comparison.md (DONE — it removed the same idiom from `neo4j_db/models.py`)
- **Category**: tech-debt
- **Planned at**: commit `6baa9c4c`, 2026-12-06

## Why this matters

Twenty-two call sites wrap `datetime.fromisoformat` in
`.replace("Z", "+00:00")`. The replace exists to make a trailing `Z` (Zulu /
UTC designator) parseable, and it was needed on **Python 3.10 and earlier**,
where `fromisoformat` rejected `Z`. Support for `Z` landed in **3.11**.

Every runtime in this repository is **3.14**: all seven Dockerfiles build from
`python:3.14.2-slim`, and all five CI jobs pin `python-version: "3.14"`. On
3.14 the replace is a **provable no-op** — verified on every input shape these
sites actually receive, with zero divergences (see "The proof" below). It is
dead code that reads as though it were load-bearing.

Two sites carry comments that state the now-false rationale explicitly, which
is worse than the dead line alone: a reader trusts the comment and concludes
the shim is required.

What improves when this lands: the parse call reads as what it is, the two
misleading comments go, and a future reader cannot mistake a 3.10 shim for a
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

22 occurrences across 17 files, all under `src/`. Regenerate this list with:

```bash
grep -rn --include='*.py' 'replace("Z", "+00:00")' src/
```

**Producers — `src/connectors/` (11 files, 12 occurrences):**

| File | Line(s) |
|---|---|
| `src/connectors/producers/jira/main.py` | 124, 153 |
| `src/connectors/producers/github/build_team_signal.py` | 32 |
| `src/connectors/producers/github/build_repository_signal.py` | 28 |
| `src/connectors/producers/github/build_pull_request_signal.py` | 40 |
| `src/connectors/producers/github/build_commit_signal.py` | 36 |
| `src/connectors/producers/github/build_file_signal.py` | 40 |
| `src/connectors/producers/github/build_person_signal.py` | 29 |
| `src/connectors/producers/github/build_issue_signal.py` | 277 |
| `src/connectors/producers/confluence/confluence_helpers.py` | 25 |
| `src/connectors/producers/confluence/main.py` | 102 |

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

### Two comments to delete

These are the only comments adjacent to any site, and both state a rationale
that no longer holds. Delete the comment line along with the replace — leaving
either one in place is a false statement about the code.

`src/connectors/producers/jira/main.py:123`:

```python
            # Strip trailing Z or +00:00 variants handled by fromisoformat in Python 3.11+
```

`src/ui/pages/connectors/callbacks.py:526`:

```python
                    # Replace 'Z' with '+00:00' for compatible ISO parsing in Python 3.10 and older
```

Do **not** replace them with a new comment. The line is self-evident once the
replace is gone.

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
| Targeted producer tests | `pytest -m unit tests/producers -q` | all pass |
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
- The 17 files listed in "The sites" above.
- `tests/producers/github/test_github_event_time.py` (extend — see Test plan)
- `tests/producers/confluence/test_event_time.py` (extend — see Test plan)

**Out of scope** (do NOT touch, even though they look related):
- `src/connectors/neo4j_db/models.py` — its instance was already removed by
  plan 075. If a `replace("Z"` still appears there, STOP and report; do not
  "finish the job".
- **`except (ValueError, TypeError)` clauses.** Several producer helpers catch
  `TypeError` alongside `ValueError`. Whether that branch is reachable differs
  per site and is **not** established by this plan. Leave every `except` clause
  exactly as it is.
- **Consolidating the nine near-identical producer helpers.** Nine sites repeat
  the same four-line `try` / `return ts if ts.tzinfo else …` / `except` block.
  Extracting a shared helper is a separate refactor with its own risk. Do not
  do it here; note it in your report if you agree it is warranted.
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
(producers, then UI, then comments, then tests) so a failure is easy to
localize.

### 1. Remove the replace from the producer sites

Apply shape A to the 12 producer occurrences in the 11 files listed above.
Two of them are in `src/connectors/producers/jira/main.py` (lines 124 and 153)
— do not stop after the first.

Delete the `jira/main.py:123` comment at the same time.

**Verify**: `grep -rn --include='*.py' 'replace("Z", "+00:00")' src/connectors/` → no matches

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
1348-1355 for filter normalization, `src/ui/components/common.py:845` contains
the literal text `normalized = log(weight + 1) / log(...)` inside a docstring,
and `normalized_weight` appears across the collaboration-network and graph
pages. None of those are in scope.

### 3. Confirm no site was missed

**Verify**: `grep -rn --include='*.py' 'replace("Z"' src/` → no matches
**Verify**: `grep -rn --include='*.py' 'replace("Z"' . --exclude-dir=.venv --exclude-dir=.git` → no matches outside `src/` too (this should already hold; confirm it)

## Test plan

The removal is a proven no-op, so these tests do not "prove the change" — they
**pin that `Z` still parses**, which is the only way this change could
regress. Four helpers currently have **no** `Z`-suffixed test coverage at all,
so a regression there would be silent.

**Already covered — do not duplicate:** `tests/producers/jira/test_event_time.py`
and `tests/producers/confluence/test_event_time.py` already exercise
`Z`-suffixed input against their helpers, and
`tests/producers/github/test_github_event_time.py` already covers
`_pr_event_time`, `_parse_event_time`, `_commit_event_time` and
`_repo_event_time`.

**Add coverage for the four uncovered helpers:**

- `src/connectors/producers/github/build_team_signal.py` → `_team_event_time`
- `src/connectors/producers/github/build_file_signal.py` → `_file_event_time`
- `src/connectors/producers/github/build_person_signal.py` → `_person_event_time`

Add a class to `tests/producers/github/test_github_event_time.py` (extend the
existing file; do not create a new one) with one test per helper asserting a
`Z`-suffixed input parses to the expected UTC `datetime`. Model the structure
on the existing `TestCommitEventTime` class in that file — same import style,
same `_UTC = timezone.utc` constant, plain asserts, no fixtures.

- `src/connectors/producers/confluence/confluence_helpers.py` → `_parse_last_modified`
  (currently **untested entirely**)

Add a class to `tests/producers/confluence/test_event_time.py` (extend) with
two tests: a `Z`-suffixed `version.when` returns the expected aware `datetime`,
and a missing `version.when` returns `None`. `_parse_last_modified` takes a
content dict — pass `{"version": {"when": "..."}}`.

Every new test needs `@pytest.mark.unit` (or the module's existing
`pytestmark`). Unmarked tests are silently skipped by `pytest -m unit tests`.

**Verify**: `pytest -m unit tests/producers -q` → all pass, including the new tests

## Done criteria

Machine-checkable. ALL must hold:

- [ ] `grep -rn --include='*.py' 'replace("Z"' src/` returns no matches
- [ ] `pytest -m unit tests -q` exits 0
- [ ] `pytest -m unit tests/producers -q` exits 0 and the new tests exist and pass
- [ ] `mypy src/` exits 0
- [ ] `pylint src --score=y` reports ≥ 10.0
- [ ] The two comments named in "Two comments to delete" are gone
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
  parse breaks for `Z`-suffixed input — but note the failure mode is safe:
  the producers fall back to the epoch sentinel with a warning, and the UI
  helpers return `None` / `""`. It would surface as a visible warning, not
  silent corruption.
- **The `except (ValueError, TypeError)` question is deliberately left open.**
  Several producer helpers catch `TypeError` around a parse whose argument is
  not pre-coerced with `str()`. Plan 075 removed an unreachable `TypeError`
  branch in `neo4j_db/models.py` because `str(value)` preceded the call there.
  That reasoning does **not** transfer automatically to the producer helpers,
  which call `.replace()` on the raw value. A follow-up should establish
  reachability per site before touching any `except`.
- **Reviewer should scrutinise:** that the diff is purely mechanical — no
  reflowed lines, no renamed variables, no touched `except` clause. The only
  non-mechanical edits permitted are the four dead locals inlined in shape B/C
  and the two deleted comments.
- **Deferred:** the nine near-identical producer timestamp helpers are a
  consolidation candidate (same four-line body, same `_EPOCH` fallback). Not
  in this plan; it needs its own test baseline first.
- **Deferred:** `docs/` was swept — no design doc states that the `Z` replace
  is required, so no documentation change accompanies this plan.
