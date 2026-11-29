"""Per-layer validation of the collaboration score Cypher query against live Neo4j.

Requires a live Neo4j instance.

Each test isolates one collaboration layer by enabling only that layer, runs the
full query against the live graph, and asserts at least one person-pair is
returned. Results are collected and written to tests/collab_validation/results/
as timestamped HTML and JSON reports via the conftest.py session hook.

Run:
    pytest tests/collab_validation/ -v
"""

import time
from pathlib import Path
from typing import Any

import pytest

from domain.collaboration.config import CollaborationNetworkConfig, LAYER_ORDER
from api.analytics.collaboration.queries_loader import load_collaboration_explain_query
from api.api.graph.v1.query import execute_cypher_query
from api.settings import settings


pytestmark = [pytest.mark.integration, pytest.mark.neo4j]

#: A warm explain query must return well inside this bound. Before the pair
#: predicate was pushed into each MATCH, a heavy pair took ~8 s because every
#: pair in the graph was expanded before the filter; the fix bounds it to the two
#: requested people. The bound is deliberately loose (a warm run is ~40 ms) so it
#: catches a regression to whole-graph expansion without flaking on a slow host.
_HEAVY_QUERY_BOUND_MS = 2000

_QUERY_PATH = (
    Path(__file__).resolve().parent.parent.parent
    / "src"
    / "api"
    / "analytics"
    / "collaboration"
    / "queries"
    / "collaboration_score.cypher"
)


def _to_cypher_literal(value: Any) -> str:
    """Convert Python values to Cypher literal syntax for debug rendering."""
    if isinstance(value, bool):
        return "true" if value else "false"
    if value is None:
        return "null"
    if isinstance(value, str):
        escaped = value.replace("\\", "\\\\").replace("'", "\\'")
        return f"'{escaped}'"
    if isinstance(value, (int, float)):
        return str(value)
    if isinstance(value, list):
        return "[" + ", ".join(_to_cypher_literal(item) for item in value) + "]"
    return repr(value)


def _render_query(query: str, parameters: dict[str, Any]) -> str:
    """Render a query with parameters inlined for human-readable debugging."""
    rendered = query
    for key in sorted(parameters.keys(), key=len, reverse=True):
        rendered = rendered.replace(f"${key}", _to_cypher_literal(parameters[key]))
    return rendered


@pytest.mark.parametrize("layer", LAYER_ORDER)
def test_each_layer_returns_data(layer: str, track_result):
    """Validate each collaboration layer returns at least one person-pair from Neo4j."""
    query = _QUERY_PATH.read_text(encoding="utf-8")

    config = CollaborationNetworkConfig.from_query_values(
        {
            "layers": layer,
            "lookback_days": 90,
            "min_pair_score": 1,
            "exclude_bots": True,
        }
    )

    parameters = config.to_cypher_parameters()
    rendered_query = _render_query(query, parameters)

    print("\n" + "=" * 90)
    print(f"[LAYER] {layer}")
    print("[QUERY - RENDERED]")
    print(rendered_query)
    print("=" * 90)

    t0 = time.time()
    records = execute_cypher_query(
        query,
        timeout=settings.NEO4J_QUERY_TIMEOUT,
        parameters=parameters,
    )
    elapsed_ms = int((time.time() - t0) * 1000)

    passed = bool(records)
    track_result({
        "layer": layer,
        "status": "PASS" if passed else "FAIL",
        "row_count": len(records),
        "elapsed_ms": elapsed_ms,
        "message": f"{len(records)} pairs found" if passed else "No rows returned",
    })

    assert passed, (
        f"Single-layer query returned no rows for layer '{layer}'. "
        "This indicates either no activity exists in the last 90 days for that layer "
        "or data relationships/timestamps are missing for that signal."
    )


def _find_pair_for_layer(layer: str) -> tuple[str, str] | None:
    """Return one (person_a, person_b) pair the scoring query returns for this layer."""
    config = CollaborationNetworkConfig.from_query_values(
        {"layers": layer, "lookback_days": 90, "min_pair_score": 1, "exclude_bots": True}
    )
    query = _QUERY_PATH.read_text(encoding="utf-8")
    records = execute_cypher_query(
        query,
        timeout=settings.NEO4J_QUERY_TIMEOUT,
        parameters=config.to_cypher_parameters(),
    )
    if not records:
        return None
    first = records[0]
    return str(first["person1_wba_id"]), str(first["person2_wba_id"])


@pytest.mark.parametrize("layer", LAYER_ORDER)
def test_explain_query_isolates_each_layer(layer: str, track_result):
    """For each layer, the explain query returns non-zero evidence for a pair the score returns.

    This isolates the new query the same way ``test_each_layer_returns_data``
    isolates the scoring query: enable one layer, take a pair the scoring query
    already reports for it, and confirm the explain block reports the same layer
    with a non-zero ``evidence_count``. It separates "the explain query is wrong"
    from "there is simply no activity".
    """
    pair = _find_pair_for_layer(layer)
    if pair is None:
        track_result({
            "layer": layer,
            "status": "FAIL",
            "row_count": 0,
            "elapsed_ms": 0,
            "message": "scoring query returned no pair for this layer to explain",
        })
        pytest.skip(f"no scoring-query pair available for layer '{layer}'")

    person_a, person_b = pair
    config = CollaborationNetworkConfig.from_query_values(
        {"layers": layer, "lookback_days": 90, "min_pair_score": 1, "exclude_bots": True}
    )
    query = load_collaboration_explain_query()
    params = {
        key: value
        for key, value in config.to_cypher_parameters().items()
        if key not in {"min_pair_score", "exclude_bots", "focus_id"}
    }
    params.update(person_a=person_a, person_b=person_b, artifact_limit=25)

    t0 = time.time()
    records = execute_cypher_query(
        query,
        timeout=settings.NEO4J_QUERY_TIMEOUT,
        parameters=params,
    )
    elapsed_ms = int((time.time() - t0) * 1000)

    layer_rows = [record for record in records if record["layer"] == layer]
    evidence = int(layer_rows[0]["evidence_count"]) if layer_rows else 0
    passed = evidence > 0

    track_result({
        "layer": layer,
        "status": "PASS" if passed else "FAIL",
        "row_count": len(layer_rows),
        "elapsed_ms": elapsed_ms,
        "message": (
            f"{person_a} / {person_b}: evidence_count={evidence}"
            if passed
            else f"explain returned no evidence for the scoring pair {person_a} / {person_b}"
        ),
    })

    assert passed, (
        f"Explain query returned no evidence for layer '{layer}' on pair "
        f"{person_a} / {person_b} that the scoring query does report."
    )


def _explain_params(person_a: str, person_b: str) -> dict[str, Any]:
    """The explain query's bound params for a pair, minus the output-only gates."""
    config = CollaborationNetworkConfig.from_query_values(
        {"lookback_days": 90, "min_pair_score": 1, "exclude_bots": True}
    )
    params = {
        key: value
        for key, value in config.to_cypher_parameters().items()
        if key not in {"min_pair_score", "exclude_bots", "focus_id"}
    }
    params.update(person_a=person_a, person_b=person_b, artifact_limit=25)
    return params


def _time_explain(query: str, person_a: str, person_b: str) -> tuple[int, int]:
    """Run the explain query for a pair once the plan cache is warm."""
    params = _explain_params(person_a, person_b)
    execute_cypher_query(query, timeout=settings.NEO4J_QUERY_TIMEOUT, parameters=params)
    t0 = time.time()
    records = execute_cypher_query(
        query, timeout=settings.NEO4J_QUERY_TIMEOUT, parameters=params
    )
    return int((time.time() - t0) * 1000), len(records)


def test_explain_query_filters_before_expanding(track_result):
    """The pair predicate is inside each MATCH, so a nonexistent pair is not
    slower than a heavy one.

    The defect this guards: with the predicate applied only *after* the
    traversal, Neo4j expands every pair in the graph before filtering, so a
    nonexistent pair costs the same as (or more than) a heavy real pair. Once
    the filter is inside the MATCH, a nonexistent pair short-circuits and comes
    back at least as fast as any real pair.
    """
    scoring_query = _QUERY_PATH.read_text(encoding="utf-8")
    scoring_config = CollaborationNetworkConfig.from_query_values(
        {"lookback_days": 90, "min_pair_score": 0, "exclude_bots": False}
    )
    rows = execute_cypher_query(
        scoring_query,
        timeout=settings.NEO4J_QUERY_TIMEOUT,
        parameters=scoring_config.to_cypher_parameters(),
    )
    if not rows:
        pytest.skip("no collaboration pairs in the graph to time")

    heaviest = max(rows, key=lambda r: float(r["total_collaboration_score"]))
    heavy_a = str(heaviest["person1_wba_id"])
    heavy_b = str(heaviest["person2_wba_id"])

    query = load_collaboration_explain_query()
    heavy_ms, heavy_rows = _time_explain(query, heavy_a, heavy_b)
    missing_ms, missing_rows = _time_explain(
        query, "nonexistent-person-aaa", "nonexistent-person-bbb"
    )

    passed = (
        missing_ms <= heavy_ms
        and missing_rows == 0
        and heavy_rows > 0
        and heavy_ms < _HEAVY_QUERY_BOUND_MS
    )
    track_result({
        "layer": "(latency)",
        "status": "PASS" if passed else "FAIL",
        "row_count": heavy_rows,
        "elapsed_ms": heavy_ms,
        "message": (
            f"heavy={heavy_ms}ms ({heavy_a}/{heavy_b}), "
            f"nonexistent={missing_ms}ms, missing_faster={missing_ms <= heavy_ms}, "
            f"bound={_HEAVY_QUERY_BOUND_MS}ms"
        ),
    })

    assert missing_rows == 0 and heavy_rows > 0, (
        f"heavy pair returned {heavy_rows} rows, nonexistent {missing_rows}"
    )
    assert missing_ms <= heavy_ms, (
        f"nonexistent pair took {missing_ms}ms, heavy pair {heavy_ms}ms — "
        "the pair filter is not bounding the expansion inside the MATCH"
    )
    assert heavy_ms < _HEAVY_QUERY_BOUND_MS, (
        f"heavy pair took {heavy_ms}ms, over the {_HEAVY_QUERY_BOUND_MS}ms bound — "
        "the pair filter is not bounding the expansion"
    )
