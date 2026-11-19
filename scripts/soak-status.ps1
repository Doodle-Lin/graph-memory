# Report the state of a soak run without touching it.
#
#   powershell -NoProfile -File scripts/soak-status.ps1 [-OutRoot artifacts\soak-continuous]
#
# Reads the run's service.json and asks the running service how many records it holds, then pairs
# that with the run's log lines (crashes, backups) and the newest backup file. Read-only.
[CmdletBinding()]
param([string]$OutRoot = 'artifacts\soak-continuous')

$ErrorActionPreference = 'Stop'
$repo = Split-Path $PSScriptRoot -Parent
Push-Location $repo
try {
    $run = Get-ChildItem -LiteralPath $OutRoot -Directory -ErrorAction SilentlyContinue |
        Sort-Object Name -Descending | Select-Object -First 1
    if (-not $run) { throw "no soak run under $OutRoot" }
    $manifest = Join-Path $run.FullName 'data\service.json'
    if (-not (Test-Path -LiteralPath $manifest)) { throw "run $($run.Name) has no service.json" }
    $info = Get-Content -LiteralPath $manifest -Raw | ConvertFrom-Json
    $records = 'unreachable'
    $serviceState = 'down'
    try {
        $body = [System.Text.Encoding]::UTF8.GetBytes('{"scope":"all"}')
        $result = Invoke-RestMethod -Uri "$($info.api_url)/api/v1/search" -Method Post `
            -ContentType 'application/json; charset=utf-8' -Body $body -TimeoutSec 5 -DisableKeepAlive
        $records = $result.total
        $serviceState = 'up'
    } catch { $serviceState = "down ($($_.Exception.Message.Split([char]10)[0]))" }

    $logPath = Join-Path $run.FullName 'soak.log'
    $logLines = if (Test-Path -LiteralPath $logPath) { Get-Content -LiteralPath $logPath } else { @() }
    $crashes = @($logLines | Where-Object { $_ -match 'crash \d+ injected' })
    $backups = @($logLines | Where-Object { $_ -match 'backup \d+ verified' })
    $newestBackup = Get-ChildItem -LiteralPath $run.FullName -Filter '*.gmbackup' -ErrorAction SilentlyContinue |
        Sort-Object LastWriteTime -Descending | Select-Object -First 1
    $started = if ($logLines.Count -gt 0) { [datetime]::ParseExact(($logLines[0].Substring(0, 8)), 'HH:mm:ss', $null) } else { $null }

    [pscustomobject]@{
        run            = $run.Name
        service        = $serviceState
        api            = $info.api_url
        data_dir       = $info.data_dir
        records        = $records
        crashes        = $crashes.Count
        last_crash     = if ($crashes.Count) { $crashes[-1] } else { '(none yet)' }
        backups        = $backups.Count
        last_backup    = if ($backups.Count) { $backups[-1] } else { '(none yet)' }
        newest_backup  = if ($newestBackup) { "$($newestBackup.Name) ($([int]($newestBackup.Length/1024)) KiB, $($newestBackup.LastWriteTime.ToString('HH:mm:ss')))" } else { '(none)' }
        log            = $logPath
    } | Format-List
} finally { Pop-Location }
