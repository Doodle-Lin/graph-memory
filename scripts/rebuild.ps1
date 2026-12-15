param(
  [switch]$Alt,          # 就地构建失败时，改构建到 src-tauri\target\next
  [switch]$SkipCheck     # 构建完不跑冒烟检查
)

# 重建三个二进制。这个项目里最常见的失败不是代码错，而是
# "文件被正在运行的会话占着"——这个脚本负责把话说清楚，并给一条能走的路。

$ErrorActionPreference = "Continue"
$repo = Split-Path $PSScriptRoot -Parent
$targetDebug = Join-Path $repo "src-tauri\target\debug"
$bins = @("graph-memory-service", "mcp_server", "graph-memory-cli")

function Get-Holders {
  $holders = @()
  foreach ($name in @("graph-memory-service", "mcp_server", "graph-memory-cli", "GraphMemory.Desktop")) {
    Get-Process -Name $name -ErrorAction SilentlyContinue | ForEach-Object {
      if ($_.Path -and $_.Path.StartsWith($targetDebug, [StringComparison]::OrdinalIgnoreCase)) {
        $holders += $_
      }
    }
  }
  return $holders
}

function Build-To([string]$targetDir) {
  $args = @("build", "--manifest-path", "src-tauri/Cargo.toml", "--locked", "--no-default-features")
  foreach ($b in $bins) { $args += @("--bin", $b) }
  if ($targetDir) { $args += @("--target-dir", $targetDir) }
  Write-Host ("cargo " + ($args -join " ")) -ForegroundColor DarkGray
  $out = & cargo @args 2>&1
  $code = $LASTEXITCODE
  # 用 Write-Host 输出：如果走管道，这些行会被当成函数的返回值，
  # 调用方拿到的就不是单个退出码而是"一堆行 + 码"的数组（这轮就是这么误判的）。
  $out | Select-String -Pattern "Finished|^error|failed to remove|Compiling graph-memory" |
    ForEach-Object { Write-Host ("  " + $_.Line.Trim()) }
  return $code
}

Push-Location $repo
Write-Host "重建任务中心二进制" -ForegroundColor Cyan

$code = Build-To $null

if ($code -ne 0) {
  $holders = Get-Holders
  if ($holders.Count -gt 0) {
    Write-Host ""
    Write-Host "构建失败：这些进程正占用 target\debug 里的文件" -ForegroundColor Yellow
    foreach ($h in $holders) {
      $started = try { $h.StartTime.ToString("MM-dd HH:mm") } catch { "?" }
      Write-Host ("  PID {0,-6} {1,-22} 启动于 {2}" -f $h.Id, $h.Name, $started)
    }
    Write-Host ""
    Write-Host "  · 退出这些宿主会话（Claude Code / Codex / 桌面版）后重跑本脚本，是最干净的做法；"
    Write-Host "  · 或者用 -Alt 构建到 src-tauri\target\next，不影响正在运行的进程。"
  } else {
    Write-Host ""
    Write-Host "构建失败，但没有找到占用 target\debug 的进程——这大概是代码问题，看上面的报错。" -ForegroundColor Red
  }

  if (-not $Alt) { Pop-Location; exit 1 }

  Write-Host ""
  Write-Host "改为构建到 src-tauri\target\next（首次会全量编译，约 1-2 分钟）" -ForegroundColor Cyan
  $code = Build-To (Join-Path $repo "src-tauri\target\next")
  if ($code -ne 0) { Write-Host "备用目录也构建失败。" -ForegroundColor Red; Pop-Location; exit 1 }
  $targetDebug = Join-Path $repo "src-tauri\target\next\debug"
  Write-Host ""
  Write-Host "新构建在这里：$targetDebug" -ForegroundColor Green
  Write-Host "换过去的方法（需要先退出占用的会话）："
  Write-Host "  Move-Item src-tauri\target\next\debug\* src-tauri\target\debug\ -Force"
  Write-Host "  或者让宿主/启动脚本直接指向 target\next\debug。"
  $nextSize = [math]::Round(((Get-ChildItem (Join-Path $repo "src-tauri\target\next") -Recurse -File -ErrorAction SilentlyContinue | Measure-Object Length -Sum).Sum) / 1GB, 1)
  Write-Host ("这是全量编译目录（约 {0} GB）；换过去或验证完之后可以整个删掉：Remove-Item src-tauri\target\next -Recurse -Force" -f $nextSize) -ForegroundColor DarkGray
} else {
  Write-Host "构建完成。" -ForegroundColor Green
}

# 复核：文件时间是不是刚更新过（避免"cargo 说 Finished，文件其实没换"）
$fresh = @()
foreach ($b in $bins) {
  $exe = Join-Path $targetDebug "$b.exe"
  if (Test-Path $exe) {
    $f = Get-Item $exe
    $ageMin = [math]::Round(((Get-Date) - $f.LastWriteTime).TotalMinutes, 1)
    $fresh += [pscustomobject]@{ 文件 = "$b.exe"; 大小MB = [math]::Round($f.Length / 1MB, 1); 分钟前 = $ageMin }
  } else {
    $fresh += [pscustomobject]@{ 文件 = "$b.exe"; 大小MB = "缺失"; 分钟前 = "-" }
  }
}
$fresh | Format-Table -AutoSize | Out-String -Width 60 | Write-Host

$stale = @($fresh | Where-Object { $_.分钟前 -is [double] -and $_.分钟前 -gt 30 })
if ($stale.Count -gt 0 -and -not $Alt) {
  Write-Host "注意：上面这些文件不是刚构建的（可能仍被占用）。" -ForegroundColor Yellow
}

if (-not $SkipCheck) {
  Write-Host "冒烟检查：服务能否起来并回应 /api/v2/doctor" -ForegroundColor Cyan
  $py = (Get-Command python -ErrorAction SilentlyContinue)
  $probe = Join-Path $targetDebug "graph-memory-service.exe"
  if (Test-Path $probe) {
    $tmp = Join-Path $env:TEMP ("gm-rebuild-" + [guid]::NewGuid().ToString("N").Substring(0, 8))
    New-Item -ItemType Directory -Force $tmp | Out-Null
    $l = [System.Net.Sockets.TcpListener]::new([System.Net.IPAddress]::Loopback, 0)
    $l.Start(); $port = ($l.LocalEndpoint).Port; $l.Stop()
    $svc = Start-Process -FilePath $probe -ArgumentList @("--data-dir", $tmp, "--port", "$port") -PassThru -WindowStyle Hidden
    $ok = $false
    for ($i = 0; $i -lt 60; $i++) {
      Start-Sleep -Milliseconds 250
      try { $null = Invoke-RestMethod "http://127.0.0.1:$port/api/v2/doctor" -TimeoutSec 2; $ok = $true; break } catch { }
    }
    if ($ok) { Write-Host "  ✓ 服务起来并能回应体检接口" -ForegroundColor Green }
    else { Write-Host "  ✗ 服务没能启动" -ForegroundColor Red }
    if (-not $svc.HasExited) { Stop-Process -Id $svc.Id -Force -ErrorAction SilentlyContinue }
    Start-Sleep -Milliseconds 300
    Remove-Item $tmp -Recurse -Force -ErrorAction SilentlyContinue
    if (-not $ok) { Pop-Location; exit 1 }
  }
}

Pop-Location
exit 0
