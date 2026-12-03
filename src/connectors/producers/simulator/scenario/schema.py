"""Pydantic models mirroring the scenario YAML file.

Every model forbids unknown keys so a typo in a scenario is an error rather
than a silently ignored setting. Every field has a default so a scenario can
be as small as an id plus a division list.
"""

from __future__ import annotations

from datetime import date

from pydantic import BaseModel, ConfigDict, Field

_DEFAULT_SENIORITY_MIX: dict[str, float] = {
    "Junior": 0.15,
    "Mid": 0.40,
    "Senior": 0.28,
    "Staff": 0.10,
    "Principal": 0.05,
}


class _StrictModel(BaseModel):
    model_config = ConfigDict(extra="forbid")


class Window(_StrictModel):
    months: int = Field(default=6, ge=1)
    start: date | None = None
    end: date | None = None


class ScenarioSpec(_StrictModel):
    id: str
    name: str = ""
    description: str = ""
    seed: int = 20260101
    scale: float = Field(default=1.0, gt=0)
    window: Window = Field(default_factory=Window)


class DivisionSpec(_StrictModel):
    id: str
    name: str
    focus: str = ""
    team_count: int = Field(default=1, ge=1)
    team_size: tuple[int, int] = (8, 15)
    repos_per_team: tuple[int, int] = (1, 3)
    vocabulary: str = "platform"
    language: str = "Python"


class ExplicitTeamSpec(_StrictModel):
    id: str
    division: str
    name: str
    size: int = Field(default=10, ge=1)
    repos: list[str] = Field(default_factory=list)


class SharedRepositorySpec(_StrictModel):
    full_name: str
    language: str = "Python"
    teams: list[str] = Field(default_factory=list)


class ProjectSpec(_StrictModel):
    key: str
    name: str
    kind: str = "cross_cutting"
    division_id: str | None = None


class SpaceSpec(_StrictModel):
    key: str
    name: str
    kind: str = "cross_cutting"


class Organization(_StrictModel):
    name: str = "ACME"
    email_domain: str = "acme.com"
    divisions: list[DivisionSpec] = Field(default_factory=list)
    teams: list[ExplicitTeamSpec] = Field(default_factory=list)
    shared_repositories: list[SharedRepositorySpec] = Field(default_factory=list)
    archived_repositories: list[SharedRepositorySpec] = Field(default_factory=list)
    projects: list[ProjectSpec] = Field(default_factory=list)
    spaces: list[SpaceSpec] = Field(default_factory=list)
    team_projects: bool = True
    team_space_rate: float = Field(default=1.0, ge=0.0, le=1.0)
    seniority_mix: dict[str, float] = Field(
        default_factory=lambda: dict(_DEFAULT_SENIORITY_MIX)
    )
    product_manager_ratio: float = Field(default=0.4, ge=0.0)
    epics_per_project: float = Field(default=6.0, ge=0.0)
    initiatives: int = Field(default=10, ge=0)


class BotAccount(_StrictModel):
    login: str
    full_name: str
    activity: str = ""


class Fragmentation(_StrictModel):
    login_email_mismatch_rate: float = Field(default=0.15, ge=0.0, le=1.0)
    personal_email_rate: float = Field(default=0.04, ge=0.0, le=1.0)
    personal_email_domains: list[str] = Field(
        default_factory=lambda: ["gmail.com", "outlook.com", "proton.me"]
    )
    renamed_login_rate: float = Field(default=0.02, ge=0.0, le=1.0)
    bot_accounts: list[BotAccount] = Field(default_factory=list)


class Identity(_StrictModel):
    fragmentation: Fragmentation = Field(default_factory=Fragmentation)


class TimezoneSpec(_StrictModel):
    id: str
    weight: float = Field(default=1.0, ge=0.0)
    work_profile: str = "standard"


class Holiday(_StrictModel):
    date: date
    regions: list[str] = Field(default_factory=list)
    name: str = ""


class Temporal(_StrictModel):
    timezones: list[TimezoneSpec] = Field(
        default_factory=lambda: [
            TimezoneSpec(id="UTC", weight=1.0, work_profile="standard")
        ]
    )
    weekend_factor: float = Field(default=0.07, ge=0.0, le=1.0)
    sprint_length_days: int = Field(default=14, ge=1)
    sprint_curve: tuple[float, float] = (0.6, 1.4)
    holidays: list[Holiday] = Field(default_factory=list)


class VocabularyDomain(_StrictModel):
    components: list[str] = Field(default_factory=list)
    actions: list[str] = Field(default_factory=list)
    problems: list[str] = Field(default_factory=list)
    commit_templates: list[str] = Field(default_factory=list)
    pr_templates: list[str] = Field(default_factory=list)
    page_templates: list[str] = Field(default_factory=list)


class Vocabulary(_StrictModel):
    domains: dict[str, VocabularyDomain] = Field(default_factory=dict)


class NarrativeWindow(_StrictModel):
    from_month: float = Field(default=1.0, ge=0.0)
    to_month: float = Field(default=6.0, ge=0.0)
    hours: int | None = Field(default=None, ge=0)


class Effect(_StrictModel):
    target: str | None = None
    id: str | None = None
    metric: str | None = None
    multiplier: float | None = None
    add_headcount: int | None = None
    create_repos: list[str] = Field(default_factory=list)
    teams: list[str] = Field(default_factory=list)
    from_division: str | None = None
    to_division: str | None = None
    regions: list[str] = Field(default_factory=list)


class Narrative(_StrictModel):
    id: str
    name: str = ""
    window: NarrativeWindow = Field(default_factory=NarrativeWindow)
    effects: list[Effect] = Field(default_factory=list)


class Volume(_StrictModel):
    commits_per_engineer_day: float = Field(default=2.3, ge=0.0)
    prs_per_engineer_day: float = Field(default=0.40, ge=0.0)
    issues_per_engineer_day: float = Field(default=0.46, ge=0.0)
    pages_per_engineer_day: float = Field(default=0.15, ge=0.0)
    files_per_repo: tuple[int, int] = (100, 500)
    file_churn_zipf_exponent: float = Field(default=1.1, gt=1.0)
    files_touched_ratio: float = Field(default=0.55, ge=0.0, le=1.0)
    github_issue_share: float = Field(default=0.08, ge=0.0, le=1.0)
    blogposts_per_page: float = Field(default=0.02, ge=0.0)


class Scenario(_StrictModel):
    scenario: ScenarioSpec
    organization: Organization = Field(default_factory=Organization)
    identity: Identity = Field(default_factory=Identity)
    temporal: Temporal = Field(default_factory=Temporal)
    vocabulary: Vocabulary = Field(default_factory=Vocabulary)
    narratives: list[Narrative] = Field(default_factory=list)
    volume: Volume = Field(default_factory=Volume)
