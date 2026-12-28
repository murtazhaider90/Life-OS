# Life OS

A private, local assistant for one student: it plans your time, knows your course material, tests what you actually understand and tracks what is due. It also watches your focus, analyses your sleep, reads Moodle, calendars and mail for you, runs on your iPhone, and reshapes itself around how you use it. It runs on your own computer and works without any AI service.

## Install on Windows

1. Install Python 3.11 or newer from python.org, and Git.
2. Double-click `windows\Setup-Life-OS.cmd`. It installs everything, asks whether to connect a language model, checks the result and adds a desktop shortcut.
3. Open **Life OS** from the desktop. The panel appears with **Ctrl + Alt + Space**; the full app is at http://127.0.0.1:8000.

`Update-Life-OS.cmd` backs up, updates, and goes back to the previous version if the new one fails its checks. `Debug-Life-OS.cmd` diagnoses problems. On Linux or WSL: `pip install -e . && uvicorn app.main:app`.

Upgrading from 0.7.0 keeps your data. A copy is saved in `data\backups` before anything changes.

## First ten minutes

- Tell the assistant what is going on: *"I have a structures assignment due next Friday, wrestling every Monday 7 to 9pm, and I barely understand bending moments. Sort it out."* It shows what it would do and waits for your yes.
- **Library → Add a folder**: point it at your university folder. Subfolders become modules. Files are read in place, never moved.
- **Practice**: type a topic for a quiz. Wrong numerical answers are matched against known misconceptions.
- **Connect**: set up Moodle, calendars, mail and your iPhone once. See [Connecting](docs/CONNECT.md).
- **Settings**: set your working hours, protected time and, for grade forecasts, your programme's own rules.

More in the [user guide](docs/USER_GUIDE.md).

## Documentation

[User guide](docs/USER_GUIDE.md) · [Connecting](docs/CONNECT.md) · [Status of every requirement](docs/STATUS.md) · [Architecture](docs/ARCHITECTURE.md) · [Decisions](docs/adr/DECISIONS.md) · [Security](docs/SECURITY.md) · [Privacy](docs/PRIVACY.md) · [Operations: backup, upgrade, rollback](docs/OPERATIONS.md) · [Tests and benchmarks](docs/EVALUATION.md) · [API](docs/API.md) · [Project state, for whoever continues](docs/PROJECT_STATE.md)
