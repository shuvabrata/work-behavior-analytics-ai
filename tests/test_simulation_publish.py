"""Progress-output tests for the simulator publisher."""

from __future__ import annotations

import types
from datetime import datetime, timezone

import pytest

from common.activity_signal.models import (
    ActivitySignal,
    PersonAttributes,
)

import connectors.producers.simulator.publish as publish

pytestmark = pytest.mark.unit


class _FakePublisher:
    def __init__(self, url: str) -> None:
        self.url = url
        self.published = 0

    async def __aenter__(self) -> "_FakePublisher":
        return self

    async def __aexit__(self, *exc: object) -> bool:
        return False

    async def publish(self, signal: ActivitySignal) -> None:
        self.published += 1


def _signals(count: int) -> list[ActivitySignal]:
    return [
        ActivitySignal(
            source="jira",
            id=f"person-{index}",
            source_config="https://acme.atlassian.net",
            connector_url="http://api:8000/connectors/jira",
            event_time=datetime(2026, 1, 1, tzinfo=timezone.utc),
            attributes=PersonAttributes(full_name=f"Person {index}"),
        )
        for index in range(count)
    ]


@pytest.mark.asyncio
async def test_publish_all_emits_progress_lines(monkeypatch: pytest.MonkeyPatch) -> None:
    clock = iter(float(value) for value in range(1, 1000))
    fake_time = types.SimpleNamespace(monotonic=lambda: next(clock))
    monkeypatch.setattr(publish, "time", fake_time)
    monkeypatch.setattr(publish, "RabbitMQPublisher", _FakePublisher)

    lines: list[str] = []
    await publish._publish_all(_signals(10), 0.0, lines.append)

    assert lines[0].startswith("Publishing 10 signals at")
    progress = [line for line in lines if line.startswith("Published ")]
    assert len(progress) >= 2
    assert progress[-1].startswith("Published 10/10")
