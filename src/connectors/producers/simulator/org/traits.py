"""Trait vectors, named persona regions, and deterministic derivation helpers.

Every random decision is derived from its own stream keyed by
``(seed, purpose, entity_key)``.  There is deliberately no shared RNG threaded
through generation: a single stream makes output depend on call order, so an
unrelated change silently reshuffles the whole corpus.
"""

from __future__ import annotations

import hashlib
import random
from dataclasses import dataclass


def derive_rng(seed: int, purpose: str, entity_key: str) -> random.Random:
    digest = hashlib.sha256(f"{seed}:{purpose}:{entity_key}".encode("utf-8")).digest()
    return random.Random(int.from_bytes(digest[:8], "big"))


@dataclass(frozen=True)
class TraitVector:  # pylint: disable=too-many-instance-attributes
    activity_rate: float
    review_propensity: float
    comment_propensity: float
    doc_propensity: float
    ticket_discipline: float
    work_profile: str
    timezone: str
    specialty: str
    tenure_years: float


@dataclass(frozen=True)
class PersonaRegion:
    name: str
    weight: float
    activity: tuple[float, float]
    review: tuple[float, float]
    comment: tuple[float, float]
    doc: tuple[float, float]

    def centers(self) -> tuple[float, float, float, float]:
        return (
            _midpoint(self.activity),
            _midpoint(self.review),
            _midpoint(self.comment),
            _midpoint(self.doc),
        )


def _midpoint(bounds: tuple[float, float]) -> float:
    return (bounds[0] + bounds[1]) / 2.0


PERSONA_REGIONS: tuple[PersonaRegion, ...] = (
    PersonaRegion("10x engineer", 0.05, (1.8, 2.6), (1.4, 2.2), (0.9, 1.5), (0.7, 1.2)),
    PersonaRegion("Steady contributor", 0.34, (0.7, 1.3), (0.7, 1.3), (0.7, 1.3), (0.7, 1.3)),
    PersonaRegion("Quiet senior", 0.10, (0.3, 0.7), (1.6, 2.2), (0.8, 1.4), (0.7, 1.2)),
    PersonaRegion("Junior ramping up", 0.12, (0.3, 0.8), (0.5, 1.0), (0.8, 1.3), (0.5, 1.0)),
    PersonaRegion("Manager", 0.06, (0.1, 0.4), (1.3, 1.9), (1.5, 2.1), (1.0, 1.5)),
    PersonaRegion("Product manager", 0.05, (0.05, 0.3), (0.7, 1.2), (1.3, 1.9), (1.5, 2.1)),
    PersonaRegion("Doc champion", 0.07, (0.3, 0.8), (0.7, 1.2), (1.0, 1.5), (1.8, 2.5)),
    PersonaRegion("Reviewer only", 0.10, (0.0, 0.2), (1.7, 2.3), (0.4, 0.8), (0.3, 0.7)),
    PersonaRegion("Lone wolf", 0.11, (1.6, 2.4), (0.1, 0.4), (0.2, 0.6), (0.4, 0.8)),
)

_PERSONAS_BY_NAME: dict[str, PersonaRegion] = {
    region.name: region for region in PERSONA_REGIONS
}

_TENURE_YEARS: dict[str, tuple[float, float]] = {
    "Junior": (0.25, 1.0),
    "Mid": (1.0, 3.0),
    "Senior": (3.0, 6.0),
    "Staff": (4.0, 7.0),
    "Principal": (5.0, 8.0),
    "Engineering Manager": (3.0, 7.0),
    "Product Manager": (2.0, 6.0),
    "Bot": (0.0, 0.0),
}

_SENIORITY_PERSONA: dict[str, str] = {
    "Junior": "Junior ramping up",
    "Engineering Manager": "Manager",
    "Product Manager": "Product manager",
    "Bot": "Reviewer only",
}

_ACTIVITY_SENIORITY_FACTOR: dict[str, float] = {
    "Junior": 0.7,
    "Mid": 1.0,
    "Senior": 1.1,
    "Staff": 1.15,
    "Principal": 1.2,
    "Engineering Manager": 0.8,
    "Product Manager": 0.8,
    "Bot": 1.0,
}


def _weighted_persona(rng: random.Random) -> PersonaRegion:
    total = sum(region.weight for region in PERSONA_REGIONS)
    pick = rng.random() * total
    for region in PERSONA_REGIONS:
        pick -= region.weight
        if pick <= 0.0:
            return region
    return PERSONA_REGIONS[-1]


def _sample(bounds: tuple[float, float], rng: random.Random) -> float:
    return rng.uniform(bounds[0], bounds[1])


def derive_traits(
    seed: int,
    person_key: str,
    seniority: str,
    specialty: str,
    timezone: str,
    work_profile: str,
    persona_hint: str | None = None,
) -> TraitVector:
    rng = derive_rng(seed, "traits", person_key)
    hinted = persona_hint or _SENIORITY_PERSONA.get(seniority)
    region = _PERSONAS_BY_NAME[hinted] if hinted else _weighted_persona(rng)
    tenure_bounds = _TENURE_YEARS.get(seniority, (1.0, 3.0))
    return TraitVector(
        activity_rate=_sample(region.activity, rng)
        * _ACTIVITY_SENIORITY_FACTOR.get(seniority, 1.0),
        review_propensity=_sample(region.review, rng),
        comment_propensity=_sample(region.comment, rng),
        doc_propensity=_sample(region.doc, rng),
        ticket_discipline=rng.uniform(0.1, 0.9),
        work_profile=work_profile,
        timezone=timezone,
        specialty=specialty,
        tenure_years=rng.uniform(*tenure_bounds),
    )


def classify_persona(traits: TraitVector) -> str:
    point = (
        traits.activity_rate,
        traits.review_propensity,
        traits.comment_propensity,
        traits.doc_propensity,
    )
    return min(
        PERSONA_REGIONS,
        key=lambda region: _persona_distance(point, region.centers()),
    ).name


def _persona_distance(
    point: tuple[float, float, float, float],
    center: tuple[float, float, float, float],
) -> float:
    return sum(abs(value - expected) for value, expected in zip(point, center, strict=True))


def persona_distribution(traits: list[TraitVector]) -> dict[str, int]:
    counts: dict[str, int] = {region.name: 0 for region in PERSONA_REGIONS}
    for vector in traits:
        counts[classify_persona(vector)] += 1
    return counts
