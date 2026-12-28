"""Proactive prompts: few, evidenced, and quiet when ignored."""
from __future__ import annotations

import json
from collections import defaultdict
from datetime import datetime, timedelta

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from ..academic_models import Assessment, LearningObjective
from ..models import CourseDocument, StudyAttempt, StudySession, Task
from ..os_models import ActionProposal, Nudge, Schedule, ScheduleBlock
from ..platform_models import MailItem
from ..timeutil import local_now, to_local, utcnow
from .academic import assessment_conflicts
from .calendar import occurrences
from .learning import topic_states
from .mail import _PREFIX
from .prefs import load
from .sleep import guess_last_night
from .scheduler import active_schedule, worked_minutes


CLOCK = {"seen": -1e9}  # when the desktop panel last asked


def _candidates(db: Session, now: datetime) -> list[dict]:
    out = []

    def add(key, kind, message, evidence, urgency, say=None):
        out.append({"key": key, "kind": kind, "message": message, "evidence": evidence, "urgency": urgency, "say": say})

    plan = active_schedule(db)
    if plan:
        report = json.loads(plan.report_json)
        for r in report.get("at_risk", [])[:3]:
            t = db.get(Task, r["task_id"])
            if t and not t.completed and t.deadline and t.deadline > now:
                add(f"risk:{t.id}", "deadline_risk", f"“{t.title}” may miss its deadline ({to_local(t.deadline):%a %d %b}): {r['why']}.",
                    [f"{r['missing_minutes']} minutes have no slot" if r["missing_minutes"] > 0 else "no slack for a slow run"], 3, "replan")
        blocks = db.scalars(select(ScheduleBlock).where(ScheduleBlock.schedule_id == plan.id, ScheduleBlock.status == "planned", ScheduleBlock.ends_at > now)).all()
        busy = occurrences(db, now, now + timedelta(days=14))
        clash = next(((b, o) for b in blocks for o in busy if b.starts_at < o.end and o.start < b.ends_at), None)
        if clash:
            add(f"clash:{plan.id}", "plan_broken", f"“{clash[1].title}” now overlaps planned work. Shall I replan?", [f"{to_local(clash[0].starts_at):%a %H:%M}"], 3, "replan")
        gone = db.scalars(select(ScheduleBlock).where(ScheduleBlock.schedule_id == plan.id, ScheduleBlock.status == "planned", ScheduleBlock.ends_at < now)).all()
        worked = {s.task_id for s in db.scalars(select(StudySession).where(StudySession.actual_start >= now - timedelta(days=2)))}
        missed = [b for b in gone if (t := db.get(Task, b.task_id)) and not t.completed and b.task_id not in worked]
        if missed:
            minutes = sum(int((b.ends_at - b.starts_at).total_seconds() // 60) for b in missed)
            add(f"missed:{plan.id}:{len(missed)}", "missed_block", f"{minutes} minutes of planned work passed with nothing recorded. Replan around it?", [f"{len(missed)} block(s)"], 2, "replan")
    counts: dict[int, int] = defaultdict(int)
    for tid, day in db.execute(select(ScheduleBlock.task_id, func.date(ScheduleBlock.starts_at)).join(Schedule, Schedule.id == ScheduleBlock.schedule_id)
                               .where(ScheduleBlock.status == "missed").distinct()).all():
        counts[tid] += 1
    for tid, n in counts.items():
        t = db.get(Task, tid)
        if t and not t.completed and n >= 3 and t.priority >= 4:
            add(f"postponed:{tid}:{n}", "postponed", f"“{t.title}” has slipped on {n} separate days. Would a smaller first step help?", [f"{n} missed blocks"], 2, f"start a 25 minute session on {t.title}")
    for tid, minutes in worked_minutes(db).items():
        t = db.get(Task, tid)
        if t and not t.completed and minutes > 1.25 * t.duration_minutes and minutes - t.duration_minutes >= 20:
            add(f"overrun:{tid}:{minutes // 60}", "overrun", f"“{t.title}” has taken {minutes} minutes against an estimate of {t.duration_minutes}. How much is left?", ["recorded sessions"], 2)

    for a in db.scalars(select(Assessment).where((Assessment.deadline > now) | Assessment.deadline.is_(None), Assessment.score_percent.is_(None))):
        if a.status != "confirmed" and (clash := assessment_conflicts(a, include_archived=False)):
            add(f"conflict:{a.id}", "source_conflict", f"Your documents disagree about “{a.title}”: {clash[0]}. Check which is right in Grades.", clash, 3)
    states = topic_states(db, now)
    measured = {(s["module"], s["topic"]) for s in states if s["scored_questions"]}
    for a in db.scalars(select(Assessment).where(Assessment.deadline > now, Assessment.deadline < now + timedelta(days=21), Assessment.score_percent.is_(None))):
        days = (a.deadline - now).days
        if a.assessment_type in {"exam", "examination", "test", "quiz"}:
            topics = {(o.module, o.topic) for o in db.scalars(select(LearningObjective).where(LearningObjective.module == a.module)) if o.topic}
            untested = topics - measured
            if untested:
                add(f"exam:{a.id}:{days // 7}", "exam_coverage", f"“{a.title}” is in {days} days and {len(untested)} of {len(topics)} topics have never been tested.",
                    sorted(t for _, t in untested)[:5], 3 if days < 8 else 2, f"quiz me on {sorted(t for _, t in untested)[0]}")
        elif not db.scalar(select(Task.id).where(Task.assessment_id == a.id).limit(1)):
            add(f"unplanned:{a.id}", "unplanned_assessment", f"“{a.title}” is due in {days} days and has no work planned.", ["no task is linked to it"], 3 if days < 8 else 2)
    due = [s for s in states if s["state"] in {"retrieval_due", "misunderstood"}]
    if due:
        s = due[0]
        why = "you keep making the same error" if s["state"] == "misunderstood" else "spaced review is due"
        add(f"review:{now:%G-%V}:{s['module']}:{s['topic']}", "review_due", f"{s['topic']}: {why}. Five questions would settle it.", s["reasons"], 1, f"quiz me on {s['topic']}")
    guess = guess_last_night(db, now)
    if guess:
        add(f"sleep:{now:%Y-%m-%d}", "sleep_check", f"It looks like you slept from about {guess['start']:%H:%M} to {guess['end']:%H:%M}. Is that right?", ["the gap between using your devices"], 1, guess["say"])
    mail = db.scalars(select(MailItem).where(MailItem.status == "new", MailItem.category.in_(["action", "meeting"]), MailItem.suspicious.is_(False), MailItem.received_at > now - timedelta(days=2))).all()
    for m in [m for m in mail if m.suggestion_json and '"deadline"' in m.suggestion_json][:1]:
        add(f"mail:{m.id}", "mail_deadline", f"“{_PREFIX.sub('', m.subject)}” from {m.sender.split('<')[0].strip()} seems to have a deadline. It's waiting in Inbox.", [m.excerpt or ""], 2)
    fresh = db.scalars(select(CourseDocument).where(CourseDocument.ingested_at > now - timedelta(hours=24), CourseDocument.module.is_(None))).all()
    if fresh:
        add(f"unfiled:{now:%Y-%m-%d}", "unfiled_documents", "One new document has no module, so I left it unassigned." if len(fresh) == 1 else f"{len(fresh)} new documents have no module, so I left them unassigned.", [d.title for d in fresh[:4]], 1)
    return out


def refresh(db: Session, now: datetime | None = None) -> list[Nudge]:
    """Re-evaluate the rules, open new nudges and close ones that no longer hold."""
    now = local_now(now)
    found = {c["key"]: c for c in _candidates(db, now)}
    for n in db.scalars(select(Nudge).where(Nudge.status == "open")):
        if n.key not in found:
            n.status = "resolved"
    for key, c in found.items():
        latest = db.scalar(select(Nudge).where(Nudge.key == key).order_by(Nudge.id.desc()))
        if latest and latest.status in {"open", "dismissed"}:
            latest.message = c["message"] if latest.status == "open" else latest.message
            continue
        # Each recent dismissal of a kind doubles how long that kind stays quiet.
        gone = db.scalar(select(func.count(Nudge.id)).where(Nudge.kind == c["kind"], Nudge.status == "dismissed", Nudge.created_at > now - timedelta(days=30))) or 0
        last = db.scalar(select(func.max(Nudge.created_at)).where(Nudge.kind == c["kind"], Nudge.status == "dismissed"))
        if gone >= 2 and last and now - last < timedelta(days=min(30, 2 ** (gone - 1))) and c["urgency"] < 3:
            continue
        db.add(Nudge(key=key, kind=c["kind"], message=c["message"], evidence_json=json.dumps(c["evidence"]), suggested_text=c["say"], urgency=c["urgency"]))
    for p in db.scalars(select(ActionProposal).where(ActionProposal.status == "pending", ActionProposal.expires_at < utcnow())):
        p.status = "expired"
    db.commit()
    return visible(db, now)


def visible(db: Session, now: datetime | None = None) -> list[Nudge]:
    now = local_now(now)
    return list(db.scalars(select(Nudge).where(Nudge.status == "open", (Nudge.snooze_until.is_(None)) | (Nudge.snooze_until < now)).order_by(Nudge.urgency.desc(), Nudge.id)))


def deliverable(db: Session, now: datetime | None = None) -> Nudge | None:
    """At most one interruption, outside quiet hours, focus sessions and the daily limit."""
    now, prefs = local_now(now), load(db)
    quiet = now.hour >= prefs.quiet_start or now.hour < prefs.quiet_end if prefs.quiet_start > prefs.quiet_end else prefs.quiet_start <= now.hour < prefs.quiet_end
    if not prefs.nudges_enabled or quiet:
        return None
    if db.scalar(select(StudySession.id).where(StudySession.ended_at.is_(None), StudySession.actual_start > now - timedelta(hours=4)).limit(1)):
        return None
    midnight = now.replace(hour=0, minute=0, second=0, microsecond=0)
    sent = db.scalars(select(Nudge.delivered_at).where(Nudge.delivered_at >= midnight)).all()
    if len(sent) >= prefs.nudges_per_day or (sent and now - max(sent) < timedelta(minutes=45)):
        return None
    pick = next((n for n in visible(db, now) if n.delivered_at is None), None)
    if pick:
        pick.delivered_at = now
        db.commit()
    return pick


def serialize(n: Nudge) -> dict:
    return {"id": n.id, "kind": n.kind, "message": n.message, "evidence": json.loads(n.evidence_json), "say": n.suggested_text, "urgency": n.urgency, "created_at": n.created_at}
