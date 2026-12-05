"""Build a resolved organization from a scenario, deterministically."""

from __future__ import annotations

import hashlib
import random
from calendar import monthrange
from dataclasses import dataclass
from datetime import date

from connectors.producers.simulator.scenario.schema import (
    BotAccount,
    Organization as OrganizationSpec,
    Scenario,
    TimezoneSpec,
)

from .identity import Identity, assign_identity
from .model import Division, Org, Person, Project, Repository, Space, Sprint, Team
from .traits import derive_rng, derive_traits

_FIRST_NAMES: tuple[str, ...] = (
    "Amara", "Ben", "Carla", "Diego", "Elena", "Farid", "Grace", "Hiro",
    "Ines", "Jonas", "Kavya", "Liam", "Maya", "Nikhil", "Olivia", "Priya",
    "Quentin", "Rosa", "Sami", "Tara", "Uma", "Victor", "Wen", "Xavier",
    "Yara", "Zane", "Aisha", "Bruno", "Chloe", "Dmitri", "Esme", "Femi",
    "Gita", "Hugo", "Iris", "Jamal", "Keiko", "Lars", "Mina", "Noah",
    "Orla", "Pablo", "Rania", "Sven", "Tariq", "Valeria", "Willa", "Yusuf",
)

_LAST_NAMES: tuple[str, ...] = (
    "Adeyemi", "Bauer", "Costa", "Dupont", "Eriksen", "Fischer", "Garcia",
    "Hansen", "Ibrahim", "Jensen", "Kowalski", "Lindgren", "Moreau", "Nakamura",
    "Okafor", "Petrov", "Quinn", "Reyes", "Silva", "Tanaka", "Ueda", "Varga",
    "Wang", "Xu", "Yilmaz", "Zhang", "Andersen", "Bianchi", "Chen", "Dubois",
    "Evans", "Fernandez", "Ghosh", "Hughes", "Ivanov", "Jansen", "Kim",
    "Lopez", "Meyer", "Novak", "Ortiz", "Park", "Rossi", "Sato", "Tremblay",
    "Vasquez", "Wright", "Yamamoto",
)

_TEAM_WORDS: tuple[str, ...] = (
    "Runtime", "Ingest", "Stream", "Ledger", "Gateway", "Signal", "Shield",
    "Atlas", "Beacon", "Bridge", "Compass", "Delta", "Echo", "Forge", "Harbor",
    "Helix", "Junction", "Keystone", "Lighthouse", "Matrix", "Nexus", "Orbit",
    "Pioneer", "Quarry", "Relay", "Sentinel", "Summit", "Tide", "Vector",
    "Voyager", "Anchor", "Cascade", "Drift", "Ember", "Falcon", "Granite",
    "Horizon", "Island", "Juniper", "Kestrel", "Lantern", "Meridian",
    "Northstar", "Onyx", "Prism", "Ridge", "Stone", "Trail", "Willow",
)

_ENGINEERING_MANAGER = "Engineering Manager"
_PRODUCT_MANAGER = "Product Manager"
_BOT = "Bot"


@dataclass(frozen=True)
class BuildOptions:
    seed: int | None = None
    scale: float | None = None
    months: int | None = None
    start: date | None = None
    end: date | None = None


def resolve_window(scenario: Scenario, options: BuildOptions) -> tuple[date, date]:
    window = scenario.scenario.window
    end = options.end or window.end or date.today()
    start = options.start or window.start
    if start is None:
        start = _subtract_months(end, options.months or window.months)
    if start > end:
        raise ValueError(f"window start {start} is after end {end}")
    return start, end


def _subtract_months(value: date, months: int) -> date:
    month_index = value.year * 12 + value.month - 1 - months
    year, month_zero = divmod(month_index, 12)
    month = month_zero + 1
    return date(year, month, min(value.day, monthrange(year, month)[1]))


def _slug(value: str) -> str:
    cleaned = "".join(char.lower() if char.isalnum() else "-" for char in value)
    return "-".join(part for part in cleaned.split("-") if part)


def _choose_timezone(rng: random.Random, timezones: list[TimezoneSpec]) -> TimezoneSpec:
    total = sum(item.weight for item in timezones)
    if total <= 0:
        return timezones[0]
    pick = rng.random() * total
    for timezone in timezones:
        pick -= timezone.weight
        if pick <= 0:
            return timezone
    return timezones[-1]


def _choose_seniority(rng: random.Random, mix: dict[str, float]) -> str:
    total = sum(mix.values())
    if total <= 0:
        return "Mid"
    pick = rng.random() * total
    for seniority, weight in mix.items():
        pick -= weight
        if pick <= 0:
            return seniority
    return next(reversed(mix))


def _unique_team_name(rng: random.Random, division_name: str, used: set[str]) -> str:
    start = rng.randrange(len(_TEAM_WORDS))
    for offset in range(len(_TEAM_WORDS)):
        word = _TEAM_WORDS[(start + offset) % len(_TEAM_WORDS)]
        candidate = f"{word} {division_name}"
        if candidate not in used:
            used.add(candidate)
            return candidate
    raise ValueError(f"cannot generate a unique team name for {division_name}")


def _build_divisions(spec: OrganizationSpec) -> list[Division]:
    return [
        Division(
            id=item.id,
            name=item.name,
            focus=item.focus,
            vocabulary=item.vocabulary,
            language=item.language,
        )
        for item in spec.divisions
    ]


def _build_teams(
    spec: OrganizationSpec, divisions: list[Division], seed: int, scale: float
) -> list[Team]:
    teams: list[Team] = []
    used_names: set[str] = set()
    for division, division_spec in zip(divisions, spec.divisions, strict=True):
        team_count = max(1, round(division_spec.team_count * scale))
        rng = derive_rng(seed, "teams", division.id)
        for index in range(team_count):
            size = max(2, round(rng.randint(*division_spec.team_size) * scale))
            teams.append(
                Team(
                    id=f"{division.id}-{index + 1}",
                    name=_unique_team_name(rng, division.name, used_names),
                    division_id=division.id,
                    size=size,
                )
            )
    _apply_explicit_teams(spec, teams, used_names)
    return teams


def _apply_explicit_teams(
    spec: OrganizationSpec, teams: list[Team], used_names: set[str]
) -> None:
    by_id = {team.id: team for team in teams}
    division_ids = {division.id for division in spec.divisions}
    for explicit in spec.teams:
        if explicit.division not in division_ids:
            raise ValueError(
                f"explicit team {explicit.id!r} references unknown division "
                f"{explicit.division!r}"
            )
        team = by_id.get(explicit.id)
        if team is None:
            team = Team(
                id=explicit.id,
                name=explicit.name,
                division_id=explicit.division,
                size=explicit.size,
            )
            teams.append(team)
            by_id[team.id] = team
        elif explicit.name not in used_names:
            used_names.add(explicit.name)
            team.name = explicit.name
            team.size = explicit.size
        if explicit.repos:
            team.repository_names = list(explicit.repos)


def _build_repositories(
    spec: OrganizationSpec,
    divisions: list[Division],
    teams: list[Team],
    seed: int,
    scale: float,
) -> list[Repository]:
    org_slug = _slug(spec.name) or "org"
    division_by_id = {division.id: division for division in divisions}
    division_spec_by_id = {item.id: item for item in spec.divisions}
    repositories: list[Repository] = []
    used = {
        full_name
        for team in teams
        for full_name in team.repository_names
        if full_name
    }
    for team in teams:
        division = division_by_id[team.division_id]
        if team.repository_names:
            for full_name in team.repository_names:
                repositories.append(
                    Repository(
                        full_name=full_name,
                        name=full_name.split("/", 1)[-1],
                        owner_team_id=team.id,
                        language=division.language,
                    )
                )
            continue
        repo_bounds = division_spec_by_id[team.division_id].repos_per_team
        low = max(0, round(repo_bounds[0] * scale))
        high = max(low, round(repo_bounds[1] * scale))
        rng = derive_rng(seed, "repositories", team.id)
        count = rng.randint(low, high) if high > low else low
        team.repository_names = []
        for index in range(count):
            full_name = _unique_repository_name(org_slug, team, index, used)
            used.add(full_name)
            team.repository_names.append(full_name)
            repositories.append(
                Repository(
                    full_name=full_name,
                    name=full_name.split("/", 1)[1],
                    owner_team_id=team.id,
                    language=division.language,
                )
            )
    for shared in spec.shared_repositories:
        if shared.full_name in used:
            continue
        used.add(shared.full_name)
        repositories.append(
            Repository(
                full_name=shared.full_name,
                name=shared.full_name.split("/", 1)[-1],
                owner_team_id=None,
                language=shared.language,
                is_shared=True,
            )
        )
    for archived in spec.archived_repositories:
        if archived.full_name in used:
            continue
        used.add(archived.full_name)
        repositories.append(
            Repository(
                full_name=archived.full_name,
                name=archived.full_name.split("/", 1)[-1],
                owner_team_id=None,
                language=archived.language,
                is_archived=True,
            )
        )
    return repositories


def _unique_repository_name(org_slug: str, team: Team, index: int, used: set[str]) -> str:
    base = f"{org_slug}/{team.id}"
    candidate = base if index == 0 else f"{base}-{index + 1}"
    suffix = 2
    while candidate in used:
        candidate = f"{base}-{index + 1}-{suffix}"
        suffix += 1
    return candidate


def _person_name(seed: int, person_key: str) -> tuple[str, str]:
    rng = derive_rng(seed, "name", person_key)
    return rng.choice(_FIRST_NAMES), rng.choice(_LAST_NAMES)


def _assign_unique_identity(
    seed: int,
    person_key: str,
    first_name: str,
    last_name: str,
    scenario: Scenario,
    used_emails: set[str],
    used_logins: set[str],
) -> Identity:
    attempt = 0
    while True:
        suffix = "" if attempt == 0 else f"-{attempt + 1}"
        identity = assign_identity(
            seed,
            person_key,
            first_name,
            last_name,
            scenario.organization.email_domain,
            scenario.identity.fragmentation,
            suffix=suffix,
        )
        if identity.email not in used_emails and identity.github_login not in used_logins:
            used_emails.add(identity.email)
            used_logins.add(identity.github_login)
            return identity
        attempt += 1


def _make_person(
    seed: int,
    person_key: str,
    division: Division,
    team: Team | None,
    seniority: str,
    scenario: Scenario,
    used_emails: set[str],
    used_logins: set[str],
    persona_hint: str | None = None,
) -> Person:
    first_name, last_name = _person_name(seed, person_key)
    identity = _assign_unique_identity(
        seed,
        person_key,
        first_name,
        last_name,
        scenario,
        used_emails,
        used_logins,
    )
    timezone_rng = derive_rng(seed, "timezone", person_key)
    timezone = _choose_timezone(timezone_rng, scenario.temporal.timezones)
    traits = derive_traits(
        seed,
        person_key,
        seniority,
        division.vocabulary,
        timezone.id,
        timezone.work_profile,
        persona_hint=persona_hint,
    )
    return Person(
        person_id=person_key,
        full_name=f"{first_name} {last_name}",
        first_name=first_name,
        last_name=last_name,
        identity=identity,
        division_id=division.id,
        team_id=team.id if team is not None else None,
        manager_id=None,
        seniority=seniority,
        traits=traits,
        is_bot=False,
    )


def _build_people(
    scenario: Scenario,
    divisions: list[Division],
    teams: list[Team],
    seed: int,
) -> list[Person]:
    division_by_id = {division.id: division for division in divisions}
    people: list[Person] = []
    used_emails: set[str] = set()
    used_logins: set[str] = set()
    teams_by_division: dict[str, list[Team]] = {}
    counter = 0
    for team in teams:
        teams_by_division.setdefault(team.division_id, []).append(team)
        division = division_by_id[team.division_id]
        manager_key = f"p-{counter:04d}"
        counter += 1
        manager = _make_person(
            seed,
            manager_key,
            division,
            team,
            _ENGINEERING_MANAGER,
            scenario,
            used_emails,
            used_logins,
            persona_hint="Manager",
        )
        team.manager_id = manager.person_id
        people.append(manager)
        roster_rng = derive_rng(seed, "roster", team.id)
        for _ in range(max(0, team.size - 1)):
            member_key = f"p-{counter:04d}"
            counter += 1
            member = _make_person(
                seed,
                member_key,
                division,
                team,
                _choose_seniority(roster_rng, scenario.organization.seniority_mix),
                scenario,
                used_emails,
                used_logins,
            )
            member.manager_id = manager.person_id
            people.append(member)

    division_heads = _division_heads(teams)
    for person in people:
        if person.seniority == _ENGINEERING_MANAGER:
            head = division_heads.get(person.division_id)
            person.manager_id = None if head == person.person_id else head

    for division in divisions:
        division_teams = teams_by_division.get(division.id, [])
        pm_count = round(len(division_teams) * scenario.organization.product_manager_ratio)
        for _ in range(pm_count):
            pm_key = f"p-{counter:04d}"
            counter += 1
            pm = _make_person(
                seed,
                pm_key,
                division,
                None,
                _PRODUCT_MANAGER,
                scenario,
                used_emails,
                used_logins,
                persona_hint="Product manager",
            )
            pm.manager_id = division_heads.get(division.id)
            people.append(pm)

    people.extend(
        _build_bot_people(scenario, divisions, seed, used_emails, used_logins)
    )
    return people


def _division_heads(teams: list[Team]) -> dict[str, str]:
    heads: dict[str, str] = {}
    for team in teams:
        heads.setdefault(team.division_id, team.manager_id or "")
    return {division: head for division, head in heads.items() if head}


def _bot_identity(seed: int, bot: BotAccount, email_domain: str) -> Identity:
    digest = hashlib.sha256(f"{seed}:atlassian:bot:{bot.login}".encode("utf-8")).hexdigest()
    return Identity(
        email=f"{bot.login}@bots.{email_domain}",
        github_login=bot.login,
        github_login_previous=None,
        atlassian_account_id=digest[:24],
        personal_email=None,
    )


def _build_bot_people(
    scenario: Scenario,
    divisions: list[Division],
    seed: int,
    used_emails: set[str],
    used_logins: set[str],
) -> list[Person]:
    if not divisions:
        return []
    fallback = next(
        (division for division in divisions if division.id == "platform"),
        divisions[0],
    )
    people: list[Person] = []
    for bot in scenario.identity.fragmentation.bot_accounts:
        person_key = f"bot-{bot.login}"
        identity = _bot_identity(seed, bot, scenario.organization.email_domain)
        used_emails.add(identity.email)
        used_logins.add(identity.github_login)
        traits = derive_traits(
            seed,
            person_key,
            _BOT,
            fallback.vocabulary,
            scenario.temporal.timezones[0].id,
            scenario.temporal.timezones[0].work_profile,
            persona_hint="Reviewer only",
        )
        people.append(
            Person(
                person_id=person_key,
                full_name=bot.full_name,
                first_name=bot.full_name,
                last_name="",
                identity=identity,
                division_id=fallback.id,
                team_id=None,
                manager_id=None,
                seniority=_BOT,
                traits=traits,
                is_bot=True,
            )
        )
    return people


def _project_key(team: Team, used: set[str]) -> str:
    base = "".join(word[0] for word in team.name.split()).upper()[:4] or "TEAM"
    candidate = base
    suffix = 2
    while candidate in used:
        candidate = f"{base}{suffix}"
        suffix += 1
    used.add(candidate)
    return candidate


def _build_projects(
    spec: OrganizationSpec, teams: list[Team]
) -> list[Project]:
    projects: list[Project] = []
    used: set[str] = set()
    if spec.team_projects:
        for team in teams:
            key = _project_key(team, used)
            team.project_key = key
            projects.append(
                Project(
                    key=key,
                    name=team.name,
                    kind="team",
                    team_id=team.id,
                    division_id=team.division_id,
                )
            )
    for item in spec.projects:
        if item.key in used:
            raise ValueError(f"duplicate project key {item.key!r}")
        used.add(item.key)
        projects.append(
            Project(
                key=item.key,
                name=item.name,
                kind=item.kind,
                division_id=item.division_id,
            )
        )
    return projects


def _build_spaces(
    spec: OrganizationSpec, teams: list[Team]
) -> list[Space]:
    spaces: list[Space] = []
    used: set[str] = set()
    team_space_count = round(len(teams) * spec.team_space_rate)
    for team in teams[:team_space_count]:
        base = (team.project_key or "TEAM") + "SP"
        key = base
        suffix = 2
        while key in used:
            key = f"{base}{suffix}"
            suffix += 1
        used.add(key)
        spaces.append(Space(key=key, name=team.name, kind="team", team_id=team.id))
    for item in spec.spaces:
        if item.key in used:
            raise ValueError(f"duplicate space key {item.key!r}")
        used.add(item.key)
        spaces.append(Space(key=item.key, name=item.name, kind=item.kind))
    return spaces


def _build_sprints(
    scenario: Scenario, projects: list[Project], start: date, end: date
) -> list[Sprint]:
    length = scenario.temporal.sprint_length_days
    window_days = (end - start).days
    count = max(1, window_days // length)
    sprints: list[Sprint] = []
    for project in projects:
        if project.kind != "team":
            continue
        for number in range(1, count + 1):
            start_day = (number - 1) * length
            sprints.append(
                Sprint(
                    id=f"{project.key}-sprint-{number}",
                    name=f"{project.key} Sprint {number}",
                    project_key=project.key,
                    number=number,
                    start_day=start_day,
                    end_day=min(start_day + length, window_days),
                )
            )
    return sprints


def build_org(scenario: Scenario, options: BuildOptions | None = None) -> Org:
    resolved = options or BuildOptions()
    seed = resolved.seed if resolved.seed is not None else scenario.scenario.seed
    scale = resolved.scale if resolved.scale is not None else scenario.scenario.scale
    start, end = resolve_window(scenario, resolved)
    divisions = _build_divisions(scenario.organization)
    if not divisions:
        raise ValueError(f"scenario {scenario.scenario.id!r} declares no divisions")
    teams = _build_teams(scenario.organization, divisions, seed, scale)
    people = _build_people(scenario, divisions, teams, seed)
    repositories = _build_repositories(
        scenario.organization, divisions, teams, seed, scale
    )
    projects = _build_projects(scenario.organization, teams)
    spaces = _build_spaces(scenario.organization, teams)
    sprints = _build_sprints(scenario, projects, start, end)
    return Org(
        scenario_id=scenario.scenario.id,
        seed=seed,
        scale=scale,
        window_start=start,
        window_end=end,
        divisions=divisions,
        teams=teams,
        people=people,
        repositories=repositories,
        projects=projects,
        spaces=spaces,
        sprints=sprints,
    )
