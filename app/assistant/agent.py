"""One request, start to finish: understand, gather, propose, validate, approve, execute, record."""
from __future__ import annotations

import json
import logging
import re
import time
from datetime import date, datetime, timedelta

from sqlalchemy import select
from sqlalchemy.orm import Session

from ..os_models import ActionProposal, AuditLog
from ..services.academic import answer_academic_question
from ..services.assistant import _format_academic_answer, handle_assistant_message
from ..services.quiz import make_quiz
from ..services.scheduler import active_schedule, build_schedule
from ..timeutil import local_now, utcnow
from . import llm
from .timeparse import parse
from .tools import TOOLS, execute, undo, validate
from .understand import Question, Understanding, event_action, find_module, understand

log = logging.getLogger(__name__)
YES = re.compile(r"^(?:yes|yep|yeah|yup|sure|ok(?:ay)?|do it|go ahead|confirm(?:ed)?|approve|sounds good|please do|perfect|correct)\b[\s.!]*(?:please|do it)?[.!]*$", re.I)
NO = re.compile(r"^(?:no|nope|cancel|don'?t|stop|never ?mind|forget it|leave it)\b[^a-z]*$", re.I)
UNDO = re.compile(r"^(?:undo|revert)(?: that| it| the last (?:thing|change|one))?[.!]*$", re.I)
# Precise commands that already work and are covered by the original tests.
EXACT = re.compile(r"^(?:help|what can (?:you do|i say)|i slept from .*|slept from .*|record mistake .*\|.*\|.*|break down .*|what should i (?:be )?do(?:ing)?(?: right)?(?: now| next)?|next action|what'?s next|"
                   r"what do my (?:notes|materials?).*|according to my .*|.*\brevision plan\b.*)[?.!]*$|\b(?:energy|focus)\b\W*(?:is|at)?\W*(?:[1-5]|one|two|three|four|five)\b", re.I | re.S)

# Short-lived conversation state only: an unanswered question and the last change. No transcript is kept.
_STATE: dict[str, dict] = {}
_TTL = 30 * 60


def _state(cid: str) -> dict:
    now = time.monotonic()
    for k in [k for k, v in _STATE.items() if now - v["t"] > _TTL]:
        del _STATE[k]
    s = _STATE.setdefault(cid, {"t": now, "pending": None, "audits": [], "proposal": None})
    s["t"] = now
    return s


def _reply(reply: str, action: str, **more) -> dict:
    return {"reply": reply, "action": action, "stored_raw_transcript": False, **more}


def serialize(p: ActionProposal) -> dict:
    return {"id": p.id, "summary": p.summary, "status": p.status, "origin": p.origin, "created_at": p.created_at, "expires_at": p.expires_at,
            "actions": json.loads(p.actions_json), "results": json.loads(p.result_json)}


def _create_proposal(db: Session, actions, origin: str) -> tuple[ActionProposal | None, list[str]]:
    described, problems = [], []
    for name, args in actions:
        try:
            t, a = validate(name, args)
            described.append({"tool": name, "args": json.loads(a.model_dump_json(exclude_none=True)), "text": t.describe(db, a), "risk": t.risk})
        except ValueError as exc:
            problems.append(str(exc)[:1].upper() + str(exc)[1:] + ".")
    if not [d for d in described if d["tool"] != "replan"] and problems:
        return None, problems
    p = ActionProposal(summary="; ".join(d["text"] for d in described), actions_json=json.dumps(described), origin=origin, expires_at=utcnow() + timedelta(hours=12))
    db.add(p)
    db.commit()
    return p, problems


def approve(db: Session, p: ActionProposal, only: list[int] | None = None, conversation: str = "default") -> dict:
    if p.status != "pending":
        raise ValueError(f"this proposal was already {p.status}")
    if p.expires_at < utcnow():
        p.status = "expired"
        db.commit()
        raise ValueError("this proposal has expired; ask again so it reflects your current calendar")
    p.status = "running"
    db.commit()
    results, audits = [], []
    for i, a in enumerate(json.loads(p.actions_json)):
        if only is not None and i not in only:
            continue
        try:
            r = execute(db, a["tool"], a["args"], f"approved:{p.origin}")
            results.append({"tool": a["tool"], "ok": True, "text": r["text"], "data": r["data"]})
            if r["audit_id"]:
                audits.append(r["audit_id"])
        except Exception as exc:
            # One failure is reported beside the successes; it never hides them.
            db.rollback()
            if not isinstance(exc, ValueError):
                log.exception("tool %s failed", a["tool"])
            results.append({"tool": a["tool"], "ok": False, "text": f"Could not {a['text'][:1].lower()}{a['text'][1:]}: {exc}"})
    p.status, p.result_json = "done" if all(r["ok"] for r in results) else "partly_done", json.dumps(results, default=str)
    db.commit()
    _state(conversation)["audits"] = audits
    refresh_plan(db, {r["tool"] for r in results if r["ok"]})
    return {"proposal": serialize(p), "reply": "\n".join(r["text"] for r in results), "results": results}


AFFECTS_PLAN = {"add_task", "add_event", "add_assessment", "complete_task", "delete_task", "delete_event", "update_task", "plan_coursework"}


def refresh_plan(db: Session, tools_used: set[str]) -> None:
    """Keep an existing schedule true after a change. Never creates the first one unasked."""
    if tools_used & AFFECTS_PLAN and "replan" not in tools_used and active_schedule(db):
        try:
            build_schedule(db, reason="automatic", seconds=2.5)
        except Exception:
            log.exception("automatic replan failed; the previous plan is unchanged")
            db.rollback()


def reject(db: Session, p: ActionProposal) -> None:
    if p.status == "pending":
        p.status = "rejected"
        db.commit()


def _resume(db: Session, pending: dict, text: str, now: datetime) -> Understanding | None:
    """Use a short answer to finish what an earlier question was about."""
    u = Understanding()
    if "choose" in pending:
        for title, name, args in pending["choose"]:
            if text.casefold().strip(" .") in title.casefold():
                u.actions.append((name, args))
                return u
        return None
    if pending.get("missing") == "time":
        prefix = "tonight " if pending.get("period") == "tonight" else f"in the {pending['period']} " if pending.get("period") else ""
        w = parse(prefix + ("from " if re.match(r"\s*\d", text) else "") + text, now)
        if w.start is None:
            bare = re.fullmatch(r"\s*(\d{1,2})\s*", text)
            if not bare:
                return None
            w = parse(prefix + f"at {bare[1]}", now)
        if pending.get("day"):
            w.day = date.fromisoformat(pending["day"])
        w.repeats = pending.get("repeats") or []
        args, note = event_action(db, pending["title"], w, now)
        if args:
            u.actions.append(("add_event", args))
            u.notes += [n for n in [*w.notes, note] if n]
            return u
    if pending.get("missing") == "module" and len(text) < 80:
        u.actions.append(("add_assessment", {**pending["args"], "module": find_module(db, text)[0]}))
        return u
    if pending.get("missing") == "deadline":
        w = parse(text, now)
        if w.day:
            u.actions.append(("add_assessment", {**pending["args"], "deadline": w.deadline(now).isoformat()}))
            u.notes += w.notes
            return u
    return None


def respond(db: Session, text: str, *, conversation: str = "default", now: datetime | None = None, selected: str | None = None, provider=None) -> dict:
    now, text, state = local_now(now), text.strip(), _state(conversation)

    if UNDO.match(text):
        done = []
        for aid in reversed(state["audits"]):
            row = db.get(AuditLog, aid)
            if row and row.undo_json and not row.undone:
                done.append(undo(db, row))
        state["audits"] = []
        refresh_plan(db, {"add_task"})
        return _reply("\n".join(done) or "There is nothing recent to undo.", "undo")
    waiting = db.get(ActionProposal, state["proposal"]) if state["proposal"] else None
    if waiting is not None and waiting.status == "pending":
        if YES.match(text):
            state["proposal"] = None
            r = approve(db, waiting, conversation=conversation)
            return _reply(r["reply"], "executed", proposal=r["proposal"], can_undo=bool(state["audits"]))
        if NO.match(text):
            reject(db, waiting)
            state["proposal"] = state["pending"] = None
            return _reply("Left everything as it was.", "rejected")

    u, origin = None, "rules"
    if state["pending"]:
        u = _resume(db, state["pending"], text, now)
        state["pending"] = None
        if u and waiting is not None and waiting.status == "pending":
            # Fold the answer into the waiting proposal, planning last.
            old = [(a["tool"], a["args"]) for a in json.loads(waiting.actions_json)]
            u.actions = [a for a in old if a[0] != "replan"] + u.actions + [a for a in old if a[0] == "replan"]
            waiting.status = "superseded"
            db.commit()
    if u is None:
        if EXACT.search(text) and not selected:
            r = handle_assistant_message(db, text, now)
            if r["action"] == "sleep_record":
                refresh_plan(db, {"add_event"})
            return r
        u = understand(db, text, now)

    if (u.empty or u.leftover or selected) and not u.quiz and llm.available(provider):
        try:
            got = llm.propose(db, text, now, selected, provider)
            if got["actions"] or got["question"] or (u.empty and got["reply"]):
                u = Understanding(actions=[a for a in got["actions"] if TOOLS[a[0]].risk != "read"], reads=[a for a in got["actions"] if TOOLS[a[0]].risk == "read"],
                                  questions=[Question(got["question"], {})] if got["question"] else [], notes=[got["reply"]] if got["reply"] else [])
                origin = "provider"
        except Exception as exc:  # the offline path must survive any provider problem
            log.warning("model unavailable for request understanding: %s", exc)
            u.notes.append("The language model did not respond, so I used offline understanding.")

    if u.quiz:
        q = make_quiz(db, topic=u.quiz)
        return _reply(f"Here are {len(q['questions'])} questions on {u.quiz}." if q["questions"] else q["note"], "quiz", data=q)
    if u.academic:
        r = answer_academic_question(db, u.academic, provider=provider, context_text=selected)
        return _reply(_format_academic_answer(r), "academic_answer", data=r)

    lines, data = [], []
    for name, args in u.reads:
        try:
            r = execute(db, name, args, origin)
            lines.append(r["text"])
            data.append(r["data"])
        except ValueError as exc:
            lines.append(f"{str(exc)[:1].upper()}{str(exc)[1:]}.")
    asks = [q.ask for q in u.questions]
    if u.questions:
        state["pending"] = next((q.draft for q in u.questions if q.draft), None)
    notes = list(dict.fromkeys(u.notes))

    if u.actions:
        real = [a for a in u.actions if a[0] != "replan"]
        single = len(u.actions) == 1 and TOOLS[u.actions[0][0]].risk == "low"
        if single and origin == "rules" and not u.questions and not u.leftover:
            try:
                r = execute(db, u.actions[0][0], u.actions[0][1], "assistant")
            except ValueError as exc:
                return _reply(f"I couldn't do that: {exc}.", "failed")
            state["audits"] = [r["audit_id"]] if r["audit_id"] else []
            refresh_plan(db, {u.actions[0][0]})
            return _reply(" ".join([r["text"], *notes]), u.actions[0][0], data=r["data"], can_undo=bool(real))
        p, problems = _create_proposal(db, u.actions, origin)
        if p:
            state["proposal"] = p.id
            items = json.loads(p.actions_json)
            body = ["Here's what I'd do:", *(f"{i}. {a['text']}" for i, a in enumerate(items, 1))]
            extra = [*problems, *notes, *asks]
            if u.leftover:
                extra.append("I didn't use: “" + "”, “".join(u.leftover) + "”.")
            return _reply("\n".join(lines + body + ([""] + extra if extra else []) + ["", "Say “yes” to go ahead, or answer above first." if asks else "Say “yes” to go ahead."]),
                          "proposal", proposal=serialize(p), question=asks[0] if asks else None, data=data or None)
        lines += problems
    if lines or asks or notes:
        return _reply("\n".join(lines + notes + asks), "question" if asks and not lines else "answer", data=data or None, question=asks[0] if asks else None)
    hint = "Try “report due 12 March”, “move revision to tomorrow morning”, “what's due this week” or “quiz me on bending moments”."
    return _reply(f"I didn't understand that, so I changed nothing. {hint}", "no_action")


def recent_audit(db: Session, limit: int = 50) -> list[dict]:
    return [{"id": a.id, "at": a.at, "actor": a.actor, "tool": a.tool, "result": a.result, "can_undo": bool(a.undo_json) and not a.undone, "undone": a.undone}
            for a in db.scalars(select(AuditLog).order_by(AuditLog.id.desc()).limit(limit))]
