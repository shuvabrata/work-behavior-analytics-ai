"""Working days, holiday calendars, and sprint windows."""

from __future__ import annotations

from datetime import date, timedelta

from connectors.producers.simulator.scenario.schema import Temporal


def iter_days(start: date, end: date) -> list[date]:
    return [start + timedelta(days=offset) for offset in range((end - start).days + 1)]


def holiday_dates(temporal: Temporal) -> set[date]:
    return {holiday.date for holiday in temporal.holidays}


def working_days(start: date, end: date, holidays: set[date] | None = None) -> list[date]:
    excluded = holidays or set()
    return [
        day
        for day in iter_days(start, end)
        if day.weekday() < 5 and day not in excluded
    ]


def weekend_days(start: date, end: date) -> list[date]:
    return [day for day in iter_days(start, end) if day.weekday() >= 5]


def sprint_window(start: date, length_days: int, count: int) -> list[tuple[date, date]]:
    return [
        (
            start + timedelta(days=index * length_days),
            start + timedelta(days=(index + 1) * length_days - 1),
        )
        for index in range(count)
    ]
