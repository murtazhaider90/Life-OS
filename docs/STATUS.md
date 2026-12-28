# Requirement status

Statuses: **Verified** (implemented, usable, tested) · **Unverified** (implemented, not tested in realistic conditions) · **Partial** · **Not implemented** · **Blocked**. Section numbers follow the project brief. "0.7.0" is what was inherited.

| § | Requirement | 0.7.0 | Now | Evidence, and what is missing |
|---|---|---|---|---|
| 6 | Natural-language requests | exact commands only; the brief's own example did nothing | Verified | scenario I. Unusual phrasing needs a model |
| 6 | Validated tools, approval, undo | none | Verified | scenarios F, I |
| 6 | Model routing and provider independence | one provider, one use | Partial | rules → fast model → main model works with a scripted model; no real model tested |
| 6 | Works without a provider | yes | Verified | scenario G |
| 7 | Memory with provenance, validity, conflicts, correction, deletion | none | Verified | `test_memory_…`. People and organisations are plain statements, not linked records |
| 8.1 | PDF, Word, PowerPoint, Excel, CSV, HTML, code, images, scans | five formats, text only | Verified | scenario A |
| 8.1 | Folders, watching, versions, duplicates, progress, failures | folder CLI | Verified | scenarios A, J |
| 8.1 | Equations and diagrams | lost | Partial | Word equations keep characters, not structure. PDF equations are plain text; diagrams are not understood |
| 8.1 | Handwriting | none | Not implemented | Tesseract cannot do it; needs a vision model |
| 8.2 | Curriculum: modules, credits, topics, objectives, assessments, gaps | flat lists | Verified | scenario A. Prerequisites and progression rules are not modelled |
| 8.2 | Moodle | none | Partial | import downloaded folders; no direct connection |
| 8.3 | Retrieval | relevance ignored | Verified | benchmark |
| 8.3 | Embeddings | none | Unverified | implemented for any compatible endpoint, never run against a real one |
| 8.3 | Equation search, multimodal and multi-hop retrieval | none | Not implemented | |
| 8.4 | Seven tutoring modes | one | Partial | six modes; research-assisted is missing. Full quality needs a model |
| 8.4 | Citations checked against passages | ID existed | Verified | scenario B. Lexical, so paraphrase can be flagged and logic is not checked |
| 8.5 | Evidence states, uncertainty, calibration, spaced review | percentages | Verified | scenario C. Transfer and prerequisite weakness are not modelled |
| 8.6 | Quizzes: numeric, fill-in, explain; hints; adaptive; graded | repeats a sentence, ungraded | Verified | scenario C. 16 numeric templates |
| 8.6 | Multiple choice, derivations, code, diagrams, multi-stage | none | Not implemented | |
| 8.7 | Units, algebra, calculus, matrices, ODEs, checking working | none | Verified | `test_learning_loop.py`. Matrices and ODEs through the API only; no plots |
| 8.8 | Coursework: requirements, criteria, milestones, compliance | generic list | Verified | scenario E |
| 8.8 | Group projects | none | Partial | workstreams, owners, risks, decisions, parameters as project items; single user |
| 8.9 | Grades, targets, scenarios, hurdles, degree range | none | Verified | grades test. Resit rules are not modelled |
| 8.10 | Examination preparation | none | Partial | coverage prompts, weak-topic priority, spaced review. No timed mocks or past-paper analysis |
| 9 | Rolling plan, dependencies, protected time, recovery, shortfall, alternatives | per-week greedy; double-booked in summer | Verified | scenario D, property test |
| 9 | Energy, sleep, context switching in the plan | block length hint | Partial | adjusts the suggested first session only |
| 9 | Semester planning | none | Partial | milestones; the plan itself covers up to 28 days |
| 10 | Patterns with sample size and uncertainty | one music comparison | Unverified | needs weeks of real data |
| 11 | Selected text as context | none | Partial | copied or selected text; explaining it needs a model |
| 11 | Active project, screen understanding | none | Not implemented | |
| 12 | Voice in, voice out, interruption | Windows typing, basic speech | Unverified | not testable here |
| 12 | Local Whisper, streaming, cancelling a reply | none | Not implemented | |
| 13 | Proactive prompts: evidence, quiet hours, limits, dismissal | nagged for data | Verified | nudge test |
| 14 | Focus sessions and network blocking | AdGuard rules | Partial | site list, timed blocking and ending early in Settings. Not tried against a real AdGuard here. No app blocking or scheduled windows |
| 15 | Sleep, training, energy | yes | Partial | sleep, training and meals are logged in Patterns; no wearable import |
| 16 | Projects, decisions, risks, requirements | none | Verified | scenario E, browser check |
| 16 | Skills with a curriculum; literature and citation management | none | Partial | stored as project items without dedicated workflows |
| 17 | Calendar files in and out | none | Verified | exceptions to repeats are reported, not applied |
| 17 | Google, Outlook, Gmail, GitHub | none | Not implemented | need your own OAuth registrations |
| 18 | Architect agent, plugins | none | Not implemented | the tool registry is the groundwork |
| 19 | New interface, themes, palette, keyboard, phone width | one page of forms | Verified | browser check. No formal accessibility audit |
| 20 | Provenance kept distinct | yes | Partial | memory, learning, assessments; less visible for tasks |
| 21 | Security | open to other websites | Verified | `test_security.py`, SECURITY.md |
| 21 | Backup, restore, export, safe upgrade | one column check | Verified | scenario H, backup test |
| 22 | Setup, update, diagnostics | manual | Verified | CI installs, starts, uses and stops it on Windows. The update script is only syntax-checked; no signed installer |
| 22 | Raspberry Pi, remote web access | none | Not implemented | |
