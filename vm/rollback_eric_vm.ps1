<#
Roll Eric on the VM back to the previous install. Run in Windows PowerShell on the VM, by hand, from outside C:\ERIC:

    cd C:\
    powershell -ExecutionPolicy Bypass -File <path>\rollback_eric_vm.ps1 -DryRun     # shows what it would do, changes nothing
    powershell -ExecutionPolicy Bypass -File <path>\rollback_eric_vm.ps1

What it does: stops and disables the three Eric tasks, moves the current C:\ERIC aside as C:\ERIC.failed_<time> (so nothing is
lost, including the history written since the install), moves the newest C:\ERIC.before_* folder back to C:\ERIC, and enables the
tasks again. The tasks keep their registration and the same paths, so nothing is re-registered and no password is asked.
It never touches C:\ETL_PROJECT, the ETL, the gate, the night control or any database.
#>
param(
    [string]$Target = 'C:\ERIC',
    [switch]$DryRun
)
$ErrorActionPreference = 'Stop'
function Fail([string]$Message) { Write-Host "ERROR: $Message"; exit 1 }

function Test-InsideFolder([string]$Path, [string]$Folder) {
    $p = [IO.Path]::GetFullPath($Path).TrimEnd('\', '/')
    $f = [IO.Path]::GetFullPath($Folder).TrimEnd('\', '/')
    return ($p.Equals($f, [StringComparison]::OrdinalIgnoreCase) -or
        $p.StartsWith($f + [IO.Path]::DirectorySeparatorChar, [StringComparison]::OrdinalIgnoreCase))
}
if (Test-InsideFolder (Get-Location).Path $Target) { Fail "PowerShell is inside $Target. Run: cd C:\   then start the rollback again." }
if ($PSScriptRoot -and (Test-InsideFolder $PSScriptRoot $Target)) { Fail "this script is inside $Target. Run a copy from another folder." }

$parent = Split-Path $Target -Parent
$leaf = Split-Path $Target -Leaf
$backup = Get-ChildItem -LiteralPath $parent -Directory -Filter "$leaf.before_*" | Sort-Object Name -Descending | Select-Object -First 1
if (-not $backup) { Fail "no $leaf.before_* folder was found in $parent; nothing to roll back to" }
$aside = "$Target.failed_$(Get-Date -Format yyyyMMdd_HHmmss)"
$tasks = @('ERIC VM 0810', 'ERIC VM 1210', 'ERIC VM Pulse')
Write-Host "Plan: stop and disable $($tasks -join ', ')"
Write-Host "      move $Target to $(Split-Path $aside -Leaf)"
Write-Host "      move $($backup.Name) to $leaf"
Write-Host "      enable the tasks again"
if ($DryRun) { Write-Host "Dry run: nothing was changed."; return }

foreach ($t in $tasks) {
    Stop-ScheduledTask -TaskName $t -ErrorAction SilentlyContinue
    Disable-ScheduledTask -TaskName $t | Out-Null
}
Rename-Item -LiteralPath $Target -NewName (Split-Path $aside -Leaf)
Rename-Item -LiteralPath $backup.FullName -NewName $leaf
foreach ($t in $tasks) { Enable-ScheduledTask -TaskName $t | Out-Null }
Write-Host "Rolled back. The install that was removed is kept as $(Split-Path $aside -Leaf)."
Write-Host "Check: Get-ScheduledTask 'ERIC VM*' | Get-ScheduledTaskInfo, then wait for the next Pulse run."
