"""Integration test: merge_repository accepts the ISO datetimes GitHub sends.

The real GitHub producer emits ``created_at`` as a full ISO datetime
(e.g. ``"2026-09-03T09:00:00+00:00"``), which ``date()`` rejects with
``Text cannot be parsed to a Date``.  The merge normalizes to the ISO date
prefix, so both a full datetime and a date-only string must persist as a
Neo4j ``Date``.

Run with::

    pytest -m "integration and neo4j" tests/test_neo4j_repository_created_at.py -q
"""

from __future__ import annotations

from uuid import uuid4

import pytest
from neo4j import GraphDatabase
from neo4j.time import Date

from api.settings import settings
from connectors.neo4j_db.models import Repository, merge_repository


pytestmark = [pytest.mark.integration, pytest.mark.neo4j]


@pytest.fixture(scope="module")
def neo4j_driver() -> GraphDatabase.driver:
    """Create a Neo4j driver using application settings."""
    driver = GraphDatabase.driver(
        settings.NEO4J_URI,
        auth=(settings.NEO4J_USERNAME, settings.NEO4J_PASSWORD),
    )
    try:
        driver.verify_connectivity()
    except Exception as exc:
        pytest.skip(f"Cannot connect to Neo4j: {exc}")
    yield driver
    driver.close()


def _repository(repo_id: str, created_at: str) -> Repository:
    return Repository(
        id=repo_id,
        name="acme/x",
        url="https://github.com/acme/x",
        language="Python",
        is_private=False,
        topics=[],
        created_at=created_at,
    )


def _stored_created_at(driver: GraphDatabase.driver, repo_id: str) -> Date:
    with driver.session() as session:
        record = session.run(
            "MATCH (r:Repository {id: $id}) RETURN r.created_at AS d", id=repo_id
        ).single()
    assert record is not None, f"Repository {repo_id} was not written"
    return record["d"]  # type: ignore[no-any-return]


def test_merge_repository_accepts_iso_datetime_and_date_only(neo4j_driver) -> None:
    repo_id = f"github::Repository::plan070-{uuid4()}"
    try:
        with neo4j_driver.session() as session:
            merge_repository(session, _repository(repo_id, "2026-09-03T09:00:00+00:00"))
        assert _stored_created_at(neo4j_driver, repo_id) == Date(2026, 9, 3)

        with neo4j_driver.session() as session:
            merge_repository(session, _repository(repo_id, "2025-01-15"))
        assert _stored_created_at(neo4j_driver, repo_id) == Date(2025, 1, 15)
    finally:
        with neo4j_driver.session() as session:
            session.run(
                "MATCH (r:Repository {id: $id}) DETACH DELETE r", id=repo_id
            ).consume()
