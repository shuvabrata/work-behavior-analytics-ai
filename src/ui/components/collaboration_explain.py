"""The collaboration edge Explain modal — a shared component.

Both collaboration pages (org and per-person) open the same modal from the
Explain link in the edge details panel.  It lives in ``ui/components/`` rather
than in a page package because a module inside one page package cannot be
imported by the other: importing a page package runs its ``__init__``, which
registers that page's callbacks.

The modal renders the full derivation of one collaboration pair's weight from
``GET /api/v1/graph/collaboration-network/explain``: one row per layer, sorted by
contribution, each expandable to the de-duplicated artifacts behind it.
"""

from __future__ import annotations

import hashlib
import json
from collections.abc import Callable
from typing import Any

import dash_bootstrap_components as dbc
from dash import Input, MATCH, Output, State, callback, clientside_callback, dcc, html, no_update
from dash.exceptions import PreventUpdate

from common.logger import logger
from domain.collaboration.config import LAYER_ORDER, CollaborationNetworkConfig
from domain.collaboration.errors import CollaborationDataUnavailable
from ui import api_client
from ui.api_client import ApiError
from ui.collaboration_params import explain_query_params, translate_api_error
from ui.components.common import create_alert
from ui.graph_deeplink import graph_deep_link_for_node
from ui.styles import (
    COLOR_GRAY_MEDIUM,
    COLOR_NAVY,
    FONT_SIZE_SMALL,
    FONT_SIZE_XSMALL,
    FONT_SIZE_XTINY,
    FONT_WEIGHT_SEMIBOLD,
    TOKENS,
)

#: The per-layer artifact cap the modal requests.  Matches the endpoint's own
#: default; the modal deliberately owns no artifact-limit control of its own.
EXPLAIN_ARTIFACT_LIMIT = 25

EXPLAIN_PATH = "/api/v1/graph/collaboration-network/explain"

#: Artifact kind -> node fill colour, mirroring the search page's badge map.
#: Every ``kind`` the explain query emits already has a token, so no colour is
#: invented here.  The static ``TOKENS`` snapshot is used, not the effective
#: theme: the node fills are identical in both themes (only
#: ``graph.node.default`` differs), and the modal must render without a fetch.
_ARTIFACT_KIND_COLORS: dict[str, str] = {
    "Issue": TOKENS["graph.node.issue"],
    "PullRequest": TOKENS["graph.node.pull_request"],
    "File": TOKENS["graph.node.file"],
    "Sprint": TOKENS["graph.node.sprint"],
    "Epic": TOKENS["graph.node.epic"],
    "Initiative": TOKENS["graph.node.initiative"],
    "Page": TOKENS["graph.node.page"],
    "Blogpost": TOKENS["graph.node.blogpost"],
}

_DEFAULT_KIND_COLOR = TOKENS["graph.node.default"]


def _artifact_kind_color(kind: str) -> str:
    """The node fill colour for an artifact kind, falling back to the default."""
    return _ARTIFACT_KIND_COLORS.get(kind, _DEFAULT_KIND_COLOR)


def _dominant_kind_color(layer: dict[str, Any]) -> str:
    """The colour for a layer's accent bar — its most common artifact kind.

    Dominant, not first: the polymorphic layers emit two kinds in one row
    (Page/Blogpost, Epic/Initiative), so a fixed per-layer colour would be wrong
    for some rows.
    """
    counts: dict[str, int] = {}
    for artifact in layer.get("artifacts") or []:
        kind = str(artifact.get("kind", ""))
        counts[kind] = counts.get(kind, 0) + 1
    if not counts:
        return _DEFAULT_KIND_COLOR
    dominant = max(counts, key=lambda kind: counts[kind])
    return _artifact_kind_color(dominant)


_LAYER_ROW_STYLE = {
    "borderBottom": "1px solid var(--color-border-light)",
    "padding": "6px 0",
}

_MUTED_STYLE = {
    "fontSize": FONT_SIZE_XSMALL,
    "color": COLOR_GRAY_MEDIUM,
}


def _format_score(value: Any) -> str:
    """Format a score with one decimal for integers, two otherwise."""
    try:
        number = float(value)
    except (TypeError, ValueError):
        return str(value)
    return f"{number:.1f}" if number.is_integer() else f"{number:.2f}"


def _as_dict(response: Any) -> dict[str, Any]:
    """Accept either a pydantic model or a plain dict response."""
    if isinstance(response, dict):
        return response
    dump = getattr(response, "model_dump", None)
    if callable(dump):
        return dump()
    return {}


def _layer_sort_key(layer: dict[str, Any]) -> tuple[float, int]:
    """Sort by ``sub_score`` descending, with taxonomy order as the tiebreak."""
    key = layer.get("key", "")
    rank = LAYER_ORDER.index(key) if key in LAYER_ORDER else len(LAYER_ORDER)
    return (-float(layer.get("sub_score", 0.0)), rank)


def _artifact_line(artifact: dict[str, Any]) -> html.Span:
    """One artifact as a plain ``label`` span plus the role text where present.

    The label is deliberately **not** a link: the row's trailing icons are the
    only affordances, and a clickable label would compete with them.
    """
    label = artifact.get("label") or artifact.get("wba_id") or "(unlabelled)"
    roles = artifact.get("roles") or []
    if roles:
        role_text = ", ".join(str(role.get("role", "")) for role in roles)
        text = f"{label} — {role_text}"
    else:
        text = label
    return html.Span(text)


#: The trailing per-artifact icon style — muted, spaced, and non-underlined.
_ARTIFACT_ICON_STYLE = {
    "color": COLOR_GRAY_MEDIUM,
    "fontSize": FONT_SIZE_XSMALL,
    "marginLeft": "8px",
    "flex": "0 0 auto",
}


def _is_well_formed_wba_id(wba_id: Any) -> bool:
    """Whether *wba_id* is a ``{source}::{type}::{id}`` key.

    ``graph_deep_link_for_node`` splits on ``::`` and raises on a malformed id;
    a modal must never blank on one artifact, so the call site gates on this
    first.  Only the first two separators split — the id itself may contain
    ``::``.
    """
    parts = str(wba_id or "").split("::", 2)
    return len(parts) == 3 and all(parts)


def _artifact_links(artifact: dict[str, Any]) -> list[html.A]:
    """The trailing icons for one artifact — each rendered only if it has a target.

    The external-link icon is emitted only when the artifact carries a ``url``
    (connector coverage is uneven — ``File``/``PullRequest`` always, ``Sprint``
    never), so it is never a dead link.  The graph icon is emitted only for a
    well-formed ``wba_id`` — every artifact the query emits has one.
    """
    links: list[html.A] = []
    url = artifact.get("url")
    if url:
        links.append(
            html.A(
                html.I(className="fas fa-external-link-alt"),
                href=url,
                target="_blank",
                rel="noopener noreferrer",
                title="Open in source",
                style=_ARTIFACT_ICON_STYLE,
            )
        )
    wba_id = artifact.get("wba_id")
    if _is_well_formed_wba_id(wba_id):
        links.append(
            html.A(
                html.I(className="fas fa-diagram-project"),
                href=graph_deep_link_for_node(str(wba_id)),
                target="_blank",
                rel="noopener noreferrer",
                title="Open in Graph",
                style=_ARTIFACT_ICON_STYLE,
            )
        )
    return links


def _artifacts_footer(shown: int, artifacts_total: int, evidence_count: int) -> str | None:
    """The disclosure footer, or None when the list is complete and unambiguous.

    Where ``artifacts_total < evidence_count`` the row's count and its list
    length disagree by design (the count drives ``sub_score``, the list is
    de-duplicated), so the footer says ``distinct`` to explain the mismatch.
    """
    if artifacts_total < evidence_count:
        return f"showing {shown} of {artifacts_total} distinct"
    if shown < artifacts_total:
        return f"showing {shown} of {artifacts_total}"
    return None


#: The chevron toggle style for a layer row's disclosure.
_TOGGLE_STYLE = {
    "background": "none",
    "border": "none",
    "padding": "0 6px 0 0",
    "cursor": "pointer",
    "color": COLOR_NAVY,
    "fontSize": FONT_SIZE_XSMALL,
}


def _layer_toggle_id(prefix: str, layer_key: str) -> dict[str, str]:
    """The pattern-matching id of one layer's disclosure toggle for a prefix."""
    return {"type": f"{prefix}-explain-layer-toggle", "layer": layer_key}


def _artifact_dot(kind: str) -> html.Span:
    """A 10px circle before an artifact line, coloured by that artifact's kind."""
    return html.Span(
        style={
            "display": "inline-block",
            "width": "10px",
            "height": "10px",
            "borderRadius": "50%",
            "backgroundColor": _artifact_kind_color(kind),
            "marginRight": "6px",
            "flex": "0 0 auto",
        }
    )


def _layer_row(layer: dict[str, Any], prefix: str) -> html.Div:
    """Render one layer row with its expandable artifact disclosure.

    A layer with artifacts renders its list inside a collapsed
    :class:`~dash_bootstrap_components.Collapse`; the row summary is a link-style
    toggle carrying the pattern-matching id ``{prefix}-explain-layer-toggle``.
    A layer with no artifacts renders the summary alone — there is nothing to
    disclose. The row carries a 4px accent bar coloured by its dominant artifact
    kind; each artifact line carries a dot in its own kind's colour.
    """
    enabled = bool(layer.get("enabled", True))
    evidence_count = int(layer.get("evidence_count", 0))
    weight = layer.get("weight", 0.0)
    sub_score = _format_score(layer.get("sub_score", 0.0))
    unit = layer.get("unit", "")
    label = layer.get("label") or layer.get("key", "")
    layer_key = layer.get("key", "")

    muted = (not enabled) or evidence_count == 0
    summary_color = COLOR_GRAY_MEDIUM if muted else None

    count_word = f"{evidence_count} {unit}".strip()

    if not enabled:
        arithmetic = "disabled"
    else:
        arithmetic = f"{count_word} × {_format_score(weight)} = {sub_score}"

    summary = html.Div(
        [
            html.Span(label, style={"fontWeight": FONT_WEIGHT_SEMIBOLD}),
            html.Span(
                f"  {arithmetic}",
                style=_MUTED_STYLE,
            ),
        ],
        style={**_LAYER_ROW_STYLE, **({"color": summary_color} if summary_color else {})},
    )

    row_style = {
        "borderLeft": f"4px solid {_dominant_kind_color(layer)}",
        "paddingLeft": "10px",
    }

    artifacts = layer.get("artifacts") or []
    if not artifacts:
        return html.Div(summary, style=row_style)

    lines: list[Any] = [
        html.Div(
            [
                _artifact_dot(str(artifact.get("kind", ""))),
                _artifact_line(artifact),
                *_artifact_links(artifact),
            ],
            style={
                "fontSize": FONT_SIZE_XSMALL,
                "padding": "2px 0 2px 2px",
                "display": "flex",
                "alignItems": "center",
            },
        )
        for artifact in artifacts
    ]
    footer = _artifacts_footer(
        len(artifacts), int(layer.get("artifacts_total", len(artifacts))), evidence_count
    )
    if footer is not None:
        lines.append(
            html.Div(footer, style={**_MUTED_STYLE, "paddingLeft": "12px", "paddingTop": "2px"})
        )

    toggle = dbc.Button(
        html.I(className="fas fa-chevron-right"),
        id=_layer_toggle_id(prefix, layer_key),
        n_clicks=0,
        color="link",
        style=_TOGGLE_STYLE,
        className="explain-layer-toggle",
    )
    disclosure = dbc.Collapse(
        html.Div(lines, style={"paddingBottom": "4px"}),
        id={"type": f"{prefix}-explain-layer-collapse", "layer": layer_key},
        is_open=False,
    )

    return html.Div(
        [
            html.Div([toggle, html.Div(summary, style={"flex": "1"})],
                     style={"display": "flex", "alignItems": "baseline"}),
            disclosure,
        ],
        style=row_style,
    )


def _contributes(layer: dict[str, Any]) -> bool:
    """Whether a layer drove the score — the same test the total line uses."""
    return float(layer.get("sub_score", 0.0)) > 0


def _hidden_layers_footer(hidden: list[dict[str, Any]]) -> str:
    """One muted line naming what was hidden and why.

    Without it a reader cannot tell a complete list from a filtered one, which is
    the failure mode the all-18-layers rule existed to prevent. A layer is
    "with no activity" only when its evidence count is really zero: an enabled
    layer with a zero weight has real activity and still contributes nothing.
    """
    disabled = 0
    zero_weight = 0
    no_activity = 0
    for layer in hidden:
        if not bool(layer.get("enabled", True)):
            disabled += 1
        elif float(layer.get("weight", 0.0)) == 0:
            zero_weight += 1
        else:
            no_activity += 1
    parts = []
    if no_activity:
        parts.append(f"{no_activity} with no activity")
    if zero_weight:
        parts.append(f"{zero_weight} zero weight")
    if disabled:
        parts.append(f"{disabled} disabled")
    return (
        f"{len(hidden)} layer(s) with no contribution hidden "
        f"({', '.join(parts)})"
    )


def build_explain_content(response: Any, prefix: str = "") -> html.Div:
    """Render an explain response as the modal body — a pure function.

    Two levels: the total line and the contribution rows, each of which expands
    to its artifacts. Only layers that contribute to the score are rendered; the
    rest are summarised in a muted footer. No Dash state, so it is unit-testable
    on a fabricated response.

    Args:
        response: A ``CollaborationExplainResponse`` (model or ``model_dump``).
        prefix: The page prefix used for the per-layer toggle and collapse ids.

    Returns:
        An ``html.Div`` with the total line, the contributing layer rows, and the
        hidden-layer footer.
    """
    data = _as_dict(response)
    layers = sorted(data.get("layers", []), key=_layer_sort_key)

    person_a = data.get("person_a") or {}
    person_b = data.get("person_b") or {}
    a_name = person_a.get("name") or person_a.get("wba_id") or "?"
    b_name = person_b.get("name") or person_b.get("wba_id") or "?"

    total_weight = _format_score(data.get("total_weight", 0.0))
    # The rendered set and the "N layer contribution(s)" count use the same
    # predicate, so the total line can never disagree with the rows below it.
    contributing_layers = [layer for layer in layers if _contributes(layer)]
    hidden_layers = [layer for layer in layers if not _contributes(layer)]

    total_block = html.Div(
        [
            html.Div(
                f"{a_name} ↔ {b_name}",
                style={"fontWeight": FONT_WEIGHT_SEMIBOLD, "fontSize": FONT_SIZE_SMALL},
            ),
            html.Div(
                f"Total collaboration score: {total_weight}",
                style={"fontWeight": FONT_WEIGHT_SEMIBOLD, "color": COLOR_NAVY},
            ),
            html.Div(
                f"Sum of the {len(contributing_layers)} layer contribution(s) below. "
                "This is the raw collaboration score — the edge's weight. "
                "It is not the 0-100 normalized weight shown separately.",
                style={**_MUTED_STYLE, "fontSize": FONT_SIZE_XTINY},
            ),
        ],
        style={"marginBottom": "12px"},
    )

    if not contributing_layers:
        body: list[Any] = [
            total_block,
            html.Div(
                "No layer contributed to this pair's score.",
                style={**_MUTED_STYLE, "fontSize": FONT_SIZE_XSMALL},
            ),
        ]
    else:
        body = [total_block] + [_layer_row(layer, prefix) for layer in contributing_layers]

    if hidden_layers:
        body.append(
            html.Div(
                _hidden_layers_footer(hidden_layers),
                style={**_MUTED_STYLE, "fontSize": FONT_SIZE_XTINY, "marginTop": "10px"},
            )
        )

    return html.Div(body)


def build_explain_modal(id_prefix: str) -> dbc.Modal:
    """Build the empty Explain modal for a page prefix.

    The modal owns the ``{prefix}-explain-modal`` / ``-body`` / ``-store`` ids.
    It deliberately does **not** create the ``{prefix}-explain-link`` element —
    that belongs to ``build_element_properties_content``, and a second element
    with that id would raise a Dash duplicate-id error.

    Args:
        id_prefix: Page prefix, e.g. ``"collab"`` or ``"ego"``.

    Returns:
        A ``dbc.Modal`` with a loading-wrapped body div and its cache store.
    """
    return dbc.Modal(
        [
            dbc.ModalHeader(dbc.ModalTitle("Why this collaboration weight?")),
            dbc.ModalBody(
                dcc.Loading(
                    type="circle",
                    children=html.Div(id=f"{id_prefix}-explain-body"),
                )
            ),
            dcc.Store(id=f"{id_prefix}-explain-store", data=None),
        ],
        id=f"{id_prefix}-explain-modal",
        size="lg",
        scrollable=True,
        is_open=False,
    )


def _config_hash(params: dict[str, str]) -> str:
    """A stable hash of the explain query params, used as the cache's config key."""
    encoded = json.dumps(params, sort_keys=True)
    return hashlib.sha256(encoded.encode("utf-8")).hexdigest()


def _error_body(message: str) -> html.Div:
    """A danger alert inside the modal — the modal is its own feedback region."""
    return html.Div(create_alert(message, color="danger", class_name="mb-0"))


def register_explain_modal_callbacks(
    id_prefix: str,
    parse_config: Callable[[str | None], CollaborationNetworkConfig],
) -> Callable[..., tuple[Any, Any]]:
    """Register the Explain modal callbacks for a page prefix.

    Registers three callbacks:

    1. A **clientside** callback that opens the modal the instant the link is
       clicked, so the click never appears inert while the Neo4j round-trip runs.
    2. The **server** callback that owns the body and the cache store (never
       ``is_open`` — a prop cannot have two writers without
       ``allow_duplicate=True``).
    3. A **pattern-matching** callback that flips one layer's disclosure
       :class:`~dash_bootstrap_components.Collapse` from its row toggle.

    Component ids expected:
        ``{prefix}-explain-link``  — the link emitted by the shared panel
        ``{prefix}-cytoscape``     — the page's Cytoscape element
        ``{prefix}-explain-modal`` / ``-body`` / ``-store`` — from the modal

    ``url.search`` is read as ``State`` rather than ``Input``: as an ``Input``
    the callback could fire on a filter change with a stale non-zero
    ``n_clicks`` and re-open the modal spuriously.  As ``State`` it is read
    exactly once, at click time.

    Args:
        id_prefix: Page prefix, e.g. ``"collab"`` or ``"ego"``.
        parse_config: Maps the raw ``url.search`` to a
            ``CollaborationNetworkConfig``, raising ``ValueError`` on a bad one.

    Returns:
        The registered server callback function, so a test can drive the real
        body with a stubbed transport rather than inferring behaviour from its
        structure.
    """
    clientside_callback(
        """
        function(n_clicks) {
            if (!n_clicks) { return window.dash_clientside.no_update; }
            return true;
        }
        """,
        Output(f"{id_prefix}-explain-modal", "is_open"),
        Input(f"{id_prefix}-explain-link", "n_clicks"),
        prevent_initial_call=True,
    )

    @callback(
        Output({"type": f"{id_prefix}-explain-layer-collapse", "layer": MATCH}, "is_open"),
        Input({"type": f"{id_prefix}-explain-layer-toggle", "layer": MATCH}, "n_clicks"),
        State({"type": f"{id_prefix}-explain-layer-collapse", "layer": MATCH}, "is_open"),
        prevent_initial_call=True,
    )
    def _toggle_layer_artifacts(n_clicks: int | None, is_open: bool | None) -> bool:
        if not n_clicks:
            raise PreventUpdate
        return not is_open

    @callback(
        [
            Output(f"{id_prefix}-explain-body", "children"),
            Output(f"{id_prefix}-explain-store", "data"),
        ],
        Input(f"{id_prefix}-explain-link", "n_clicks"),
        [
            State("url", "search"),
            State(f"{id_prefix}-cytoscape", "selectedEdgeData"),
            State(f"{id_prefix}-explain-store", "data"),
        ],
        prevent_initial_call=True,
    )
    def _open_explain(
        n_clicks: int | None,
        search: str | None,
        selected_edges: list[dict[str, Any]] | None,
        store_data: dict[str, Any] | None,
    ) -> tuple[Any, Any]:
        if not n_clicks:
            raise PreventUpdate

        if not selected_edges:
            return _error_body("Select a collaboration edge first."), no_update

        edge = selected_edges[0]
        source = edge.get("source")
        target = edge.get("target")
        if not source or not target:
            return _error_body("This edge has no endpoints to explain."), no_update

        try:
            config = parse_config(search)
        except ValueError as exc:
            return _error_body(f"Could not read the current settings: {exc}"), no_update

        params = explain_query_params(config, source, target, EXPLAIN_ARTIFACT_LIMIT)
        pair = "|".join(sorted((str(source), str(target))))
        config_key = _config_hash(params)

        cached = store_data or {}
        if cached.get("pair") == pair and cached.get("config") == config_key:
            return build_explain_content(cached.get("response") or {}, id_prefix), no_update

        try:
            response = api_client.get_json(EXPLAIN_PATH, params=params)
        except ApiError as exc:
            try:
                translate_api_error(exc)
            except CollaborationDataUnavailable as domain_exc:
                return _error_body(str(domain_exc)), no_update
            except ValueError as domain_exc:
                return _error_body(str(domain_exc)), no_update
            except ApiError as re_raised:
                logger.error(f"[EXPLAIN] request failed: {re_raised}")
                return (
                    _error_body("Could not load the explanation. Please try again."),
                    no_update,
                )
        except Exception as exc:  # pylint: disable=broad-except
            logger.exception(f"[EXPLAIN] unexpected error: {exc}")
            return _error_body("An unexpected error occurred."), no_update

        new_store = {"pair": pair, "config": config_key, "response": response}
        return build_explain_content(response, id_prefix), new_store

    return _open_explain
