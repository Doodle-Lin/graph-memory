#!/usr/bin/env pwsh
[CmdletBinding()]
param(
    [string]$Dotnet = 'dotnet',
    [string]$Python = 'python'
)

$ErrorActionPreference = 'Stop'
Set-StrictMode -Version Latest

$repo = Split-Path $PSScriptRoot -Parent

# Console test harnesses. These are plain console apps invoked with "dotnet run";
# they are deliberately not run with "dotnet test". Adjust the project paths here if
# the repository layout changes.
$setupTestProject  = 'tests/Desktop.Setup.Tests'
$editorTestProject = 'tests/Desktop.Editor.Tests'

$publishDir = Join-Path $repo 'artifacts/ci-desktop'
$desktopExe = Join-Path $publishDir 'GraphMemory.Desktop.exe'

function Invoke-Native {
    [CmdletBinding()]
    param(
        [Parameter(Mandatory = $true)][string]$Label,
        [Parameter(Mandatory = $true)][string]$FilePath,
        [string[]]$CommandArgs = @()
    )

    Write-Host "==> $Label"
    Write-Host "    $FilePath $($CommandArgs -join ' ')"
    & $FilePath @CommandArgs
    $exitCode = $LASTEXITCODE
    if ($exitCode -ne 0) {
        throw "$Label failed with exit code $exitCode"
    }
}

foreach ($tool in @($Dotnet, $Python)) {
    if (-not (Get-Command $tool -ErrorAction SilentlyContinue)) {
        throw "Required command not found on PATH: $tool"
    }
}

# Snapshot and clear inherited GM_* configuration so the contract can never pick up a
# developer machine's settings. Everything is restored in the finally block below.
$savedEnvironment = @{}
$processEnvironment = [System.Environment]::GetEnvironmentVariables([System.EnvironmentVariableTarget]::Process)
foreach ($name in @($processEnvironment.Keys)) {
    if ($name -like 'GM_*') {
        $savedEnvironment[$name] = [string]$processEnvironment[$name]
        Remove-Item -LiteralPath "Env:$name"
    }
}
Write-Host "Cleared $($savedEnvironment.Count) inherited GM_* environment variable(s)."

Push-Location $repo
try {
    Write-Host "Repository: $repo"

    Invoke-Native -Label 'Rust: build headless binaries' -FilePath 'cargo' -CommandArgs @(
        'build',
        '--manifest-path', 'src-tauri/Cargo.toml',
        '--locked',
        '--no-default-features',
        '--bin', 'graph-memory-service',
        '--bin', 'mcp_server',
        '--bin', 'graph-memory-backup',
        '--bin', 'graph-memory-cli'
    )

    Invoke-Native -Label 'Rust: library tests' -FilePath 'cargo' -CommandArgs @(
        'test',
        '--manifest-path', 'src-tauri/Cargo.toml',
        '--locked',
        '--no-default-features',
        '--lib'
    )

    Invoke-Native -Label 'Desktop: publish self-contained win-x64' -FilePath $Dotnet -CommandArgs @(
        'publish',
        'desktop/GraphMemory.Desktop/GraphMemory.Desktop.csproj',
        '-r', 'win-x64',
        '--self-contained', 'true',
        '-o', $publishDir,
        '--nologo'
    )

    Invoke-Native -Label 'Python: headless service tests' -FilePath $Python -CommandArgs @(
        '-X', 'utf8', 'tests/test_headless_service.py'
    )

    Invoke-Native -Label 'Python: live backup CLI tests' -FilePath $Python -CommandArgs @(
        '-X', 'utf8', 'tests/test_backup_cli.py'
    )

    Invoke-Native -Label 'P4 recall quality gate' -FilePath $Python -CommandArgs @(
        '-X', 'utf8', 'tests/eval/run_eval.py', '--exe', 'src-tauri/target/debug/graph-memory-service.exe',
        '--out-dir', 'artifacts/ci-eval', '--check-p4'
    )
    Invoke-Native -Label 'False recall probes' -FilePath $Python -CommandArgs @(
        '-X', 'utf8', 'tests/eval/check_false_recall.py', '--exe', 'src-tauri/target/debug/graph-memory-service.exe'
    )

    Invoke-Native -Label 'Python: work log and hook CLI tests' -FilePath $Python -CommandArgs @(
        '-X', 'utf8', 'tests/test_work_logs.py'
    )

    Invoke-Native -Label 'Python: hook CLI and Claude hook script' -FilePath $Python -CommandArgs @(
        '-X', 'utf8', 'tests/test_cli_log.py'
    )

    Invoke-Native -Label 'Setup console tests' -FilePath $Dotnet -CommandArgs @(
        'run', '--project', $setupTestProject, '-c', 'Release'
    )

    Invoke-Native -Label 'Build editor test harness' -FilePath $Dotnet -CommandArgs @(
        'build', $editorTestProject, '-c', 'Release', '--nologo'
    )
    # Run the built harness directly and require its terminal completion marker.
    # A zero launcher exit alone must not count as completion of the UI suite.
    $editorOutput = & $Dotnet (Join-Path $repo 'tests/Desktop.Editor.Tests/bin/Release/net10.0/Desktop.Editor.Tests.dll') 2>&1
    $editorExit = $LASTEXITCODE
    $editorOutput | ForEach-Object { Write-Host $_ }
    if ($editorExit -ne 0 -or (($editorOutput -join "`n") -notmatch 'PASS [0-9]+ editor checks')) {
        throw "Editor suite did not complete successfully (exit $editorExit)"
    }

    # Upgrade and rollback are release-critical and were unverified until this drill existed; it
    # runs against a throwaway LOCALAPPDATA tree, never the real install.
    Invoke-Native -Label 'Upgrade and rollback drill' -FilePath 'powershell' -CommandArgs @(
        '-NoProfile', '-ExecutionPolicy', 'Bypass', '-File', 'scripts/rollback-drill.ps1', '-SourceDir', $publishDir
    )
    # Deterministic visual evidence: the real window is rendered headless at both client sizes and
    # every frame must be produced, so a layout regression that hides a control fails here.
    Invoke-Native -Label 'Build visual harness' -FilePath $Dotnet -CommandArgs @(
        'build', 'tests/Desktop.Visual.Tests', '-c', 'Release', '--nologo'
    )
    # DSH plugin logic: fake cordis context -> real hook script -> record in an isolated service.
    # It owns its service and data directory; installing the bundle in a profile is not involved.
    Invoke-Native -Label 'Host hook installer (temp home, no real config)' -FilePath 'python' -CommandArgs @('-X','utf8','scripts/test-host-hooks-installer.py')

    Invoke-Native -Label 'DSH plugin turn/end simulation' -FilePath 'node' -CommandArgs @('tests/simulate-dsh-plugin.mjs')
    # Compressed soak: real service, real CLI writes, injected crashes, backup+restore under load.
    # The three-day run uses the same script with -Minutes 4320; CI proves the harness end to end.
    Invoke-Native -Label 'Soak (1 minute, crashes and backup/restore under load)' -FilePath 'powershell' -CommandArgs @(
        '-NoProfile', '-ExecutionPolicy', 'Bypass', '-File', 'scripts/soak.ps1',
        '-Minutes', '1', '-IntervalSeconds', '1', '-CrashEverySeconds', '20', '-OutDir', 'artifacts/ci-soak'
    )
    Invoke-Native -Label 'Backfill project-root resolution' -FilePath 'python' -CommandArgs @('-X','utf8','scripts/test-backfill-root.py')

    Invoke-Native -Label 'First-run walkthrough (empty library to first record)' -FilePath $Dotnet -CommandArgs @(
        'tests/Desktop.Visual.Tests/bin/Release/net10.0/Desktop.Visual.Tests.dll', '--first-run',
        (Join-Path $repo 'src-tauri/target/debug/graph-memory-cli.exe'),
        (Join-Path $repo 'src-tauri/target/debug/graph-memory-service.exe'),
        'artifacts/visual-headless'
    )
    Invoke-Native -Label 'Desktop visual frames (5 views x 2 sizes)' -FilePath $Dotnet -CommandArgs @(
        'tests/Desktop.Visual.Tests/bin/Release/net10.0/Desktop.Visual.Tests.dll',
        'src-tauri/target/debug/graph-memory-service.exe', 'artifacts/visual-headless'
    )
    if (-not (Test-Path -LiteralPath $desktopExe -PathType Leaf)) {
        throw "Published desktop executable not found: $desktopExe"
    }
    $smokeDataDir = Join-Path ([System.IO.Path]::GetTempPath()) ('gm-desktop-smoke-' + [guid]::NewGuid().ToString('N'))
    New-Item -ItemType Directory -Path $smokeDataDir -Force | Out-Null
    Write-Host "==> Desktop smoke test (data dir: $smokeDataDir)"

    # WinExe: wait for the process and check its exit code explicitly.
    $smokeOut = Join-Path $publishDir 'smoke.stdout.log'
    $smokeError = Join-Path $publishDir 'smoke.stderr.log'
    $smoke = Start-Process -FilePath $desktopExe -ArgumentList @('--smoke-test', '--data-dir', ('"{0}"' -f $smokeDataDir)) -Wait -PassThru -WindowStyle Hidden -RedirectStandardOutput $smokeOut -RedirectStandardError $smokeError
    Get-Content -LiteralPath $smokeOut, $smokeError
    if ($smoke.ExitCode -ne 0) {
        throw "Desktop smoke test failed with exit code $($smoke.ExitCode)"
    }

    Write-Host 'Windows v1 contract: PASS'
}
finally {
    Pop-Location
    foreach ($name in @($savedEnvironment.Keys)) {
        Set-Item -LiteralPath "Env:$name" -Value $savedEnvironment[$name]
    }
    if ($savedEnvironment.Count -gt 0) {
        Write-Host "Restored $($savedEnvironment.Count) GM_* environment variable(s)."
    }
}
