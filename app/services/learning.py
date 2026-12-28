"""What the recorded evidence says about each topic, and when to revisit it.

States describe evidence, not ability. An unmeasured topic is never called weak, and a
low confidence rating alone is a calibration signal rather than a weakness.
"""
from __future__ import annotations


import math
from collections import Counter, defaultdict
from datetime import datetime, timedelta, timezone

from fsrs import Card, Rating, Scheduler
from sqlalchemy import select
from sqlalchemy.orm import Session

from ..academic_models import LearningObjective, MistakeRecord
from ..models import CourseDocument, ProvenanceType, StudyAttempt, StudySession
from ..os_models import MemoryItem, ReviewCard
from ..timeutil import utcnow

HALF_LIFE_DAYS = 45
NOTE = "Status is a transparent internal planning heuristic based only on recorded attempts; it is not a scientific mastery score."
_fsrs = Scheduler(desired_retention=0.9, enable_fuzzing=False)


def wilson(correct: float, total: float, z: float = 1.28) -> tuple[float, float]:
    """80% interval for a proportion; honest at small samples, unlike a bare percentage."""
    if total <= 0:
        return 0.0, 1.0
    p = correct / total
    d = 1 + z * z / total
    mid, half = (p + z * z / (2 * total)) / d, z * math.sqrt(p * (1 - p) / total + z * z / (4 * total * total)) / d
    return max(0.0, mid - half), min(1.0, mid + half)


def _rating(a: StudyAttempt) -> Rating | None:
    if not a.total_count:
        return None
    share = (a.correct_count or 0) / a.total_count
    if share < 0.5:
        return Rating.Again
    if share < 0.8 or (a.hints_used or 0) > 0:
        return Rating.Hard
    return Rating.Easy if share == 1 and (a.confidence or 0) >= 5 and (a.difficulty or 0) >= 4 else Rating.Good


def record_attempt(db: Session, **fields) -> StudyAttempt:
    """The one way an attempt enters the system: stores evidence and reschedules review."""
    fields.setdefault("attempted_at", utcnow())
    row = StudyAttempt(**fields)
    db.add(row)
    db.flush()
    rating = _rating(row)
    if rating is not None:
        rc = db.scalar(select(ReviewCard).where(ReviewCard.module == row.module, ReviewCard.topic == row.topic))
        card = Card.from_json(rc.card_json) if rc else Card()
        when = row.attempted_at
        if card.last_review is None or when >= card.last_review:
            card, _ = _fsrs.review_card(card, rating, review_datetime=when.astimezone(timezone.utc))
            if rc is None:
                rc = ReviewCard(module=row.module, topic=row.topic, card_json="", due_at=card.due, reviews=0)
                db.add(rc)
            # Topic review is planned in days; same-day learning steps belong inside a session.
            rc.card_json, rc.due_at, rc.reviews = card.to_json(), max(card.due, when + timedelta(hours=20)), rc.reviews + 1
    db.commit()
    return row


def topic_states(db: Session, as_of: datetime | None = None, module: str | None = None) -> list[dict]:
    now = as_of or utcnow()
    if now.tzinfo is None:
        from ..timeutil import to_local
        now = to_local(now)
    key = lambda m, t: (m, t)  # noqa: E731
    attempts: dict[tuple, list[StudyAttempt]] = defaultdict(list)
    for a in db.scalars(select(StudyAttempt).where(StudyAttempt.attempted_at <= now).order_by(StudyAttempt.attempted_at)):
        attempts[key(a.module, a.topic)].append(a)
    sessions: dict[tuple, int] = defaultdict(int)
    for s in db.scalars(select(StudySession).where(StudySession.module.is_not(None), StudySession.topic.is_not(None), StudySession.ended_at.is_not(None))):
        sessions[key(s.module, s.topic)] += 1
    objectives: dict[tuple, int] = defaultdict(int)
    for o in db.scalars(select(LearningObjective).where(LearningObjective.topic.is_not(None))):
        objectives[key(o.module, o.topic)] += 1
    taught = {key(m, t) for m, t in db.execute(select(CourseDocument.module, CourseDocument.topic).where(
        CourseDocument.module.is_not(None), CourseDocument.topic.is_not(None), CourseDocument.superseded_by.is_(None)))}
    cards = {key(c.module, c.topic): c for c in db.scalars(select(ReviewCard))}
    mistakes: dict[tuple, list[MistakeRecord]] = defaultdict(list)
    for m in db.scalars(select(MistakeRecord).where(MistakeRecord.resolved.is_(False))):
        mistakes[key(m.module, m.topic)].append(m)
    self_reports = {i.subject.casefold(): i for i in db.scalars(select(MemoryItem).where(
        MemoryItem.predicate == "self_reported_difficulty", MemoryItem.status == "active"))}

    out = []
    for k in sorted({*attempts, *sessions, *objectives, *mistakes, *taught}, key=lambda x: (x[0].casefold(), x[1].casefold())):
        mod, topic = k
        if module and mod.casefold() != module.casefold():
            continue
        rows, card, open_mistakes = attempts[k], cards.get(k), mistakes[k]
        wc = wt = 0.0
        raw_c = raw_t = over = under = 0
        errors: Counter = Counter()
        for a in rows:
            if a.error_type:
                errors[a.error_type] += 1
            if a.total_count:
                w = 0.5 ** (max(0.0, (now - a.attempted_at).total_seconds()) / 86400 / HALF_LIFE_DAYS)
                wc, wt = wc + w * a.correct_count, wt + w * a.total_count
                raw_c, raw_t = raw_c + a.correct_count, raw_t + a.total_count
                share = a.correct_count / a.total_count
                over += bool(a.confidence and a.confidence >= 4 and share < 0.5)
                under += bool(a.confidence and a.confidence <= 2 and share >= 0.8)
        lo, hi = wilson(wc, wt)
        accuracy, share = (raw_c / raw_t if raw_t else None), (wc / wt if wt else None)
        repeated = [e for e, n in errors.items() if n >= 2]
        days = {a.attempted_at.date() for a in rows if a.total_count}
        reasons = []
        if not rows:
            state = "studied_unmeasured" if sessions[k] else "never_studied"
            reasons.append(f"{sessions[k]} study session(s) but nothing tested" if sessions[k] else "no session or attempt is recorded")
        elif raw_t < 3 or (raw_t < 5 and len(rows) < 2):
            state = "insufficient_evidence"
            reasons.append(f"only {raw_t} scored question(s)")
        elif share < 0.85 and (over >= 2 or repeated):
            state = "misunderstood"
            if over >= 2:
                reasons.append(f"{over} attempts were confident but mostly wrong")
            if repeated:
                reasons.append(f"the same error came up repeatedly: {', '.join(repeated)}")
        elif share < 0.70:
            state = "weak"
            reasons.append(f"recorded accuracy is {accuracy:.0%} over {raw_t} questions")
        elif card and card.due_at <= now:
            state = "retrieval_due"
            reasons.append(f"spaced review has been due since {card.due_at:%d %b}")
        elif lo >= 0.70 and len(days) >= 2:
            state = "demonstrated"
            reasons.append(f"{raw_c}/{raw_t} correct across {len(days)} separate days")
        else:
            state = "developing"
            reasons.append(f"{raw_c}/{raw_t} correct; " + ("needs success on another day" if len(days) < 2 else "not yet consistent"))
        if under >= 2:
            reasons.append("you do better than you expect here")
        report = self_reports.get(topic.casefold())
        if report:
            reasons.append("you said you find this hard")
        out.append({
            "module": mod, "topic": topic, "state": state, "reasons": reasons, "attempts": len(rows), "scored_questions": raw_t,
            "correct_questions": raw_c, "accuracy": accuracy, "range": [round(lo, 2), round(hi, 2)] if raw_t else None,
            "evidence_strength": "none" if not raw_t else "low" if raw_t < 5 else "moderate" if raw_t < 15 else "good",
            "calibration": {"overconfident": over, "underconfident": under}, "repeated_errors": repeated, "open_mistakes": len(open_mistakes),
            "objectives": objectives[k], "self_reported_hard": bool(report), "next_review": card.due_at if card else None,
            "last_attempted_at": rows[-1].attempted_at if rows else None,
        })
    rank = ["misunderstood", "weak", "retrieval_due", "developing", "insufficient_evidence", "studied_unmeasured", "never_studied", "demonstrated"]
    out.sort(key=lambda r: (rank.index(r["state"]), not r["self_reported_hard"], r["module"], r["topic"]))
    return out


_LEGACY = {"misunderstood": "weak", "weak": "weak", "retrieval_due": "requires_retrieval", "developing": "developing",
           "insufficient_evidence": "insufficient_evidence", "demonstrated": "stable"}
_ACTIONS = {
    "weak": "Do 30 minutes of closed-notes practice, then review mistakes for 15 minutes.",
    "requires_retrieval": "Do 20 minutes of retrieval practice from memory before consulting notes.",
    "developing": "Attempt a short problem set without notes and record errors/confidence.",
}


def topic_evidence(db: Session, as_of: datetime | None = None) -> list[dict]:
    """The pre-1.0 view of `topic_states`, kept for existing API clients."""
    now = as_of or utcnow()
    out = []
    for r in topic_states(db, now):
        if r["state"] not in _LEGACY:
            continue
        status = _LEGACY[r["state"]]
        rows = db.scalars(select(StudyAttempt).where(StudyAttempt.module == r["module"], StudyAttempt.topic == r["topic"])).all()
        conf = [a.confidence for a in rows if a.confidence is not None]
        goals = [a.learning_objective for a in rows if a.learning_objective]
        out.append({
            "module": r["module"], "topic": r["topic"], "learning_objective": goals[-1] if goals else None, "status": status,
            "evidence_count": r["attempts"], "scored_questions": r["scored_questions"], "correct_questions": r["correct_questions"],
            "accuracy": r["accuracy"], "average_confidence": sum(conf) / len(conf) if conf else None, "last_attempted_at": r["last_attempted_at"],
            "days_since_attempt": max(0, (r["last_attempted_at"] and (now if now.tzinfo else utcnow()) - r["last_attempted_at"]).days),
            "reasons": r["reasons"], "recommended_action": _ACTIONS.get(status), "measurement_note": NOTE,
        })
    return out


def note_mistake(db: Session, *, module: str, topic: str, description: str, mistake_type: str | None = None, correction: str | None = None,
                 attempt_id: int | None = None, source: str = "quiz") -> MistakeRecord:
    row = MistakeRecord(module=module, topic=topic, occurred_at=utcnow(), description=description, mistake_type=mistake_type,
                        correction=correction, study_attempt_id=attempt_id, source=source, provenance_type=ProvenanceType.OBSERVATION)
    db.add(row)
    db.commit()
    return row


