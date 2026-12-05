"""Timezone-aware work-hour profiles and session timing."""

from __future__ import annotations

import random
from datetime import date, datetime, time, timezone
from zoneinfo import ZoneInfo

_BANDS: dict[str, tuple[tuple[float, float], ...]] = {
    "standard": ((8.0, 12.0), (13.0, 18.0)),
    "early": ((6.0, 11.0), (12.0, 15.0)),
    "late": ((11.0, 16.0), (17.0, 22.0)),
}


def _bands(profile: str) -> tuple[tuple[float, float], ...]:
    return _BANDS.get(profile, _BANDS["standard"])


def sample_local_hour(rng: random.Random, profile: str) -> float:
    bands = _bands(profile)
    start, end = bands[rng.randrange(len(bands))]
    return rng.uniform(start, end)


def sample_event_time(
    rng: random.Random, day: date, timezone_name: str, profile: str
) -> datetime:
    hour = sample_local_hour(rng, profile)
    whole_hour = int(hour)
    minute = int((hour - whole_hour) * 60)
    second = rng.randrange(60)
    local = datetime.combine(
        day, time(whole_hour, minute, second), tzinfo=ZoneInfo(timezone_name)
    )
    return local.astimezone(timezone.utc)


def sample_session_times(
    rng: random.Random, day: date, timezone_name: str, profile: str, count: int
) -> list[datetime]:
    start = sample_event_time(rng, day, timezone_name, profile)
    return [start for _ in range(max(0, count))]
