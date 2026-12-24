# Frequently Asked Questions

Short answers to the questions people ask before trying Work Behavior Analytics. Each answer links to the document that covers it in depth.

## What exactly does it read from my tools?

Only activity metadata — who did what, when, and where. It records that a file was changed, not what the file contains; that an issue was commented on, not what the comment said. No source code, no document bodies, no descriptions, and no message text are stored. The README's [What it does not read](README.md#what-it-does-not-read) section lists this precisely.

## Does my data leave my network?

No. The framework is self-hosted by design and runs entirely inside your own trust boundary via Docker Compose. Nothing is sent to a hosted service.

## Do I need an LLM to use it?

No. The analytics, graph exploration, collaboration network, timeline, and search all run without any LLM. The AI chat interface is an optional way to query the same data; everything it can answer is also reachable through the visual pages and the catalog.

## Which tools does it support? Can I add my own?

GitHub, Jira, and Confluence are supported out of the box. The framework emits a single `ActivitySignal` contract, so adding a new source means writing one producer — not forking the project. See [`docs/design/producer-development-guide.md`](docs/design/producer-development-guide.md).

## How is it deployed?

As a set of Docker containers started with Docker Compose: the API, the UI, an nginx TLS proxy, and the backing services (PostgreSQL, Neo4j, RabbitMQ, Elasticsearch, and Keycloak). See [`INSTALL_GUIDE.md`](INSTALL_GUIDE.md).

## Do I need to know Neo4j or Elasticsearch?

No. The databases are provisioned as part of the Compose stack and the UI queries them for you. If you want to write your own queries, the catalog and editor are Cypher-based, but that is optional.

## Does it need an identity provider?

Yes. Authentication is delegated to Keycloak, which the Compose stack runs for you. The application receives a bearer token and enforces a read-only role and an admin role. See [`docs/design/authn-authz-design.md`](docs/design/authn-authz-design.md).

## Is there a hosted version I can try?

Not yet. A hosted trial is planned, but today the framework is self-hosted only.

## Does it score my teams?

No. The framework deliberately avoids judgment. It does not assign health ratings or conclude whether a design, decision, or project phase was good — it presents the data and flags misses, leaving the interpretation to you.

## Is it production-ready?

The core analytics are implemented and shipped, and the project is actively developed. The MCP interface is planned but not yet built. Treat it as a working framework you can evaluate and extend, not a finished commercial product.

## How do I contribute or report a bug?

See [`CONTRIBUTING.md`](CONTRIBUTING.md). Issues and pull requests are welcome.
