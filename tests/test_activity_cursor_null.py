"""Unit tests for NULL-safe activity pagination.

These drive the real timeline endpoint through ASGI with a fake ``AsyncSession``
and assert on the generated SQL, so no database is required.  They pin the two
behaviours a NULL ``event_time`` needs: the cursor token round-trip (Step 12)
and the keyset predicate's NULL branch matching the ``NULLS LAST`` ordering
(Steps 11 and 13).
"""

from __future__ import annotations

import re
from datetime import datetime, timezone
from typing import Any

import httpx
import pytest

from api.api.activity.v1 import mock_data
from api.api.activity.v1.service import _decode_cursor, _encode_cursor
from api.db.models.activity_action import ActivityAction
from api.db.models.activity_event import ActivityEvent
from api.api_main import app

pytestmark = pytest.mark.unit

TIMELINE_URL = "/api/v1/activity/timeline"
_UTC = timezone.utc


class FakeResult:
    def __init__(self, rows: list[Any]) -> None:
        self._rows = rows

    def all(self) -> list[Any]:
        return self._rows

    def scalars(self) -> "FakeScalars":
        return FakeScalars(self._rows)

    def first(self) -> Any | None:
        return self._rows[0] if self._rows else None


class FakeScalars:
    def __init__(self, rows: list[Any]) -> None:
        self._rows = rows

    def all(self) -> list[Any]:
        return [
            row[0]
            if isinstance(row, tuple) and row and isinstance(row[0], ActivityAction)
            else row
            for row in self._rows
        ]


class FakeSession:
    """Fake ``AsyncSession`` serving NULL-time events and recording SQL."""

    def __init__(self, events: list[ActivityEvent]) -> None:
        self.events = events
        self.statements: list[Any] = []

    @staticmethod
    def _limit(stmt: Any) -> int | None:
        limit_clause = getattr(stmt, "_limit_clause", None)
        value = getattr(limit_clause, "value", None)
        return int(value) if value is not None else None

    async def execute(self, stmt: Any) -> FakeResult:
        self.statements.append(stmt)
        columns = [getattr(col, "name", None) for col in getattr(stmt, "_raw_columns", [])]
        if columns == ["display_name", "avatar_url"]:
            return FakeResult([None, None])
        if any(
            getattr(col, "name", None) == "activity_events"
            for col in getattr(stmt, "_raw_columns", [])
        ):
            limit = self._limit(stmt)
            rows = self.events if limit is None else self.events[:limit]
            return FakeResult(rows)
        return FakeResult([])


def _compiled_sql(stmt: Any) -> str:
    return re.sub(r"\s+", "", str(stmt.compile(compile_kwargs={"literal_binds": True})))


def _null_event(row_id: int) -> ActivityEvent:
    return ActivityEvent(
        id=row_id,
        signal_id=f"00000000-0000-0000-0000-0000000000{row_id:02d}",
        source="github",
        entity_type="Person",
        entity_id="alice",
        event_time=None,
        content_hash=f"hash{row_id}",
    )


@pytest.fixture
def fake_db(monkeypatch: pytest.MonkeyPatch) -> FakeSession:
    from api.db.session import get_async_db

    session = FakeSession(events=[_null_event(1), _null_event(2), _null_event(3)])

    async def override_get_async_db() -> Any:
        yield session

    app.dependency_overrides[get_async_db] = override_get_async_db
    yield session
    app.dependency_overrides.clear()


# ---------------------------------------------------------------------------
# Cursor token round-trip
# ---------------------------------------------------------------------------


class TestCursorNullToken:
    def test_null_time_round_trips(self) -> None:
        assert _decode_cursor(_encode_cursor(None, 7)) == (None, 7)

    def test_real_time_round_trips_unchanged(self) -> None:
        when = datetime(2024, 5, 10, 14, 30, 0, tzinfo=_UTC)
        assert _decode_cursor(_encode_cursor(when, 3)) == (when, 3)

    def test_naive_time_is_treated_as_utc(self) -> None:
        decoded_time, decoded_id = _decode_cursor(_encode_cursor(datetime(2024, 1, 1), 1))
        assert decoded_time == datetime(2024, 1, 1, tzinfo=_UTC)
        assert decoded_id == 1

    def test_mock_encoder_is_null_safe(self) -> None:
        cursor = mock_data._encode_cursor(None, 9)
        offset = mock_data._cursor_offset(cursor)
        assert offset == 9

    def test_mock_encoder_matches_real_encoder_framing(self) -> None:
        # Both encoders must emit the same payload for a real timestamp.
        when = datetime(2024, 5, 10, 14, 30, 0, tzinfo=_UTC)
        assert mock_data._encode_cursor(when, 4) == _encode_cursor(when, 4)


# ---------------------------------------------------------------------------
# Ordering and keyset predicate in generated SQL
# ---------------------------------------------------------------------------


class TestImplementedSqlForNulls:
    @pytest.mark.asyncio
    async def test_order_by_carries_nulls_last(self, fake_db: FakeSession) -> None:
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://t") as client:
            resp = await client.get(
                TIMELINE_URL,
                params={"wba_ids": "github::Person::alice", "scope": "history", "limit": 2},
            )
        assert resp.status_code == 200
        sql = _compiled_sql(fake_db.statements[-1])
        assert "event_timeDESCNULLSLAST" in sql

    @pytest.mark.asyncio
    async def test_page_two_predicate_has_null_branch(self, fake_db: FakeSession) -> None:
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://t") as client:
            page1 = await client.get(
                TIMELINE_URL,
                params={"wba_ids": "github::Person::alice", "scope": "history", "limit": 2},
            )
        assert page1.status_code == 200
        cursor = page1.json()["lanes"][0]["next_cursor"]
        assert cursor
        assert _decode_cursor(cursor) == (None, 2)
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://t") as client:
            page2 = await client.get(
                TIMELINE_URL,
                params={
                    "wba_ids": "github::Person::alice",
                    "scope": "history",
                    "limit": 2,
                    "cursor": cursor,
                },
            )
        assert page2.status_code == 200
        sql = _compiled_sql(fake_db.statements[-1])
        assert "activity_events.event_timeISNULL" in sql

    @pytest.mark.asyncio
    async def test_null_time_event_serialises(self, fake_db: FakeSession) -> None:
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://t") as client:
            resp = await client.get(
                TIMELINE_URL,
                params={"wba_ids": "github::Person::alice", "scope": "history", "limit": 3},
            )
        assert resp.status_code == 200
        events = resp.json()["lanes"][0]["events"]
        assert events
        assert all(ev["event_time"] is None for ev in events)
