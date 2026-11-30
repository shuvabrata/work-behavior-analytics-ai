"""Assembly of the per-layer explanation for a single collaboration pair.

Reconciliation invariant (the property the whole feature rests on):

    For any pair, ``sum(sub_score over enabled layers)`` equals
    ``total_collaboration_score`` as the scoring query returns it for that pair
    under the same definitional config.

``evidence_count`` is the scoring query's own count expression, and this module
applies the same damping it applies — ``raw × weight`` or ``log(raw + 1) ×
weight`` per ``LAYER_DAMPING``. The explain query applies no damping; this is the
single place the arithmetic exists.
"""

import math
from typing import Any, Dict, Iterable, List, Literal, Mapping, cast

from api.api.graph.v1.model import ExplainArtifact, ExplainLayer, ExplainRole
from common.logger import logger
from domain.collaboration.config import (
    LAYER_DAMPING,
    LAYER_LABELS,
    LAYER_ORDER,
    LAYER_UNITS,
    CollaborationNetworkConfig,
)

OUTPUT_ONLY_GATES: tuple[str, str, str] = ("min_pair_score", "exclude_bots", "focus_id")
"""Gates the explain query accepts and reports but never binds.

Decision 9: the outer ``WHERE`` that applies these gates belongs to the scoring
query's pair-selection stage, not to the definition of what a pair is worth. The
explain query has no outer stage, so these keys are stripped from its parameters
by the service — their only role in the response is as reported values.
"""


def _build_artifact(raw: Mapping[str, Any]) -> ExplainArtifact:
    """Project one query artifact map onto the response model."""
    roles_raw = raw.get("roles")
    roles: List[ExplainRole] | None = None
    if roles_raw is not None:
        roles = [
            ExplainRole(person=str(role["person"]), role=str(role["role"]))
            for role in roles_raw
        ]
    url_raw = raw.get("url")
    url: str | None = None if url_raw is None else str(url_raw)
    return ExplainArtifact(
        kind=str(raw["kind"]),
        wba_id=str(raw["wba_id"]),
        label=str(raw["label"]),
        url=url,
        roles=roles,
    )


def build_layer_breakdown(
    records: Iterable[Mapping[str, Any]],
    config: CollaborationNetworkConfig,
) -> List[ExplainLayer]:
    """Turn the explain query's per-layer rows into one entry per layer.

    Every layer in ``LAYER_ORDER`` is present in the result — all 18 always,
    whether or not the query returned a row for it. A disabled layer and an
    enabled-but-empty layer are told apart by ``enabled``; both carry zero
    evidence, but only the enabled one means "no evidence".

    Args:
        records: Query rows, one per (pair, layer) with a non-zero count.
        config: The applied configuration; supplies ``weights`` and
                ``enabled_layers``.

    Returns:
        One :class:`ExplainLayer` per key in ``LAYER_ORDER``.
    """
    by_layer: Dict[str, Mapping[str, Any]] = {
        str(record["layer"]): record for record in records
    }

    enabled = set(config.enabled_layers)
    breakdown: List[ExplainLayer] = []

    for layer in LAYER_ORDER:
        record = by_layer.get(layer)
        evidence_count = int(record["evidence_count"]) if record else 0
        artifacts_total = int(record["artifacts_total"]) if record else 0
        artifacts = [
            _build_artifact(artifact) for artifact in (record["artifacts"] if record else [])
        ]

        is_enabled = layer in enabled
        weight = config.weights[layer]
        damping = cast(Literal["raw", "log"], LAYER_DAMPING[layer])
        raw = float(evidence_count)
        if not is_enabled:
            sub_score = 0.0
        elif damping == "raw":
            sub_score = raw * weight
        else:
            sub_score = math.log(raw + 1) * weight

        if artifacts_total > evidence_count:
            logger.warning(
                f"Explain layer '{layer}': {artifacts_total} distinct artifacts reported "
                f"against {evidence_count} evidence — the distinct count should never exceed "
                f"the raw count; carrying the row through as returned"
            )

        breakdown.append(
            ExplainLayer(
                key=layer,
                label=LAYER_LABELS[layer],
                enabled=is_enabled,
                weight=weight,
                damping=damping,
                unit=LAYER_UNITS[layer],
                evidence_count=evidence_count,
                raw_score=raw,
                sub_score=sub_score,
                artifacts=artifacts,
                artifacts_total=artifacts_total,
                truncated=artifacts_total > len(artifacts),
            )
        )

    return breakdown
