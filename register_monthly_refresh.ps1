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

# Task Scheduler COM API (schtasks.exe /TR breaks on paths with spaces under PowerShell 5.1 quoting)
$svc = New-Object -ComObject Schedule.Service
$svc.Connect()
$root = $svc.GetFolder("\")
try { $folder = $svc.GetFolder("\BIM_AI") } catch { $folder = $root.CreateFolder("BIM_AI") }

$def = $svc.NewTask(0)
$def.RegistrationInfo.Description = "BIM AI monthly refresh: vector DB rebuild (+NAS backup) and Revit family index"
$def.Settings.StartWhenAvailable = $true
$def.Settings.ExecutionTimeLimit = "PT3H"
$def.Settings.DisallowStartIfOnBatteries = $false
$def.Settings.StopIfGoingOnBatteries = $false
$def.Principal.LogonType = 3   # interactive: only while the user is logged on

$now = Get-Date
$first = Get-Date -Year $now.Year -Month $now.Month -Day $Day -Hour ([int]$Time.Split(":")[0]) -Minute ([int]$Time.Split(":")[1]) -Second 0
if ($first -le $now) { $first = $first.AddMonths(1) }
$trigger = $def.Triggers.Create(4)   # monthly
$trigger.DaysOfMonth = [int][math]::Pow(2, $Day - 1)
$trigger.MonthsOfYear = 4095         # all 12 months
$trigger.StartBoundary = $first.ToString("yyyy-MM-ddTHH:mm:ss")

$action = $def.Actions.Create(0)
$action.Path = $pythonw
$action.Arguments = '"' + $script + '"'
$action.WorkingDirectory = $repo

$folder.RegisterTaskDefinition("MonthlyRefresh", $def, 6, $null, $null, 3) | Out-Null

Get-ScheduledTask -TaskPath "\BIM_AI\" -TaskName "MonthlyRefresh" | Get-ScheduledTaskInfo |
    Select-Object TaskName, NextRunTime | Format-List
