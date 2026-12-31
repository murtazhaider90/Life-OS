"""Speech to text on this computer. Sound is held in memory while it is examined, then dropped.

Nothing is downloaded until asked: the model is about 150 MB and comes from Hugging Face once.
"""
from __future__ import annotations

import importlib.util
import io
import logging
import re
import threading
import wave
from difflib import SequenceMatcher
from pathlib import Path

from ..db import database_path

log = logging.getLogger(__name__)
MODEL = "base.en"
RATE = 16000
MAX_SECONDS = 60
_lock = threading.Lock()
_state: dict = {"model": None, "busy": False, "error": None}


def folder() -> Path:
    db = database_path()
    return (db.parent if db else Path("data")) / "voice"


def installed() -> bool:
    return importlib.util.find_spec("faster_whisper") is not None


def downloaded() -> bool:
    return any(folder().glob("**/model.bin"))


def status() -> dict:
    return {"installed": installed(), "ready": installed() and downloaded(), "downloading": _state["busy"], "error": _state["error"], "model": MODEL}


def _load(download: bool = False):
    from faster_whisper import WhisperModel

    return WhisperModel(MODEL, device="cpu", compute_type="int8", cpu_threads=4, download_root=str(folder()), local_files_only=not download)


def fetch(wait: bool = False) -> dict:
    """Download the model in the background, because the person asked for it."""
    if not installed():
        raise ValueError("run windows\\Add-Voice.cmd first")

    def work():
        try:
            folder().mkdir(parents=True, exist_ok=True)
            with _lock:
                _state["model"] = _load(download=True)
            _state["error"] = None
        except Exception as exc:
            log.warning("voice model download failed: %s", exc)
            _state["error"] = "The download did not finish. Check your connection and try again."
        finally:
            _state["busy"] = False

    if not _state["busy"]:
        _state["busy"] = True
        t = threading.Thread(target=work, daemon=True)
        t.start()
        if wait:
            t.join()
    return status()


def samples(data: bytes):
    import numpy as np

    try:
        with wave.open(io.BytesIO(data)) as w:
            if w.getnchannels() != 1 or w.getsampwidth() != 2 or w.getframerate() != RATE:
                raise ValueError("send 16 kHz, 16-bit, mono sound")
            if w.getnframes() > MAX_SECONDS * RATE:
                raise ValueError("that recording is too long")
            raw = w.readframes(w.getnframes())
    except (wave.Error, EOFError) as exc:
        raise ValueError("that is not a sound recording I can read") from exc
    return np.frombuffer(raw, dtype="<i2").astype("float32") / 32768.0


def transcribe(data: bytes, name: str = "") -> str:
    sound = samples(data)
    if len(sound) < RATE * 0.2:
        return ""
    if not (installed() and downloaded()):
        raise ValueError("local speech recognition is not set up yet")
    with _lock:
        if _state["model"] is None:
            _state["model"] = _load()
        parts, _ = _state["model"].transcribe(sound, language="en", beam_size=1, vad_filter=True, condition_on_previous_text=False,
                                               # Not `hotwords`: tested on real audio, that made the model leave the name out.
                                               initial_prompt=f"A conversation with an assistant called {name}." if name else None)
        return " ".join(p.text.strip() for p in parts if p.no_speech_prob < 0.75).strip()


# --- being spoken to ------------------------------------------------------------------------------
_LEAD = {"hey", "hi", "ok", "okay", "hello", "yo", "good", "morning", "afternoon", "evening", "night", "right", "so", "um", "thanks"}


def addressed(text: str, name: str) -> str | None:
    """What was asked, if the speaker used the name; None if they were not talking to Life OS.

    Speech recognition spells names loosely, so a close spelling counts.
    """
    words = list(re.finditer(r"[A-Za-z']+", text))
    want = name.casefold().split()
    k = len(want)

    def matches(i: int) -> bool:
        got = " ".join(w[0].casefold().removesuffix("'s") for w in words[i:i + k])
        return len(words) >= i + k and SequenceMatcher(None, got, " ".join(want)).ratio() >= 0.8

    for i in range(min(4, len(words))):
        if matches(i):
            before, after = text[:words[i].start()], text[words[i + k - 1].end():]
            before = re.sub(r"^(?:\W*(?:hey|hi|ok|okay|hello|yo|right|so|um)\b)+", "", before, flags=re.I)
            return re.sub(r"\s+", " ", f"{before.strip(' ,.!?')} {after.strip(' ,.!')}").strip()
        if words[i][0].casefold() not in _LEAD:
            break
    if len(words) > k and matches(len(words) - k) and not text[words[-1].end():].strip(" .,!?"):
        return text[:words[len(words) - k].start()].strip(" ,.")  # "what's next, Jarvis?"
    return None
