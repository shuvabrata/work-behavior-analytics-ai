"""Resolved organization entities produced from a scenario."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date

from .identity import Identity
from .traits import TraitVector


@dataclass
class Division:
    id: str
    name: str
    focus: str
    vocabulary: str
    language: str


@dataclass
class Team:
    id: str
    name: str
    division_id: str
    size: int
    repository_names: list[str] = field(default_factory=list)
    manager_id: str | None = None
    project_key: str | None = None


@dataclass
class Person:  # pylint: disable=too-many-instance-attributes
    person_id: str
    full_name: str
    first_name: str
    last_name: str
    identity: Identity
    division_id: str
    team_id: str | None
    manager_id: str | None
    seniority: str
    traits: TraitVector
    is_bot: bool = False


@dataclass
class Repository:
    full_name: str
    name: str
    owner_team_id: str | None
    language: str
    is_shared: bool = False
    is_archived: bool = False


@dataclass
class Project:
    key: str
    name: str
    kind: str
    team_id: str | None = None
    division_id: str | None = None


@dataclass
class Space:
    key: str
    name: str
    kind: str
    team_id: str | None = None


@dataclass
class Sprint:
    id: str
    name: str
    project_key: str
    number: int
    start_day: int
    end_day: int


@dataclass
class Org:  # pylint: disable=too-many-instance-attributes
    scenario_id: str
    seed: int
    scale: float
    window_start: date
    window_end: date
    divisions: list[Division] = field(default_factory=list)
    teams: list[Team] = field(default_factory=list)
    people: list[Person] = field(default_factory=list)
    repositories: list[Repository] = field(default_factory=list)
    projects: list[Project] = field(default_factory=list)
    spaces: list[Space] = field(default_factory=list)
    sprints: list[Sprint] = field(default_factory=list)
