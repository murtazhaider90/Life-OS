"""Devices, phone reports, focus, sources, sleep and self-adaptation."""
from __future__ import annotations

import json
import os
import time
from datetime import datetime, timedelta
from pathlib import Path

from fastapi import APIRouter, Depends, File, Form, HTTPException, Request, Response, UploadFile
from pydantic import BaseModel, Field, field_validator
from sqlalchemy import select
from sqlalchemy.orm import Session

from ..assistant.agent import refresh_plan, respond
from ..assistant.tools import execute
from ..config import get_settings
from ..db import get_db
from ..models import ActivityEvent, StudySession
from ..platform_models import Adaptation, Automation, Device, MailItem, PushSubscription, Source, Tracker
from ..schemas import _must_be_timezone_aware
from ..security import EXTENSION_ID, is_local, require_local, require_local_or_token
from ..services import adapt, devices, focus_watch, prefs, sleep, sources
from ..timeutil import utcnow
from .os_api import get_or_404, guard

public = APIRouter(prefix="/api", tags=["pairing"])
router = APIRouter(prefix="/api", tags=["platform"], dependencies=[Depends(require_local_or_token)])
LOCAL = [Depends(require_local)]


# --- pairing ------------------------------------------------------------------------------------
class Redeem(BaseModel):
    code: str = Field(min_length=6, max_length=20)
    name: str = Field(default="iPhone", max_length=80)


@public.post("/pair")
def pair(p: Redeem, request: Request, response: Response, db: Session = Depends(get_db)):
    with guard():
        d, token = devices.redeem(db, p.code, p.name)
    secure = request.headers.get("x-forwarded-proto", request.url.scheme) == "https"
    response.set_cookie("life_os", token, max_age=400 * 86400, httponly=True, secure=secure, samesite="strict", path="/")
    return {"ok": True, "device": d.name}


@public.get("/whoami")
def whoami(request: Request):
    try:
        require_local_or_token(request, request.headers.get("authorization"))
    except HTTPException:
        return {"allowed": False, "local": False}
    return {"allowed": True, "local": is_local(request)}


def phone_host() -> str | None:
    return next((h.strip() for h in get_settings().allowed_hosts.split(",") if h.strip()), None)


@router.post("/devices/code", dependencies=LOCAL)
def code():
    import segno

    host = phone_host()
    qr = segno.make(f"https://{host}/", error="m").svg_inline(scale=5, dark="#17211e", light="#ffffff", border=2) if host else None
    return {"code": devices.new_code(), "minutes": devices.CODE_LIFE // 60, "address": f"https://{host}/" if host else None, "qr": qr}


@router.post("/devices/shortcut-key", dependencies=LOCAL)
def shortcut_key(db: Session = Depends(get_db)):
    """Shown once. It can send updates and talk to the assistant, and nothing else: no files, mail or settings."""
    host = phone_host()
    return {"key": devices.shortcut_token(db), "address": f"https://{host}/api/ingest/text" if host else None}


@router.get("/devices")
def list_devices(db: Session = Depends(get_db)):
    return [{"id": d.id, "name": d.name, "scope": d.scope, "last_seen_at": d.last_seen_at, "notifications": bool(db.scalar(select(PushSubscription.id).where(PushSubscription.device_id == d.id).limit(1)))}
            for d in db.scalars(select(Device).order_by(Device.id))]


@router.delete("/devices/{did}", dependencies=LOCAL)
def drop_device(did: int, db: Session = Depends(get_db)):
    db.delete(get_or_404(db, Device, did, "device"))
    db.commit()
    return {"ok": True}


class PushIn(BaseModel):
    endpoint: str = Field(max_length=800)
    p256dh: str = Field(max_length=200)
    auth: str = Field(max_length=80)


@router.get("/push/key")
def push_key():
    return {"key": devices.vapid_public()}


@router.post("/push")
def push_on(p: PushIn, request: Request, db: Session = Depends(get_db)):
    with guard():
        devices.subscribe(db, p.endpoint, p.p256dh, p.auth, getattr(request.state, "device_id", None))
    return {"sent": devices.push(db, "Life OS", "Notifications are on.")}


@router.get("/alerts")
def alerts(after: int = 0):
    return devices.alerts_after(after)


# --- what the phone sends -----------------------------------------------------------------------
class TextIn(BaseModel):
    text: str = Field(min_length=1, max_length=1500)


class SleepSample(BaseModel):
    start: datetime
    end: datetime
    _tz = field_validator("start", "end")(_must_be_timezone_aware)


class SleepIn(BaseModel):
    samples: list[SleepSample] = Field(max_length=500)


_recent: list[float] = []


@router.post("/ingest/text")
def ingest_text(p: TextIn, db: Session = Depends(get_db)):
    """One address for every iPhone automation: “open Instagram”, “close Instagram”, “bedtime”, “wake”, or a sentence for the assistant."""
    now = time.monotonic()
    _recent[:] = [t for t in _recent if now - t < 60] + [now]
    if len(_recent) > 60:
        raise HTTPException(429, "too many updates; wait a minute")
    text = p.text.strip()
    head, _, rest = text.partition(" ")
    if head.lower() in {"open", "opened", "close", "closed"} and rest and len(rest) <= 40:
        return {"reply": focus_watch.phone_event(db, rest, "opened" if head.lower().startswith("open") else "closed")}
    if text.lower().strip(" .") in {"bedtime", "sleep", "wind down"}:
        return {"reply": sleep.bed_signal(db, "bedtime")}
    if text.lower().strip(" .") in {"wake", "woke", "awake"}:
        said = sleep.bed_signal(db, "wake")
        refresh_plan(db, {"add_event"})  # a short night changes what today can hold
        adapt.fire(db, "woke_up")
        return {"reply": f"{said} {adapt.compose(db, 'morning_brief')[1]}"}
    r = respond(db, text, conversation="siri")
    return {"reply": r["reply"]}


@router.post("/ingest/sleep")
def ingest_sleep(p: SleepIn, db: Session = Depends(get_db)):
    """Samples from Apple Health, sent by a Shortcut."""
    stretches: list[list[datetime]] = []
    for s in sorted(p.samples, key=lambda x: x.start):
        if s.end <= s.start or s.end > utcnow() + timedelta(minutes=5):
            continue
        if stretches and s.start - stretches[-1][1] <= timedelta(minutes=45):
            stretches[-1][1] = max(stretches[-1][1], s.end)
        else:
            stretches.append([s.start, s.end])
    n = sum(sleep.record(db, a, b, "iphone_health") is not None for a, b in stretches)
    if n:
        refresh_plan(db, {"add_event"})
    return {"reply": f"{n} night{'s' if n != 1 else ''} saved.", "saved": n}


# --- focus --------------------------------------------------------------------------------------
class Seen(BaseModel):
    kind: str = Field(pattern="^(phone|away)$")
    started_at: datetime
    ended_at: datetime
    id: int | None = None
    _tz = field_validator("started_at", "ended_at")(_must_be_timezone_aware)


class Finish(BaseModel):
    focus_rating: int | None = Field(default=None, ge=1, le=5)


@router.post("/attention")
def attention(p: Seen, db: Session = Depends(get_db)):
    with guard():
        return focus_watch.attention(db, p.kind, p.started_at, p.ended_at, p.id)


@router.get("/focus/live")
def live(db: Session = Depends(get_db)):
    from ..models import Task

    s = focus_watch.running(db)
    if s is None:
        return {"session": None}
    t = db.get(Task, s.task_id) if s.task_id else None
    return {"session": {"id": s.id, "title": t.title if t else s.topic or "Focus session", "started_at": s.actual_start, "planned_minutes": s.planned_minutes}, "report": focus_watch.report(db, s), "now": utcnow()}


@router.post("/focus/finish")
def finish(p: Finish, db: Session = Depends(get_db)):
    s = focus_watch.running(db)
    if s is None:
        raise HTTPException(404, "no session is running")
    s.ended_at, s.completed, s.focus_rating = utcnow(), True, p.focus_rating
    db.commit()
    r = focus_watch.report(db, s)
    adapt.fire(db, "session_finished")
    return r


@router.get("/focus/history")
def focus_history(db: Session = Depends(get_db)):
    return focus_watch.history(db)


@router.get("/focus/sessions/{sid}")
def one_session(sid: int, db: Session = Depends(get_db)):
    return focus_watch.report(db, get_or_404(db, StudySession, sid, "session"))


# --- sleep --------------------------------------------------------------------------------------
@router.get("/sleep")
def get_sleep(db: Session = Depends(get_db)):
    return {**sleep.analysis(db), "guess": sleep.guess_last_night(db)}


# --- sources ------------------------------------------------------------------------------------
class CalendarIn(BaseModel):
    name: str = Field(min_length=1, max_length=120)
    url: str = Field(min_length=10, max_length=2000)
    kind: str = Field(default="calendar", pattern="^(calendar|moodle_calendar)$")


class MailboxIn(BaseModel):
    address: str = Field(min_length=5, max_length=200)
    password: str = Field(min_length=4, max_length=200)
    provider: str = Field(pattern="^(gmail|icloud|yahoo|fastmail)$")


class MicrosoftIn(BaseModel):
    client_id: str = Field(max_length=40)
    tenant: str = Field(default="common", max_length=100)


_flow: dict = {}


def source_row(s: Source) -> dict:
    return {"id": s.id, "kind": s.kind, "name": s.name, "state": s.state, "detail": s.detail, "last_ok_at": s.last_ok_at, "last_try_at": s.last_try_at}


@router.get("/sources")
def list_sources(request: Request, db: Session = Depends(get_db)):
    p = prefs.load(db)
    recent = db.scalar(select(ActivityEvent.occurred_at).where(ActivityEvent.source == "iphone").order_by(ActivityEvent.occurred_at.desc()))
    return {"sources": [source_row(s) for s in db.scalars(select(Source).order_by(Source.id))], "phone_address": phone_host(), "phone_last_report": recent, "watch_activity": p.watch_activity,
            "is_windows": os.name == "nt", "local": is_local(request), "extension_id": EXTENSION_ID, "extension_folder": str(Path(__file__).resolve().parents[2] / "collectors" / "browser_extension")}


@router.post("/sources/calendar")
def add_calendar(p: CalendarIn, db: Session = Depends(get_db)):
    try:
        s = sources.add_calendar(db, p.name, p.url, p.kind)
    except (ValueError, sources.SignInNeeded) as exc:
        raise HTTPException(422, str(exc)) from exc
    except Exception as exc:
        raise HTTPException(422, f"that link could not be read ({type(exc).__name__})") from exc
    s.state, s.last_ok_at, s.last_try_at = "ok", utcnow(), utcnow()
    db.commit()
    refresh_plan(db, {"add_event"})
    return source_row(s)


@router.post("/sources/mailbox", dependencies=LOCAL)
def add_mailbox(p: MailboxIn, db: Session = Depends(get_db)):
    try:
        s = sources.add_mailbox(db, p.address, p.password.replace(" ", ""), p.provider)
    except (ValueError, sources.SignInNeeded) as exc:
        raise HTTPException(422, str(exc)) from exc
    except OSError as exc:
        raise HTTPException(422, "the mail server could not be reached") from exc
    return sources.sync(db, s)


@router.post("/sources/microsoft", dependencies=LOCAL)
def microsoft(p: MicrosoftIn):
    with guard():
        flow = sources.microsoft_start(p.client_id, p.tenant)
    _flow.clear()
    _flow.update(flow)
    return {"code": flow["user_code"], "url": flow["url"]}


@router.post("/sources/microsoft/check", dependencies=LOCAL)
def microsoft_check(db: Session = Depends(get_db)):
    if not _flow:
        raise HTTPException(422, "start again")
    with guard():
        s = sources.microsoft_finish(db, _flow)
    if s is None:
        return {"done": False}
    _flow.clear()
    return {"done": True, **sources.sync(db, s)}


@router.post("/sources/{sid}/sync")
def sync_now(sid: int, db: Session = Depends(get_db)):
    r = sources.sync(db, get_or_404(db, Source, sid, "source"))
    refresh_plan(db, {"add_event"})
    return r


@router.delete("/sources/{sid}")
def remove_source(sid: int, db: Session = Depends(get_db)):
    sources.remove(db, get_or_404(db, Source, sid, "source"))
    return {"ok": True}


@router.get("/folders/suggest", dependencies=LOCAL)
def suggest_folders():
    """Likely study folders, by name only. Nothing is opened or imported."""
    import re

    home, found = Path.home(), []
    wanted = re.compile(r"univers|uni\b|college|course|module|year ?\d|semester|lecture|nottingham|study", re.I)
    roots = [home / "Documents", home / "Desktop", *(p for p in home.glob("OneDrive*") if p.is_dir())]
    for root in roots:
        try:
            for a in [root, *root.iterdir()]:
                if a.is_dir() and not a.name.startswith("."):
                    for b in ([a] if a != root else []) + [x for x in a.iterdir() if x.is_dir() and not x.name.startswith(".")]:
                        if wanted.search(b.name) and not any(str(b).startswith(f + os.sep) for f in found):
                            found.append(str(b))
        except OSError:
            continue
    return list(dict.fromkeys(found))[:12]


# --- Moodle companion ---------------------------------------------------------------------------
class Urls(BaseModel):
    urls: list[str] = Field(max_length=2000)


class MoodleState(BaseModel):
    state: str = Field(pattern="^(ok|signed_out|error)$")
    detail: str = Field(default="", max_length=300)
    courses: list[str] = Field(default=[], max_length=200)


@router.post("/moodle/wanted")
def wanted(p: Urls, db: Session = Depends(get_db)):
    return {"urls": sources.moodle_wanted(db, p.urls)}


@router.post("/moodle/file")
async def moodle_file(file: UploadFile = File(...), url: str = Form(..., max_length=780), course: str = Form(..., max_length=300), section: str = Form("", max_length=300), title: str = Form(..., max_length=255), db: Session = Depends(get_db)):
    limit = get_settings().max_upload_bytes
    data = await file.read(limit + 1)
    if len(data) > limit:
        raise HTTPException(413, "too large")
    return sources.moodle_file(db, url=url, course=course, section=section or None, title=title, filename=Path(file.filename or "file.txt").name, data=data)


@router.post("/moodle/state")
def moodle_state(p: MoodleState, db: Session = Depends(get_db)):
    s = sources.moodle_source(db)
    before = s.state
    s.state, s.detail, s.last_try_at = p.state, p.detail, utcnow()
    if p.state == "ok":
        s.last_ok_at = utcnow()
        for c in p.courses:
            sources.resolve_module(db, c)
        if "0 new files" not in p.detail:
            adapt.fire(db, "document_added")
    db.commit()
    if p.state == "signed_out" and before != "signed_out":
        devices.alert(db, "Moodle needs you", "Sign in to Moodle once in Chrome and I'll carry on by myself.", url="/#/connect", kind="moodle")
    return {"ok": True}


# --- inbox --------------------------------------------------------------------------------------
@router.get("/inbox")
def inbox(db: Session = Depends(get_db)):
    from ..assistant.tools import TOOLS, validate

    out = []
    for m in db.scalars(select(MailItem).where(MailItem.status == "new").order_by(MailItem.received_at.desc()).limit(100)):
        s, text = json.loads(m.suggestion_json) if m.suggestion_json else None, None
        if s:
            try:
                t, a = validate(s["tool"], s["args"])
                text = TOOLS[s["tool"]].describe(db, a)
            except ValueError:
                s = None
        out.append({"id": m.id, "from": m.sender, "subject": m.subject, "at": m.received_at, "category": m.category, "excerpt": m.excerpt, "suspicious": m.suspicious, "suggestion": text})
    return {"items": out, "connected": bool(db.scalar(select(Source.id).where(Source.kind.in_(["imap", "microsoft"])).limit(1)))}


@router.post("/inbox/{mid}/{what}")
def inbox_act(mid: int, what: str, db: Session = Depends(get_db)):
    m = get_or_404(db, MailItem, mid, "message")
    if what == "add" and m.suggestion_json and m.status == "new":
        s = json.loads(m.suggestion_json)
        with guard():
            r = execute(db, s["tool"], s["args"], "inbox")
        m.status = "added"
        db.commit()
        refresh_plan(db, {s["tool"]})
        return {"text": r["text"]}
    if what == "dismiss":
        m.status = "dismissed"
        db.commit()
        return {"ok": True}
    raise HTTPException(404, "nothing to do")


# --- adaptation ---------------------------------------------------------------------------------
@router.get("/shell")
def shell(request: Request, db: Session = Depends(get_db)):
    """What the interface needs to draw itself."""
    lay = adapt.layout(db)
    return {"order": lay.order, "hidden": lay.hidden, "local": is_local(request), "inbox": len(db.scalars(select(MailItem.id).where(MailItem.status == "new")).all())}


@router.post("/usage/{view}")
def usage(view: str, db: Session = Depends(get_db)):
    adapt.used(db, view)
    return {"ok": True}


class Change(BaseModel):
    tool: str = Field(pattern="^(change_layout|create_tracker|log_tracker|create_automation|stop_automation)$")
    args: dict


@router.post("/adapt/do")
def do_change(p: Change, db: Session = Depends(get_db)):
    with guard():
        return execute(db, p.tool, p.args, "dashboard")


@router.get("/adapt")
def adapt_view(db: Session = Depends(get_db)):
    return {"layout": adapt.layout(db), "spaces": adapt.SPACES, "fixed": sorted(adapt.FIXED), "mode": prefs.load(db).self_tuning,
            "changes": [{"id": a.id, "title": a.title, "evidence": a.evidence, "status": a.status, "at": a.created_at} for a in db.scalars(select(Adaptation).order_by(Adaptation.id.desc()).limit(30))],
            "automations": [{"id": a.id, "name": a.name, "enabled": a.enabled, "origin": a.origin, "text": adapt.describe(json.loads(a.trigger_json), json.loads(a.action_json)), "last_run_at": a.last_run_at}
                            for a in db.scalars(select(Automation).order_by(Automation.enabled.desc(), Automation.id))],
            "trackers": [adapt.tracker_view(db, t) for t in db.scalars(select(Tracker).where(Tracker.active.is_(True)))]}


@router.post("/adapt/changes/{aid}/{what}")
def decide(aid: int, what: str, db: Session = Depends(get_db)):
    if what not in {"accept", "undo", "dismiss"}:
        raise HTTPException(404, "unknown action")
    with guard():
        return {"status": adapt.decide(db, get_or_404(db, Adaptation, aid), what == "accept")}


@router.post("/automations/{aid}/{what}")
def automation(aid: int, what: str, db: Session = Depends(get_db)):
    a = get_or_404(db, Automation, aid, "automation")
    if what in {"on", "off"}:
        a.enabled = what == "on"
    elif what == "test":
        adapt.run_action(db, a)
    elif what == "delete":
        db.delete(a)
    else:
        raise HTTPException(404, "unknown action")
    db.commit()
    return {"ok": True}


@router.delete("/trackers/{tid}")
def stop_tracker(tid: int, db: Session = Depends(get_db)):
    get_or_404(db, Tracker, tid, "tracker").active = False
    db.commit()
    return {"ok": True}
