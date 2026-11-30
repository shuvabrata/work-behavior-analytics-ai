"""Collaboration Network page layout and pure helper functions.

Layout builders and stateless filtering helpers are kept here so they can be
imported by both the package __init__ and the callbacks sub-package without
creating circular imports.
"""

from typing import Any

import dash_bootstrap_components as dbc
import dash_cytoscape as cyto
from dash import dcc, html

from domain.collaboration.config import CollaborationNetworkConfig
from ui.components.collaboration_explain import build_explain_modal
from ui.components.common import (
    create_alert,
    create_controls_bar,
    create_loading_overlay_container,
    create_page_header,
)
from ui.graph_styles import CYTOSCAPE_STYLESHEET
from ui.styles import (
    COLOR_GRAY_DARK,
    COLOR_GRAY_LIGHTER,
    FONT_SIZE_SMALL,
    FONT_SIZE_TINY,
    FONT_SIZE_XSMALL,
    FONT_SIZE_XTINY,
    FONT_WEIGHT_SEMIBOLD,
)


_COLLABORATION_LAYOUT = {"name": "preset", "fit": False, "animate": False, "padding": 30}
"""Preset layout with fit:False.

fit:False is intentional: on first render the browser may not have finished laying
out the container, so letting Cytoscape auto-fit produces an invalid zoom.
The clientside render callback calls cy.resize() + cy.fit() explicitly once the
DOM is stable.
"""

_LABEL_STYLE = {
    "fontSize": FONT_SIZE_TINY,
    "fontWeight": FONT_WEIGHT_SEMIBOLD,
    "color": COLOR_GRAY_DARK,
    "marginBottom": "8px",
    "display": "block",
}


# ---------------------------------------------------------------------------
# Layout helpers
# ---------------------------------------------------------------------------

def _create_right_panel_tab_bar() -> html.Div:
    """Return the sticky tab bar for the collab right panel (Filters only)."""
    return html.Div(
        id="collab-right-panel-tab-bar",
        className="graph-right-panel-tab-bar",
        children=[
            html.Button(
                [
                    html.I(className="fas fa-sliders fa-fw"),
                    html.Span("Filters", className="graph-right-panel-tab-label"),
                ],
                id="collab-right-tab-filters-btn",
                title="Filters",
                className="graph-right-panel-tab-icon",
                n_clicks=0,
            ),
        ],
    )


def _create_right_panel_tabs() -> html.Div:
    """Return the single accordion collapse panel for the Filters tab."""
    return html.Div([
        dbc.Collapse(
            id="collab-right-tab-filters-collapse",
            is_open=False,
            children=[
                dbc.Card([
                    dbc.CardBody([
                        # Summary row + Clear All
                        html.Div([
                            html.Div([
                                html.Small("Refining loaded graph", className="graph-filter-mode-label d-block"),
                                html.Small(
                                    id="collab-filter-results-summary",
                                    children="Load a graph to refine it locally.",
                                    className="graph-filter-summary d-block",
                                ),
                            ]),
                            dbc.Button(
                                "Clear All",
                                id="collab-clear-filters-btn",
                                color="link",
                                size="sm",
                                className="ms-auto",
                                style={"fontSize": FONT_SIZE_TINY, "padding": "0", "textDecoration": "none"},
                            ),
                        ], className="d-flex justify-content-between align-items-start mb-3"),

                        # Active filter chips
                        html.Div(
                            id="collab-filter-active-chips",
                            className="graph-filter-chip-list mb-3",
                            children=[html.Span("No active filters", className="graph-filter-empty-state")],
                        ),

                        # Community filter
                        html.Div([
                            html.Label("Communities:", style=_LABEL_STYLE),
                            dbc.Checklist(
                                id="collab-community-filter",
                                options=[],
                                value=[],
                                inline=False,
                                className="graph-filter-checklist",
                                style={"fontSize": FONT_SIZE_XSMALL},
                            ),
                        ], className="mb-3"),

                        # Weight threshold
                        html.Div([
                            html.Label("Weight Threshold:", style=_LABEL_STYLE),
                            dcc.Slider(
                                id="collab-weight-threshold-slider",
                                min=0,
                                max=100,
                                step=1,
                                value=0,
                                marks={0: "0", 25: "25", 50: "50", 75: "75", 100: "100"},
                                tooltip={"placement": "bottom", "always_visible": False},
                            ),
                            html.Small(
                                id="collab-weight-threshold-label",
                                children="Show edges with weight \u2265 0",
                                className="d-block mt-1",
                                style={"fontSize": FONT_SIZE_XTINY, "color": "var(--color-text-secondary)"},
                            ),
                        ], className="mb-3"),

                        # Top-N toggle
                        html.Div([
                            html.Label("Edge Limit:", style=_LABEL_STYLE),
                            dbc.RadioItems(
                                id="collab-top-n-toggle",
                                options=[
                                    {"label": "Show All",      "value": "all"},
                                    {"label": "Top 50 Edges",  "value": "top50"},
                                    {"label": "Top 100 Edges", "value": "top100"},
                                ],
                                value="all",
                                inline=False,
                                className="graph-filter-radio",
                                style={"fontSize": FONT_SIZE_XSMALL},
                            ),
                        ]),
                    ], className="graph-filter-card-body", style={"padding": "0 8px 12px 8px"}),
                ], className="graph-filter-card", style={"border": "none", "backgroundColor": "transparent"}),
            ],
        ),
    ])


def get_layout() -> html.Div:
    """Return the collaboration network page layout."""
    return html.Div(
        [
            create_page_header(
                [("Analytics", "/app/analytics"), ("Org Collaboration Network", None)],
                "Analyze team collaboration and network structure.",
            ),
            # Stores
            dcc.Store(id="collab-elements-store", data=[]),
            dcc.Store(id="collab-community-available-store", data=[]),
            dcc.Store(id="collab-fullwidth-state", data=False),
            dcc.Store(id="collab-spotlight-debounced-store", data=""),
            dcc.Store(id="collab-loading-state", data=True),

            # Live stats banner
            html.Div(id="collab-banner", children=[], style={"display": "none", "flex": "1"}),

            # Main 2-column row: canvas (left) + filter + properties (right)
            dbc.Row([
                dbc.Col([
                    create_controls_bar("collab", layout_enabled=False),
                    create_loading_overlay_container(
                        cyto.Cytoscape(
                            id="collab-cytoscape",
                            elements=[],
                            layout=_COLLABORATION_LAYOUT,
                            style={
                                "width": "100%",
                                "height": "calc(100vh - 180px)",
                                "border": f"1px solid {COLOR_GRAY_LIGHTER}",
                                "borderRadius": "2px",
                            },
                            stylesheet=CYTOSCAPE_STYLESHEET,
                            userZoomingEnabled=True,
                            userPanningEnabled=True,
                            wheelSensitivity=0.3,
                            minZoom=0.05,
                            maxZoom=3,
                        ),
                        overlay_id="collab-loading-overlay",
                    ),
                    html.Div(
                        id="collab-empty-state",
                        children="No collaboration data found for the selected parameters.",
                        style={
                            "display": "none",
                            "textAlign": "center",
                            "padding": "80px 16px",
                            "color": "var(--color-text-secondary)",
                            "fontSize": FONT_SIZE_SMALL,
                        },
                    ),
                ], id="collab-viz-col", width=8, style={"paddingRight": "8px"}),

                dbc.Col([
                    html.Div(
                        style={"overflowY": "auto", "maxHeight": "calc(75vh + 40px)", "position": "relative"},
                        children=[
                            _create_right_panel_tab_bar(),
                            _create_right_panel_tabs(),
                            html.Div(
                                id="collab-details-panel",
                                children=html.P(
                                    "Select a node or edge to see its properties.",
                                    className="text-muted text-center",
                                    style={"fontSize": FONT_SIZE_XSMALL, "padding": "16px 0"},
                                ),
                            ),
                        ],
                    ),
                ], id="collab-details-col", width=4, style={"borderLeft": f"1px solid {COLOR_GRAY_LIGHTER}", "paddingLeft": "8px"}),
            ], className="g-0"),

            # Hidden Output target for the clientside render callback.
            html.Div(id="collab-render-trigger", style={"display": "none"}),

            build_explain_modal("collab"),
        ],
        id="collab-page",
        style={"padding": "0 8px"},
        className="dense-page",
    )


# ---------------------------------------------------------------------------
# Pure helper functions (stateless — no Dash callbacks)
# ---------------------------------------------------------------------------

def _error_banner(message: str) -> dbc.Alert:
    return create_alert(message, color="danger", class_name="mb-0")


def _data_unavailable_banner(config: CollaborationNetworkConfig | None) -> dbc.Alert:
    """Warn that the org graph is empty for the active window.

    A distinct colour from ``_error_banner`` because nothing has failed: the
    query ran cleanly and simply matched nothing. ``warning`` is the app's
    semantic colour for a recoverable state, and the message names the levers
    the user actually has — window length and enabled layers.

    Args:
        config: The active config, read for its ``lookback_days``. ``None``
            when the settings failed to parse, in which case the window is
            unknown and is omitted rather than guessed.
    """
    window = (
        f" in the last {config.lookback_days} days"
        if config is not None
        else ""
    )
    return create_alert(
        f"No collaboration activity found{window}. "
        "Try widening the lookback window or enabling more collaboration layers.",
        color="warning",
        class_name="mb-0",
    )


def _split_elements(elements: list[dict[str, Any]]) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """Split a Cytoscape element list into (nodes, edges)."""
    nodes = [
        e for e in elements
        if isinstance(e, dict) and e.get("data", {}).get("source") is None and e.get("data", {}).get("id")
    ]
    edges = [
        e for e in elements
        if isinstance(e, dict) and e.get("data", {}).get("source")
    ]
    return nodes, edges


def _get_communities(elements: list[dict[str, Any]]) -> list[int]:
    """Return sorted list of unique community IDs present in elements."""
    seen: set[int] = set()
    for el in elements:
        community = el.get("data", {}).get("community")
        if community is not None:
            seen.add(int(community))
    return sorted(seen)


def _compute_collab_filtered(
    elements: list[dict[str, Any]],
    selected_communities: list[Any],
    weight_threshold: int,
    top_n_mode: str,
) -> list[dict[str, Any]]:
    """Apply community, weight, and top-N filters to collaboration elements.

    Returns a list ready to assign to collab-cytoscape.elements.
    selected_communities: list of community IDs to SHOW; empty = show all.
    """
    if not elements:
        return []

    nodes, edges = _split_elements(elements)
    selected_set = {int(c) for c in selected_communities} if selected_communities else None

    # --- community filter ---
    if selected_set is not None:
        visible_node_ids = {
            n["data"]["id"]
            for n in nodes
            if int(n["data"].get("community", -1)) in selected_set
        }
    else:
        visible_node_ids = {n["data"]["id"] for n in nodes}

    # --- weight + community edge filter ---
    candidate_edges = [
        e for e in edges
        if e["data"].get("weight", 0) >= weight_threshold
        and e["data"].get("source") in visible_node_ids
        and e["data"].get("target") in visible_node_ids
    ]

    # --- top-N filter ---
    if top_n_mode == "top50":
        candidate_edges = sorted(candidate_edges, key=lambda e: e["data"].get("weight", 0), reverse=True)[:50]
    elif top_n_mode == "top100":
        candidate_edges = sorted(candidate_edges, key=lambda e: e["data"].get("weight", 0), reverse=True)[:100]

    return [n for n in nodes if n["data"]["id"] in visible_node_ids] + candidate_edges
