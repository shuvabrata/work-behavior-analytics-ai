"""Unit tests for the collaboration edge-explain API.

These pin the two halves of decision 9 — that the output-only gates
(``min_pair_score``, ``exclude_bots``, ``focus_id``) are *reported* but never
*bound* to Cypher — plus the arithmetic and the all-18-always invariant of
:func:`build_layer_breakdown`.

The declaration half (that the route accepts the gates so the caller's values
reach the response) lives in ``tests/test_collaboration_endpoints.py``. The
binding half is here: :func:`get_collaboration_explain` is called directly with
``execute_cypher_query`` patched, and the fake asserts the gate keys are absent
from the parameters it is handed.
"""

from __future__ import annotations

import math
from typing import Any

import pytest

from api.analytics.collaboration.explain import OUTPUT_ONLY_GATES, build_layer_breakdown
from api.api.graph.v1 import service as graph_service
from domain.collaboration.config import (
    DEFAULT_LAYER_WEIGHTS,
    LAYER_DAMPING,
    LAYER_ORDER,
    LAYER_UNITS,
    CollaborationNetworkConfig,
)

pytestmark = pytest.mark.unit


# The 15 layers whose scoring expression is already DISTINCT. Layers 1, 2 and 5
# count plainly, so artifacts_total may legitimately fall below evidence_count.
_DISTINCT_LAYERS = {
    layer for layer in LAYER_ORDER if LAYER_DAMPING[layer] == "log"
}
_PLAIN_COUNT_LAYERS = {"reporter_assignee", "pr_reviews", "explicit_review_requests"}


def _person_record(wba_id: str, name: str) -> dict[str, Any]:
    return {"id": wba_id, "name": name}


def _layer_record(
    layer: str,
    evidence_count: int,
    artifacts_total: int | None = None,
    artifacts: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    if artifacts_total is None:
        artifacts_total = evidence_count
    if artifacts is None:
        artifacts = [
            {"kind": "Issue", "wba_id": f"{layer}::{i}", "label": f"artifact {i}"}
            for i in range(min(evidence_count, artifacts_total))
        ]
    return {
        "layer": layer,
        "p1": _person_record("github::Person::a", "Alice"),
        "p2": _person_record("github::Person::b", "Bob"),
        "evidence_count": evidence_count,
        "artifacts": artifacts,
        "artifacts_total": artifacts_total,
    }


def _config(**overrides: Any) -> CollaborationNetworkConfig:
    return CollaborationNetworkConfig(**overrides)


# ---------------------------------------------------------------------------
# Taxonomy completeness
# ---------------------------------------------------------------------------

def test_layer_damping_covers_every_layer_exactly() -> None:
    """LAYER_DAMPING keys match LAYER_ORDER with no missing or extra keys."""
    assert set(LAYER_DAMPING) == set(LAYER_ORDER)


def test_layer_units_covers_every_layer_exactly() -> None:
    """LAYER_UNITS keys match LAYER_ORDER with no missing or extra keys."""
    assert set(LAYER_UNITS) == set(LAYER_ORDER)


# ---------------------------------------------------------------------------
# Arithmetic
# ---------------------------------------------------------------------------

def test_raw_layer_sub_score_is_count_times_weight() -> None:
    """A raw layer's sub_score is evidence_count * weight, with no damping."""
    config = _config(weights={**DEFAULT_LAYER_WEIGHTS, "reporter_assignee": 2.0})
    records = [_layer_record("reporter_assignee", evidence_count=4)]
    breakdown = {layer.key: layer for layer in build_layer_breakdown(records, config)}

    layer = breakdown["reporter_assignee"]
    assert layer.damping == "raw"
    assert layer.raw_score == 4.0
    assert layer.sub_score == pytest.approx(8.0)


def test_log_layer_sub_score_matches_hand_computed_value() -> None:
    """A log layer's sub_score is log(count + 1) * weight (asserted independently)."""
    config = _config(weights={**DEFAULT_LAYER_WEIGHTS, "shared_file_commits": 5.0})
    records = [_layer_record("shared_file_commits", evidence_count=9)]
    breakdown = {layer.key: layer for layer in build_layer_breakdown(records, config)}

    layer = breakdown["shared_file_commits"]
    assert layer.damping == "log"
    # Hand-computed: ln(9 + 1) * 5 == 11.512925..., not read back from the impl.
    assert layer.sub_score == pytest.approx(math.log(10.0) * 5.0)


def test_zero_evidence_yields_zero_for_both_damping_modes() -> None:
    """log(0 + 1) == 0, so a zero-count layer contributes zero without a special case."""
    config = _config()
    breakdown = {layer.key: layer for layer in build_layer_breakdown([], config)}

    raw_layer = breakdown["pr_reviews"]
    log_layer = breakdown["shared_file_commits"]
    assert raw_layer.damping == "raw" and log_layer.damping == "log"
    assert raw_layer.evidence_count == 0 and raw_layer.sub_score == 0.0
    assert log_layer.evidence_count == 0 and log_layer.sub_score == 0.0


# ---------------------------------------------------------------------------
# All 18 always present; disabled vs. empty
# ---------------------------------------------------------------------------

def test_all_eighteen_layers_always_present() -> None:
    """The breakdown has exactly len(LAYER_ORDER) entries, whatever the query returned."""
    breakdown = build_layer_breakdown([], _config())
    assert [layer.key for layer in breakdown] == list(LAYER_ORDER)
    assert len(breakdown) == len(LAYER_ORDER)


def test_disabled_layer_is_distinguishable_from_enabled_empty_layer() -> None:
    """A disabled layer reports enabled=false and sub_score=0, unlike an enabled empty one."""
    config = _config(enabled_layers=["pr_reviews"])
    breakdown = {layer.key: layer for layer in build_layer_breakdown([], config)}

    disabled = breakdown["reporter_assignee"]
    enabled_empty = breakdown["pr_reviews"]

    assert disabled.enabled is False and disabled.sub_score == 0.0
    assert enabled_empty.enabled is True and enabled_empty.sub_score == 0.0
    assert disabled.enabled != enabled_empty.enabled


def test_disabled_layer_with_evidence_scores_zero() -> None:
    """If a layer is disabled but the query still returned it, it contributes nothing."""
    config = _config(enabled_layers=["pr_reviews"])
    records = [_layer_record("reporter_assignee", evidence_count=7)]
    breakdown = {layer.key: layer for layer in build_layer_breakdown(records, config)}

    layer = breakdown["reporter_assignee"]
    assert layer.enabled is False
    assert layer.evidence_count == 7
    assert layer.sub_score == 0.0


# ---------------------------------------------------------------------------
# artifacts_total vs evidence_count
# ---------------------------------------------------------------------------

def test_artifacts_total_never_exceeds_evidence_count() -> None:
    """Every layer satisfies artifacts_total <= evidence_count."""
    records = [_layer_record(layer, evidence_count=5) for layer in LAYER_ORDER]
    breakdown = build_layer_breakdown(records, _config())

    over = [
        (layer.key, layer.artifacts_total, layer.evidence_count)
        for layer in breakdown
        if layer.artifacts_total > layer.evidence_count
    ]
    assert over == []


def test_artifacts_total_above_evidence_is_carried_through_not_raised() -> None:
    """The distinct count exceeding the raw count is a property of whatever
    Neo4j returns, not a programmer invariant — so it must not raise. The row is
    carried through with both numbers exactly as reported."""
    records = [
        _layer_record("shared_file_commits", evidence_count=2, artifacts_total=5)
    ]
    breakdown = {
        layer.key: layer for layer in build_layer_breakdown(records, _config())
    }

    layer = breakdown["shared_file_commits"]
    assert layer.evidence_count == 2
    assert layer.artifacts_total == 5
    # sub_score still derives from evidence_count, not the rewritten distinct count.
    assert layer.sub_score == math.log(2 + 1) * _config().weights["shared_file_commits"]


def test_distinct_layers_have_equality_but_plain_count_layer_may_diverge() -> None:
    """Equality for DISTINCT layers; a measured divergence for a plain-count layer survives."""
    records = [_layer_record(layer, evidence_count=4) for layer in _DISTINCT_LAYERS]
    # Layer 2 diverges: 3 evidence, 2 distinct artifacts (both review relations).
    records.append(
        _layer_record(
            "pr_reviews",
            evidence_count=3,
            artifacts_total=2,
            artifacts=[
                {"kind": "PullRequest", "wba_id": "pr::1", "label": "pr 1"},
                {"kind": "PullRequest", "wba_id": "pr::2", "label": "pr 2"},
            ],
        )
    )
    breakdown = {layer.key: layer for layer in build_layer_breakdown(records, _config())}

    for layer_key in _DISTINCT_LAYERS:
        assert breakdown[layer_key].artifacts_total == breakdown[layer_key].evidence_count

    divergent = breakdown["pr_reviews"]
    assert divergent.evidence_count == 3
    assert divergent.artifacts_total == 2
    assert divergent.artifacts_total <= divergent.evidence_count


def test_truncated_marker_set_when_artifacts_capped() -> None:
    """truncated is true iff the artifact list is shorter than artifacts_total."""
    artifacts = [{"kind": "Issue", "wba_id": f"i::{i}", "label": f"i {i}"} for i in range(2)]
    records = [
        _layer_record(
            "pr_reviews",
            evidence_count=5,
            artifacts_total=5,
            artifacts=artifacts,
        )
    ]
    breakdown = {layer.key: layer for layer in build_layer_breakdown(records, _config())}

    assert breakdown["pr_reviews"].truncated is True
    assert breakdown["shared_file_commits"].truncated is False


# ---------------------------------------------------------------------------
# 3c: artifact url round-trip
# ---------------------------------------------------------------------------

def test_artifact_url_round_trips_when_present() -> None:
    """An artifact carrying a ``url`` yields it on the response model."""
    artifacts = [
        {
            "kind": "File",
            "wba_id": "github::File::src/a.py",
            "label": "src/a.py",
            "url": "https://github.com/org/repo/blob/main/src/a.py",
        }
    ]
    records = [_layer_record("shared_file_commits", evidence_count=1, artifacts=artifacts)]
    breakdown = {layer.key: layer for layer in build_layer_breakdown(records, _config())}

    assert breakdown["shared_file_commits"].artifacts[0].url == (
        "https://github.com/org/repo/blob/main/src/a.py"
    )


def test_artifact_url_absent_yields_none_not_the_string_none() -> None:
    """A missing ``url`` must be ``None`` — a naive ``str()`` produces the
    string ``"None"``, which would render a dead external link in the modal."""
    artifacts = [{"kind": "Sprint", "wba_id": "jira::Sprint::1", "label": "Sprint 1"}]
    records = [_layer_record("sprint_coworkers", evidence_count=1, artifacts=artifacts)]
    breakdown = {layer.key: layer for layer in build_layer_breakdown(records, _config())}

    url = breakdown["sprint_coworkers"].artifacts[0].url
    assert url is None
    assert url != "None"


def test_artifact_explicit_null_url_yields_none() -> None:
    """The query emits ``url: null`` for an artifact without one; that is None."""
    artifacts = [
        {"kind": "Issue", "wba_id": "github::Issue::1", "label": "iss", "url": None}
    ]
    records = [_layer_record("github_issue_co_commenters", evidence_count=1, artifacts=artifacts)]
    breakdown = {
        layer.key: layer for layer in build_layer_breakdown(records, _config())
    }

    assert breakdown["github_issue_co_commenters"].artifacts[0].url is None


# ---------------------------------------------------------------------------
# Reconciliation
# ---------------------------------------------------------------------------

def test_sum_of_sub_scores_is_the_total_weight() -> None:
    """sum(sub_score over enabled layers) == total_weight — asserted directly."""
    config = _config()
    records = [
        _layer_record("reporter_assignee", evidence_count=2),
        _layer_record("pr_reviews", evidence_count=3),
        _layer_record("shared_file_commits", evidence_count=9),
    ]
    breakdown = build_layer_breakdown(records, config)

    total = sum(layer.sub_score for layer in breakdown if layer.enabled)
    expected = (
        2.0 * config.weights["reporter_assignee"]
        + 3.0 * config.weights["pr_reviews"]
        + math.log(10.0) * config.weights["shared_file_commits"]
    )
    assert total == pytest.approx(expected)


# ---------------------------------------------------------------------------
# Decision 9: output-only gates are never bound
# ---------------------------------------------------------------------------

def test_output_only_gates_are_absent_from_cypher_parameters(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The service-level half of decision 9: the gate keys never reach Cypher."""
    seen: dict[str, Any] = {}

    def fake_execute(query: str, timeout: int = 30, parameters: Any = None) -> list[dict[str, Any]]:
        seen["parameters"] = parameters
        return [_layer_record("reporter_assignee", evidence_count=2)]

    # service.py imports execute_cypher_query as a module-level name, so patching
    # the module attribute of the service is what takes effect.
    monkeypatch.setattr(graph_service, "execute_cypher_query", fake_execute)

    config = _config(min_pair_score=42.5, exclude_bots=False, focus_id="github::Person::focus")
    graph_service.get_collaboration_explain(
        "github::Person::a", "github::Person::b", config, artifact_limit=10
    )

    params = seen["parameters"]
    assert set(OUTPUT_ONLY_GATES).isdisjoint(params), (
        f"output-only gates leaked into Cypher parameters: "
        f"{sorted(set(OUTPUT_ONLY_GATES) & set(params))}"
    )
    # The definitional parameters did make it through.
    assert params["person_a"] == "github::Person::a"
    assert params["person_b"] == "github::Person::b"
    assert params["artifact_limit"] == 10
    assert params["lookback_days"] == config.lookback_days


def test_output_only_gates_are_reported_with_callers_values(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The reported half of decision 9: gates echo the caller even with no rows."""
    def fake_execute(query: str, timeout: int = 30, parameters: Any = None) -> list[dict[str, Any]]:
        # Return a single non-zero row so the pair is not treated as absent, but
        # the reported gates must still reflect the caller's values.
        return [_layer_record("pr_reviews", evidence_count=1)]

    monkeypatch.setattr(graph_service, "execute_cypher_query", fake_execute)

    config = _config(min_pair_score=99.0, exclude_bots=False)
    response = graph_service.get_collaboration_explain(
        "github::Person::a", "github::Person::b", config
    )

    assert response.gates.min_pair_score == 99.0
    assert response.gates.exclude_bots is False
    assert response.gates.pair_meets_min_score is False  # small weight < 99.0


def test_no_evidence_raises_data_unavailable(monkeypatch: pytest.MonkeyPatch) -> None:
    """An empty result set is a CollaborationDataUnavailable, not an empty response."""
    from domain.collaboration.errors import CollaborationDataUnavailable

    monkeypatch.setattr(graph_service, "execute_cypher_query", lambda *a, **k: [])

    with pytest.raises(CollaborationDataUnavailable):
        graph_service.get_collaboration_explain(
            "github::Person::a", "github::Person::b", _config()
        )


def test_bot_flags_use_endswith_bot_marker(monkeypatch: pytest.MonkeyPatch) -> None:
    """The bot flags mirror the scoring query's own name.endswith('[bot]') test."""
    def fake_execute(query: str, timeout: int = 30, parameters: Any = None) -> list[dict[str, Any]]:
        record = _layer_record("pr_reviews", evidence_count=1)
        record["p1"] = _person_record("github::Person::a", "dependabot[bot]")
        record["p2"] = _person_record("github::Person::b", "Bob")
        return [record]

    monkeypatch.setattr(graph_service, "execute_cypher_query", fake_execute)
    response = graph_service.get_collaboration_explain(
        "github::Person::a", "github::Person::b", _config()
    )

    assert response.gates.person_a_is_bot is True
    assert response.gates.person_b_is_bot is False


def test_plain_count_layers_are_the_expected_set() -> None:
    """Guard: the three plain-count layers are exactly 1, 2 and 5 (the divergence risk)."""
    assert _PLAIN_COUNT_LAYERS == {
        "reporter_assignee",
        "pr_reviews",
        "explicit_review_requests",
    }
    assert _DISTINCT_LAYERS == set(LAYER_ORDER) - _PLAIN_COUNT_LAYERS
