"""Jira ActivitySignal producer — unified entry point (daemon + scan).

Usage:
    python main.py                          # daemon mode (default)
    python main.py --mode scan ...          # one-shot scan mode

The daemon mode listens on the ``command_n_control`` RabbitMQ exchange for
``scan`` commands targeted at ``jira-producer``.  Each accepted command
spawns a child process in ``--mode scan`` that runs the existing one-shot
scan logic (loading its own config and reporting status via HTTP PATCH).

Environment variables:
    CONTAINER_NAME         (default: "jira-producer")
    RABBITMQ_URL           (default: "amqp://guest:guest@localhost:5672/")
    API_SERVER             (default: "http://localhost:8000")
    MAX_CONCURRENT_SCANS   (default: 5)
    JIRA_FETCH_COMMENTS    (default: "true") — skip per-entity comment fetching when "false"
    JIRA_COMMENT_FETCH_CONCURRENCY (default: 5) — parallel comment fetches per entity batch

Run via::

    PYTHONPATH=/app python connectors/producers/jira/main.py

Or in Docker::

    docker compose run jira-producer
"""

from __future__ import annotations

import asyncio
import os
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional

from common.activity_signal.models import (
    ActivitySignal,
    EpicAttributes,
    InitiativeAttributes,
    IssueAttributes,
    PersonAttributes,
    ProjectAttributes,
    Relationship,
    RelationshipTarget,
    SprintAttributes,
)
from common.activity_signal.timestamps import (
    parse_source_timestamp,
    resolve_expected_timestamp,
)
from common.messaging.rabbitmq import RabbitMQPublisher
from common.logger import logger
from connectors.producers.jira.jira_config import (
    create_jira_connection,
    load_config_from_file,
    load_config_from_server,
)
from connectors.producers.jira.fetch_jira import (
    fetch_comments,
    fetch_epics,
    fetch_initiatives,
    fetch_issues,
    fetch_projects,
    fetch_sprints_by_ids,
    fetch_user,
)
from connectors.producers.jira.map_jira import (
    extract_mentions_from_texts,
    extract_sprint_ids_from_issues,
    map_epic,
    map_initiative,
    map_issue,
    map_jira_user,
    map_project,
    map_sprint,
)
from connectors.producers.person_tracking import PersonSeenTracker, looks_like_profile
from connectors.producers.sync_cursor import get_sync_cursor, set_sync_cursor
from connectors.producers.daemon_common import ScanResult, producer_main
from connectors.producers.github.retry_with_backoff import WbaRetryTimeoutError

_SOURCE = "jira"
_VERSION = "1.0"
_TEXT_MAX = 2000

# Feature flag: set to "false" to skip per-entity comment fetching.
# Useful for large Jira instances where comment API calls would be too slow.
_JIRA_FETCH_COMMENTS = os.getenv("JIRA_FETCH_COMMENTS", "true").lower() in (
    "true", "1", "yes",
)

# Concurrency knob for per-entity comment fetching. Defaults to 5. Parallelizes
# the otherwise serial per-entity comment API round-trips, with retry-with-backoff
# (retry_with_backoff) absorbing rate-limit 429s so comments are not dropped.
# Lower to 1-3 on instances with stricter rate limits.
_JIRA_COMMENT_FETCH_CONCURRENCY = int(
    os.getenv("JIRA_COMMENT_FETCH_CONCURRENCY", "5")
)

# Feature flag + concurrency for the end-of-scan lookup of mention-only users.
_JIRA_LOOKUP_STUB_USERS = os.getenv("JIRA_LOOKUP_STUB_USERS", "true").lower() in ("true", "1", "yes")
_JIRA_USER_LOOKUP_CONCURRENCY = int(os.getenv("JIRA_USER_LOOKUP_CONCURRENCY", "3"))


def _truncate(value: Any) -> str:
    """Return *value* as a string truncated to ``_TEXT_MAX`` characters."""
    return str(value)[:_TEXT_MAX]


def _connector_url() -> str:
    api_server = os.environ.get("API_SERVER", "http://localhost:8000")
    return f"{api_server.rstrip('/')}/connectors/jira"


def _event_time_from(updated_at: str, created_at: str, entity_label: str = "") -> Optional[datetime]:
    """Parse ``updated_at`` (or fall back to ``created_at``) into a UTC datetime.

    Returns ``None`` when both fields are absent or unparseable. ``updated_at``
    is expected to always be present, so its absence logs at ERROR. Never
    returns ``datetime.now()``.
    """
    for raw in (updated_at, created_at):
        parsed = parse_source_timestamp(raw)
        if parsed is not None:
            return parsed
    return resolve_expected_timestamp(
        updated_at,
        entity_label=entity_label,
        field="updated_at",
    )


def _sprint_event_time(sprint_data: Dict[str, Any]) -> Optional[datetime]:
    """Resolve ``event_time`` for a Sprint.

    Priority: ``complete_date_iso`` → ``start_date_iso`` → ``end_date_iso`` →
    ``complete_date`` → ``start_date`` → ``end_date``. Prefers raw ISO strings
    (``*_date_iso``) over date-only strings for full timestamp precision.
    Returns ``None`` when no date field is usable; ``complete_date_iso`` is the
    field Jira always supplies on a completed sprint, so its absence logs at
    ERROR.
    """
    for field in (
        "complete_date_iso",
        "start_date_iso",
        "end_date_iso",
        "complete_date",
        "start_date",
        "end_date",
    ):
        parsed = parse_source_timestamp(sprint_data.get(field))
        if parsed is not None:
            logger.debug(
                f"Sprint timestamp: {parsed} extracted from {field} for sprint {sprint_data.get('name')!r}"
            )
            return parsed
    return resolve_expected_timestamp(
        sprint_data.get("complete_date_iso"),
        entity_label=f"Sprint {sprint_data.get('name')!r}",
        field="complete_date_iso",
    )


# ---------------------------------------------------------------------------
# Signal builders — return None on validation failure so callers can skip
# ---------------------------------------------------------------------------


def build_project_signal(
    project_data: Dict[str, Any],
    jira_base_url: str,
) -> Optional[ActivitySignal]:
    """Build an ActivitySignal for a Jira Project."""
    try:
        attrs = ProjectAttributes(
            project_id=project_data["project_id"],
            project_key=project_data["project_key"],
            project_name=project_data["project_name"],
            status=project_data.get("status"),
            project_type=project_data.get("project_type"),
            url=project_data.get("url"),
        )
        return ActivitySignal(
            source=_SOURCE,
            id=project_data["project_key"],
            source_config=jira_base_url,
            connector_url=_connector_url(),
            event_time=None,  # Project is a structural anchor; no timestamp from Jira API
            version=_VERSION,
            attributes=attrs,
        )
    except Exception as exc:
        logger.warning(f"Skipping Project signal for '{project_data.get('project_key')}' (validation error): {exc}")
        return None


def build_person_signal(
    user_data: Dict[str, Any],
    jira_base_url: str,
) -> Optional[ActivitySignal]:
    """Build an ActivitySignal for a Person (Jira user)."""
    account_id = user_data.get("account_id", "")
    # Fall back to the account_id when Jira supplies no display name, so a
    # mention-only user (known only by accountId, no profile) still produces a
    # Person signal whose ``full_name`` is populated end-to-end. This mirrors
    # the Confluence consumer convention and pre-plan-018 behavior. Clobber
    # protection lives in merge_person: ``name`` is never written to a raw
    # account-id value, while ``_display_name`` is filled (not blanked) for
    # such stubs, so a later richer signal can still upgrade the real name.
    full_name = user_data.get("display_name") or account_id
    try:
        attrs = PersonAttributes(
            full_name=full_name,
            account_id=account_id,
            email=user_data.get("email") or None,
        )
        return ActivitySignal(
            source=_SOURCE,
            id=account_id,
            source_config=jira_base_url,
            connector_url=_connector_url(),
            event_time=None,  # Jira user API provides no creation/modification timestamp
            version=_VERSION,
            attributes=attrs,
        )
    except Exception as exc:
        logger.warning(f"Skipping Person signal for '{account_id}' (validation error): {exc}")
        return None


def build_initiative_signal(
    initiative_data: Dict[str, Any],
    jira_base_url: str,
    project_id: Optional[str] = None,
    reporter_person_id: Optional[str] = None,
    assignee_person_id: Optional[str] = None,
    comments_data: Optional[List[Dict[str, Any]]] = None,
    mention_account_ids: Optional[List[str]] = None,
) -> Optional[ActivitySignal]:
    """Build an ActivitySignal for a Jira Initiative.

    Args:
        initiative_data: Normalized initiative dict from ``map_initiative()``.
        jira_base_url: Base URL of the Jira instance.
        project_id: Optional project key for PART_OF relationship.
        reporter_person_id: Optional accountId for REPORTED_BY relationship.
        assignee_person_id: Optional accountId for ASSIGNED_TO relationship.
        comments_data: Optional list of comment dicts, each with ``accountId``
            and ``timestamp`` keys. One COMMENTED_ON edge per comment.
        mention_account_ids: Optional list of @mentioned accountId strings.
            One MENTIONS edge per accountId (undirected, self-refs skipped).
    """
    try:
        attrs = InitiativeAttributes(
            key=initiative_data["key"],
            summary=_truncate(initiative_data.get("summary", "")),
            priority=initiative_data.get("priority", "None"),
            status=initiative_data.get("status", "Unknown"),
            created_at=initiative_data.get("created_at") or None,
            project_id=project_id,
            updated_at=initiative_data.get("updated_at") or None,
            duedate=initiative_data.get("duedate"),
            labels=initiative_data.get("labels"),
            components=initiative_data.get("components"),
            url=initiative_data.get("url"),
        )
        rels: List[Relationship] = []
        if project_id:
            rels.append(
                Relationship(
                    type="PART_OF",
                    direction=None,
                    target=RelationshipTarget(
                        source=_SOURCE,
                        entity_type="Project",
                        id=project_id,
                    ),
                )
            )
        if reporter_person_id:
            rels.append(
                Relationship(
                    type="REPORTED_BY",
                    direction=None,
                    target=RelationshipTarget(
                        source=_SOURCE,
                        entity_type="Person",
                        id=reporter_person_id,
                    ),
                )
            )

        # ASSIGNED_TO → Person
        if assignee_person_id:
            rels.append(
                Relationship(
                    type="ASSIGNED_TO",
                    direction=None,
                    target=RelationshipTarget(
                        source=_SOURCE,
                        entity_type="Person",
                        id=assignee_person_id,
                    ),
                )
            )

        # COMMENTED_ON → each comment (direction="IN", with timestamp property)
        for comment in (comments_data or []):
            account_id = comment.get("accountId")
            if not account_id:
                continue
            rels.append(
                Relationship(
                    type="COMMENTED_ON",
                    direction="IN",
                    target=RelationshipTarget(
                        source=_SOURCE,
                        entity_type="Person",
                        id=account_id,
                    ),
                    properties={"timestamp": comment.get("timestamp", "")},
                )
            )

        # MENTIONS → each @mentioned accountId (undirected, skip self-refs)
        for account_id in (mention_account_ids or []):
            if account_id == reporter_person_id:
                logger.debug(
                    f"Skipping self-mention: accountId={account_id} on initiative {initiative_data.get('key')}"
                )
                continue
            rels.append(
                Relationship(
                    type="MENTIONS",
                    direction=None,
                    target=RelationshipTarget(
                        source=_SOURCE,
                        entity_type="Person",
                        id=account_id,
                    ),
                )
            )

        return ActivitySignal(
            source=_SOURCE,
            id=initiative_data["key"],
            source_config=jira_base_url,
            connector_url=_connector_url(),
            event_time=_event_time_from(
                initiative_data.get("updated_at", ""),
                initiative_data.get("created_at", ""),
                entity_label=f"Initiative/{initiative_data.get('key')}",
            ),
            version=_VERSION,
            attributes=attrs,
            relationships=rels,
        )
    except Exception as exc:
        logger.warning(f"Skipping Initiative signal for '{initiative_data.get('key')}' (validation error): {exc}")
        return None


def build_epic_signal(
    epic_data: Dict[str, Any],
    jira_base_url: str,
    initiative_id: Optional[str] = None,
    project_id: Optional[str] = None,
    reporter_person_id: Optional[str] = None,
    assignee_person_id: Optional[str] = None,
    team_id: Optional[str] = None,
    comments_data: Optional[List[Dict[str, Any]]] = None,
    mention_account_ids: Optional[List[str]] = None,
) -> Optional[ActivitySignal]:
    """Build an ActivitySignal for a Jira Epic.

    Args:
        epic_data: Normalized epic dict from ``map_epic()``.
        jira_base_url: Base URL of the Jira instance.
        initiative_id: Optional initiative key for PART_OF relationship.
        project_id: Optional project key for PART_OF (when no initiative).
        reporter_person_id: Optional accountId for REPORTED_BY relationship.
        assignee_person_id: Optional accountId for ASSIGNED_TO relationship.
        team_id: Optional team id for TEAM relationship.
        comments_data: Optional list of comment dicts, each with ``accountId``
            and ``timestamp`` keys. One COMMENTED_ON edge per comment.
        mention_account_ids: Optional list of @mentioned accountId strings.
            One MENTIONS edge per accountId (undirected, self-refs skipped).
    """
    try:
        attrs = EpicAttributes(
            key=epic_data["key"],
            summary=_truncate(epic_data.get("summary", "")),
            priority=epic_data.get("priority", "None"),
            status=epic_data.get("status", "Unknown"),
            created_at=epic_data.get("created_at") or None,
            updated_at=epic_data.get("updated_at") or None,
            start_date=epic_data.get("start_date"),
            due_date=epic_data.get("due_date"),
            url=epic_data.get("url"),
        )
        rels: List[Relationship] = []
        if initiative_id:
            rels.append(
                Relationship(
                    type="PART_OF",
                    direction=None,
                    target=RelationshipTarget(
                        source=_SOURCE,
                        entity_type="Initiative",
                        id=initiative_id,
                    ),
                )
            )
        elif project_id:
            # Epic without an initiative still belongs to its project
            rels.append(
                Relationship(
                    type="PART_OF",
                    direction=None,
                    target=RelationshipTarget(
                        source=_SOURCE,
                        entity_type="Project",
                        id=project_id,
                    ),
                )
            )
        if reporter_person_id:
            rels.append(
                Relationship(
                    type="REPORTED_BY",
                    direction=None,
                    target=RelationshipTarget(
                        source=_SOURCE,
                        entity_type="Person",
                        id=reporter_person_id,
                    ),
                )
            )

        # ASSIGNED_TO → Person
        if assignee_person_id:
            rels.append(
                Relationship(
                    type="ASSIGNED_TO",
                    direction=None,
                    target=RelationshipTarget(
                        source=_SOURCE,
                        entity_type="Person",
                        id=assignee_person_id,
                    ),
                )
            )

        if team_id:
            rels.append(
                Relationship(
                    type="TEAM",
                    direction=None,
                    target=RelationshipTarget(
                        source=_SOURCE,
                        entity_type="Team",
                        id=team_id,
                    ),
                )
            )

        # COMMENTED_ON → each comment (direction="IN", with timestamp property)
        for comment in (comments_data or []):
            account_id = comment.get("accountId")
            if not account_id:
                continue
            rels.append(
                Relationship(
                    type="COMMENTED_ON",
                    direction="IN",
                    target=RelationshipTarget(
                        source=_SOURCE,
                        entity_type="Person",
                        id=account_id,
                    ),
                    properties={"timestamp": comment.get("timestamp", "")},
                )
            )

        # MENTIONS → each @mentioned accountId (undirected, skip self-refs)
        for account_id in (mention_account_ids or []):
            if account_id == reporter_person_id:
                logger.debug(f"Skipping self-mention: accountId={account_id} on epic {epic_data.get('key')}")
                continue
            rels.append(
                Relationship(
                    type="MENTIONS",
                    direction=None,
                    target=RelationshipTarget(
                        source=_SOURCE,
                        entity_type="Person",
                        id=account_id,
                    ),
                )
            )

        return ActivitySignal(
            source=_SOURCE,
            id=epic_data["key"],
            source_config=jira_base_url,
            connector_url=_connector_url(),
            event_time=_event_time_from(
                epic_data.get("updated_at", ""),
                epic_data.get("created_at", ""),
                entity_label=f"Epic/{epic_data.get('key')}",
            ),
            version=_VERSION,
            attributes=attrs,
            relationships=rels,
        )
    except Exception as exc:
        logger.warning(f"Skipping Epic signal for '{epic_data.get('key')}' (validation error): {exc}")
        return None


def build_sprint_signal(
    sprint_data: Dict[str, Any],
    jira_base_url: str,
) -> Optional[ActivitySignal]:
    """Build an ActivitySignal for a Jira Sprint."""
    try:
        attrs = SprintAttributes(
            name=sprint_data["name"],
            status=sprint_data.get("status", "Unknown"),
            goal=sprint_data.get("goal") or None,
            start_date=sprint_data.get("start_date") or None,
            end_date=sprint_data.get("end_date") or None,
            complete_date=sprint_data.get("complete_date") or None,
        )
        return ActivitySignal(
            source=_SOURCE,
            id=sprint_data["sprint_id"],
            source_config=jira_base_url,
            connector_url=_connector_url(),
            event_time=_sprint_event_time(sprint_data),
            version=_VERSION,
            attributes=attrs,
        )
    except Exception as exc:
        logger.warning(f"Skipping Sprint signal for '{sprint_data.get('name')}' (validation error): {exc}")
        return None


def build_issue_signal(
    issue_data: Dict[str, Any],
    jira_base_url: str,
    epic_id: Optional[str] = None,
    sprint_ids: Optional[List[str]] = None,
    assignee_person_id: Optional[str] = None,
    reporter_person_id: Optional[str] = None,
    team_id: Optional[str] = None,
    comments_data: Optional[List[Dict[str, Any]]] = None,
    mention_account_ids: Optional[List[str]] = None,
) -> Optional[ActivitySignal]:
    """Build an ActivitySignal for a Jira Issue.

    Args:
        issue_data: Normalized issue dict from ``map_issue()``.
        jira_base_url: Base URL of the Jira instance.
        epic_id: Optional epic key for PART_OF relationship.
        sprint_ids: Optional list of sprint ids for IN_SPRINT relationships.
        assignee_person_id: Optional accountId for ASSIGNED_TO relationship.
        reporter_person_id: Optional accountId for REPORTED_BY relationship.
        team_id: Optional team id for TEAM relationship.
        comments_data: Optional list of comment dicts, each with ``accountId``
            and ``timestamp`` keys. One COMMENTED_ON edge per comment.
        mention_account_ids: Optional list of @mentioned accountId strings.
            One MENTIONS edge per accountId (undirected, self-refs skipped).
    """
    try:
        attrs = IssueAttributes(
            key=issue_data["key"],
            summary=_truncate(issue_data.get("summary", "")),
            priority=issue_data.get("priority", "None"),
            status=issue_data.get("status", "Unknown"),
            type=issue_data.get("type", "Unknown"),
            created_at=issue_data.get("created_at") or None,
            updated_at=issue_data.get("updated_at") or None,
            story_points=issue_data.get("story_points") or None,
            url=issue_data.get("url"),
        )
        rels: List[Relationship] = []

        # PART_OF → Epic
        if epic_id:
            rels.append(
                Relationship(
                    type="PART_OF",
                    direction=None,
                    target=RelationshipTarget(
                        source=_SOURCE,
                        entity_type="Epic",
                        id=epic_id,
                    ),
                )
            )

        # IN_SPRINT → Sprint(s)
        for sid in (sprint_ids or []):
            rels.append(
                Relationship(
                    type="IN_SPRINT",
                    direction=None,
                    target=RelationshipTarget(
                        source=_SOURCE,
                        entity_type="Sprint",
                        id=sid,
                    ),
                )
            )

        # ASSIGNED_TO → Person
        if assignee_person_id:
            rels.append(
                Relationship(
                    type="ASSIGNED_TO",
                    direction=None,
                    target=RelationshipTarget(
                        source=_SOURCE,
                        entity_type="Person",
                        id=assignee_person_id,
                    ),
                )
            )

        # REPORTED_BY → Person
        if reporter_person_id:
            rels.append(
                Relationship(
                    type="REPORTED_BY",
                    direction=None,
                    target=RelationshipTarget(
                        source=_SOURCE,
                        entity_type="Person",
                        id=reporter_person_id,
                    ),
                )
            )

        # TEAM → Team
        if team_id:
            rels.append(
                Relationship(
                    type="TEAM",
                    direction=None,
                    target=RelationshipTarget(
                        source=_SOURCE,
                        entity_type="Team",
                        id=team_id,
                    ),
                )
            )

        # BLOCKS / DEPENDS_ON / RELATES_TO from Jira issue links
        for link in (issue_data.get("issue_links_raw") or []):
            link_type = link.get("type", {})
            outward_desc = link_type.get("outward", "").lower()
            inward_desc = link_type.get("inward", "").lower()
            if "outwardIssue" in link and outward_desc == "blocks":
                # This issue blocks the outward target
                target_key = link["outwardIssue"].get("key")
                if not target_key:
                    continue
                rels.append(
                    Relationship(
                        type="BLOCKS",
                        direction=None,
                        target=RelationshipTarget(
                            source=_SOURCE,
                            entity_type="Issue",
                            id=target_key,
                        ),
                    )
                )
            elif "inwardIssue" in link and "blocked by" in inward_desc:
                # This issue is blocked by the inward target → DEPENDS_ON
                target_key = link["inwardIssue"].get("key")
                if not target_key:
                    continue
                rels.append(
                    Relationship(
                        type="DEPENDS_ON",
                        direction=None,
                        target=RelationshipTarget(
                            source=_SOURCE,
                            entity_type="Issue",
                            id=target_key,
                        ),
                    )
                )
            elif "relates" in outward_desc or "relates" in inward_desc:
                # Symmetric "relates to" — use whichever side provides the target
                linked_issue = link.get("outwardIssue") or link.get("inwardIssue")
                if linked_issue:
                    target_key = linked_issue.get("key")
                    if not target_key:
                        continue
                    rels.append(
                        Relationship(
                            type="RELATES_TO",
                            direction=None,
                            target=RelationshipTarget(
                                source=_SOURCE,
                                entity_type="Issue",
                                id=target_key,
                            ),
                        )
                    )

        # COMMENTED_ON → each comment (direction="IN", with timestamp property)
        for comment in (comments_data or []):
            account_id = comment.get("accountId")
            if not account_id:
                continue
            rels.append(
                Relationship(
                    type="COMMENTED_ON",
                    direction="IN",
                    target=RelationshipTarget(
                        source=_SOURCE,
                        entity_type="Person",
                        id=account_id,
                    ),
                    properties={"timestamp": comment.get("timestamp", "")},
                )
            )

        # MENTIONS → each @mentioned accountId (undirected, skip self-refs)
        for account_id in (mention_account_ids or []):
            if account_id == reporter_person_id:
                logger.debug(f"Skipping self-mention: accountId={account_id} on issue {issue_data.get('key')}")
                continue
            rels.append(
                Relationship(
                    type="MENTIONS",
                    direction=None,
                    target=RelationshipTarget(
                        source=_SOURCE,
                        entity_type="Person",
                        id=account_id,
                    ),
                )
            )

        return ActivitySignal(
            source=_SOURCE,
            id=issue_data["key"],
            source_config=jira_base_url,
            connector_url=_connector_url(),
            event_time=_event_time_from(
                issue_data.get("updated_at", ""),
                issue_data.get("created_at", ""),
                entity_label=f"Issue/{issue_data.get('key')}",
            ),
            version=_VERSION,
            attributes=attrs,
            relationships=rels,
        )
    except Exception as exc:
        logger.warning(f"Skipping Issue signal for '{issue_data.get('key')}' (validation error): {exc}")
        return None


# ---------------------------------------------------------------------------
# Main async logic
# ---------------------------------------------------------------------------


async def publish_signals(
    publisher: RabbitMQPublisher,
    jira: Any,
    jira_base_url: str,
    lookback_days: int,
    max_results_per_page: int,
    last_synced_at: Optional[datetime] = None,
) -> Dict[str, int]:
    """Fetch all Jira entities and publish ActivitySignal events.

    Args:
        publisher: RabbitMQ publisher for ActivitySignal events.
        jira: Authenticated ``atlassian.Jira`` connection.
        jira_base_url: Base URL of the Jira instance.
        lookback_days: How far back to search on the first run.
        max_results_per_page: Page size for JQL searches.
        last_synced_at: Sync cursor timestamp; when present, ``updated >=`` is
            used so entities with new comment activity are re-fetched.

    Returns:
        Dict mapping entity type → count of successfully published signals.
    """
    published: Dict[str, int] = {}

    person_tracker = PersonSeenTracker()

    def _inc(entity_type: str) -> None:
        published[entity_type] = published.get(entity_type, 0) + 1

    async def _pub(sig: Optional[ActivitySignal]) -> None:
        if sig:
            await publisher.publish(sig)
            logger.info(f"Published entity_type={sig.entity_type} id={sig.id} signal with signal_id={sig.signal_id} ")
            _inc(sig.entity_type)

    # ------------------------------------------------------------------
    # Concurrency helpers
    # ------------------------------------------------------------------

    async def _emit_person(user_data: Dict[str, Any]) -> None:
        """Publish a Person signal unless an equal-or-richer one already went out."""
        account_id = user_data.get("account_id", "")
        if not account_id:
            return
        is_profile = looks_like_profile(
            account_id, user_data.get("display_name"), user_data.get("email")
        )
        if not person_tracker.claim(account_id, is_profile=is_profile):
            return
        await _pub(build_person_signal(user_data, jira_base_url))

    async def _process_entities(
        entity_items: List[Dict[str, Any]],
        map_fn: Any,
        build_fn: Any,
        entity_label: str,
        runner: Any = None,
    ) -> None:
        """Process a batch of entities with per-entity comment fetching.

        ``entity_items`` is a list of ``{"raw": <entity_raw>, "kwargs": {...}}``
        dicts, where ``kwargs`` holds the per-entity ``build_kwargs`` for
        ``_process_entity_with_comments`` (e.g. ``project_id``,
        ``reporter_person_id``, ``epic_id``).

        ``runner`` is an optional ``async callable(item) -> None`` invoked for
        each item in place of the default ``_process_entity_with_comments``
        call — used by the Issues batch to add per-entity error isolation and
        progress logging without changing Initiative/Epic behaviour.

        At the default ``JIRA_COMMENT_FETCH_CONCURRENCY=1`` this behaves
        exactly like a plain sequential loop. At higher concurrency, the
        per-entity coroutines are gathered behind an ``asyncio.Semaphore`` of
        ``_JIRA_COMMENT_FETCH_CONCURRENCY`` permits, bounding the number of
        in-flight comment API calls.
        """
        async def _run(item: Dict[str, Any]) -> None:
            if runner is not None:
                await runner(item)
            else:
                await _process_entity_with_comments(
                    item["raw"],
                    map_fn,
                    build_fn,
                    entity_label,
                    **item["kwargs"],
                )

        if _JIRA_COMMENT_FETCH_CONCURRENCY <= 1:
            for item in entity_items:
                await _run(item)
            return

        semaphore = asyncio.Semaphore(_JIRA_COMMENT_FETCH_CONCURRENCY)

        async def _process_with_semaphore(item: Dict[str, Any]) -> None:
            async with semaphore:
                await _run(item)

        tasks = [
            asyncio.create_task(_process_with_semaphore(item))
            for item in entity_items
        ]
        await asyncio.gather(*tasks)

    # ------------------------------------------------------------------
    # Per-entity comment + mention helper
    # ------------------------------------------------------------------

    async def _process_entity_with_comments(
        entity_raw: Dict[str, Any],
        map_fn: Any,
        build_fn: Any,
        entity_label: str,
        **build_kwargs: Any,
    ) -> None:
        """Fetch comments, parse mentions, emit Person signals, build & publish.

        This is the core Phase 2 loop: for each entity (Initiative, Epic,
        Issue), fetch its comments via the Jira REST API, extract @mentions
        from the description + comment bodies, emit Person signals for any
        previously unseen commenters or mentioned users, then build and
        publish the entity signal with COMMENTED_ON and MENTIONS edges.
        """
        entity_data = map_fn(entity_raw, jira_base_url)
        entity_key = entity_data.get("key", "?")
        jira_issue_id = entity_raw.get("id", "")

        comments_data: List[Dict[str, Any]] = []
        mention_account_ids: List[str] = []

        if _JIRA_FETCH_COMMENTS and jira_issue_id:
            comments_raw = await asyncio.to_thread(
                fetch_comments, jira, jira_issue_id
            )
            logger.debug(f"Fetched {len(comments_raw)} comments for {entity_label} '{entity_key}'")

            for c in comments_raw:
                author = c.get("author") or {}
                account_id = author.get("accountId")
                if not account_id:
                    continue
                comments_data.append({
                    "accountId": account_id,
                    "timestamp": c.get("created", ""),
                })

            # Parse ADF mentions from description + comment bodies
            description_adf = entity_raw.get("fields", {}).get("description")
            comment_bodies_adf: List[Dict[str, Any]] = []
            for c in comments_raw:
                body = c.get("body")
                if isinstance(body, dict):
                    comment_bodies_adf.append(body)
            mention_account_ids = extract_mentions_from_texts(
                description_adf, comment_bodies_adf,
            )
            logger.debug(
                f"Extracted {len(mention_account_ids)} mentions from {entity_label} '{entity_key}': "
                f"{mention_account_ids}"
            )

        # Emit Person signals for new commenters and mentioned users
        all_account_ids: set[str] = set()
        for c in comments_data:
            all_account_ids.add(c["accountId"])
        for m in mention_account_ids:
            all_account_ids.add(m)

        for account_id in all_account_ids:
            # Build a minimal Person signal from the accountId.
            # Full user data (displayName, email) is only available for
            # commenters; mentioned users get a stub. The stub carries the
            # account_id as its display_name so the Person node has a populated
            # (non-blank) label end-to-end. merge_person still guards against
            # treating that raw id as a real name: ``name`` is never set to the
            # id, and ``_display_name`` is only filled when empty, so a later
            # richer signal can still upgrade the real name.
            person_data: Dict[str, Any] = {
                "account_id": account_id,
                "display_name": account_id,
                "email": "",
            }
            # Enrich with commenter data if available
            for c in comments_data:
                if c.get("accountId") == account_id:
                    raw_author = None
                    for raw_c in comments_raw:
                        author = raw_c.get("author") or {}
                        if author.get("accountId") == account_id:
                            raw_author = author
                            break
                    if raw_author:
                        person_data = map_jira_user(raw_author)
                    break

            await _emit_person(person_data)

        # Build and publish the entity signal
        signal = build_fn(
            entity_data,
            jira_base_url,
            comments_data=comments_data or None,
            mention_account_ids=mention_account_ids or None,
            **build_kwargs,
        )
        await _pub(signal)

    # ------------------------------------------------------------------
    # Projects
    # ------------------------------------------------------------------
    logger.info("Fetching projects...")
    projects_raw = await asyncio.to_thread(fetch_projects, jira, max_results_per_page)
    logger.info(f"Fetched {len(projects_raw)} projects")
    # key → internal id map for downstream relationship wiring
    project_key_to_id: Dict[str, str] = {}

    for p_raw in projects_raw:
        p_data = map_project(p_raw, jira_base_url)
        project_key_to_id[p_data["project_key"]] = p_data["project_key"]
        logger.debug(f"Processing project '{p_data.get('project_key')}' ({p_data.get('project_name')})")
        await _pub(build_project_signal(p_data, jira_base_url))

    logger.info(f"Projects done ({published.get('Project', 0)})")

    # ------------------------------------------------------------------
    # Initiatives
    # ------------------------------------------------------------------
    logger.info(f"Fetching initiatives (lookback={lookback_days} days)...")
    initiatives_raw = await asyncio.to_thread(
        fetch_initiatives, jira, lookback_days, max_results_per_page, last_synced_at,
    )
    logger.info(f"Fetched {len(initiatives_raw)} initiatives")
    # issue_id (Jira) → internal id for Epic → Initiative wiring
    initiative_jira_id_to_id: Dict[str, str] = {}

    initiative_items: List[Dict[str, Any]] = []
    for i_raw in initiatives_raw:
        i_data = map_initiative(i_raw, jira_base_url)
        initiative_jira_id_to_id[i_raw.get("id", "")] = i_data["key"]
        project_key = i_data.get("project_key")
        project_id = project_key_to_id.get(project_key) if project_key else None

        # Person: reporter
        reporter_person_id = None
        reporter_raw = i_raw.get("fields", {}).get("reporter")
        if reporter_raw and isinstance(reporter_raw, dict):
            user_data = map_jira_user(reporter_raw)
            reporter_person_id = user_data.get("account_id", "")
            if reporter_person_id:
                await _emit_person(user_data)

        # Person: assignee
        assignee_person_id: Optional[str] = None
        assignee_raw = i_raw.get("fields", {}).get("assignee")
        if assignee_raw and isinstance(assignee_raw, dict):
            user_data = map_jira_user(assignee_raw)
            assignee_person_id = user_data.get("account_id", "")
            if assignee_person_id:
                await _emit_person(user_data)

        logger.debug(f"Processing initiative '{i_data.get('key')}': '{str(i_data.get('summary', ''))[:60]}'")
        initiative_items.append({
            "raw": i_raw,
            "kwargs": {
                "project_id": project_id,
                "reporter_person_id": reporter_person_id,
                "assignee_person_id": assignee_person_id,
            },
        })

    await _process_entities(
        initiative_items, map_initiative, build_initiative_signal, "Initiative",
    )

    logger.info(f"Initiatives done ({published.get('Initiative', 0)})")

    # ------------------------------------------------------------------
    # Epics
    # ------------------------------------------------------------------
    logger.info(f"Fetching epics (lookback={lookback_days} days)...")
    epics_raw = await asyncio.to_thread(
        fetch_epics, jira, lookback_days, max_results_per_page, last_synced_at,
    )
    logger.info(f"Fetched {len(epics_raw)} epics")
    # jira issue id → internal epic id for Issue → Epic wiring
    epic_jira_id_to_id: Dict[str, str] = {}

    epic_items: List[Dict[str, Any]] = []
    for e_raw in epics_raw:
        e_data = map_epic(e_raw, jira_base_url)
        epic_jira_id_to_id[e_raw.get("id", "")] = e_data["key"]

        # Resolve parent initiative
        parent_jira_id = e_data.get("parent_jira_id")
        initiative_id = initiative_jira_id_to_id.get(parent_jira_id) if parent_jira_id else None

        # Resolve project via epic's own project field
        project_obj = e_raw.get("fields", {}).get("project") or {}
        project_key = project_obj.get("key")
        project_id = project_key_to_id.get(project_key) if project_key else None

        reporter_raw = e_raw.get("fields", {}).get("reporter")
        reporter_person_id = None
        if reporter_raw and isinstance(reporter_raw, dict):
            user_data = map_jira_user(reporter_raw)
            reporter_person_id = user_data.get("account_id", "")
            if reporter_person_id:
                await _emit_person(user_data)

        # Person: assignee
        assignee_person_id = None
        assignee_raw = e_raw.get("fields", {}).get("assignee")
        if assignee_raw and isinstance(assignee_raw, dict):
            user_data = map_jira_user(assignee_raw)
            assignee_person_id = user_data.get("account_id", "")
            if assignee_person_id:
                await _emit_person(user_data)

        team_id = f"jira_team_{e_data['team_value']}" if e_data.get("team_value") else None

        logger.debug(f"Processing epic '{e_data.get('key')}': '{str(e_data.get('summary', ''))[:60]}'")
        epic_items.append({
            "raw": e_raw,
            "kwargs": {
                "initiative_id": initiative_id,
                "project_id": project_id,
                "reporter_person_id": reporter_person_id,
                "assignee_person_id": assignee_person_id,
                "team_id": team_id,
            },
        })

    await _process_entities(
        epic_items, map_epic, build_epic_signal, "Epic",
    )

    logger.info(f"Epics done ({published.get('Epic', 0)})")

    # ------------------------------------------------------------------
    # Issues (fetch all first so we can collect sprint IDs)
    # ------------------------------------------------------------------
    logger.info(f"Fetching issues (lookback={lookback_days} days, page_size={max_results_per_page})...")
    issues_raw = await asyncio.to_thread(
        fetch_issues, jira, lookback_days, max_results_per_page, last_synced_at,
    )
    sprint_ids_needed = extract_sprint_ids_from_issues(issues_raw)
    logger.info(f"Fetched {len(issues_raw)} issues; found {len(sprint_ids_needed)} unique sprint IDs")

    # ------------------------------------------------------------------
    # Sprints
    # ------------------------------------------------------------------
    logger.info(f"Fetching {len(sprint_ids_needed)} sprints by ID...")
    sprints_raw = await asyncio.to_thread(fetch_sprints_by_ids, jira, sprint_ids_needed)
    logger.info(f"Fetched {len(sprints_raw)} sprints")
    # jira sprint id string → internal sprint id for Issue → Sprint wiring
    sprint_jira_id_to_id: Dict[str, str] = {}

    for s_raw in sprints_raw:
        s_data = map_sprint(s_raw)
        sprint_jira_id_to_id[str(s_raw.get("id", ""))] = s_data["sprint_id"]
        logger.debug(f"Processing sprint '{s_data.get('name')}' (state={s_data.get('status')})")
        await _pub(build_sprint_signal(s_data, jira_base_url))

    logger.info(f"Sprints done ({published.get('Sprint', 0)})")

    # ------------------------------------------------------------------
    # Issues
    # ------------------------------------------------------------------
    issue_items: List[Dict[str, Any]] = []
    for raw in issues_raw:
        try:
            i_data = map_issue(raw, jira_base_url)
            fields = raw.get("fields", {})

            # Person: assignee
            assignee_person_id = None
            assignee_raw = fields.get("assignee")
            if assignee_raw and isinstance(assignee_raw, dict):
                user_data = map_jira_user(assignee_raw)
                assignee_person_id = user_data.get("account_id", "")
                if assignee_person_id:
                    await _emit_person(user_data)

            # Person: reporter
            reporter_person_id = None
            reporter_raw = fields.get("reporter")
            if reporter_raw and isinstance(reporter_raw, dict):
                user_data = map_jira_user(reporter_raw)
                reporter_person_id = user_data.get("account_id", "")
                if reporter_person_id:
                    await _emit_person(user_data)

            # Resolve parent epic
            parent_jira_id = i_data.get("parent_jira_id")
            epic_id = epic_jira_id_to_id.get(parent_jira_id) if parent_jira_id else None

            # Resolve sprints
            sprint_ref_ids = [
                sprint_jira_id_to_id[ref["id"]]
                for ref in i_data.get("sprint_refs", [])
                if ref.get("id") in sprint_jira_id_to_id
            ]

            team_id = f"jira_team_{i_data['team_value']}" if i_data.get("team_value") else None

            issue_items.append({
                "raw": raw,
                "kwargs": {
                    "epic_id": epic_id,
                    "sprint_ids": sprint_ref_ids,
                    "assignee_person_id": assignee_person_id,
                    "reporter_person_id": reporter_person_id,
                    "team_id": team_id,
                },
            })
        except WbaRetryTimeoutError:
            raise
        except Exception as exc:
            logger.warning(f"Issue skipped: {exc}")

    def _issue_runner_factory() -> Any:
        """Return an async runner that processes a single issue with isolation.

        A closure is used so the per-issue try/except (which logs "Issue
        skipped") is applied at runtime inside ``_process_entities`` — either
        sequentially or concurrently — rather than at item-build time.
        """
        processed = 0

        async def _run_issue(item: Dict[str, Any]) -> None:
            nonlocal processed
            processed += 1
            try:
                await _process_entity_with_comments(
                    item["raw"],
                    map_issue,
                    build_issue_signal,
                    "Issue",
                    **item["kwargs"],
                )
            except WbaRetryTimeoutError:
                raise
            except Exception as exc:
                logger.warning(f"Issue skipped: {exc}")
            if processed % 25 == 0:
                logger.info(f"  ... {processed}/{len(issue_items)} issues processed")

        return _run_issue

    await _process_entities(
        issue_items, map_issue, build_issue_signal, "Issue",
        runner=_issue_runner_factory(),
    )

    logger.info(f"Issues done ({published.get('Issue', 0)})")
    if _JIRA_LOOKUP_STUB_USERS:
        pending = sorted(person_tracker.stub_only_ids())
        if pending:
            logger.info(f"Looking up {len(pending)} mention-only Jira users...")
            semaphore = asyncio.Semaphore(max(1, _JIRA_USER_LOOKUP_CONCURRENCY))

            resolved = 0

            async def _lookup(account_id: str) -> None:
                nonlocal resolved
                async with semaphore:
                    raw = await asyncio.to_thread(fetch_user, jira, account_id)
                if not raw:
                    logger.info(f"Jira user lookup returned nothing account_id={account_id}; keeping stub")
                    return
                user_data = map_jira_user({**raw, "accountId": raw.get("accountId") or account_id})
                if user_data["account_id"] != account_id or not looks_like_profile(
                    account_id, user_data.get("display_name"), user_data.get("email")
                ):
                    # nothing richer than the stub we already sent
                    logger.info(
                        f"Jira user lookup had no usable profile account_id={account_id}; keeping stub"
                    )
                    return
                await _emit_person(user_data)
                resolved += 1
                # Log presence of an email, never its value (see plan 048 scope).
                logger.info(
                    f"Jira user lookup resolved account_id={account_id} "
                    f"display_name={user_data.get('display_name')!r} "
                    f"email_present={bool(user_data.get('email'))} "
                    f"({resolved}/{len(pending)})"
                )

            # return_exceptions=True: a bare gather() raises on the first failure
            # but leaves the other lookups running in worker threads, so they
            # could publish after the caller has torn the publisher down.
            # Wait for all of them, then re-raise the first error.
            results = await asyncio.gather(
                *(_lookup(a) for a in pending), return_exceptions=True
            )
            for result in results:
                if isinstance(result, BaseException):
                    raise result

    logger.info(f"Persons done ({published.get('Person', 0)})")

    return published


async def main_async() -> ScanResult:
    """Entry point — load config, run producer loop.

    Returns a :class:`ScanResult` describing the aggregate outcome across all
    configured Jira accounts.  An account that fails to connect or has any
    processing error is recorded as a failed item, but does not abort the
    remaining accounts.
    """
    rabbitmq_url = os.environ.get("RABBITMQ_URL", "amqp://guest:guest@localhost:5672/")
    config_source = os.getenv("CONFIGURATION_SOURCE", "FILE").upper()
    lookback_days = int(os.getenv("JIRA_LOOKBACK_DAYS", "90"))
    max_results_per_page = int(os.getenv("JIRA_MAX_RESULTS_PER_PAGE", "100"))

    logger.info(f"Jira ActivitySignal Producer starting (config_source={config_source})")

    if config_source == "SERVER":
        config = load_config_from_server()
    else:
        config = load_config_from_file()

    accounts: List[Dict[str, Any]] = config.get("account", [])
    result = ScanResult()
    if not accounts:
        logger.warning("No Jira accounts configured — exiting.")
        return result

    async with RabbitMQPublisher(rabbitmq_url) as publisher:
        for account in accounts:
            if not account.get("enabled", True):
                logger.info(f"Skipping disabled configuration for url: {account.get('url', 'unknown')}")
                continue

            jira_base_url: str = account.get("url", "").rstrip("/")
            if not jira_base_url:
                logger.warning("Skipping account with missing url")
                result.add_error("unknown", "missing url")
                result.items_processed += 1
                continue

            result.items_processed += 1

            try:
                jira = create_jira_connection({"account": [account]})
            except Exception as exc:
                logger.error(f"Failed to connect to Jira '{jira_base_url}': {exc}")
                result.add_error(jira_base_url, str(exc))
                continue

            try:
                last_synced_at = await get_sync_cursor(_SOURCE, jira_base_url)
                logger.info(f"Processing Jira '{jira_base_url}' (last_synced_at={last_synced_at})")

                scan_started_at = datetime.now(timezone.utc)
                published = await publish_signals(
                    publisher, jira, jira_base_url, lookback_days, max_results_per_page,
                    last_synced_at,
                )

                await set_sync_cursor(_SOURCE, jira_base_url, scan_started_at)

                total = sum(published.values())
                logger.info(f"Jira '{jira_base_url}' done — {total} signals published: {published}")
                result.items_succeeded += 1
            except WbaRetryTimeoutError as exc:
                # Retry budget exhausted — the account is incomplete. Do NOT
                # advance its sync cursor so the next scan re-considers it.
                logger.error(
                    f"Retry budget exhausted for Jira '{jira_base_url}' — skipping, will retry next scan: {exc}"
                )
                result.add_error(jira_base_url, str(exc))
            except Exception as exc:
                logger.error(f"Error processing Jira '{jira_base_url}': {exc}", exc_info=True)
                result.add_error(jira_base_url, str(exc))

    logger.info("Jira ActivitySignal Producer finished.")
    return result


def _get_test_item_id() -> int | None:
    """Read ``TEST_ITEM_ID`` from environment — set by daemon for ``--mode test``."""
    raw = os.environ.get("TEST_ITEM_ID")
    return int(raw) if raw else None


async def test_connection() -> tuple[bool, str]:
    """Test Jira connectivity.  Loads config, authenticates, returns result."""
    config_source = os.getenv("CONFIGURATION_SOURCE", "FILE").upper()
    config = load_config_from_server() if config_source == "SERVER" else load_config_from_file()
    accounts = config.get("account", [])

    item_id = _get_test_item_id()
    if item_id is not None:
        accounts = [a for a in accounts if a.get("id") == item_id]
        if not accounts:
            return (False, f"No Jira account config found with id={item_id}")

    for account in accounts:
        url = account.get("url", "")
        if not url:
            continue
        try:
            jira = create_jira_connection({"account": [account]})
            user = jira.myself()  # type: ignore[no-untyped-call]
            name = user.get("displayName", user.get("emailAddress", "Unknown"))
            return (True, f"Authenticated as {name}")
        except Exception as exc:
            return (False, f"Jira auth failed for {url}: {exc}")

    return (False, "No enabled Jira account configurations to test")


def main() -> None:
    """Unified CLI entry point — delegates to ``daemon_common``."""

    producer_main(
        description="Jira Producer",
        default_container="jira-producer",
        producer_main_path=__file__,
        scan_func=main_async,
        test_func=test_connection,
    )


if __name__ == "__main__":
    main()
