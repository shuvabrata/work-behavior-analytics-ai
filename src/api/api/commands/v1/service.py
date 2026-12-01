"""Business logic for the commands API.

Handles command creation (with RabbitMQ publishing), retrieval, listing,
and status updates from producer daemons.
"""

from __future__ import annotations

import uuid
from datetime import datetime, timezone
from typing import Any

from sqlalchemy import select, func as sa_func
from sqlalchemy.ext.asyncio import AsyncSession

from common.command_n_control.models import CommandEnvelope
from common.command_n_control.publisher import CommandPublisher
from common.logger import logger
from domain.connector_registry import CONNECTOR_REGISTRY
from api.db.models.command_status import CommandStatus
from api.settings import settings

# Valid status lifecycle transitions.
_VALID_TRANSITIONS: dict[str, set[str]] = {
    "pending": {"accepted", "failed"},
    "accepted": {"running", "failed", "cancelled"},
    "running": {"completed", "failed", "cancelled"},
    "completed": set(),
    "failed": set(),
    "cancelled": set(),
}


class ScanAlreadyInFlightError(Exception):
    """Raised when a ``scan`` command would duplicate one already in flight.

    A dedicated type rather than a ``ValueError`` because the router and the
    scheduler must tell it apart from "unknown target": the former maps it to a
    409, the latter skips the connector for this tick.
    """


def _validate_state_transition(current: str, new: str) -> None:
    """Raise ``ValueError`` if the transition is not allowed.

    Same-state transitions are always allowed (idempotent — useful when
    multiple processes race to set ``running``).  Terminal states have no
    outgoing transitions, including same-state.
    """
    if current == new:
        return  # same state is always valid (idempotent)
    allowed = _VALID_TRANSITIONS.get(current, set())
    if new not in allowed:
        raise ValueError(
            f"Invalid status transition: '{current}' → '{new}'. "
            f"Allowed transitions from '{current}': {sorted(allowed) or '(terminal)'}"
        )


def _is_producer_target(target: str) -> bool:
    """Check if a target matches a known producer container name."""
    for entry in CONNECTOR_REGISTRY.values():
        if entry.get("producer_container") == target:
            return True
    return False


async def create_and_publish_command(
    request: Any,  # CreateCommandRequest
    db: AsyncSession,
) -> CommandStatus:
    """Create a command record, publish to RabbitMQ, and return the result.

    1. Validates target (must be a known producer container or ``"*"``).
    2. Inserts a row in ``command_status`` with status ``"pending"``.
    3. Publishes a ``CommandEnvelope`` to the ``command_n_control`` exchange.
    4. On success, updates status to ``"accepted"``; on failure, sets to
       ``"failed"`` with an error message.
    """
    # Validate target.
    if request.target != "*" and not _is_producer_target(request.target):
        raise ValueError(f"Unknown target: '{request.target}'. Must be a known producer container or '*'.")

    # A second scan for the same target is rejected while one is in flight.
    # Checked before inserting: the new row would otherwise match itself.
    if request.command_type == "scan":
        in_flight_stmt = (
            select(CommandStatus)
            .where(
                CommandStatus.target == request.target,
                CommandStatus.command_type == "scan",
                CommandStatus.status.in_(("pending", "accepted", "running")),
            )
            .order_by(CommandStatus.created_at.desc())
            .limit(1)
        )
        in_flight = (await db.execute(in_flight_stmt)).scalar_one_or_none()
        if in_flight is not None:
            raise ScanAlreadyInFlightError(
                f"A scan for '{request.target}' is already in flight "
                f"(command_id={in_flight.command_id}, status={in_flight.status})."
            )

    command_id = uuid.uuid4()
    now = datetime.now(timezone.utc)

    # Insert the command record.
    cmd = CommandStatus(
        command_id=command_id,
        command_type=request.command_type,
        target=request.target,
        parameters=request.parameters,
        status="pending",
        created_at=now,
    )
    db.add(cmd)
    await db.flush()  # Get the ID assigned, but don't commit yet.

    # Build the command envelope.
    envelope = CommandEnvelope(
        command_id=command_id,
        command_type=request.command_type,
        target=request.target,
        parameters=request.parameters,
        issued_at=now,
    )

    # Publish to RabbitMQ.
    try:
        async with CommandPublisher(
            settings.RABBITMQ_URL,
            known_targets=[
                str(entry["producer_container"]) for entry in CONNECTOR_REGISTRY.values()
                if entry.get("producer_container")
            ],
        ) as pub:
            await pub.publish(envelope)
        cmd.status = "accepted"
        logger.info(f"Command published command_id={command_id} target={request.target}")
    except Exception as exc:
        logger.error(f"Failed to publish command command_id={command_id}: {exc}", exc_info=True)
        cmd.status = "failed"
        cmd.error_message = "Failed to publish to RabbitMQ"

    await db.commit()
    await db.refresh(cmd)
    return cmd


async def get_command(command_id: uuid.UUID, db: AsyncSession) -> CommandStatus | None:
    """Fetch a single command by its ``command_id``."""
    stmt = select(CommandStatus).where(CommandStatus.command_id == command_id)
    result = await db.execute(stmt)
    return result.scalar_one_or_none()


async def list_commands(
    db: AsyncSession,
    status: str | None = None,
    target: str | None = None,
    command_type: str | None = None,
    limit: int = 20,
    offset: int = 0,
) -> tuple[list[CommandStatus], int]:
    """List commands with optional filters and pagination.

    Returns a tuple of ``(commands, total_count)``.

    A status-filtered call returns exactly that status.  An unfiltered call
    returns the newest ``limit`` rows **plus** the newest non-terminal rows for
    the same target / command_type (capped at ``limit``), so an in-flight scan
    cannot fall out of the Recent Actions panel.  The merged list is re-sorted
    ``created_at DESC`` and may therefore exceed ``limit`` but never ``2 ×
    limit``; ``total`` is the merged length.
    """
    base_query = select(CommandStatus)
    count_query = select(sa_func.count(CommandStatus.id))  # pylint: disable=not-callable

    if status is not None:
        base_query = base_query.where(CommandStatus.status == status)
        count_query = count_query.where(CommandStatus.status == status)
    if target is not None:
        base_query = base_query.where(CommandStatus.target == target)
        count_query = count_query.where(CommandStatus.target == target)
    if command_type is not None:
        base_query = base_query.where(CommandStatus.command_type == command_type)
        count_query = count_query.where(CommandStatus.command_type == command_type)

    # Get total count.
    total_result = await db.execute(count_query)
    total = total_result.scalar() or 0

    # Fetch paginated results, newest first.
    base_query = base_query.order_by(CommandStatus.created_at.desc())
    base_query = base_query.offset(offset).limit(limit)
    result = await db.execute(base_query)
    commands = list(result.scalars().all())

    # Unfiltered first page: additionally surface the newest in-flight rows so a
    # running scan stays visible (and cancellable) even after newer rows push it
    # past ``limit``.  The ``offset == 0`` guard keeps paging from repeating them.
    if status is None and offset == 0:
        in_flight_query = select(CommandStatus).where(
            CommandStatus.status.in_(("pending", "accepted", "running"))
        )
        if target is not None:
            in_flight_query = in_flight_query.where(CommandStatus.target == target)
        if command_type is not None:
            in_flight_query = in_flight_query.where(CommandStatus.command_type == command_type)
        in_flight_query = (
            in_flight_query
            .order_by(CommandStatus.created_at.desc())
            .limit(limit)
        )
        in_flight_result = await db.execute(in_flight_query)
        in_flight = list(in_flight_result.scalars().all())

        merged: dict[uuid.UUID, CommandStatus] = {cmd.command_id: cmd for cmd in commands}
        for cmd in in_flight:
            merged.setdefault(cmd.command_id, cmd)
        commands = sorted(merged.values(), key=lambda c: c.created_at, reverse=True)
        total = len(commands)

    return commands, total


async def update_command_status(
    command_id: uuid.UUID,
    status_update: Any,  # CommandStatusUpdateRequest
    db: AsyncSession,
) -> CommandStatus:
    """Update the status of a command.

    Validates the state transition before applying changes.
    """
    cmd = await get_command(command_id, db)
    if cmd is None:
        raise ValueError(f"Command not found: command_id={command_id}")

    _validate_state_transition(cmd.status, status_update.status)

    cmd.status = status_update.status
    if status_update.error_message is not None:
        cmd.error_message = status_update.error_message
    if status_update.started_at is not None:
        cmd.started_at = status_update.started_at
    if status_update.completed_at is not None:
        cmd.completed_at = status_update.completed_at
    if status_update.result_summary is not None:
        cmd.result_summary = status_update.result_summary

    await db.commit()
    await db.refresh(cmd)
    return cmd