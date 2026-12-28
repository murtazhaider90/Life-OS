"""Sleep: what was recorded, how regular it is, and what it should change today.

These are descriptions of recorded times. They are not a medical assessment.
"""
from __future__ import annotations

import math
from datetime import datetime, timedelta
from statistics import mean

from sqlalchemy import select
from sqlalchemy.orm import Session

from ..context_models import SleepRecord
from ..models import ActivityEvent, ProvenanceType
from ..timeutil import local_now, to_local, utcnow
from .prefs import Preferences, load


def record(db: Session, start: datetime, end: datetime, source: str, quality: int | None = None) -> SleepRecord | None:
    """Store one stretch. Overlapping reports of the same night are merged, not double-counted."""
    start, end = to_local(start), to_local(end)
    if not timedelta(minutes=20) <= end - start <= timedelta(hours=18):
        return None
    clash = db.scalars(select(SleepRecord).where(SleepRecord.sleep_start < end, SleepRecord.sleep_end > start)).all()
    manual = next((c for c in clash if c.source in {"manual_input", "voice_or_text_assistant"}), None)
    if manual and source not in {"manual_input", "voice_or_text_assistant"}:
        return manual  # what you typed outranks a sensor
    row = clash[0] if clash else SleepRecord(source=source, sleep_start=start, sleep_end=end)
    if clash and source.startswith("iphone"):
        start, end = min(start, row.sleep_start), max(end, row.sleep_end)
    row.sleep_start, row.sleep_end, row.source = start, end, source
    row.provenance_type = ProvenanceType.EXTERNAL_SOURCE if source.startswith("iphone") else ProvenanceType.USER_ESTIMATE
    row.quality = quality if quality is not None else row.quality
    for extra in clash[1:]:
        db.delete(extra)
    db.add(row)
    db.commit()
    return row


def nights(db: Session, days: int = 28, now: datetime | None = None) -> list[dict]:
    """One row per wake-up day. Pieces of a broken night add up; daytime naps are kept apart."""
    now = local_now(now)
    out: dict = {}
    for r in db.scalars(select(SleepRecord).where(SleepRecord.sleep_end > now - timedelta(days=days), SleepRecord.sleep_end <= now + timedelta(hours=1)).order_by(SleepRecord.sleep_start)):
        a, b = to_local(r.sleep_start), to_local(r.sleep_end)
        minutes = int((r.sleep_end - r.sleep_start).total_seconds() // 60)
        n = out.setdefault(b.date(), {"day": b.date(), "bed": None, "wake": None, "minutes": 0, "nap_minutes": 0, "quality": None, "sources": []})
        if 10 <= a.hour < 20 and minutes < 200:
            n["nap_minutes"] += minutes
        else:
            n["bed"], n["wake"] = n["bed"] or a, b
            n["minutes"] += minutes
        n["quality"] = r.quality or n["quality"]
        n["sources"].append(r.source)
    return [n for n in out.values() if n["minutes"]]


def _clock_spread(times: list[datetime]) -> tuple[float, float]:
    """Circular mean (minutes after midnight) and spread, so 23:50 and 00:10 are close."""
    angles = [(t.hour * 60 + t.minute) / 1440 * 2 * math.pi for t in times]
    c, s = mean(math.cos(a) for a in angles), mean(math.sin(a) for a in angles)
    r = min(1.0, max(1e-9, math.hypot(c, s)))
    return math.atan2(s, c) / (2 * math.pi) * 1440 % 1440, math.sqrt(-2 * math.log(r)) / (2 * math.pi) * 1440


def _hm(m: float) -> str:
    return f"{int(m // 60) % 24:02d}:{int(m % 60):02d}"


def analysis(db: Session, now: datetime | None = None) -> dict:
    prefs, rows = load(db), nights(db, 28, now)
    target = prefs.sleep_target_minutes
    out = {"target_minutes": target, "nights": rows, "n": len(rows), "findings": [], "note": "Based only on recorded nights. Missing nights are missing, not zero. Not medical advice."}
    if not rows:
        return out
    week = [r for r in rows if r["day"] > local_now(now).date() - timedelta(days=7)]
    out["average_minutes"] = round(mean(r["minutes"] for r in rows))
    out["week_average_minutes"] = round(mean(r["minutes"] for r in week)) if week else None
    out["week_shortfall_minutes"] = sum(max(0, target - r["minutes"] - r["nap_minutes"]) for r in week)
    if len(rows) >= 5:
        mids = [r["bed"] + (r["wake"] - r["bed"]) / 2 for r in rows]
        (bed, _), (wake, wake_sd), (_, mid_sd) = _clock_spread([r["bed"] for r in rows]), _clock_spread([r["wake"] for r in rows]), _clock_spread(mids)
        out |= {"usual_bed": _hm(bed), "usual_wake": _hm(wake), "irregularity_minutes": round(mid_sd)}
        if mid_sd > 60:
            out["findings"].append(f"Your sleep moves around by about {round(mid_sd)} minutes from night to night. Wake-up time varies by {round(wake_sd)}.")
        else:
            out["findings"].append(f"Your timing is steady: usually {_hm(bed)} to {_hm(wake)}.")
    free, work = [r for r in rows if r["day"].weekday() >= 5], [r for r in rows if r["day"].weekday() < 5]
    if len(free) >= 3 and len(work) >= 5:
        shift = mean(r["minutes"] for r in free) - mean(r["minutes"] for r in work)
        if shift > 60:
            out["findings"].append(f"You sleep {round(shift)} minutes longer at weekends, which often means weekdays run short.")
    if len(week) >= 4:
        if out["week_shortfall_minutes"] > 180:
            out["findings"].append(f"Over {len(week)} recorded nights this week you slept {out['week_shortfall_minutes'] // 60} h {out['week_shortfall_minutes'] % 60} min less than your {target / 60:g} h target.")
        older = [r for r in rows if r not in week]
        if len(older) >= 5 and abs(d := mean(r["minutes"] for r in week) - mean(r["minutes"] for r in older)) >= 30:
            out["findings"].append(f"This week is {abs(round(d))} minutes a night {'longer' if d > 0 else 'shorter'} than the weeks before.")
    out["today"] = today_effect(db, prefs, now)
    return out


def today_effect(db: Session, prefs: Preferences, now: datetime | None = None) -> dict | None:
    """After a clearly short night, plan less focused work today. Never plans more."""
    now = local_now(now)
    last = next((r for r in nights(db, 2, now) if r["day"] == now.date()), None)
    if not last or not prefs.adapt_to_sleep:
        return None
    ratio = (last["minutes"] + last["nap_minutes"]) / prefs.sleep_target_minutes
    if ratio >= 0.8:
        return None
    factor = 0.6 if ratio < 0.6 else 0.75
    return {"slept_minutes": last["minutes"], "factor": factor, "daily_focus_minutes": round(prefs.daily_focus_minutes * factor / 15) * 15,
            "text": f"You slept {last['minutes'] // 60} h {last['minutes'] % 60} min, so today is planned lighter."}


def guess_last_night(db: Session, now: datetime | None = None) -> dict | None:
    """The longest overnight gap in device use. A question to confirm, never stored as sleep."""
    now = local_now(now)
    if not 6 <= now.hour <= 15 or any(r["day"] == now.date() for r in nights(db, 2, now)):
        return None
    start = (now - timedelta(days=1)).replace(hour=20, minute=0, second=0, microsecond=0)
    seen = sorted((e.occurred_at, e.occurred_at + timedelta(seconds=e.duration_seconds)) for e in db.scalars(select(ActivityEvent).where(
        ActivityEvent.occurred_at >= start, ActivityEvent.occurred_at <= now)) if (e.idle_seconds or 0) < 300)
    best = max(((b[0] - a[1], a[1], b[0]) for a, b in zip(seen, seen[1:])), default=None, key=lambda x: x[0])
    if not best or not timedelta(hours=3) <= best[0] <= timedelta(hours=13):
        return None
    a, b = to_local(best[1]), to_local(best[2])

    def say(t):
        return f"{t.hour % 12 or 12}:{t.minute:02d} {'am' if t.hour < 12 else 'pm'}"
    return {"start": a, "end": b, "say": f"I slept from {say(a)} to {say(b)}"}


def bed_signal(db: Session, what: str) -> str:
    """“bedtime” and “wake” from iPhone automations become one record."""
    from ..os_models import AppSetting

    row = db.get(AppSetting, "bedtime") or AppSetting(key="bedtime", value_json="")
    if what == "bedtime":
        row.value_json = utcnow().isoformat()
        db.add(row)
        db.commit()
        return "Good night."
    if not row.value_json:
        return "Good morning."
    start = datetime.fromisoformat(row.value_json)
    row.value_json = ""
    db.add(row)
    db.commit()
    made = record(db, start, utcnow(), "iphone_schedule")
    if not made:
        return "Good morning."
    m = int((made.sleep_end - made.sleep_start).total_seconds() // 60)
    return f"Good morning. {m // 60} hours {m % 60} minutes in bed."
