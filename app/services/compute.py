from __future__ import annotations

import json
import subprocess
import sys

from ..config import ROOT


def compute(op: str, timeout: float = 15, **fields) -> dict:
    """Run a calculation in a separate process, so a runaway expression can be stopped."""
    try:
        r = subprocess.run([sys.executable, "-m", "app.compute_worker"], input=json.dumps({"op": op, **fields}), cwd=ROOT, text=True,
                           capture_output=True, timeout=timeout, check=False, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    except subprocess.TimeoutExpired:
        return {"ok": False, "error": f"stopped after {timeout:g} seconds"}
    try:
        return json.loads(r.stdout)
    except json.JSONDecodeError:
        return {"ok": False, "error": "the calculation ran out of memory or stopped unexpectedly"}
