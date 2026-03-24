[CmdletBinding()]
param(
    [string]$SettingsPath = (Join-Path $PSScriptRoot "..\config\monitor.settings.json"),
    [ValidateSet("weekly", "backfill")][string]$Mode = "weekly"
)

$ErrorActionPreference = "Stop"

$pythonExe = "C:\Users\mesterha\AppData\Local\Programs\Python\Python314\python.exe"
$scriptPath = Join-Path $PSScriptRoot "run_budapest_speed_monitor.py"

& $pythonExe $scriptPath --settings $SettingsPath --mode $Mode
exit $LASTEXITCODE
