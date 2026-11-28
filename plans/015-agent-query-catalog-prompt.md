# Plan 015: Give the Neo4j agent a rendered reference catalog of tested Cypher queries

## Status

PLANNED — not started. Design settled with the operator across a full interview; every
decision below is a confirmed choice, not a proposal. Changes land **uncommitted** on the
current branch.

## Why this matters

The Neo4j augmentation chain generates Cypher from scratch on every request. The prompt it
feeds the model (`llm_neo4j_prompt.md`) carries rules and business context but **no worked
examples of real queries** — only three tiny illustrative snippets in the dead
`neo4j_prompt.md`, which nothing loads.

Meanwhile `queries_catalog/` holds **140 hand-written, review-validated, read-only-verified
Cypher queries** with curated names, summaries and descriptions. That repository of tested
queries is invisible to the agent. The agent reinvents `ORDER BY ... LIMIT` aggregations
that already exist, correctly written, one directory away.

Making the catalog visible gives the model a reference of well-tested queries to adapt, so
questions the catalog already answers get answered with the query the graph team actually
validated — instead of a freshly hallucinated approximation of it.

## Decisions (settled with the operator)

| # | Decision | Choice |
|---|---|---|
| 1 | Refresh point | Rendered block cached in a module global, re-rendered when the catalog fingerprint changes |
| 2 | Reuse mode | Cypher injected as **reference**; the model writes its own query |
| 3 | Parameterized queries | **All included**, `$params` shown, with a WBA-id rule |
| 4 | Retrieval selector | **None** — the full block is always present; one LLM call per request |
| 5 | Entry content | `id`, name, summary, params, the `**What it is:**` sentence, tabular Cypher |
| 6 | Graph variants | **Omitted** — tabular only |
| 7 | Entry scope | All 140, drafts included, user overrides merged |
| 8 | Block location | Rendered to `/app/data/agent_catalog_prompt.md` (new dedicated data dir) |
| 9 | Read path | Module global is authoritative; the file is an inspectable byproduct, never read on the request path |
| 10 | Startup failure | Best-effort — warn and leave unset; lazily self-heals on the first request |
| 11 | Invalidation | Fingerprint check, **no explicit hook** |
| 12 | Prompt ordering | Stable-first, no timestamps in the stable region |
| 13 | `$param` binding | WBA ids **only**; with no id in context, the model writes its own name-based query |
| 14 | `neo4j_prompt.md` | **Delete** — dead, stale hand-written schema copy |
| 15 | Injection mechanism | The catalog block is a **separate value** (`build_catalog_context()`), **not** part of `NEO4J_SCHEMA_PROMPT`. Each path composes it: the provider-native path interpolates it into its f-string; the LangChain path binds it via a `{catalog_block}` placeholder + `partial_variables`. See *The brace hazard*. |
| 16 | Exact-match rule | Sharpened: exact match is permitted on `id` and on **enumerated** properties (`type`, `status`, `permission`); never on text properties (`name`, `title`, `summary`). The defective `identity_mappings` query is **reported, not fixed** — out of scope. |
| 17 | Braces in the rules prose | **Doubled** (`{{...}}`), matching the file's existing convention. The prose is spliced into the LangChain template, so single braces register as template fields and break the default path. The pre-existing provider-path doubling defect is reported, not fixed. |
| 18 | WBA id is defined in the prompt | Yes — the rules prose says what a WBA id **is** (`source::entity_type::raw_id`, the node's unique `id` property) and where one can come from, not just what `$` parameters accept. See Step 4c. |
| 19 | Parameter metadata in the block | **`name` only** (as originally decided). The catalog's per-parameter `type` / `placeholder` / `description` fields — which already explain the WBA-id format — are **not** rendered. Step 4c's prose covers the gap; enriching the block is left as a follow-up, not done here. |

## Current state — verified findings

Everything here was measured against the working tree. Re-verify before implementing; the
grep in *Commands* is the fast path.

### The two prompt files, and which one is live

| File | Loaded by | Contains |
|---|---|---|
| `llm_neo4j_prompt.md` | `neo4j_chain.py` (`load_neo4j_prompt`) | mandatory read-only rules, partial-match rules, business context, guidelines. **No `## Schema` section.** |
| `neo4j_prompt.md` | **nothing** | a hand-written `## Schema` (nodes, relationships, key constraints), query patterns, guidelines |

`neo4j_prompt.md` is dead code. Grep confirms no module loads it; only the docstring of
`load_neo4j_prompt` mentions `llm_neo4j_prompt.md`, and the path it opens is the `llm_` file.

The live file has **no schema section** because the schema arrives at runtime from two other
sources: the `{schema}` variable auto-filled by `GraphCypherQAChain` (LangChain path) and
`_build_schema_snapshot()`, which calls `graph.refresh_schema()` (provider-native path).
So the dead file's hand-written schema is a stale third copy nothing validates — a trap if a
later change ever repoints the loader at it.

### Both generation paths, and where they differ

| | LangChain path (default) | Provider-native path (`FF_NEO4J_USE_PROVIDER_PIPELINE=true`) |
|---|---|---|
| Flag | `FF_NEO4J_USE_PROVIDER_PIPELINE=false` | `=true` |
| Provider | OpenAI only — warns and returns `None` otherwise | any provider |
| Prompt built | `PromptTemplate` with `{schema}` + `NEO4J_SCHEMA_PROMPT` | f-string with introspected schema + `NEO4J_SCHEMA_PROMPT` |
| Prompt caching | not set | `prompt_cache_key="neo4j-cypher-v1"`, `prompt_cache_retention="24h"` |
| History | not included | included via `_format_history_block` |

Both read the same module constant `NEO4J_SCHEMA_PROMPT` (static rules prose), and both must
additionally receive the catalog block — which is a **separate value**, not part of that
constant. The two paths cannot share one injection mechanism; see *The brace hazard* below.
This is the single most dangerous detail in this plan.

### The brace hazard — read this before touching the prompt

**49 of the 140 catalog queries contain `{` or `}` in their Cypher**, in three families
(counts verified; they sum to 49):

| Pattern | Count | Example | Failure mode when parsed as a template field |
|---|---|---|---|
| `{id: $person_id}` — inline map literal | 38 | `person/*`, `person_to_person/*` | constructs, adds `id` to `input_variables`, `KeyError: 'id'` at `.format()` |
| `CALL { ... }` — subquery block, braces spanning lines | 4 | `hall_of_fame/top_n_overall_mvp`, `cross_domain/*`, `github/reviewer_load_balance` | `ValidationError: Invalid variable name` (field name contains newlines and `.`) |
| `{type: 'Bug'}`, `{status: 'Done'}`, `{permission: 'READ'}` — inline map literal | 7 | `jira/*`, `github/*`, `cross_domain/*` | same as row 1 |

The two failure modes are worth distinguishing: the flat `{id: $param}` form survives
construction and only explodes at call time, while the multi-line `CALL { }` form is rejected
at construction. Both are fatal; neither is loud at import.

The two paths feed the block to the model differently:

- **Provider-native path** (`neo4j_chain.py:126-135`) interpolates the constant into a plain
  f-string. Raw braces pass through **verbatim** — this is correct, and needs no change.
- **LangChain path** (`neo4j_chain.py:293-309`) builds a `langchain_core` `PromptTemplate`
  whose `template=f"""...{NEO4J_SCHEMA_PROMPT}..."""`. LangChain parses the *resulting text*
  for `{field}` placeholders. Raw catalog braces are therefore read as template fields.

Both failure modes reproduced against the real rendered block: building a `PromptTemplate`
from the full catalog raises `ValidationError: Invalid variable name '\n  WITH p\n  OPTIONAL
MATCH (p)<-[:CREATED_BY]-(c'` (LangChain rejects a "field" containing `.`), and a minimal case
carrying only `{id: $person_id}` constructs but silently adds `id` to `input_variables`, then
raises `KeyError: 'id'` at `.format()`.

Either way **the default path breaks.** `FF_NEO4J_USE_PROVIDER_PIPELINE=false` is the default,
so this is the path nearly every request takes — not an edge case.

**Do not fix this by escaping braces in the shared constant.** The constant is read by both
paths, and the provider-native path does no un-escaping: pre-escaping to `{{id: $person_id}}`
handed to an f-string yields doubled braces, i.e. a malformed query the model would copy.
Verified — there is no single representation of the block that is correct for both consumers.

**The fix — the block is a separate value, composed differently by each path (decision 15):**

The critical structural point: **the catalog block must not live inside `NEO4J_SCHEMA_PROMPT`.**
`NEO4J_SCHEMA_PROMPT` stays exactly what it is today — the static rules prose loaded from
`llm_neo4j_prompt.md`, containing no catalog Cypher and therefore no catalog braces. The block
is produced separately by `build_catalog_context()` and composed at each call site:

- **Provider-native path:** f-string interpolation of the raw block value. No escaping —
  raw braces are correct here.
- **LangChain path:** a `{catalog_block}` **placeholder** in the template text, bound with
  `.partial(catalog_block=build_catalog_context())`. Because the block is never spliced into
  the template string, `PromptTemplate` never parses its braces. `partial_variables` values are
  not re-parsed as template syntax, so the braces survive verbatim. Verified: constructs
  cleanly, `input_variables == ["schema", "question"]`, and the literal string
  `{id: $person_id}` appears unmodified in `.format()` output.

**Why `partial_variables` cannot fix a block that is inside the constant:** the LangChain
template is built with `template=f"""...{NEO4J_SCHEMA_PROMPT}..."""` (`neo4j_chain.py:301`).
An f-string is evaluated *first*, so anything in the constant is already spliced into the
template text before `PromptTemplate` is constructed — the braces are consumed one step too
early, and no `.partial()` call can undo that. This is why the block must be a separate value,
not a member of the constant.

An equivalent alternative for the LangChain site is
`.replace("{", "{{").replace("}", "}}")` applied to the block. `partial_variables` is preferred
because it makes the bug class structurally impossible rather than depending on an escaping call
staying in the right place.

### The brace hazard applies to the rules prose too

The catalog block is not the only text that reaches both paths — **the rules prose in
`llm_neo4j_prompt.md` does too**, and it is spliced into the LangChain template by that same
f-string. Any *literal* `{` or `}` written into that file is therefore parsed as a LangChain
template field. The file already copes with this: lines 5 and 18 use **doubled** braces
(`{{property: "value"}}`, `{{name: "Kai"}}`).

Rule for every edit to that file: **a brace the model is meant to read as a single brace must be
written doubled** (`{{...}}`). A new rule spelled with single braces — for example
`Both {id: $x} and {type: 'Bug'} styles are correct` — silently registers `id` and `type` as
template fields and raises `KeyError: 'id'` at `.format()` on the **default** path
(`FF_NEO4J_USE_PROVIDER_PIPELINE=false`), costing that request its graph context with no loud
failure. Declaring `input_variables=["schema", "question"]` does not prevent this: LangChain
re-derives the field list from the template text.

Verified against the live tree: a `PromptTemplate` built from `NEO4J_SCHEMA_PROMPT` after adding
such a rule reports `input_variables == ['id', 'question', 'schema', 'type']` and raises
`KeyError: 'id'` on `.format()`; the same rule spelled `{{id: $x}}` leaves
`input_variables == ['question', 'schema']` and renders as a single brace.

The same applies to the task-intro constant added in Step 3: it is interpolated into both paths,
so it must contain no literal braces either.

The provider-native path renders doubled braces as a literal double — a pre-existing cosmetic
defect, reported but **not fixed** here (see *Out of scope*). Doubling remains the correct choice
for the prose: the default path is the one nearly every request takes, and doubling is the only
spelling that does not break it.

### Neither path passes Cypher parameters to execution

Both call `execute_cypher_query(<query>, timeout=...)` and pass **no `parameters` argument**,
so `parameters` defaults to `{}`. `execute_cypher_query` accepts `parameters` — the catalog
API path uses it via the graph service — but the agent path never supplies any.

**Consequence:** a `$param` reference the model copies verbatim executes with an unbound
parameter. In Cypher that is an **error**, not an empty result. The chain catches it, logs,
and returns `None` — the user's question gets no graph context, silently. This is why
decision 13 is a hard rule rather than a style preference.

### The catalog at a glance

| Metric | Value |
|---|---|
| Queries | 140 builtin (all `origin: builtin`; `user_defined/` is empty) |
| Namespaces | 9, in `catalog.yaml` order |
| Status | 126 `draft`, 14 `active` — **display-only**, never a filter |
| Parameterized | 38, all of the `{id: $param}` family |
| With both views | 139 (1 is tabular-only; **none is graph-only**) |

**Cost background (informational only — not an execution gate).** Rough per-query size of the
agreed entry format, to show why the entry format was chosen over the alternatives:

| Entry includes | Rough size |
|---|---|
| `id`, name, summary, params, `What it is:`, tabular Cypher | **smallest that keeps the description sentence** ← chosen |
| the same plus full descriptions | ~1.6× larger |
| the same plus graph variants | ~1.3× larger |
| tabular Cypher only | ~0.7× (drops the `What it is:` sentence, which is the point of the block) |

The executor does **not** need to measure, log, or assert on token counts — see the note under
Step 2.

Sketch of one rendered entry (note the required space after the bold label):

```
### github/hotspot_files — Hotspot Files
Files with most modifications.
**What it is:** Highlights the source code files that are modified most frequently...
```cypher
MATCH (f:File)<-[:MODIFIES]-(c:Commit)
    RETURN f.path as path, f.language as lang, count(c) as modifications
    ORDER BY modifications DESC
    LIMIT 100
```
```

### Why tabular only loses nothing

- **No query has only a graph view.** Every one of the 140 has a tabular sibling.
- The path functions that look graph-specific — `shortestPath`, `allShortestPaths`, `nodes()`,
  `relationships()`, `length()` — **already appear in tabular variants.** The only
  graph-exclusive function is `db.schema.visualization()`, used by the 2 `schema/` queries.
- `execute_cypher_query` returns `list[dict]` and tolerates `Node`/`Relationship` objects, so
  a tabular query returning a `path` works on the agent path.
- Most of the 139 graph variants are mechanical `MATCH p1=... RETURN p1 LIMIT n` projections
  of their tabular sibling — pure duplication that the tabular-only choice drops.

### The 38 parameterized queries, and the WBA-id rule

Every one of the 38 uses the same shape — `MATCH (p:Person {id: $person_id})` — in the
`person/*` (27) and `person_to_person/*` (11) namespaces. The parameter is a **WBA id**, e.g.
`github::Person::shuvabrata` or `jira::Person::557058:abc`.

These 38 use **exact match on `id`**. The live prompt's rule is absolute and unqualified:

> **You MUST use partial matching for ALL text fields. NEVER use exact match syntax
> `{property: "value"}`.**

The block shows the model exact matches on properties *other than* `id`, so unless the rule is
sharpened the model reads its own reference material as breaking the stated rules. See the next
section for the full picture — there are **7** such queries, in two distinct categories.

**Where a WBA id can legitimately come from:** the Elasticsearch chain renders each hit as
`### {i}. {result.wba_id}` — a full WBA id. It does not run in the same turn as the Neo4j
chain (Neo4j is first), but it lands in conversation history, which the provider-native path
re-reads via `_format_history_block`. So from turn 2 onward the model can genuinely hold one.

**No catalog query resolves a name to a WBA id.** The `hall_of_fame/*` queries return
`coalesce(p._display_name, p.name, p.id) AS person` — they prefer the display name. There is
no clean single-hop name→id resolver, which is consistent with decision 13's fallback.

### Exact match in the catalog — 7 queries, two categories

The prompt rule quoted above says exact match is never allowed. The block nonetheless shows the
model exact matches on properties other than `id`. Counted across the catalog, there are **7**
such queries, and they fall into two groups that need different treatment:

**Category A — 6 queries that are correct as written. Do not change them.**

These exact-match *enumerated* properties — fields with a small fixed set of values, where
partial matching is meaningless:

| Query | Pattern | Property |
|---|---|---|
| `github/repository_ownership` | `[c:COLLABORATOR {permission: 'WRITE'}]` | `permission` (relationship) |
| `github/repository_maintainers` | `{permission: ...}` | `permission` |
| `github/cross_team_collaborations` | `{permission: ...}` | `permission` |
| `jira/bug_distribution_by_epic` | `(bug:Issue {type: 'Bug'})` | `type` |
| `jira/bugs_related_to_stories` | `{type: ...}` | `type` |
| `cross_domain/work_without_code` | `(i:Issue {status: 'Done'})` | `status` |

You cannot `CONTAINS` a permission level or an issue type — `{permission: 'WRITE'}` is the
correct way to express it. These are not rule violations; the rule's wording is simply too
broad. Step 4 fixes the wording (decision 16).

**Category B — 1 query that is genuinely defective. Flag it, do not fix it here.**

`people_and_identity/identity_mappings` contains:

```cypher
MATCH (p:Person {name: "Add a valid name here"})-[:MAPS_TO]-(i:IdentityMapping)
```

`name` **is** a text property, so this really does break the rule. Worse, `"Add a valid name
here"` is a leftover placeholder — not a real value. Decision 7 renders all queries, drafts
included, so this junk string reaches the prompt.

**This plan does not fix it.** Editing reviewed catalog content is the graph team's call and
would widen this plan's scope into `queries_catalog/`, which is read-only background here. The
executor should **report it in the handoff** so it can be tracked separately. The corrected
prompt rule (decision 16) will state that exact match on a text property is never correct,
which stops the model imitating this example; the defective query itself is a separate fix.

### Invalidation is nearly free, and needs no hook

`load_catalog()` is already cached, and the cache is invalidated by a fingerprint of every
catalog file's `(relative path, mtime_ns, size)` — about 142 `stat` calls, ~1–2 ms. So catalog
*data* is never stale. Only the *rendered block* can be, and it is stale for exactly one
reason: the files changed.

Caching the rendered block against that same fingerprint therefore self-invalidates, and it
catches changes an explicit hook would miss — an operator editing a YAML file in the mounted
volume, a restore from backup, or any future write path.

`_catalog_fingerprint` is currently **module-private** in `query_catalog/loader.py` and must be
exported. `clear_catalog_cache` is the only cache function currently exported.

### Catalog writes are runtime, and admin-only

`PUT`/`DELETE /api/v1/queries/catalog/{namespace}/{slug}` (both `Depends(require_admin)`) call
`user_defined_service.save_query` / `delete_query`, writing YAML into
`queries_catalog/user_defined/`. `Dockerfile.api` makes the shipped catalog root-owned and
read-only but leaves `user_defined/` writable by `appuser`, overlaid by the
`catalog_user_defined` named volume. So an admin can add, edit or delete a query while the app
runs — which is why decision 1's freshness matters.

The API runs a **single uvicorn process** (no `--workers` in `api/entrypoint.sh`), so a module
global is a sound cache — no cross-worker coherence problem.

### The write target needs a new writable directory

`/app/queries_catalog` is `chmod -R a-w` in the image, so the block cannot be written there.
`/app/data` does not exist. Both `Dockerfile.api` and `docker-compose.yml` need edits.

## Commands you will need

```bash
source .venv/bin/activate

# Fast re-verification of every factual claim above
PYTHONPATH=src python -c "
from api.query_catalog import load_catalog
q=load_catalog(); print(len(q),'queries')
print('param:',sum(1 for x in q if x.parameters),'| no-graph:',[x.id for x in q if 'graph' not in x.queries])
"

# Is neo4j_prompt.md really dead? (anchored — "llm_neo4j_prompt.md" is the LIVE file)
grep -rnE '/neo4j_prompt\.md' src/ tests/ | grep -v 'llm_neo4j_prompt\.md'   # expect empty

# How many catalog queries carry braces? (drives the LangChain-template hazard)
PYTHONPATH=src python -c "
from api.query_catalog import load_catalog
q=load_catalog()
print(sum(1 for x in q if 'tabular' in x.queries and ('{' in x.queries['tabular'] or '}' in x.queries['tabular'])), 'of', len(q), 'carry braces')
"

# Exact match on non-id properties (drives the sharpened prompt rule, decision 16)
PYTHONPATH=src python -c "
import re
from api.query_catalog import load_catalog
pat=re.compile(r'\{\s*(\w+)\s*:\s*[\'\\\"\$]')
for x in load_catalog():
    props=set(m.group(1) for m in pat.finditer(x.queries.get('tabular',''))) - {'id'}
    if props: print(x.id, sorted(props))
"   # expect 6 enumerated (type/status/permission) + 1 text (identity_mappings -> name)

# Unit tests (the regression gate)
pytest -m unit tests -q

# Targeted suites
pytest -m unit tests/test_neo4j_chain_provider_pipeline.py tests/test_neo4j_chain_langchain_path.py -q
pytest -m unit tests/test_query_catalog_cache.py tests/test_query_catalog_loader.py -q

# Static gates (all four must be green)
mypy src/
pylint src --score=y
flake8
bandit -c .bandit.yml -r src/ -lll
```

## Scope

**In scope**

- New module rendering the catalog block, with a fingerprint-invalidated module-global cache
- Startup wiring in `api_main.lifespan` (best-effort) + lazy self-heal
- Composing the block into **both** generation paths at their two separate call sites — the
  provider-native f-string and the LangChain `{catalog_block}` + `partial_variables` binding
  (`neo4j_chain.py`). The block is a **separate value**; `NEO4J_SCHEMA_PROMPT` keeps its
  current role and does not carry it.
- Prompt rules: `$param` WBA-id rule, the sharpened exact-match rule (decision 16),
  stable-first ordering
- `_catalog_fingerprint` exported from the catalog loader
- Delete `src/api/ai_agent/neo4j_prompt.md`
- `Dockerfile.api` + `docker-compose.yml`: `/app/data` and a named volume
- Unit tests for the renderer, cache, invalidation, and prompt rules

**Out of scope**

- Any retrieval/selector LLM call (decision 4)
- Passing Cypher parameters into `execute_cypher_query` on the agent path, or any two-phase
  id-resolution pipeline (decision 13 chose the no-pipeline fallback)
- Changing catalog `status` semantics — `draft` stays display-only
- Touching the graph-UI catalogue page, the catalog API, or favourites
- The Elasticsearch chain's prompt
- **Un-doubling the braces in `llm_neo4j_prompt.md` for the provider-native path.** The constant
  renders through a plain f-string there, so its existing `{{...}}` shows the model a doubled
  brace. That is a real cosmetic defect but a **pre-existing** one, and fixing it means giving the
  constant two representations or a render helper — a change to the provider path's prompt
  assembly that this plan does not make. Doubling stays the convention (decision 17).
- **Any change to the provider-native path's prompt assembly beyond adding the block and the
  task intro.**
- **Editing any file under `queries_catalog/`** — the catalog is read-only input here. In
  particular the defective `people_and_identity/identity_mappings` query (exact match on
  `name`, with a placeholder value) is **reported in the handoff, not fixed** (decision 16).
  Fixing it belongs to whoever owns the catalog.

## Steps

### Step 1: Export the fingerprint helper

In `src/api/query_catalog/loader.py`, rename `_catalog_fingerprint` to a public
`catalog_fingerprint` (keep behaviour identical — it only reads stats), update its one internal
call site in `load_catalog`, and export it from `api/query_catalog/__init__.py` with an
`__all__` entry alongside `clear_catalog_cache`.

**Gate 1:** `python -c "from api.query_catalog import catalog_fingerprint; print(len(catalog_fingerprint(__import__('pathlib').Path('queries_catalog'))))"`
prints a file count > 100. `mypy src/` clean.

### Step 2: The renderer module

Create `src/api/ai_agent/chains/catalog_context.py`:

- `render_catalog_block() -> str` — loads the catalog via `load_catalog()` (user overrides
  merged, the default) and renders one entry per query in loader order:
  `### {id} — {name}`, then `summary`, then `Parameters: $a, $b` when present, then the
  `**What it is:**` sentence extracted from `description`, then the **tabular** Cypher in a
  fenced block. Skip any query with no tabular variant. **Fix the space** after
  `**What it is:**`. No timestamps, no per-run data — the output must be byte-identical for
  identical catalog input.
- `build_catalog_context() -> str` — returns the cached block, re-rendering when
  `catalog_fingerprint()` differs from the cached one. Module globals guarded by a
  `threading.Lock` (the chain runs in `asyncio.to_thread`).
- `invalidate_catalog_context() -> None` — drops the cache. Not needed for correctness; it
  exists so tests have a deterministic reset, mirroring `clear_catalog_cache`'s stated purpose.
- Internal `_write_block_file(text) -> None` — best-effort atomic write to the data dir.

Log the block's **character count** on each render (a cheap size signal). Do **not** compute,
log, or assert on token counts — the token figures elsewhere in this plan are cost-estimation
background, not an execution requirement. There is no token budget to hit and no token gate to
pass.

**Gate 2:** a unit test renders the block against the real catalog and asserts: one entry per
catalog query, byte-identical across two consecutive calls, no ```` ```cypher/graph ```` fence,
no `db.schema.visualization()` present, and a space present after `**What it is:**`.

### Step 3: Wire the block into the prompt — **two separate sites**

Read *The brace hazard* above first. The block is injected at **two different places with two
different mechanisms**; there is no single site that serves both.

**`NEO4J_SCHEMA_PROMPT` does not change its role.** It keeps holding the static rules prose
loaded from `llm_neo4j_prompt.md` (Step 4 edits that prose, not its loading). It must **not**
contain the catalog block — see *The brace hazard* for why. The block is produced separately by
`build_catalog_context()` and composed at each call site below.

Add to `src/api/ai_agent/chains/neo4j_chain.py` a new constant holding a task intro that names
the reference block and instructs **reuse first**. The constant must contain **no literal `{` or
`}`** — it is interpolated into both paths, and on the LangChain path it is scanned as template
syntax (see *The brace hazard applies to the rules prose too*).

Ordering across the assembled prompt must be: **[stable] intro → [stable] catalog block →
[stable] guidelines → [volatile] history → [volatile] question**.

#### 3a: Provider-native path (`_query_neo4j_with_provider_pipeline`, `neo4j_chain.py:126-135`)

The existing f-string interpolates the schema snapshot and `NEO4J_SCHEMA_PROMPT`. Add the task
intro constant and the raw catalog block value to that same f-string — something equivalent to:

```python
cypher_instructions = f"""
{task_intro}

## Auto-Introspected Schema
{schema_snapshot}

{catalog_block}

## Domain Context & Guidelines
{NEO4J_SCHEMA_PROMPT}
"""
```

No escaping — raw braces are correct in a plain f-string.

#### 3b: LangChain path (`query_neo4j_with_chain`, `neo4j_chain.py:293-309`)

**Precondition:** the block is **not** in `NEO4J_SCHEMA_PROMPT`. The existing template text
splices that constant at `neo4j_chain.py:301` via an f-string; if the constant carried the
block, the braces would be consumed there and no `partial_variables` call could recover them.

**Do not interpolate the block into the `PromptTemplate` template f-string** — that is the
defect this step exists to avoid. Instead:

1. Add a `{catalog_block}` **placeholder** (the literal text `{catalog_block}`) to the template
   where the reference block belongs — inside the stable prefix, before `## User Question`.
   The task intro constant is added here too.
2. Build the block with `build_catalog_context()` and bind it with
   `.partial(catalog_block=...)` **before** the chain is created, so
   `input_variables` remains `["schema", "question"]`.

`partial_variables` are not re-parsed as template syntax, so the catalog's braces survive
verbatim. Assert this in the test (Gate 3), not by eye.

**Guard against double-inclusion:** the block must reach the model exactly once. If it were
both in the constant and bound to the placeholder, the model would receive all 140 queries
twice. Gate 3's test should assert the block appears once.

**Gate 3:** `mypy src/` clean, and a unit test that:
- on the **LangChain path**, builds the real `PromptTemplate` and calls `.format(schema=...,
  question=...)` — asserting **no exception** and that a known parameterized query string,
  e.g. the literal `{id: $person_id}`, appears **unmodified** in the output (no doubled
  braces, not dropped);
- on the **provider-native path**, asserts the raw block appears in `cypher_instructions`
  with its braces intact;
- on **both paths**, asserts the block appears **exactly once** in the assembled prompt (guards
  against the block being in both the constant and the placeholder binding).

A test that merely string-matches the block's presence is **not sufficient** — it passes on
the provider path while the LangChain path raises at construction.

### Step 4: Reorder `llm_neo4j_prompt.md` and add the rules

Turn the file's prose into the tail of the stable prefix with no volatility. Add:

1. **WBA-id rule:** `$` parameters accept **WBA ids only** (`github::Person::alice`,
   `jira::Person::557058:abc`). Never emit an unbound parameter. When the conversation holds no
   WBA id for the person asked about, do not use that catalog query — write your own, matching
   on name with the existing `CONTAINS` rule.
2. **Exact-match rule, sharpened (decision 16):** exact match is permitted on `id` and on
   **enumerated** properties — `type`, `status`, `permission` — which hold a small fixed set of
   values where partial matching is meaningless. It is **never** permitted on text properties:
   `name`, `title`, `summary` always use `CONTAINS`. Both `{{id: $x}}` and `{{type: 'Bug'}}`
   styles are correct; `{{name: "..."}}` is not.

   **Every brace in this rule must be written doubled** (`{{...}}`), matching the file's existing
   convention at lines 5 and 18 — see *The brace hazard applies to the rules prose too*. Single
   braces here break the default LangChain path with a `KeyError` on every request.

   Rationale the model needs: the reference block contains all three forms, so the rule must
   name all three explicitly or the model reads its own examples as violations. The 6
   enumerated-property queries (`github/*`, `jira/*`, `cross_domain/work_without_code`) are
   correct as written — see *Exact match in the catalog*.
3. **Paths are allowed:** returning a `path` from a tabular query is fine, so the model does
   not avoid `shortestPath`/`allShortestPaths` believing paths are out of scope.

Do not restate the catalog contents here — the block supplies them.

**Gate 4:** the file contains no timestamp and no per-request data; the new rules are present
(the WBA-id rule, the sharpened exact-match rule naming `type`/`status`/`permission`, and the
paths-are-allowed rule). Existing prompt assertions in the unit suites still pass.

### Step 5: Startup + lazy self-heal

In `api_main.lifespan` startup, after the runtime-settings load, wrap
`build_catalog_context()` in `try/except Exception` and log a warning on failure — leaving the
global unset. Do **not** let it block boot: nothing loads the catalog at startup today, so a
malformed catalog must not become a hard boot dependency. `build_catalog_context()` rebuilding
from `None` is the self-heal.

**Gate 5:** with a deliberately corrupted catalog file, the API still starts and logs the
warning; the first chat request rebuilds and succeeds once the file is valid.

### Step 4b: Verify no single braces entered the rules prose

After Step 4, confirm the edited `llm_neo4j_prompt.md` still contains **no single (odd-brace)
`{` or `}`** outside the doubled form. The mechanical check is that the constant still builds a
valid `PromptTemplate`:

```bash
PYTHONPATH=src python -c "
from langchain_core.prompts import PromptTemplate
from api.ai_agent.chains.neo4j_chain import NEO4J_SCHEMA_PROMPT as P
t = PromptTemplate(input_variables=['schema','question'], template=f'{P}\n{{schema}}\n{{question}}')
assert t.input_variables == ['question','schema'], t.input_variables
print('OK: no stray braces;', len(t.format(schema='S', question='Q')), 'chars render')
"
```

**Gate 4b:** the command prints `OK:` and the asserted `input_variables` is exactly
`['question','schema']` — a stray single `{id: ...}` shows up as an extra field here and the
assertion fails loudly.

### Step 4c: Define the WBA id in the prompt

The WBA-id rule in Step 4 states the *constraint* on `$` parameters but never says what a
WBA id **is**, so the rule assumes knowledge the model does not have. Add a short definition
to the same section:

- **What it is:** every node carries a globally unique `id` property — the **WBA id** — an
  opaque string built as `source::entity_type::raw_id` (`github::Person::alice`,
  `jira::Person::557058:abc`). `source` is the originating tool, `entity_type` the graph
  label, `raw_id` that tool's own identifier. The same person can hold several WBA ids, one
  per tool, so an id is a per-tool identity rather than a person identity.
- **Where one can come from:** the graph search chain renders its hits as `### <wba_id>`, so a
  prior lookup result in the conversation is a valid source; and in Cypher the value is
  readable off any node as `id` (`RETURN p.id AS person_id`), which is what lets one query's
  output feed another's parameter.

This is a prompt-text change only. Keep the braces doubled per decision 17.

**Gate 4c:** Gate 4b's command still prints `OK:` with `input_variables == ['question',
'schema']`, and the rendered prompt contains at least one concrete `source::entity_type::raw_id`
example.

### Step 6: Delete the dead prompt file

`git rm src/api/ai_agent/neo4j_prompt.md`. Confirm the grep in *Commands* returns only the
docstring mention, and that no test references it.

**Gate 6:** `pytest -m unit tests -q` green, plus these two checks scoped to `src/` and
`tests/` (the unscoped grep in *Commands* also matches dated records under
`docs/project-plan/completed/` and this plan's own text — neither is a signal):

```bash
test ! -e src/api/ai_agent/neo4j_prompt.md && echo "OK: file deleted"
grep -rnE '/neo4j_prompt\.md' src/ tests/ | grep -v 'llm_neo4j_prompt\.md'   # expect empty
```

The leading `/` anchors the pattern so the live `.../ "llm_neo4j_prompt.md"` lines
(`neo4j_chain.py:26,31`) cannot match — `llm_neo4j_prompt.md` has `l` before `neo4j`, not `/`.
Those two lines are correct code and must **remain**. Note the naive
`grep -rn "neo4j_prompt.md"` never goes green: `llm_neo4j_prompt.md` *contains*
`neo4j_prompt.md` as a substring.

### Step 7: Writable data dir

- `Dockerfile.api`: `mkdir -p /app/data` in the existing `RUN` block and grant `appuser`
  ownership alongside `/var/log/app`.
- `docker-compose.yml`: add `agent_data:/app/data` to the `api` service volumes and
  `agent_data:` to the top-level `volumes:` map.

**Gate 7:** after `docker compose up -d --build api`, the container has a writable `/app/data`
and `cat /app/data/agent_catalog_prompt.md` shows the rendered block. Confirm the *recreated*
container serves the new code — a bare `docker compose build` keeps the old container running.

### Step 8: Full gate

```bash
pytest -m unit tests -q
mypy src/ && pylint src --score=y && flake8 && bandit -c .bandit.yml -r src/ -lll
```

**Gate 8:** all green, pylint ≥ 10.0.

## Execution record — steps 1-6

Executor dispatched into the live tree (no worktree), `feature/prompt-improvement`, changes left
uncommitted. Steps 1, 2, 3, 4, 4b, 5 and 6 complete.

| Gate | Command | Observed |
|---|---|---|
| 1 | `catalog_fingerprint(Path('queries_catalog'))` | 141 entries; `mypy src/` clean |
| 2 | renderer assertions | 140 entries, byte-identical across calls, no graph fence, no `db.schema.visualization()`, space after `**What it is:**` |
| 3 | both paths | LangChain `PromptTemplate` builds and `.format()`s with no exception, `input_variables == ['question','schema']`, `{id: $person_id}` unmodified, block once; provider path raw single braces, block once |
| 4 | prompt rules | WBA-id rule, sharpened exact-match rule, paths-allowed rule present; braces doubled |
| 4b | `PromptTemplate` from the constant | `input_variables == ['question','schema']` |
| 5 | broken catalog | raises; global left unset; self-heals on the next call |
| 6 | dead file | `test ! -e src/api/ai_agent/neo4j_prompt.md` OK; anchored grep over `src/ tests/` empty |
| 8 | `pytest -m unit tests -q` | 2797 passed, 2 skipped |

Review evidence beyond the executor's report:

- **The LangChain gate is not vacuous.** Splicing the block into the template the forbidden way
  (instead of `.partial()`) fails 4 tests with
  `Invalid variable name '\n  WITH p\n  OPTIONAL MATCH (p)<-[:CREATED_BY]-(c'`. Restored and
  re-verified.
- **Stable/volatile split holds.** The provider path passes `instructions`/`input_text`, and the
  OpenAI provider's Responses-API branch ignores `messages` entirely, so the duplicated `messages`
  argument does not put the block into the volatile region.
- **The provider path renders the doubled `{{...}}` in the rules prose as a literal double brace.**
  Pre-existing, out of scope (decision 17).
- **No file under `queries_catalog/` was modified.**

### Amendment after review — the WBA id was undefined

The WBA-id rule as first written stated the constraint on `$` parameters without saying what a
WBA id **is**. Added a definition (`source::entity_type::raw_id`, the node's unique `id`
property, the per-tool identity point) and where one can come from. This closes a real gap the
catalog already documented and the renderer drops: `CatalogParameter` carries `type`,
`placeholder` and `description` fields written to explain the format
(`"WBA canonical Person ID. Format: github::Person::<login> or jira::Person::<account_id>"`),
and `_render_entry` emits only `Parameters: $name`. Decisions 18 and 19; Step 4c.

## Execution record — steps 7-8

| Gate | Command | Observed |
|---|---|---|
| 7 | `docker compose up -d --build api` | image built, volume `work-behavior-analytics-ai_agent_data` created, `wba-ai-api` **recreated** (StartedAt 2026-11-28T17:14:15Z) |
| 7 | `test -w /app/data` as `appuser` | WRITABLE; `drwxr-xr-x appuser appuser` |
| 7 | container mount list | `volume ..._agent_data -> /app/data` |
| 7 | startup log | `[Startup] Agent query catalog reference block rendered` — no warning |
| 7 | `wc -c /app/data/agent_catalog_prompt.md` | 88083 bytes, 140 entries, no leftover `.tmp` files |
| 7 | in-image checks | `catalog_block` wiring present (5 hits), WBA definition shipped, `neo4j_prompt.md` absent |
| 7 | health | `wba-ai-api` healthy; `/api/health` → 200 from inside the container |
| 8 | `pytest -m unit tests -q` | 2797 passed, 2 skipped |
| 8 | `mypy src/` | Success, 344 files |
| 8 | `pylint src --score=y` | 10.00/10 |
| 8 | `bandit -c .bandit.yml -r src/ -lll` | High: 0 |
| 8 | `flake8` | no new findings; pre-existing W293/F841 in `neo4j_chain.py` and `api_main.py` confirmed present at `HEAD` |

The container's rendered block is **88083** bytes against 87766 locally. Cause: the
`catalog_user_defined` volume holds an admin-created override, `hall_of_fame/top_n_blockers.yaml`,
that is not in the repository. Decision 7 merges user overrides, and the entry count stays 140
because the override *replaces* a builtin id rather than adding one — so this is the merge path
and the fingerprint invalidation both working, not a discrepancy.

## Test plan

New unit tests (all `pytestmark = pytest.mark.unit`, all offline — no live Neo4j):

| Test | Asserts |
|---|---|
| Renderer entry shape | id line, summary, param list, `What it is:`, tabular fence for a known query |
| Renderer determinism | two renders are byte-identical |
| Tabular only | no graph-variant Cypher present; `db.schema.visualization()` absent |
| Space after label | `**What it is:** ` present, `**What it is:**R` absent |
| Excludes graph-only | a synthetic graph-only entry is skipped |
| Cache hit | second `build_catalog_context()` does not re-render (patch the renderer, assert one call) |
| Fingerprint invalidation | touching a catalog file makes the next call re-render |
| `invalidate_catalog_context` | forces a re-render without a file change |
| Prompt injection, LangChain path | the real `PromptTemplate` builds and `.format()`s **without raising**, `input_variables == ["schema","question"]`, and a literal `{id: $person_id}` survives unmodified |
| Prompt injection, provider path | the raw block reaches `cypher_instructions` with braces intact |
| No unescaped-brace regression | every `{...}` in the catalog is absent from `input_variables` on the LangChain path |
| Block appears exactly once | the block is not double-included (constant + placeholder) on either path |
| Constant excludes the block | `NEO4J_SCHEMA_PROMPT` contains no catalog Cypher |
| Startup failure tolerated | a loader raising leaves the global unset and does not raise |

Extend `tests/test_neo4j_chain_provider_pipeline.py` and
`tests/test_neo4j_chain_langchain_path.py` rather than duplicating their fixtures.

## Done criteria

- Both generation paths receive the catalog reference block — the LangChain path via
  `partial_variables`, the provider-native path via direct f-string interpolation. The
  LangChain `PromptTemplate` constructs and `.format()`s without raising, with
  `input_variables == ["schema", "question"]`.
- The block is tabular only, drafts included, one entry per catalog query, and byte-identical
  across requests. (Token cost is not a criterion — see the cost-background note.)
- No timestamp or per-request value sits in the stable region.
- The block re-renders when the catalog changes on disk, with no explicit hook.
- A malformed catalog does not stop the API from starting.
- The prompt forbids unbound `$` parameters, states the WBA-id-only rule with its name-based
  fallback, and permits exact match on `id` and enumerated properties (`type`, `status`,
  `permission`) while forbidding it on text properties (`name`, `title`, `summary`).
- Every brace added to `llm_neo4j_prompt.md` is doubled, and a `PromptTemplate` built from the
  resulting `NEO4J_SCHEMA_PROMPT` still reports `input_variables == ['question', 'schema']`.
- The defect in `people_and_identity/identity_mappings` is reported in the handoff, and no file
  under `queries_catalog/` is modified.
- `src/api/ai_agent/neo4j_prompt.md` is gone.
- All four CI gates green.

## STOP conditions

- **If `load_catalog()` turns out to mutate the files it reads** (e.g. a `.pyc`-style sidecar),
  stop — imperative: the fingerprint check would re-render every request. Verify the stat set
  is stable across two calls before relying on it.
- **If prompt caching cannot reach the block** on the LangChain path, stop and report. The
  block is affordable uncached, but the decision assumed caching; confirm rather than assume.
- **If `_format_history_block` output is interpolated *before* the catalog block** on either
  path, stop — that puts volatile text inside the stable prefix and defeats caching.
- **If you find yourself putting the catalog block inside `NEO4J_SCHEMA_PROMPT`** (or escaping
  braces in it), stop — that constant is spliced into the LangChain template by an f-string at
  `neo4j_chain.py:301`, so a block there is parsed as template syntax and the default path
  breaks. The block is a **separate value** composed at each call site.
- **If a rule you add to `llm_neo4j_prompt.md` needs a literal brace, and you are about to write
  it single**, stop — write it doubled (`{{...}}`) instead. The file is spliced into the LangChain
  template by an f-string, so a single `{id: $x}` self-registers as a template field and raises
  `KeyError` on every default-path request. This is the same trap as putting the block in the
  constant, reached through the rules prose. Run Step 4b's check before moving on.
- **If the LangChain-path test passes by string-matching the block's presence**, stop — that is
  the insufficient gate described in Step 3. It must build and `.format()` a real
  `PromptTemplate`.
- **If the catalog turns out to hold a non-read-only query** that the loader would reject, stop
  — a startup that self-heals would mask a broken catalog rather than surface it.

## Maintenance notes

- **The block is generated, never hand-edited.** `/app/data/agent_catalog_prompt.md` is a
  byproduct for inspection. Editing it changes nothing; the next render overwrites it.
- **Adding a catalog query is the only way to change the block.** No code change is needed, and
  no restart — the fingerprint picks it up on the next request. This is the intended workflow.
- **The prompt tells the model to reuse catalog queries first.** If the reference block is
  removed or the rule softened, the model reverts to generating from scratch, which is the
  behaviour this plan exists to replace.
- **A parameterized query added to the catalog must use a WBA id**, or the prompt's rule will
  mislead the model. The `person/*` family is the pattern to follow.
- **The catalog block is a separate value, not part of `NEO4J_SCHEMA_PROMPT`.** The constant
  holds static rules prose only. Both paths splice the constant into a template or f-string, so
  a block inside it would be parsed as template syntax on the LangChain path. Keep the two
  apart: static prose in the constant, the dynamic block composed at each call site. If a
  future third generation path is added, compose the block the same way — bind it, never
  interpolate it into a template string.
- **`docs/design/ai_agent_design_workflow.md` describes the Neo4j chain and must be swept** to
  mention the reference block, the two prompt inputs, and the tabular-only choice. The future
  work item "Adaptive Cypher query generation" stays open — decision 13 deliberately did not
  implement the id-resolution pipeline.
- **`draft` is not a quality signal here.** 126 of 140 are draft; excluding them would have
  removed nearly every person, github and jira query. Do not add a status filter.
- **Every query is now a prompt example, so catalog quality is prompt quality.** A bad query no
  longer just misleads a human reader — the model copies it. The one known case is
  `people_and_identity/identity_mappings`, which exact-matches the text property `name` with a
  placeholder value; it is reported in this plan's handoff rather than fixed. When reviewing
  catalog additions, check the Cypher against the prompt's rules: `$` parameters must be WBA
  ids, and text properties must use `CONTAINS`.
