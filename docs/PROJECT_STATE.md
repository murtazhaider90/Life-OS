# Project state

Read this first when continuing.

- Branch `develop/life-os-1.0`, from `feature/full-academic-brain`. Nothing has been merged to `main`. Pull requests 4, 5 and 6 predate this branch; their code is contained in it.
- Version 2.1.0b1, schema 5.
- What is done and what is not: [STATUS.md](STATUS.md). Why: [adr/DECISIONS.md](adr/DECISIONS.md).

## Next, in order of value

0. Try the real Moodle, a real iPhone X and a real webcam, in that order. Page parsing is in `collectors/browser_extension/moodle.js`, tested by its two exported parsers.

1. Use it for two weeks with real material and record what the assistant misreads. Add each as a case in `tests/test_acceptance.py`.
2. Try a strong online model and embeddings (CI only uses small local ones); extend `benchmarks/retrieval.py` with real questions.
3. Timed mock exams and past-paper analysis (8.10).
4. More quiz templates: one entry in `app/services/quiz.py` each, automatically checked for units.
5. Google or Outlook calendar, read-only.

## Conventions

- Aware datetimes only. `UTCDateTime` columns. Local time only when showing or reading user input.
- New columns go in `NEW_COLUMNS`; data changes need a new numbered migration.
- Attempts are recorded through `record_attempt`, changes by the assistant through `tools.execute`.
- Read the screen, not only the tests: `tests/browser_check.py` saves screenshots.
