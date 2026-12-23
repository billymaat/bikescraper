# Installs the scrapers in your user folder and runs them at 6am and 6pm. Needs no administrator rights.
# Safe to run again to update: it keeps the database.
param([int]$Limit = 1000)
$ErrorActionPreference = 'Stop'
$source = Split-Path $PSScriptRoot
$folder = Join-Path $env:USERPROFILE 'BikeScraper'
$task = 'Bike price scraper'

function Test-Python($exe) {
    if (-not $exe) { return $false }
    # Without Python, Windows has a stand-in python.exe that only opens the Store, so try it out.
    try { & $exe -c 'import sys; sys.exit(sys.version_info < (3, 11))' 2>$null } catch { return $false }
    return $LASTEXITCODE -eq 0
}
function Assert-Ok($step) { if ($LASTEXITCODE -ne 0) { throw "$step failed. See the messages above." } }

$python = (Get-Command python -ErrorAction SilentlyContinue).Source
if (-not (Test-Python $python)) {
    Write-Host 'Installing Python...'
    winget install --id Python.Python.3.13 --exact --scope user --accept-package-agreements --accept-source-agreements
    $python = "$env:LOCALAPPDATA\Programs\Python\Python313\python.exe"
    if (-not (Test-Python $python)) {
        throw 'Python did not install. Get it from https://www.python.org/downloads/ and run this again.'
    }
}

# A run in progress would hold the files open.
if (Get-ScheduledTask $task -ErrorAction SilentlyContinue) { Stop-ScheduledTask $task }

Write-Host "Installing to $folder..."
New-Item $folder -ItemType Directory -Force | Out-Null
$venv = Join-Path $folder 'venv'
if (-not (Test-Path "$venv\Scripts\python.exe")) { & $python -m venv $venv; Assert-Ok 'Creating the Python environment' }
& "$venv\Scripts\python.exe" -m pip install --quiet --disable-pip-version-check --upgrade $source
Assert-Ok 'Installing the scrapers'

# Lets you type: BikeScraper\bikescraper search shimano cassette
Set-Content "$folder\bikescraper.cmd" -Encoding Ascii -Value @'
@echo off
setlocal
set PYTHONUTF8=1
cd /d "%~dp0"
venv\Scripts\bikescraper.exe %*
'@

# pythonw has no window. The database, bikes.db, goes in the working directory.
$action = New-ScheduledTaskAction -Execute "$venv\Scripts\pythonw.exe" -WorkingDirectory $folder `
    -Argument "-m bikescraper.cli scrape --limit $Limit"
$triggers = '06:00', '18:00' | ForEach-Object { New-ScheduledTaskTrigger -Daily -At $_ }
# StartWhenAvailable catches up on a run missed while the PC was off.
$settings = New-ScheduledTaskSettingsSet -StartWhenAvailable -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries
Register-ScheduledTask $task -Action $action -Trigger $triggers -Settings $settings -Force | Out-Null

Write-Host "Done. Prices will be fetched at 6am and 6pm while you are signed in."
Write-Host "To fetch some now, run: $folder\bikescraper.cmd scrape --limit 20"
