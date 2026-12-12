<#
.SYNOPSIS
    Defensive quarantine / removal helper for the "Lucifer v2.89" sample folder.

.DESCRIPTION
    Read the file set, record SHA-256 hashes into a manifest, then either:

      * QUARANTINE (default): move the files into an isolated folder and apply a
        Deny-Execute ACL so nothing in it can be launched accidentally, or
      * PURGE (-Purge): permanently delete the files, or
      * RESTORE (-Restore): put quarantined files back using the manifest.

    The script never executes the sample. All actions are logged and reversible
    unless -Purge is used.

.PARAMETER Path
    Folder (or single file) to act on.
    Default: C:\Users\Than\Documents\Lucifer v2.89\Lucifer v2.89

.PARAMETER QuarantineRoot
    Root folder used to store quarantined items and manifests.
    Default: %LOCALAPPDATA%\aokihub\quarantine

.PARAMETER Purge
    Permanently delete instead of quarantining.

.PARAMETER Restore
    Restore the most recent quarantine set recorded in QuarantineRoot.

.PARAMETER Force
    Do not prompt for confirmation.

.PARAMETER WhatIf
    Show what would happen without changing anything.

.EXAMPLE
    powershell -ExecutionPolicy Bypass -File .\quarantine-lucifer.ps1 -WhatIf

.EXAMPLE
    powershell -ExecutionPolicy Bypass -File .\quarantine-lucifer.ps1 -Force

.EXAMPLE
    powershell -ExecutionPolicy Bypass -File .\quarantine-lucifer.ps1 -Restore -Force

.NOTES
    Defensive tooling only. No part of this script runs the sample.
#>

[CmdletBinding()]
param(
    [string]$Path = 'C:\Users\Than\Documents\Lucifer v2.89\Lucifer v2.89',

    [string]$QuarantineRoot = (Join-Path $env:LOCALAPPDATA 'aokihub\quarantine'),

    [switch]$Purge,
    [switch]$Restore,
    [switch]$Force,
    [switch]$WhatIf
)

$ErrorActionPreference = 'Stop'

function Write-Log   { param([string]$m) Write-Host ("[aokihub] " + $m) -ForegroundColor Cyan }
function Write-Ok    { param([string]$m) Write-Host ("[ ok ] "    + $m) -ForegroundColor Green }
function Write-Warn2 { param([string]$m) Write-Host ("[warn] "    + $m) -ForegroundColor Yellow }

function Get-Sha256 {
    param([string]$File)
    return (Get-FileHash -LiteralPath $File -Algorithm SHA256).Hash
}

function Set-DenyExecute {
    param([string]$Target)
    try {
        # Deny execute for Everyone (S-1-1-0), inherited to contents.
        icacls "$Target" /deny '*S-1-1-0:(OI)(CI)(X)' | Out-Null
        Write-Log "Applied Deny-Execute ACL to: $Target"
    }
    catch {
        Write-Warn2 "Could not apply ACL to $Target : $($_.Exception.Message)"
    }
}

function Remove-DenyExecute {
    param([string]$Target)
    try {
        icacls "$Target" /remove:d '*S-1-1-0' | Out-Null
    } catch { }
}

# ---------------------------------------------------------------------------
# RESTORE MODE
# ---------------------------------------------------------------------------
if ($Restore) {
    if (-not (Test-Path -LiteralPath $QuarantineRoot)) {
        throw "Quarantine root not found: $QuarantineRoot"
    }
    $manifest = Get-ChildItem -LiteralPath $QuarantineRoot -Recurse -Filter 'manifest.json' -File |
                Sort-Object LastWriteTime -Descending | Select-Object -First 1
    if (-not $manifest) { throw "No manifest.json found under $QuarantineRoot" }

    $data = Get-Content -LiteralPath $manifest.FullName -Raw | ConvertFrom-Json
    Write-Log ("Restoring {0} file(s) from {1}" -f $data.files.Count, $manifest.DirectoryName)

    if (-not $Force -and -not $WhatIf) {
        $a = Read-Host "Restore $($data.files.Count) file(s) now? [y/N]"
        if ($a -notmatch '^(y|yes)$') { Write-Warn2 'Aborted.'; return }
    }

    foreach ($f in $data.files) {
        if (-not (Test-Path -LiteralPath $f.quarantinePath)) {
            Write-Warn2 "Missing in quarantine: $($f.quarantinePath)"; continue
        }
        $destDir = Split-Path -Parent $f.originalPath
        if ($WhatIf) { Write-Log "WHATIF move back -> $($f.originalPath)"; continue }
        if (-not (Test-Path -LiteralPath $destDir)) { New-Item -ItemType Directory -Path $destDir -Force | Out-Null }
        Remove-DenyExecute ($f.quarantinePath)
        Move-Item -LiteralPath $f.quarantinePath -Destination $f.originalPath -Force
        Write-Ok "Restored $($f.originalPath)"
    }
    Write-Ok 'Restore complete.'
    return
}

# ---------------------------------------------------------------------------
# QUARANTINE / PURGE MODE
# ---------------------------------------------------------------------------
if (-not (Test-Path -LiteralPath $Path)) { throw "Path not found: $Path" }

$item = Get-Item -LiteralPath $Path
if ($item.PSIsContainer) {
    $files = Get-ChildItem -LiteralPath $Path -Recurse -File
} else {
    $files = @($item)
}

if (-not $files -or $files.Count -eq 0) { Write-Warn2 'No files found.'; return }

Write-Log ("Target : {0}" -f $item.FullName)
Write-Log ("Files  : {0}" -f $files.Count)
Write-Log ("Mode   : {0}" -f $(if ($Purge) { 'PURGE (delete)' } else { 'QUARANTINE (move + lock)' }))
Write-Host ''

# Hashes / manifest
$records = @()
foreach ($f in $files) {
    $h = $null
    try { $h = Get-Sha256 $f.FullName } catch { $h = 'HASH_ERROR' }
    $records += [pscustomobject]@{
        originalPath   = $f.FullName
        quarantinePath = ''
        sha256         = $h
        size           = $f.Length
    }
    Write-Host ("  {0}  {1}  ({2} bytes)" -f $h, $f.Name, $f.Length)
}

Write-Host ''
if (-not $Force -and -not $WhatIf) {
    $verb = if ($Purge) { 'PERMANENTLY DELETE' } else { 'quarantine' }
    $a = Read-Host "Proceed to $verb $($files.Count) file(s)? [y/N]"
    if ($a -notmatch '^(y|yes)$') { Write-Warn2 'Aborted.'; return }
}

if ($WhatIf) {
    if ($Purge) { Write-Log "WHATIF would delete $($files.Count) file(s) under $($item.FullName)" }
    else        { Write-Log "WHATIF would quarantine to $QuarantineRoot" }
    return
}

if ($Purge) {
    foreach ($f in $files) {
        Remove-Item -LiteralPath $f.FullName -Force
    }
    Write-Ok ("Deleted {0} file(s)." -f $files.Count)
    if ($item.PSIsContainer) {
        $remain = Get-ChildItem -LiteralPath $item.FullName -Recurse -File -ErrorAction SilentlyContinue
        if (-not $remain) {
            Remove-Item -LiteralPath $item.FullName -Recurse -Force -ErrorAction SilentlyContinue
            Write-Ok "Removed empty folder: $($item.FullName)"
        }
    }
    return
}

# Quarantine
$stamp  = Get-Date -Format 'yyyyMMdd_HHmmss'
$destDir = Join-Path $QuarantineRoot $stamp
New-Item -ItemType Directory -Path $destDir -Force | Out-Null

foreach ($f in $files) {
    $safeName = ($f.Name -replace '[^A-Za-z0-9._-]', '_')
    $target   = Join-Path $destDir $safeName
    $i = 1
    while (Test-Path -LiteralPath $target) {
        $target = Join-Path $destDir ("{0}.{1}{2}" -f [IO.Path]::GetFileNameWithoutExtension($safeName), $i, [IO.Path]::GetExtension($safeName))
        $i++
    }
    Move-Item -LiteralPath $f.FullName -Destination $target -Force
    ($records | Where-Object { $_.originalPath -eq $f.FullName }).quarantinePath = $target
}

$manifestObj = [pscustomobject]@{
    createdAt = (Get-Date).ToString('o')
    computer  = $env:COMPUTERNAME
    user      = $env:USERNAME
    source    = $item.FullName
    files     = $records
}
$manifestPath = Join-Path $destDir 'manifest.json'
$manifestObj | ConvertTo-Json -Depth 6 | Set-Content -LiteralPath $manifestPath -Encoding UTF8

Set-DenyExecute $destDir

Write-Host ''
Write-Ok ("Quarantined {0} file(s) to: {1}" -f $records.Count, $destDir)
Write-Log ("Manifest: {0}" -f $manifestPath)
Write-Log "To restore:  .\quarantine-lucifer.ps1 -Restore -Force"
Write-Log "To delete:   .\quarantine-lucifer.ps1 -Purge -Path '<quarantine dir>' -Force"
