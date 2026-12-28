"""Who may talk to the local API.

Binding to 127.0.0.1 is not enough: any web page can make the browser send requests
to localhost. Two checks close that. The Host header must be a name we serve, which
defeats DNS rebinding, and a browser request must come from our own origin.
"""
from __future__ import annotations

import hmac
from urllib.parse import urlsplit

from fastapi import Header, HTTPException, Request
from starlette.responses import JSONResponse

from .config import get_settings

LOCAL_NAMES = {"127.0.0.1", "localhost", "::1", "testserver"}
# Fixed by the "key" in collectors/browser_extension/manifest.json, so no other extension can use it.
EXTENSION_ID = "gdagmhbokcajomkegbifomofonlmjjnj"
CSP = (
    "default-src 'self'; img-src 'self' data: blob:; style-src 'self' 'unsafe-inline'; script-src 'self' 'wasm-unsafe-eval'; worker-src 'self' blob:; media-src 'self' blob:; "
    "object-src 'none'; base-uri 'none'; frame-ancestors 'none'; form-action 'self'"
)


def _hostname(value: str) -> str:
    return (urlsplit(value if "://" in value else f"//{value}").hostname or "").lower()


def _allowed_hosts() -> set[str]:
    extra = {h.strip().lower() for h in get_settings().allowed_hosts.split(",") if h.strip()}
    return LOCAL_NAMES | extra


async def guard_requests(request: Request, call_next):
    host = request.headers.get("host", "")
    if _hostname(host) not in _allowed_hosts():
        return JSONResponse({"detail": "Unknown host"}, status_code=421)
    origin = request.headers.get("origin")
    site = request.headers.get("sec-fetch-site")
    if request.url.path.startswith("/api"):
        # The browser extension may only post activity samples.
        from_extension = bool(origin) and origin.startswith(("chrome-extension://", "moz-extension://"))
        if from_extension:
            allowed = request.url.path == "/api/activity/events/bulk" or (origin == f"chrome-extension://{EXTENSION_ID}" and request.url.path.startswith("/api/moodle/"))
        elif origin:
            allowed = urlsplit(origin).netloc == host
        else:
            allowed = site in (None, "same-origin", "none")
        if not allowed:
            return JSONResponse({"detail": "Cross-site request refused"}, status_code=403)
    response = await call_next(request)
    response.headers.setdefault("X-Content-Type-Options", "nosniff")
    response.headers.setdefault("Referrer-Policy", "no-referrer")
    # Check for a newer copy each time, so an update is never mixed with old files.
    response.headers.setdefault("Cache-Control", "max-age=604800" if "/static/vendor/" in request.url.path else "no-store" if request.url.path.startswith("/api") else "no-cache")
    if not request.url.path.startswith(("/docs", "/openapi")):
        response.headers.setdefault("Content-Security-Policy", CSP)
    return response


def is_local(request: Request) -> bool:
    """This computer, directly. A proxy such as Tailscale also connects from localhost, so its headers rule that out."""
    host = request.client.host if request.client else None
    if host == "testclient":
        return "x-forwarded-for" not in request.headers
    return (host in {"127.0.0.1", "::1", "localhost"} and _hostname(request.headers.get("host", "")) in LOCAL_NAMES
            and not any(h in request.headers for h in ("x-forwarded-for", "x-forwarded-host", "forwarded", "tailscale-user-login")))


def require_local_or_token(request: Request, authorization: str | None = Header(default=None)) -> None:
    if is_local(request):
        return
    from .db import SessionLocal
    from .services.devices import authenticate

    token = get_settings().api_token
    given = authorization.removeprefix("Bearer ").strip() if authorization and authorization.startswith("Bearer ") else request.cookies.get("life_os") or ""
    # Compare bytes: compare_digest raises on non-ASCII strings.
    if token and given and hmac.compare_digest(given.encode(), token.encode()):
        return
    if given:
        with SessionLocal() as db:
            d = authenticate(db, given)
            if d and (d.scope == "app" or request.url.path.startswith("/api/ingest/")):
                request.state.device_id = d.id
                return
            if d:
                raise HTTPException(403, "This key can only send updates")
    raise HTTPException(401, "Pair this device first")


def require_local(request: Request) -> None:
    """For things only the computer itself may do, such as pairing another device."""
    if not is_local(request):
        raise HTTPException(403, "Do this on the computer that runs Life OS")
