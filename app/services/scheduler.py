"""Rolling-horizon scheduler.

A constraint model (OR-Tools CP-SAT) chooses which work blocks to place and where.
A greedy earliest-deadline pass produces the starting solution, and is also the
fallback if the solver is missing. Whatever produced it, every schedule is checked by
`verify` before it is saved, so an overlap is a crash rather than a bad plan.
"""
from __future__ import annotations

import json
import math
from collections import defaultdict
from dataclasses import dataclass, field
from datetime import datetime, timedelta

from sqlalchemy import select
from sqlalchemy.orm import Session

from ..models import StudySession, Task
from ..os_models import Schedule, ScheduleBlock, TaskDependency
from ..timeutil import local_now, local_tz, to_local, utcnow
from .calendar import occurrences
from .prefs import Preferences, load

GRID = 15  # minutes


class ScheduleError(RuntimeError):
    pass


@dataclass
class Work:
    task_id: int
    title: str
    chunks: list[int]            # minutes
    priority: int
    deadline: datetime | None
    overdue: bool
    value: int
    deps: list[int] = field(default_factory=list)
    not_before: datetime | None = None
    reasons: list[str] = field(default_factory=list)
    uncertainty: int = 0         # extra minutes if the pessimistic estimate is right


@dataclass
class Placed:
    task_id: int
    index: int
    start: datetime
    end: datetime
    pinned: bool = False


def _aligned_free(start: datetime, end: datetime, busy: list[tuple[datetime, datetime]]) -> list[tuple[int, int]]:
    """Free grid slots, as (first, past-last) indices from `start`. Rounds inwards."""
    def slot_up(t):
        return math.ceil((t - start).total_seconds() / 60 / GRID)

    def slot_down(t):
        return math.floor((t - start).total_seconds() / 60 / GRID)

    cursor, last, out = 0, slot_down(end), []
    for s, e in sorted(busy):
        if e <= start or s >= end:
            continue
        a = max(0, slot_down(s)) if s > start else 0
        if a > cursor:
            out.append((cursor, a))
        cursor = max(cursor, slot_up(e))
    if last > cursor:
        out.append((cursor, last))
    return out


def busy_intervals(db: Session, start: datetime, end: datetime, prefs: Preferences) -> list[tuple[datetime, datetime]]:
    busy = []
    for o in occurrences(db, start - timedelta(hours=6), end + timedelta(hours=6)):
        travel = timedelta(minutes=o.travel_minutes)
        busy.append((o.start - travel, o.end + travel))
    day = to_local(start).date()
    tz = local_tz()
    while day <= to_local(end).date():
        midnight = datetime(day.year, day.month, day.day, tzinfo=tz)
        busy.append((midnight, midnight.replace(hour=prefs.day_start)))
        nxt = day + timedelta(days=1)
        if prefs.day_end < 24:
            busy.append((midnight.replace(hour=prefs.day_end), datetime(nxt.year, nxt.month, nxt.day, tzinfo=tz)))
        for p in prefs.protected:
            if day.weekday() in p.days:
                (h1, m1), (h2, m2) = (map(int, x.split(":")) for x in (p.start, p.end))
                busy.append((midnight.replace(hour=h1, minute=m1), midnight.replace(hour=h2, minute=m2)))
        day = nxt
    # Work in UTC so subtraction is real elapsed time across a clock change.
    from datetime import timezone
    return [(a.astimezone(timezone.utc), b.astimezone(timezone.utc)) for a, b in busy if b > a]


def worked_minutes(db: Session) -> dict[int, int]:
    out: dict[int, int] = defaultdict(int)
    for s in db.scalars(select(StudySession).where(
        StudySession.task_id.is_not(None), StudySession.actual_start.is_not(None), StudySession.ended_at.is_not(None))):
        out[s.task_id] += max(0, int((s.ended_at - s.actual_start).total_seconds() // 60))
    return out


def estimate_bias(db: Session) -> dict:
    """How long finished tasks really took, relative to the estimate. Unused until 5 examples exist."""
    worked = worked_minutes(db)
    pairs = [(t.duration_minutes, worked[t.id]) for t in db.scalars(select(Task).where(Task.completed.is_(True)))
             if worked.get(t.id, 0) >= 5]
    if len(pairs) < 5:
        return {"factor": 1.0, "examples": len(pairs), "applied": False}
    logs = [math.log(actual / planned) for planned, actual in pairs]
    # Shrink towards "estimates are right": three imaginary accurate tasks.
    factor = math.exp(sum(logs) / (len(logs) + 3))
    return {"factor": round(min(2.0, max(0.7, factor)), 2), "examples": len(pairs), "applied": True}


def _collect(db: Session, now: datetime, prefs: Preferences, horizon_end: datetime) -> tuple[list[Work], dict]:
    from .learning import topic_evidence

    worked, bias = worked_minutes(db), estimate_bias(db)
    tasks = db.scalars(select(Task).where(Task.completed.is_(False))).all()
    open_ids = {t.id for t in tasks}
    deps: dict[int, list[int]] = defaultdict(list)
    for d in db.scalars(select(TaskDependency)):
        if d.depends_on_id in open_ids and d.task_id in open_ids:
            deps[d.task_id].append(d.depends_on_id)
    status = {(r["module"], r["topic"]): r["status"] for r in topic_evidence(db, as_of=now)}
    work = []
    for t in tasks:
        remaining = t.duration_minutes * bias["factor"] - worked.get(t.id, 0)
        if remaining < 5:
            remaining = GRID  # estimate used up but not finished: leave room to close it out
        slots = math.ceil(remaining / GRID)
        per = max(1, prefs.max_block_minutes // GRID)
        sizes = [per] * (slots // per)
        if slots % per:
            sizes.append(slots % per)
        # A lone 15-minute remainder is better merged with its neighbour.
        if len(sizes) > 1 and sizes[-1] == 1 and sizes[-2] >= 3:
            sizes[-2], sizes[-1] = sizes[-2] - 1, 2
        reasons, value = [f"priority {t.priority} of 5"], 10 * t.priority ** 2
        overdue = bool(t.deadline and t.deadline <= now)
        if overdue:
            value += 400
            reasons.append(f"overdue since {to_local(t.deadline):%a %d %b}")
        elif t.deadline:
            days = (t.deadline - now).total_seconds() / 86400
            value += int(500 / (1 + days / 3))
            reasons.append(f"due {to_local(t.deadline):%a %d %b %H:%M}")
        learned = status.get((t.module, t.topic))
        if learned in {"weak", "requires_retrieval"}:
            value += 80
            reasons.append("recorded attempts show this topic is " + ("weak" if learned == "weak" else "due for retrieval"))
        if bias["applied"] and abs(bias["factor"] - 1) >= 0.1:
            reasons.append(f"estimate scaled ×{bias['factor']} from {bias['examples']} finished tasks")
        work.append(Work(t.id, t.title, [s * GRID for s in sizes], t.priority, t.deadline, overdue, value,
                         deps[t.id], t.not_before, reasons,
                         max(0, (t.effort_high_minutes or t.duration_minutes) - t.duration_minutes)))
    # A prerequisite inherits the urgency and deadline of whatever is waiting for it.
    by_id = {w.task_id: w for w in work}
    for _ in range(len(work)):
        changed = False
        for w in work:
            for d in w.deps:
                p = by_id[d]
                if p.value <= w.value:
                    p.value = w.value + 1
                    changed = True
                if w.deadline and not w.overdue and (p.deadline is None or p.deadline > w.deadline):
                    p.deadline = w.deadline
                    p.reasons.append(f"needed before “{w.title}”")
                    changed = True
        if not changed:
            break
    return work, bias


def _slot(t: datetime, origin: datetime, up: bool = False) -> int:
    x = (t - origin).total_seconds() / 60 / GRID
    return math.ceil(x) if up else math.floor(x)


def _greedy(work: list[Work], free_by_day: list[list[tuple[int, int]]], origin, gap: int, cap: list[int], taken: list[tuple[int, int]],
            day_load: list[int]) -> dict[tuple[int, int], int]:
    out: dict[tuple[int, int], int] = {}
    used = sorted(taken)
    load_ = list(day_load)
    ends: dict[int, int] = {}
    done: set[int] = set()
    by_id = {w.task_id: w for w in work}
    order = sorted(work, key=lambda w: (not w.overdue, w.deadline or datetime.max.replace(tzinfo=origin.tzinfo), -w.value))
    queue, stuck = list(order), 0
    while queue and stuck <= len(queue):
        w = queue.pop(0)
        if any(d in by_id and d not in done and d not in ends for d in w.deps):
            queue.append(w)
            stuck += 1
            continue
        stuck = 0
        if any(d in by_id and d not in done for d in w.deps):
            ends[w.task_id] = 0  # a prerequisite did not fit, so neither does this
            continue
        after = max([ends[d] for d in w.deps if d in ends] + [_slot(w.not_before, origin, True) if w.not_before else 0, 0])
        limit = _slot(w.deadline, origin) if w.deadline and not w.overdue else 10 ** 9
        placed_all = True
        for i, minutes in enumerate(w.chunks):
            n, found = minutes // GRID, None
            for d, windows in enumerate(free_by_day):
                if load_[d] + n > cap[d]:
                    continue
                for a, b in windows:
                    s = max(a, after)
                    for us, ue in used:
                        if s < ue + gap and us < s + n + gap:
                            s = ue + gap
                    if s + n <= min(b, limit):
                        found = (d, s)
                        break
                if found:
                    break
            if not found:
                placed_all = False
                break
            d, s = found
            out[(w.task_id, i)] = s
            used = sorted([*used, (s, s + n)])
            load_[d] += n
            after = s + n
        ends[w.task_id] = after
        if placed_all:
            done.add(w.task_id)
    return out


def _solve(work, free_by_day, origin, gap, cap, taken, day_load, hint, previous, period_slots, seconds):
    from ortools.sat.python import cp_model
    from ortools.util.python.sorted_interval_list import Domain

    m = cp_model.CpModel()
    horizon = max((b for ws in free_by_day for _, b in ws), default=0)
    if not horizon:
        return {}, "no free time"
    intervals = [m.NewFixedSizeIntervalVar(a, b - a + gap, f"pin{i}") for i, (a, b) in enumerate(taken)]
    terms, starts, present, load_ = [], {}, {}, defaultdict(list)
    for w in work:
        prev = None
        # Work due inside the horizon goes first; anything later fills what is left.
        hurry = 2 + w.value // 25 if w.overdue or (w.deadline and _slot(w.deadline, origin) <= horizon) else 1
        for i, minutes in enumerate(w.chunks):
            n, key = minutes // GRID, (w.task_id, i)
            lo = _slot(w.not_before, origin, True) if w.not_before else 0
            hi = _slot(w.deadline, origin) if w.deadline and not w.overdue else horizon
            p, s, days = m.NewBoolVar(""), m.NewIntVar(0, horizon, ""), []
            for d, windows in enumerate(free_by_day):
                ok = [[max(a, lo), min(b, hi) - n] for a, b in windows if min(b, hi) - n >= max(a, lo)]
                if not ok:
                    continue
                x = m.NewBoolVar("")
                m.AddLinearExpressionInDomain(s, Domain.FromIntervals(ok)).OnlyEnforceIf(x)
                days.append(x)
                load_[d].append(n * x)
                # Sooner is better, more so for valuable work; keep yesterday's plan when it costs nothing.
                terms.append(-(d * n * hurry) * x)
                if previous.get(key) == d:
                    terms.append(3 * x)
                if period_slots and period_slots[d]:
                    a, b = period_slots[d]
                    inside = m.NewBoolVar("")
                    m.Add(s >= a).OnlyEnforceIf(inside)
                    m.Add(s + n <= b).OnlyEnforceIf(inside)
                    m.AddImplication(inside, x)
                    terms.append(5 * inside)
            m.Add(sum(days) == p)
            # Earlier blocks of a task matter slightly more, so partial work is front-loaded.
            terms.append((w.value * n - i) * p)
            intervals.append(m.NewOptionalFixedSizeIntervalVar(s, n + gap, p, ""))
            starts[key], present[key] = s, p
            if key in hint:
                m.AddHint(s, hint[key])
            m.AddHint(p, key in hint)
            if prev is not None:
                m.AddImplication(p, present[prev])
                m.Add(s >= starts[prev] + w.chunks[i - 1] // GRID).OnlyEnforceIf(p)
            prev = key
    ids = {w.task_id: w for w in work}
    for w in work:
        for d in w.deps:
            q = ids.get(d)
            if q is None:
                continue
            last = (d, len(q.chunks) - 1)
            m.AddImplication(present[(w.task_id, 0)], present[last])
            m.Add(starts[(w.task_id, 0)] >= starts[last] + q.chunks[-1] // GRID).OnlyEnforceIf(present[(w.task_id, 0)])
    m.AddNoOverlap(intervals)
    for d, xs in load_.items():
        m.Add(sum(xs) <= max(0, cap[d] - day_load[d]))
    m.Maximize(sum(terms))
    solver = cp_model.CpSolver()
    solver.parameters.max_time_in_seconds = seconds
    solver.parameters.num_workers = 4
    solver.parameters.random_seed = 7
    status = solver.Solve(m)
    if status not in (cp_model.OPTIMAL, cp_model.FEASIBLE):
        return None, solver.StatusName(status)
    return {k: solver.Value(starts[k]) for k, p in present.items() if solver.Value(p)}, solver.StatusName(status).lower()


def verify(placed: list[Placed], busy: list[tuple[datetime, datetime]], work: list[Work]) -> None:
    ordered = sorted(placed, key=lambda b: b.start)
    for a, b in zip(ordered, ordered[1:]):
        if b.start < a.end:
            raise ScheduleError("two work blocks overlap")
    by_id = {w.task_id: w for w in work}
    for p in placed:
        if p.pinned:
            continue
        if any(p.start < e and s < p.end for s, e in busy):
            raise ScheduleError(f"“{by_id[p.task_id].title}” overlaps a commitment or protected time")
        w = by_id[p.task_id]
        if w.deadline and not w.overdue and p.end > w.deadline:
            raise ScheduleError(f"“{w.title}” was placed after its deadline")
        for d in w.deps:
            if any(q.task_id == d and q.end > p.start for q in placed):
                raise ScheduleError(f"“{w.title}” starts before its prerequisite ends")


def active_schedule(db: Session) -> Schedule | None:
    return db.scalar(select(Schedule).where(Schedule.status == "active").order_by(Schedule.id.desc()))


def mark_missed(db: Session, now: datetime) -> list[ScheduleBlock]:
    """A block that ended without any recorded work on its task was missed."""
    current = active_schedule(db)
    if not current:
        return []
    missed = []
    for b in db.scalars(select(ScheduleBlock).where(
        ScheduleBlock.schedule_id == current.id, ScheduleBlock.status == "planned", ScheduleBlock.ends_at <= now)):
        task = db.get(Task, b.task_id)
        touched = db.scalar(select(StudySession.id).where(
            StudySession.task_id == b.task_id, StudySession.actual_start < b.ends_at + timedelta(hours=1),
            StudySession.actual_start >= b.starts_at - timedelta(hours=1)))
        if (task and task.completed) or touched:
            b.status = "done"
        else:
            b.status = "missed"
            missed.append(b)
    db.commit()
    return missed


def build_schedule(db: Session, *, now: datetime | None = None, reason: str = "requested", persist: bool = True,
                   overrides: dict | None = None, use_solver: bool = True, seconds: float = 4.0) -> dict:
    from datetime import timezone

    now = local_now(now).astimezone(timezone.utc)
    prefs = Preferences.model_validate({**load(db).model_dump(), **(overrides or {})})
    # Start on a clean quarter hour.
    origin = now.replace(second=0, microsecond=0)
    origin += timedelta(minutes=-origin.minute % GRID)
    first_day = to_local(origin).date()
    tz = local_tz()
    last = first_day + timedelta(days=prefs.horizon_days)
    end = datetime(last.year, last.month, last.day, tzinfo=tz).astimezone(timezone.utc)
    missed = mark_missed(db, now) if persist else []
    old = active_schedule(db)
    work, bias = _collect(db, now, prefs, end)
    busy = busy_intervals(db, origin, end, prefs)

    pinned = []
    previous: dict[tuple[int, int], int] = {}
    if old:
        open_ids = {w.task_id: w for w in work}
        seen: dict[int, int] = defaultdict(int)
        for b in db.scalars(select(ScheduleBlock).where(
            ScheduleBlock.schedule_id == old.id, ScheduleBlock.ends_at > origin, ScheduleBlock.status == "planned")
            .order_by(ScheduleBlock.starts_at)):
            w = open_ids.get(b.task_id)
            if not w:
                continue
            clash = any(b.starts_at < e and s < b.ends_at for s, e in occurrence_only(db, origin, end))
            if (b.pinned or b.starts_at < origin) and not clash:
                pinned.append(Placed(b.task_id, -1, b.starts_at, b.ends_at, True))
                left = int((b.ends_at - b.starts_at).total_seconds() // 60)
                while left > 0 and w.chunks:
                    left -= w.chunks.pop()
            else:
                previous[(b.task_id, seen[b.task_id])] = (to_local(b.starts_at).date() - first_day).days
                seen[b.task_id] += 1
    solvable = [w for w in work if w.chunks]

    free = _aligned_free(origin, end, busy)
    free_by_day: list[list[tuple[int, int]]] = [[] for _ in range(prefs.horizon_days)]
    for a, b in free:
        d = (to_local(origin + timedelta(minutes=a * GRID)).date() - first_day).days
        if 0 <= d < prefs.horizon_days:
            free_by_day[d].append((a, b))
    taken = [(max(0, _slot(p.start, origin)), _slot(p.end, origin, True)) for p in pinned]
    taken = [(a, b) for a, b in taken if b > a]
    day_load = [0] * prefs.horizon_days
    for p in pinned:
        d = (to_local(p.start).date() - first_day).days
        if 0 <= d < prefs.horizon_days:
            day_load[d] += math.ceil((p.end - p.start).total_seconds() / 60 / GRID)
    gap, cap = math.ceil(prefs.break_minutes / GRID), [prefs.daily_focus_minutes // GRID] * prefs.horizon_days
    from .sleep import today_effect
    tired = today_effect(db, prefs, now)
    if tired and not overrides:
        cap[0] = tired["daily_focus_minutes"] // GRID

    # More blocks than the horizon can hold only slows the model down.
    budget, trimmed = sum(cap) * 2, []
    for w in sorted(solvable, key=lambda w: -w.value):
        keep, n = [], 0
        for c in w.chunks:
            if budget <= 0 and c:
                break
            keep.append(c)
            budget -= c // GRID
        if len(keep) == len(w.chunks):
            trimmed.append(w)
        elif keep and not any(w.task_id in x.deps for x in solvable):
            trimmed.append(Work(**{**w.__dict__, "chunks": keep}))
    kept = {w.task_id for w in trimmed}
    trimmed = [w for w in trimmed if all(d in kept or not next((x for x in solvable if x.task_id == d), None) for d in w.deps)]

    greedy = _greedy(trimmed, free_by_day, origin, gap, cap, taken, day_load)
    chosen, solver = greedy, "greedy"
    if use_solver and trimmed:
        try:
            period = {"morning": (0, 12), "afternoon": (12, 17), "evening": (17, 24)}.get(prefs.preferred_period)
            period_slots = None
            if period:
                period_slots = []
                for i in range(prefs.horizon_days):
                    day = first_day + timedelta(days=i)
                    mid = datetime(day.year, day.month, day.day, tzinfo=tz)
                    a = mid.replace(hour=period[0])
                    b = mid.replace(hour=period[1]) if period[1] < 24 else mid + timedelta(days=1)
                    period_slots.append((_slot(a.astimezone(timezone.utc), origin), _slot(b.astimezone(timezone.utc), origin)))
            result, status = _solve(trimmed, free_by_day, origin, gap, cap, taken, day_load, greedy, previous, period_slots, seconds)
            if result is not None:
                chosen, solver = result, f"cp-sat ({status})"
        except ImportError:
            solver = "greedy (solver not installed)"

    sizes = {(w.task_id, i): c for w in solvable for i, c in enumerate(w.chunks)}
    placed = pinned + [Placed(t, i, origin + timedelta(minutes=s * GRID), origin + timedelta(minutes=s * GRID + sizes[(t, i)]))
                       for (t, i), s in chosen.items()]
    verify(placed, busy, work)

    done_minutes: dict[int, int] = defaultdict(int)
    last_end: dict[int, datetime] = {}
    for p in placed:
        if not p.pinned:
            done_minutes[p.task_id] += int((p.end - p.start).total_seconds() // 60)
        last_end[p.task_id] = max(last_end.get(p.task_id, p.end), p.end)
    at_risk, later = [], []
    for w in work:
        need = sum(w.chunks)
        short = need - done_minutes[w.task_id]
        due_in_horizon = w.overdue or (w.deadline is not None and w.deadline <= end)
        row = {"task_id": w.task_id, "title": w.title, "deadline": w.deadline.isoformat() if w.deadline else None, "missing_minutes": short}
        if short > 0 and due_in_horizon:
            at_risk.append({**row, "why": "not enough free time before the deadline within your limits"})
        elif short > 0:
            later.append(row)
        elif w.uncertainty and w.deadline and not w.overdue and w.task_id in last_end \
                and (w.deadline - last_end[w.task_id]).total_seconds() / 60 < w.uncertainty:
            at_risk.append({**row, "why": f"fits your estimate, but not if it takes {w.uncertainty} minutes longer"})
    report = {
        "scheduled_minutes": sum(done_minutes.values()) + sum(int((p.end - p.start).total_seconds() // 60) for p in pinned),
        "shortfall_minutes": sum(r["missing_minutes"] for r in at_risk),
        "at_risk": at_risk, "beyond_horizon": later,
        "missed": [{"task_id": b.task_id, "starts_at": b.starts_at.isoformat()} for b in missed],
        "estimate_bias": bias, "greedy_minutes": sum(sizes[k] for k in greedy),
        "protected": [p.name for p in prefs.protected], "daily_limit_minutes": prefs.daily_focus_minutes, "tired": tired,
    }
    by_id = {w.task_id: w for w in work}
    placed.sort(key=lambda p: p.start)
    rows = [{"task_id": p.task_id, "title": by_id[p.task_id].title, "starts_at": p.start, "ends_at": p.end, "pinned": p.pinned,
             "rationale": "; ".join(dict.fromkeys(by_id[p.task_id].reasons)) + ("; fixed by you" if p.pinned else "")} for p in placed]
    schedule_id = None
    if persist:
        for s in db.scalars(select(Schedule).where(Schedule.status == "active")):
            s.status = "superseded"
        sched = Schedule(reason=reason, solver=solver, horizon_start=origin, horizon_end=end, report_json=json.dumps(report))
        db.add(sched)
        db.flush()
        for r in rows:
            b = ScheduleBlock(schedule_id=sched.id, task_id=r["task_id"], starts_at=r["starts_at"], ends_at=r["ends_at"],
                              pinned=r["pinned"], rationale=r["rationale"])
            db.add(b)
            db.flush()
            r["id"] = b.id
        db.commit()
        schedule_id = sched.id
    return {"id": schedule_id, "solver": solver, "reason": reason, "horizon_start": origin, "horizon_end": end, "blocks": rows, "report": report}


def occurrence_only(db: Session, start: datetime, end: datetime) -> list[tuple[datetime, datetime]]:
    return [(o.start, o.end) for o in occurrences(db, start, end)]


def serialize_active(db: Session) -> dict | None:
    s = active_schedule(db)
    if not s:
        return None
    rows = db.execute(select(ScheduleBlock, Task).join(Task, Task.id == ScheduleBlock.task_id)
                      .where(ScheduleBlock.schedule_id == s.id).order_by(ScheduleBlock.starts_at)).all()
    return {"id": s.id, "solver": s.solver, "reason": s.reason, "horizon_start": s.horizon_start, "horizon_end": s.horizon_end,
            "created_at": s.created_at, "report": json.loads(s.report_json),
            "blocks": [{"id": b.id, "task_id": t.id, "title": t.title, "module": t.module, "starts_at": b.starts_at, "ends_at": b.ends_at,
                        "status": "done" if t.completed else b.status, "pinned": b.pinned, "rationale": b.rationale} for b, t in rows]}


def alternatives(db: Session, now: datetime | None = None) -> list[dict]:
    """The same work under three intensities, so a trade-off can be seen before choosing it."""
    base = load(db)
    options = [("Lighter", {"daily_focus_minutes": max(60, int(base.daily_focus_minutes * 0.65))}),
               ("As set", {}),
               ("Push", {"daily_focus_minutes": min(720, int(base.daily_focus_minutes * 1.35))})]
    out = []
    for name, change in options:
        r = build_schedule(db, now=now, persist=False, overrides=change, seconds=2.0)
        out.append({"name": name, "overrides": change, "scheduled_minutes": r["report"]["scheduled_minutes"],
                    "shortfall_minutes": r["report"]["shortfall_minutes"], "at_risk": r["report"]["at_risk"], "blocks": r["blocks"]})
    return out


def pin_block(db: Session, task: Task, start: datetime, minutes: int) -> ScheduleBlock:
    """Fix work at a chosen time. Refuses to overlap a commitment."""
    end = start + timedelta(minutes=minutes)
    if any(start < e and s < end for s, e in occurrence_only(db, start, end)):
        raise ValueError("that time overlaps a commitment in your calendar")
    sched = active_schedule(db)
    if sched is None:
        sched = Schedule(reason="pinned", solver="manual", horizon_start=utcnow(), horizon_end=end)
        db.add(sched)
        db.flush()
    for b in db.scalars(select(ScheduleBlock).where(ScheduleBlock.schedule_id == sched.id, ScheduleBlock.pinned.is_(True),
                                                    ScheduleBlock.starts_at < end, ScheduleBlock.ends_at > start)):
        if b.task_id != task.id:
            raise ValueError("that time is already fixed for something else")
        db.delete(b)
    block = ScheduleBlock(schedule_id=sched.id, task_id=task.id, starts_at=start, ends_at=end, pinned=True, rationale="fixed by you")
    db.add(block)
    db.commit()
    return block


def add_dependency(db: Session, task_id: int, depends_on_id: int) -> TaskDependency:
    if task_id == depends_on_id:
        raise ValueError("a task cannot depend on itself")
    if not db.get(Task, task_id) or not db.get(Task, depends_on_id):
        raise ValueError("task not found")
    edges = defaultdict(set)
    for d in db.scalars(select(TaskDependency)):
        edges[d.task_id].add(d.depends_on_id)
    stack, seen = [depends_on_id], set()
    while stack:
        x = stack.pop()
        if x == task_id:
            raise ValueError("that would make the tasks wait for each other")
        if x not in seen:
            seen.add(x)
            stack.extend(edges[x])
    row = db.scalar(select(TaskDependency).where(TaskDependency.task_id == task_id, TaskDependency.depends_on_id == depends_on_id))
    if row is None:
        row = TaskDependency(task_id=task_id, depends_on_id=depends_on_id)
        db.add(row)
        db.commit()
    return row
