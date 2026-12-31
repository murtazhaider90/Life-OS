"""Talking, listening and looking: streamed replies, local speech recognition, pictures and the model choice."""
from __future__ import annotations

import json
import logging
import queue
import threading

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.encoders import jsonable_encoder
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from ..assistant import agent
from ..db import SessionLocal, get_db
from ..security import require_local, require_local_or_token
from ..services import brain, hearing, pictures, prefs, world
from .os_api import guard

log = logging.getLogger(__name__)
router = APIRouter(prefix="/api", tags=["live"], dependencies=[Depends(require_local_or_token)])


class Talk(BaseModel):
    text: str = Field(default="", max_length=4000)
    conversation: str = Field(default="default", max_length=64)
    selected_text: str | None = Field(default=None, max_length=20000)
    images: list[str] = Field(default=[], max_length=3)
    spoken: bool = False


@router.post("/assistant/stream")
def stream(p: Talk):
    """One JSON object per line: begin, text, doing, then done or error. Closing the connection stops the work."""
    with guard():
        images = [pictures.prepare(i) for i in p.images]
    text = p.text.strip() or ("What is this, and does it need anything from me?" if images else "")
    if not text:
        raise HTTPException(422, "say or type something first")
    out: queue.Queue = queue.Queue()
    stop = threading.Event()

    def emit(kind: str, value: str) -> None:
        if stop.is_set():
            raise agent.Cancelled
        out.put({"type": kind, "value": value})

    def work() -> None:
        with SessionLocal() as db:
            try:
                r = agent.respond(db, text, conversation=p.conversation, selected=p.selected_text, images=images or None, spoken=p.spoken, emit=emit)
                out.put({"type": "done", "result": jsonable_encoder(r)})
            except agent.Cancelled:
                db.rollback()
            except ValueError as exc:
                db.rollback()
                out.put({"type": "error", "value": str(exc)[:1].upper() + str(exc)[1:]})
            except Exception:
                db.rollback()
                log.exception("the assistant failed")
                out.put({"type": "error", "value": "Something went wrong with that request. Nothing was changed."})
            finally:
                out.put(None)

    def lines():
        threading.Thread(target=work, daemon=True).start()
        try:
            while True:
                try:
                    item = out.get(timeout=10)
                except queue.Empty:
                    yield "\n"  # keeps the connection open, and notices when the other end has gone
                    continue
                if item is None:
                    return
                yield json.dumps(item, ensure_ascii=False) + "\n"
        finally:
            stop.set()

    return StreamingResponse(lines(), media_type="application/x-ndjson", headers={"X-Accel-Buffering": "no"})


# --- voice ----------------------------------------------------------------------------------------
@router.get("/voice")
def voice(db: Session = Depends(get_db)):
    p = prefs.load(db)
    return {**hearing.status(), "name": p.assistant_name, "home_place": p.home_place, "model_connected": brain.describe(db)["configured"], "shortcuts": world.shortcuts(db)}


@router.post("/voice/model", dependencies=[Depends(require_local)])
def voice_model():
    with guard():
        return hearing.fetch()


@router.post("/voice/hear")
async def hear(request: Request, awake: bool = False, db: Session = Depends(get_db)):
    """While waiting for its name, words that were not meant for it are not even returned."""
    from fastapi.concurrency import run_in_threadpool

    limit, data = hearing.MAX_SECONDS * hearing.RATE * 2 + 200, bytearray()
    async for part in request.stream():
        data += part
        if len(data) > limit:
            raise HTTPException(413, "That recording is too long")
    name = prefs.load(db).assistant_name
    with guard():
        text = await run_in_threadpool(hearing.transcribe, bytes(data), name)
    asked = hearing.addressed(text, name) if text else None
    if asked is None and not awake:
        return {"addressed": False, "text": ""}
    return {"addressed": asked is not None, "text": asked if asked is not None else text}


# --- the language model ---------------------------------------------------------------------------
class ModelQuery(BaseModel):
    provider: str
    base_url: str | None = Field(default=None, max_length=300)
    key: str | None = Field(default=None, max_length=500)


class ModelChoice(ModelQuery):
    model: str | None = Field(default=None, max_length=160)
    share: list[str] = []
    accepted: bool = False


@router.get("/brain")
def get_brain(db: Session = Depends(get_db)):
    return brain.describe(db)


@router.post("/brain/models", dependencies=[Depends(require_local)])
def brain_models(p: ModelQuery):
    with guard():
        return brain.models(p.provider, p.base_url, p.key)


@router.post("/brain", dependencies=[Depends(require_local)])
def set_brain(p: ModelChoice, db: Session = Depends(get_db)):
    with guard():
        return brain.choose(db, p.provider, p.model, p.base_url, p.key, p.share, p.accepted)


@router.post("/brain/test", dependencies=[Depends(require_local)])
def test_brain():
    from ..assistant import llm
    from ..services.ai import AIError

    provider = llm.router_provider()
    if not llm.can_chat(provider):
        raise HTTPException(422, "No model is connected")
    try:
        said = provider.chat([{"role": "user", "content": "Reply with the single word: ready"}])
    except AIError as exc:
        raise HTTPException(422, str(exc)) from exc
    return {"ok": bool(said["content"]), "reply": said["content"][:200]}


# --- things it may open ---------------------------------------------------------------------------
class Shortcut(BaseModel):
    name: str = Field(min_length=1, max_length=40)
    target: str = Field(min_length=3, max_length=500)


@router.put("/shortcuts", dependencies=[Depends(require_local)])
def put_shortcuts(items: list[Shortcut], db: Session = Depends(get_db)):
    with guard():
        return world.save_shortcuts(db, [i.model_dump() for i in items])
