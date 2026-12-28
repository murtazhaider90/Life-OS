"""One background worker, with state in the database so a crash loses nothing.

A job handler is called with (db, payload, control). Handlers must be re-runnable:
on restart, an interrupted job is queued again and skips what it already finished.
"""
from __future__ import annotations

import json
import logging
import threading
from collections.abc import Callable

from sqlalchemy import select, update
from sqlalchemy.orm import Session

from ..os_models import Job

log = logging.getLogger(__name__)
HANDLERS: dict[str, Callable] = {}


class Cancelled(Exception):
    pass


class Control:
    def __init__(self, db: Session, job: Job, stop: threading.Event | None = None):
        self.db, self.job, self.stop, self.results = db, job, stop, []

    def progress(self, done: int, total: int, message: str = "", result: dict | None = None) -> None:
        if result is not None:
            self.results.append(result)
        self.job.done, self.job.total, self.job.message = done, total, message
        self.job.results_json = json.dumps(self.results[-2000:])
        self.db.commit()
        status = self.db.scalar(select(Job.status).where(Job.id == self.job.id))
        if status == "cancelling":
            raise Cancelled
        if self.stop is not None and self.stop.is_set():
            raise InterruptedError


def handler(kind: str):
    def register(fn):
        HANDLERS[kind] = fn
        return fn
    return register


def enqueue(db: Session, kind: str, payload: dict) -> Job:
    if kind not in HANDLERS:
        raise ValueError(f"unknown job kind {kind}")
    job = Job(kind=kind, payload_json=json.dumps(payload))
    db.add(job)
    db.commit()
    WAKE.set()
    return job


def run_job(db: Session, job: Job, stop: threading.Event | None = None) -> None:
    job.status = "running"
    db.commit()
    control = Control(db, job, stop)
    try:
        HANDLERS[job.kind](db, json.loads(job.payload_json), control)
        job.status = "done"
    except Cancelled:
        db.rollback()
        job.status, job.message = "cancelled", "Stopped. Finished items were kept."
    except InterruptedError:
        db.rollback()
        job.status, job.message = "queued", "Paused by shutdown; resumes on next start."
    except Exception as exc:  # a failed job must never take the worker down
        db.rollback()
        log.exception("job %s failed", job.id)
        job.status, job.message = "failed", f"{type(exc).__name__}: {exc}"[:500]
    db.commit()


WAKE = threading.Event()


class Worker:
    def __init__(self, session_factory):
        self.session_factory, self.stop = session_factory, threading.Event()
        self.thread = threading.Thread(target=self._loop, name="life-os-jobs", daemon=True)

    def start(self) -> None:
        with self.session_factory() as db:
            db.execute(update(Job).where(Job.status == "running").values(status="queued", message="Resuming after interruption"))
            db.execute(update(Job).where(Job.status == "cancelling").values(status="cancelled"))
            db.commit()
        self.thread.start()

    def shutdown(self) -> None:
        self.stop.set()
        WAKE.set()
        self.thread.join(timeout=10)

    def _loop(self) -> None:
        while not self.stop.is_set():
            with self.session_factory() as db:
                job = db.scalar(select(Job).where(Job.status == "queued").order_by(Job.id))
                if job:
                    run_job(db, job, self.stop)
                    continue
            WAKE.wait(5)
            WAKE.clear()
