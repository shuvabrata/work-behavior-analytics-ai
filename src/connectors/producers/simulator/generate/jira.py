"""Generate Jira ActivitySignals from the resolved organization."""

from __future__ import annotations

import random
from datetime import datetime, timedelta

from common.activity_signal.models import (
    ActivitySignal,
    EpicAttributes,
    InitiativeAttributes,
    IssueAttributes,
    PersonAttributes,
    ProjectAttributes,
    Relationship,
    SprintAttributes,
    TeamAttributes,
)

from connectors.producers.simulator.org.model import Person, Project
from connectors.producers.simulator.time.profiles import sample_event_time

from .context import (
    GenerationContext,
    build_signal,
    division_domain,
    iso,
    make_relationship,
    people_by_team,
    pick_day,
    pick_person,
    structural_time,
)

_STATUSES: tuple[str, ...] = ("To Do", "In Progress", "In Review", "Done", "Blocked")
_STATUS_WEIGHTS: tuple[float, ...] = (0.22, 0.18, 0.14, 0.40, 0.06)
_TYPES: tuple[str, ...] = ("Story", "Task", "Bug", "Spike")
_TYPE_WEIGHTS: tuple[float, ...] = (0.55, 0.20, 0.20, 0.05)
_PRIORITIES: tuple[str, ...] = ("Highest", "High", "Medium", "Low", "Lowest")


def _weighted_index(rng: random.Random, weights: tuple[float, ...]) -> int:
    pick = rng.random() * sum(weights)
    for index, weight in enumerate(weights):
        pick -= weight
        if pick <= 0:
            return index
    return len(weights) - 1


def _person_time(
    rng: random.Random, context: GenerationContext, person: Person, kind: str
) -> datetime:
    day = pick_day(rng, context, kind)
    return sample_event_time(
        rng, day, person.traits.timezone, person.traits.work_profile
    )


def _candidate_people(
    context: GenerationContext,
    rng: random.Random,
    actor_ids: set[str],
    team_id: str | None,
) -> list[Person]:
    pool = [
        person
        for person in context.org.people
        if not person.is_bot
        and person.identity.atlassian_account_id not in actor_ids
    ]
    team = [person for person in pool if team_id is not None and person.team_id == team_id]
    cross = [person for person in pool if person.team_id != team_id]
    if team and rng.random() < 0.8:
        return team
    if team and cross:
        return team + cross
    return pool


def _comment_relationships(
    rng: random.Random,
    candidates: list[Person],
    timestamp: str,
) -> list[Relationship]:
    if not candidates or rng.random() > 0.35:
        return []
    count = rng.randint(1, min(2, len(candidates)))
    return [
        make_relationship(
            "COMMENTED_ON",
            "jira",
            "Person",
            person.identity.atlassian_account_id,
            direction="IN",
            properties={"timestamp": timestamp},
        )
        for person in rng.sample(candidates, count)
    ]


def _mention_relationship(
    rng: random.Random, candidates: list[Person]
) -> list[Relationship]:
    if not candidates or rng.random() > 0.18:
        return []
    person = candidates[rng.randrange(len(candidates))]
    return [
        make_relationship(
            "MENTIONS", "jira", "Person", person.identity.atlassian_account_id
        )
    ]


def _structural_signals(context: GenerationContext) -> list[ActivitySignal]:
    org = context.org
    base_time = structural_time(org.window_start)
    signals: list[ActivitySignal] = []
    for project in org.projects:
        signals.append(
            build_signal(
                "jira",
                project.key,
                base_time,
                ProjectAttributes(
                    project_id=project.key,
                    project_key=project.key,
                    project_name=project.name,
                    status="active",
                    project_type=project.kind,
                    url=f"https://acme.atlassian.net/browse/{project.key}",
                ),
            )
        )
    for team in org.teams:
        signals.append(
            build_signal(
                "jira",
                team.id,
                base_time,
                TeamAttributes(name=team.name, description=team.name),
            )
        )
    for person in org.people:
        signals.append(
            build_signal(
                "jira",
                person.identity.atlassian_account_id,
                base_time,
                PersonAttributes(
                    full_name=person.full_name,
                    account_id=person.identity.atlassian_account_id,
                    email=person.identity.email,
                ),
            )
        )
    for sprint in org.sprints:
        start = org.window_start + timedelta(days=sprint.start_day)
        end = org.window_start + timedelta(days=sprint.end_day)
        signals.append(
            build_signal(
                "jira",
                sprint.id,
                structural_time(start),
                SprintAttributes(
                    name=sprint.name,
                    status="closed" if sprint.end_day < (org.window_end - org.window_start).days else "active",
                    start_date=start.isoformat(),
                    end_date=end.isoformat(),
                    goal=f"Deliver {sprint.project_key} commitments",
                ),
            )
        )
    return signals


def _initiative_signals(
    context: GenerationContext, projects: list[Project]
) -> tuple[list[ActivitySignal], list[str]]:
    org = context.org
    signals: list[ActivitySignal] = []
    keys: list[str] = []
    count = context.scenario.organization.initiatives if org.projects else 0
    for index in range(count):
        rng = context.rng("initiative", str(index))
        key = f"INIT-{index + 1}"
        keys.append(key)
        project = projects[index % len(projects)]
        person = pick_person(rng, context, "issue")
        event_time = _person_time(rng, context, person, "issue")
        relationships = [
            make_relationship("PART_OF", "jira", "Project", project.key),
        ]
        if rng.random() < 0.8:
            relationships.append(
                make_relationship(
                    "REPORTED_BY",
                    "jira",
                    "Person",
                    person.identity.atlassian_account_id,
                )
            )
        candidates = _candidate_people(
            context, rng, {person.identity.atlassian_account_id}, person.team_id
        )
        relationships.extend(
            _comment_relationships(rng, candidates, iso(event_time))
        )
        signals.append(
            build_signal(
                "jira",
                key,
                event_time,
                InitiativeAttributes(
                    key=key,
                    summary=context.vocabulary.render(
                        rng, division_domain(context, person), "pr"
                    ),
                    priority=rng.choice(_PRIORITIES),
                    status="In Progress",
                    created_at=iso(event_time),
                    project_id=project.key,
                    url=f"https://acme.atlassian.net/browse/{key}",
                ),
                relationships,
            )
        )
    return signals, keys


def _epic_signals(
    context: GenerationContext, initiatives: list[str]
) -> tuple[list[ActivitySignal], dict[str, list[str]], dict[str, int]]:
    org = context.org
    counters: dict[str, int] = {}
    epics_by_project: dict[str, list[str]] = {}
    signals: list[ActivitySignal] = []
    total = round(context.scenario.organization.epics_per_project * len(org.projects))
    for index in range(total):
        rng = context.rng("epic", str(index))
        project = org.projects[rng.randrange(len(org.projects))]
        counters[project.key] = counters.get(project.key, 0) + 1
        key = f"{project.key}-{counters[project.key]}"
        epics_by_project.setdefault(project.key, []).append(key)
        person = pick_person(rng, context, "issue")
        event_time = _person_time(rng, context, person, "issue")
        relationships: list[Relationship] = []
        if initiatives and rng.random() < 0.65:
            relationships.append(
                make_relationship(
                    "PART_OF", "jira", "Initiative", initiatives[rng.randrange(len(initiatives))]
                )
            )
        else:
            relationships.append(make_relationship("PART_OF", "jira", "Project", project.key))
        relationships.append(
            make_relationship(
                "REPORTED_BY", "jira", "Person", person.identity.atlassian_account_id
            )
        )
        assignee = _team_person(rng, context, person)
        relationships.append(
            make_relationship(
                "ASSIGNED_TO", "jira", "Person", assignee.identity.atlassian_account_id
            )
        )
        relationships.append(make_relationship("TEAM", "jira", "Team", person.team_id or org.teams[0].id))
        actors = {
            person.identity.atlassian_account_id,
            assignee.identity.atlassian_account_id,
        }
        candidates = _candidate_people(context, rng, actors, person.team_id)
        relationships.extend(
            _comment_relationships(rng, candidates, iso(event_time))
        )
        relationships.extend(_mention_relationship(rng, candidates))
        signals.append(
            build_signal(
                "jira",
                key,
                event_time,
                EpicAttributes(
                    key=key,
                    summary=context.vocabulary.render(rng, division_domain(context, person), "pr"),
                    priority=rng.choice(_PRIORITIES),
                    status=rng.choice(("To Do", "In Progress", "Done")),
                    created_at=iso(event_time),
                    updated_at=iso(event_time),
                    url=f"https://acme.atlassian.net/browse/{key}",
                ),
                relationships,
            )
        )
    return signals, epics_by_project, counters


def _team_person(
    rng: random.Random, context: GenerationContext, person: Person
) -> Person:
    grouped = people_by_team(context)
    candidates = grouped.get(person.team_id or "", [])
    if candidates:
        return candidates[rng.randrange(len(candidates))]
    return context.org.people[rng.randrange(len(context.org.people))]


def _sprint_for(
    context: GenerationContext, project_key: str, event_day_offset: int
) -> str | None:
    candidates = [
        sprint
        for sprint in context.org.sprints
        if sprint.project_key == project_key
    ]
    if not candidates:
        return None
    for sprint in candidates:
        if sprint.start_day <= event_day_offset <= sprint.end_day:
            return sprint.id
    return candidates[min(len(candidates) - 1, max(0, event_day_offset // 14))].id


def _issue_keys(
    context: GenerationContext,
    counters: dict[str, int],
    total: int,
) -> tuple[list[str], list[Project]]:
    org = context.org
    project_weights: list[float] = []
    for project in org.projects:
        team_size = sum(1 for person in org.people if person.team_id == project.team_id)
        project_weights.append(max(1.0, float(team_size)) if project.team_id else 8.0)
    keys: list[str] = []
    projects: list[Project] = []
    for index in range(total):
        rng = context.rng("issue-project", str(index))
        pick = rng.random() * sum(project_weights)
        chosen = org.projects[-1]
        for project, weight in zip(org.projects, project_weights, strict=True):
            pick -= weight
            if pick <= 0:
                chosen = project
                break
        counters[chosen.key] = counters.get(chosen.key, 0) + 1
        keys.append(f"{chosen.key}-{counters[chosen.key]}")
        projects.append(chosen)
    return keys, projects


def _issue_signal(
    context: GenerationContext,
    key: str,
    project: Project,
    all_keys: list[str],
    epics_by_project: dict[str, list[str]],
) -> ActivitySignal:
    rng = context.rng("issue", key)
    reporter = pick_person(rng, context, "issue")
    if project.team_id:
        grouped = people_by_team(context)
        team_people = grouped.get(project.team_id, [])
        if team_people:
            reporter = team_people[rng.randrange(len(team_people))]
    assignee = _team_person(rng, context, reporter)
    event_time = _person_time(rng, context, reporter, "issue")
    day_offset = (event_time.date() - context.org.window_start).days
    issue_type = _TYPES[_weighted_index(rng, _TYPE_WEIGHTS)]
    status = _STATUSES[_weighted_index(rng, _STATUS_WEIGHTS)]
    relationships: list[Relationship] = []
    epics = epics_by_project.get(project.key, [])
    if epics and rng.random() < 0.72:
        relationships.append(
            make_relationship("PART_OF", "jira", "Epic", epics[rng.randrange(len(epics))])
        )
    sprint_id = _sprint_for(context, project.key, day_offset)
    if sprint_id is not None:
        relationships.append(
            make_relationship("IN_SPRINT", "jira", "Sprint", sprint_id)
        )
    relationships.append(
        make_relationship(
            "ASSIGNED_TO", "jira", "Person", assignee.identity.atlassian_account_id
        )
    )
    relationships.append(
        make_relationship(
            "REPORTED_BY", "jira", "Person", reporter.identity.atlassian_account_id
        )
    )
    relationships.append(
        make_relationship("TEAM", "jira", "Team", reporter.team_id or context.org.teams[0].id)
    )
    if rng.random() < 0.16 and len(all_keys) > 1:
        target = all_keys[rng.randrange(len(all_keys))]
        if target != key:
            link_type = rng.choice(("BLOCKS", "DEPENDS_ON", "RELATES_TO"))
            relationships.append(make_relationship(link_type, "jira", "Issue", target))
    actors = {
        reporter.identity.atlassian_account_id,
        assignee.identity.atlassian_account_id,
    }
    candidates = _candidate_people(context, rng, actors, reporter.team_id)
    relationships.extend(
        _comment_relationships(rng, candidates, iso(event_time))
    )
    relationships.extend(_mention_relationship(rng, candidates))
    return build_signal(
        "jira",
        key,
        event_time,
        IssueAttributes(
            key=key,
            summary=context.vocabulary.render(rng, division_domain(context, reporter), "commit"),
            priority=rng.choice(_PRIORITIES),
            status=status,
            type=issue_type,
            created_at=iso(event_time),
            updated_at=iso(event_time),
            story_points=float(rng.choice((1, 2, 3, 5, 8, 13))) if issue_type == "Story" else None,
            assignee=assignee.identity.atlassian_account_id,
            reporter=reporter.identity.atlassian_account_id,
            labels=[division_domain(context, reporter)],
            url=f"https://acme.atlassian.net/browse/{key}",
        ),
        relationships,
    )


def generate_jira(
    context: GenerationContext,
) -> tuple[list[ActivitySignal], list[str]]:
    org = context.org
    signals = _structural_signals(context)
    initiative_signals, initiatives = _initiative_signals(context, org.projects)
    epic_signals, epics_by_project, counters = _epic_signals(context, initiatives)
    signals.extend(initiative_signals)
    signals.extend(epic_signals)
    contributors = sum(1 for person in org.people if not person.is_bot)
    days = max(1, len(context.working_days))
    total_issues = round(
        context.scenario.volume.issues_per_engineer_day * contributors * days
    )
    github_issues = round(total_issues * context.scenario.volume.github_issue_share)
    jira_issues = total_issues - github_issues
    keys, projects = _issue_keys(context, counters, jira_issues)
    for key, project in zip(keys, projects, strict=True):
        signals.append(
            _issue_signal(context, key, project, keys, epics_by_project)
        )
    return signals, keys
