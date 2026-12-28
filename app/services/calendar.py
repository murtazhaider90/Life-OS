"""Calendar occurrences, recurrence and ICS exchange."""
from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta, timezone
from zoneinfo import ZoneInfo

from dateutil.rrule import rrulestr
from sqlalchemy import or_, select
from sqlalchemy.orm import Session

from ..models import CalendarEvent, ProvenanceType
from ..timeutil import local_tz, to_local, utcnow

MAX_OCCURRENCES = 1500


@dataclass(frozen=True)
class Occurrence:
    event_id: int
    title: str
    start: datetime
    end: datetime
    event_type: str
    travel_minutes: int
    recurring: bool


def validate_rrule(rule: str) -> str:
    rule = rule.removeprefix("RRULE:").strip()
    if "\n" in rule or any(p in rule.upper() for p in ("SECONDLY", "MINUTELY", "HOURLY")):
        raise ValueError("only daily, weekly, monthly or yearly repeats are supported")
    try:
        rrulestr(rule, dtstart=datetime(2026, 1, 1))
    except (ValueError, TypeError, KeyError) as exc:
        raise ValueError(f"invalid recurrence rule: {exc}") from exc
    return rule


def occurrences(db: Session, start: datetime, end: datetime) -> list[Occurrence]:
    """Every occurrence overlapping [start, end). Repeats keep their local wall-clock time."""
    out: list[Occurrence] = []
    rows = db.scalars(select(CalendarEvent).where(
        CalendarEvent.starts_at < end,
        or_(CalendarEvent.ends_at > start, CalendarEvent.recurrence.is_not(None)),
    )).all()
    for e in rows:
        tz = ZoneInfo(e.timezone) if e.timezone else local_tz()
        first, length = e.starts_at.astimezone(tz), e.ends_at - e.starts_at
        starts = [first]
        if e.recurrence:
            naive = first.replace(tzinfo=None)
            until_ok = e.recurrence
            if "UNTIL=" in until_ok:  # dateutil needs UNTIL naive when DTSTART is naive
                until_ok = ";".join(p.rstrip("Z") if p.startswith("UNTIL=") else p for p in until_ok.split(";"))
            rule = rrulestr(until_ok, dtstart=naive)
            lo = (to_local(start) - length).astimezone(tz).replace(tzinfo=None)
            hi = to_local(end).astimezone(tz).replace(tzinfo=None)
            starts = [d.replace(tzinfo=tz) for d in rule.between(lo, hi, inc=True)[:MAX_OCCURRENCES]]
        skip = set((e.exdates or "").split(","))
        for s in starts:
            if s.astimezone(timezone.utc).strftime("%Y%m%dT%H%M%S") in skip:
                continue
            if s < end and s + length > start:
                a = to_local(s)
                out.append(Occurrence(e.id, e.title, a, to_local((s.astimezone(timezone.utc) + length)), e.event_type, e.travel_minutes or 0, bool(e.recurrence)))
    return sorted(out, key=lambda o: o.start)


_DUE = re.compile(r"\s*(?:is|are)\s+due(?:\s+to be graded)?\s*$|\s+(?:closes|due)\s*$", re.I)


def _utc_key(value) -> str:
    if not isinstance(value, datetime):
        value = datetime(value.year, value.month, value.day)
    return to_local(value).astimezone(timezone.utc).strftime("%Y%m%dT%H%M%S")


def import_ics(db: Session, data: bytes, source: str = "ics_import", prune: bool = False, deadlines: list | None = None) -> dict:
    """Read-only import. Matching on UID makes re-importing an updated file safe."""
    from icalendar import Calendar

    try:
        cal = Calendar.from_ical(data)
    except (ValueError, IndexError) as exc:
        raise ValueError(f"not a readable calendar file: {exc}") from exc
    created = updated = 0
    skipped: list[str] = []
    seen: set[str] = set()
    items = cal.walk("VEVENT")
    # A moved lecture arrives as its own entry; the original slot has to disappear from the series.
    moved: dict[str, set[str]] = {}
    for item in items:
        uid = str(item.get("UID", ""))
        if item.get("RECURRENCE-ID") is not None:
            moved.setdefault(uid, set()).add(_utc_key(item.decoded("RECURRENCE-ID")))
        ex = item.get("EXDATE")
        for group in (ex if isinstance(ex, list) else [ex] if ex is not None else []):
            moved.setdefault(uid, set()).update(_utc_key(d.dt) for d in group.dts)
    for item in items:
        title = str(item.get("SUMMARY", "Untitled"))[:240]
        if str(item.get("STATUS", "")).upper() == "CANCELLED":
            continue
        try:
            s = item.decoded("DTSTART")
            e = item.decoded("DTEND") if item.get("DTEND") else s + (item.decoded("DURATION") if item.get("DURATION") else timedelta(hours=1))
        except (KeyError, TypeError, ValueError) as exc:
            skipped.append(f"{title}: {exc}")
            continue
        kind = "fixed"
        if isinstance(s, date) and not isinstance(s, datetime):
            # An all-day entry is a reminder, not eight hours of unavailability.
            skipped.append(f"{title}: all-day entry on {s.isoformat()} was not added as busy time")
            continue
        rule = None
        if item.get("RRULE"):
            try:
                rule = validate_rrule(item["RRULE"].to_ical().decode())
            except ValueError as exc:
                skipped.append(f"{title}: {exc}")
                continue
        if deadlines is not None and (e <= s or _DUE.search(title)):
            deadlines.append({"uid": str(item.get("UID", "")) or title, "title": _DUE.sub("", title).strip(" :-") or title, "due": to_local(s),
                              "module": str((item.get("CATEGORIES").cats[0] if item.get("CATEGORIES") else "") or "") or None})
            continue
        uid = str(item.get("UID", "")) or f"{title}|{s.isoformat()}"
        series = uid
        if item.get("RECURRENCE-ID") is not None:
            uid += "#" + _utc_key(item.decoded("RECURRENCE-ID"))
            rule = None
        seen.add(uid[:255])
        row = db.scalar(select(CalendarEvent).where(CalendarEvent.source == source, CalendarEvent.source_ref == uid[:255]))
        if row is None:
            row = CalendarEvent(source=source, source_ref=uid[:255], provenance_type=ProvenanceType.EXTERNAL_SOURCE)
            db.add(row)
            created += 1
        else:
            updated += 1
        zone = getattr(s.tzinfo, "key", None) if s.tzinfo else None
        row.timezone = zone if zone and zone != "UTC" else local_tz().key
        row.title, row.starts_at, row.ends_at, row.event_type, row.recurrence = title, s, e, kind, rule
        row.exdates = ",".join(sorted(moved.get(series, ()))) or None if rule else None
        if to_local(row.ends_at) <= to_local(row.starts_at):
            db.expunge(row) if row.id is None else db.refresh(row)
            skipped.append(f"{title}: ends before it starts")
    if prune:
        # Things removed at the source disappear here too.
        for row in db.scalars(select(CalendarEvent).where(CalendarEvent.source == source)):
            if row.source_ref not in seen:
                db.delete(row)
    db.commit()
    return {"created": created, "updated": updated, "skipped": skipped}


def export_ics(db: Session, days: int = 28) -> bytes:
    from icalendar import Calendar, Event

    from ..models import Task
    from ..os_models import Schedule, ScheduleBlock

    cal = Calendar()
    cal.add("prodid", "-//Life OS//EN")
    cal.add("version", "2.0")
    now = utcnow()
    rows = db.execute(select(ScheduleBlock, Task).join(Schedule, Schedule.id == ScheduleBlock.schedule_id)
                      .join(Task, Task.id == ScheduleBlock.task_id)
                      .where(Schedule.status == "active", ScheduleBlock.ends_at > now,
                             ScheduleBlock.starts_at < now + timedelta(days=days))).all()
    for block, task in rows:
        ev = Event()
        ev.add("uid", f"life-os-block-{block.id}@localhost")
        ev.add("dtstamp", now)
        ev.add("dtstart", block.starts_at)
        ev.add("dtend", block.ends_at)
        ev.add("summary", task.title)
        cal.add_component(ev)
    return cal.to_ical()


def day_bounds(day: date) -> tuple[datetime, datetime]:
    tz = local_tz()
    return datetime.combine(day, time(0), tzinfo=tz), datetime.combine(day + timedelta(days=1), time(0), tzinfo=tz)
