"""Behavioural observations with sample sizes, uncertainty and other explanations.

Nothing here labels the person. An association is reported only with enough sessions, a
permutation test, and a reminder of what else could explain it.
"""
from __future__ import annotations

import random
from collections import Counter, defaultdict
from datetime import timedelta
from statistics import mean, median

from sqlalchemy import select
from sqlalchemy.orm import Session

from ..context_models import SleepRecord, TrainingRecord
from ..models import ActivityEvent, ActivityLabel, StudySession, Task
from ..os_models import Schedule, ScheduleBlock
from ..timeutil import to_local, utcnow
from .scheduler import estimate_bias

MIN_GROUP = 6


def compare(a: list[float], b: list[float], rounds: int = 4000) -> dict:
    """Difference in means with a bootstrap 90% interval and a permutation p-value."""
    rng, diff = random.Random(11), mean(a) - mean(b)
    both, extreme = a + b, 0
    for _ in range(rounds):
        rng.shuffle(both)
        extreme += abs(mean(both[:len(a)]) - mean(both[len(a):])) >= abs(diff) - 1e-12
    boots = sorted(mean(rng.choices(a, k=len(a))) - mean(rng.choices(b, k=len(b))) for _ in range(1500))
    return {"difference": round(diff, 2), "interval": [round(boots[75], 2), round(boots[-76], 2)], "p": round((extreme + 1) / (rounds + 1), 3)}


def _association(name: str, yes: list[float], no: list[float], label: tuple[str, str], others: str) -> dict:
    n = {"with": len(yes), "without": len(no)}
    if min(len(yes), len(no)) < MIN_GROUP:
        return {"name": name, "status": "insufficient_evidence", "n": n, "text": f"Needs at least {MIN_GROUP} rated sessions each way; so far {len(yes)} and {len(no)}."}
    r = compare(yes, no)
    clear = r["p"] < 0.05
    text = (f"Focus averaged {mean(yes):.1f}/5 {label[0]} and {mean(no):.1f}/5 {label[1]}. " +
            ("The gap is larger than chance would usually give, but this is an association, not a cause." if clear else "A gap this size could easily be chance."))
    return {"name": name, "status": "association" if clear else "no_clear_difference", "n": n, **r, "text": text, "other_explanations": others}


def insights(db: Session, days: int = 60) -> dict:
    since = utcnow() - timedelta(days=days)
    sessions = db.scalars(select(StudySession).where(StudySession.actual_start >= since, StudySession.ended_at.is_not(None)).order_by(StudySession.actual_start)).all()
    rated = [s for s in sessions if s.focus_rating]
    out = []

    sleeps = db.scalars(select(SleepRecord).where(SleepRecord.sleep_end >= since - timedelta(days=1))).all()
    short, enough = [], []
    for s in rated:
        last = max((x for x in sleeps if s.actual_start - timedelta(hours=20) < x.sleep_end <= s.actual_start), key=lambda x: x.sleep_end, default=None)
        if last:
            (short if last.sleep_end - last.sleep_start < timedelta(hours=6, minutes=30) else enough).append(s.focus_rating)
    out.append(_association("Sleep and focus", short, enough, ("after under 6.5 h of sleep", "after more"), "Deadlines, early starts or illness can shorten sleep and lower focus together."))
    training = db.scalars(select(TrainingRecord).where(TrainingRecord.starts_at >= since)).all()
    after, other = [], []
    for s in rated:
        near = any(timedelta(0) <= s.actual_start - (t.starts_at + timedelta(minutes=t.duration_minutes)) <= timedelta(hours=5) for t in training)
        (after if near else other).append(s.focus_rating)
    out.append(_association("Training and focus", after, other, ("within 5 h after training", "at other times"), "Time of day differs between the two groups."))
    morning = [s.focus_rating for s in rated if to_local(s.actual_start).hour < 12]
    later = [s.focus_rating for s in rated if to_local(s.actual_start).hour >= 12]
    out.append(_association("Mornings and focus", morning, later, ("before noon", "later"), "You may put different kinds of work in the morning."))

    delays = [max(0, (s.actual_start - s.planned_start).total_seconds() / 60) for s in sessions if s.planned_start]
    late: dict[str, list[float]] = defaultdict(list)
    for s in sessions:
        if s.planned_start:
            late[s.module or "no module"].append(max(0, (s.actual_start - s.planned_start).total_seconds() / 60))
    blocks = db.execute(select(ScheduleBlock.status, Task.module).join(Schedule, Schedule.id == ScheduleBlock.schedule_id).join(Task, Task.id == ScheduleBlock.task_id)
                        .where(ScheduleBlock.starts_at >= since, ScheduleBlock.status.in_(["done", "missed"]))).all()
    by_module: dict[str, Counter] = defaultdict(Counter)
    for status, module in blocks:
        by_module[module or "no module"][status] += 1

    events = db.execute(select(ActivityEvent, ActivityLabel.label).join(ActivityLabel, ActivityLabel.activity_event_id == ActivityEvent.id, isouter=True)
                        .where(ActivityEvent.occurred_at >= since).order_by(ActivityEvent.occurred_at)).all()
    seconds: Counter = Counter()
    switches = hours = 0.0
    prev = None
    for e, label in events:
        if (e.idle_seconds or 0) >= 300:
            prev = None
            continue
        seconds[label or "unclassified"] += e.duration_seconds
        if e.source == "desktop_agent":
            hours += e.duration_seconds / 3600
            if prev and prev.application != e.application and e.occurred_at - prev.occurred_at < timedelta(minutes=2):
                switches += 1
            prev = e
    return {
        "days": days, "sessions": len(sessions),
        "study_minutes": int(sum((s.ended_at - s.actual_start).total_seconds() for s in sessions) // 60),
        "associations": out,
        "start_delay": {"median_minutes": round(median(delays), 1), "n": len(delays),
                        "by_module": {k: {"median": round(median(v), 1), "n": len(v)} for k, v in late.items() if len(v) >= 3}} if delays else None,
        "plan_followed": {k: {"done": c["done"], "missed": c["missed"]} for k, c in sorted(by_module.items())},
        "estimates": estimate_bias(db),
        "activity": {"minutes": {k: v // 60 for k, v in seconds.items()}, "app_switches_per_hour": round(switches / hours, 1) if hours >= 2 else None, "hours_observed": round(hours, 1)},
        "note": "Observations from what was recorded. Unclassified activity stays unclassified, and gaps mean nothing was recorded, not that nothing was done.",
    }
