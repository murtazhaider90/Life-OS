"""One rule for time: aware datetimes in Python, UTC in SQLite.

SQLite has no timezone type. Versions up to 0.7.0 stored whatever wall clock the
caller happened to send (UTC from the dashboard, local from the assistant) and read
all of it back as local, so lectures moved by an hour in British Summer Time.
"""
from __future__ import annotations

from datetime import datetime, timezone
from zoneinfo import ZoneInfo

from sqlalchemy import DateTime
from sqlalchemy.types import TypeDecorator

from .config import get_settings


def local_tz() -> ZoneInfo:
    return ZoneInfo(get_settings().timezone)


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


def to_local(value: datetime) -> datetime:
    if value.tzinfo is None:
        return value.replace(tzinfo=local_tz())
    return value.astimezone(local_tz())


def local_now(now: datetime | None = None) -> datetime:
    return to_local(now) if now else datetime.now(local_tz())


class UTCDateTime(TypeDecorator):
    """Naive input means local time, as a person would type it."""

    impl = DateTime
    cache_ok = True

    def process_bind_param(self, value, dialect):
        if value is None:
            return None
        return to_local(value).astimezone(timezone.utc).replace(tzinfo=None)

    def process_result_value(self, value, dialect):
        return None if value is None else value.replace(tzinfo=timezone.utc)
