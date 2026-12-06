# Registers the monthly BIM AI refresh in Windows Task Scheduler (current user, runs only while logged on
# so the NAS share is reachable with the user's own credentials).
#   Runs: pythonw data_pipeline\monthly_refresh.py  (vector DB rebuild + NAS backup, Revit family index)
#   When: day 1 of every month at 12:10; if the PC was off, it runs as soon as possible afterwards.
# Usage:   powershell -ExecutionPolicy Bypass -File register_monthly_refresh.ps1
# Remove:  schtasks /Delete /TN "BIM_AI\MonthlyRefresh" /F
param(
    [string]$Time = "12:10",
    [int]$Day = 1
)
$ErrorActionPreference = "Stop"
$repo = Split-Path -Parent $MyInvocation.MyCommand.Path
$script = Join-Path $repo "data_pipeline\monthly_refresh.py"
$python = (Get-Command python.exe).Source
$pythonw = Join-Path (Split-Path -Parent $python) "pythonw.exe"
if (-not (Test-Path $pythonw)) { $pythonw = $python }
$taskName = "BIM_AI\MonthlyRefresh"

$tr = '"' + $pythonw + '" "' + $script + '"'
schtasks /Create /F /TN $taskName /SC MONTHLY /D $Day /ST $Time /TR $tr /IT | Out-Host
if ($LASTEXITCODE -ne 0) { throw "schtasks failed" }

$task = Get-ScheduledTask -TaskPath "\BIM_AI\" -TaskName "MonthlyRefresh"
$task.Actions[0].WorkingDirectory = $repo
$task.Settings.StartWhenAvailable = $true
$task.Settings.ExecutionTimeLimit = "PT3H"
$task.Settings.DisallowStartIfOnBatteries = $false
$task.Settings.StopIfGoingOnBatteries = $false
Set-ScheduledTask -InputObject $task | Out-Null

Get-ScheduledTask -TaskPath "\BIM_AI\" -TaskName "MonthlyRefresh" | Get-ScheduledTaskInfo |
    Select-Object TaskName, NextRunTime, LastRunTime | Format-List
