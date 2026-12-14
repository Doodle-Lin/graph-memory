param(
  [Parameter(Mandatory = $true)][ValidateSet("start", "stop")][string]$Event,
  [string]$SessionId = "",
  [string]$HostName = "unknown",
  [string]$Cwd = ""
)

# 宿主 hook：把「这次会话开始/结束」告诉任务中心。
# 判不判断有没有产出，由服务端做（看工作区有没有变动、库里有没有新日志），
# 这个脚本只负责如实上报，并且**任何失败都不阻塞宿主**——hook 挂了不该让人的会话挂。

$ErrorActionPreference = "Stop"
if (-not $Cwd) { $Cwd = (Get-Location).Path }

function Exit-Quietly($code) { exit $code }

try {
  $cli = Join-Path $PSScriptRoot "..\src-tauri\target\debug\graph-memory-cli.exe"
  if (-not (Test-Path $cli)) {
    $cli = "graph-memory-cli"
    if (-not (Get-Command $cli -ErrorAction SilentlyContinue)) { Exit-Quietly 0 }
  }

  if (-not $SessionId) {
    $key = [Convert]::ToBase64String([Text.Encoding]::UTF8.GetBytes($Cwd.ToLower()))
    $marker = Join-Path $env:TEMP ("taskcenter-session-" + ($key -replace '[\\/=+]', '') + ".txt")
    if ($Event -eq "start") {
      $SessionId = [guid]::NewGuid().ToString()
      Set-Content -Path $marker -Value $SessionId -Encoding utf8
    } else {
      if (-not (Test-Path $marker)) { Exit-Quietly 0 }
      $SessionId = (Get-Content $marker -Raw -Encoding utf8).Trim()
    }
  }

  if ($Event -eq "start") {
    & $cli task session-open --session $SessionId --cwd $Cwd --host $HostName 2>&1 | Out-Null
  } else {
    & $cli task session-close --session $SessionId 2>&1 | Out-Null
  }
} catch {
  # 静默失败：写一行本地日志方便排查，但不影响宿主。
  try {
    $log = Join-Path $env:TEMP "taskcenter-hook.log"
    Add-Content -Path $log -Value ("{0} {1} ERROR {2}" -f (Get-Date -Format o), $Event, $_.Exception.Message)
  } catch { }
}
Exit-Quietly 0
