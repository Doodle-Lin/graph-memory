param(
  [switch]$Apply,      # 不加就只预览，不写任何文件
  [switch]$Remove,     # 把我们加过的 hook 撤掉，别的条目不动
  [string]$SettingsPath = "",
  [string]$HostName = "claude-code"
)

# 把 task-center 的 hook 合并进宿主的 settings.json。
# 三条原则：默认只预览；已有内容一律保留；同一个 hook 不会加第二遍。

$ErrorActionPreference = "Stop"
$repo = Split-Path $PSScriptRoot -Parent
$hook = Join-Path $repo "scripts\host-hook.ps1"

function Resolve-Settings {
  param([string]$explicit)
  if ($explicit) { return $explicit }
  if ($env:GM_CLAUDE_SETTINGS) { return $env:GM_CLAUDE_SETTINGS }
  return (Join-Path $env:USERPROFILE ".claude\settings.json")
}

function New-HookCommand([string]$event) {
  return "powershell -NoProfile -ExecutionPolicy Bypass -File `"$hook`" -Event $event -HostName $HostName"
}

function Test-IsOurs($entry) {
  if (-not $entry) { return $false }
  $inner = $entry.hooks
  if (-not $inner) { return $false }
  foreach ($h in $inner) {
    if ($h.command -and ($h.command -like "*host-hook.ps1*")) { return $true }
  }
  return $false
}

$settingsPath = Resolve-Settings $SettingsPath
Write-Host "宿主配置：$settingsPath"
Write-Host "hook 脚本：$hook"
Write-Host ""

if (-not (Test-Path $hook)) {
  Write-Host "找不到 $hook —— 这份仓库不完整？" -ForegroundColor Red
  exit 1
}

# 读现有配置：不存在就当空对象；存在但解析不了就拒绝，绝不覆盖一个看不懂的文件。
$settings = $null
$existed = Test-Path $settingsPath
if ($existed) {
  $raw = Get-Content $settingsPath -Raw -Encoding utf8
  if ($raw.Trim()) {
    try { $settings = $raw | ConvertFrom-Json } catch {
      Write-Host "这个文件不是合法 JSON，我不动它：$($_.Exception.Message)" -ForegroundColor Red
      exit 1
    }
  }
}
if (-not $settings) { $settings = [pscustomobject]@{} }
if (-not $settings.PSObject.Properties["hooks"]) {
  $settings | Add-Member -NotePropertyName hooks -NotePropertyValue ([pscustomobject]@{}) -Force
}
if (-not $settings.hooks) { $settings.hooks = [pscustomobject]@{} }

$changes = @()
foreach ($event in @("SessionStart", "Stop")) {
  $list = @()
  if ($settings.hooks.PSObject.Properties[$event]) { $list = @($settings.hooks.$event) }

  $ours = @($list | Where-Object { Test-IsOurs $_ })
  if ($Remove) {
    if ($ours.Count -eq 0) { $changes += "$event：没有我们加的，跳过"; continue }
    $kept = @($list | Where-Object { -not (Test-IsOurs $_) })
    if ($kept.Count -eq 0) {
      $settings.hooks.PSObject.Properties.Remove($event)
    } else {
      $settings.hooks | Add-Member -NotePropertyName $event -NotePropertyValue $kept -Force
    }
    $changes += "$event：移除 $($ours.Count) 条"
    continue
  }

  if ($ours.Count -gt 0) { $changes += "$event：已存在，跳过"; continue }
  $entry = [pscustomobject]@{
    hooks = @([pscustomobject]@{ type = "command"; command = (New-HookCommand $(if ($event -eq "SessionStart") { "start" } else { "stop" })) })
  }
  $list = @($list) + $entry
  $settings.hooks | Add-Member -NotePropertyName $event -NotePropertyValue $list -Force
  $changes += "$event：新增 1 条"
}

$json = $settings | ConvertTo-Json -Depth 20
Write-Host "计划：" -ForegroundColor Cyan
foreach ($c in $changes) { Write-Host "  · $c" }

if (-not $Apply) {
  Write-Host ""
  Write-Host "（预览，没有写任何文件。确认无误后加 -Apply）" -ForegroundColor Yellow
  Write-Host ""
  Write-Host "合并后的 hooks："
  ($settings.hooks | ConvertTo-Json -Depth 20) -split "`n" | ForEach-Object { "  " + $_ }
  exit 0
}

# 只在真有变化时才写，避免无谓地改时间戳和产生备份。
$noop = ($changes | Where-Object { $_ -notmatch "跳过" }).Count -eq 0
if ($noop) {
  Write-Host ""
  Write-Host "配置已经是最新的，没有写任何文件。" -ForegroundColor Green
  exit 0
}

$dir = Split-Path $settingsPath -Parent
if ($dir -and -not (Test-Path $dir)) { New-Item -ItemType Directory -Force $dir | Out-Null }
if ($existed) {
  $backup = "$settingsPath.bak-" + (Get-Date -Format "yyyyMMdd-HHmmss")
  Copy-Item $settingsPath $backup -Force
  Write-Host ""
  Write-Host "原文件已备份：$backup" -ForegroundColor DarkGray
}

$tmp = "$settingsPath.tmp"
[System.IO.File]::WriteAllText($tmp, $json, (New-Object System.Text.UTF8Encoding($false)))
# 写完先自己解析一遍：写坏了就撤掉，不留一个打不开的配置。
try { $null = Get-Content $tmp -Raw | ConvertFrom-Json } catch {
  Remove-Item $tmp -Force
  Write-Host "生成的 JSON 解析失败，已放弃写入。" -ForegroundColor Red
  exit 1
}
Move-Item $tmp $settingsPath -Force
Write-Host ""
Write-Host "已写入 $settingsPath" -ForegroundColor Green
Write-Host "重启宿主（或重载配置）后生效；用 -Remove -Apply 可以撤掉。" -ForegroundColor DarkGray
