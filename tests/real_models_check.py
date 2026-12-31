"""Try the assistant with a real local model and real speech recognition. Not collected by pytest.

    python tests/real_models_check.py chat MODEL      needs Ollama running with a model that supports tools
    python tests/real_models_check.py see MODEL       needs a model that accepts images
    python tests/real_models_check.py hear FOLDER     needs `python -m app.cli.voice`
"""
from __future__ import annotations

import base64
import io
import os
import sys
import tempfile
import time
from datetime import timedelta
from pathlib import Path

os.environ.setdefault("LIFE_OS_DB_URL", "sqlite:///" + os.path.join(tempfile.mkdtemp(), "t.db").replace("\\", "/"))
os.environ["LIFE_OS_VAULT"] = "file"

from sqlalchemy import select  # noqa: E402

from app.assistant.agent import respond  # noqa: E402
from app.db import SessionLocal, init_db  # noqa: E402
from app.models import Task  # noqa: E402
from app.services import brain, hearing, pictures  # noqa: E402
from app.timeutil import local_now  # noqa: E402


def ask(db, text, **kw):
    t, first = time.monotonic(), []
    r = respond(db, text, emit=lambda k, v: first.append(time.monotonic() - t) if k == "text" else print("   ", k, v) if v else None, **kw)
    print(f"> {text}\n  [{r['action']}, first words {first[0] if first else 0:.1f}s, all {time.monotonic() - t:.1f}s] {r['reply'][:500]}\n")
    return r


def listen(folder: str) -> int:
    """Each file is named after what should be understood: ask-*.wav uses the name, none-*.wav does not."""
    files = sorted(Path(folder).glob("*.wav"))
    model = hearing._load()
    for label, opts in {"hotword+vad": dict(hotwords="Jarvis", vad_filter=True), "plain+vad": dict(vad_filter=True), "plain": {}, "hotword": dict(hotwords="Jarvis"),
                        "prompt": dict(initial_prompt="A conversation with an assistant called Jarvis."), "prompt+vad": dict(initial_prompt="A conversation with an assistant called Jarvis.", vad_filter=True)}.items():
        for beam in (1, 5):
            good = 0
            for f in files:
                parts, _ = model.transcribe(hearing.samples(f.read_bytes()), language="en", beam_size=beam, condition_on_previous_text=False, **opts)
                text = " ".join(p.text.strip() for p in parts)
                right = (hearing.addressed(text, "Jarvis") is not None) == f.name.startswith("ask")
                good += right
                if not right:
                    print(f"      {label} beam {beam} {f.name}: {text!r}")
            print(f"{label} beam {beam}: {good}/{len(files)}")
    good = 0
    for f in files:
        t = time.monotonic()
        text = hearing.transcribe(f.read_bytes(), "Jarvis")
        asked = hearing.addressed(text, "Jarvis")
        good += (asked is not None) == f.name.startswith("ask")
        print(f"{f.name}: {text!r} in {time.monotonic() - t:.1f}s; asked: {asked!r}")
    print(f"as shipped: {good}/{len(files)}")
    return 0 if good == len(files) else 1


def main() -> int:
    what, arg = sys.argv[1:3]
    init_db()
    if what == "hear":
        return listen(arg)
    with SessionLocal() as db:
        print("models:", brain.models("ollama", None, None))
        brain.choose(db, "ollama", arg)
        if what == "see":
            from PIL import Image, ImageDraw, ImageFont
            img = Image.new("RGB", (900, 400), "white")
            ImageDraw.Draw(img).text((40, 120), "FLUIDS LAB 14:00", fill="black", font=ImageFont.load_default(90))
            b = io.BytesIO()
            img.save(b, "PNG")
            r = ask(db, "What does this notice say?", images=[pictures.prepare("data:image/png;base64," + base64.b64encode(b.getvalue()).decode())])
            return 0 if "fluid" in r["reply"].lower() else 1
        db.add(Task(title="Finish turbine blade report", duration_minutes=120, deadline=local_now() + timedelta(days=2)))
        db.commit()
        ok = "turbine" in ask(db, "I feel a bit lost, remind me which bit of work I ought to be worrying about")["reply"].lower()
        r = ask(db, "Pop something on my list so I don't forget to email Dr Shah, should only take ten minutes")
        changed = db.scalar(select(Task).where(Task.title.ilike("%shah%")))
        print("knew the deadline:", ok, "| prepared a change:", r["action"] == "proposal", "| changed nothing without approval:", changed is None or r["action"] == "add_task")
        return 0 if r["reply"] and ok and (changed is None or r["action"] == "add_task") else 1


if __name__ == "__main__":
    raise SystemExit(main())
