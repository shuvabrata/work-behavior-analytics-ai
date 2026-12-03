"""Resolved-organization and predicted-histogram reporting for ``inspect``."""

from __future__ import annotations

from collections import Counter
from datetime import date, timedelta

from connectors.producers.simulator.scenario.schema import Scenario

from .org.model import Org, Person
from .org.traits import persona_distribution

_SOURCE_ENTITY_ORDER: dict[str, tuple[str, ...]] = {
    "github": ("Repository", "Team", "Person", "Commit", "PullRequest", "Issue", "File"),
    "jira": ("Project", "Initiative", "Epic", "Sprint", "Issue", "Person"),
    "confluence": ("Space", "Page", "Blogpost", "Person"),
}


def working_days(start: date, end: date) -> int:
    days = (end - start).days + 1
    count = 0
    for offset in range(max(0, days)):
        if (start + timedelta(days=offset)).weekday() < 5:
            count += 1
    return count


def _contributors(people: list[Person]) -> list[Person]:
    return [person for person in people if not person.is_bot]


def predicted_histogram(scenario: Scenario, org: Org) -> dict[str, dict[str, int]]:
    volume = scenario.volume
    contributors = len(_contributors(org.people))
    days = working_days(org.window_start, org.window_end)
    files_per_repo = sum(volume.files_per_repo) / 2.0
    file_count = round(len(org.repositories) * files_per_repo * volume.files_touched_ratio)

    commits = round(volume.commits_per_engineer_day * contributors * days)
    pull_requests = round(volume.prs_per_engineer_day * contributors * days)
    issues = round(volume.issues_per_engineer_day * contributors * days)
    github_issues = round(issues * volume.github_issue_share)
    pages = round(volume.pages_per_engineer_day * contributors * days)

    github = {
        "Repository": len(org.repositories),
        "Team": len(org.teams),
        "Person": len(org.people),
        "Commit": commits,
        "PullRequest": pull_requests,
        "Issue": github_issues,
        "File": file_count,
    }
    jira = {
        "Project": len(org.projects),
        "Initiative": scenario.organization.initiatives,
        "Epic": round(scenario.organization.epics_per_project * len(org.projects)),
        "Sprint": len(org.sprints),
        "Issue": issues - github_issues,
        "Person": len(org.people),
    }
    confluence = {
        "Space": len(org.spaces),
        "Page": pages,
        "Blogpost": round(pages * volume.blogposts_per_page),
        "Person": len(org.people),
    }
    return {"github": github, "jira": jira, "confluence": confluence}


def _percentage(part: int, total: int) -> str:
    if total == 0:
        return "0.0%"
    return f"{100.0 * part / total:.1f}%"


def _division_people(org: Org, division_id: str) -> int:
    return sum(1 for person in org.people if person.division_id == division_id)


def _division_repositories(org: Org, team_ids: set[str]) -> int:
    return sum(1 for repo in org.repositories if repo.owner_team_id in team_ids)


def _render_summary(scenario: Scenario, org: Org) -> list[str]:
    bots = sum(1 for person in org.people if person.is_bot)
    days = working_days(org.window_start, org.window_end)
    title = scenario.scenario.name or scenario.scenario.id
    return [
        f"Scenario: {scenario.scenario.id} — {title}",
        f"Seed: {org.seed}    Scale: {org.scale:.2f}",
        (
            f"Window: {org.window_start.isoformat()} → {org.window_end.isoformat()} "
            f"({days} working days)"
        ),
        f"Headcount: {len(org.people)} people ({bots} bots)",
        (
            f"Divisions: {len(org.divisions)}    Teams: {len(org.teams)}    "
            f"Repositories: {len(org.repositories)}    Projects: {len(org.projects)}    "
            f"Spaces: {len(org.spaces)}    Sprints: {len(org.sprints)}"
        ),
    ]


def _render_divisions(org: Org) -> list[str]:
    lines = ["", "Divisions"]
    teams_by_division: dict[str, list[str]] = {}
    for team in org.teams:
        teams_by_division.setdefault(team.division_id, []).append(team.id)
    for division in org.divisions:
        team_ids = teams_by_division.get(division.id, [])
        people = _division_people(org, division.id)
        repositories = _division_repositories(org, set(team_ids))
        lines.append(
            f"  {division.name} ({len(team_ids)} teams, {people} people, "
            f"{repositories} repositories)"
        )
        for team in org.teams:
            if team.division_id == division.id:
                lines.append(f"    {team.name:<32} {team.size:>3}")
    return lines


def _render_distribution(title: str, counts: dict[str, int], total: int) -> list[str]:
    lines = ["", title]
    for label, count in counts.items():
        lines.append(f"  {label:<22} {count:>4}  {_percentage(count, total):>6}")
    return lines


def _render_narratives(scenario: Scenario) -> list[str]:
    if not scenario.narratives:
        return ["", "Narratives: none"]
    lines = ["", "Narratives"]
    for narrative in scenario.narratives:
        window = narrative.window
        lines.append(
            f"  {narrative.id:<24} months {window.from_month:g}–{window.to_month:g}  "
            f"{narrative.name}"
        )
    return lines


def render_report(scenario: Scenario, org: Org) -> list[str]:
    people = org.people
    persona_counts = persona_distribution([person.traits for person in people])
    seniority_counts = Counter(person.seniority for person in people)
    timezone_counts = Counter(person.traits.timezone for person in people)
    ordered_seniority = dict(
        sorted(seniority_counts.items(), key=lambda item: (-item[1], item[0]))
    )
    ordered_timezone = dict(
        sorted(timezone_counts.items(), key=lambda item: (-item[1], item[0]))
    )
    lines = _render_summary(scenario, org)
    lines.extend(_render_divisions(org))
    lines.extend(_render_distribution("Persona distribution", persona_counts, len(people)))
    lines.extend(_render_distribution("Seniority mix", ordered_seniority, len(people)))
    lines.extend(_render_distribution("Timezone spread", ordered_timezone, len(people)))
    lines.extend(_render_narratives(scenario))
    lines.extend(render_histogram(predicted_histogram(scenario, org)))
    return lines


def render_histogram(histogram: dict[str, dict[str, int]]) -> list[str]:
    lines = ["", "Predicted signals"]
    grand_total = 0
    for source, entities in histogram.items():
        source_total = sum(entities.values())
        grand_total += source_total
        lines.append(f"  {source} ({source_total:,})")
        order = _SOURCE_ENTITY_ORDER.get(source, tuple(entities))
        for entity_type in order:
            if entity_type in entities:
                lines.append(f"    {entity_type:<14} {entities[entity_type]:>9,}")
    lines.append(f"  {'TOTAL':<16} {grand_total:>9,}")
    return lines
