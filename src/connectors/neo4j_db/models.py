"""Neo4j Models and Utilities for Project Graph Provides dataclasses for all
layers and utility functions for merging into Neo4j."""

from __future__ import annotations

import re
from collections import defaultdict
from dataclasses import dataclass, asdict, field
from datetime import datetime, timezone
from typing import Optional, List, Dict, Any
from neo4j import Session

from connectors.neo4j_db.node_base import GraphNode
from common.logger import logger


def _has_value(props: Dict[str, Any], key: str) -> bool:
    """Return True when a property exists and is meaningfully populated."""
    if key not in props:
        return False
    value = props.get(key)
    if value is None:
        return False
    if value == "":
        return False
    if value == []:
        return False
    return True


def _execute(session: Session, query: str, **params: Any) -> None:
    """Run a write query and consume its result so write errors surface here.

    An unconsumed auto-commit result defers a server error to ``Session.close()``,
    which logs and discards it — the caller then acks as if the write succeeded.
    """
    session.run(query, **params).consume()


def _ordered_timestamp_bounds(values: list[Any]) -> tuple[Optional[str], Optional[str]]:
    """Return the earliest and latest of *values* as ISO strings.

    Compared as parsed instants: ISO-8601 text only sorts chronologically when
    every value shares one UTC offset. Unparseable values are dropped with a
    warning, because the result feeds Cypher's ``datetime($x)``, which raises on
    text it cannot parse.
    """
    parsed_values: list[tuple[datetime, str]] = []
    for value in values:
        text = str(value).strip()
        if not text:
            continue
        try:
            parsed = datetime.fromisoformat(text)
        except ValueError:
            logger.warning(f"Dropping unparseable interaction timestamp {value!r}")
            continue
        if parsed.tzinfo is None:
            parsed = parsed.replace(tzinfo=timezone.utc)
        parsed_values.append((parsed, text))

    if not parsed_values:
        return None, None

    return min(parsed_values)[1], max(parsed_values)[1]


# ============================================================================
# LAYER 1: People & Teams
# ============================================================================

@dataclass
class Person(GraphNode):
    """Person node in the organizational graph."""

    id: str
    name: Optional[str] = None
    email: Optional[str] = None
    title: Optional[str] = None
    role: Optional[str] = None
    seniority: Optional[str] = None
    is_manager: Optional[bool] = None
    hire_date: Optional[str] = None
    url: Optional[str] = None

    def to_neo4j_properties(self) -> Dict[str, Any]:
        props = asdict(self)
        self._inject_computed_properties(props)
        return props

    def print_cli(self) -> None:
        """Print the Person object in an easy-to-read CLI format."""
        print(f"\n{'='*60}")
        print(f"PERSON: {self.name}")
        print(f"{'='*60}")
        print(f"  ID:         {self.id}")
        print(f"  Email:      {self.email}")
        print(f"  Title:      {self.title}")
        print(f"  Role:       {self.role}")
        print(f"  Seniority:  {self.seniority}")
        print(f"  Hire Date:  {self.hire_date}")
        print(f"  Is Manager: {self.is_manager}")
        if self.url:
            print(f"  URL:        {self.url}")
        print(f"{'='*60}\n")


@dataclass
class Team(GraphNode):
    """Team node in the organizational graph."""

    id: str
    name: Optional[str] = None
    target_size: Optional[int] = None
    source: Optional[str] = None
    created_at: Optional[str] = None
    url: Optional[str] = None

    def to_neo4j_properties(self) -> Dict[str, Any]:
        props = asdict(self)
        self._inject_computed_properties(props)
        return props

    def print_cli(self) -> None:
        """Print the Team object in an easy-to-read CLI format."""
        print(f"\n{'='*60}")
        print(f"TEAM: {self.name}")
        print(f"{'='*60}")
        print(f"  ID:          {self.id}")
        print(f"  Target Size: {self.target_size}")
        print(f"  Created At:  {self.created_at}")
        if self.url:
            print(f"  URL:         {self.url}")
        print(f"{'='*60}\n")


@dataclass
class IdentityMapping(GraphNode):
    """Identity mapping node linking external provider identities to Person.

    This represents an external identity (GitHub, Jira, etc.) that maps to a Person.
    Multiple IdentityMapping nodes can point to the same Person via MAPS_TO relationships.

    Note: The 'person_id' field is NOT part of this dataclass. In batch loading scenarios
    where JSON includes person_id, that field should be extracted separately and used to
    create the MAPS_TO relationship.

    Example:
        identity = IdentityMapping(
            id="identity_github_alice",
            provider="GitHub",
            username="alicej",
            email="alice@company.com",
            last_updated_at="2026-02-04T10:30:00Z"
        )

        rel = Relationship(
            type="MAPS_TO",
            from_id=identity.id,
            to_id="person_alice",  # This is the person_id
            from_type="IdentityMapping",
            to_type="Person"
        )

        merge_identity_mapping(session, identity, relationships=[rel])
    """
    id: str
    provider: str
    username: str
    email: Optional[str] = None
    last_updated_at: Optional[str] = None
    url: str = ""

    def display_name(self) -> str:
        """Use username as the display name for identity mappings."""
        return self.username or self.id

    def to_neo4j_properties(self) -> Dict[str, Any]:
        props = asdict(self)
        self._inject_computed_properties(props)
        return props

    def print_cli(self) -> None:
        """Print the IdentityMapping object in an easy-to-read CLI format."""
        print(f"\n{'='*60}")
        print(f"IDENTITY MAPPING: {self.username}@{self.provider}")
        print(f"{'='*60}")
        print(f"  ID:       {self.id}")
        print(f"  Provider: {self.provider}")
        print(f"  Username: {self.username}")
        print(f"  Email:    {self.email}")
        print(f"{'='*60}\n")


# ============================================================================
# LAYER 2: Jira Initiatives
# ============================================================================

@dataclass
class Project(GraphNode):
    """Project node representing a Jira project."""

    id: str
    key: str
    name: str
    status: Optional[str] = None
    project_type: Optional[str] = None  # e.g., "software", "business"
    url: Optional[str] = None  # URL to view the project in Jira

    def to_neo4j_properties(self) -> Dict[str, Any]:
        props = asdict(self)
        # Remove None values for cleaner storage
        props = {k: v for k, v in props.items() if v is not None}
        self._inject_computed_properties(props)
        return props

    def print_cli(self) -> None:
        """Print the Project object in an easy-to-read CLI format."""
        print(f"\n{'='*60}")
        print(f"PROJECT: {self.name}")
        print(f"{'='*60}")
        print(f"  ID:          {self.id}")
        print(f"  Key:         {self.key}")
        if self.status:
            print(f"  Status:      {self.status}")
        if self.project_type:
            print(f"  Type:        {self.project_type}")
        print(f"{'='*60}\n")


@dataclass
class JiraIssueBase(GraphNode):
    """Base dataclass for all Jira issue types (Initiative, Epic, Story, Bug,
    etc).

    Contains common fields that all Jira issues share. Specific issue types can extend this.

    Note: User relationship fields like 'assignee', 'reporter' are NOT part of this dataclass.
    They should be extracted separately and used to create relationships to Person nodes.
    """

    id: str
    key: str
    summary: str
    priority: str
    status: str
    created_at: Optional[str]              # ISO format string (YYYY-MM-DD)
    updated_at: Optional[str] = None      # ISO format string (YYYY-MM-DD)
    # ISO format string (YYYY-MM-DD), can be None
    duedate: Optional[str] = None
    project_id: Optional[str] = None  # Project ID for PART_OF relationship
    labels: Optional[List[str]] = field(default_factory=list)
    components: Optional[List[str]] = field(default_factory=list)
    url: Optional[str] = None  # URL to view the issue in Jira

    def to_neo4j_properties(self) -> Dict[str, Any]:
        """Convert to Neo4j properties."""
        props = asdict(self)
        # Remove None values and empty lists for cleaner storage
        props = {k: v for k, v in props.items() if v is not None and v != []}
        self._inject_computed_properties(props)
        return props

    def print_cli(self) -> None:
        """Print the Jira issue in an easy-to-read CLI format."""
        issue_type = self.__class__.__name__
        print(f"\n{'='*60}")
        print(f"{issue_type.upper()}: {self.summary}")
        print(f"{'='*60}")
        print(f"  ID:         {self.id}")
        print(f"  Key:        {self.key}")
        print(f"  Priority:   {self.priority}")
        print(f"  Status:     {self.status}")
        print(f"  Created:    {self.created_at}")
        print(f"  Updated:    {self.updated_at}")
        if self.duedate:
            print(f"  Due Date:   {self.duedate}")
        if self.labels:
            print(f"  Labels:     {', '.join(self.labels)}")
        if self.components:
            print(f"  Components: {', '.join(self.components)}")
        print(f"{'='*60}\n")


@dataclass
class Initiative(JiraIssueBase):
    """Initiative node representing a high-level Jira work item.

    Extends JiraIssueBase with all common Jira fields.

    Note: The 'assignee' and 'reporter' user objects are NOT part of this dataclass.
    They should be extracted and used to create ASSIGNED_TO and REPORTED_BY
    relationships directly to Person nodes.

    Example:
        initiative = Initiative(
            id="initiative_init_1",
            key="INIT-1",
            summary="Platform Modernization",
            priority="High",
            status="In Progress",
            created_at="2025-12-01",
            updated_at="2026-01-15",
            duedate="2026-06-30",
            project_id="project_eng_2026",
            labels=["platform", "kubernetes"],
            components=["Infrastructure"]
        )

        # Relationships point directly to Person nodes
        assignee_rel = Relationship(
            type="ASSIGNED_TO",
            from_id=initiative.id,
            to_id="person_jira_abc123",  # Person node ID
            from_type="Initiative",
            to_type="Person"
        )
    """


@dataclass
class Epic(GraphNode):
    """Epic node representing a Jira Epic.

    Note: The 'assignee_id', 'team_id', and 'initiative_id' fields are NOT part of this dataclass.
    They should be extracted from JSON and used to create relationships:
    - ASSIGNED_TO (undirected) - Person
    - TEAM (undirected) - Team
    - PART_OF -> Initiative

    Example:
        epic = Epic(
            id="epic_plat_1",
            key="PLAT-1",
            summary="Migrate to Kubernetes",
            ...
        )

        # Relationships point directly to Person, Team, and Initiative nodes
        assignee_rel = Relationship(
            type="ASSIGNED_TO",
            from_id=epic.id,
            to_id="person_alice",
            from_type="Epic",
            to_type="Person"
        )
    """
    id: str
    key: str
    summary: str
    priority: str
    status: str
    start_date: Optional[str]   # ISO format string (YYYY-MM-DD)
    due_date: Optional[str]     # ISO format string (YYYY-MM-DD)
    created_at: Optional[str] = None   # ISO format string (YYYY-MM-DD)
    updated_at: Optional[str] = None  # ISO format string (YYYY-MM-DD)
    url: Optional[str] = None

    def to_neo4j_properties(self) -> Dict[str, Any]:
        """Convert to Neo4j properties."""
        props = asdict(self)
        self._inject_computed_properties(props)
        return props

    def print_cli(self) -> None:
        """Print the Epic object in an easy-to-read CLI format."""
        print(f"\n{'='*60}")
        print(f"EPIC: {self.summary}")
        print(f"{'='*60}")
        print(f"  ID:          {self.id}")
        print(f"  Key:         {self.key}")
        print(f"  Priority:    {self.priority}")
        print(f"  Status:      {self.status}")
        print(f"  Start Date:  {self.start_date}")
        print(f"  Due Date:    {self.due_date}")
        print(f"  Created At:  {self.created_at}")
        if self.url:
            print(f"  URL:         {self.url}")
        print(f"{'='*60}\n")


@dataclass
class Issue(GraphNode):
    """Issue node representing a Jira work item (Story, Bug, or Task).

    Note: The 'epic_id', 'assignee_id', 'reporter_id', and 'related_story_id' fields
    are NOT part of this dataclass. They should be extracted from JSON and used to
    create relationships:
    - PART_OF -> Epic
    - ASSIGNED_TO (undirected) - Person
    - REPORTED_BY (undirected) - Person
    - RELATES_TO (undirected) - Issue (for bugs related to stories)

    Example:
        issue = Issue(
            id="issue_plat_1",
            key="PLAT-1",
            type="Story",
            summary="Implement Kubernetes deployment",
            ...
        )

        # Relationships point directly to Epic, Person nodes
        epic_rel = Relationship(
            type="PART_OF",
            from_id=issue.id,
            to_id="epic_plat_1",
            from_type="Issue",
            to_type="Epic"
        )
    """
    id: str
    key: str
    type: str         # "Story", "Bug", or "Task"
    summary: str
    priority: str
    status: str
    story_points: int
    created_at: Optional[str] = None   # ISO format datetime string
    source: str = 'jira'  # Source system: 'jira' or 'github'
    updated_at: Optional[str] = None  # ISO format datetime string
    url: Optional[str] = None

    def to_neo4j_properties(self) -> Dict[str, Any]:
        """Convert to Neo4j properties."""
        props = asdict(self)
        self._inject_computed_properties(props)
        return props

    def print_cli(self) -> None:
        """Print the Issue object in an easy-to-read CLI format."""
        print(f"\n{'='*60}")
        print(f"ISSUE [{self.type}]: {self.summary}")
        print(f"{'='*60}")
        print(f"  ID:            {self.id}")
        print(f"  Key:           {self.key}")
        print(f"  Priority:      {self.priority}")
        print(f"  Status:        {self.status}")
        print(f"  Story Points:  {self.story_points}")
        print(f"  Created At:    {self.created_at}")
        if self.url:
            print(f"  URL:           {self.url}")
        print(f"{'='*60}\n")


@dataclass
class Sprint(GraphNode):
    """Sprint node representing a time-boxed iteration.

    Example:
        sprint = Sprint(
            id="sprint_1",
            name="Sprint 1",
            goal="Platform infrastructure foundations",
            start_date="2025-12-09",
            end_date="2025-12-20",
            status="Completed"
        )
    """
    id: str
    name: str
    goal: str
    start_date: Optional[str]   # ISO format string (YYYY-MM-DD)
    end_date: Optional[str]     # ISO format string (YYYY-MM-DD)
    status: str
    url: Optional[str] = None

    def to_neo4j_properties(self) -> Dict[str, Any]:
        """Convert to Neo4j properties."""
        props = asdict(self)
        self._inject_computed_properties(props)
        return props

    def print_cli(self) -> None:
        """Print the Sprint object in an easy-to-read CLI format."""
        print(f"\n{'='*60}")
        print(f"SPRINT: {self.name}")
        print(f"{'='*60}")
        print(f"  ID:         {self.id}")
        print(f"  Goal:       {self.goal[:50]}..." if len(
            self.goal) > 50 else f"  Goal:       {self.goal}")
        print(f"  Start Date: {self.start_date}")
        print(f"  End Date:   {self.end_date}")
        print(f"  Status:     {self.status}")
        if self.url:
            print(f"  URL:        {self.url}")
        print(f"{'='*60}\n")


@dataclass
class Repository(GraphNode):
    """Repository node representing a Git repository.

    Note: Relationships (COLLABORATOR from Team/Person) are handled separately
    and may include properties like permission, granted_at, role.

    Example:
        repository = Repository(
            id="repo_api_gateway",
            name="company/gateway",
            url="https://github.com/company/gateway",
            language="Python",
            is_private=True,
            topics=["api", "gateway", "python"],
            created_at="2023-11-10",
        )

        # COLLABORATOR relationships with properties
        collab_rel = Relationship(
            type="COLLABORATOR",
            from_id="team_api_team",
            to_id=repository.id,
            from_type="Team",
            to_type="Repository",
            properties={"permission": "WRITE", "granted_at": "2023-11-10"}
        )
    """
    id: str
    name: str
    url: str
    language: str
    is_private: bool
    topics: List[str]      # List of topic strings
    created_at: Optional[str] = None  # ISO format string (YYYY-MM-DD)

    def to_neo4j_properties(self) -> Dict[str, Any]:
        """Convert to Neo4j properties."""
        props = asdict(self)
        self._inject_computed_properties(props)
        return props

    def print_cli(self) -> None:
        """Print the Repository object in an easy-to-read CLI format."""
        print(f"\n{'='*60}")
        print(f"REPOSITORY: {self.name}")
        print(f"{'='*60}")
        print(f"  ID:          {self.id}")
        print(f"  URL:         {self.url}")
        print(f"  Language:    {self.language}")
        print(f"  Is Private:  {self.is_private}")
        print(
            f"  Topics:      {', '.join(self.topics) if self.topics else 'None'}")
        print(f"  Created At:  {self.created_at}")
        print(f"{'='*60}\n")


@dataclass
class Commit(GraphNode):
    """Commit node representing a Git commit.

    Example:
        commit = Commit(
            id="commit_1",
            sha="a1b2c3d4e5f6789...",
            message="[PROJ-123] Fix authentication bug",
            created_at="2026-01-15T14:30:00",
            additions=45,
            deletions=12,
            files_changed=3
        )

        # Relationships
        part_of_rel = Relationship(
            type="PART_OF",
            from_id=commit.id,
            to_id="branch_main_repo_api",
            from_type="Commit",
            to_type="Branch"
        )

        created_by_rel = Relationship(
            type="CREATED_BY",
            from_id=commit.id,
            to_id="person_alice",
            from_type="Commit",
            to_type="Person"
        )

        modifies_rel = Relationship(
            type="MODIFIES",
            from_id=commit.id,
            to_id="file_42",
            from_type="Commit",
            to_type="File",
            properties={"additions": 25, "deletions": 8}
        )
    """
    id: str
    sha: str
    message: str
    created_at: Optional[str]  # ISO format datetime string
    additions: int
    deletions: int
    files_changed: int
    url: Optional[str] = None  # GitHub URL to view commit in browser

    def _calc_last_updated_at(self) -> Optional[str]:
        """Commits are immutable — use created_at as the last meaningful update."""
        return self.created_at

    def to_neo4j_properties(self) -> Dict[str, Any]:
        """Convert to Neo4j properties."""
        props = asdict(self)
        self._inject_computed_properties(props)
        return props

    def print_cli(self) -> None:
        """Print the Commit object in an easy-to-read CLI format."""
        print(f"\n{'='*60}")
        print(f"COMMIT: {self.message[:40]}..." if len(
            self.message) > 40 else f"COMMIT: {self.message}")
        print(f"{'='*60}")
        print(f"  ID:            {self.id}")
        print(f"  SHA:           {self.sha[:10]}..." if len(
            self.sha) > 10 else f"  SHA:           {self.sha}")
        print(f"  Created At:    {self.created_at}")
        print(f"  Additions:     {self.additions}")
        print(f"  Deletions:     {self.deletions}")
        print(f"  Files Changed: {self.files_changed}")
        print(f"{'='*60}\n")


@dataclass
class File(GraphNode):
    """File node representing a file in a repository.

    ``id`` holds the WBA canonical key: ``github::File::{repo_name}::{path}``.
    All metadata fields are Optional because they are derived at producer time
    and may not be present on every signal.

    Example::

        file = File(
            id="github::File::my-repo::src/services/UserService.ts",
            path="src/services/UserService.ts",
            repo_name="my-repo",
            name="UserService.ts",
            extension=".ts",
            language="TypeScript",
            is_test=False,
            last_updated_at="2025-10-11T09:00:00",
            url="https://github.com/owner/my-repo/blob/main/src/services/UserService.ts",
        )
    """
    id: str
    path: str
    repo_name: str
    name: Optional[str] = None
    extension: Optional[str] = None
    language: Optional[str] = None
    is_test: Optional[bool] = None
    last_updated_at: Optional[str] = None
    url: Optional[str] = None

    def display_name(self) -> str:
        """Use path as the display name for files."""
        return self.path

    def to_neo4j_properties(self) -> Dict[str, Any]:
        """Convert to Neo4j properties, excluding None values."""
        props = {k: v for k, v in asdict(self).items() if v is not None}
        self._inject_computed_properties(props)
        return props

    def print_cli(self) -> None:
        """Print the File object in an easy-to-read CLI format."""
        print(f"\n{'='*60}")
        print(f"FILE: {self.name or self.path}")
        print(f"{'='*60}")
        print(f"  ID:              {self.id}")
        print(f"  Path:            {self.path}")
        print(f"  Repo:            {self.repo_name}")
        print(f"  Extension:       {self.extension}")
        print(f"  Language:        {self.language}")
        print(f"  Is Test:         {self.is_test}")
        print(f"  Last Updated At: {self.last_updated_at}")
        print(f"{'='*60}\n")


@dataclass
class PullRequest(GraphNode):
    """PullRequest node representing a GitHub/GitLab pull/merge request.

    Example:
        pr = PullRequest(
            id="pr_repo_1",
            number=42,
            title="feat: Add authentication",
            state="merged",
            created_at="2026-01-10T14:30:00",
            updated_at="2026-01-15T16:20:00",
            merged_at="2026-01-15T16:20:00",
            closed_at="2026-01-15T16:20:00",
            commits_count=5,
            additions=250,
            deletions=30,
            changed_files=8,
            comments=3,
            review_comments=12,
            head_branch_name="feature/oauth",
            base_branch_name="main",
            labels=["enhancement", "security"],
            mergeable_state="clean",
            url="https://github.com/owner/repo/pull/42"
        )

        # Relationships
        created_by_rel = Relationship(
            type="CREATED_BY",
            from_id=pr.id,
            to_id="person_alice",
            from_type="PullRequest",
            to_type="Person"
        )

        reviewed_by_rel = Relationship(
            type="REVIEWED_BY",
            from_id=pr.id,
            to_id="person_bob",
            from_type="PullRequest",
            to_type="Person",
            properties={"state": "APPROVED"}
        )
    """
    id: str
    number: int
    title: str
    state: str  # "open", "merged", "closed"
    created_at: Optional[str]
    updated_at: Optional[str]
    merged_at: Optional[str]  # Nullable - only for merged PRs
    closed_at: Optional[str]  # Nullable - for merged or closed PRs
    commits_count: int
    additions: int
    deletions: int
    changed_files: int
    comments: int
    review_comments: int
    head_branch_name: str
    base_branch_name: str
    labels: List[str]   # List of label strings
    mergeable_state: str
    url: Optional[str] = None  # GitHub URL to view PR in browser

    def on_hover_name(self) -> str:
        """Rich tooltip: PR number + title."""
        return f"PR #{self.number}: {self.title}"

    def to_neo4j_properties(self) -> Dict[str, Any]:
        """Convert to Neo4j properties."""
        props = asdict(self)
        self._inject_computed_properties(props)
        return props

    def print_cli(self) -> None:
        """Print the PullRequest object in an easy-to-read CLI format."""
        print(f"\n{'='*60}")
        print(f"PULL REQUEST #{self.number}: {self.title}")
        print(f"{'='*60}")
        print(f"  ID:               {self.id}")
        print(f"  State:            {self.state}")
        print(f"  Created At:       {self.created_at}")
        print(f"  Updated At:       {self.updated_at}")
        print(f"  Merged At:        {self.merged_at or 'N/A'}")
        print(f"  Closed At:        {self.closed_at or 'N/A'}")
        print(
            f"  Branches:         {self.head_branch_name} → {self.base_branch_name}")
        print(f"  Commits:          {self.commits_count}")
        print(
            f"  Changes:          +{self.additions} -{self.deletions} ({self.changed_files} files)")
        print(
            f"  Comments:         {self.comments} ({self.review_comments} in review)")
        print(
            f"  Labels:           {', '.join(self.labels) if self.labels else 'None'}")
        print(f"  Mergeable State:  {self.mergeable_state}")
        print(f"{'='*60}\n")
# ============================================================================
# LAYER 9: Confluence
# ============================================================================

@dataclass
class Space(GraphNode):
    """Space node representing a Confluence Space."""

    id: str
    key: str
    name: str
    type: Optional[str] = None
    url: Optional[str] = None
    def to_neo4j_properties(self) -> Dict[str, Any]:
        """Convert to Neo4j properties."""
        props = {k: v for k, v in asdict(self).items() if v is not None}
        self._inject_computed_properties(props)
        return props

    def print_cli(self) -> None:
        """Print the Space object in an easy-to-read CLI format."""
        print(f"\n{'='*60}")
        print(f"SPACE: {self.name}")
        print(f"{'='*60}")
        print(f"  ID:          {self.id}")
        print(f"  Key:         {self.key}")
        print(f"  Type:        {self.type}")
        print(f"  URL:         {self.url}")
        print(f"{'='*60}\n")
@dataclass
class Page(GraphNode):
    """Page node representing a Confluence Page."""

    id: str
    title: str
    created_at: Optional[str] = None
    last_updated_at: Optional[str] = None
    url: Optional[str] = None
    version: Optional[int] = None
    status: Optional[str] = None

    def to_neo4j_properties(self) -> Dict[str, Any]:
        """Convert to Neo4j properties."""
        props = {k: v for k, v in asdict(self).items() if v is not None}
        self._inject_computed_properties(props)
        return props

    def print_cli(self) -> None:
        """Print the Page object in an easy-to-read CLI format."""
        print(f"\n{'='*60}")
        print(f"PAGE: {self.title}")
        print(f"{'='*60}")
        print(f"  ID:              {self.id}")
        print(f"  Created At:      {self.created_at}")
        print(f"  Last Updated At: {self.last_updated_at}")
        print(f"  Version:         {self.version}")
        print(f"  Status:          {self.status}")
        print(f"{'='*60}\n")
@dataclass
class Blogpost(GraphNode):
    """Blogpost node representing a Confluence Blogpost."""

    id: str
    title: str
    created_at: Optional[str] = None
    last_updated_at: Optional[str] = None
    url: Optional[str] = None
    version: Optional[int] = None
    status: Optional[str] = None

    def to_neo4j_properties(self) -> Dict[str, Any]:
        """Convert to Neo4j properties."""
        props = {k: v for k, v in asdict(self).items() if v is not None}
        self._inject_computed_properties(props)
        return props

    def print_cli(self) -> None:
        """Print the Blogpost object in an easy-to-read CLI format."""
        print(f"\n{'='*60}")
        print(f"BLOGPOST: {self.title}")
        print(f"{'='*60}")
        print(f"  ID:              {self.id}")
        print(f"  Created At:      {self.created_at}")
        print(f"  Last Updated At: {self.last_updated_at}")
        print(f"{'='*60}\n")
# ============================================================================
# RELATIONSHIP DATACLASS
# ============================================================================

@dataclass
class Relationship:
    """Represents a relationship between two nodes."""

    type: str
    from_id: str
    to_id: str
    from_type: str
    to_type: str
    properties: Dict[str, Any] = field(default_factory=dict)
    _display_in_graph: bool = field(default=True)

    def print_cli(self) -> None:
        """Print the Relationship object in an easy-to-read CLI format."""
        print(f"\n{'='*60}")
        print(f"RELATIONSHIP: {self.type}")
        print(f"{'='*60}")
        print(f"  From: ({self.from_type}) {self.from_id}")
        print(f"  To:   ({self.to_type}) {self.to_id}")
        if self.properties:
            print("  Properties:")
            for key, value in self.properties.items():
                print(f"    - {key}: {value}")
        print(f"{'='*60}\n")


# ============================================================================
# RELATIONSHIP DIRECTIONALITY
# ============================================================================

# Relationships that should store a single edge and be queried as undirected.
UNDIRECTED_RELATIONSHIPS = {
    # Layer 1
    "MEMBER_OF",        # Person ↔ Team
    "MAPS_TO",          # IdentityMapping ↔ Person

    # Layer 2
    "ASSIGNED_TO",      # Initiative ↔ Person
    "REPORTED_BY",      # Initiative ↔ Person

    # Layer 3
    "TEAM",             # Epic ↔ Team

    # Layer 4
    "RELATES_TO",       # Issue ↔ Issue (symmetric)

    # Layer 5
    "COLLABORATOR",     # Team/Person ↔ Repository

    # Layer 6

    # Layer 7
    # (Commits now use CREATED_BY, which is directional — see DIRECTIONAL_RELATIONSHIPS)
}

# Directional relationships that should create explicit reverse edges.
DIRECTIONAL_RELATIONSHIPS = {
    # Layer 1
    # Person → Person (reports to) / Person → Person (manages)
    "REPORTS_TO": "MANAGES",
    # Person → Team (manages) / Team → Person (managed by)
    "MANAGES": "MANAGED_BY",

    # Layer 2
    "PART_OF": "CONTAINS",          # Initiative → Project / Project → Initiative

    # Layer 4
    "IN_SPRINT": "CONTAINS",        # Issue → Sprint / Sprint → Issue
    # Issue → Issue (blocks) / Issue → Issue (blocked by)
    "BLOCKS": "BLOCKED_BY",
    # Issue → Issue (depends on) / Issue → Issue (dependency of)
    "DEPENDS_ON": "DEPENDENCY_OF",

    # Layer 7
    # Commit → File (modifies) / File → Commit (modified by) - with properties
    "MODIFIES": "MODIFIED_BY",
    # Commit → Issue (references) / Issue → Commit (referenced by)
    "REFERENCES": "REFERENCED_BY",

    # Layer 8
    # PullRequest → Commit (includes) / Commit → PullRequest (included in)
    "INCLUDES": "INCLUDED_IN",
    # PullRequest → Branch (targets) / Branch → PullRequest (targeted by)
    "TARGETS": "TARGETED_BY",
    # PullRequest → Person (created by) / Person → PullRequest (created)
    "CREATED_BY": "CREATED",
    # PullRequest → Person (reviewed by) / Person → PullRequest (reviewed) - with state property
    "REVIEWED_BY": "REVIEWED",
    # PullRequest → Person / Person → PullRequest
    "REQUESTED_REVIEWER": "REVIEW_REQUESTED_BY",
    # PullRequest → Person (merged by) / Person → PullRequest (merged)
    "MERGED_BY": "MERGED",

    # Layer 9 (Confluence)
    # Page → Page (child of) / Page → Page (parent of)
    "CHILD_OF": "PARENT_OF",
    # Page → Space (in space) / Space → Page (contains)
    "IN_SPACE": "CONTAINS",
    # Content → Person (mentions) / Person → Content (mentioned in)
    "MENTIONS": "MENTIONED_IN",
    # Person → Content (modified) / Content → Person (modified by)
    "MODIFIED": "MODIFIED_BY",

    # Cross-Platform Interactions
    # Person → Page/PR (commented on) / Page/PR → Person (commented by)
    "COMMENTED_ON": "COMMENTED_BY",
    # Person → Page/PR (reacted to) / Page/PR → Person (reacted by)
    "REACTED_TO": "REACTED_BY",
}





# ============================================================================
# LAYER 1 MERGE FUNCTIONS
# ============================================================================

def _is_account_id_stub(name: Optional[str]) -> bool:
    """Return True when ``name`` is a raw Atlassian account id, not a human name.

    Some producers emit minimal Person "stub" signals for users they can only
    identify by account_id (no display name or email is available). Those stubs
    carry ``name`` equal to the account id (e.g. ``712020:cc7f7515-...``).  This
    helper recognises that account-id shape so callers can avoid treating a raw
    id as a real display name.

    A ``None``/empty value is also treated as a stub, since it must never
    overwrite an existing name.
    """
    if not name:
        return True
    name = name.strip()
    if not name:
        return True
    # Atlassian account ids look like "<digits>:<uuid-ish>", e.g. "712020:cc7f....".
    # A person's real display name never matches this pattern.
    return bool(re.match(r"^\d+:[\w-]{8,}$", name))


def merge_person(session: Session, person: Person, relationships: Optional[List[Relationship]] = None) -> None:
    """Merge a Person node into Neo4j.

    Args:
        session: Neo4j session
        person: Person dataclass instance
        relationships: Optional list of relationships to create
    """
    props = person.to_neo4j_properties()

    # MERGE the Person node
    # Build SET clause dynamically for optional fields (additive updates only)
    set_clauses = []
    # name_is_stub means the incoming ``name`` is a raw account id (or empty).
    #
    # - ``p.name`` is NEVER written to a stub value: it stays the authoritative
    #   "real name" slot, so a stub (mention-only user, no profile) cannot
    #   clobber a previously-resolved real name. A later richer signal can still
    #   upgrade it.
    # - ``p._display_name`` / ``p._on_hover_name`` are FILLED even for stubs so
    #   no Person node is ever left with a blank display label. ``_display_name``
    #   is pre-computed by ``Person.display_name()``, which for a stub falls back
    #   to the node ``id`` (itself the raw account id, e.g.
    #   ``jira::Person::712020:...`` -> ``712020:...``). They use coalesce-style
    #   guards below so a populated display name is never overwritten by a
    #   stub-shaped value, while real names (non-stub) may still upgrade it.
    name_is_stub = _is_account_id_stub(props.get('name'))
    if _has_value(props, 'name') and not name_is_stub:
        set_clauses.append("p.name = $name")
    if _has_value(props, 'title'):
        set_clauses.append("p.title = $title")
    if _has_value(props, 'role'):
        set_clauses.append("p.role = $role")
    if _has_value(props, 'seniority'):
        set_clauses.append("p.seniority = $seniority")
    if _has_value(props, 'is_manager'):
        set_clauses.append("p.is_manager = $is_manager")

    # Email can be NULL (for users without email) - UNIQUE constraint allows multiple NULLs
    if _has_value(props, 'email'):
        set_clauses.append("p.email = $email")

    # Only set hire_date if not empty
    if _has_value(props, 'hire_date'):
        set_clauses.append("p.hire_date = date($hire_date)")
    if _has_value(props, 'url'):
        set_clauses.append("p.url = $url")

    # Computed display/time properties. When the incoming name is a stub, use
    # confluence-style merged display props so existing values win (fill-only);
    # when it is a real name, a richer signal may upgrade the display name.
    if _has_value(props, '_display_name') and not name_is_stub:
        set_clauses.append("p._display_name = $_display_name")
    elif _has_value(props, '_display_name') and name_is_stub:
        set_clauses.append(
            "p._display_name = coalesce(p._display_name, $_display_name)")
    if _has_value(props, '_on_hover_name') and not name_is_stub:
        set_clauses.append("p._on_hover_name = $_on_hover_name")
    elif _has_value(props, '_on_hover_name') and name_is_stub:
        set_clauses.append(
            "p._on_hover_name = coalesce(p._on_hover_name, $_on_hover_name)")
    if _has_value(props, '_last_updated_at'):
        set_clauses.append("p._last_updated_at = datetime($_last_updated_at)")
    # Creation timestamp: when the underlying entity was created
    if _has_value(props, '_created_at'):
        set_clauses.append("p._created_at = datetime($_created_at)")
    # Operational property: when the pipeline last touched this node
    if _has_value(props, '_last_seen_at'):
        set_clauses.append("p._last_seen_at = datetime($_last_seen_at)")

    if set_clauses:
        query = f"""
        MERGE (p:Person {{id: $id}})
        SET {', '.join(set_clauses)}
        RETURN p
        """
    else:
        query = """
        MERGE (p:Person {id: $id})
        RETURN p
        """

    _execute(session, query, **props)

    # Create relationships if provided
    if relationships:
        for rel in relationships:
            merge_relationship(session, rel)


def merge_team(session: Session, team: Team, relationships: Optional[List[Relationship]] = None) -> None:
    """Merge a Team node into Neo4j.

    This function updates existing Team nodes (including stubs created from Jira references)
    with complete GitHub data. Stub teams created with source='jira_reference' will be
    enriched with full properties when GitHub data loads.

    Args:
        session: Neo4j session
        team: Team dataclass instance
        relationships: Optional list of relationships to create
    """
    props = team.to_neo4j_properties()

    # Build SET clause dynamically based on available properties (additive updates only)
    set_clauses = []
    if _has_value(props, 'name'):
        set_clauses.append("t.name = $name")
    if _has_value(props, 'target_size'):
        set_clauses.append("t.target_size = $target_size")
    # Mark as enriched by GitHub (overwrites 'jira_reference' if it was a stub)
    set_clauses.append("t.source = 'github'")

    # Only set created_at if it's not empty
    if _has_value(props, 'created_at'):
        set_clauses.append("t.created_at = date($created_at)")
    if _has_value(props, 'url'):
        set_clauses.append("t.url = $url")

    # Computed display/time properties
    if _has_value(props, '_display_name'):
        set_clauses.append("t._display_name = $_display_name")
    if _has_value(props, '_on_hover_name'):
        set_clauses.append("t._on_hover_name = $_on_hover_name")
    if _has_value(props, '_last_updated_at'):
        set_clauses.append("t._last_updated_at = datetime($_last_updated_at)")
    # Creation timestamp: when the underlying entity was created
    if _has_value(props, '_created_at'):
        set_clauses.append("t._created_at = datetime($_created_at)")
    # Operational property: when the pipeline last touched this node
    if _has_value(props, '_last_seen_at'):
        set_clauses.append("t._last_seen_at = datetime($_last_seen_at)")

    # MERGE the Team node
    if set_clauses:
        query = f"""
        MERGE (t:Team {{id: $id}})
        SET {', '.join(set_clauses)}
        RETURN t
        """
    else:
        query = """
        MERGE (t:Team {id: $id})
        RETURN t
        """

    _execute(session, query, **props)

    # Create relationships if provided
    if relationships:
        for rel in relationships:
            merge_relationship(session, rel)


def merge_identity_mapping(session: Session, identity: IdentityMapping, relationships: Optional[List[Relationship]] = None) -> None:
    """Merge an IdentityMapping node into Neo4j.

    Args:
        session: Neo4j session
        identity: IdentityMapping dataclass instance
        relationships: Optional list of relationships to create
    """
    props = identity.to_neo4j_properties()

    # Build SET clause dynamically based on available properties (additive updates only)
    set_clauses = []
    if _has_value(props, 'provider'):
        set_clauses.append("i.provider = $provider")
    if _has_value(props, 'username'):
        set_clauses.append("i.username = $username")
    if _has_value(props, 'email'):
        set_clauses.append("i.email = $email")

    # Only set last_updated_at if provided
    if _has_value(props, 'last_updated_at'):
        set_clauses.append("i.last_updated_at = datetime($last_updated_at)")

    # Computed display/time properties
    if _has_value(props, '_display_name'):
        set_clauses.append("i._display_name = $_display_name")
    if _has_value(props, '_on_hover_name'):
        set_clauses.append("i._on_hover_name = $_on_hover_name")
    if _has_value(props, '_last_updated_at'):
        set_clauses.append("i._last_updated_at = datetime($_last_updated_at)")
    # Creation timestamp: when the underlying entity was created
    if _has_value(props, '_created_at'):
        set_clauses.append("i._created_at = datetime($_created_at)")
    # Operational property: when the pipeline last touched this node
    if _has_value(props, '_last_seen_at'):
        set_clauses.append("i._last_seen_at = datetime($_last_seen_at)")

    # MERGE the IdentityMapping node
    if set_clauses:
        query = f"""
        MERGE (i:IdentityMapping {{id: $id}})
        SET {', '.join(set_clauses)}
        RETURN i
        """
    else:
        query = """
        MERGE (i:IdentityMapping {id: $id})
        RETURN i
        """

    _execute(session, query, **props)

    # Create relationships if provided
    if relationships:
        for rel in relationships:
            merge_relationship(session, rel)


# ============================================================================
# LAYER 2 MERGE FUNCTIONS
# ============================================================================

def merge_project(session: Session, project: Project, relationships: Optional[List[Relationship]] = None) -> None:
    """Merge a Project node into Neo4j.

    Args:
        session: Neo4j session
        project: Project dataclass instance
        relationships: Optional list of relationships to create
    """
    props = project.to_neo4j_properties()

    # Build SET clause dynamically based on available properties (additive updates only)
    set_clauses = []
    if _has_value(props, 'key'):
        set_clauses.append("p.key = $key")
    if _has_value(props, 'name'):
        set_clauses.append("p.name = $name")
    if _has_value(props, 'status'):
        set_clauses.append("p.status = $status")
    if _has_value(props, 'project_type'):
        set_clauses.append("p.project_type = $project_type")
    if _has_value(props, 'url'):
        set_clauses.append("p.url = $url")

    # Computed display/time properties
    if _has_value(props, '_display_name'):
        set_clauses.append("p._display_name = $_display_name")
    if _has_value(props, '_on_hover_name'):
        set_clauses.append("p._on_hover_name = $_on_hover_name")
    if _has_value(props, '_last_updated_at'):
        set_clauses.append("p._last_updated_at = datetime($_last_updated_at)")
    # Creation timestamp: when the underlying entity was created
    if _has_value(props, '_created_at'):
        set_clauses.append("p._created_at = datetime($_created_at)")
    # Operational property: when the pipeline last touched this node
    if _has_value(props, '_last_seen_at'):
        set_clauses.append("p._last_seen_at = datetime($_last_seen_at)")

    # MERGE the Project node
    if set_clauses:
        query = f"""
        MERGE (p:Project {{id: $id}})
        SET {', '.join(set_clauses)}
        RETURN p
        """
    else:
        query = """
        MERGE (p:Project {id: $id})
        RETURN p
        """

    _execute(session, query, **props)

    # Create relationships if provided
    if relationships:
        for rel in relationships:
            merge_relationship(session, rel)


def merge_initiative(session: Session, initiative: Initiative, relationships: Optional[List[Relationship]] = None) -> None:
    """Merge an Initiative node into Neo4j.

    Args:
        session: Neo4j session
        initiative: Initiative dataclass instance (extends JiraIssueBase)
        relationships: Optional list of relationships to create
    """
    props = initiative.to_neo4j_properties()

    # Build SET clause dynamically based on available properties (additive updates only)
    set_clauses = []
    if _has_value(props, 'key'):
        set_clauses.append("i.key = $key")
    if _has_value(props, 'summary'):
        set_clauses.append("i.summary = $summary")
    if _has_value(props, 'priority'):
        set_clauses.append("i.priority = $priority")
    if _has_value(props, 'status'):
        set_clauses.append("i.status = $status")

    # Only set date fields if they are not empty strings
    if _has_value(props, 'created_at'):
        set_clauses.append("i.created_at = datetime($created_at)")
    if _has_value(props, 'updated_at'):
        set_clauses.append("i.updated_at = datetime($updated_at)")
    if _has_value(props, 'duedate'):
        set_clauses.append("i.duedate = date($duedate)")
    if _has_value(props, 'labels'):
        set_clauses.append("i.labels = $labels")
    if _has_value(props, 'components'):
        set_clauses.append("i.components = $components")
    if _has_value(props, 'project_id'):
        set_clauses.append("i.project_id = $project_id")
    if _has_value(props, 'url'):
        set_clauses.append("i.url = $url")

    # Computed display/time properties
    if _has_value(props, '_display_name'):
        set_clauses.append("i._display_name = $_display_name")
    if _has_value(props, '_on_hover_name'):
        set_clauses.append("i._on_hover_name = $_on_hover_name")
    if _has_value(props, '_last_updated_at'):
        set_clauses.append("i._last_updated_at = datetime($_last_updated_at)")
    # Creation timestamp: when the underlying entity was created
    if _has_value(props, '_created_at'):
        set_clauses.append("i._created_at = datetime($_created_at)")
    # Only set _last_seen_at if provided (for incremental sync tracking)
    if _has_value(props, '_last_seen_at'):
        set_clauses.append("i._last_seen_at = datetime($_last_seen_at)")

    # MERGE the Initiative node
    if set_clauses:
        query = f"""
        MERGE (i:Initiative {{id: $id}})
        SET {', '.join(set_clauses)}
        RETURN i
        """
    else:
        query = """
        MERGE (i:Initiative {id: $id})
        RETURN i
        """

    _execute(session, query, **props)

    # Create relationships if provided
    # Use snapshot interaction pattern for COMMENTED_ON/REACTED_TO (mirrors merge_issue)
    if relationships:
        interaction_rels = [r for r in relationships if r.type in (
            "COMMENTED_ON", "REACTED_TO")]
        other_rels = [r for r in relationships if r.type not in (
            "COMMENTED_ON", "REACTED_TO")]
        replace_snapshot_interaction_relationships(
            session, initiative.id, "Initiative", interaction_rels)
        for rel in other_rels:
            merge_relationship(session, rel)


def merge_epic(session: Session, epic: Epic, relationships: Optional[List[Relationship]] = None) -> None:
    """Merge an Epic node into Neo4j.

    Args:
        session: Neo4j session
        epic: Epic dataclass instance
        relationships: Optional list of relationships to create
    """
    props = epic.to_neo4j_properties()

    # Build SET clause dynamically based on available properties (additive updates only)
    set_clauses = []
    if _has_value(props, 'key'):
        set_clauses.append("e.key = $key")
    if _has_value(props, 'summary'):
        set_clauses.append("e.summary = $summary")
    if _has_value(props, 'priority'):
        set_clauses.append("e.priority = $priority")
    if _has_value(props, 'status'):
        set_clauses.append("e.status = $status")

    # Only set date fields if they are not empty strings
    if _has_value(props, 'start_date'):
        set_clauses.append("e.start_date = date($start_date)")
    if _has_value(props, 'due_date'):
        set_clauses.append("e.due_date = date($due_date)")
    if _has_value(props, 'created_at'):
        set_clauses.append("e.created_at = datetime($created_at)")
    if _has_value(props, 'updated_at'):
        set_clauses.append("e.updated_at = datetime($updated_at)")
    if _has_value(props, 'url'):
        set_clauses.append("e.url = $url")

    # Computed display/time properties
    if _has_value(props, '_display_name'):
        set_clauses.append("e._display_name = $_display_name")
    if _has_value(props, '_on_hover_name'):
        set_clauses.append("e._on_hover_name = $_on_hover_name")
    if _has_value(props, '_last_updated_at'):
        set_clauses.append("e._last_updated_at = datetime($_last_updated_at)")
    # Creation timestamp: when the underlying entity was created
    if _has_value(props, '_created_at'):
        set_clauses.append("e._created_at = datetime($_created_at)")
    # Only set _last_seen_at if provided (for incremental sync tracking)
    if _has_value(props, '_last_seen_at'):
        set_clauses.append("e._last_seen_at = datetime($_last_seen_at)")

    # MERGE the Epic node
    if set_clauses:
        query = f"""
        MERGE (e:Epic {{id: $id}})
        SET {', '.join(set_clauses)}
        RETURN e
        """
    else:
        query = """
        MERGE (e:Epic {id: $id})
        RETURN e
        """

    _execute(session, query, **props)

    # Create relationships if provided
    # Use snapshot interaction pattern for COMMENTED_ON/REACTED_TO (mirrors merge_issue)
    if relationships:
        interaction_rels = [r for r in relationships if r.type in (
            "COMMENTED_ON", "REACTED_TO")]
        other_rels = [r for r in relationships if r.type not in (
            "COMMENTED_ON", "REACTED_TO")]
        replace_snapshot_interaction_relationships(
            session, epic.id, "Epic", interaction_rels)
        for rel in other_rels:
            merge_relationship(session, rel)


def merge_issue(session: Session, issue: Issue, relationships: Optional[List[Relationship]] = None) -> None:
    """Merge an Issue node into Neo4j.

    This function updates existing Issue nodes (including stubs created from GitHub references)
    with complete Jira data. Stub issues created with source='github_reference' will be
    enriched with full properties when Jira data loads.

    Args:
        session: Neo4j session
        issue: Issue dataclass instance
        relationships: Optional list of relationships to create
    """
    props = issue.to_neo4j_properties()

    # Build SET clause dynamically based on available properties (additive updates only)
    set_clauses = []
    if _has_value(props, 'key'):
        set_clauses.append("i.key = $key")
    if _has_value(props, 'type'):
        set_clauses.append("i.type = $type")
    if _has_value(props, 'summary'):
        set_clauses.append("i.summary = $summary")
    if _has_value(props, 'priority'):
        set_clauses.append("i.priority = $priority")
    if _has_value(props, 'status'):
        set_clauses.append("i.status = $status")
    if _has_value(props, 'story_points'):
        set_clauses.append("i.story_points = $story_points")
    # Set source from the signal (overwrites stub placeholder sources)
    set_clauses.append("i.source = $source")

    # Only set created_at/updated_at if it's not empty
    if _has_value(props, 'created_at'):
        set_clauses.append("i.created_at = datetime($created_at)")
    if _has_value(props, 'updated_at'):
        set_clauses.append("i.updated_at = datetime($updated_at)")
    if _has_value(props, 'url'):
        set_clauses.append("i.url = $url")

    # Computed display/time properties
    if _has_value(props, '_display_name'):
        set_clauses.append("i._display_name = $_display_name")
    if _has_value(props, '_on_hover_name'):
        set_clauses.append("i._on_hover_name = $_on_hover_name")
    if _has_value(props, '_last_updated_at'):
        set_clauses.append("i._last_updated_at = datetime($_last_updated_at)")
    # Creation timestamp: when the underlying entity was created
    if _has_value(props, '_created_at'):
        set_clauses.append("i._created_at = datetime($_created_at)")
    # Only set _last_seen_at if provided (for incremental sync tracking)
    if _has_value(props, '_last_seen_at'):
        set_clauses.append("i._last_seen_at = datetime($_last_seen_at)")

    # MERGE the Issue node
    if set_clauses:
        query = f"""
        MERGE (i:Issue {{id: $id}})
        SET {', '.join(set_clauses)}
        RETURN i
        """
    else:
        query = """
        MERGE (i:Issue {id: $id})
        RETURN i
        """

    _execute(session, query, **props)

    # Create relationships if provided
    # Use snapshot interaction pattern for COMMENTED_ON/REACTED_TO (mirrors merge_pull_request)
    if relationships:
        interaction_rels = [r for r in relationships if r.type in (
            "COMMENTED_ON", "REACTED_TO")]
        other_rels = [r for r in relationships if r.type not in (
            "COMMENTED_ON", "REACTED_TO")]
        replace_snapshot_interaction_relationships(
            session, issue.id, "Issue", interaction_rels)
        for rel in other_rels:
            merge_relationship(session, rel)


def merge_sprint(session: Session, sprint: Sprint, relationships: Optional[List[Relationship]] = None) -> None:
    """Merge a Sprint node into Neo4j.

    Args:
        session: Neo4j session
        sprint: Sprint dataclass instance
        relationships: Optional list of relationships to create
    """
    props = sprint.to_neo4j_properties()

    # Build SET clause dynamically based on available properties (additive updates only)
    set_clauses = []
    if _has_value(props, 'name'):
        set_clauses.append("s.name = $name")
    if _has_value(props, 'goal'):
        set_clauses.append("s.goal = $goal")
    if _has_value(props, 'status'):
        set_clauses.append("s.status = $status")

    # Only set date fields if they are not empty strings
    if _has_value(props, 'start_date'):
        set_clauses.append("s.start_date = date($start_date)")
    if _has_value(props, 'end_date'):
        set_clauses.append("s.end_date = date($end_date)")
    if _has_value(props, 'url'):
        set_clauses.append("s.url = $url")

    # Computed display/time properties
    if _has_value(props, '_display_name'):
        set_clauses.append("s._display_name = $_display_name")
    if _has_value(props, '_on_hover_name'):
        set_clauses.append("s._on_hover_name = $_on_hover_name")
    if _has_value(props, '_last_updated_at'):
        set_clauses.append("s._last_updated_at = datetime($_last_updated_at)")
    # Creation timestamp: when the underlying entity was created
    if _has_value(props, '_created_at'):
        set_clauses.append("s._created_at = datetime($_created_at)")
    # Operational property: when the pipeline last touched this node
    if _has_value(props, '_last_seen_at'):
        set_clauses.append("s._last_seen_at = datetime($_last_seen_at)")

    # MERGE the Sprint node
    if set_clauses:
        query = f"""
        MERGE (s:Sprint {{id: $id}})
        SET {', '.join(set_clauses)}
        RETURN s
        """
    else:
        query = """
        MERGE (s:Sprint {id: $id})
        RETURN s
        """

    _execute(session, query, **props)

    # Create relationships if provided
    if relationships:
        for rel in relationships:
            merge_relationship(session, rel)


# ============================================================================
# LAYER 5 MERGE FUNCTIONS
# ============================================================================

def merge_repository(session: Session, repository: Repository, relationships: Optional[List[Relationship]] = None) -> None:
    """Merge a Repository node into Neo4j.

    Args:
        session: Neo4j session
        repository: Repository dataclass instance
        relationships: Optional list of relationships to create
    """
    props = repository.to_neo4j_properties()

    # Build SET clause dynamically based on available properties (additive updates only)
    set_clauses = []
    if _has_value(props, 'name'):
        set_clauses.append("r.name = $name")
    if _has_value(props, 'created_at'):
        set_clauses.append("r.created_at = date(substring($created_at, 0, 10))")
    if _has_value(props, 'url'):
        set_clauses.append("r.url = $url")
    if _has_value(props, 'language'):
        set_clauses.append("r.language = $language")
    if _has_value(props, 'is_private'):
        set_clauses.append("r.is_private = $is_private")
    if _has_value(props, 'topics'):
        set_clauses.append("r.topics = $topics")

    # Computed display/time properties
    if _has_value(props, '_display_name'):
        set_clauses.append("r._display_name = $_display_name")
    if _has_value(props, '_on_hover_name'):
        set_clauses.append("r._on_hover_name = $_on_hover_name")
    if _has_value(props, '_last_updated_at'):
        set_clauses.append("r._last_updated_at = datetime($_last_updated_at)")
    # Creation timestamp: when the underlying entity was created
    if _has_value(props, '_created_at'):
        set_clauses.append("r._created_at = datetime($_created_at)")
    # Only set _last_seen_at if provided (for incremental sync tracking)
    if _has_value(props, '_last_seen_at'):
        set_clauses.append("r._last_seen_at = datetime($_last_seen_at)")

    # MERGE the Repository node
    if set_clauses:
        query = f"""
        MERGE (r:Repository {{id: $id}})
        SET {', '.join(set_clauses)}
        RETURN r
        """
    else:
        query = """
        MERGE (r:Repository {id: $id})
        RETURN r
        """

    _execute(session, query, **props)

    # Create relationships if provided
    if relationships:
        for rel in relationships:
            merge_relationship(session, rel)


# ============================================================================
# LAYER 7 MERGE FUNCTIONS
# ============================================================================

def merge_commit(session: Session, commit: Commit, relationships: Optional[List[Relationship]] = None) -> None:
    """Merge a Commit node into Neo4j.

    Args:
        session: Neo4j session
        commit: Commit dataclass instance
        relationships: Optional list of relationships to create
    """
    props = commit.to_neo4j_properties()

    # Build SET clause dynamically based on available properties (additive updates only)
    set_clauses = []
    if _has_value(props, 'sha'):
        set_clauses.append("c.sha = $sha")
    if _has_value(props, 'message'):
        set_clauses.append("c.message = $message")
    if _has_value(props, 'created_at'):
        set_clauses.append("c.created_at = datetime($created_at)")
    if _has_value(props, 'additions'):
        set_clauses.append("c.additions = $additions")
    if _has_value(props, 'deletions'):
        set_clauses.append("c.deletions = $deletions")
    if _has_value(props, 'files_changed'):
        set_clauses.append("c.files_changed = $files_changed")

    if _has_value(props, 'url'):
        set_clauses.append("c.url = $url")

    # Computed display/time properties
    if _has_value(props, '_display_name'):
        set_clauses.append("c._display_name = $_display_name")
    if _has_value(props, '_on_hover_name'):
        set_clauses.append("c._on_hover_name = $_on_hover_name")
    if _has_value(props, '_last_updated_at'):
        set_clauses.append("c._last_updated_at = datetime($_last_updated_at)")
    # Creation timestamp: when the underlying entity was created
    if _has_value(props, '_created_at'):
        set_clauses.append("c._created_at = datetime($_created_at)")
    # Operational property: when the pipeline last touched this node
    if _has_value(props, '_last_seen_at'):
        set_clauses.append("c._last_seen_at = datetime($_last_seen_at)")

    # MERGE the Commit node
    if set_clauses:
        query = f"""
        MERGE (c:Commit {{id: $id}})
        SET {', '.join(set_clauses)}
        RETURN c
        """
    else:
        query = """
        MERGE (c:Commit {id: $id})
        RETURN c
        """

    _execute(session, query, **props)

    # Create relationships if provided
    if relationships:
        for rel in relationships:
            merge_relationship(session, rel)


def merge_file(session: Session, file: File, relationships: Optional[List[Relationship]] = None) -> None:
    """Merge a File node into Neo4j.

    Uses ``SET n += $props`` for additive updates and ``REMOVE f.stub`` to
    clear the stub flag when a full signal arrives for a previously-stubbed node.

    Args:
        session: Neo4j session
        file: File dataclass instance
        relationships: Optional list of DbRelationship instances to create
    """
    props = file.to_neo4j_properties()
    _execute(
        session,
        """MERGE (f:File {id: $id}) SET f += $props REMOVE f.stub""",
        id=file.id,
        props=props,
    )

    for rel in (relationships or []):
        merge_relationship(session, rel)


# ============================================================================
# LAYER 8 MERGE FUNCTIONS
# ============================================================================

def merge_pull_request(session: Session, pull_request: PullRequest, relationships: Optional[List[Relationship]] = None) -> None:
    """Merge a PullRequest node into Neo4j.

    Args:
        session: Neo4j session
        pull_request: PullRequest dataclass instance
        relationships: Optional list of relationships to create
    """
    props = pull_request.to_neo4j_properties()

    # Build SET clause dynamically based on available properties (additive updates only)
    set_clauses = []
    if _has_value(props, 'number'):
        set_clauses.append("pr.number = $number")
    if _has_value(props, 'created_at'):
        set_clauses.append("pr.created_at = datetime($created_at)")
    if _has_value(props, 'title'):
        set_clauses.append("pr.title = $title")
    if _has_value(props, 'state'):
        set_clauses.append("pr.state = $state")
    if _has_value(props, 'updated_at'):
        set_clauses.append("pr.updated_at = datetime($updated_at)")
    if _has_value(props, 'merged_at'):
        set_clauses.append("pr.merged_at = datetime($merged_at)")
    if _has_value(props, 'closed_at'):
        set_clauses.append("pr.closed_at = datetime($closed_at)")
    if _has_value(props, 'commits_count'):
        set_clauses.append("pr.commits_count = $commits_count")
    if _has_value(props, 'additions'):
        set_clauses.append("pr.additions = $additions")
    if _has_value(props, 'deletions'):
        set_clauses.append("pr.deletions = $deletions")
    if _has_value(props, 'changed_files'):
        set_clauses.append("pr.changed_files = $changed_files")
    if _has_value(props, 'comments'):
        set_clauses.append("pr.comments = $comments")
    if _has_value(props, 'review_comments'):
        set_clauses.append("pr.review_comments = $review_comments")
    if _has_value(props, 'head_branch_name'):
        set_clauses.append("pr.head_branch_name = $head_branch_name")
    if _has_value(props, 'base_branch_name'):
        set_clauses.append("pr.base_branch_name = $base_branch_name")
    if _has_value(props, 'labels'):
        set_clauses.append("pr.labels = $labels")
    if _has_value(props, 'mergeable_state'):
        set_clauses.append("pr.mergeable_state = $mergeable_state")
    if _has_value(props, 'url'):
        set_clauses.append("pr.url = $url")

    # Computed display/time properties
    if _has_value(props, '_display_name'):
        set_clauses.append("pr._display_name = $_display_name")
    if _has_value(props, '_on_hover_name'):
        set_clauses.append("pr._on_hover_name = $_on_hover_name")
    if _has_value(props, '_last_updated_at'):
        set_clauses.append("pr._last_updated_at = datetime($_last_updated_at)")
    # Creation timestamp: when the underlying entity was created
    if _has_value(props, '_created_at'):
        set_clauses.append("pr._created_at = datetime($_created_at)")
    # Operational property: when the pipeline last touched this node
    if _has_value(props, '_last_seen_at'):
        set_clauses.append("pr._last_seen_at = datetime($_last_seen_at)")

    # MERGE the PullRequest node
    if set_clauses:
        query = f"""
        MERGE (pr:PullRequest {{id: $id}})
        SET {', '.join(set_clauses)}
        RETURN pr
        """
    else:
        query = """
        MERGE (pr:PullRequest {id: $id})
        RETURN pr
        """

    _execute(session, query, **props)

    # Create relationships if provided
    if relationships:
        interaction_rels = [r for r in relationships if r.type in (
            "COMMENTED_ON", "REACTED_TO")]
        other_rels = [r for r in relationships if r.type not in (
            "COMMENTED_ON", "REACTED_TO")]
        replace_snapshot_interaction_relationships(
            session, pull_request.id, "PullRequest", interaction_rels)
        for rel in other_rels:
            merge_relationship(session, rel)


# ============================================================================
# GENERIC RELATIONSHIP MERGE
# ============================================================================

def merge_relationship(session: Session, relationship: Relationship) -> None:
    """Merge a relationship between two nodes, creating nodes if they don't
    exist. Automatically creates reverse edges for directional relationship
    pairs.

    Args:
        session: Neo4j session
        relationship: Relationship dataclass instance
    """
    rel_type = relationship.type
    from_id = relationship.from_id
    to_id = relationship.to_id
    from_type = relationship.from_type
    to_type = relationship.to_type
    props = relationship.properties

    # Build property string for Cypher
    props_str = ""
    if props:
        props_items = [f"{k}: ${k}" for k in props.keys()]
        props_str = "{" + ", ".join(props_items) + "}"

    # Create the forward relationship
    forward_query = f"""
    MERGE (from:{from_type} {{id: $from_id}})
    MERGE (to:{to_type} {{id: $to_id}})
    MERGE (from)-[r:{rel_type} {props_str}]->(to)
    SET r._display_in_graph = $_display_in_graph
    RETURN r
    """

    params = {
        "from_id": from_id,
        "to_id": to_id,
        **props,
        "_display_in_graph": relationship._display_in_graph,  # pylint: disable=protected-access
    }

    _execute(session, forward_query, **params)

    # Create the reverse relationship for directional pairs only
    if rel_type in DIRECTIONAL_RELATIONSHIPS:
        reverse_type = DIRECTIONAL_RELATIONSHIPS[rel_type]
        reverse_query = f"""
        MERGE (from:{to_type} {{id: $to_id}})
        MERGE (to:{from_type} {{id: $from_id}})
        MERGE (from)-[r:{reverse_type} {props_str}]->(to)
        SET r._display_in_graph = false
        RETURN r
        """

        _execute(session, reverse_query, **params)


def replace_snapshot_interaction_relationships(
    session: Session,
    page_id: str,
    page_type: str,
    interaction_rels: List[Relationship],
) -> None:
    """Replace interaction relationships for a page/blogpost using snapshot
    semantics.

    Treats the incoming relationships as the authoritative
    full set for this page.  It deletes all existing interaction edges connected
    to the page node, then writes new aggregated edges computed from the supplied
    relationships.

    This makes re-processing the same signal fully idempotent: ``count``,
    ``first_interaction_at``, and ``last_interaction_at`` reflect the actual
    comment/reaction data rather than the number of times the signal was delivered.
    """
    if not interaction_rels:
        return

    # Group by (from_id, from_type, rel_type) and aggregate timestamps.
    groups: Dict[tuple[Any, ...], List[Relationship]] = defaultdict(list)
    for rel in interaction_rels:
        groups[(rel.from_id, rel.from_type, rel.type)].append(rel)

    # Delete all existing forward + reverse interaction edges for this page.
    rel_types_present = {rel.type for rel in interaction_rels}
    for rel_type in rel_types_present:
        _execute(
            session,
            f"MATCH (n)-[r:{rel_type}]->(p:{page_type} {{id: $page_id}}) DELETE r",
            page_id=page_id,
        )
        reverse_type = DIRECTIONAL_RELATIONSHIPS.get(rel_type)
        if reverse_type:
            _execute(
                session,
                f"MATCH (p:{page_type} {{id: $page_id}})-[r:{reverse_type}]->() DELETE r",
                page_id=page_id,
            )

    # Write new aggregated edges.
    for (from_id, from_type, rel_type), rels in groups.items():
        timestamps = [
            r.properties.get("timestamp") or r.properties.get(
                "last_interaction_at")
            for r in rels
            if r.properties.get("timestamp") or r.properties.get("last_interaction_at")
        ]
        count = len(rels)
        first_at, last_at = _ordered_timestamp_bounds(timestamps)

        set_clauses = ["r.count = $count"]
        params: Dict[str, Any] = {
            "from_id": from_id,
            "to_id": page_id,
            "count": count,
        }
        if first_at:
            set_clauses.append("r.first_interaction_at = datetime($first_at)")
            params["first_at"] = first_at
        if last_at:
            set_clauses.append("r.last_interaction_at = datetime($last_at)")
            params["last_at"] = last_at
        set_str = ", ".join(set_clauses)

        # Forward edge: e.g. (Person)-[:COMMENTED_ON]->(Page)
        _execute(
            session,
            f"""
            MERGE (from:{from_type} {{id: $from_id}})
            MERGE (to:{page_type} {{id: $to_id}})
            MERGE (from)-[r:{rel_type}]->(to)
            SET {set_str}
            SET r._display_in_graph = true
            """,
            **params,
        )

        # Reverse edge: e.g. (Page)-[:COMMENTED_BY]->(Person)
        reverse_type = DIRECTIONAL_RELATIONSHIPS.get(rel_type)
        if reverse_type:
            _execute(
                session,
                f"""
                MERGE (from:{page_type} {{id: $to_id}})
                MERGE (to:{from_type} {{id: $from_id}})
                MERGE (from)-[r:{reverse_type}]->(to)
                SET {set_str}
                SET r._display_in_graph = false
                """,
                **params,
            )


# ============================================================================
# LAYER 9 MERGE FUNCTIONS
# ============================================================================

def merge_space(session: Session, space: Space, relationships: Optional[List[Relationship]] = None) -> None:
    """Merge a Space node into Neo4j."""
    props = space.to_neo4j_properties()

    set_clauses = []
    if _has_value(props, 'key'):
        set_clauses.append("s.key = $key")
    if _has_value(props, 'name'):
        set_clauses.append("s.name = $name")
    if _has_value(props, 'type'):
        set_clauses.append("s.type = $type")
    if _has_value(props, 'url'):
        set_clauses.append("s.url = $url")

    # Computed display/time properties
    if _has_value(props, '_display_name'):
        set_clauses.append("s._display_name = $_display_name")
    if _has_value(props, '_on_hover_name'):
        set_clauses.append("s._on_hover_name = $_on_hover_name")
    if _has_value(props, '_last_updated_at'):
        set_clauses.append("s._last_updated_at = datetime($_last_updated_at)")
    # Creation timestamp: when the underlying entity was created
    if _has_value(props, '_created_at'):
        set_clauses.append("s._created_at = datetime($_created_at)")
    # Only set _last_seen_at if provided (for incremental sync tracking)
    if _has_value(props, '_last_seen_at'):
        set_clauses.append("s._last_seen_at = datetime($_last_seen_at)")

    if set_clauses:
        query = f"MERGE (s:Space {{id: $id}}) SET {', '.join(set_clauses)} RETURN s"
    else:
        query = "MERGE (s:Space {id: $id}) RETURN s"

    _execute(session, query, **props)

    for rel in (relationships or []):
        merge_relationship(session, rel)


def merge_page(session: Session, page: Page, relationships: Optional[List[Relationship]] = None) -> None:
    """Merge a Page node into Neo4j."""
    props = page.to_neo4j_properties()

    set_clauses = []
    if _has_value(props, 'title'):
        set_clauses.append("p.title = $title")
    if _has_value(props, 'created_at'):
        set_clauses.append("p.created_at = datetime($created_at)")
    if _has_value(props, 'last_updated_at'):
        set_clauses.append("p.last_updated_at = datetime($last_updated_at)")
    if _has_value(props, 'url'):
        set_clauses.append("p.url = $url")
    if _has_value(props, 'version'):
        set_clauses.append("p.version = $version")
    if _has_value(props, 'status'):
        set_clauses.append("p.status = $status")

    # Computed display/time properties
    if _has_value(props, '_display_name'):
        set_clauses.append("p._display_name = $_display_name")
    if _has_value(props, '_on_hover_name'):
        set_clauses.append("p._on_hover_name = $_on_hover_name")
    if _has_value(props, '_last_updated_at'):
        set_clauses.append("p._last_updated_at = datetime($_last_updated_at)")
    # Creation timestamp: when the underlying entity was created
    if _has_value(props, '_created_at'):
        set_clauses.append("p._created_at = datetime($_created_at)")
    # Only set _last_seen_at if provided (for incremental sync tracking)
    if _has_value(props, '_last_seen_at'):
        set_clauses.append("p._last_seen_at = datetime($_last_seen_at)")

    if set_clauses:
        query = f"MERGE (p:Page {{id: $id}}) SET {', '.join(set_clauses)} RETURN p"
    else:
        query = "MERGE (p:Page {id: $id}) RETURN p"

    _execute(session, query, **props)

    interaction_rels = [r for r in (relationships or []) if r.type in (
        "COMMENTED_ON", "REACTED_TO")]
    other_rels = [r for r in (relationships or [])
                              if r.type not in ("COMMENTED_ON", "REACTED_TO")]
    replace_snapshot_interaction_relationships(
        session, page.id, "Page", interaction_rels)
    for rel in other_rels:
        merge_relationship(session, rel)


def merge_blogpost(session: Session, blogpost: Blogpost, relationships: Optional[List[Relationship]] = None) -> None:
    """Merge a Blogpost node into Neo4j."""
    props = blogpost.to_neo4j_properties()

    set_clauses = []
    if _has_value(props, 'title'):
        set_clauses.append("b.title = $title")
    if _has_value(props, 'created_at'):
        set_clauses.append("b.created_at = datetime($created_at)")
    if _has_value(props, 'last_updated_at'):
        set_clauses.append("b.last_updated_at = datetime($last_updated_at)")
    if _has_value(props, 'url'):
        set_clauses.append("b.url = $url")
    if _has_value(props, 'version'):
        set_clauses.append("b.version = $version")
    if _has_value(props, 'status'):
        set_clauses.append("b.status = $status")

    # Computed display/time properties
    if _has_value(props, '_display_name'):
        set_clauses.append("b._display_name = $_display_name")
    if _has_value(props, '_on_hover_name'):
        set_clauses.append("b._on_hover_name = $_on_hover_name")
    if _has_value(props, '_last_updated_at'):
        set_clauses.append("b._last_updated_at = datetime($_last_updated_at)")
    # Creation timestamp: when the underlying entity was created
    if _has_value(props, '_created_at'):
        set_clauses.append("b._created_at = datetime($_created_at)")
    # Only set _last_seen_at if provided (for incremental sync tracking)
    if _has_value(props, '_last_seen_at'):
        set_clauses.append("b._last_seen_at = datetime($_last_seen_at)")

    if set_clauses:
        query = f"MERGE (b:Blogpost {{id: $id}}) SET {', '.join(set_clauses)} RETURN b"
    else:
        query = "MERGE (b:Blogpost {id: $id}) RETURN b"

    _execute(session, query, **props)

    interaction_rels = [r for r in (relationships or []) if r.type in (
        "COMMENTED_ON", "REACTED_TO")]
    other_rels = [r for r in (relationships or [])
                              if r.type not in ("COMMENTED_ON", "REACTED_TO")]
    replace_snapshot_interaction_relationships(
        session, blogpost.id, "Blogpost", interaction_rels)
    for rel in other_rels:
        merge_relationship(session, rel)

# ============================================================================
# HELPER FUNCTIONS
# ============================================================================
