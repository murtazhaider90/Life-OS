"""Rule-based understanding of ordinary sentences.

A message is split into clauses and each clause is matched to a frame (an assessment, a
commitment, something to do, a change, a difficulty, a question). It runs in about a
millisecond, costs nothing and works offline. Whatever it cannot place is returned in
`leftover`, so the caller can ask a model or say so, instead of guessing.
"""
from __future__ import annotations

import difflib
import re
from dataclasses import dataclass, field
from datetime import datetime, timedelta

from sqlalchemy import select
from sqlalchemy.orm import Session

from ..academic_models import Assessment
from ..models import CalendarEvent, CourseDocument, Task
from ..os_models import AcademicModule, ScheduleBlock
from ..services.scheduler import active_schedule
from ..timeutil import to_local
from .timeparse import DAYS, When, parse

ASSESS = r"(assignment|coursework|cw\s?\d|exam(?:ination)?|test|lab report|report|dissertation|essay|presentation|problem sheet|quiz|viva)"
ACTIVITY = r"\b(wrestling|bjj|jiu[- ]?jitsu|mma|gym|training|practice|sparring|run|football|rugby|swimming|lecture|seminar|tutorial|lab|class|meeting|appointment|dentist|doctor|gp|interview|shift|work|call|dinner|lunch|party|flight|train|birthday|gig|supervision|viva)\b"
HARD = re.compile(r"\b(?:i\s+)?(?:barely|hardly|don'?t(?: really)?|do not(?: really)?|still don'?t|can'?t|cannot|never)\s+(?:understand|get|grasp|follow|remember|know)\s+(.+)"
                  r"|\b(?:i'?m |i am )?(?:struggling|stuck|confused|lost|weak|bad|rubbish|terrible)\s+(?:with|on|at|by|about|in)\s+(.+)|\bi\s+find\s+(.+?)\s+(?:really |very |so )?(?:hard|difficult|confusing|tricky)", re.I)
IMPERATIVE = re.compile(r"^(?:please )?(?:revise|finish|write|read|study|email|call|ring|text|buy|book|submit|prepare|practi[sc]e|review|watch|fix|clean|pay|order|print|start|complete|draft|learn|research|debug)\s+\S+", re.I)
QUICK = re.compile(r"^(?:email|call|ring|text|pay|book|order|print|reply|message)\b", re.I)
NEED = re.compile(r"^(?:and |also |then |so |because |but |oh )*(?:please )?(?:(?:add|create|make)(?: a| an)?(?: new)? task(?: to|:)?|new task:?|remind me to|i(?:'ve| have)? (?:need|got|have|ought|want) to|i must|i should|i(?:'ve| have) got to|gotta|don'?t let me forget to)\s+(.+)", re.I)
MOVE = re.compile(r"^(?:please |can you |could you |then )*(?:move|push|shift|reschedule|put|postpone|do|bring)\s+(.+)", re.I)
DONE = re.compile(r"^(?:i(?:'ve| have)?\s+(?:just\s+)?(?:finished|done|completed)|(?:mark|tick off|complete)|finished|done with)\s+(.+?)(?:\s+(?:as\s+)?(?:done|complete|finished))?$", re.I)
CANCEL = re.compile(r"^(?:please |can you )*(?:cancel|delete|remove|drop|scrap)\s+(?:my |the )?(.+)", re.I)
PLAN = re.compile(r"\b(?:sort (?:it |this |that |everything |me )?out|what (?:i|do i) need to do|plan (?:my|the|this|out)|replan|re-plan|reschedule everything|make (?:me )?a (?:plan|schedule)|organi[sz]e (?:my|me|this)|(?:build|generate|update|fix|redo) (?:my |the )?(?:weekly |week |study )?(?:plan|schedule|week))\b", re.I)
MISSED = re.compile(r"\b(?:i )?(?:missed|skipped|lost (?!in\b|on\b|with\b|about\b|track\b)(?=\S)|didn'?t do|slept through|fell behind)(?:\b|(?<=\s))", re.I)
GREETING = re.compile(r"^(?:hi|hello|hey|thanks|thank you|cheers|ok|okay|please|can you(?: help)?|help me)$", re.I)


@dataclass
class Question:
    ask: str
    draft: dict  # what the answer completes


@dataclass
class Understanding:
    actions: list[tuple[str, dict]] = field(default_factory=list)
    reads: list[tuple[str, dict]] = field(default_factory=list)
    questions: list[Question] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)
    leftover: list[str] = field(default_factory=list)
    academic: str | None = None
    quiz: str | None = None
    go: str | None = None       # a workspace to show
    settled: bool = False       # fully dealt with, so there is nothing to ask a model

    @property
    def empty(self) -> bool:
        return not self.settled and not (self.actions or self.reads or self.questions or self.academic or self.quiz)


def _tokens(s: str) -> set[str]:
    stop = {"the", "my", "a", "an", "to", "on", "for", "of", "and", "work", "task", "session", "project", "in", "with", "some"}
    out = set()
    for w in re.findall(r"[a-z0-9]+", s.casefold()):
        if w not in stop:
            out.add(re.sub(r"(?:sion|sing|se|ing|ed|s)$", "", w) if len(w) > 4 else w)
    return out


def match_title(name: str, rows: list, limit: float = 0.5) -> list:
    """Best matches by shared words, then spelling. Several near-equal hits are all returned."""
    want, scored = _tokens(name), []
    for r in rows:
        have = _tokens(r.title)
        shared = len(want & have) / len(want) if want else 0
        spelt = difflib.SequenceMatcher(None, name.casefold(), r.title.casefold()).ratio()
        # Spelling alone only counts for near-identical names, never for "delete everything".
        score = max(shared, spelt if spelt >= 0.8 else 0)
        if score >= limit:
            scored.append((score + 0.01 * spelt, r))
    scored.sort(key=lambda x: -x[0])
    return [r for s, r in scored if s >= scored[0][0] - 0.05] if scored else []


def _open_tasks(db: Session) -> list[Task]:
    return list(db.scalars(select(Task).where(Task.completed.is_(False))))


def known_modules(db: Session) -> list[str]:
    names = {m for (m,) in db.execute(select(AcademicModule.name))} | {m for (m,) in db.execute(select(CourseDocument.module).distinct()) if m} \
        | {m for (m,) in db.execute(select(Assessment.module).distinct())} | {m for (m,) in db.execute(select(Task.module).distinct()) if m}
    return sorted(names)


def find_module(db: Session, words: str) -> tuple[str | None, bool]:
    """(module, already known). A new name is kept as typed rather than forced onto an existing one."""
    words = re.sub(r"\b(?:my|the|a|an|new|big|final|first|second|group|individual|next|upcoming)\b", " ", words, flags=re.I)
    words = re.sub(r"\s+", " ", words).strip(" -:")
    if not words:
        return None, False
    names = known_modules(db)
    hit = next((n for n in names if n.casefold() == words.casefold()), None) or next(
        (n for n in names if _tokens(words) and _tokens(words) <= _tokens(n)), None)
    if not hit:
        close = difflib.get_close_matches(words.casefold(), [n.casefold() for n in names if abs(len(n) - len(words)) <= 2], 1, 0.85)
        hit = next((n for n in names if close and n.casefold() == close[0]), None)
    return (hit, True) if hit else (words[:1].upper() + words[1:], False)


def clauses(text: str) -> list[str]:
    text = re.sub(r"\s+", " ", text.strip())
    parts = re.split(r"(?<=[.!?;])\s+|\s*;\s*|\s+because\s+|\s+but\s+|,\s*(?:and\s+)?(?=(?:i|can|could|please|then|also|move|add|remind|what|wrestling|"
                     r"[a-z]+ (?:tonight|tomorrow|today|on|at))\b)|\s+and\s+(?=(?:i|can|could|please|then|also|move|add|remind|plan|replan|sort|mark|cancel|delete|quiz|what)\b)", text, flags=re.I)
    return [p.strip(" ,.!") for p in parts if p and p.strip(" ,.!")]


def _clean_title(s: str) -> str:
    s = re.sub(r"^(?:and |also |then |to |a |an |the |i(?:'ve| have)(?: got)? |i(?:'ve)? got |there(?:'s| is) |my |we have |got )+", "", s.strip(), flags=re.I)
    s = re.sub(r"\b(?:priority\s*[1-5]|high priority|urgent(?:ly)?|asap|due|deadline|is|by|on|at|for)\s*$", "", s.strip(" ,.-"), flags=re.I).strip(" ,.-")
    return s[:1].upper() + s[1:]


def _priority(s: str) -> int:
    if m := re.search(r"\bpriority\s*([1-5])\b", s, re.I):
        return int(m[1])
    return 5 if re.search(r"\b(?:urgent|asap|high priority|important|critical)\b", s, re.I) else 3


BYDAY = ["MO", "TU", "WE", "TH", "FR", "SA", "SU"]


def event_action(db: Session, title: str, w: When, now: datetime) -> tuple[dict | None, str | None]:
    """(arguments, note), or (None, None) when the time is genuinely unknown."""
    note = None
    if w.start is None:
        # The last event of the same name is a better default than a guess.
        last = next((e for e in sorted(db.scalars(select(CalendarEvent)), key=lambda e: -e.id) if e.title.casefold() == title.casefold()), None)
        if last is None:
            return None, None
        a, b = to_local(last.starts_at), to_local(last.ends_at)
        w.start, w.end = a.time(), b.time()
        note = f"I used the usual time for {title}, {a:%H:%M}–{b:%H:%M}."
    start, end = w.window(now)
    if w.end is None:
        minutes = w.minutes or 60
        end = start + timedelta(minutes=minutes)
        if not w.minutes:
            note = " ".join(filter(None, [note, f"No length was given for {title}, so I assumed an hour."]))
    args = {"title": title, "starts_at": start.isoformat(), "ends_at": end.isoformat()}
    if w.repeats:
        args["recurrence"] = "FREQ=WEEKLY;BYDAY=" + ",".join(BYDAY[d] for d in w.repeats)
    return args, note


SPACE_WORDS = {"calendar": "plan", "schedule": "plan", "email": "inbox", "emails": "inbox", "mail": "inbox", "quiz": "practice", "quizzes": "practice", "documents": "library", "camera": "focus",
               "insights": "patterns", "connections": "connect", "marks": "grades"}
EVENT_WORDS = [(r"(?:finish|end|stop)\w*(?: a| my| each| every| the)? (?:study |focus |work )?session", "session_finished"), (r"wake(?: up)?", "woke_up"),
               (r"new (?:material|lecture|document|file|slides)\w*|(?:material|lecture|slides) (?:arrive|appear|come)\w*", "document_added"), (r"new deadline\w*", "deadline_added")]


_NUMBER = {"a": 1, "an": 1, "one": 1, "two": 2, "three": 3, "four": 4, "five": 5, "ten": 10, "fifteen": 15, "twenty": 20, "thirty": 30, "forty": 40, "forty-five": 45, "sixty": 60, "ninety": 90, "half an": 0.5}
_SPAN = r"(\d+(?:\.\d+)?|half an|an?|one|two|three|four|five|ten|fifteen|twenty|thirty|forty-five|forty|sixty|ninety)[\s-]*(seconds?|secs?|minutes?|mins?|hours?|hrs?)"


def _seconds(m: re.Match, first: int = 1) -> float:
    n = _NUMBER.get(m[first]) if m[first] in _NUMBER else float(m[first])
    return n * (1 if m[first + 1].startswith("s") else 60 if m[first + 1].startswith("m") else 3600)


def _everyday(db: Session, u: Understanding, text: str, low: str, now: datetime) -> bool:
    """The things people say out loud to an assistant."""
    from ..services import world
    from ..services.adapt import SPACES

    low = re.sub(r"^(?:please|can you|could you|would you)\s+", "", low)
    if re.fullmatch(r"(?:good (?:morning|afternoon|evening)|(?:give me |what'?s )?(?:my |the |a |today'?s )?(?:morning |daily )?(?:brief|briefing|status report|rundown)|brief me|what'?s my day(?: look(?:ing)? like)?|how'?s my day(?: looking)?|catch me up|status report)(?: today| please)?", low):
        u.reads.append(("brief", {}))
        return True
    if re.fullmatch(r"(?:hello|hi|hey|yo|hiya)(?: there)?", low):
        u.notes.append("Hello. What do you need?")
        u.settled = True
        return True
    if re.fullmatch(r"(?:what(?:'s| is) the )?time(?: is it)?|what time is it(?: now)?", low):
        u.notes.append(f"It's {now:%H:%M}.")
        u.settled = True
        return True
    if re.fullmatch(r"(?:what(?:'s| is) )?(?:the |today'?s )?date(?: today)?|what day is it(?: today)?", low):
        u.notes.append(f"It's {now:%A} {now.day} {now:%B}.")
        u.settled = True
        return True
    if m := re.match(r"(?:what(?:'s| is|'ll| will)? (?:the )?weather|how(?:'s| is) the weather|(?:the )?weather|will it rain|is it (?:going to rain|raining|cold)|do i need (?:a|an) (?:coat|umbrella|jacket))\b(.*)", low):
        place = re.search(r"\b(?:in|for|at) (?!the\b|two\b|a\b)([a-z][a-z '\-]+?)(?: (?:today|tomorrow|now|like|right now))?$", m[1])
        u.reads.append(("weather", {"days_ahead": 1 if "tomorrow" in low else 0, **({"place": place[1].title()} if place else {})}))
        return True
    if m := re.fullmatch(r"(?:my (?:city|town|home town|location) is|i live in|i'?m based in) ([a-z][a-z '\-]{1,60})", low):
        if m[1].split()[0] not in {"a", "an", "the", "my", "bed", "class", "need", "trouble", "second", "third", "first"}:
            u.actions.append(("set_home_place", {"place": m[1].title()}))
            return True
    # "set a 10 minute timer", "timer for 5 minutes", "remind me in 20 minutes to check the oven"
    m = re.fullmatch(rf"(?:set |start )?(?:a |an )?(?:timer|alarm) (?:for|of) {_SPAN}(?: (?:for|to|called) (.+))?", low)
    t = None if m else re.fullmatch(rf"(?:set |start )(?:a |an |me a )?{_SPAN} (?:timer|alarm)(?: (?:for|to|called) (.+))?", low)
    r = None if m or t else re.fullmatch(rf"remind me in {_SPAN}(?: (?:to|that|about) (.+))?|remind me (?:to|that|about) (.+) in {_SPAN}", low)
    if m or t or r:
        got = m or t or r
        back = r is not None and r[1] is None
        secs = _seconds(got, 5) if back else _seconds(got)
        what = got[4] if back else got[3]
        if 0 < secs <= 7 * 86400:
            body = (what[:1].upper() + what[1:]) if what else "Time's up"
            u.actions.append(("create_automation", {"name": (body if what else "Timer")[:160], "trigger": {"type": "once", "when": (now + timedelta(seconds=secs)).isoformat()}, "action": {"type": "notify", "text": body[:300]}}))
            return True
    if m := re.fullmatch(r"(?:open|launch|go to|take me to|bring up|pull up)(?: up)?\s+(?:the |my )?(.+?)(?: (?:page|tab|workspace|app))?", low):
        space = SPACE_WORDS.get(m[1], m[1])
        if world.find_shortcut(db, m[1]):
            u.actions.append(("open_shortcut", {"name": m[1]}))
        elif space in SPACES:
            u.go, u.settled = space, True
            u.notes.append(f"Here's {space.title()}.")
        else:
            u.actions.append(("open_shortcut", {"name": m[1]}))
        return True
    return False


def _customise(db: Session, u: Understanding, text: str, low: str, now: datetime) -> bool:
    """Requests that change Life OS itself: trackers, reminders, automations and layout."""
    from ..platform_models import Automation, Tracker
    from ..services.adapt import SPACES

    if re.match(r"(?:what'?s|anything|check|read|show)(?: me)?(?: is)?(?: new)?(?: in)? (?:my |the )?(?:inbox|e?mails?)\b", low):
        u.reads.append(("read_inbox", {}))
        return True
    if m := re.match(r"(?:start )?(?:track|tracking|keep track of)\s+(?:my |how (?:much|many) )?(.+?)(?:\s+(?:in|as)\s+([a-z%/]{1,12}))?(?:\s+(?:every day|daily|each day))?$", low):
        name = re.sub(r"\s+(?:i (?:do|have|drink|read|take))$", "", m[1])
        yes = bool(re.search(r"\b(?:whether|if i|did i)\b", name))
        name = re.sub(r"^(?:whether|if)\s+i\s+|^did i\s+", "", name)
        total = bool(re.search(r"\b(?:water|steps|pages|coffee|reps|spending|money|problems|questions)\b", name))
        u.actions.append(("create_tracker", {"name": name[:80], "unit": m[2], "kind": "yesno" if yes else "number", "combine": "sum" if total else "last"}))
        return True
    for t in db.scalars(select(Tracker).where(Tracker.active.is_(True))):
        n = re.escape(t.name.casefold())
        if m := re.fullmatch(rf"(?:log |add |record )?(?:my )?{n}\s*(?:is|was|:|=)?\s*(-?\d+(?:\.\d+)?)\s*[a-z%/]{{0,12}}|(?:log |add |record )?(-?\d+(?:\.\d+)?)\s*[a-z%/]{{0,12}}\s+(?:of )?{n}", low):
            u.actions.append(("log_tracker", {"name": t.name, "value": float(m[1] or m[2])}))
            return True
        if t.kind == "yesno" and re.fullmatch(rf"(?:i )?(?:did |done |log )?(?:my )?{n}(?: done| today)?", low):
            u.actions.append(("log_tracker", {"name": t.name, "value": 1}))
            return True
    if m := re.match(r"(hide|remove|show|unhide|bring back)\s+(?:the |my )?(.+?)(?:\s+(?:tab|page|section|workspace|from (?:the )?(?:menu|sidebar)))?$|(?:put|move)\s+(?:the |my )?(.+?)\s+(?:first|to the top|at the top)$", low):
        names = [SPACE_WORDS.get(x, x) for x in re.split(r"\s*(?:,|and)\s*", m[2] or m[3])]
        if all(x in SPACES for x in names):
            u.actions.append(("change_layout", {"first" if m[3] else "hide" if m[1] in {"hide", "remove"} else "show": names}))
            return True
    if m := re.match(r"(?:stop|cancel|turn off)\s+(?:the |my )?(.+?)(?:\s+(?:reminder|automation)s?)?$", low):
        rows = [a for a in db.scalars(select(Automation).where(Automation.enabled.is_(True)))]
        hits = [a for a in rows if _tokens(m[1]) and _tokens(m[1]) <= _tokens(a.name)]
        if len(hits) == 1:
            u.actions.append(("stop_automation", {"automation_id": hits[0].id}))
            return True
    # "when I finish a session, remind me to stretch"
    if m := re.match(r"(?:when(?:ever)?|every time|after|once)\s+(.+?),?\s+(?:please )?(remind me to|remind me|tell me to|tell me|add (?:a )?task(?: to)?:?)\s+(.+)$", text.strip(" ."), re.I):
        event = next((e for p, e in EVENT_WORDS if re.search(p, m[1], re.I)), None)
        if event:
            u.actions.append(("create_automation", {"name": m[3][:160], "trigger": {"type": "event", "event": event}, "action": {"type": "add_task" if "task" in m[2].lower() else "notify", "text": m[3][:300]}}))
            return True
    if m := re.match(r"(?:please )?(?:(remind) me|(add) (?:a )?task)\b", low):
        w = parse(re.sub(r"^(?:please )?(?:remind me|add (?:a )?task)\s*:?\s*", "", text, flags=re.I), now)
        body = re.sub(r"^(?:to|that|about)\s+", "", w.rest, flags=re.I).strip(" .,")
        if body and w.repeats:
            at = f"{(w.start.hour if w.start else 9):02d}:{(w.start.minute if w.start else 0):02d}"
            if not w.start:
                u.notes.append("You gave no time, so I used 09:00.")
            u.actions.append(("create_automation", {"name": body[:160], "trigger": {"type": "time", "at": at, "days": w.repeats}, "action": {"type": "notify" if m[1] else "add_task", "text": body[:300]}}))
            return True
        if body and m[1] and w.start and w.day:
            when = w.window(now)[0]
            if when > now:
                u.actions.append(("create_automation", {"name": body[:160], "trigger": {"type": "once", "when": when.isoformat()}, "action": {"type": "notify", "text": body[:300]}}))
                u.notes += w.notes
                return True
    return False


def _on_plan(db: Session, tasks: list[Task], now: datetime) -> list[Task]:
    """Of several matching tasks, those with work planned today."""
    s = active_schedule(db)
    if not s:
        return tasks
    end = now.replace(hour=23, minute=59)
    ids = {b.task_id for b in db.scalars(select(ScheduleBlock).where(ScheduleBlock.schedule_id == s.id, ScheduleBlock.status == "planned",
                                                                    ScheduleBlock.ends_at > now, ScheduleBlock.starts_at < end))}
    return [t for t in tasks if t.id in ids] or tasks


def understand(db: Session, text: str, now: datetime) -> Understanding:
    u, low = Understanding(), text.casefold().strip(" ?!.")
    today = now.date()

    if _everyday(db, u, text.strip(), low, now):
        return u
    # Whole-message questions.
    if m := re.match(r"(?:quiz|test|examine) me (?:on|about) (.+)", low):
        u.quiz = re.sub(r"\s+(?:please|now)$", "", m[1])
        return u
    if m := re.match(r"(?:what(?:'s| is)? (?:is )?due|what deadlines|(?:show|list)(?: me)? (?:my )?deadlines|any deadlines|upcoming deadlines|what do i have due|when is .* due)\b(.*)", low):
        w = parse(m[1], now)
        end = w.day if w.day and "week" not in m[1] else today + timedelta(days=(6 - today.weekday()) + (7 if "next week" in m[1] else 0)) if "week" in m[1] else today + timedelta(days=30)
        u.reads.append(("list_deadlines", {"start": today.isoformat(), "end": end.isoformat()}))
        return u
    if re.match(r"(?:what(?:'s| is) (?:on|happening|planned|my (?:plan|schedule|day))|what have i got|what am i doing (?:today|tomorrow|this|on)|what do i have (?:on|today|tomorrow|this)|"
                r"show (?:me )?(?:my )?(?:schedule|plan|calendar|week|day)|when am i free)\b", low):
        w = parse(low, now)
        end = today + timedelta(days=6 - today.weekday()) if "week" in low else (w.day or today)
        u.reads.append(("show_schedule", {"start": (w.day or today).isoformat() if "week" not in low else today.isoformat(), "end": end.isoformat()}))
        return u
    if re.search(r"\b(?:weak(?:est)? (?:topics?|areas?|spots?)|falling behind|what (?:don'?t i|do i(?: not| actually| really| genuinely)?) (?:understand|know)\b(?! about me)|what should i (?:learn|study|revise)|how am i doing)", low):
        u.reads.append(("learning_status", {}))
        u.reads.append(("list_deadlines", {"start": today.isoformat(), "end": (today + timedelta(days=14)).isoformat()}))
        return u
    if m := re.match(r"(?:what do you (?:know|remember) about|who is|who'?s|do you remember)\s+(.+)", low):
        u.reads.append(("search_memory", {"query": m[1] if m[1] not in {"me", "me?"} else "me I my prefer"}))
        return u
    if m := re.match(r"(?:calculate|compute|evaluate|convert|what(?:'s| is))\s+([-(\d][^?]*?)(?:\s+(?:in|to|into)\s+([a-zA-Z/*^0-9 ]+))?$", text.strip(" ?."), re.I):
        u.reads.append(("compute", {"op": "evaluate", "fields": {"expression": m[1], **({"unit": m[2]} if m[2] else {})}}))
        return u
    if m := re.match(r"(differentiate|integrate|simplify)\s+(.+?)(?:\s+(?:with respect to|wrt)\s+([a-z]\w*))?(?:\s+from\s+(\S+)\s+to\s+(\S+))?$", text.strip(" ?."), re.I):
        fields = {"expression": m[2]} | ({} if m[1].lower() == "simplify" else {"variable": m[3] or "x"}) | ({"lower": m[4], "upper": m[5]} if m[4] else {})
        u.reads.append(("compute", {"op": m[1].lower(), "fields": fields}))
        return u
    if m := re.match(r"solve\s+(.+=.+?)(?:\s+for\s+([a-z]\w*))?$", text.strip(" ?."), re.I):
        var = m[2] or next(iter(re.findall(r"\b[a-z]\b", m[1])), "x")
        u.reads.append(("compute", {"op": "solve", "fields": {"equations": [m[1]], "variables": [var]}}))
        return u
    if re.match(r"(?:start|begin)\b.*\b(?:session|focus|studying|working|work)\b", low):
        w = parse(re.sub(r"^(?:start|begin)\s+(?:a |an |my )?(?:focus |study |work )?(?:session)?\s*(?:on|for)?", "", low), now)
        hit = match_title(w.rest, _open_tasks(db)) if len(w.rest) > 2 else []
        u.actions.append(("start_session", {"minutes": w.minutes or 45, **({"task_id": hit[0].id} if hit else {})}))
        return u
    if re.match(r"(?:stop|end|finish)\b.*\b(?:session|studying|focus)\b", low):
        u.actions.append(("finish_session", {}))
        return u
    if m := re.match(r"(?:remember|note)(?: that)?\s+(?:i|my|me)\b\s*(.+)", text.strip(), re.I):
        body = m[1].strip(" .")
        if p := re.match(r"(?:prefer|like|love|hate|dislike)\b\s+(.+)", body, re.I):
            verb = body.split()[0].lower()
            u.actions.append(("remember", {"subject": "me", "relation": verb + ("s" if verb != "hate" else "s"), "value": p[1], "entity_type": "preference"}))
        elif p := re.match(r"(.+?)\s+(?:is|are)\s+(.+)", body, re.I):
            u.actions.append(("remember", {"subject": f"my {p[1]}", "relation": "is", "value": p[2], "entity_type": "me"}))
        else:
            u.actions.append(("remember", {"subject": "me", "relation": "stated", "value": body, "entity_type": "me"}))
        return u
    if m := re.match(r"(?:remember|note)(?: that)?\s+(.+?)\s+(is|are|works at|likes|prefers)\s+(.+)", text.strip(), re.I):
        rel = m[2].lower()
        u.actions.append(("remember", {"subject": m[1], "relation": "is" if rel == "are" else rel.replace(" ", "_"), "value": m[3].strip(" ."), "entity_type": "person" if m[1][0].isupper() else "observation"}))
        return u

    if _customise(db, u, text.strip(), low, now):
        return u
    wants_plan, modules_seen = False, []
    for c in clauses(text):
        if GREETING.match(c):
            continue
        if MISSED.search(c) and not re.search(ASSESS, c, re.I):
            wants_plan = True
            u.notes.append("I'll treat unfinished blocks as missed and find new time for them.")
            continue
        if m := HARD.search(c):
            topic = parse(next(g for g in m.groups() if g), now).rest
            topic = re.sub(r"\b(?:at all|yet|properly|really|very well|right now|and)$", "", topic, flags=re.I).strip(" .")
            module, _ = (modules_seen[-1], True) if modules_seen else (None, False)
            u.actions.append(("report_hard_topic", {"topic": topic, "module": module}))
            u.actions.append(("add_task", {"title": f"Practise {topic} without notes, then check", "minutes": 45, "priority": 4, "module": module, "topic": topic}))
            continue
        if m := CANCEL.match(c):
            w = parse(m[1], now)
            events = match_title(w.rest, list(db.scalars(select(CalendarEvent).where((CalendarEvent.ends_at >= now) | CalendarEvent.recurrence.is_not(None)))))
            tasks = match_title(w.rest, _open_tasks(db))
            hits = [("delete_event", {"event_id": e.id}, e.title) for e in events] + [("delete_task", {"task_id": t.id}, t.title) for t in tasks]
            if len(hits) == 1:
                u.actions.append(hits[0][:2])
            elif hits:
                u.questions.append(Question("Which one: " + ", ".join(f"“{h[2]}”" for h in hits[:5]) + "?", {"choose": [(h[2], h[0], h[1]) for h in hits[:5]]}))
            else:
                u.questions.append(Question(f"I can't find “{w.rest}” in your tasks or calendar. What is it called?", {}))
            continue
        if m := DONE.match(c):
            hits = match_title(re.sub(r"^(?:my|the)\s+", "", m[1]), _open_tasks(db))
            if len(hits) == 1:
                u.actions.append(("complete_task", {"task_id": hits[0].id}))
            elif hits:
                u.questions.append(Question("Which one did you finish: " + ", ".join(f"“{h.title}”" for h in hits[:5]) + "?",
                                            {"choose": [(h.title, "complete_task", {"task_id": h.id}) for h in hits[:5]]}))
            else:
                u.questions.append(Question(f"I can't find an open task called “{m[1]}”. What is it called?", {}))
            continue
        w = parse(c, now)
        if (m := MOVE.match(c)) and (w.found):
            target = parse(re.sub(r"\s+(?:to|until|till|for)\s*$", "", m[1]), now).rest
            target = re.sub(r"\s+(?:to|until|till)$|^(?:my|the)\s+", "", target).strip()
            target = re.sub(r"^(?:my|the)\s+", "", target)
            hits = match_title(target, _open_tasks(db))
            if not hits:
                events = match_title(target, list(db.scalars(select(CalendarEvent).where(CalendarEvent.ends_at >= now))))
                u.questions.append(Question(f"“{events[0].title}” is a fixed commitment. Delete it and add it at the new time?" if events else
                                            f"I can't find a task matching “{target}”. Which task should I move?", {}))
                continue
            lo, hi = w.window(now)
            for t in _on_plan(db, hits, now)[:4]:
                u.actions.append(("move_task", {"task_id": t.id, "window_start": lo.isoformat(), "window_end": hi.isoformat(), **({"minutes": w.minutes} if w.minutes else {})}))
            u.notes += w.notes
            wants_plan = True
            continue
        if PLAN.search(c) and not NEED.match(c):
            wants_plan = True
            continue
        need = NEED.match(c) or (re.match(r"(.+)", c) if IMPERATIVE.match(c) and not c.endswith("?") else None)
        a = re.search(rf"\b{ASSESS}\b", c, re.I)
        if a and (w.day or re.search(r"\bdue\b", c, re.I)) and not need and not re.search(ACTIVITY.replace("lab|", "").replace("|viva", ""), c[:a.start()], re.I):
            before = _clean_title(parse(c, now).rest)
            kind = a[1].lower()
            head = re.split(rf"\b{ASSESS}\b", before, maxsplit=1, flags=re.I)[0]
            module, known = find_module(db, head)
            weight = re.search(r"(\d{1,3}(?:\.\d+)?)\s*%", c)
            title = re.sub(r"\s*\(?\bworth\b.*$|\s*\d+\s*%.*$", "", before, flags=re.I).strip(" ,.-")
            if module is None:
                u.questions.append(Question(f"Which module is “{title}” for?", {"tool": "add_assessment", "missing": "module", "args": {"title": title, "kind": kind,
                                            "deadline": w.deadline(now).isoformat() if w.day else None}}))
                continue
            modules_seen.append(module)
            if not known:
                u.notes.append(f"“{module}” is a new module name to me; I'll use it as written.")
            args = {"title": title, "module": module, "kind": kind, "deadline": w.deadline(now).isoformat() if w.day else None}
            if weight:
                args["weight_percent"] = float(weight[1])
            if kind not in {"exam", "examination", "test", "quiz", "viva"}:
                args["work_minutes"] = w.minutes or 360
                if not w.minutes:
                    u.notes.append(f"I assumed 6 hours of work for “{title}”; tell me if you know better.")
            if not w.day:
                u.questions.append(Question(f"When is “{title}” due?", {"tool": "add_assessment", "missing": "deadline", "args": args}))
                continue
            u.actions.append(("add_assessment", args))
            u.notes += w.notes
            continue
        if need:
            body = parse(need[1], now)
            title = _clean_title(re.sub(r"\bpriority\s*[1-5]\b", "", body.rest, flags=re.I))
            hits = [t for t in match_title(title, _open_tasks(db), 0.75)]
            if hits and body.day == today and (body.period or body.start):
                lo, hi = body.window(now)
                u.actions.append(("move_task", {"task_id": hits[0].id, "window_start": lo.isoformat(), "window_end": hi.isoformat()}))
                wants_plan = True
            elif title:
                u.actions.append(("add_task", {"title": title, "minutes": body.minutes or (15 if QUICK.match(title) else 45), "priority": max(_priority(c), 4 if body.period else 1),
                                               "deadline": (body.window(now)[1] if body.period else body.deadline(now)).isoformat() if body.day else None}))
            u.notes += body.notes
            continue
        if w.found and (re.search(ACTIVITY, c, re.I) or re.match(r"(?:add|create)?\s*(?:an? )?(?:event|commitment|appointment)\b", c, re.I) or w.start or w.repeats) and not c.endswith("?"):
            title = _clean_title(re.sub(r"^(?:add|create|put|schedule|book)?\s*(?:an? )?(?:new )?(?:event|commitment)?:?\s*", "", w.rest, flags=re.I))
            title = re.sub(r"\s+(?:from|at|in)$", "", title)
            title = re.sub(r"\b(?:bjj|mma|gp)\b", lambda x: x[0].upper(), title, flags=re.I)
            if len(title) >= 2:
                args, note = event_action(db, title, w, now)
                u.notes += w.notes + ([note] if note else [])
                if args:
                    u.actions.append(("add_event", args))
                else:
                    day = "tonight" if w.period == "tonight" else "that" if not w.day else DAYS[w.day.weekday()].title() if w.day != today else "today"
                    u.questions.append(Question(f"What time is {title.lower() if title.split()[0].casefold() not in {'bjj', 'mma', 'gp'} else title} {day}, and when does it end?",
                                                {"tool": "add_event", "missing": "time", "title": title, "day": w.day.isoformat() if w.day else None, "period": w.period,
                                                 "repeats": w.repeats}))
                continue
        u.leftover.append(c)

    if wants_plan:
        u.actions.append(("replan", {}))
    if u.leftover and not u.actions and not u.questions:
        q = re.match(r"(?:please )?(?:explain|teach me|why|how|what|derive|compare|describe|define|when does|which)\b.*", low)
        if q:
            u.academic = text.strip()
            u.leftover.clear()
    return u
