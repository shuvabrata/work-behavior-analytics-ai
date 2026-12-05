"""Resolved organization model and builder."""

__all__ = [
    "BuildOptions",
    "Division",
    "Identity",
    "Org",
    "Person",
    "Project",
    "Repository",
    "Space",
    "Sprint",
    "Team",
    "TraitVector",
    "build_org",
    "classify_persona",
    "derive_rng",
    "derive_traits",
    "persona_distribution",
    "resolve_window",
]

from .builder import BuildOptions, build_org, resolve_window
from .identity import Identity
from .model import Division, Org, Person, Project, Repository, Space, Sprint, Team
from .traits import (
    TraitVector,
    classify_persona,
    derive_rng,
    derive_traits,
    persona_distribution,
)
