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
