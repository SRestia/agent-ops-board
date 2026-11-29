# Register two Windows scheduled tasks for the current user (no admin needed):
#   agent-ops-board-collector  starts the collector + page server at logon (hidden)
#   agent-ops-board-selfcheck  runs the self-check every 20 minutes and writes the heartbeat
# Remove them with:
#   Unregister-ScheduledTask -TaskName agent-ops-board-collector -Confirm:$false
#   Unregister-ScheduledTask -TaskName agent-ops-board-selfcheck -Confirm:$false
param([string]$PythonW = "")
$ErrorActionPreference = 'Stop'
$Repo = Split-Path -Parent $PSScriptRoot
if (-not $PythonW) {
    $py = (Get-Command python -ErrorAction Stop).Source
    $PythonW = Join-Path (Split-Path -Parent $py) 'pythonw.exe'
}
$User = "$env:USERDOMAIN\$env:USERNAME"
$Principal = New-ScheduledTaskPrincipal -UserId $User -LogonType Interactive -RunLevel Limited

$BoardArgs = '-I "' + (Join-Path $Repo 'board\status_board.py') + '"'
$Board = New-ScheduledTaskAction -Execute $PythonW -Argument $BoardArgs -WorkingDirectory $Repo
$S1 = New-ScheduledTaskSettingsSet -StartWhenAvailable -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries `
    -MultipleInstances IgnoreNew -ExecutionTimeLimit (New-TimeSpan -Seconds 0)
Register-ScheduledTask -TaskName 'agent-ops-board-collector' -Action $Board -Trigger (New-ScheduledTaskTrigger -AtLogOn -User $User) `
    -Settings $S1 -Principal $Principal -Description 'Agent ops board collector and page server' | Out-Null

$CheckArgs = '-I "' + (Join-Path $Repo 'board\agent_status.py') + '" --heartbeat'
$Check = New-ScheduledTaskAction -Execute $PythonW -Argument $CheckArgs -WorkingDirectory $Repo
$Every20 = New-ScheduledTaskTrigger -Once -At (Get-Date).AddMinutes(1) -RepetitionInterval (New-TimeSpan -Minutes 20)
$S2 = New-ScheduledTaskSettingsSet -StartWhenAvailable -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries `
    -MultipleInstances IgnoreNew -ExecutionTimeLimit (New-TimeSpan -Minutes 10)
Register-ScheduledTask -TaskName 'agent-ops-board-selfcheck' -Action $Check -Trigger $Every20 `
    -Settings $S2 -Principal $Principal -Description 'Agent ops board self-check every 20 minutes' | Out-Null
# Repeat forever (the default repetition duration would end it after one day).
$t = Get-ScheduledTask -TaskName 'agent-ops-board-selfcheck'
$rep = $t.Triggers | Where-Object { $_.Repetition.Interval } | Select-Object -First 1
if ($rep -and $rep.Repetition.Duration) { $rep.Repetition.Duration = ''; Set-ScheduledTask -InputObject $t | Out-Null }
Write-Host "Registered agent-ops-board-collector (at logon) and agent-ops-board-selfcheck (every 20 minutes) for $User."
