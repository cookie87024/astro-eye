# Astro eye - one-time setup on Windows (PowerShell).
# Run from the repo folder:   powershell -ExecutionPolicy Bypass -File deploy\windows\install.ps1
$ErrorActionPreference = "Stop"
$repo = (Resolve-Path "$PSScriptRoot\..\..").Path
$venv = Join-Path $env:USERPROFILE "astroeye-venv"
if (-not (Test-Path $venv)) { py -3 -m venv $venv }
& "$venv\Scripts\python.exe" -m pip install --upgrade pip
& "$venv\Scripts\python.exe" -m pip install -r "$repo\requirements.txt"
& "$venv\Scripts\python.exe" -m astroeye status
Write-Host "`nInstalled. Next (optional): run deploy\windows\register-tasks.ps1 to start at log-on."
