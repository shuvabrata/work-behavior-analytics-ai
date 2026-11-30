"""Shared ``/app/graph?cypher=`` deep-link builders.

Both the Activity Timeline detail modal and the collaboration Explain modal link
into the Graph page on a node (or a pair).  The builders live here rather than in
a page package because a module inside one page package cannot be imported by
another — importing a page package runs its ``__init__``, which registers that
page's callbacks.
"""

from __future__ import annotations

from urllib.parse import quote


def _node_pattern(var: str, wba_id: str) -> str:
    """Return a label-scoped Cypher pattern that resolves ``wba_id`` to a node.

    A Person is resolved through its ``IdentityMapping`` plus one ``MAPS_TO``
    hop, because a Person's provider-scoped id may not be its node id at all
    (Decision 9b).  Every other entity type is matched directly on its own id,
    which the per-label ``id`` index serves as a seek.
    """
    source, entity_type, entity_id = wba_id.split("::", 2)
    if entity_type == "Person":
        mapping_id = f"{source}::IdentityMapping::{entity_id}"
        return (
            f"(i_{var}:IdentityMapping {{id: '{mapping_id}'}})"
            f"-[:MAPS_TO]-({var}:Person)"
        )
    return f"({var}:{entity_type} {{id: '{wba_id}'}})"


def graph_deep_link(lane_wba_id: str, related_wba_id: str | None) -> str:
    """Return the ``/app/graph?cypher=`` URL for this event's entities.

    With a ``related_wba_id`` the query loads the two nodes and the
    relationship between them (what the modal shows); without one — history
    scope, where there is no other side — it loads the lane node and its
    immediate neighbours.  The ``?cypher=`` shape is the one
    ``pages/search.py:349`` and ``:458`` construct; the Graph page reads it in
    ``handle_url_deep_link_tab`` (``graph/callbacks/right_panel.py:100-105``) to
    open the Console tab, pre-fill the query and auto-execute it.

    Both labels are read from their own WBA id (``{source}::{type}::{id}``), so
    callers pass ids only — the same ``split("::", 2)[1]`` idiom
    ``selection_from_wba_ids`` uses.

    **Both MATCHes are label-scoped on purpose.**  The ``id`` index is
    **per-label** (every entity label, created by
    ``src/api/scripts/create_neo4j_indexes.py``), so an *unlabelled*
    ``MATCH (a {id: …})`` cannot use any of them — it plans as
    ``AllNodesScan > Filter``.  Both labels come from parsed WBA ids, and
    ``detail_payload`` only ever passes ids that came from a validated lane key
    (``parse_wba_id`` in ``service.py``) or from the API's ``related_wba_id``.

    **A Person id is matched through its ``IdentityMapping``.**  A Person id on
    either side may be a provider-scoped id whose Person node was never created,
    because Neo4j deduped the person onto another provider's canonical node
    (Decision 9b).  The label alone would then match nothing and the Graph page
    would open empty.  Anchoring on the ``IdentityMapping`` (which *is* created
    for every provider identity) and hopping one ``MAPS_TO`` to the Person
    resolves the deduped case as well as the ordinary one, since a non-deduped
    Person has its own mapping too.
    """
    lane_pattern = _node_pattern("a", lane_wba_id)
    if related_wba_id:
        cypher = (
            f"MATCH {lane_pattern} "
            f"MATCH {_node_pattern('b', related_wba_id)} "
            "MATCH (a)-[r]-(b) RETURN a, r, b LIMIT 50"
        )
    else:
        cypher = (
            f"MATCH {lane_pattern} "
            "OPTIONAL MATCH (a)-[r]-(b) RETURN a, r, b LIMIT 50"
        )
    return f"/app/graph?cypher={quote(cypher)}"


def graph_deep_link_for_node(wba_id: str) -> str:
    """Return the ``/app/graph?cypher=`` URL that opens the Graph on one node.

    The single-node form: the node and its immediate neighbours, bounded by a
    ``LIMIT``.  It mirrors :func:`graph_deep_link`'s own single-node branch, so
    both share the label-scoped ``MATCH`` and the Person ``IdentityMapping`` hop
    (see :func:`_node_pattern`).
    """
    cypher = (
        f"MATCH {_node_pattern('n', wba_id)} "
        "OPTIONAL MATCH (n)-[r]-(m) RETURN n, r, m LIMIT 50"
    )
    return f"/app/graph?cypher={quote(cypher)}"
