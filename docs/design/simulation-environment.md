# Simulation Environment

**Audience:** anyone who needs synthetic organizational activity in the graph — to
demo the analytics, exercise the AI agent, load-test the pipeline, or study how a
particular organizational shape renders.

This document defines the simulated environment: what organization is being
simulated, how its people behave, what the scenario file controls, and what to
expect in the graph once it has run. It is the reference for *playing with* the
data. The mechanics of the simulator's own code are not described here.

---

## 1. What the simulator is

The simulator is a **producer**. It generates `ActivitySignal` events for GitHub,
Jira, and Confluence and publishes them to the `activity_signals` topic exchange
with the same routing keys the real producers use (`github.<EntityType>`,
`jira.<EntityType>`, `confluence.<EntityType>`).

Everything downstream is the real pipeline, unmodified:

```
simulator  →  activity_signals exchange
                    ↓
              signal-consumer
                    ├→ Neo4j          (graph)
                    ├→ Elasticsearch  (search indexes)
                    └→ Postgres       (activity timeline)
```

The consumer stamps `ingestion_time` on receipt, so a simulated signal is
indistinguishable from a fetched one at every sink. Nothing in the app knows the
data is synthetic.

**What the simulator does not do.** It does not write to Neo4j, Elasticsearch, or
Postgres directly, and it does not register connector configurations or touch the
scheduler. The Connectors page stays empty and no scheduled scan ever runs,
because no real connector ran. That is deliberate: the simulator exercises the
signal path, not the connector-management path.

### Relationship coverage

The simulator emits **exactly** the relationship types the real producers emit —
no more. This matters, because the real producers have gaps, and a simulator that
papered over them would hide real defects.

The most significant gap: **no producer emits `BRANCH_OF`.** `Branch` nodes are
created only as stubs, via `Commit-[:PART_OF]->Branch` and
`PullRequest-[:TARGETS|FROM]->Branch`, and they are never linked to their
`Repository`. Seven catalog queries traverse `:BRANCH_OF`, including
`github/commits_per_repository`, `github/pr_velocity_by_repository`,
`github/long_lived_open_prs`, and `cross_domain/epic_to_repository_traceability`.
Those queries return nothing against both simulated *and* real connector data.

This is a property of the pipeline, not of the simulation. Treat an empty result
from a `:BRANCH_OF` query as a finding about the application, not about the data.

---

## 2. The organization

The default scenario is **ACME**, a mid-size engineering organization of
**500 engineers** observed over **6 months**.

### Shape

```
ACME
├── 6 divisions
│   └── 6–9 teams each        (≈45 teams total, 8–15 people each)
│       ├── 1–3 repositories
│       └── 1 Jira project
├── ~15 shared platform repositories (many teams contribute)
├── ~25 team Confluence spaces (a fraction of teams, set by `team_space_rate`)
├── ~8 cross-cutting Confluence spaces
└── ~10 cross-team initiatives
```

| Division | Focus | Teams | Engineers |
|---|---|---|---|
| Platform | infrastructure, deployment, developer tooling | 8 | ~95 |
| Product | customer-facing application surfaces | 9 | ~105 |
| Data | pipelines, warehousing, analytics | 7 | ~80 |
| Mobile | iOS and Android clients | 6 | ~65 |
| Infrastructure | networking, reliability, observability | 6 | ~60 |
| Developer Experience | CI/CD, testing, internal platforms | 6 | ~60 |
| *(cross-division)* | shared services, architecture, security | 3 | ~35 |

### People

Every person has:

- **a division, a team, and a manager** — the reporting structure
- **a seniority** — Junior, Mid, Senior, Staff, Principal, or Engineering Manager
- **a tenure** — derived from seniority; Staff and Principal average 4–7 years,
  Juniors 3–12 months
- **an identity set** — a GitHub login, a Jira account id, a Confluence account
  id, and an email
- **a trait vector** — see §3

The seniority mix is roughly 15% Junior, 40% Mid, 28% Senior, 10% Staff, 5%
Principal, plus Engineering Managers (~1 per team) and Product Managers (~1 per
2–3 teams).

### Repositories

~120 repositories: mostly one per team, plus ~15 **shared platform repositories**
that many teams contribute to, plus a handful of **archived/legacy** repositories
whose activity declines to zero partway through the window.

Each repository has a stable file tree — realistically structured by language
(`src/`, `tests/`, `docs/`, config files) — of roughly 100–500 files. Commits
touch a **Zipf-distributed** subset: a small number of hotspot files absorb most
of the churn while most files rarely change. Hotspots are what make
`shared_file_commits` find genuine collaborators instead of random pairs.

### Jira

A mixed project taxonomy, mirroring how real instances drift:

- **~45 team projects**, one per team, each with its own 2-week sprint cadence
- **~10 cross-cutting projects** for work that spans teams (architecture,
  security, technical debt)
- **one service-management project** for incidents and requests
- **one bug-tracking project** for defects filed outside a team's own work

Sprints are **per-project**, so `sprint_coworkers` produces team-scale pairs
rather than pairing people across the whole organization.

Work-item hierarchy: `Project → Initiative → Epic → Issue`, with roughly 10
initiatives spanning multiple projects, ~300 epics, and ~30k issues. Issue type
mix is Story 55%, Task 20%, Bug 20%, Spike 5%. Issues carry story points, labels,
components, assignees, reporters, and a real status workflow (To Do → In Progress
→ In Review → Done, plus Blocked).

### Confluence

~25 **team spaces** plus ~8 **cross-cutting spaces**: Architecture, RFCs,
Incident Postmortems, Onboarding, Engineering Handbook, Product Specs, Runbooks,
Meeting Notes. A team space is created for a fraction of teams, controlled by
`organization.team_space_rate`; at the default rate that is 25 team spaces across
45 teams, not one space per team.

Pages form real trees via `CHILD_OF`, accumulate versions (so `MODIFIED` fires
repeatedly on long-lived pages), and attract comments with `@`-mentions.
Blogposts carry release notes and organization announcements.

The cross-cutting spaces are the point: they are where people from different teams
genuinely co-author, and they supply most of the **bridging edges** that community
detection needs in order to find anything other than the org chart.

---

## 3. Behavior: trait vectors

People are not assigned a persona label. Each person gets a **trait vector**, and
all of their behavior is derived from those traits through a seeded random
stream. The named personas below are *regions of trait space*, useful for
describing a scenario and for predicting what the analytics will show — they are
not a separate mechanism.

| Trait | Controls |
|---|---|
| `activity_rate` | commits, issues, pages produced per working day |
| `review_propensity` | likelihood of reviewing others' PRs and issues |
| `comment_propensity` | likelihood of commenting on issues, PRs, and pages |
| `doc_propensity` | likelihood of creating and editing Confluence content |
| `ticket_discipline` | likelihood a commit or PR carries a Jira key |
| `work_profile` | distribution of activity across the day |
| `timezone` | the zone their work hours are expressed in |
| `specialty` | which vocabulary domain their text is drawn from |
| `tenure` | how long they have been at ACME |

Because traits are per-person and stable, a person behaves **consistently across
all three connectors**: someone who reviews heavily on GitHub also comments
heavily in Jira and edits pages in Confluence. That consistency is what makes
cross-connector analytics tell a coherent story about a person rather than
producing three unrelated profiles.

The resulting distribution is deliberately unequal — a small number of people
account for a disproportionate share of output, as in real organizations.

### Named regions

| Persona | Trait region |
|---|---|
| 10x engineer | very high `activity_rate`, high `review_propensity` |
| Steady contributor | mid everything |
| Quiet senior | low `activity_rate`, high `review_propensity` — reviews more than writes |
| Junior ramping up | low activity, rising over tenure, high bug-filing |
| Manager | very low `activity_rate`, high `review_propensity`, high `comment_propensity` |
| Product manager | low commits, high Jira activity, high doc activity |
| Doc champion | high `doc_propensity`, low commits |
| Reviewer only | near-zero `activity_rate`, high `review_propensity` |
| Lone wolf | high activity, very low `review_propensity`, rarely comments |

---

## 4. The scenario file

Everything in this document is data. The scenario file is a YAML document; the
generator is generic and reads it. **Extending the environment means editing the
scenario file, not the generator.**

The default scenario is `acme-default`. A second, deliberately contrasting
scenario ships alongside it.

### Top-level structure

```yaml
scenario:
  id: acme-default
  name: "ACME Engineering — steady state, 6 months"
  description: >
    A mid-size product organization with a platform migration in flight,
    a hiring wave, and a release crunch. The reference scenario.
  seed: 20260101          # every random decision derives from this
  scale: 1.0              # multiplies headcount, repos, and volume
  window:
    months: 6
    start: null           # null = relative to now; or an ISO date
    end: null             # null = now
```

| Field | Meaning |
|---|---|
| `seed` | The single source of randomness. Same seed + same scenario + same window → same organization and same relative activity pattern. |
| `scale` | A multiplier applied to headcount, repository count, project count, and expected volume. `0.1` produces a ten-person-org-sized corpus for fast iteration. |
| `window.months` | Length of the observation window. |
| `window.start` / `window.end` | Pin the window to absolute dates. Left null, the window is `[now − months, now]`, which keeps the data fresh for the UI's date filters. Pinning them makes the corpus byte-reproducible. |

> **Reproducibility.** With `start`/`end` unset, the *structure* is reproducible
> (same seed → same org, same entity ids, same relative pattern) but absolute
> timestamps shift with the run date. Pin the window to reproduce a corpus
> exactly.

### `organization`

```yaml
organization:
  name: ACME
  email_domain: acme.com
  divisions:
    - id: platform
      name: Platform
      focus: "infrastructure, deployment, developer tooling"
      team_count: 8
      team_size: [8, 15]
      repos_per_team: [1, 3]
      vocabulary: platform        # which vocabulary domain this division draws from
    # ...
  # Explicit declarations override the generated roster. Use these for teams
  # that a narrative arc refers to by name.
  teams:
    - id: platform-runtime
      division: platform
      name: "Runtime Platform"
      size: 12
      repos: [acme/runtime-core, acme/scheduler]
```

Divisions declare a **roster specification** (`team_count`, `team_size`,
`repos_per_team`, `vocabulary`) from which teams are generated, and may
additionally declare **explicit teams** that override the generated ones.
Explicit declarations exist so that a narrative arc can refer to a specific team
by name and have it exist.

The remaining `organization` keys are optional and default to ACME's values:

| Key | Meaning |
|---|---|
| `shared_repositories` | Platform repositories many teams contribute to; each entry has `full_name`, `language`, and `teams` |
| `archived_repositories` | Legacy repositories whose activity declines to zero partway through the window |
| `projects` | Explicit Jira projects, each with `key`, `name`, and `kind` (`cross_cutting`, `service_management`, `bug_tracking`) |
| `spaces` | Explicit cross-cutting Confluence spaces, each with `key`, `name`, and `kind` |
| `team_projects` | Generate one Jira project per team (`true`) or not (`false`) |
| `team_space_rate` | Fraction of teams that get their own Confluence space |
| `seniority_mix` | Seniority weights used when a team is staffed |
| `product_manager_ratio` | Product managers per team |
| `epics_per_project` | Epics generated per project |
| `initiatives` | Cross-project initiatives to generate |

### `identity`

Controls how people are represented across the three connectors. See §5.

```yaml
identity:
  fragmentation:
    login_email_mismatch_rate: 0.15   # github login != email local-part
    personal_email_rate: 0.04         # non-work email on GitHub
    personal_email_domains: [gmail.com, outlook.com, proton.me]
    renamed_login_rate: 0.02          # login changes mid-window
    bot_accounts:
      - login: dependabot
        full_name: "dependabot[bot]"
        activity: dependency_bumps
      - login: ci-bot
        full_name: "CI Bot"
        activity: ci_commits
      - login: release-bot
        full_name: "Release Bot"
        activity: release_commits
```

### `temporal`

```yaml
temporal:
  timezones:
    - {id: "US/Pacific", weight: 0.20, work_profile: standard}
    - {id: "US/Eastern", weight: 0.25, work_profile: early}
    - {id: "Europe/London", weight: 0.30, work_profile: standard}
    - {id: "Asia/Kolkata", weight: 0.20, work_profile: late}
    - {id: "Asia/Tokyo", weight: 0.05, work_profile: early}
  weekend_factor: 0.07        # weekend volume as a fraction of a weekday
  sprint_length_days: 14
  sprint_curve: [0.6, 1.4]    # relative intensity at sprint start / end
  holidays:
    - {date: "2026-05-25", regions: [US], name: "Memorial Day"}
    - {date: "2026-12-25", regions: [US, Europe], name: "Christmas"}
```

### `vocabulary`

The text-generation layer. Each **domain** is a per-division set of nouns, verbs,
and templates. See §7.

```yaml
vocabulary:
  domains:
    platform:
      components:
        [scheduler, ingress, autoscaler, service-mesh, secret-store,
         build-cache, deployment-controller]
      actions:
        [fix, refactor, harden, instrument, migrate, optimise, document]
      problems:
        [retry storm, memory leak, race condition, flaky test, cold-start latency,
         token expiry, backoff misconfiguration]
      commit_templates:
        - "{action} {problem} in {component}"
        - "{action} {component} {problem} handling"
        - "[{ticket}] {action} {problem} in {component}"
      pr_templates:
        - "{action} {component} {problem}"
        - "Handle {problem} in {component}"
      page_templates:
        - "{component} — design and operation"
        - "Runbook: {component} {problem}"
    # ...
```

### `narratives`

A dated list of events that modify base behavior over the window. See §6.

```yaml
narratives:
  - id: platform-migration
    name: "Platform migration"
    window: {from_month: 2, to_month: 4}
    effects:
      - {target: division, id: platform, metric: commit_rate, multiplier: 1.6}
      - {target: division, id: platform, metric: cross_team_review_rate, multiplier: 2.0}
      - {create_repos: [acme/migration-toolkit]}
```

### `volume`

Optional overrides for the expected-volume model, so a scenario can be dialled
down without changing `scale`.

```yaml
volume:
  commits_per_engineer_day: 2.3
  prs_per_engineer_day: 0.40
  issues_per_engineer_day: 0.46
  pages_per_engineer_day: 0.15
  files_per_repo: [100, 500]
  file_churn_zipf_exponent: 1.1
  files_touched_ratio: 0.55         # fraction of a repo's file tree that sees churn
  github_issue_share: 0.08          # share of Issues filed on GitHub rather than Jira
  blogposts_per_page: 0.02          # blogposts per page definition
```

---

## 5. Identity model

The application merges Person nodes across providers by **email**, and Jira and
Confluence additionally share an Atlassian `account_id`. The simulator models this
deliberately, including where it breaks.

### Clean by default

Most people merge cleanly: one email shared across all three connectors, one
Atlassian account id shared by Jira and Confluence. The consumer builds the
`IdentityMapping` nodes and `MAPS_TO` relationships itself when the Person
signals arrive — the simulator does nothing special for the common case.

### Fragmentation

A configurable minority is deliberately messy, because these are the code paths
that a clean corpus never exercises:

| Form | Rate | What it produces |
|---|---|---|
| GitHub login ≠ email local-part | 15% | Benign. Email dedup still merges. Login-based joins do not. |
| Personal email on GitHub, work email on Jira/Confluence | 4% | **Two Person nodes for one human.** The only form that leaves identities genuinely unmerged. |
| GitHub login renamed mid-window | 2% | The old and new login both appear, creating a stub that is later rehomed. |
| Bot accounts | ~3 accounts | Non-human Person nodes that comment, commit, and open PRs. |

The personal-email case is the interesting one. Across 500 people it leaves
roughly **20 genuinely unmerged Person nodes** — enough that "how many duplicate
identities exist" is a real query with a real answer, without making the graph
look broken.

Set every fragmentation rate to `0` for a perfectly clean baseline.

---

## 6. Narrative arcs

A six-month window with constant behavior is analytically boring: every month
looks like every other month. The default scenario therefore declares eight
**narrative arcs**, each a dated modifier on the base behavior model.

| Arc | Window | Effect | What it makes non-trivial |
|---|---|---|---|
| **Platform migration** | months 2–4 | Platform division commits +60%, cross-team reviews ×2, new repository created | trend detection, cross-team collaboration, repository growth |
| **Hiring wave** | from month 3 | organization-wide volume ×1.075 | volume trend, junior-heavy review load |
| **Reorg** | month 4 | 3 teams change division; managers change | `REPORTS_TO` and `MANAGES` churn, shift in community structure |
| **Release crunch** | month 5 | sprint overrun, weekend commits, PR review latency up | burnout signals, long-lived PRs, review bottlenecks |
| **Attrition** | months 5–6 | organization-wide volume ×0.953 | contributor drop-off |
| **Holiday dip** | month 6 | regional holidays, organization-wide volume −30% | seasonality, timezone-aware dips |
| **Incident** | month 3 | one incident spikes cross-team activity over 48 hours, followed by a postmortem page | cross-team bridging edges, the postmortem space |
| **Documentation push** | month 2 | Confluence activity +80% for three weeks | co-authorship layers, mentions |

The roster is fixed for the whole window. No arc adds or removes people: the
hiring wave and attrition arcs are **volume multipliers** on the existing
population, so tenure, onboarding, and knowledge-loss analytics stay flat within
a run rather than showing a cohort that joins or leaves.

Arcs interact, and the interactions are themselves realistic: the hiring wave
overlapping the release crunch produces an elevated activity load that shows up
as higher review latency and bug rates.

Each arc is individually toggleable, so a flat baseline is available by disabling
all of them.

---

## 7. Text content

Commit messages, PR titles, issue summaries, and page titles are what the Search
page indexes and what the AI agent reads when it generates Cypher or Elasticsearch
queries. They are generated from a **domain-aware templated vocabulary**, not from
an LLM and not from counters.

Each division draws from its own vocabulary domain, so Platform commits read
differently from Mobile commits. A template like

```
"{action} {problem} in {component}"
```

expands to something like *"fix retry storm in deployment-controller"* or
*"harden token expiry in secret-store"*. With a few dozen components, actions,
and problems per domain, and several templates each, the space of distinct strings
is far larger than any corpus the simulator will produce.

Where a commit or PR carries a Jira reference, the reference is **real**: the
simulator knows the whole organization, so `[PLAT-1234]` always resolves to an
issue that exists. See §8.

---

## 8. Cross-connector linkage

Entities from different connectors are linked the way real organizations link
them — through conventions in text:

- commit messages embed Jira keys — `[PLAT-1234] Fix retry logic`
- PR titles and branch names embed Jira keys
- PRs emit `REFERENCES` to the issue they implement
- Confluence pages mention Jira keys and PR numbers

Because the simulator knows the whole organization, every referenced key resolves
to a real issue. Traceability chains — epic → issue → commit → repository — are
traversable end to end.

**But not perfectly.** Real organizations are inconsistent about this, and the
inconsistency is analytically interesting. Reference density is a **trait**,
distributed across people and teams:

| Link | Typical rate | Range |
|---|---|---|
| Commit carries a Jira key | ~50% | 10% (a team that ignores process) to 90% (a compliance-driven platform team) |
| PR references an issue | ~70% | |
| Page mentions a ticket | ~30% | |

This makes "which teams have poor issue traceability" a question with a real,
varying answer rather than a flat metric.

---

## 9. Expected volume

The default scenario produces approximately:

| Entity | Count | Notes |
|---|---|---|
| Person | ~510 | 500 engineers plus managers, PMs, and bots |
| Repository | ~120 | |
| Commit | ~150,000 | 2.3 per engineer per working day |
| PullRequest | ~25,000 | ~75% merged, 15% open at window end, 10% closed unmerged |
| File | ~20,000 | distinct files touched; the main query-cost driver |
| Issue | ~30,000 | |
| Epic | ~300 | |
| Initiative | ~10 | |
| Sprint | ~585 | generated per team project only, ~13 each (45 team projects) |
| Project | ~57 | 45 team + 10 cross-cutting + service-management + bug-tracking |
| Page | ~10,000 | with version history |
| Blogpost | ~200 | |
| Space | ~33 | 25 team + 8 cross-cutting |

**File count is the cost driver.** The `shared_file_commits` collaboration layer
self-joins `Commit-[:MODIFIES]->File<-[:MODIFIES]-Commit`, so File degree
determines that query's cost. Hotspot files — the ones Zipf churn concentrates
activity on — are both what makes the layer meaningful and what makes it
expensive. Lower `volume.files_per_repo` or raise `file_churn_zipf_exponent` to
concentrate churn on fewer files.

A full-fidelity backfill is slow: the consumer processes one message at a time per
queue and performs a Neo4j write, an Elasticsearch write, and a timeline write for
every signal, sustaining roughly **11–12 signals per second**. The default
scenario's ~636,000 signals therefore take on the order of **15 hours** to drain,
while a small scenario of ~33,000 signals takes about **50 minutes**. Publish at a
rate the consumer can keep up with, or run a scaled-down scenario for iteration.

---

## 10. Using the simulator

### Running it

```
docker compose run --rm simulation generate --scenario acme-default
```

### Commands

| Command | Purpose |
|---|---|
| `generate` | Build the corpus and publish it to RabbitMQ. |
| `inspect` | Print the resolved organization and the predicted signal histogram, without generating. The "what would this scenario produce?" view. |
| `dump` | Write the generated corpus to JSONL without publishing, so it can be eyeballed or diffed. |

### Flags

| Flag | Applies to | Effect |
|---|---|---|
| `--scenario <id>` | all | Which scenario file to use. Default `acme-default`. |
| `--seed <int>` | generate, dump | Override the scenario's seed. |
| `--months <int>` | generate, dump | Override the window length. |
| `--start <date>` / `--end <date>` | generate, dump | Pin the window to absolute dates. |
| `--scale <float>` | generate, dump | Multiply headcount and volume. |
| `--arcs <id,id>` / `--no-arcs` | generate, dump | Select or disable narrative arcs. |
| `--rate <signals/sec>` | generate | Publish rate limit. |
| `--dry-run` | generate | Validate every signal and print the histogram without publishing. |
| `--out <path>` | dump | Where to write the JSONL. |

### A typical session

```bash
# 1. See what the scenario contains before committing to a backfill.
docker compose run --rm simulation inspect --scenario acme-default

# 2. Validate every signal without publishing.
docker compose run --rm simulation generate --scenario acme-default --dry-run

# 3. Publish.
docker compose run --rm simulation generate --scenario acme-default

# 4. A small, fast corpus for iterating on a UI change.
docker compose run --rm simulation generate --scale 0.1 --months 1
```

### Clearing data between runs

`generate` republishes the whole corpus and does not clear anything first.
Replaying the same corpus in the same order is idempotent — each entity is merged
on its id and ends at the same values — but **relationships accumulate**, so
running twice against a dirty graph leaves the union of both runs. Clear the sinks
first with the repository's reset script, which truncates the Postgres activity
tables, flushes the RabbitMQ queues, deletes and recreates the Elasticsearch
indexes, and wipes Neo4j.

> **Republishing a different scenario without clearing is the main footgun.** Two
> scenarios produce two different organizations with different entity ids, so the
> graph ends up containing both, connected only where ids happen to collide. Clear
> between scenarios.

---

## 11. What to look for

Each part of the environment exists to make a specific analytic non-trivial. This
table maps the two.

| To exercise | Use | Expect |
|---|---|---|
| Collaboration network, community detection | default scenario, all arcs | Communities that mostly follow divisions but bridge across them via shared platform repos and cross-cutting Confluence spaces |
| Per-person collaboration view | pick a Staff engineer with high `review_propensity` | A dense ego network spanning several teams |
| Cross-team work | the platform migration arc | Platform division with unusually high inbound review edges |
| Search | any domain's vocabulary | Distinct, domain-appropriate text across all 17 managed indexes |
| AI agent queries | default scenario | Every documented entity type and relationship type present, so generated Cypher has something to match |
| Activity timeline | any person | Six months of events with timezone-correct clustering; cross-provider lanes merged via `MAPS_TO` |
| Tenure analytics | default scenario | A stable tenure spread; no arc adds or removes people, so tenure does not change within a run |
| Burnout and review-bottleneck signals | the release crunch arc | Weekend commits, rising PR age, review latency spike in month 5 |
| Contributor drop-off | the attrition arc | A visible fall in organization-wide volume in months 5–6 |
| Seasonality | the holiday dip arc | A visible organization-wide volume trough in month 6 |
| Duplicate-identity handling | fragmentation at default rates | ~20 unmerged Person nodes; the rest merged cleanly |
| Issue traceability | compare divisions | Platform near 80–90% commit-to-issue linkage; a low-discipline team near 10% |
| Timezone distribution | activity-by-hour views | A broad, multi-modal curve rather than a single block |

### Deliberate absences

Some things are absent by design, and their absence is itself a signal:

- **No `BRANCH_OF` edges** — see §1. Seven catalog queries return nothing.
- **No connector configurations** — the Connectors page is empty.
- **No scheduled scans** — the scheduler is inert.
- **No `Branch` nodes as entities** — branches exist only as relationship stubs.

---

## 12. Extending the environment

The scenario file is the extension point. Common changes:

- **Change the organization's shape** — edit `organization.divisions`, adjusting
  `team_count`, `team_size`, or the division list.
- **Change the industry** — replace the `vocabulary.domains` blocks with the
  components, problems, and actions of a different domain.
- **Add a narrative** — add an entry to `narratives` with a window and a list of
  effect modifiers.
- **Change identity messiness** — adjust `identity.fragmentation` rates.
- **Change scale or duration** — `scenario.scale` and `scenario.window.months`,
  or the corresponding flags at run time.
- **Pin a window** — set `scenario.window.start` and `end` to absolute dates.

A new scenario file is a copy of an existing one with different values. The
contrasting scenario that ships alongside the default exists precisely to
demonstrate that the generator is scenario-driven and not tuned to one shape.
