"""Unit tests for aggregated interaction-edge timestamp ordering.

Verifies that ``_ordered_timestamp_bounds`` compares interaction timestamps as
parsed instants rather than as raw ISO-8601 strings, so a set whose lexical
order is the reverse of its chronological order still yields the correct
``first_interaction_at`` / ``last_interaction_at`` bounds. Also verifies that
unparseable values are dropped with a warning, that whitespace-only values are
skipped silently, and that naive values are treated as UTC.
"""
from __future__ import annotations

import logging

import pytest

from connectors.neo4j_db.models import _ordered_timestamp_bounds

pytestmark = pytest.mark.unit

_WARNING_MESSAGE = "Dropping unparseable interaction timestamp"


class TestChronologicalOrdering:
    def test_regression_lexical_order_reverse_of_chronological(self):
        values = ["2026-03-01T10:00:00+00:00", "2026-03-01T15:00:00+05:30"]
        first_at, last_at = _ordered_timestamp_bounds(values)
        assert first_at == "2026-03-01T15:00:00+05:30"
        assert last_at == "2026-03-01T10:00:00+00:00"

    def test_same_instant_pair_is_deterministic(self):
        values = ["2026-03-01T10:00:00+00:00", "2026-03-01T15:30:00+05:30"]
        results = {_ordered_timestamp_bounds(values) for _ in range(10)}
        assert len(results) == 1

    def test_single_value_returns_it_for_both_bounds(self):
        value = "2026-03-01T10:00:00+00:00"
        assert _ordered_timestamp_bounds([value]) == (value, value)

    def test_empty_list_returns_none_pair(self):
        assert _ordered_timestamp_bounds([]) == (None, None)

    def test_naive_value_treated_as_utc(self):
        values = ["2026-03-01T10:00:00", "2026-03-01T09:00:00+00:00"]
        first_at, last_at = _ordered_timestamp_bounds(values)
        assert first_at == "2026-03-01T09:00:00+00:00"
        assert last_at == "2026-03-01T10:00:00"


class TestUnparseableValues:
    def test_unparseable_value_dropped_and_warned(self, caplog):
        values = ["2026-03-01T10:00:00+00:00", "not-a-date", "2026-03-01T12:00:00+00:00"]
        with caplog.at_level(logging.WARNING):
            first_at, last_at = _ordered_timestamp_bounds(values)
        assert first_at == "2026-03-01T10:00:00+00:00"
        assert last_at == "2026-03-01T12:00:00+00:00"
        assert first_at != "not-a-date"
        assert last_at != "not-a-date"
        records = [r for r in caplog.records if _WARNING_MESSAGE in r.getMessage()]
        assert len(records) == 1

    def test_whitespace_only_value_skipped_without_warning(self, caplog):
        values = ["2026-03-01T10:00:00+00:00", "   ", "", "2026-03-01T12:00:00+00:00"]
        with caplog.at_level(logging.WARNING):
            first_at, last_at = _ordered_timestamp_bounds(values)
        assert first_at == "2026-03-01T10:00:00+00:00"
        assert last_at == "2026-03-01T12:00:00+00:00"
        assert caplog.records == []

    def test_all_unparseable_returns_none_pair_and_warns_each(self, caplog):
        values = ["not-a-date", "also-bad"]
        with caplog.at_level(logging.WARNING):
            result = _ordered_timestamp_bounds(values)
        assert result == (None, None)
        records = [r for r in caplog.records if _WARNING_MESSAGE in r.getMessage()]
        assert len(records) == len(values)
