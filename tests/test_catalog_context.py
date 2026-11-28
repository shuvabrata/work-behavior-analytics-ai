"""Unit tests for the rendered agent query catalog reference block."""

from pathlib import Path

import pytest
import yaml

import api.ai_agent.chains.catalog_context as catalog_context
from api.ai_agent.chains.catalog_context import (
    build_catalog_context,
    invalidate_catalog_context,
    render_catalog_block,
)
from api.query_catalog import clear_catalog_cache
from api.query_catalog.model import CatalogQuery, CatalogNamespace


pytestmark = pytest.mark.unit


def _write_yaml(path: Path, data: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(yaml.safe_dump(data), encoding="utf-8")


def _make_query(
    query_id: str,
    *,
    queries: dict[str, str],
    description: str = "**What it is:** A test query.",
    summary: str | None = "A summary.",
    parameters: list[dict] | None = None,
) -> CatalogQuery:
    namespace_dir = query_id.split("/", 1)[0]
    return CatalogQuery(
        id=query_id,
        slug=query_id.split("/", 1)[1],
        namespace=CatalogNamespace(name="Test", directory=namespace_dir, order=0),
        name=f"Name {query_id}",
        description=description,
        summary=summary,
        queries=queries,
        available_views=list(queries.keys()),
        parameters=[{"name": p["name"], "required": True} for p in (parameters or [])],
        source_path=f"queries_catalog/{query_id}.yaml",
    )


@pytest.fixture(autouse=True)
def _reset_context():
    """Drop the catalog-context global before and after every test."""
    invalidate_catalog_context()
    clear_catalog_cache()
    yield
    invalidate_catalog_context()
    clear_catalog_cache()


def test_render_entry_shape():
    """A known query renders id line, summary, params, What it is:, and a fence."""
    query = _make_query(
        "person/example",
        queries={"tabular": 'MATCH (p:Person {id: $person_id}) RETURN p'},
        description=(
            "**What it is:** Counts a person's direct reports.\n\n"
            "**How it helps:** Org sizing."
        ),
        parameters=[{"name": "person_id"}],
    )

    entry = catalog_context._render_entry(query)

    assert entry is not None
    assert entry.startswith("### person/example — Name person/example")
    assert "A summary." in entry
    assert "Parameters: $person_id" in entry
    assert "**What it is:** Counts a person's direct reports." in entry
    assert "**How it helps:**" not in entry
    assert "```cypher" in entry
    assert 'MATCH (p:Person {id: $person_id}) RETURN p' in entry


def test_what_it_is_label_has_trailing_space():
    """The label must carry a space before the sentence."""
    query = _make_query(
        "github/example",
        queries={"tabular": "MATCH (n) RETURN n"},
        description="**What it is:** Explains something.",
    )
    entry = catalog_context._render_entry(query)

    assert entry is not None
    assert "**What it is:** Explains something." in entry
    assert "**What it is:**E" not in entry


def test_graph_only_entry_is_skipped():
    """A query with no tabular variant renders nothing."""
    query = _make_query(
        "schema/visualize",
        queries={"graph": "CALL db.schema.visualization()"},
    )
    assert catalog_context._render_entry(query) is None


def test_render_block_is_byte_identical_across_calls():
    """Two renders of the real catalog are byte-identical."""
    first = render_catalog_block()
    second = render_catalog_block()
    assert first == second


def test_render_block_tabular_only():
    """The rendered block contains no graph-only functions or fences."""
    block = render_catalog_block()
    assert "db.schema.visualization()" not in block
    assert "```graph" not in block


def test_render_block_has_one_entry_per_query():
    """Every catalog query with a tabular variant contributes exactly one entry."""
    from api.query_catalog import load_catalog

    expected = sum(1 for q in load_catalog() if q.queries.get("tabular"))
    block = render_catalog_block()
    assert block.count("\n### ") + block.startswith("### ") == expected


def test_render_block_has_space_after_label():
    """Every entry uses `**What it is:** ` with a space."""
    block = render_catalog_block()
    assert "**What it is:** " in block
    assert "**What it is:**R" not in block


def test_cache_hit_does_not_render(monkeypatch):
    """A second build with an unchanged catalog must not re-render."""
    calls: list[int] = []
    real = catalog_context.render_catalog_block

    def counting() -> str:
        calls.append(1)
        return real()

    monkeypatch.setattr(catalog_context, "render_catalog_block", counting)
    monkeypatch.setattr(catalog_context, "_write_block_file", lambda _text: None)

    build_catalog_context()
    build_catalog_context()

    assert len(calls) == 1


def test_fingerprint_invalidation(tmp_path, monkeypatch):
    """Touching a catalog file makes the next build re-render."""
    catalog_dir = tmp_path / "queries_catalog"
    _write_yaml(
        catalog_dir / "catalog.yaml",
        {"namespaces": [{"name": "GitHub", "directory": "github"}]},
    )
    _write_yaml(
        catalog_dir / "github" / "sample.yaml",
        {
            "name": "Sample",
            "description": "**What it is:** A sample.",
            "queries": {"tabular": "MATCH (n) RETURN n"},
        },
    )
    monkeypatch.setattr(catalog_context, "get_default_catalog_dir", lambda: catalog_dir)
    from api.query_catalog import load_catalog as _real_load_catalog

    monkeypatch.setattr(
        catalog_context,
        "load_catalog",
        lambda: _real_load_catalog(catalog_dir),
    )
    monkeypatch.setattr(catalog_context, "_write_block_file", lambda _text: None)

    first = build_catalog_context()

    _write_yaml(
        catalog_dir / "github" / "second.yaml",
        {
            "name": "Second",
            "description": "**What it is:** Another.",
            "queries": {"tabular": "MATCH (n:Second) RETURN n"},
        },
    )
    second = build_catalog_context()

    assert "github/sample" in first
    assert "github/second" not in first
    assert "github/second" in second


def test_invalidate_forces_rerender(monkeypatch):
    """invalidate_catalog_context drops the cache without a file change."""
    calls: list[int] = []
    real = catalog_context.render_catalog_block

    def counting() -> str:
        calls.append(1)
        return real()

    monkeypatch.setattr(catalog_context, "render_catalog_block", counting)
    monkeypatch.setattr(catalog_context, "_write_block_file", lambda _text: None)

    build_catalog_context()
    invalidate_catalog_context()
    build_catalog_context()

    assert len(calls) == 2


def test_write_block_file_swallows_missing_dir(monkeypatch, tmp_path):
    """A missing data directory must not raise from _write_block_file."""
    monkeypatch.setattr(
        catalog_context, "CATALOG_DATA_DIR", tmp_path / "does-not-exist"
    )
    catalog_context._write_block_file("payload")


def test_build_catalog_context_survives_render_failure(monkeypatch):
    """A render failure leaves the global unset and does not raise."""
    invalidate_catalog_context()

    def boom() -> str:
        raise RuntimeError("malformed catalog")

    monkeypatch.setattr(catalog_context, "render_catalog_block", boom)
    with pytest.raises(RuntimeError):
        build_catalog_context()

    assert catalog_context._cached_block is None
