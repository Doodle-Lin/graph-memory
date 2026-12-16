# 安装/卸载 git pre-commit 钩子。
#
# 为什么需要它：检查存在不等于检查会执行。脚本里的 check-docs / check-repo 只要人记得跑
# 就迟早会忘；装成钩子以后，提交这一步会替你记得。钩子只跑"几秒能完成且失败一定是真问题"
# 的两项，完整九项仍在 scripts/verify-all.ps1。
#
#   .\scripts\install-git-hooks.ps1          # 安装
#   .\scripts\install-git-hooks.ps1 -Remove  # 卸载
#   .\scripts\install-git-hooks.ps1 -Check   # 只看装没装
[CmdletBinding()]
param(
    [switch]$Remove,
    [switch]$Check
)

$ErrorActionPreference = 'Stop'

$repo = Split-Path $PSScriptRoot -Parent
$gitDir = Join-Path $repo '.git'
if (-not (Test-Path -LiteralPath $gitDir)) {
    throw "找不到 .git：这不是 git 工作区（$repo）"
}
$target = Join-Path $gitDir 'hooks\pre-commit'
$source = Join-Path $PSScriptRoot 'git-hooks\pre-commit'

if ($Check) {
    if (Test-Path -LiteralPath $target) {
        $same = (Get-FileHash -LiteralPath $target).Hash -eq (Get-FileHash -LiteralPath $source).Hash
        Write-Host ("已安装" + $(if ($same) { "（与仓库里的版本一致）" } else { "（**与仓库里的版本不同**，建议重装）" }))
        exit $(if ($same) { 0 } else { 1 })
    }
    Write-Host "未安装"
    exit 0
}

if ($Remove) {
    if (Test-Path -LiteralPath $target) {
        Remove-Item -LiteralPath $target -Force
        Write-Host "已卸载 pre-commit 钩子"
    } else {
        Write-Host "本来就没装"
    }
    exit 0
}

New-Item -ItemType Directory -Force (Split-Path $target -Parent) | Out-Null
# 强制 LF：sh 钩子带 CRLF 会以 "command not found" 失败，而且只在别人机器上才会出现。
# .gitattributes 已经保证检出后是 LF，这里再兜一次，防止复制的源本身被改成 CRLF。
$text = [IO.File]::ReadAllText($source, [Text.Encoding]::UTF8) -replace "`r`n", "`n"
[IO.File]::WriteAllText($target, $text, (New-Object System.Text.UTF8Encoding($false)))
Write-Host "已安装 pre-commit：提交前会跑 check-docs 与 check-repo（约 3 秒，失败则拦下提交）"
Write-Host "临时跳过：git commit --no-verify"
