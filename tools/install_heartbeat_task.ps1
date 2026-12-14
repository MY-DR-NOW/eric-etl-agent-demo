<#
Registers "ERIC heartbeat" on this computer (not the VM): every 15 minutes it runs tools\run_heartbeat.bat, which checks the age
of the published board and mails only on a stale spell or recovery (file mode by default, so nothing is sent until the mail
settings say so).

  Install (from the ERIC folder):  powershell -ExecutionPolicy Bypass -File tools\install_heartbeat_task.ps1 -Board "<path to eric_board.html>"
  Remove:                          powershell -ExecutionPolicy Bypass -File tools\install_heartbeat_task.ps1 -Remove

The board path is stored as the user setting ERIC_HEARTBEAT_BOARD, not written into the task or into the repository.
#>
param(
    [string]$Board,
    [switch]$Remove
)

$ErrorActionPreference = 'Stop'
$name = 'ERIC heartbeat'

if ($Remove) {
    Unregister-ScheduledTask -TaskName $name -Confirm:$false -ErrorAction SilentlyContinue
    Write-Host "removed '$name' (the ERIC_HEARTBEAT_BOARD setting is kept; clear it by hand if you want)"
    exit 0
}

if ([string]::IsNullOrWhiteSpace($Board)) {
    Write-Host 'ERROR: give -Board "<path to eric_board.html>"'
    exit 1
}
if (-not (Test-Path -LiteralPath $Board)) {
    Write-Host 'NOTE: the board file is not readable from this computer yet; the task will report stale until it is.'
}

$root = Split-Path -Parent $PSScriptRoot
$bat = Join-Path $PSScriptRoot 'run_heartbeat.bat'
if (-not (Test-Path -LiteralPath $bat)) {
    Write-Host "ERROR: $bat not found"
    exit 1
}

[Environment]::SetEnvironmentVariable('ERIC_HEARTBEAT_BOARD', $Board, 'User')

$action = New-ScheduledTaskAction -Execute 'cmd.exe' -Argument ('/c "{0}"' -f $bat) -WorkingDirectory $root
$start = (Get-Date).Date.AddMinutes(1)
$trigger = New-ScheduledTaskTrigger -Once -At $start -RepetitionInterval (New-TimeSpan -Minutes 15) -RepetitionDuration (New-TimeSpan -Days 3650)
$settings = New-ScheduledTaskSettingsSet -StartWhenAvailable -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries -ExecutionTimeLimit (New-TimeSpan -Minutes 5)
Register-ScheduledTask -TaskName $name -Action $action -Trigger $trigger -Settings $settings -Description 'ERIC heartbeat: checks the age of the published board from this computer' -Force | Out-Null
Write-Host "registered '$name' every 15 minutes; board setting saved for this user"
