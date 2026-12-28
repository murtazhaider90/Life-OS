# Decisions

**1. Rules first, model second.** Everyday planning sentences are a narrow language. Rules answer in milliseconds, offline, for free, and can be tested exactly. A model is used for what they cannot place. Cost: unusual phrasing needs a model or a rephrase.

**2. A model can only propose.** Prompt injection cannot be reliably detected, so it is contained: model output is data that must validate as a known tool call and be approved.

**3. SQLite, not a graph or vector database.** The relations needed (topic → source → mistake → assessment → task) are joins. A degree is tens of thousands of passages, which FTS5 searches in milliseconds and numpy can scan by brute force.

**4. Rank by relevance; authority breaks ties.** 0.7.0 sorted by document type first, so a handbook that shared one word outranked the lecture that answered the question. See the benchmark in EVALUATION.md.

**5. CP-SAT with a greedy start and fallback.** On ordinary weeks greedy is as good. When overloaded, the solver places about 20% more priority-weighted work. Both are checked independently before saving.

**6. Own migration runner, not Alembic.** One user, one SQLite file, additive changes. About 150 lines give a pre-upgrade backup and per-step transactions. Revisit if the schema starts needing table rebuilds.

**7. FSRS for *when*, intervals for *how well*.** Individual knowledge tracing or item response models need far more data than one student produces. Accuracy is shown as an 80% Wilson interval with older answers counting less.

**8. Misconceptions as formulas.** Each numeric template includes the formulas for typical mistakes. A match identifies the error exactly, without a model.

**9. Own expression parser.** SymPy's string parser uses `eval`. Expressions are parsed with `ast` against a whitelist and run in a separate process with a time limit.

**10. Browser modules without a build step.** React or Tauri would add Node or Rust to every install and update. The app is about 550 lines of JavaScript. Revisit if it grows past what one person can hold in mind.

**11. Host and Origin checks.** Listening on localhost does not stop other websites from sending requests to it.

**12. University rules are inputs.** Classification boundaries, year weightings and resit rules differ by programme. Nothing is shown until they are entered.
