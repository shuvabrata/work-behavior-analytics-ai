"""Apply narrative-arc effects to the base behaviour model over the window."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date

from connectors.producers.simulator.scenario.schema import Effect, Narrative, Scenario


@dataclass
class NarrativeEngine:
    scenario: Scenario
    window_start: date
    selected: frozenset[str] | None = None
    disabled: bool = False

    def __post_init__(self) -> None:
        if self.selected is not None:
            known = {narrative.id for narrative in self.scenario.narratives}
            unknown = self.selected - known
            if unknown:
                raise ValueError(
                    f"unknown narrative arc(s): {', '.join(sorted(unknown))}"
                )

    def _month_index(self, day: date) -> int:
        start = self.window_start
        return (day.year - start.year) * 12 + day.month - start.month + 1

    def _is_active(self, narrative: Narrative, day: date) -> bool:
        if self.disabled:
            return False
        if self.selected is not None and narrative.id not in self.selected:
            return False
        month = self._month_index(day)
        return narrative.window.from_month <= month <= narrative.window.to_month

    def _active_effects(self, day: date) -> list[Effect]:
        return [
            effect
            for narrative in self.scenario.narratives
            if self._is_active(narrative, day)
            for effect in narrative.effects
        ]

    @staticmethod
    def _applies(effect: Effect, division_id: str | None, team_id: str | None) -> bool:
        if effect.target is None or effect.target == "organization":
            return True
        if effect.target == "division":
            return effect.id is not None and effect.id == division_id
        if effect.target == "team":
            return effect.id == team_id or (
                team_id is not None and team_id in effect.teams
            )
        return False

    def multiplier(
        self,
        metric: str,
        day: date,
        division_id: str | None = None,
        team_id: str | None = None,
    ) -> float:
        result = 1.0
        for effect in self._active_effects(day):
            if effect.metric != metric or effect.multiplier is None:
                continue
            if self._applies(effect, division_id, team_id):
                result *= effect.multiplier
        return result

    def volume_multiplier(self, day: date) -> float:
        return self.multiplier("volume", day)

    def commit_multiplier(self, day: date, division_id: str) -> float:
        return (
            self.multiplier("commit_rate", day, division_id=division_id)
            * self.volume_multiplier(day)
        )

    def cross_team_review_multiplier(self, day: date, division_id: str) -> float:
        return self.multiplier("cross_team_review_rate", day, division_id=division_id)

    def confluence_multiplier(self, day: date) -> float:
        return self.multiplier("confluence_activity", day) * self.volume_multiplier(day)

    def weekend_multiplier(self, day: date) -> float:
        return self.multiplier("weekend_factor", day) * self.volume_multiplier(day)

    def created_repositories(self) -> list[str]:
        if self.disabled:
            return []
        names: list[str] = []
        for narrative in self.scenario.narratives:
            if self.selected is not None and narrative.id not in self.selected:
                continue
            for effect in narrative.effects:
                names.extend(effect.create_repos)
        return names
