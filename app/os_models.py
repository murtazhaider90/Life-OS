"""Tables introduced in 1.0: learning, planning, projects, memory, assistant, operations."""
from __future__ import annotations

from datetime import datetime

from sqlalchemy import Boolean, Enum, Float, ForeignKey, Integer, LargeBinary, String, Text, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column

from .db import Base
from .models import ProvenanceType
from .timeutil import UTCDateTime, utcnow


def _pk():
    return mapped_column(primary_key=True)


def _created():
    return mapped_column(UTCDateTime(), default=utcnow)


class AppSetting(Base):
    __tablename__ = "app_settings"
    key: Mapped[str] = mapped_column(String(80), primary_key=True)
    value_json: Mapped[str] = mapped_column(Text)


class AcademicModule(Base):
    __tablename__ = "academic_modules"
    id: Mapped[int] = _pk()
    name: Mapped[str] = mapped_column(String(120), unique=True)
    code: Mapped[str | None] = mapped_column(String(30), nullable=True)
    credits: Mapped[float | None] = mapped_column(Float, nullable=True)
    academic_year: Mapped[str | None] = mapped_column(String(30), nullable=True)
    study_year: Mapped[int | None] = mapped_column(Integer, nullable=True)
    semester: Mapped[str | None] = mapped_column(String(30), nullable=True)
    pass_mark: Mapped[float | None] = mapped_column(Float, nullable=True)
    target_mark: Mapped[float | None] = mapped_column(Float, nullable=True)
    prerequisites_json: Mapped[str] = mapped_column(Text, default="[]")
    created_at: Mapped[datetime] = _created()


class ReviewCard(Base):
    """FSRS memory state for one topic or objective."""
    __tablename__ = "review_cards"
    __table_args__ = (UniqueConstraint("module", "topic", name="uq_review_card_topic"),)
    id: Mapped[int] = _pk()
    module: Mapped[str] = mapped_column(String(120), index=True)
    topic: Mapped[str] = mapped_column(String(160), index=True)
    card_json: Mapped[str] = mapped_column(Text)
    due_at: Mapped[datetime] = mapped_column(UTCDateTime(), index=True)
    reviews: Mapped[int] = mapped_column(Integer, default=0)


class Question(Base):
    __tablename__ = "question_bank"
    id: Mapped[int] = _pk()
    fingerprint: Mapped[str] = mapped_column(String(64), unique=True)
    module: Mapped[str] = mapped_column(String(120), index=True)
    topic: Mapped[str] = mapped_column(String(160), index=True)
    kind: Mapped[str] = mapped_column(String(20))  # numeric | cloze | explain | mcq
    prompt: Mapped[str] = mapped_column(Text)
    answer_json: Mapped[str] = mapped_column(Text)
    hints_json: Mapped[str] = mapped_column(Text, default="[]")
    difficulty: Mapped[int] = mapped_column(Integer, default=2)
    objective_id: Mapped[int | None] = mapped_column(ForeignKey("learning_objectives.id", ondelete="SET NULL"), nullable=True)
    source_chunk_id: Mapped[int | None] = mapped_column(ForeignKey("course_chunks.id", ondelete="SET NULL"), nullable=True)
    origin: Mapped[str] = mapped_column(String(40))  # computed_template | course_source | provider
    created_at: Mapped[datetime] = _created()


class Project(Base):
    __tablename__ = "projects"
    id: Mapped[int] = _pk()
    name: Mapped[str] = mapped_column(String(200))
    kind: Mapped[str] = mapped_column(String(40), default="project")  # project | coursework | goal | skill | research
    parent_id: Mapped[int | None] = mapped_column(ForeignKey("projects.id", ondelete="SET NULL"), nullable=True)
    assessment_id: Mapped[int | None] = mapped_column(ForeignKey("assessments.id", ondelete="SET NULL"), nullable=True)
    status: Mapped[str] = mapped_column(String(20), default="active", index=True)
    outcome: Mapped[str | None] = mapped_column(Text, nullable=True)
    deadline: Mapped[datetime | None] = mapped_column(UTCDateTime(), nullable=True)
    repo_url: Mapped[str | None] = mapped_column(String(300), nullable=True)
    created_at: Mapped[datetime] = _created()


class ProjectItem(Base):
    __tablename__ = "project_items"
    id: Mapped[int] = _pk()
    project_id: Mapped[int] = mapped_column(ForeignKey("projects.id", ondelete="CASCADE"), index=True)
    kind: Mapped[str] = mapped_column(String(30), index=True)
    title: Mapped[str] = mapped_column(Text)
    body: Mapped[str | None] = mapped_column(Text, nullable=True)
    status: Mapped[str] = mapped_column(String(20), default="open")
    workstream: Mapped[str | None] = mapped_column(String(120), nullable=True)
    owner: Mapped[str | None] = mapped_column(String(120), nullable=True)
    due_at: Mapped[datetime | None] = mapped_column(UTCDateTime(), nullable=True)
    evidence: Mapped[str | None] = mapped_column(Text, nullable=True)
    source_chunk_id: Mapped[int | None] = mapped_column(ForeignKey("course_chunks.id", ondelete="SET NULL"), nullable=True)
    provenance_type: Mapped[ProvenanceType] = mapped_column(Enum(ProvenanceType), default=ProvenanceType.FACT)
    created_at: Mapped[datetime] = _created()


class TaskDependency(Base):
    __tablename__ = "task_dependencies"
    __table_args__ = (UniqueConstraint("task_id", "depends_on_id", name="uq_task_dependency"),)
    id: Mapped[int] = _pk()
    task_id: Mapped[int] = mapped_column(ForeignKey("tasks.id", ondelete="CASCADE"), index=True)
    depends_on_id: Mapped[int] = mapped_column(ForeignKey("tasks.id", ondelete="CASCADE"), index=True)


class Schedule(Base):
    __tablename__ = "schedules"
    id: Mapped[int] = _pk()
    status: Mapped[str] = mapped_column(String(20), default="active", index=True)
    reason: Mapped[str] = mapped_column(String(80))
    solver: Mapped[str] = mapped_column(String(40))
    horizon_start: Mapped[datetime] = mapped_column(UTCDateTime())
    horizon_end: Mapped[datetime] = mapped_column(UTCDateTime())
    report_json: Mapped[str] = mapped_column(Text, default="{}")
    created_at: Mapped[datetime] = _created()


class ScheduleBlock(Base):
    __tablename__ = "schedule_blocks"
    id: Mapped[int] = _pk()
    schedule_id: Mapped[int] = mapped_column(ForeignKey("schedules.id", ondelete="CASCADE"), index=True)
    task_id: Mapped[int] = mapped_column(ForeignKey("tasks.id", ondelete="CASCADE"), index=True)
    starts_at: Mapped[datetime] = mapped_column(UTCDateTime(), index=True)
    ends_at: Mapped[datetime] = mapped_column(UTCDateTime())
    status: Mapped[str] = mapped_column(String(20), default="planned", index=True)  # planned|done|missed
    pinned: Mapped[bool] = mapped_column(Boolean, default=False)
    rationale: Mapped[str] = mapped_column(Text, default="")


class MemoryItem(Base):
    """A temporally valid statement about an entity: (subject) -predicate-> value."""
    __tablename__ = "memory_items"
    id: Mapped[int] = _pk()
    entity_type: Mapped[str] = mapped_column(String(40), index=True)
    subject: Mapped[str] = mapped_column(String(200), index=True)
    predicate: Mapped[str] = mapped_column(String(80), index=True)
    value: Mapped[str] = mapped_column(Text)
    provenance_type: Mapped[ProvenanceType] = mapped_column(Enum(ProvenanceType))
    source: Mapped[str] = mapped_column(String(120))
    confidence: Mapped[float | None] = mapped_column(Float, nullable=True)
    durable: Mapped[bool] = mapped_column(Boolean, default=True)
    valid_from: Mapped[datetime] = mapped_column(UTCDateTime(), default=utcnow)
    valid_to: Mapped[datetime | None] = mapped_column(UTCDateTime(), nullable=True)
    status: Mapped[str] = mapped_column(String(20), default="active", index=True)  # active|superseded|conflict|retracted
    superseded_by: Mapped[int | None] = mapped_column(Integer, nullable=True)
    created_at: Mapped[datetime] = _created()


class ActionProposal(Base):
    __tablename__ = "action_proposals"
    id: Mapped[int] = _pk()
    summary: Mapped[str] = mapped_column(Text)
    actions_json: Mapped[str] = mapped_column(Text)
    status: Mapped[str] = mapped_column(String(20), default="pending", index=True)
    origin: Mapped[str] = mapped_column(String(40))  # rules | provider
    created_at: Mapped[datetime] = _created()
    expires_at: Mapped[datetime] = mapped_column(UTCDateTime())
    result_json: Mapped[str] = mapped_column(Text, default="[]")


class AuditLog(Base):
    __tablename__ = "audit_log"
    id: Mapped[int] = _pk()
    at: Mapped[datetime] = mapped_column(UTCDateTime(), default=utcnow, index=True)
    actor: Mapped[str] = mapped_column(String(40))
    tool: Mapped[str] = mapped_column(String(80), index=True)
    args_json: Mapped[str] = mapped_column(Text)
    result: Mapped[str] = mapped_column(Text)
    undo_json: Mapped[str | None] = mapped_column(Text, nullable=True)
    undone: Mapped[bool] = mapped_column(Boolean, default=False)


class Nudge(Base):
    __tablename__ = "nudges"
    id: Mapped[int] = _pk()
    key: Mapped[str] = mapped_column(String(200), index=True)
    kind: Mapped[str] = mapped_column(String(60), index=True)
    message: Mapped[str] = mapped_column(Text)
    evidence_json: Mapped[str] = mapped_column(Text, default="[]")
    suggested_text: Mapped[str | None] = mapped_column(Text, nullable=True)
    urgency: Mapped[int] = mapped_column(Integer, default=1)
    status: Mapped[str] = mapped_column(String(20), default="open", index=True)  # open|dismissed|resolved
    created_at: Mapped[datetime] = _created()
    delivered_at: Mapped[datetime | None] = mapped_column(UTCDateTime(), nullable=True)
    snooze_until: Mapped[datetime | None] = mapped_column(UTCDateTime(), nullable=True)


class Job(Base):
    __tablename__ = "jobs"
    id: Mapped[int] = _pk()
    kind: Mapped[str] = mapped_column(String(40))
    payload_json: Mapped[str] = mapped_column(Text)
    status: Mapped[str] = mapped_column(String(20), default="queued", index=True)
    done: Mapped[int] = mapped_column(Integer, default=0)
    total: Mapped[int] = mapped_column(Integer, default=0)
    message: Mapped[str] = mapped_column(Text, default="")
    results_json: Mapped[str] = mapped_column(Text, default="[]")
    created_at: Mapped[datetime] = _created()
    updated_at: Mapped[datetime] = mapped_column(UTCDateTime(), default=utcnow, onupdate=utcnow)


class WatchedFolder(Base):
    __tablename__ = "watched_folders"
    id: Mapped[int] = _pk()
    path: Mapped[str] = mapped_column(String(600), unique=True)
    module: Mapped[str | None] = mapped_column(String(120), nullable=True)
    academic_year: Mapped[str | None] = mapped_column(String(30), nullable=True)
    enabled: Mapped[bool] = mapped_column(Boolean, default=True)
    last_scan_at: Mapped[datetime | None] = mapped_column(UTCDateTime(), nullable=True)


class IndexedFile(Base):
    """Lets a rescan skip unchanged files and resume an interrupted import."""
    __tablename__ = "indexed_files"
    path: Mapped[str] = mapped_column(String(800), primary_key=True)
    size: Mapped[int] = mapped_column(Integer)
    mtime: Mapped[float] = mapped_column(Float)
    document_id: Mapped[int | None] = mapped_column(Integer, nullable=True)
    status: Mapped[str] = mapped_column(String(30))
    detail: Mapped[str | None] = mapped_column(Text, nullable=True)


class ChunkEmbedding(Base):
    __tablename__ = "chunk_embeddings"
    chunk_id: Mapped[int] = mapped_column(ForeignKey("course_chunks.id", ondelete="CASCADE"), primary_key=True)
    model: Mapped[str] = mapped_column(String(120), primary_key=True)
    vector: Mapped[bytes] = mapped_column(LargeBinary)
