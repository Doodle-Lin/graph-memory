# One-line work log from any agent shell.
#
# Fills in what the shell already knows — the working directory, the host, the session id — so the
# caller only has to pass the conclusion. In a DSH session the host and session come from the
# DSH_* environment; elsewhere pass -HostName and optionally -Session.
#
#   .\scripts\graph-memory-log.ps1 -Outcome "改完看板判定，跑到真实库验证" -Next "把规范落到 DSH 侧"
#
# Exit codes are the CLI's: 0 written (or -DryRun), 2 bad arguments, 3 service/HTTP failure,
# 4 the service rejected a reused event id.
[CmdletBinding()]
param(
    [Parameter(Mandatory = $true)][string]$Outcome,
    [string[]]$Next = @(),
    [ValidateSet('in_progress', 'completed', 'blocked', 'planned')][string]$Status = 'in_progress',
    [string]$Project = '',
    [string]$Cwd = '',
    [string]$HostName = '',
    [string]$Session = '',
    [string]$CliExe = '',
    # Explicit service address; a desktop started with --service-url must pin it here, or the CLI
    # would discover the machine-wide library instead.
    [string]$ServiceUrl = '',
    [switch]$DryRun
)

$ErrorActionPreference = 'Stop'

function Resolve-Cli {
    if ($CliExe -and (Test-Path -LiteralPath $CliExe)) { return $CliExe }
    if ($env:GM_CLI_EXE -and (Test-Path -LiteralPath $env:GM_CLI_EXE)) { return $env:GM_CLI_EXE }
    # Use the newest installed version rather than a pinned one: after an upgrade the pinned path
    # would silently keep calling the old CLI.
    $versions = Join-Path $env:LOCALAPPDATA 'GraphMemory\versions'
    if (Test-Path -LiteralPath $versions) {
        $candidate = Get-ChildItem -LiteralPath $versions -Directory |
            Sort-Object Name -Descending |
            ForEach-Object { Join-Path $_.FullName 'graph-memory-cli.exe' } |
            Where-Object { Test-Path -LiteralPath $_ } |
            Select-Object -First 1
        if ($candidate) { return $candidate }
    }
    $beside = Join-Path $PSScriptRoot 'graph-memory-cli.exe'
    if (Test-Path -LiteralPath $beside) { return $beside }
    # 发布目录有几种历史名字（desktop 是现在的，另两个是特定轮次的临时目录）。
    # 原来只写了 desktop 一个，而 build-desktop 并不产出 cli，所以这条兜底永远不会命中。
    $root = Split-Path $PSScriptRoot -Parent
    foreach ($name in @('desktop', 'ci-desktop', 'desktop-p6a')) {
        $packaged = Join-Path $root "artifacts\$name\graph-memory-cli.exe"
        if (Test-Path -LiteralPath $packaged) { return $packaged }
    }
    $debugCli = Join-Path $root 'src-tauri\target\debug\graph-memory-cli.exe'
    if (Test-Path -LiteralPath $debugCli) { return $debugCli }
    $found = Get-Command 'graph-memory-cli' -ErrorAction SilentlyContinue
    if ($found) { return $found.Source }
    return ''
}

if ($ServiceUrl) { $env:GM_API_URL = $ServiceUrl }
$cli = Resolve-Cli
if (-not $cli) { throw 'graph-memory-cli.exe not found; set GM_CLI_EXE or run the installer/upgrade script.' }

if (-not $HostName) {
    $HostName = if ($env:DSH_SESSION_ID) { 'dsh' }
                elseif ($env:CLAUDE_SESSION_ID) { 'claude-code' }
                elseif ($env:CODEX_HOME) { 'codex' }
                else { 'shell' }
}
if (-not $Session) {
    # Only a host that exports a session id can give us one; otherwise every run gets a distinct
    # adhoc id, which means the same conclusion retried twice would produce two records.
    $Session = if ($env:DSH_SESSION_ID) { $env:DSH_SESSION_ID }
               elseif ($env:CLAUDE_SESSION_ID) { $env:CLAUDE_SESSION_ID }
               else { 'adhoc-' + (Get-Date -Format 'yyyyMMdd-HHmmss') }
}
if (-not $Cwd) { $Cwd = (Get-Location).Path }

# A managed service is discovered the same way the MCP transport does it, but an explicit
# GM_API_URL or GM_SERVICE_DIR always wins: otherwise a wrapper started with GM_API_URL pointed at
# an isolated service would still be re-routed into the machine-wide library.
if (-not $env:GM_API_URL -and -not $env:GM_SERVICE_DIR) {
    $managed = Join-Path $env:LOCALAPPDATA 'GraphMemory\workspace-v1'
    if (Test-Path -LiteralPath (Join-Path $managed 'service.json')) { $env:GM_SERVICE_DIR = $managed }
}
if (-not $env:GM_API_URL -and -not $env:GM_SERVICE_EXE) {
    $versions = Join-Path $env:LOCALAPPDATA 'GraphMemory\versions'
    if (Test-Path -LiteralPath $versions) {
        $exe = Get-ChildItem -LiteralPath $versions -Directory | Sort-Object Name -Descending |
            ForEach-Object { Join-Path $_.FullName 'graph-memory-service.exe' } |
            Where-Object { Test-Path -LiteralPath $_ } | Select-Object -First 1
        if ($exe) { $env:GM_SERVICE_EXE = $exe }
    }
}

$arguments = @('log', '--host', $HostName, '--session', $Session, '--cwd', $Cwd, '--outcome', $Outcome, '--status', $Status)
# `powershell -File script.ps1 -Next a,b` binds the pair as one string, so split it here instead
# of silently writing "a,b" as a single next step.
$steps = @()
foreach ($item in $Next) { foreach ($part in ($item -split ',')) { if ($part.Trim()) { $steps += $part.Trim() } } }
foreach ($step in $steps) { $arguments += @('--next', $step) }
if ($Project) { $arguments += @('--project', $Project) }
if ($DryRun) { $arguments += '--dry-run' }

& $cli @arguments
exit $LASTEXITCODE
