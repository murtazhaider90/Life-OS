from __future__ import annotations

from datetime import date, datetime, time, timedelta
from zoneinfo import ZoneInfo
from sqlalchemy import select
from sqlalchemy.orm import Session
from ..config import get_settings
from ..models import Task, WeeklyPlanBlock
from ..os_models import ScheduleBlock
from .calendar import occurrences
from .context import current_context
from .focus import focus_recommendation
from .planner import _ensure_tz
from .scheduler import active_schedule
from .weekly_planner import get_active_weekly_plan


def morning_briefing(db: Session, brief_date: date, as_of: datetime | None = None) -> dict:
    tz = ZoneInfo(get_settings().timezone)
    day_start = datetime.combine(brief_date, time(0), tzinfo=tz)
    day_end = day_start + timedelta(days=1)
    now = _ensure_tz(as_of, tz) if as_of else datetime.now(tz)

    events = occurrences(db, day_start, day_end)

    week_start = brief_date - timedelta(days=brief_date.weekday())
    plan = get_active_weekly_plan(db, week_start)
    candidate_blocks = []
    if plan:
        blocks = db.scalars(select(WeeklyPlanBlock).where(
            WeeklyPlanBlock.weekly_plan_id == plan.id,
            WeeklyPlanBlock.plan_date == brief_date,
        ).order_by(WeeklyPlanBlock.starts_at)).all()
        for block in blocks:
            task = db.get(Task, block.task_id)
            if task and not task.completed and _ensure_tz(block.ends_at, tz) > now:
                candidate_blocks.append((block, task))

    context = current_context(db, as_of=now)
    recommended_block = context["recommended_block_minutes"]
    next_action = None
    rolling = active_schedule(db)
    if rolling:
        current = db.scalars(select(ScheduleBlock).where(
            ScheduleBlock.schedule_id == rolling.id, ScheduleBlock.status == "planned", ScheduleBlock.ends_at > now,
            ScheduleBlock.starts_at < day_end).order_by(ScheduleBlock.starts_at)).all()
        upcoming = [(b, t) for b in current if (t := db.get(Task, b.task_id)) and not t.completed]
        if upcoming:
            block, task = upcoming[0]
            duration = int((block.ends_at - block.starts_at).total_seconds() // 60)
            next_action = {
                "task_id": task.id, "title": task.title, "module": task.module, "topic": task.topic, "objective": task.objective,
                "source_material": task.source_material, "planned_start": block.starts_at, "planned_end": block.ends_at,
                "duration_minutes": duration, "suggested_initial_minutes": min(duration, recommended_block),
                "instruction": f"Open {task.source_material}." if task.source_material else "", "why": block.rationale,
                "starts_now": block.starts_at <= now,
            }
    if next_action:
        pass
    elif candidate_blocks:
        block, task = candidate_blocks[0]
        duration = int((_ensure_tz(block.ends_at, tz) - _ensure_tz(block.starts_at, tz)).total_seconds() // 60)
        next_action = {
            "task_id": task.id,
            "title": task.title,
            "module": task.module,
            "topic": task.topic,
            "objective": task.objective,
            "source_material": task.source_material,
            "planned_start": block.starts_at,
            "duration_minutes": duration,
            "suggested_initial_minutes": min(duration, recommended_block),
            "minimum_viable": block.minimum_viable,
            "instruction": f"Open {task.source_material}." if task.source_material else f"",
            "why": block.rationale,
            "context_adjustment": (
                f"Planning load is {context['planning_load']}; start with up to {min(duration, recommended_block)} minutes before reassessing."
            ),
        }
    else:
        pending = list(db.scalars(select(Task).where(Task.completed.is_(False))).all())
        pending.sort(key=lambda t: (t.deadline is None, _ensure_tz(t.deadline, tz) if t.deadline else datetime.max.replace(tzinfo=tz), -t.priority))
        if pending:
            task = pending[0]
            duration = min(task.duration_minutes, 45)
            next_action = {
                "task_id": task.id,
                "title": task.title,
                "module": task.module,
                "topic": task.topic,
                "duration_minutes": duration,
                "suggested_initial_minutes": min(duration, recommended_block),
                "instruction": f"Open {task.source_material}." if task.source_material else f"",
                "why": "No active weekly block remains today, so this is the highest-priority pending task by deadline/priority.",
                "context_adjustment": (
                    f"Planning load is {context['planning_load']}; start with up to {min(duration, recommended_block)} minutes before reassessing."
                ),
            }

    return {
        "date": brief_date,
        "sleep": context["sleep"] or {
            "status": "not_available",
            "reason": "no recent sleep record is available; no duration is inferred",
        },
        "context": context,
        "focus_intervention": focus_recommendation(db, as_of=now),
        "today": [{
            "title": e.title,
            "starts_at": e.start,
            "ends_at": e.end,
            "event_type": e.event_type,
        } for e in events[:6]],
        "next_action": next_action,
        "plan_version": plan.version if plan else None,
        "presentation_note": "The briefing intentionally returns one next academic action rather than a giant task list, and adjusts the suggested first block only from recorded context; it does not make medical or recovery claims.",
    }
