# Architecture

One Python process, one SQLite file, one browser app without a build step, and a small Windows panel that uses the same API.

```
browser app ─┐                    ┌ understand.py  rules: text → proposed tool calls
desktop panel├─ /api/assistant ─ agent.py ─┤
             │                    └ llm.py         optional model: text → proposed tool calls
             │                         │
             │                    tools.py   typed arguments → services → audit log with undo
             ├─ /api/... ───────── services/ ──── SQLite (WAL) + FTS5
             └ background worker: imports, embeddings · every 5 min: folders, prompts, pruning, daily backup
```

## A request, step by step

1. **Understand.** Rules split the message into clauses and match each to a frame. If something is left over and a model is configured, the model proposes instead.
2. **Validate.** Every tool call is checked against a Pydantic schema, whoever proposed it. Unknown tools and extra arguments are rejected.
3. **Approve.** One low-risk addition from the rules runs at once. Several actions, any edit, move or deletion, and *everything* a model proposes that writes, become a proposal that expires after 12 hours.
4. **Execute, record, undo.** Each change is logged with what is needed to reverse it.

Conversation state is only the unanswered question and the last change, in memory, for 30 minutes. Transcripts are not stored.

## Where things live

| Area | Code |
|---|---|
| Time: aware in Python, UTC in SQLite | `app/timeutil.py` |
| Schema upgrades, backup before change | `app/migrations.py` |
| Scheduling | `app/services/scheduler.py`, `calendar.py` |
| Evidence, states, spaced review | `app/services/learning.py`, `quiz.py` |
| Safe maths | `app/services/mathexpr.py`, `app/compute_worker.py` |
| Import and search | `documents.py`, `course_ingestion.py`, `rag.py`, `embeddings.py` |
| Answers and citation checks | `academic.py`, `grounding.py` |
| Coursework, grades, memory, prompts, patterns | `coursework.py`, `grades.py`, `memory.py`, `nudges.py`, `insights.py` |
| Interface | `app/static/` (`ui.js` helpers, `views/` one file per workspace) |

## Adding a capability

Write a function in `services/`, then register it in `app/assistant/tools.py` with a schema, a risk level and a description. It is then available to the rules, the model, approval, the audit log and undo. This registry is the extension point; there is no third-party plugin loading.

## Kept from 0.7.0

The daily and weekly planners and `/api/plans/*` still work for existing clients but are deprecated; the app uses `/api/schedule`. Their timezone and starvation bugs are fixed.
