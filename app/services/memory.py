"""Structured memory: what Life OS believes, why, and since when.

Statements are never overwritten. A correction closes the old one and links to the new,
so history stays inspectable. Anything a model produced is stored as an inference and can
never replace something the user said.
"""
from __future__ import annotations

import re
from collections import defaultdict

from sqlalchemy import or_, select
from sqlalchemy.orm import Session

from ..models import ProvenanceType
from ..os_models import MemoryItem
from ..timeutil import utcnow

ENTITY_TYPES = {"person", "organisation", "module", "project", "goal", "skill", "commitment", "topic", "preference", "habit", "decision", "observation", "me"}
# Only these can hold one value at a time; "likes" can have many.
SINGLE_VALUED = {"is", "role", "works_at", "studies_at", "email", "birthday", "start_date", "target", "status", "prefers_time", "supervisor", "located_in", "degree"}
_TRUST = {ProvenanceType.FACT: 3, ProvenanceType.OBSERVATION: 3, ProvenanceType.EXTERNAL_SOURCE: 2, ProvenanceType.USER_ESTIMATE: 2,
          ProvenanceType.AI_INFERENCE: 1, ProvenanceType.AI_RECOMMENDATION: 0}


def active(db: Session):
    now = utcnow()
    return db.scalars(select(MemoryItem).where(MemoryItem.status.in_(["active", "conflict"]),
                                               or_(MemoryItem.valid_to.is_(None), MemoryItem.valid_to > now)).order_by(MemoryItem.id)).all()


def remember(db: Session, *, subject: str, predicate: str, value: str, entity_type: str = "observation", provenance: ProvenanceType = ProvenanceType.FACT,
             source: str = "user", confidence: float | None = None, durable: bool = True, valid_to=None) -> MemoryItem:
    subject, value = subject.strip(), value.strip()
    predicate = re.sub(r"\W+", "_", predicate.strip().lower()).strip("_")
    if not (subject and predicate and value):
        raise ValueError("a memory needs a subject, a relation and a value")
    if entity_type not in ENTITY_TYPES:
        raise ValueError(f"entity_type must be one of {', '.join(sorted(ENTITY_TYPES))}")
    if provenance in {ProvenanceType.AI_INFERENCE, ProvenanceType.AI_RECOMMENDATION} and confidence is None:
        raise ValueError("an inference must carry a confidence")
    same = [m for m in active(db) if m.subject.casefold() == subject.casefold() and m.predicate == predicate]
    for m in same:
        if m.value.casefold() == value.casefold():
            if _TRUST[provenance] > _TRUST[m.provenance_type]:
                m.provenance_type, m.source, m.confidence = provenance, source, confidence
                db.commit()
            return m
    row = MemoryItem(entity_type=entity_type, subject=subject, predicate=predicate, value=value, provenance_type=provenance, source=source,
                     confidence=confidence, durable=durable, valid_to=valid_to)
    db.add(row)
    db.flush()
    if predicate in SINGLE_VALUED and same:
        newest = same[-1]
        if _TRUST[provenance] > _TRUST[newest.provenance_type] or (provenance == ProvenanceType.FACT and source == "user"):
            for m in same:
                m.status, m.valid_to, m.superseded_by = "superseded", utcnow(), row.id
        else:
            # Neither source clearly wins, so both are shown and the user decides.
            row.status = "conflict"
            for m in same:
                m.status = "conflict"
    db.commit()
    return row


def correct(db: Session, item: MemoryItem, value: str) -> MemoryItem:
    new = MemoryItem(entity_type=item.entity_type, subject=item.subject, predicate=item.predicate, value=value.strip(),
                     provenance_type=ProvenanceType.FACT, source="user_correction", durable=item.durable)
    db.add(new)
    db.flush()
    for m in active(db):
        if m.id == item.id or (m.id != new.id and m.predicate == item.predicate and m.subject.casefold() == item.subject.casefold()
                               and m.status == "conflict"):
            m.status, m.valid_to, m.superseded_by = "superseded", utcnow(), new.id
    db.commit()
    return new


def recall(db: Session, query: str, limit: int = 8) -> list[MemoryItem]:
    words = {w for w in re.findall(r"[a-z0-9]{3,}", query.casefold())} - {"what", "about", "know", "you", "the", "who", "remember", "does", "tell"}
    scored = []
    for m in active(db):
        have = set(re.findall(r"[a-z0-9]{3,}", f"{m.subject} {m.predicate} {m.value}".casefold()))
        n = len(words & have)
        if n:
            scored.append((n / len(words) + 0.1 * _TRUST[m.provenance_type], m.id, m))
    return [m for _, _, m in sorted(scored, key=lambda x: (-x[0], -x[1]))[:limit]]


def neighbourhood(db: Session, module: str, topic: str) -> dict:
    """The chain from a topic to its sources, mistakes, assessments and tasks. The relational
    tables already hold this graph, so it is a query rather than a second database."""
    from ..academic_models import Assessment, LearningObjective, MistakeRecord
    from ..models import CourseDocument, Task
    from .rag import search_course

    objectives = db.execute(select(LearningObjective, CourseDocument).join(CourseDocument, CourseDocument.id == LearningObjective.source_document_id)
                            .where(LearningObjective.module == module)).all()
    low = topic.casefold()
    near = [(o, d) for o, d in objectives if low in f"{o.topic or ''} {o.objective}".casefold()]
    docs: dict[int, dict] = {}
    try:
        for h in search_course(db, topic, module=module, limit=8):
            docs.setdefault(h["document_id"], {"id": h["document_id"], "title": h["title"], "type": h["document_type"], "page": h["page"]})
    except ValueError:
        pass
    return {
        "module": module, "topic": topic,
        "objectives": [{"id": o.id, "objective": o.objective, "source": d.title, "page": o.page} for o, d in near[:10]],
        "documents": list(docs.values()),
        "mistakes": [{"id": m.id, "description": m.description, "type": m.mistake_type, "resolved": m.resolved} for m in db.scalars(
            select(MistakeRecord).where(MistakeRecord.module == module, MistakeRecord.topic == topic).order_by(MistakeRecord.id.desc()).limit(10))],
        "assessments": [{"id": a.id, "title": a.title, "deadline": a.deadline} for a in db.scalars(
            select(Assessment).where(Assessment.module == module, Assessment.deadline >= utcnow()).order_by(Assessment.deadline).limit(5))],
        "tasks": [{"id": t.id, "title": t.title} for t in db.scalars(
            select(Task).where(Task.module == module, Task.topic == topic, Task.completed.is_(False)).limit(10))],
    }


def by_entity(db: Session) -> list[dict]:
    groups: dict[tuple, list] = defaultdict(list)
    for m in active(db):
        groups[(m.entity_type, m.subject)].append(m)
    return [{"entity_type": t, "subject": s, "items": [serialize(m) for m in ms]} for (t, s), ms in sorted(groups.items())]


def serialize(m: MemoryItem) -> dict:
    return {"id": m.id, "entity_type": m.entity_type, "subject": m.subject, "predicate": m.predicate, "value": m.value, "provenance": m.provenance_type.value,
            "source": m.source, "confidence": m.confidence, "status": m.status, "durable": m.durable, "valid_from": m.valid_from, "valid_to": m.valid_to}
