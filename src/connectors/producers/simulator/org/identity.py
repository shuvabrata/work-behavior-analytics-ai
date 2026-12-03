"""Per-person identity assignment across the three connectors.

The consumer merges Person nodes by email, and Jira/Confluence share an
Atlassian ``account_id``.  Fragmentation is applied here so the simulator
exercises the consumer's deduplication and stub-rehoming paths.
"""

from __future__ import annotations

import hashlib
from dataclasses import dataclass

from connectors.producers.simulator.scenario.schema import Fragmentation

from .traits import derive_rng


@dataclass(frozen=True)
class Identity:
    email: str
    github_login: str
    github_login_previous: str | None
    atlassian_account_id: str
    personal_email: str | None


def _slug(value: str) -> str:
    cleaned = "".join(char.lower() if char.isalnum() else "." for char in value)
    return ".".join(part for part in cleaned.split(".") if part)


def _atlassian_account_id(seed: int, person_key: str) -> str:
    digest = hashlib.sha256(f"{seed}:atlassian:{person_key}".encode("utf-8")).hexdigest()
    return digest[:24]


def _alternate_login(
    first_name: str, last_name: str, local_part: str, rng_value: int, suffix: str
) -> str:
    first = _slug(first_name)
    last = _slug(last_name)
    candidates = (
        f"{first}{last}",
        f"{first[0]}{last}",
        f"{first}.{last[:1]}",
        f"{first}{rng_value}",
    )
    for candidate in candidates:
        if candidate and candidate != local_part:
            return f"{candidate}{suffix}"
    return f"{local_part}{rng_value}"


def assign_identity(
    seed: int,
    person_key: str,
    first_name: str,
    last_name: str,
    email_domain: str,
    fragmentation: Fragmentation,
    suffix: str = "",
) -> Identity:
    rng = derive_rng(seed, "identity", person_key)
    local_part = (_slug(f"{first_name} {last_name}") or person_key) + suffix
    login = local_part
    if rng.random() < fragmentation.login_email_mismatch_rate:
        login = _alternate_login(first_name, last_name, local_part, rng.randint(1, 99), suffix)

    personal_email: str | None = None
    email = f"{local_part}@{email_domain}"
    if rng.random() < fragmentation.personal_email_rate:
        domain = rng.choice(fragmentation.personal_email_domains)
        personal_email = f"{local_part}@{domain}"

    previous_login: str | None = None
    if rng.random() < fragmentation.renamed_login_rate:
        previous_login = local_part if login != local_part else f"{login}-legacy"

    return Identity(
        email=email,
        github_login=login,
        github_login_previous=previous_login,
        atlassian_account_id=_atlassian_account_id(seed, person_key),
        personal_email=personal_email,
    )
