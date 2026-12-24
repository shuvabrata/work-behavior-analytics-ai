# Query Catalog

The catalog ships **140+ ready-to-run analytics** across 9 namespaces. Each query is a YAML file with a human-readable name, a description of what it shows and why it matters, and one or more Cypher-backed views (tabular and/or graph). Every query can be run as-is from the Catalog page, or copied and customized in the query editor.

The namespaces are defined in [`catalog.yaml`](catalog.yaml). A separate `user_defined/` namespace holds your own queries — it is empty by default and managed through the UI.

## Namespaces

### [GitHub](github/) — 28 queries
Code and pull request activity: hotspots, churn, review coverage, and repository ownership.

### [Jira](jira/) — 23 queries
Work tracking across projects: epic and initiative delivery, blockers, sprint health, and backlog pressure.

### [Confluence](confluence/) — 15 queries
Documentation activity: page churn, staleness, engagement, and documentation-to-work follow-through.

### [Cross-Domain](cross_domain/) — 14 queries
Traceability across all three tools: initiative → epic → issue → commit → PR, and the gaps between planned, built, and documented work.

### [Hall of Fame](hall_of_fame/) — 16 queries
Top-N leaderboards across every dimension: committers, reviewers, bug filers, epic owners, mention targets, and a cross-domain MVP score.

### [Person](person/) — 27 queries
The full activity surface of one person: their collaborations, commits, reviews, assignments, mentions, teams, and reporting chain.

### [Person-to-Person](person_to_person/) — 11 queries
Relationships between two people: shared repositories, teams, code, and Jira work, plus shortest collaboration paths across domains.

### [People & Identity](people_and_identity/) — 4 queries
The identity layer: canonical identity mappings, team membership, and the organizational hierarchy.

### [Schema](schema/) — 2 queries
Discovery helpers: counts of all node types and relationship types in the graph.

## Query format

Each query file carries:

- `name` — the display name in the Catalog.
- `description` — what it is, how it helps, and its what-if impact.
- `summary` — a one-line description.
- `default_view` — `tabular` or `graph`.
- `queries` — the Cypher for each view.
- `tags` — capabilities such as `table` and `graph`.

To add a query, add a YAML file to the relevant namespace directory. For the full catalog model, the overlay layer, and the editor, see [`docs/design/query-catalog-editor-design.md`](../docs/design/query-catalog-editor-design.md).
