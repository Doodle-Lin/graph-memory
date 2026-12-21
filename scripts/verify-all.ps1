param(
  [switch]$SkipRust,
  [switch]$SkipDocs,
  [switch]$SkipUi,
  [switch]$Extended,
  [switch]$AllowStaleBuild,
  [string]$Python = "",
  [string]$BuildDir = ""
)

# 一条命令跑完全部验证：任何一项失败，整体就失败。
# -Extended 追加新工作台/值守/修复/看护与真实 Chrome 冒烟（约多 5 分钟）。
# 这里只做编排，判断逻辑都在各自的脚本里——不要在编排层再写一套规则。

$ErrorActionPreference = "Continue"
$repo = Split-Path $PSScriptRoot -Parent
$script:results = @()

# 指错构建目录比想象中常见：跑了半天，其实测的是一份没有新接口的旧二进制，
# 而报错通常长成 "no v2 route for ..." 这种看不懂的样子。所以先验新鲜度。
function Get-NewestSourceTime([string]$root) {
  $src = Join-Path $root "src-tauri\src"
  $items = @()
  if (Test-Path $src) { $items += Get-ChildItem $src -Recurse -File -Include *.rs -ErrorAction SilentlyContinue }
  $cargo = Join-Path $root "src-tauri\Cargo.toml"
  if (Test-Path $cargo) { $items += Get-Item $cargo }
  if (-not $items.Count) { return $null }
  return ($items | Sort-Object LastWriteTime -Descending | Select-Object -First 1).LastWriteTime
}

function Test-BuildFresh([string]$dir) {
  $problems = @()
  $newest = Get-NewestSourceTime $repo
  if (-not $newest) { return $problems }
  foreach ($b in @("mcp_server", "graph-memory-service", "graph-memory-cli")) {
    $exe = Join-Path $dir "$b.exe"
    if (-not (Test-Path $exe)) { $problems += "$b.exe 不存在"; continue }
    if ((Get-Item $exe).LastWriteTime -lt $newest) { $problems += "$b.exe 比 src/ 里的代码旧" }
  }
  return $problems
}

function Resolve-Python {
  if ($Python) { return $Python }
  foreach ($candidate in @("python", "py")) {
    $cmd = Get-Command $candidate -ErrorAction SilentlyContinue
    if ($cmd) { return $cmd.Source }
  }
  return $null
}

$py = Resolve-Python
if (-not $py) {
  Write-Host "找不到 python，无法跑 Python 侧验证（用 -Python <路径> 指定）" -ForegroundColor Red
  exit 1
}

function Run-Step([string]$name, [string]$detail, [scriptblock]$body) {
  Write-Host ""
  Write-Host "== $name ==  $detail" -ForegroundColor Cyan
  $sw = [Diagnostics.Stopwatch]::StartNew()
  & $body
  $code = $LASTEXITCODE
  $sw.Stop()
  $script:results += [pscustomobject]@{
    Name = $name; Code = $code; Seconds = [math]::Round($sw.Elapsed.TotalSeconds, 1)
  }
}

Push-Location $repo

if (-not $SkipRust) {
  Run-Step "cargo test" "库单元测试（状态机、并发、投影、备份…）" {
    cargo test --manifest-path src-tauri/Cargo.toml --locked --no-default-features --lib 2>&1 |
      Select-String -Pattern "^test result|FAILED|^error" | ForEach-Object { "  " + $_.Line.Trim() }
  }
}

if ($BuildDir) {
  $stale = Test-BuildFresh $BuildDir
  if ($stale.Count -gt 0) {
    if ($AllowStaleBuild) {
      Write-Host ""
      Write-Host "警告：指定的构建目录不是最新的（$($stale -join '；')），按 -AllowStaleBuild 继续。" -ForegroundColor Yellow
    } else {
      Write-Host ""
      Write-Host "指定的构建目录不是最新的：" -ForegroundColor Red
      foreach ($s in $stale) { Write-Host "  · $s" -ForegroundColor Red }
      Write-Host ""
      Write-Host "  先重建：.\scripts\rebuild.ps1 -Alt     （或者去掉 -BuildDir，直接用 src-tauri\target\debug）" -ForegroundColor Yellow
      Write-Host "  确认无所谓就加 -AllowStaleBuild。" -ForegroundColor Yellow
      exit 1
    }
  }
  $env:GM_BUILD_DIR = $BuildDir
}

Run-Step "verify-task-center" "三期能力 + 新用户路径（真起服务、真写文件）" {
  & $py (Join-Path $PSScriptRoot "verify-task-center.py") 2>&1 | Select-Object -Last 2 | ForEach-Object { "  " + $_ }
}

Run-Step "verify-task-mcp" "MCP 五个任务工具（真走 stdio）" {
  & $py (Join-Path $PSScriptRoot "verify-task-mcp.py") 2>&1 | Select-Object -Last 2 | ForEach-Object { "  " + $_ }
}

# 独立构建目录只服务 MCP 那一步：target\debug\mcp_server.exe 常被宿主会话占着。
# 界面步骤必须回到 target\debug，否则会跑在一份可能过期的构建上（这里踩过一次）。
if ($BuildDir) { Remove-Item env:GM_BUILD_DIR -ErrorAction SilentlyContinue }

Run-Step "verify-team" "AI 员工全链路 + 协作最小链路（真起服务，假终端值守）" {
  & $py (Join-Path $PSScriptRoot "verify-team.py") 2>&1 | Select-Object -Last 2 | ForEach-Object { "  " + $_ }
}

if (-not $SkipUi) {
  Run-Step "verify-team-ui" "AI 员工页：成果清单/空态、分工-讨论-复核、按钮审核（隔离服务）" {
    & $py (Join-Path $PSScriptRoot "verify-team-ui.py") 2>&1 | Select-Object -Last 2 | ForEach-Object { "  " + $_ }
  }
  Run-Step "verify-worktree" "员工隔离 worktree 脚本（临时 git 仓库）" {
    & $py (Join-Path $PSScriptRoot "verify-worktree.py") 2>&1 | Select-Object -Last 2 | ForEach-Object { "  " + $_ }
  }
  Run-Step "verify-first-run-ui" "新用户五步（真浏览器，界面点到底）" {
    & $py (Join-Path $PSScriptRoot "verify-first-run-ui.py") 2>&1 | Select-Object -Last 30 | ForEach-Object { "  " + $_ }
  }
  Run-Step "verify-ui-flows" "其余界面行为：键盘 / 恢复 / 解绑 / 周报 / 批量接入" {
    & $py (Join-Path $PSScriptRoot "verify-ui-flows.py") 2>&1 | Select-Object -Last 30 | ForEach-Object { "  " + $_ }
  }
  Run-Step "verify-offline-recovery" "服务先坏后好：页面自己恢复（假服务 503 → 正常）" {
    & $py (Join-Path $PSScriptRoot "verify-offline-recovery.py") 2>&1 | Select-Object -Last 2 | ForEach-Object { "  " + $_ }
  }
  Run-Step "verify-v1-memories" "v1 记忆卡（只读、撤回的不展示）" {
    & $py (Join-Path $PSScriptRoot "verify-v1-memories.py") 2>&1 | Select-Object -Last 12 | ForEach-Object { "  " + $_ }
  }
  Run-Step "patch-selftest" "改文件的工具自己先被验证（改不到必须报错）" {
    & $py (Join-Path $PSScriptRoot "patch-selftest.py") 2>&1 | Select-Object -Last 1 | ForEach-Object { "  " + $_ }
  }
}

if ($Extended) {
  if (-not $SkipUi) {
    Run-Step "verify-browser" "浏览器验收的真实 Chrome 冒烟（正例/反例/溢出/站外请求；缺 Playwright 跳过）" {
      & $py (Join-Path $PSScriptRoot "verify-browser.py") 2>&1 | Select-Object -Last 2 | ForEach-Object { "  " + $_ }
    }
    Run-Step "verify-team-only" "独立工作台：组队、交付、继续修改与 6 人并行网页" {
      & $py (Join-Path $PSScriptRoot "verify-team-only.py") 2>&1 | Select-Object -Last 2 | ForEach-Object { "  " + $_ }
    }
    Run-Step "verify-portfolio" "项目工作台：目录观测、进度汇总、外部上报与冲突" {
      & $py (Join-Path $PSScriptRoot "verify-portfolio.py") 2>&1 | Select-Object -Last 2 | ForEach-Object { "  " + $_ }
    }
  }
  Run-Step "verify-duty" "自动值守：恢复、额度、重启与停用（假工具）" {
    & $py (Join-Path $PSScriptRoot "verify-duty.py") 2>&1 | Select-Object -Last 2 | ForEach-Object { "  " + $_ }
  }
  Run-Step "verify-repair-tree" "修复副本：独立 worktree 暂存与可选测试" {
    & $py (Join-Path $PSScriptRoot "verify-repair-tree.py") 2>&1 | Select-Object -Last 2 | ForEach-Object { "  " + $_ }
  }
  Run-Step "verify-supervisor" "登录看护：单实例、服务恢复与关闭（不改启动项）" {
    & $py (Join-Path $PSScriptRoot "verify-supervisor.py") 2>&1 | Select-Object -Last 2 | ForEach-Object { "  " + $_ }
  }
}

if (-not $SkipDocs) {
  Run-Step "check-docs" "文档表格 / 链接 / 围栏" {
    & $py (Join-Path $PSScriptRoot "check-docs.py") 2>&1 | Select-Object -Last 1 | ForEach-Object { "  " + $_ }
  }
  Run-Step "check-repo" "脚本依赖都已入库；没有写死本机路径" {
    & $py (Join-Path $PSScriptRoot "check-repo.py") 2>&1 | Select-Object -Last 1 | ForEach-Object { "  " + $_ }
  }
  Run-Step "check-hook" "提交钩子装了没有、装的是不是仓库里这份" {
    & $py (Join-Path $PSScriptRoot "check-hook.py") 2>&1 | Select-Object -Last 1 | ForEach-Object { "  " + $_ }
  }
  Run-Step "check-clone" "从提交 clone 一份出来，确认别人拿到也能用" {
    & $py (Join-Path $PSScriptRoot "check-clone.py") 2>&1 | Select-Object -Last 1 | ForEach-Object { "  " + $_ }
  }
}

Pop-Location

Write-Host ""
Write-Host "== 汇总 ==" -ForegroundColor Cyan
foreach ($r in $script:results) {
  $mark = if ($r.Code -eq 0) { "[OK]" } else { "[!!]" }
  $color = if ($r.Code -eq 0) { "Green" } else { "Red" }
  Write-Host ("  {0} {1,-22} {2,6}s  exit={3}" -f $mark, $r.Name, $r.Seconds, $r.Code) -ForegroundColor $color
}

$failed = @($script:results | Where-Object { $_.Code -ne 0 })
Write-Host ""
if ($failed.Count -eq 0) {
  Write-Host ("全部通过（{0} 项）。" -f $script:results.Count) -ForegroundColor Green
  exit 0
} else {
  Write-Host ("{0} 项失败：{1}" -f $failed.Count, ($failed.Name -join ", ")) -ForegroundColor Red
  if ($failed.Name -contains "verify-task-mcp" -and -not $BuildDir) {
    Write-Host "  提示：verify-task-mcp 用的是 src-tauri\target\debug 里的二进制。" -ForegroundColor Yellow
    Write-Host "        如果它们正被宿主会话占用而没更新，用 -BuildDir <另一份构建目录> 再跑。" -ForegroundColor Yellow
  }
  exit 1
}
