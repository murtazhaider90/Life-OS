import json
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta
from zoneinfo import ZoneInfo
from sqlalchemy import delete, select
from sqlalchemy.orm import Session
from ..config import get_settings
from ..models import PlanBlock, Task
from .calendar import occurrences


@dataclass(frozen=True)
class Interval:
    start: datetime
    end: datetime


def _merge(intervals: list[Interval]) -> list[Interval]:
    if not intervals:
        return []
    intervals = sorted(intervals, key=lambda i: i.start)
    out = [intervals[0]]
    for cur in intervals[1:]:
        prev = out[-1]
        if cur.start <= prev.end:
            out[-1] = Interval(prev.start, max(prev.end, cur.end))
        else:
            out.append(cur)
    return out


def _free_windows(day_start: datetime, day_end: datetime, busy: list[Interval]) -> list[Interval]:
    clipped = [Interval(max(day_start, b.start), min(day_end, b.end)) for b in busy if b.end > day_start and b.start < day_end]
    merged = _merge([b for b in clipped if b.end > b.start])
    cursor = day_start
    free: list[Interval] = []
    for b in merged:
        if b.start > cursor:
            free.append(Interval(cursor, b.start))
        cursor = max(cursor, b.end)
    if cursor < day_end:
        free.append(Interval(cursor, day_end))
    return free


def _task_sort_key(task: Task, now: datetime):
    deadline = task.deadline
    if deadline is None:
        deadline_pressure = 10**9
    else:
        if deadline.tzinfo is None:
            deadline = deadline.replace(tzinfo=now.tzinfo)
        deadline_pressure = max(0, int((deadline - now).total_seconds() // 60))
    return (deadline_pressure, -task.priority, -task.difficulty, task.created_at)


def build_daily_plan(db: Session, plan_date: date, day_start_hour: int, day_end_hour: int, minimum_gap_minutes: int = 10) -> list[PlanBlock]:
    settings = get_settings()
    tz = ZoneInfo(settings.timezone)
    start = datetime.combine(plan_date, time(day_start_hour), tzinfo=tz)
    end_time = time(0) if day_end_hour == 24 else time(day_end_hour)
    end_date = plan_date + timedelta(days=1) if day_end_hour == 24 else plan_date
    end = datetime.combine(end_date, end_time, tzinfo=tz)

    events = occurrences(db, start, end)
    busy = [Interval(e.start, e.end) for e in events]
    free = _free_windows(start, end, busy)

    tasks = list(db.scalars(select(Task).where(Task.completed.is_(False))).all())
    tasks.sort(key=lambda t: _task_sort_key(t, start))

    db.execute(delete(PlanBlock).where(PlanBlock.plan_date == plan_date))
    blocks: list[PlanBlock] = []
    gap = timedelta(minutes=minimum_gap_minutes)
    # Each window keeps its own cursor, so a task that fits nowhere is skipped
    # instead of using up the windows for everything after it.
    cursors = [w.start for w in free]

    for task in tasks:
        duration = timedelta(minutes=task.duration_minutes)
        for i, window in enumerate(free):
            if cursors[i] + duration > window.end:
                continue
            deadline_text = _ensure_tz(task.deadline, tz).isoformat() if task.deadline else "none"
            block = PlanBlock(
                plan_date=plan_date,
                task_id=task.id,
                starts_at=cursors[i],
                ends_at=cursors[i] + duration,
                rationale=f"Scheduled deterministically from open capacity; priority={task.priority}, deadline={deadline_text}, duration={task.duration_minutes}m.",
                evidence_json=json.dumps([
                    {"type": "FACT", "source": "task", "task_id": task.id, "priority": task.priority, "deadline": deadline_text},
                    {"type": "FACT", "source": "calendar", "conflicts_checked": len(events)},
                ]),
            )
            db.add(block)
            db.flush()
            blocks.append(block)
            cursors[i] += duration + gap
            break
    db.commit()
    return blocks


def _ensure_tz(value: datetime, tz: ZoneInfo) -> datetime:
    if value.tzinfo is None:
        return value.replace(tzinfo=tz)
    return value.astimezone(tz)
