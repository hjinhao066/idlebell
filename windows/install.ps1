# Install idlebell on Windows: copy the daemon to %LOCALAPPDATA%\idlebell\app,
# install Python dependencies, and register a logon Scheduled Task that keeps
# it running in the background (pythonw.exe, no console window).
#
# Run from the repo's windows\ directory:
#   powershell -ExecutionPolicy Bypass -File install.ps1

$ErrorActionPreference = "Stop"

$taskName = "idlebell"
$appDir = Join-Path $env:LOCALAPPDATA "idlebell\app"
$spoolDir = Join-Path $env:LOCALAPPDATA "idlebell\agentdeck"
$srcDir = $PSScriptRoot

Write-Host "==> Checking Python"
$python = Get-Command python -ErrorAction SilentlyContinue
$pythonw = Get-Command pythonw -ErrorAction SilentlyContinue
if (-not $python -or -not $pythonw) {
    Write-Error "Python not found on PATH. Install Python 3.10+ from python.org (check 'Add to PATH')."
}

Write-Host "==> Installing dependencies"
& $python.Source -m pip install --user -r (Join-Path $srcDir "requirements.txt")

Write-Host "==> Copying daemon to $appDir"
New-Item -ItemType Directory -Force -Path $appDir | Out-Null
New-Item -ItemType Directory -Force -Path $spoolDir | Out-Null
Copy-Item (Join-Path $srcDir "idlebell_watch.py") $appDir -Force

Write-Host "==> Registering Scheduled Task '$taskName' (runs at logon)"
$action = New-ScheduledTaskAction -Execute $pythonw.Source `
    -Argument ('"' + (Join-Path $appDir "idlebell_watch.py") + '"')
$trigger = New-ScheduledTaskTrigger -AtLogOn -User $env:USERNAME
$settings = New-ScheduledTaskSettingsSet `
    -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries `
    -ExecutionTimeLimit (New-TimeSpan -Seconds 0) `
    -RestartCount 3 -RestartInterval (New-TimeSpan -Minutes 1)
Unregister-ScheduledTask -TaskName $taskName -Confirm:$false -ErrorAction SilentlyContinue
Register-ScheduledTask -TaskName $taskName -Action $action -Trigger $trigger `
    -Settings $settings | Out-Null

Write-Host "==> Starting"
Start-ScheduledTask -TaskName $taskName

Write-Host ""
Write-Host "idlebell installed and running."
Write-Host "  Logs:    $env:LOCALAPPDATA\idlebell\watch.log"
Write-Host "  Restart: Stop-ScheduledTask idlebell; Start-ScheduledTask idlebell"
