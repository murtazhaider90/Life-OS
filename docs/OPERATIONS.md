# Operations

## Backup and restore

- One copy a day is kept automatically for 14 days in `data/backups`. **Settings → Back up now** makes one that is never pruned.
- **Settings → Restore** first saves the current state, then replaces it. Backups from a newer version are refused.
- **Export everything** gives one JSON file per table.
- Uploaded files are in `data/library`; files imported from your folders stay where they are. Copy `data/` to move to another computer.

## Upgrade

`windows\Update-Life-OS.cmd`: refuses if you have code changes, stops the app, backs up, pulls, installs, checks. If a check fails it returns to the previous version. The database is upgraded at the next start, after another automatic copy.

## Roll back

1. Stop Life OS.
2. `git checkout <previous version>` and `.venv\Scripts\python -m pip install -e .`
3. Copy the matching file from `data\backups` (`before-schema-…` or `before-update-…`) over `data\life_os.db`, and delete `life_os.db-wal` and `life_os.db-shm`.

Older code cannot read a newer database, so step 3 is required after a schema change. Anything recorded since the backup is lost, so export first.

## Diagnose

`windows\Debug-Life-OS.cmd`, or `python -m app.cli.setup --check`. Logs are in `%LOCALAPPDATA%\LifeOS`.

## Language models

The easiest way is Connect, Language model. What is chosen there takes priority over `.env`.

Run `python -m app.cli.setup`. With 16 GB of memory and no graphics card, expect a small local model to be slow for explanations; no particular model has been benchmarked on your laptop. In CI, on a processor only, a 3B model took 12 to 21 seconds to start answering and usually failed to use the tools for changes; Life OS then says that nothing was changed. A larger or online model is needed for good conversation. Any OpenAI-compatible endpoint works. Life OS keeps working if it goes down.

## Remote access or a Raspberry Pi

Not needed and off by default. To use another device: set `LIFE_OS_API_TOKEN` to a long random value and `LIFE_OS_ALLOWED_HOSTS` to the name you will use, start uvicorn on that interface, and put it behind a VPN such as WireGuard or Tailscale. The web app does not send a token, so remote use is currently for API clients only. This setup is untested.
