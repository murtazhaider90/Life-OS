"""Opens the real desktop panel on Windows with a scripted server. Run by CI: python tests/windows_panel_check.py"""
import json
import sys
import time

import httpx

from desktop.client import LifeOSClient
from desktop.windows_sidecar import LifeOSSidecar

seen = []


def server(request: httpx.Request) -> httpx.Response:
    path = request.url.path
    seen.append(path)
    if path == "/health":
        return httpx.Response(200, json={"status": "ok", "version": "test"})
    if path == "/api/nudges/next":
        return httpx.Response(200, json={"id": 1, "message": "A deadline is close", "say": "replan"})
    if path == "/api/assistant/say":
        assert json.loads(request.content)["text"]
        return httpx.Response(200, json={"reply": "Here is a plan", "proposal": {"id": 7, "status": "pending"}})
    return httpx.Response(200, json={"reply": "Done", "proposal": {"status": "done"}})


def pump(app, until, seconds=8):
    end = time.time() + seconds
    while time.time() < end:
        app.root.update()
        if until():
            return
        time.sleep(0.02)
    raise SystemExit(f"timed out; requests so far: {seen}")


if sys.platform != "win32":
    raise SystemExit("Windows only")
app = LifeOSSidecar(LifeOSClient(transport=httpx.MockTransport(server)))
pump(app, lambda: app.nudge is not None)
app.input_var.set("sort out my week")
app.send_current()
pump(app, lambda: app.proposal_id == 7)
app._approve()
pump(app, lambda: "/api/assistant/proposals/7/approve" in seen)
app._dismiss_nudge()
pump(app, lambda: "/api/nudges/1/dismiss" in seen)
app.hide(); app.toggle(); app.root.update()
app.quit()
print("Desktop panel OK:", seen)
