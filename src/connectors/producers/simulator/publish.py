"""Rate-limited publishing to RabbitMQ with post-run DLQ verification."""

from __future__ import annotations

import asyncio
import os
import time
from dataclasses import dataclass
from typing import Callable

import aio_pika
from aio_pika.abc import AbstractChannel, AbstractConnection

from common.activity_signal.models import ActivitySignal
from common.logger import logger
from common.messaging.rabbitmq import RabbitMQPublisher

DEFAULT_RABBITMQ_URL = "amqp://guest:guest@localhost:5672/"
DLQ_NAME = "activity_signals_dlq"
SOURCE_QUEUES: tuple[str, ...] = ("github_queue", "jira_queue", "confluence_queue")
_POLL_SECONDS = 5.0
_PROGRESS_SECONDS = 2.0
_DRAIN_TIMEOUT_SECONDS = 1800.0


class PublishError(Exception):
    """Raised when publishing cannot be completed safely."""


@dataclass(frozen=True)
class PublishResult:
    published: int
    elapsed_seconds: float
    dlq_before: int
    dlq_after: int
    queue_depths: dict[str, int]
    drain_seconds: float | None


def rabbitmq_url() -> str:
    return os.environ.get("RABBITMQ_URL", DEFAULT_RABBITMQ_URL)


async def queue_depths(
    url: str, queues: tuple[str, ...], connection: AbstractConnection | None = None
) -> dict[str, int]:
    owned = connection is None
    active = connection or await aio_pika.connect_robust(url)
    channel: AbstractChannel = await active.channel()
    try:
        depths: dict[str, int] = {}
        for name in queues:
            declared = await channel.declare_queue(name, passive=True)
            depths[name] = declared.declaration_result.message_count or 0
        return depths
    finally:
        await channel.close()
        if owned:
            await active.close()


def validate_corpus(signals: list[ActivitySignal]) -> int:
    for signal in signals:
        ActivitySignal.model_validate_json(signal.model_dump_json())
    return len(signals)


def histogram(signals: list[ActivitySignal]) -> dict[str, dict[str, int]]:
    result: dict[str, dict[str, int]] = {}
    for signal in signals:
        result.setdefault(signal.source, {})
        result[signal.source][signal.entity_type] = (
            result[signal.source].get(signal.entity_type, 0) + 1
        )
    return result


async def _publish_all(
    signals: list[ActivitySignal], rate: float, emit: Callable[[str], None]
) -> float:
    started = time.monotonic()
    interval = 1.0 / rate if rate > 0 else 0.0
    total = len(signals)
    emit(f"Publishing {total} signals at {rate:g}/s...")
    last_progress = started
    async with RabbitMQPublisher(rabbitmq_url()) as publisher:
        for index, signal in enumerate(signals, start=1):
            await publisher.publish(signal)
            if interval:
                target = started + index * interval
                delay = target - time.monotonic()
                if delay > 0:
                    await asyncio.sleep(delay)
            now = time.monotonic()
            if now - last_progress >= _PROGRESS_SECONDS or index == total:
                elapsed = now - started
                percent = 100.0 * index / total if total else 100.0
                emit(
                    f"Published {index}/{total} ({percent:.1f}%) — "
                    f"{index / max(elapsed, 1e-9):.1f}/s"
                )
                last_progress = now
    return time.monotonic() - started


async def _wait_for_drain(url: str) -> tuple[dict[str, int], float | None]:
    started = time.monotonic()
    connection = await aio_pika.connect_robust(url)
    try:
        while True:
            depths = await queue_depths(url, SOURCE_QUEUES, connection)
            if all(depth == 0 for depth in depths.values()):
                return depths, time.monotonic() - started
            if time.monotonic() - started > _DRAIN_TIMEOUT_SECONDS:
                logger.warning(
                    f"Queues did not drain within {_DRAIN_TIMEOUT_SECONDS:.0f}s: {depths}"
                )
                return depths, None
            await asyncio.sleep(_POLL_SECONDS)
    finally:
        await connection.close()


async def publish_corpus(
    signals: list[ActivitySignal], rate: float, emit: Callable[[str], None]
) -> PublishResult:
    url = rabbitmq_url()
    before = (await queue_depths(url, (DLQ_NAME,)))[DLQ_NAME]
    if before:
        emit(f"DLQ already holds {before} message(s) before publishing")
    elapsed = await _publish_all(signals, rate, emit)
    emit("Waiting for the source queues to drain...")
    depths, drain_seconds = await _wait_for_drain(url)
    after = (await queue_depths(url, (DLQ_NAME,)))[DLQ_NAME]
    if after > before:
        raise PublishError(
            f"activity_signals_dlq grew from {before} to {after}; "
            "a published signal was rejected downstream"
        )
    return PublishResult(
        published=len(signals),
        elapsed_seconds=elapsed,
        dlq_before=before,
        dlq_after=after,
        queue_depths=depths,
        drain_seconds=drain_seconds,
    )


def run_publish(
    signals: list[ActivitySignal], rate: float, emit: Callable[[str], None]
) -> PublishResult:
    return asyncio.run(publish_corpus(signals, rate, emit))
