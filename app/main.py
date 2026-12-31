import asyncio
import logging
import time
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI, Request
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates

from .config import get_settings
from . import __version__
from .db import SessionLocal, database_path, init_db
from .routes import (
    academic,
    activity,
    assistant,
    briefing,
    calendar,
    context,
    documents,
    evidence,
    focus,
    learning,
    live_api,
    os_api,
    planning,
    platform_api,
    reviews,
    state,
    study,
    tasks,
    weekly,
)
from .services.adguard import AdGuardNotConfigured, AdGuardRequestError, adguard_configured
from .services.ai import ai_provider_status
from .security import guard_requests
from .services import adapt, backup, brain, devices, prefs
from .services.activity import prune_raw_activity
from .services.course_ingestion import scan_watched
from .services.focus import reconcile_expired_focus_mode
from .services.jobs import Worker
from .services.nudges import CLOCK as nudge_clock, deliverable as next_prompt, refresh as refresh_nudges
from .services.sources import sync_due
from .services.watch_desktop import DesktopWatch
from .timeutil import local_now

logger = logging.getLogger(__name__)


async def _focus_expiry_loop() -> None:
    while True:
        await asyncio.sleep(60)
        if not adguard_configured():
            continue
        try:
            with SessionLocal() as db:
                await asyncio.to_thread(reconcile_expired_focus_mode, db)
        except (AdGuardNotConfigured, AdGuardRequestError):
            continue


def _maintenance() -> None:
    """Light, frequent and safe to repeat: scan folders, refresh nudges, prune, back up."""
    with SessionLocal() as db:
        scan_watched(db)
        refresh_nudges(db)
        prune_raw_activity(db, get_settings().raw_activity_retention_days)
    if database_path():
        backup.daily()


def _minute() -> None:
    """Reminders, briefs, source checks and the occasional prompt."""
    with SessionLocal() as db:
        adapt.run_due(db)
        sync_due(db)
        # The desktop panel shows prompts itself while it is open; otherwise they go to the phone.
        if time.monotonic() - nudge_clock["seen"] > 900 and (n := next_prompt(db)):
            devices.push(db, "Life OS", n.message, "/", "nudge")
        if local_now().minute == 7:
            adapt.tune_now(db)


def _timers() -> None:
    with SessionLocal() as db:
        adapt.run_due(db)


async def _minute_loop() -> None:
    tick = 0
    while True:
        # Timers are checked every five seconds, everything else every thirty.
        await asyncio.sleep(5)
        tick += 1
        try:
            await asyncio.to_thread(_minute if tick % 6 == 0 else _timers)
        except Exception:
            logger.exception("the minute loop failed; it will run again")


async def _maintenance_loop() -> None:
    while True:
        try:
            await asyncio.to_thread(_maintenance)
        except Exception:
            logger.exception("background maintenance failed; it will run again")
        await asyncio.sleep(300)


@asynccontextmanager
async def lifespan(app: FastAPI):
    init_db()
    with SessionLocal() as db:
        prefs.apply_timezone(prefs.load(db))
        brain.apply(db)
        adapt.seed(db)
    worker = None
    maintenance = None
    if get_settings().background_jobs:
        worker = Worker(SessionLocal)
        worker.start()
        maintenance = asyncio.create_task(_maintenance_loop())
        minute = asyncio.create_task(_minute_loop())
        watch = DesktopWatch(SessionLocal)
        watch.start()
    task = asyncio.create_task(_focus_expiry_loop())
    try:
        yield
    finally:
        if maintenance:
            maintenance.cancel()
            minute.cancel()
            watch.shutdown()
        if worker:
            await asyncio.to_thread(worker.shutdown)
        task.cancel()
        try:
            await task
        except asyncio.CancelledError:
            pass


HERE = Path(__file__).resolve().parent
app = FastAPI(title="Personal AI Life OS", version=__version__, lifespan=lifespan)
app.middleware("http")(guard_requests)
app.mount("/static", StaticFiles(directory=HERE / "static"), name="static")
templates = Jinja2Templates(directory=HERE / "templates")


@app.get("/health")
def health():
    settings = get_settings()
    return {
        "status": "ok",
        "version": __version__,
        "adguard_configured": bool(
            settings.adguard_base_url
            and settings.adguard_username
            and settings.adguard_password
        ),
        "academic_ai": ai_provider_status(),
    }


@app.get("/sw.js")
def service_worker():
    # Served from the root so it may look after the whole app.
    return FileResponse(HERE / "static" / "sw.js", media_type="text/javascript", headers={"Cache-Control": "no-cache"})


@app.get("/")
def home(request: Request):
    return templates.TemplateResponse(request=request, name="index.html", context={"timezone": get_settings().timezone, "version": __version__})


for router in (
    os_api.router,
    live_api.router,
    platform_api.public,
    platform_api.router,
    tasks.router,
    calendar.router,
    study.router,
    planning.router,
    weekly.router,
    learning.router,
    reviews.router,
    briefing.router,
    documents.router,
    academic.router,
    evidence.router,
    activity.router,
    state.router,
    context.router,
    focus.router,
    assistant.router,
):
    app.include_router(router)
