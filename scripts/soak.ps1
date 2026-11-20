# Soak harness: run the real service and the real CLI for a while, inject crashes, verify every
# record survives, and prove a backup can be restored while the write load continues.
#
#   powershell -NoProfile -File scripts/soak.ps1                       # 10 minutes, compressed
#   powershell -NoProfile -File scripts/soak.ps1 -Minutes 4320 -IntervalSeconds 120   # three days
#
# Everything happens in a throwaway --data-dir; the machine-wide library is never touched. The
# service is started through `cmd /c ... > log 2>&1` because a PowerShell-owned pipe would keep
# this script waiting after the service exits (see scripts/upgrade-local-install.ps1).
[CmdletBinding()]
param(
    [int]$Minutes = 10,
    [int]$IntervalSeconds = 3,
    [int]$CrashEverySeconds = 60,
    [string]$CliExe = 'src-tauri\target\debug\graph-memory-cli.exe',
    [string]$ServiceExe = 'src-tauri\target\debug\graph-memory-service.exe',
    [string]$BackupExe = 'src-tauri\target\debug\graph-memory-backup.exe',
    [Alias('OutDir')][string]$OutRoot = 'artifacts\soak'
)

$ErrorActionPreference = 'Stop'
$repo = Split-Path $PSScriptRoot -Parent
Push-Location $repo
$stamp = Get-Date -Format 'yyyyMMdd-HHmmss'
$run = Join-Path $OutRoot $stamp
New-Item -ItemType Directory -Path $run -Force | Out-Null
$dataDir = Join-Path $run 'data'
$projectDir = Join-Path $run 'project'
New-Item -ItemType Directory -Path $dataDir, $projectDir -Force | Out-Null
$log = Join-Path $run 'soak.log'
$serviceLog = Join-Path $run 'service.log'
$report = [ordered]@{
    started = (Get-Date).ToString('o'); minutes = $Minutes; interval_seconds = $IntervalSeconds
    writes_ok = 0; writes_failed = 0; crashes_injected = 0; recoveries_ok = 0; recoveries_failed = 0
    backups_ok = 0; backups_failed = 0; restores_ok = 0; restores_failed = 0
    board_checks_ok = 0; board_checks_failed = 0; records_expected = 0; records_final = 0
    failures = @(); finished = $false
}
function Say([string]$text) {
    $line = (Get-Date).ToString('HH:mm:ss') + ' ' + $text
    Add-Content -LiteralPath $log -Value $line -Encoding UTF8
    Write-Host "SOAK $text"
}
function Start-Service-Hidden {
    $command = '/c ""' + (Resolve-Path $ServiceExe).Path + '" --data-dir "' + $dataDir + '" > "' + $serviceLog + '" 2>&1"'
    Start-Process -FilePath 'cmd.exe' -ArgumentList $command -WindowStyle Hidden | Out-Null
    $deadline = (Get-Date).AddSeconds(25)
    while ((Get-Date) -lt $deadline) {
        if (Test-Path (Join-Path $dataDir 'service.json')) {
            $info = Get-Content -LiteralPath (Join-Path $dataDir 'service.json') -Raw | ConvertFrom-Json
            try {
                $live = Invoke-RestMethod -Uri "$($info.api_url)/api/service" -TimeoutSec 2
                if ($live.instance_id -eq $info.instance_id) { return $info }
            } catch { }
        }
        Start-Sleep -Milliseconds 200
    }
    throw 'service did not advertise itself'
}
function Invoke-Bounded([string]$exe, [string[]]$cliArgs, [int]$timeoutSeconds) {
    # A hung child would stall the whole soak silently (one six hour run lost an hour this way), so
    # every external tool call is bounded and reported.
    $outFile = Join-Path $run ('bounded-' + [guid]::NewGuid().ToString('N') + '.log')
    $argLine = ($cliArgs | ForEach-Object { if ($_ -match '\s') { '"' + $_ + '"' } else { $_ } }) -join ' '
    $command = '/c ""' + $exe + '" ' + $argLine + ' > "' + $outFile + '" 2>&1"'
    $p = Start-Process -FilePath 'cmd.exe' -ArgumentList $command -PassThru -WindowStyle Hidden
    $deadline = (Get-Date).AddSeconds($timeoutSeconds)
    while (-not $p.HasExited -and (Get-Date) -lt $deadline) { Start-Sleep -Milliseconds 100 }
    if (-not $p.HasExited) {
        try { $p.Kill() } catch { }
        return [pscustomobject]@{ ExitCode = -1; TimedOut = $true; Log = $outFile }
    }
    return [pscustomobject]@{ ExitCode = $p.ExitCode; TimedOut = $false; Log = $outFile }
}
function Invoke-Cli([string[]]$cliArgs) {
    # Run through cmd with file redirection: ProcessStartInfo.ArgumentList does not exist on
    # Windows PowerShell (it is .NET Core only), and PowerShell-owned pipes keep this script
    # waiting whenever the CLI starts the service.
    $outFile = Join-Path $run 'cli.out'
    $argLine = ($cliArgs | ForEach-Object { if ($_ -match '\s') { '"' + $_ + '"' } else { $_ } }) -join ' '
    $cmd = '/c ""' + (Resolve-Path $CliExe).Path + '" ' + $argLine + ' > "' + $outFile + '" 2>&1"'
    # Not -Wait: Start-Process -Wait waits for the whole process tree, and this CLI call may have
    # just started the service (which never exits), so -Wait would never return.
    $p = Start-Process -FilePath 'cmd.exe' -ArgumentList $cmd -PassThru -WindowStyle Hidden
    $deadline = (Get-Date).AddSeconds(30)
    while (-not $p.HasExited -and (Get-Date) -lt $deadline) { Start-Sleep -Milliseconds 100 }
    if (-not $p.HasExited) { $p.Kill() }
    $text = if (Test-Path $outFile) { Get-Content -LiteralPath $outFile -Raw } else { '' }
    return [pscustomobject]@{ ExitCode = $p.ExitCode; Out = $text; Err = $text }
}
function Api([string]$path, $body) {
    $info = Get-Content -LiteralPath (Join-Path $dataDir 'service.json') -Raw | ConvertFrom-Json
    $json = if ($null -ne $body) { $body | ConvertTo-Json -Depth 6 -Compress } else { $null }
    if ($null -eq $json) {
        # -DisableKeepAlive: a pooled connection to a restarted service can hang the web cmdlet
        # for far longer than -TimeoutSec, which stalled a long soak at the first restart.
        return Invoke-RestMethod -Uri "$($info.api_url)$path" -TimeoutSec 10 -DisableKeepAlive
    }
    return Invoke-RestMethod -Uri "$($info.api_url)$path" -Method Post -ContentType 'application/json; charset=utf-8' `
        -Body ([System.Text.Encoding]::UTF8.GetBytes($json)) -TimeoutSec 10 -DisableKeepAlive
}
$servicePid = 0
try {
    $info = Start-Service-Hidden
    Say "service up pid=$($info.pid)"
    # Children inherit these; explicit values win over auto-discovery in the CLI.
    $env:GM_SERVICE_DIR = $dataDir
    $env:GM_SERVICE_EXE = (Resolve-Path $ServiceExe).Path
    $project = Api '/api/v1/projects' @{ name = 'soak'; directory = $projectDir }
    Say "project $($project.id)"
    $started = Get-Date
    $nextCrash = $started.AddSeconds($CrashEverySeconds)
    $i = 0
    $expected = 0
    $iterationWatch = [System.Diagnostics.Stopwatch]::StartNew()
    while (((Get-Date) - $started).TotalMinutes -lt $Minutes) {
        $i++
        if ($i -gt 1) {
            $elapsedMs = [int]$iterationWatch.ElapsedMilliseconds
            if ($elapsedMs -gt 120000) { Say "SLOW: iteration $($i-1) took $elapsedMs ms"; $report.failures += "iteration $($i-1) took $elapsedMs ms" }
            elseif ($i % 10 -eq 0) { Say "iteration $($i-1) took $elapsedMs ms" }
        }
        $iterationWatch.Restart()
        $outcome = "soak write $i at " + (Get-Date).ToString('HH:mm:ss')
        $result = Invoke-Cli @('log', '--host', 'soak', '--session', "s-$i", '--cwd', $projectDir,
            '--outcome', $outcome, '--next', 'continue soaking')
        if ($result.ExitCode -eq 0) { $report.writes_ok++; $expected++ } else {
            $report.writes_failed++; $report.failures += "write $i exit=$($result.ExitCode) $($result.Err)"
        }
        if ($i % 5 -eq 0) {
            try {
                $board = Api '/api/v1/board' @{ limit = 5; window_days = 1 }
                if ($board.total_active -ge 1) { $report.board_checks_ok++ } else { $report.board_checks_failed++; $report.failures += "board empty at write $i" }
            } catch { $report.board_checks_failed++; $report.failures += "board failed at write $i : $($_.Exception.Message)" }
        }
        if ((Get-Date) -ge $nextCrash) {
            $nextCrash = (Get-Date).AddSeconds($CrashEverySeconds)
            $before = (Get-Content -LiteralPath (Join-Path $dataDir 'service.json') -Raw | ConvertFrom-Json).instance_id
            $pid_now = (Get-Content -LiteralPath (Join-Path $dataDir 'service.json') -Raw | ConvertFrom-Json).pid
            Stop-Process -Id $pid_now -Force -ErrorAction SilentlyContinue
            $report.crashes_injected++
            Start-Sleep -Milliseconds 400
            $probe = Invoke-Cli @('log', '--host', 'soak', '--session', "recover-$i", '--cwd', $projectDir,
                '--outcome', "after crash $($report.crashes_injected)")
            if ($probe.ExitCode -eq 0) { $report.writes_ok++; $expected++ } else { $report.writes_failed++; $report.failures += "recovery write failed: $($probe.Err)" }
            try {
                $after = (Get-Content -LiteralPath (Join-Path $dataDir 'service.json') -Raw | ConvertFrom-Json).instance_id
                $live = Invoke-RestMethod -Uri "$((Get-Content -LiteralPath (Join-Path $dataDir 'service.json') -Raw | ConvertFrom-Json).api_url)/api/health" -TimeoutSec 5 -DisableKeepAlive
                if ($after -ne $before -and $live.status -eq 'ok') { $report.recoveries_ok++ } else { $report.recoveries_failed++; $report.failures += "recovery did not produce a new healthy instance at crash $($report.crashes_injected)" }
            } catch { $report.recoveries_failed++; $report.failures += "recovery health failed: $($_.Exception.Message)" }
            Say "crash $($report.crashes_injected) injected; recovered instance=$($report.recoveries_ok)/$($report.recoveries_failed) failed"
        }
        if ($i % 20 -eq 0) {
            $backupFile = Join-Path $run ("backup-$i.gmbackup")
            $export = Invoke-Bounded (Resolve-Path $BackupExe).Path @('export','--data-dir',$dataDir,'--output',$backupFile) 120
            if ($export.ExitCode -eq 0) { $report.backups_ok++ } else { $report.backups_failed++; $report.failures += "backup export failed at write $i (exit=$($export.ExitCode) timedout=$($export.TimedOut))" }
            $verify = Invoke-Bounded (Resolve-Path $BackupExe).Path @('verify',$backupFile) 120
            if ($verify.ExitCode -ne 0) { $report.failures += "backup verify failed at write $i (exit=$($verify.ExitCode) timedout=$($verify.TimedOut))" }
            $restoreDir = Join-Path $run ("restore-$i")
            New-Item -ItemType Directory -Path $restoreDir -Force | Out-Null
            $restore = Invoke-Bounded (Resolve-Path $BackupExe).Path @('restore','--input',$backupFile,'--data-dir',$restoreDir) 180
            if ($restore.ExitCode -eq 0) {
                $report.restores_ok++
                # Count records inside the restored copy through its own service.
                $restoreLog = Join-Path $run ("restore-$i-service.log")
                $cmd = '/c ""' + (Resolve-Path $ServiceExe).Path + '" --data-dir "' + $restoreDir + '" > "' + $restoreLog + '" 2>&1"'
                Start-Process -FilePath 'cmd.exe' -ArgumentList $cmd -WindowStyle Hidden | Out-Null
                $deadline = (Get-Date).AddSeconds(20)
                $restored = $null
                while ((Get-Date) -lt $deadline -and -not $restored) {
                    if (Test-Path (Join-Path $restoreDir 'service.json')) {
                        try {
                            $ri = Get-Content -LiteralPath (Join-Path $restoreDir 'service.json') -Raw | ConvertFrom-Json
                            $rr = Invoke-RestMethod -Uri "$($ri.api_url)/api/v1/search" -Method Post -ContentType 'application/json' `
                                -Body ([System.Text.Encoding]::UTF8.GetBytes('{"scope":"all","include_retracted":true}')) -TimeoutSec 5
                            $restored = $rr.total
                        } catch { }
                    }
                    Start-Sleep -Milliseconds 200
                }
                if ($null -ne $restored) {
                    if ($restored -lt $expected) { $report.failures += "restored copy has $restored records but $expected were written" }
                    Say "backup $i verified; restored copy holds $restored records"
                } else { $report.failures += "restored copy did not answer searches" }
                Get-CimInstance Win32_Process -Filter "Name='graph-memory-service.exe'" |
                    Where-Object { $_.CommandLine -and $_.CommandLine -like "*$restoreDir*" } |
                    ForEach-Object { Stop-Process -Id $_.ProcessId -Force -ErrorAction SilentlyContinue }
                Start-Sleep -Milliseconds 200
            } else { $report.restores_failed++; $report.failures += "restore failed at write $i" }
        }
        # Heartbeat: proves the loop is alive and how far it got, without asking the service.
        try {
            @{ iteration = $i; expected_records = $expected; at = (Get-Date).ToString('o') } |
                ConvertTo-Json -Compress | Set-Content -LiteralPath (Join-Path $run 'heartbeat.json') -Encoding UTF8
        } catch { }
        Start-Sleep -Seconds $IntervalSeconds
    }
    if ($i -gt 1) { Say "iteration $($i-1) took $([int]$iterationWatch.ElapsedMilliseconds) ms" }
    $final = Api '/api/v1/search' @{ scope = 'all'; include_retracted = $true }
    $report.records_expected = $expected
    $report.records_final = $final.total
    if ($final.total -lt $expected) { $report.failures += "final library has $($final.total) records but $expected writes succeeded" }
    $report.finished = $true
}
catch {
    $report.failures += "soak aborted: $($_.Exception.Message)"
}
finally {
    $report.finished_at = (Get-Date).ToString('o')
    Get-CimInstance Win32_Process -Filter "Name='graph-memory-service.exe'" |
        Where-Object { $_.CommandLine -and $_.CommandLine -like "*$run*" } |
        ForEach-Object { Stop-Process -Id $_.ProcessId -Force -ErrorAction SilentlyContinue }
    Pop-Location
}
$report | ConvertTo-Json -Depth 4 | Set-Content -LiteralPath (Join-Path $run 'report.json') -Encoding UTF8
$report.GetEnumerator() | ForEach-Object { if ($_.Key -notin @('failures', 'started', 'finished_at')) { "{0,-22} {1}" -f $_.Key, $_.Value } }
if ($report.failures.Count -gt 0) { "FAILURES:"; $report.failures | ForEach-Object { " - $_" }; "SOAK FAILED: $(@($report.failures).Count)"; exit 1 }
if (-not $report.finished) { 'SOAK FAILED: did not finish'; exit 1 }
"SOAK PASS: $($report.records_final)/$($report.records_expected) records, $($report.crashes_injected) crashes recovered, $($report.backups_ok) backups verified, report=$(Join-Path $run 'report.json')"
