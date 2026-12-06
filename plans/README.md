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
| 075 | Compare interaction timestamps as datetimes, not strings | P2 | S | 073 | DONE — uncommitted on `feature/epoch_date_time_fix`; `_ordered_timestamp_bounds` parses before comparing; 8 new tests; mypy 375 files clean; pylint 10.00/10; no new flake8 violations |
| 077 | Make the Elasticsearch `event_time` field tolerate a malformed value | P3 | S | — | DONE — uncommitted on `feature/epoch_date_time_fix`. `event_time` now carries `ignore_malformed: True` (`create_es_indexes.py:73`), matching the other 11 date fields; `create_indexes()` docstring documents the in-place `PUT /<index>/_mapping` for existing indices. New `tests/test_es_mapping_dates.py` enumerates date fields from the mapping, so a future date field added without the flag fails CI; non-vacuity confirmed. Reviewer-verified: mypy 377 files clean; pylint 10.00/10; new tests 2 passed; `flake8` on both changed files exits 0. **Step 4 is pending for the operator** — the live `_mapping` update is not automatable from the create script because existing indices are skipped. One plan defect: its `flake8` done-criterion assumed a clean repo baseline; repo-wide flake8 has 1209 pre-existing errors (identical on a clean tree), none in the changed files — **exclude `flake8` from future done-criteria or scope it to changed files.** |
| 078 | Never fabricate a timestamp — store `NULL` end-to-end | P1 | XL | — | DONE — landed in `384568ad` on `feature/epoch_date_time_fix`. All 17 steps implemented; all gates re-verified by the reviewer (mypy 377 files clean; pylint 10.00/10; unit 3042 passed / 2 skipped; producers 334 passed; integration+server 176 passed / 3 skipped). Migration `327d29b5236c` applied. One non-blocking finding remains for follow-up: the generator still hardcodes the section-8 `event_time ✓` row (spec doc :379, generator :470), which contradicts the model it documents. (The `created_at=""` attribute-site and stale-epoch-comment findings were closed by 081.) Supersedes the deleted 076. |
| 079 | Make simulator GitHub Person relationship targets resolve to the canonical Person | P1 | S | — | DONE — verified on a live acme-small run: bare stubs 515 → 0, stub-held commits 1,653 → 0, all 63 people carry both commit and Jira/Confluence activity |
| 080 | Drop the redundant `Z`-to-`+00:00` replace from ISO parsing | P3 | S | 075 | DONE — uncommitted on `feature/epoch_date_time_fix`. All 14 sites across 10 files swept to a bare `fromisoformat(...)` (no-op on 3.14); the one stale `callbacks.py` comment deleted; four dead locals inlined (3 shape-B, shape-C kept its `str()` wrapper). Reviewer-verified: `grep 'replace("Z"' src/` → no matches; mypy 377 files clean; pylint 10.00/10; targeted files 58 passed; no `except`/`str()`/`.strip()` line touched; diff purely mechanical. 5 new tests pin that `Z` still parses (`parse_source_timestamp`, `_parse_last_modified` — both previously untested). |
| 081 | Never store `""` in a date value — sweep every layer | P2 | L | 078 | DONE — landed in `384568ad`. All 4 layers swept: `_date()` and the Jira/GitHub mapper dicts, the attribute sites, the 14 Neo4j node dataclass annotations, and the tests. Non-vacuity proven (restoring the old `or ""` fails the new tests). Gates: mypy clean, pylint 10.00/10, unit 3043 passed / 2 skipped, producers 334 passed. `pytest -m neo4j` has 5 pre-existing data-drift failures (ES/Neo4j parity + 4 collaboration layers that reference no date field) — unrelated to this change; run `scripts/reconcile_es.py` to clear the parity one. Runtime-safe: all 23 Neo4j date setters stay `_has_value`-guarded; the Confluence body-fetch gate is unaffected. Note `content_hash` changes once for signals carrying an absent date, so a re-scan inserts a new event row (no backfill). |

## Recommended execution order

Three waves, ordered by risk and blast radius — lowest-risk, highest-value first:

**Wave 1 — stop the fabricated-date corruption (Confluence, no schema change).**
073 → 074 → 075. 073 is the root fix (it stops the epoch being written into node
attributes) and is the prerequisite for the other two. 074 and 075 are small and
independent of each other, so they can be done in either order after 073.

**Wave 2 — make future breakage visible.**
077 alone (fully independent, ~1 hour, can be done at any point). Its Step 4 is
an **operator-only** live ES mapping update — the executor must not run it.

**Wave 3 — stop fabricating timestamps.**
078 alone. It is the only plan with an Alembic migration and the only HIGH-risk
one, and it spans both halves in one change: the schema that makes `NULL`
storable, and the producers that emit it. Run it in its own change with the
stack available, and not bundled with Wave 1.

Do **not** run Wave 1 and Wave 3 in the same branch: 073 keeps the epoch for
`event_time` while 078 retires it, and mixing them makes the diff hard to review
and the migration hard to roll back. Wave 1 is DONE, so this no longer blocks.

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
- **076 was deleted and absorbed into 078.** It classified a failed timestamp
  lookup with a `TimestampStatus` enum while *keeping* the epoch sentinel as the
  emitted value. That was over-engineering: the classification is a one-bit
  call-site decision that selects the log level, not a type. **078 now carries
  both rules** — an absent date is `None`/`NULL`, and a missing date that should
  be present is an ERROR plus `None`, never a fabricated value. 078 also picks up
  the three `datetime.now()` fabrication sites 076 never covered
  (`github/map_github.py`, `process_issues.py`, `process_single_pr.py`).
- **072 was deleted.** It held the "keep the epoch sentinel and render it
  'date unknown'" approach; the decision is now to store `NULL` (plan 078). The
  plan that referenced it (073) has been updated — see "Sentinel-module
  relocation — RESOLVED" below. No stale references remain.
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
- **075 is independent of 078 and 074.**
- **075 → 080.** 075 removed the `Z`-to-`+00:00` replace from the one new call
  site it created (`neo4j_db/models.py`) after establishing it is a no-op on
  3.14. 080 finishes the sweep across the 22 remaining pre-existing sites in 17
  files. It depends on 075 only in the sense that 075 set the precedent; the
  edits are independent, so 080 can run at any time. **080 must not touch
  `models.py`** — 075 already cleaned it, and a `replace("Z"` still appearing
  there would mean 075 was reverted.
- **077 is independent of everything else** — it is a schema-mapping hardening
  that came out of verifying null handling across the three stores. It can ship
  at any time.
- **078 is the chosen approach for unknown timestamps** (store `NULL`) and now
  covers the producers too, in one change. Schema side: a Pydantic change, an
  Alembic migration, `NULLS NOT DISTINCT` on the dedup constraint, `NULLS LAST`
  on every ordering, and a rewritten keyset predicate. Producer side: every
  epoch and `now()` fabrication replaced by `None`, with an ERROR only at the
  sites whose source API always returns the field.
- **078 subsumes 076.** There is no separate "make it storable" then "make
  producers emit it" split — 078 does both, because a schema that accepts `NULL`
  while every producer still writes the sentinel would leave the new path
  exercised by tests alone. 078 also depends on 073 having landed for the
  Confluence sites it rewrites; 073 is DONE.
- **079 is independent of 073–078** and of the sentinel work. It is a simulator
  defect: GitHub Person relationship targets carry only the login, so the
  consumer's resolver falls through to a raw canonical key and creates a
  property-less stub. Separate area, can ship at any time.

## Sentinel-module relocation — RESOLVED

Deleting 072 removed the only plan that created
`src/common/activity_signal/sentinel.py`. The decision (**drop the shared
module**) is applied to 073:

- **073** no longer depends on anything. Its edge-timestamp helper compares
  against the producer's own `_EPOCH` local (`confluence/main.py:65`) directly —
  no import.

`src/common/activity_signal/sentinel.py` is **not** to be created, and 078
carries a done-criterion asserting its absence. 078 also deletes the per-producer
`_EPOCH` locals outright, so no sentinel remains anywhere. The
`src/common/activity_signal/timestamp_status.py` module that 076 would have
created is likewise dropped — see the dependency note on 076 above.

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
  the absence is honest. 078 makes them `None` but deliberately logs nothing for
  them — an ERROR there would fire on every scan and train operators to ignore
  the alert. (GitHub Team's `created_at` *is* obtainable via a second PyGithub
  request, but the current absence is not treated as a contract violation —
  revisit only if team dates are needed downstream.)
- **`humanize_duration` "future timestamp → just now"** (`src/domain/timezone.py:67-70`):
  a real bug, but out of scope for this group — no finding-#1 scenario depends on
  it. Not planned here.
- **Date-only strings assumed UTC** (Jira `_date()` `value[:10]`, GitHub repo
  `strftime("%Y-%m-%d")`) shifting the calendar day in the properties panel: a
  real bug, but a concern-#2 issue, not an epoch issue. Not planned here.
- **Two static vs runtime `UI_DATETIME_FORMAT` sources** (`common.py:1005`,
  `scan_status.py:73`): real inconsistency, concern-#2, not planned here.
