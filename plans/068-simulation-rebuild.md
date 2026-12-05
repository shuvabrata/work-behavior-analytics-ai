# Plan 068: Rebuild the simulation as a first-class ActivitySignal producer

> **Executor instructions**: Follow this plan step by step. Run every
> verification command and confirm the expected result before moving to the
> next step. If anything in the "STOP conditions" section occurs, stop and
> report — do not improvise. When done, update the status row for this plan
> in `plans/README.md`.
>
> **Drift check (run first)**: `git diff --stat 1ae9b79d..HEAD -- src/connectors/ src/common/activity_signal/ docker-compose.yml tests/`
> If any in-scope file changed since this plan was written, compare the
> "Current state" excerpts against the live code before proceeding; on a
> mismatch, treat it as a STOP condition.

## Status

- **Priority**: P2
- **Effort**: XL
- **Risk**: MEDIUM
- **Depends on**: none
- **Category**: feature / developer tooling
- **Planned at**: commit `1ae9b79d`, 2026-12-01

## Why this matters

The repository has no way to produce a realistic, connected body of organizational
activity. The analytics pages, the collaboration network, the search indexes, the
activity timeline, and the AI agent all need a populated graph to be exercised,
and today the only way to get one is to point real connectors at a real GitHub,
Jira, and Confluence instance — which requires credentials, produces whatever the
instance happens to contain, and cannot be shaped to test a specific analytical
question.

The previous approach generated JSON and wrote it straight into Neo4j layer by
layer. It was replaced because it bypassed the entire pipeline: it never touched
RabbitMQ, never wrote Elasticsearch, never wrote the activity timeline, and so
never exercised any of the code that actually runs in production. Its generators
were also unseeded in the later layers, so its output was not reproducible, and it
had no tests.

**What improves.** A simulator that behaves as a real producer: it emits
`ActivitySignal` events to the `activity_signals` topic exchange with the same
routing keys the GitHub, Jira, and Confluence producers use, and the unmodified
consumer writes them to Neo4j, Elasticsearch, and Postgres. The organization it
simulates is described by a declarative scenario file, so the environment can be
reshaped without touching generator code, and the output is reproducible from a
seed.

The environment this simulator must produce is specified in
`docs/design/simulation-environment.md`. **That document is the contract for this
plan.** Where this plan and that document disagree, the document wins; report the
disagreement rather than guessing.

## Current state

### The pipeline the simulator plugs into

Real producers publish to a topic exchange, one message per signal:

```python
# src/common/messaging/rabbitmq.py — RabbitMQPublisher.publish
await exchange.publish(message, routing_key=f"{signal.source}.{signal.entity_type}")
```

The consumer subscribes to one queue per **source** (`github.#`, `jira.#`,
`confluence.#` — declared in `src/api/scripts/init_rabbitmq.py` as
`SOURCE_QUEUES`), stamps `ingestion_time`, and writes to all three sinks:

```python
# src/connectors/consumers/main.py — consume_queue
signal = signal.with_ingestion_time()
...
canonical_wba_id = await asyncio.to_thread(_sync_upsert, driver, signal, person_cache)
await message.ack()
```

The Dockerfile for every producer copies the same two trees:

```dockerfile
COPY src/connectors/ /app/connectors
COPY src/common/ /app/common
```

so a `Dockerfile.simulator` following that pattern picks up a package placed at
`src/connectors/producers/simulator/` with no further wiring.

### The schema contract

`src/common/activity_signal/models.py` is the single source of truth.
`ActivitySignal` requires `source`, `id`, `source_config`, `connector_url`,
`event_time`, and `attributes`; `ingestion_time` **must be `None`** when emitted by
a producer. `entity_type` is a `@computed_field` reading the discriminator off the
attributes model, and `attributes` is a discriminated union over
`SUPPORTED_ENTITY_TYPES`.

`SUPPORTED_ENTITY_TYPES` is: `Project`, `Initiative`, `Epic`, `Sprint`, `Issue`,
`Repository`, `Commit`, `PullRequest`, `Person`, `Team`, `File`, `Space`, `Page`,
`Blogpost`. **`Branch` is not among them** and must not be emitted as a node.

### Relationship coverage the simulator must mirror exactly

Enumerated from the live producers:

| Source | Relationship types emitted |
|---|---|
| `github` | `ASSIGNED_TO`, `COLLABORATOR`, `COMMENTED_ON`, `CREATED_BY`, `FROM`, `INCLUDES`, `MEMBER_OF`, `MENTIONS`, `MERGED_BY`, `MODIFIES`, `PART_OF`, `REFERENCES`, `RELATES_TO`, `REPORTED_BY`, `REQUESTED_REVIEWER`, `REVIEWED_BY`, `TARGETS` |
| `jira` | `ASSIGNED_TO`, `BLOCKS`, `COMMENTED_ON`, `DEPENDS_ON`, `IN_SPRINT`, `MENTIONS`, `PART_OF`, `RELATES_TO`, `REPORTED_BY`, `TEAM` |
| `confluence` | `CHILD_OF`, `COMMENTED_ON`, `CREATED`, `IN_SPACE`, `MENTIONS`, `MODIFIED`, `REACTED_TO`, `REFERENCES` |

**`BRANCH_OF` is emitted by no producer.** `Branch` nodes exist only as stubs
created by `Commit-[:PART_OF]->Branch` and `PullRequest-[:TARGETS|FROM]->Branch`.
The simulator must reproduce this exactly — do **not** add `BRANCH_OF`, even
though seven catalog queries depend on it. Those queries are broken against real
data too; hiding that would defeat the purpose of the simulator.

### The consumer's write semantics

Property writes are **last-writer-wins**. Every `merge_*` function in
`src/connectors/neo4j_db/models.py` builds a `SET` clause gated only on whether
the incoming value is non-empty, never on whether it is newer than what is
already on the node:

```python
# src/connectors/neo4j_db/models.py — merge_pull_request (same shape in every merge_*)
if _has_value(props, 'state'):
    set_clauses.append("pr.state = $state")
...
query = f"""
MERGE (pr:PullRequest {{id: $id}})
SET {', '.join(set_clauses)}
RETURN pr
"""
```

There is **no `_last_event_time` guard**. (`docs/design/rabbitmq-design.md`
describes one, but it was never implemented — the symbol appears nowhere in
`src/`.) The only conditional-write nuance is stub-teardown display names, which
use `coalesce(p._display_name, $...)` so an existing value wins; that is a
fill-only rule, not an ordering rule.

The consequence: whichever signal is **published last** decides a node's final
property values, regardless of `event_time`. Relationships, by contrast, are
additive (`merge_relationship`) and accumulate.

So a corpus published out of chronological order leaves each entity holding the
properties of whichever of its signals was published **last** — not necessarily
its newest event. The corpus must therefore be sorted by `event_time` before
publishing, globally, not per entity.

### Repo conventions that apply

- Code lives in `src/` and is imported as top-level packages; `PYTHONPATH=src` is
  required. Never `sys.path.insert(...)`, never relative imports across package
  boundaries.
- `mypy.ini` is **`strict = True`** with `disallow_untyped_defs` and
  `disallow_untyped_calls`. Every function needs full annotations. Only `ui.*` and
  three named modules relax anything.
- `pylint src --score=y` must stay **≥ 10.0**. `flake8` max-line-length 120;
  `.pylintrc` allows 150.
- `from common.logger import logger` — never `print()`. **Exception:** the CLI's
  user-facing output (`inspect`, `dump`, `--dry-run` reports) is the tool's
  interface, so it may write to stdout — but it must do so through a single small
  output helper, not scattered `print()` calls, and never for diagnostics.
- Default to no comments. Comments explain *why*, never *what*.
- Do **not** commit or push unless asked.

### Tests

There is no root `conftest.py`. `pytest.ini` sets `pythonpath = src . tests`.
Every test needs a marker — unmarked tests are silently skipped by
`pytest -m unit tests`. Use a module-level `pytestmark = pytest.mark.unit`.

## Commands you will need

| Purpose | Command | Expected on success |
|---|---|---|
| Unit tests | `pytest -m unit tests -q` | 0 failed; passed count **≥ the baseline you record in Step 0** |
| New tests | `pytest -m unit tests/test_simulation_generate.py -q` | all pass |
| Typecheck | `mypy src/` | exit 0 |
| Lint | `pylint src --score=y` | ≥ 10.0 |
| Style | `flake8 src/connectors/producers/simulator/` | exit 0 (repo-wide `flake8` has ~1200 pre-existing violations outside this plan's scope; CI does not run it) |
| Security | `bandit -c .bandit.yml -r src/ -lll` | exit 0 |
| Compose valid | `docker compose config -q` | exit 0 |
| Stack | `docker compose up -d` | all services healthy |

## Scope

**In scope**:
- `src/connectors/producers/simulator/` — the new package (all submodules)
- `src/connectors/producers/simulator/scenarios/*.yaml` — scenario data
- `requirements.simulator.txt` — new
- `Dockerfile.simulator` — new
- `docker-compose.yml` — add the `simulation` service
- `tests/test_simulation_*.py` — new test modules
- `docs/design/simulation-environment.md` — already written; correct it if the
  implementation proves a documented detail wrong
- `CLAUDE.md` — add the environment doc to the reference-documents table and the
  simulator to the commands table

**Out of scope** (do NOT touch):
- `src/common/activity_signal/models.py`. The schema is the contract; the
  simulator conforms to it. If you believe the schema must change, **stop and
  report** — that is a different plan.
- `src/connectors/consumers/**`. The consumer is the thing under test. Do not
  adapt it to the simulator.
- `src/connectors/producers/github|jira|confluence/**`. Do not refactor the real
  producers to share code with the simulator. Some duplication is the correct
  trade: the simulator must be free to change without risking the producers.
- `src/api/**`. No connector configs, no sync state, no scheduler interaction.
- `scripts/clear_es_data.py`, `scripts/flush_rabbitmq_queues.sh` — reused as-is.
- Any `src/app/` path.

## Steps

### Step 0: Record the baseline

Record, in your report: the current HEAD, the `pytest -m unit tests -q` passed
count, and the current `pylint src --score=y` score. Every later gate is measured
against these.

**Verify**: the three values are recorded verbatim.

---

### Step 1: Package skeleton, scenario schema, and `inspect`

Build the package far enough to answer "what organization does this scenario
describe?" without generating a single signal.

Create `src/connectors/producers/simulator/` with:

```
__init__.py
main.py                  argparse CLI, subcommands inspect|dump|generate
constants.py             per-source _SOURCE, _VERSION, _TEXT_MAX, connector_url()
scenario/__init__.py
scenario/schema.py       Pydantic models mirroring the scenario file
scenario/loader.py       YAML path → validated Scenario, with clear errors
scenarios/acme-default.yaml
scenarios/acme-small.yaml
org/__init__.py
org/model.py             Division, Team, Person, Repository, Project, Space, Sprint
org/traits.py            trait vectors, named persona regions, derivation helpers
org/identity.py          email / github login / atlassian account_id assignment
org/builder.py           Scenario → Org, deterministic from the seed
inspect.py               resolved-org and histogram reporting
```

`scenario/schema.py` must model every field documented in
`docs/design/simulation-environment.md` §4 — `scenario`, `organization`,
`identity`, `temporal`, `vocabulary`, `narratives`, `volume`. Use
`ConfigDict(extra="forbid")` on each model so a typo in a scenario file is an
error rather than a silently ignored key, and give every field a default so a
scenario can be minimal. This mirrors the `*Attributes` models in the
ActivitySignal schema, which also use `extra="forbid"`.

`org/identity.py` assigns, per person: one email, one GitHub login, one Atlassian
account id, and the `source`-specific external ids the consumer needs. The
`PROVIDER_MAPPINGS` table in `src/connectors/consumers/sinks/neo4j_sink.py` is the
authority on which attribute carries the external id per provider — `github` uses
`login`, `jira` and `confluence` use `account_id`. Fragmentation (§5 of the
environment doc) is applied here.

Determinism: derive a **separate random stream per purpose** from
`(seed, purpose, entity_key)` rather than threading one global `random.Random`
through generation. A single shared stream makes output depend on generation
order, so an unrelated change silently reshuffles everything.

`inspect` prints the resolved organization — divisions, teams with sizes, repo
and project and space counts, persona distribution, seniority mix, timezone
spread — and the **predicted** signal histogram per source and entity type.

Author `scenarios/acme-default.yaml` to the §2–§9 numbers of the environment doc,
and `scenarios/acme-small.yaml` as a structurally different, much smaller
organization (a single division, ~60 people, few repos, one project) whose only
purpose is to prove the generator is scenario-driven.

**Verify**: `docker compose run --rm simulation inspect --scenario acme-default`
is not available yet (no image); run it from the host instead:

```
PYTHONPATH=src python -m connectors.producers.simulator.main inspect --scenario acme-default
```

→ prints divisions, teams, headcount ≈ 500, and a histogram.

**Verify**: the same with `--scenario acme-small` → a structurally different
organization, headcount ≈ 60.

**Verify**: `mypy src/` exit 0, `pylint src --score=y` ≥ 10.0,
`flake8 src/connectors/producers/simulator/` exit 0.

**Gate**: report the `inspect` output for both scenarios. Confirm the
organization is the one the environment document describes before generating
anything.

---

### Step 2: Generation — entities, signals, and `dump`

Turn the org model into a corpus of `ActivitySignal` objects.

Add:

```
time/__init__.py
time/calendar.py         working days, holidays by region, sprint windows
time/profiles.py         timezone-aware work-hour profiles, session bursts
text/__init__.py
text/vocabulary.py       domain-aware template expansion
narratives/__init__.py
narratives/engine.py     apply arc effects to the base model over the window
generate/__init__.py
generate/corpus.py       orchestration → list[ActivitySignal], sorted by event_time
generate/github.py       Repository, Commit, PullRequest, Issue, Person, Team, File
generate/jira.py         Project, Initiative, Epic, Sprint, Issue, Person
generate/confluence.py   Space, Page, Blogpost, Person
dump.py                  corpus → JSONL
```

Requirements:

- Every emitted signal sets `ingestion_time=None` and `version="1.0"`.
- `source_config` per source: `https://github.com` for github, and a plausible
  Atlassian base URL for jira and confluence. `connector_url` is
  `{API_SERVER}/connectors/{source}`, matching `constants.py` in the real
  producers.
- `id` is the **raw** identifier, never a WBA canonical key. `RelationshipTarget`
  follows the same rule. The producer-development-guide's Phase 5 states this
  explicitly; the consumer applies `wba_format` itself.
- Only the relationship types in the table above, per source. Nothing else.
- `event_time` is timezone-aware UTC.
- Free-text fields truncated to 2000 characters, as the real producers do.
- The corpus is sorted by `event_time` **globally** before returning.
- `File` churn is Zipf-distributed over each repo's file tree.
- Cross-connector references (`REFERENCES`, and Jira keys embedded in commit
  messages and PR titles) resolve to issues that exist in the corpus, at the
  trait-driven density the environment doc specifies.

`dump` writes the corpus to JSONL without publishing.

The CLI must also gain the `--arcs <id,id>` / `--no-arcs` flags that
`docs/design/simulation-environment.md` §10 documents for `generate` and `dump`,
once the narrative engine exists.

Note for the scenario schema: Step 1 added defaulted organization fields beyond
§4's examples (`shared_repositories`, `archived_repositories`, `projects`,
`spaces`, `team_projects`, `team_space_rate`, `seniority_mix`,
`product_manager_ratio`, `epics_per_project`, `initiatives`) plus
`volume.files_touched_ratio`, `volume.github_issue_share`, and
`volume.blogposts_per_page`. Step 4c must document them in §4 so the contract
matches what the loader accepts.

**Verify**: `mypy src/`, `pylint src --score=y` ≥ 10.0,
`flake8 src/connectors/producers/simulator/`, `bandit` all clean.

**Verify**: dump a small corpus and check it is valid and internally consistent:

```
PYTHONPATH=src python -m connectors.producers.simulator.main dump \
  --scenario acme-small --out /tmp/sim.jsonl
```

Then confirm: every line parses as an `ActivitySignal`; every line has
`ingestion_time` null; the relationship types present are a subset of the table
above; and `event_time` is non-decreasing down the file.

**Gate**: report the entity-type and relationship-type histograms from the dumped
corpus, and a handful of sample signals. Confirm the shape is right before
publishing anything to the broker.

---

### Step 3: Publishing — `generate`

Add `publish.py`: a rate-limited publisher over `RabbitMQPublisher`, plus a
post-run DLQ check.

- Publish in corpus order (already sorted by `event_time`).
- `--rate` limits signals per second; default something that does not flood the
  broker.
- Report progress as it goes.
- `--dry-run` validates every signal against `ActivitySignal` and prints the
  histogram without connecting to RabbitMQ.
- After publishing, read `activity_signals_dlq` and **fail loudly** if any
  message landed there. A silently dropped signal is the failure mode this check
  exists to catch.

The simulator must not call `set_sync_cursor` or touch `producer_sync_state`.

**Verify**: `mypy src/`, `pylint src --score=y` ≥ 10.0,
`flake8 src/connectors/producers/simulator/`, `bandit` clean.

**Verify** (stack up): publish a small corpus end to end and confirm the consumer
drained it.

```
docker compose up -d
PYTHONPATH=src python -m connectors.producers.simulator.main generate \
  --scenario acme-small --rate 50
```

Then confirm `github_queue`, `jira_queue`, and `confluence_queue` are empty and
`activity_signals_dlq` is empty.

**Verify**: Neo4j contains canonical ids for the simulated entities:

```
MATCH (n) WHERE n.id STARTS WITH 'github::' OR n.id STARTS WITH 'jira::'
  OR n.id STARTS WITH 'confluence::'
RETURN count(n)
```

→ non-zero, and `MATCH (n) WHERE n.id =~ '^(github|jira|confluence)_[a-z]+_.*' RETURN count(n)`
→ **0** (no legacy-format ids).

**Gate**: report the queue depths, the DLQ depth, and the Neo4j node count. Confirm
the three sinks were written before running the full scenario.

---

### Step 4: Packaging, full-fidelity run, and docs

**4a — Docker and compose.**

`requirements.simulator.txt`: `pydantic`, `aio-pika`, `pyyaml`, plus whatever the
implementation actually imports — and nothing else. No `PyGithub`, no
`atlassian-python-api`, no `asyncpg`, no `requests`. Pin exact versions in the
style of the sibling requirements files.

`Dockerfile.simulator`: copy `Dockerfile.github-producer` and change only the
requirements file and the `CMD`. Keep `COPY src/connectors/ /app/connectors` and
`COPY src/common/ /app/common` so the package is picked up, and keep the non-root
user.

`docker-compose.yml`: add a `simulation` service modelled on `github-producer` —
`env_file: .env`, `PYTHONPATH: /app`, `RABBITMQ_URL`, `API_SERVER:
http://api:8000/`, `LOG_DIR`, the `logs/simulation` volume, `depends_on:
rabbitmq`, `restart: "no"`. Set `API_SERVER` explicitly, as every other connector
service in the file does (`github-producer` at `docker-compose.yml:311`, and the
jira, confluence, and signal-consumer services likewise); the simulator reads it
to build `connector_url`, and without it the host-relative default
(`http://localhost:8000`) is wrong inside a container. It does **not** need
`DATABASE_URL` or any `KEYCLOAK_*` variable.

**Verify**: `docker compose config -q` exit 0.

**Verify**: `docker compose run --rm simulation inspect --scenario acme-default`
→ the same output as the host run in Step 1.

**4b — Full-fidelity run.**

Run the default scenario at full fidelity and confirm the graph is populated
across all three connectors and the documented analytics are non-empty.

**Verify**: after the run, confirm each of these returns a non-zero count:

```
MATCH (n) RETURN count(n)
MATCH ()-[r]->() RETURN count(r)
MATCH (p:Person) RETURN count(p)
MATCH (i:IdentityMapping)-[:MAPS_TO]->(p:Person) RETURN count(*)
MATCH (r:Repository) RETURN count(r)
MATCH (c:Commit) RETURN count(c)
MATCH (pr:PullRequest) RETURN count(pr)
MATCH (i:Issue) RETURN count(i)
MATCH (p:Page) RETURN count(p)
MATCH (s:Sprint) RETURN count(s)
```

**Verify**: the collaboration network's layers produce pairs. Query the API with
every layer enabled and confirm the response contains edges:

```
curl -sk -H "Authorization: Bearer $TOKEN" \
  "https://localhost/api/v1/graph/collaboration-network" | head -c 400
```

→ non-empty `elements`. If the request needs a token, use the same route the UI
uses; do not add an unauthenticated path.

**Verify**: the Elasticsearch indexes are populated:

```
curl -s "http://localhost:9200/_cat/indices?v" | grep -E "github_|jira_|confluence_"
```

→ non-zero document counts across the managed indexes.

**Verify**: the activity timeline has rows spanning the window:

```
docker compose exec -T postgres psql -U postgres -d postgres \
  -c "SELECT min(event_time), max(event_time), count(*) FROM activity_events;"
```

→ a span of roughly six months and a non-trivial count.

**Verify**: `MATCH ()-[:BRANCH_OF]->() RETURN count(*)` → **0**. This is expected
and correct; see "Relationship coverage" above.

**4c — Documentation.**

Add the simulator to `CLAUDE.md`: a row in the commands table for
`docker compose run --rm simulation ...`, and a row in the reference-documents
table pointing at `docs/design/simulation-environment.md`. Also add a line to the
"Docker Compose services" table for the `simulation` service.

Correct `docs/design/simulation-environment.md` if the implementation proved any
documented number or detail wrong. Known at Step 1: §2's "~45 team spaces" and
§9's "Space ~33 = 25 team + 8 cross-cutting" contradict each other (the build
follows §9); §9's "~650 sprints, ~13 per project" is inconsistent with 57
projects; and §4 does not yet list the scenario fields noted in Step 2. — the document describes the environment as
built, so it must not drift from reality. Do **not** add plan references or
`file:line` citations to it.

**Verify**: `mypy src/`, `pylint src --score=y` ≥ 10.0,
`flake8 src/connectors/producers/simulator/`, `bandit` clean,
`pytest -m unit tests -q` 0 failed.

**Gate**: report the full verification table from 4b and the diff summary.
Confirm nothing outside the in-scope list was modified.

## Test plan

New modules under `tests/`, all `pytestmark = pytest.mark.unit`. Test
**invariants and seams**, not statistics — distributional assertions on 150k
signals are slow and brittle.

`tests/test_simulation_generate.py`:

- Every signal in a generated corpus validates as `ActivitySignal`, and
  `ingestion_time` is `None` on all of them.
- Only the permitted relationship types appear, per source. Assert against an
  explicit expected set, not a subset check against the schema's
  `SUPPORTED_RELATIONSHIP_TYPES` — the schema is permissive and would not catch
  the simulator inventing an edge type.
- `BRANCH_OF` never appears. This is the specific gap the simulator must
  reproduce.
- No signal has `Branch` as its `entity_type`.
- The corpus is sorted by `event_time`.
- **Referential integrity**: every `RelationshipTarget` with a known `source` and
  `entity_type` resolves to an entity that exists in the corpus. Stubs are
  permitted only for `Branch`.
- Determinism: two generations from the same seed produce identical corpora;
  changing the seed changes them.
- Scenario-driven: `acme-small` produces a structurally different organization
  from `acme-default` — different division count, headcount, and repo count.
  This is the test that catches accidental hardcoding to the default.

`tests/test_simulation_scenario.py`:

- Every field in `docs/design/simulation-environment.md` §4 is present in the
  schema, and an unknown key is rejected (`extra="forbid"`).
- Both shipped scenario files load and validate.
- `scale` and `window.months` change the predicted histogram in the expected
  direction.

`tests/test_simulation_histogram.py`:

- A golden-file test on the `inspect` histogram for `acme-default` at a fixed
  seed and a **pinned window** (so absolute dates do not enter the golden file).
  This is the cheap drift detector: it fails when a scenario edit unintentionally
  changes volume.

**Non-vacuousness.** For the `BRANCH_OF` and relationship-type tests, confirm they
actually fail when violated: temporarily emit one `BRANCH_OF` relationship,
observe the failure, revert. A test that passes whether or not the code is correct
is worthless.

## Done criteria

- [ ] `mypy src/` exits 0; `pylint src --score=y` ≥ 10.0;
      `flake8 src/connectors/producers/simulator/` exits 0
- [ ] `bandit -c .bandit.yml -r src/ -lll` exits 0
- [ ] `pytest -m unit tests -q` exits 0 with 0 failed and passed count ≥ Step 0 baseline
- [ ] The new simulator tests fail if `BRANCH_OF` is emitted (non-vacuousness confirmed)
- [ ] `docker compose config -q` exits 0; the `simulation` service runs `inspect`
- [ ] A full-fidelity `acme-default` run populates Neo4j, Elasticsearch, and the
      Postgres timeline, with the counts reported
- [ ] `MATCH ()-[:BRANCH_OF]->() RETURN count(*)` returns 0
- [ ] No legacy-format node ids (`github_*`, `jira_*`, `confluence_*`) in Neo4j
- [ ] `activity_signals_dlq` is empty after the run
- [ ] `CLAUDE.md` documents the simulator command and the environment doc
- [ ] No file outside the in-scope list modified
- [ ] `plans/README.md` status row updated

## STOP conditions

Stop and report if:

- `ActivitySignal`, `SUPPORTED_ENTITY_TYPES`, `SUPPORTED_RELATIONSHIP_TYPES`, or
  the `PROVIDER_MAPPINGS` external-id attributes do not match the excerpts above —
  the schema or sink drifted.
- Any change to `src/common/activity_signal/models.py` seems necessary. The
  simulator conforms to the schema; it does not extend it.
- The consumer rejects signals into the DLQ for a reason that is not a simulator
  bug. That is a finding about the pipeline — record the DLQ message and stop
  rather than working around it in the simulator.
- The collaboration network returns no edges after a full-fidelity run, despite
  the graph containing the required entity and relationship types. That means a
  layer's Cypher does not match what the producers emit, which is a finding worth
  reporting rather than a reason to change the simulator.
- Publishing the full corpus cannot complete in a reasonable time (hours) without
  the broker backing up unboundedly. Report the observed rate and queue depth.
- The full-fidelity run's node counts differ from the environment document's §9
  table by more than roughly 25%. Either the document or the generator is wrong;
  report which and stop.

## Maintenance notes

- **The invariant this protects:** the simulator is a producer and nothing more.
  It emits `ActivitySignal` events to the exchange and never writes to a sink, a
  config table, or a sync cursor. Any change that has it reaching past the broker
  is a design regression — it would stop being a testbed for the real pipeline.
- **A reviewer should scrutinize:** that the relationship-type sets match the real
  producers exactly (including the `BRANCH_OF` absence), that `ingestion_time` is
  never set, and that determinism comes from derived per-purpose streams rather
  than a shared global RNG.
- **Duplication with the real producers is intentional.** The simulator does not
  import `connectors.producers.github.*`. Those modules fetch from vendor APIs and
  change with those APIs; coupling the simulator to them would make every producer
  refactor a simulator risk. Shared code belongs in `common/` only if it is
  genuinely shared.
- **If a future producer starts emitting `BRANCH_OF`**, the simulator should follow
  — and the seven catalog queries that are currently broken will start returning
  data. The `BRANCH_OF` test is where that change should be noticed.
- **Deferred:** a `verify` subcommand that queries the live sinks and asserts
  outcomes automatically. Deliberately not built; the full-fidelity run's manual
  verification queries are the substitute.

## Execution record

### Step 1 — 2026-12-03

Baseline at `a9a92b64`: `pytest -m unit tests -q` 2923 passed, 2 skipped;
`pylint src --score=y` 10.00/10; drift check against `1ae9b79d` empty.

New package `src/connectors/producers/simulator/` (14 files: CLI, constants,
scenario schema/loader, org model/traits/identity/builder, inspect, two
scenarios). Nothing outside the in-scope list was modified.

Evidence:

- `inspect --scenario acme-default` → exit 0. 7 divisions, 45 teams, 532 people
  (3 bots), 110 repositories, 57 projects, 33 spaces, 585 sprints; predicted
  252,267 signals (github 209,942 / jira 31,077 / confluence 11,248).
- `inspect --scenario acme-small` → exit 0. 1 division, 6 teams, 63 people,
  12 repositories, 1 project, 1 space, 6 sprints; 13,254 signals.
- `mypy src/` → no issues in 360 files. `pylint src` → 10.00/10.
  `flake8 src/connectors/producers/simulator/` → exit 0.
- `pytest -m unit tests -q` → 2923 passed, 2 skipped (equal to baseline).
- Two `inspect` runs at the same seed are byte-identical; a different seed
  changes names and ids. All randomness is `derive_rng(seed, purpose, key)`.

Known deviations carried forward: the scenario schema gained defaulted fields
beyond §4 (see Step 2); the environment document's §2/§9 space and sprint
numbers disagree with each other (see Step 4c); the repo's headcount is 532
against §9's ~510 (+4.3%, inside the 25% tolerance). Sprints render relative
to `start`/`end` through `date.today()`, so the working-day and sprint counts
shift with the run date unless the window is pinned.

### Step 2 — 2026-12-03

Added `time/`, `text/`, `narratives/`, `generate/` (context, github, jira,
confluence, corpus), `dump.py`, and a working `dump` CLI with `--arcs` /
`--no-arcs`. Added the three test modules from the Test plan (15 tests).

Evidence (acme-small, window pinned 2026-01-01 → 2026-06-30):

- Dump: 64,739 signals, every line re-parses as `ActivitySignal`, 0 non-null
  `ingestion_time`, 0 out-of-order `event_time`, relationship types exactly the
  17 github / 10 jira / 8 confluence sets, 0 missing non-Branch targets, 0 WBA
  ids, 0 `Branch` entities.
- Determinism: two dumps byte-identical; `--seed 78` differs.
- `inspect` now predicts signal counts: acme-default pinned total 621,648
  (github 575,361 / jira 30,182 / confluence 16,105) — structural entities
  match the dump exactly and File/Page/Blogpost within 0.1%.
- `mypy src/` clean; `pylint src` 10.00/10; scoped `flake8` clean; `bandit`
  clean; `pytest -m unit tests -q` 2938 passed, 2 skipped.

Defects found in review and fixed: Jira `COMMENTED_ON` / `MENTIONS` were
unreachable (every candidate was in the excluded actor set) — now drawn from the
wider team/org pool and non-zero. `inspect` under-predicted File signals ~19x
(and Page/Blogpost by the version factor) because it counted entities rather
than signals.

Accepted deviations, for the record:
- Jira emits a `Team` entity signal per team so every `TEAM` edge target
  resolves; the real Jira producer emits only the edges. GitHub already emits
  Team signals, so the two merge on the team id.
- `signal_id` is a deterministic UUID5 over the signal contents so same-seed
  corpora are byte-identical; real producers leave the random default.
- The roster is fixed for the whole window. The hiring-wave and attrition arcs
  are expressed as volume multipliers (1.075 and 0.953, preserving the previous
  40/532 and 25/532 activity deltas) and the `add_headcount` knob was removed
  from the schema and engine. §6's "40 engineers join / 25 stop contributing"
  wording must be corrected at 4c to describe activity ramps over a fixed
  roster; tenure and onboarding analytics stay flat within a run.
- Confluence page version counts are a deterministic 6/3/1 pattern rather than
  random, so the predicted histogram is stable at small entity counts.

### Step 3 — 2026-12-03 — BLOCKED on pipeline defects

`publish.py` and the `generate` subcommand are implemented (`--rate`, progress,
`--dry-run`, post-publish DLQ check, queue drain wait). Dry-run validates all
33,325 acme-small signals. A live run was started at 50/s and stopped after
3,061 signals when the per-run DLQ check condition was met.

Two consumer-side defects were hit, both reproduced independently:

1. **Person email uniqueness race.** The consumer runs one task per queue
   concurrently (`asyncio.gather` in `connectors/consumers/main.py`). Two queue
   tasks can both MERGE the same person by id and SET the same
   `Person.email`, which the `person_email` UNIQUE constraint rejects. DLQ:
   20 messages = 2 pre-existing test payloads + 9 `jira.Person` + 9
   `confluence.Person`, each with `ConstraintValidationFailed ... already exists
   with label 'Person' and property 'email'`.
2. **Repository `created_at` never written.** `merge_repository` executes
   `r.created_at = date($created_at)`, but the real GitHub producer passes the
   API's full ISO datetime. Neo4j raises `22007 Text cannot be parsed to a
   Date`. The Neo4j driver logs the failure at session close and the consumer
   still acks the signal, so this is silent data loss, not a DLQ event:
   306 of 317 Repository nodes have `created_at`; the 11 without are from the
   simulated run, and the consumer logged `Upserted ... entity_type=Repository`
   for each one immediately after the error.

Per the plan's STOP condition, neither was worked around in the simulator: the
simulator's Repository `created_at` mirrors the real producer.

Fix plans: `plans/069-person-merge-race.md` and
`plans/070-neo4j-write-errors.md`. Step 3 resumes once both land.

Observed at stop: `github_queue 0`, `jira_queue 0`, `confluence_queue 0`,
`activity_signals_dlq 20`. Partial run wrote ~3,043 activity-timeline rows,
~3,000 Neo4j signals, and Elasticsearch documents across the managed indexes.

### Step 3 — resumed 2026-12-04 — COMPLETE

After plans 069 and 070 landed, Step 3 was re-run on the **sim stack**
(`docker compose -f docker-compose.yml -f docker-compose.sim.yml up -d --build`);
the primary stack was stopped without `-v`. The consumer image was verified to
contain the fixes before publishing (`grep -c "_execute"` → 22;
`grep -c "substring($created_at, 0, 10)"` → 1).

Evidence, all re-checked by the reviewer:

- 33,325 signals published; `github_queue`, `jira_queue`, `confluence_queue` all
  0; `activity_signals_dlq` 0 → 0; zero `[ERROR]` lines in the consumer log.
- Neo4j: 16,308 canonical nodes; 0 legacy-format ids; 12 of 12 Repositories have
  `created_at` (the 070 fix working end to end).
- Elasticsearch: 18 managed indexes, 13,705 documents.
- Postgres `activity_events`: 33,325 rows spanning the three-month window.
- Gates: mypy clean, pylint 10.00/10, scoped flake8 clean, bandit clean,
  `pytest -m unit tests -q` 2946 passed / 2 skipped.

Two defects in Step 3's own code were found and fixed during the run:

- `publish.py` `queue_depths` leaked one AMQP channel per poll, exhausting the
  broker's 256-channel limit after ~21 minutes and crashing the publisher after
  it had already published everything. Fixed by closing the channel in a
  `finally` (and the connection only when it owns it). The DLQ check therefore
  did not execute on this run; it was verified manually instead. Step 4's run
  exercises the publisher's own drain/DLQ report for the first time.

**Step 4 feasibility (measured, not estimated).** The consumer sustains
~11–12 upserts/s (671 in 60 s, 1,271 in 120 s), so acme-small's 33,325 signals
took ~50 minutes to drain — past the publisher's 30-minute drain timeout. At that
rate the acme-default corpus (~622k signals) would take on the order of 15 hours.
`docs/design/simulation-environment.md` §9's "tens of minutes" is wrong at this
throughput and must be corrected in 4c, or the consumer's throughput addressed.

### Step 4a + 4c — 2026-12-05 — COMPLETE (4b deferred)

Packaging: `requirements.simulator.txt` (aio-pika, pydantic, pyyaml, requests —
`requests` because `common/logger.py` imports it), `Dockerfile.simulator`, and
the `simulation` compose service. Verified by the reviewer:
`docker compose config -q` and the sim-stack variant both exit 0, and
`docker compose -f docker-compose.yml -f docker-compose.sim.yml run --rm --no-deps
simulation inspect --scenario acme-small` produces the expected org report.

The Dockerfile needs `ENTRYPOINT ["python", "-m", "connectors.producers.simulator.main"]`
with a default `CMD`: a bare `CMD` is replaced by `docker compose run`'s
arguments rather than appended to, which made `run ... inspect` fail with
`exec: "inspect": executable file not found in $PATH`.

Documentation: `CLAUDE.md` gained the commands row, the services-table row, and
the reference-documents row. `docs/design/simulation-environment.md` was
corrected on five points — the §2/§9 space contradiction, the §9 sprint count,
§6's joiners/leavers wording (now volume multipliers over a fixed roster, with
the §11 promise table aligned), the §4 scenario-key tables, and §9's throughput
figure (~11–12 signals/s, ~15 hours for acme-default). Reviewer checked the
edits contain no plan references, no `file:line` citations, and no
meta-explanations.

`src/connectors/producers/simulator/README.md` (60 lines) documents what the
simulator is, the sim-stack up/down commands with the shared-port and `down -v`
warnings, the three subcommands plus the host-side invocation, the two scenarios
with a pointer to §4, and the throughput reality. Its link to the design document
resolves.

Gates: mypy clean, pylint 10.00/10, scoped flake8 clean, bandit clean,
`pytest -m unit tests -q` 2946 passed / 2 skipped.

### Step 4b — DEFERRED

The full-fidelity acme-default run was not executed. The measured consumer
throughput (~11–12 signals/s) puts the ~636k-signal corpus at roughly 15 hours
at one replica, which is the plan's own "unreasonable time" STOP condition. The
primary-stack `docker compose run` verification for 4a could not be exercised
because the two stacks share host ports and only the sim stack is up; the
sim-stack `run` was verified instead.

Remaining done-criteria not met: the full-fidelity run's sink counts, the
collaboration-network edge check, and the §9 node-count comparison.

Follow-up: the `simulation` service was a plain service, so every `docker compose
up -d` started it, ran its default `inspect`, and left a dead container. It now
carries `profiles: ["simulation"]`, so `up` skips it while
`docker compose run --rm simulation ...` is unaffected (verified: `up` output and
`ps -a` no longer list it; `run ... inspect` still exits 0). The README notes the
profile. `restart: "no"` plus a default `inspect` command means it can never
publish on its own.

Follow-up: the simulator README gained a "Re-running and resetting" section —
re-runs merge rather than truncate (Neo4j by id with last-writer-wins
properties, Elasticsearch by canonical id, timeline deduped on
`(source, entity_type, entity_id, event_time, content_hash)`); an identical
re-run is only idempotent with a pinned window, because an unpinned one shifts
with the run date; a second scenario or seed blends into the first because
entity ids are structural; and the reset path is `down -v` with both `-f` flags.
It also records that `scripts/clear_all_data.sh` cannot reset the simulation
stack: its PostgreSQL step is hardwired to the base compose file and stops
partway under `set -euo pipefail` after wiping Neo4j over the host port.

Follow-up: `generate` looked hung on acme-default. Corpus generation is silent
and takes ~93 s, and publish progress printed every `len(signals) // 20` signals
(31,073 for the default corpus), so the first line arrived about five minutes
in — and `emit` did not flush, so piped output could lag further. `emit` now
flushes, both `generate` and `dump` announce the generation phase and print its
duration, and publish progress is time-based (every ~2 s) with a lead line
naming the total and rate. A stubbed-clock unit test in
`tests/test_simulation_publish.py` covers the publish path.
