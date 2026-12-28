$ErrorActionPreference = "Stop"
$RepoRoot = Split-Path -Parent $PSScriptRoot
$Python = Join-Path $RepoRoot ".venv\Scripts\python.exe"
Set-Location $RepoRoot

if (git status --porcelain --untracked-files=no) { Write-Host "You have local code changes, so nothing was updated. Commit or undo them first." -ForegroundColor Yellow; exit 1 }
& (Join-Path $PSScriptRoot "stop_life_os.ps1")
$Before = (git rev-parse HEAD).Trim()
# The database also gets its own copy automatically before any schema change.
& $Python -c "from app.services import backup; from app.db import database_path; p = database_path(); print('Backup:', backup.create('before-update')) if p and p.exists() else None"
if ($LASTEXITCODE -ne 0) { Write-Host "The backup failed, so nothing was updated." -ForegroundColor Red; exit 1 }
git pull --ff-only
if ($LASTEXITCODE -ne 0) { Write-Host "Could not fetch the update. Nothing was changed." -ForegroundColor Red; exit 1 }
& $Python -m pip install --quiet -e $RepoRoot
if ($LASTEXITCODE -eq 0) { & $Python -m app.cli.setup --check }
if ($LASTEXITCODE -ne 0) {
    Write-Host "The new version did not pass its checks, so the previous one is being restored." -ForegroundColor Yellow
    # Safe: the tree was verified clean above, and no database upgrade has run yet.
    git reset --keep $Before
    & $Python -m pip install --quiet -e $RepoRoot
    exit 1
}
Write-Host "Updated. Start Life OS from the desktop shortcut." -ForegroundColor Green
