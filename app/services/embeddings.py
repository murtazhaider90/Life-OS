"""Optional dense retrieval through any OpenAI-compatible /embeddings endpoint.

Vectors live in SQLite and are compared by brute force: a degree's worth of material is
tens of thousands of chunks, which numpy scans in milliseconds. A vector database would
add a service to run without adding anything at this size.
"""
from __future__ import annotations

import logging
import time

import httpx
import numpy as np
from sqlalchemy import select
from sqlalchemy.orm import Session

from ..config import get_settings
from ..models import CourseChunk
from ..os_models import ChunkEmbedding
from .jobs import Control, handler

log = logging.getLogger(__name__)
_down_until = 0.0


def configured() -> bool:
    s = get_settings()
    return bool(s.embed_base_url and s.embed_model)


def embed(texts: list[str], timeout: float = 60) -> np.ndarray:
    s = get_settings()
    headers = {"Authorization": f"Bearer {s.ai_api_key}"} if s.ai_api_key and s.embed_base_url == s.ai_base_url else {}
    r = httpx.post(f"{s.embed_base_url.rstrip('/')}/embeddings", json={"model": s.embed_model, "input": texts}, headers=headers, timeout=timeout)
    r.raise_for_status()
    v = np.array([d["embedding"] for d in sorted(r.json()["data"], key=lambda d: d["index"])], dtype=np.float32)
    return v / np.maximum(np.linalg.norm(v, axis=1, keepdims=True), 1e-9)


@handler("embed_library")
def embed_library(db: Session, payload: dict, control: Control) -> None:
    model = get_settings().embed_model
    done = select(ChunkEmbedding.chunk_id).where(ChunkEmbedding.model == model)
    todo = db.execute(select(CourseChunk.id, CourseChunk.content).where(CourseChunk.id.not_in(done))).all()
    for i in range(0, len(todo), 32):
        batch = todo[i:i + 32]
        for (cid, _), vec in zip(batch, embed([c[:4000] for _, c in batch])):
            db.add(ChunkEmbedding(chunk_id=cid, model=model, vector=vec.tobytes()))
        control.progress(min(i + 32, len(todo)), len(todo), "embedding course material")


def dense_ranking(db: Session, query: str, limit: int) -> list[int]:
    global _down_until
    if not configured() or time.monotonic() < _down_until:
        return []
    rows = db.execute(select(ChunkEmbedding.chunk_id, ChunkEmbedding.vector).where(ChunkEmbedding.model == get_settings().embed_model)).all()
    if not rows:
        return []
    try:
        q = embed([query], timeout=5)[0]
    except (httpx.HTTPError, KeyError, ValueError) as exc:
        log.warning("embedding endpoint unavailable, using keyword search: %s", exc)
        _down_until = time.monotonic() + 60
        return []
    m = np.frombuffer(b"".join(r[1] for r in rows), dtype=np.float32).reshape(len(rows), -1)
    if m.shape[1] != q.shape[0]:
        return []
    order = np.argsort(-(m @ q))[:limit]
    return [rows[i][0] for i in order]
