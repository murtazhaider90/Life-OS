"""Secrets: the operating system's keychain where there is one, otherwise a private file."""
from __future__ import annotations

import json
import os
from pathlib import Path

from ..db import database_path

SERVICE = "life-os"


def _keyring():
    try:
        import keyring
        from keyring.backends.fail import Keyring as Fail
        return None if isinstance(keyring.get_keyring(), Fail) or os.environ.get("LIFE_OS_VAULT") == "file" else keyring
    except Exception:
        return None


def _file():
    db = database_path()
    return (db.parent if db else Path(".")) / "secrets.json"


def _read() -> dict:
    try:
        return json.loads(_file().read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def _write(data: dict) -> None:
    path = _file()
    tmp = path.with_suffix(".tmp")
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as f:
        json.dump(data, f)
    os.replace(tmp, path)


def put(name: str, value: str) -> None:
    ring = _keyring()
    # Windows Credential Manager caps an entry at about 1,280 characters, so long tokens are split.
    if ring:
        try:
            parts = [value[i:i + 1000] for i in range(0, len(value), 1000)] or [""]
            ring.set_password(SERVICE, name, f"parts:{len(parts)}")
            for i, p in enumerate(parts):
                ring.set_password(SERVICE, f"{name}#{i}", p)
            return
        except Exception:
            pass
    _write({**_read(), name: value})


def get(name: str) -> str | None:
    ring = _keyring()
    if ring:
        try:
            head = ring.get_password(SERVICE, name)
            if head and head.startswith("parts:"):
                return "".join(ring.get_password(SERVICE, f"{name}#{i}") or "" for i in range(int(head[6:])))
        except Exception:
            pass
    return _read().get(name)


def forget(name: str) -> None:
    ring = _keyring()
    if ring:
        try:
            head = ring.get_password(SERVICE, name) or ""
            for i in range(int(head[6:]) if head.startswith("parts:") else 0):
                ring.delete_password(SERVICE, f"{name}#{i}")
            if head:
                ring.delete_password(SERVICE, name)
        except Exception:
            pass
    data = _read()
    if data.pop(name, None) is not None:
        _write(data)
