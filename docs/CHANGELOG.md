# CHANGELOG

## 2.1.0b1

- Conversation with a language model that looks things up, remembers the last few turns and streams its answer. Set up under Connect; the key goes to the credential store.
- Show it a camera picture, a photo or your screen, one still at a time.
- Hands-free: speech recognised on the laptop, a name to wake it, interruption, spoken replies.
- Spoken brief, timers, weather, and opening things you have listed.
- Fixed: “remind me in 10 minutes”, “hello” and “open …” were not understood.

## 2.0.0b1

- iPhone app with pairing, notifications, an offline day, and Siri and Shortcuts input.
- Focus monitor: phone-app reports, on-device camera check, reminders and session analysis.
- Moodle files and deadlines, live calendars and email triage, all read-only and automatic.
- Sleep analysis that lightens the day after a short night.
- Custom trackers, reminders, automations and layout in plain words; evidence-based self-tuning with undo.

## 1.0.0b1

Fixed
- Times are stored in UTC. Lectures added in the dashboard were planned an hour out during British Summer Time.
- Finishing a study session no longer fails with a server error.
- Other websites can no longer send requests to the local API.
- Search ranks by relevance instead of document type.
- One task too long for the day no longer empties the daily plan.

Added
- Assistant that understands ordinary sentences, shows proposals and can undo.
- Two-week planner with dependencies, protected time, recovery and alternatives; repeating events; calendar files.
- Graded quizzes with misconception detection, evidence states, spaced review and unit-aware calculation.
- Watched folders, more formats, OCR, document versions, merged assessments with visible conflicts.
- Coursework projects, grades, memory, prompts, patterns, backup, restore and export.
- New interface; setup, update and diagnostic tools.

Deprecated: `/api/plans/*`, `/api/assistant/message`.

## 0.7.0
- Full Academic Brain dashboard and APIs.
- PDF/TXT/Markdown/DOCX/PPTX course-material ingestion.
- Bulk upload and recursive local module-folder importer.
- Source-priority local FTS retrieval with document/page metadata.
- Local extractive academic Q&A when no AI provider is configured.
- Optional provider-neutral chat-completions adapter.
- Provider citation-ID validation with extractive fallback.
- Prompt-injection detection and untrusted-document boundary.
- Conflicting date/percentage source warnings.
- Deterministic explicit learning-objective extraction.
- Explicit assessment deadline/weight and marking-criteria extraction.
- Coursework breakdown with optional task creation.
- Structured mistake tracking.
- Evidence-backed revision planning with optional planner tasks.
- Source-backed retrieval quizzes.
- Side-assistant academic Q&A, quizzes, weak-topic summaries, revision planning and coursework breakdown.
- Adversarial Academic Brain tests.

## 0.6.1
- Windows `tzdata` dependency for reliable `Europe/London` ZoneInfo support.
- Windows doctor timezone check.
- Improved backend/sidecar diagnostics and stale-process handling.

## 0.6.0
- Windows always-on-top Life OS sidecar.
- Global Ctrl + Alt + Space show/hide hotkey.
- Native Windows Voice Typing.
- Optional Windows speech-synthesis replies.
- Proactive desktop prompts.
- One-click background launcher and shortcut installer.

## 0.5.1
- Browser side assistant, proactive questions and voice/text commands.

## 0.5.0
- Sleep/training/meal context, planning-load heuristic and optional AdGuard focus mode.

## 0.3.0
- Versioned weekly planning, dynamic replanning, learning-attempt evidence, morning briefing and weekly review.

## 0.2.0
- Privacy-minimal computer/browser activity tracking and explicit activity labels.

## 0.1.0
- Local-first foundation, provenance, tasks/calendar/study, deterministic daily planning and local course retrieval.
