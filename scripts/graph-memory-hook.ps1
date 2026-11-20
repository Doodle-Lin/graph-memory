# Claude Code `Stop` hook -> one work log per finished turn.
#
# Invoked by Claude Code with the hook payload on stdin. It must never block or fail the host, so:
# every error is swallowed, the CLI has its own 3 second HTTP timeouts, and the script always exits
# 0. A failure is appended to %LOCALAPPDATA%\GraphMemory\hook-failures\ so it is discoverable
# instead of silent.
#
# Nothing here writes into the work library by itself: the CLI resolves the project from the
# working directory and the service decides what to store.

[CmdletBinding()]
param(
    [string]$CliExe = '',
    [int]$MaxChars = 600,
    # Any host can call this script with explicit values instead of a Claude-style stdin payload.
    [string]$HostName = '',
    [string]$Outcome = '',
    [string]$Cwd = '',
    [string]$Session = '',
    [string]$Status = 'in_progress',
    [string[]]$Next = @(),
    [string]$TranscriptPath = '',
    # Explicit service address; needed when the desktop runs against a non-default service.
    [string]$ServiceUrl = '',
    # Dry run prints what would be written and stores nothing; the documentation's first check
    # step relies on this.
    [switch]$DryRun
)

$ErrorActionPreference = 'Stop'
# Emit UTF-8 regardless of the console code page: hosts capture this output, and a GBK-encoded
# Chinese summary makes their reader fail to decode the whole line.
try {
    [Console]::OutputEncoding = [System.Text.UTF8Encoding]::new($false)
    $OutputEncoding = [System.Text.UTF8Encoding]::new($false)
} catch { }

function Write-Failure([string]$Message) {
    try {
        $dir = Join-Path $env:LOCALAPPDATA 'GraphMemory\hook-failures'
        New-Item -ItemType Directory -Path $dir -Force | Out-Null
        $file = Join-Path $dir ((Get-Date).ToString('yyyy-MM-dd') + '.log')
        Add-Content -LiteralPath $file -Value ("{0} {1}" -f (Get-Date).ToString('o'), $Message) -Encoding utf8
    } catch { }
}

function Resolve-Cli {
    if ($CliExe -and (Test-Path -LiteralPath $CliExe)) { return $CliExe }
    if ($env:GM_CLI_EXE -and (Test-Path -LiteralPath $env:GM_CLI_EXE)) { return $env:GM_CLI_EXE }
    # Installed layout: the CLI sits next to this script.
    $beside = Join-Path $PSScriptRoot 'graph-memory-cli.exe'
    if (Test-Path -LiteralPath $beside) { return $beside }
    # Repository layout: the script lives in scripts/, so look at the newest installed version and
    # at the published build instead of assuming one pinned path.
    $versions = Join-Path $env:LOCALAPPDATA 'GraphMemory\versions'
    if (Test-Path -LiteralPath $versions) {
        $candidate = Get-ChildItem -LiteralPath $versions -Directory | Sort-Object Name -Descending |
            ForEach-Object { Join-Path $_.FullName 'graph-memory-cli.exe' } |
            Where-Object { Test-Path -LiteralPath $_ } | Select-Object -First 1
        if ($candidate) { return $candidate }
    }
    foreach ($name in @('desktop-p6a', 'desktop', 'ci-desktop')) {
        $packaged = Join-Path (Join-Path (Split-Path $PSScriptRoot -Parent) "artifacts\$name") 'graph-memory-cli.exe'
        if (Test-Path -LiteralPath $packaged) { return $packaged }
    }
    $found = Get-Command 'graph-memory-cli' -ErrorAction SilentlyContinue
    if ($found) { return $found.Source }
    return ''
}

# Secrets must never reach the work library, even when a transcript quotes them.
function Remove-Secrets([string]$Text) {
    if (-not $Text) { return '' }
    $Text = $Text -replace '(?i)\bsk-[A-Za-z0-9_\-]{8,}', '[已隐去密钥]'
    $Text = $Text -replace '(?i)\bBearer\s+[A-Za-z0-9._\-]{8,}', 'Bearer [已隐去]'
    $Text = $Text -replace '(?i)\b(api[_-]?key|token|secret|password)\s*[=:]\s*\S+', '$1=[已隐去]'
    $Text = $Text -replace '(?i)\b(cookie|set-cookie)\s*:\s*[^\r\n]+', '$1: [已隐去]'
    return $Text
}

# The last assistant text in the transcript is the closest thing to "what just happened".
function Get-LastAssistantText([string]$Path) {
    if (-not $Path -or -not (Test-Path -LiteralPath $Path)) { return '' }
    try {
        # @() keeps a single-line transcript an array; without it a one-line file becomes a string
        # and $lines[0] would be its first character.
        $lines = @(Get-Content -LiteralPath $Path -Tail 200 -Encoding utf8)
    } catch { return '' }
    for ($i = $lines.Count - 1; $i -ge 0; $i--) {
        $line = $lines[$i]
        if (-not $line -or $line -notmatch 'assistant') { continue }
        try { $entry = $line | ConvertFrom-Json -ErrorAction Stop } catch { continue }
        if ($entry.type -ne 'assistant') { continue }
        $blocks = $entry.message.content
        if (-not $blocks) { continue }
        foreach ($block in $blocks) {
            if ($block.type -eq 'text' -and $block.text) {
                $text = [string]$block.text
                if ($text.Trim()) { return $text }
            }
        }
    }
    return ''
}

if ($ServiceUrl) { $env:GM_API_URL = $ServiceUrl }
try {
    # Hosts that cannot pipe a JSON payload (Codex, DSH, ZCode, a plain shell) pass -HostName and
    # friends instead. Only read stdin when it is actually redirected, otherwise a manual run would
    # hang waiting for input.
    $payload = $null
    # Read stdin only when bytes are actually waiting. A detached child gets NUL on stdin, where
    # ReadToEnd() can block forever; Peek() returns -1 there and cannot block.
    if ([Console]::IsInputRedirected) {
        $raw = ''
        try { if ([Console]::In.Peek() -ge 0) { $raw = [Console]::In.ReadToEnd() } } catch { $raw = '' }
        if ($raw.Trim()) {
            try { $payload = $raw | ConvertFrom-Json -ErrorAction Stop } catch { Write-Failure "unreadable hook payload: $($_.Exception.Message)" }
        }
    }
    $hostKind = if ($HostName) { $HostName } elseif ($payload -and $payload.session_id) { 'claude-code' } else { 'unknown-host' }
    $session = if ($Session) { $Session } elseif ($payload -and $payload.session_id) { [string]$payload.session_id } else { 'unknown-session' }
    $cwd = if ($Cwd) { $Cwd } elseif ($payload -and $payload.cwd) { [string]$payload.cwd } else { (Get-Location).Path }
    $transcript = if ($TranscriptPath) { $TranscriptPath } elseif ($payload -and $payload.transcript_path) { [string]$payload.transcript_path } else { '' }

    if ($Outcome) {
        $summary = Remove-Secrets $Outcome
    } elseif ($payload -and $payload.last_assistant_message) {
        # Codex (and newer Claude payloads) already carry the final assistant text; reading the
        # transcript is only a fallback, because each host writes a different JSONL shape.
        $summary = Remove-Secrets ([string]$payload.last_assistant_message)
    } else {
        $summary = Remove-Secrets (Get-LastAssistantText $transcript)
    }
    $summary = ($summary -replace '\s+', ' ').Trim()
    if (-not $summary) {
        $summary = "会话结束，未取到可解析的助手回复（cwd=$cwd）。"
    }
    if ($summary.Length -gt $MaxChars) {
        $summary = $summary.Substring(0, $MaxChars) + '…'
    }

    $cli = Resolve-Cli
    if (-not $cli) {
        Write-Failure 'graph-memory-cli.exe not found; set GM_CLI_EXE or copy it next to this script. No record was written.'
        exit 0
    }
    $cliArgs = @('log', '--host', $hostKind, '--session', $session, '--cwd', $cwd, '--outcome', $summary, '--status', $Status)
    foreach ($step in $Next) { $cliArgs += @('--next', $step) }
    if ($DryRun) { $cliArgs += '--dry-run' }
    $output = & $cli @cliArgs 2>&1
    if ($DryRun) { $output | ForEach-Object { Write-Output $_ } }
    if ($LASTEXITCODE -ne 0) {
        Write-Failure "cli exit $LASTEXITCODE for host $hostKind session $session : $output"
    }
    # Opt-in diagnostics: "why did my hook not write?" is the hardest question a user can have here,
    # and the host normally discards this script output entirely.
    if ($env:GM_HOOK_DEBUG) {
        try {
            $dir = Join-Path $env:LOCALAPPDATA 'GraphMemory\hook-failures'
            New-Item -ItemType Directory -Path $dir -Force | Out-Null
            $line = "{0} host={1} session={2} cwd={3} cli={4} api={5} exit={6} out={7}" -f `
                (Get-Date).ToString('o'), $hostKind, $session, $cwd, $cli, $env:GM_API_URL, $LASTEXITCODE, ($output -join ' | ')
            Add-Content -LiteralPath (Join-Path $dir 'debug.log') -Value $line -Encoding utf8
        } catch { }
    }
} catch {
    Write-Failure "hook failed: $($_.Exception.Message)"
}
exit 0
