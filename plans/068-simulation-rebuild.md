# Plan 068: Rebuild the simulation as a first-class ActivitySignal producer

> **Executor instructions**: Follow this plan step by step. Run every
> verification command and confirm the expected result before moving to the
> next step. If anything in the "STOP conditions" section occurs, stop and
> report — do not improvise. When done, update the status row for this plan
> in `plans/README.md`.
>
> **Drift check (run first)**: `git diff --stat 472101d5..HEAD -- src/connectors/ src/common/activity_signal/ docker-compose.yml scripts/ tests/`
> If any in-scope file changed since this plan was written, compare the
> "Current state" excerpts against the live code before proceeding; on a
> mismatch, treat it as a STOP condition.

## Status

- **Priority**: P2
- **Effort**: XL
- **Risk**: MEDIUM
- **Depends on**: none
- **Category**: feature / developer tooling
- **Planned at**: commit `472101d5`, 2026-12-01

## Why this matters

The repository has no way to produce a realistic, connected body of organizational
activity. The analytics pages, the collaboration network, the search indexes, the
activity timeline, and the AI agent all need a populated graph to be exercised,
and today the only way to get one is to point real connectors at a real GitHub,
Jira, and Confluence instance — which requires credentials, produces whatever the
instance happens to contain, and cannot be shaped to test a specific analytical
question.

The previous approach (`simulation_deprecated/`) generated JSON and wrote it
straight into Neo4j layer by layer. It is being replaced because it bypassed the
entire pipeline: it never touched RabbitMQ, never wrote Elasticsearch, never wrote
the activity timeline, and so never exercised any of the code that actually runs
in production. Its generators were also unseeded in the later layers, so its
output was not reproducible, and it had no tests.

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

### The consumer's ordering rule

```python
# src/connectors/consumers/sinks/neo4j_sink.py — _sync_timestamp docstring
event_time > _last_event_time  → apply property updates
event_time ≤ _last_event_time  → skip property updates (relationships still merged)
```

So a corpus published out of chronological order leaves entities with **stale
properties**. The corpus must therefore be sorted by `event_time` before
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
| Style | `flake8` | exit 0 |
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
- `scripts/clear_all_data.sh` — remove its dependency on the simulation directory
- `scripts/wipe_neo4j.py` — new, owning the Neo4j wipe
- `docs/design/simulation-environment.md` — already written; correct it if the
  implementation proves a documented detail wrong
- `CLAUDE.md` — add the environment doc to the reference-documents table and the
  simulator to the commands table
- `simulation_deprecated/` — delete (Step 4)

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

**Verify**: `mypy src/` exit 0, `pylint src --score=y` ≥ 10.0, `flake8` exit 0.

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

**Verify**: `mypy src/`, `pylint src --score=y` ≥ 10.0, `flake8`, `bandit` all clean.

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

**Verify**: `mypy src/`, `pylint src --score=y` ≥ 10.0, `flake8`, `bandit` clean.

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

### Step 4: Packaging, full-fidelity run, docs, and cleanup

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
`env_file: .env`, `PYTHONPATH: /app`, `RABBITMQ_URL`, `LOG_DIR`, the `logs/simulation`
volume, `depends_on: rabbitmq`, `restart: "no"`. It does **not** need
`DATABASE_URL`, `API_SERVER`, or any `KEYCLOAK_*` variable.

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

**4c — Fix the reset script.**

`scripts/clear_all_data.sh` currently runs `cd "$PROJECT_ROOT/simulation/layer1"`
and `python3 reset_db.py`. That path no longer exists, so the script fails today.
Move the Neo4j wipe into `scripts/wipe_neo4j.py` (owned by `scripts/`, following
the style of `scripts/clear_es_data.py`), and have `clear_all_data.sh` call it.
The script must no longer reference any simulation directory.

Keep the wipe's existing semantics: `CALL apoc.periodic.iterate` over
`MATCH (n) RETURN n` / `DETACH DELETE n` in batches, and a typed `DELETE`
confirmation before acting.

**Verify**: `bash -n scripts/clear_all_data.sh` exit 0, and
`grep -n "simulation" scripts/clear_all_data.sh` → no matches.

**Verify** (stack up, and only if you are willing to lose the graph): run
`scripts/clear_all_data.sh`, confirm Neo4j node count is 0 and the Postgres
activity tables are empty.

**4d — Delete the old simulation.**

Delete `simulation_deprecated/` entirely. Git history preserves it.

**Verify**: `git status --porcelain simulation_deprecated` shows the directory
gone, and `grep -rn "simulation_deprecated" --include="*.py" --include="*.md"
--include="*.sh" --include="*.yml" .` returns no matches outside `.git/`.

**4e — Documentation.**

Add the simulator to `CLAUDE.md`: a row in the commands table for
`docker compose run --rm simulation ...`, and a row in the reference-documents
table pointing at `docs/design/simulation-environment.md`. Also add a line to the
"Docker Compose services" table for the `simulation` service.

Correct `docs/design/simulation-environment.md` if the implementation proved any
documented number or detail wrong — the document describes the environment as
built, so it must not drift from reality. Do **not** add plan references or
`file:line` citations to it.

**Verify**: `mypy src/`, `pylint src --score=y` ≥ 10.0, `flake8`, `bandit` clean,
`pytest -m unit tests -q` 0 failed.

**Gate**: report the full verification table from 4b, the reset-script checks from
4c, and the diff summary. Confirm nothing outside the in-scope list was modified.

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

- [ ] `mypy src/` exits 0; `pylint src --score=y` ≥ 10.0; `flake8` exits 0
- [ ] `bandit -c .bandit.yml -r src/ -lll` exits 0
- [ ] `pytest -m unit tests -q` exits 0 with 0 failed and passed count ≥ Step 0 baseline
- [ ] The new simulator tests fail if `BRANCH_OF` is emitted (non-vacuousness confirmed)
- [ ] `docker compose config -q` exits 0; the `simulation` service runs `inspect`
- [ ] A full-fidelity `acme-default` run populates Neo4j, Elasticsearch, and the
      Postgres timeline, with the counts reported
- [ ] `MATCH ()-[:BRANCH_OF]->() RETURN count(*)` returns 0
- [ ] No legacy-format node ids (`github_*`, `jira_*`, `confluence_*`) in Neo4j
- [ ] `activity_signals_dlq` is empty after the run
- [ ] `scripts/clear_all_data.sh` no longer references any simulation directory
- [ ] `simulation_deprecated/` is deleted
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
- `scripts/clear_all_data.sh` cannot be made independent of the simulation
  directory without changing its existing behaviour.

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
