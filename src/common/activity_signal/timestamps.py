"""Timestamp resolution for producers.

A producer must never invent a timestamp.  A value it cannot find is ``None``,
and whether that is a bug or expected is decided by *which* resolver it called,
not by a value returned here.
"""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Any, Optional

from common.logger import logger

__all__ = ["parse_source_timestamp", "resolve_expected_timestamp"]


def parse_source_timestamp(raw: Any) -> Optional[datetime]:
    """Parse *raw* ISO-8601 text into a UTC-aware datetime, or ``None``.

    Returns ``None`` for a value that is absent, blank, or unparseable — the
    caller decides whether that is a bug.
    """
    if isinstance(raw, datetime):
        return raw if raw.tzinfo else raw.replace(tzinfo=timezone.utc)
    if not isinstance(raw, str) or not raw.strip():
        return None
    try:
        parsed = datetime.fromisoformat(raw.replace("Z", "+00:00"))
    except (ValueError, TypeError):
        return None
    return parsed if parsed.tzinfo else parsed.replace(tzinfo=timezone.utc)


def resolve_expected_timestamp(
    raw: Any,
    *,
    entity_label: str,
    field: str,
) -> Optional[datetime]:
    """Parse *raw*, logging at ERROR when it is missing.

    Use this for entities whose source API always returns *field*.  A missing
    or unparseable value means the integration broke or the upstream schema
    changed, not that the entity is dateless — so it is logged at ERROR (which
    is alertable) while the caller continues with ``None``.
    """
    parsed = parse_source_timestamp(raw)
    if parsed is None:
        logger.error(
            f"Expected timestamp missing: {entity_label!r} has no usable {field} "
            f"(got {raw!r}). The source API is expected to always supply this field — "
            f"check the request parameters and the upstream schema."
        )
    return parsed
