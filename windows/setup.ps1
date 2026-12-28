$ErrorActionPreference = "Stop"
$RepoRoot = Split-Path -Parent $PSScriptRoot
$Venv = Join-Path $RepoRoot ".venv"
$Python = Join-Path $Venv "Scripts\python.exe"
Set-Location $RepoRoot

if (-not (Test-Path $Python)) {
    $Launcher = $null
    foreach ($v in "3.13","3.12","3.11","3.14") {
        if (Get-Command py -ErrorAction SilentlyContinue) {
            & py "-$v" -c "import sys" 2>$null
            if ($LASTEXITCODE -eq 0) { $Launcher = @("py", "-$v"); break }
        }
    }
    if (-not $Launcher -and (Get-Command python -ErrorAction SilentlyContinue)) {
        & python -c "import sys; sys.exit(sys.version_info < (3, 11))"
        if ($LASTEXITCODE -eq 0) { $Launcher = @("python") }
    }
    if (-not $Launcher) { Write-Host "Python 3.11 or newer is needed. Install it from python.org, then run this again." -ForegroundColor Red; exit 1 }
    Write-Host "Creating a private Python environment..."
    $Exe = $Launcher[0]
    $Rest = @($Launcher | Select-Object -Skip 1) + @("-m", "venv", $Venv)
    & $Exe @Rest
    if ($LASTEXITCODE -ne 0) { exit 1 }
}
Write-Host "Installing Life OS (a few minutes the first time)..."
& $Python -m pip install --quiet --upgrade pip
& $Python -m pip install --quiet -e $RepoRoot
if ($LASTEXITCODE -ne 0) { Write-Host "Installation failed. Check your internet connection and try again." -ForegroundColor Red; exit 1 }
if (-not $env:LIFE_OS_UNATTENDED) { & $Python -m app.cli.setup }
& $Python -m app.cli.setup --check
$Checks = $LASTEXITCODE
& (Join-Path $PSScriptRoot "install_shortcut.ps1")
if ($Checks -ne 0) { Write-Host "Something above needs attention before Life OS will work fully." -ForegroundColor Yellow; exit 1 }
Write-Host "Ready. Open Life OS from the desktop shortcut." -ForegroundColor Green
