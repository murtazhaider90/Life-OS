@echo off
cd /d "%~dp0.."
if not exist ".venv\Scripts\python.exe" (
  echo Run windows\Setup-Life-OS.cmd first.
  pause
  exit /b 1
)
echo Installing speech recognition that runs on this computer. This takes a few minutes.
".venv\Scripts\python.exe" -m pip install --quiet -e ".[voice]"
if errorlevel 1 goto failed
".venv\Scripts\python.exe" -m app.cli.voice
if errorlevel 1 goto failed
echo Ready. Restart Life OS, open Hands-free and press Start listening.
if not defined LIFE_OS_UNATTENDED pause
exit /b 0
:failed
echo It did not finish. Check your internet connection and try again.
if not defined LIFE_OS_UNATTENDED pause
exit /b 1
