"""Pairing phones and other devices, and reaching them with notifications."""
from __future__ import annotations

import base64
import hashlib
import json
import logging
import secrets
import time
from collections import deque
from datetime import timedelta
from urllib.parse import urlsplit

from sqlalchemy import select
from sqlalchemy.orm import Session

from ..platform_models import Device, PushSubscription
from ..timeutil import utcnow
from . import vault

log = logging.getLogger(__name__)
_codes: dict[str, tuple[float, int]] = {}  # one live code: hash -> (expiry, failed tries)
CODE_LIFE, MAX_TRIES = 600, 5
PUSH_HOSTS = (".push.apple.com", "fcm.googleapis.com", ".push.services.mozilla.com", ".notify.windows.com")


def _hash(value: str) -> str:
    return hashlib.sha256(value.encode()).hexdigest()


def new_code() -> str:
    _codes.clear()
    code = f"{secrets.randbelow(10 ** 8):08d}"
    _codes[_hash(code)] = (time.monotonic() + CODE_LIFE, 0)
    return code


def _issue(db: Session, name: str, scope: str) -> tuple[Device, str]:
    token = secrets.token_urlsafe(32)
    d = Device(name=name.strip()[:80] or "Phone", token_hash=_hash(token), scope=scope)
    db.add(d)
    db.commit()
    return d, token


def redeem(db: Session, code: str, name: str) -> tuple[Device, str]:
    if not _codes:
        raise ValueError("there is no active code; make a new one on your laptop")
    key, (expiry, tries) = next(iter(_codes.items()))
    if time.monotonic() > expiry:
        _codes.clear()
        raise ValueError("that code has expired; make a new one on your laptop")
    if not secrets.compare_digest(key, _hash("".join(c for c in code if c.isdigit()))):
        if tries + 1 >= MAX_TRIES:
            _codes.clear()
            raise ValueError("too many wrong codes; make a new one on your laptop")
        _codes[key] = (expiry, tries + 1)
        raise ValueError("that code is not right")
    _codes.clear()
    return _issue(db, name, "app")


def shortcut_token(db: Session, name: str = "iPhone Shortcuts") -> str:
    return _issue(db, name, "shortcut")[1]


def authenticate(db: Session, token: str) -> Device | None:
    d = db.scalar(select(Device).where(Device.token_hash == _hash(token)))
    if d and (d.last_seen_at is None or utcnow() - d.last_seen_at > timedelta(minutes=5)):
        d.last_seen_at = utcnow()
        db.commit()
    return d


# --- alerts: shown on the laptop within seconds, and pushed to paired phones ------------------
ALERTS: deque = deque(maxlen=30)
_counter = int(time.time())


def _vapid():
    from cryptography.hazmat.primitives import serialization
    from cryptography.hazmat.primitives.asymmetric import ec

    pem = vault.get("vapid")
    if pem is None:
        pem = ec.generate_private_key(ec.SECP256R1()).private_bytes(
            serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption()).decode()
        vault.put("vapid", pem)
    return serialization.load_pem_private_key(pem.encode(), None)


def vapid_public() -> str:
    from cryptography.hazmat.primitives import serialization

    raw = _vapid().public_key().public_bytes(serialization.Encoding.X962, serialization.PublicFormat.UncompressedPoint)
    return base64.urlsafe_b64encode(raw).rstrip(b"=").decode()


def subscribe(db: Session, endpoint: str, p256dh: str, auth: str, device_id: int | None) -> None:
    u = urlsplit(endpoint)
    if u.scheme != "https" or not any(u.hostname == h or (h.startswith(".") and (u.hostname or "").endswith(h)) for h in PUSH_HOSTS):
        raise ValueError("that is not a known notification service")
    row = db.scalar(select(PushSubscription).where(PushSubscription.endpoint == endpoint)) or PushSubscription(endpoint=endpoint)
    row.p256dh, row.auth, row.device_id = p256dh, auth, device_id
    db.add(row)
    db.commit()


def push(db: Session, title: str, body: str, url: str = "/", tag: str = "life-os") -> int:
    rows = db.scalars(select(PushSubscription)).all()
    if not rows:
        return 0
    from py_vapid import Vapid
    from pywebpush import WebPushException, webpush

    key, sent = Vapid(_vapid()), 0
    data = json.dumps({"title": title[:80], "body": body[:300], "url": url, "tag": tag})
    for r in rows:
        try:
            webpush({"endpoint": r.endpoint, "keys": {"p256dh": r.p256dh, "auth": r.auth}}, data=data, vapid_private_key=key, ttl=3600, timeout=8,
                    vapid_claims={"sub": "https://github.com/murtazhaider90/Life-OS"})
            sent += 1
        except WebPushException as exc:
            if exc.response is not None and exc.response.status_code in (404, 410):
                db.delete(r)  # the phone removed the app
            else:
                log.warning("notification failed: %s", str(exc)[:200])
        except Exception as exc:
            log.warning("notification failed: %s", type(exc).__name__)
    db.commit()
    return sent


def alert(db: Session, title: str, body: str, *, url: str = "/", kind: str = "info", phone: bool = True) -> dict:
    global _counter
    _counter += 1
    item = {"id": _counter, "title": title, "body": body, "url": url, "kind": kind, "at": utcnow()}
    ALERTS.append(item)
    if phone:
        push(db, title, body, url, kind)
    return item


def alerts_after(last: int) -> list[dict]:
    fresh = utcnow() - timedelta(minutes=10)
    return [a for a in ALERTS if a["id"] > last and a["at"] > fresh]
