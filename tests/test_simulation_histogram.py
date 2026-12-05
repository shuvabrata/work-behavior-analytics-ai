"""Golden histogram for the default scenario at a pinned window."""

from __future__ import annotations

from datetime import date

import pytest

from connectors.producers.simulator.inspect import predicted_histogram
from connectors.producers.simulator.org.builder import BuildOptions, build_org
from connectors.producers.simulator.scenario.loader import load_scenario

pytestmark = pytest.mark.unit

_START = date(2026, 1, 1)
_END = date(2026, 6, 30)

_GOLDEN_HISTOGRAM: dict[str, dict[str, int]] = {
    "github": {
        "Repository": 111,
        "Team": 45,
        "Person": 545,
        "Commit": 155738,
        "PullRequest": 27085,
        "Issue": 2492,
        "File": 389345,
    },
    "jira": {
        "Project": 57,
        "Initiative": 10,
        "Epic": 342,
        "Sprint": 540,
        "Issue": 28656,
        "Team": 45,
        "Person": 532,
    },
    "confluence": {
        "Space": 33,
        "Page": 15236,
        "Blogpost": 304,
        "Person": 532,
    },
}


def test_default_histogram_matches_golden() -> None:
    scenario = load_scenario("acme-default")
    org = build_org(scenario, BuildOptions(start=_START, end=_END))
    assert predicted_histogram(scenario, org) == _GOLDEN_HISTOGRAM