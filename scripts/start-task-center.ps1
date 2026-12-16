<#
  任务中心界面启动器：起一个本地服务，用同一个源托管 web/ 界面，然后打开浏览器。

  为什么需要它：graph-memory-service.exe 在 src-tauri\target\debug\ 下，不在 PATH 里，
  直接敲命令会报"无法识别"。

  用法：
    .\scripts\start-task-center.ps1              # 默认端口 8752，数据在 %LOCALAPPDATA%\GraphMemory\workspace-v1
    .\scripts\start-task-center.ps1 -Port 8800
    .\scripts\start-task-center.ps1 -DataDir C:\tmp\tc -NoBrowser

  停止：关闭这个窗口，或 Ctrl+C。
#>
param(
  [int]$Port = 8752,
  [string]$DataDir = "",
  [switch]$NoBrowser
)

$ErrorActionPreference = "Stop"
$repo = Split-Path $PSScriptRoot -Parent
$exe = Join-Path $repo "src-tauri\target\debug\graph-memory-service.exe"
$web = Join-Path $repo "web"

if (-not (Test-Path $exe)) {
  Write-Host "找不到服务二进制：" -ForegroundColor Red
  Write-Host "  $exe"
  Write-Host ""
  Write-Host "先构建一次（需要 Rust MSVC 工具链）："
  Write-Host "  cargo build --manifest-path src-tauri/Cargo.toml --no-default-features --bin graph-memory-service"
  exit 1
}
if (-not (Test-Path (Join-Path $web "index.html"))) {
  Write-Host "找不到界面文件：$web\index.html" -ForegroundColor Red
  exit 1
}
# 默认必须和 MCP / CLI 用同一个库（service_discovery 里也是这个目录）。
# 之前这里默认是 TaskCenter\ui-dev，结果界面看的是一个空库、AI 写进另一个库——两边永远对不上。
if (-not $DataDir) { $DataDir = Join-Path $env:LOCALAPPDATA "GraphMemory\workspace-v1" }
New-Item -ItemType Directory -Force $DataDir | Out-Null

# 交互入口复用后台任务服务；无浏览器模式保留原生服务，供独立部署使用。
if (-not $NoBrowser) {
  & python (Join-Path $PSScriptRoot "team\server.py") --data-dir $DataDir --port $Port
  exit $LASTEXITCODE
}
$svcJson = Join-Path $DataDir "service.json"

# 端口被占就交给系统分配（0），从 service.json 里读回真实地址
$listener = $null
try {
  $listener = [System.Net.Sockets.TcpListener]::new([System.Net.IPAddress]::Loopback, $Port)
  $listener.Start(); $listener.Stop()
} catch {
  Write-Host "端口 $Port 被占用，改由系统分配。" -ForegroundColor Yellow
  $Port = 0
}

$svcArgs = @("--data-dir", $DataDir, "--web-root", $web, "--port", $Port)
$proc = Start-Process -FilePath $exe -ArgumentList $svcArgs -PassThru -WindowStyle Hidden

# 等 service.json 出现并读回 api_url
$apiUrl = $null
for ($i = 0; $i -lt 60; $i++) {
  Start-Sleep -Milliseconds 250
  if (Test-Path $svcJson) {
    try {
      $info = Get-Content $svcJson -Raw | ConvertFrom-Json
      if ($info.api_url -and $info.pid -eq $proc.Id) { $apiUrl = $info.api_url; break }
    } catch { }
  }
  if ($proc.HasExited) { break }
}

if (-not $apiUrl) {
  Write-Host "服务没能启动。数据目录：$DataDir" -ForegroundColor Red
  if ($proc.HasExited) { Write-Host "  退出码：$($proc.ExitCode)" }
  exit 1
}

Write-Host ""
Write-Host "  任务中心已启动" -ForegroundColor Green
Write-Host "  界面   $apiUrl/"
Write-Host "  数据   $DataDir"
Write-Host "  进程   $($proc.Id)（关闭本窗口即停止）"
Write-Host ""

if (-not $NoBrowser) { Start-Process "$apiUrl/" }

try { Wait-Process -Id $proc.Id } finally {
  if (-not $proc.HasExited) { Stop-Process -Id $proc.Id -Force -ErrorAction SilentlyContinue }
}
