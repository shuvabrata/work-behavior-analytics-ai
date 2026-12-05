"""Load and validate a scenario YAML file."""

from __future__ import annotations

import re
from pathlib import Path

import yaml
from pydantic import ValidationError

from .schema import Scenario

_SCENARIO_ID_PATTERN = re.compile(r"^[a-z0-9][a-z0-9._-]*$")


class ScenarioError(Exception):
    """Raised when a scenario cannot be found, parsed, or validated."""


def scenarios_dir() -> Path:
    return Path(__file__).resolve().parent.parent / "scenarios"


def scenario_path(scenario_id: str) -> Path:
    if not _SCENARIO_ID_PATTERN.match(scenario_id):
        raise ScenarioError(
            f"invalid scenario id {scenario_id!r}: use lowercase letters, digits, '.', '_' or '-'"
        )
    return scenarios_dir() / f"{scenario_id}.yaml"


def available_scenarios() -> list[str]:
    directory = scenarios_dir()
    if not directory.is_dir():
        return []
    return sorted(path.stem for path in directory.glob("*.yaml"))


def _load_yaml(path: Path) -> object:
    try:
        raw = path.read_text(encoding="utf-8")
    except OSError as exc:
        raise ScenarioError(f"cannot read scenario {path}: {exc}") from exc
    try:
        return yaml.safe_load(raw)
    except yaml.YAMLError as exc:
        raise ScenarioError(f"invalid YAML in {path}: {exc}") from exc


def _format_validation_error(path: Path, error: ValidationError) -> str:
    lines = [f"invalid scenario {path}:"]
    for item in error.errors():
        location = ".".join(str(part) for part in item["loc"]) or "<root>"
        lines.append(f"  {location}: {item['msg']}")
    return "\n".join(lines)


def load_scenario(scenario_id: str, path: Path | None = None) -> Scenario:
    resolved = path if path is not None else scenario_path(scenario_id)
    if not resolved.is_file():
        available = ", ".join(available_scenarios()) or "none"
        raise ScenarioError(
            f"scenario {scenario_id!r} not found at {resolved} (available: {available})"
        )
    raw = _load_yaml(resolved)
    if not isinstance(raw, dict):
        raise ScenarioError(f"scenario {resolved} must be a YAML mapping at the top level")
    try:
        return Scenario.model_validate(raw)
    except ValidationError as exc:
        raise ScenarioError(_format_validation_error(resolved, exc)) from exc
