"""Optional: which program is in front, sampled inside Life OS so nothing extra has to be started."""
from __future__ import annotations

import logging
import threading

from ..models import ActivityEvent
from ..timeutil import utcnow
from .activity import label_event
from .prefs import load

log = logging.getLogger(__name__)
EVERY = 15


class DesktopWatch:
    def __init__(self, session_factory):
        self.session_factory, self.stop = session_factory, threading.Event()
        self.thread = threading.Thread(target=self._loop, name="life-os-activity", daemon=True)

    def start(self):
        self.thread.start()

    def shutdown(self):
        self.stop.set()

    def sample(self) -> bool:
        from collectors.desktop_agent import foreground_application, idle_seconds

        with self.session_factory() as db:
            if not load(db).watch_activity:
                return False
            app = foreground_application()
            if app is None:
                return False
            e = ActivityEvent(kind="app_sample", occurred_at=utcnow(), duration_seconds=EVERY, application=app, idle_seconds=idle_seconds(), source="desktop_agent",
                              source_event_id=f"local:{int(utcnow().timestamp())}")
            db.add(e)
            db.flush()
            label_event(db, e)
            db.commit()
            return True

    def _loop(self):
        while not self.stop.wait(EVERY):
            try:
                self.sample()
            except Exception:
                log.exception("activity sample failed")
                self.stop.wait(60)
