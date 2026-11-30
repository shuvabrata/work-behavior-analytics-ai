"""Unit tests for shared graph visualization components in components/common.py.

Tests cover:
  - toggle_details_panel
  - create_controls_bar
  - build_element_properties_content
"""

import pytest
import dash_bootstrap_components as dbc
from dash import html

from ui.components.common import (
    build_element_properties_content,
    create_controls_bar,
    render_properties_table,
    toggle_details_panel,
)


# ---------------------------------------------------------------------------
# toggle_details_panel
# ---------------------------------------------------------------------------

@pytest.mark.unit
class TestToggleDetailsPanel:
    def test_fullwidth_returns_12_and_hidden_style(self):
        width, style = toggle_details_panel(True)
        assert width == 12
        assert style == {"display": "none"}

    def test_normal_returns_8_and_empty_style(self):
        width, style = toggle_details_panel(False)
        assert width == 8
        assert style == {}

    def test_return_is_tuple_of_two(self):
        result = toggle_details_panel(True)
        assert isinstance(result, tuple)
        assert len(result) == 2


# ---------------------------------------------------------------------------
# create_controls_bar
# ---------------------------------------------------------------------------

@pytest.mark.unit
class TestCreateControlsBar:
    def _find_component(self, component, component_type, **props):
        """Recursively search for a component matching type and props."""
        if isinstance(component, component_type):
            match = all(
                getattr(component, k, None) == v or
                (hasattr(component, '__dict__') and component.__dict__.get(k) == v)
                for k, v in props.items()
            )
            if match:
                return component
        children = getattr(component, 'children', None)
        if children is None:
            return None
        if not isinstance(children, list):
            children = [children]
        for child in children:
            result = self._find_component(child, component_type, **props)
            if result is not None:
                return result
        return None

    def _collect_ids(self, component):
        """Collect all component IDs recursively."""
        ids = set()
        component_id = getattr(component, 'id', None)
        if component_id:
            ids.add(component_id)
        children = getattr(component, 'children', None)
        if children is None:
            return ids
        if not isinstance(children, list):
            children = [children]
        for child in children:
            ids |= self._collect_ids(child)
        return ids

    def test_returns_dbc_row(self):
        result = create_controls_bar("graph")
        assert isinstance(result, dbc.Row)

    def test_graph_prefix_ids(self):
        result = create_controls_bar("graph")
        ids = self._collect_ids(result)
        assert "graph-layout-selector" in ids
        assert "graph-spotlight-input" in ids
        assert "graph-spotlight-count" in ids
        assert "graph-fit-btn" in ids
        assert "graph-reset-btn" in ids
        assert "graph-fullwidth-btn" in ids

    def test_collab_prefix_ids(self):
        result = create_controls_bar("collab")
        ids = self._collect_ids(result)
        assert "collab-layout-selector" in ids
        assert "collab-spotlight-input" in ids
        assert "collab-fit-btn" in ids

    def test_layout_selector_enabled_by_default(self):
        result = create_controls_bar("graph")

        def find_select(c):
            if isinstance(c, dbc.Select) and getattr(c, 'id', None) == "graph-layout-selector":
                return c
            for child in (getattr(c, 'children', None) or []):
                if not isinstance(child, list):
                    child = [child]
                for item in (child if isinstance(child, list) else [child]):
                    found = find_select(item)
                    if found:
                        return found
            return None

        # Walk children directly since Row has Col list
        selector = None
        for col in (result.children or []):
            for item in (col.children if isinstance(col.children, list) else [col.children]):
                if isinstance(item, dbc.Select) and getattr(item, 'id', None) == "graph-layout-selector":
                    selector = item
                    break

        assert selector is not None
        assert selector.disabled is False or selector.disabled is None

    def test_layout_selector_disabled_when_layout_disabled(self):
        result = create_controls_bar("collab", layout_enabled=False)
        selector = None
        for col in (result.children or []):
            children = col.children if isinstance(col.children, list) else [col.children]
            for item in children:
                if isinstance(item, dbc.Select) and getattr(item, 'id', None) == "collab-layout-selector":
                    selector = item
                    break
        assert selector is not None
        assert selector.disabled is True

    def test_has_three_cols(self):
        result = create_controls_bar("graph")
        assert len(result.children) == 3

    def test_row_has_mb2_class(self):
        result = create_controls_bar("graph")
        assert "mb-2" in (result.className or "")


# ---------------------------------------------------------------------------
# build_element_properties_content
# ---------------------------------------------------------------------------

@pytest.mark.unit
class TestBuildElementPropertiesContent:
    def _flatten_text(self, component):
        """Recursively collect all string/int children as a single string."""
        if isinstance(component, (str, int, float)):
            return str(component)
        parts = []
        children = getattr(component, 'children', None)
        if children is None:
            return ""
        if not isinstance(children, list):
            children = [children]
        for child in children:
            parts.append(self._flatten_text(child))
        return " ".join(parts)

    def _collect_ids(self, component):
        ids = set()
        component_id = getattr(component, 'id', None)
        if component_id:
            ids.add(component_id)
        children = getattr(component, 'children', None)
        if children is None:
            return ids
        if not isinstance(children, list):
            children = [children]
        for child in children:
            ids |= self._collect_ids(child)
        return ids

    # --- Node cases ---

    def test_node_returns_html_div(self):
        data = {"id": "n1", "label": "Alice", "nodeType": "Person"}
        result = build_element_properties_content(data)
        assert isinstance(result, html.Div)

    def test_node_shows_label(self):
        data = {"id": "n1", "label": "Alice", "nodeType": "Person"}
        result = build_element_properties_content(data)
        text = self._flatten_text(result)
        assert "Alice" in text

    def test_node_shows_node_type(self):
        data = {"id": "n1", "label": "Alice", "nodeType": "Person"}
        result = build_element_properties_content(data)
        text = self._flatten_text(result)
        assert "Person" in text

    def test_node_uses_wba_id_as_display_id(self):
        data = {
            "id": "neo4j-internal-id",
            "wba_id": "github::Person::alice",
            "label": "Alice",
            "nodeType": "Person",
        }
        result = build_element_properties_content(data)
        text = self._flatten_text(result)
        assert "github::Person::alice" in text
        assert "neo4j-internal-id" not in text

    def test_node_expand_button_has_id_when_enabled(self):
        data = {"id": "n1", "label": "Alice", "nodeType": "Person"}
        result = build_element_properties_content(data, expand_node_enabled=True)
        ids = self._collect_ids(result)
        assert "expand-node-btn" in ids

    def test_node_expand_button_has_no_id_when_disabled(self):
        data = {"id": "n1", "label": "Alice", "nodeType": "Person"}
        result = build_element_properties_content(data, expand_node_enabled=False)
        ids = self._collect_ids(result)
        assert "expand-node-btn" not in ids

    def test_node_expand_button_disabled_when_expand_disabled(self):
        data = {"id": "n1", "label": "Alice", "nodeType": "Person"}
        result = build_element_properties_content(data, expand_node_enabled=False)

        def find_expand_btn(c):
            if isinstance(c, dbc.Button) and c.disabled is True:
                children = c.children or []
                if not isinstance(children, list):
                    children = [children]
                texts = " ".join(
                    str(ch) for ch in children if isinstance(ch, str)
                )
                if "Expand Node" in texts:
                    return c
            for child in (getattr(c, 'children', None) or []):
                if not isinstance(child, list):
                    child = [child]
                for item in (child if isinstance(child, list) else [child]):
                    found = find_expand_btn(item)
                    if found:
                        return found
            return None

        btn = find_expand_btn(result)
        assert btn is not None

    def test_node_extra_props_visible(self):
        data = {
            "id": "n1",
            "wba_id": "github::Person::alice",
            "label": "Alice",
            "nodeType": "Person",
            "email": "alice@example.com",
        }
        result = build_element_properties_content(data)
        text = self._flatten_text(result)
        assert "email" in text
        assert "alice@example.com" in text

    def test_node_internal_keys_hidden(self):
        data = {
            "id": "n1",
            "label": "Alice",
            "nodeType": "Person",
            "elementType": "node",
            "displayLabel": "Alice D",
        }
        
        result = build_element_properties_content(data)
        text = self._flatten_text(result)
        assert "elementType" not in text
        assert "displayLabel" not in text

    # --- Edge cases ---

    def test_edge_detected_by_element_type(self):
        data = {
            "id": "e1",
            "source": "n1",
            "target": "n2",
            "label": "WORKED_WITH",
            "relType": "WORKED_WITH",
            "elementType": "edge",
        }
        result = build_element_properties_content(data)
        assert isinstance(result, html.Div)

    def test_edge_shows_rel_type(self):
        data = {
            "id": "e1",
            "source": "n1",
            "target": "n2",
            "relType": "COLLABORATED",
            "elementType": "edge",
        }
        result = build_element_properties_content(data)
        text = self._flatten_text(result)
        assert "COLLABORATED" in text

    def test_edge_shows_relationship_subtype(self):
        data = {
            "id": "e1",
            "source": "n1",
            "target": "n2",
            "relType": "WORKED_WITH",
            "elementType": "edge",
        }
        result = build_element_properties_content(data)
        text = self._flatten_text(result)
        assert "Relationship" in text

    def test_edge_shows_from_and_to(self):
        data = {
            "id": "e1",
            "source": "alice",
            "target": "bob",
            "relType": "WORKED_WITH",
            "elementType": "edge",
        }
        result = build_element_properties_content(data)
        text = self._flatten_text(result)
        assert "from" in text
        assert "to" in text

    def test_edge_no_expand_button(self):
        data = {
            "id": "e1",
            "source": "n1",
            "target": "n2",
            "relType": "X",
            "elementType": "edge",
        }
        result = build_element_properties_content(data)
        ids = self._collect_ids(result)
        assert "expand-node-btn" not in ids

    def test_edge_extra_props_visible(self):
        data = {
            "id": "e1",
            "source": "n1",
            "target": "n2",
            "relType": "WORKED_WITH",
            "weight": 5,
            "elementType": "edge",
        }
        result = build_element_properties_content(data)
        text = self._flatten_text(result)
        assert "weight" in text

    def test_edge_render_only_line_color_hidden(self):
        """The collaboration edge's ``_edge_line_color`` must not reach the panel.

        It is a render-only hex string read by the stylesheet via
        ``data(_edge_line_color)``; showing it leaks a meaningless colour code
        into the user-facing properties table.  The underscore prefix is what
        hides it, so this pins the contract that renaming it back to a bare
        ``line_color`` would break.
        """
        data = {
            "id": "collab:n1:n2",
            "source": "n1",
            "target": "n2",
            "relType": "COLLABORATES",
            "weight": 42,
            "normalized_weight": 88.3,
            "_edge_line_color": "#ef4444",
            "elementType": "edge",
        }
        result = build_element_properties_content(data)
        text = self._flatten_text(result)
        assert "_edge_line_color" not in text
        assert "#ef4444" not in text
        assert "normalized_weight" in text

    # --- Metric (i) tooltips ---

    def _collect_popovers(self, component):
        """Collect every ``dbc.Popover`` under *component*."""
        found = []
        if isinstance(component, dbc.Popover):
            found.append(component)
        children = getattr(component, 'children', None)
        if children is None:
            return found
        if not isinstance(children, list):
            children = [children]
        for child in children:
            found.extend(self._collect_popovers(child))
        return found

    def test_undefined_metric_key_has_no_popover(self):
        """Ordinary property rows must not grow an (i) icon.

        Guards the registry lookup: only documented derived metrics get help,
        so the plain-key path stays identical to the pre-tooltip rendering.
        """
        data = {
            "id": "e1",
            "source": "n1",
            "target": "n2",
            "relType": "WORKED_WITH",
            "weight": 5,
            "elementType": "edge",
        }
        result = build_element_properties_content(data)
        assert self._collect_popovers(result) == []

    def test_edge_normalized_weight_has_tooltip(self):
        """The edge's ``normalized_weight`` row carries an (i) popover."""
        data = {
            "id": "e1",
            "source": "n1",
            "target": "n2",
            "relType": "COLLABORATES",
            "weight": 42,
            "normalized_weight": 88.3,
            "elementType": "edge",
        }
        result = build_element_properties_content(data)
        popovers = self._collect_popovers(result)
        assert len(popovers) == 1
        assert popovers[0].target.startswith("panel-metric-info-")
        assert "0-100 scale" in self._flatten_text(popovers[0])

    def test_node_hub_score_has_tooltip(self):
        """The node's ``hub_score`` row carries an (i) popover."""
        data = {
            "id": "github::Person::alice",
            "wba_id": "github::Person::alice",
            "label": "Alice",
            "nodeType": "Person",
            "community": 0,
            "hub_score": 15.0,
            "elementType": "node",
        }
        result = build_element_properties_content(data)
        popovers = self._collect_popovers(result)
        assert len(popovers) == 1
        assert "weighted degree" in self._flatten_text(popovers[0])

    def test_tooltip_icon_ids_are_unique_across_renders(self):
        """Successive renders must not reuse a popover target id.

        The panel is rebuilt on every selection, and Dash targets popovers by
        id; a repeated id would make the icon open a stale popover (or none).
        """
        data = {
            "id": "e1",
            "source": "n1",
            "target": "n2",
            "relType": "COLLABORATES",
            "normalized_weight": 88.3,
            "elementType": "edge",
        }
        first = self._collect_popovers(build_element_properties_content(data))[0]
        second = self._collect_popovers(build_element_properties_content(data))[0]
        assert first.target != second.target

    def test_metric_key_cell_keeps_key_text(self):
        """The help icon is additive: the row still shows its key label."""
        data = {
            "id": "e1",
            "source": "n1",
            "target": "n2",
            "relType": "COLLABORATES",
            "normalized_weight": 88.3,
            "elementType": "edge",
        }
        result = build_element_properties_content(data)
        assert "normalized_weight" in self._flatten_text(result)

    # --- Node with a `source` property (regression) ---

    def test_node_with_source_property_is_not_misclassified_as_edge(self):
        """A node carrying a legitimate ``source`` Neo4j property (e.g. a Jira
        Issue) must not be treated as an edge.  Regression guard for the
        ``"source" in data`` heuristic that previously leaked ``wba_id`` as
        ``WBA_ID`` and dropped the synthetic ``ID`` row."""
        data = {
            "id": "neo4j-internal-id",
            "wba_id": "jira::Issue::PROJ-123",
            "label": "PROJ-123",
            "nodeType": "Issue",
            "elementType": "node",
            "source": "jira",
            "summary": "Fix the login bug",
        }
        result = build_element_properties_content(data)
        text = self._flatten_text(result)
        assert "Relationship" not in text
        assert "from" not in text
        assert "jira::Issue::PROJ-123" in text
        assert "neo4j-internal-id" not in text

    # --- Explain link scoping (plan 016) ---

    _EDGE = {
        "id": "collab:a:b",
        "source": "a",
        "target": "b",
        "relType": "COLLABORATES",
        "weight": 47.0,
        "normalized_weight": 88.3,
        "elementType": "edge",
    }
    _NODE = {
        "id": "a",
        "wba_id": "github::Person::a",
        "label": "Alice",
        "nodeType": "Person",
        "weight": 47.0,
        "elementType": "node",
    }

    def _has_component(self, component, component_type):
        if isinstance(component, component_type):
            return True
        children = getattr(component, 'children', None)
        if children is None:
            return False
        if not isinstance(children, (list, tuple)):
            children = [children]
        return any(self._has_component(child, component_type) for child in children)

    def _collect_anchors(self, component):
        anchors = []
        if isinstance(component, html.A):
            anchors.append(component)
        children = getattr(component, 'children', None)
        if children is None:
            return anchors
        if not isinstance(children, (list, tuple)):
            children = [children]
        for child in children:
            anchors += self._collect_anchors(child)
        return anchors

    def _anchor_with_id(self, component, anchor_id):
        return next(
            (a for a in self._collect_anchors(component) if a.id == anchor_id), None
        )

    def test_edge_explain_link_present_when_enabled(self):
        result = build_element_properties_content(
            self._EDGE, explain_edge_enabled=True, edge_action_prefix="collab"
        )
        assert "collab-explain-link" in self._collect_ids(result)

    def test_edge_explain_link_absent_by_default(self):
        result = build_element_properties_content(self._EDGE)
        assert "collab-explain-link" not in self._collect_ids(result)
        assert not any("explain-link" in str(i) for i in self._collect_ids(result))
        assert self._collect_anchors(result) == []

    def test_edge_explain_link_absent_when_disabled(self):
        result = build_element_properties_content(
            self._EDGE, explain_edge_enabled=False, edge_action_prefix="collab"
        )
        assert "collab-explain-link" not in self._collect_ids(result)
        assert self._collect_anchors(result) == []

    def test_node_explain_link_absent_even_when_enabled(self):
        """The link is edge-branch only; a node carrying the same ``weight`` key
        must never grow it, which is what proves the registry does not leak."""
        result = build_element_properties_content(
            self._NODE, explain_edge_enabled=True, edge_action_prefix="collab"
        )
        assert "collab-explain-link" not in self._collect_ids(result)
        assert self._collect_anchors(result) == []

    def test_explain_prefix_is_used_verbatim(self):
        result = build_element_properties_content(
            self._EDGE, explain_edge_enabled=True, edge_action_prefix="ego"
        )
        assert "ego-explain-link" in self._collect_ids(result)

    def test_explain_enabled_without_prefix_raises(self):
        with pytest.raises(ValueError):
            build_element_properties_content(self._EDGE, explain_edge_enabled=True)

    def test_edge_default_output_unchanged(self):
        """The graph page and timeline call the panel without the new parameters
        and must get exactly today's output: no appendage beyond the table."""
        result = build_element_properties_content(self._EDGE)
        assert len(result.children) == 2
        text = self._flatten_text(result)
        assert "Explain" not in text

    def test_edge_branch_returns_two_children_when_enabled(self):
        """With ``explain_edge_enabled`` the edge branch returns header + table
        (two children) and no ``html.Hr`` -- the below-table appendage is gone."""
        result = build_element_properties_content(
            self._EDGE, explain_edge_enabled=True, edge_action_prefix="collab"
        )
        assert len(result.children) == 2
        assert not self._has_component(result, html.Hr)

    def test_normalized_weight_is_not_linked(self):
        """Only ``weight`` explains; linking ``normalized_weight`` would imply the
        explanation reconciles with the 0-100 value."""
        result = build_element_properties_content(
            self._EDGE, explain_edge_enabled=True, edge_action_prefix="collab"
        )
        anchors = self._collect_anchors(result)
        assert anchors == [self._anchor_with_id(result, "collab-explain-link")]
        assert "normalized_weight" in self._flatten_text(result)

    def test_explain_link_text_matches_plain_value(self):
        """The link shows the same formatted value the plain cell would."""
        result = build_element_properties_content(
            self._EDGE, explain_edge_enabled=True, edge_action_prefix="collab"
        )
        anchor = self._anchor_with_id(result, "collab-explain-link")
        assert anchor is not None
        assert self._flatten_text(anchor) == "47.0"


@pytest.mark.unit
class TestRenderPropertiesTableValueRegistry:
    """The value-cell decorator registry and its no-context default path."""

    def _collect_ids(self, component):
        ids = set()
        component_id = getattr(component, 'id', None)
        if component_id:
            ids.add(component_id)
        children = getattr(component, 'children', None)
        if children is None:
            return ids
        if not isinstance(children, (list, tuple)):
            children = [children]
        for child in children:
            ids |= self._collect_ids(child)
        return ids

    def test_default_path_is_byte_identical_for_a_decorated_key(self):
        """``weight`` has a registered decorator; with no ``cell_context`` (and
        with a context that carries no prefix) the output is unchanged.

        Compared by ``repr`` because Dash's nested layout components (``Tbody``,
        ``Clipboard``, ...) do not implement value-based ``__eq__`` -- ``==`` on
        two structurally identical tables is ``False`` regardless.
        """
        items = [("weight", 47.0)]
        plain = repr(render_properties_table(items))
        assert repr(render_properties_table(items, cell_context={})) == plain
        assert repr(
            render_properties_table(
                items, cell_context={"explain_link_prefix": None}
            )
        ) == plain
        assert repr(render_properties_table(items, cell_context=None)) == plain

    def test_the_decorated_key_really_does_change_with_a_prefix(self):
        """Non-vacuity for the test above: the same key with a prefix does render
        an anchor, so the default-path equality is meaningful."""
        items = [("weight", 47.0)]
        linked = render_properties_table(
            items, cell_context={"explain_link_prefix": "collab"}
        )
        assert "collab-explain-link" in self._collect_ids(linked)

    def test_undecorated_key_is_plain_with_a_context(self):
        items = [("some_other_key", 5.0)]
        rendered = render_properties_table(
            items, cell_context={"explain_link_prefix": "collab"}
        )
        assert self._collect_ids(rendered) == set()


# ---------------------------------------------------------------------------
# create_time_slider_pair
# ---------------------------------------------------------------------------

@pytest.mark.unit
class TestCreateTimeSliderPair:
    """Tests for ``create_time_slider_pair`` in graph/components/sliders.py."""

    def _collect_ids(self, component):
        """Collect all component IDs recursively."""
        ids = set()
        component_id = getattr(component, 'id', None)
        if component_id:
            ids.add(component_id)
        children = getattr(component, 'children', None)
        if children is None:
            return ids
        if not isinstance(children, list):
            children = [children]
        for child in children:
            ids |= self._collect_ids(child)
        return ids

    def test_returns_html_div(self):
        """T1.1: Verify create_time_slider_pair returns a html.Div."""
        from ui.pages.graph.components.sliders import create_time_slider_pair
        result = create_time_slider_pair("created", "Created At")
        assert isinstance(result, html.Div)

    def test_has_four_children(self):
        """T1.1: Verify the div has 4 children: label, coarse, fine, value label."""
        from ui.pages.graph.components.sliders import create_time_slider_pair
        result = create_time_slider_pair("created", "Created At")
        assert result.children is not None
        children = result.children
        assert isinstance(children, list)
        assert len(children) == 4

    def test_children_types(self):
        """T1.1: Verify the 4 children have the correct types."""
        from ui.pages.graph.components.sliders import create_time_slider_pair
        result = create_time_slider_pair("created", "Created At")
        children = result.children
        assert isinstance(children[0], html.Label)
        # Check the slider instances via repr/type check
        from dash import dcc
        assert isinstance(children[1], dcc.RangeSlider)
        assert isinstance(children[2], dcc.RangeSlider)
        assert isinstance(children[3], html.Small)

    def test_fine_slider_matches_coarse_initially(self):
        """T1.2: Fine slider min/max/value matches coarse slider initially."""
        from ui.pages.graph.components.sliders import create_time_slider_pair
        result = create_time_slider_pair("created", "Created At")
        children = result.children
        coarse = children[1]
        fine = children[2]
        assert fine.min == coarse.min
        assert fine.max == coarse.max
        assert fine.value == coarse.value

    def test_correct_ids(self):
        """T1.1/T1.2: Verify component IDs based on suffix."""
        from ui.pages.graph.components.sliders import create_time_slider_pair
        result = create_time_slider_pair("seen", "Last Seen")
        ids = self._collect_ids(result)
        assert "time-slider-seen" in ids
        assert "time-slider-seen-fine" in ids
        assert "time-slider-seen-label" in ids

    def test_section_style_matches_details_panel(self):
        """T1.3: Verify the section div uses the same boxed style as the details panel."""
        from ui.pages.graph.components.sliders import create_time_slider_pair
        result = create_time_slider_pair("updated", "Last Updated")
        style = result.style or {}
        assert "var(--color-background-pale)" in str(style.get("backgroundColor", ""))
        assert "var(--color-border-gray)" in str(style.get("border", ""))
        assert style.get("borderRadius") == "4px"
        assert style.get("padding") == "8px"
