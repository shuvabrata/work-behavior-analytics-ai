"""Shared generation context: deterministic streams, selection, and signal helpers."""

from __future__ import annotations

import bisect
import hashlib
import random
import uuid
from dataclasses import dataclass, field
from datetime import date, datetime, time, timezone
from typing import Any, Literal

from connectors.producers.simulator.constants import SOURCES
from connectors.producers.simulator.narratives.engine import NarrativeEngine
from connectors.producers.simulator.org.model import Org, Person, Repository
from connectors.producers.simulator.org.traits import derive_rng
from connectors.producers.simulator.scenario.schema import Scenario
from connectors.producers.simulator.text.vocabulary import VocabularyRenderer
from connectors.producers.simulator.time.calendar import (
    holiday_dates,
    iter_days,
    weekend_days,
    working_days,
)

from common.activity_signal.models import (
    ActivitySignal,
    BlogpostAttributes,
    CommitAttributes,
    EpicAttributes,
    FileAttributes,
    InitiativeAttributes,
    IssueAttributes,
    PageAttributes,
    PersonAttributes,
    ProjectAttributes,
    PullRequestAttributes,
    Relationship,
    RelationshipTarget,
    RepositoryAttributes,
    SpaceAttributes,
    SprintAttributes,
    TeamAttributes,
)

SignalAttributes = (
    ProjectAttributes
    | InitiativeAttributes
    | EpicAttributes
    | SprintAttributes
    | IssueAttributes
    | RepositoryAttributes
    | CommitAttributes
    | PullRequestAttributes
    | PersonAttributes
    | TeamAttributes
    | FileAttributes
    | SpaceAttributes
    | PageAttributes
    | BlogpostAttributes
)

_EXTENSIONS: dict[str, str] = {
    "Python": "py",
    "Go": "go",
    "TypeScript": "ts",
    "Swift": "swift",
    "Java": "java",
}

_DIRECTORIES: tuple[str, ...] = ("src", "tests", "docs", "config")


@dataclass
class GenerationContext:
    scenario: Scenario
    org: Org
    seed: int
    engine: NarrativeEngine
    vocabulary: VocabularyRenderer
    working_days: list[date] = field(default_factory=list)
    weekend_days: list[date] = field(default_factory=list)
    all_days: list[date] = field(default_factory=list)
    file_trees: dict[str, list[str]] = field(default_factory=dict)
    repos_by_team: dict[str, list[Repository]] = field(default_factory=dict)
    zipf_cache: dict[str, tuple[list[float], list[str]]] = field(default_factory=dict)
    day_cache: dict[str, tuple[list[date], list[float]]] = field(default_factory=dict)
    person_cache: dict[str, tuple[list[Person], list[float]]] = field(
        default_factory=dict
    )
    division_multipliers: dict[tuple[str, str], float] = field(default_factory=dict)

    def rng(self, purpose: str, entity_key: str) -> random.Random:
        return derive_rng(self.seed, purpose, entity_key)

    def people(self) -> list[Person]:
        return self.org.people


def build_context(
    scenario: Scenario,
    org: Org,
    engine: NarrativeEngine,
    seed: int,
) -> GenerationContext:
    holidays = holiday_dates(scenario.temporal)
    return GenerationContext(
        scenario=scenario,
        org=org,
        seed=seed,
        engine=engine,
        vocabulary=VocabularyRenderer(scenario.vocabulary),
        working_days=working_days(org.window_start, org.window_end, holidays),
        weekend_days=weekend_days(org.window_start, org.window_end),
        all_days=iter_days(org.window_start, org.window_end),
        repos_by_team=org_repo_index(org),
    )


def org_repo_index(org: Org) -> dict[str, list[Repository]]:
    grouped: dict[str, list[Repository]] = {}
    for repo in org.repositories:
        if repo.owner_team_id is not None:
            grouped.setdefault(repo.owner_team_id, []).append(repo)
    return grouped


def structural_time(day: date) -> datetime:
    return datetime.combine(day, time(9, 0), tzinfo=timezone.utc)


def iso(value: datetime) -> str:
    return value.isoformat()


def make_relationship(
    relation_type: str,
    target_source: str,
    target_entity_type: str,
    target_id: str,
    direction: Literal["OUT", "IN"] | None = None,
    properties: dict[str, Any] | None = None,
    target_email: str | None = None,
) -> Relationship:
    return Relationship(
        type=relation_type,
        direction=direction,
        target=RelationshipTarget(
            source=target_source,
            entity_type=target_entity_type,
            id=target_id,
            email=target_email,
        ),
        properties=properties,
    )


def build_signal(
    source: str,
    entity_id: str,
    event_time: datetime,
    attributes: SignalAttributes,
    relationships: list[Relationship] | None = None,
) -> ActivitySignal:
    spec = SOURCES[source]
    relation_payload = "|".join(
        relationship.model_dump_json() for relationship in (relationships or [])
    )
    identity = (
        f"{source}|{entity_id}|{event_time.isoformat()}|"
        f"{attributes.model_dump_json()}|{relation_payload}"
    )
    return ActivitySignal(
        signal_id=str(uuid.uuid5(uuid.NAMESPACE_URL, identity)),
        source=source,
        id=entity_id,
        source_config=spec.source_config,
        connector_url=spec.connector_url(),
        event_time=event_time,
        ingestion_time=None,
        version=spec.version,
        attributes=attributes,
        relationships=relationships or [],
    )


def deterministic_sha(seed: int, key: str) -> str:
    return hashlib.sha256(f"{seed}:sha:{key}".encode("utf-8")).hexdigest()[:40]


def file_id(repo_name: str, path: str) -> str:
    return hashlib.sha256(f"{repo_name}::{path}".encode("utf-8")).hexdigest()


def day_weights(context: GenerationContext, kind: str) -> tuple[list[date], list[float]]:
    if kind in context.day_cache:
        return context.day_cache[kind]
    weekend_factor = context.scenario.temporal.weekend_factor
    days: list[date] = []
    weights: list[float] = []
    cumulative: list[float] = []
    running = 0.0
    for day in context.all_days:
        if kind == "page":
            base = context.engine.confluence_multiplier(day)
        else:
            base = context.engine.volume_multiplier(day)
        if day.weekday() >= 5:
            weight = weekend_factor * context.engine.weekend_multiplier(day) * base
        else:
            weight = base
        if weight <= 0:
            continue
        days.append(day)
        weights.append(weight)
        running += weight
        cumulative.append(running)
    context.day_cache[kind] = (days, cumulative)
    return days, cumulative


def pick_day(rng: random.Random, context: GenerationContext, kind: str) -> date:
    days, cumulative = day_weights(context, kind)
    if not days:
        return context.org.window_start
    index = bisect.bisect_left(cumulative, rng.random() * cumulative[-1])
    return days[min(index, len(days) - 1)]


def _average_division_multiplier(
    context: GenerationContext, kind: str, division_id: str
) -> float:
    key = (kind, division_id)
    if key in context.division_multipliers:
        return context.division_multipliers[key]
    if kind == "commit":
        values = [
            context.engine.commit_multiplier(day, division_id)
            for day in context.all_days
        ]
    elif kind == "page":
        values = [
            context.engine.confluence_multiplier(day) for day in context.all_days
        ]
    else:
        values = [context.engine.volume_multiplier(day) for day in context.all_days]
    average = sum(values) / max(1, len(values))
    context.division_multipliers[key] = average
    return average


def person_cumulative(
    context: GenerationContext, kind: str
) -> tuple[list[Person], list[float]]:
    if kind in context.person_cache:
        return context.person_cache[kind]
    people = context.people()
    cumulative: list[float] = []
    running = 0.0
    for person in people:
        if kind == "doc":
            base = person.traits.doc_propensity
        else:
            base = person.traits.activity_rate
        weight = base * _average_division_multiplier(
            context, kind, person.division_id
        )
        if person.seniority == "Bot":
            weight *= 0.15
        running += weight
        cumulative.append(running)
    context.person_cache[kind] = (people, cumulative)
    return people, cumulative


def pick_person(rng: random.Random, context: GenerationContext, kind: str) -> Person:
    people, cumulative = person_cumulative(context, kind)
    if not people or cumulative[-1] <= 0:
        return context.org.people[0]
    index = bisect.bisect_left(cumulative, rng.random() * cumulative[-1])
    return people[min(index, len(people) - 1)]


def pick_from_team(rng: random.Random, people: list[Person]) -> Person:
    return people[rng.randrange(len(people))]


def people_by_team(context: GenerationContext) -> dict[str, list[Person]]:
    grouped: dict[str, list[Person]] = {}
    for person in context.org.people:
        if person.team_id is not None:
            grouped.setdefault(person.team_id, []).append(person)
    return grouped


def division_domain(context: GenerationContext, person: Person) -> str:
    for division in context.org.divisions:
        if division.id == person.division_id:
            return division.vocabulary
    return next(iter(context.scenario.vocabulary.domains), "platform")


def choose_repository(
    rng: random.Random, context: GenerationContext, person: Person
) -> Repository:
    team_repos = [
        repo
        for repo in context.repos_by_team.get(person.team_id or "", [])
        if not repo.is_archived
    ]
    shared = [
        repo
        for repo in context.org.repositories
        if repo.is_shared and not repo.is_archived
    ]
    if team_repos and (not shared or rng.random() < 0.88):
        return team_repos[rng.randrange(len(team_repos))]
    if shared:
        return shared[rng.randrange(len(shared))]
    candidates = [repo for repo in context.org.repositories if not repo.is_archived]
    return candidates[rng.randrange(len(candidates))]


def file_tree(context: GenerationContext, repo: Repository) -> list[str]:
    if repo.full_name in context.file_trees:
        return context.file_trees[repo.full_name]
    rng = context.rng("filetree", repo.full_name)
    low, high = context.scenario.volume.files_per_repo
    count = rng.randint(low, high)
    extension = _EXTENSIONS.get(repo.language, "py")
    paths: list[str] = []
    for index in range(count):
        directory = _DIRECTORIES[index % len(_DIRECTORIES)]
        if directory == "docs":
            paths.append(f"docs/guide_{index // len(_DIRECTORIES)}.md")
        else:
            paths.append(
                f"{directory}/module_{index // len(_DIRECTORIES)}.{extension}"
            )
    context.file_trees[repo.full_name] = paths
    return paths


def zipf_paths(
    context: GenerationContext, repo: Repository, rng: random.Random, count: int
) -> list[str]:
    paths = file_tree(context, repo)
    key = repo.full_name
    if key not in context.zipf_cache:
        exponent = context.scenario.volume.file_churn_zipf_exponent
        weights = [1.0 / ((rank + 1) ** exponent) for rank in range(len(paths))]
        cumulative: list[float] = []
        running = 0.0
        for weight in weights:
            running += weight
            cumulative.append(running)
        context.zipf_cache[key] = (cumulative, paths)
    cumulative, ordered = context.zipf_cache[key]
    selected: set[str] = set()
    while len(selected) < min(count, len(ordered)):
        index = bisect.bisect_left(cumulative, rng.random() * cumulative[-1])
        selected.add(ordered[min(index, len(ordered) - 1)])
    return sorted(selected)
