# Implementation Plans

Index of plans in `plans/`. A completed plan is removed when it lands, so an absent number means shipped.

| Plan | Title | Priority | Effort | Depends on | Status |
|------|-------|----------|--------|------------|--------|
| 069 | Make Person creation race-safe across concurrent queue consumers | P1 | S | — | TODO |
| 070 | Stop silently dropping Neo4j writes — ISO datetimes and merge errors | P1 | M | — | TODO |
| 068 | Rebuild the simulation as a first-class ActivitySignal producer | P2 | XL | 069, 070 | BLOCKED at Step 3 — publisher built; live run exposed the two consumer defects fixed by 069/070. Resume Step 3 after both land |

## Dependency notes

- 068 Step 3 cannot pass its "DLQ empty" and sink-verification gates until 069
  (Person email race) and 070 (Repository date parse + swallowed write errors)
  are done. Resume `execute 068` at Step 3 afterwards.
- 069 and 070 are independent and may land in either order; both are small.
