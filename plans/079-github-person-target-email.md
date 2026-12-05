# Plan 079: Make simulator GitHub Person relationship targets resolve to the canonical Person

> **Executor instructions**: Follow this plan step by step. Run every
> verification command and confirm the expected result before moving to the
> next step. If anything in the "STOP conditions" section occurs, stop and
> report — do not improvise. When done, update the status row for this plan
> in `plans/README.md` — unless a reviewer dispatched you and told you they
> maintain the index.
>
> **Drift check (run first)**: `git diff --stat HEAD -- src/connectors/producers/simulator/generate/github.py src/connectors/producers/simulator/generate/context.py tests/test_simulation_generate.py`
> If any in-scope file changed since this plan was written, compare the
> "Current state" excerpts against the live code before proceeding; on a
> mismatch, treat it as a STOP condition.

## Status

- **Priority**: P1
- **Effort**: S
- **Risk**: LOW
- **Depends on**: none
- **Category**: bug
- **Planned at**: commit `a4bb8237`, 2026-12-05

## Why this matters

Every relationship the simulator's GitHub generator emits that points at a
person — `Commit-[:CREATED_BY]->Person`, `PullRequest-[:CREATED_BY]->Person`,
`REVIEWED_BY`, `REQUESTED_REVIEWER`, `MERGED_BY`, `ASSIGNED_TO`, `REPORTED_BY`,
`MENTIONS` — identifies the person by `id=<github login>` **only**. The
consumer resolves a Person target by email first, then url, then (Jira and
Confluence only) Atlassian account id, and only then falls back to the raw
canonical key. With no email and no url on the target, that fallback fires and
creates a **bare `github::Person::<login>` stub carrying nothing but an `id`**.

The person's real identity — name, email, url — is written by the separate
Person *entity* signal, which deduplicates correctly onto a canonical node (for
the default scenario, a `jira::Person::<account_id>` node). So one human ends up
as **two disconnected nodes**: a property-less GitHub stub holding all their
commits and pull requests, and a canonical node holding their identity and all
their Jira and Confluence activity, with no edge between them.

Measured on the full default-scenario run: **515 of 532** GitHub Person nodes
are bare `id`-only stubs, and the graph holds **1,064** Person nodes for ~532
people. Because the collaboration network matches people by Person node, all
GitHub-side collaboration lands on stubs that do not join to anything.

The simulator knows the person's identity when it builds these targets, and the
resolver already supports resolving by email and by url — the Confluence
producer sets `email` on its Person targets for exactly this reason. The GitHub
generator simply never passes it.

## Current state

### The relationship helper passes no identity

`src/connectors/producers/simulator/generate/context.py`:

```python
def make_relationship(
    relation_type: str,
    target_source: str,
    target_entity_type: str,
    target_id: str,
    direction: Literal["OUT", "IN"] | None = None,
    properties: dict[str, Any] | None = None,
) -> Relationship:
    return Relationship(
        type=relation_type,
        direction=direction,
        target=RelationshipTarget(
            source=target_source, entity_type=target_entity_type, id=target_id
        ),
        properties=properties,
    )
```

`RelationshipTarget` supports `email` and `url`:

```python
class RelationshipTarget(BaseModel):
    """...
    1. ``entity_type == "Person"`` and ``email`` is set → look up node by email.
    2. ``url`` is set → look up node by url.
    3. ``id`` is set → form the WBA canonical key ``{source}::{entity_type}::{id}``.
    """
    model_config = ConfigDict(extra="forbid")

    source: Optional[str] = None
    entity_type: Optional[str] = None
    id: Optional[str] = None
    email: Optional[str] = None
    url: Optional[str] = None
```

### The consumer's resolution order (the reason the stub appears)

`src/connectors/consumers/sinks/neo4j_sink.py` — `_to_db_relationships`:

```
Target node resolution priority:
1. ``entity_type == "Person"`` and ``target.email`` set → look up by email.
2. ``target.url`` set → look up node by url.
3. ``entity_type == "Person"`` and ``target.source`` is a Jira/Confluence provider
   → look up the canonical Person via shared Atlassian account_id ...
4. ``target.id`` set → ``{source}::{entity_type}::{id}`` canonical key.
```

GitHub is not a Jira/Confluence provider, so step 3 never applies to it. With no
email and no url, only step 4 is reachable.

### Every affected call site

`src/connectors/producers/simulator/generate/github.py` — all ten Person targets
pass only the login:

```python
make_relationship("CREATED_BY", "github", "Person", author.identity.github_login, direction="OUT")   # commit
make_relationship("CREATED_BY", "github", "Person", author.identity.github_login)                    # PR
make_relationship("REVIEWED_BY", "github", "Person", reviewer.identity.github_login)
make_relationship("REQUESTED_REVIEWER", "github", "Person", reviewer.identity.github_login)
make_relationship("COMMENTED_ON", "github", "Person", commenter.identity.github_login, direction="IN")  # PR comment
make_relationship("MERGED_BY", "github", "Person", merger.identity.github_login)
make_relationship("ASSIGNED_TO", "github", "Person", assignee.identity.github_login)                 # issue
make_relationship("REPORTED_BY", "github", "Person", reporter.identity.github_login)                 # issue
make_relationship("MENTIONS", "github", "Person", mention.identity.github_login)
make_relationship("COMMENTED_ON", "github", "Person", commenter.identity.github_login, direction="IN")  # issue comment
```

The authoritative list is the ten `make_relationship(..., "Person", ...)` calls in
`github.py`; confirm the count with an AST or `grep -n '"Person"'` scan rather
than trusting this transcription, and confirm each carries `target_email` when
you are done.

### The pattern to follow — the Confluence producer

`src/connectors/producers/confluence/main.py` builds its Person targets through a
helper that sets the email:

```python
def _person_target(
    account_id: str,
    email: Optional[str] = None,
) -> RelationshipTarget:
    return RelationshipTarget(
        source=_SOURCE,
        entity_type="Person",
        id=account_id,
        email=email,
    )
```

### The identity the simulator has available

`Person.identity` (from `org/identity.py`) carries `email`,
`personal_email`, `github_login`, and `github_login_previous`. The GitHub
generator already computes the email it puts on the Person entity signal
(`github.py`, in `_person_signals`):

```python
        email = person.identity.personal_email or person.identity.email
```

The url it uses is `f"https://github.com/{person.identity.github_login}"`.

### Repo conventions

- `from common.logger import logger`; no "what" comments; mypy strict (full
  annotations).
- Tests: module-level `pytestmark = pytest.mark.unit`; the simulator generation
  tests live in `tests/test_simulation_generate.py` and use a pinned-window
  `_small()` helper.
- Do not change `src/common/activity_signal/models.py` — `RelationshipTarget`
  already has the fields this plan needs.

## Commands you will need

| Purpose | Command | Expected on success |
|---|---|---|
| Target tests | `pytest -m unit tests/test_simulation_generate.py -q` | all pass |
| Full unit suite | `pytest -m unit tests -q` | 0 failed, ≥ pre-change passed count |
| Typecheck | `mypy src/` | exit 0 |
| Lint | `pylint src --score=y` | ≥ 10.0 |
| Style | `flake8 src/connectors/producers/simulator/` | exit 0 |

## Scope

**In scope**:
- `src/connectors/producers/simulator/generate/context.py`
- `src/connectors/producers/simulator/generate/github.py`
- `tests/test_simulation_generate.py`

**Out of scope** (do NOT touch):
- `src/common/activity_signal/models.py` — `RelationshipTarget` is unchanged.
- `src/connectors/consumers/**` and `src/connectors/neo4j_db/**` — the resolver's
  priority order is correct and documented; the fix is to supply the identity,
  not to add a github branch to the resolver.
- `src/connectors/producers/github/**` — the real producer has the same
  relationship shape, but changing it is a separate decision about live
  connector behaviour, not part of this plan.
- `src/connectors/producers/simulator/generate/jira.py` and `confluence.py` —
  they already resolve through the Atlassian account-id path; leave them.

## Steps

### Step 1: Extend the relationship helper to carry an optional email

In `context.py`, add an optional `target_email` parameter to
`make_relationship` and pass it to `RelationshipTarget`. Keep the existing
positional signature unchanged so every current call site keeps working:

```python
def make_relationship(
    relation_type: str,
    target_source: str,
    target_entity_type: str,
    target_id: str,
    direction: Literal["OUT", "IN"] | None = None,
    properties: dict[str, Any] | None = None,
    target_email: str | None = None,
) -> Relationship:
    return Relationship(
        type=relation_type,
        direction=direction,
        target=RelationshipTarget(
            source=target_source,
            entity_type=target_entity_type,
            id=target_id,
            email=target_email,
        ),
        properties=properties,
    )
```

**Verify**: `mypy src/` exit 0; `pytest -m unit tests -q` unchanged.

### Step 2: Pass the person's email at every GitHub Person target

In `github.py`, at all ten Person-target call sites, pass
`target_email=` with the same email the Person entity signal uses for that
person — `person.identity.personal_email or person.identity.email`, where
`person` is whichever `Person` object the target refers to (`author`,
`reviewer`, `merger`, `assignee`, `reporter`, `mention`).

Add a small local helper in `github.py` so the rule lives in one place rather
than being repeated ten times, for example:

```python
def _person_email(person: Person) -> str:
    return person.identity.personal_email or person.identity.email
```

and use `target_email=_person_email(author)` etc.

The email must be the **same value** the Person entity signal carries for that
person, or the resolver's email lookup will miss and the stub returns. Two
call sites target a person whose `github_login_previous` is used as the id (the
renamed-login case, if present) — for those, the email is still the person's
current email, which is what the Person signal carries.

**Verify**: `mypy src/` exit 0; `pylint src --score=y` ≥ 10.0;
`flake8 src/connectors/producers/simulator/` exit 0.

### Step 3: Unit tests on the generated corpus

Add to `tests/test_simulation_generate.py` (reuse the pinned-window `_small()`
helper):

- **Every GitHub Person relationship target carries an email**: iterate the
  corpus, and for each signal whose `source == "github"` and whose relationship
  target has `entity_type == "Person"` and `source == "github"`, assert
  `target.email` is not `None`.
- **The target email matches the Person entity signal's email**: build a map of
  `github_login -> email` from the GitHub Person entity signals (id is the
  login), then assert every GitHub Person relationship target's email equals the
  entry for its `id`. This is the assertion that catches a mismatch, which would
  silently keep creating stubs.
- **No GitHub Person relationship target is email-less**: a direct count, so a
  future call site added without `target_email` fails the suite.

**Verify**: `pytest -m unit tests/test_simulation_generate.py -q` → all pass.

### Step 4: Prove the tests catch the bug

Temporarily remove `target_email` from the `CREATED_BY` commit call site only,
run the new tests, and confirm they **fail**. Restore it and re-run → pass.
Report the failure output.

**Verify**: `pytest -m unit tests/test_simulation_generate.py -q` → all pass
with the fix in place.

### Step 5: Confirm the end-to-end effect on a live graph

This is the acceptance check that the fix does what the plan claims. Run it
against the running simulation stack.

1. Rebuild and start the simulation stack with the working-tree code (the
   consumer is unchanged, but the simulator image must carry the fix):

   ```bash
   docker compose -f docker-compose.yml -f docker-compose.sim.yml build simulation
   docker compose -f docker-compose.yml -f docker-compose.sim.yml run --rm --no-deps simulation dump --scenario acme-small --out /tmp/sim-072.jsonl
   ```

2. Publish that corpus and let the consumer drain it, then confirm:

   - No bare GitHub stubs remain: `MATCH (p:Person) WHERE p.id STARTS WITH 'github::' AND size(keys(p)) = 1 RETURN count(p)` → **0**.
   - GitHub commit authorship resolves to canonical nodes: the commits previously
     hanging off a stub are now on the node that owns the person's email. Check
     one: pick an email from the dump, and assert
     `MATCH (c:Commit)-[:CREATED_BY]->(p:Person {email: $email}) RETURN count(c)` is
     non-zero.

   Report the actual counts. If bare stubs are still created, the email on the
   target does not match the Person signal's email — STOP and report which
   person and which two values, rather than adjusting the test.

**Verify**: the two queries above return 0 and a non-zero count respectively.

## Test plan

New tests in `tests/test_simulation_generate.py` as described in Step 3: the
email is present on every GitHub Person target, it matches the Person entity
signal for that login, and none is missing. The match assertion is the
load-bearing one — a wrong email would pass a presence check and still create
stubs.

## Done criteria

- [ ] Every GitHub Person relationship target in a generated corpus has a non-null `email`
- [ ] Each target's email equals the GitHub Person entity signal's email for the same login
- [ ] The new tests fail when `target_email` is removed from one call site (non-vacuousness confirmed)
- [ ] `MATCH (p:Person) WHERE p.id STARTS WITH 'github::' AND size(keys(p)) = 1 RETURN count(p)` returns `0` after a live run
- [ ] `mypy src/` exits 0; `pylint src --score=y` ≥ 10.0;
      `flake8 src/connectors/producers/simulator/` exits 0
- [ ] `pytest -m unit tests -q` exits 0 with 0 failed
- [ ] No file outside the in-scope list is modified (`git status`)
- [ ] `plans/README.md` status row updated

## STOP conditions

Stop and report if:

- The ten Person-target call sites do not match the excerpts above, or there are
  more or fewer than ten.
- `RelationshipTarget` no longer accepts `email`.
- The resolver's priority order no longer lists email before id.
- After the fix, a live run still creates bare GitHub stubs — report the person
  and the two email values rather than loosening the test.
- A GitHub Person target's `id` is not the person's `github_login` (that would
  break the login→email map the tests rely on).

## Maintenance notes

- The invariant: **any relationship target that names a Person must carry the
  identity the resolver can match on.** For GitHub that is `email`; for Jira and
  Confluence the account-id path already handles it. A reviewer should reject a
  new Person-target call site that passes only `id`.
- If the real GitHub producer is ever changed to set `email` on its targets, the
  simulator's behaviour and the real connector's will converge — that is the
  desirable end state, but it is a separate change with live-connector impact.
- Deferred: setting `url` on GitHub targets as well. Email resolution already
  works and the canonical node carries the url; adding it is redundant unless a
  person has no email at all, which the scenario does not currently produce.
## Execution record

### 2026-12-05 — Steps 1–4 COMPLETE; Step 5 withheld for the operator

`make_relationship` gained an optional `target_email` (positional signature
unchanged); `github.py` gained a `_person_email(person)` helper returning
`personal_email or email`, used both by the Person entity signal and by all ten
Person-target call sites.

Verified by the reviewer, not taken on report:

- An AST scan of `github.py` finds exactly 10 `make_relationship(..., "Person", ...)`
  calls and **0** without `target_email`.
- The Person entity signal uses the same helper, so target and entity emails
  cannot diverge; the renamed-login entity signal reuses the same `email`
  variable.
- The two tests are complementary, not overlapping: the presence test catches a
  null email, the match test catches an absent or wrong login in the entity map.
- Gates re-run: `mypy src/` clean (375 files), `flake8` scoped clean,
  `pylint src` 10.00/10, `pytest -m unit tests -q` 2990 passed / 2 skipped.

Non-vacuousness: removing `target_email` from the commit `CREATED_BY` site made
both tests fail (`GitHub Person targets without email: [...]` and
`target/entity email mismatches: [...]`); restoring it returned them to green.

Plan correction applied: the call-site list in "Current state" had mislabelled
the fourth and tenth entries as `REQUESTED_REVIEWER`/`REVIEWED_BY`; they are the
PR-commenter and issue-commenter `COMMENTED_ON` sites. The corrected list is in
place and the authoritative check is the AST count.

**Step 5 is deliberately not run** — the operator will publish and inspect the
graph directly. Baseline at the time of writing, on the running sim stack:
**515** bare `github::Person::*` stubs out of **1064** Person nodes. After a
post-fix run the first should be 0 and the second should approach the real
headcount.

### Step 5 — 2026-12-06 — verified on a live acme-small run

Ran by the operator on the sim stack (6 consumers), after wiping the volumes.
The first attempt used a stale `simulation` image — built before the fix — so it
reproduced the pre-fix behaviour (57 stubs). Rebuilt, then confirmed the image
carries the fix by comparing md5 of the image's `github.py`/`context.py` against
the working tree, and by `grep -c "target_email=_person_email"` inside the
container → 10. (The image timestamp was a cached metadata layer and did not
change; the hash is the reliable check.)

Results after a full drain (`github_queue`, `jira_queue`, `confluence_queue` all
0, DLQ 0, 0 `[ERROR]` lines across all six consumers):

| Measure | Before | After |
|---|---|---|
| Bare `github::Person::*` stubs (`size(keys(p)) = 1`) | 515 | **0** |
| Commits on id-only stub nodes | 1,653 | **0** |
| Distinct commit authors on email-bearing nodes | 8 | **63** |
| Person nodes | 127 | **69** |

Every commit now attaches to a node carrying the author's email — 8,190 commits
across all 63 people. All 63 merged Person nodes carry both commit activity and
Jira/Confluence activity, which is the condition the collaboration scoring layers
depend on.

Graph integrity unchanged: `BRANCH_OF` 0, legacy-format ids 0, 190
`IdentityMapping-[:MAPS_TO]->Person` edges, 12/12 Repositories with
`created_at`, 32,834 activity-timeline rows.
