"""Unit test — search badge colours must match graph node colours.

Requirement: every entity type rendered as a typed node in the Cytoscape graph
(i.e., has an explicit ``node[nodeType = "X"]`` selector in the graph
stylesheet) must have an identical background colour in the search page's
``_ENTITY_TYPE_BADGE_COLORS`` dict.

This test catches drift caused by:
- Adding a new node type to ``graph/styles.py`` without updating ``search.py``
- Editing a token value in ``styles.py`` and forgetting one of the consumers
- Hardcoding a colour in one place instead of referencing ``TOKENS``

The test is marked ``unit`` and has no external dependencies.
"""

from __future__ import annotations

import re
from pathlib import Path

import pytest

# ---------------------------------------------------------------------------
# Imports under test
# ---------------------------------------------------------------------------
from domain.graph_theme import NodeOverride, ThemeOverrides, merge_theme_overrides
from ui.graph_styles import build_cytoscape_stylesheet
from domain.theme_tokens import get_theme_tokens
import ui.pages.search as search_module

# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------
_NODE_TYPE_RE = re.compile(r'node\[nodeType\s*=\s*"([^"]+)"\]')


def _extract_graph_type_colors() -> dict[str, str]:
    """Parse the Cytoscape stylesheet and return {nodeType: background-color}.

    Only selectors that exactly target a single ``nodeType`` value are
    included (i.e. ``node[nodeType = "Page"]`` qualifies; generic ``node``
    or edge selectors are ignored).
    """
    stylesheet = build_cytoscape_stylesheet()
    result: dict[str, str] = {}
    for entry in stylesheet:
        selector = entry.get("selector", "")
        match = _NODE_TYPE_RE.fullmatch(selector.strip())
        if match:
            node_type = match.group(1)
            bg_color = entry.get("style", {}).get("background-color")
            if bg_color:
                result[node_type] = bg_color
    return result


# ---------------------------------------------------------------------------
# Tests
# ---------------------------------------------------------------------------

@pytest.mark.unit
def test_all_graph_node_types_have_search_badge_color():
    """Every typed graph node must appear in the search badge color map."""
    graph_colors = _extract_graph_type_colors()
    badge_colors = search_module._ENTITY_TYPE_BADGE_COLORS

    missing = [t for t in graph_colors if t not in badge_colors]
    assert not missing, (
        f"These node types have a graph colour but no search badge colour: {missing}. "
        "Add them to _ENTITY_TYPE_BADGE_COLORS in src/ui/pages/search.py."
    )


@pytest.mark.unit
def test_search_badge_colors_match_graph_colors():
    """For every typed graph node, the search badge colour must be identical."""
    graph_colors = _extract_graph_type_colors()
    badge_colors = search_module._ENTITY_TYPE_BADGE_COLORS

    mismatches = {
        node_type: {"graph": graph_colors[node_type], "search": badge_colors[node_type]}
        for node_type in graph_colors
        if node_type in badge_colors and badge_colors[node_type] != graph_colors[node_type]
    }
    assert not mismatches, (
        "Search badge colours deviate from graph node colours for these types:\n"
        + "\n".join(
            f"  {t}: graph={v['graph']!r}, search={v['search']!r}"
            for t, v in mismatches.items()
        )
        + "\nUpdate _ENTITY_TYPE_BADGE_COLORS in src/ui/pages/search.py "
        "or the TOKENS in src/ui/styles.py so both sides match."
    )


@pytest.mark.unit
def test_no_extra_search_badge_colors_use_wrong_token():
    """Search badge colours that are not in the graph stylesheet must still
    come from TOKENS (not arbitrary hardcoded hex strings) — verified by
    checking they are present somewhere in the TOKENS dict values."""
    from ui.styles import TOKENS

    badge_colors = search_module._ENTITY_TYPE_BADGE_COLORS
    token_values = set(TOKENS.values())

    not_from_tokens = {
        node_type: color
        for node_type, color in badge_colors.items()
        if color not in token_values
    }
    assert not not_from_tokens, (
        "These search badge colours are not derived from TOKENS in styles.py: "
        f"{not_from_tokens}. Use TOKENS['graph.node.*'] keys instead of "
        "hardcoded hex strings."
    )


# ---------------------------------------------------------------------------
# Dynamic resolution (Phase 3.4) — effective theme overrides base badge colour
# ---------------------------------------------------------------------------

@pytest.mark.unit
def test_effective_theme_overrides_badge_color():
    """A merged effective theme override must flow into badge colour resolution."""
    effective = merge_theme_overrides(
        get_theme_tokens("executive-light"),
        ThemeOverrides(nodes={"Person": NodeOverride(color="#00FF00")}),
    )
    colors = search_module._badge_colors_from_effective(effective)
    assert colors["Person"] == "#00FF00"
    # Untouched types keep their base colour.
    assert colors["Project"] == search_module._ENTITY_TYPE_BADGE_COLORS["Project"]


@pytest.mark.unit
def test_effective_theme_none_returns_base_copy():
    """None (fetch failure) returns the base badge colours unchanged."""
    colors = search_module._badge_colors_from_effective(None)
    assert colors == search_module._ENTITY_TYPE_BADGE_COLORS
    # It must be a copy, not the same object (so callers can mutate safely).
    assert colors is not search_module._ENTITY_TYPE_BADGE_COLORS


# ---------------------------------------------------------------------------
# Explain modal — graph <-> search <-> modal colour consistency
# ---------------------------------------------------------------------------

def _explain_query_kinds() -> set[str]:
    """The artifact ``kind`` literals the explain Cypher can emit."""
    query_path = (
        Path(__file__).resolve().parent.parent
        / "src"
        / "api"
        / "analytics"
        / "collaboration"
        / "queries"
        / "collaboration_explain.cypher"
    )
    kinds: set[str] = set()
    for line in query_path.read_text(encoding="utf-8").splitlines():
        if "kind:" in line:
            kinds.update(re.findall(r"'([^']+)'", line))
    return kinds


@pytest.mark.unit
def test_explain_modal_covers_every_query_kind():
    """Every artifact kind the explain query emits must have a modal colour."""
    from ui.components.collaboration_explain import _ARTIFACT_KIND_COLORS

    kinds = _explain_query_kinds()
    assert kinds, "no kinds parsed from the explain query — the parser drifted"

    missing = sorted(k for k in kinds if k not in _ARTIFACT_KIND_COLORS)
    assert not missing, (
        f"These explain artifact kinds have no modal colour: {missing}. "
        "Add them to _ARTIFACT_KIND_COLORS in "
        "src/ui/components/collaboration_explain.py."
    )


@pytest.mark.unit
def test_explain_modal_colors_match_tokens():
    """Each modal kind colour must equal the corresponding TOKENS value."""
    from ui.styles import TOKENS
    from ui.components.collaboration_explain import _ARTIFACT_KIND_COLORS

    token_for = {
        "Issue": "graph.node.issue",
        "PullRequest": "graph.node.pull_request",
        "File": "graph.node.file",
        "Sprint": "graph.node.sprint",
        "Epic": "graph.node.epic",
        "Initiative": "graph.node.initiative",
        "Page": "graph.node.page",
        "Blogpost": "graph.node.blogpost",
    }
    mismatches = {
        kind: {"modal": _ARTIFACT_KIND_COLORS[kind], "token": TOKENS[token_key]}
        for kind, token_key in token_for.items()
        if _ARTIFACT_KIND_COLORS.get(kind) != TOKENS[token_key]
    }
    assert not mismatches, (
        "Explain modal colours deviate from TOKENS for these kinds:\n"
        + "\n".join(f"  {k}: {v}" for k, v in mismatches.items())
    )


@pytest.mark.unit
def test_badge_color_uses_effective_when_provided():
    """_badge_color honours the provided effective colour map over the base."""
    effective = merge_theme_overrides(
        get_theme_tokens("executive-light"),
        ThemeOverrides(nodes={"Person": NodeOverride(color="#00FF00")}),
    )
    colors = search_module._badge_colors_from_effective(effective)
    assert search_module._badge_color("Person", colors) == "#00FF00"
    # Without an effective map, falls back to base.
    assert search_module._badge_color("Person") == "#3B82F6"


def _find_component(component, predicate):
    """Depth-first search for the first descendant matching ``predicate``."""
    if predicate(component):
        return component
    children = getattr(component, "children", None)
    if children is None:
        return None
    if not isinstance(children, list):
        children = [children]
    for child in children:
        res = _find_component(child, predicate)
        if res is not None:
            return res
    return None


@pytest.mark.unit
def test_person_only_help_uses_popover_inverted():
    """The 'Person only' help affordance uses the Scheme A popover convention.

    Guards the dbc.Tooltip -> dbc.Popover conversion on the search page: the
    popover must target the info icon, use the ``popover-inverted`` class, and
    keep the keyboard ``focus`` trigger (not just ``hover``) for accessibility.
    """
    import dash_bootstrap_components as dbc

    layout = search_module.get_layout()
    popover = _find_component(layout, lambda c: isinstance(c, dbc.Popover))
    assert popover is not None
    assert popover.target == "search-person-only-help"
    assert popover.class_name == "popover-inverted"
    assert popover.trigger == "hover focus"
