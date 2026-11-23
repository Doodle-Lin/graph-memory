# Upgrade/rollback drill on a throwaway install.
#
# Redirects LOCALAPPDATA into a temp tree so scripts/upgrade-local-install.ps1 is exercised end to
# end (apply, board verification, rollback) without touching the real install, the real work
# library, or any running host. Child output goes through `cmd /c ... > log` because a PowerShell
# pipeline or `Start-Process -Wait` waits for the whole process tree, and the service the script
# starts never exits on its own.
[CmdletBinding()]
param(
    [string]$SourceDir = 'artifacts\desktop-p6a',
    [string]$BackupAssembly = 'src-tauri\target\debug\graph-memory-backup.exe',
    [string]$ServiceExe = 'src-tauri\target\debug\graph-memory-service.exe'
)

$ErrorActionPreference = 'Stop'
$repo = Split-Path $PSScriptRoot -Parent
Push-Location $repo
$root = Join-Path $env:TEMP ('gm-drill-' + [guid]::NewGuid().ToString('N'))
$localAppData = Join-Path $root 'LocalAppData'
$versionDir = Join-Path $localAppData 'GraphMemory\versions\1.0.0'
$dataDir = Join-Path $localAppData 'GraphMemory\workspace-v1'
$results = [ordered]@{}
$service = $null
function Say([string]$text) { Write-Host "DRILL $text" }
function Run-Upgrade([string]$extra, [string]$log) {
    $upgrade = Join-Path $repo 'scripts\upgrade-local-install.ps1'
    $line = 'powershell -NoProfile -ExecutionPolicy Bypass -File "' + $upgrade + '" ' + $extra +
        ' -DataDir "' + $dataDir + '" -Version 1.0.0 -SourceDir "' + (Resolve-Path $SourceDir).Path +
        '" -BackupAssembly "' + (Resolve-Path $BackupAssembly).Path + '" > "' + $log + '" 2>&1'
    Say "running: $extra"
    cmd /c $line
    Say "exit=$LASTEXITCODE log=$log"
    if (Test-Path $log) { return (Get-Content -LiteralPath $log -Raw) }
    return ''
}
try {
    New-Item -ItemType Directory -Path $versionDir -Force | Out-Null
    New-Item -ItemType Directory -Path $dataDir -Force | Out-Null
    Say 'creating a throwaway library'
    $service = Start-Process -FilePath $ServiceExe -ArgumentList @('--data-dir', $dataDir) -PassThru -WindowStyle Hidden
    $deadline = (Get-Date).AddSeconds(40)
    while (-not (Test-Path (Join-Path $dataDir 'service.json')) -and (Get-Date) -lt $deadline) { Start-Sleep -Milliseconds 200 }
    Start-Sleep -Milliseconds 600
    $info = Get-Content -LiteralPath (Join-Path $dataDir 'service.json') -Raw | ConvertFrom-Json
    $project = Invoke-RestMethod -Uri "$($info.api_url)/api/v1/projects" -Method Post -ContentType 'application/json' -Body (@{name = 'drill'; directory = 'E:\drill' } | ConvertTo-Json) -TimeoutSec 5
    $today = (Get-Date).ToString('yyyy-MM-dd')
    $body = @{memory_scope = 'project'; project_id = $project.id; event_id = 'drill-1'; kind = 'work_log'; title = 'drill'; content = 'drill record'; work_log = @{date = $today; utc_offset = '+08:00'; status = 'in_progress'; outcome = 'drill record'; next_steps = @('none') } } | ConvertTo-Json -Depth 5
    Invoke-RestMethod -Uri "$($info.api_url)/api/v1/memories" -Method Post -ContentType 'application/json' -Body $body -TimeoutSec 5 | Out-Null
    Stop-Process -Id $service.Id -Force
    [void]$service.WaitForExit(5000)
    $service = $null
    Say 'library seeded'

    Copy-Item -Path (Join-Path $SourceDir '*') -Destination $versionDir -Recurse -Force
    $marker = Join-Path $versionDir 'old-build-marker.txt'
    Set-Content -LiteralPath $marker -Value 'old build' -Encoding UTF8
    # The drill copies the same source build in, so without perturbation the "old" and "new" hashes
    # would be equal and both hash assertions would pass no matter what the scripts did. The desktop
    # executable is never started by the drill (only the service is), so appending a byte is safe.
    $desktop = Join-Path $versionDir 'GraphMemory.Desktop.exe'
    [IO.File]::AppendAllText($desktop, 'drill-old-build')
    $oldDesktop = (Get-FileHash $desktop).Hash
    $newDesktop = (Get-FileHash (Join-Path $SourceDir 'GraphMemory.Desktop.exe')).Hash
    if ($oldDesktop -eq $newDesktop) { throw 'drill setup failed: old and new build hashes are identical' }

    $env:LOCALAPPDATA = $localAppData
    # A backup recorded for a different version must never be picked by rollback.
    $wrong = Join-Path $localAppData 'GraphMemory\upgrade-backups\p6-99991231-000000'
    New-Item -ItemType Directory -Path (Join-Path $wrong 'install') -Force | Out-Null
    Set-Content -LiteralPath (Join-Path $wrong 'version.txt') -Value '9.9.9' -Encoding UTF8
    Copy-Item -LiteralPath (Join-Path $versionDir 'GraphMemory.Desktop.exe') -Destination (Join-Path $wrong 'install\GraphMemory.Desktop.exe') -Force

    $dry = Run-Upgrade '' (Join-Path $root 'dry.log')
    $results['dry-run did not replace files'] = ((Get-FileHash (Join-Path $versionDir 'GraphMemory.Desktop.exe')).Hash -eq $oldDesktop)

    $apply = Run-Upgrade '-Apply' (Join-Path $root 'apply.log')
    $results['apply reported success'] = ($apply -match 'UPGRADE OK')
    $results['apply verified a live board'] = ($apply -match 'board: total_active=1')
    $results['apply replaced the build'] = ((Get-FileHash (Join-Path $versionDir 'GraphMemory.Desktop.exe')).Hash -eq $newDesktop)

    $rollback = Run-Upgrade '-Rollback' (Join-Path $root 'rollback.log')
    $results['rollback reported success'] = ($rollback -match 'rolled back')
    $results['rollback ignored the other version'] = ($rollback -match 'p6-(?!99991231)' -and $rollback -notmatch '99991231')
    $results['rollback restored the previous build'] = ((Get-FileHash (Join-Path $versionDir 'GraphMemory.Desktop.exe')).Hash -eq $oldDesktop)
    $results['rollback kept the marker file'] = (Test-Path -LiteralPath $marker)
    $results['rollback verified a live board'] = ($rollback -match 'board: total_active=1')
}
catch {
    $results['drill ran to completion'] = $false
    Say "failed: $($_.Exception.Message)"
}
finally {
    # Keep the child logs when the drill fails: deleting them made every failure unexplainable.
    $failed = @($results.GetEnumerator() | Where-Object { $_.Value -ne $true })
    if ($failed.Count -gt 0) {
        $keep = Join-Path (Join-Path $repo 'artifacts') ('drill-failure-' + (Get-Date -Format 'yyyyMMdd-HHmmss'))
        New-Item -ItemType Directory -Path $keep -Force | Out-Null
        foreach ($name in @('dry.log', 'apply.log', 'rollback.log')) {
            $from = Join-Path $root $name
            if (Test-Path -LiteralPath $from) { Copy-Item -LiteralPath $from -Destination (Join-Path $keep $name) -Force }
        }
        $results.GetEnumerator() | ForEach-Object { "$($_.Key)=$($_.Value)" } |
            Set-Content -LiteralPath (Join-Path $keep 'results.txt') -Encoding UTF8
        Say "kept failure evidence in $keep"
    }
    if ($service -and -not $service.HasExited) { Stop-Process -Id $service.Id -Force -ErrorAction SilentlyContinue }
    Get-CimInstance Win32_Process -Filter "Name='graph-memory-service.exe'" |
        Where-Object { $_.CommandLine -and $_.CommandLine -like "*$root*" } |
        ForEach-Object { Stop-Process -Id $_.ProcessId -Force -ErrorAction SilentlyContinue }
    Start-Sleep -Milliseconds 500
    Remove-Item Env:LOCALAPPDATA -ErrorAction SilentlyContinue
    try { Remove-Item -LiteralPath $root -Recurse -Force } catch { }
    Pop-Location
}
$failed = @($results.GetEnumerator() | Where-Object { $_.Value -ne $true } | ForEach-Object { $_.Key })
foreach ($item in $results.GetEnumerator()) { "{0,-40} {1}" -f $item.Key, $(if ($item.Value -eq $true) { 'PASS' } else { 'FAIL' }) }
if ($failed.Count -gt 0) { "DRILL FAILED: " + ($failed -join ', '); exit 1 }
"DRILL PASS: $($results.Count) checks"
