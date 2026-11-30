"""Collaboration Network display callbacks — properties panel + stylesheet."""

from typing import Any
from dash import Input, Output, callback, html

from ui.components.common import build_element_properties_content, register_edge_hover_dimming_callback
from ui.graph_styles import build_cytoscape_stylesheet
from ui.pages.graph.utils import fetch_effective_theme
from ui.styles import ACTIVE_THEME, FONT_SIZE_XSMALL

register_edge_hover_dimming_callback("collab-cytoscape")


@callback(
    Output("collab-cytoscape", "stylesheet"),
    Input("theme-store", "data"),
)
def update_collab_stylesheet(theme_name: str | None) -> list[dict[str, Any]]:
    """Update the collab graph palette when the app theme changes.

    Fetches the server-merged effective theme (base tokens ⊕ default-theme
    overrides) for the active base mode, mirroring the Graph page.
    """
    active_theme = theme_name or ACTIVE_THEME
    effective = fetch_effective_theme(active_theme)
    return build_cytoscape_stylesheet(active_theme, effective=effective)


_PLACEHOLDER = html.P(
    "Select a node or edge to see its properties.",
    className="text-muted text-center",
    style={"fontSize": FONT_SIZE_XSMALL, "padding": "16px 0"},
)


@callback(
    Output("collab-details-panel", "children"),
    [Input("collab-cytoscape", "selectedNodeData"),
     Input("collab-cytoscape", "selectedEdgeData")],
)
def display_collab_properties(selected_nodes: list[dict[str, Any]] | None, selected_edges: list[dict[str, Any]] | None) -> html.Div | html.P:
    """Show properties for a selected node or edge.

    Expand Node is disabled (expand_node_enabled=False) because the
    collab page does not support on-demand neighbor loading.
    """
    if selected_nodes and len(selected_nodes) > 0:
        return build_element_properties_content(selected_nodes[0], expand_node_enabled=False)
    if selected_edges and len(selected_edges) > 0:
        return build_element_properties_content(
            selected_edges[0], expand_node_enabled=False,
            explain_edge_enabled=True, edge_action_prefix="collab",
        )
    return _PLACEHOLDER
