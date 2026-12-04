"""Contract tests: merge writes must surface Neo4j failures, not swallow them.

An unconsumed auto-commit result defers a server error to ``Session.close()``,
which logs and discards it — so the caller believes the write succeeded.  The
``merge_*`` helpers route every write through ``models._execute``, which consumes
the result; these tests lock in that a driver error reaches the caller.
"""

from __future__ import annotations

from typing import Any
from unittest.mock import MagicMock

import pytest
from neo4j.exceptions import Neo4jError

from connectors.neo4j_db.models import (
    Person,
    Relationship,
    Repository,
    merge_person,
    merge_relationship,
    merge_repository,
)


pytestmark = pytest.mark.unit


class _ConsumeRaises:
    """Stand-in for a Neo4j ``Result`` whose ``consume()`` surfaces a server error."""

    def __init__(self, error: Exception) -> None:
        self._error = error

    def consume(self) -> Any:
        raise self._error


class _ConsumeRecords:
    """Stand-in for a ``Result`` that consumes cleanly and counts the call."""

    def __init__(self) -> None:
        self.consume_calls = 0

    def consume(self) -> None:
        self.consume_calls += 1


def _failing_session() -> MagicMock:
    session = MagicMock()
    session.run.return_value = _ConsumeRaises(Neo4jError("boom"))
    return session


def _repository() -> Repository:
    return Repository(
        id="github::Repository::acme/x",
        name="acme/x",
        url="https://github.com/acme/x",
        language="Python",
        is_private=False,
        topics=[],
        created_at="2026-09-03T09:00:00+00:00",
    )


def _person() -> Person:
    return Person(
        id="github::Person::alice",
        name="Alice",
        email="alice@example.com",
        url=None,
    )


def _relationship() -> Relationship:
    return Relationship(
        type="CREATED_BY",
        from_id="github::Commit::abc",
        to_id="github::Person::alice",
        from_type="Commit",
        to_type="Person",
    )


def test_merge_repository_propagates_consume_error() -> None:
    with pytest.raises(Neo4jError):
        merge_repository(_failing_session(), _repository())


def test_merge_person_propagates_consume_error() -> None:
    with pytest.raises(Neo4jError):
        merge_person(_failing_session(), _person())


def test_merge_relationship_propagates_consume_error() -> None:
    with pytest.raises(Neo4jError):
        merge_relationship(_failing_session(), _relationship())


def test_merge_repository_consumes_the_result_exactly_once() -> None:
    session = MagicMock()
    result = _ConsumeRecords()
    session.run.return_value = result

    merge_repository(session, _repository())

    assert result.consume_calls == 1
    assert session.run.call_count == 1
