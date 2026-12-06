"""Live-stack integration tests for a NULL ``event_time`` end-to-end.

Two behaviours can only be proven against the running services:

1. **NULL dedup** — ``uq_activity_events_dedup`` must be ``NULLS NOT DISTINCT``.
   With Postgres' default ``NULLS DISTINCT``, every re-scan of a NULL-time
   signal inserts a duplicate row.  The writer is driven for real here.
2. **A NULL relationship property is rejected by Neo4j** — ``merge_relationship``
   interpolates properties inline into ``MERGE``, where a null value raises and
   nacks the whole signal to the DLQ.  The fix omits the key; this pins both
   halves of that contract.

Requires the Compose stack::

    docker compose up -d

Run with::

    pytest -m "integration and server" tests/test_activity_null_event_time.py -v
"""

from __future__ import annotations

import asyncio
from datetime import datetime, timezone
from typing import Any
from uuid import uuid4

import pytest

from common.activity_signal.models import (
    ActivitySignal,
    PersonAttributes,
    Relationship,
    RepositoryAttributes,
)
from connectors.consumers.activity_writer import ActivityWriter
from connectors.neo4j_db.models import Relationship as GraphRelationship
from connectors.neo4j_db.models import merge_relationship

import tests.auth_helpers as auth_helpers

pytestmark = [pytest.mark.integration, pytest.mark.server]


def _host_database_url() -> str:
    """Build a host-reachable asyncpg URL from the environment (never hard-coded)."""
    user = auth_helpers.env_value("POSTGRES_USER", "postgres")
    password = auth_helpers.env_value("POSTGRES_PASSWORD", "postgres")
    host = auth_helpers.env_value("POSTGRES_HOST", "127.0.0.1")
    port = auth_helpers.env_value("POSTGRES_PORT", "5432")
    db = auth_helpers.env_value("POSTGRES_DB", "postgres")
    return f"postgresql+asyncpg://{user}:{password}@{host}:{port}/{db}"


def _null_time_signal(marker: str) -> ActivitySignal:
    """An ActivitySignal with no usable timestamp and a unique content hash."""
    return ActivitySignal(
        source="github",
        id=f"test-null-et-{marker}",
        source_config="https://github.com",
        connector_url="https://localhost/connectors/github",
        event_time=None,
        version="1.0",
        attributes=RepositoryAttributes(
            name=f"repo-{marker}",
            description=f"NULL event_time dedup probe {marker}",
        ),
    )


def _count_events(signal_id: str) -> int:
    import psycopg2

    conn = psycopg2.connect(
        host=auth_helpers.env_value("POSTGRES_HOST", "127.0.0.1"),
        port=auth_helpers.env_value("POSTGRES_PORT", "5432"),
        user=auth_helpers.env_value("POSTGRES_USER", "postgres"),
        password=auth_helpers.env_value("POSTGRES_PASSWORD", "postgres"),
        dbname=auth_helpers.env_value("POSTGRES_DB", "postgres"),
    )
    try:
        with conn.cursor() as cur:
            cur.execute(
                "SELECT count(*) FROM activity_events WHERE signal_id = %s",
                (signal_id,),
            )
            return int(cur.fetchone()[0])
    finally:
        conn.close()


def _delete_events(signal_id: str) -> None:
    import psycopg2

    conn = psycopg2.connect(
        host=auth_helpers.env_value("POSTGRES_HOST", "127.0.0.1"),
        port=auth_helpers.env_value("POSTGRES_PORT", "5432"),
        user=auth_helpers.env_value("POSTGRES_USER", "postgres"),
        password=auth_helpers.env_value("POSTGRES_PASSWORD", "postgres"),
        dbname=auth_helpers.env_value("POSTGRES_DB", "postgres"),
    )
    try:
        with conn.cursor() as cur:
            cur.execute(
                "DELETE FROM activity_actions WHERE signal_id = %s", (signal_id,)
            )
            cur.execute(
                "DELETE FROM activity_events WHERE signal_id = %s", (signal_id,)
            )
        conn.commit()
    finally:
        conn.close()


class TestNullTimeDedup:
    @pytest.mark.asyncio
    async def test_same_null_time_signal_written_twice_yields_one_row(self) -> None:
        """NULLS NOT DISTINCT must make a NULL-time re-scan idempotent."""
        marker = uuid4().hex[:12]
        signal = _null_time_signal(marker)
        writer = ActivityWriter(_host_database_url())
        await writer.start()
        try:
            await writer.enqueue(signal)
            await writer.enqueue(signal)
        finally:
            await writer.close()

        try:
            assert _count_events(signal.signal_id) == 1
        finally:
            _delete_events(signal.signal_id)


class TestNeo4jNullRelationshipProperty:
    """A null relationship property raises; omitting the key works."""

    @pytest.fixture
    def neo4j_session(self) -> Any:
        from neo4j import GraphDatabase

        from api.settings import settings

        driver = GraphDatabase.driver(
            settings.NEO4J_URI,
            auth=(settings.NEO4J_USERNAME, settings.NEO4J_PASSWORD),
        )
        driver.verify_connectivity()
        session = driver.session()
        try:
            yield session
        finally:
            session.close()
            driver.close()

    def _cleanup(self, session: Any, from_id: str, to_id: str) -> None:
        session.run(
            "MATCH (n) WHERE n.id IN [$a, $b] DETACH DELETE n",
            a=from_id,
            b=to_id,
        ).consume()

    def test_null_property_value_is_rejected(self, neo4j_session: Any) -> None:
        from_id = f"null-et-probe-from-{uuid4().hex[:8]}"
        to_id = f"null-et-probe-to-{uuid4().hex[:8]}"
        rel = GraphRelationship(
            type="COMMENTED_ON",
            from_id=from_id,
            from_type="Person",
            to_id=to_id,
            to_type="PullRequest",
            properties={"timestamp": None},
        )
        try:
            with pytest.raises(Exception) as excinfo:
                merge_relationship(neo4j_session, rel)
            assert "null property" in str(excinfo.value).lower()
        finally:
            self._cleanup(neo4j_session, from_id, to_id)

    def test_omitted_key_creates_edge_without_timestamp(self, neo4j_session: Any) -> None:
        from_id = f"null-et-ok-from-{uuid4().hex[:8]}"
        to_id = f"null-et-ok-to-{uuid4().hex[:8]}"
        # The Step 8 conditional-dict form: omit the key entirely when falsy.
        props: dict[str, Any] = {}
        rel = GraphRelationship(
            type="COMMENTED_ON",
            from_id=from_id,
            from_type="Person",
            to_id=to_id,
            to_type="PullRequest",
            properties=props,
        )
        try:
            merge_relationship(neo4j_session, rel)
            record = neo4j_session.run(
                "MATCH (:Person {id: $from})-[r:COMMENTED_ON]->(:PullRequest {id: $to}) "
                "RETURN r.timestamp AS ts",
                **{"from": from_id, "to": to_id},
            ).single()
            assert record is not None
            assert record["ts"] is None
        finally:
            self._cleanup(neo4j_session, from_id, to_id)
