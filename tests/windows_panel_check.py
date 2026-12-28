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
    if path == "/api/alerts":
        return httpx.Response(200, json=[{"id": 5, "title": "Instagram is open", "body": "Back to work", "kind": "phone"}] if "after=0" not in str(request.url) else [{"id": 4, "title": "old", "body": ""}])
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
app.hide()
pump(app, lambda: "Instagram is open" in app.chat.get("1.0", "end"), 15)
assert app.root.state() != "withdrawn" and "old" not in app.chat.get("1.0", "end")
app.hide(); app.toggle(); app.root.update()
app.quit()
print("Desktop panel OK:", seen)
