"""How Life OS changes itself: layout, custom trackers, automations and self-tuning.

Everything it can change is data with a schema, never its own code. Each change goes
through the tool registry, so it is logged, explained and can be undone.
"""
from __future__ import annotations

import json
import logging
import re
from collections import defaultdict
from datetime import datetime, timedelta
from statistics import mean, median

from pydantic import BaseModel, Field, model_validator
from sqlalchemy import select
from sqlalchemy.orm import Session

from ..models import StudySession, Task
from ..os_models import AppSetting, AuditLog, ScheduleBlock
from ..platform_models import Adaptation, Automation, MailItem, Tracker, TrackerEntry
from ..timeutil import local_now, to_local, utcnow
from .calendar import occurrences
from .prefs import load

log = logging.getLogger(__name__)
SPACES = ["today", "voice", "plan", "tasks", "focus", "inbox", "library", "ask", "practice", "grades", "projects", "sleep", "patterns", "memory", "connect", "adapt", "settings"]
FIXED = {"today", "settings"}  # hiding these would leave no way back
EVENTS = {"session_finished": "when a study session ends", "woke_up": "when you wake up", "document_added": "when new material arrives", "deadline_added": "when a new deadline appears"}
TUNABLE = {"preferred_period", "max_block_minutes", "daily_focus_minutes", "break_minutes"}


class Layout(BaseModel):
    order: list[str] = SPACES
    hidden: list[str] = []

    @model_validator(mode="after")
    def _clean(self):
        self.order = [x for x in dict.fromkeys(self.order) if x in SPACES] + [x for x in SPACES if x not in self.order]
        self.hidden = [x for x in dict.fromkeys(self.hidden) if x in SPACES and x not in FIXED]
        return self


def layout(db: Session) -> Layout:
    row = db.get(AppSetting, "layout")
    return Layout.model_validate_json(row.value_json) if row else Layout()


class Trigger(BaseModel):
    type: str = Field(pattern="^(time|once|event)$")
    at: str | None = Field(default=None, pattern=r"^([01]\d|2[0-3]):[0-5]\d$")
    days: list[int] = [0, 1, 2, 3, 4, 5, 6]
    when: datetime | None = None
    event: str | None = None

    @model_validator(mode="after")
    def _complete(self):
        if self.type == "time" and (not self.at or not self.days or any(d not in range(7) for d in self.days)):
            raise ValueError("give a time and at least one day")
        if self.type == "once" and self.when is None:
            raise ValueError("give a date and time")
        if self.type == "event" and self.event not in EVENTS:
            raise ValueError(f"event must be one of {', '.join(EVENTS)}")
        return self


class Action(BaseModel):
    type: str = Field(pattern="^(notify|add_task|morning_brief|evening_review|weekly_review|replan)$")
    text: str | None = Field(default=None, max_length=300)
    minutes: int = Field(default=30, ge=5, le=480)

    @model_validator(mode="after")
    def _text(self):
        if self.type in {"notify", "add_task"} and not (self.text or "").strip():
            raise ValueError("say what the reminder or task is")
        return self


BUILT_IN = [("Morning brief", {"type": "time", "at": "08:00"}, {"type": "morning_brief"}), ("Evening review", {"type": "time", "at": "20:30"}, {"type": "evening_review"}),
            ("Weekly review", {"type": "time", "at": "18:00", "days": [6]}, {"type": "weekly_review"})]


def seed(db: Session) -> None:
    if db.get(AppSetting, "seeded"):
        return
    for name, trigger, action in BUILT_IN:
        db.add(Automation(name=name, trigger_json=Trigger(**trigger).model_dump_json(), action_json=Action(**action).model_dump_json(), origin="built_in"))
    db.add(AppSetting(key="seeded", value_json="1"))
    db.commit()


# --- briefs ------------------------------------------------------------------------------------
def compose(db: Session, kind: str, now: datetime | None = None) -> tuple[str, str]:
    from ..academic_models import Assessment
    from .briefing import morning_briefing
    from .sleep import today_effect

    now = local_now(now)
    start = now.replace(hour=0, minute=0, second=0, microsecond=0)
    if kind == "morning_brief":
        lines = []
        if tired := today_effect(db, load(db), now):
            lines.append(tired["text"])
        events = [o for o in occurrences(db, now, start + timedelta(days=1))]
        if events:
            lines.append("On today: " + ", ".join(f"{o.title} {o.start:%H:%M}" for o in events[:3]) + ".")
        nxt = morning_briefing(db, now.date(), as_of=now)["next_action"]
        if nxt:
            lines.append(f"First: {nxt['title']}" + (f" at {to_local(nxt['planned_start']):%H:%M}." if nxt.get("planned_start") else "."))
        due = db.scalars(select(Assessment).where(Assessment.deadline >= now, Assessment.deadline < now + timedelta(days=3), Assessment.score_percent.is_(None)).order_by(Assessment.deadline)).all()
        if due:
            lines.append("Due soon: " + ", ".join(f"{a.title} {to_local(a.deadline):%a}" for a in due[:2]) + ".")
        mail = len(db.scalars(select(MailItem.id).where(MailItem.status == "new")).all())
        if mail:
            lines.append(f"{mail} email{'s' if mail > 1 else ''} to look at.")
        return "Good morning", " ".join(lines) or "Nothing is scheduled and nothing is due."
    since = start if kind == "evening_review" else start - timedelta(days=6)
    sessions = db.scalars(select(StudySession).where(StudySession.actual_start >= since, StudySession.ended_at.is_not(None))).all()
    minutes = int(sum((s.ended_at - s.actual_start).total_seconds() for s in sessions) // 60)
    done = len(db.scalars(select(Task.id).where(Task.completed.is_(True), Task.completed_at >= since)).all())
    missed = len(db.scalars(select(ScheduleBlock.id).where(ScheduleBlock.status == "missed", ScheduleBlock.starts_at >= since)).all())
    text = f"{minutes // 60} h {minutes % 60} min recorded, {done} task{'s' if done != 1 else ''} finished" + (f", {missed} block{'s' if missed != 1 else ''} missed" if missed else "") + "."
    if kind == "evening_review":
        tomorrow = occurrences(db, start + timedelta(days=1), start + timedelta(days=2))
        return "Today", text + (f" Tomorrow starts with {tomorrow[0].title} at {tomorrow[0].start:%H:%M}." if tomorrow else "")
    from .learning import topic_states
    weak = [s["topic"] for s in topic_states(db) if s["state"] in {"weak", "misunderstood"}][:2]
    return "Your week", text + (f" Shakiest: {', '.join(weak)}." if weak else "")


# --- automations -------------------------------------------------------------------------------
def describe(trigger: dict, action: dict) -> str:
    t, a = Trigger(**trigger), Action(**action)
    names = ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"]
    if t.type == "time":
        when = f"{'every day' if len(t.days) == 7 else 'every weekday' if t.days == [0, 1, 2, 3, 4] else 'every ' + ', '.join(names[d] for d in t.days)} at {t.at}"
    elif t.type == "once":
        when = f"on {to_local(t.when):%a %d %b at %H:%M}"
    else:
        when = EVENTS[t.event]
    return {"notify": f"remind you “{a.text}”", "add_task": f"add the task “{a.text}”"}.get(a.type, words(a.type)) + f" {when}"


def words(x: str) -> str:
    return {"morning_brief": "send the morning brief", "evening_review": "send the evening review", "weekly_review": "send the weekly review", "replan": "rebuild the plan"}.get(x, x.replace("_", " "))


def run_action(db: Session, a: Automation, now: datetime | None = None) -> None:
    from .devices import alert

    act = Action.model_validate_json(a.action_json)
    if act.type == "notify":
        alert(db, "Reminder", act.text, kind=f"automation-{a.id}")
    elif act.type == "add_task":
        if not db.scalar(select(Task.id).where(Task.title == act.text, Task.completed.is_(False))):
            db.add(Task(title=act.text, duration_minutes=act.minutes, source="automation"))
    elif act.type == "replan":
        from .scheduler import build_schedule
        build_schedule(db, reason="automation")
    else:
        title, body = compose(db, act.type, now)
        alert(db, title, body, kind=act.type)


def run_due(db: Session, now: datetime | None = None) -> int:
    """Time-based automations. A computer that was asleep catches up for two hours, then lets it go."""
    now, n = local_now(now), 0
    for a in db.scalars(select(Automation).where(Automation.enabled.is_(True))).all():
        t = Trigger.model_validate_json(a.trigger_json)
        if t.type == "event":
            continue
        if t.type == "time":
            due = now.replace(hour=int(t.at[:2]), minute=int(t.at[3:]), second=0, microsecond=0)
            if now.weekday() not in t.days or a.created_at > due:
                continue
        else:
            due = to_local(t.when)
        if not due <= now <= due + timedelta(hours=2 if t.type == "time" else 12) or (a.last_run_at and a.last_run_at >= due):
            continue
        a.last_run_at = now
        if t.type == "once":
            a.enabled = False
        db.commit()  # mark first, so a failure cannot repeat every minute
        try:
            run_action(db, a, now)
            db.commit()
            n += 1
        except Exception:
            db.rollback()
            log.exception("automation %s failed", a.id)
    return n


def fire(db: Session, event: str) -> None:
    for a in db.scalars(select(Automation).where(Automation.enabled.is_(True))).all():
        t = Trigger.model_validate_json(a.trigger_json)
        if t.type == "event" and t.event == event and (a.last_run_at is None or utcnow() - a.last_run_at > timedelta(minutes=10)):
            a.last_run_at = utcnow()
            db.commit()
            run_action(db, a)
            db.commit()


# --- trackers ----------------------------------------------------------------------------------
def tracker_view(db: Session, t: Tracker, days: int = 30) -> dict:
    by_day: dict = defaultdict(list)
    for e in db.scalars(select(TrackerEntry).where(TrackerEntry.tracker_id == t.id, TrackerEntry.at > utcnow() - timedelta(days=days)).order_by(TrackerEntry.at)):
        by_day[to_local(e.at).date()].append(e.value)
    points = [{"day": d, "value": round(sum(v) if t.combine == "sum" else v[-1], 2)} for d, v in sorted(by_day.items())]
    return {"id": t.id, "name": t.name, "unit": t.unit, "kind": t.kind, "combine": t.combine, "points": points, "today": points[-1]["value"] if points and points[-1]["day"] == local_now().date() else None}


# --- self-tuning -------------------------------------------------------------------------------
def _norm(title: str) -> str:
    return re.sub(r"\b(?:week|wk|lecture|sheet|chapter|part|no|#)?\s*\d+\b|\s+", " ", title.casefold()).strip()


def candidates(db: Session) -> list[dict]:
    """What the evidence says should be different. Each needs a minimum amount of it."""
    from .focus_watch import history
    from .insights import compare

    prefs, out, since = load(db), [], utcnow() - timedelta(days=45)
    sessions = db.scalars(select(StudySession).where(StudySession.actual_start > since, StudySession.ended_at.is_not(None))).all()

    def tune(field, value, title, evidence):
        if getattr(prefs, field) != value:
            out.append({"key": f"{field}:{value}", "title": title, "evidence": evidence, "tool": "tune_setting", "args": {"field": field, "value": value}, "auto": True})
    if prefs.preferred_period == "none":
        rated = [(to_local(s.actual_start).hour, s.focus_rating) for s in sessions if s.focus_rating]
        groups = {"morning": [f for h, f in rated if h < 12], "afternoon": [f for h, f in rated if 12 <= h < 17], "evening": [f for h, f in rated if h >= 17]}
        big = {k: v for k, v in groups.items() if len(v) >= 6}
        if len(big) >= 2:
            best = max(big, key=lambda k: mean(big[k]))
            rest = [f for k, v in big.items() if k != best for f in v]
            r = compare(big[best], rest, 2000)
            if r["p"] < 0.05 and r["difference"] >= 0.5:
                tune("preferred_period", best, f"Prefer the {best} for focused work", f"You rated focus {mean(big[best]):.1f}/5 in the {best} and {mean(rest):.1f}/5 otherwise, over {len(rated)} sessions.")
    first = history(db)["median_first_pickup"]
    if first is not None and first + 10 < prefs.max_block_minutes:
        size = max(25, min(prefs.max_block_minutes, round((first + 5) / 5) * 5))
        tune("max_block_minutes", size, f"Use {size}-minute blocks", f"Your phone usually comes out after about {first} minutes, so shorter blocks should end before it does.")
    per_day: dict = defaultdict(float)
    for s in sessions:
        per_day[to_local(s.actual_start).date()] += (s.ended_at - s.actual_start).total_seconds() / 60
    planned: dict = defaultdict(int)
    for b in db.scalars(select(ScheduleBlock).where(ScheduleBlock.starts_at > since, ScheduleBlock.status.in_(["done", "missed"]))):
        planned[to_local(b.starts_at).date()] += int((b.ends_at - b.starts_at).total_seconds() // 60)
    days = [d for d in planned if planned[d] >= 60]
    if len(days) >= 10:
        real, plan = median(per_day.get(d, 0) for d in days), median(planned[d] for d in days)
        if real >= 45 and plan > 1.4 * real and prefs.daily_focus_minutes > 1.25 * real:
            limit = max(60, round(real * 1.2 / 15) * 15)
            tune("daily_focus_minutes", limit, f"Plan at most {limit} minutes a day", f"On {len(days)} planned days you typically did {round(real)} minutes of the {round(plan)} planned.")
    groups2: dict = defaultdict(list)
    for t in db.scalars(select(Task).where(Task.created_at > since, Task.source.in_(["assistant", "manual_input"]))):
        groups2[_norm(t.title)].append(t)
    have = " ".join(a.action_json.casefold() for a in db.scalars(select(Automation)))
    for key, ts in groups2.items():
        dates = sorted({to_local(t.created_at).date() for t in ts})
        if len(key) >= 5 and len(dates) >= 3 and key not in have:
            weekday = {d.weekday() for d in dates}
            if len(weekday) == 1 and (dates[-1] - dates[0]).days >= 14:
                d, title = weekday.pop(), ts[-1].title
                out.append({"key": f"repeat:{key}", "title": f"Add “{title}” automatically every {['Monday', 'Tuesday', 'Wednesday', 'Thursday', 'Friday', 'Saturday', 'Sunday'][d]}",
                            "evidence": f"You added it by hand on {len(dates)} {'separate weeks'}, always the same weekday.", "auto": False, "tool": "create_automation",
                            "args": {"name": title, "trigger": {"type": "time", "at": "08:00", "days": [d]}, "action": {"type": "add_task", "text": title, "minutes": int(median(t.duration_minutes for t in ts))}}})
    use = db.get(AppSetting, "usage")
    if use:
        u = json.loads(use.value_json)
        lay = layout(db)
        if u.get("total", 0) >= 60 and utcnow() - datetime.fromisoformat(u["since"]) > timedelta(days=21):
            unused = [s for s in SPACES if s not in FIXED | {"connect", "adapt", "memory"} and s not in lay.hidden and not u["views"].get(s)]
            if unused:
                out.append({"key": f"hide:{','.join(unused)}", "title": f"Hide {', '.join(unused)}", "evidence": "You have not opened them in three weeks. They stay available from search.", "auto": False,
                            "tool": "change_layout", "args": {"hide": unused}})
    return out


def tune_now(db: Session) -> list[Adaptation]:
    """Apply the safe ones (or propose them, if you prefer to be asked), each at most once a week."""
    from ..assistant.tools import execute
    from .devices import alert

    mode, made = load(db).self_tuning, []
    if mode == "off":
        return []
    recent = db.scalar(select(Adaptation).where(Adaptation.status == "applied", Adaptation.created_at > utcnow() - timedelta(days=7)).limit(1))
    for c in candidates(db):
        field = c["key"].split(":")[0]
        if db.scalar(select(Adaptation.id).where(Adaptation.key == c["key"])) or db.scalar(select(Adaptation.id).where(Adaptation.key.like(f"{field}:%"), Adaptation.status == "reverted")):
            continue  # already decided; a reverted change is never tried again
        row = Adaptation(key=c["key"], title=c["title"], evidence=c["evidence"], tool=c["tool"], args_json=json.dumps(c["args"]))
        db.add(row)
        db.commit()
        if c["auto"] and mode == "auto" and not recent:
            row.audit_id = execute(db, c["tool"], c["args"], "self_tuning")["audit_id"]
            row.status, recent = "applied", row
            db.commit()
            alert(db, "I changed how I work", f"{c['title']}. {c['evidence']} You can undo this under Adapt.", url="/#/adapt", kind="adapted")
        made.append(row)
    return made


def decide(db: Session, a: Adaptation, accept: bool) -> str:
    from ..assistant.tools import execute, undo

    if accept and a.status == "proposed":
        a.audit_id = execute(db, a.tool, json.loads(a.args_json), "accepted_suggestion")["audit_id"]
        a.status = "applied"
    elif not accept and a.status == "applied":
        logrow = db.get(AuditLog, a.audit_id) if a.audit_id else None
        if logrow and not logrow.undone:
            undo(db, logrow)
        a.status = "reverted"
    elif not accept and a.status == "proposed":
        a.status = "dismissed"
    else:
        raise ValueError(f"this was already {a.status}")
    db.commit()
    return a.status


def used(db: Session, view: str) -> None:
    if view not in SPACES:
        return
    row = db.get(AppSetting, "usage") or AppSetting(key="usage", value_json=json.dumps({"since": utcnow().isoformat(), "total": 0, "views": {}}))
    u = json.loads(row.value_json)
    u["total"] += 1
    u["views"][view] = u["views"].get(view, 0) + 1
    row.value_json = json.dumps(u)
    db.add(row)
    db.commit()
