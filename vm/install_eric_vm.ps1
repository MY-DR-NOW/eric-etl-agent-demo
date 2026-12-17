<#
Install Eric on the VM in dry-run (mail mode "file": nothing is sent). Run in Windows PowerShell on the VM, by hand:

    powershell -ExecutionPolicy Bypass -File install_eric_vm.ps1 -Zip <path to eric_vm_YYYYMMDD.zip> -Sha256 <hash from the build>

What it does, in order, and it stops at the first failure:
  0. Pre-flight: refuses to run if PowerShell is inside -Target (the 12/10 failure: the folder cannot be renamed while it is in use),
     if the zip or this script is inside -Target, if the zip is missing, or if Python is not found. -PreflightOnly stops here.
  1. Checks the zip's SHA-256 against -Sha256.
  2. Unpacks to -Target (default C:\ERIC) and checks every file against MANIFEST.sha256.
  3. Runs the test suite with -Python (default python). Any failure stops the install. Then a smoke test: two drills in the
     sandbox (never the real Pulse folder) and the kill switch status. Any failure stops the install.
  4. Registers two tasks, "ERIC VM 0810" and "ERIC VM 1210", running tools\run_eric_vm.bat as -User (default LIVN\svc-vbmtasks),
     and "ERIC VM Pulse", running tools\run_eric_pulse.bat every 5 minutes (the ETL Pulse).
     Windows asks for that account's password; this script never stores or prints it.
It never touches C:\ETL_PROJECT, the ETL, the gate, the night control or any database.
Rollback: vm\rollback_eric_vm.ps1 (puts the newest C:\ERIC.before_* folder back; the tasks keep their registration).
Old backups: vm\prune_eric_backups.ps1 lists them and deletes only with -Delete.
#>
param(
    [Parameter(Mandatory = $true)][string]$Zip,
    [Parameter(Mandatory = $true)][string]$Sha256,
    [string]$Target = 'C:\ERIC',
    [string]$Python = 'python',
    [string]$User = 'LIVN\svc-vbmtasks',
    [switch]$SkipTasks,
    [switch]$PreflightOnly
)
$ErrorActionPreference = 'Stop'
function Fail([string]$Message) { Write-Host "ERROR: $Message"; exit 1 }

function Test-InsideFolder([string]$Path, [string]$Folder) {
    $p = [IO.Path]::GetFullPath($Path).TrimEnd('\', '/')
    $f = [IO.Path]::GetFullPath($Folder).TrimEnd('\', '/')
    return ($p.Equals($f, [StringComparison]::OrdinalIgnoreCase) -or
        $p.StartsWith($f + [IO.Path]::DirectorySeparatorChar, [StringComparison]::OrdinalIgnoreCase))
}
if (Test-InsideFolder (Get-Location).Path $Target) { Fail "PowerShell is inside $Target. Run: cd C:\   then start the installer again." }
if (Test-InsideFolder $Zip $Target) { Fail "the zip is inside $Target. Move it to another folder first." }
if ($PSScriptRoot -and (Test-InsideFolder $PSScriptRoot $Target)) { Fail "this script is inside $Target. Run a copy from another folder." }
if (-not (Test-Path -LiteralPath $Zip)) { Fail "the zip was not found: $Zip" }
if (-not (Get-Command $Python -ErrorAction SilentlyContinue)) { Fail "Python was not found: $Python" }
Write-Host "0. pre-flight OK"
if ($PreflightOnly) { return }

$got = (Get-FileHash -Algorithm SHA256 -LiteralPath $Zip).Hash.ToLower()
if ($got -ne $Sha256.ToLower()) { throw "zip hash $got does not match the expected hash" }
Write-Host "1. zip hash OK"

if (Test-Path -LiteralPath $Target) {
    $old = "$Target.before_$(Get-Date -Format yyyyMMdd_HHmmss)"
    Write-Host "   existing $Target kept as $old (its sandbox is copied back after unpacking)"
    Rename-Item -LiteralPath $Target -NewName (Split-Path $old -Leaf)
}
Expand-Archive -LiteralPath $Zip -DestinationPath $Target
if ($old -and (Test-Path -LiteralPath "$old\sandbox")) { Copy-Item -LiteralPath "$old\sandbox" -Destination $Target -Recurse }
$bad = 0
foreach ($line in Get-Content -LiteralPath "$Target\MANIFEST.sha256") {
    $hash, $rel = $line -split '  ', 2
    $file = Join-Path $Target ($rel -replace '/', '\')
    if (-not (Test-Path -LiteralPath $file) -or (Get-FileHash -Algorithm SHA256 -LiteralPath $file).Hash.ToLower() -ne $hash) {
        Write-Host "   MISMATCH $rel"; $bad++
    }
}
if ($bad) { throw "$bad file(s) do not match the manifest" }
Write-Host "2. unpacked to $Target, every file matches the manifest"

# Start-Process, not "& python 2>&1": Windows PowerShell 5.1 turns any line Python writes to stderr (unittest's normal output,
# or a harmless warning) into an error under $ErrorActionPreference = 'Stop'.
New-Item -ItemType Directory -Force -Path "$Target\sandbox\logs" | Out-Null
$out = "$Target\sandbox\logs\install_tests_out.txt"
$err = "$Target\sandbox\logs\install_tests.txt"
$p = Start-Process -FilePath $Python -ArgumentList @('-m', 'unittest', 'discover', '-s', 'tests', '-t', '.') `
    -WorkingDirectory $Target -RedirectStandardOutput $out -RedirectStandardError $err -NoNewWindow -Wait -PassThru
$code = $p.ExitCode
Get-Content -LiteralPath $err -Tail 3
if ($code -ne 0) { throw "tests failed (exit $code); nothing registered" }
Write-Host "3. tests passed"

function Invoke-Smoke([string[]]$PyArgs, [string]$Label) {
    $o = "$Target\sandbox\logs\smoke_out.txt"; $e = "$Target\sandbox\logs\smoke_err.txt"
    $q = Start-Process -FilePath $Python -ArgumentList $PyArgs -WorkingDirectory $Target `
        -RedirectStandardOutput $o -RedirectStandardError $e -NoNewWindow -Wait -PassThru
    if ($q.ExitCode -gt 1) { throw "smoke test failed: $Label (exit $($q.ExitCode)); nothing registered" }
}
Invoke-Smoke @('tools\drill.py', '--scenario', 'all_ok') 'drill all_ok'
Invoke-Smoke @('tools\drill.py', '--scenario', 'reload_certain') 'drill reload_certain'
Invoke-Smoke @('tools\kill.py', 'status') 'kill switch status'
Write-Host "3b. smoke test passed (two drills in the sandbox, kill switch readable)"

if ($SkipTasks) { Write-Host "4. tasks not registered (-SkipTasks)"; return }
$cred = Get-Credential -UserName $User -Message "Password for $User (used only by Task Scheduler)"
$settings = New-ScheduledTaskSettingsSet -ExecutionTimeLimit (New-TimeSpan -Minutes 30) -StartWhenAvailable
foreach ($run in @(@{Name = 'ERIC VM 0810'; At = '8:10am'; Check = '08:00'}, @{Name = 'ERIC VM 1210'; At = '12:10pm'; Check = '12:00'})) {
    $action = New-ScheduledTaskAction -Execute "$Target\tools\run_eric_vm.bat" -Argument ('{0} "{1}"' -f $run.Check, $Python) -WorkingDirectory $Target
    $trigger = New-ScheduledTaskTrigger -Daily -At $run.At
    Register-ScheduledTask -TaskName $run.Name -Action $action -Trigger $trigger -Settings $settings `
        -User $cred.UserName -Password $cred.GetNetworkCredential().Password -Force | Out-Null
    Write-Host "4. registered $($run.Name) daily at $($run.At) as $($cred.UserName)"
}
# ETL Pulse: every 5 minutes, all day (the rules decide what matters at each hour). A run that overlaps the next is skipped.
$pulseSettings = New-ScheduledTaskSettingsSet -ExecutionTimeLimit (New-TimeSpan -Minutes 10) -StartWhenAvailable -MultipleInstances IgnoreNew
$pulseAction = New-ScheduledTaskAction -Execute "$Target\tools\run_eric_pulse.bat" -Argument ('"{0}"' -f $Python) -WorkingDirectory $Target
$pulseTrigger = New-ScheduledTaskTrigger -Once -At (Get-Date).Date.AddMinutes(2) -RepetitionInterval (New-TimeSpan -Minutes 5) -RepetitionDuration (New-TimeSpan -Days 3650)
Register-ScheduledTask -TaskName 'ERIC VM Pulse' -Action $pulseAction -Trigger $pulseTrigger -Settings $pulseSettings `
    -User $cred.UserName -Password $cred.GetNetworkCredential().Password -Force | Out-Null
Write-Host "4. registered ERIC VM Pulse every 5 minutes as $($cred.UserName)"
# Row counts: once every evening (counts only; docs/row-counts.md). It does nothing until C:\ERIC_config\row_counts.json says
# "enabled": true. Starts 12:00, stops itself by 23:00; the time limit (11h30m) ends it by 23:30 at the latest. A run that could not run exits 2 and is
# restarted up to 3 times, 15 minutes apart; a run that finds a mismatch exits 0 from the launcher (its mail says which).
$countsSettings = New-ScheduledTaskSettingsSet -ExecutionTimeLimit (New-TimeSpan -Hours 11 -Minutes 30) -StartWhenAvailable -MultipleInstances IgnoreNew -RestartCount 3 -RestartInterval (New-TimeSpan -Minutes 15)
$countsAction = New-ScheduledTaskAction -Execute "$Target\tools\run_row_counts.bat" -Argument ('"{0}"' -f $Python) -WorkingDirectory $Target
$countsTrigger = New-ScheduledTaskTrigger -Daily -At '12:00pm'
Register-ScheduledTask -TaskName 'ERIC VM Row Counts' -Action $countsAction -Trigger $countsTrigger -Settings $countsSettings `
    -User $cred.UserName -Password $cred.GetNetworkCredential().Password -Force | Out-Null
Write-Host "4. registered ERIC VM Row Counts daily at 12:00pm as $($cred.UserName) (off until row_counts.json says enabled)"
Write-Host "Done. Mail mode is 'file' (nothing is sent) until watch\eric_mail.json is changed after go-live."
