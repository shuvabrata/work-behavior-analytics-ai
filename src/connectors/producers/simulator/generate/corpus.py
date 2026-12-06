"""Corpus orchestration: org → ActivitySignals, globally event-time sorted."""

from __future__ import annotations

from datetime import datetime, timezone

from common.activity_signal.models import ActivitySignal

from connectors.producers.simulator.narratives.engine import NarrativeEngine
from connectors.producers.simulator.org.model import Org, Repository
from connectors.producers.simulator.scenario.schema import Scenario

from .confluence import generate_confluence
from .context import build_context
from .github import generate_github
from .jira import generate_jira


def _add_narrative_repositories(org: Org, engine: NarrativeEngine) -> None:
    existing = {repo.full_name for repo in org.repositories}
    language = org.divisions[0].language if org.divisions else "Python"
    for full_name in engine.created_repositories():
        if full_name in existing:
            continue
        existing.add(full_name)
        org.repositories.append(
            Repository(
                full_name=full_name,
                name=full_name.split("/", 1)[-1],
                owner_team_id=None,
                language=language,
                is_shared=True,
            )
        )


def generate_corpus(
    scenario: Scenario,
    org: Org,
    selected_arcs: list[str] | None = None,
    disable_arcs: bool = False,
) -> list[ActivitySignal]:
    engine = NarrativeEngine(
        scenario=scenario,
        window_start=org.window_start,
        selected=frozenset(selected_arcs) if selected_arcs else None,
        disabled=disable_arcs,
    )
    _add_narrative_repositories(org, engine)
    context = build_context(scenario, org, engine, org.seed)
    jira_signals, jira_issue_keys = generate_jira(context)
    github_signals, _ = generate_github(context, jira_issue_keys)
    confluence_signals = generate_confluence(context, jira_issue_keys)
    corpus = jira_signals + github_signals + confluence_signals
    corpus.sort(
        key=lambda signal: signal.event_time
        or datetime.min.replace(tzinfo=timezone.utc)
    )
    return corpus
