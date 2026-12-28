# Tests and benchmarks

Measured on 28 December 2026 in a 2-core Linux container with no GPU. Your laptop will differ.

## Tests

`python -m pytest -q`: 180 tests, including the 57 from 0.7.0 unchanged except that the shared test database is now a file. CI runs them on Linux (Python 3.11, 3.14) and Windows.

| Scenario | Covered by |
|---|---|
| A onboarding · B tutoring · C adaptive learning · D disruption · E coursework · F malicious document · G model failure · H upgrade · J recovery | `tests/test_acceptance.py` |
| I desktop workflow | logic in `test_acceptance.py`; panel in `windows_panel_check.py` (CI on Windows). The global hotkey and voice are not automated |
| Schedule never overlaps | 40 random fortnights per run, both planners, `test_scheduler.py` |
| Browser flows, dark theme, phone width | `python tests/browser_check.py` against a throwaway database |

Scenario H uses a database created by running the actual 0.7.0 code.

## Retrieval

`python -m benchmarks.retrieval`: 30 questions, mostly in different words from the source, over 23 synthetic documents.

| Method | Right first | In top 3 | MRR@5 |
|---|---|---|---|
| 0.7.0 | 50% | 77% | 0.65 |
| BM25 with phrases | 73% | 87% | 0.81 |
| 1.0, plus engineering synonyms | 83% | 93% | 0.89 |

The corpus is small and written by the same author as the synonym list, so this compares methods; it does not predict accuracy on your notes. It still fails on "my simulation blows up when dt is big". Embeddings should help there but **have not been measured**: no model was available in this environment.

With 20,060 passages (`--scale`) (mostly unrelated filler), search took 2 ms at the median and 46 ms at worst. Building that library took 139 s.

## Planning

`python -m benchmarks.planning`: 12 random fortnights each, priority-weighted hours placed.

| Load | Greedy | Solver | Solver better / worse | Median time |
|---|---|---|---|---|
| Normal | 3550 | 3550 | 0 / 0 | 0.5 s |
| Overloaded | 6167 | 7425 (+20%) | 11 / 1 | 1.6 s |

## Not measured

Answer quality with any real language model, OCR accuracy, camera accuracy with a real phone, whether the learning states predict exam results, and whether any of this improves how you work. Those need your real material and time.
