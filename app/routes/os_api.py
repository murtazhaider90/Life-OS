"""API for the 1.0 systems."""
from __future__ import annotations

import json
import mimetypes
import time
from datetime import date, datetime, timedelta
from pathlib import Path

from fastapi import APIRouter, Depends, File, HTTPException, UploadFile
from fastapi.responses import FileResponse, Response
from pydantic import BaseModel, Field, field_validator
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from ..academic_models import Assessment, LearningObjective
from ..assistant import agent
from ..assistant.tools import undo
from ..config import get_settings
from ..db import database_path, get_db
from ..migrations import LATEST
from ..models import CalendarEvent, CourseChunk, CourseDocument, StudyAttempt, StudySession, Task
from ..os_models import AcademicModule, ActionProposal, AuditLog, IndexedFile, Job, MemoryItem, Nudge, Project, ProjectItem, Question, ScheduleBlock, TaskDependency, WatchedFolder
from ..schemas import _must_be_timezone_aware
from ..security import require_local_or_token
from ..platform_models import Tracker
from ..services import adapt, backup, coursework, embeddings, grades, insights, memory, nudges, prefs, quiz, scheduler
from ..services.ai import ai_provider_status
from ..services.calendar import export_ics, import_ics, occurrences, validate_rrule
from ..services.compute import compute
from ..services.course_ingestion import scan_watched
from ..services.documents import tesseract_path
from ..services.jobs import enqueue
from ..services.learning import topic_states
from ..services.mathexpr import MathError
from ..services.rag import reindex, search_course
from ..timeutil import local_now, to_local, utcnow

router = APIRouter(prefix="/api", tags=["life-os"], dependencies=[Depends(require_local_or_token)])


def get_or_404(db: Session, model, rid, what: str = "item"):
    row = db.get(model, rid)
    if row is None:
        raise HTTPException(404, f"{what} not found")
    return row


class guard:
    """Turn a service's ValueError into a readable 422."""
    def __enter__(self):
        return self

    def __exit__(self, kind, exc, tb):
        if kind is not None and issubclass(kind, ValueError):
            raise HTTPException(422, str(exc)) from exc
        return False


# --- home -------------------------------------------------------------------
@router.get("/home")
def home(db: Session = Depends(get_db)):
    from ..services.briefing import morning_briefing

    now = local_now()
    start = now.replace(hour=0, minute=0, second=0, microsecond=0)
    plan = scheduler.serialize_active(db)
    day = [{"kind": "event", "id": o.event_id, "title": o.title, "starts_at": o.start, "ends_at": o.end} for o in occurrences(db, start, start + timedelta(days=1))]
    day += [{"kind": "work", **b} for b in (plan or {"blocks": []})["blocks"] if start <= b["starts_at"] < start + timedelta(days=1)]
    soon = now + timedelta(days=21)
    due = [{"kind": "assessment", "id": a.id, "title": a.title, "module": a.module, "due": a.deadline} for a in db.scalars(
        select(Assessment).where(Assessment.deadline >= now, Assessment.deadline < soon, Assessment.score_percent.is_(None)))]
    due += [{"kind": "task", "id": t.id, "title": t.title, "module": t.module, "due": t.deadline, "overdue": t.deadline < now} for t in db.scalars(
        select(Task).where(Task.completed.is_(False), Task.deadline < soon, Task.assessment_id.is_(None)))]
    running = db.scalar(select(StudySession).where(StudySession.actual_start.is_not(None), StudySession.ended_at.is_(None)).order_by(StudySession.id.desc()))
    brief = morning_briefing(db, now.date(), as_of=now)
    states = topic_states(db)
    projects = db.scalars(select(Project).where(Project.status == "active").order_by(Project.deadline.is_(None), Project.deadline).limit(5)).all()
    return {
        "now": now, "next_action": brief["next_action"], "context": brief["context"], "day": sorted(day, key=lambda x: x["starts_at"]),
        "has_plan": plan is not None, "report": plan["report"] if plan else None, "due": sorted(due, key=lambda x: x["due"])[:8],
        "nudges": [nudges.serialize(n) for n in nudges.refresh(db)[:3]],
        "session": {"id": running.id, "task_id": running.task_id, "title": (db.get(Task, running.task_id).title if running.task_id else running.topic or "Focus session"),
                    "started_at": running.actual_start, "planned_minutes": running.planned_minutes} if running else None,
        "sleep": sleep_today(db), "trackers": [adapt.tracker_view(db, t, 14) for t in db.scalars(select(Tracker).where(Tracker.active.is_(True)))],
        "learning": {k: sum(s["state"] == k for s in states) for k in ("misunderstood", "weak", "retrieval_due", "demonstrated")} | {"topics": len(states)},
        "projects": [project_row(db, p) for p in projects],
        "setup": {"tasks": db.scalar(select(func.count(Task.id))), "events": db.scalar(select(func.count(CalendarEvent.id))), "documents": db.scalar(select(func.count(CourseDocument.id)))},
    }


def sleep_today(db: Session) -> dict | None:
    from ..services.sleep import nights, today_effect

    last = next((n for n in nights(db, 2) if n["day"] == local_now().date()), None)
    effect = today_effect(db, prefs.load(db))
    return {"minutes": last["minutes"], "effect": effect["text"] if effect else None} if last else None


# --- assistant --------------------------------------------------------------
class Say(BaseModel):
    text: str = Field(min_length=1, max_length=4000)
    conversation: str = Field(default="default", max_length=64)
    selected_text: str | None = Field(default=None, max_length=20000)


class Approve(BaseModel):
    only: list[int] | None = None
    conversation: str = Field(default="default", max_length=64)


@router.post("/assistant/say")
def say(p: Say, db: Session = Depends(get_db)):
    with guard():
        return agent.respond(db, p.text, conversation=p.conversation, selected=p.selected_text)


@router.get("/assistant/proposals")
def proposals(db: Session = Depends(get_db)):
    return [agent.serialize(p) for p in db.scalars(select(ActionProposal).where(ActionProposal.status == "pending", ActionProposal.expires_at > utcnow()).order_by(ActionProposal.id.desc()).limit(10))]


@router.post("/assistant/proposals/{pid}/approve")
def approve(pid: int, p: Approve, db: Session = Depends(get_db)):
    with guard():
        return agent.approve(db, get_or_404(db, ActionProposal, pid, "proposal"), p.only, p.conversation)


@router.post("/assistant/proposals/{pid}/reject")
def reject(pid: int, db: Session = Depends(get_db)):
    agent.reject(db, get_or_404(db, ActionProposal, pid, "proposal"))
    return {"ok": True}


@router.get("/assistant/history")
def history(db: Session = Depends(get_db)):
    return agent.recent_audit(db)


@router.post("/assistant/history/{aid}/undo")
def undo_one(aid: int, db: Session = Depends(get_db)):
    with guard():
        text = undo(db, get_or_404(db, AuditLog, aid))
    agent.refresh_plan(db, {"add_task"})
    return {"text": text}


@router.get("/nudges/next")
def next_nudge(db: Session = Depends(get_db)):
    nudges.CLOCK["seen"] = time.monotonic()
    nudges.refresh(db)
    n = nudges.deliverable(db)
    return nudges.serialize(n) if n else None


@router.post("/nudges/{nid}/{what}")
def nudge_action(nid: int, what: str, db: Session = Depends(get_db)):
    n = get_or_404(db, Nudge, nid)
    if what == "dismiss":
        n.status = "dismissed"
    elif what == "snooze":
        n.snooze_until = utcnow() + timedelta(hours=20)
    else:
        raise HTTPException(404, "unknown action")
    db.commit()
    return {"ok": True}


# --- planning ---------------------------------------------------------------
class PlanNow(BaseModel):
    overrides: dict | None = None


class TaskEdit(BaseModel):
    title: str | None = Field(default=None, min_length=1, max_length=240)
    module: str | None = Field(default=None, max_length=120)
    topic: str | None = Field(default=None, max_length=160)
    duration_minutes: int | None = Field(default=None, ge=5, le=2400)
    effort_high_minutes: int | None = Field(default=None, ge=5, le=6000)
    priority: int | None = Field(default=None, ge=1, le=5)
    deadline: datetime | None = None
    project_id: int | None = None
    completed: bool | None = None
    _tz = field_validator("deadline")(_must_be_timezone_aware)


class EventIn(BaseModel):
    title: str = Field(min_length=1, max_length=240)
    starts_at: datetime
    ends_at: datetime
    recurrence: str | None = None
    travel_minutes: int = Field(default=0, ge=0, le=240)
    _tz = field_validator("starts_at", "ends_at")(_must_be_timezone_aware)


class Pin(BaseModel):
    task_id: int
    starts_at: datetime
    minutes: int = Field(ge=15, le=480)
    _tz = field_validator("starts_at")(_must_be_timezone_aware)


@router.get("/schedule")
def schedule(start: date | None = None, days: int = 7, db: Session = Depends(get_db)):
    first = start or local_now().date()
    lo = to_local(datetime(first.year, first.month, first.day))
    hi = lo + timedelta(days=min(max(days, 1), 60))
    plan = scheduler.serialize_active(db)
    if plan:
        plan["blocks"] = [b for b in plan["blocks"] if lo <= b["starts_at"] < hi]
    return {"start": lo, "end": hi, "plan": plan, "events": [{"id": o.event_id, "title": o.title, "starts_at": o.start, "ends_at": o.end, "recurring": o.recurring} for o in occurrences(db, lo, hi)],
            "protected": prefs.load(db).protected}


@router.post("/schedule/build")
def build(p: PlanNow, db: Session = Depends(get_db)):
    with guard():
        if p.overrides:
            prefs.save(db, p.overrides)
        scheduler.build_schedule(db, reason="requested")
    return scheduler.serialize_active(db)


@router.get("/schedule/alternatives")
def options(db: Session = Depends(get_db)):
    return scheduler.alternatives(db)


@router.post("/schedule/pin")
def pin(p: Pin, db: Session = Depends(get_db)):
    with guard():
        scheduler.pin_block(db, get_or_404(db, Task, p.task_id, "task"), p.starts_at, p.minutes)
        scheduler.build_schedule(db, reason="pinned")
    return scheduler.serialize_active(db)


@router.post("/schedule/blocks/{bid}/{what}")
def block_action(bid: int, what: str, db: Session = Depends(get_db)):
    b = get_or_404(db, ScheduleBlock, bid, "block")
    if what in {"done", "missed"}:
        if what == "done" and b.status != "done":
            # Record the time as reported, so the remaining estimate stays honest.
            t = db.get(Task, b.task_id)
            db.add(StudySession(task_id=b.task_id, module=t.module, topic=t.topic, planned_start=b.starts_at, actual_start=b.starts_at, ended_at=b.ends_at,
                                planned_minutes=int((b.ends_at - b.starts_at).total_seconds() // 60), completed=True, source="block_marked_done"))
        b.status = what
    elif what in {"pin", "unpin"}:
        b.pinned = what == "pin"
    else:
        raise HTTPException(404, "unknown action")
    db.commit()
    return {"ok": True}


@router.patch("/tasks/{tid}")
def edit_task(tid: int, p: TaskEdit, db: Session = Depends(get_db)):
    t = get_or_404(db, Task, tid, "task")
    for k, v in p.model_dump(exclude_unset=True).items():
        if k in {"title", "duration_minutes", "priority", "completed"} and v is None:
            continue
        setattr(t, k, v)
    if p.completed is not None:
        t.completed_at = utcnow() if p.completed else None
    db.commit()
    return t


@router.delete("/tasks/{tid}")
def delete_task(tid: int, db: Session = Depends(get_db)):
    from ..assistant.tools import execute
    get_or_404(db, Task, tid, "task")
    return execute(db, "delete_task", {"task_id": tid}, "dashboard")


@router.get("/task-dependencies")
def deps(db: Session = Depends(get_db)):
    return db.scalars(select(TaskDependency)).all()


@router.post("/tasks/{tid}/depends-on/{other}")
def add_dep(tid: int, other: int, db: Session = Depends(get_db)):
    with guard():
        return scheduler.add_dependency(db, tid, other)


@router.delete("/task-dependencies/{did}")
def del_dep(did: int, db: Session = Depends(get_db)):
    db.delete(get_or_404(db, TaskDependency, did))
    db.commit()
    return {"ok": True}


@router.post("/events")
def add_event(p: EventIn, db: Session = Depends(get_db)):
    with guard():
        rule = validate_rrule(p.recurrence) if p.recurrence else None
    if p.ends_at <= p.starts_at:
        raise HTTPException(422, "the event must end after it starts")
    row = CalendarEvent(**{**p.model_dump(), "recurrence": rule}, source="dashboard")
    db.add(row)
    db.commit()
    agent.refresh_plan(db, {"add_event"})
    return row


@router.delete("/events/{eid}")
def delete_event(eid: int, db: Session = Depends(get_db)):
    from ..assistant.tools import execute
    get_or_404(db, CalendarEvent, eid, "event")
    r = execute(db, "delete_event", {"event_id": eid}, "dashboard")
    agent.refresh_plan(db, {"delete_event"})
    return r


@router.post("/calendar/import")
async def calendar_import(file: UploadFile = File(...), db: Session = Depends(get_db)):
    data = await file.read(5 * 2 ** 20 + 1)
    if len(data) > 5 * 2 ** 20:
        raise HTTPException(413, "that calendar file is too large")
    with guard():
        return import_ics(db, data)


@router.get("/calendar/export.ics")
def calendar_export(db: Session = Depends(get_db)):
    return Response(export_ics(db), media_type="text/calendar", headers={"Content-Disposition": "attachment; filename=life-os.ics"})


# --- library ----------------------------------------------------------------
class FolderIn(BaseModel):
    path: str = Field(min_length=2, max_length=600)
    module: str | None = Field(default=None, max_length=120)
    academic_year: str | None = Field(default=None, max_length=30)
    watch: bool = False


class DocEdit(BaseModel):
    title: str | None = Field(default=None, min_length=1, max_length=255)
    module: str | None = Field(default=None, max_length=120)
    week: str | None = Field(default=None, max_length=40)
    topic: str | None = Field(default=None, max_length=160)
    document_type: str | None = Field(default=None, max_length=80)
    academic_year: str | None = Field(default=None, max_length=30)


def _safe_folder(raw: str) -> Path:
    path = Path(raw).expanduser()
    if not path.is_absolute() or not path.is_dir():
        raise HTTPException(422, "give the full path of a folder on this computer")
    path = path.resolve()
    if path == Path(path.anchor) or path == Path.home().resolve():
        raise HTTPException(422, "choose a specific course folder rather than a whole drive or home folder")
    return path


@router.post("/library/folders")
def add_folder(p: FolderIn, db: Session = Depends(get_db)):
    path = str(_safe_folder(p.path))
    if p.watch and not db.scalar(select(WatchedFolder).where(WatchedFolder.path == path)):
        db.add(WatchedFolder(path=path, module=p.module, academic_year=p.academic_year))
        db.commit()
    return job_row(enqueue(db, "import_folder", {"path": path, "module": p.module or None, "academic_year": p.academic_year}))


@router.get("/library/folders")
def folders(db: Session = Depends(get_db)):
    return db.scalars(select(WatchedFolder)).all()


@router.delete("/library/folders/{fid}")
def stop_watching(fid: int, db: Session = Depends(get_db)):
    db.delete(get_or_404(db, WatchedFolder, fid))
    db.commit()
    return {"ok": True}


@router.post("/library/scan")
def scan(db: Session = Depends(get_db)):
    return {"queued": scan_watched(db)}


@router.get("/library/failures")
def failures(db: Session = Depends(get_db)):
    return db.scalars(select(IndexedFile).where(IndexedFile.status == "failed").limit(200)).all()


@router.post("/library/reindex")
def do_reindex(db: Session = Depends(get_db)):
    return {"chunks": reindex(db)}


@router.post("/library/embed")
def do_embed(db: Session = Depends(get_db)):
    if not embeddings.configured():
        raise HTTPException(422, "no embedding model is configured")
    return job_row(enqueue(db, "embed_library", {}))


@router.patch("/library/documents/{did}")
def edit_document(did: int, p: DocEdit, db: Session = Depends(get_db)):
    from ..services.academic import analyse_document_structure
    from ..services.rag import index_chunk

    doc = get_or_404(db, CourseDocument, did, "document")
    before = doc.module
    for k, v in p.model_dump(exclude_unset=True).items():
        if k in {"title", "document_type"} and not v:
            continue
        setattr(doc, k, v or None)
    for c in db.scalars(select(CourseChunk).where(CourseChunk.document_id == did)):
        index_chunk(db, c, doc)
    for model in (LearningObjective, Assessment):
        for row in db.scalars(select(model).where(model.source_document_id == did)):
            if doc.module:
                row.module = doc.module
    db.commit()
    if doc.module and not before:
        analyse_document_structure(db, did)
    return doc


@router.get("/library/documents/{did}/text")
def document_text(did: int, db: Session = Depends(get_db)):
    doc = get_or_404(db, CourseDocument, did, "document")
    return {"document": doc, "has_file": bool(doc.stored_path and Path(doc.stored_path).is_file()),
            "chunks": [{"id": c.id, "page": c.page, "section": c.section, "kind": c.extraction, "content": c.content}
                       for c in db.scalars(select(CourseChunk).where(CourseChunk.document_id == did).order_by(CourseChunk.chunk_index))]}


@router.get("/library/documents/{did}/file")
def document_file(did: int, db: Session = Depends(get_db)):
    doc = get_or_404(db, CourseDocument, did, "document")
    path = Path(doc.stored_path) if doc.stored_path else None
    if path is None or not path.is_file():
        raise HTTPException(404, "the original file is not available")
    # Only formats a browser shows without running anything are displayed inline.
    inline = path.suffix.lower() in {".pdf", ".png", ".jpg", ".jpeg", ".txt"}
    kind = mimetypes.guess_type(path.name)[0] if inline else "application/octet-stream"
    return FileResponse(path, media_type=kind, filename=doc.original_filename, content_disposition_type="inline" if inline else "attachment",
                        headers={"Content-Security-Policy": "frame-ancestors 'self'" if path.suffix.lower() == ".pdf" else "sandbox; default-src 'none'"})


# --- jobs -------------------------------------------------------------------
def job_row(j: Job) -> dict:
    return {"id": j.id, "kind": j.kind, "status": j.status, "done": j.done, "total": j.total, "message": j.message, "created_at": j.created_at, "results": json.loads(j.results_json)}


@router.get("/jobs")
def jobs(db: Session = Depends(get_db)):
    return [job_row(j) for j in db.scalars(select(Job).order_by(Job.id.desc()).limit(10))]


@router.post("/jobs/{jid}/cancel")
def cancel(jid: int, db: Session = Depends(get_db)):
    j = get_or_404(db, Job, jid, "job")
    if j.status in {"queued", "running"}:
        j.status = "cancelled" if j.status == "queued" else "cancelling"
        db.commit()
    return job_row(j)


# --- learning ---------------------------------------------------------------
class QuizIn(BaseModel):
    topic: str = Field(min_length=2, max_length=160)
    module: str | None = None
    count: int = Field(default=5, ge=1, le=20)


class AnswerIn(BaseModel):
    answer: str = Field(default="", max_length=4000)
    confidence: int | None = Field(default=None, ge=1, le=5)
    hints_used: int = Field(default=0, ge=0, le=10)
    seconds: int | None = Field(default=None, ge=0, le=86400)
    self_mark: bool | None = None


class ComputeIn(BaseModel):
    op: str = Field(pattern="^(evaluate|dimensions|simplify|differentiate|integrate|solve|equivalent|matrix|ode)$")
    fields: dict


@router.get("/learning/states")
def states(module: str | None = None, db: Session = Depends(get_db)):
    return topic_states(db, module=module)


@router.post("/quiz")
def new_quiz(p: QuizIn, db: Session = Depends(get_db)):
    with guard():
        return quiz.make_quiz(db, topic=p.topic, module=p.module or None, count=p.count)


@router.get("/quiz/{qid}/hint/{n}")
def get_hint(qid: int, n: int, db: Session = Depends(get_db)):
    return {"hint": quiz.hint(get_or_404(db, Question, qid, "question"), n)}


@router.post("/quiz/{qid}/answer")
def answer(qid: int, p: AnswerIn, db: Session = Depends(get_db)):
    q = get_or_404(db, Question, qid, "question")
    try:
        return quiz.grade(db, q, p.answer, confidence=p.confidence, hints_used=p.hints_used, seconds=p.seconds, self_mark=p.self_mark)
    except MathError as exc:
        raise HTTPException(422, str(exc)) from exc


@router.get("/quiz/history")
def quiz_history(db: Session = Depends(get_db)):
    rows = db.execute(select(StudyAttempt, Question).join(Question, Question.id == StudyAttempt.question_id).order_by(StudyAttempt.id.desc()).limit(50)).all()
    return [{"at": a.attempted_at, "topic": q.topic, "prompt": q.prompt, "correct": a.correct_count == 1, "error": a.error_type} for a, q in rows]


@router.post("/compute")
def do_compute(p: ComputeIn):
    r = compute(p.op, **p.fields)
    if not r.get("ok"):
        raise HTTPException(422, r["error"])
    return r


@router.get("/topics/map")
def topic_map(module: str, topic: str, db: Session = Depends(get_db)):
    return memory.neighbourhood(db, module, topic)


# --- curriculum and grades --------------------------------------------------
class ModuleIn(BaseModel):
    name: str = Field(min_length=1, max_length=120)
    code: str | None = Field(default=None, max_length=30)
    credits: float | None = Field(default=None, gt=0, le=240)
    academic_year: str | None = Field(default=None, max_length=30)
    study_year: int | None = Field(default=None, ge=0, le=8)
    semester: str | None = Field(default=None, max_length=30)
    pass_mark: float | None = Field(default=None, ge=0, le=100)
    target_mark: float | None = Field(default=None, ge=0, le=100)


class AssessmentEdit(BaseModel):
    title: str | None = Field(default=None, min_length=1, max_length=255)
    module: str | None = Field(default=None, min_length=1, max_length=120)
    deadline: datetime | None = None
    weight_percent: float | None = Field(default=None, ge=0, le=100)
    score_percent: float | None = Field(default=None, ge=0, le=100)
    hurdle_percent: float | None = Field(default=None, ge=0, le=100)
    _tz = field_validator("deadline")(_must_be_timezone_aware)


@router.get("/curriculum")
def curriculum(db: Session = Depends(get_db)):
    info = {m.name: m for m in db.scalars(select(AcademicModule))}
    docs, objs, tests, topics = {}, {}, {}, {}
    for d in db.scalars(select(CourseDocument).where(CourseDocument.superseded_by.is_(None)).order_by(CourseDocument.week, CourseDocument.title)):
        docs.setdefault(d.module or "", []).append({"id": d.id, "title": d.title, "week": d.week, "topic": d.topic, "type": d.document_type, "note": d.extraction_note})
    for o in db.scalars(select(LearningObjective)):
        objs.setdefault(o.module, []).append({"id": o.id, "topic": o.topic, "objective": o.objective, "document_id": o.source_document_id, "page": o.page})
    for a in db.scalars(select(Assessment).order_by(Assessment.deadline)):
        tests.setdefault(a.module, []).append({"id": a.id, "title": a.title, "deadline": a.deadline, "weight_percent": a.weight_percent, "score_percent": a.score_percent, "status": a.status})
    for s in topic_states(db):
        topics.setdefault(s["module"], []).append(s)
    out = []
    for name in sorted({*info, *docs, *objs, *tests, *topics} - {""}):
        have = {d["type"] for d in docs.get(name, [])}
        weeks = sorted({int(d["week"].split()[-1]) for d in docs.get(name, []) if d["week"] and d["week"].split()[-1].isdigit()})
        gaps = [f"Week {w}" for w in range(1, weeks[-1]) if w not in weeks] if weeks else []
        missing = [label for label, kinds in (("module handbook", {"handbook", "syllabus"}), ("lectures", {"lecture"}), ("tutorials", {"tutorial"}), ("past papers", {"past_paper"})) if not have & kinds]
        m = info.get(name)
        out.append({"name": name, "details": m, "documents": docs.get(name, []), "objectives": objs.get(name, []), "assessments": tests.get(name, []), "topics": topics.get(name, []),
                    "missing_weeks": gaps, "missing_kinds": missing})
    return {"modules": out, "unassigned": docs.get("", [])}


@router.put("/modules")
def save_module(p: ModuleIn, db: Session = Depends(get_db)):
    row = db.scalar(select(AcademicModule).where(AcademicModule.name == p.name)) or AcademicModule(name=p.name)
    for k, v in p.model_dump(exclude_unset=True).items():
        setattr(row, k, v)
    db.add(row)
    db.commit()
    return row


@router.patch("/assessments/{aid}")
def edit_assessment(aid: int, p: AssessmentEdit, db: Session = Depends(get_db)):
    row = get_or_404(db, Assessment, aid, "assessment")
    for k, v in p.model_dump(exclude_unset=True).items():
        if k in {"title", "module"} and v is None:
            continue
        setattr(row, k, v)
    row.status = "confirmed"  # the person has now checked these values
    db.commit()
    return row


@router.delete("/assessments/{aid}")
def delete_assessment(aid: int, db: Session = Depends(get_db)):
    db.delete(get_or_404(db, Assessment, aid, "assessment"))
    db.commit()
    return {"ok": True}


@router.get("/assessments/{aid}/plan")
def coursework_plan(aid: int, hours: float | None = None, db: Session = Depends(get_db)):
    if hours is not None and not 0.5 <= hours <= 300:
        raise HTTPException(422, "hours must be between 0.5 and 300")
    return coursework.execution_plan(db, get_or_404(db, Assessment, aid, "assessment"), hours)


@router.post("/assessments/{aid}/project")
def coursework_project(aid: int, hours: float | None = None, db: Session = Depends(get_db)):
    p = coursework.create_project(db, get_or_404(db, Assessment, aid, "assessment"), hours)
    agent.refresh_plan(db, {"plan_coursework"})
    return project_row(db, p)


@router.get("/grades")
def get_grades(db: Session = Depends(get_db)):
    return grades.overview(db)


# --- projects ---------------------------------------------------------------
class ProjectIn(BaseModel):
    name: str = Field(min_length=1, max_length=200)
    kind: str = Field(default="project", pattern="^(project|coursework|goal|skill|research)$")
    outcome: str | None = None
    parent_id: int | None = None
    deadline: datetime | None = None
    repo_url: str | None = Field(default=None, max_length=300, pattern=r"^https?://")
    status: str = Field(default="active", pattern="^(active|paused|done|dropped)$")
    _tz = field_validator("deadline")(_must_be_timezone_aware)


class ItemIn(BaseModel):
    kind: str = Field(pattern="^(milestone|requirement|deliverable|constraint|criterion|risk|decision|question|experiment|note|source|meeting|parameter|policy)$")
    title: str = Field(min_length=1, max_length=2000)
    body: str | None = Field(default=None, max_length=20000)
    status: str = Field(default="open", pattern="^(open|done|dropped)$")
    workstream: str | None = Field(default=None, max_length=120)
    owner: str | None = Field(default=None, max_length=120)
    due_at: datetime | None = None
    evidence: str | None = Field(default=None, max_length=4000)
    _tz = field_validator("due_at")(_must_be_timezone_aware)


class ItemEdit(BaseModel):
    title: str | None = Field(default=None, min_length=1, max_length=2000)
    body: str | None = None
    status: str | None = Field(default=None, pattern="^(open|done|dropped)$")
    workstream: str | None = None
    owner: str | None = None
    evidence: str | None = None


def project_row(db: Session, p: Project) -> dict:
    tasks = db.scalars(select(Task).where(Task.project_id == p.id)).all()
    total = sum(t.duration_minutes for t in tasks)
    return {"id": p.id, "name": p.name, "kind": p.kind, "status": p.status, "outcome": p.outcome, "deadline": p.deadline, "repo_url": p.repo_url, "parent_id": p.parent_id, "assessment_id": p.assessment_id,
            "tasks_done": sum(t.completed for t in tasks), "tasks": len(tasks), "progress": round(sum(t.duration_minutes for t in tasks if t.completed) / total, 2) if total else None}


@router.get("/projects")
def projects(db: Session = Depends(get_db)):
    return [project_row(db, p) for p in db.scalars(select(Project).order_by(Project.status, Project.deadline.is_(None), Project.deadline))]


@router.post("/projects")
def add_project(p: ProjectIn, db: Session = Depends(get_db)):
    row = Project(**p.model_dump())
    db.add(row)
    db.commit()
    return project_row(db, row)


@router.put("/projects/{pid}")
def edit_project(pid: int, p: ProjectIn, db: Session = Depends(get_db)):
    row = get_or_404(db, Project, pid, "project")
    parent = p.parent_id
    while parent is not None:
        if parent == pid:
            raise HTTPException(422, "a project cannot sit inside itself")
        parent = get_or_404(db, Project, parent, "parent project").parent_id
    for k, v in p.model_dump().items():
        setattr(row, k, v)
    db.commit()
    return project_row(db, row)


@router.get("/projects/{pid}")
def one_project(pid: int, db: Session = Depends(get_db)):
    p = get_or_404(db, Project, pid, "project")
    items = []
    for i in db.scalars(select(ProjectItem).where(ProjectItem.project_id == pid).order_by(ProjectItem.id)):
        chunk = db.get(CourseChunk, i.source_chunk_id) if i.source_chunk_id else None
        items.append({"id": i.id, "kind": i.kind, "title": i.title, "body": i.body, "status": i.status, "workstream": i.workstream, "owner": i.owner, "due_at": i.due_at, "evidence": i.evidence,
                      "provenance": i.provenance_type.value, "source": {"document_id": chunk.document_id, "title": chunk.document.title, "page": chunk.page} if chunk else None})
    return {**project_row(db, p), "items": items, "task_list": db.scalars(select(Task).where(Task.project_id == pid).order_by(Task.completed, Task.deadline)).all(), "compliance": coursework.compliance(db, p)}


@router.delete("/projects/{pid}")
def delete_project(pid: int, db: Session = Depends(get_db)):
    db.delete(get_or_404(db, Project, pid, "project"))
    db.commit()
    return {"ok": True}


@router.post("/projects/{pid}/items")
def add_item(pid: int, p: ItemIn, db: Session = Depends(get_db)):
    get_or_404(db, Project, pid, "project")
    row = ProjectItem(project_id=pid, **p.model_dump())
    db.add(row)
    db.commit()
    return {"id": row.id}


@router.patch("/project-items/{iid}")
def edit_item(iid: int, p: ItemEdit, db: Session = Depends(get_db)):
    row = get_or_404(db, ProjectItem, iid)
    for k, v in p.model_dump(exclude_unset=True).items():
        if k in {"title", "status"} and v is None:
            continue
        setattr(row, k, v)
    db.commit()
    return {"ok": True}


@router.delete("/project-items/{iid}")
def delete_item(iid: int, db: Session = Depends(get_db)):
    db.delete(get_or_404(db, ProjectItem, iid))
    db.commit()
    return {"ok": True}


# --- memory, insights, settings ---------------------------------------------
class MemoryIn(BaseModel):
    subject: str = Field(min_length=1, max_length=200)
    predicate: str = Field(min_length=1, max_length=80)
    value: str = Field(min_length=1, max_length=2000)
    entity_type: str = "observation"


class Correction(BaseModel):
    value: str = Field(min_length=1, max_length=2000)


@router.get("/memory")
def all_memory(db: Session = Depends(get_db)):
    return memory.by_entity(db)


@router.post("/memory")
def add_memory(p: MemoryIn, db: Session = Depends(get_db)):
    with guard():
        return memory.serialize(memory.remember(db, **p.model_dump()))


@router.post("/memory/{mid}/correct")
def correct(mid: int, p: Correction, db: Session = Depends(get_db)):
    return memory.serialize(memory.correct(db, get_or_404(db, MemoryItem, mid), p.value))


@router.delete("/memory/{mid}")
def forget(mid: int, db: Session = Depends(get_db)):
    """Deletes the statement and everything it replaced: forgetting must be real."""
    chain, todo = set(), {mid}
    get_or_404(db, MemoryItem, mid)
    while todo:
        x = todo.pop()
        chain.add(x)
        todo |= set(db.scalars(select(MemoryItem.id).where(MemoryItem.superseded_by == x))) - chain
    for x in chain:
        if row := db.get(MemoryItem, x):
            db.delete(row)
    for log in db.scalars(select(AuditLog).where(AuditLog.tool.in_(["remember", "report_hard_topic"]))):
        if any([t, r] in [["memory_items", c] for c in chain] for t, r in json.loads(log.undo_json or '{"created":[]}')["created"]):
            db.delete(log)
    db.commit()
    return {"forgotten": len(chain)}


@router.get("/insights")
def get_insights(days: int = 60, db: Session = Depends(get_db)):
    return insights.insights(db, min(max(days, 7), 365))


@router.get("/preferences")
def get_prefs(db: Session = Depends(get_db)):
    return prefs.load(db)


@router.patch("/preferences")
def set_prefs(changes: dict, db: Session = Depends(get_db)):
    unknown = set(changes) - set(prefs.Preferences.model_fields)
    if unknown:
        raise HTTPException(422, f"unknown setting: {', '.join(sorted(unknown))}")
    with guard():
        return prefs.save(db, changes)


@router.get("/search")
def search(q: str, db: Session = Depends(get_db)):
    q = q.strip()[:200]
    if len(q) < 2:
        return []
    like = f"%{q.replace('%', '').replace('_', '')}%"
    out = [{"kind": "task", "id": t.id, "title": t.title, "detail": t.module} for t in db.scalars(select(Task).where(Task.title.ilike(like)).limit(5))]
    out += [{"kind": "project", "id": p.id, "title": p.name, "detail": p.kind} for p in db.scalars(select(Project).where(Project.name.ilike(like)).limit(5))]
    out += [{"kind": "assessment", "id": a.id, "title": a.title, "detail": a.module} for a in db.scalars(select(Assessment).where(Assessment.title.ilike(like)).limit(5))]
    out += [{"kind": "event", "id": e.id, "title": e.title, "detail": "calendar"} for e in db.scalars(select(CalendarEvent).where(CalendarEvent.title.ilike(like)).limit(3))]
    try:
        out += [{"kind": "document", "id": r["document_id"], "title": r["title"], "detail": (f"p.{r['page']} · " if r["page"] else "") + r["content"][:110], "page": r["page"]} for r in search_course(db, q, limit=6)]
    except ValueError:
        pass
    return out


@router.get("/system")
def system(db: Session = Depends(get_db)):
    s, path = get_settings(), database_path()
    local = lambda u: bool(u) and any(h in u for h in ("127.0.0.1", "localhost", "[::1]"))  # noqa: E731
    return {
        "schema": LATEST, "database_bytes": path.stat().st_size if path and path.exists() else None, "backups": backup.listing() if path else [],
        "ai": {**ai_provider_status(), "leaves_this_computer": bool(s.ai_base_url and s.ai_model) and not local(s.ai_base_url),
               "what_is_sent": "Your message, open task titles, the next 7 days of event titles, matching memory, any text you attach, and the course passages used to answer. Never sleep, meals, training, activity or grades."},
        "embeddings": {"configured": embeddings.configured(), "model": s.embed_model, "leaves_this_computer": embeddings.configured() and not local(s.embed_base_url)},
        "ocr": bool(tesseract_path()), "remote_access": bool(s.api_token), "activity_retention_days": s.raw_activity_retention_days,
        "adguard": bool(s.adguard_base_url and s.adguard_username), "timezone": s.timezone,
    }


@router.post("/backups")
def make_backup():
    with guard():
        return {"name": backup.create().name}


@router.post("/backups/{name}/restore")
def restore_backup(name: str, db: Session = Depends(get_db)):
    db.close()
    with guard():
        return backup.restore(name)


@router.get("/export")
def export(db: Session = Depends(get_db)):
    with guard():
        dest = backup.export_zip(db, backup.backups_dir().parent / "export" / "life-os-export.zip")
    return FileResponse(dest, filename="life-os-export.zip")
