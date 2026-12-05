"""Domain-aware template expansion for generated free text."""

from __future__ import annotations

import random

from connectors.producers.simulator.constants import truncate
from connectors.producers.simulator.scenario.schema import Vocabulary, VocabularyDomain

_FALLBACK_TEMPLATES: dict[str, tuple[str, ...]] = {
    "commit": ("{action} {problem} in {component}", "[{ticket}] {action} {component}"),
    "pr": ("{action} {component} {problem}",),
    "page": ("{component} notes",),
}


class VocabularyRenderer:
    def __init__(self, vocabulary: Vocabulary) -> None:
        self._domains = vocabulary.domains

    def _domain(self, name: str) -> VocabularyDomain | None:
        if name in self._domains:
            return self._domains[name]
        if self._domains:
            return next(iter(self._domains.values()))
        return None

    @staticmethod
    def _templates(domain: VocabularyDomain | None, kind: str) -> list[str]:
        if domain is not None:
            if kind == "commit":
                return list(domain.commit_templates) or list(_FALLBACK_TEMPLATES[kind])
            if kind == "pr":
                return list(domain.pr_templates) or list(_FALLBACK_TEMPLATES[kind])
            return list(domain.page_templates) or list(_FALLBACK_TEMPLATES[kind])
        return list(_FALLBACK_TEMPLATES[kind])

    def render(
        self,
        rng: random.Random,
        domain_name: str,
        kind: str,
        ticket: str | None = None,
    ) -> str:
        domain = self._domain(domain_name)
        templates = self._templates(domain, kind)
        usable = [item for item in templates if ticket is not None or "{ticket}" not in item]
        template = rng.choice(usable or templates)
        text = template.format(
            action=self._pick(rng, domain, "actions", "update"),
            component=self._pick(rng, domain, "components", "service"),
            problem=self._pick(rng, domain, "problems", "regression"),
            ticket=ticket or "",
        )
        return truncate(text)

    @staticmethod
    def _pick(
        rng: random.Random, domain: VocabularyDomain | None, attribute: str, fallback: str
    ) -> str:
        if domain is None:
            return fallback
        values: list[str]
        if attribute == "actions":
            values = list(domain.actions)
        elif attribute == "components":
            values = list(domain.components)
        else:
            values = list(domain.problems)
        return rng.choice(values) if values else fallback
