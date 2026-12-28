"""Backup, restore and export."""
from __future__ import annotations

import json
import os
import sqlite3
import zipfile
from datetime import date, datetime
from pathlib import Path

from sqlalchemy import select
from sqlalchemy.orm import Session

from ..db import Base, database_path, engine
from ..migrations import LATEST, backup_file, current_version, migrate

KEEP = 14


def backups_dir() -> Path:
    path = database_path()
    if path is None:
        raise ValueError("an in-memory database cannot be backed up")
    return path.parent / "backups"


def create(label: str = "manual") -> Path:
    return backup_file(database_path(), backups_dir() / f"{label}-{datetime.now():%Y%m%d-%H%M%S}.db")


def listing() -> list[dict]:
    folder = backups_dir()
    return [{"name": p.name, "bytes": p.stat().st_size, "created_at": datetime.fromtimestamp(p.stat().st_mtime).astimezone()}
            for p in sorted(folder.glob("*.db"), key=lambda p: -p.stat().st_mtime)] if folder.exists() else []


def daily() -> Path | None:
    """One automatic copy a day; only automatic copies are ever pruned."""
    folder = backups_dir()
    if any(folder.glob(f"daily-{date.today():%Y%m%d}-*.db")):
        return None
    made = create("daily")
    for old in sorted(folder.glob("daily-*.db"))[:-KEEP]:
        old.unlink()
    return made


def restore(name: str) -> dict:
    source = backups_dir() / name
    if Path(name).name != name or not source.is_file():
        raise ValueError("no such backup")
    check = sqlite3.connect(source)
    try:
        if check.execute("PRAGMA integrity_check").fetchone()[0] != "ok":
            raise ValueError("that backup is damaged and was not restored")
        if current_version(check) > LATEST:
            raise ValueError("that backup is from a newer version of Life OS")
    finally:
        check.close()
    safety = create("before-restore")
    engine.dispose()
    # Copy page by page into the live file, so an interruption rolls back.
    src, dst = sqlite3.connect(source), sqlite3.connect(database_path(), timeout=20)
    try:
        src.backup(dst)
    finally:
        src.close()
        dst.close()
    migrate(database_path())
    Base.metadata.create_all(engine)
    return {"restored": name, "previous_state_saved_as": safety.name}


def export_zip(db: Session, dest: Path) -> Path:
    """Everything, as plain JSON, one file per table."""
    dest.parent.mkdir(parents=True, exist_ok=True)
    tmp = dest.with_suffix(".part")
    with zipfile.ZipFile(tmp, "w", zipfile.ZIP_DEFLATED) as z:
        for table in Base.metadata.sorted_tables:
            if table.name == "chunk_embeddings":
                continue  # derived data, rebuilt on demand
            rows = [{k: getattr(v, "value", v.isoformat() if isinstance(v, (datetime, date)) else v) for k, v in r._mapping.items()} for r in db.execute(select(table))]
            z.writestr(f"{table.name}.json", json.dumps(rows, ensure_ascii=False, indent=1))
    os.replace(tmp, dest)
    return dest
