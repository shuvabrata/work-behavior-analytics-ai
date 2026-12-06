"""Unit tests for GitHub producer event_time logic.

Verifies that every signal builder resolves ``event_time`` from meaningful
source timestamps (never ``datetime.now()``) and returns ``None`` when no
timestamp is usable — logging at ERROR for fields the source API is expected to
always supply.
"""
from __future__ import annotations

import logging
from datetime import datetime, timezone

import pytest

from connectors.producers.github.build_pull_request_signal import _pr_event_time
from connectors.producers.github.build_issue_signal import _parse_event_time
from connectors.producers.github.build_commit_signal import _commit_event_time
from connectors.producers.github.build_repository_signal import _repo_event_time
from connectors.producers.github.build_team_signal import _team_event_time
from connectors.producers.github.build_person_signal import _person_event_time
from connectors.producers.github import map_github

_UTC = timezone.utc


class TestPrEventTime:
    def _pr(self, **kwargs):
        base = {
            "number": 42, "state": "open",
            "created_at": "2024-01-10T10:00:00Z",
            "updated_at": "2024-01-15T12:00:00Z",
            "merged_at": None, "closed_at": None,
        }
        base.update(kwargs)
        return base

    @pytest.mark.unit
    def test_merged_pr_uses_merged_at(self):
        pr = self._pr(state="merged", merged_at="2024-01-20T16:00:00Z")
        assert _pr_event_time(pr) == datetime(2024, 1, 20, 16, 0, 0, tzinfo=_UTC)

    @pytest.mark.unit
    def test_closed_pr_uses_closed_at(self):
        pr = self._pr(state="closed", closed_at="2024-01-18T09:00:00Z")
        assert _pr_event_time(pr) == datetime(2024, 1, 18, 9, 0, 0, tzinfo=_UTC)

    @pytest.mark.unit
    def test_open_pr_uses_updated_at(self):
        pr = self._pr(state="open")
        assert _pr_event_time(pr) == datetime(2024, 1, 15, 12, 0, 0, tzinfo=_UTC)

    @pytest.mark.unit
    def test_merged_pr_falls_back_to_updated_when_merged_at_absent(self):
        pr = self._pr(state="merged", merged_at=None)
        assert _pr_event_time(pr) == datetime(2024, 1, 15, 12, 0, 0, tzinfo=_UTC)

    @pytest.mark.unit
    def test_open_pr_without_merged_at_does_not_log_error(self, caplog):
        """merged_at is optional by state — its absence for an open PR is not a bug."""
        with caplog.at_level(logging.ERROR):
            _pr_event_time(self._pr(state="open", merged_at=None, closed_at=None))
        assert "Expected timestamp missing" not in caplog.text

    @pytest.mark.unit
    def test_returns_none_and_logs_error_when_updated_at_absent(self, caplog):
        pr = {"number": 99, "state": "open", "updated_at": None, "merged_at": None, "closed_at": None}
        with caplog.at_level(logging.ERROR):
            result = _pr_event_time(pr)
        assert result is None
        assert "99" in caplog.text
        assert "Expected timestamp missing" in caplog.text

    @pytest.mark.unit
    def test_does_not_return_now(self):
        pr = {"number": 1, "state": "merged", "merged_at": None, "closed_at": None, "updated_at": None}
        assert _pr_event_time(pr) is None


class TestIssueEventTime:
    @pytest.mark.unit
    def test_prefers_updated_at(self):
        result = _parse_event_time("2024-03-01T10:00:00Z", "2023-01-01T00:00:00Z")
        assert result == datetime(2024, 3, 1, 10, 0, 0, tzinfo=_UTC)

    @pytest.mark.unit
    def test_falls_back_to_created_at(self):
        result = _parse_event_time(None, "2023-05-15T08:00:00Z")
        assert result == datetime(2023, 5, 15, 8, 0, 0, tzinfo=_UTC)

    @pytest.mark.unit
    def test_returns_none_and_logs_error_when_both_absent(self, caplog):
        with caplog.at_level(logging.ERROR):
            result = _parse_event_time(None, None, issue_id="org/repo#42")
        assert result is None
        assert "org/repo#42" in caplog.text
        assert "Expected timestamp missing" in caplog.text

    @pytest.mark.unit
    def test_does_not_return_now(self):
        assert _parse_event_time(None, None) is None


class TestCommitEventTime:
    @pytest.mark.unit
    def test_parses_author_date(self):
        commit_data = {"sha": "abc123def456", "created_at": "2024-02-14T09:30:00Z"}
        result = _commit_event_time(commit_data)
        assert result == datetime(2024, 2, 14, 9, 30, 0, tzinfo=_UTC)

    @pytest.mark.unit
    def test_returns_none_and_logs_error_when_no_date(self, caplog):
        commit_data = {"sha": "deadbeef1234", "created_at": ""}
        with caplog.at_level(logging.ERROR):
            result = _commit_event_time(commit_data)
        assert result is None
        assert "deadbeef" in caplog.text
        assert "Expected timestamp missing" in caplog.text

    @pytest.mark.unit
    def test_does_not_return_now(self):
        assert _commit_event_time({}) is None


class TestRepoEventTime:
    @pytest.mark.unit
    def test_parses_created_at(self):
        repo_data = {"full_name": "org/repo", "created_at": "2020-06-01"}
        result = _repo_event_time(repo_data)
        assert result == datetime(2020, 6, 1, 0, 0, 0, tzinfo=_UTC)

    @pytest.mark.unit
    def test_returns_none_and_logs_error_when_absent(self, caplog):
        repo_data = {"full_name": "org/repo", "created_at": ""}
        with caplog.at_level(logging.ERROR):
            result = _repo_event_time(repo_data)
        assert result is None
        assert "org/repo" in caplog.text
        assert "Expected timestamp missing" in caplog.text

    @pytest.mark.unit
    def test_does_not_return_now(self):
        assert _repo_event_time({}) is None


class TestDatelessEntityEventTime:
    """The GitHub API supplies no timestamp for Team/Person — no ERROR log."""

    @pytest.mark.unit
    def test_team_event_time_is_none_without_error(self, caplog):
        with caplog.at_level(logging.ERROR):
            result = _team_event_time({})
        assert result is None
        assert "Expected timestamp missing" not in caplog.text

    @pytest.mark.unit
    def test_person_event_time_is_none_without_error(self, caplog):
        with caplog.at_level(logging.ERROR):
            result = _person_event_time({})
        assert result is None
        assert "Expected timestamp missing" not in caplog.text

    @pytest.mark.unit
    def test_map_commit_created_at_is_none_when_author_date_absent(self):
        """map_commit must not fall back to datetime.now() for a missing date."""
        commit = map_github.map_commit("repo", _FakeCommit(author_date=None), "owner")
        assert commit["created_at"] is None


class _FakeAuthor:
    def __init__(self, date):
        self.date = date


class _FakeCommitInner:
    def __init__(self, author_date):
        self.message = "msg"
        self.author = _FakeAuthor(author_date)


class _FakeCommit:
    def __init__(self, author_date):
        self.sha = "abc123def456"
        self.commit = _FakeCommitInner(author_date)
        self.stats = None
