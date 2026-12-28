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
CSP = (
    "default-src 'self'; img-src 'self' data: blob:; style-src 'self' 'unsafe-inline'; script-src 'self'; "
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
            allowed = request.url.path == "/api/activity/events/bulk"
        elif origin:
            allowed = urlsplit(origin).netloc == host
        else:
            allowed = site in (None, "same-origin", "none")
        if not allowed:
            return JSONResponse({"detail": "Cross-site request refused"}, status_code=403)
    response = await call_next(request)
    response.headers.setdefault("X-Content-Type-Options", "nosniff")
    response.headers.setdefault("Referrer-Policy", "no-referrer")
    if not request.url.path.startswith(("/docs", "/openapi")):
        response.headers.setdefault("Content-Security-Policy", CSP)
    return response


def require_local_or_token(request: Request, authorization: str | None = Header(default=None)) -> None:
    host = request.client.host if request.client else None
    if host in {"127.0.0.1", "::1", "localhost", "testclient"}:
        return
    token = get_settings().api_token
    if not token:
        raise HTTPException(503, "API token is required when not running localhost-only")
    # Compare bytes: compare_digest raises on non-ASCII strings.
    if authorization is None or not hmac.compare_digest(authorization.encode(), f"Bearer {token}".encode()):
        raise HTTPException(401, "Valid bearer token required")
