<#
Registers "ERIC weekly scorecard" on this computer (not the VM): once a week it runs tools\run_weekly_scorecard.bat, which builds the
scorecard from the team feed and delivers it to ONE address. In mail mode "file" (the default) the message is only written to
sandbox\mail and nothing is sent.

  Install (from the ERIC folder):
    powershell -ExecutionPolicy Bypass -File tools\install_weekly_task.ps1 -Feed "<feed folder>" -To "<one address>"
    (optional: -Day Friday -At 16:00)
  Remove:
    powershell -ExecutionPolicy Bypass -File tools\install_weekly_task.ps1 -Remove

The feed folder and the address are stored as user settings (ERIC_FEED_DIR, ERIC_WEEKLY_TO), not in the task or the repository.
#>
param(
    [string]$Feed,
    [string]$To,
    [string]$Day = 'Friday',
    [string]$At = '16:00',
    [switch]$Remove
)

$ErrorActionPreference = 'Stop'
$name = 'ERIC weekly scorecard'

if ($Remove) {
    Unregister-ScheduledTask -TaskName $name -Confirm:$false -ErrorAction SilentlyContinue
    Write-Host "removed '$name' (the ERIC_FEED_DIR and ERIC_WEEKLY_TO settings are kept; clear them by hand if you want)"
    exit 0
}

if ([string]::IsNullOrWhiteSpace($Feed)) { Write-Host 'ERROR: give -Feed "<feed folder>"'; exit 1 }
if ($To -notmatch '^[^@\s,;]+@[^@\s,;]+\.[^@\s,;]+$') { Write-Host 'ERROR: -To must be exactly one e-mail address'; exit 1 }
if (@('Monday','Tuesday','Wednesday','Thursday','Friday','Saturday','Sunday') -notcontains $Day) { Write-Host 'ERROR: -Day must be a weekday name'; exit 1 }
if ($At -notmatch '^([01]?[0-9]|2[0-3]):[0-5][0-9]$') { Write-Host 'ERROR: -At must look like 16:00'; exit 1 }
if (-not (Test-Path -LiteralPath $Feed)) {
    Write-Host 'NOTE: the feed folder is not readable from this computer yet; the scorecard will say so until it is.'
}

$root = Split-Path -Parent $PSScriptRoot
$bat = Join-Path $PSScriptRoot 'run_weekly_scorecard.bat'
if (-not (Test-Path -LiteralPath $bat)) { Write-Host "ERROR: $bat not found"; exit 1 }

[Environment]::SetEnvironmentVariable('ERIC_FEED_DIR', $Feed, 'User')
[Environment]::SetEnvironmentVariable('ERIC_WEEKLY_TO', $To, 'User')

$action = New-ScheduledTaskAction -Execute 'cmd.exe' -Argument ('/c "{0}"' -f $bat) -WorkingDirectory $root
$trigger = New-ScheduledTaskTrigger -Weekly -DaysOfWeek $Day -At $At
$settings = New-ScheduledTaskSettingsSet -StartWhenAvailable -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries -ExecutionTimeLimit (New-TimeSpan -Minutes 10)
Register-ScheduledTask -TaskName $name -Action $action -Trigger $trigger -Settings $settings -Description 'ERIC weekly scorecard to one address' -Force | Out-Null
Write-Host "registered '$name' on $Day at $At; feed folder and address saved for this user"
