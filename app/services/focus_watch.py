"""Phone use and attention during study: notice, remind sparingly, then explain."""
from __future__ import annotations

import time
import uuid
from datetime import datetime, timedelta
from statistics import median

from sqlalchemy import select
from sqlalchemy.orm import Session

from ..models import ActivityEvent, ActivityLabel, StudySession, Task
from ..platform_models import AttentionEvent
from ..timeutil import to_local, utcnow
from .activity import label_event
from .devices import alert
from .prefs import load

PREFIX = "iPhone: "
REMIND_EVERY = 180
_last_reminder: dict[int, float] = {}


def running(db: Session) -> StudySession | None:
    return db.scalar(select(StudySession).where(StudySession.actual_start.is_not(None), StudySession.ended_at.is_(None)).order_by(StudySession.id.desc()))


def _open_app(db: Session, app: str | None = None) -> ActivityEvent | None:
    q = select(ActivityEvent).where(ActivityEvent.source == "iphone", ActivityEvent.kind == "phone_open", ActivityEvent.occurred_at > utcnow() - timedelta(hours=3))
    if app:
        q = q.where(ActivityEvent.application == PREFIX + app)
    return db.scalar(q.order_by(ActivityEvent.id.desc()))


def _close(e: ActivityEvent, at: datetime) -> None:
    e.duration_seconds, e.kind = max(1, int((at - e.occurred_at).total_seconds())), "phone_app"


def phone_event(db: Session, app: str, what: str) -> str:
    """Called by an iPhone automation when a chosen app opens or closes. Returns text the phone can show."""
    app, now = app.strip()[:60] or "App", utcnow()
    current = _open_app(db, app if what == "closed" else None)
    if what == "closed":
        if current:
            _close(current, now)
            db.commit()
        return ""
    if current:
        if current.application == PREFIX + app and now - current.occurred_at < timedelta(seconds=5):
            return ""  # iOS sometimes fires twice
        _close(current, now)
    session = running(db)
    e = ActivityEvent(kind="phone_open", application=PREFIX + app, occurred_at=now, duration_seconds=0, source="iphone", source_event_id=str(uuid.uuid4()),
                      device_id="iphone", study_session_id=session.id if session else None)
    db.add(e)
    db.flush()
    label = label_event(db, e)
    db.commit()
    if session and not (label and label.label == "study"):
        return remind(db, session, f"{app} is open") or ""
    return ""


def attention(db: Session, kind: str, started: datetime, ended: datetime, event_id: int | None = None) -> dict:
    session = running(db)
    if session is None:
        raise ValueError("no session is running")
    row = db.get(AttentionEvent, event_id) if event_id else None
    if row is None or row.study_session_id != session.id:
        started = max(started, session.actual_start)
        row = AttentionEvent(study_session_id=session.id, kind=kind, started_at=started, ended_at=max(started, ended))
        db.add(row)
    else:
        row.ended_at = max(row.started_at, min(ended, utcnow() + timedelta(seconds=5)))
    db.commit()
    said = remind(db, session, "You're looking at your phone") if kind == "phone" and event_id is None else None
    return {"id": row.id, "reminder": said}


def remind(db: Session, session: StudySession, why: str) -> str | None:
    if not load(db).phone_reminders or time.monotonic() - _last_reminder.get(session.id, -1e9) < REMIND_EVERY:
        return None
    _last_reminder[session.id] = time.monotonic()
    n = report(db, session)["phone_pickups"]
    task = db.get(Task, session.task_id) if session.task_id else None
    left = session.planned_minutes - int((utcnow() - session.actual_start).total_seconds() // 60)
    body = f"Back to {task.title if task else session.topic or 'work'}" + (f", {left} minutes left." if left > 0 else ".") + (f" That's {n} times this session." if n > 1 else "")
    alert(db, why, body, url="/#/focus", kind="phone")
    return f"{why}. {body}"


def _union(spans: list[tuple[datetime, datetime]]) -> list[tuple[datetime, datetime]]:
    out: list[list[datetime]] = []
    for a, b in sorted(s for s in spans if s[1] > s[0]):
        if out and a <= out[-1][1]:
            out[-1][1] = max(out[-1][1], b)
        else:
            out.append([a, b])
    return [(a, b) for a, b in out]


def _minutes(spans) -> float:
    return sum((b - a).total_seconds() for a, b in spans) / 60


def report(db: Session, session: StudySession) -> dict:
    start, end = session.actual_start, session.ended_at or utcnow()

    def clip(a, b):
        return max(a, start), min(b, end)
    phone, distract, apps = [], [], {}
    rows = db.execute(select(ActivityEvent, ActivityLabel.label).join(ActivityLabel, ActivityLabel.activity_event_id == ActivityEvent.id, isouter=True)
                      .where(ActivityEvent.occurred_at < end, ActivityEvent.occurred_at > start - timedelta(hours=3))).all()
    for e, label in rows:
        done = e.occurred_at + timedelta(seconds=e.duration_seconds)
        if e.kind == "phone_open":
            done = end
        span = clip(e.occurred_at, done)
        if span[1] <= span[0]:
            continue
        if e.source == "iphone":
            if label != "study":
                phone.append(span)
                apps[e.application.removeprefix(PREFIX)] = apps.get(e.application.removeprefix(PREFIX), 0) + _minutes([span])
        elif label == "distraction":
            distract.append(span)
    seen = db.scalars(select(AttentionEvent).where(AttentionEvent.study_session_id == session.id)).all()
    camera = [clip(a.started_at, a.ended_at) for a in seen if a.kind == "phone"]
    away = [clip(a.started_at, a.ended_at) for a in seen if a.kind == "away"]
    # A glance the camera saw and the app it opened are one pickup, so join anything within 20 seconds.
    pad = timedelta(seconds=20)
    pickups = _union([(a, max(b, a + timedelta(seconds=1)) + pad) for a, b in phone + camera])
    lost = _union(phone + camera + distract + away)
    total = max(0.0, _minutes([(start, end)]))
    edges = [start, *[t for span in lost for t in span], end]
    stretches = [(edges[i + 1] - edges[i]).total_seconds() / 60 for i in range(0, len(edges) - 1, 2)]
    watched = bool(phone or camera or away or distract)
    return {
        "session_id": session.id, "total_minutes": round(total, 1), "focused_minutes": round(max(0.0, total - _minutes(lost)), 1),
        "phone_pickups": len(pickups), "phone_minutes": round(_minutes(_union(phone + camera)), 1), "distraction_minutes": round(_minutes(_union(distract)), 1),
        "away_minutes": round(_minutes(_union(away)), 1), "longest_stretch_minutes": round(max(stretches, default=0), 1),
        "first_pickup_after_minutes": round((pickups[0][0] - start).total_seconds() / 60, 1) if pickups else None,
        "apps": {k: round(v, 1) for k, v in sorted(apps.items(), key=lambda x: -x[1])},
        "note": None if watched else "No interruptions were recorded. That only means something if phone reporting or the camera was on.",
    }


def history(db: Session, days: int = 30) -> dict:
    sessions = db.scalars(select(StudySession).where(StudySession.actual_start > utcnow() - timedelta(days=days), StudySession.ended_at.is_not(None))
                          .order_by(StudySession.actual_start)).all()
    rows = []
    for s in sessions:
        r = report(db, s)
        if r["total_minutes"] >= 5:
            t = db.get(Task, s.task_id) if s.task_id else None
            rows.append({**r, "at": s.actual_start, "title": t.title if t else s.topic or "Study", "module": s.module, "focus_rating": s.focus_rating, "hour": to_local(s.actual_start).hour})
    watched = [r for r in rows if r["note"] is None]
    firsts = [r["first_pickup_after_minutes"] for r in rows if r["first_pickup_after_minutes"] is not None]
    hours = sum(r["total_minutes"] for r in watched) / 60
    findings = []
    if len(firsts) >= 6:
        findings.append(f"Your phone usually comes out after about {round(median(firsts))} minutes ({len(firsts)} sessions).")
    if hours >= 3:
        findings.append(f"You pick it up {sum(r['phone_pickups'] for r in watched) / hours:.1f} times an hour while studying.")
    for name, test in (("morning", lambda h: h < 12), ("afternoon", lambda h: 12 <= h < 17), ("evening", lambda h: h >= 17)):
        part = [r for r in watched if test(r["hour"])]
        if len(part) >= 4:
            findings.append(f"In the {name}, {round(100 * sum(r['focused_minutes'] for r in part) / sum(r['total_minutes'] for r in part))}% of session time is uninterrupted ({len(part)} sessions).")
    usage: dict[str, float] = {}
    for e in db.scalars(select(ActivityEvent).where(ActivityEvent.source == "iphone", ActivityEvent.occurred_at > utcnow() - timedelta(days=7), ActivityEvent.kind == "phone_app")):
        usage[e.application.removeprefix(PREFIX)] = usage.get(e.application.removeprefix(PREFIX), 0) + e.duration_seconds / 60
    return {"sessions": rows[-40:], "findings": findings, "median_first_pickup": round(median(firsts)) if len(firsts) >= 6 else None,
            "phone_week": {k: round(v) for k, v in sorted(usage.items(), key=lambda x: -x[1])}}
