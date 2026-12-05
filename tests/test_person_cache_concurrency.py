"""Live concurrency test for the Person email race across queue consumers.

Two simulated consumer tasks (one Jira, one Confluence) resolve the same work
email at the same time.  The barrier is placed inside the ``merge_person`` write
seam so both threads pass their "no owner exists" email lookup before either
commits — that forces the ``person_email`` UNIQUE violation deterministically.

Run with::

    pytest -m "integration and neo4j" tests/test_person_cache_concurrency.py -q
"""

from __future__ import annotations

import threading
from typing import Any, Dict, List
from unittest.mock import patch
from uuid import uuid4

import pytest
from neo4j import GraphDatabase

from api.settings import settings
from connectors.commons.person_cache import PersonCache
from connectors.neo4j_db import models
from connectors.neo4j_db.models import Person, Relationship


pytestmark = [pytest.mark.integration, pytest.mark.neo4j]


@pytest.fixture(scope="module")
def neo4j_driver() -> GraphDatabase.driver:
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


def _run_race(driver: Any, tag: str) -> tuple[str, str]:
    email = f"race-{tag}@test.invalid"
    jira_id = f"race-{tag}"
    confluence_id = f"race-{tag}"
    jira_account = f"712020:race-{tag}"
    confluence_account = f"557058:race-{tag}"

    barrier = threading.Barrier(2)
    real_merge = models.merge_person

    def blocking_merge(
        session: Any,
        person: Person,
        relationships: List[Relationship] | None = None,
    ) -> None:
        barrier.wait(timeout=10)
        return real_merge(session, person, relationships)

    results: Dict[str, tuple[str, bool]] = {}
    errors: Dict[str, BaseException] = {}

    def worker(name: str, provider: str, person_id: str, account: str) -> None:
        cache = PersonCache()
        with driver.session() as session:
            with patch("connectors.commons.person_cache.merge_person", side_effect=blocking_merge):
                try:
                    results[name] = cache.get_or_create_person(
                        session, email=email, name="Race Person",
                        provider=provider, external_id=person_id, account_id=account,
                    )
                except BaseException as exc:  # noqa: BLE001 - report, don't swallow
                    errors[name] = exc

    threads = [
        threading.Thread(target=worker, args=("jira", "jira", jira_id, jira_account)),
        threading.Thread(target=worker, args=("confluence", "confluence", confluence_id, confluence_account)),
    ]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(timeout=30)

    with driver.session() as session:
        row = session.run(
            "MATCH (p:Person) WHERE p.email = $email RETURN count(p) AS n",
            email=email,
        ).single()
        count = row["n"] if row else 0
        session.run(
            "MATCH (p:Person) WHERE p.email = $email DETACH DELETE p",
            email=email,
        )

    if errors:
        raise AssertionError(f"thread errors: {errors}")
    assert count == 1, f"expected exactly one Person for {email}, found {count}"
    assert results["jira"][0] == results["confluence"][0], results
    return results["jira"][0], results["confluence"][0]


def test_concurrent_person_creation_adopts_winner(neo4j_driver: Any) -> None:
    for _ in range(5):
        tag = uuid4().hex
        first, second = _run_race(neo4j_driver, tag)
        assert first == second
