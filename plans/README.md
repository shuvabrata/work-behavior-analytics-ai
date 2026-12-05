# Implementation Plans

Index of plans in `plans/`. A completed plan is removed when it lands, so an absent number means shipped.

| Plan | Title | Priority | Effort | Depends on | Status |
|------|-------|----------|--------|------------|--------|
| 069 | Make Person creation race-safe across concurrent queue consumers | P1 | S | 070 | DONE — implemented, all gates green (unit 2946 passed; live race passes; non-vacuousness confirmed) |
| 070 | Stop silently dropping Neo4j writes — ISO datetimes and merge errors | P1 | M | — | DONE |
| 071 | Make simulated Confluence page versions chronological | P2 | S | — | DONE — 0 inverted on acme-small (396) and acme-default (4141); 7 new tests; unit 2953 passed |
| 068 | Rebuild the simulation as a first-class ActivitySignal producer | P2 | XL | 069, 070 | Steps 1–3, 4a, 4c DONE (packaging, docs, README; Step 3 DLQ 0 on the sim stack). Step 4b DEFERRED — full acme-default run is ~15 h at the measured ~11–12 signals/s |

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
