# Security

Assumes one user on their own computer. Someone already logged in as you can read the database.

| Threat | Protection | Test |
|---|---|---|
| Another website calling the local API | Host allow-list, Origin and Sec-Fetch-Site checks; the browser extension may only post activity | `test_security.py` |
| Instructions hidden in documents | Document text is never executed; flagged passages are marked and left out of extracted answers; a model can only propose known tools | scenario F |
| Script in course material | Text nodes only, strict Content-Security-Policy, originals served sandboxed or as downloads | `test_security.py` |
| Malicious or damaged files | Decompression limit, size limit, parser errors contained per file | `test_security.py` |
| Code execution through maths | Whitelisted syntax tree, separate process, time limit; memory limit on Linux only | `test_learning_loop.py` |
| Unsafe paths | Whole drives and home folders refused; restore accepts only names in the backup folder | `test_security.py` |
| Data loss | Backup before upgrade and restore, transactional migrations, resumable imports, undo | scenarios H, J |
| Access from other devices | Local only by default; bearer token otherwise | `test_security.py` |

Known limits: detection of hidden instructions is pattern-based and will miss some, which is why approval exists. File parsers run in the main process. The database is not encrypted; use BitLocker. API keys are in `.env`, readable by your Windows account. Dependencies are bounded but not hash-pinned.
