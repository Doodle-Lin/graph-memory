param(
  [switch]$Apply,
  [switch]$IncludeBuildCache,   # 连 src-tauri\target\next 和 %TEMP%\gm-target 一起清理
  [int]$KeepHours = 2           # 比这个新的临时目录不动（可能正被另一个脚本用着）
)

# 清理开发过程留下的临时目录与构建缓存。
# 默认只列出来，加 -Apply 才删；真实数据目录永远不碰。

$ErrorActionPreference = "Continue"
$temp = $env:TEMP
$repo = Split-Path $PSScriptRoot -Parent
$realData = Join-Path $env:LOCALAPPDATA "GraphMemory"

function Get-DirSize([string]$path) {
  $null = $null
  $sum = (Get-ChildItem $path -Recurse -File -ErrorAction SilentlyContinue | Measure-Object Length -Sum).Sum
  if (-not $sum) { return 0 }
  return [math]::Round($sum / 1MB, 1)
}

function Test-Protected([string]$path) {
  # 真实数据目录里的任何东西都不在清理范围：宁可少删，不可误删。
  $full = [System.IO.Path]::GetFullPath($path)
  $guard = [System.IO.Path]::GetFullPath($realData)
  return $full.StartsWith($guard, [StringComparison]::OrdinalIgnoreCase)
}

$targets = @()

foreach ($d in Get-ChildItem $temp -Directory -Filter 'gm-*' -ErrorAction SilentlyContinue) {
  $age = ((Get-Date) - $d.LastWriteTime).TotalHours
  $isBuild = $d.Name -eq 'gm-target'
  if ($age -lt $KeepHours) { continue }
  if ($isBuild -and -not $IncludeBuildCache) { continue }
  $targets += [pscustomobject]@{ Path = $d.FullName; MB = (Get-DirSize $d.FullName); Why = $(if ($isBuild) { "独立构建缓存（verify-all -BuildDir 用）" } else { "临时目录" }) }
}

$next = Join-Path $repo "src-tauri\target\next"
if ((Test-Path $next) -and $IncludeBuildCache) {
  $targets += [pscustomobject]@{ Path = $next; MB = (Get-DirSize $next); Why = "rebuild.ps1 -Alt 的全量编译目录" }
}

foreach ($d in Get-ChildItem (Join-Path $repo "scripts") -Directory -Filter '__pycache__' -ErrorAction SilentlyContinue) {
  $targets += [pscustomobject]@{ Path = $d.FullName; MB = (Get-DirSize $d.FullName); Why = "Python 缓存" }
}

$targets = $targets | Sort-Object MB -Descending
$total = [math]::Round((($targets | Measure-Object MB -Sum).Sum) / 1024, 2)
Write-Host "可清理：" -ForegroundColor Cyan
$targets | Select-Object -First 15 | ForEach-Object {
  "  {0,8:N1} MB  {1}" -f $_.MB, $_.Why
  Write-Host "              $($_.Path)" -ForegroundColor DarkGray
}
if ($targets.Count -gt 15) { "  …另有 $($targets.Count - 15) 项（都很小）" }
"合计 $total GB / $($targets.Count) 项"
if (-not $IncludeBuildCache) {
  "提示：加上 -IncludeBuildCache 可以把 %TEMP%\gm-target（约 5 GB）和 target\next 也算进来。"
}

if (-not $Apply) {
  ""
  Write-Host "（预览，没有删任何东西。确认后加 -Apply）" -ForegroundColor Yellow
  exit 0
}

$removed = 0
$freed = 0.0
foreach ($t in $targets) {
  if (Test-Protected $t.Path) {
    Write-Host "跳过（在真实数据目录里）：$($t.Path)" -ForegroundColor Yellow
    continue
  }
  try {
    Remove-Item $t.Path -Recurse -Force -ErrorAction Stop
    $removed++
    $freed += $t.MB
  } catch {
    Write-Host "删不掉（可能被占用）：$($t.Path)" -ForegroundColor Yellow
  }
}
""
"已清理 $removed 项，释放约 " + [math]::Round($freed / 1024, 2) + " GB。"
