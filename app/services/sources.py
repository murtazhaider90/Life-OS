"""Things that keep themselves up to date: calendars, Moodle and mailboxes. All read-only."""
from __future__ import annotations

import email
import email.policy
import email.utils
import imaplib
import ipaddress
import json
import logging
import re
import socket
from datetime import datetime, timedelta, timezone
from urllib.parse import urljoin, urlsplit

import httpx
from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from ..academic_models import Assessment
from ..models import CalendarEvent, CourseDocument, ProvenanceType, Task
from ..os_models import AcademicModule, IndexedFile
from ..platform_models import MailItem, Source
from ..timeutil import utcnow
from . import vault
from .calendar import import_ics
from .course_ingestion import DuplicateDocumentError, ingest_document_bytes
from .mail import body_text, triage

log = logging.getLogger(__name__)
EVERY = {"calendar": 60, "moodle_calendar": 60, "imap": 15, "microsoft": 15}
MAIL_SERVERS = {"gmail": "imap.gmail.com", "icloud": "imap.mail.me.com", "yahoo": "imap.mail.yahoo.com", "fastmail": "imap.fastmail.com"}


class SignInNeeded(RuntimeError):
    pass


def _public(url: str) -> str:
    """Only fetch from public https addresses, so a pasted link cannot reach your router or this app."""
    u = urlsplit(url)
    if u.scheme != "https" or not u.hostname:
        raise ValueError("the link must start with https:// or webcal://")
    try:
        found = {i[4][0] for i in socket.getaddrinfo(u.hostname, u.port or 443, type=socket.SOCK_STREAM)}
    except OSError as exc:
        raise ValueError("that address could not be found") from exc
    if any(not ipaddress.ip_address(a.split("%")[0]).is_global for a in found):
        raise ValueError("that link points inside a private network")
    return url


def fetch(url: str, limit: int = 8 * 2 ** 20, transport: httpx.BaseTransport | None = None, check=_public) -> bytes:
    url = re.sub(r"^webcals?://", "https://", url.strip(), flags=re.I)
    with httpx.Client(timeout=25, follow_redirects=False, transport=transport, headers={"User-Agent": "LifeOS calendar sync"}) as c:
        for _ in range(5):
            check(url)
            with c.stream("GET", url) as r:
                if r.is_redirect:
                    url = urljoin(url, r.headers.get("location", ""))
                    continue
                if r.status_code in (401, 403):
                    raise SignInNeeded("the link was refused; make a new one and paste it again")
                r.raise_for_status()
                data = bytearray()
                for part in r.iter_bytes():
                    data += part
                    if len(data) > limit:
                        raise ValueError("that calendar is too large")
                return bytes(data)
    raise ValueError("too many redirects")


def add_calendar(db: Session, name: str, url: str, kind: str = "calendar", transport=None, check=_public) -> Source:
    data = fetch(url, transport=transport, check=check)
    if b"BEGIN:VCALENDAR" not in data[:2000]:
        raise ValueError("that link does not return a calendar. In Moodle use Calendar, Import or export calendars, Export, Get calendar URL.")
    s = Source(kind=kind, name=name[:120], server=urlsplit(url).hostname)
    db.add(s)
    db.commit()
    vault.put(f"source:{s.id}", url)
    apply_calendar(db, s, data)
    return s


def module_name(raw: str) -> tuple[str, str | None]:
    """“Aerodynamics (MMME2047 UNUK) (FYR1 26-27)” is the module Aerodynamics, code MMME2047."""
    code = re.search(r"\b([A-Z]{3,4}\d{4})\b", raw)
    name = re.sub(r"\([^)]*\)|\[[^\]]*\]|\b[A-Z]{3,4}\d{4}\b|\bUN(?:UK|NC|MC)\b|\b(?:20)?\d\d[-/](?:20)?\d\d\b|\b(?:autumn|spring|full year|semester \d)\b", " ", raw, flags=re.I)
    name = re.sub(r"\s+", " ", name).strip(" -–:,|")
    return (name or (code[1] if code else raw.strip()))[:120], code[1] if code else None


def resolve_module(db: Session, raw: str | None) -> str | None:
    if not raw:
        return None
    name, code = module_name(raw)
    row = db.scalar(select(AcademicModule).where(AcademicModule.code == code)) if code else None
    if row is None:
        row = db.scalar(select(AcademicModule).where(AcademicModule.name == name))
    if row is None:
        row = AcademicModule(name=name, code=code)
        db.add(row)
        db.flush()
    elif code and not row.code:
        row.code = code
    if row.name == row.code and name != code:  # first seen in the calendar by code only
        old, row.name = row.name, name
        for model in (Assessment, Task, CourseDocument):
            for x in db.scalars(select(model).where(model.module == old)):
                x.module = name
    return row.name


def apply_calendar(db: Session, s: Source, data: bytes) -> dict:
    deadlines: list[dict] | None = [] if s.kind == "moodle_calendar" else None
    out = import_ics(db, data, source=f"source:{s.id}", prune=True, deadlines=deadlines)
    new = 0
    refs = set()
    for d in deadlines or []:
        ref = f"{s.id}:{d['uid']}"[:255]
        refs.add(ref)
        module = resolve_module(db, d["module"]) or "Unsorted"
        row = db.scalar(select(Assessment).where(Assessment.external_ref == ref))
        if row is None:
            # The handbook may have described it already: same module, same day.
            row = next((a for a in db.scalars(select(Assessment).where(Assessment.module == module, Assessment.external_ref.is_(None), Assessment.deadline.is_not(None)))
                        if abs(a.deadline - d["due"]) < timedelta(hours=26)), None)
        if row is None:
            low = d["title"].casefold()
            row = Assessment(module=module, title=d["title"][:255], assessment_type="quiz" if "quiz" in low or "test" in low else "exam" if "exam" in low else "coursework", status="moodle",
                             provenance_type=ProvenanceType.EXTERNAL_SOURCE)
            db.add(row)
            new += 1
        elif row.deadline and row.score_percent is None and row.external_ref and abs(row.deadline - d["due"]) > timedelta(minutes=5):
            from .devices import alert
            alert(db, "A deadline moved", f"{row.title} is now due {d['due']:%a %d %b at %H:%M}.", url="/#/grades", kind="deadline")
        row.external_ref, row.deadline = ref, d["due"]
        if not row.module or row.module == "Unsorted":
            row.module = module
        for t in db.scalars(select(Task).where(Task.assessment_id == row.id, Task.completed.is_(False), Task.source == "assistant")) if row.id else []:
            t.deadline = d["due"]
    db.commit()
    return {**out, "deadlines": len(deadlines or []), "new_deadlines": new}


# --- mail ---------------------------------------------------------------------------------------
def add_mailbox(db: Session, address: str, password: str, provider: str, connect=imaplib.IMAP4_SSL) -> Source:
    server = MAIL_SERVERS.get(provider)
    if server is None:
        raise ValueError(f"provider must be one of {', '.join(MAIL_SERVERS)}")
    s = Source(kind="imap", name=address[:120], account=address[:200], server=server)
    box = _login(server, address, password, connect)
    box.logout()
    db.add(s)
    db.commit()
    vault.put(f"source:{s.id}", password)
    return s


def _login(server, address, password, connect):
    box = connect(server, timeout=25)
    try:
        box.login(address, password)
    except imaplib.IMAP4.error as exc:
        raise SignInNeeded("the mailbox refused that password. Gmail and iCloud need an app password, not your normal one.") from exc
    return box


def store_mail(db: Session, s: Source, message_id: str, sender: str, subject: str, body: str, received: datetime, bulk: bool) -> bool:
    message_id = message_id.strip()[:400]
    if db.scalar(select(MailItem.id).where(MailItem.source_id == s.id, MailItem.message_id == message_id)):
        return False
    t = triage(sender, subject, body, received, bulk)
    if t["category"] == "bulk":
        subject = "(newsletter)"  # nothing worth keeping
    db.add(MailItem(source_id=s.id, message_id=message_id, sender=sender[:200], subject=subject[:400], received_at=received, category=t["category"], excerpt=t["excerpt"],
                    suggestion_json=json.dumps(t["suggestion"]) if t["suggestion"] else None, suspicious=t["suspicious"], status="new" if t["category"] in {"action", "meeting"} else "dismissed"))
    return True


def sync_imap(db: Session, s: Source, connect=imaplib.IMAP4_SSL) -> int:
    password = vault.get(f"source:{s.id}")
    if not password:
        raise SignInNeeded("the saved password is missing; connect the mailbox again")
    box, n = _login(s.server, s.account, password, connect), 0
    try:
        box.select("INBOX", readonly=True)
        since = (utcnow() - timedelta(days=14 if not s.cursor else 3)).strftime("%d-%b-%Y")
        _, found = box.uid("SEARCH", None, f"SINCE {since}")
        last = int(s.cursor or 0)
        uids = [u for u in (found[0] or b"").split() if int(u) > last][-300:]
        for u in uids:
            _, parts = box.uid("FETCH", u, "(BODY.PEEK[]<0.80000>)")  # PEEK leaves the message unread
            raw = next((p[1] for p in parts if isinstance(p, tuple)), None)
            if raw:
                m = email.message_from_bytes(raw, policy=email.policy.default)
                try:
                    received = email.utils.parsedate_to_datetime(str(m["Date"]))
                    received = received if received.tzinfo else received.replace(tzinfo=timezone.utc)
                except (TypeError, ValueError):
                    received = utcnow()
                n += store_mail(db, s, str(m["Message-ID"] or f"uid:{int(u)}"), str(m["From"] or ""), str(m["Subject"] or ""), body_text(m), received,
                                bool(m["List-Unsubscribe"] or str(m["Precedence"] or "").lower() in {"bulk", "list"}))
            s.cursor = str(max(int(s.cursor or 0), int(u)))
            db.commit()
    finally:
        try:
            box.logout()
        except (OSError, imaplib.IMAP4.error):
            pass
    return n


LOGIN = "https://login.microsoftonline.com"


def microsoft_start(client_id: str, tenant: str = "common", transport=None) -> dict:
    if not re.fullmatch(r"[0-9a-fA-F-]{36}", client_id) or not re.fullmatch(r"[\w.-]{3,100}", tenant):
        raise ValueError("the application id should look like 00000000-0000-0000-0000-000000000000")
    with httpx.Client(timeout=20, transport=transport) as c:
        r = c.post(f"{LOGIN}/{tenant}/oauth2/v2.0/devicecode", data={"client_id": client_id, "scope": "offline_access Mail.Read"})
    d = r.json()
    if r.status_code != 200:
        raise ValueError(d.get("error_description", "Microsoft refused the request").split("\r")[0])
    return {"user_code": d["user_code"], "url": d["verification_uri"], "device_code": d["device_code"], "client_id": client_id, "tenant": tenant}


def microsoft_finish(db: Session, flow: dict, transport=None) -> Source | None:
    with httpx.Client(timeout=20, transport=transport) as c:
        r = c.post(f"{LOGIN}/{flow['tenant']}/oauth2/v2.0/token", data={"grant_type": "urn:ietf:params:oauth:grant-type:device_code", "client_id": flow["client_id"], "device_code": flow["device_code"]})
        d = r.json()
        if d.get("error") in {"authorization_pending", "slow_down"}:
            return None
        if r.status_code != 200:
            raise ValueError(d.get("error_description", "sign-in failed").split("\r")[0])
        me = c.get("https://graph.microsoft.com/v1.0/me/mailFolders/inbox?$select=displayName", headers={"Authorization": f"Bearer {d['access_token']}"})
        if me.status_code != 200:
            raise ValueError("signed in, but mail access was not allowed")
    s = Source(kind="microsoft", name="Outlook", server="graph.microsoft.com", account=f"{flow['client_id']}|{flow['tenant']}")
    db.add(s)
    db.commit()
    vault.put(f"source:{s.id}", d["refresh_token"])
    return s


def sync_microsoft(db: Session, s: Source, transport=None) -> int:
    client_id, tenant = s.account.split("|")
    n = 0
    with httpx.Client(timeout=25, transport=transport) as c:
        r = c.post(f"{LOGIN}/{tenant}/oauth2/v2.0/token", data={"grant_type": "refresh_token", "client_id": client_id, "refresh_token": vault.get(f"source:{s.id}") or "", "scope": "offline_access Mail.Read"})
        if r.status_code in (400, 401):
            raise SignInNeeded("Microsoft needs you to sign in again")
        r.raise_for_status()
        tok = r.json()
        if tok.get("refresh_token"):
            vault.put(f"source:{s.id}", tok["refresh_token"])
        since = s.cursor or (utcnow() - timedelta(days=14)).strftime("%Y-%m-%dT%H:%M:%SZ")
        r = c.get("https://graph.microsoft.com/v1.0/me/mailFolders/inbox/messages", headers={"Authorization": f"Bearer {tok['access_token']}", "Prefer": 'outlook.body-content-type="text"'},
                  params={"$filter": f"receivedDateTime ge {since}", "$orderby": "receivedDateTime asc", "$top": "100", "$select": "internetMessageId,from,subject,receivedDateTime,body,internetMessageHeaders"})
        r.raise_for_status()
        for m in r.json()["value"]:
            a = (m.get("from") or {}).get("emailAddress", {})
            heads = {h["name"].lower() for h in m.get("internetMessageHeaders") or []}
            n += store_mail(db, s, m["internetMessageId"], f"{a.get('name', '')} <{a.get('address', '')}>", m.get("subject") or "", (m.get("body") or {}).get("content", ""),
                            datetime.fromisoformat(m["receivedDateTime"].replace("Z", "+00:00")), "list-unsubscribe" in heads)
            s.cursor = m["receivedDateTime"]
    db.commit()
    return n


# --- Moodle files, sent by the browser extension from your own signed-in session ------------------
def moodle_source(db: Session) -> Source:
    s = db.scalar(select(Source).where(Source.kind == "moodle_files"))
    if s is None:
        s = Source(kind="moodle_files", name="Moodle files")
        db.add(s)
        db.commit()
    return s


def moodle_wanted(db: Session, urls: list[str]) -> list[str]:
    """New items, plus known ones not looked at for two weeks in case a lecturer replaced the file."""
    old = utcnow().timestamp() - 14 * 86400
    known = {f.path: f for f in db.scalars(select(IndexedFile).where(IndexedFile.path.in_([f"moodle:{u}"[:800] for u in urls])))}
    return [u for u in urls if (f := known.get(f"moodle:{u}"[:800])) is None or f.mtime < old]


def moodle_file(db: Session, *, url: str, course: str, section: str | None, title: str, filename: str, data: bytes) -> dict:
    from .documents import infer_document_type, infer_week

    module, key = resolve_module(db, course), f"moodle:{url}"[:800]
    row = db.get(IndexedFile, key) or IndexedFile(path=key)
    before, detail = row.document_id, None
    topic = re.sub(r"^(?:week|topic|lecture|section)\s*\d+\s*[-–:.]?\s*", "", section or "", flags=re.I).strip()
    try:
        r = ingest_document_bytes(db, filename=filename, data=data, title=title, module=module, week=infer_week(section or "") or infer_week(title),
                                  topic=topic[:160] if topic and not re.fullmatch(r"(?i)general|introduction|assessment|resources|\d.*", topic) else None,
                                  document_type=next((t for t in (infer_document_type(title), infer_document_type(filename), infer_document_type(section or "")) if t != "other"), "other"),
                                  source="moodle", keep_copy=True)
        status, row.document_id = "ingested", r["document_id"]
        if before and before != row.document_id and (old := db.get(CourseDocument, before)):
            old.superseded_by = row.document_id
    except DuplicateDocumentError as exc:
        status, row.document_id = "duplicate", exc.document_id
    except ValueError as exc:
        db.rollback()
        row = db.get(IndexedFile, key) or IndexedFile(path=key)
        status, detail = "failed", str(exc)[:300]
    row.size, row.mtime, row.status, row.detail = len(data), utcnow().timestamp(), status, detail
    db.add(row)
    db.commit()
    return {"status": status, "module": module, "detail": detail}


# --- running ------------------------------------------------------------------------------------
def sync(db: Session, s: Source) -> dict:
    s.last_try_at = utcnow()
    db.commit()
    try:
        if s.kind in {"calendar", "moodle_calendar"}:
            url = vault.get(f"source:{s.id}")
            if not url:
                raise SignInNeeded("the saved link is missing; add it again")
            r = apply_calendar(db, s, fetch(url))
            s.detail = f"{r['deadlines']} deadlines" if s.kind == "moodle_calendar" else f"{r['created']} added, {r['updated']} checked"
        elif s.kind == "imap":
            s.detail = f"{sync_imap(db, s)} new messages read"
        elif s.kind == "microsoft":
            s.detail = f"{sync_microsoft(db, s)} new messages read"
        s.state, s.last_ok_at = "ok", utcnow()
    except SignInNeeded as exc:
        db.rollback()
        s.state, s.detail = "signed_out", str(exc)
    except Exception as exc:
        db.rollback()
        # Never repeat an error verbatim: a request error can contain the private link.
        log.warning("source %s failed: %s", s.id, type(exc).__name__)
        s.state, s.detail = "error", str(exc)[:200] if isinstance(exc, ValueError) and "http" not in str(exc) else f"could not be reached ({type(exc).__name__}); it will try again"
    db.commit()
    return {"id": s.id, "state": s.state, "detail": s.detail}


def sync_due(db: Session) -> int:
    from .prefs import load

    n, mail_on = 0, load(db).read_mail
    for s in db.scalars(select(Source).where(Source.enabled.is_(True), Source.kind.in_(list(EVERY)))).all():
        if s.kind in {"imap", "microsoft"} and not mail_on or s.state == "signed_out" and s.last_try_at and utcnow() - s.last_try_at < timedelta(hours=12):
            continue
        if s.last_try_at is None or utcnow() - s.last_try_at >= timedelta(minutes=EVERY[s.kind]):
            sync(db, s)
            n += 1
    db.execute(delete(MailItem).where(MailItem.received_at < utcnow() - timedelta(days=60)))
    db.commit()
    return n


def remove(db: Session, s: Source) -> None:
    """Disconnect, delete the stored secret and what only came from it."""
    vault.forget(f"source:{s.id}")
    db.execute(delete(CalendarEvent).where(CalendarEvent.source == f"source:{s.id}"))
    for a in db.scalars(select(Assessment).where(Assessment.external_ref.like(f"{s.id}:%"))):
        a.external_ref = None
    db.delete(s)
    db.commit()
