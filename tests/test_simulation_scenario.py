"""Scenario schema and loader tests."""

from __future__ import annotations

from datetime import date

import pytest
from pydantic import BaseModel, ValidationError

from connectors.producers.simulator.inspect import predicted_histogram
from connectors.producers.simulator.org.builder import BuildOptions, build_org
from connectors.producers.simulator.scenario.loader import load_scenario
from connectors.producers.simulator.scenario.schema import (
    BotAccount,
    DivisionSpec,
    Effect,
    ExplicitTeamSpec,
    Fragmentation,
    Holiday,
    Narrative,
    NarrativeWindow,
    Organization,
    Scenario,
    ScenarioSpec,
    Temporal,
    TimezoneSpec,
    Vocabulary,
    VocabularyDomain,
    Volume,
    Window,
)

pytestmark = pytest.mark.unit

_SECTION_FIELDS: dict[type[BaseModel], set[str]] = {
    Scenario: {
        "scenario", "organization", "identity", "temporal", "vocabulary",
        "narratives", "volume",
    },
    ScenarioSpec: {"id", "name", "description", "seed", "scale", "window"},
    Window: {"months", "start", "end"},
    Organization: {"name", "email_domain", "divisions", "teams"},
    DivisionSpec: {
        "id", "name", "focus", "team_count", "team_size", "repos_per_team",
        "vocabulary",
    },
    ExplicitTeamSpec: {"id", "division", "name", "size", "repos"},
    Fragmentation: {
        "login_email_mismatch_rate", "personal_email_rate",
        "personal_email_domains", "renamed_login_rate", "bot_accounts",
    },
    BotAccount: {"login", "full_name", "activity"},
    TimezoneSpec: {"id", "weight", "work_profile"},
    Temporal: {
        "timezones", "weekend_factor", "sprint_length_days", "sprint_curve",
        "holidays",
    },
    Holiday: {"date", "regions", "name"},
    Vocabulary: {"domains"},
    VocabularyDomain: {
        "components", "actions", "problems", "commit_templates",
        "pr_templates", "page_templates",
    },
    Narrative: {"id", "name", "window", "effects"},
    NarrativeWindow: {"from_month", "to_month"},
    Effect: {"target", "id", "metric", "multiplier", "create_repos"},
    Volume: {
        "commits_per_engineer_day", "prs_per_engineer_day",
        "issues_per_engineer_day", "pages_per_engineer_day", "files_per_repo",
        "file_churn_zipf_exponent",
    },
}


def test_every_documented_section_field_is_modelled() -> None:
    for model, expected in _SECTION_FIELDS.items():
        assert expected <= set(model.model_fields), model.__name__


def test_unknown_keys_are_rejected() -> None:
    with pytest.raises(ValidationError):
        Scenario.model_validate({"scenario": {"id": "x", "typo": 1}})
    with pytest.raises(ValidationError):
        Scenario.model_validate(
            {"scenario": {"id": "x"}, "organization": {"typo": 1}}
        )


def test_both_shipped_scenarios_load() -> None:
    default = load_scenario("acme-default")
    small = load_scenario("acme-small")
    assert default.scenario.id == "acme-default"
    assert small.scenario.id == "acme-small"


def test_scale_moves_histogram_down() -> None:
    scenario = load_scenario("acme-default")
    full = build_org(
        scenario, BuildOptions(scale=1.0, start=date(2026, 1, 1), end=date(2026, 6, 30))
    )
    half = build_org(
        scenario, BuildOptions(scale=0.5, start=date(2026, 1, 1), end=date(2026, 6, 30))
    )
    full_hist = predicted_histogram(scenario, full)
    half_hist = predicted_histogram(scenario, half)
    assert len(half.people) < len(full.people)
    assert half_hist["github"]["Commit"] < full_hist["github"]["Commit"]
    assert half_hist["github"]["File"] < full_hist["github"]["File"]


def test_window_months_move_histogram_up() -> None:
    scenario = load_scenario("acme-small")
    end = date(2026, 6, 30)
    short = build_org(scenario, BuildOptions(months=3, end=end))
    long = build_org(scenario, BuildOptions(months=6, end=end))
    short_hist = predicted_histogram(scenario, short)
    long_hist = predicted_histogram(scenario, long)
    assert long_hist["github"]["Commit"] > short_hist["github"]["Commit"]
    assert long_hist["github"]["File"] > short_hist["github"]["File"]
    assert long_hist["github"]["Repository"] == short_hist["github"]["Repository"]