# Upgrade the local Graph Memory install to the build from this checkout.
#
# The live host configurations point at %LOCALAPPDATA%\GraphMemory\versions\<version>\, so the
# upgrade replaces that directory's contents in place: every existing MCP entry keeps working and
# no host configuration is rewritten.
#
# Safety rules baked in:
#   * the work library is exported and verified before anything is stopped;
#   * the whole install directory is copied aside first, and rollback restores it;
#   * processes running from the install directory are stopped explicitly, because they hold the
#     .exe files open. MCP hosts respawn their stdio server on the next tool call;
#   * if any file cannot be replaced, the saved copy is restored and the old service restarted;
#   * a dry run is the default.
#
#   .\scripts\upgrade-local-install.ps1                 # dry run
#   .\scripts\upgrade-local-install.ps1 -Apply          # stop, replace, restart, verify
#   .\scripts\upgrade-local-install.ps1 -Rollback       # restore the newest saved copy
[CmdletBinding()]
param(
    [string]$DataDir = '',
    [string]$Version = '1.0.0',
    # 宿主配置里的 MCP 路径带版本号；升级后不跟着改，Agent 会继续跑旧构建而且不报错。
    [switch]$RepointHosts,
    [string]$SourceDir = '',
    [string]$BackupAssembly = '',
    [switch]$Apply,
    [switch]$Rollback
)

$ErrorActionPreference = 'Stop'
$repo = Split-Path $PSScriptRoot -Parent
if (-not $DataDir) { $DataDir = Join-Path $env:LOCALAPPDATA 'GraphMemory\workspace-v1' }
$versionDir = Join-Path (Join-Path $env:LOCALAPPDATA 'GraphMemory\versions') $Version
if (-not $SourceDir) { $SourceDir = Join-Path $repo 'artifacts\desktop-p6a' }
if (-not $BackupAssembly) { $BackupAssembly = Join-Path $repo 'src-tauri\target\debug\graph-memory-backup.exe' }
$stamp = Get-Date -Format 'yyyyMMdd-HHmmss'
$backupRoot = Join-Path $env:LOCALAPPDATA "GraphMemory\upgrade-backups\p6-$stamp"

function Step([string]$text) { Write-Host "==> $text" }
function Fail([string]$text) { throw $text }

function Get-ServiceInfo {
    $manifest = Join-Path $DataDir 'service.json'
    if (-not (Test-Path -LiteralPath $manifest)) { return $null }
    try { return Get-Content -LiteralPath $manifest -Raw -Encoding UTF8 | ConvertFrom-Json } catch { return $null }
}

function Stop-ProcessesFromInstall {
    $stopped = 0
    $targets = Get-CimInstance Win32_Process -Filter "Name='mcp_server.exe' or Name='graph-memory-service.exe' or Name='GraphMemory.Desktop.exe'" |
        Where-Object { $_.ExecutablePath -and $_.ExecutablePath -like "$versionDir\*" }
    foreach ($target in $targets) {
        Step "stopping pid $($target.ProcessId) ($($target.Name)) - it holds files in the install directory"
        Stop-Process -Id $target.ProcessId -Force -ErrorAction SilentlyContinue
        $stopped++
    }
    $deadline = (Get-Date).AddSeconds(15)
    while ((Get-Date) -lt $deadline) {
        $left = Get-CimInstance Win32_Process -Filter "Name='mcp_server.exe' or Name='graph-memory-service.exe'" |
            Where-Object { $_.ExecutablePath -and $_.ExecutablePath -like "$versionDir\*" }
        if (-not $left) { break }
        Start-Sleep -Milliseconds 200
    }
    Step "stopped $stopped process(es); MCP hosts will respawn their server on the next tool call"
}

function Start-ManagedService {
    $exe = Join-Path $versionDir 'graph-memory-service.exe'
    if (-not (Test-Path -LiteralPath $exe)) { Fail "missing $exe" }
    $before = (Get-ServiceInfo).instance_id
    Step "starting $(Split-Path $exe -Leaf) --data-dir $DataDir"
    $errFile = Join-Path $env:TEMP ("gm-service-" + [guid]::NewGuid().ToString('N') + ".log")
    # Start the service through cmd with file redirection. PowerShell's own -RedirectStandardOutput
    # creates a pipe that the service keeps open, and PowerShell then blocks at exit waiting for it
    # — which is what made this script appear to hang after a successful upgrade.
    $command = '/c ""' + $exe + '" --data-dir "' + $DataDir + '" > "' + $errFile + '" 2>&1"'
    $process = Start-Process -FilePath 'cmd.exe' -ArgumentList $command -PassThru -WindowStyle Hidden
    $deadline = (Get-Date).AddSeconds(60)
    while ((Get-Date) -lt $deadline) {
        $info = Get-ServiceInfo
        if ($info -and $info.instance_id -ne $before -and $info.api_url) {
            try {
                $live = Invoke-RestMethod -Uri "$($info.api_url)/api/service" -TimeoutSec 2
                if ($live.instance_id -eq $info.instance_id) { return $info }
            } catch { }
        }
        if ($process.HasExited) {
            $detail = ''
            if (Test-Path -LiteralPath $errFile) { $detail = (Get-Content -LiteralPath $errFile -Raw -ErrorAction SilentlyContinue) }
            Fail "new service exited with code $($process.ExitCode): $($detail.Trim())"
        }
        Start-Sleep -Milliseconds 200
    }
    Fail 'new service did not advertise itself within 25 s'
}

function Test-Endpoints($info) {
    $health = Invoke-RestMethod -Uri "$($info.api_url)/api/health" -TimeoutSec 3
    Step "health: status=$($health.status)"
    $body = @{ limit = 12; window_days = 14 } | ConvertTo-Json
    $board = Invoke-RestMethod -Uri "$($info.api_url)/api/v1/board" -Method Post -ContentType 'application/json' -Body $body -TimeoutSec 5
    Step "board: total_active=$($board.total_active) truncated=$($board.truncated) without_live=$($board.projects_without_live_records)"
    foreach ($card in @($board.items)) {
        Write-Host ("    {0} | band={1} | dir={2}" -f $card.project.name, $card.band, $card.project.directory)
    }
    if ($board.total_active -lt 1) { Fail 'board responded but no project is active; not calling this a successful upgrade' }
}

function Restore-Install([string]$fromDir) {
    # Copy back with a bounded retry: a service that is still releasing its handles can make the
    # first Copy-Item fail, and a rollback that gives up on that leaves the install half-new.
    # Copy the saved files back *and* drop files the newer build added, otherwise the "restored"
    # directory is a mixture of two builds.
    $attempts = 0
    while ($true) {
        $attempts++
        try { Copy-Item -Path (Join-Path $fromDir 'install\*') -Destination $versionDir -Recurse -Force; break }
        catch {
            if ($attempts -ge 3) { throw }
            Write-Host "    restore copy failed (attempt $attempts): $($_.Exception.Message); retrying"
            Start-Sleep -Milliseconds 400
        }
    }
    $savedNames = @(Get-ChildItem -LiteralPath (Join-Path $fromDir 'install') -File | Select-Object -ExpandProperty Name)
    $extra = Get-ChildItem -LiteralPath $versionDir -File | Where-Object { $savedNames -notcontains $_.Name }
    foreach ($file in $extra) {
        try { Remove-Item -LiteralPath $file.FullName -Force } catch { Step "could not remove $($file.Name): $($_.Exception.Message)" }
    }
    Step "restored $($savedNames.Count) file(s); removed $($extra.Count) file(s) that the newer build added"
}

if ($Rollback) {
    # Only backups taken from this same version directory are candidates: picking "the newest p6-*"
    # could restore one version's binaries into another directory.
    $saved = Get-ChildItem -Path (Split-Path $backupRoot -Parent) -Directory -Filter 'p6-*' |
        Where-Object {
            (Test-Path (Join-Path $_.FullName 'install')) -and
            (Test-Path (Join-Path $_.FullName 'version.txt')) -and
            ((Get-Content -LiteralPath (Join-Path $_.FullName 'version.txt') -Raw).Trim() -eq $Version)
        } | Sort-Object Name -Descending | Select-Object -First 1
    if (-not $saved) { Fail "no saved install copy for version $Version" }
    Step "restoring the install from $($saved.FullName)"
    Stop-ProcessesFromInstall
    Restore-Install $saved.FullName
    $info = Start-ManagedService
    Test-Endpoints $info
    Step "rolled back; service back at $($info.api_url) (pid $($info.pid))"
    exit 0
}

Step "repo=$repo"
Step "install dir=$versionDir"
Step "build to install=$SourceDir"
Step "data dir=$DataDir"
if (-not (Test-Path -LiteralPath $versionDir)) { Fail "install directory not found: $versionDir" }
if (-not (Test-Path -LiteralPath (Join-Path $SourceDir 'GraphMemory.Desktop.exe'))) {
    Fail "build output missing: run scripts/build-desktop.ps1 or publish the desktop first ($SourceDir)"
}
$sourceFiles = Get-ChildItem -LiteralPath $SourceDir -File
$newDesktop = (Get-Item (Join-Path $SourceDir 'GraphMemory.Desktop.exe')).LastWriteTime
$oldDesktop = (Get-Item (Join-Path $versionDir 'GraphMemory.Desktop.exe')).LastWriteTime
Step ("desktop build: new={0} installed={1}; files to copy={2}" -f $newDesktop.ToString('MM-dd HH:mm'), $oldDesktop.ToString('MM-dd HH:mm'), $sourceFiles.Count)

$info = Get-ServiceInfo
if ($info) { Step "running service: pid=$($info.pid) api=$($info.api_url)" } else { Step 'no service.json in the data dir' }

New-Item -ItemType Directory -Path $backupRoot -Force | Out-Null
$snapshot = Join-Path $backupRoot 'work-memory.gmbackup'
Step "exporting a snapshot to $snapshot"
& $BackupAssembly export --data-dir $DataDir --output $snapshot | Out-Host
if ($LASTEXITCODE -ne 0) { Fail "snapshot export failed with exit code $LASTEXITCODE" }
Step 'verifying the snapshot'
& $BackupAssembly verify $snapshot | Out-Host
if ($LASTEXITCODE -ne 0) { Fail "snapshot verify failed with exit code $LASTEXITCODE" }

Step "copying the current install to $backupRoot\install"
New-Item -ItemType Directory -Path (Join-Path $backupRoot 'install') -Force | Out-Null
Copy-Item -Path (Join-Path $versionDir '*') -Destination (Join-Path $backupRoot 'install') -Recurse -Force
Set-Content -LiteralPath (Join-Path $backupRoot 'version.txt') -Value $Version -Encoding UTF8

if (-not $Apply) {
    Write-Host ''
    Write-Host 'DRY RUN: nothing was stopped or replaced.'
    Write-Host 'Next: .\scripts\upgrade-local-install.ps1 -Apply     (rollback: -Rollback)'
    exit 0
}

Stop-ProcessesFromInstall
Step 'replacing files in the install directory'
$failures = @()
foreach ($file in $sourceFiles) {
    try {
        Copy-Item -LiteralPath $file.FullName -Destination (Join-Path $versionDir $file.Name) -Force
    } catch {
        $failures += "$($file.Name): $($_.Exception.Message)"
    }
}
if ($failures.Count -gt 0) {
    Step "replacement failed for $($failures.Count) file(s); restoring the saved install"
    $failures | ForEach-Object { Write-Host "    $_" }
    Stop-ProcessesFromInstall
    Restore-Install $backupRoot
    $restored = Start-ManagedService
    Fail "upgrade aborted and rolled back; service is back at $($restored.api_url)"
}
try {
    $info = Start-ManagedService
    Test-Endpoints $info
} catch {
    # A build that replaces fine but cannot start must not leave the machine with no service.
    Step "new build did not come up: $($_.Exception.Message)"
    Step 'restoring the saved install and restarting the previous service'
    # The half-started new service can still hold the .exe files; release them before copying back.
    Stop-ProcessesFromInstall
    Restore-Install $backupRoot
    $restored = Start-ManagedService
    Fail "upgrade aborted and rolled back; service is back at $($restored.api_url)"
}
Write-Host ''
Write-Host "UPGRADE OK: $($info.api_url) (pid $($info.pid))"
Write-Host "snapshot: $snapshot"
Write-Host "previous install: $backupRoot\install"
Write-Host "rollback: .\scripts\upgrade-local-install.ps1 -Rollback"
# 升级只换磁盘上的文件，宿主配置里的路径不会自己变；这里检测并（可选）改写。
$relink = Join-Path $PSScriptRoot 'relink-host-configs.py'
if (Test-Path -LiteralPath $relink) {
    Write-Host ''
    if ($RepointHosts) {
        & python -X utf8 $relink $Version --apply
    } else {
        & python -X utf8 $relink $Version
        Write-Host '（如果上面列出的文件需要更新，重新运行并加 -RepointHosts；会先备份宿主配置）'
    }
}
