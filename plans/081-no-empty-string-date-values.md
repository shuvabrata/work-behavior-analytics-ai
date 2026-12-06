# Plan 081: Never store `""` in a date value — sweep every layer

> **Executor instructions**: Follow this plan step by step. Run every
> verification command and confirm the expected result before moving to the
> next step. If anything in the "STOP conditions" section occurs, stop and
> report — do not improvise. When done, update the status row for this plan
> in `plans/README.md` — unless a reviewer dispatched you and told you they
> maintain the index.
>
> **Drift check (run first)**:
> `git diff --stat 7a6ee999..HEAD -- src/connectors/producers/ src/connectors/consumers/ src/connectors/neo4j_db/ src/common/activity_signal/ tests/ plans/078-null-event-time-end-to-end.md`
>
> Plan 078 is uncommitted in the working tree at the time this plan was
> written, so a large diff from it is **expected** — 078's own changes are
> the base this plan builds on. Compare the "Current state" excerpts against
> the live code; only a mismatch in *this plan's* cited lines is a STOP.

## Status

- **Priority**: P2
- **Effort**: L
- **Risk**: MEDIUM
- **Depends on**: plan 078 (uncommitted on `feature/epoch_date_time_fix`).
  This plan's excerpts are taken **on top of 078's working-tree state**.
- **Category**: tech-debt / correctness
- **Planned at**: commit `7a6ee999` + plan 078 uncommitted in the tree, 2026-12-06

## Why this matters

Plan 078 established one rule and applied it to `event_time`:

> **Absent means absent.** A date the source does not supply is `None` — never
> a substitute value.

It left the **other** date fields inconsistent. Across four layers, a missing
date is still written as the **empty string** `""`, which is a substitute value
exactly like the epoch sentinel 078 deleted: it is a string where a date should
be, it is not `None`, and it is indistinguishable in the payload from a real
value that happens to be blank. A downstream consumer cannot ask "is this date
absent?" and get a truthful answer.

The goal is mechanical and complete: **no date-typed value is ever `""`.** A
missing date is `None` in the attribute models, `None` in the producer
mapper dicts, `None` in the sink, and `Optional[str]` in the Neo4j node
dataclasses.

### Why this is safe (verified — do not re-derive)

I traced every consumer of every affected field. **No runtime behaviour
changes**, because every sink already treats `""` and `None` identically:

- **Neo4j node properties** — all **23** date setters in
  `src/connectors/neo4j_db/models.py` are guarded by `_has_value(...)`, which
  drops `None`, `""`, and `[]` alike (see `models.py:17-30`). The key is simply
  omitted. Verified by enumerating every `set_clauses.append("<x>.<datefield> …")`
  line and confirming each is preceded by a `_has_value` guard.
- **Elasticsearch** — `created_at` and its siblings are mapped
  `{"type": "date", "ignore_malformed": True}`
  (`src/api/scripts/create_es_indexes.py:121-131`). A `""` and a `None` both
  fail to produce a usable date; neither is indexed as a value. The dedup
  partial-update path (`elasticsearch_sink.py:140`) filters `is not None`,
  so `None` fields are dropped rather than sent.
- **Edge timestamp aggregation** — `_ordered_timestamp_bounds`
  (`neo4j_db/models.py:40-62`) already skips blank values
  (`if not text: continue`), so `""` and `None` both drop out identically.
- **The Confluence body-fetch gate** — `_content_last_updated_at` feeds
  `last_mod_dt` (`confluence/main.py:787-806`). An unknown date must keep
  meaning **fetch the body** (plan 074). Both `""` and `None` yield
  `_parse_datetime(...) -> None` → `fetch_body = True`. **This is the one
  behaviour that must be re-verified, not assumed** — see Step 4.

The one *visible* consequence: `content_hash`
(`activity_writer.py:56-68`) hashes `attributes.model_dump()`, so changing
`""`→`None` changes the hash of any signal carrying an absent date. Existing
rows keep their old hashes; a re-scan of the same content computes a new one
and inserts a new event row. **This plan does not backfill or dedupe those
rows** — see "Maintenance notes".

## Current state

### Layer 1 — the producer mapper dicts (where `""` originates)

`src/connectors/producers/jira/map_jira.py`:

```python
:300        "created_at": fields.get("created", ""),
:301        "updated_at": fields.get("updated", ""),
:340        created_at = fields.get("created", "")   # local, feeds :364-365
:341        updated_at = fields.get("updated", "")
:365        "due_date": due_date or "",
:409        "start_date_iso": sprint_data.get("startDate") or "",
:410        "end_date_iso": sprint_data.get("endDate") or "",
:411        "complete_date_iso": sprint_data.get("completeDate") or "",
:495        "created_at": fields.get("created", ""),
:496        "updated_at": fields.get("updated", ""),
```

Note `:340-341`: these locals feed `map_epic`'s output dict, including
`"start_date": start_date or created_at` (`:364`) and `"due_date": due_date or ""`
(`:365`). Fix the locals and the `due_date` fallback; leave `start_date`'s
`or created_at` fallback logic intact (it is a genuine preference chain, not a
`""` substitute).

**The root of every Jira `""` date is `_date()`** at `map_jira.py:144`:

```python
def _date(value: Optional[str]) -> str:
    """Extract the ``YYYY-MM-DD`` portion from an ISO datetime string or return
    an empty string when the value is absent."""
    return value[:10] if value else ""
```

Change it to return `None` when absent and declare `Optional[str]`:

```python
def _date(value: Optional[str]) -> Optional[str]:
    """Extract the ``YYYY-MM-DD`` portion from an ISO datetime string, or ``None``
    when the value is absent."""
    return value[:10] if value else None
```

This one edit fixes `map_epic`'s `start_date`/`due_date` (`:345`, `:347`,
`:350`) and `map_sprint`'s `start_date`/`end_date`/`complete_date`
(`:404-406`) at once, because every one of them is `_date(...)`. It is
representation-only at runtime — `parse_source_timestamp("")` and
`parse_source_timestamp(None)` both return `None` — but it is exactly the
representation consistency this plan exists to establish.

**Then remove the residual `or ""` on the date keys**, so no date key can hold
`""`:

- `map_epic` `:365` — `"due_date": due_date or ""` → `"due_date": due_date`
- `map_epic` `:364` — `"start_date": start_date or created_at` → leave as is
  (the fallback resolves to `None` once the inputs are `None`)
- `map_sprint` `:409-411` — drop the three `or ""` on the `*_iso` keys.

`SprintAttributes` and `Epic`'s attribute models already coerce with
`or None` (`jira/main.py:531-533`) or accept `Optional`, so they take `None`
without further change.

`src/connectors/producers/github/map_github.py`:

```python
:192        return {"login": "unknown", "name": "Unknown", "email": "", "created_at": ""}
:239            created_at = ""
:241        result = {"login": login, "name": name, "email": email, "created_at": created_at}
:259        return {"login": login, "name": name, "email": email, "created_at": ""}
:261    return {"login": "unknown", "name": "Unknown", "email": "", "created_at": ""}
:451    created_at = issue.created_at.isoformat() if getattr(issue, "created_at", None) else ""
```

`src/connectors/producers/github/process_teams.py:47`:

```python
            team_created_at = ""
```

### Layer 2 — the producer attribute-construction sites

**Status: ALREADY DONE in the working tree** (an earlier partial run applied it).
Verify and move on; do not redo:

- `build_commit_signal.py:58`, `build_issue_signal.py:99`,
  `build_pull_request_signal.py:79` — already `X.get("k") or None`.
- `jira/main.py:259,261,395,396,582` — already `... or None`.
- `build_file_signal.py:94` — `last_updated_at=commit_data["created_at"]`, a
  direct subscript; it inherits `None` automatically once Layer 1 is fixed.
  No edit needed; do not break it.

The sites below are the ones still carrying `""` and are what you must fix.
These pass the mapper's `""` into the now-`Optional` attribute models:

`src/connectors/producers/confluence/main.py`:
- `_content_created_at` (`:184`) and `_content_last_updated_at` (`:197`) return
  `""` in the absent case; their consumer at `:445-446` passes it into the
  `PageAttributes` / `BlogpostAttributes` kwargs.

### Layer 3 — the Elasticsearch sink

`src/connectors/consumers/sinks/elasticsearch_sink.py` carries attributes
through `model_dump()`, so it inherits `None` automatically from Layer 2 —
**no edit needed**. Listed here only so the executor does not "helpfully" add
a coercion.

### Layer 4 — the Neo4j node dataclasses

`src/connectors/neo4j_db/models.py` — date fields typed `str` that must become
`Optional[str]`:

| Class | Line | Field |
|---|---|---|
| `JiraIssueBase` (inherited by `Initiative`) | `247` | `created_at` |
| `JiraIssueBase` | `248` | `updated_at` |
| `Epic` | `353` | `start_date` |
| `Epic` | `354` | `due_date` |
| `Epic` | `355` | `created_at` |
| `Issue` | `419` | `created_at` |
| `Sprint` | `463` | `start_date` |
| `Sprint` | `464` | `end_date` |
| `Repository` | `524` | `created_at` |
| `Commit` | `591` | `created_at` |
| `PullRequest` | `729` | `created_at` |
| `PullRequest` | `730` | `updated_at` |
| `Page` | `812` | `created_at` |
| `Blogpost` | `841` | `created_at` |

`Initiative` inherits `created_at`/`updated_at` from `JiraIssueBase`, so the
two `JiraIssueBase` edits cover it — do not also edit `Initiative`.

**Note the type comments.** Each of these lines carries a trailing comment
such as `# ISO format string (YYYY-MM-DD)`. Keep a comment but make it
accurate for a nullable field — the payload's shape is unchanged, so the
existing text stays correct; only the annotation changes. Do not delete them.

### What does NOT need to change (verified)

- The **23 Neo4j setters** are `_has_value`-guarded — no `models.py` setter edit.
- `elasticsearch_sink.py` — inherits `None` via `model_dump()`.
- `neo4j_sink.py`'s own `attrs.get("created_at", "")` sites — they build node
  dataclasses whose type annotations this plan widens; the `""` default there
  becomes harmless once the dataclass accepts `Optional[str]`. Changing them is
  optional and **out of scope** for this plan (it is a second, redundant
  coercion — see "Out of scope").
- `activity_writer.py` — passes `None` through; `""` never reaches it once
  Layers 1–2 are fixed.
- **Relationship `timestamp` properties** — the Jira sites
  (`jira/main.py:321,481,729,918`) default to `""`. These are *edge properties*,
  not date values on an entity, and plan 078 already established the rule for
  them: a falsy value means **omit the key**, never store a substitute. They
  already behave correctly (an edge with `timestamp: ""` is caught by
  `_ordered_timestamp_bounds`' blank-skip). Plan 078's Step 8 rewrote the two
  sites whose value can be `None` into conditional dicts. **Leave all four
  alone** — touching them is out of scope and risks the DLQ hazard 078
  documents.

## Commands you will need

Activate the virtualenv (`source .venv/bin/activate`). `PYTHONPATH=src` is
required for anything importing app code. The Docker Compose stack is already
running — do **not** run `docker compose up` or `down`.

| Purpose | Command | Expected on success |
|---|---|---|
| Typecheck | `mypy --no-incremental src/` | exit 0 |
| Lint | `pylint src --score=y` | score ≥ 10.0 |
| Unit tests | `pytest -m unit tests -q` | all pass |
| Producer tests | `pytest tests/producers/ -q` | all pass |
| Neo4j tests | `pytest -m neo4j tests -q` | all pass (stack up) |

Use `mypy --no-incremental src/` — an incremental cache can hide a
newly-broken file.

## Scope

**In scope** (the only files you may modify):

- `src/connectors/producers/jira/map_jira.py`
- `src/connectors/producers/github/map_github.py`
- `src/connectors/producers/github/process_teams.py`
- `src/connectors/producers/github/build_commit_signal.py`
- `src/connectors/producers/github/build_issue_signal.py`
- `src/connectors/producers/github/build_pull_request_signal.py`
- `src/connectors/producers/jira/main.py`
- `src/connectors/producers/confluence/main.py`
- `src/connectors/neo4j_db/models.py` (dataclass annotations only)
- Tests: `tests/producers/jira/test_event_time.py`,
  `tests/producers/jira/test_map_jira_phase3.py`,
  `tests/producers/confluence/test_event_time.py`,
  `tests/producers/confluence/test_confluence_main.py`,
  `tests/producers/github/test_map_github_fetch_user.py`,
  `tests/test_map_jira_phase3.py`
  (plus any *additional* test file the verification steps surface that asserts
  `""` for one of these fields — see Step 6)

**Out of scope** (do NOT touch, even though they look related):

- `src/connectors/consumers/sinks/neo4j_sink.py` — its `attrs.get(key, "")`
  defaults are redundant once the dataclasses accept `Optional[str]`, and
  changing them is a separate cleanup. **No edit.**
- `src/connectors/consumers/sinks/elasticsearch_sink.py` — inherits `None`.
- `src/connectors/consumers/activity_writer.py` — inherits `None`.
- The four Jira relationship `timestamp` sites (`jira/main.py:321,481,729,918`).
- `src/common/activity_signal/models.py` — already `Optional`; no change.
- The Neo4j date **setters** in `models.py` — already guarded.
- `src/connectors/producers/simulator/**` — the simulator writes only real
  sampled dates, never `""`. No change.
- `docs/design/**` — no doc change is needed for this plan; the design docs
  describe the schema, which is unchanged.

## Steps

### Step 1: Fix the mapper dicts (Layer 1)

**Jira** — `src/connectors/producers/jira/map_jira.py`. At the eight sites
listed in Layer 1, replace the `""` fallback with no fallback, so a missing
value is `None`:

```python
        "created_at": fields.get("created"),
        "updated_at": fields.get("updated"),
```

For the `or ""` forms (`:365`, `:409-411`) drop the `or ""`:

```python
        "due_date": due_date,
        "start_date_iso": sprint_data.get("startDate"),
        "end_date_iso": sprint_data.get("endDate"),
        "complete_date_iso": sprint_data.get("completeDate"),
```

**GitHub** — `src/connectors/producers/github/map_github.py`. At the five sites
(`:192`, `:239`, `:241`, `:259`, `:261`, `:451`) use `None` for the absent case:

- `:192`, `:261` — `"created_at": None` in the literal dicts.
- `:239` — `created_at = None`.
- `:451` — `... if getattr(issue, "created_at", None) else None`.

**`process_teams.py:47`** — `team_created_at = None`. Also fix the comment on
line 53, which currently reads `# stays "" — builder will fall back to epoch`.
Neither half is true now: the value is `None`, and there is no epoch fallback
(plan 078 deleted it). Reword to describe `None` honestly.

**Verify**: `rtk proxy grep -rnE '"(created_at|updated_at|due_date|start_date_iso|end_date_iso|complete_date_iso)": *(""|$)' src/connectors/producers/jira/map_jira.py src/connectors/producers/github/map_github.py` → no matches; and
`rtk proxy grep -n 'created_at = ""' src/connectors/producers/github/process_teams.py` → no match

### Step 2: Fix the remaining attribute-construction sites (Layer 2)

**Most of this layer is already applied in the working tree** (listed under
"Layer 2" in Current state) — verify it and move on.

The remaining work is the Confluence helpers. In
`src/connectors/producers/confluence/main.py`, `_content_created_at` (`:184`)
and `_content_last_updated_at` (`:197`): change the declared return type to
`Optional[str]` and return `None` in the absent case instead of `""`. Keep the
`logger.warning` in `_content_created_at` (it names the content id) but reword
it so it does not claim a value was "left unset" — it is now explicitly `None`.

`_content_last_updated_at` currently reads
`_first_string(...) or _content_created_at(content) or ""` — drop the trailing
`or ""`. It returns `Optional[str]` and inherits the `None` from its operand.

**Verify**: `rtk proxy grep -nE 'return ""' src/connectors/producers/confluence/main.py` → no matches; then `mypy --no-incremental src/` after Step 4

### Step 3: Widen the Neo4j node dataclass annotations (Layer 4)

In `src/connectors/neo4j_db/models.py`, change each field in the Layer-4 table
so its annotation admits `None`: `str` → `Optional[str]`.

**This step has a real dataclass constraint — read before editing.** I verified
the following; do not re-derive it, but do re-confirm with the probe below.

These are `@dataclass` classes, so **a field with a default cannot precede a
field without one**. Most of the affected date fields are followed by other
required (defaultless) fields:

| Class | Date field | Line | Required fields that follow it |
|---|---|---|---|
| `JiraIssueBase` (base of `Initiative`) | `created_at` | `247` | `updated_at` |
| `JiraIssueBase` / `Initiative` | `updated_at` | `248` | — none |
| `Epic` | `start_date` | `353` | `due_date`, `created_at` |
| `Epic` | `due_date` | `354` | `created_at` |
| `Epic` | `created_at` | `355` | — none |
| `Issue` | `created_at` | `419` | — none |
| `Sprint` | `start_date` | `463` | `end_date`, `status` |
| `Sprint` | `end_date` | `464` | `status` |
| `Repository` | `created_at` | `524` | — none |
| `Commit` | `created_at` | `591` | `additions`, `deletions`, `files_changed` |
| `PullRequest` | `created_at` | `729` | 12 more required fields |
| `PullRequest` | `updated_at` | `730` | 12 more required fields |
| `Page` | `created_at` | `812` | — none |
| `Blogpost` | `created_at` | `841` | — none |

**Two rules, decided by that table:**

- **"follows it" is empty** (`Epic.created_at`, `Issue.created_at`,
  `Repository.created_at`, `Page.created_at`, `Blogpost.created_at`,
  `Initiative.updated_at`) → annotate `Optional[str] = None`. That is what makes
  the field omittable, matching the sim/CLI constructions.
- **"follows it" is non-empty** (the rest) → annotate **`Optional[str]` with NO
  default**. A defaultless field may be typed `Optional[str]`: it means "must be
  passed, and may be `None`". Adding `= None` there raises
  `TypeError: non-default argument '<x>' follows default argument`.

Example of each:

```python
    created_at: Optional[str] = None   # Epic :355 — last required field
    start_date: Optional[str]          # Epic :353 — due_date/created_at follow
```

**Then confirm every construction site still passes the field.** I verified the
construction sites of these classes with an AST scan, excluding docstrings:
there are **9 real sites, all in
`src/connectors/consumers/sinks/neo4j_sink.py`** (lines 332, 364, 381, 398, 416,
573, 593, 612, 631). The similarly-named constructions in
`src/connectors/producers/simulator/org/builder.py` and
`src/connectors/producers/simulator/generate/corpus.py` are the simulator's
**own** `Repository`/`Sprint` dataclasses
(`simulator/org/model.py:48,75`, whose fields are `full_name`/`owner_team_id`),
not the Neo4j ones — ignore them. The `models.py` "constructions" are class
**docstring** examples, not executable code — also ignore them.

All 9 real sites pass these fields as **keyword arguments**, so a defaultless
`Optional[str]` is satisfiable. Verified: `neo4j_sink.py:573` constructs
`Initiative(...)` without `start_date`/`due_date`, but `Initiative` inherits
`JiraIssueBase`, whose fields are `id, key, summary, priority, status,
created_at, updated_at, duedate, project_id, labels, components, url` — it has
**no** `start_date`/`due_date`, so that site is already correct and needs no
change. Run the gates and confirm nothing raises.

**Do NOT** reorder fields, add defaults to unrelated required fields, or convert
a class to `kw_only` to dodge this. If a class cannot be fixed without
reordering, STOP and report.

**Verify** (run this and keep the output for your report):

```bash
PYTHONPATH=src python -c "
import dataclasses
import connectors.neo4j_db.models as m
DATES={'created_at','updated_at','start_date','end_date'}
for cls in ('Initiative','Epic','Issue','Sprint','Repository','Commit','PullRequest','Page','Blogpost'):
    d={f.name:f for f in dataclasses.fields(getattr(m,cls))}
    print(cls, {n: str(d[n].type) for n in DATES if n in d})
"
```

Every printed type must be `Optional[str]`. Then confirm the classes still build:

```bash
PYTHONPATH=src python -c "import connectors.neo4j_db.models as m; print('import ok')"
pytest -m unit tests -q
```

### Step 4: Confirm the Confluence body-fetch gate is unchanged

This is the one behaviour that must be re-verified, not assumed.

`_content_last_updated_at` feeds `last_mod_dt` at `confluence/main.py:787-806`:

```python
            last_mod_str = _content_last_updated_at(content)
            last_mod_dt = _parse_datetime(last_mod_str)
            ...
            fetch_body = True
            if last_mod_dt is not None and last_mod_dt < body_last_synced_at:
                fetch_body = False
```

**Verify both halves**, with a direct invocation:

```bash
PYTHONPATH=src python -c "
from connectors.producers.confluence.main import _content_last_updated_at, _parse_datetime
print('absent ->', repr(_content_last_updated_at({'id':'p1'})))
print('parsed ->', repr(_parse_datetime(_content_last_updated_at({'id':'p1'}))))
"
```

Expected: `absent -> None` and `parsed -> None`. `_parse_datetime` must not
raise on `None`. If it raises, **STOP** and report — the gate would break.

`pytest tests/producers/confluence/ -q` → all pass, including the existing
gate tests.

### Step 5: Update the tests that assert `""`

**This step is mandatory — the suite fails without it.**

- `tests/producers/confluence/test_confluence_main.py` — a test asserting
  `signal.attributes.created_at == ""` and `last_updated_at == ""` becomes
  `is None`. Rename it if its name says "unset" misleadingly.
- `tests/producers/confluence/test_event_time.py` — the `_content_created_at`
  and `_content_last_updated_at` absent-case assertions become `is None`.
  Keep every test's intent, including the `caplog` warning assertion (the
  warning must still fire and still name the content id) and
  `test_never_returns_epoch_string` (still means: never a 1970 substitute).
  Update the module docstring line describing the helper's fallback.
- `tests/producers/jira/test_event_time.py:285-287` — asserts
  `result["complete_date_iso"] == ""` and the two siblings; becomes `is None`.
  Rename `test_iso_fields_empty_string_when_date_absent`.
- `tests/test_map_jira_phase3.py:194` — `result["due_date"] == ""` becomes
  `is None`; rename `test_due_date_empty_when_absent`.
- `tests/producers/github/test_map_github_fetch_user.py:40,47,55,67` — the
  expected dicts contain `"created_at": ""`; becomes `None`.
- `tests/producers/jira/test_event_time.py:110-112` — sprint fixtures pass
  `"start_date": ""` etc. as *input*; these may stay (they test the input
  side), but if any assertion on the output depends on them, update the
  assertion. Re-run the file to see.

Run each file after editing. **A test asserting `""` for one of these fields
that this plan does not name is a STOP** — report the file and assertion rather
than rewriting it.

**Verify**: `pytest tests/producers/ -q` → all pass

### Step 6: Sweep for any remaining `""` date assertion

```bash
rtk proxy grep -rnE '(created_at|updated_at|last_updated_at|start_date|end_date|due_date|duedate|complete_date|merged_at|closed_at)\S*\s*(==|is)\s*""' tests/ --include="*.py"
rtk proxy grep -rnE '"(created_at|updated_at|last_updated_at|start_date|end_date|due_date|duedate|complete_date|merged_at|closed_at)": ""' tests/ --include="*.py"
```

Expected: no matches. Any match is either a test this plan names (update it) or
a STOP (report it). The `--include="*.py"` matters — `src/` and `tests/` contain
`__pycache__` directories whose stale `.pyc` files match a bare `grep -r`
(stderr `binary file matches`, exit 0), which would make a clean tree look
dirty.

### Step 7: Run the full gates

```bash
mypy --no-incremental src/          # exit 0
pylint src --score=y                # >= 10.0
pytest -m unit tests -q             # exit 0
pytest tests/producers/ -q          # exit 0
```

Then, with the stack up, `pytest -m neo4j tests -q` → all pass.

## Test plan

- **Updated** (six files named in Step 5): the `""` assertions become `is None`,
  with each test's intent preserved (especially the Confluence warning-fires
  test and `test_never_returns_epoch_string`).
- **New** — add to the existing producer test files, following their patterns:
  - A mapper test per layer-1 site: an absent source date produces `None` in
    the mapper dict, not `""`. The existing empty-string tests are the natural
    place to add the inverse assertion.
  - An attribute test: an absent date produces `attributes.created_at is None`
    end-to-end through `build_*_signal`.
  - A Neo4j node test: `Epic(start_date=None, ...)` constructs and
    `to_neo4j_properties()` omits the key (the `_has_value` guard) — model it on
    `tests/test_neo4j_node_base.py`.
- **Non-vacuity (required)**: for at least the Confluence gate (Step 4) and one
  producer mapper, prove the test fails under the old behaviour — the `""`
  version — before trusting it. A test that passes either way proves nothing.
- **Verification**: the four gates above, plus `pytest -m neo4j tests -q`.

## Done criteria

Machine-checkable. ALL must hold:

- [ ] `rtk proxy grep -rnE '"(created_at|updated_at|last_updated_at|start_date|end_date|due_date|duedate|complete_date|start_date_iso|end_date_iso|complete_date_iso|merged_at|closed_at)": *""' src/ --include="*.py"` returns no matches
- [ ] `rtk proxy grep -rnE '(created_at|updated_at|last_updated_at|start_date|end_date|due_date|duedate|complete_date)\s*=\s*""' src/ --include="*.py"` returns no matches
- [ ] `rtk proxy grep -rnE '(created_at|updated_at|last_updated_at|start_date|end_date|due_date|duedate|complete_date|merged_at|closed_at)\S*\s*(==|is)\s*""' tests/ --include="*.py"` returns no matches
- [ ] `PYTHONPATH=src python -c "
from connectors.producers.confluence.main import _content_last_updated_at, _parse_datetime
assert _content_last_updated_at({'id':'p1'}) is None
assert _parse_datetime(None) is None
print('ok')"` prints `ok`
- [ ] The Confluence body-fetch gate still returns `fetch_body = True` for an
      unknown last-modified date (`pytest tests/producers/confluence/ -q` passes,
      including its gate tests)
- [ ] Every date field in the Layer-4 table reports an `Optional[...]` type via
      `dataclasses.fields`, and each affected class still constructs
- [ ] `mypy --no-incremental src/` exits 0
- [ ] `pylint src --score=y` reports ≥ 10.0
- [ ] `pytest -m unit tests -q` exits 0
- [ ] `pytest tests/producers/ -q` exits 0
- [ ] `pytest -m neo4j tests -q` exits 0 (stack up)
- [ ] `src/connectors/consumers/sinks/neo4j_sink.py` is unmodified (`git diff --quiet -- …`)
- [ ] No files outside the in-scope list are modified (`git status`)
- [ ] `plans/README.md` status row updated

## STOP conditions

Stop and report back (do not improvise) if:

- `_parse_datetime(None)` raises, or the Confluence body-fetch gate would no
  longer return `fetch_body = True` for an unknown last-modified date. That is
  plan 074's contract and a real regression.
- Adding `Optional[str]` to a Neo4j dataclass field raises
  `TypeError: non-default argument follows default argument` **and** the call
  sites do not already supply a value — report the class and the offending
  field ordering rather than reordering the class or inventing defaults.
- A test asserts `""` for one of these fields that this plan does not name —
  list the file and assertion rather than rewriting it speculatively.
- `mypy src/` reports an error at a site not named in this plan — list it.
- You find a **non-date** field that this plan would incidentally change (e.g. a
  `str` field that is legitimately `""`, such as `email` or `url`). `""` is
  correct for a plain string; this plan is only about **date-typed** values.
  Do not sweep unrelated string fields.
- A sink turns out to distinguish `""` from `None` in a way this plan's
  "Why this is safe" section did not anticipate — report it, since that would
  be a behaviour change rather than a representation change.

## Maintenance notes

- **`""` is legitimate for non-date strings.** `email`, `url`, `summary`, and
  similar fields may be `""` and must stay that way — the empty string is a
  real value for them. This plan is scoped to fields whose *semantic type is a
  date*. A reviewer should check that no non-date field was swept.
- **The rule is now uniform**: a missing date is `None` at every layer.
  `Optional[str]` in the Neo4j dataclasses is not a schema change — the
  `_has_value` guard means a `None` still omits the property, exactly as `""`
  did. Nothing about the graph shape changes.
- **`content_hash` changes for signals carrying an absent date.** Existing rows
  keep their old hash; a re-scan computes a new one and inserts a new event row.
  This plan deliberately does not backfill or dedupe those rows — a backfill is
  a separate change, and plan 078's maintenance notes already record the same
  position for legacy rows.
- **The type comments stay.** Lines like `created_at: str  # ISO format
  datetime string` should become `Optional[str]` with the comment intact; the
  comment describes the payload shape, which is unchanged. Deleting them as
  "now wrong" would lose information.
- **`neo4j_sink.py`'s redundant `""` defaults** are intentionally left alone.
  They are now harmless because the dataclasses accept `Optional[str]`, and
  collapsing them is a cosmetic follow-up. A reviewer should not treat them as
  an oversight.
