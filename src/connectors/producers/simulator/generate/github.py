"""Generate GitHub ActivitySignals from the resolved organization."""

from __future__ import annotations

import random
from datetime import datetime, timedelta

from common.activity_signal.models import (
    ActivitySignal,
    CommitAttributes,
    FileAttributes,
    IssueAttributes,
    PersonAttributes,
    PullRequestAttributes,
    Relationship,
    RepositoryAttributes,
    TeamAttributes,
)

from connectors.producers.simulator.org.model import Person, Repository
from connectors.producers.simulator.time.profiles import sample_event_time

from .context import (
    GenerationContext,
    build_signal,
    choose_repository,
    deterministic_sha,
    division_domain,
    file_id,
    iso,
    make_relationship,
    pick_day,
    pick_person,
    structural_time,
    zipf_paths,
)

_PR_STATE_WEIGHTS: tuple[tuple[str, float], ...] = (
    ("merged", 0.75),
    ("open", 0.15),
    ("closed", 0.10),
)


def _choose_state(rng: random.Random) -> str:
    pick = rng.random()
    cumulative = 0.0
    for state, weight in _PR_STATE_WEIGHTS:
        cumulative += weight
        if pick <= cumulative:
            return state
    return "closed"


def _person_email(person: Person) -> str:
    return person.identity.personal_email or person.identity.email


def _structural_signals(context: GenerationContext) -> list[ActivitySignal]:
    org = context.org
    base_time = structural_time(org.window_start)
    signals: list[ActivitySignal] = []
    for repo in org.repositories:
        signals.append(
            build_signal(
                "github",
                repo.full_name,
                base_time,
                RepositoryAttributes(
                    name=repo.name,
                    description=f"{repo.language} project for {repo.name}",
                    language=repo.language,
                    is_private=True,
                    topics=[repo.language.lower()],
                    url=f"https://github.com/{repo.full_name}",
                    created_at=iso(base_time),
                    updated_at=iso(structural_time(org.window_end)),
                ),
            )
        )
    for team in org.teams:
        relationships = [
            make_relationship("COLLABORATOR", "github", "Repository", full_name)
            for full_name in team.repository_names
        ]
        signals.append(
            build_signal(
                "github",
                team.id,
                base_time,
                TeamAttributes(
                    name=team.name,
                    description=team.name,
                    url=f"https://github.com/orgs/acme/teams/{team.id}",
                ),
                relationships,
            )
        )
    for person in org.people:
        email = _person_email(person)
        person_relationships: list[Relationship] = []
        if person.team_id is not None:
            person_relationships.append(
                make_relationship("MEMBER_OF", "github", "Team", person.team_id)
            )
        for repo in context.repos_by_team.get(person.team_id or "", []):
            person_relationships.append(
                make_relationship(
                    "COLLABORATOR", "github", "Repository", repo.full_name
                )
            )
        signals.append(
            build_signal(
                "github",
                person.identity.github_login,
                base_time,
                PersonAttributes(
                    full_name=person.full_name,
                    first_name=person.first_name or None,
                    last_name=person.last_name or None,
                    login=person.identity.github_login,
                    email=email,
                    url=f"https://github.com/{person.identity.github_login}",
                ),
                person_relationships,
            )
        )
        if person.identity.github_login_previous:
            signals.append(
                build_signal(
                    "github",
                    person.identity.github_login_previous,
                    base_time,
                    PersonAttributes(
                        full_name=person.full_name,
                        login=person.identity.github_login_previous,
                        email=email,
                    ),
                )
            )
    return signals


def _branch_name(rng: random.Random, ticket: str | None, index: int) -> str:
    roll = rng.random()
    if roll < 0.70:
        return "main"
    if roll < 0.90:
        return "develop"
    return f"feature/{ticket or f'work-{index}'}"


def _file_signal(
    rng: random.Random,
    repo: Repository,
    path: str,
    sha: str,
    event_time: datetime,
) -> ActivitySignal:
    name = path.rsplit("/", 1)[-1]
    extension = name.rsplit(".", 1)[-1] if "." in name else ""
    return build_signal(
        "github",
        file_id(repo.name, path),
        event_time,
        FileAttributes(
            path=path,
            repo_name=repo.name,
            name=name,
            extension=extension,
            language=repo.language,
            is_test=path.startswith("tests/"),
            last_updated_at=iso(event_time),
            url=f"https://github.com/{repo.full_name}/blob/{sha}/{path}",
            additions=rng.randint(1, 120),
            deletions=rng.randint(0, 80),
        ),
        [
            make_relationship(
                "MODIFIES", "github", "Commit", sha, direction="IN"
            )
        ],
    )


def _commit_signals(
    context: GenerationContext, jira_issue_keys: list[str]
) -> tuple[list[ActivitySignal], dict[str, list[tuple[str, datetime]]]]:
    org = context.org
    contributors = sum(1 for person in org.people if not person.is_bot)
    total = round(
        context.scenario.volume.commits_per_engineer_day
        * contributors
        * max(1, len(context.working_days))
    )
    signals: list[ActivitySignal] = []
    commits_by_repo: dict[str, list[tuple[str, datetime]]] = {}
    for index in range(total):
        rng = context.rng("commit", str(index))
        author = pick_person(rng, context, "commit")
        repo = choose_repository(rng, context, author)
        day = pick_day(rng, context, "commit")
        event_time = sample_event_time(
            rng, day, author.traits.timezone, author.traits.work_profile
        )
        ticket = (
            jira_issue_keys[rng.randrange(len(jira_issue_keys))]
            if jira_issue_keys and rng.random() < author.traits.ticket_discipline
            else None
        )
        sha = deterministic_sha(context.seed, f"{repo.full_name}:{index}")
        branch = _branch_name(rng, ticket, index)
        paths = zipf_paths(context, repo, rng, rng.randint(1, 4))
        message = context.vocabulary.render(
            rng, division_domain(context, author), "commit", ticket
        )
        relationships = [
            make_relationship(
                "CREATED_BY", "github", "Person", author.identity.github_login,
                direction="OUT",
                target_email=_person_email(author),
            ),
            make_relationship(
                "PART_OF", "github", "Branch", f"{repo.full_name}::{branch}"
            ),
        ]
        if ticket:
            relationships.append(
                make_relationship("REFERENCES", "jira", "Issue", ticket)
            )
        signals.append(
            build_signal(
                "github",
                sha,
                event_time,
                CommitAttributes(
                    sha=sha,
                    message=message,
                    author=author.full_name,
                    created_at=iso(event_time),
                    additions=rng.randint(5, 400),
                    deletions=rng.randint(0, 300),
                    files_changed=len(paths),
                    url=f"https://github.com/{repo.full_name}/commit/{sha}",
                ),
                relationships,
            )
        )
        for path in paths:
            signals.append(
                _file_signal(rng, repo, path, sha, event_time)
            )
        commits_by_repo.setdefault(repo.full_name, []).append((sha, event_time))
    return signals, commits_by_repo


def _reviewer(
    rng: random.Random,
    context: GenerationContext,
    author: Person,
    day: datetime,
    excluded: set[str],
) -> Person | None:
    candidates = [
        person
        for person in context.org.people
        if not person.is_bot
        and person.person_id not in excluded
        and person.person_id != author.person_id
    ]
    if not candidates:
        return None
    multiplier = context.engine.cross_team_review_multiplier(day.date(), author.division_id)
    if rng.random() < min(0.8, 0.15 * multiplier):
        cross_team = [
            person for person in candidates if person.team_id != author.team_id
        ]
        if cross_team:
            candidates = cross_team
    return candidates[rng.randrange(len(candidates))]


def _pr_signals(
    context: GenerationContext,
    jira_issue_keys: list[str],
    commits_by_repo: dict[str, list[tuple[str, datetime]]],
) -> list[ActivitySignal]:
    org = context.org
    contributors = sum(1 for person in org.people if not person.is_bot)
    total = round(
        context.scenario.volume.prs_per_engineer_day
        * contributors
        * max(1, len(context.working_days))
    )
    signals: list[ActivitySignal] = []
    numbers: dict[str, int] = {}
    for index in range(total):
        rng = context.rng("pull-request", str(index))
        author = pick_person(rng, context, "pr")
        repo = choose_repository(rng, context, author)
        numbers[repo.full_name] = numbers.get(repo.full_name, 0) + 1
        number = numbers[repo.full_name]
        day = pick_day(rng, context, "pr")
        event_time = sample_event_time(
            rng, day, author.traits.timezone, author.traits.work_profile
        )
        ticket_probability = min(0.95, max(0.3, author.traits.ticket_discipline * 1.3))
        ticket = (
            jira_issue_keys[rng.randrange(len(jira_issue_keys))]
            if jira_issue_keys and rng.random() < ticket_probability
            else None
        )
        state = _choose_state(rng)
        head_branch = f"feature/{ticket or f'pr-{number}'}"
        relationships: list[Relationship] = [
            make_relationship(
                "CREATED_BY", "github", "Person", author.identity.github_login,
                target_email=_person_email(author),
            ),
            make_relationship(
                "TARGETS", "github", "Branch", f"{repo.full_name}::main",
                direction="OUT",
            ),
            make_relationship(
                "FROM", "github", "Branch", f"{repo.full_name}::{head_branch}"
            ),
        ]
        excluded = {author.person_id}
        for _ in range(rng.randint(0, 3)):
            reviewer = _reviewer(rng, context, author, event_time, excluded)
            if reviewer is None:
                break
            excluded.add(reviewer.person_id)
            relationships.append(
                make_relationship(
                    "REVIEWED_BY", "github", "Person", reviewer.identity.github_login,
                    target_email=_person_email(reviewer),
                )
            )
        requested: list[Person] = []
        for _ in range(rng.randint(0, 2)):
            reviewer = _reviewer(rng, context, author, event_time, excluded)
            if reviewer is None:
                break
            excluded.add(reviewer.person_id)
            requested.append(reviewer)
            relationships.append(
                make_relationship(
                    "REQUESTED_REVIEWER",
                    "github",
                    "Person",
                    reviewer.identity.github_login,
                    target_email=_person_email(reviewer),
                )
            )
        for _ in range(rng.randint(0, 2)):
            commenter = _reviewer(rng, context, author, event_time, excluded)
            if commenter is None:
                break
            excluded.add(commenter.person_id)
            relationships.append(
                make_relationship(
                    "COMMENTED_ON",
                    "github",
                    "Person",
                    commenter.identity.github_login,
                    direction="IN",
                    properties={"timestamp": iso(event_time)},
                    target_email=_person_email(commenter),
                )
            )
        if state == "merged":
            merger = requested[0] if requested else author
            relationships.append(
                make_relationship(
                    "MERGED_BY", "github", "Person", merger.identity.github_login,
                    target_email=_person_email(merger),
                )
            )
        repo_commits = commits_by_repo.get(repo.full_name, [])
        included = 0
        if repo_commits:
            for _ in range(rng.randint(1, 3)):
                sha, _ = repo_commits[rng.randrange(len(repo_commits))]
                relationships.append(
                    make_relationship("INCLUDES", "github", "Commit", sha)
                )
                included += 1
        if ticket:
            relationships.append(
                make_relationship("REFERENCES", "jira", "Issue", ticket)
            )
        merged_at = event_time + timedelta(hours=rng.randint(1, 96))
        closed_at = merged_at if state == "merged" else event_time + timedelta(hours=rng.randint(1, 240))
        signals.append(
            build_signal(
                "github",
                f"{repo.name}::{number}",
                event_time,
                PullRequestAttributes(
                    repo_name=repo.name,
                    pull_request_number=number,
                    title=context.vocabulary.render(
                        rng, division_domain(context, author), "pr", ticket
                    ),
                    state=state,
                    created_at=iso(event_time),
                    user=author.identity.github_login,
                    updated_at=iso(closed_at if state != "open" else event_time + timedelta(days=rng.randint(0, 5))),
                    merged_at=iso(merged_at) if state == "merged" else None,
                    closed_at=iso(closed_at) if state != "open" else None,
                    commits_count=included,
                    additions=rng.randint(5, 600),
                    deletions=rng.randint(0, 400),
                    changed_files=rng.randint(1, 20),
                    comments=rng.randint(0, 8),
                    review_comments=rng.randint(0, 12),
                    head_branch_name=head_branch,
                    base_branch_name="main",
                    labels=[division_domain(context, author)],
                    mergeable_state="clean" if state == "merged" else None,
                    url=f"https://github.com/{repo.full_name}/pull/{number}",
                ),
                relationships,
            )
        )
    return signals


def _issue_ids(
    context: GenerationContext, total: int
) -> list[tuple[str, Person, Repository]]:
    issues: list[tuple[str, Person, Repository]] = []
    numbers: dict[str, int] = {}
    for index in range(total):
        rng = context.rng("github-issue-id", str(index))
        author = pick_person(rng, context, "issue")
        repo = choose_repository(rng, context, author)
        numbers[repo.full_name] = numbers.get(repo.full_name, 0) + 1
        issues.append(
            (f"{repo.full_name}#{numbers[repo.full_name]}", author, repo)
        )
    return issues


def _github_issue_signals(
    context: GenerationContext,
    jira_issue_keys: list[str],
    total: int,
) -> list[ActivitySignal]:
    definitions = _issue_ids(context, total)
    identifiers = [item[0] for item in definitions]
    signals: list[ActivitySignal] = []
    for index, (identifier, reporter, repo) in enumerate(definitions):
        rng = context.rng("github-issue", str(index))
        assignee = pick_person(rng, context, "issue")
        day = pick_day(rng, context, "issue")
        event_time = sample_event_time(
            rng, day, reporter.traits.timezone, reporter.traits.work_profile
        )
        relationships: list[Relationship] = [
            make_relationship(
                "ASSIGNED_TO", "github", "Person", assignee.identity.github_login,
                target_email=_person_email(assignee),
            ),
            make_relationship(
                "REPORTED_BY", "github", "Person", reporter.identity.github_login,
                target_email=_person_email(reporter),
            ),
            make_relationship("PART_OF", "github", "Repository", repo.full_name),
        ]
        if rng.random() < 0.2:
            mention = pick_person(rng, context, "issue")
            if mention.person_id != reporter.person_id:
                relationships.append(
                    make_relationship(
                        "MENTIONS", "github", "Person", mention.identity.github_login,
                        target_email=_person_email(mention),
                    )
                )
        if rng.random() < 0.1 and len(identifiers) > 1:
            target = identifiers[rng.randrange(len(identifiers))]
            if target != identifier:
                relationships.append(
                    make_relationship("RELATES_TO", "github", "Issue", target)
                )
        if jira_issue_keys and rng.random() < 0.18:
            relationships.append(
                make_relationship(
                    "REFERENCES",
                    "jira",
                    "Issue",
                    jira_issue_keys[rng.randrange(len(jira_issue_keys))],
                )
            )
        for _ in range(rng.randint(0, 2)):
            commenter = pick_person(rng, context, "issue")
            relationships.append(
                make_relationship(
                    "COMMENTED_ON",
                    "github",
                    "Person",
                    commenter.identity.github_login,
                    direction="IN",
                    properties={"timestamp": iso(event_time)},
                    target_email=_person_email(commenter),
                )
            )
        status = "closed" if rng.random() < 0.55 else "open"
        signals.append(
            build_signal(
                "github",
                identifier,
                event_time,
                IssueAttributes(
                    key=identifier,
                    summary=context.vocabulary.render(
                        rng, division_domain(context, reporter), "commit"
                    ),
                    priority=rng.choice(("high", "medium", "low")),
                    status=status,
                    type=rng.choice(("Issue", "Bug", "Feature")),
                    created_at=iso(event_time),
                    updated_at=iso(event_time),
                    story_points=None,
                    assignee=assignee.identity.github_login,
                    reporter=reporter.identity.github_login,
                    labels=[division_domain(context, reporter)],
                    url=f"https://github.com/{repo.full_name}/issues/{identifier.rsplit('#', 1)[-1]}",
                ),
                relationships,
            )
        )
    return signals


def generate_github(
    context: GenerationContext, jira_issue_keys: list[str]
) -> tuple[list[ActivitySignal], list[str]]:
    org = context.org
    signals = _structural_signals(context)
    commit_signals, commits_by_repo = _commit_signals(context, jira_issue_keys)
    signals.extend(commit_signals)
    signals.extend(_pr_signals(context, jira_issue_keys, commits_by_repo))
    contributors = sum(1 for person in org.people if not person.is_bot)
    total_issues = round(
        context.scenario.volume.issues_per_engineer_day
        * contributors
        * max(1, len(context.working_days))
    )
    github_issues = round(total_issues * context.scenario.volume.github_issue_share)
    issue_signals = _github_issue_signals(context, jira_issue_keys, github_issues)
    signals.extend(issue_signals)
    return signals, [signal.id for signal in issue_signals]
