"""Reads mail to find what needs doing. Read-only, and it never acts on what a message says.

A message is untrusted text from a stranger. Triage extracts a date and a sentence; the
result is a suggestion the person adds with one tap.
"""
from __future__ import annotations

import re
from datetime import datetime, timedelta
from email.message import EmailMessage

from ..assistant.timeparse import parse
from ..timeutil import to_local
from .rag import detect_untrusted_instructions

_PREFIX = re.compile(r"^(?:\s*(?:re|fwd?|fw|aw|external)\s*:\s*|\s*\[[^\]]{1,40}\]\s*)+", re.I)
_DEADLINE = re.compile(r"\b(?:deadline|due|submit|submission|hand in|by|before|no later than|closes|expires?|complete|return|rsvp|register|sign up|respond|reply|confirm)\b", re.I)
_ASK = re.compile(r"\b(?:please|could you|can you|would you|need you to|you (?:must|need to|should)|action required|let me know|awaiting your)\b", re.I)
_MEET = re.compile(r"\b(?:meeting|meet|seminar|interview|appointment|call|viva|tutorial|supervision|workshop|induction|session|lecture|drop-in)\b", re.I)
_BULK = re.compile(r"\b(?:unsubscribe|view (?:this email )?in (?:your )?browser|newsletter|% off|sale|promo|discount|voucher)\b", re.I)
_PHISH = re.compile(r"\b(?:verify|confirm|validate|update)\s+(?:your\s+)?(?:account|password|identity|payment|bank|mailbox)|password (?:will )?expire|unusual sign-?in|gift ?cards?|wire transfer|suspended account", re.I)
_QUOTE = re.compile(r"^(?:>.*|On .{5,120} wrote:|-{2,}\s*Original Message.*|From:\s.+|_{5,}|Sent from my .*)$", re.M)


def body_text(msg: EmailMessage) -> str:
    try:
        part = msg.get_body(preferencelist=("plain", "html"))
        if part is None:
            return ""
        text = part.get_content()
    except (LookupError, KeyError, ValueError, AttributeError):
        return ""
    if part.get_content_type() == "text/html":
        from .documents import _HTML
        p = _HTML()
        p.feed(text)
        p.flush()
        text = "\n".join(x.text for x in p.parts)
    return text


def own_words(text: str) -> str:
    """Drop the quoted thread, so an old deadline is not found twice."""
    m = _QUOTE.search(text)
    return (text[:m.start()] if m and m.start() > 20 else text)[:12000]


def _sentences(text: str) -> list[str]:
    return [s for s in (re.sub(r"\s+", " ", x).strip() for x in re.split(r"(?<=[.!?])\s+|\n\s*\n|\n(?=[-•*])", text)) if 8 <= len(s) <= 500]


def triage(sender: str, subject: str, body: str, received: datetime, bulk_header: bool = False) -> dict:
    received = to_local(received)
    clean = _PREFIX.sub("", subject).strip()[:200] or "(no subject)"
    body = own_words(body)
    out = {"category": "info", "excerpt": None, "suggestion": None, "suspicious": bool(detect_untrusted_instructions(f"{subject}\n{body}") or _PHISH.search(f"{subject} {body}"))}
    who = re.sub(r"\s*<.*?>|\"", "", sender).strip() or sender
    if bulk_header and not _DEADLINE.search(clean) or _BULK.search(body) and not re.search(r"\.ac\.uk", sender):
        out["category"] = "bulk"
        return out
    best = None
    for s in [clean, *_sentences(body)[:80]]:
        w = parse(s, received)
        dated = bool(w.day) and not any("no exact day" in n for n in w.notes) and received.date() <= w.day <= received.date() + timedelta(days=400)
        if dated and w.start and _MEET.search(s) and not re.search(r"\b(?:submit|deadline|due|by)\b", s, re.I):
            a, b = w.window(received)
            if a > received:
                best = (3, "meeting", s, {"tool": "add_event", "args": {"title": clean, "starts_at": a.isoformat(), "ends_at": b.isoformat()}})
        elif dated and _DEADLINE.search(s):
            due = w.deadline(received)
            cand = (4, "action", s, {"tool": "add_task", "args": {"title": clean, "minutes": 30, "priority": 4, "deadline": due.isoformat()}})
            best = cand if best is None or best[0] < 4 or best[3]["args"].get("deadline", "9") > cand[3]["args"]["deadline"] else best
        elif _ASK.search(s) and best is None and not bulk_header:
            best = (1, "action", s, {"tool": "add_task", "args": {"title": f"Reply to {who}: {clean}"[:240], "minutes": 15, "priority": 3}})
    if best:
        out |= {"category": best[1], "excerpt": best[2][:300], "suggestion": None if out["suspicious"] else best[3]}
    return out
