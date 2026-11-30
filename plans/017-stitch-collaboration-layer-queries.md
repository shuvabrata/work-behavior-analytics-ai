# Plan 017: Stitch the collaboration layer queries from per-layer sources

## Status

PLANNED — **blocked on plan 016**. Do not start until 016 has landed and its
reconciliation test is green.

## Why this matters

Plan 016 introduces a second Cypher file, `collaboration_explain.cypher`, whose 18
blocks are the scoring query's 18 blocks plus a different projection. Every
layer's traversal, gates and canonicalisation now exist in **two** files.

This is a deliberate, accepted cost (016 decision 1) — it kept a new read-only
feature from touching the query that produces the graph's weights. It is not a
good permanent state. The two files can drift, and drift is silent in the
direction that matters: editing a traversal in one file and not the other makes
the breakdown stop reconciling with the edge weight, which 016's tests catch, but
only for configurations those tests exercise.

This plan removes the duplication by making each layer a single source that both
queries are assembled from.

## Why this is separate, and why it comes second

The refactor touches `collaboration_score.cypher`, which is on the hot path for
every org and ego page load. Blocking a new read-only feature behind a rewrite of
the query that produces the graph's weights inverts the risk. 016's reconciliation
test is the bridge that makes this refactor safe; the refactor then gets its own
regression gate.

## The shape (settled in the 016 interview)

**One file per layer, with section markers** — not two files per layer.

Each layer's body is identical between the two queries: same `MATCH`, same gates,
same canonicalisation `WITH`. Only the projection differs. Splitting into
`reporter_assignee.score.cypher` + `reporter_assignee.explain.cypher` would double
the file count *and* leave the two bodies free to drift — the exact failure this
refactor exists to prevent.

So one file per layer, with markers:

```cypher
// --- shared ---
MATCH (reporter:Person)-[:REPORTED_BY]-(work:Issue)-[:ASSIGNED_TO]-(assignee:Person)
WHERE ...
WITH CASE WHEN ... END AS p1, CASE WHEN ... END AS p2, work
// --- score ---
RETURN p1, p2, count(work) * $weight_reporter_assignee AS sub_score
// --- explain ---
RETURN p1, p2, 'reporter_assignee' AS layer, count(work) AS evidence_count, ...
```

The loader stitches `shared + score` into the scoring query and
`shared + explain` into the explain query.

**The projections are not mechanically uniform.** Layer 3 uses
`count(DISTINCT f)`, layer 1 uses `count(work)`; the `kind` is a `CASE` for the
polymorphic layers; `roles` is present only on the eight directional layers. So
the projection is layer-specific text, not a template — which is why this is
marker-based assembly rather than a parameterised generator.

## Not yet planned in detail

This file records the shape and the blocking relationship. A full plan — file
layout, loader changes, the assembly/verification steps, and the regression gate —
should be written when 016 lands, against the tree as it then stands, rather than
guessed at now.

The gate it will need: **the assembled scoring query must be byte-identical to the
pre-refactor file**, and the assembled explain query must be byte-identical to
016's file. That is a stronger and simpler check than any behavioural test, and it
makes the refactor verifiable by inspection.

## Related

- Plan 016 — the explain API and UI this refactor follows.
- `docs/design/collaboration-network-design.md` §2.3 (layers as isolated signals)
  and §9.1 (adding a layer) — both describe the layer taxonomy as the contract, and
  §9.1 will need updating to name the per-layer files as the place a layer is
  defined.
- `tests/z_collab_validation/` — runs each layer in isolation against live Neo4j;
  the natural regression suite for a refactor that must not change any layer's
  behaviour.
