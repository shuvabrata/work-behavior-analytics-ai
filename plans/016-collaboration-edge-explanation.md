# Plan 016: Explain how a collaboration edge weight was calculated

## Status

COMPLETE pending the operator's browser pass — Steps 1, 2, 3, 3b, 3c, 3d and 4
are all done, reviewed and accepted. The only outstanding item is the end-to-end
browser confirmation across both collaboration pages (the `ui` container has no
source bind-mount, so it cannot be automated from here).

The feature: `GET /api/v1/graph/collaboration-network/explain` returns the
18-layer derivation of one pair's weight, reconciling exactly with the scoring
query at ~30 ms per pair. On the collaboration pages, the edge panel's **`weight`
value** is the Explain affordance (decision 20) and opens a modal that renders
only the contributing layers — coloured by node type, with two-level artifact
disclosure, a source link and a Graph deep-link per artifact. The scoring query
is byte-identical; the design doc in `docs/design/collaboration-network-design.md`
documents the endpoint (§5.3), the invariant (§3), the query shape (§3.1) and the
affordance (§6.9).

### Gate 3 record — REVISE (2026-11-29)

Step 3 landed in the working tree, uncommitted, on `feature/explain-edge`.
Functionally complete but **two defects**, both found after the operator ran the
UI in a browser.

**What holds.** Link scoping is genuinely pinned by `tests/test_shared_graph_components.py`
in all four directions (present when enabled; absent by default; absent when
disabled; absent on a node even when enabled), plus prefix-verbatim and the
`ValueError`. The wiring tests assert `GLOBAL_CALLBACK_MAP` registration and walk
the layout tree for exact ids. The full unit suite is green (2870 passed, 2
skipped). `url.search` is read as `State` rather than `Input`, so a filter change
cannot re-fire the callback with a stale `n_clicks` — a deliberate improvement on
the plan text, and the right call.

**Defect 1 — "working two-level disclosure" is not implemented.** Done criterion 7
and decision 12 both require *"expand a row for its artifacts"*. There is no
`dbc.Collapse`, `html.Details`, chevron, `aria-expanded` or second callback
anywhere in the three explain modules. Every artifact renders unconditionally:
measured on the `herosjourney ↔ leon1418` shape, 93 rendered text lines of which
79 are artifact lines, with zero interactive elements. The suite does not catch
this — every render test asserts against the *flat* rendering, so it stays green
while the specified interaction is absent.

**Defect 2 — the modal does not open until the query returns.** The single server
callback owns `is_open` **and** the body, so `dbc.Modal(is_open=True)` is not
applied until the whole Neo4j round-trip finishes. Measured: the explain query for
one pair takes **7–10 s**, so the click appears to do nothing for that whole
period. `dcc.Loading` cannot help here — the spinner only fires for components
*inside* its subtree, and it is gated on the same round trip that opens the modal.

**The latency is a query defect, not a slow API.** The pair predicate is applied
*after* each block's traversal and `WITH`, so Neo4j expands every pair in the graph
before filtering to the requested one:

| Query | Time |
|---|---|
| Heavy real pair (4 layer rows) | 8.74 s |
| **Nonexistent pair (0 rows)** | **10.44 s** |

A pair with no activity at all costs *more* than a heavy real pair, which is only
possible if the work is done before the filter is reached. The fix is to push the
pair restriction into each `MATCH` (`WHERE (personA.id = $person_a AND
personB.id = $person_b) OR (personA.id = $person_b AND personB.id = $person_a)`)
so the expansion is bounded to two people's activity.

Fixes are scoped as **Step 3b** below.

### Gate 2 record (2026-11-29)

Step 2 landed in the working tree, uncommitted, on `feature/explain-edge`.

- **2a** `ExplainRole`, `ExplainArtifact`, `ExplainLayer`, `ExplainGates`,
  `ExplainPerson`, `CollaborationExplainResponse` added to
  `src/api/api/graph/v1/model.py`.
- **2b** New `src/api/analytics/collaboration/explain.py`: `OUTPUT_ONLY_GATES`
  and `build_layer_breakdown(records, config)`. All 18 layers always present;
  `raw = float(evidence_count)`; `sub = raw × weight` (raw) else
  `log(raw + 1) × weight`; a disabled layer reports `enabled: false` and
  `sub_score: 0.0` while still carrying any `evidence_count` the query returned.
  A loader entry (`load_collaboration_explain_query`) was added to
  `queries_loader.py`.
- **2c** `get_collaboration_explain(person_a, person_b, config, artifact_limit)`
  in `service.py`: params are `to_cypher_parameters()` **minus**
  `OUTPUT_ONLY_GATES` — keys removed, not set to `None`; raises
  `CollaborationDataUnavailable` on an empty result; bot flags via
  `name.endswith("[bot]")`.
- **2d** Route `GET /collaboration-network/explain` in `router.py`, mirroring the
  ego route's 400/404/500 mapping, `person_a`/`person_b` required,
  `artifact_limit: int = 25 (ge=0, le=200)`, 18 `w_*` literal defaults.
- **2e** Authz entry added to `matrix.py`; the route registers with
  `require_user` (verified via `api_operations(app)`).
- **2f** New `tests/test_collaboration_explain.py` (17 tests);
  `tests/test_collaboration_endpoints.py` extended — `EXPLAIN_PATH` added to
  `_ROUTES`, `EXPECTED_DEFAULTS`, `_request_url`, and **to all four hardcoded
  `@pytest.mark.parametrize` lists**, which is what makes the existing
  declaration guard actually cover the new route rather than appear to;
  `tests/z_collab_validation/test_collaboration_layers.py` extended with
  `test_explain_query_isolates_each_layer`.
- **Reconciliation verified independently by the reviewer**, through the real
  `get_collaboration_explain` service against live Neo4j, not taken from the
  executor's report. Three top-scoring pairs —
  `herosjourney/leon1418` (183.84948171933837),
  `stobrien89/smilkuri` (180.49306144334054),
  `osama-rizk/soberm` (160.98780767762025) — each had
  `total_weight == sum(sub_score over enabled layers)` exactly and
  `total_weight ==` the scoring query's `total_collaboration_score` to <1e-6.
  Every response carried 18 layers and all 12 per-layer fields of decision 8.
  `truncated` observed working (`evidence_count=52`, 50 artifacts returned,
  `truncated=true`); `roles` present on directional layers and `None` on the
  symmetric one; a divergent pair appeared naturally among the top three
  (`evidence_count=38`, `artifacts_total=36`) with reconciliation still exact.
- **Decision 9 pinned on both halves** by real tests: the binding half asserts
  `set(OUTPUT_ONLY_GATES).isdisjoint(parameters)` on what the patched
  `execute_cypher_query` actually receives (non-vacuous — `to_cypher_parameters()`
  does emit all three keys), and the reported half asserts the response's `gates`
  echo the caller's values.
- **Gates** targeted suites `tests/test_collaboration_explain.py`,
  `tests/test_collaboration_endpoints.py`, `tests/test_authz_matrix.py`,
  `tests/test_collaboration_config.py` → 69 passed; `mypy src/` → 345 files
  clean; `pylint src --score=y` → 10.00/10; `bandit -c .bandit.yml -r src/ -lll`
  → High: 0.
- **Scope** `collaboration_score.cypher` byte-identical. One file beyond the
  plan's list was edited: `tests/test_authz_matrix.py`, whose
  `test_enumeration_is_non_empty` pins the literal live-operation count (65 → 66).
  The plan described that suite as auto-enumerating; the enumeration *is*
  automatic, but the count assertion is not. Documented here as an accepted
  deviation — the edit is a one-line count bump that growing the app requires.
- **Remaining for the operator** the Gate 2 `curl` against the Compose stack with
  a bearer token; the route is bearer-guarded by design, so the executor verified
  the schema by calling the service directly instead.

### Gate 1 record (2026-11-29)

Step 1 landed in the working tree, uncommitted, on `feature/explain-edge`.

- **1a** `LAYER_DAMPING` and `LAYER_UNITS` added to
  `src/domain/collaboration/config.py`, keyed exactly by `LAYER_ORDER` (18/18/18).
  Completeness pinned by two tests in `tests/test_collaboration_config.py`
  (`set(LAYER_DAMPING) == set(LAYER_ORDER)`, same for `LAYER_UNITS`).
- **1b** `collaboration_explain.cypher` written: 18 blocks in `LAYER_ORDER`
  order, each reproducing the scoring query's `MATCH`/`WHERE`/canonicalisation
  verbatim, plus the identical orientation-agnostic pair predicate,
  `'<key>' AS layer`, the scoring query's exact count expression as
  `evidence_count` (plain for layers 1/2/5, `DISTINCT` elsewhere), a
  `collect(DISTINCT …)[0..$artifact_limit]` list, and
  `count(DISTINCT …) AS artifacts_total`. `roles` present on the nine
  directional layers only; `CASE` kinds for the polymorphic layers; the
  github::/jira:: discriminators and the layer-3 suffix gate copied verbatim;
  no damping in Cypher.
- **1c** Reconciliation verified **independently by the reviewer** against live
  Neo4j (5.26.33-community), not taken from the executor's report. Four pairs —
  `herosjourney/leon1418` (183.849482), `stobrien89/smilkuri` (180.493061),
  `bgospodarek/bot-dcapt` (118.958797), `sebpalmerio/DerekFrank` (108.493061) —
  each `sum(sub_score)` matched the scoring query's
  `total_collaboration_score` to within 1e-6.
- **1c (divergent class)** The layer-2 divergence path was exercised on three
  separately-chosen pairs, e.g. `wty-Bryant/sbiscigl`: `evidence_count=6`,
  `artifacts_total=4`, and reconciliation still exact (27.493061 == 27.493061).
  Measured live across the graph: 1312 pairs carry both review relations, of
  which **29 diverge** — the plan's §2b "31 pairs" figure is wrong; the
  divergence count (29) is correct.
- **1d** The reconciliation invariant is recorded in the query file's header.
- **Gates** on the changed files: `pytest tests/test_collaboration_config.py -q`
  → 26 passed; `mypy` clean; `flake8` clean; `pylint` 10.00/10.
- **Scope** `collaboration_score.cypher` is byte-identical (`git diff` empty).
  No other in-scope file touched. Pre-existing `docker-compose.yml` and
  `plans/README.md` changes untouched.
- **Correction applied** The prior "31 pairs carry both relations" wording is
  superseded by the measured 1312 pairs / 29 diverging. §2b has been corrected.

## Why this matters

A collaboration edge carries a single number — `total_collaboration_score` —
produced by summing 18 weighted signal layers. Nothing in the product tells the
user *why* that number is what it is. Two people can have a weight of 47 for
completely different reasons: 400 shared files, or nine PR reviews and a Jira
reporting loop. Today the UI shows the number and nothing else, so the number is
unfalsifiable — a user cannot tell a real working relationship from an artefact
of someone touching a lockfile, and cannot see which layer drove the score.

This plan adds an explain endpoint that returns the full derivation of one pair's
weight, and a modal that renders it, so any edge can be traced back to the
specific Issues, Pull Requests, Files, Sprints and documents that produced it.

## Decisions (settled with the operator)

| # | Decision | Choice |
|---|---|---|
| 1 | Where the explanation comes from | A **separate** `collaboration_explain.cypher`. The scoring query stays byte-identical, so the graph's weights cannot change as a side effect. |
| 2 | Endpoint input | The **full definitional config** plus the pair, so the breakdown reconciles with the weight the user is looking at. Response echoes the applied `config`. |
| 3 | Payload shape | **One self-contained response**, every layer's artifacts inlined with a per-layer cap and `truncated` / `artifacts_total` markers. Deep-dive is client-side; no second round-trip. |
| 4 | Pair narrowing | Pushed **into each block**, as a uniform predicate after canonicalisation, so the scan is bounded to two people's activity rather than the whole graph. |
| 5 | Artifact envelope | `{kind, wba_id, label, roles}`. **No** `node {.*}`, no `props`. |
| 6 | `label` source | `coalesce(artifact._display_name, artifact.id)` — the connector pipeline's injected display name, which is the same source the UI's `_resolve_display_name` prefers first. No move of UI code into `src/domain/`. |
| 7 | Response schema | `person_a`, `person_b`, `total_weight`, `layers[]`, `gates`, `config`. All 18 layers always present, including zero-count ones. |
| 8 | Per-layer fields | `key`, `label`, `enabled`, `weight`, `damping`, `unit`, `evidence_count`, `raw_score`, `sub_score`, `artifacts[]`, `artifacts_total`, `truncated`. |
| 9 | Which gates the query applies | **Definitional only** — window, layer enablement, weights, file-suffix exclusion. `min_pair_score`, `exclude_bots` and `focus_id` are **accepted and reported, never bound**. |
| 10 | UI placement | An **Explain affordance** in the edge details panel, opening a **modal**. As first landed it was a text link below the properties table; **superseded by decision 20** — the `weight` value itself is the affordance. |
| 20 | Where the affordance lives (2026-11-30) | The edge panel's **`weight` value cell** is the clickable Explain affordance, via a per-key value-cell registry on `render_properties_table`. The below-table link is removed. Chosen over special-casing the edge branch because that function is shared by five call sites, so every future rich value would otherwise add another branch. It reuses the `{prefix}-explain-link` id, so the modal callback is unchanged. |
| 11 | Modal fetch | Link click → server callback → `api_client.get_json` → render. No eager fetch on edge selection. |
| 12 | Deep dive | **Two levels**: summary (one row per layer, sorted by `sub_score` desc) → expand a row for its artifacts. Level 2 is already in the payload. |
| 13 | Shared-component scoping | `build_element_properties_content` gains **`explain_edge_enabled: bool = False`** plus **`edge_action_prefix: str \| None = None`** (the link id is per-page prefixed, unlike `expand_node_enabled`'s single hardcoded id). Never keyed on data presence. |
| 14 | Component location | The modal lives in **`src/ui/components/`**, because both collaboration page packages need it and a module inside one page package cannot be imported by the other. |
| 15 | Client cache | **One entry**, keyed on `(pair, config)`, held in a `dcc.Store` for the modal's lifetime. Operator may strike this. |
| 16 | Endpoint surface | `GET /api/v1/graph/collaboration-network/explain`, definitional params + pair + `artifact_limit`. No `min_pair_score` binding, no `focus_id`, no org-topology knobs, no `max_collaborators`. |
| 17 | Orientation | The pair predicate is **orientation-agnostic** (see *Current state — the canonicalisation correction*). The response reports the canonical `(p1, p2)` the query returned. |
| 18 | Id convention | Per-page prefix (`collab-explain-*` / `ego-explain-*`), matching `create_controls_bar("collab")` and `register_fullwidth_callback("collab")`. |
| 19 | The layer-stitching refactor | **Out of scope here.** Deferred to plan 017, which lands after this one and is gated by the drift test this plan adds. |

## Current state — verified findings

Every claim below was checked against the working tree. Re-verify with the
commands in *Commands you will need* before starting.

### The scoring query, and what it throws away

`src/api/analytics/collaboration/queries/collaboration_score.cypher` is 262 lines:
18 `UNION ALL` blocks inside one `CALL () { … }`, then an outer stage.

Each block has the same three-part shape — the shape the design doc calls the
layer contract:

```cypher
MATCH <traversal>
WHERE $include_<layer> AND <pair not self> AND <window gate>
WITH CASE WHEN elementId(x) < elementId(y) THEN x ELSE y END AS p1,
     CASE WHEN elementId(x) < elementId(y) THEN y ELSE x END AS p2,
     <artifact>
RETURN p1, p2, <count expr> * $weight_<layer> AS sub_score
```

**The artifact variable is discarded at the `RETURN`.** `work`, `f`, `s`, `doc`,
`pr`, `entity` never leave Neo4j. There is therefore no way to explain a weight
from the current response — the evidence does not cross the boundary.

The outer stage only sums, then filters:

```cypher
WITH p1, p2, sum(sub_score) AS total_collaboration_score
WHERE total_collaboration_score >= $min_pair_score
  AND ($focus_id IS NULL OR p1.id = $focus_id OR p2.id = $focus_id)
  AND (NOT $exclude_bots OR (NOT p1.name ENDS WITH '[bot]' AND NOT p2.name ENDS WITH '[bot]'))
```

This is why the gates split into two families (decision 9): the outer `WHERE`
decides *which pairs appear*, not *what a pair is worth*. The window, the layer
enablement, the weights and the file-suffix list all sit inside the blocks and
therefore define the score.

### The 18 layers, with their artifact, count expression, damping and unit

This table is the reference for the explain query. `damping` and `unit` are
**new** taxonomy data this plan adds (decision 8); `artifact` and `count` are
read straight off the existing query.

| # | Layer key | Artifact | Count expression | Damping | Unit | Directional |
|---|---|---|---|---|---|---|
| 1 | `reporter_assignee` | `Issue` | `count(work)` | raw | issues | yes — reporter / assignee |
| 2 | `pr_reviews` | `PullRequest` | `count(pr)` | raw | pull requests | yes — reviewer / author |
| 3 | `shared_file_commits` | `File` | `count(DISTINCT f)` | log | files | no |
| 4 | `sprint_coworkers` | `Sprint` | `count(DISTINCT s)` | log | sprints | no |
| 5 | `explicit_review_requests` | `PullRequest` | `count(pr)` | raw | pull requests | yes — reviewer / author |
| 6 | `epic_overlap` | `Epic` | `count(DISTINCT e)` | log | epics | no |
| 7 | `confluence_co_authorship` | `Page` \| `Blogpost` | `count(DISTINCT doc)` | log | documents | no |
| 8 | `confluence_comment_engagement` | `Page` \| `Blogpost` | `count(DISTINCT doc)` | log | documents | yes — commenter / author |
| 9 | `confluence_co_commenters` | `Page` \| `Blogpost` | `count(DISTINCT doc)` | log | documents | no |
| 10 | `confluence_mentions` | `Page` \| `Blogpost` | `count(DISTINCT doc)` | log | documents | yes — author / mentioned |
| 11 | `github_pr_comment_engagement` | `PullRequest` | `count(DISTINCT pr)` | log | pull requests | yes — commenter / author |
| 12 | `github_pr_co_commenters` | `PullRequest` | `count(DISTINCT pr)` | log | pull requests | no |
| 13 | `github_issue_comment_engagement` | `Issue` (`github::`) | `count(DISTINCT issue)` | log | issues | yes — commenter / author |
| 14 | `github_issue_co_commenters` | `Issue` (`github::`) | `count(DISTINCT issue)` | log | issues | no |
| 15 | `jira_issue_comment_engagement` | `Issue` (`jira::`) | `count(DISTINCT issue)` | log | issues | yes — commenter / author |
| 16 | `jira_issue_co_commenters` | `Issue` (`jira::`) | `count(DISTINCT issue)` | log | issues | no |
| 17 | `jira_epic_initiative_comment_engagement` | `Epic` \| `Initiative` (`jira::`) | `count(DISTINCT entity)` | log | epics | yes — commenter / author |
| 18 | `jira_epic_initiative_co_commenters` | `Epic` \| `Initiative` (`jira::`) | `count(DISTINCT entity)` | log | epics | no |

`artifact` and `count` **differ per layer** — this is why the explain query is 18
hand-written blocks rather than a template, and why the deferred stitching
refactor (plan 017) uses section markers rather than a parameterised generator.

### The canonicalisation correction

Decision 4 as originally discussed said the server would canonicalise the pair
before binding. **It cannot.** The query orders the pair by `elementId`, which is
a Neo4j-internal identity that no caller can compute from two `wba_id`s.

The mechanism that actually works is an orientation-agnostic predicate, applied
uniformly after the existing canonicalisation `WITH`:

```cypher
WITH p1, p2, work
WHERE (p1.id = $person_a AND p2.id = $person_b)
   OR (p1.id = $person_b AND p2.id = $person_a)
```

This is correct because the score is symmetric: `(p1, p2)` is an unordered pair.
The response then reports `person_a` / `person_b` as the query returned them, so
the caller sees the canonical orientation without having had to guess it.

Note the graph's own edge id uses a *different* canonical order — `sorted((source,
target))` over `wba_id` strings, in `algorithm.py`. The two orders disagree, and
it does not matter: both are orderings of the same unordered pair.

### `_display_name` is already on every artifact node

Decision 6 rests on this, so it was verified rather than assumed.

`GraphNode` in `src/connectors/neo4j_db/node_base.py` is the abstract base every
node dataclass inherits. `_inject_computed_properties` writes `_display_name` on
every node it persists. The default resolution is `name` → `title` → `summary` →
`key` → `id`; `File` overrides it to return `path`
(`src/connectors/neo4j_db/models.py`, the `File` class). Every artifact type in
the table above is such a subclass.

So the label needs no resolution logic in this feature — `coalesce(node._display_name,
node.id)` covers every layer, and the `coalesce` only fires for stub nodes.

This also means **no UI code moves**: the UI's `_resolve_display_name`
(`src/ui/pages/graph/utils/data_transform.py`) prefers `_display_name` first,
which is exactly the value we return, so the two already agree by construction.

### The UI reaches the API over HTTP, not in process

`docs/design/collaboration-network-design.md` §6.7 states the collaboration pages
"import the service functions and call them directly, in process, with no HTTP
request", and its table says "Direct in-process call to the service function".

**That is stale.** The code does the opposite:

- `src/ui/pages/collaboration_network/callbacks/filter.py` calls
  `api_client.get_json("/api/v1/graph/collaboration-network", params=…)`.
- `src/ui/pages/collaboration_network_ego/callbacks/filter.py` does the same for
  the `/ego` path.
- `src/ui/collaboration_params.py` exists solely to serialize a config into the
  flat query params those HTTP calls take.

This matters for decision 11: the modal follows the HTTP pattern, and the design
doc needs correcting in the same change.

### `config_to_query_params` is already the single source of truth

`src/ui/collaboration_params.py` owns:

- `config_to_query_params(config)` — emits **every** field explicitly, so the
  endpoint's own `Query(default=…)` values never participate.
- `ego_query_params(config, focus_id, max_collaborators)` — the shared subset with
  the four org-only keys stripped (`_ORG_ONLY`), plus `person` and
  `max_collaborators`. Note the focus param is named `person` on the ego endpoint,
  not `focus_id`.
- `translate_api_error(exc)` — maps `ApiError` onto the domain exceptions the
  callbacks catch, keyed on `detail.error` rather than the bare status.

The explain params must be built by a third function here, not assembled by hand
in the modal callback.

### The shared properties panel, and its two page consumers

`build_element_properties_content(data, *, expand_node_enabled=True)` in
`src/ui/components/common.py` renders the panel. Its edge branch ends with:

```python
meta_items = [("from", source_id), ("to", target_id)]
if properties:
    meta_items += sorted(properties.items())
return html.Div([header, render_properties_table(meta_items)])
```

`render_properties_table` does **not** accept components as values. It calls
`str(value)` on every value before rendering (`common.py:923`), then formats that
string — so a component passed as a value renders as its Python `repr` text, and
its id never reaches the DOM. Components *do* survive on the **key** side, which
is passed through untouched (`common.py:1006`, via `_panel_metric_key_cell`); that
is the channel the `(i)` tooltip icons use. The Explain link therefore does not go
inside the table — it is appended **below** it, exactly as the node branch already
appends the Expand Node block (`common.py:1128`).

The function's own docstring records that it is shared by the graph page, the
collaboration pages and the timeline detail modal — which is why decision 13
scopes the link behind an explicit parameter rather than a data-shape test.

Both collaboration pages already wire this panel:

- `src/ui/pages/collaboration_network/callbacks/display.py` →
  `Output("collab-details-panel", "children")`, inputs `selectedNodeData` and
  `selectedEdgeData` on `collab-cytoscape`.
- `src/ui/pages/collaboration_network_ego/callbacks/display.py` → the same shape
  on `ego-details-panel` / `ego-cytoscape`.

### Modal and registration precedents

- `dbc.Modal` is already used: `src/ui/pages/timeline/layout.py` (detail modal),
  and the settings pages (`graph_styling/components.py`,
  `user_management/layout.py`).
- Shared-component callbacks are registered by a factory function called from a
  page package: `register_fullwidth_callback("collab")`,
  `register_edge_hover_dimming_callback("collab-cytoscape")`,
  `register_loading_overlay_hider(...)`.

### The endpoint tests and their blind spot

`tests/test_collaboration_endpoints.py` is the pattern to extend. It keeps an
`EXPECTED_DEFAULTS` map of every setting each endpoint must declare, and probes
with values no default equals (`PROBE_WEIGHT = 7.5`, `PROBE_GAP_X = 9999.0`).

Its module docstring states the failure mode it guards: **FastAPI silently drops
any query parameter a route does not declare**, and
`CollaborationNetworkConfig.from_query_values` then falls back to defaults — so a
missing declaration produces a result built from weights the caller never chose,
with no error. The new endpoint needs the same guard.

### Authz

`src/api/auth/matrix.py` declares a role per route, and
`tests/test_authz_matrix.py` fails if a route is missing. Current collaboration
entries are `("GET", "/api/v1/graph/collaboration-network"): "user"` and the
`/ego` sibling. The new route needs an entry.

### The layer-validation suite

`tests/z_collab_validation/` runs each layer in isolation against live Neo4j and
writes timestamped HTML/JSON reports to `tests/z_collab_validation/results/`
(gitignored). Marked `integration` + `neo4j`. It is the precedent for verifying a
single layer returns rows before trusting it in combination, and it is the
natural home for a per-layer explain check.

## Commands you will need

```bash
# Activate first — every command below assumes it.
source .venv/bin/activate

# Re-verify the layer table above against the live query file.
grep -n "RETURN p1, p2" src/api/analytics/collaboration/queries/collaboration_score.cypher

# Confirm the artifact variable each block discards (the reason this plan exists).
grep -n "^  WITH\|^  RETURN\|^  MATCH" src/api/analytics/collaboration/queries/collaboration_score.cypher | head -60

# Confirm _display_name is universal (decision 6 depends on it).
grep -n "_inject_computed_properties\|def display_name" src/connectors/neo4j_db/node_base.py

# Confirm the pages use HTTP, not in-process calls (contradicts design doc §6.7).
grep -rn "api_client.get_json" src/ui/pages/collaboration_network/ src/ui/pages/collaboration_network_ego/

# Confirm the config module's real path (the design doc names a stale one).
ls src/domain/collaboration/config.py

# Unit tests (the regression gate)
pytest -m unit tests -q

# Targeted suites while working
pytest tests/test_collaboration_endpoints.py -q
pytest tests/test_collaboration_config.py -q
pytest tests/test_shared_graph_components.py -q
pytest tests/test_collab_query_param_roundtrip.py -q
pytest tests/test_collaboration_network_page.py tests/test_ego_page_callbacks.py -q

# Live-Neo4j per-layer validation (needs `docker compose up -d neo4j`)
pytest tests/z_collab_validation/ -v

# Static gates — all four must be green
mypy src/
pylint src --score=y
flake8
bandit -c .bandit.yml -r src/ -lll

# Manual look at the endpoint (needs the Compose stack up)
curl -s "https://localhost/api/v1/graph/collaboration-network/explain?person_a=…&person_b=…" -H "Authorization: Bearer …" | jq
```

## Scope

### In scope

- `src/domain/collaboration/config.py` — the `damping` and `unit` per-layer
  taxonomy tables, declared beside `LAYER_LABELS`.
- `src/api/analytics/collaboration/queries/collaboration_explain.cypher` — new.
- `src/api/analytics/collaboration/queries_loader.py` — a loader for it.
- `src/api/analytics/collaboration/explain.py` — new: the `OUTPUT_ONLY_GATES`
  constant, the per-layer projection/assembly helpers and the reconciliation
  invariant.
- `src/api/api/graph/v1/model.py` — `CollaborationExplainResponse` and its
  nested models.
- `src/api/api/graph/v1/service.py` — `get_collaboration_explain`.
- `src/api/api/graph/v1/router.py` — the new route.
- `src/api/auth/matrix.py` — the role entry.
- `src/ui/collaboration_params.py` — `explain_query_params`.
- `src/ui/components/common.py` — the `explain_edge_enabled` and
  `edge_action_prefix` parameters on `build_element_properties_content`.
- `src/ui/components/collaboration_explain.py` — new: modal, renderer, and the
  callback registrar.
- Both collaboration page packages — layout composes the modal; callbacks package
  registers the callback and passes `explain_edge_enabled=True` with its own
  prefix.
- Tests, per *Test plan*.
- `docs/design/collaboration-network-design.md` — the explain endpoint, the UI
  section, and the two stale claims corrected.

### Out of scope

- **The two-query stitching refactor** — plan 017.
- **Any change to `collaboration_score.cypher`.** It must remain byte-identical
  (decision 1). If it needs to change, stop and re-plan.
- **Artifact deep links.** The envelope carries `wba_id`; turning that into a
  Graph-page link is a phase-2-of-phase-2 decision, and it would pull in
  `person_network_url`'s encoding contract.
- **A server-side cache.** The design has none by design (§6.8), and this feature
  does not introduce one.
- **Per-artifact property display.** Decision 5 dropped `props`/`node {.*}`;
  artifacts are `{kind, wba_id, label, roles}` and nothing more.

## Git workflow

Work on a feature branch off `main`, e.g.
`feature/collab-edge-explanation`. **Do not commit, push or open a PR** — leave
everything in the working tree and report it. One commit at the end only if the
operator asks.

## Steps

Step boundaries are human review gates, not work boundaries. Each step is
reviewed and confirmed before the next begins.

---

### Step 1: Taxonomy + the explain query

**Goal:** the explain Cypher returns the correct per-layer evidence for one pair,
verified against live Neo4j, before any Python consumes it.

**1a. Add the per-layer taxonomy.** In `src/domain/collaboration/config.py`, beside
`LAYER_LABELS` and `DEFAULT_LAYER_WEIGHTS`, add two tables keyed by layer:

```python
LAYER_DAMPING: Dict[str, str] = {
    "reporter_assignee": "raw",
    "pr_reviews": "raw",
    "explicit_review_requests": "raw",
    # … every remaining layer: "log"
}

LAYER_UNITS: Dict[str, str] = {
    "reporter_assignee": "issues",
    "pr_reviews": "pull requests",
    "shared_file_commits": "files",
    # … per the table in Current state
}
```

Both must cover **every** key in `LAYER_ORDER`. Add a module-level assertion or a
unit test that they do — a missing key must fail loudly, not default silently.

These three tables are the feature's public vocabulary, exactly as `LAYER_LABELS`
already is: the query, the API and the UI are all generated from them.

**1b. Write `collaboration_explain.cypher`.** Same 18 blocks in `LAYER_ORDER`,
same `MATCH`/`WHERE`/canonicalisation `WITH` as the scoring query — copied
verbatim — then two additions per block:

```cypher
// … existing MATCH, WHERE and canonicalisation WITH, unchanged …
WITH p1, p2, work, reporter, assignee
WHERE (p1.id = $person_a AND p2.id = $person_b)
   OR (p1.id = $person_b AND p2.id = $person_a)
RETURN p1, p2, 'reporter_assignee' AS layer,
       count(work) AS evidence_count,
       collect(DISTINCT {
         kind: 'Issue',
         wba_id: work.id,
         label: coalesce(work._display_name, work.id),
         roles: [{person: reporter.id, role: 'reporter'},
                 {person: assignee.id, role: 'assignee'}]
       })[0..$artifact_limit] AS artifacts,
       count(DISTINCT work) AS artifacts_total
```

Rules that apply to all 18 blocks:

- The `WHERE` predicate is **identical in every block** (decision 17). It sits
  after canonicalisation so `p1`/`p2` are already ordered.
- `evidence_count` uses **exactly** the count expression the scoring query uses —
  `count(work)` where the score uses `count(work)`, `count(DISTINCT f)` where it
  uses `count(DISTINCT f)`. The scoring query is the authority; do not normalise
  these to `DISTINCT` everywhere.
- **`collect` and `artifacts_total` are always `DISTINCT`; `evidence_count` is
  not.** These are two different questions and they can have two different
  answers:
  - `evidence_count` drives `sub_score`, so it must reproduce the scoring query's
    expression verbatim — plain where the score is plain — or reconciliation
    breaks.
  - The artifact *list* must be distinct, because a traversal can bind the same
    artifact more than once. Layer 2 is the live example: its `MATCH` alternates
    `<-[:REVIEWED_BY|REQUESTED_REVIEWER]-`, so a `PullRequest` that is both
    reviewed and had a review requested binds **once per relation**.

  So `artifacts_total <= evidence_count`, and **equality is not expected** for
  the three layers whose scoring expression is a plain count (1, 2 and 5).
- The **damping is not applied in Cypher.** The block returns the raw count and
  the Python layer applies `log(count + 1) × weight` or `count × weight` per
  `LAYER_DAMPING`. Applying it in Cypher would mean 18 near-identical expressions
  that must be kept in step with a Python table — one authority is better.
- `roles` is emitted **only for directional layers** (the nine marked "yes" in
  the table). Symmetric layers omit the key entirely rather than emitting `[]`.
- `kind` for the polymorphic layers uses an explicit `CASE`:
  `CASE WHEN doc:Page THEN 'Page' ELSE 'Blogpost' END`, and
  `CASE WHEN entity:Epic THEN 'Epic' ELSE 'Initiative' END`.
- The GitHub/Jira `Issue` discriminator (`issue.id STARTS WITH 'github::Issue::'`
  / `'jira::Issue::'`) and the Jira Epic/Initiative one (`entity.id STARTS WITH
  'jira::'`) are copied verbatim — without them, layers 13–18 read each other's
  nodes.
- The `excluded_file_suffixes` gate stays **inside layer 3 only**, as it is today.
- `collect(DISTINCT …)` with a map payload: `DISTINCT` over maps compares by
  value, which is what we want — one entry per distinct artifact. Use the
  `DISTINCT` form in **every** block, including layers 1, 2 and 5.
- **The slice accepts a bound parameter.** `collect(…)[0..$artifact_limit]` is
  verified working on this stack (Neo4j 5.26.33-community):

  ```cypher
  WITH [1,2,3,4,5] AS xs RETURN xs[0..$lim] AS cut   //  $lim=2  ->  [1, 2]
  ```

  So the per-layer cap stays in Cypher and no Python-side truncation is needed.
  The bound parameter goes on the right of the `..` range, as above; that is the
  supported form. The catalog's existing slices use literals
  (`collect(x)[0..5]`), but a parameter works identically.

**1c. Verify each block against live Neo4j.** Add a temporary script or extend
the validation suite, pick a real pair with a non-trivial score, and confirm for
every layer that `evidence_count` matches what the scoring query's count
expression yields for that pair. The strongest check is the reconciliation
invariant in 1d.

Include a pair from layer 2 that carries **both** `REVIEWED_BY` and
`REQUESTED_REVIEWER` on the same `PullRequest`. Such pairs exist on the live
graph, and they are the only ones where `evidence_count` and `artifacts_total`
diverge — so a verification run that happens to pick only clean pairs will not
exercise the divergent path at all. Find one with:

```cypher
MATCH (reviewer:Person)<-[:REVIEWED_BY|REQUESTED_REVIEWER]-(pr:PullRequest)-[:CREATED_BY]->(author:Person)
WHERE elementId(reviewer) <> elementId(author)
WITH CASE WHEN elementId(reviewer) < elementId(author) THEN reviewer ELSE author END AS p1,
     CASE WHEN elementId(reviewer) < elementId(author) THEN author ELSE reviewer END AS p2,
     pr
WITH p1, p2, count(pr) AS ev, count(DISTINCT pr) AS dist
WHERE ev <> dist
RETURN p1.id, p2.id, ev, dist LIMIT 5
```

**1d. State the reconciliation invariant.** In a docstring or a test comment,
record the property the whole feature rests on:

> For any pair, `sum(sub_score over enabled layers) == total_collaboration_score`
> as the scoring query returns it for that pair under the same definitional config.

This is the only thing that makes the explanation *an explanation* rather than a
plausible-looking second opinion.

**Gate 1:** `collaboration_explain.cypher` exists; the layer table above matches
it; live Neo4j confirms the reconciliation invariant for at least three pairs
chosen to exercise raw layers, log layers and a directional layer. The operator
reviews the query file.

---

### Step 2: The explain API

**Goal:** `GET /api/v1/graph/collaboration-network/explain` returns the schema of
decision 7, with the response models, service, route, authz entry and tests.

**2a. Response models** in `src/api/api/graph/v1/model.py`:

```python
class ExplainArtifact(BaseModel):
    kind: str
    wba_id: str
    label: str
    roles: list[ExplainRole] | None = None

class ExplainRole(BaseModel):
    person: str
    role: str

class ExplainLayer(BaseModel):
    key: str
    label: str
    enabled: bool
    weight: float
    damping: Literal["raw", "log"]
    unit: str
    evidence_count: int
    raw_score: float
    sub_score: float
    artifacts: list[ExplainArtifact]
    artifacts_total: int
    truncated: bool

class ExplainGates(BaseModel):
    lookback_days: int
    min_pair_score: float
    exclude_bots: bool
    excluded_file_suffixes: list[str]
    pair_meets_min_score: bool
    person_a_is_bot: bool
    person_b_is_bot: bool

class CollaborationExplainResponse(BaseModel):
    person_a: ExplainPerson
    person_b: ExplainPerson
    total_weight: float
    layers: list[ExplainLayer]
    gates: ExplainGates
    config: dict[str, Any]
```

`ExplainPerson` is `{wba_id, name}`. `person_a`/`person_b` are the **canonical**
orientation the query returned, not the caller's argument order.

**2b. Assembly** in a new `src/api/analytics/collaboration/explain.py`:

- `build_layer_breakdown(records, config) -> list[ExplainLayer]` — turns the
  query's per-(pair, layer) rows into one entry per layer in `LAYER_ORDER`,
  filling `weight` from `config.weights`, `damping`/`unit` from the taxonomy,
  and computing `raw_score` and `sub_score`.
- The arithmetic is the one place it exists:

  ```python
  raw = float(record["evidence_count"])
  sub = raw * weight if damping == "raw" else math.log(raw + 1) * weight
  ```

  `log(0 + 1) == 0.0`, so a zero-count layer contributes zero without a special
  case — the same `or 1.0` reasoning `normalize_edge_weights` already documents.
- `enabled` is `layer in config.enabled_layers`; a **disabled** layer still
  appears in the response with `enabled: false` and `sub_score: 0.0`, and its
  `evidence_count` is reported as the query found it. The query binds
  `include_*`, so a disabled layer returns no row — carry it through as
  `evidence_count: 0` and `enabled: false` so the UI can distinguish "off" from
  "no evidence". This distinction is the whole point of decision 7's
  all-18-always rule.
- `artifacts_total` is `count(DISTINCT …)`; `evidence_count` is the scoring
  query's own expression. For the 15 layers whose scoring expression is already
  `DISTINCT`, the two are equal. For layers 1, 2 and 5 — whose scoring expression
  is a plain count — `artifacts_total` is expected to be **less than or equal
  to** `evidence_count`, and a measured divergence is correct behaviour, not a
  query bug. Do **not** assert equality across all layers: assert
  `artifacts_total <= evidence_count` for every layer, and equality for the 15
  `DISTINCT` ones.

  Record the reason in the code, because it reads as a bug otherwise: layer 2's
  `MATCH` alternates `<-[:REVIEWED_BY|REQUESTED_REVIEWER]-`, so a `PullRequest`
  that is both reviewed and had a review requested binds once per relation. It
  therefore counts twice toward the score and appears once in the artifact list.
  Measured on the live graph: 1312 pairs carry both relations, and 29 of them
  diverge (e.g. `evidence_count=6` against `artifacts_total=4`). The divergence
  count is the load-bearing number; the pair total moves as the graph grows.

**2c. Service** `get_collaboration_explain(person_a, person_b, config,
artifact_limit)` in `src/api/api/graph/v1/service.py`:

- Builds the Cypher params as `config.to_cypher_parameters()` **minus** the three
  output-only gates, plus `person_a`, `person_b` and `artifact_limit`. The explain
  query needs `lookback_days`, `excluded_file_suffixes`, the 18
  `include_*`/`weight_*` pairs and the three new keys — and nothing else.
  `min_pair_score`, `exclude_bots` and `focus_id` must be **absent from the
  dict**, not present with a `None` value: the test below asserts their absence,
  and a key that is present-but-inert still fails it.

  ```python
  params = {
      key: value
      for key, value in config.to_cypher_parameters().items()
      if key not in OUTPUT_ONLY_GATES
  }
  params.update(person_a=person_a, person_b=person_b, artifact_limit=artifact_limit)
  ```

  `OUTPUT_ONLY_GATES` is a module-level constant in
  `src/api/analytics/collaboration/explain.py` — the module the assembly helpers
  already live in — so the service and the test share one definition:

  ```python
  OUTPUT_ONLY_GATES = ("min_pair_score", "exclude_bots", "focus_id")
  ```

  Neo4j itself would tolerate the extra keys: the explain query has no outer
  stage, so an unreferenced parameter is inert (`min_pair_score`, `exclude_bots`
  and `focus_id` appear in the scoring query's outer `WHERE` only). The exclusion
  is about the endpoint's contract being legible — decision 9's "accepted and
  reported, never bound" is only checkable if the params dict actually differs
  from the report. Do not "simplify" this back to a bare
  `to_cypher_parameters()`, even though the runtime result is identical.
- Raises `CollaborationDataUnavailable` when the pair has no evidence at all —
  the same exception the other two services raise, so the existing 404 mapping
  applies unchanged.
- Computes `pair_meets_min_score` and the two bot flags from the returned names
  using the scoring query's own test: `name.endswith("[bot]")`.

**2d. Route** in `src/api/api/graph/v1/router.py`, mirroring the ego route's
shape and its error mapping:

```
GET /collaboration-network/explain
  person_a: str (required)
  person_b: str (required)
  layers: str | None
  lookback_days: int = 90 (ge=1, le=365)
  min_pair_score: float = 1.0 (ge=0)          # reported, not bound
  exclude_bots: bool = True                    # reported, not bound
  exclude_suffixes: str | None
  artifact_limit: int = 25 (ge=0, le=200)
  w_<layer>: float = <literal default> × 18
```

Accepted-and-reported vs bound is the subtlety: `min_pair_score` and
`exclude_bots` are **declared** (so `from_query_values` picks up the caller's
values and the response can report them) but **not passed to Cypher**.

Note the `w_*` defaults are **literals**, not `DEFAULT_LAYER_WEIGHTS` reads —
this is the pre-existing duplication the design doc §9.2 records, and
`test_route_declares_every_setting_with_the_expected_default` is what keeps it
honest. Follow the existing pattern; the test will cover the new route too.

**2e. Authz.** Add `("GET", "/api/v1/graph/collaboration-network/explain"): "user"`
to `src/api/auth/matrix.py`, matching its siblings.

**2f. Tests** — see *Test plan*, phase 1.

**Gate 2:** `pytest -m unit tests -q` green; `mypy src/`, `pylint src --score=y`
(≥10.00), `flake8`, `bandit` all green; the new endpoint returns the decision-7
schema for a real pair via `curl` against the Compose stack. Operator reviews the
JSON.

---

### Step 3: The explain UI

**Goal:** the Explain link renders below the properties table in the edge details
panel on both pages, and the modal shows the reasoning tree with working
two-level disclosure.

**3a. Scope the shared panel.** In `src/ui/components/common.py`, extend
`build_element_properties_content` with two keyword-only parameters, beside the
existing `expand_node_enabled: bool = True`:

```python
explain_edge_enabled: bool = False,
edge_action_prefix: str | None = None,
```

In the **edge branch only**, when `explain_edge_enabled` is true, append a sibling
to the returned `Div`, after the table:

```python
edge_action = html.Div([
    html.Hr(style={"margin": "16px 0"}),
    html.A(
        "Explain",
        id=f"{edge_action_prefix}-explain-link",
        n_clicks=0,
        role="button",
        style={**DETAILS_TABLE_LINK_STYLE, "fontSize": FONT_SIZE_XSMALL},
    ),
], className="mt-3")
```

This mirrors the node branch's Expand Node block shape
(`src/ui/components/common.py`, the `expand_button` construction): an `html.Hr`
separator, then the affordance, inside a `Div` with `className="mt-3"`.
`DETAILS_TABLE_LINK_STYLE` and `FONT_SIZE_XSMALL` are both already imported in
that module from `ui.styles`, and `DETAILS_TABLE_LINK_STYLE` already carries
`color: COLOR_NAVY`, `textDecoration: "none"` and `cursor: "pointer"`, so the
snippet overrides only the font size.

**Why a sibling and not a table cell.** `render_properties_table` calls
`str(value)` on every value before rendering it (`common.py:923`), then formats
that string — so a component passed as a value renders as its Python `repr` text
and its id never enters the DOM. The callback's `Input` would then target an id
that does not exist, and with `suppress_callback_exceptions=True`
(`src/ui/layout.py:49`) that fails silently: the link would not render and the
modal would never open, with no error. Components *do* survive on the **key**
side, which is passed through untouched (`common.py:1006`, via
`_panel_metric_key_cell`); that is the channel the `(i)` tooltip icons use, and it
is not the right one for an interactive control.

**Why two parameters and not one.** `expand_node_enabled` is a plain bool because
`expand-node-btn` is a single hardcoded id used by one page
(`src/ui/pages/graph/callbacks/expansion.py`). The Explain link is **per-page
prefixed** (`collab-explain-link` / `ego-explain-link`, decision 18), so the
prefix must be threaded in. When `explain_edge_enabled` is true,
`edge_action_prefix` is required; the function raises `ValueError` if it is
`None`, so a caller cannot silently emit an id of `"None-explain-link"`. Keying
the id on data presence remains forbidden (decision 13).

`html.A` accepts `n_clicks`, so no `dbc.Button` is needed; the link stays a plain
text link. It carries **only** an id — the callback reads `selectedEdgeData` for
the pair, so no state is threaded through the DOM.

**When the link appears.** It renders only when an edge is selected, from two
independent facts: the page callbacks return `_PLACEHOLDER` without calling
`build_element_properties_content` at all when nothing is selected
(`pages/collaboration_network/callbacks/display.py`, and the ego sibling), and the
sibling is appended inside the edge branch, so a node selection cannot grow it.
The gate is "an edge is selected", **not** "a collaboration edge is selected": on
both collaboration pages every edge is a `COLLABORATES` edge, so the distinction
is currently moot, but the link is not itself evidence-type-aware.

When `explain_edge_enabled` is false — the graph page, the timeline, and the
default of every existing caller — the edge branch returns exactly what it does
today: `html.Div([header, render_properties_table(meta_items)])`.

**3b. The modal component** — new `src/ui/components/collaboration_explain.py`
(it lives here, not in a page package, because both collaboration pages need it
and a page module cannot be imported across pages):

- `build_explain_modal(id_prefix) -> dbc.Modal` — an empty modal whose
  `ModalBody` carries a loading container and a content div. Ids follow the
  prefix: `{prefix}-explain-modal`, `{prefix}-explain-body`,
  `{prefix}-explain-store`. **Not** the link — that id belongs to
  `build_element_properties_content`, which builds the link inside the edge
  branch (3a). `build_explain_modal` must not also create an element with that
  id, or Dash raises a duplicate-id error.
- `build_explain_content(response) -> html.Div` — a **pure** renderer, so it is
  unit-testable without Dash. Two levels:
  - **Summary**: the total line (`47.0` and the arithmetic that produced it), then
    one row per layer, **sorted by `sub_score` descending** (taxonomy order as
    tiebreak, so the ordering is deterministic). Each row shows the label,
    `evidence_count unit`, `× weight`, `= sub_score`. Zero-count layers render
    muted and collapsed.
  - **Expanded**: that layer's artifacts as `label` plus the role where present,
    with a footer showing `showing N of M` when `truncated`.
  - **Where `artifacts_total < evidence_count`, do not let the row read as if
    they agree.** The row's count is the score-driving `evidence_count` (that is
    what `sub_score` is computed from, so it is the honest number to show), and
    the expanded list is the de-duplicated artifact set. On the affected pairs
    the row will therefore say e.g. `3 pull requests` over a 2-item list. That
    mismatch is correct, but it looks like a rendering bug, so the expanded
    footer must account for it: when `artifacts_total < evidence_count`, show
    `showing N of M distinct` rather than the plain `showing N of M`. Do this
    rather than switching the row to `artifacts_total` — the row must stay
    consistent with `sub_score`, or the displayed arithmetic will not add up to
    the total line.
- `register_explain_modal_callbacks(id_prefix, parse_config)` — a registrar, in
  the same shape as `register_fullwidth_callback` and
  `register_edge_hover_dimming_callback`. It takes a `parse_config` callable so
  each page supplies its own URL-config parser (the ego page's strips org-only
  keys). Callback wiring:

  ```
  Inputs:  {prefix}-explain-link n_clicks
           url.search
  State:   {prefix}-cytoscape selectedEdgeData
           {prefix}-explain-store data
  Outputs: {prefix}-explain-modal is_open
           {prefix}-explain-body children
           {prefix}-explain-store data
  ```

  The callback is registered with **`prevent_initial_call=True`**, matching every
  other registrar in `src/ui/components/common.py` (`register_fullwidth_callback`,
  `register_edge_hover_dimming_callback`). It is required here, not merely
  conventional: the link does not exist at page load, so a callback that fired on
  registration would read a missing `n_clicks` and a missing
  `selectedEdgeData`.

  The body must **guard on the click value** and raise `dash.PreventUpdate` when
  `n_clicks` is falsy, exactly as `open_expansion_modal`
  (`src/ui/pages/graph/callbacks/expansion.py`) guards its own
  `expand-node-btn` input. The link is inside `{prefix}-details-panel`'s
  `children`, which the display callback rebuilds on every selection change; the
  rebuilt link starts at `n_clicks=0`, so a callback that acted on any invocation
  would fire spuriously on an ordinary edge click.

  On a real click: read `source`/`target` from `selectedEdgeData[0]`, build the
  config from `url.search` via `parse_config`, and check the cache. On a cache
  miss, call `api_client.get_json("/api/v1/graph/collaboration-network/explain",
  params=explain_query_params(...))`. Wrap the call in `translate_api_error` so a
  404 becomes the "no evidence" message rather than a raw transport error, and
  render failures as a `danger` alert inside the modal — the modal is its own
  feedback region, and it must not fail silently.

  Wrap the body in `dcc.Loading`, because the explain query is a fresh Neo4j
  round-trip with no server-side cache.

**3c. Client cache (decision 15).** `{prefix}-explain-store` holds
`{"pair": <canonical "a|b">, "config": <hash of the explain query params>,
"response": {...}}`. On click, serve from the store when both keys match. Keying
on the config as well as the pair matters: if the URL's settings changed between
two opens, a pair-only key would serve a stale answer that no longer reconciles
with the edge on screen.

**3d. Wire both pages.** In each page's `layout.py`, add
`build_explain_modal("collab")` / `build_explain_modal("ego")` to the returned
tree. In each page's `callbacks/display.py`, pass `explain_edge_enabled=True`
**and** `edge_action_prefix="collab"` / `"ego"` to
`build_element_properties_content` — both parameters are needed, since the prefix
is what makes the link's id per-page (3a). In each page's `callbacks/__init__.py`
(or a new `callbacks/explain.py` imported from it), call the registrar with the
page's prefix and config parser.

**3e. `explain_query_params`** in `src/ui/collaboration_params.py` — a third
function beside `config_to_query_params` and `ego_query_params`, emitting the
definitional fields plus `person_a`, `person_b` and `artifact_limit`. Do not
assemble this dict in the callback.

**3f. Tests** — see *Test plan*, phase 2.

**Gate 3:** `pytest -m unit tests -q` green; all four static gates green; the
operator opens both pages in the browser, clicks an edge, clicks Explain, and
confirms the modal renders the derivation and that `total_weight` equals the
edge's displayed weight. The operator also confirms, in the browser, that
selecting a **node** shows no Explain link, and that clicking a *different* edge
after an Explain does not re-open the modal by itself.

---

### Step 3b: Fix the two Gate 3 defects

**Goal:** the modal opens on click with a spinner while the query runs, the
interaction is genuinely two-level, and the click is not gated on a whole-graph
scan.

**3b-i. Open the modal before the query (the reported symptom).** The server
callback currently owns `is_open` *and* the body, so the click appears inert for
the 7–10 s the query takes. Split it:

- Add a **`clientside_callback`** that opens the modal the instant the link is
  clicked: `Input({prefix}-explain-link, n_clicks)` → `Output({prefix}-explain-modal, is_open)`,
  returning `true` when `n_clicks` is truthy and `window.dash_clientside.no_update`
  otherwise. This mirrors the timeline's own
  `window.dash_clientside.set_props('timeline-detail-modal', {is_open: true})`,
  which exists for exactly this reason.
- **Remove that `Output` from the server callback** — a prop cannot have two
  writers without `allow_duplicate=True`, and the graph page's
  `expansion-modal.is_open` precedent shows the `allow_duplicate` escape hatch is
  needed when several callbacks genuinely share it. Here one writer is simpler.
- The server callback then owns only the body and the store, which also fixes the
  `no_update` on the store: today a cache hit returns `no_update` for the store,
  which is correct, but the modal still waited on the round trip to open.
- Give the body a real loading affordance. `dcc.Loading` is already wrapped
  around `{prefix}-explain-body`, but it only shows a spinner when a callback
  *targets a component inside its subtree* — with the body output by the same
  round trip that used to open the modal, the spinner was effectively never seen.
  Once the modal opens first, the `dcc.Loading` spinner becomes visible. Verify
  in the browser that the spinner is actually rendered while the query runs.

**3b-ii. Push the pair predicate into each `MATCH` (the latency).** The predicate
sits after the traversal, so every pair in the graph is expanded before filtering.
A pair with *no* activity costs more than a heavy real pair (10.44 s vs 8.74 s),
which is only possible if the work precedes the filter. In each of the 18 blocks,
restrict the **person patterns** in the `MATCH` so the expansion is bounded to the
two requested people, e.g. for layer 1:

```cypher
MATCH (reporter:Person)-[:REPORTED_BY]-(work:Issue)-[:ASSIGNED_TO]-(assignee:Person)
WHERE (reporter.id = $person_a AND assignee.id = $person_b)
   OR (reporter.id = $person_b AND assignee.id = $person_a)
```

Keep the existing post-canonicalisation predicate as well — it is harmless and it
keeps the orientation contract readable. Re-measure both pairs afterwards; the
nonexistent pair must be **faster** than the heavy one, and the heavy pair should
fall well below its 8.74 s. **The reconciliation invariant must still hold
exactly** — re-run it for at least three pairs including a divergent layer-2 pair.

This is the highest-value change in the whole plan: it is the difference between a
feature that feels instant and one that feels broken.

**3b-iii. Implement the two-level disclosure (done criterion 7 / decision 12).**
Render each layer's artifacts inside a `dbc.Collapse` (`is_open=False` for a layer
with a non-zero count), toggled by the row summary — a `dbc.Button(color="link")`
or an `html.A` with a chevron, `n_clicks=0`, id
`{"type": f"{prefix}-explain-layer-toggle", "layer": <key>}`. Register **one**
pattern-matching callback in the same registrar that flips that layer's
`is_open`. Keep `build_explain_content` pure by rendering the collapsed state
initially; a toggle needs the extra callback, which is what the plan's §3b prose
("a pure renderer") got wrong — decision 12 is the decision.

**3b-iv. Tests that would have caught both defects.** These are the point of the
round, not an afterthought:

- The disclosure: assert a layer with artifacts renders its list **collapsed**
  (the collapsed container is present with `is_open=False`), and that the
  pattern-matching toggle callback is registered and flips it. An assertion that
  the artifacts *exist in the tree* is not enough — that is what passed while the
  feature was missing.
- The latency regression: a test asserting the explain query's parameters include
  the pair **bound into the `MATCH`**, or (better, `neo4j`-marked) a timed check
  that a nonexistent pair returns faster than a heavy one. The
  `tests/z_collab_validation/` suite is the right home for the timed one.
- The modal-open: a test asserting the clientside callback exists and is wired
  from `{prefix}-explain-link.n_clicks` to `{prefix}-explain-modal.is_open`, and
  that the **server** callback no longer outputs `is_open`.

**3b-v. Replace the `assert` on the artifact invariant with a logged warning.**
`src/api/analytics/collaboration/explain.py` asserts
`artifacts_total <= evidence_count`. It is the only `assert` in all of `src/`, and
it is the wrong tool for the job: the condition is a property of whatever Neo4j
returns for arbitrary graph data, not a programmer invariant, so the check should
not be able to disappear under `python -O` and should not surface as a bare
`AssertionError` with no layer context. It also interferes with the plan's own
`test_artifacts_total_never_exceeds_evidence_count`, which builds deliberately
divergent records — the test should see a clean condition, not an exception raised
from inside the function under test.

Replace it with a `warning`-level log through `common.logger`, carrying the layer
key and both counts, and carry the row through as returned. Warning rather than
error: the response is still usable, and the number is what the query produced.

Note for whoever reviews the gates: bandit does flag this as **B101 (Low)**, but
CI runs `bandit -lll`, which reports only High severity — so this passes the gate
today and is not a CI failure. The change is for correctness of design, not to
turn a gate green.

**3b-vi. Render only the layers that contribute (operator decision, 2026-11-29).**
`build_explain_content` currently renders all 18 layer rows, including the ones
whose `sub_score` is `0.0`. The operator has decided the modal should show only
contributing layers — a wall of "0 issues × 2.0 = 0.0" rows buries the handful that
actually explain the weight.

- Filter with the **same predicate the total line already uses**
  (`float(layer.get("sub_score", 0.0)) > 0`), so the count in "Sum of the N layer
  contribution(s) below" can never disagree with the number of rows rendered.
- **This is a display filter only.** The endpoint keeps returning all 18 layers
  (decision 7 stands at the API boundary), and the reconciliation arithmetic is
  untouched. `build_layer_breakdown` does not change.
- **Preserve the information that something was hidden.** Add a muted footer line
  when layers were filtered out, naming how many and why — e.g. "5 layers with no
  contribution hidden (4 with no activity, 1 disabled)". Without it a reader
  cannot tell a complete list from a truncated one, which is the failure mode
  decision 7's all-18-always rule existed to prevent.
- **A zero-evidence pair still needs a body.** If *every* layer has `sub_score`
  `0.0`, the filter would render an empty modal. Render an explicit "no
  contribution" message in that case instead of a blank body.
- **Update the three tests that pin the old behaviour**, do not delete them:
  - `test_render_all_layers_present` — rewrite to assert that all 18
    *non-zero* layers are present and zero-score ones are absent.
  - `test_render_zero_count_layer_is_present` — invert: a zero-count layer must
    now be **absent**, and the hidden-count footer present.
  - `test_render_disabled_layer_says_disabled` — a disabled layer is filtered out
    of the body; assert it is counted in the footer's "disabled" tally instead.
  Add a test for the all-zero case rendering the explicit message.

  This supersedes decision 7's "all 18 always present" **at the UI layer only**.
  Decision 7 remains true of the API response.

**3b-vii. Colour the modal's layers and artifacts by node type (operator decision,
2026-11-29).** The modal is the only surface that ignores the app's type-colour
language. The operator reviewed and chose **accent bar + dot**.

The colours already exist — do not invent any. `src/domain/theme_tokens.py`
defines `graph.node.<type>` for every type, and two surfaces consume them:

- the graph via `build_cytoscape_stylesheet()` in `src/ui/graph_styles.py`
  (selectors `node[nodeType = "X"]`),
- search via `_ENTITY_TYPE_BADGE_COLORS` in `src/ui/pages/search.py`, which reads
  the same `TOKENS` dict imported from `ui.styles` and overlays user overrides
  from `/api/v1/graph-themes/effective`.

Every `kind` the explain query emits already has a token — **zero new colours**:

| kind | token |
|---|---|
| `Issue` | `graph.node.issue` |
| `PullRequest` | `graph.node.pull_request` |
| `File` | `graph.node.file` |
| `Sprint` | `graph.node.sprint` |
| `Epic` | `graph.node.epic` |
| `Initiative` | `graph.node.initiative` |
| `Page` | `graph.node.page` |
| `Blogpost` | `graph.node.blogpost` |

Implementation in `src/ui/components/collaboration_explain.py`:

- Add `_ARTIFACT_KIND_COLORS: dict[str, str]` mirroring search's dict, built from
  `TOKENS["graph.node.<type>"]`, plus `_artifact_kind_color(kind)` falling back to
  `TOKENS["graph.node.default"]` for an unknown kind.
- **Accent bar** — a 4px left border on each layer row, coloured by the layer's
  **dominant kind** (the most common `kind` among that layer's artifacts, falling
  back to the default when it has none). Dominant rather than "first" because the
  polymorphic layers emit two kinds in one row (`Page`/`Blogpost` and
  `Epic`/`Initiative`), so a single fixed colour would be wrong for some rows.
- **Dot** — a 10px inline-block circle before each artifact line, coloured by
  that artifact's own `kind`. This is the exact part; the bar is only the summary.
- Do **not** fill rows with the colour and do **not** colour the label text:
  `graph.node.label` is white (`#f4f7fb`) because those fills are vivid, so a fill
  would put white text on e.g. `#EAB308` and fail contrast, and a full-width fill
  fights the Executive Dashboard's restrained aesthetic. Colour carries the type;
  the text keeps the meaning, so the scheme degrades gracefully for colourblind
  readers.
- **Theme:** read the static `TOKENS` snapshot; do not add the effective-theme
  fetch. Verified: all 16 node fills are **identical** in `executive-light` and
  `executive-dark` (only `graph.node.default` differs, `#B8B8B8` vs `#7f8fa3`), so
  a static read is already correct for both themes and avoids a fetch inside a
  modal that must feel instant. If per-user graph-theme overrides are wanted later,
  that is the point to add the fetch — and it should reuse search's resolution
  rather than a second copy.

**Extend `tests/test_search_node_color_consistency.py`** so the modal cannot drift
from the graph and search. It already enforces "every `nodeType` with a stylesheet
selector has an identical colour in search's dict"; add that every `kind` the
explain query emits has an entry in `_ARTIFACT_KIND_COLORS`, and that each entry
equals the corresponding `TOKENS` value. All three surfaces then fail together on a
palette change. This is the invariant that makes the scheme maintainable rather
than three hardcoded lists.

**3b-viii. Fix the hidden-layer footer's mislabel (found at review).** `_hidden_layers_
footer` splits hidden layers into only two buckets — `disabled` (from `enabled`) and
everything else as "with no activity". A layer can have **real activity and still
contribute zero**, because its weight is `0.0`: the route declares
`w_*: float = Query(default=..., ge=0)`, so `?w_shared_file_commits=0` is a
legitimate caller config. Demonstrated: a layer with `evidence_count=12`,
`weight=0.0`, `sub_score=0.0` renders "1 layer(s) with no contribution hidden (1
with no activity)" — which is untrue about that data, and is the modal telling the
user something false about their own graph.

Split it into three buckets using the same `_contributes` predicate already
defined plus `weight == 0`:

- `disabled` — not in `enabled_layers`,
- `zero weight` — enabled, `weight == 0`,
- `no activity` — enabled, non-zero weight, `evidence_count == 0`.

Only claim "with no activity" when the evidence count really is zero. Update the
affected footer tests and add a case for the zero-weight-with-activity layer
asserting it is *not* reported as having no activity.

**Gate 3b-vii/viii:** all four static gates green; the five-suite command green;
the colour-consistency test covers all three surfaces and passes; a rendered layer
row carries its accent bar and each artifact its dot from the right token; and the
footer never reports a layer with evidence as having "no activity".

**Gate 3b:** all four static gates green, the unit suite green, the reconciliation
invariant still exact, the nonexistent pair measurably faster than the heavy one,
no `assert` remaining in `src/api/analytics/collaboration/explain.py`, and the
operator confirms in the browser that (a) the modal opens immediately on click with
a visible spinner, (b) layers expand and collapse, (c) `total_weight` equals the
edge's displayed `weight`, (d) no link on a node, and (e) clicking a different edge
does not re-open the modal.

#### Gate 3b record — REVISE (2026-11-29)

**3b-vii (colour by node type) and 3b-viii (footer mislabel) accepted.** Verified
by the reviewer on the real `herosjourney/leon1418` pair:

- All 8 kind colours equal their `TOKENS` values exactly, on the real rendered
  output, not just in the dict: `Issue #EF4444`, `PullRequest #EAB308`,
  `File #D946EF`, `Sprint #F97316`, `Epic #8B5CF6`, `Initiative #6366F1`,
  `Page #F43F5E`, `Blogpost #A855F7`.
- 4 accent bars and 79 dots rendered; bar colours `{#EAB308, #D946EF}` — i.e. the
  three PR layers correctly share yellow and the file layer is magenta. No row
  fills and no coloured label text, so the white-on-vivid contrast trap is avoided.
- The footer is truthful in all four cases, including the mislabel found at review:

  | case | footer |
  |---|---|
  | `evidence_count=12`, `weight=0.0` | `1 zero weight` — **not** "no activity" |
  | `evidence_count=0`, weight 5.0 | `1 with no activity` |
  | `enabled=False` | `1 disabled` |
  | all three mixed | `1 with no activity, 1 zero weight, 1 disabled` |

- The drift test is real, not vacuous: `_explain_query_kinds()` parses exactly
  `{Blogpost, Epic, File, Initiative, Issue, Page, PullRequest, Sprint}` out of
  `collaboration_explain.cypher`, and both new tests are collected by pytest
  (`test_explain_modal_covers_every_query_kind`,
  `test_explain_modal_colors_match_tokens`). The graph↔search↔modal invariant is
  now enforced in one place.
- Six-suite command → **202 passed**; mypy 348 files clean; pylint 10.00/10;
  bandit High: 0; flake8 clean on the changed files.

**Operator's mid-round commits:** `898b6544` (Step 3 take 1), `a6c74836`
(Improvement in loading modal), `a4a5f105` (test). The colour and footer work is
uncommitted on top.

**3b-vi (hide non-contributing layers) accepted.** Verified by the reviewer:
`pytest tests/test_collaboration_explain_ui.py -q` → **37 passed**; the five-suite
command → **189 passed**; mypy 348 files clean; pylint 10.00/10; bandit High: 0.
The filter uses the same `_contributes` predicate the total line uses, so the row
count and the "Sum of the N contribution(s)" count cannot disagree, and the three
tests pinning the old all-18 behaviour were updated rather than deleted (extended
by a non-vacuity check on `_contributes`).

**A fourth defect found at review — the footer mislabels layers that have
activity.** `_hidden_layers_footer` buckets hidden layers as `disabled` or "with
no activity", but a layer can have real evidence and still contribute zero because
its **weight is `0.0`** — a legitimate caller config, since the route declares
`w_*: float = Query(default=..., ge=0)`. Demonstrated by the reviewer: a layer with
`evidence_count=12`, `weight=0.0`, `sub_score=0.0` renders

```
1 layer(s) with no contribution hidden (1 with no activity)
```

which is false about that data. Scoped as **3b-viii** (three-way split of
`disabled` / `zero weight` / `no activity`).

**3b-vii (colour by node type)** is the operator's decision from 2026-11-29,
reviewed and approved as **accent bar + dot**. Scoped above; no new colours are
introduced, and the colour-consistency test is extended to cover the modal so the
graph, search and the modal cannot drift apart.

All earlier sub-steps landed uncommitted on `feature/explain-edge`. The three
substantive fixes are correct and were verified independently by the reviewer:

- **Latency (3b-ii).** The 18 MATCH-level predicates are present
  (`grep -c "AND (("` → 18), each using its own block's person variables.
  Measured by the reviewer on this host, median of 5 after warmup:
  heavy real pair **29.6 ms**, nonexistent pair **21.2 ms** — down from 7–10 s,
  and the nonexistent pair is now faster than the heavy one, which is the
  signature that the work is bounded before the filter. ~260× faster.
- **Reconciliation still exact.** Via the real service: heavy
  183.84948171933837 == scoring 183.8494817193384; divergent layer-2 pair
  `torifat/ngot` total 14.0 == scoring 14.0 with the divergent row
  (`pr_reviews` evidence_count=4, artifacts_total=3); 18 layers each.
- **`assert` → warning (3b-v).** Gone; `logger.warning` with the layer key and
  both counts carries the row through, and `grep` finds **0** asserts in all of
  `src/`.

**Third defect found at review — the two toggle tests error out.** The executor
reported "34 passed" for `pytest tests/test_collaboration_explain_ui.py`; the
reviewer reproduces **34 passed, 2 errors** on that exact command, and the errors
are stable, not ordering-dependent:

```
ERROR tests/test_collaboration_explain_ui.py::test_toggle_callback_flips_is_open
ERROR tests/test_collaboration_explain_ui.py::test_toggle_callback_raises_on_falsy_clicks
```

Cause: the shared `toggle_callback` fixture searches
`GLOBAL_CALLBACK_MAP` keys for `"collab-explain-layer-toggle"` **and**
`"n_clicks"`. A Dash map key is built from the callback's **Output**, not its
inputs, so the real key is
`'{"layer":["MATCH"],"type":"collab-explain-layer-collapse"}.is_open'` — it
contains neither string, and the search can never match. The fixture then raises
`AssertionError("layer toggle callback was not registered")` at setup.

The **production code is correct**: the callback is registered, and driving it
directly gives `(1, False) → True`, `(2, True) → False`, `falsy → PreventUpdate`.
Only the test's lookup is wrong. The fix is to locate the callback by iterating
the map and matching `"layer-collapse"` in the key plus `"callback" in value`
(and reading its Inputs from the entry), not by searching the key for the Input's
id. Reported as a test defect, not a product defect — but it must be fixed,
because these two tests are the ones that prove the new disclosure works, and they
currently error rather than pass.

---

### Step 3c: Artifact URLs and per-artifact graph links

**Goal:** each artifact line in the modal carries two trailing icons — open the
artifact's own URL, and open the Graph page on that node — while the label text
stays plain, unclickable text.

This step depends on Step 3b (the modal and its row structure). It is independent
of Step 4.

**3c-i. Return `url` from the explain query.** All 8 artifact kinds the query emits
declare a `url` field on their connector dataclass
(`Issue`, `PullRequest`, `File`, `Sprint`, `Epic`, `Initiative`, `Page`,
`Blogpost`), and the persistence layer writes it conditionally, so the property is
present when the connector supplied one and absent otherwise.

Measured on the live graph (2026-11-30), coverage is real but uneven — which is
why the icon must be conditional, not assumed:

| label | total | with `url` | coverage |
|---|---|---|---|
| `File` | 85058 | 85058 | 100% |
| `PullRequest` | 2646 | 2646 | 100% |
| `Epic` | 6 | 6 | 100% |
| `Blogpost` | 2 | 2 | 100% |
| `Page` | 19 | 18 | 95% |
| `Issue` | 4594 | 2646 | 58% |
| `Sprint` | 2 | 0 | 0% |
| `Initiative` | 0 | 0 | — |

So the highest-volume evidence (files, PRs) always links, `Issue` links about six
times in ten, and `Sprint` never does today. The design must therefore render the
external-link icon **only when `url` is present** — never a placeholder or a dead
link.

Add `url: <artifact>.url` to the artifact map in **all 18 blocks** of
`collaboration_explain.cypher`. No `coalesce` is needed: a missing property
yields `null`, which is what the UI wants. No new traversal and no index
implication — this is one property read per already-bound artifact row.

**3c-ii. Response model.** Add `url: str | None = None` to `ExplainArtifact` in
`src/api/api/graph/v1/model.py`, and carry it through `_build_artifact` in
`src/api/analytics/collaboration/explain.py` (`str(raw["url"])` when present,
else `None`).

**3c-iii. A shared graph deep-link module — new `src/ui/graph_deeplink.py`.**
`graph_deep_link(lane_wba_id, related_wba_id)` and its `_node_pattern` helper
currently live in `src/ui/pages/timeline/helpers.py`. They must move, not be
copied: a page-internal module cannot be imported by a shared component without a
circular import, and `search.py` already has its own simpler variant, so a third
copy is the wrong answer.

- **Move** `_node_pattern` and `graph_deep_link` into `src/ui/graph_deeplink.py`,
  preserving their docstrings (they record the two non-obvious constraints: the
  per-label `id` index requiring a label-scoped `MATCH`, and the Person
  `IdentityMapping` + `MAPS_TO` hop that resolves a deduped provider identity).
- **Add `graph_deep_link_for_node(wba_id)`** — the single-node form the modal
  needs: `MATCH <pattern> OPTIONAL MATCH (n)-[r]-(m) RETURN n, r, m LIMIT 50`.
  Name the variable consistently with `graph_deep_link`'s own single-node branch.
- `src/ui/pages/timeline/helpers.py` **re-imports** both names from the new module
  and keeps re-exporting them, so `src/ui/pages/timeline/callbacks.py`'s
  `from .helpers import graph_deep_link` and
  `tests/test_activity_timeline_detail_modal.py`'s imports of `_node_pattern` and
  `graph_deep_link` keep working unchanged. Re-export via `__all__` is not
  needed here (they are already module-level names), but the imports must be
  real, not `# noqa`-suppressed and unused.
- **The existing timeline tests are the regression gate for this move** —
  `tests/test_activity_timeline_detail_modal.py` has 5 tests over these two
  functions, including the deduped-Person hop and label-scoping cases. They must
  pass unchanged. If they need editing, the move changed behaviour and is wrong.

**3c-iv. Two icons per artifact line.** In `_artifact_line` /
the artifact row builder in `src/ui/components/collaboration_explain.py`:

- Keep the label as a plain `html.Span` — **the text is not a link**, per the
  operator's requirement.
- Append, at the end of the line, each rendered **only when its target exists**:
  - external URL → `html.A(html.I(className="fas fa-external-link-alt"),
    href=artifact["url"], target="_blank", rel="noopener noreferrer")`
  - graph node → `html.A(html.I(className="fas fa-diagram-project"),
    href=graph_deep_link_for_node(artifact["wba_id"]), target="_blank",
    rel="noopener noreferrer")`
- Font Awesome 6.4.0 is already loaded in `src/ui/layout.py`, and the details
  table already uses `fa-external-link-alt`; reuse those exact class names rather
  than introducing new ones.
- **`target="_blank"` is required, not stylistic.** Navigating the same tab away
  from the collaboration page and back destroys the page's state (selected edge,
  scroll, filters) and would close the modal. A new tab preserves it. The
  timeline's own Graph link does the same.
- Give each icon a `title` (e.g. "Open in source" / "Open in Graph") — the icon
  alone is not self-describing, and it is the accessible name.
- The artifact row is already a flex container (the colour dot from 3b-vii), so
  append the icons without restructuring it.

**3c-v. Tests.**
- `url` round-trips: a stubbed record with a `url` yields it on the artifact; a
  record without one yields `None` (not the string `"None"` — that is the trap a
  naive `str()` produces).
- Icon presence is conditional: an artifact **with** `url` renders the external
  icon; **without** renders only the graph icon. Both directions asserted, so a
  leak fails.
- The label text is **not** an `html.A` — walk the tree and assert the label span
  has no `href`, and that exactly two anchors exist per fully-populated artifact.
- The graph link targets `/app/graph?cypher=` and its Cypher is **label-scoped**
  for a non-Person kind and **mapping-anchored** for a Person kind, mirroring the
  timeline suite's existing assertions.
- The move: the timeline suite passes unchanged (see 3c-iii).

**Gate 3c:** all four static gates green; the five-suite command plus
`tests/test_activity_timeline_detail_modal.py` green; `collaboration_score.cypher`
still byte-identical; a real pair's artifacts carry a working source URL where the
connector supplied one, and both icons open in new tabs with the Graph page
opening the right node.

#### Gate 3c record — ACCEPTED (2026-11-30)

Step 3c landed in the working tree, uncommitted, on `feature/explain-edge`. All
sub-steps verified by the reviewer, not taken from the report.

- **The move is behaviour-preserving — proven, not asserted.**
  `tests/test_activity_timeline_detail_modal.py` → **41 passed**, and
  `git diff HEAD -- tests/test_activity_timeline_detail_modal.py` is **empty**:
  the suite was not edited, which is the strongest available evidence the move
  changed nothing. The re-export is genuine identity, not a copy:
  `helpers._node_pattern is graph_deeplink._node_pattern` → `True`, same for
  `graph_deep_link`, and `inspect.getmodule()` reports the definition lives in
  `ui.graph_deeplink`. The `__all__`-based re-export is the mechanism that keeps
  both flake8 and pylint clean (`# noqa: F401` left pylint at W0611).
- **Deep links verified on real ids.** Label-scoped for non-Person
  (`MATCH (n:PullRequest {id: …})`), mapping-anchored for Person
  (`(i_n:IdentityMapping {id: 'github::IdentityMapping::abc'})-[:MAPS_TO]-(n:Person)`),
  and `ValueError` on a malformed id — which is what makes the well-formedness
  guard at the call site necessary rather than defensive padding.
- **URL plumbing.** `grep -cE "^\s+url: [A-Za-z_]+\.url,?$"` → **18** (all
  blocks); `_build_artifact` maps a missing property to `None`, never the string
  `"None"`, and a test pins that.
- **Icons render correctly on a real pair** (`herosjourney/leon1418`): **34
  external-link icons and 34 graph icons** for 34 artifacts, no icon outside an
  anchor, both `title`s present, and walking the component tree confirms every
  anchor carries `target="_blank"`, `rel="noopener noreferrer"` and the right
  `href` — the graph one a label-scoped `/app/graph?cypher=` URL.
- **Non-vacuity proven by the reviewer.** Forcing
  `if url:` → `if True:` in `_artifact_links` makes
  `test_artifact_without_url_renders_only_graph_icon` **FAIL**; source restored
  and 47 passed again.
- **Gates:** 273 passed (eight-suite run incl. the timeline suite); mypy 349 files
  clean; pylint 10.00/10; bandit High: 0; `collaboration_score.cypher`
  byte-identical vs HEAD.

**Documented deviation, accepted on merit.** The plan said the graph icon renders
unconditionally ("every artifact has a `wba_id`"). But `graph_deep_link_for_node`
deliberately raises `ValueError` on a malformed id — the timeline suite pins that
as intended behaviour — and several UI tests use short fake ids like `"p1"`. The
executor added `_is_well_formed_wba_id` and gated the graph icon on it, which
preserves the intent (every real query artifact has a well-formed id, so it always
renders in practice) while ensuring one malformed artifact cannot blank the modal
or raise inside a callback. The right call, and the guard is documented at its
definition with the reason.

---

### Step 3d: Make the weight value the Explain affordance, via a value-cell registry

**Goal:** the edge panel's `weight` **value** becomes the clickable Explain
affordance, the standalone Explain link below the table is removed, and richer
value cells in future are added by registering a decorator rather than by editing
call sites.

This step depends on Step 3b/3c (the modal, its callback, its per-page prefix).

#### Why a registry, not a special case

`render_properties_table` is shared by **five** call sites: the graph page (node +
edge), both collaboration pages (node + edge) and the timeline detail modal
(`render_visible_properties`). The reasoning that chose this design:

- A per-key **registry** mirrors the mechanism already in this file:
  `_PANEL_METRIC_TOOLTIPS: dict[str, str]`, where keys without an entry render
  unchanged so the plain path stays byte-identical. Adding richness later is one
  registry entry, not a new parameter on every call site.
- Special-casing the weight row inside `build_element_properties_content`'s edge
  branch was rejected: it is the same shared function the other four call sites
  use, so each future rich value would add another branch, and the renderer's
  behaviour would depend on which caller it is.
- A `link_keys: set[str]` parameter was rejected: it does not generalise (a second
  rich value needs a second parallel parameter) and it forces
  `render_visible_properties` to accept and forward a parameter its callers have
  no use for.

#### 3d-i. The registry + the cell-context dict

In `src/ui/components/common.py`:

```python
#: How a property *value* cell renders when it is more than a plain string.
#: Keyed by property name; keys with no entry keep today's exact behaviour.
_PANEL_VALUE_DECORATORS: dict[str, Callable[[Any, Mapping[str, Any]], Any]] = {...}

def render_properties_table(
    items: list[Any],
    *,
    cell_context: Mapping[str, Any] | None = None,
) -> html.Table:
```

- The lookup happens **after** the existing date / URL / mono / plain branches, so
  all current formatting is untouched: date detection, URL detection, the
  monospace rule and the copy-to-clipboard icon keep working exactly as now.
- The decorator receives `(value, cell_context)` and returns the replacement
  **cell children**. It wraps the cell; it does not replace the pipeline.
- `cell_context is None` (or no matching registry entry) → byte-identical output
  to today. This is what keeps the timeline and graph panels unaffected.

#### 3d-ii. The `weight` decorator

- Register `"weight"` → a decorator that returns an `html.A` linking to the
  Explain affordance.
- **It must carry the same id the existing callback already targets:**
  `f"{prefix}-explain-link"`. The modal callback's `Input` is
  `{prefix}-explain-link.n_clicks` (Step 3b) — reusing the id means **the callback
  and its tests do not change at all**. Do not introduce a second id; do not
  change the callback's wiring.
- `html.A` needs `n_clicks=0` so Dash treats it as a click source, plus
  `role="button"`, `style=DETAILS_TABLE_LINK_STYLE` (already carries
  `color: COLOR_NAVY`, `textDecoration: none`, `cursor: pointer`), and a `title`.
- The link text is the formatted value. Keep using the same formatter the cell
  uses today so the displayed number does not change.
- **The row keeps its copy-to-clipboard icon.** The clipboard icon is added by the
  existing branches, and a linked value must not lose it — the operator may still
  want to copy the number. If the two icons together look cluttered, reduce the
  copy icon's prominence rather than removing it; that is a visual judgement for
  the operator's browser pass.
- **`normalized_weight` is deliberately NOT decorated.** The explanation
  reconciles with the raw `weight`, so linking the 0-100 value would imply it
  explains that number.

#### 3d-iii. Thread the context (only where it is needed)

- `build_element_properties_content` builds the context from what it already has
  in the edge branch and passes it down:
  `cell_context={"explain_link_prefix": edge_action_prefix} if explain_edge_enabled else None`.
- The **node** branch, `render_visible_properties`, the graph page, and the
  timeline pass nothing → `None` → unchanged output. **No call site other than the
  edge branch is edited.**
- The decorator emits a link only when `cell_context` actually carries a prefix.
  A `weight` row rendered with no context (e.g. the graph page's edge panel, which
  has no explain feature) stays plain text. This is the guard that keeps the
  registry from leaking onto the other four panels.

#### 3d-iv. Remove the below-table Explain link

Delete the `html.A` block that Step 3a appended after the table, **including its
`html.Hr` separator and the wrapping `Div`**. The weight value is now the only
affordance; two ways to open the same modal is worse than one.

- `explain_edge_enabled` and `edge_action_prefix` **stay** as parameters — they now
  drive the context dict instead of the removed link, and the `ValueError` when
  the prefix is missing stays.
- When `explain_edge_enabled` is false, the edge branch must still return exactly
  what it does today (two children, no appendage).

#### 3d-v. Tests

- **The id still exists and still drives the modal.** The existing
  `tests/test_shared_graph_components.py` link-scoping tests
  (`test_edge_explain_link_present_when_enabled`, `..._absent_by_default`,
  `..._absent_when_disabled`, `test_node_explain_link_absent_even_when_enabled`,
  `test_explain_prefix_is_used_verbatim`,
  `test_explain_enabled_without_prefix_raises`) must be **updated, not deleted**:
  the id is now found inside the table's value cell rather than below it. Keep all
  six directions — the node case is what proves the registry does not leak.
- **The callback is unchanged** — `tests/test_collaboration_explain_ui.py`'s
  assertions on `collab-explain-link.n_clicks` must pass with no edit. If they
  need editing, the id was changed and the wiring broke.
- **The default path is byte-identical.** Add a test that
  `render_properties_table(items)` with no `cell_context` produces the same output
  as before the registry existed, for a row whose key has a registered decorator.
  A vacuous version of this test would only check a key with no entry.
- **No leak onto other surfaces.** Render an edge with `weight` and
  `explain_edge_enabled=False` → the value cell is plain text, no anchor. Render
  the same data as a graph-page edge → no anchor. Render a node with `weight` →
  no anchor.
- **The removal is real.** Assert the edge branch with `explain_edge_enabled=True`
  returns **two** children (header + table) — not three — and that no `html.Hr`
  follows the table.
- **`normalized_weight` is not linked** — its cell stays plain.
- **The value still formats as before** — the link text equals the string the
  plain path would have produced for the same value.

**Gate 3d:** all four static gates green; the full touched-suite set green
including `tests/test_shared_graph_components.py`,
`tests/test_collaboration_explain_ui.py`,
`tests/test_collaboration_network_page.py`, `tests/test_ego_page_callbacks.py` and
`tests/test_activity_timeline_detail_modal.py`; the timeline and graph panels are
byte-identical; and the operator confirms in the browser that the weight value
opens the modal on both collaboration pages, that no link remains below the table,
and that a node selection shows no weight link.

#### Gate 3d record — ACCEPTED (2026-11-30)

Step 3d landed uncommitted on `feature/explain-edge`. Files changed:
`src/ui/components/common.py`, `tests/test_shared_graph_components.py`.

- **The callback was not touched — proven.** `git diff HEAD --
  tests/test_collaboration_explain_ui.py` is **empty** and
  `git diff HEAD -- src/ui/components/collaboration_explain.py` is **empty**. The
  decorator reuses the `{prefix}-explain-link` id, so the modal opens through the
  *same* callback with the *same* test — the cheapest available proof the new
  affordance is the old one.
- **Byte-identical on the four untouched surfaces — verified against a baseline
  the reviewer captured *before* the change** (not against the executor's own
  comparison): `render_properties_table` with no context on the decorated `weight`
  key, `render_visible_properties` (timeline node), and a plain key all produce
  identical output. The registry is opt-in and cannot alter a context-free call.
- **No leak onto the other panels — verified by walking the rendered tree:**

  | case | children | anchors | `weight` link | `<hr>` |
  |---|---|---|---|---|
  | collab edge, enabled | 2 | 1 | `collab-explain-link` | 0 |
  | ego edge, enabled | 2 | 1 | `ego-explain-link` | 0 |
  | graph edge, default | 2 | 0 | — | 0 |
  | collab edge, disabled | 2 | 0 | — | 0 |
  | node, enabled + `weight` | — | 0 | — | — |

  The two-children result is the removal criterion: no appendage survives. The
  node row is the one that proves the registry does not leak, and it is asserted
  by `test_node_explain_link_absent_even_when_enabled`.
- **The value text is unchanged and the copy icon survives.** Link text is
  `"183.85"` (identical to the plain path's `str(value)`), with
  `title="Explain how this weight was calculated"`, `n_clicks=0`, `role="button"`.
  The row still carries its `dcc.Clipboard`. `normalized_weight` is **not**
  decorated.
- **Non-vacuity proven by the reviewer.** Disabling the decorator's prefix guard
  makes `test_default_path_is_byte_identical_for_a_decorated_key` **fail**; restored
  → 51 passed. The positive control
  (`test_the_decorated_key_really_does_change_with_a_prefix`) is what stops the
  byte-identical test passing for the wrong reason.
- **Gates:** 249 passed across the six touched suites; mypy 349 files clean;
  pylint 10.00/10; bandit High: 0; `collaboration_score.cypher` byte-identical.
- **Two page-level negative tests** (`test_collaboration_network_page.py:401`,
  `test_ego_page_callbacks.py:904`, asserting the layout declares no
  `*-explain-link`) pass **unchanged** — the link is emitted inside the shared
  panel's edge branch at selection time, not at layout build time, so their
  premise still holds.

**Deviation accepted.** The plan's prose named
`style=DETAILS_TABLE_LINK_STYLE`; the executor used it verbatim without the
`fontSize` override the removed below-table link carried. Correct: that override
was sized for a standalone link outside the table, and the in-table cell inherits
the table's value styling. No test depends on it.

---

### Step 4: Docs and the full gate

**4a. Design doc.** In `docs/design/collaboration-network-design.md`. The doc must
describe the feature **as it now stands**, i.e. including everything Steps 3b–3d
added — not the mid-Step-3 state this section was first written against.

- **§5** — add the explain endpoint to the table ("Two GET endpoints" becomes
  three), and a subsection for its response shape and the definitional-vs-output
  gate distinction (decision 9: window / layer enablement / weights / suffix
  exclusion define the score; `min_pair_score`, `exclude_bots` and `focus_id` are
  accepted and reported but never bound).
- **§3** — add the reconciliation invariant: for any pair,
  `sum(sub_score over enabled layers)` equals the scoring query's
  `total_collaboration_score` under the same definitional config. It is a property
  of the score, so it belongs with the score, not with the endpoint.
- **§3.1** — the section is titled "The two-stage shape of the query" and describes
  the `CALL { … }` blocks plus the outer `WHERE` as if that were the only shape.
  Note that the **explain query has no outer stage** and that its pair predicate is
  pushed **into each block's `WHERE`**, so the traversal expands only the two
  requested people rather than the whole graph. That is a deliberate divergence and
  the reason a single pair resolves in ~30 ms rather than ~8 s.
- **§6** — the Explain affordance: the modal, the per-page prefix, the two-level
  artifact disclosure, the hide-non-contributing-layers rule with its
  hidden-count footer, and the type-colour scheme. The colour section should point
  at the shared palette (`graph.node.*` tokens, reached through
  `_ARTIFACT_KIND_COLORS`) rather than restating hex values, since the graph,
  search and this modal are one colour system.
- **§7** (Visual encodings) — record that artifact **type** now carries its node
  colour inside the explain modal (accent bar per layer by dominant kind, dot per
  artifact by its own kind), reusing the same tokens as the graph and search.
- **§11** — add the new files to *Where things live*:
  `src/api/analytics/collaboration/queries/collaboration_explain.cypher`,
  `src/api/analytics/collaboration/explain.py`,
  `src/ui/components/collaboration_explain.py`, `src/ui/graph_deeplink.py`.
- **§9.1** (Adding a collaboration layer) — the list of places a new layer must be
  touched now also includes the explain query, `LAYER_DAMPING` and `LAYER_UNITS`
  in `src/domain/collaboration/config.py`, the `w_*` literal defaults on the
  explain route, and the `kind`/`url` keys in the explain query's artifact map.

- **Correct the stale claims.** Each of these is factually wrong today and was
  verified against the working tree:

  | Line context | Says | Truth |
  |---|---|---|
  | §5 prose ("These endpoints are a **peer surface, not the pages' backend**…") | the UI calls the service in process and never issues an HTTP request | the collaboration pages call the API over HTTP via `ui/api_client.py`; fix it here as well as in §6.7 |
  | §6.7 heading, prose and its table row | pages import the service and call it directly, in process | they call `/api/v1/graph/collaboration-network[/ego]` over HTTP |
  | §6.8 ("The in-process path of §6.7…") | repeats the same claim | correct the reference along with §6.7 |
  | §6.8, §9.2, §11 | the config module is `src/api/analytics/collaboration/config.py` | it is `src/domain/collaboration/config.py` |

  Note the plan originally listed only §6.7/§6.8 and two config-path sites; §5
  and §9.2 carry the same two errors and a grep for both strings finds every
  occurrence. Fix all of them — a half-corrected doc is worse than an obviously
  stale one.

  Per the repo's doc rules: **state facts only** — no meta-explanations of why a
  passage exists or why wording was chosen — and **name modules, never line
  numbers**.

**4b. Full gate.** All four static gates, the full unit suite
(`pytest -m unit tests -q`), and the live per-layer validation suite
(`pytest tests/z_collab_validation/`). Note the validation suite reports
pre-existing FAILs for layers with no activity in this graph (sprint, epic,
confluence, jira) — those come from the scoring query's own single-layer check,
are not a regression, and should be reported as-is rather than "fixed".

**Gate 4:** all four CI gates green; the doc sweep complete, with §5 and §9.2
corrected as well as §6.7/§6.8; `collaboration_score.cypher` still byte-identical;
and the operator confirms the feature end to end in the browser.

#### Gate 4 evidence (2026-11-30)

Step 4 landed uncommitted on `feature/explain-edge`. **The only file changed is
`docs/design/collaboration-network-design.md` (+189/−40)** — `git diff
--name-only -- src/` is empty, so the sweep is docs-only as required, and
`collaboration_score.cypher` is byte-identical.

- **The stale claims are fixed at every occurrence, verified by grep.**
  `in process|in-process` **5 → 1**, and `analytics/collaboration/config.py`
  **3 → 0**.
  - The single surviving `in-process` hit is line 89's Mermaid label
    `subgraph analyse["Analysis (Python, in-process)"]`, which names the
    NetworkX/Louvain **pipeline stage**, not the pages' transport. Correct as-is;
    deliberately left alone rather than changed to make a grep clean.
  - Beyond the plan's own list, three further carriers of the same in-process
    error were found and fixed that the table did not name: the §6.2 sequence
    diagram (a "Service layer" participant and `call the service` arrow, now an
    API participant and the real `GET` URL), the §5.2 paragraph (the response
    "not on the path a user's browser takes" — it is), and a §6.5 import example
    naming `app.common.person_network_url` instead of
    `domain.person_network_url`. All are the same class of error and would have
    left the doc self-contradictory once §5/§6.7 were corrected.
- **Doc rules honoured, verified by grep:** no plan/step/decision references, no
  `file:line` citations (module names only), facts stated without meta-commentary.
- **The new sections match the code.** Sampled against the implementation:
  §5.3's response fields and the definitional-vs-output-only gate split; §3.1's
  "the explain query is a second shape: one stage, not two" with the predicate
  pushed into each block's `MATCH` and the seconds-vs-tens-of-milliseconds
  reasoning; §6.9's per-key value-cell registry, per-page prefixed link id, the
  three-way hidden-count footer (*no activity* / *zero weight* / *disabled*), and
  the accent bar by **dominant** kind with a dot by each artifact's own kind.
- **§11** now lists all four new files and the corrected config path; **§7**
  records that artifact type carries its node colour in the modal via the shared
  `graph.node.*` tokens.
- **Gates (reported by the executor; the reviewer did not re-run them).**
  `mypy src/` → 349 files clean. `pylint src --score=y` → 10.00/10.
  `bandit -c .bandit.yml -r src/ -lll` → High: 0, Medium: 0, Low: 27.
  `pytest -m unit tests -q` → **2901 passed, 2 skipped**.
  `pytest tests/z_collab_validation/` → **9 failed, 19 passed, 9 skipped**, where
  the 9 failures are exactly the pre-existing no-activity layers
  (`sprint_coworkers`, `epic_overlap`, the four `confluence_*` and three
  `jira_*` layers), from the scoring query's own single-layer check — reported
  as-is, not suppressed. The explain-specific check (`-k explain`) passes.

**Why the suite was not re-run:** the sweep changed one Markdown file and no
source. `git diff --name-only -- src/` being empty is a stronger and cheaper
proof that the unit suite cannot have been affected than a green run would be;
the right verification for a docs change is that its factual claims match the
code, which is what was checked instead.

**Outstanding — the operator's end-to-end browser pass** across both
collaboration pages: the weight value opens the modal, only contributing layers
appear, layers expand/collapse, an artifact's source and Graph icons open in new
tabs, and no Explain link remains below the properties table.

## Test plan

### Phase 1 — the API

**`tests/test_collaboration_explain.py`** (new, `@pytest.mark.unit`):

- **Taxonomy completeness** — `LAYER_DAMPING` and `LAYER_UNITS` cover every key in
  `LAYER_ORDER`, with no extras. A missing key must fail here, not default.
- **Arithmetic** — `build_layer_breakdown` produces `sub_score = raw × weight` for
  a raw layer and `log(raw + 1) × weight` for a log layer. Assert the log case
  against a hand-computed value, not against the implementation.
- **Zero evidence** — a layer with `evidence_count == 0` yields `sub_score == 0.0`
  for **both** damping modes, with no `ZeroDivisionError` and no special case.
- **Disabled layers** — a layer absent from `enabled_layers` is present in the
  output with `enabled: false` and `sub_score: 0.0`, and is distinguishable from
  an enabled layer with no evidence.
- **All 18 always present** — the output has exactly `len(LAYER_ORDER)` entries
  regardless of what the query returned.
- **`artifacts_total <= evidence_count`** for every layer, with equality asserted
  for the 15 layers whose scoring expression is already `DISTINCT`. Do **not**
  assert equality across all 18 — layers 1, 2 and 5 count plainly and can
  legitimately diverge. Build the stubbed records so one layer exercises the
  divergent case (`evidence_count` 3, `artifacts_total` 2) and assert the
  inequality holds rather than being normalised away.
- **Reconciliation** — for a stubbed record set, `sum(sub_score for enabled
  layers) == total_weight`. This is the invariant; it must be asserted directly,
  not implied.
- **The output-only gates are never bound** — call
  `service.get_collaboration_explain(...)` directly with a config whose
  `min_pair_score`, `exclude_bots` and `focus_id` are set to values that differ
  from any default. Patch the name the **module** uses, not the origin:
  `monkeypatch.setattr(graph_service, "execute_cypher_query", fake)` — `service.py`
  imports it as a module-level name via `from .query import
  execute_cypher_query`, so patching `api.api.graph.v1.query` would have no
  effect. In `fake`, assert
  `set(OUTPUT_ONLY_GATES).isdisjoint(parameters)` and return a stubbed record
  set. This is the service-level half of decision 9; the endpoint file covers the
  declaration half.
- **The reported gates carry the caller's values** — with no evidence rows
  returned for a layer, the response's `gates` block still reflects the
  caller-supplied `min_pair_score` and `exclude_bots`. Together with the point
  above, this pins both halves of decision 9: reported, and not bound.

**`tests/test_collaboration_endpoints.py`** (extend):

- Add the explain path to `EXPECTED_DEFAULTS` with all 18 `w_*` weights, and add
  it to `_ROUTES` so the existing declaration guard covers it.
- Probe every `w_*` with `PROBE_WEIGHT` and assert the captured config carries it
  — the module docstring's silent-drop failure mode applies here too.
- Assert `person_a`/`person_b` are **required** (422 when absent).
- Assert the org-only knobs (`top_n_edges_per_node`, `community_gap_x`,
  `community_gap_y`, `ensure_min_connection`) and `max_collaborators` and
  `focus_id` are **not declared** on this route — the same "accept and ignore is
  forbidden" principle §5 states for the ego endpoint. FastAPI drops undeclared
  params silently, so the test asserts on the route's declared parameter names,
  not on a request round-trip.
- Assert `min_pair_score` and `exclude_bots` **are** declared, so the caller's
  values are parsed and reach `CollaborationNetworkConfig`. The assertion that
  they are never *bound* is a service-level one and lives in
  `tests/test_collaboration_explain.py` — this file stubs the services, so
  `execute_cypher_query` is never reached here.
- Error mapping: a service raising `CollaborationDataUnavailable` → 404 with
  `detail.error == "No collaboration data"`; a bad config → 400.

**`tests/test_authz_matrix.py`** — extend the expected-route set so the new route
is covered; the suite already fails on a missing entry.

**Route-coverage guards — three files, not one.** The route-coverage surface is
larger than this plan originally recorded, and only one of the three needs a
hand edit:

| File | Kind | Edit needed |
|---|---|---|
| `tests/test_authz_matrix.py` | dynamic — enumerates `api_operations(app)` | The `matrix.py` entry covers it; its `test_enumeration_is_non_empty` pins a literal operation count and must be bumped (65 → 66). |
| `tests/test_auth_allowlist.py`, `tests/test_authz_live_401_sweep.py` | dynamic — `api_operations` / live `/openapi.json` | None — auto-covered. |
| `tests/test_api_get_matrix.py` | **hand-written `ROUTES` inventory** | **Yes.** Add the explain path with its `USER_GRANT` and both required query params. This is the guard that fails when it is forgotten. |

**`tests/z_collab_validation/`** (extend, `integration` + `neo4j`): a per-layer
explain check that, for one layer enabled at a time, runs the explain query for a
pair the scoring query already returns, and asserts the layer's `evidence_count`
is non-zero when the scoring layer is non-zero. This is the same isolation
technique the suite already uses, applied to the new query, and it is what
separates "the query is wrong" from "there is no activity".

### Phase 2 — the UI

**`tests/test_collaboration_explain_ui.py`** (new, `@pytest.mark.unit`):

- **`build_explain_content` is pure and renders** — a fabricated response renders
  all 18 layer rows; a `truncated` layer shows the `showing N of M` footer; a
  `roles` entry renders the role text; a zero-count layer renders muted.
- **A divergent layer is labelled distinctly** — a fabricated layer with
  `evidence_count=3` and `artifacts_total=2` renders its summary count as `3`
  (matching `sub_score`'s arithmetic) and its expanded footer as `showing N of M
  distinct`. Asserting only the clean case would let the divergence ship as a
  silent inconsistency between the row's count and its list length.
- **Sorting** — layer rows are ordered by `sub_score` descending, with the
  taxonomy order as the tiebreak for equal scores.
- **The link is scoped** — walk the returned tree for the exact link id.
  `build_element_properties_content(edge_data, explain_edge_enabled=True,
  edge_action_prefix="collab")` **contains** `collab-explain-link`; the same call
  with `explain_edge_enabled=False` does **not**; and a **node** dict with
  `explain_edge_enabled=True` does **not** (the link is edge-branch only). All
  three directions asserted: a test that only checks the positive case would pass
  if the link leaked everywhere. Do not substring-match `str(component)` — a
  component passed as a table *value* stringifies into repr text, which is
  exactly the trap this plan's 3a avoids, so a `str()`-based check would match
  the leak.
- **The prefix is required** — `explain_edge_enabled=True` with
  `edge_action_prefix=None` raises `ValueError` rather than rendering an element
  with the literal id `"None-explain-link"`.
- **Callback wiring, driven directly** — per the repo's existing practice, stub
  the transport (`api_client.get_json`) and invoke the real callback, then assert
  the rendered banner/body. Do not infer behaviour from the callback's structure.
- **Cache** — a second click on the same pair **and** the same config does not
  re-fetch (assert the stub's call count); a click with a **changed config** does
  re-fetch. The second assertion is what proves the cache key is right.
- **Failure path** — a stubbed `ApiError` renders a danger alert in the modal
  body rather than raising or rendering empty.

**`tests/test_shared_graph_components.py`** (extend) — the shared panel's default
behaviour is unchanged: the graph page and the timeline call it without the new
parameter and get today's output.

**`tests/test_collaboration_network_page.py`** / **`tests/test_ego_page_callbacks.py`**
(extend) — each page's layout contains its own modal and its own prefixed ids, and
each registers the explain callback. Walk the layout tree for exact ids; do not
substring-match `str(layout)`, since Dash renders string ids with single quotes
and such a check matches nothing.

## Done criteria

1. `GET /api/v1/graph/collaboration-network/explain` exists, is declared in the
   authz matrix, and returns the decision-7 schema.
2. `sum(sub_score over enabled layers) == total_weight ==` the edge's displayed
   weight, for the same pair under the same definitional config. Asserted in
   tests, not merely observed.
3. All 18 layers appear in every response, including zero-count and disabled
   ones, with `enabled` distinguishing "off" from "no evidence".
4. `min_pair_score`, `exclude_bots` and `focus_id` are accepted-and-reported but
   never bound to Cypher.
5. `collaboration_score.cypher` is **byte-identical** to its state before this
   plan.
6. The Explain link appears in the edge details panel on **both** collaboration
   pages and on **no** other page, and only when an edge — not a node — is
   selected.
7. The modal renders the reasoning tree with working two-level disclosure,
   sorted by contribution, with truncation markers.
8. All four CI gates green; `pytest -m unit tests -q` green; the live per-layer
   validation suite green.
9. The design doc's explain sections are written, and §6.7's in-process claim and
   the config-module path are corrected.

## STOP conditions

Stop and re-plan — do not improvise — if any of these hold:

- **`collaboration_score.cypher` needs to change.** Decision 1 makes the two
  files independent on purpose. If the explain query cannot be written without
  editing the scoring query, the premise is wrong and the whole approach needs
  revisiting.
- **The reconciliation invariant fails and cannot be made to hold** for a
  configuration where both queries should agree. Do not paper over it by
  loosening the test, and do not ship a breakdown that does not sum to the edge
  weight — an explanation that does not reconcile is worse than no explanation,
  because it looks authoritative.
- **`_display_name` turns out to be missing on a real artifact node type.** The
  `coalesce` covers stubs, but if a whole layer's artifacts come back with
  `label == wba_id`, the connector-side assumption in decision 6 is wrong and the
  label needs resolving somewhere — which reopens the question of where that
  logic lives.
- **The pair predicate cannot be pushed into the blocks** without restructuring
  the scoring query's traversal. The filter must sit after canonicalisation; if a
  layer's shape makes that impossible, that layer needs its own approach and the
  uniform-predicate design (decision 4) needs revisiting.
- **Both collaboration pages cannot share one modal component** without a
  circular import. The component belongs in `src/ui/components/`; if the import
  graph forces it into a page package, stop — a page-local copy would drift.
- **A unit test in an unrelated suite fails.** Investigate before assuming it is
  unrelated; `build_element_properties_content` is shared by three pages.

Retired: the former "`artifact_limit` cannot be expressed as a Cypher parameter"
condition does not apply. Parameterised slicing was verified working on this
stack; see the slice rule in 1b.

## Maintenance notes

- **The two query files are a drift risk, and that is a known, accepted cost**
  (decision 1). The mitigation in this plan is the reconciliation test and the
  taxonomy-completeness test; the real fix is plan 017's stitching refactor. Until
  then, **any change to a layer's traversal must be made in both files** — and the
  reconciliation test is what catches the omission, since a one-sided edit makes
  the breakdown stop summing to the edge weight.
- **Adding a layer** now touches four places: the scoring query, the explain
  query, `LAYER_ORDER` + `LAYER_LABELS` + `LAYER_DAMPING` + `LAYER_UNITS` +
  `DEFAULT_LAYER_WEIGHTS` in `config.py`, and the `w_*` literal defaults on both
  routers. The design doc's §9.1 already documents the first three; this plan adds
  `LAYER_DAMPING` and `LAYER_UNITS` to that list, and §9.1 must be updated
  accordingly as part of the doc sweep.
- **`artifacts_total` is not redundant, and it is not equal to `evidence_count`
  in general.** It counts the *distinct* artifacts the block's traversal bound;
  `evidence_count` is the scoring query's own count expression, which is plain
  for layers 1, 2 and 5. A divergence there is correct — layer 2's alternating
  review relations bind one `PullRequest` twice — and is not a sign that
  reconciliation is about to break. What reconciliation depends on is
  `evidence_count`, because that is what `sub_score` is computed from; the
  artifact list is a separate, de-duplicated view for display. Do not "fix" the
  divergence by making `evidence_count` distinct — that would move `sub_score`
  off the scoring query and break the invariant for exactly the pairs where it
  matters.
- **The client cache is keyed on the config, not just the pair.** If someone
  "simplifies" it to a pair key, a user who changes the lookback window and
  reopens the same edge will be shown a stale, non-reconciling explanation.
- **`min_pair_score` is reported, not bound.** It is easy to "fix" this by
  binding it, which would make the endpoint 404 on legitimate edges and break the
  invariant. The accepted-vs-bound test exists to prevent exactly that.
- **The Explain link lives in re-rendered content.** `{prefix}-explain-link` is
  inside the details panel's `children`, which the display callback rebuilds on
  every selection change, so the link is destroyed and recreated with
  `n_clicks=0` each time. Two things depend on that staying true: the callback
  does not fire spuriously (`prevent_initial_call=True` plus the falsy-`n_clicks`
  guard), and the link id is stable across rebuilds, which is why the prefix
  comes from the page constant rather than from the selected data. If the link is
  ever moved out of that panel — into the modal, say, or a persistent action bar —
  both of those assumptions change and the wiring must be re-derived.
- **`render_properties_table` stringifies its values.** The plain value channel is
  for display strings (dates, URLs, monospace ids, copy-to-clipboard) and calls
  `str()` on whatever it is given, so a component placed there renders as its
  **repr text** — verified: an `html.A` in a value renders as the literal string
  `"A(children='Explain', id='collab-explain-link', n_clicks=0)"` and its id never
  enters the DOM. That is why the original Explain link went below the table.

  **Step 3d changed the mechanism, not the constraint.** Richer value cells now go
  through `_PANEL_VALUE_DECORATORS`, a per-key registry consulted *after* the
  formatting branches: a registered key hands the cell to a decorator that returns
  real components, so the value cell can carry an interactive control without
  `str()` ever touching it. A key with no entry keeps the stringify path exactly as
  before. **The rule for future work:** to make a value cell richer, register a
  decorator — do not pass a component as a bare value, which still renders as repr
  text and still fails silently under `suppress_callback_exceptions`.
