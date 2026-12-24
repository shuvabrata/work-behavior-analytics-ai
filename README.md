# Work Behavior Analytics

![PR Checks](https://github.com/shuvabrata/work-behavior-analytics-ai/actions/workflows/pr_checks.yml/badge.svg)
![License: Apache 2.0](https://img.shields.io/badge/license-Apache%202.0-blue.svg)
![Python 3.14](https://img.shields.io/badge/python-3.14-blue.svg)

**Work Behavior Analytics (WBA) is an open-source, self-hosted framework that turns employee activity metadata from your existing engineering tools into a clear picture of how your organization actually works.** Traditional metrics track outcomes — velocity, status, completion. WBA reveals the behavior behind them: who collaborates with whom, where work concentrates, and where plans and employee activity diverge. No source code, no document content: only *who did what, when, and where.*

It surfaces patterns; it does not grade teams. There are no red / amber / green health scores and no judgments about the quality of a design or a decision — the framework presents what the data shows and leaves the interpretation to you.

[![Graph explorer — a catalog query rendered as a graph, then explored freely](images/graph-explorer.png)](https://github.com/shuvabrata/work-behavior-analytics-ai/releases/download/docs-media/graph-explorer.mp4)

## What it answers

- **Who works with whom?** — the de-facto teams and "glue people" that day-to-day collaboration reveals.
- **Where is work concentrating or piling up?** — hotspots, churn, aging issues, long-lived pull requests.
- **Who are the key contributors and knowledge owners?** — where expertise sits, and where it is single-threaded.
- **Is planned work landing?** — the gaps between what was planned, what was built, and what was documented.
- **What does a person's collaboration look like?** — one person's network, the strength of each tie, and the activity behind it.
- **Can I ask my own question of the data?** — explore the graph directly, or write your own query.

## What it does not read

The framework collects **activity signals** — the metadata that describes a interaction with a tool — and never the content of the work itself.

- **Source code** — a file is recorded as a path, language, and change counts, never its bytes.
- **Document bodies** — Confluence page content is not read or stored.
- **Issue, ticket, and pull request descriptions** — not stored.
- **Comment and message text** — not stored.
- **Email, chat, and file contents** — out of scope entirely.

User-written text is scanned transiently, in memory, only to extract references such as mentions, ticket IDs, and cross-links; the text itself is discarded. What is stored is who did what, when, and where.

## Features

- **Connectors** — GitHub, Jira, and Confluence out of the box. The framework emits a single `ActivitySignal` contract, so a new source is added by writing one producer, not by forking.
- **Graph exploration & query editor** — traverse the work graph interactively, and run or edit Cypher-backed queries against it.
- **Query catalog** — 140+ out-of-the-box analytics across 9 namespaces, each one customizable.
- **Collaboration network** — org-wide community and hub detection that maps who works with whom. Every edge can be explained: the "Why this collaboration weight?" breakdown shows the layers and artifacts behind it.
- **Ego network** — a single person's collaboration, with per-tie scores that explain the activity behind each relationship.
- **Activity timeline** — the chronological history of people and objects across all connected tools.
- **Search** — fast lookup across the graph, backed by Elasticsearch.
- **MCP interface** *(planned)* — expose the same graph to external AI agents and tools over MCP, as an alternative to the in-app interface.
- **AI chat** — a conversational interface for the same graph, if you would rather ask a question than click through it.

Built for engineering leaders, program managers, and engineering management.

**Stack:** Python · FastAPI · Dash · Neo4j · PostgreSQL · RabbitMQ · Elasticsearch · Keycloak — all self-hosted via Docker Compose.

[![Ego network — scoring options, edge selection, and the activity behind a score](images/ego-network.png)](https://github.com/shuvabrata/work-behavior-analytics-ai/releases/download/docs-media/ego-network.mp4)

## Screenshots

Each thumbnail links to its demo clip where one exists.

#### Org-wide collaboration network
[![Org-wide collaboration network](images/collaboration-network.png)](https://github.com/shuvabrata/work-behavior-analytics-ai/releases/download/docs-media/collaboration-network.mp4)

#### Collaboration edge explanation
[![Collaboration edge explanation](images/collaboration-explain.png)](https://github.com/shuvabrata/work-behavior-analytics-ai/releases/download/docs-media/collaboration-network.mp4)

#### Per-person ego network
[![Per-person ego network](images/ego-network.png)](https://github.com/shuvabrata/work-behavior-analytics-ai/releases/download/docs-media/ego-network.mp4)

#### Graph traversal
[![Graph traversal](images/graph-explorer.png)](https://github.com/shuvabrata/work-behavior-analytics-ai/releases/download/docs-media/graph-explorer.mp4)

#### Pre-built query catalog
[![Query catalog](images/query-catalog.png)](https://github.com/shuvabrata/work-behavior-analytics-ai/releases/download/docs-media/query-editor.mp4)

#### AI chat interface

https://github.com/user-attachments/assets/9f880004-878a-4bc7-868b-90f550bd4088

<!-- The poster link below is kept as the control; compare it against the inline player above. -->
[![AI chat interface](images/chat.png)](https://github.com/shuvabrata/work-behavior-analytics-ai/releases/download/docs-media/chat.mp4)

More screenshots and demo clips: [GALLERY.md](GALLERY.md).

## Analytics catalog

The catalog ships **140+ ready-to-run queries across 9 namespaces** — GitHub, Jira, Confluence, Cross-Domain, Hall of Fame, Person, Person-to-Person, People & Identity, and Schema — plus a fully customizable editor and a user-defined namespace for your own queries.

Browse the full catalog: [queries_catalog/README.md](queries_catalog/README.md).

## Architecture

The system ingests activity from source tools through producers into a message queue, upserts it into a graph database through a long-running consumer, and serves analytics over an API to a Dash UI. For the full design, see [docs/design/high-level-design.md](docs/design/high-level-design.md).

## Getting started

Two guides cover everything:

- [INSTALL_GUIDE.md](INSTALL_GUIDE.md) — run the full stack with Docker Compose.
- [DEVELOPER_QUICK_START.md](DEVELOPER_QUICK_START.md) — set up a development environment.

## Extending it

- **Add a connector** — write a producer that emits the `ActivitySignal` contract. See [producer-development-guide.md](docs/design/producer-development-guide.md).
- **Add a query** — add a query to the catalog or author one in the UI. See [queries_catalog/README.md](queries_catalog/README.md) and [query-catalog-editor-design.md](docs/design/query-catalog-editor-design.md).
- **Extend the UI** — follow the design system and frontend skill. See [design-system.md](docs/design/design-system.md) and [frontend-design-skill.md](docs/design/frontend-design-skill.md).

## Contributing

Issues and pull requests are welcome. Every change must keep the suite green: `pytest -m unit tests`, `mypy src/`, `pylint src`, and `bandit`. See [CONTRIBUTING.md](CONTRIBUTING.md) for the details, and [CODE_OF_CONDUCT.md](CODE_OF_CONDUCT.md) for how we work together.

## Documentation

**Guides** — [Install](INSTALL_GUIDE.md) · [Developer quick start](DEVELOPER_QUICK_START.md) · [IAM admin](IAM_ADMIN_GUIDE.md) · [FAQ](FAQ.md)

**For developers** — design documents, by area:

| Area | Documents |
|---|---|
| Architecture & data model | [high-level-design.md](docs/design/high-level-design.md) · [graph-db-high-level-design.md](docs/design/graph-db-high-level-design.md) · [RELATIONSHIPS_DESIGN.md](docs/design/RELATIONSHIPS_DESIGN.md) · [INDEX_STRATEGY.md](docs/design/INDEX_STRATEGY.md) |
| Ingestion pipeline | [spec-activity-signal.md](docs/design/spec-activity-signal.md) · [producer-development-guide.md](docs/design/producer-development-guide.md) · [consumer-development-guide.md](docs/design/consumer-development-guide.md) · [rabbitmq-design.md](docs/design/rabbitmq-design.md) · [github-api-optimization.md](docs/design/github-api-optimization.md) · [scan-scheduler-design.md](docs/design/scan-scheduler-design.md) |
| Analytics & features | [collaboration-network-design.md](docs/design/collaboration-network-design.md) · [activity-timeline-design.md](docs/design/activity-timeline-design.md) · [query-catalog-editor-design.md](docs/design/query-catalog-editor-design.md) · [graph-themes-design.md](docs/design/graph-themes-design.md) · [ai_agent_design_workflow.md](docs/design/ai_agent_design_workflow.md) · [runtime-settings-design.md](docs/design/runtime-settings-design.md) |
| UI | [design-system.md](docs/design/design-system.md) · [frontend-design-skill.md](docs/design/frontend-design-skill.md) |
| Platform & security | [authn-authz-design.md](docs/design/authn-authz-design.md) · [nginx-tls-design.md](docs/design/nginx-tls-design.md) |

## License

[Apache 2.0](LICENSE).

## TEMP — upload staging (removed once URLs are placed)

<!--
Drag all nine clips from Downloads\wba-inline\ onto the line below, then commit
this branch. Order does not matter — each asset is matched to its clip by file
size. This section is deleted once the URLs are placed.
-->



https://github.com/user-attachments/assets/8dd7e415-7858-4861-802f-0aef3016d4ef



https://github.com/user-attachments/assets/3408f73b-8c4f-456d-a4de-7dd60cfcc2d6



https://github.com/user-attachments/assets/dd26eefe-9b8e-4070-8bde-0479b3d24085



https://github.com/user-attachments/assets/8663ec4d-7823-4b05-873e-ebf96bd2d440



https://github.com/user-attachments/assets/f4bc9dec-e276-4a2c-a616-69aff627c18c



https://github.com/user-attachments/assets/23ae92cb-795d-4c7b-9aef-6303306ce3ae



https://github.com/user-attachments/assets/dba6e583-9363-4147-88ce-21c58aa24b5a



https://github.com/user-attachments/assets/b79c27d0-2486-423a-aed1-5cfb2c8e30f3



https://github.com/user-attachments/assets/96152894-bb38-4932-8fc0-ba3347adb5b5



