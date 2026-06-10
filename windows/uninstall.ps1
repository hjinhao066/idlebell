# Uninstall idlebell from Windows. Keeps logs/spool dir unless -Purge is given.
#
#   powershell -ExecutionPolicy Bypass -File uninstall.ps1 [-Purge]

param([switch]$Purge)

$ErrorActionPreference = "Stop"

$taskName = "idlebell"
$dataDir = Join-Path $env:LOCALAPPDATA "idlebell"

Write-Host "==> Stopping and removing Scheduled Task"
Stop-ScheduledTask -TaskName $taskName -ErrorAction SilentlyContinue
Unregister-ScheduledTask -TaskName $taskName -Confirm:$false -ErrorAction SilentlyContinue

Get-Process pythonw -ErrorAction SilentlyContinue |
    Where-Object { $_.CommandLine -like "*idlebell_watch.py*" } |
    Stop-Process -Force -ErrorAction SilentlyContinue

if ($Purge) {
    Write-Host "==> Removing $dataDir"
    Remove-Item -Recurse -Force $dataDir -ErrorAction SilentlyContinue
} else {
    Write-Host "==> Removing app dir (keeping logs/spool)"
    Remove-Item -Recurse -Force (Join-Path $dataDir "app") -ErrorAction SilentlyContinue
}

Write-Host "idlebell uninstalled."
