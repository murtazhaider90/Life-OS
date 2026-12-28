from __future__ import annotations

import os
import re
from pathlib import Path

from sqlalchemy import select
from sqlalchemy.orm import Session

from ..config import ROOT, get_settings
from ..models import CourseChunk, CourseDocument
from ..os_models import IndexedFile, WatchedFolder
from ..timeutil import utcnow
from .documents import SUPPORTED_SUFFIXES, chunk_parts, extract, infer_document_type, infer_week, sha256_bytes
from .jobs import Control, enqueue, handler
from .rag import index_chunk

IGNORED_DIRS = {".git", "node_modules", "__pycache__", ".venv", "$RECYCLE.BIN"}


class DuplicateDocumentError(ValueError):
    def __init__(self, document_id: int):
        super().__init__(f"document already ingested as id={document_id}")
        self.document_id = document_id


def library_dir() -> Path:
    path = ROOT / "data" / "library"
    path.mkdir(parents=True, exist_ok=True)
    return path


def ingest_document_bytes(
    db: Session, *, filename: str, data: bytes, title: str | None = None, module: str | None = None,
    week: str | None = None, topic: str | None = None, document_type: str | None = None,
    academic_year: str | None = None, source: str = "user_upload", analyse: bool = True,
    original_path: str | None = None, keep_copy: bool = False,
) -> dict:
    """Add one document in a single transaction: a failure leaves no partial record."""
    digest = sha256_bytes(data)
    existing = db.scalar(select(CourseDocument).where(CourseDocument.sha256 == digest))
    if existing:
        raise DuplicateDocumentError(existing.id)
    try:
        extraction = extract(filename, data, get_settings().ocr_max_pages)
    except ValueError:
        raise
    except Exception as exc:  # third-party parsers raise many types on damaged input
        raise ValueError(f"the file could not be read ({type(exc).__name__})") from exc
    parts = chunk_parts(extraction.parts)
    if not parts:
        raise ValueError("no readable text was found" + (": " + "; ".join(extraction.notes) if extraction.notes else ""))

    stored = original_path
    if keep_copy:
        target = library_dir() / f"{digest}{Path(filename).suffix.lower()}"
        if not target.exists():
            tmp = target.with_suffix(".part")
            tmp.write_bytes(data)
            os.replace(tmp, target)
        stored = str(target)
    doc = CourseDocument(
        title=title or filename, module=module, week=week or infer_week(filename), topic=topic or infer_topic(Path(filename).stem),
        document_type=document_type or infer_document_type(filename), source=source, academic_year=academic_year,
        original_filename=filename, sha256=digest, stored_path=stored, extraction_note="; ".join(extraction.notes) or None,
    )
    db.add(doc)
    db.flush()
    # A changed file at the same path replaces its predecessor; history is kept but not searched.
    replaced = None
    if original_path:
        replaced = db.scalar(select(CourseDocument).where(
            CourseDocument.stored_path == original_path, CourseDocument.id != doc.id, CourseDocument.superseded_by.is_(None)))
        if replaced:
            replaced.superseded_by = doc.id
    for idx, part in enumerate(parts):
        chunk = CourseChunk(document_id=doc.id, chunk_index=idx, page=part.page, content=part.text,
                            section=part.section, extraction=part.kind)
        db.add(chunk)
        db.flush()
        index_chunk(db, chunk, doc)
    db.commit()

    analysis = None
    if analyse and module:
        from .academic import analyse_document_structure
        analysis = analyse_document_structure(db, doc.id, persist=True)
    return {"document_id": doc.id, "chunks": len(parts), "sha256": digest, "document_type": doc.document_type,
            "type_uncertain": doc.document_type == "other", "module": module, "replaced_document_id": replaced.id if replaced else None,
            "notes": extraction.notes, "analysis": analysis}


def _files(root: Path) -> list[Path]:
    out = []
    for base, dirs, names in os.walk(root, followlinks=False):
        dirs[:] = sorted(d for d in dirs if d not in IGNORED_DIRS and not d.startswith("."))
        out += [Path(base) / n for n in sorted(names)
                if Path(n).suffix.lower() in SUPPORTED_SUFFIXES and not n.startswith(("~$", "."))]
    return out


ARCHIVE = re.compile(r"(?:old|archive[ds]?|previous(?: years?)?|last year|superseded|20\d\d(?:[-_ /]\d\d(?:\d\d)?)?)", re.I)


def infer_topic(stem: str) -> str | None:
    """“Lecture 5 - Boundary layers” names its topic; “Lecture 5” does not."""
    m = re.match(r"(?:lecture|lec|week|wk|tutorial|topic|chapter|unit)[ _-]*\d+[a-z]?\s*(?:[-–—:_]+|\s)\s*(.{3,80})$", stem.replace("_", " "), re.I)
    return m[1].strip().capitalize() if m and not re.search(r"\b(?:solutions?|answers|problems|sheet|slides|notes|part|v\d)\b", m[1], re.I) else None


def place_in_curriculum(root: Path, path: Path, module: str | None) -> tuple[str | None, str | None, str | None, bool]:
    """(module, week, topic, archived) from folders. Module stays None when it is only a guess."""
    folders = list(path.relative_to(root).parts[:-1])
    if module is None and folders:
        module = folders.pop(0)
    week = next((w for f in reversed([*folders, path.name]) if (w := infer_week(f))), None)
    generic = {"lectures", "lecture", "tutorials", "tutorial", "labs", "lab", "notes", "coursework", "slides", "exams", "past papers", "resources"}
    topics = [f for f in folders if not infer_week(f) and f.casefold() not in generic]
    archive = any(ARCHIVE.fullmatch(f) for f in folders)
    topics = [f for f in topics if not ARCHIVE.fullmatch(f)]
    return module, week, topics[-1] if topics else infer_topic(path.stem), archive


@handler("import_folder")
def import_folder(db: Session, payload: dict, control: Control) -> None:
    root = Path(payload["path"])
    if not root.is_dir():
        raise ValueError("that folder does not exist on this computer")
    files = _files(root)
    limit = get_settings().max_upload_bytes
    for i, path in enumerate(files, start=1):
        key, stat = str(path), path.stat()
        seen = db.get(IndexedFile, key)
        if seen and seen.size == stat.st_size and seen.mtime == stat.st_mtime and seen.status in {"ingested", "duplicate"}:
            control.progress(i, len(files), path.name)
            continue
        module, week, topic, archived = place_in_curriculum(root, path, payload.get("module"))
        doc_id = None
        try:
            if stat.st_size > limit:
                raise ValueError(f"larger than the {limit // 2**20} MB limit")
            r = ingest_document_bytes(db, filename=path.name, data=path.read_bytes(), title=path.stem, module=module, week=week,
                                      topic=topic, academic_year=payload.get("academic_year"), source="folder_import_archive" if archived else "folder_import", original_path=key)
            status, detail, doc_id = "ingested", "; ".join(r["notes"]), r["document_id"]
            if r["type_uncertain"]:
                detail = "; ".join(filter(None, [detail, "document type uncertain"]))
            if module is None:
                detail = "; ".join(filter(None, [detail, "no module assigned"]))
        except DuplicateDocumentError as exc:
            status, detail, doc_id = "duplicate", str(exc), exc.document_id
        except Exception as exc:  # report the file and carry on with the folder
            db.rollback()
            status, detail = "failed", f"{exc}"[:300] or type(exc).__name__
        row = db.get(IndexedFile, key) or IndexedFile(path=key)
        row.size, row.mtime, row.status, row.detail, row.document_id = stat.st_size, stat.st_mtime, status, detail, doc_id
        db.add(row)
        db.commit()
        control.progress(i, len(files), path.name, {"file": str(path.relative_to(root)), "status": status, "detail": detail,
                                                    "module": module, "document_id": doc_id})


def scan_watched(db: Session) -> int:
    """Queue an import for each watched folder with new or changed files."""
    queued = 0
    for w in db.scalars(select(WatchedFolder).where(WatchedFolder.enabled.is_(True))).all():
        root = Path(w.path)
        w.last_scan_at = utcnow()
        if not root.is_dir():
            continue
        changed = False
        for p in _files(root):
            st, seen = p.stat(), db.get(IndexedFile, str(p))
            if seen is None or seen.size != st.st_size or seen.mtime != st.st_mtime:
                changed = True
                break
        if changed:
            enqueue(db, "import_folder", {"path": w.path, "module": w.module, "academic_year": w.academic_year})
            queued += 1
    db.commit()
    return queued
