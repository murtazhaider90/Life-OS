"""Coursework briefs to a traceable project: requirements, criteria, milestones."""
from __future__ import annotations

import json
import re
from datetime import timedelta

from sqlalchemy import select
from sqlalchemy.orm import Session

from ..academic_models import Assessment
from ..models import CourseChunk, CourseDocument, ProvenanceType, Task
from ..os_models import Project, ProjectItem
from ..timeutil import to_local, utcnow
from .rag import detect_untrusted_instructions

_MUST = re.compile(r"\b(?:must|shall|should|required to|are to|need to|has to|have to|submit|include|provide|ensure|produce)\b", re.I)
_LIMIT = re.compile(r"\b(?:maximum|no more than|at most|limit|minimum|at least|exceed|word count|pages?|words?)\b.*\d|\d.*\b(?:pages?|words?|slides?|minutes?)\b", re.I)
_DELIVER = re.compile(r"\b(?:submit|hand in|upload|deliverables?|produce|report|presentation|poster|drawing|cad|code|script|model)\b", re.I)
_LATE = re.compile(r"\b(?:late|penalt|extension|plagiaris|collusion|academic misconduct|generative ai)\b", re.I)


def _sentences(text: str) -> list[str]:
    out = []
    for p in re.split(r"\n+|(?<=[.;!?])\s+(?=[A-Z(•\-\d])", text):
        p = re.sub(r"^[\s•*\-–—]+|^\(?[a-z0-9]{1,2}[).]\s+", "", p.strip())
        p = re.sub(r"\s+", " ", p).strip()
        if len(p) >= 15:
            out.append(p[:600])
    return out


def extract_requirements(db: Session, assessment: Assessment) -> dict:
    """Explicit statements only, each tied to the passage it came from."""
    docs = [assessment.source_document_id] if assessment.source_document_id else []
    if docs:
        # A rubric in the same module that names this assessment belongs with it.
        for d in db.scalars(select(CourseDocument).where(CourseDocument.module == assessment.module,
                                                          CourseDocument.document_type == "marking_criteria",
                                                          CourseDocument.superseded_by.is_(None))):
            if d.id not in docs:
                docs.append(d.id)
    found, seen, ignored = [], set(), 0
    for doc_id in docs:
        doc = db.get(CourseDocument, doc_id)
        if doc is None:
            continue
        for c in db.scalars(select(CourseChunk).where(CourseChunk.document_id == doc_id).order_by(CourseChunk.chunk_index)):
            for s in _sentences(c.content):
                if s.casefold() in seen:
                    continue
                if detect_untrusted_instructions(s):
                    ignored += 1
                    continue
                if doc.document_type == "marking_criteria":
                    kind = "criterion" if re.search(r"\d+\s*(?:%|marks?)", s) or "|" in s else None
                elif _LATE.search(s):
                    kind = "policy"
                elif _LIMIT.search(s) and _MUST.search(s) or re.search(r"\b(?:no more than|maximum|at most|must not exceed)\b", s, re.I):
                    kind = "constraint"
                elif _MUST.search(s) and _DELIVER.search(s):
                    kind = "deliverable"
                elif _MUST.search(s):
                    kind = "requirement"
                else:
                    kind = None
                if kind:
                    seen.add(s.casefold())
                    found.append({"kind": kind, "text": s, "chunk_id": c.id, "document": doc.title, "page": c.page, "section": c.section})
    missing = []
    if assessment.deadline is None:
        missing.append("No deadline was found in the brief.")
    if assessment.weight_percent is None:
        missing.append("No weighting was found in the brief.")
    if not any(f["kind"] == "criterion" for f in found) and json.loads(assessment.criteria_json or "[]") == []:
        missing.append("No marking criteria were found. Import the rubric if there is one.")
    if not docs:
        missing.append("This assessment has no source document, so nothing could be extracted.")
    return {"items": found, "missing": missing, "ignored_instruction_like": ignored}


PHASES = [("Understand the brief and open questions", 0.08), ("Theory, data and method", 0.22), ("Main work", 0.38),
          ("Write up", 0.22), ("Check against every requirement and submit", 0.10)]


def execution_plan(db: Session, assessment: Assessment, hours: float | None = None) -> dict:
    req = extract_requirements(db, assessment)
    n = sum(i["kind"] in {"deliverable", "requirement"} for i in req["items"])
    # Without your own estimate this is only a starting guess, and is labelled as one.
    likely = (hours or min(40, 6 + 1.5 * n)) * 60
    now, due = utcnow(), assessment.deadline
    steps, used = [], 0.0
    for title, share in PHASES:
        used += share
        minutes = max(30, round(likely * share / 15) * 15)
        when = now + (due - timedelta(days=1) - now) * used if due and due > now + timedelta(days=2) else due
        if when and when != due:
            when = to_local(when).replace(hour=17, minute=0, second=0, microsecond=0)
        steps.append({"title": f"{assessment.title}: {title.lower()}", "minutes": minutes, "high_minutes": round(minutes * 1.6 / 15) * 15,
                      "milestone_at": when})
    return {"assessment_id": assessment.id, "title": assessment.title, "module": assessment.module, "deadline": due,
            "weight_percent": assessment.weight_percent, "requirements": req["items"], "missing": req["missing"],
            "ignored_instruction_like": req["ignored_instruction_like"], "steps": steps,
            "effort_basis": "your estimate" if hours else "a rough guess from the number of requirements; replace it when you can"}


def create_project(db: Session, assessment: Assessment, hours: float | None = None) -> Project:
    existing = db.scalar(select(Project).where(Project.assessment_id == assessment.id, Project.status == "active"))
    if existing:
        return existing
    from .scheduler import add_dependency

    plan = execution_plan(db, assessment, hours)
    project = Project(name=assessment.title, kind="coursework", assessment_id=assessment.id, deadline=assessment.deadline,
                      outcome=f"{assessment.module}: every explicit requirement met with evidence")
    db.add(project)
    db.flush()
    for i in plan["requirements"]:
        db.add(ProjectItem(project_id=project.id, kind=i["kind"], title=i["text"], source_chunk_id=i["chunk_id"],
                           provenance_type=ProvenanceType.EXTERNAL_SOURCE))
    previous = None
    for s in plan["steps"]:
        t = Task(title=s["title"][:240], module=assessment.module, topic=None, duration_minutes=min(s["minutes"], 2400),
                 effort_high_minutes=s["high_minutes"], priority=4, deadline=s["milestone_at"], project_id=project.id,
                 assessment_id=assessment.id, provenance_type=ProvenanceType.AI_RECOMMENDATION, source="coursework_plan")
        db.add(t)
        db.flush()
        if previous:
            add_dependency(db, t.id, previous)
        previous = t.id
    db.commit()
    return project


def compliance(db: Session, project: Project) -> dict:
    items = db.scalars(select(ProjectItem).where(ProjectItem.project_id == project.id, ProjectItem.kind.in_(
        ["requirement", "deliverable", "constraint", "criterion"]))).all()
    gaps = [i for i in items if i.status != "done" or not (i.evidence or "").strip()]
    return {"total": len(items), "met_with_evidence": len(items) - len(gaps),
            "gaps": [{"id": i.id, "kind": i.kind, "title": i.title, "why": "not marked done" if i.status != "done" else "no evidence recorded"} for i in gaps],
            "deadline": to_local(project.deadline).isoformat() if project.deadline else None}
