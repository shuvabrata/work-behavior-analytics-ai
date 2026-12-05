"""Generate Confluence ActivitySignals from the resolved organization."""

from __future__ import annotations

import random
from dataclasses import dataclass
from datetime import datetime, time, timedelta, timezone

from common.activity_signal.models import (
    ActivitySignal,
    BlogpostAttributes,
    PageAttributes,
    PersonAttributes,
    Relationship,
    SpaceAttributes,
)

from connectors.producers.simulator.org.model import Person
from connectors.producers.simulator.time.profiles import sample_event_time

from .context import (
    GenerationContext,
    build_signal,
    division_domain,
    iso,
    make_relationship,
    pick_day,
    pick_person,
    structural_time,
)


@dataclass
class _PageDefinition:
    page_id: str
    title: str
    space_key: str
    creator: Person
    created: datetime
    parent_id: str | None
    versions: int


@dataclass
class _BlogDefinition:
    blog_id: str
    title: str
    space_key: str
    creator: Person
    created: datetime
    versions: int


def _structural_signals(context: GenerationContext) -> list[ActivitySignal]:
    org = context.org
    base_time = structural_time(org.window_start)
    signals: list[ActivitySignal] = []
    for space in org.spaces:
        signals.append(
            build_signal(
                "confluence",
                space.key,
                base_time,
                SpaceAttributes(
                    key=space.key,
                    name=space.name,
                    type="global",
                    url=f"https://acme.atlassian.net/wiki/spaces/{space.key}",
                ),
            )
        )
    for person in org.people:
        signals.append(
            build_signal(
                "confluence",
                person.identity.atlassian_account_id,
                base_time,
                PersonAttributes(
                    full_name=person.full_name,
                    account_id=person.identity.atlassian_account_id,
                    email=person.identity.email,
                ),
            )
        )
    return signals


_VERSION_PATTERN: tuple[int, ...] = (1, 1, 1, 1, 1, 1, 2, 2, 2, 3)


def _version_count(index: int) -> int:
    return _VERSION_PATTERN[index % len(_VERSION_PATTERN)]


def _page_definitions(
    context: GenerationContext, total: int
) -> list[_PageDefinition]:
    spaces = context.org.spaces
    if not spaces:
        return []
    pages_by_space: dict[str, list[str]] = {}
    definitions: list[_PageDefinition] = []
    for index in range(total):
        rng = context.rng("page", str(index))
        space = spaces[index % len(spaces)]
        creator = pick_person(rng, context, "doc")
        day = pick_day(rng, context, "page")
        created = sample_event_time(
            rng, day, creator.traits.timezone, creator.traits.work_profile
        )
        page_id = str(100_000 + index)
        candidates = pages_by_space.get(space.key, [])
        parent_id = (
            candidates[rng.randrange(len(candidates))]
            if candidates and rng.random() < 0.62
            else None
        )
        pages_by_space.setdefault(space.key, []).append(page_id)
        definitions.append(
            _PageDefinition(
                page_id=page_id,
                title=context.vocabulary.render(
                    rng, division_domain(context, creator), "page"
                ),
                space_key=space.key,
                creator=creator,
                created=created,
                parent_id=parent_id,
                versions=_version_count(index),
            )
        )
    return definitions


def _blog_definitions(
    context: GenerationContext, total: int
) -> list[_BlogDefinition]:
    spaces = context.org.spaces
    if not spaces:
        return []
    definitions: list[_BlogDefinition] = []
    for index in range(total):
        rng = context.rng("blogpost", str(index))
        space = spaces[index % len(spaces)]
        creator = pick_person(rng, context, "doc")
        day = pick_day(rng, context, "page")
        created = sample_event_time(
            rng, day, creator.traits.timezone, creator.traits.work_profile
        )
        definitions.append(
            _BlogDefinition(
                blog_id=f"blog-{index + 1}",
                title=context.vocabulary.render(
                    rng, division_domain(context, creator), "page"
                ),
                space_key=space.key,
                creator=creator,
                created=created,
                versions=_version_count(index),
            )
        )
    return definitions


def _page_relationships(
    rng: random.Random,
    context: GenerationContext,
    creator: Person,
    version: int,
    event_time: datetime,
    space_key: str,
    parent_id: str | None,
    jira_issue_keys: list[str],
) -> list[Relationship]:
    relationships: list[Relationship] = []
    if version == 1:
        relationships.append(
            make_relationship(
                "CREATED",
                "confluence",
                "Person",
                creator.identity.atlassian_account_id,
                direction="IN",
                properties={"timestamp": iso(event_time)},
            )
        )
    else:
        modifier = pick_person(rng, context, "doc")
        relationships.append(
            make_relationship(
                "MODIFIED",
                "confluence",
                "Person",
                modifier.identity.atlassian_account_id,
                direction="IN",
                properties={"timestamp": iso(event_time)},
            )
        )
    relationships.append(make_relationship("IN_SPACE", "confluence", "Space", space_key))
    if parent_id is not None:
        relationships.append(
            make_relationship("CHILD_OF", "confluence", "Page", parent_id)
        )
    if rng.random() < min(0.8, creator.traits.comment_propensity * 0.4):
        for _ in range(rng.randint(1, 2)):
            commenter = pick_person(rng, context, "doc")
            relationships.append(
                make_relationship(
                    "COMMENTED_ON",
                    "confluence",
                    "Person",
                    commenter.identity.atlassian_account_id,
                    direction="IN",
                    properties={"timestamp": iso(event_time)},
                )
            )
    if rng.random() < 0.25:
        mention = pick_person(rng, context, "doc")
        if mention.person_id != creator.person_id:
            relationships.append(
                make_relationship(
                    "MENTIONS",
                    "confluence",
                    "Person",
                    mention.identity.atlassian_account_id,
                )
            )
    if jira_issue_keys and rng.random() < 0.30:
        relationships.append(
            make_relationship(
                "REFERENCES",
                "jira",
                "Issue",
                jira_issue_keys[rng.randrange(len(jira_issue_keys))],
            )
        )
    if rng.random() < 0.15:
        reactor = pick_person(rng, context, "doc")
        relationships.append(
            make_relationship(
                "REACTED_TO",
                "confluence",
                "Person",
                reactor.identity.atlassian_account_id,
                direction="IN",
            )
        )
    return relationships


def _window_limit(context: GenerationContext) -> datetime:
    return datetime.combine(
        context.org.window_end, time(23, 59, 59), tzinfo=timezone.utc
    )


def _update_time(
    rng: random.Random, context: GenerationContext, previous: datetime
) -> datetime:
    candidate = previous + timedelta(days=rng.randint(2, 45))
    limit = _window_limit(context)
    return max(previous, min(candidate, limit))


def _page_signals(
    context: GenerationContext,
    definitions: list[_PageDefinition],
    jira_issue_keys: list[str],
) -> list[ActivitySignal]:
    signals: list[ActivitySignal] = []
    for definition in definitions:
        rng = context.rng("page-signal", definition.page_id)
        current = definition.created
        for version in range(1, definition.versions + 1):
            if version > 1:
                current = _update_time(rng, context, current)
            event_time = current
            relationships = _page_relationships(
                rng,
                context,
                definition.creator,
                version,
                event_time,
                definition.space_key,
                definition.parent_id,
                jira_issue_keys,
            )
            signals.append(
                build_signal(
                    "confluence",
                    definition.page_id,
                    event_time,
                    PageAttributes(
                        title=definition.title,
                        created_at=iso(definition.created),
                        last_updated_at=iso(event_time),
                        url=f"https://acme.atlassian.net/wiki/pages/{definition.page_id}",
                        version=version,
                        status="current",
                    ),
                    relationships,
                )
            )
    return signals


def _blog_signals(
    context: GenerationContext,
    definitions: list[_BlogDefinition],
    jira_issue_keys: list[str],
) -> list[ActivitySignal]:
    signals: list[ActivitySignal] = []
    for definition in definitions:
        rng = context.rng("blog-signal", definition.blog_id)
        current = definition.created
        for version in range(1, definition.versions + 1):
            if version > 1:
                current = _update_time(rng, context, current)
            event_time = current
            relationships = _page_relationships(
                rng,
                context,
                definition.creator,
                version,
                event_time,
                definition.space_key,
                None,
                jira_issue_keys,
            )
            signals.append(
                build_signal(
                    "confluence",
                    definition.blog_id,
                    event_time,
                    BlogpostAttributes(
                        title=definition.title,
                        created_at=iso(definition.created),
                        last_updated_at=iso(event_time),
                        url=f"https://acme.atlassian.net/wiki/blog/{definition.blog_id}",
                        version=version,
                        status="current",
                    ),
                    relationships,
                )
            )
    return signals


def generate_confluence(
    context: GenerationContext, jira_issue_keys: list[str]
) -> list[ActivitySignal]:
    org = context.org
    signals = _structural_signals(context)
    contributors = sum(1 for person in org.people if not person.is_bot)
    total_pages = round(
        context.scenario.volume.pages_per_engineer_day
        * contributors
        * max(1, len(context.working_days))
    )
    pages = _page_definitions(context, total_pages)
    signals.extend(_page_signals(context, pages, jira_issue_keys))
    blog_count = round(total_pages * context.scenario.volume.blogposts_per_page)
    blogs = _blog_definitions(context, blog_count)
    signals.extend(_blog_signals(context, blogs, jira_issue_keys))
    return signals
