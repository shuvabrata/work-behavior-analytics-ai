"""Unit tests for the collaboration edge Explain modal.

The renderer (:func:`build_explain_content`) is pure, so it is tested on
fabricated responses.  The callback is driven directly — the transport is
stubbed and the *real* registered callback is invoked — rather than inferring
behaviour from its decorator's structure (the repo's practice for wiring tests).
"""

from __future__ import annotations

from typing import Any

import pytest
from dash.exceptions import PreventUpdate

from ui.api_client import ApiError
from ui.components import collaboration_explain as explain_ui
from ui.components.collaboration_explain import (
    build_explain_content,
    build_explain_modal,
    register_explain_modal_callbacks,
)


pytestmark = pytest.mark.unit


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _iter(component: Any):
    """Yield every component in a Dash component tree, depth-first."""
    yield component
    children = getattr(component, "children", None)
    if children is None:
        return
    if not isinstance(children, (list, tuple)):
        children = [children]
    for child in children:
        yield from _iter(child)


def _ids(component: Any) -> set[Any]:
    return {c.id for c in _iter(component) if getattr(c, "id", None) is not None}


def _text(component: Any) -> str:
    """Concatenate every string/int leaf of a component tree."""
    if isinstance(component, (str, int, float)):
        return str(component)
    children = getattr(component, "children", None)
    if children is None:
        return ""
    if not isinstance(children, (list, tuple)):
        children = [children]
    return " ".join(_text(child) for child in children)


def _has_danger_alert(component: Any) -> bool:
    """True if any ``dbc.Alert`` with ``color == 'danger'`` is in the tree."""
    import dash_bootstrap_components as dbc

    return any(
        isinstance(c, dbc.Alert) and c.color == "danger" for c in _iter(component)
    )


def _layer(
    key: str,
    evidence_count: int = 1,
    *,
    weight: float = 3.0,
    sub_score: float = 3.0,
    artifacts_total: int | None = None,
    artifacts: list[dict[str, Any]] | None = None,
    enabled: bool = True,
    unit: str = "pull requests",
) -> dict[str, Any]:
    return {
        "key": key,
        "label": key.replace("_", " ").title(),
        "enabled": enabled,
        "weight": weight,
        "damping": "log",
        "unit": unit,
        "evidence_count": evidence_count,
        "raw_score": float(evidence_count),
        "sub_score": sub_score,
        "artifacts": artifacts if artifacts is not None else [],
        "artifacts_total": artifacts_total if artifacts_total is not None else evidence_count,
        "truncated": False,
    }


def _response(layers: list[dict[str, Any]], total_weight: float = 0.0) -> dict[str, Any]:
    return {
        "person_a": {"wba_id": "github::Person::a", "name": "Alice"},
        "person_b": {"wba_id": "github::Person::b", "name": "Bob"},
        "total_weight": total_weight,
        "layers": layers,
        "gates": {
            "lookback_days": 90,
            "min_pair_score": 1.0,
            "exclude_bots": True,
            "excluded_file_suffixes": [],
            "pair_meets_min_score": True,
            "person_a_is_bot": False,
            "person_b_is_bot": False,
        },
        "config": {},
    }


# ---------------------------------------------------------------------------
# build_explain_modal — ids
# ---------------------------------------------------------------------------

def test_modal_declares_prefixed_ids() -> None:
    modal = build_explain_modal("collab")
    ids = _ids(modal)
    assert "collab-explain-modal" in ids
    assert "collab-explain-body" in ids
    assert "collab-explain-store" in ids


def test_modal_does_not_own_the_link_id() -> None:
    """The link id belongs to the shared panel; a second element with it would
    raise a Dash duplicate-id error when the panel renders."""
    modal = build_explain_modal("ego")
    assert "ego-explain-link" not in _ids(modal)


def test_modal_is_closed_and_scrollable() -> None:
    modal = build_explain_modal("collab")
    assert modal.is_open is False
    assert modal.scrollable is True


def test_modal_body_is_wrapped_in_loading() -> None:
    from dash import dcc

    modal = build_explain_modal("collab")
    assert any(isinstance(c, dcc.Loading) for c in _iter(modal))


# ---------------------------------------------------------------------------
# build_explain_content — purity and rendering
# ---------------------------------------------------------------------------

def test_render_all_layers_present() -> None:
    """Every layer with a non-zero contribution is rendered; zero-score ones are
    not rows in the body but are accounted for in the hidden footer."""
    layers = [_layer(f"layer_{i}", sub_score=float(i)) for i in range(18)]
    div = build_explain_content(_response(layers, total_weight=sum(range(18))))
    text = _text(div)
    for i in range(1, 18):
        assert f"Layer {i}" in text
    # layer_0 has sub_score 0.0 — filtered from the body.
    assert "Layer 0 " not in text
    assert "hidden" in text


def test_render_shows_total_and_names() -> None:
    div = build_explain_content(_response([_layer("pr_reviews", sub_score=9.0)], total_weight=9.0))
    text = _text(div)
    assert "Alice" in text
    assert "Bob" in text
    assert "9.0" in text


def test_render_labels_the_total_as_the_raw_weight() -> None:
    """The modal must distinguish the raw score from the 0-100 normalized weight,
    or a user reads the wrong figure as 'the weight'."""
    div = build_explain_content(_response([_layer("pr_reviews", sub_score=9.0)], total_weight=9.0))
    text = _text(div)
    assert "raw collaboration score" in text
    assert "0-100" in text


def test_render_row_shows_count_times_weight() -> None:
    layer = _layer("pr_reviews", evidence_count=3, weight=3.0, sub_score=9.0)
    div = build_explain_content(_response([layer], total_weight=9.0))
    text = _text(div)
    assert "3 pull requests" in text
    assert "× 3.0 = 9.0" in text


def test_render_zero_count_layer_is_absent_and_counted_in_footer() -> None:
    layer = _layer("epic_overlap", evidence_count=0, weight=1.0, sub_score=0.0, unit="epics")
    div = build_explain_content(_response([layer], total_weight=0.0))
    text = _text(div)
    assert "Epic Overlap" not in text
    assert "1 layer(s) with no contribution hidden" in text
    assert "1 with no activity" in text


def test_render_zero_weight_layer_with_activity_is_not_reported_as_no_activity() -> None:
    """A layer with real evidence but a 0.0 weight contributes nothing yet has
    activity — claiming "no activity" would tell the user something untrue about
    their own graph."""
    layer = _layer("shared_file_commits", evidence_count=12, weight=0.0, sub_score=0.0)
    div = build_explain_content(_response([layer], total_weight=0.0))
    text = _text(div)
    assert "Shared File Commits" not in text
    assert "1 layer(s) with no contribution hidden" in text
    assert "1 zero weight" in text
    assert "no activity" not in text


def test_render_disabled_layer_is_hidden_but_tallied() -> None:
    """A disabled layer is filtered from the body and counted in the footer's
    disabled tally — it must not silently vanish with no record."""
    layer = _layer("epic_overlap", evidence_count=0, enabled=False, sub_score=0.0)
    div = build_explain_content(_response([layer], total_weight=0.0))
    text = _text(div)
    assert "Epic Overlap" not in text
    assert "1 layer(s) with no contribution hidden" in text
    assert "1 disabled" in text


def test_render_all_zero_pair_renders_explicit_message() -> None:
    """An all-zero pair filters to nothing; the modal must say so rather than
    render an empty body."""
    layers = [_layer(f"layer_{i}", evidence_count=0, sub_score=0.0) for i in range(3)]
    div = build_explain_content(_response(layers, total_weight=0.0))
    text = _text(div)
    assert "No layer contributed to this pair's score." in text
    assert "hidden" in text


def test_render_roles_appear_on_artifact() -> None:
    artifact = {
        "kind": "PullRequest",
        "wba_id": "github::PullRequest::1",
        "label": "Fix the bug",
        "roles": [{"person": "a", "role": "reviewer"}, {"person": "b", "role": "author"}],
    }
    layer = _layer("pr_reviews", evidence_count=1, sub_score=3.0, artifacts=[artifact])
    div = build_explain_content(_response([layer], total_weight=3.0))
    text = _text(div)
    assert "Fix the bug" in text
    assert "reviewer" in text
    assert "author" in text


def _style_values(component: Any, key: str) -> list[str]:
    return [
        c.style[key] for c in _iter(component)
        if getattr(c, "style", None) and key in c.style
    ]


def test_row_accent_bar_uses_artifact_kind_colour() -> None:
    """A layer row carries a 4px left border coloured by its dominant kind."""
    from ui.styles import TOKENS

    artifacts = [
        {"kind": "PullRequest", "wba_id": f"p{i}", "label": f"PR {i}", "roles": None}
        for i in range(2)
    ]
    layer = _layer("pr_reviews", evidence_count=2, sub_score=6.0, artifacts=artifacts)
    div = build_explain_content(_response([layer], total_weight=6.0), prefix="collab")

    borders = _style_values(div, "borderLeft")
    assert f"4px solid {TOKENS['graph.node.pull_request']}" in borders


def test_artifact_dot_uses_own_kind_colour() -> None:
    """Each artifact line carries a dot coloured by that artifact's own kind."""
    from ui.styles import TOKENS

    artifacts = [
        {"kind": "Page", "wba_id": "p1", "label": "Doc", "roles": None},
        {"kind": "Blogpost", "wba_id": "b1", "label": "Post", "roles": None},
    ]
    layer = _layer("confluence_co_authorship", evidence_count=2, sub_score=4.0, artifacts=artifacts)
    div = build_explain_content(_response([layer], total_weight=4.0), prefix="collab")

    dot_colors = set(_style_values(div, "backgroundColor"))
    assert TOKENS["graph.node.page"] in dot_colors
    assert TOKENS["graph.node.blogpost"] in dot_colors


def test_row_accent_bar_uses_dominant_kind_for_polymorphic_layer() -> None:
    """The polymorphic layers emit two kinds; the bar must follow the majority."""
    from ui.styles import TOKENS

    artifacts = [
        {"kind": "Page", "wba_id": f"p{i}", "label": f"p{i}", "roles": None}
        for i in range(2)
    ] + [{"kind": "Blogpost", "wba_id": "b1", "label": "b1", "roles": None}]
    layer = _layer("confluence_co_authorship", evidence_count=3, sub_score=3.0, artifacts=artifacts)
    div = build_explain_content(_response([layer], total_weight=3.0), prefix="collab")

    borders = _style_values(div, "borderLeft")
    assert f"4px solid {TOKENS['graph.node.page']}" in borders
    assert f"4px solid {TOKENS['graph.node.blogpost']}" not in borders


def test_render_truncated_layer_shows_footer() -> None:
    artifacts = [
        {"kind": "File", "wba_id": f"f{i}", "label": f"file{i}", "roles": None}
        for i in range(2)
    ]
    layer = _layer(
        "shared_file_commits",
        evidence_count=10,
        sub_score=5.0,
        artifacts_total=10,
        artifacts=artifacts,
        unit="files",
    )
    div = build_explain_content(_response([layer], total_weight=5.0))
    assert "showing 2 of 10" in _text(div)


def test_render_divergent_layer_labels_distinct() -> None:
    """``artifacts_total < evidence_count`` must read as 'distinct', not as a
    bare 'showing 2 of 2', or the row's count and its list look inconsistent."""
    artifacts = [
        {"kind": "PullRequest", "wba_id": f"p{i}", "label": f"PR {i}", "roles": None}
        for i in range(2)
    ]
    layer = _layer(
        "pr_reviews",
        evidence_count=3,
        sub_score=9.0,
        artifacts_total=2,
        artifacts=artifacts,
    )
    div = build_explain_content(_response([layer], total_weight=9.0))
    text = _text(div)
    assert "3 pull requests" in text
    assert "showing 2 of 2 distinct" in text


def test_render_rows_sorted_by_sub_score_desc() -> None:
    layers = [
        _layer("shared_file_commits", sub_score=1.0),
        _layer("pr_reviews", sub_score=9.0),
        _layer("epic_overlap", sub_score=5.0),
    ]
    div = build_explain_content(_response(layers, total_weight=15.0))
    text = _text(div)
    assert text.index("Pr Reviews") < text.index("Epic Overlap") < text.index("Shared File Commits")


def test_render_tiebreak_uses_taxonomy_order() -> None:
    """Equal sub_scores fall back to LAYER_ORDER, so ordering is deterministic."""
    from domain.collaboration.config import LAYER_ORDER

    first_key, second_key = LAYER_ORDER[0], LAYER_ORDER[1]
    layers = [
        _layer(second_key, sub_score=5.0),
        _layer(first_key, sub_score=5.0),
    ]
    div = build_explain_content(_response(layers, total_weight=10.0))
    text = _text(div)
    first_label = first_key.replace("_", " ").title()
    second_label = second_key.replace("_", " ").title()
    assert text.index(first_label) < text.index(second_label)


def test_render_accepts_model_dump_shape() -> None:
    """Renderer works on a dict, which is what ``get_json`` returns."""
    div = build_explain_content(_response([_layer("pr_reviews", sub_score=3.0)], total_weight=3.0))
    assert "Pr Reviews" in _text(div)


# ---------------------------------------------------------------------------
# The callback, driven directly with a stubbed transport
# ---------------------------------------------------------------------------

_EDGE = {"source": "github::Person::a", "target": "github::Person::b", "weight": 9.0}


@pytest.fixture
def registered_callback():
    """The real ``collab`` explain server callback, unwrapped from Dash's context wrapper."""
    import ui.pages.collaboration_network.layout  # noqa: F401  (registers the callback)
    from dash import _callback

    for key, value in _callback.GLOBAL_CALLBACK_MAP.items():
        if (
            "collab-explain-body.children" in str(key)
            and "collab-explain-store.data" in str(key)
            and "callback" in value
        ):
            return value["callback"].__wrapped__
    raise AssertionError("collab explain server callback was not registered")


@pytest.fixture
def stub_transport(monkeypatch):
    """Replace ``api_client.get_json`` with a recording stub."""
    calls: list[dict[str, Any]] = []

    def fake_get_json(path: str, params: Any = None) -> dict[str, Any]:
        calls.append({"path": path, "params": params or {}})
        return _response([_layer("pr_reviews", sub_score=9.0)], total_weight=9.0)

    monkeypatch.setattr(explain_ui.api_client, "get_json", fake_get_json)
    return calls


def _parse_config(search: str | None):
    from domain.collaboration.config import CollaborationNetworkConfig

    from urllib.parse import parse_qs

    params = parse_qs((search or "").lstrip("?"), keep_blank_values=True)
    return CollaborationNetworkConfig.from_query_values(
        {"lookback_days": params.get("lookback_days", [None])[0]}
    )


def test_callback_opens_and_renders_on_click(registered_callback, stub_transport):
    body, store = registered_callback(1, "?lookback_days=30", [_EDGE], None)
    assert "Pr Reviews" in _text(body)
    assert len(stub_transport) == 1
    assert stub_transport[0]["path"] == explain_ui.EXPLAIN_PATH
    assert store["pair"] == "github::Person::a|github::Person::b"


def test_callback_raises_prevent_update_when_n_clicks_falsy(registered_callback, stub_transport):
    with pytest.raises(PreventUpdate):
        registered_callback(0, "?lookback_days=30", [_EDGE], None)
    assert stub_transport == []


def test_callback_cache_hit_does_not_refetch(registered_callback, stub_transport):
    _, store = registered_callback(1, "?lookback_days=30", [_EDGE], None)
    body, _ = registered_callback(2, "?lookback_days=30", [_EDGE], store)
    assert len(stub_transport) == 1
    assert "Pr Reviews" in _text(body)


def test_callback_changed_config_refetches(registered_callback, stub_transport):
    """A changed config invalidates the cache — a pair-only key would serve a
    stale, non-reconciling answer after a settings change."""
    _, store = registered_callback(1, "?lookback_days=30", [_EDGE], None)
    registered_callback(2, "?lookback_days=60", [_EDGE], store)
    assert len(stub_transport) == 2


def test_callback_different_pair_refetches(registered_callback, stub_transport):
    _, store = registered_callback(1, "?lookback_days=30", [_EDGE], None)
    other = {"source": "github::Person::c", "target": "github::Person::d"}
    registered_callback(2, "?lookback_days=30", [other], store)
    assert len(stub_transport) == 2


def test_callback_no_selected_edge_renders_error(registered_callback, stub_transport):
    body, store = registered_callback(1, "?lookback_days=30", None, None)
    assert "Select a collaboration edge" in _text(body)
    assert stub_transport == []


def test_callback_api_error_renders_danger_alert(registered_callback, monkeypatch):
    def raise_404(*_args: Any, **_kwargs: Any) -> Any:
        raise ApiError(404, detail_error="No collaboration data", message="no evidence")

    monkeypatch.setattr(explain_ui.api_client, "get_json", raise_404)
    body, store = registered_callback(1, "?lookback_days=30", [_EDGE], None)
    from dash import no_update

    assert store is no_update
    text = _text(body)
    assert "no evidence" in text
    assert _has_danger_alert(body)


def test_callback_unexpected_transport_error_renders_alert(registered_callback, monkeypatch):
    def raise_500(*_args: Any, **_kwargs: Any) -> Any:
        raise ApiError(500, message="boom")

    monkeypatch.setattr(explain_ui.api_client, "get_json", raise_500)
    body, _ = registered_callback(1, "?lookback_days=30", [_EDGE], None)
    assert "Could not load the explanation" in _text(body)


def test_callback_bad_config_renders_alert(monkeypatch):
    """A ``parse_config`` that raises ``ValueError`` is reported in the modal,
    not raised out of the callback."""
    def bad_parse(_search: str | None):
        raise ValueError("Lookback Days must be between 1 and 365.")

    cb = register_explain_modal_callbacks("test_badcfg", bad_parse)
    raw = cb.__wrapped__ if hasattr(cb, "__wrapped__") else cb
    body, _ = raw(1, "?lookback_days=0", [_EDGE], None)
    assert "Could not read the current settings" in _text(body)


# ---------------------------------------------------------------------------
# 3b-i: the modal opens before the query — a clientside opener, no server is_open
# ---------------------------------------------------------------------------

def _callback_map_key_containing(*substrings: str) -> str:
    from dash import _callback

    for key in _callback.GLOBAL_CALLBACK_MAP:
        if all(s in str(key) for s in substrings):
            return str(key)
    raise AssertionError(f"no callback registered for {substrings}")


def test_clientside_callback_opens_modal_from_link_click():
    """The modal must open the instant the link is clicked, not after the query.

    The opener is a clientside callback wired link ``n_clicks`` -> modal
    ``is_open``. If this is absent, the modal's ``is_open`` is owned only by the
    server round trip and the click looks inert for the whole query.
    """
    import ui.pages.collaboration_network.layout  # noqa: F401  (registers callbacks)
    from dash import _callback

    entry = _callback.GLOBAL_CALLBACK_MAP.get("collab-explain-modal.is_open")
    assert entry is not None, "no callback outputs collab-explain-modal.is_open"
    assert "callback" not in entry, "the is_open opener must be clientside, not server"
    assert entry["inputs"] == [{"id": "collab-explain-link", "property": "n_clicks"}]
    assert str(entry["output"]) == "collab-explain-modal.is_open"


def test_server_callback_does_not_output_is_open():
    """``is_open`` has exactly one writer (the clientside opener). A server
    callback that also output it would need ``allow_duplicate=True`` and would
    re-introduce the wait-until-query-returns symptom."""
    import ui.pages.collaboration_network.layout  # noqa: F401  (registers callbacks)
    from dash import _callback

    server_key = _callback_map_key_containing(
        "collab-explain-body.children", "collab-explain-store.data"
    )
    assert "collab-explain-modal.is_open" not in server_key
    body_outputs = _callback.GLOBAL_CALLBACK_MAP[server_key]["output"]
    assert "explain-modal" not in body_outputs


# ---------------------------------------------------------------------------
# 3b-iii: two-level disclosure — a collapsed Collapse + a pattern-matching toggle
# ---------------------------------------------------------------------------

def _collapse_for(component: Any, layer_key: str, prefix: str = "collab"):
    """Return the ``dbc.Collapse`` whose id's layer is ``layer_key``."""
    import dash_bootstrap_components as dbc

    target_type = f"{prefix}-explain-layer-collapse"
    for c in _iter(component):
        if isinstance(c, dbc.Collapse) and isinstance(c.id, dict):
            if c.id.get("type") == target_type and c.id.get("layer") == layer_key:
                return c
    return None


def test_layer_with_artifacts_renders_collapsed():
    """A layer that has artifacts must render its list *collapsed* — an
    assertion that the artifacts merely exist in the tree is what passed while
    the feature was missing."""
    artifacts = [
        {"kind": "PullRequest", "wba_id": "p1", "label": "PR one", "roles": None},
        {"kind": "PullRequest", "wba_id": "p2", "label": "PR two", "roles": None},
    ]
    layer = _layer("pr_reviews", evidence_count=2, sub_score=6.0, artifacts=artifacts)
    div = build_explain_content(_response([layer], total_weight=6.0), prefix="collab")

    collapse = _collapse_for(div, "pr_reviews")
    assert collapse is not None, "layer with artifacts has no Collapse"
    assert collapse.is_open is False
    assert "PR one" in _text(collapse)


def test_layer_without_artifacts_has_no_collapse():
    layer = _layer("epic_overlap", evidence_count=0, sub_score=0.0, artifacts=[])
    div = build_explain_content(_response([layer], total_weight=0.0), prefix="collab")
    assert _collapse_for(div, "epic_overlap") is None


def test_layer_toggle_id_is_pattern_matching_per_layer():
    artifacts = [{"kind": "File", "wba_id": "f1", "label": "f", "roles": None}]
    layers = [
        _layer("pr_reviews", evidence_count=1, artifacts=artifacts),
        _layer("shared_file_commits", evidence_count=1, artifacts=artifacts, unit="files"),
    ]
    div = build_explain_content(_response(layers), prefix="collab")
    toggles = [
        getattr(c, "id") for c in _iter(div)
        if isinstance(getattr(c, "id", None), dict)
        and c.id.get("type") == "collab-explain-layer-toggle"
    ]
    assert {"type": "collab-explain-layer-toggle", "layer": "pr_reviews"} in toggles
    assert {"type": "collab-explain-layer-toggle", "layer": "shared_file_commits"} in toggles


def test_toggle_callback_is_registered():
    import ui.pages.collaboration_network.layout  # noqa: F401  (registers callbacks)
    from dash import _callback

    entry = _toggle_callback_entry(_callback.GLOBAL_CALLBACK_MAP)
    input_id = entry["inputs"][0]["id"]
    assert "collab-explain-layer-toggle" in input_id
    assert entry["inputs"][0]["property"] == "n_clicks"
    assert "collab-explain-layer-collapse" in entry["state"][0]["id"]
    assert entry["state"][0]["property"] == "is_open"


def _toggle_callback_entry(callback_map):
    """The one GLOBAL_CALLBACK_MAP entry for the layer-toggle callback.

    A Dash map key is built from the callback's *Output* (here the
    ``{prefix}-explain-layer-collapse.is_open``), so the entry is located by that
    shape, not by its Input ids — which do not appear in the key at all.
    """
    for key, value in callback_map.items():
        if "layer-collapse" in str(key) and "is_open" in str(key) and "callback" in value:
            return value
    raise AssertionError("layer toggle callback was not registered")


@pytest.fixture
def toggle_callback():
    """The real pattern-matching layer-toggle callback, unwrapped."""
    import ui.pages.collaboration_network.layout  # noqa: F401
    from dash import _callback

    return _toggle_callback_entry(_callback.GLOBAL_CALLBACK_MAP)["callback"].__wrapped__


def test_toggle_callback_flips_is_open(toggle_callback):
    assert toggle_callback(1, False) is True
    assert toggle_callback(2, True) is False


def test_toggle_callback_raises_on_falsy_clicks(toggle_callback):
    with pytest.raises(PreventUpdate):
        toggle_callback(0, False)


# ---------------------------------------------------------------------------
# 3c: per-artifact icons — external URL and graph deep link
# ---------------------------------------------------------------------------

def _anchors(component: Any) -> list[Any]:
    from dash import html as _html

    return [c for c in _iter(component) if isinstance(c, _html.A)]


def _artifact_row(component: Any, label: str) -> Any:
    """The flex Div holding one artifact line (identified by its label span)."""
    for c in _iter(component):
        children = getattr(c, "children", None)
        if not isinstance(children, list):
            continue
        span = next(
            (
                ch
                for ch in children
                if ch.__class__.__name__ == "Span"
                and isinstance(getattr(ch, "children", None), str)
                and ch.children == label
            ),
            None,
        )
        if span is not None:
            return c
    return None


def _render_one_artifact(artifact: dict[str, Any]):
    from urllib.parse import unquote

    layer = _layer("file_layer", evidence_count=1, sub_score=3.0, artifacts=[artifact])
    return build_explain_content(_response([layer], total_weight=3.0), prefix="collab")


_ART_WITH_URL = {
    "kind": "File",
    "wba_id": "github::File::src/a.py",
    "label": "src/a.py",
    "url": "https://github.com/org/repo/blob/main/src/a.py",
    "roles": None,
}
_ART_WITHOUT_URL = {
    "kind": "Sprint",
    "wba_id": "jira::Sprint::1",
    "label": "Sprint 1",
    "url": None,
    "roles": None,
}


def test_artifact_with_url_renders_both_icons() -> None:
    div = _render_one_artifact(_ART_WITH_URL)
    row = _artifact_row(div, "src/a.py")
    anchors = _anchors(row)
    assert len(anchors) == 2
    hrefs = {a.href for a in anchors}
    assert "https://github.com/org/repo/blob/main/src/a.py" in hrefs
    titles = {a.title for a in anchors}
    assert titles == {"Open in source", "Open in Graph"}


def test_artifact_without_url_renders_only_graph_icon() -> None:
    """The external-link icon is conditional, never a dead placeholder."""
    div = _render_one_artifact(_ART_WITHOUT_URL)
    row = _artifact_row(div, "Sprint 1")
    anchors = _anchors(row)
    assert len(anchors) == 1
    assert anchors[0].title == "Open in Graph"


def test_artifact_label_is_not_an_anchor() -> None:
    """The label text stays plain, unclickable text — only the icons are links."""
    div = _render_one_artifact(_ART_WITH_URL)
    row = _artifact_row(div, "src/a.py")
    from dash import html as _html

    label_spans = [
        c for c in _iter(row)
        if isinstance(c, _html.Span) and isinstance(c.children, str)
        and c.children == "src/a.py"
    ]
    assert label_spans, "the label span must be present"
    assert not isinstance(label_spans[0], _html.A)
    assert not getattr(label_spans[0], "href", None)


def test_artifact_icons_open_in_a_new_tab() -> None:
    """Both icons must carry target=_blank, or navigation destroys the page state."""
    div = _render_one_artifact(_ART_WITH_URL)
    for anchor in _anchors(_artifact_row(div, "src/a.py")):
        assert anchor.target == "_blank"
        assert anchor.rel == "noopener noreferrer"


def test_graph_icon_cypher_is_label_scoped_for_non_person() -> None:
    from urllib.parse import parse_qs, unquote

    div = _render_one_artifact(_ART_WITH_URL)
    graph_anchor = next(
        a for a in _anchors(_artifact_row(div, "src/a.py"))
        if a.title == "Open in Graph"
    )
    assert graph_anchor.href.startswith("/app/graph?cypher=")
    cypher = unquote(graph_anchor.href.split("cypher=", 1)[1])
    assert "MATCH (n:File {id: 'github::File::src/a.py'})" in cypher
    assert "OPTIONAL MATCH (n)-[r]-(m) RETURN n, r, m LIMIT 50" in cypher
    assert parse_qs(graph_anchor.href.split("?", 1)[1])["cypher"] == [cypher]


def test_graph_icon_cypher_is_mapping_anchored_for_person() -> None:
    from urllib.parse import unquote

    artifact = {
        "kind": "PullRequest",
        "wba_id": "confluence::Person::557058:abc",
        "label": "A Person",
        "url": None,
        "roles": None,
    }
    div = _render_one_artifact(artifact)
    graph_anchor = _anchors(_artifact_row(div, "A Person"))[0]
    cypher = unquote(graph_anchor.href.split("cypher=", 1)[1])
    assert "confluence::IdentityMapping::557058:abc" in cypher
    assert "-[:MAPS_TO]-(n:Person)" in cypher


# ---------------------------------------------------------------------------
# explain_query_params (3e)
# ---------------------------------------------------------------------------

def test_explain_query_params_has_pair_and_subset() -> None:
    from domain.collaboration.config import CollaborationNetworkConfig

    from ui.collaboration_params import explain_query_params, _ORG_ONLY

    config = CollaborationNetworkConfig()
    params = explain_query_params(config, "a", "b", 25)

    assert params["person_a"] == "a"
    assert params["person_b"] == "b"
    assert params["artifact_limit"] == "25"
    for key in _ORG_ONLY:
        assert key not in params
    assert "max_collaborators" not in params
    assert "person" not in params


def test_explain_query_params_keeps_reported_gates() -> None:
    """The route declares ``min_pair_score``/``exclude_bots`` and echoes them in
    ``gates``, so the params must carry them (unlike the org-only knobs)."""
    from domain.collaboration.config import CollaborationNetworkConfig

    from ui.collaboration_params import explain_query_params

    params = explain_query_params(CollaborationNetworkConfig(), "a", "b", 25)
    assert "min_pair_score" in params
    assert "exclude_bots" in params


def test_explain_query_params_emits_every_weight() -> None:
    from domain.collaboration.config import LAYER_ORDER, CollaborationNetworkConfig

    from ui.collaboration_params import explain_query_params

    params = explain_query_params(CollaborationNetworkConfig(), "a", "b", 25)
    for layer in LAYER_ORDER:
        assert f"w_{layer}" in params
