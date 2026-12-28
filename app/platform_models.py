"""Tables for devices, connected sources, attention and self-adaptation."""
from __future__ import annotations

from datetime import datetime

from sqlalchemy import Boolean, Float, ForeignKey, Integer, String, Text, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column

from .db import Base
from .os_models import _created, _pk
from .timeutil import UTCDateTime


class Device(Base):
    __tablename__ = "devices"
    id: Mapped[int] = _pk()
    name: Mapped[str] = mapped_column(String(80))
    token_hash: Mapped[str] = mapped_column(String(64), unique=True)
    scope: Mapped[str] = mapped_column(String(20))  # app | shortcut
    created_at: Mapped[datetime] = _created()
    last_seen_at: Mapped[datetime | None] = mapped_column(UTCDateTime(), nullable=True)


class PushSubscription(Base):
    __tablename__ = "push_subscriptions"
    id: Mapped[int] = _pk()
    endpoint: Mapped[str] = mapped_column(String(800), unique=True)
    p256dh: Mapped[str] = mapped_column(String(200))
    auth: Mapped[str] = mapped_column(String(80))
    device_id: Mapped[int | None] = mapped_column(ForeignKey("devices.id", ondelete="CASCADE"), nullable=True)


class AttentionEvent(Base):
    """What the camera check concluded. Images never leave the browser tab."""
    __tablename__ = "attention_events"
    id: Mapped[int] = _pk()
    study_session_id: Mapped[int | None] = mapped_column(ForeignKey("study_sessions.id", ondelete="CASCADE"), nullable=True, index=True)
    kind: Mapped[str] = mapped_column(String(20))  # phone | away
    started_at: Mapped[datetime] = mapped_column(UTCDateTime(), index=True)
    ended_at: Mapped[datetime] = mapped_column(UTCDateTime())


class Source(Base):
    """A connected calendar, mailbox or Moodle. Secrets are kept in the system keychain, not here."""
    __tablename__ = "sources"
    id: Mapped[int] = _pk()
    kind: Mapped[str] = mapped_column(String(20))  # calendar | moodle_calendar | imap | microsoft | moodle_files
    name: Mapped[str] = mapped_column(String(120))
    account: Mapped[str | None] = mapped_column(String(200), nullable=True)
    server: Mapped[str | None] = mapped_column(String(200), nullable=True)
    enabled: Mapped[bool] = mapped_column(Boolean, default=True)
    cursor: Mapped[str | None] = mapped_column(Text, nullable=True)
    last_ok_at: Mapped[datetime | None] = mapped_column(UTCDateTime(), nullable=True)
    last_try_at: Mapped[datetime | None] = mapped_column(UTCDateTime(), nullable=True)
    state: Mapped[str] = mapped_column(String(20), default="new")  # new | ok | signed_out | error
    detail: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = _created()


class MailItem(Base):
    __tablename__ = "mail_items"
    __table_args__ = (UniqueConstraint("source_id", "message_id", name="uq_mail_message"),)
    id: Mapped[int] = _pk()
    source_id: Mapped[int] = mapped_column(ForeignKey("sources.id", ondelete="CASCADE"), index=True)
    message_id: Mapped[str] = mapped_column(String(400))
    sender: Mapped[str] = mapped_column(String(200))
    subject: Mapped[str] = mapped_column(String(400))
    received_at: Mapped[datetime] = mapped_column(UTCDateTime(), index=True)
    category: Mapped[str] = mapped_column(String(20), index=True)  # action | meeting | info | bulk
    excerpt: Mapped[str | None] = mapped_column(Text, nullable=True)  # only the sentence that mattered
    suggestion_json: Mapped[str | None] = mapped_column(Text, nullable=True)
    suspicious: Mapped[bool] = mapped_column(Boolean, default=False)
    status: Mapped[str] = mapped_column(String(20), default="new", index=True)  # new | added | dismissed


class Tracker(Base):
    __tablename__ = "trackers"
    id: Mapped[int] = _pk()
    name: Mapped[str] = mapped_column(String(80), unique=True)
    unit: Mapped[str | None] = mapped_column(String(30), nullable=True)
    kind: Mapped[str] = mapped_column(String(10), default="number")  # number | yesno
    combine: Mapped[str] = mapped_column(String(10), default="last")  # last | sum, per day
    active: Mapped[bool] = mapped_column(Boolean, default=True)
    created_at: Mapped[datetime] = _created()


class TrackerEntry(Base):
    __tablename__ = "tracker_entries"
    id: Mapped[int] = _pk()
    tracker_id: Mapped[int] = mapped_column(ForeignKey("trackers.id", ondelete="CASCADE"), index=True)
    at: Mapped[datetime] = mapped_column(UTCDateTime(), index=True)
    value: Mapped[float] = mapped_column(Float)


class Automation(Base):
    __tablename__ = "automations"
    id: Mapped[int] = _pk()
    name: Mapped[str] = mapped_column(String(160))
    trigger_json: Mapped[str] = mapped_column(Text)
    action_json: Mapped[str] = mapped_column(Text)
    enabled: Mapped[bool] = mapped_column(Boolean, default=True)
    origin: Mapped[str] = mapped_column(String(20), default="user")  # built_in | user | learned
    last_run_at: Mapped[datetime | None] = mapped_column(UTCDateTime(), nullable=True)
    created_at: Mapped[datetime] = _created()


class Adaptation(Base):
    """A change Life OS made or wants to make to itself, with the evidence behind it."""
    __tablename__ = "adaptations"
    id: Mapped[int] = _pk()
    key: Mapped[str] = mapped_column(String(160), index=True)
    title: Mapped[str] = mapped_column(Text)
    evidence: Mapped[str] = mapped_column(Text)
    tool: Mapped[str] = mapped_column(String(80))
    args_json: Mapped[str] = mapped_column(Text)
    status: Mapped[str] = mapped_column(String(20), default="proposed", index=True)  # proposed | applied | reverted | dismissed
    audit_id: Mapped[int | None] = mapped_column(Integer, nullable=True)
    created_at: Mapped[datetime] = _created()
