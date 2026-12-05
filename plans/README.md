# Implementation Plans

Index of plans in `plans/`. A completed plan is removed when it lands, so an absent number means shipped.

| Plan | Title | Priority | Effort | Depends on | Status |
|------|-------|----------|--------|------------|--------|
| 069 | Make Person creation race-safe across concurrent queue consumers | P1 | S | 070 | DONE — implemented, all gates green (unit 2946 passed; live race passes; non-vacuousness confirmed) |
| 070 | Stop silently dropping Neo4j writes — ISO datetimes and merge errors | P1 | M | — | DONE |
| 071 | Make simulated Confluence page versions chronological | P2 | S | — | DONE — 0 inverted on acme-small (396) and acme-default (4141); 7 new tests; unit 2953 passed |
| 068 | Rebuild the simulation as a first-class ActivitySignal producer | P2 | XL | 069, 070 | Steps 1–3, 4a, 4c DONE (packaging, docs, README; Step 3 DLQ 0 on the sim stack). Step 4b DEFERRED — full acme-default run is ~15 h at the measured ~11–12 signals/s |
| 073 | Stop Confluence persisting the epoch sentinel as entity data | P1 | M | — | DONE — uncommitted on `feature/epoch_date_time_fix`; unit 2987 passed; attributes and edge `timestamp` no longer carry the epoch |
| 074 | Treat an unknown Confluence last-modified date as "fetch the body" | P1 | S | 073 | DONE — landed in `f6c1dbf9` on `feature/epoch_date_time_fix`; unit 2988 passed; gate reads `is not None`; new test drops to 0 body fetches under the pre-073 epoch fallback, so it pins the behaviour |
| 075 | Compare interaction timestamps as datetimes, not strings | P2 | S | 073 | TODO |
| 076 | Tell "the source has no date" apart from "we asked for the wrong field" | P1 | M | 073 | TODO — dependency re-pointed, see note |
| 077 | Make the Elasticsearch `event_time` field tolerate a malformed value | P3 | S | — | TODO |
| 078 | Accept a NULL `event_time` end-to-end instead of the epoch sentinel | P2 | L | — | TODO |
| 079 | Make simulator GitHub Person relationship targets resolve to the canonical Person | P1 | S | — | DONE — verified on a live acme-small run: bare stubs 515 → 0, stub-held commits 1,653 → 0, all 63 people carry both commit and Jira/Confluence activity |

## Recommended execution order

Three waves, ordered by risk and blast radius — lowest-risk, highest-value first:

**Wave 1 — stop the fabricated-date corruption (Confluence, no schema change).**
073 → 074 → 075. 073 is the root fix (it stops the epoch being written into node
attributes) and is the prerequisite for the other two. 074 and 075 are small and
independent of each other, so they can be done in either order after 073.

**Wave 2 — make future breakage visible.**
076 (needs 073 in place, because it re-classifies the same Confluence sites) and
077 (fully independent, ~1 hour, can be done at any point). 077's Step 4 is an
**operator-only** live ES mapping update — the executor must not run it.

**Wave 3 — the schema change.**
078 alone. It is the only plan with an Alembic migration and the only HIGH-risk
one; run it in its own change with the stack available, and not bundled with
Wave 1. After it lands, the follow-on (producers emitting `None` instead of the
sentinel) becomes possible — that work is not yet planned.

Do **not** run Wave 1 and Wave 3 in the same branch: 073 keeps the epoch for
`event_time` while 078 makes `event_time` nullable, and mixing them makes the
diff hard to review and the migration hard to roll back.

## Dependency notes

- 068 Step 3 can now proceed: 069 and 070 are both DONE. Resume
  `execute 068` at Step 3.
- **070 landed before 069 (why).** 069's fix catches `ConstraintError` around
  `PersonCache._get_or_create_person_once`, but `merge_person` originally called
  `session.run(...)` without consuming the result, so the driver deferred the
  constraint error to session close and discarded it — the exception never
  reached 069's `except`. 070's consuming `_execute` helper makes the write
  raise at the seam, which is what let 069's catch/adopt work. The dependency is
  discharged; 069 is implemented and green.
- **072 was deleted.** It held the "keep the epoch sentinel and render it
  'date unknown'" approach; the decision is now to store `NULL` instead (plan
  078). The two plans that referenced it (073, 076) have been updated — see
  "Sentinel-module relocation — RESOLVED" below. No stale references remain.
- **073 → 074.** 074 is a test-and-clarify change on the body-fetch gate that
  073 alters: 073 makes `_content_last_updated_at` return `""` instead of the
  epoch string, which flips the gate from "always skip" to "always fetch" for
  undated pages. 074 pins that new behaviour with a regression test.
  **073 is DONE, so 074 is executable now.**
- **073 → 075.** 073 stops the epoch sentinel reaching the edge `timestamp`
  properties (its lexicographic position made it always the minimum). 075 fixes
  the string-vs-datetime comparison so a mixed UTC offset cannot swap
  `first_interaction_at` / `last_interaction_at`. Both are needed; neither alone
  is sufficient.
- **075 is independent of 076 and 074.** 076 now depends on 073 (it needs 073's
  Confluence changes in place first).
- **077 is independent of everything else** — it is a schema-mapping hardening
  that came out of verifying null handling across the three stores. It can ship
  at any time.
- **078 is the chosen approach for unknown timestamps** (store `NULL`). It
  requires a Pydantic change, an Alembic migration, `NULLS NOT DISTINCT` on the
  dedup constraint, `NULLS LAST` on every ordering, and a rewritten keyset
  predicate.
- **078 deliberately leaves producers untouched.** Making `None` storable does
  not by itself stop the sentinel being written — that follow-on depends on
  plan 076's per-entity classification. 078 is a prerequisite for that producer
  change, not a replacement for it.
- **079 is independent of 073–078** and of the sentinel work. It is a simulator
  defect: GitHub Person relationship targets carry only the login, so the
  consumer's resolver falls through to a raw canonical key and creates a
  property-less stub. Separate area, can ship at any time.

## Sentinel-module relocation — RESOLVED

Deleting 072 removed the only plan that created
`src/common/activity_signal/sentinel.py`, which 073 and 076 had imported. The
decision (**drop the shared module**) is applied to both plans:

- **073** no longer depends on anything. Its edge-timestamp helper compares
  against the producer's own `_EPOCH` local (`confluence/main.py:65`) directly —
  no import.
- **076** creates `src/common/activity_signal/timestamp_status.py` itself
  (`TimestampStatus` + `resolve_expected_timestamp`), and depends on 073. Each
  producer passes its own sentinel via the resolver's new `fallback=` parameter,
  so no shared constant is introduced and no emitted value changes.

`src/common/activity_signal/sentinel.py` is **not** to be created —
`plans/076-timestamp-contract-validation.md` carries a done-criterion asserting
its absence.

## Storage-layer verification (2026-12-05)

Checked against the live sim stack while writing 073–078, because it decides
what "unknown" may be stored as:

- **Postgres** — `activity_events.event_time` and `activity_actions.event_time`
  are `NOT NULL`. Of 37 datetime columns in `src/api/db/models/`, 33 are
  `NOT NULL`; only `auth_session.revoked_at`, `command_status.started_at`/
  `completed_at` and `connector.last_tested_at` are nullable, and all four are
  correctly so. The chosen approach (078 — store `NULL`) changes those two
  columns deliberately, and three further Postgres behaviours must be handled,
  all verified live:
  1. `NULL` in a unique index is *distinct* by default, so the dedup
     constraint — whose column list **includes `event_time`** — would stop
     matching and insert duplicates. `UNIQUE NULLS NOT DISTINCT` fixes it, and
     `ON CONFLICT … DO NOTHING` still infers the index (Postgres 17 supports
     this; verified both).
  2. `NULL` sorts **first** under `ORDER BY … DESC`, so unknown-date events
     would float to the top of the timeline. Needs explicit `NULLS LAST`.
  3. A keyset `(event_time, id) < (cursor, id)` row-value comparison returns
     **zero rows** when either side is `NULL` — and with a non-null cursor it
     *excludes* the `NULL` rows entirely, making the tail of the timeline
     unreachable. Needs an explicit `OR event_time IS NULL` disjunction.
- **Neo4j** — `datetime(null)` → `NULL`, and `SET n.p = datetime(null)` removes
  the property (no error). `datetime("")` **does** raise
  `Text cannot be parsed to a DateTime`, but every date write is guarded: all
  `_has_value(props, ...)` checks (which filter `None`/`""`/`[]`), plus the two
  in the edge-aggregation block (`models.py:1914,1917`) behind `if first_at:` /
  `if last_at:` truthiness. Node dataclasses already type these `Optional[str]`.
  No change needed.
- **Elasticsearch** — `null` is accepted by every date field; `""` is accepted
  only where `ignore_malformed: true`. 11 of the 12 date fields have the flag;
  **`event_time` is the sole exception** (→ plan 077).

## Findings considered and rejected

- **Jira Project/Person, Confluence Person, GitHub Team/Person epoch
  fallbacks**: not bugs. Their source APIs genuinely have no timestamp field, so
  the sentinel is honest. Plan 076 deliberately leaves them unclassified. (GitHub
  Team's `created_at` *is* obtainable via a second PyGithub request, but the
  current absence is not treated as a contract violation — revisit only if team
  dates are needed downstream.)
- **`humanize_duration` "future timestamp → just now"** (`src/domain/timezone.py:67-70`):
  a real bug, but out of scope for this group — no finding-#1 scenario depends on
  it. Not planned here.
- **Date-only strings assumed UTC** (Jira `_date()` `value[:10]`, GitHub repo
  `strftime("%Y-%m-%d")`) shifting the calendar day in the properties panel: a
  real bug, but a concern-#2 issue, not an epoch issue. Not planned here.
- **Two static vs runtime `UI_DATETIME_FORMAT` sources** (`common.py:1005`,
  `scan_status.py:73`): real inconsistency, concern-#2, not planned here.
