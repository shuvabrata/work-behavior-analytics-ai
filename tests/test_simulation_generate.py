"""Generation invariants for the simulation producer."""

from __future__ import annotations

import hashlib
import random
from collections import Counter, defaultdict
from datetime import date, datetime, time, timedelta, timezone
from functools import lru_cache

import pytest

from common.activity_signal.models import SUPPORTED_ENTITY_TYPES, ActivitySignal
from connectors.producers.simulator.generate import generate_corpus
from connectors.producers.simulator.generate.confluence import (
    _update_time,
    _window_limit,
)
from connectors.producers.simulator.generate.context import (
    GenerationContext,
    build_context,
)
from connectors.producers.simulator.inspect import predicted_histogram
from connectors.producers.simulator.narratives.engine import NarrativeEngine
from connectors.producers.simulator.org.builder import BuildOptions, build_org
from connectors.producers.simulator.org.model import Org
from connectors.producers.simulator.scenario.loader import load_scenario
from connectors.producers.simulator.scenario.schema import Scenario

pytestmark = pytest.mark.unit

_START = date(2026, 1, 1)
_END = date(2026, 6, 30)

_EXPECTED_RELATIONSHIPS: dict[str, set[str]] = {
    "github": {
        "ASSIGNED_TO", "COLLABORATOR", "COMMENTED_ON", "CREATED_BY", "FROM",
        "INCLUDES", "MEMBER_OF", "MENTIONS", "MERGED_BY", "MODIFIES", "PART_OF",
        "REFERENCES", "RELATES_TO", "REPORTED_BY", "REQUESTED_REVIEWER",
        "REVIEWED_BY", "TARGETS",
    },
    "jira": {
        "ASSIGNED_TO", "BLOCKS", "COMMENTED_ON", "DEPENDS_ON", "IN_SPRINT",
        "MENTIONS", "PART_OF", "RELATES_TO", "REPORTED_BY", "TEAM",
    },
    "confluence": {
        "CHILD_OF", "COMMENTED_ON", "CREATED", "IN_SPACE", "MENTIONS",
        "MODIFIED", "REACTED_TO", "REFERENCES",
    },
}


def _build(scenario: Scenario, seed: int | None = None) -> Org:
    return build_org(
        scenario, BuildOptions(seed=seed, start=_START, end=_END)
    )


@lru_cache(maxsize=1)
def _small() -> tuple[Scenario, Org, list[ActivitySignal]]:
    scenario = load_scenario("acme-small")
    org = _build(scenario)
    return scenario, org, generate_corpus(scenario, org)


def _digest(corpus: list[ActivitySignal]) -> str:
    payload = "\n".join(signal.model_dump_json() for signal in corpus)
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


def test_every_signal_validates_and_has_no_ingestion_time() -> None:
    _, _, corpus = _small()
    assert corpus
    for signal in corpus:
        reparsed = ActivitySignal.model_validate_json(signal.model_dump_json())
        assert reparsed.entity_type == signal.entity_type
        assert signal.ingestion_time is None
        assert signal.version == "1.0"


def test_relationship_types_match_producers_exactly() -> None:
    _, _, corpus = _small()
    observed: dict[str, set[str]] = defaultdict(set)
    for signal in corpus:
        for relationship in signal.relationships:
            observed[signal.source].add(relationship.type)
    assert dict(observed) == _EXPECTED_RELATIONSHIPS


def test_branch_of_and_branch_entities_never_appear() -> None:
    _, _, corpus = _small()
    assert all(
        relationship.type != "BRANCH_OF"
        for signal in corpus
        for relationship in signal.relationships
    )
    assert all(signal.entity_type != "Branch" for signal in corpus)
    assert all(signal.entity_type in SUPPORTED_ENTITY_TYPES for signal in corpus)


def test_corpus_is_sorted_by_event_time() -> None:
    _, _, corpus = _small()
    times = [signal.event_time for signal in corpus]
    assert times == sorted(times)


def test_referential_integrity_with_branch_only_stubs() -> None:
    _, _, corpus = _small()
    entities = {(signal.source, signal.entity_type, signal.id) for signal in corpus}
    missing: list[tuple[str, str, str]] = []
    branch_targets = 0
    for signal in corpus:
        for relationship in signal.relationships:
            target = relationship.target
            if target.source is None or target.entity_type is None or target.id is None:
                continue
            if target.entity_type == "Branch":
                branch_targets += 1
                continue
            if (target.source, target.entity_type, target.id) not in entities:
                missing.append((target.source, target.entity_type, target.id))
    assert missing == []
    assert branch_targets > 0


def test_ids_are_raw_not_wba_keys() -> None:
    _, _, corpus = _small()
    prefixes = ("github::", "jira::", "confluence::")
    for signal in corpus:
        assert not signal.id.startswith(prefixes)
        for relationship in signal.relationships:
            target_id = relationship.target.id
            if target_id is not None:
                assert not target_id.startswith(prefixes)


def test_generation_is_deterministic_and_seed_sensitive() -> None:
    scenario = load_scenario("acme-small")
    first = generate_corpus(scenario, _build(scenario))
    second = generate_corpus(scenario, _build(scenario))
    assert _digest(first) == _digest(second)
    other = generate_corpus(scenario, _build(scenario, seed=78))
    assert _digest(other) != _digest(first)


def test_small_scenario_is_structurally_different_from_default() -> None:
    default = _build(load_scenario("acme-default"))
    _, small, _ = _small()
    assert len(default.divisions) != len(small.divisions)
    assert len(default.people) != len(small.people)
    assert len(default.repositories) != len(small.repositories)


def test_predicted_histogram_matches_dumped_corpus() -> None:
    scenario, org, corpus = _small()
    predicted = predicted_histogram(scenario, org)
    actual = Counter((signal.source, signal.entity_type) for signal in corpus)
    expected_counts = {"File", "Page", "Blogpost"}
    for source, entities in predicted.items():
        for entity_type, value in entities.items():
            observed = actual[(source, entity_type)]
            if entity_type in expected_counts:
                assert abs(observed - value) <= max(5, value * 0.10)
            else:
                assert observed == value


def _versions_by_entity(
    corpus: list[ActivitySignal], entity_type: str
) -> dict[tuple[str, str, str], list[ActivitySignal]]:
    grouped: dict[tuple[str, str, str], list[ActivitySignal]] = defaultdict(list)
    for signal in corpus:
        if signal.entity_type == entity_type:
            grouped[(signal.source, signal.entity_type, signal.id)].append(signal)
    return grouped


def _multi_version(
    corpus: list[ActivitySignal], entity_type: str
) -> dict[tuple[str, str, str], list[ActivitySignal]]:
    grouped = _versions_by_entity(corpus, entity_type)
    return {key: value for key, value in grouped.items() if len(value) > 1}


@pytest.mark.parametrize("entity_type", ["Page", "Blogpost"])
def test_versions_are_chronological_per_entity(entity_type: str) -> None:
    _, _, corpus = _small()
    multi = _multi_version(corpus, entity_type)
    assert multi, f"no multi-version {entity_type} entities in the corpus"
    for key, signals in multi.items():
        ordered = sorted(signals, key=lambda signal: signal.attributes.version)
        times = [signal.event_time for signal in ordered]
        assert times == sorted(times), f"{entity_type} {key} has inverted versions"


@pytest.mark.parametrize("entity_type", ["Page", "Blogpost"])
def test_version_one_is_the_earliest(entity_type: str) -> None:
    _, _, corpus = _small()
    multi = _multi_version(corpus, entity_type)
    assert multi, f"no multi-version {entity_type} entities in the corpus"
    for key, signals in multi.items():
        first = next(
            signal for signal in signals if signal.attributes.version == 1
        )
        assert first.event_time == min(signal.event_time for signal in signals), (
            f"{entity_type} {key} version 1 is not the earliest"
        )


def _context() -> GenerationContext:
    scenario, org, _ = _small()
    engine = NarrativeEngine(
        scenario=scenario,
        window_start=org.window_start,
    )
    return build_context(scenario, org, engine, org.seed)


def test_update_time_is_non_decreasing_past_the_window_end() -> None:
    context = _context()
    limit = _window_limit(context)
    previous = limit + timedelta(minutes=1)
    rng = random.Random(1)
    result = _update_time(rng, context, previous)
    assert result >= previous


def test_update_time_within_the_window_stays_in_range() -> None:
    context = _context()
    limit = _window_limit(context)
    previous = datetime.combine(
        context.org.window_start, time(9, 0), tzinfo=timezone.utc
    )
    rng = random.Random(2)
    result = _update_time(rng, context, previous)
    assert result >= previous
    assert result <= limit


def test_update_time_sequence_is_non_decreasing() -> None:
    context = _context()
    previous = datetime.combine(
        context.org.window_start, time(9, 0), tzinfo=timezone.utc
    )
    rng = random.Random(3)
    for _ in range(20):
        current = _update_time(rng, context, previous)
        assert current >= previous
        previous = current


def _github_person_targets(
    corpus: list[ActivitySignal],
) -> list[tuple[str, str | None]]:
    targets: list[tuple[str, str | None]] = []
    for signal in corpus:
        if signal.source != "github":
            continue
        for relationship in signal.relationships:
            target = relationship.target
            if target.source == "github" and target.entity_type == "Person":
                assert target.id is not None
                targets.append((target.id, target.email))
    return targets


def _github_person_emails(corpus: list[ActivitySignal]) -> dict[str, str | None]:
    emails: dict[str, str | None] = {}
    for signal in corpus:
        if signal.source == "github" and signal.entity_type == "Person":
            emails[signal.id] = signal.attributes.model_dump().get("email")
    return emails


def test_github_person_targets_all_carry_an_email() -> None:
    _, _, corpus = _small()
    targets = _github_person_targets(corpus)
    assert targets, "no GitHub Person relationship targets in the corpus"
    missing = [target_id for target_id, email in targets if email is None]
    assert missing == [], f"GitHub Person targets without email: {missing[:5]}"


def test_github_person_target_emails_match_entity_signals() -> None:
    _, _, corpus = _small()
    emails = _github_person_emails(corpus)
    assert emails, "no GitHub Person entity signals in the corpus"
    targets = _github_person_targets(corpus)
    assert targets, "no GitHub Person relationship targets in the corpus"
    mismatches = [
        (target_id, email, emails.get(target_id))
        for target_id, email in targets
        if email != emails.get(target_id)
    ]
    assert mismatches == [], f"target/entity email mismatches: {mismatches[:5]}"


