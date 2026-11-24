# Install a new version next to the existing one, then move the host configs to it.
#
# scripts/upgrade-local-install.ps1 replaces the files of an existing version directory (that is what
# its rollback drill covers). A version bump is a different operation: the new build lands in
# versions/<new>, the old directory stays for rollback, and the host configs must be repointed or the
# agents keep launching the previous build without telling anyone.
#
#   powershell -NoProfile -File scripts/install-new-version.ps1 -Version 1.0.0 `
#       -SourceDir artifacts\release\graph-memory-1.0.0-win-x64 -RepointHosts
#
# Dry run by default: prints every step and changes nothing.
[CmdletBinding()]
param(
    [Parameter(Mandatory = $true)][string]$Version,
    [Parameter(Mandatory = $true)][string]$SourceDir,
    [string]$DataDir = '',
    [switch]$Apply,
    [switch]$RepointHosts
)
$ErrorActionPreference = 'Stop'
$repo = Split-Path $PSScriptRoot -Parent
if (-not $DataDir) { $DataDir = Join-Path $env:LOCALAPPDATA 'GraphMemory\workspace-v1' }
$versions = Join-Path $env:LOCALAPPDATA 'GraphMemory\versions'
$target = Join-Path $versions $Version
$backup = Join-Path $env:LOCALAPPDATA ('GraphMemory\upgrade-backups\install-' + (Get-Date -Format 'yyyyMMdd-HHmmss'))
function Step([string]$text) { Write-Host "==> $text" }
function Fail([string]$text) { throw $text }

if (-not (Test-Path -LiteralPath $SourceDir)) { Fail "source build not found: $SourceDir" }
$sourceExe = Join-Path $SourceDir 'graph-memory-service.exe'
$sourceDesktop = Join-Path $SourceDir 'GraphMemory.Desktop.exe'
foreach ($file in @($sourceExe, $sourceDesktop)) {
    if (-not (Test-Path -LiteralPath $file)) { Fail ("the package is not complete: missing {0}" -f (Split-Path -Leaf $file)) }
}
if (Test-Path -LiteralPath $target) { Fail "$target already exists; use scripts\upgrade-local-install.ps1 -Apply -Version $Version for an in-place upgrade" }

Step "repo=$repo"
Step "target install=$target"
Step "source build=$SourceDir"
Step "data dir=$DataDir"
if (-not $Apply) {
    Step 'plan: export and verify a snapshot; copy the build into the new directory; stop services from the old directories; start the new service; check health and board; repoint host configs'
    Step 'dry run: nothing changed. Re-run with -Apply to do it.'
    exit 0
}

$backupExe = Join-Path $repo 'src-tauri\target\debug\graph-memory-backup.exe'
if (-not (Test-Path -LiteralPath $backupExe)) { $backupExe = Join-Path $SourceDir 'graph-memory-backup.exe' }
New-Item -ItemType Directory -Path $backup -Force | Out-Null
$snapshot = Join-Path $backup 'work-memory.gmbackup'
Step "exporting a snapshot to $snapshot"
& $backupExe export --data-dir $DataDir --output $snapshot
if ($LASTEXITCODE -ne 0) { Fail 'snapshot export failed; nothing was installed' }
& $backupExe verify $snapshot | Out-Null
if ($LASTEXITCODE -ne 0) { Fail 'snapshot verify failed; nothing was installed' }

Step 'copying the build into the new directory'
New-Item -ItemType Directory -Path $target -Force | Out-Null
Copy-Item -Path (Join-Path $SourceDir '*') -Destination $target -Recurse -Force

Step 'stopping services started from other install directories (they hold their .exe files)'
$stopped = 0
Get-CimInstance Win32_Process -Filter "Name='graph-memory-service.exe' or Name='mcp_server.exe'" | ForEach-Object {
    if ($_.ExecutablePath -and $_.ExecutablePath -like (Join-Path $versions '*') -and $_.ExecutablePath -notlike (Join-Path $target '*')) {
        Stop-Process -Id $_.ProcessId -Force -ErrorAction SilentlyContinue
        $script:stopped++
        Write-Host ("    stopped {0} ({1})" -f $_.ProcessId, (Split-Path -Leaf $_.ExecutablePath))
    }
}
Step "stopped $stopped process(es)"

Step 'starting the new service'
$log = Join-Path $backup 'service.log'
$command = '/c ""' + (Join-Path $target 'graph-memory-service.exe') + '" --data-dir "' + $DataDir + '" > "' + $log + '" 2>&1"'
Start-Process -FilePath 'cmd.exe' -ArgumentList $command -WindowStyle Hidden | Out-Null
$manifest = Join-Path $DataDir 'service.json'
$info = $null
for ($i = 0; $i -lt 120; $i++) {
    Start-Sleep -Milliseconds 250
    if (Test-Path -LiteralPath $manifest) {
        try {
            $candidate = Get-Content -LiteralPath $manifest -Raw | ConvertFrom-Json
            $health = Invoke-RestMethod -Uri "$($candidate.api_url)/api/health" -TimeoutSec 2
            if ($health.status -eq 'ok') { $info = $candidate; break }
        } catch { }
    }
}
if (-not $info) { Fail "the new service did not become ready; the old directories are untouched and the snapshot is at $snapshot" }
Step "health: ok, api=$($info.api_url) pid=$($info.pid)"

$board = Invoke-RestMethod -Uri "$($info.api_url)/api/v1/board" -Method Post -ContentType 'application/json; charset=utf-8' `
    -Body ([System.Text.Encoding]::UTF8.GetBytes('{"limit":5,"window_days":14}')) -TimeoutSec 30
if ($board.total_active -lt 1) { Fail 'the board reports no active project; not calling this a successful install' }
Step "board: total_active=$($board.total_active)"
foreach ($card in @($board.items | Select-Object -First 3)) { Write-Host ('    {0} | {1}' -f $card.project.name, $card.band) }

Step 'repointing host configs'
if ($RepointHosts) {
    & python -X utf8 (Join-Path $PSScriptRoot 'relink-host-configs.py') $Version --apply
} else {
    & python -X utf8 (Join-Path $PSScriptRoot 'relink-host-configs.py') $Version
    Write-Host '    （加 -RepointHosts 才会改写；否则 Agent 仍会启动旧构建）'
}
Write-Host ''
Write-Host "INSTALL OK: $target"
Write-Host "snapshot: $snapshot"
Write-Host "undo: stop the new service, delete $target, restart the old one, and restore the host configs from their .bak files"
