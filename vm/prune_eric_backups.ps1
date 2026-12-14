<#
List the old Eric install folders (C:\ERIC.before_* and C:\ERIC.failed_*) and, only with -Delete, remove all but the newest -Keep of
each kind. Run in Windows PowerShell on the VM, by hand, from outside C:\ERIC:

    cd C:\
    powershell -ExecutionPolicy Bypass -File <path>\prune_eric_backups.ps1                  # lists only
    powershell -ExecutionPolicy Bypass -File <path>\prune_eric_backups.ps1 -Delete -Keep 1  # removes the older ones

Deleting is permanent. The default is to list and delete nothing. -Keep must be at least 1, so the newest backup is never removed.
#>
param(
    [string]$Target = 'C:\ERIC',
    [int]$Keep = 2,
    [switch]$Delete
)
$ErrorActionPreference = 'Stop'
function Fail([string]$Message) { Write-Host "ERROR: $Message"; exit 1 }
if ($Keep -lt 1) { Fail "-Keep must be at least 1" }
$here = [IO.Path]::GetFullPath((Get-Location).Path).TrimEnd('\', '/')
$tgt = [IO.Path]::GetFullPath($Target).TrimEnd('\', '/')
if ($here.Equals($tgt, [StringComparison]::OrdinalIgnoreCase) -or $here.StartsWith($tgt + [IO.Path]::DirectorySeparatorChar, [StringComparison]::OrdinalIgnoreCase)) {
    Fail "PowerShell is inside $Target. Run: cd C:\   then start this again."
}
$parent = Split-Path $Target -Parent
$leaf = Split-Path $Target -Leaf
foreach ($kind in @('before', 'failed')) {
    $all = @(Get-ChildItem -LiteralPath $parent -Directory -Filter "$leaf.${kind}_*" | Sort-Object Name -Descending)
    Write-Host "$kind folders: $($all.Count)"
    for ($i = 0; $i -lt $all.Count; $i++) {
        $old = $i -ge $Keep
        $label = if ($old) { 'older' } else { 'kept' }
        Write-Host ("  {0}  {1}" -f $label, $all[$i].Name)
        if ($old -and $Delete) { Remove-Item -LiteralPath $all[$i].FullName -Recurse -Force; Write-Host "    deleted" }
    }
}
if (-not $Delete) { Write-Host "Nothing was deleted (add -Delete to remove the folders marked older)." }
