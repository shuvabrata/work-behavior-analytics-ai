"""Per-source constants shared by every simulator signal generator."""

from __future__ import annotations

import os
from dataclasses import dataclass

_VERSION = "1.0"
_TEXT_MAX = 2000

_SOURCE_GITHUB = "github"
_SOURCE_JIRA = "jira"
_SOURCE_CONFLUENCE = "confluence"


def connector_url(source: str) -> str:
    api_server = os.environ.get("API_SERVER", "http://localhost:8000")
    return f"{api_server.rstrip('/')}/connectors/{source}"


def truncate(value: object) -> str:
    return str(value)[:_TEXT_MAX]


@dataclass(frozen=True)
class SourceSpec:
    source: str
    source_config: str
    version: str = _VERSION
    text_max: int = _TEXT_MAX

    def connector_url(self) -> str:
        return connector_url(self.source)


SOURCES: dict[str, SourceSpec] = {
    _SOURCE_GITHUB: SourceSpec(
        source=_SOURCE_GITHUB, source_config="https://github.com"
    ),
    _SOURCE_JIRA: SourceSpec(
        source=_SOURCE_JIRA, source_config="https://acme.atlassian.net"
    ),
    _SOURCE_CONFLUENCE: SourceSpec(
        source=_SOURCE_CONFLUENCE, source_config="https://acme.atlassian.net/wiki"
    ),
}
