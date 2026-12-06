# Plan 077: Make the Elasticsearch `event_time` field tolerate a malformed value

> **Executor instructions**: Follow this plan step by step. Run every
> verification command and confirm the expected result before moving to the
> next step. If anything in the "STOP conditions" section occurs, stop and
> report — do not improvise. When done, update the status row for this plan
> in `plans/README.md` — unless a reviewer dispatched you and told you they
> maintain the index.
>
> **Drift check (run first)**: `git diff --stat 304132ff..HEAD -- src/api/scripts/create_es_indexes.py tests/test_create_es_indexes.py`
> If any in-scope file changed since this plan was written, compare the
> "Current state" excerpts against the live code before proceeding; on a
> mismatch, treat it as a STOP condition.

## Status

- **State**: DONE — implemented, all gates green, applied live
- **Priority**: P3
- **Effort**: S
- **Risk**: LOW
- **Depends on**: none
- **Category**: bug (latent robustness)
- **Planned at**: commit `304132ff`, 2026-12-05

Implemented uncommitted on `feature/epoch_date_time_fix`:

- `src/api/scripts/create_es_indexes.py` — `event_time` carries
  `ignore_malformed: True` (matches the other 11 date fields);
  `create_indexes()` docstring documents the in-place `PUT /<index>/_mapping`
  for existing indices.
- `tests/test_es_mapping_dates.py` — new; enumerates date-typed properties from
  the mapping, so a future date field added without the flag fails CI.

Verified: `mypy src/` 377 files clean; `pylint src --score=y` 10.00/10; the new
tests pass (2); `flake8` on both changed files exits 0. Step 4 applied to all 19
live indices and confirmed (see the Step 4 note).

One plan defect, recorded so it is not repeated: the done-criteria listed a bare
repo-wide `flake8` → exit 0, but this repo has 1209 pre-existing flake8 errors
(identical on a clean tree). Scope that gate to changed files in future plans.

## Why this matters

Every date field in the Elasticsearch mappings except one is declared
`ignore_malformed: true`. The exception is `event_time`. The practical effect,
verified against a live index on 2026-12-05:

| Value posted for `event_time` | `{"type":"date"}` (current) | `{"type":"date","ignore_malformed":true}` |
|---|---|---|
| `null` | accepted | accepted |
| a valid ISO timestamp | accepted | accepted |
| `""` or any unparseable string | **HTTP 400 — the entire document is rejected** | accepted; the field is simply not indexed |

So a single malformed `event_time` causes the **whole entity document** to be
dropped from the search index — the entity becomes invisible to search, with no
partial indexing and no per-field degradation. Every other date field degrades
gracefully; only this one is all-or-nothing.

The gap is currently **latent**: `src/connectors/consumers/sinks/elasticsearch_sink.py:62`
writes `signal.event_time.isoformat() if signal.event_time else None`, so the
value is always either a real ISO string or JSON `null`. But the asymmetry looks
like an oversight rather than a decision, and the cost of the failure mode (a
silently unsearchable entity) is high relative to the one-line fix.

Adding the flag to an **existing** field is allowed by Elasticsearch — verified:
`PUT /<index>/_mapping` with the amended property returns `{"acknowledged":true}`.
No reindex is required.

## Current state

`src/api/scripts/create_es_indexes.py:66-73` — the shared mappings. `event_time`
is the only date field without the flag:

```python
_SHARED_MAPPINGS: dict[str, Any] = {
    "properties": {
        # --- Envelope fields ---
        "wba_id":        {"type": "keyword"},
        "source":        {"type": "keyword"},
        "entity_type":   {"type": "keyword"},
        "source_config": {"type": "keyword"},
        "event_time":    {"type": "date"},
        ...
```

Compare the temporal block immediately below (`create_es_indexes.py:120-131`),
where every field carries the flag:

```python
        # --- Temporal fields ---
        "created_at":    {"type": "date", "ignore_malformed": True},
        "updated_at":    {"type": "date", "ignore_malformed": True},
        ...
        "last_updated_at": {"type": "date", "ignore_malformed": True},
```

`create_indexes()` (`create_es_indexes.py:161-181`) creates a fresh index per
`MANAGED_INDEXES` entry and skips any that already exist
(`resource_already_exists_exception`), so changing the mapping constant affects
**newly created** indices only. Existing indices need the `_mapping` update in
Step 2 — the flag cannot be applied by re-running the create script.

## Commands you will need

| Purpose | Command | Expected on success |
|---|---|---|
| Unit tests (regression gate) | `pytest -m unit tests -q` | all pass |
| ES index coverage tests | `pytest -m unit tests/test_es_index_coverage.py -q` | all pass |
| Typecheck | `mypy src/` | exit 0, no errors |
| Lint | `pylint src --score=y` | score ≥ 10.0 |
| Style | `flake8` | exit 0 |

## Scope

**In scope** (the only files you should modify):
- `src/api/scripts/create_es_indexes.py`
- `tests/test_es_mapping_dates.py` (create)

**Out of scope** (do NOT touch, even though they look related):
- `src/connectors/consumers/sinks/elasticsearch_sink.py` — the sink already
  writes `None` for a falsy `event_time`; nothing to change there.
- Any other mapping field — only `event_time` is missing the flag.
- The `MANAGED_INDEXES` list — do not add or remove indices.
- `src/connectors/producers/simulator/**` — excluded from this work.
- A production reindex — Step 2 updates mappings in place; do not rebuild indices.

## Git workflow

- Branch: `advisor/077-es-event-time-ignore-malformed`
- Commit messages: plain imperative sentences (match `git log`).
- Do NOT push or open a PR unless the operator instructed it.

## Steps

### Step 1: Add the flag to the mapping constant

In `src/api/scripts/create_es_indexes.py`, change the `event_time` entry so it
matches the convention used by every other date field:

```python
        "event_time":    {"type": "date", "ignore_malformed": True},
```

**Verify**: `grep -n '"event_time"' src/api/scripts/create_es_indexes.py` → one match, and the line contains `ignore_malformed`

### Step 2: Document the in-place update for existing indices

Because `create_indexes()` skips indices that already exist, the constant change
does nothing to a live deployment. Add a short note in the `create_indexes()`
docstring stating that adding `ignore_malformed` to an existing field requires a
`PUT /<index>/_mapping` call (the flag can be added in place; no reindex is
needed). Keep it to two or three lines — do not write a migration script.

**Verify**: `mypy src/ && pylint src --score=y` → exit 0, score ≥ 10.0

### Step 3: Add a mapping regression test

Create `tests/test_es_mapping_dates.py` with
`pytestmark = pytest.mark.unit`. Import the mapping via the package path the
repo uses (code lives in `src/` but imports are top-level — `tests/test_es_index_coverage.py:28`
does `from api.scripts.create_es_indexes import _index_name`, so import
`from api.scripts.create_es_indexes import _SHARED_MAPPINGS`). Then assert:
- Every property whose mapping `type` is `"date"` has `ignore_malformed` set to
  `True` — enumerate them from the mapping dict rather than hardcoding the list,
  so a newly-added date field is covered automatically.
- `event_time` specifically is present, typed `date`, and has the flag (a named
  assertion so the regression this plan fixes is pinned even if the generic
  assertion is later relaxed).

This is a pure data assertion on a module-level dict — no Elasticsearch client,
no network, no live index. `tests/test_create_es_indexes.py` is the existing
exemplar for this style: it imports `_SHARED_MAPPINGS`, binds
`_props = _SHARED_MAPPINGS["properties"]`, and asserts per field — see its
`# --- _SHARED_MAPPINGS — date fields` section for the date-field pattern.

**Verify**: `pytest -m unit tests/test_es_mapping_dates.py -q` → all pass

### Step 4 (operator-only, do not run unattended): apply to live indices

The `_mapping` update touches a running cluster and is therefore **not** part of
the executor's automated steps. Record it here for the operator.

For **each** index in `MANAGED_INDEXES`, apply the amended property, then
confirm it took effect:

```bash
# Apply — add the flag in place. No reindex is required.
curl -s -X PUT 'localhost:9200/<index>/_mapping' \
  -H 'Content-Type: application/json' \
  -d '{"properties":{"event_time":{"type":"date","ignore_malformed":true}}}'

# Confirm.
curl -s 'localhost:9200/<index>/_mapping' | grep -A2 '"event_time"'
```

When the cluster has security enabled (`ELASTIC_PASSWORD` set — see
`_build_client()` in the same script), prefix both with
`-u elastic:$ELASTIC_PASSWORD`; without it the call returns 401.

Do **not** run this yourself; note in your completion report that it is pending
for the operator, listing the indices that need it.

**Applied (operator, 2026-12-06).** Run against the live cluster after the code
change landed, and confirmed per index — all 19 report
`{'type': 'date', 'ignore_malformed': True}`. The cluster was unsecured, so no
`-u` prefix was needed. The set applied is the cluster's actual index list, which
is two larger than `MANAGED_INDEXES`: `github_branch_index` and
`jira_team_index` exist live but are not managed, and carried the identical gap,
so they were included.

## Test plan

- **New tests** in `tests/test_es_mapping_dates.py`:
  - All `date`-typed properties in `_SHARED_MAPPINGS` carry `ignore_malformed`.
  - `event_time` is `date` with `ignore_malformed` (the named regression).
- **Structural pattern**: plain module-level asserts over an imported constant;
  no fixtures. See `tests/test_create_es_indexes.py` — it binds
  `_props = _SHARED_MAPPINGS["properties"]` and asserts per field, and its
  `# --- _SHARED_MAPPINGS — date fields` section is the date-field pattern.
- **Verification**: `pytest -m unit tests/test_es_mapping_dates.py -q` → all pass.

## Done criteria

Machine-checkable. ALL must hold:

- [ ] `pytest -m unit tests -q` exits 0
- [ ] `pytest -m unit tests/test_es_mapping_dates.py -q` exits 0 and the new file exists
- [ ] `mypy src/` exits 0
- [ ] `pylint src --score=y` reports ≥ 10.0
- [ ] `flake8` exits 0
- [ ] `grep -n '"event_time"' src/api/scripts/create_es_indexes.py` shows `ignore_malformed`
- [ ] No files outside the in-scope list are modified (`git status`)
- [ ] `plans/README.md` status row updated

## STOP conditions

Stop and report back (do not improvise) if:

- The `_SHARED_MAPPINGS` dict in `create_es_indexes.py` does not match the
  excerpt (the codebase has drifted).
- A step's verification fails twice after a reasonable fix attempt.
- Any *other* date-typed property turns out to be missing `ignore_malformed` —
  report the full list rather than silently fixing them all (the test in Step 3
  will catch this; report it as a finding).
- `create_indexes()` has gained an `_mapping` update path since this plan was
  written — that would make Step 4 automatable, and the plan should be revised
  rather than executed as written.

## Maintenance notes

- **The test in Step 3 is the durable artifact.** It enumerates date fields from
  the mapping, so any *future* date field added without `ignore_malformed` fails
  CI. Keep the generic assertion; the named `event_time` one is belt-and-braces.
- **Existing deployments need the Step 4 `_mapping` update.** The flag cannot be
  applied by re-running the create script, because existing indices are skipped.
  A reviewer should confirm the operator has done this before considering the
  change live.
- **Why this matters even though it is latent**: `event_time` drives search
  result *sorting* (`src/api/api/search/v1/service.py` sorts on it), so a
  document that failed to index is invisible in search entirely — not merely
  missing one field.
- **Deferred**: whether `event_time` should instead be genuinely nullable in the
  mapping is out of scope; `ignore_malformed` makes the current write pattern
  safe without changing the contract.
