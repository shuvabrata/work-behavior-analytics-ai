# Plan 069: Make Person creation race-safe across concurrent queue consumers

> **Executor instructions**: Follow this plan step by step. Run every
> verification command and confirm the expected result before moving to the
> next step. If anything in the "STOP conditions" section occurs, stop and
> report — do not improvise. When done, update the status row for this plan
> in `plans/README.md` — unless a reviewer dispatched you and told you they
> maintain the index.
>
> **Drift check (run first)**: `git diff --stat 897aa479..HEAD -- src/connectors/commons/person_cache.py src/connectors/consumers/main.py src/connectors/neo4j_db/models.py src/api/scripts/create_neo4j_indexes.py tests/test_person_cache.py`
> If any in-scope file changed since this plan was written, compare the
> "Current state" excerpts against the live code before proceeding; on a
> mismatch, treat it as a STOP condition.

## Status

- **Priority**: P1
- **Effort**: S
- **Risk**: LOW
- **Depends on**: none
- **Category**: bug
- **Planned at**: commit `897aa479`, 2026-12-03
- **Reviewed**: 2026-12-03 — Step 1 reworked from a bounded retry to a single
  conflict-resolve

## Why this matters

The consumer runs **one asyncio task per queue concurrently**. When two queues
carry a Person signal for the same human (Jira and Confluence both emit the same
work email), the two tasks can both resolve "no existing person", both MERGE a
Person node, and both SET the same `Person.email`. The `person_email` UNIQUE
constraint rejects the second write, and the consumer nacks that message to
`activity_signals_dlq` — the Person is lost. A single 3,061-signal simulation
run produced 18 such DLQ messages (9 `jira.Person` + 9 `confluence.Person`).

This is a real cross-provider race, not a simulator artifact: any two queues
writing the same email concurrently trigger it. Catching the constraint failure
and adopting the row the winner just committed resolves it deterministically —
the loser re-reads by email and finds the winner — without serialising the
queues or reducing throughput.

## Current state

### The concurrent consumer

`src/connectors/consumers/main.py` starts one task per queue and awaits them
together:

```python
# src/connectors/consumers/main.py — main()
tasks = [
    consume_queue(q, rabbitmq_url, neo4j_uri, neo4j_user, neo4j_password, activity_writer)
    for q in queues
]
await asyncio.gather(*tasks)
```

Each task calls `_sync_upsert` via `asyncio.to_thread`, so Person writes from
different queues run on different threads at the same time.

### The person resolution path

`src/connectors/commons/person_cache.py` — `PersonCache.get_or_create_person`
resolves in order: provider cache, email cache, DB lookup by email, Atlassian
account lookup, provider-id lookup, then create. The create path:

```python
# src/connectors/commons/person_cache.py — get_or_create_person (step 5/6)
person_id = fallback_person_id
...
existing_by_id = session.run(
    "MATCH (p:Person {id: $pid}) RETURN p.id AS id LIMIT 1", pid=person_id
).single()
is_new = existing_by_id is None
person = Person(id=person_id, name=name, email=email, url=url)
...
merge_person(session, person)
...
self._email_cache[email] = person_id
```

Two tasks with the same email but different provider-scoped ids both reach
`merge_person` with `email` set.

### The write that fails

`src/connectors/neo4j_db/models.py` — `merge_person`:

```python
# src/connectors/neo4j_db/models.py — merge_person
if _has_value(props, 'email'):
    set_clauses.append("p.email = $email")
...
query = f"""
MERGE (p:Person {{id: $id}})
SET {', '.join(set_clauses)}
RETURN p
"""
session.run(query, **props)
```

The constraint that rejects the second write:

```python
# src/api/scripts/create_neo4j_indexes.py:37
"CREATE CONSTRAINT person_email IF NOT EXISTS FOR (p:Person) REQUIRE p.email IS UNIQUE",
```

Observed consumer failure (verbatim from the run that exposed this):

```
Failed to upsert signal_id=03e7340f-...: {neo4j_code: Neo.ClientError.Schema.ConstraintValidationFailed}
{message: Node(178597) already exists with label `Person` and property `email` = 'chloe.tanaka@smallco.io'}
— nacking to DLQ
```

### Repository conventions

- `from common.logger import logger` — never `print()`.
- `mypy src/` is strict: every function needs full annotations.
- Default to no comments; a comment must explain *why*, not *what*.
- Unit tests need a module-level `pytestmark = pytest.mark.unit` (unmarked tests
  are silently skipped). The existing pattern for exercising `PersonCache` with a
  fake session is `tests/test_person_cache.py` (a `MagicMock` session plus
  `_SingleResult`), and it patches `connectors.commons.person_cache.merge_person`.
- `neo4j.exceptions.ConstraintError` is the class the driver raises (it subclasses
  `ClientError`); `neo4j==6.4.1` is already a dependency of the consumer.

## Commands you will need

| Purpose | Command | Expected on success |
|---|---|---|
| Unit tests | `pytest -m unit tests -q` | 0 failed |
| New unit tests | `pytest -m unit tests/test_person_cache.py -q` | all pass |
| Neo4j integration | `pytest -m "integration and neo4j" tests/test_person_cache_concurrency.py -q` | all pass (stack up) |
| Typecheck | `mypy src/` | exit 0 |
| Lint | `pylint src --score=y` | ≥ 10.0 |
| Security | `bandit -c .bandit.yml -r src/ -lll` | exit 0 |

Stack for the integration test: `docker compose up -d` must already be running
(Neo4j on `localhost:7687`).

## Scope

**In scope** (the only files you should modify):
- `src/connectors/commons/person_cache.py`
- `tests/test_person_cache.py` (extend)
- `tests/test_person_cache_concurrency.py` (create)

**Out of scope** (do NOT touch):
- `src/connectors/consumers/main.py` — do not serialise the queues, change
  `asyncio.gather`, or add a global lock. The conflict handler is the fix.
- `src/connectors/neo4j_db/models.py` — the MERGE/SET shape stays as it is.
  The separate plan 070 touches this file for a different defect; keep out.
- `src/api/scripts/create_neo4j_indexes.py` — do not drop the uniqueness
  constraint to dodge the race.
- `PersonCache._try_merge_richer_person` — it is deliberately best-effort and
  swallows errors; leave it alone.

## Steps

### Step 1: Resolve the email race by adopting the winning row

The fix is conflict resolution, not retrying: when a concurrent writer wins the
`person_email` constraint, this task re-reads the email owner and adopts it. The
re-read cannot fail for the same reason again — the winner's commit is already
visible — so a single adoption is sufficient; no timing, sleeps, or attempt
counts are involved.

In `src/connectors/commons/person_cache.py`:

1. Add the import `from neo4j.exceptions import ConstraintError` beside the
   existing imports (the module already imports `Optional` from `typing`).
   (If `ConstraintError` does not exist in the installed `neo4j` package, STOP
   and report — the driver assumption is wrong.)
2. Rename the existing public method `get_or_create_person` to a private
   `_get_or_create_person_once` (same signature and body, unchanged). It is the
   resolve logic.
3. Add a new public `get_or_create_person` with the **identical signature** that
   delegates to `_get_or_create_person_once` and handles only the race:

   ```python
   def get_or_create_person(
       self,
       session: Any,
       email: Optional[str],
       name: str,
       provider: str | None = None,
       external_id: str | None = None,
       url: Optional[str] = None,
       account_id: Optional[str] = None,
       observed_at: Optional[str] = None,
   ) -> Tuple[str, bool]:
       try:
           return self._get_or_create_person_once(
               session, email, name, provider, external_id, url, account_id, observed_at
           )
       except ConstraintError:
           if not email:
               raise
           owner_id = self._lookup_email_owner(session, email)
           if owner_id is None:
               raise
           self._email_cache[email] = owner_id
           if provider and external_id:
               self._provider_cache[(provider, external_id)] = owner_id
           if account_id:
               self._atlassian_account_cache[account_id] = owner_id
           return owner_id, False
   ```

4. Add the private lookup beside `_lookup_by_atlassian_account`, mirroring its
   shape. The explicit `Optional[str]` annotation on the local keeps mypy's
   `warn_return_any` satisfied, exactly as `_reroute_to_email_owner` does:

   ```python
   def _lookup_email_owner(self, session: Any, email: str) -> Optional[str]:
       if email in self._email_cache:
           return self._email_cache[email]
       row = session.run(
           "MATCH (p:Person) WHERE p.email = $email RETURN p.id AS id LIMIT 1",
           email=email,
       ).single()
       owner_id: Optional[str] = row["id"] if row else None
       if owner_id is not None:
           logger.info(f"    Adopted concurrent email owner {owner_id} for '{email}'")
       return owner_id
   ```

   The empty-email guard matters: the `person_email` UNIQUE constraint permits
   multiple `NULL` emails, so a constraint failure with no email is not this
   race — re-raise it so it still reaches the DLQ, rather than hunting an owner
   that cannot exist.

5. Do not alter the `_once` body or any cache bookkeeping: it only populates
   caches after a successful `merge_person`, so an adopted owner starts from a
   clean resolve on the next signal.

**Verify**: `pytest -m unit tests/test_person_cache.py -q` → all pass (existing
tests must still pass unchanged).

### Step 2: Unit tests for the conflict path

Extend `tests/test_person_cache.py`. Inject the conflict by patching the
instance's `_get_or_create_person_once` with `unittest.mock.patch.object` (or
patch it on the class) — this leaves the `_once` body untouched:

- **Adopts the owner on conflict**: patch `_get_or_create_person_once` with
  `side_effect=ConstraintError("email")`, and let the session's email lookup
  return an owner row (`_SingleResult({"id": "jira::Person::winner"})`). Assert
  the public method returns `("jira::Person::winner", False)` and that
  `cache._email_cache["a@x.com"]` is now that owner.
- **Conflict with no owner propagates**: same `ConstraintError` side effect, but
  the session's email lookup returns `_SingleResult(None)`. Assert
  `ConstraintError` propagates (use `pytest.raises`).
- **Empty email propagates**: call with `email=None` and
  `side_effect=ConstraintError("email")`; assert `ConstraintError` propagates
  and the owner lookup query is never issued (the empty-email guard).
- **Non-constraint errors propagate**: patch it to raise `ValueError`; assert it
  propagates.

Keep `pytestmark = pytest.mark.unit` and the existing imports; import
`ConstraintError` from `neo4j.exceptions`.

**Verify**: `pytest -m unit tests/test_person_cache.py -q` → all pass, including
4 new tests.

### Step 3: Live concurrency test

Create `tests/test_person_cache_concurrency.py` with
`pytestmark = [pytest.mark.integration, pytest.mark.neo4j]`.

Test shape:

- Connect with `neo4j.GraphDatabase.driver(settings.NEO4J_URI,
  auth=(settings.NEO4J_USERNAME, settings.NEO4J_PASSWORD))` (follow the fixture
  pattern in `tests/test_timestamp_properties.py`).
- Use unique identifiers per run: an email like
  `race-<uuid4>@test.invalid`, and provider ids `jira::Person::race-<uuid>`,
  `confluence::Person::race-<uuid>`.
- Create two `PersonCache` instances (one per simulated queue task). Each thread
  opens its own session and waits on a `threading.Barrier(2)` before calling
  `get_or_create_person` with the same email and different `provider` /
  `external_id`. Use `provider="jira"` and `provider="confluence"` with
  **different** `account_id` values (e.g. each provider's own id) and the same
  email — two distinct provider-scoped ids contending for one email is exactly
  the race. Do not pass the same `account_id` to both, or step 4 of the
  resolution path (`_lookup_by_atlassian_account`) will deduplicate them without
  a conflict.
- Assert: both calls return without raising; both return the same `person_id`;
  `MATCH (p:Person {email: $email}) RETURN count(p)` is exactly 1.
- Clean up in a `finally`: `MATCH (p:Person) WHERE p.email = $email DETACH DELETE p`.

Because the two threads must actually overlap, keep the barrier immediately
before the call and do not add sleeps inside the resolution.

**Verify**: with the stack up,
`pytest -m "integration and neo4j" tests/test_person_cache_concurrency.py -q`
→ 1 passed.

### Step 4: Prove the test catches the bug

Temporarily disable the conflict handler — add `raise` as the first statement of
the `except ConstraintError:` block in the new public method — re-run the
concurrency test, and confirm it FAILS with the constraint error surfacing from
the second thread. Remove the temporary `raise` and re-run → passes. Report both
observations.

**Verify**: `grep -n "except ConstraintError:" src/connectors/commons/person_cache.py`
→ one match, and the line immediately after it is `if not email:` (not `raise`).

## Test plan

New tests as described in Steps 2–3: adopt-the-owner, no-owner propagation,
empty-email propagation, non-constraint propagation, and the two-thread live
race. The live test is the regression guard for the exact DLQ failure; the unit
tests pin the conflict-resolution contract.

## Done criteria

- [ ] `pytest -m unit tests -q` exits 0 with the same or a higher passed count than
      before this plan
- [ ] `pytest -m "integration and neo4j" tests/test_person_cache_concurrency.py -q`
      passes with the stack up
- [ ] The concurrency test fails when the conflict handler is disabled with a
      temporary `raise` (non-vacuousness confirmed)
- [ ] `mypy src/` exits 0; `pylint src --score=y` ≥ 10.0;
      `bandit -c .bandit.yml -r src/ -lll` exits 0
- [ ] No file outside the in-scope list is modified (`git status`)
- [ ] `plans/README.md` status row updated

## STOP conditions

Stop and report (do not improvise) if:

- `neo4j.exceptions.ConstraintError` does not exist in the installed package.
- The current `get_or_create_person` body does not match the excerpts above.
- Adoption succeeds but the cache ends up mapping the email to the losing
  provider id (assert this explicitly in the live test).
- Fixing the race appears to require changing the consumer's concurrency model
  or the Neo4j schema — that is a different decision, report it.
- The live test flakes because the two threads do not overlap; report the
  observed behaviour rather than adding arbitrary sleeps.

## Maintenance notes

- This conflict handler is process-agnostic: it also covers two consumer
  replicas racing, which a lock would not.
- If a future race can occur on a key other than `email`, the handler covers
  only `person_email`; a constraint failure from another unique property is
  re-raised to the DLQ by design.
- `_try_merge_richer_person` still swallows failures by design; if a future
  change makes those writes matter, revisit it separately.
- Reviewer should check that the conflict handler is a single adoption (no loop
  or sleep), that a failure with no resolvable owner still propagates (so the
  DLQ remains the last resort), and that no cache entry is written before the
  merge succeeds.
- Deferred: a metrics counter for conflict occurrences. Add it if the log line
  in `_lookup_email_owner` shows the path firing often.