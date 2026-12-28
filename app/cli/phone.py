"""Make Life OS reachable from your own phone, and nobody else's: python -m app.cli.phone

Uses Tailscale, which joins your devices in a private encrypted network and supplies the https
address that iPhones require. Nothing is opened to the internet.
"""
from __future__ import annotations

import json
import shutil
import subprocess
from pathlib import Path

from ..config import get_settings
from .setup import write_env


def find() -> str | None:
    default = Path(r"C:\Program Files\Tailscale\tailscale.exe")
    return shutil.which("tailscale") or (str(default) if default.exists() else None)


def main() -> int:
    exe = find()
    if not exe:
        print("Tailscale is not installed on this computer.\n\n1. Install it from https://tailscale.com/download and sign in.\n2. Install Tailscale on your iPhone from the App Store with the same account.\n3. Run this again.")
        return 1
    try:
        status = json.loads(subprocess.run([exe, "status", "--json"], capture_output=True, text=True, timeout=20, check=False).stdout)
        host = status["Self"]["DNSName"].rstrip(".")
    except (ValueError, KeyError, subprocess.SubprocessError):
        host = ""
    if not host:
        print("Tailscale is installed but not signed in. Open it, sign in, then run this again.")
        return 1
    r = subprocess.run([exe, "serve", "--bg", str(get_settings().bind_port)], capture_output=True, text=True, timeout=60, check=False)
    if r.returncode:
        print("Tailscale could not share Life OS:\n" + (r.stderr or r.stdout).strip()[:800] + "\n\nIf it mentions HTTPS or Serve being off, open the link it gives, switch it on, then run this again.")
        return 1
    write_env({"LIFE_OS_ALLOWED_HOSTS": host})
    print(f"\nReady: https://{host}/\n\nRestart Life OS, then open Connect in the app and choose Pair a phone. Only devices signed in to your Tailscale account can reach this address, and each still needs a code.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
