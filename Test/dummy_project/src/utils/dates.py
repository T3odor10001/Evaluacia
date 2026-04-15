"""Date arithmetic helpers used by services and models."""
from __future__ import annotations

from datetime import date, datetime, timedelta


def start_of_day(moment: datetime) -> datetime:
    return moment.replace(hour=0, minute=0, second=0, microsecond=0)


def end_of_day(moment: datetime) -> datetime:
    return moment.replace(hour=23, minute=59, second=59, microsecond=999_999)


def days_between(a: datetime, b: datetime) -> int:
    return abs((start_of_day(a) - start_of_day(b)).days)


def is_weekend(moment: datetime | date) -> bool:
    return moment.weekday() >= 5


def next_business_day(moment: datetime) -> datetime:
    nxt = moment + timedelta(days=1)
    while is_weekend(nxt):
        nxt += timedelta(days=1)
    return nxt


def add_business_days(moment: datetime, days: int) -> datetime:
    step = 1 if days >= 0 else -1
    remaining = abs(days)
    result = moment
    while remaining > 0:
        result += timedelta(days=step)
        if not is_weekend(result):
            remaining -= 1
    return result


def humanize_delta(delta: timedelta) -> str:
    seconds = int(delta.total_seconds())
    if seconds < 0:
        return f"{humanize_delta(-delta)} ago"
    if seconds < 60:
        return f"{seconds}s"
    minutes, seconds = divmod(seconds, 60)
    if minutes < 60:
        return f"{minutes}m"
    hours, minutes = divmod(minutes, 60)
    if hours < 24:
        return f"{hours}h"
    days, hours = divmod(hours, 24)
    return f"{days}d"
