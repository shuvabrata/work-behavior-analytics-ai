"""Render the query catalog as a reference block for the Neo4j agent prompt.

The block is a flat, deterministic dump of every catalog query's tabular
variant. It is cached in a module global and re-rendered only when the
catalog's on-disk fingerprint changes, so a catalog edit made through the
admin API is picked up on the next request with no explicit invalidation hook.
"""

from __future__ import annotations

import os
from pathlib import Path
import tempfile
import threading

from api.query_catalog import CatalogQuery, catalog_fingerprint, get_default_catalog_dir, load_catalog
from common.logger import logger

CATALOG_DATA_DIR = Path("/app/data")
CATALOG_BLOCK_FILENAME = "agent_catalog_prompt.md"

_WHAT_IT_IS_LABEL = "**What it is:** "
_WHAT_IT_IS_MARKER = "**What it is:**"

_context_lock = threading.Lock()
_cached_block: str | None = None  # pylint: disable=invalid-name
_cached_fingerprint: tuple[tuple[str, int, int], ...] | None = None  # pylint: disable=invalid-name


def _extract_what_it_is(description: str) -> str:
    """Return the sentence following the ``**What it is:**`` label.

    Only the first paragraph is returned; the ``How it helps`` / ``What-If``
    sections that follow are dropped to keep the block compact.
    """
    index = description.find(_WHAT_IT_IS_MARKER)
    if index == -1:
        return ""
    tail = description[index + len(_WHAT_IT_IS_MARKER):].strip()
    paragraph = tail.split("\n\n", 1)[0]
    return " ".join(paragraph.split())


def _render_entry(query: CatalogQuery) -> str | None:
    """Render one catalog query, or ``None`` when it has no tabular variant."""
    tabular = query.queries.get("tabular")
    if not tabular:
        return None

    lines = [f"### {query.id} — {query.name}"]
    if query.summary:
        lines.append(query.summary)
    if query.parameters:
        params = ", ".join(f"${parameter.name}" for parameter in query.parameters)
        lines.append(f"Parameters: {params}")
    what_it_is = _extract_what_it_is(query.description)
    if what_it_is:
        lines.append(f"{_WHAT_IT_IS_LABEL}{what_it_is}")
    lines.append("```cypher")
    lines.append(tabular.rstrip())
    lines.append("```")
    return "\n".join(lines)


def render_catalog_block() -> str:
    """Render every catalog query as a reference block.

    The output is byte-identical for identical catalog input: no timestamps and
    no per-request values. Queries with no tabular variant are skipped.
    """
    entries = [
        entry
        for query in load_catalog()
        if (entry := _render_entry(query)) is not None
    ]
    return "\n\n".join(entries)


def _write_block_file(text: str) -> None:
    """Best-effort atomic write of the rendered block to the data directory.

    The file is an inspectable byproduct; the module global is authoritative
    and the file is never read on the request path. Any failure is logged and
    swallowed so a read-only or missing data directory cannot break a request.
    """
    target = CATALOG_DATA_DIR / CATALOG_BLOCK_FILENAME
    try:
        descriptor, temp_name = tempfile.mkstemp(
            dir=target.parent,
            prefix=f".{CATALOG_BLOCK_FILENAME}.",
            suffix=".tmp",
        )
    except OSError as exc:
        logger.warning(f"Could not write the agent catalog block to {target}: {exc}")
        return

    try:
        with os.fdopen(descriptor, "w", encoding="utf-8") as handle:
            handle.write(text)
        os.replace(temp_name, target)
    except OSError as exc:
        Path(temp_name).unlink(missing_ok=True)
        logger.warning(f"Could not write the agent catalog block to {target}: {exc}")


def build_catalog_context() -> str:
    """Return the cached catalog block, re-rendering when the catalog changes."""
    global _cached_block, _cached_fingerprint  # noqa: PLW0603

    base_dir = get_default_catalog_dir()
    fingerprint = catalog_fingerprint(base_dir)

    with _context_lock:
        if _cached_block is not None and _cached_fingerprint == fingerprint:
            return _cached_block

        block = render_catalog_block()
        _cached_block = block
        _cached_fingerprint = fingerprint

    logger.info(f"Rendered agent query catalog block: {len(block)} characters")
    _write_block_file(block)
    return block


def invalidate_catalog_context() -> None:
    """Drop the cached block so the next call re-renders unconditionally.

    Not needed for correctness (the fingerprint check invalidates it); it exists
    so tests have a deterministic reset, mirroring ``clear_catalog_cache``.
    """
    global _cached_block, _cached_fingerprint  # noqa: PLW0603
    with _context_lock:
        _cached_block = None
        _cached_fingerprint = None
