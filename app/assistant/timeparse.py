"""Dates, times and durations in everyday English, relative to a given moment."""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import date, datetime, time, timedelta

DAYS = ["monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday"]
MONTHS = ["january", "february", "march", "april", "may", "june", "july", "august", "september", "october", "november", "december"]
NUMBERS = {w: i for i, w in enumerate("zero one two three four five six seven eight nine ten eleven twelve".split())} | {"a": 1, "an": 1, "couple of": 2, "a couple of": 2}
PERIODS = {"morning": (8, 12), "afternoon": (12, 17), "evening": (17, 22), "tonight": (18, 23), "night": (18, 23), "lunchtime": (12, 14)}
_NUM = r"(?:\d+(?:\.\d+)?|a couple of|couple of|" + "|".join(sorted((k for k in NUMBERS if " " not in k), key=len, reverse=True)) + ")"
_DAY = r"(mon(?:day)?|tue(?:s|sday)?|wed(?:s|nesday)?|thu(?:r|rs|rsday)?|fri(?:day)?|sat(?:urday)?|sun(?:day)?)"
_MONTH = r"(jan(?:uary)?|feb(?:ruary)?|mar(?:ch)?|apr(?:il)?|may|june?|july?|aug(?:ust)?|sep(?:t|tember)?|oct(?:ober)?|nov(?:ember)?|dec(?:ember)?)"
_CLOCK = r"(\d{1,2})(?:[:.](\d{2}))?\s*(am|pm)?"


@dataclass
class When:
    day: date | None = None
    start: time | None = None
    end: time | None = None
    period: str | None = None
    minutes: int | None = None
    repeats: list[int] = field(default_factory=list)  # weekdays
    notes: list[str] = field(default_factory=list)
    rest: str = ""  # the text with time words removed

    @property
    def found(self) -> bool:
        return bool(self.day or self.start or self.period or self.repeats)

    def window(self, now: datetime) -> tuple[datetime, datetime]:
        day, tz = self.day or now.date(), now.tzinfo
        if self.start:
            a = datetime.combine(day, self.start, tzinfo=tz)
            return a, datetime.combine(day, self.end, tzinfo=tz) if self.end else a + timedelta(minutes=self.minutes or 60)
        lo, hi = PERIODS[self.period] if self.period else (0, 24)
        a = datetime.combine(day, time(lo), tzinfo=tz)
        return a, a.replace(hour=hi) if hi < 24 else datetime.combine(day + timedelta(days=1), time(0), tzinfo=tz)

    def deadline(self, now: datetime) -> datetime | None:
        if not self.day:
            return None
        hour = self.start or (time(PERIODS[self.period][1]) if self.period else time(17))
        return datetime.combine(self.day, hour, tzinfo=now.tzinfo)


def number(token: str) -> float:
    token = token.lower().strip()
    return float(NUMBERS[token]) if token in NUMBERS else float(token)


def _clock(h: str, m: str | None, half: str | None) -> time | None:
    hour, minute = int(h), int(m or 0)
    if minute > 59 or hour > 23 or (half and not 1 <= hour <= 12):
        return None
    if half:
        hour = hour % 12 + (12 if half.lower() == "pm" else 0)
    return time(hour, minute)


def parse(text: str, now: datetime) -> When:
    w, s = When(), " " + text + " "

    def take(pattern: str):
        nonlocal s
        m = re.search(pattern, s, re.I)
        if m:
            s = s[:m.start()] + " " + s[m.end():]
        return m

    if m := take(r"\b(?:for|takes?|about|around|roughly)?\s*(?:about |around |roughly )?half an hour\b"):
        w.minutes = 30
    elif m := take(rf"\b(?:for|takes?|taking|about|around|roughly)?\s*({_NUM})\s*(?:and a half )?(?:hours?|hrs?|h)\b(?:\s*(?:and\s*)?(\d+)\s*(?:minutes?|mins?|m)\b)?"):
        w.minutes = int(number(m.group(1)) * 60) + (30 if "and a half" in m.group(0) else 0) + int(m.group(2) or 0)
    elif m := take(rf"\b(?:for|takes?|about|around|roughly)?\s*({_NUM})\s*(?:minutes?|mins?)\b"):
        w.minutes = int(number(m.group(1)))

    today = now.date()
    if m := take(rf"\b(?:every|each)\s+((?:{_DAY})(?:\s*(?:,|and|&)\s*(?:{_DAY}))*)s?\b"):
        w.repeats = sorted({next(i for i, d in enumerate(DAYS) if d.startswith(x[:3].lower())) for x in re.findall(_DAY, m.group(1), re.I)})
    elif take(r"\b(?:every weekday|on weekdays)\b"):
        w.repeats = [0, 1, 2, 3, 4]
    elif take(r"\bevery\s?day\b|\bdaily\b"):
        w.repeats = list(range(7))
    if w.repeats:
        w.day = min(today + timedelta(days=(d - today.weekday()) % 7) for d in w.repeats)
    elif m := take(r"\b(?:on |by |due )?(\d{4})-(\d{2})-(\d{2})\b"):
        w.day = _date(int(m[1]), int(m[2]), int(m[3]), w)
    elif m := take(rf"\b(?:on |by )?(?:{_DAY}\s+)?(?:the\s+)?(\d{{1,2}})(?:st|nd|rd|th)?\s+(?:of\s+)?{_MONTH}\b(?:\s+(\d{{4}}))?"):
        w.day = _month_day(m[2], m[3], m[4], today, w)
    elif m := take(rf"\b(?:on |by )?{_MONTH}\s+(\d{{1,2}})(?:st|nd|rd|th)?\b(?:,?\s+(\d{{4}}))?"):
        w.day = _month_day(m[2], m[1], m[3], today, w)
    elif m := take(r"\b(?:on |by )?(\d{1,2})/(\d{1,2})(?:/(\d{2,4}))?\b"):  # day first, as in the UK
        year = int(m[3]) + (2000 if m[3] and len(m[3]) == 2 else 0) if m[3] else today.year
        w.day = _date(year, int(m[2]), int(m[1]), w)
        if w.day and not m[3] and w.day < today:
            w.day = w.day.replace(year=today.year + 1)
    elif take(r"\b(?:the )?day after tomorrow\b"):
        w.day = today + timedelta(days=2)
    elif take(r"\b(?:by |on )?tomorrow\b"):
        w.day = today + timedelta(days=1)
    elif take(r"\b(?:by )?tonight\b"):
        w.day, w.period = today, "tonight"
    elif take(r"\b(?:by )?today\b"):
        w.day = today
    elif take(r"\bthis (?=morning|afternoon|evening)"):
        w.day = today
    elif m := take(rf"\bin ({_NUM}) (days?|weeks?)\b"):
        w.day = today + timedelta(days=int(number(m[1])) * (7 if m[2].lower().startswith("week") else 1))
    elif m := take(rf"\b(?:on |by |due )?(next |this |coming )?{_DAY}(?:\s+(?:week|next week))?\b"):
        target = next(i for i, d in enumerate(DAYS) if d.startswith(m[2][:3].lower()))
        ahead = (target - today.weekday()) % 7 or 7
        w.day = today + timedelta(days=ahead)
        if (m[1] or "").strip().lower() == "next" or "next week" in m[0].lower():
            following = today - timedelta(days=today.weekday()) + timedelta(days=7 + target)
            if following != w.day:
                w.notes.append(f"I read “next {DAYS[target].title()}” as {following.day} {following:%B}, not {w.day.day} {w.day:%B}.")
            w.day = following
    elif take(r"\b(?:by )?(?:the )?end of (?:the |this )?week\b"):
        w.day = today + timedelta(days=(4 - today.weekday()) % 7)
    elif take(r"\b(?:by |some ?time )?next week\b"):
        w.day = today + timedelta(days=7 - today.weekday())
        w.notes.append("“next week” has no exact day, so I used Monday.")

    if m := take(r"\b(?:in the |at |this )?(morning|afternoon|evening|night|lunchtime)\b"):
        w.period = m[1].lower()
        w.day = w.day or today

    if m := take(rf"\b(?:from|between)?\s*{_CLOCK}\s*(?:-|–|to|until|till|and)\s*{_CLOCK}(?![\d/])\b"):
        a, b = _clock(m[1], m[2], m[3] or m[6]), _clock(m[4], m[5], m[6])
        if a and b and m[3] is None and m[6] and a > b:  # "11 to 1pm"
            a = _clock(m[1], m[2], "am")
        w.start, w.end = a, b
    elif m := take(rf"\b(?:at|by|from|@|before)\s+{_CLOCK}\b(?!\s*(?:%|marks?|pages?|questions?))"):
        w.start = _clock(m[1], m[2], m[3])
    elif m := take(r"\b(\d{1,2})(?:[:.](\d{2}))?\s*(am|pm)\b"):
        w.start = _clock(m[1], m[2], m[3])
    elif m := take(r"\b([01]?\d|2[0-3]):([0-5]\d)\b"):
        w.start = time(int(m[1]), int(m[2]))
    elif take(r"\b(?:at |by )?(?:noon|midday)\b"):
        w.start = time(12)
    # A bare "at 7" for an evening activity means 19:00; before 8 is almost never meant.
    explicit = bool(m and any(x and str(x).lower() in {"am", "pm"} for x in m.groups())) if m else False
    if w.start and not explicit and (w.start.hour < 8 and w.start.hour > 0 or w.period in {"tonight", "evening", "night", "afternoon"} and w.start.hour < 12):
        w.start = w.start.replace(hour=w.start.hour + 12)
        if w.end and w.end.hour < 12:
            w.end = w.end.replace(hour=w.end.hour + 12)
        w.notes.append(f"I took the time as {w.start:%H:%M}.")
    if w.start and not w.day:
        w.day = today if datetime.combine(today, w.start, tzinfo=now.tzinfo) > now else today + timedelta(days=1)
    if w.start and w.end and w.end <= w.start:
        w.end = None
        w.notes.append("The end time was not after the start, so I ignored it.")
    w.rest = re.sub(r"\s+", " ", s).strip(" ,.;-")
    return w


def _date(y, m, d, w):
    try:
        return date(y, m, d)
    except ValueError:
        w.notes.append(f"{d}/{m}/{y} is not a real date.")
        return None


def _month_day(d, month, y, today, w):
    m = next(i for i, x in enumerate(MONTHS, 1) if x.startswith(month[:3].lower()))
    out = _date(int(y or today.year), m, int(d), w)
    return out.replace(year=out.year + 1) if out and not y and out < today else out
