"""The only code through which the assistant can read or change anything.

Every tool has a typed argument schema. A model or a rule can ask for a tool, but its
arguments are validated here, and every change is logged with what is needed to undo it.
"""
from __future__ import annotations

import json
from collections.abc import Callable
from dataclasses import dataclass
from datetime import date, datetime, timedelta

from pydantic import BaseModel, ConfigDict, Field, ValidationError, field_validator
from sqlalchemy import select
from sqlalchemy.orm import Session

from ..academic_models import Assessment
from ..context_models import TrainingRecord
from ..models import CalendarEvent, StudySession, Task, UserStateInput
from ..os_models import AcademicModule, AuditLog, MemoryItem, Project
from ..services import memory, scheduler
from ..services.calendar import occurrences, validate_rrule
from ..services.compute import compute
from ..services.learning import topic_states
from ..timeutil import local_now, to_local, utcnow

MODELS = {c.__tablename__: c for c in (Task, CalendarEvent, Assessment, Project, MemoryItem, StudySession, TrainingRecord, UserStateInput, AcademicModule)}


class Args(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    @field_validator("*", mode="after")
    @classmethod
    def _aware(cls, v):
        return to_local(v) if isinstance(v, datetime) else v


class NoArgs(Args):
    pass


class AddTask(Args):
    title: str = Field(min_length=2, max_length=240)
    minutes: int = Field(default=45, ge=5, le=2400)
    priority: int = Field(default=3, ge=1, le=5)
    deadline: datetime | None = None
    not_before: datetime | None = None
    module: str | None = Field(default=None, max_length=120)
    topic: str | None = Field(default=None, max_length=160)


class AddEvent(Args):
    title: str = Field(min_length=2, max_length=240)
    starts_at: datetime
    ends_at: datetime
    recurrence: str | None = None
    travel_minutes: int = Field(default=0, ge=0, le=240)

    @field_validator("recurrence")
    @classmethod
    def _rule(cls, v):
        return validate_rrule(v) if v else None


class AddAssessment(Args):
    title: str = Field(min_length=2, max_length=255)
    module: str = Field(min_length=1, max_length=120)
    kind: str = Field(default="coursework", max_length=80)
    deadline: datetime | None = None
    weight_percent: float | None = Field(default=None, ge=0, le=100)
    work_minutes: int | None = Field(default=None, ge=15, le=6000)


class TaskRef(Args):
    task_id: int


class UpdateTask(TaskRef):
    title: str | None = Field(default=None, min_length=2, max_length=240)
    minutes: int | None = Field(default=None, ge=5, le=2400)
    priority: int | None = Field(default=None, ge=1, le=5)
    deadline: datetime | None = None


class MoveTask(TaskRef):
    window_start: datetime
    window_end: datetime
    minutes: int | None = Field(default=None, ge=15, le=480)


class EventRef(Args):
    event_id: int


class Remember(Args):
    subject: str = Field(min_length=1, max_length=200)
    relation: str = Field(min_length=1, max_length=80)
    value: str = Field(min_length=1, max_length=1000)
    entity_type: str = "observation"


class HardTopic(Args):
    topic: str = Field(min_length=2, max_length=160)
    module: str | None = None


class State(Args):
    energy: int | None = Field(default=None, ge=1, le=5)
    focus: int | None = Field(default=None, ge=1, le=5)


class Session_(Args):
    task_id: int | None = None
    module: str | None = None
    topic: str | None = None
    minutes: int = Field(default=45, ge=5, le=480)


class Range(Args):
    start: date
    end: date


class Query(Args):
    query: str = Field(min_length=2, max_length=500)


class Compute(Args):
    op: str = Field(pattern="^(evaluate|dimensions|simplify|differentiate|integrate|solve|equivalent|matrix|ode)$")
    fields: dict = {}


class AssessmentRef(Args):
    assessment_id: int


class Score(AssessmentRef):
    score_percent: float = Field(ge=0, le=100)


@dataclass
class Outcome:
    text: str
    data: object = None
    created: list = None      # [(table, id)]
    before: list = None       # [(table, id, {column: old value})]


@dataclass(frozen=True)
class Tool:
    name: str
    args: type[Args]
    risk: str                 # read | low | confirm
    run: Callable
    describe: Callable
    help: str


TOOLS: dict[str, Tool] = {}


def tool(name: str, args: type[Args], risk: str, describe: Callable, help: str):
    def register(fn):
        TOOLS[name] = Tool(name, args, risk, fn, describe, help)
        return fn
    return register


def fmt(t: datetime | None) -> str:
    if t is None:
        return "no date"
    t = to_local(t)
    return f"{t:%a} {t.day} {t:%b} {t:%H:%M}"


def _title(db, table, rid) -> str:
    row = db.get(MODELS[table], rid)
    if row is None:
        raise ValueError(f"item {rid} no longer exists")
    return getattr(row, "title", None) or getattr(row, "name", str(rid))


def _task(db, rid) -> Task:
    row = db.get(Task, rid)
    if row is None:
        raise ValueError("that task no longer exists")
    return row


def _dump(v):
    return v.isoformat() if isinstance(v, (datetime, date)) else getattr(v, "value", v)


def _change(row, **new) -> tuple:
    old = {k: _dump(getattr(row, k)) for k in new}
    for k, v in new.items():
        setattr(row, k, v)
    return (row.__tablename__, row.id, old)


@tool("add_task", AddTask, "low", lambda db, a: f"Add task “{a.title}”, {a.minutes} min" + (f", due {fmt(a.deadline)}" if a.deadline else ""), "Create a task.")
def _add_task(db, a):
    row = Task(title=a.title, duration_minutes=a.minutes, priority=a.priority, deadline=a.deadline, not_before=a.not_before, module=a.module, topic=a.topic, source="assistant")
    db.add(row)
    db.flush()
    return Outcome(f"Added “{a.title}” ({a.minutes} min{', due ' + fmt(a.deadline) if a.deadline else ''}).", {"task_id": row.id}, [("tasks", row.id)])


def _event_text(db, a):
    rep = f", repeating ({a.recurrence.replace('FREQ=WEEKLY;BYDAY=', 'weekly on ').replace('FREQ=', '').lower()})" if a.recurrence else ""
    return f"Add “{a.title}” {fmt(a.starts_at)}–{a.ends_at:%H:%M}{rep}"


@tool("add_event", AddEvent, "low", _event_text, "Add a fixed commitment. recurrence is an RFC 5545 RRULE.")
def _add_event(db, a):
    if a.ends_at <= a.starts_at:
        raise ValueError("the event must end after it starts")
    if db.scalar(select(CalendarEvent).where(CalendarEvent.title == a.title, CalendarEvent.starts_at == a.starts_at, CalendarEvent.ends_at == a.ends_at)):
        return Outcome(f"“{a.title}” is already in your calendar.")
    clash = [o.title for o in occurrences(db, a.starts_at, a.ends_at)]
    row = CalendarEvent(title=a.title, starts_at=a.starts_at, ends_at=a.ends_at, recurrence=a.recurrence, travel_minutes=a.travel_minutes, source="assistant")
    db.add(row)
    db.flush()
    return Outcome(f"Added “{a.title}”, {fmt(a.starts_at)}–{a.ends_at:%H:%M}." + (f" It overlaps {', '.join(clash)}." if clash else ""), {"event_id": row.id}, [("calendar_events", row.id)])


@tool("add_assessment", AddAssessment, "low",
      lambda db, a: f"Record {a.kind} “{a.title}” for {a.module}, due {fmt(a.deadline)}" + (f", and {a.work_minutes / 60:g} h of work towards it" if a.work_minutes else ""),
      "Record an assessment, optionally with a task for the work.")
def _add_assessment(db, a):
    row = Assessment(title=a.title, module=a.module, assessment_type=a.kind, deadline=a.deadline, weight_percent=a.weight_percent, status="manual")
    from ..models import ProvenanceType
    row.provenance_type = ProvenanceType.FACT
    db.add(row)
    db.flush()
    created = [("assessments", row.id)]
    if a.work_minutes:
        t = Task(title=f"Work on {a.title}", module=a.module, duration_minutes=a.work_minutes, priority=4, deadline=a.deadline, assessment_id=row.id, source="assistant")
        db.add(t)
        db.flush()
        created.append(("tasks", t.id))
    return Outcome(f"Recorded “{a.title}” ({a.module}), due {fmt(a.deadline)}.", {"assessment_id": row.id}, created)


@tool("complete_task", TaskRef, "low", lambda db, a: f"Mark “{_title(db, 'tasks', a.task_id)}” as done", "Mark a task complete.")
def _complete(db, a):
    t = _task(db, a.task_id)
    return Outcome(f"Marked “{t.title}” as done.", {"task_id": t.id}, before=[_change(t, completed=True, completed_at=utcnow())])


@tool("update_task", UpdateTask, "confirm", lambda db, a: f"Change “{_title(db, 'tasks', a.task_id)}”: " + ", ".join(
    f"{k} → {fmt(v) if isinstance(v, datetime) else v}" for k, v in a.model_dump(exclude_none=True).items() if k != "task_id"), "Change a task's title, estimate, priority or deadline.")
def _update(db, a):
    t, new = _task(db, a.task_id), a.model_dump(exclude_none=True, exclude={"task_id"})
    if "minutes" in new:
        new["duration_minutes"] = new.pop("minutes")
    if not new:
        raise ValueError("nothing to change")
    return Outcome(f"Updated “{t.title}”.", {"task_id": t.id}, before=[_change(t, **new)])


@tool("delete_task", TaskRef, "confirm", lambda db, a: f"Delete task “{_title(db, 'tasks', a.task_id)}”", "Delete a task.")
def _delete_task(db, a):
    t = _task(db, a.task_id)
    snap = {c.key: _dump(getattr(t, c.key)) for c in Task.__table__.columns}
    title = t.title
    db.delete(t)
    db.flush()
    return Outcome(f"Deleted “{title}”.", before=[("tasks", a.task_id, {"__deleted__": snap})])


@tool("delete_event", EventRef, "confirm", lambda db, a: f"Delete “{_title(db, 'calendar_events', a.event_id)}” from the calendar", "Delete a calendar event (all repeats).")
def _delete_event(db, a):
    e = db.get(CalendarEvent, a.event_id)
    if e is None:
        raise ValueError("that event no longer exists")
    snap, title = {c.key: _dump(getattr(e, c.key)) for c in CalendarEvent.__table__.columns}, e.title
    db.delete(e)
    db.flush()
    return Outcome(f"Deleted “{title}”.", before=[("calendar_events", a.event_id, {"__deleted__": snap})])


def find_slot(db: Session, a: MoveTask, now: datetime) -> tuple[datetime, int]:
    """First opening in the window that avoids commitments, protected time and other fixed work."""
    from ..os_models import ScheduleBlock
    from ..services.prefs import load

    t = _task(db, a.task_id)
    minutes = a.minutes or min(max(15, t.duration_minutes), 120)
    lo, hi = max(a.window_start, now), a.window_end
    prefs = load(db)
    exact = (a.window_end - a.window_start) <= timedelta(minutes=minutes)
    busy = [(o.start, o.end) for o in occurrences(db, lo, hi)]
    if not exact:
        busy = scheduler.busy_intervals(db, lo, hi, prefs)
    current = scheduler.active_schedule(db)
    if current:
        busy += [(b.starts_at, b.ends_at) for b in db.scalars(select(ScheduleBlock).where(
            ScheduleBlock.schedule_id == current.id, ScheduleBlock.pinned.is_(True), ScheduleBlock.task_id != a.task_id))]
    best, cursor = None, lo + timedelta(minutes=-lo.minute % 15, seconds=-lo.second, microseconds=-lo.microsecond)
    for s, e in sorted([(to_local(s), to_local(e)) for s, e in busy if e > lo and s < hi] + [(hi, hi)]):
        gap = int((min(s, hi) - cursor).total_seconds() // 60)
        if gap >= minutes or (gap >= 30 and best is None and not exact):
            best = (cursor, min(gap // 15 * 15, minutes))
            if gap >= minutes:
                break
        cursor = max(cursor, e)
    if best is None:
        raise ValueError(f"there is no free time for “{t.title}” between {fmt(lo)} and {hi:%H:%M}")
    return best


def _move_text(db, a):
    start, minutes = find_slot(db, a, local_now())
    return f"Fix “{_title(db, 'tasks', a.task_id)}” at {fmt(start)} for {minutes} min"


@tool("move_task", MoveTask, "confirm", _move_text, "Fix work on a task inside a time window.")
def _move(db, a):
    start, minutes = find_slot(db, a, local_now())
    t = _task(db, a.task_id)
    if t.deadline and start + timedelta(minutes=minutes) > t.deadline:
        raise ValueError(f"that is after its deadline, {fmt(t.deadline)}")
    change = _change(t, not_before=None)
    sched = scheduler.active_schedule(db)
    if sched:
        from ..os_models import ScheduleBlock
        for b in db.scalars(select(ScheduleBlock).where(ScheduleBlock.schedule_id == sched.id, ScheduleBlock.task_id == t.id, ScheduleBlock.pinned.is_(True),
                                                        ScheduleBlock.starts_at > utcnow())):
            db.delete(b)
    scheduler.pin_block(db, t, start, minutes)
    return Outcome(f"Fixed “{t.title}” at {fmt(start)} for {minutes} min.", {"task_id": t.id}, before=[change])


@tool("replan", NoArgs, "low", lambda db, a: "Rebuild the schedule around this", "Rebuild the rolling schedule.")
def _replan(db, a):
    r = scheduler.build_schedule(db, reason="assistant")
    rep = r["report"]
    text = f"Planned {len(r['blocks'])} block(s), {rep['scheduled_minutes'] / 60:.1f} h."
    if rep["missed"]:
        text += f" {len(rep['missed'])} missed block(s) were rescheduled."
    for x in rep["at_risk"][:3]:
        text += f" “{x['title']}”: {x['why']}" + (f" ({x['missing_minutes']} min short)." if x["missing_minutes"] > 0 else ".")
    return Outcome(text, {"schedule_id": r["id"], "report": rep})


@tool("remember", Remember, "low", lambda db, a: f"Remember: {a.subject} — {a.relation.replace('_', ' ')} — {a.value}", "Store something the user stated about a person, preference, goal or decision.")
def _remember(db, a):
    m = memory.remember(db, subject=a.subject, predicate=a.relation, value=a.value, entity_type=a.entity_type)
    note = " This conflicts with something I already had; see Memory." if m.status == "conflict" else ""
    return Outcome("Noted." + note, memory.serialize(m), [("memory_items", m.id)])


@tool("report_hard_topic", HardTopic, "low", lambda db, a: f"Note that you find {a.topic} hard (your own report, not a test result)", "Record that the user says a topic is hard.")
def _hard(db, a):
    from ..models import ProvenanceType
    m = memory.remember(db, subject=a.topic, predicate="self_reported_difficulty", value="hard" + (f" in {a.module}" if a.module else ""), entity_type="topic",
                        provenance=ProvenanceType.USER_ESTIMATE, confidence=None)
    return Outcome(f"Noted that {a.topic} feels hard.", created=[("memory_items", m.id)])


@tool("log_state", State, "low", lambda db, a: f"Log energy {a.energy or '–'}/5, focus {a.focus or '–'}/5", "Log energy and focus.")
def _state(db, a):
    if a.energy is None and a.focus is None:
        raise ValueError("give an energy or focus rating")
    row = UserStateInput(observed_at=utcnow(), energy=a.energy, focus=a.focus, source="assistant")
    db.add(row)
    db.flush()
    return Outcome("Logged.", created=[("user_state_inputs", row.id)])


@tool("start_session", Session_, "low", lambda db, a: "Start a focus session", "Start a study session.")
def _start(db, a):
    open_ = db.scalar(select(StudySession).where(StudySession.actual_start.is_not(None), StudySession.ended_at.is_(None)))
    if open_:
        raise ValueError("a session is already running; finish it first")
    t = _task(db, a.task_id) if a.task_id else None
    row = StudySession(task_id=a.task_id, module=a.module or (t.module if t else None), topic=a.topic or (t.topic if t else None), planned_minutes=a.minutes, actual_start=utcnow(), source="assistant")
    db.add(row)
    db.flush()
    return Outcome(f"Session started{f' on “{t.title}”' if t else ''}. {a.minutes} minutes.", {"session_id": row.id}, [("study_sessions", row.id)])


@tool("finish_session", NoArgs, "low", lambda db, a: "Finish the running session", "End the running study session.")
def _finish(db, a):
    s = db.scalar(select(StudySession).where(StudySession.actual_start.is_not(None), StudySession.ended_at.is_(None)).order_by(StudySession.id.desc()))
    if s is None:
        raise ValueError("no session is running")
    change = _change(s, ended_at=utcnow(), completed=True)
    return Outcome(f"Session finished: {int((s.ended_at - s.actual_start).total_seconds() // 60)} minutes recorded.", {"session_id": s.id}, before=[change])


@tool("record_score", Score, "low", lambda db, a: f"Record {a.score_percent:g}% for “{_title(db, 'assessments', a.assessment_id)}”", "Record a mark.")
def _score(db, a):
    row = db.get(Assessment, a.assessment_id)
    if row is None:
        raise ValueError("that assessment does not exist")
    return Outcome(f"Recorded {a.score_percent:g}% for “{row.title}”.", before=[_change(row, score_percent=a.score_percent)])


@tool("plan_coursework", AssessmentRef, "confirm",
      lambda db, a: f"Create a project for “{_title(db, 'assessments', a.assessment_id)}” with its requirements and milestones", "Turn an assessment into a project with traced requirements and tasks.")
def _plan_cw(db, a):
    from ..services.coursework import create_project
    row = db.get(Assessment, a.assessment_id)
    if row is None:
        raise ValueError("that assessment does not exist")
    p = create_project(db, row)
    tasks = db.scalars(select(Task.id).where(Task.project_id == p.id)).all()
    return Outcome(f"Created the project “{p.name}” with {len(tasks)} tasks.", {"project_id": p.id}, [("tasks", t) for t in tasks] + [("projects", p.id)])


@tool("list_deadlines", Range, "read", lambda db, a: "Look up deadlines", "Tasks and assessments due in a date range.")
def _deadlines(db, a):
    lo, hi = to_local(datetime(a.start.year, a.start.month, a.start.day)), to_local(datetime(a.end.year, a.end.month, a.end.day)) + timedelta(days=1)
    rows = [(x.deadline, x.title, "assessment") for x in db.scalars(select(Assessment).where(Assessment.deadline >= lo, Assessment.deadline < hi, Assessment.score_percent.is_(None)))]
    rows += [(x.deadline, x.title, "task") for x in db.scalars(select(Task).where(Task.deadline >= lo, Task.deadline < hi, Task.completed.is_(False)))]
    rows.sort()
    if not rows:
        return Outcome("Nothing recorded is due in that period.", [])
    return Outcome("\n".join(f"- {fmt(d)}: {t}" + (" (assessment)" if k == "assessment" else "") for d, t, k in rows), [{"due": d, "title": t, "kind": k} for d, t, k in rows])


@tool("show_schedule", Range, "read", lambda db, a: "Look up the schedule", "Commitments and planned work in a date range.")
def _show(db, a):
    lo, hi = to_local(datetime(a.start.year, a.start.month, a.start.day)), to_local(datetime(a.end.year, a.end.month, a.end.day)) + timedelta(days=1)
    rows = [(o.start, o.end, o.title) for o in occurrences(db, lo, hi)]
    plan = scheduler.serialize_active(db)
    rows += [(to_local(b["starts_at"]), to_local(b["ends_at"]), b["title"] + " (work)") for b in (plan or {"blocks": []})["blocks"]
             if lo <= b["starts_at"] < hi and b["status"] == "planned"]
    rows.sort()
    if not rows:
        return Outcome("Nothing is scheduled then." + ("" if plan else " There is no plan yet; say “plan my week”."), [])
    return Outcome("\n".join(f"- {fmt(s)}–{e:%H:%M} {t}" for s, e, t in rows), len(rows))


@tool("learning_status", NoArgs, "read", lambda db, a: "Look up learning evidence", "What the evidence says about each topic.")
def _learning(db, a):
    rows = [r for r in topic_states(db) if r["state"] not in {"demonstrated", "never_studied"}]
    if not rows:
        return Outcome("There is no tested topic yet, so I can't say what is weak. Try “quiz me on …”.", [])
    return Outcome("\n".join(f"- {r['topic']} ({r['module']}): {r['state'].replace('_', ' ')} — {r['reasons'][0]}" for r in rows[:8]), rows[:8])


@tool("search_memory", Query, "read", lambda db, a: "Look up memory", "Search what is remembered.")
def _recall(db, a):
    rows = memory.recall(db, a.query)
    return Outcome("\n".join(f"- {m.subject}: {m.predicate.replace('_', ' ')} {m.value}" + (" (conflicting)" if m.status == "conflict" else "") for m in rows) or "I have nothing recorded about that.", [memory.serialize(m) for m in rows])


@tool("compute", Compute, "read", lambda db, a: "Calculate", "Safe maths: evaluate with units, solve, integrate, check dimensions or working.")
def _compute(db, a):
    r = compute(a.op, **a.fields)
    if not r.get("ok"):
        raise ValueError(r["error"])
    return Outcome(r.get("text", ""), r)


def validate(name: str, args: dict) -> tuple[Tool, Args]:
    if name not in TOOLS:
        raise ValueError(f"unknown tool {name!r}")
    t = TOOLS[name]
    try:
        return t, t.args.model_validate(args)
    except ValidationError as exc:
        e = exc.errors()[0]
        raise ValueError(f"{name}: {'.'.join(map(str, e['loc'])) or 'arguments'} — {e['msg']}") from exc


def execute(db: Session, name: str, args: dict, actor: str) -> dict:
    """Run one tool, then record what happened and how to reverse it."""
    t, a = validate(name, args)
    out = t.run(db, a)
    log_id = None
    if t.risk != "read":
        undo = {"created": out.created or [], "before": out.before or []}
        row = AuditLog(actor=actor, tool=name, args_json=a.model_dump_json(), result=out.text, undo_json=json.dumps(undo) if out.created or out.before else None)
        db.add(row)
        db.commit()
        log_id = row.id
    return {"tool": name, "text": out.text, "data": out.data, "audit_id": log_id}


def _load(model, col, v):
    kind = str(model.__table__.columns[col].type).upper()
    if v is not None and "DATETIME" in kind:
        return datetime.fromisoformat(v)
    if v is not None and col == "provenance_type":
        from ..models import ProvenanceType
        return ProvenanceType(v)
    return v


def undo(db: Session, log: AuditLog) -> str:
    if log.undone or not log.undo_json:
        raise ValueError("that cannot be undone")
    u = json.loads(log.undo_json)
    for table, rid, old in u["before"]:
        model = MODELS[table]
        if "__deleted__" in old:
            db.add(model(**{k: _load(model, k, v) for k, v in old["__deleted__"].items()}))
        elif (row := db.get(model, rid)) is not None:
            for k, v in old.items():
                setattr(row, k, _load(model, k, v))
    for table, rid in u["created"]:
        if (row := db.get(MODELS[table], rid)) is not None:
            db.delete(row)
    log.undone = True
    db.commit()
    return f"Undone: {log.result}"
