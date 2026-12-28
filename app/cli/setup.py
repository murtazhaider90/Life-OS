"""Configuration wizard and health check.

    python -m app.cli.setup            ask, then write .env
    python -m app.cli.setup --check    check this installation; exits 1 if something essential fails
"""
from __future__ import annotations

import argparse
import getpass
import os
import platform
import shutil
import sys
from pathlib import Path

import httpx

from ..config import ROOT, get_settings


def write_env(values: dict[str, str], path: Path = ROOT / ".env") -> None:
    """Update only the named keys; every other line, comments included, is kept."""
    lines = path.read_text(encoding="utf-8").splitlines() if path.exists() else []
    if any("\n" in v or "\r" in v for v in values.values()):
        raise ValueError("a setting cannot contain a line break")
    left = dict(values)
    for i, line in enumerate(lines):
        key = line.split("=", 1)[0].strip()
        if key in left:
            lines[i] = f"{key}={left.pop(key)}"
    lines += [f"{k}={v}" for k, v in left.items()]
    tmp = path.with_suffix(".tmp")
    tmp.write_text("\n".join(lines) + "\n", encoding="utf-8")
    if os.name == "posix":
        tmp.chmod(0o600)
    os.replace(tmp, path)


def ram_gb() -> float | None:
    try:
        if sys.platform == "win32":
            import ctypes

            class Status(ctypes.Structure):
                _fields_ = [("length", ctypes.c_ulong), ("load", ctypes.c_ulong)] + [(n, ctypes.c_ulonglong) for n in "abcdefg"]
            s = Status()
            s.length = ctypes.sizeof(s)
            ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(s))
            return s.a / 2 ** 30
        return os.sysconf("SC_PAGE_SIZE") * os.sysconf("SC_PHYS_PAGES") / 2 ** 30
    except (AttributeError, ValueError, OSError):
        return None


def ollama_models(base: str = "http://127.0.0.1:11434") -> list[str] | None:
    try:
        return [m["name"] for m in httpx.get(f"{base}/api/tags", timeout=2).json()["models"]]
    except (httpx.HTTPError, KeyError, ValueError):
        return None


def wizard() -> None:
    ram = ram_gb()
    print(f"\nLife OS setup\n\n{platform.system()} with {ram:.0f} GB of memory.\n" if ram else "\nLife OS setup\n")
    print("Planning, search, quizzes and calculations need no language model. A model adds free-form")
    print("explanations and understands less usual requests.\n")
    print("  1  No model (recommended to start)\n  2  A local model through Ollama: private and free, slow without a graphics card\n  3  An online service: faster, and sends some of your data to that service\n")
    choice = input("Choose 1, 2 or 3 [1]: ").strip() or "1"
    values = {"LIFE_OS_AI_BASE_URL": "", "LIFE_OS_AI_MODEL": "", "LIFE_OS_AI_API_KEY": "", "LIFE_OS_EMBED_BASE_URL": "", "LIFE_OS_EMBED_MODEL": ""}
    if choice == "2":
        models = ollama_models()
        if not models:
            print("\nOllama is not running or has no models. Install it, download a model that fits your memory, then run this again. Nothing was changed.")
            return
        print("\nInstalled:", ", ".join(models))
        chat = input("Model for answers: ").strip()
        embed = input("Embedding model for meaning-based search (blank for none): ").strip()
        if chat not in models or (embed and embed not in models):
            print("That model is not installed. Nothing was changed.")
            return
        values |= {"LIFE_OS_AI_BASE_URL": "http://127.0.0.1:11434/v1", "LIFE_OS_AI_MODEL": chat}
        if embed:
            values |= {"LIFE_OS_EMBED_BASE_URL": "http://127.0.0.1:11434/v1", "LIFE_OS_EMBED_MODEL": embed}
    elif choice == "3":
        print("\nEach request sends your message, open task titles, the next week's event titles, related memory and the")
        print("course passages used. Sleep, training, meals, activity and grades are never sent.")
        if input("Type yes to accept: ").strip().lower() != "yes":
            print("Nothing was changed.")
            return
        base = input("Base address (ends in /v1): ").strip().rstrip("/")
        if not base.startswith("https://"):
            print("An online service must use https. Nothing was changed.")
            return
        values |= {"LIFE_OS_AI_BASE_URL": base, "LIFE_OS_AI_MODEL": input("Model name: ").strip(), "LIFE_OS_AI_API_KEY": getpass.getpass("API key (hidden): ").strip()}
    write_env(values)
    print("\nSaved. Restart Life OS to use it.")


def check() -> int:
    s, failed = get_settings(), 0

    def line(name: str, ok: bool | None, detail: str = "") -> None:
        nonlocal failed
        failed += ok is False
        print(f"{name:26} {'OK' if ok else 'FAIL' if ok is False else 'optional'}  {detail}")

    line("Python", sys.version_info >= (3, 11), platform.python_version())
    for name, module in (("Scheduler", "ortools"), ("Maths", "sympy"), ("Units", "pint"), ("Spaced review", "fsrs"), ("PDF pages", "pypdfium2")):
        try:
            __import__(module)
            line(name, True)
        except Exception as exc:
            line(name, False, str(exc)[:120])
    try:
        from ..db import database_path
        from ..migrations import LATEST, _tables, current_version
        import sqlite3
        path = database_path()
        if path and path.exists():
            conn = sqlite3.connect(f"file:{path.resolve().as_posix()}?mode=ro", uri=True)
            good = conn.execute("PRAGMA quick_check").fetchone()[0] == "ok"
            v = current_version(conn) if _tables(conn) else 0
            line("Database", good and v <= LATEST, f"schema {v} of {LATEST}" + (", upgrades on next start" if v < LATEST else ""))
            conn.close()
        else:
            line("Database", True, "will be created on first start")
    except Exception as exc:
        line("Database", False, str(exc)[:160])
    free = shutil.disk_usage(ROOT).free / 2 ** 30
    line("Disk space", free > 1, f"{free:.0f} GB free")
    from ..services.compute import compute
    r = compute("evaluate", expression="2 m * 3 m", timeout=40)
    line("Calculation sandbox", bool(r.get("ok")), r.get("error", ""))
    from ..services.documents import tesseract_path
    line("Reading scanned pages", True if tesseract_path() else None, "" if tesseract_path() else "install Tesseract to read scans")
    if s.ai_base_url:
        try:
            code = httpx.get(f"{s.ai_base_url.rstrip('/')}/models", headers={"Authorization": f"Bearer {s.ai_api_key}"} if s.ai_api_key else {}, timeout=6).status_code
            line("Language model", code < 400, f"{s.ai_model}: HTTP {code}")
        except httpx.HTTPError as exc:
            line("Language model", False, f"cannot reach it ({type(exc).__name__}); Life OS still works without it")
    else:
        line("Language model", None, "none connected")
    return int(bool(failed))


if __name__ == "__main__":
    a = argparse.ArgumentParser()
    a.add_argument("--check", action="store_true")
    raise SystemExit(check() if a.parse_args().check else wizard())
