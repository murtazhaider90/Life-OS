"""Versioned, forward-only SQLite migrations.

Each step runs in its own transaction. Before the first pending step touches an
existing database, a consistent copy is written with SQLite's backup API, so
rolling back means restoring that file (see docs/OPERATIONS.md).
"""
from __future__ import annotations

import sqlite3
from datetime import datetime, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

from .config import get_settings

NEW_COLUMNS = {
    "tasks": {
        "project_id": "INTEGER", "assessment_id": "INTEGER",
        "effort_high_minutes": "INTEGER", "not_before": "DATETIME",
    },
    "calendar_events": {"recurrence": "VARCHAR(300)", "travel_minutes": "INTEGER NOT NULL DEFAULT 0", "timezone": "VARCHAR(60)", "exdates": "TEXT"},
    "course_documents": {
        "superseded_by": "INTEGER", "stored_path": "VARCHAR(600)", "extraction_note": "TEXT",
    },
    "course_chunks": {"section": "VARCHAR(300)", "extraction": "VARCHAR(20) NOT NULL DEFAULT 'text'"},
    "study_attempts": {
        "duration_seconds": "INTEGER", "hints_used": "INTEGER", "confidence_after": "INTEGER",
        "error_type": "VARCHAR(80)", "question_id": "INTEGER",
    },
    "assessments": {"score_percent": "FLOAT", "hurdle_percent": "FLOAT", "evidence_json": "TEXT NOT NULL DEFAULT '[]'", "external_ref": "VARCHAR(255)"},
}

# Where 0.7.0 wrote a local wall clock. Everything else came from the dashboard,
# the browser extension or utcnow(), which were already UTC.
LOCAL_TIME_COLUMNS = [
    ("calendar_events", ("starts_at", "ends_at"), "source = 'voice_or_text_assistant'"),
    ("tasks", ("deadline",), "source IN ('voice_or_text_assistant','academic_brain','academic_brain_revision')"),
    ("sleep_records", ("sleep_start", "sleep_end"), "source = 'voice_or_text_assistant'"),
    ("user_state_inputs", ("observed_at",), "source = 'voice_or_text_assistant'"),
    ("mistake_records", ("occurred_at",), "source = 'voice_or_text_assistant'"),
    ("activity_events", ("occurred_at",), "source = 'desktop_agent'"),
    ("assessments", ("deadline",), "status = 'extracted'"),
    ("plan_blocks", ("starts_at", "ends_at"), "1=1"),
    ("weekly_plan_blocks", ("starts_at", "ends_at"), "1=1"),
    ("inferences", ("date_range_start", "date_range_end"), "1=1"),
]


def _tables(conn: sqlite3.Connection) -> set[str]:
    return {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}


def _columns(conn: sqlite3.Connection, table: str) -> set[str]:
    return {r[1] for r in conn.execute(f'PRAGMA table_info("{table}")')}


def _m1_adguard_owned(conn):
    if "focus_domain_rules" in _tables(conn) and "adguard_rule_owned" not in _columns(conn, "focus_domain_rules"):
        conn.execute("ALTER TABLE focus_domain_rules ADD COLUMN adguard_rule_owned BOOLEAN NOT NULL DEFAULT 0")


def _m2_new_columns(conn):
    tables = _tables(conn)
    for table, cols in NEW_COLUMNS.items():
        if table not in tables:
            continue
        have = _columns(conn, table)
        for name, ddl in cols.items():
            if name not in have:
                conn.execute(f'ALTER TABLE "{table}" ADD COLUMN "{name}" {ddl}')


def _m4_event_timezone(conn):
    if "calendar_events" in _tables(conn):
        conn.execute("UPDATE calendar_events SET timezone=? WHERE timezone IS NULL", (get_settings().timezone,))


def _m3_times_to_utc(conn):
    tz = ZoneInfo(get_settings().timezone)
    tables = _tables(conn)
    for table, cols, where in LOCAL_TIME_COLUMNS:
        if table not in tables:
            continue
        for col in cols:
            for rowid, raw in conn.execute(
                f'SELECT rowid, "{col}" FROM "{table}" WHERE "{col}" IS NOT NULL AND {where}'
            ).fetchall():
                utc = datetime.fromisoformat(raw).replace(tzinfo=tz).astimezone(timezone.utc)
                conn.execute(
                    f'UPDATE "{table}" SET "{col}"=? WHERE rowid=?',
                    (utc.replace(tzinfo=None).strftime("%Y-%m-%d %H:%M:%S.%f"), rowid),
                )


MIGRATIONS = [(1, "adguard rule ownership", _m1_adguard_owned),
              (2, "1.0 columns", _m2_new_columns),
              (3, "store every time as UTC", _m3_times_to_utc),
              (4, "remember each event's timezone", _m4_event_timezone),
              (5, "2.0 columns", _m2_new_columns)]
LATEST = MIGRATIONS[-1][0]


def current_version(conn: sqlite3.Connection) -> int:
    if "schema_migrations" not in _tables(conn):
        return 0
    return conn.execute("SELECT COALESCE(MAX(version),0) FROM schema_migrations").fetchone()[0]


def backup_file(source: Path, dest: Path) -> Path:
    dest.parent.mkdir(parents=True, exist_ok=True)
    src, dst = sqlite3.connect(source), sqlite3.connect(dest)
    try:
        src.backup(dst)
        if dst.execute("PRAGMA integrity_check").fetchone()[0] != "ok":
            raise RuntimeError("backup failed its integrity check")
    finally:
        src.close()
        dst.close()
    return dest


def migrate(path: Path) -> list[int]:
    """Bring the database at `path` up to date. Returns the versions applied."""
    fresh = not path.exists() or path.stat().st_size == 0
    conn = sqlite3.connect(path, isolation_level=None)
    try:
        fresh = fresh or "tasks" not in _tables(conn)
        version = current_version(conn)
        if version > LATEST:
            raise RuntimeError(
                f"This database is at schema {version}, but this Life OS only knows {LATEST}. "
                "Update Life OS, or restore an older backup."
            )
        pending = [m for m in MIGRATIONS if m[0] > version]
        if pending and not fresh:
            stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
            backup_file(path, path.parent / "backups" / f"before-schema-{LATEST}-{stamp}.db")
        applied = []
        for number, name, step in pending:
            conn.execute("BEGIN IMMEDIATE")
            try:
                conn.execute(
                    "CREATE TABLE IF NOT EXISTS schema_migrations"
                    "(version INTEGER PRIMARY KEY, name TEXT NOT NULL, applied_at TEXT NOT NULL)"
                )
                if not fresh:
                    step(conn)
                conn.execute("INSERT INTO schema_migrations VALUES(?,?,?)",
                             (number, name, datetime.now(timezone.utc).isoformat()))
                conn.execute("COMMIT")
            except BaseException:
                conn.execute("ROLLBACK")
                raise
            applied.append(number)
        return applied
    finally:
        conn.close()
