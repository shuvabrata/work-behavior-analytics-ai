# Simulation producer

The simulator is a **producer**. It generates `ActivitySignal` events for GitHub,
Jira, and Confluence and publishes them to the `activity_signals` topic exchange
with the same routing keys the real producers use (`github.<EntityType>`,
`jira.<EntityType>`, `confluence.<EntityType>`). Everything downstream is the real
pipeline, unmodified: the signal-consumer writes the events to Neo4j,
Elasticsearch, and the Postgres activity timeline.

It never writes to a sink, a connector configuration, or a sync cursor. The
organization it simulates is described by a scenario file, and its output is
reproducible from a seed.

The environment it produces is specified in
[`docs/design/simulation-environment.md`](../../../../docs/design/simulation-environment.md).

## Bring the stack up and down

The simulation stack layers over the default one through `docker-compose.sim.yml`:

```bash
docker compose -f docker-compose.yml -f docker-compose.sim.yml up -d --build
docker compose -f docker-compose.yml -f docker-compose.sim.yml down
```

The two stacks publish the same host ports and must never run together. Always
pass both `-f` flags: a bare `docker compose down -v` in this directory targets
the default project and destroys the primary stack's volumes.

The `simulation` service sits behind the `simulation` Compose profile, so `up -d`
does not start it; run it explicitly with `docker compose run --rm simulation …`.

## Run the simulator

```bash
docker compose -f docker-compose.yml -f docker-compose.sim.yml run --rm simulation inspect --scenario acme-default
docker compose -f docker-compose.yml -f docker-compose.sim.yml run --rm simulation generate --scenario acme-default
docker compose -f docker-compose.yml -f docker-compose.sim.yml run -d --name sim-acme simulation generate --scenario acme-default
docker compose -f docker-compose.yml -f docker-compose.sim.yml run --rm simulation dump --scenario acme-default --out /tmp/sim.jsonl
```

- `inspect` prints the resolved organization and the predicted signal histogram, without generating.
- `generate` builds the corpus and publishes it to RabbitMQ.
- `dump` writes the corpus to JSONL without publishing.

For development, run it from the host instead:

```bash
PYTHONPATH=src python -m connectors.producers.simulator.main inspect --scenario acme-default
```

## Scenarios

Two scenarios ship with the simulator: `acme-default`, the reference
mid-size organization, and `acme-small`, a deliberately contrasting small
organization used to keep the generator scenario-driven. The environment is
reshaped by editing a scenario file, not the generator; §4 of the design document
is the field reference.

## Re-running and resetting

The simulator never truncates or replaces existing data. Signals merge into
whatever is already in the sinks:

- Neo4j nodes and relationships are merged by id, so the same entities and edges
  are not duplicated; entity properties are last-writer-wins, so the newest run's
  values win.
- Elasticsearch documents are updated in place, keyed by the canonical id.
- The activity timeline inserts only events whose
  `(source, entity_type, entity_id, event_time, content_hash)` is new.

An identical re-run is effectively idempotent only when the window is pinned with
`--start`/`--end` (or `window.start`/`window.end` in the scenario). With an
unpinned window the corpus is generated relative to the current date, so a re-run
on a later day produces shifted timestamps: it appends new timeline rows and
overwrites node properties instead of reproducing the same data. The same seed
alone does not make a re-run identical.

Entity ids are structural — divisions, teams, and repositories are named the same
way regardless of seed — so running a second scenario or seed on top does not
create a separate organization alongside the first. It overwrites the existing
nodes' properties and adds relationships, leaving a blend of both runs.

To reset to empty, take the simulation stack down with its volumes, then bring it
back up:

```bash
docker compose -f docker-compose.yml -f docker-compose.sim.yml down -v
docker compose -f docker-compose.yml -f docker-compose.sim.yml up -d --build
```

That removes the simulation containers and the `wba-sim_*` volumes, leaving an
empty graph, empty indexes, an empty timeline, and empty queues. Always pass both
`-f` flags: a bare `docker compose down -v` targets the default project and
destroys the primary stack's volumes.

`scripts/clear_all_data.sh` is not a reset path for the simulation stack — it
reaches the running stack through host ports and the `wba-ai-*` container names,
so its PostgreSQL step cannot find the service and the script stops partway. Use
the `down -v` pair above instead.

## Throughput

The consumer sustains roughly 11–12 signals per second, so a full `acme-default`
backfill takes hours. Publish at a rate the consumer can keep up with, or run a
scaled-down scenario for iteration.
