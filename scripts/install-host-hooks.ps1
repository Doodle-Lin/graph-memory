# Turn "Graph Memory is installed" into "my hosts actually write work logs" with one command.
#
#   .\scripts\install-host-hooks.ps1                     # dry run (default): print the exact snippet
#   .\scripts\install-host-hooks.ps1 -Apply              # write it, after a timestamped backup
#   .\scripts\install-host-hooks.ps1 -Uninstall          # remove only what this script added
#   .\scripts\install-host-hooks.ps1 -Hosts codex        # one host only (default: claude,codex)
#   .\scripts\install-host-hooks.ps1 -Home D:\tmp\home   # alternate profile root (tests, demos)
#
# Why a script: the hook is the only path that writes a work log without the model remembering to
# call MCP, and hand-editing hooks.Stop in ~/.claude/settings.json is where adoption usually stops.
# The edit is kept minimal and reversible on purpose:
#   - the config file is never reformatted: the new entry is spliced in as one exact text fragment,
#     and -Uninstall removes exactly that fragment, so a file comes back byte-identical;
#   - every write is preceded by <file>.bak-YYYYMMDD-HHMMSS (a write that changes nothing makes no
#     backup and reports "exists");
#   - a file this script cannot understand (invalid JSON, unexpected shape) is refused, not guessed;
#   - it never prints or copies secret material, and refuses to touch the work library
#     (%LOCALAPPDATA%\GraphMemory\workspace-v1).
#
# The script file itself must stay UTF-8 **with BOM**: Windows PowerShell 5.1 otherwise decodes the
# Chinese output as ANSI and fails with a parse error (this repository has hit that repeatedly).
#
# Exit codes: 0 ok (dry run included); 2 bad arguments; 3 refused to edit (unreadable/invalid file);
# 4 the hook script (graph-memory-hook.ps1) could not be found.

[CmdletBinding()]
param(
    [string[]]$Hosts = @('claude', 'codex'),
    [switch]$Apply,
    [switch]$Uninstall,
    [switch]$DryRun,
    # Alternate profile root instead of $env:USERPROFILE. Tests and demos must use a temporary
    # directory: this is what keeps ~/.claude and ~/.codex untouched. The parameter cannot be
    # called $Home, because that automatic variable is read-only in PowerShell.
    [Alias('Home')][string]$ProfileRoot = '',
    # The hook to wire in. Defaults to the copy next to this script, then the installed copy.
    [string]$HookScript = '',
    # Optional explicit service address, appended to the hook command as -ServiceUrl. Needed when
    # the desktop runs against a non-default service, or the hook writes to a library the board
    # never reads.
    [string]$ServiceUrl = '',
    # Which PowerShell the *host* will call. 'powershell' (5.1) always exists on Windows.
    [ValidateSet('powershell', 'pwsh')][string]$PowerShellExe = 'powershell'
)

$ErrorActionPreference = 'Stop'
# Emit UTF-8 regardless of the console code page; the Chinese messages below would otherwise be
# mojibake in a GBK console and unreadable in a captured log.
try {
    [Console]::OutputEncoding = [System.Text.UTF8Encoding]::new($false)
    $OutputEncoding = [System.Text.UTF8Encoding]::new($false)
} catch { }

function Write-Line([string]$Text) { [Console]::Out.WriteLine($Text) }

function Exit-WithError([int]$Code, [string]$Message) {
    [Console]::Error.WriteLine('error: ' + $Message)
    exit $Code
}

# ---------------------------------------------------------------- arguments

if ($Apply -and $Uninstall) {
    Exit-WithError 2 '-Apply 与 -Uninstall 不能同时使用。'
}
$mode = 'dry-run'
if ($Apply) { $mode = 'apply' }
if ($Uninstall) { $mode = 'uninstall' }
if ($DryRun -and $mode -ne 'dry-run') {
    # -DryRun wins over -Apply/-Uninstall: the safe direction, and it makes "show me first, then
    # apply" a two-step habit instead of a mistake.
    $mode = 'dry-run'
}

# `powershell -File x.ps1 -Hosts claude,codex` binds the pair as ONE string, exactly like the
# -Next trap in graph-memory-log.ps1; split it here instead of quietly doing nothing.
$hostList = @()
foreach ($entry in $Hosts) {
    foreach ($part in ($entry -split ',')) {
        $name = $part.Trim().ToLowerInvariant()
        if (-not $name) { continue }
        if (@('claude', 'codex', 'dsh', 'zcode') -notcontains $name) {
            Exit-WithError 2 ("未知宿主 '{0}'；可用：claude, codex, dsh, zcode。" -f $name)
        }
        if ($hostList -notcontains $name) { $hostList += $name }
    }
}
if ($hostList.Count -eq 0) { $hostList = @('claude', 'codex') }

$profileRoot = $ProfileRoot
if (-not $profileRoot) { $profileRoot = $env:USERPROFILE }
if (-not $profileRoot) {
    Exit-WithError 2 '无法确定用户目录；请用 -Home 指定（例如 -Home $env:USERPROFILE）。'
}
if (-not (Test-Path -LiteralPath $profileRoot)) {
    Exit-WithError 2 ("用户目录不存在：{0}" -f $profileRoot)
}
$profileRoot = [System.IO.Path]::GetFullPath($profileRoot).TrimEnd([char[]]@('\', '/'))

# CODEX_HOME moves only the Codex config; -Home overrides both hosts so a demo cannot leak into the
# real profile through an inherited CODEX_HOME.
$codexRoot = Join-Path $profileRoot '.codex'
if (-not $ProfileRoot -and $env:CODEX_HOME) { $codexRoot = $env:CODEX_HOME }

# ---------------------------------------------------------------- path + command resolution

function Resolve-HookPath {
    if ($HookScript) {
        if (-not (Test-Path -LiteralPath $HookScript)) {
            Exit-WithError 4 ("指定的 hook 脚本不存在：{0}" -f $HookScript)
        }
        return [System.IO.Path]::GetFullPath($HookScript)
    }
    $candidates = New-Object System.Collections.ArrayList
    # Installed layout and repository layout both keep the hook next to its caller.
    $null = $candidates.Add((Join-Path $PSScriptRoot 'graph-memory-hook.ps1'))
    $versions = Join-Path $env:LOCALAPPDATA 'GraphMemory\versions'
    if (Test-Path -LiteralPath $versions) {
        foreach ($dir in (Get-ChildItem -LiteralPath $versions -Directory | Sort-Object Name -Descending)) {
            $null = $candidates.Add((Join-Path $dir.FullName 'graph-memory-hook.ps1'))
        }
    }
    foreach ($name in @('desktop', 'desktop-p6a', 'ci-desktop')) {
        $null = $candidates.Add((Join-Path (Join-Path (Split-Path $PSScriptRoot -Parent) "artifacts\$name") 'graph-memory-hook.ps1'))
    }
    foreach ($candidate in $candidates) {
        if (Test-Path -LiteralPath $candidate) { return [System.IO.Path]::GetFullPath($candidate) }
    }
    Exit-WithError 4 '找不到 graph-memory-hook.ps1；请用 -HookScript 指定（它在安装目录或仓库 scripts/ 下）。'
}

function Resolve-CliPath {
    # Mirrors Resolve-Cli inside graph-memory-hook.ps1: "beside the hook" is not enough for the
    # repository copy, which lives without the CLI but still calls the installed one.
    $beside = Join-Path (Split-Path (Resolve-HookPath) -Parent) 'graph-memory-cli.exe'
    if (Test-Path -LiteralPath $beside) { return $beside }
    if ($env:GM_CLI_EXE -and (Test-Path -LiteralPath $env:GM_CLI_EXE)) { return $env:GM_CLI_EXE }
    $versions = Join-Path $env:LOCALAPPDATA 'GraphMemory\versions'
    if (Test-Path -LiteralPath $versions) {
        foreach ($dir in (Get-ChildItem -LiteralPath $versions -Directory | Sort-Object Name -Descending)) {
            $candidate = Join-Path $dir.FullName 'graph-memory-cli.exe'
            if (Test-Path -LiteralPath $candidate) { return $candidate }
        }
    }
    foreach ($name in @('desktop', 'desktop-p6a', 'ci-desktop')) {
        $candidate = Join-Path (Join-Path (Split-Path $PSScriptRoot -Parent) "artifacts\$name") 'graph-memory-cli.exe'
        if (Test-Path -LiteralPath $candidate) { return $candidate }
    }
    $found = Get-Command 'graph-memory-cli' -ErrorAction SilentlyContinue
    if ($found) { return $found.Source }
    return ''
}

function Quote-IfNeeded([string]$Value) {
    if ($Value -match '\s') { return '"' + $Value + '"' }
    return $Value
}

function Format-HookCommand([string]$HookPath, [string]$HostName) {
    $command = '{0} -NoProfile -ExecutionPolicy Bypass -File {1} -HostName {2}' -f `
        $PowerShellExe, (Quote-IfNeeded $HookPath), $HostName
    if ($ServiceUrl) { $command += ' -ServiceUrl ' + (Quote-IfNeeded $ServiceUrl) }
    return $command
}

# ---------------------------------------------------------------- file I/O (byte-faithful)

function Read-TextDocument([string]$Path) {
    if (-not (Test-Path -LiteralPath $Path)) {
        return [pscustomobject]@{ Exists = $false; Text = ''; Encoding = 'utf8'; Bom = $false }
    }
    $bytes = [System.IO.File]::ReadAllBytes($Path)
    if ($bytes.Length -ge 3 -and $bytes[0] -eq 0xEF -and $bytes[1] -eq 0xBB -and $bytes[2] -eq 0xBF) {
        $text = [System.Text.Encoding]::UTF8.GetString($bytes, 3, $bytes.Length - 3)
        return [pscustomobject]@{ Exists = $true; Text = $text; Encoding = 'utf8'; Bom = $true }
    }
    if ($bytes.Length -ge 2 -and $bytes[0] -eq 0xFF -and $bytes[1] -eq 0xFE) {
        $text = [System.Text.Encoding]::Unicode.GetString($bytes, 2, $bytes.Length - 2)
        return [pscustomobject]@{ Exists = $true; Text = $text; Encoding = 'utf16le'; Bom = $true }
    }
    if ($bytes.Length -ge 2 -and $bytes[0] -eq 0xFE -and $bytes[1] -eq 0xFF) {
        $text = [System.Text.Encoding]::BigEndianUnicode.GetString($bytes, 2, $bytes.Length - 2)
        return [pscustomobject]@{ Exists = $true; Text = $text; Encoding = 'utf16be'; Bom = $true }
    }
    # No BOM: insist on valid UTF-8 instead of guessing an ANSI code page, because guessing is how
    # a Chinese path or note turns into replacement characters in the user's config.
    $strict = New-Object System.Text.UTF8Encoding($false, $true)
    try { $text = $strict.GetString($bytes) }
    catch { throw ("{0} 不是合法 UTF-8，未做任何修改。" -f $Path) }
    return [pscustomobject]@{ Exists = $true; Text = $text; Encoding = 'utf8'; Bom = $false }
}

function Write-TextDocument([string]$Path, [string]$Text, [string]$Encoding, [bool]$Bom) {
    try {
        Assert-SafeTarget $Path
        $parent = Split-Path -Parent $Path
        if ($parent -and -not (Test-Path -LiteralPath $parent)) {
            New-Item -ItemType Directory -Path $parent -Force | Out-Null
        }
        # WriteAllText with an encoding that decides the BOM, instead of assembling a byte array by
        # hand: the hand-assembled version used [Array]::Copy, and in one host that call terminated
        # the whole process silently with exit code 0. A config writer must never fail invisibly.
        if ($Encoding -eq 'utf16le') { $textEncoding = [System.Text.UnicodeEncoding]::new($false, $Bom) }
        elseif ($Encoding -eq 'utf16be') { $textEncoding = [System.Text.UnicodeEncoding]::new($true, $Bom) }
        else { $textEncoding = [System.Text.UTF8Encoding]::new($Bom) }
        [System.IO.File]::WriteAllText($Path, $Text, $textEncoding)
        $written = Get-Content -LiteralPath $Path -Raw -ErrorAction SilentlyContinue
        if ($null -eq $written) { throw ("写入后无法读取目标文件：{0}" -f $Path) }
    } catch { Exit-WithError 5 ("写入配置失败：{0}" -f $_.Exception.Message) }
}

function Assert-SafeTarget([string]$Path) {
    $full = [System.IO.Path]::GetFullPath($Path)
    $workspace = [System.IO.Path]::GetFullPath((Join-Path $env:LOCALAPPDATA 'GraphMemory\workspace-v1'))
    if ($full.StartsWith($workspace, [System.StringComparison]::OrdinalIgnoreCase)) {
        throw ("拒绝写入工作库：{0}" -f $full)
    }
}

function Backup-File([string]$Path) {
    $stamp = (Get-Date).ToString('yyyyMMdd-HHmmss')
    $target = $Path + '.bak-' + $stamp
    $suffix = 2
    while (Test-Path -LiteralPath $target) {
        $target = $Path + '.bak-' + $stamp + '-' + $suffix
        $suffix++
    }
    Copy-Item -LiteralPath $Path -Destination $target -Force
    if (-not (Test-Path -LiteralPath $target)) { throw ("备份失败：{0}" -f $target) }
    return $target
}

# ---------------------------------------------------------------- JSON with source positions
#
# The config file is edited by text splicing, not by parse → re-serialize: a round trip through a
# JSON object would reorder, re-indent and re-escape the user's file, and then -Uninstall could
# never give the original bytes back. This parser only records where things are.

$script:JsonSrc = ''
$script:JsonPos = 0

function Skip-JsonSpace {
    while ($script:JsonPos -lt $script:JsonSrc.Length) {
        $ch = $script:JsonSrc[$script:JsonPos]
        if ($ch -eq ' ' -or $ch -eq "`t" -or $ch -eq "`r" -or $ch -eq "`n") { $script:JsonPos++ }
        else { break }
    }
}

function Read-JsonStringToken {
    $start = $script:JsonPos
    $script:JsonPos++
    while ($script:JsonPos -lt $script:JsonSrc.Length) {
        $ch = $script:JsonSrc[$script:JsonPos]
        if ($ch -eq '\') { $script:JsonPos += 2; continue }
        if ($ch -eq '"') {
            $script:JsonPos++
            return [pscustomobject]@{ Kind = 'string'; Start = $start; End = $script:JsonPos }
        }
        $script:JsonPos++
    }
    throw ("字符串未闭合（位置 {0}）" -f $start)
}

function Read-JsonValue {
    Skip-JsonSpace
    if ($script:JsonPos -ge $script:JsonSrc.Length) { throw '文档意外结束' }
    $ch = $script:JsonSrc[$script:JsonPos]
    if ($ch -eq '{') { return (Read-JsonObject) }
    if ($ch -eq '[') { return (Read-JsonArray) }
    if ($ch -eq '"') { return (Read-JsonStringToken) }
    $start = $script:JsonPos
    while ($script:JsonPos -lt $script:JsonSrc.Length) {
        $ch = $script:JsonSrc[$script:JsonPos]
        if ($ch -eq ',' -or $ch -eq '}' -or $ch -eq ']' -or [char]::IsWhiteSpace($ch)) { break }
        $script:JsonPos++
    }
    if ($script:JsonPos -eq $start) { throw ("位置 {0} 出现无法识别的字符" -f $start) }
    return [pscustomobject]@{ Kind = 'literal'; Start = $start; End = $script:JsonPos }
}

function Read-JsonObject {
    $start = $script:JsonPos
    $script:JsonPos++
    $members = New-Object System.Collections.ArrayList
    Skip-JsonSpace
    if ($script:JsonPos -lt $script:JsonSrc.Length -and $script:JsonSrc[$script:JsonPos] -eq '}') {
        $script:JsonPos++
        return [pscustomobject]@{ Kind = 'object'; Start = $start; End = $script:JsonPos; Members = $members }
    }
    while ($true) {
        Skip-JsonSpace
        if ($script:JsonPos -ge $script:JsonSrc.Length -or $script:JsonSrc[$script:JsonPos] -ne '"') {
            throw ("位置 {0} 期望成员名" -f $script:JsonPos)
        }
        $keyStart = $script:JsonPos
        $keyToken = Read-JsonStringToken
        $keyRaw = $script:JsonSrc.Substring($keyToken.Start, $keyToken.End - $keyToken.Start)
        $key = $keyRaw | ConvertFrom-Json
        Skip-JsonSpace
        if ($script:JsonPos -ge $script:JsonSrc.Length -or $script:JsonSrc[$script:JsonPos] -ne ':') {
            throw ("位置 {0} 期望 ':'" -f $script:JsonPos)
        }
        $script:JsonPos++
        $value = Read-JsonValue
        $null = $members.Add([pscustomobject]@{
                Key = [string]$key; KeyStart = $keyStart; ValueStart = $value.Start; ValueEnd = $value.End; Value = $value
            })
        Skip-JsonSpace
        if ($script:JsonPos -ge $script:JsonSrc.Length) { throw '对象未闭合' }
        $ch = $script:JsonSrc[$script:JsonPos]
        if ($ch -eq ',') { $script:JsonPos++; continue }
        if ($ch -eq '}') {
            $script:JsonPos++
            return [pscustomobject]@{ Kind = 'object'; Start = $start; End = $script:JsonPos; Members = $members }
        }
        throw ("位置 {0} 期望 ',' 或 '}}'" -f $script:JsonPos)
    }
}

function Read-JsonArray {
    $start = $script:JsonPos
    $script:JsonPos++
    $items = New-Object System.Collections.ArrayList
    Skip-JsonSpace
    if ($script:JsonPos -lt $script:JsonSrc.Length -and $script:JsonSrc[$script:JsonPos] -eq ']') {
        $script:JsonPos++
        return [pscustomobject]@{ Kind = 'array'; Start = $start; End = $script:JsonPos; Items = $items }
    }
    while ($true) {
        $value = Read-JsonValue
        $null = $items.Add($value)
        Skip-JsonSpace
        if ($script:JsonPos -ge $script:JsonSrc.Length) { throw '数组未闭合' }
        $ch = $script:JsonSrc[$script:JsonPos]
        if ($ch -eq ',') { $script:JsonPos++; continue }
        if ($ch -eq ']') {
            $script:JsonPos++
            return [pscustomobject]@{ Kind = 'array'; Start = $start; End = $script:JsonPos; Items = $items }
        }
        throw ("位置 {0} 期望 ',' 或 ']'" -f $script:JsonPos)
    }
}

function Parse-Json([string]$Text) {
    $script:JsonSrc = $Text
    $script:JsonPos = 0
    $root = Read-JsonValue
    Skip-JsonSpace
    if ($script:JsonPos -ne $script:JsonSrc.Length) {
        throw ("位置 {0} 之后还有多余内容" -f $script:JsonPos)
    }
    return $root
}

function Get-JsonMember($Node, [string]$Key) {
    if (-not $Node -or $Node.Kind -ne 'object') { return $null }
    foreach ($member in $Node.Members) {
        if ($member.Key -eq $Key) { return $member }
    }
    return $null
}

function Get-JsonStringValue($Node) {
    $raw = $script:JsonSrc.Substring($Node.Start, $Node.End - $Node.Start)
    return [string]($raw | ConvertFrom-Json)
}

function ConvertTo-JsonStringLiteral([string]$Text) {
    $builder = New-Object System.Text.StringBuilder
    $null = $builder.Append('"')
    for ($i = 0; $i -lt $Text.Length; $i++) {
        $ch = $Text[$i]
        $code = [int]$ch
        if ($ch -eq '"') { $null = $builder.Append('\"') }
        elseif ($ch -eq '\') { $null = $builder.Append('\\') }
        elseif ($code -eq 10) { $null = $builder.Append('\n') }
        elseif ($code -eq 13) { $null = $builder.Append('\r') }
        elseif ($code -eq 9) { $null = $builder.Append('\t') }
        elseif ($code -lt 0x20) { $null = $builder.Append(('\u{0:x4}' -f $code)) }
        else { $null = $builder.Append($ch) }
    }
    $null = $builder.Append('"')
    return $builder.ToString()
}

# Removes one element/member by source span, taking exactly one adjacent comma with it. The result
# is the byte-exact inverse of an insertion made at the same place.
function Remove-JsonSpan([string]$Text, [int]$Start, [int]$End) {
    $before = $Start - 1
    while ($before -ge 0 -and [char]::IsWhiteSpace($Text[$before])) { $before-- }
    if ($before -ge 0 -and $Text[$before] -eq ',') {
        return $Text.Substring(0, $before) + $Text.Substring($End)
    }
    $after = $End
    while ($after -lt $Text.Length -and [char]::IsWhiteSpace($Text[$after])) { $after++ }
    if ($after -lt $Text.Length -and $Text[$after] -eq ',') {
        return $Text.Substring(0, $Start) + $Text.Substring($after + 1)
    }
    return $Text.Substring(0, $Start) + $Text.Substring($End)
}

# After removing our hook entry, drop the containers that only existed to hold it: an empty
# hooks.Stop array, then an empty hooks object. Without this an uninstall would leave "Stop": [].
function Remove-EmptyHookChain([string]$Text) {
    $guard = 0
    while ($guard -lt 8) {
        $guard++
        $root = $null
        try { $root = Parse-Json $Text } catch { return $Text }
        if (-not $root -or $root.Kind -ne 'object') { return $Text }
        $hooksMember = Get-JsonMember $root 'hooks'
        if (-not $hooksMember) { return $Text }
        if ($hooksMember.Value.Kind -ne 'object') { return $Text }
        $stopMember = Get-JsonMember $hooksMember.Value 'Stop'
        if ($stopMember) {
            if ($stopMember.Value.Kind -ne 'array') { return $Text }
            if ($stopMember.Value.Items.Count -gt 0) { return $Text }
            $Text = Remove-JsonSpan $Text $stopMember.KeyStart $stopMember.ValueEnd
            continue
        }
        if ($hooksMember.Value.Members.Count -eq 0) {
            $Text = Remove-JsonSpan $Text $hooksMember.KeyStart $hooksMember.ValueEnd
            continue
        }
        return $Text
    }
    return $Text
}

# ---------------------------------------------------------------- Claude Code

$script:ClaudeMarker = 'graph-memory-hook.ps1'

function Get-ClaudeHookCommands($ItemNode) {
    $commands = @()
    if (-not $ItemNode -or $ItemNode.Kind -ne 'object') { return $commands }
    $hooksMember = Get-JsonMember $ItemNode 'hooks'
    if (-not $hooksMember -or $hooksMember.Value.Kind -ne 'array') { return $commands }
    foreach ($hook in $hooksMember.Value.Items) {
        if ($hook.Kind -ne 'object') { continue }
        $commandMember = Get-JsonMember $hook 'command'
        if ($commandMember -and $commandMember.Value.Kind -eq 'string') {
            $commands += (Get-JsonStringValue $commandMember.Value)
        }
    }
    return $commands
}

function New-ClaudeDocument([string]$Command) {
    $lines = @(
        '{',
        '  "hooks": {',
        '    "Stop": [',
        '      {',
        '        "hooks": [',
        '          {',
        '            "type": "command",',
        # Parentheses matter: inside an array literal 'a' + (F) parses as two elements, which would
        # splice a stray newline into the JSON string.
        ('            "command": ' + (ConvertTo-JsonStringLiteral $Command)),
        '          }',
        '        ]',
        '      }',
        '    ]',
        '  }',
        '}'
    )
    return ($lines -join "`n") + "`n"
}

function Get-ClaudePlan([string]$Path, [string]$Command) {
    $doc = Read-TextDocument $Path
    $plan = [pscustomobject]@{
        Host = 'claude'; File = $Path; Action = ''; Detail = ''; Fragment = ''
        Changed = $false; DeleteFile = $false; Existed = $doc.Exists
        Text = $doc.Text; Encoding = $doc.Encoding; Bom = $doc.Bom
    }
    if (-not $doc.Exists -or -not $doc.Text.Trim()) {
        if ($mode -eq 'uninstall') { $plan.Action = 'not-present'; return $plan }
        $plan.Action = 'create'
        $plan.Text = New-ClaudeDocument $Command
        $plan.Fragment = $plan.Text
        $plan.Changed = $true
        return $plan
    }
    $root = $null
    try { $root = Parse-Json $doc.Text }
    catch { throw ("{0} 不是合法 JSON（{1}），未做任何修改。" -f $Path, $_.Exception.Message) }
    if (-not $root -or $root.Kind -ne 'object') {
        throw ("{0} 的顶层不是 JSON 对象，未做任何修改；请先手工修好。" -f $Path)
    }
    $hooksMember = Get-JsonMember $root 'hooks'
    if ($hooksMember -and $hooksMember.Value.Kind -ne 'object') {
        throw ("{0} 的 hooks 不是对象，未做任何修改。" -f $Path)
    }
    $stopMember = $null
    if ($hooksMember) { $stopMember = Get-JsonMember $hooksMember.Value 'Stop' }
    if ($stopMember -and $stopMember.Value.Kind -ne 'array') {
        throw ("{0} 的 hooks.Stop 不是数组，未做任何修改。" -f $Path)
    }

    $foundIndex = -1
    $foundCommand = ''
    if ($stopMember) {
        for ($i = 0; $i -lt $stopMember.Value.Items.Count; $i++) {
            $commands = @(Get-ClaudeHookCommands $stopMember.Value.Items[$i])
            foreach ($candidate in $commands) {
                if ($candidate -match [regex]::Escape($script:ClaudeMarker)) {
                    $foundIndex = $i
                    $foundCommand = $candidate
                    break
                }
            }
            if ($foundIndex -ge 0) { break }
        }
    }

    if ($foundIndex -ge 0) {
        if ($mode -ne 'uninstall') {
            if ($foundCommand -eq $Command) { $plan.Action = 'exists' }
            else {
                $plan.Action = 'exists-different'
                $plan.Detail = ("已有 Graph Memory 钩子但命令不同：{0}（未修改；先 -Uninstall 再 -Apply 可换成当前路径）" -f $foundCommand)
            }
            return $plan
        }
        $item = $stopMember.Value.Items[$foundIndex]
        $itemText = $doc.Text.Substring($item.Start, $item.End - $item.Start)
        # Removal is the exact inverse of insertion: the fragment this script inserts is searched
        # for as a literal substring, longest shape first, and cut out whole. That restores the
        # original bytes in every shape (own containers included) without guessing from structure.
        $shapes = @(
            (',' + '"hooks":{"Stop":[' + $itemText + ']}'),
            ('"hooks":{"Stop":[' + $itemText + ']}'),
            (',' + '"Stop":[' + $itemText + ']'),
            ('"Stop":[' + $itemText + ']'),
            (',' + $itemText)
        )
        foreach ($shape in $shapes) {
            if ($doc.Text.Contains($shape)) {
                $at = $doc.Text.IndexOf($shape)
                $plan.Text = $doc.Text.Remove($at, $shape.Length)
                $plan.Action = 'remove'
                $plan.Changed = $true
                return $plan
            }
        }
        # The file was reformatted since -Apply, so no exact fragment is left. Fall back to
        # structural removal, which keeps every user key but may leave an empty container behind.
        $text = Remove-JsonSpan $doc.Text $item.Start $item.End
        $text = Remove-EmptyHookChain $text
        $leftover = $null
        try { $leftover = Parse-Json $text } catch { $leftover = $null }
        if ($leftover -and $leftover.Kind -eq 'object' -and $leftover.Members.Count -eq 0) {
            # Nothing but our hook was in there: leave "never installed" instead of an empty shell.
            $plan.DeleteFile = $true
            $plan.Text = ''
        } else {
            $plan.Text = $text
        }
        $plan.Action = 'remove'
        $plan.Changed = $true
        return $plan
    }

    if ($mode -eq 'uninstall') { $plan.Action = 'not-present'; return $plan }

    $itemText = '{"hooks":[{"type":"command","command":' + (ConvertTo-JsonStringLiteral $Command) + '}]}'
    if (-not $hooksMember) {
        if ($root.Members.Count -eq 0) { $insert = '"hooks":{"Stop":[' + $itemText + ']}' }
        else { $insert = ',"hooks":{"Stop":[' + $itemText + ']}' }
        $position = $root.End - 1
    } elseif (-not $stopMember) {
        if ($hooksMember.Value.Members.Count -eq 0) { $insert = '"Stop":[' + $itemText + ']' }
        else { $insert = ',"Stop":[' + $itemText + ']' }
        $position = $hooksMember.Value.End - 1
    } elseif ($stopMember.Value.Items.Count -eq 0) {
        $insert = $itemText
        $position = $stopMember.Value.End - 1
    } else {
        $insert = ',' + $itemText
        $position = $stopMember.Value.End - 1
    }
    $plan.Action = 'insert'
    $plan.Fragment = $insert
    $plan.Text = $doc.Text.Substring(0, $position) + $insert + $doc.Text.Substring($position)
    $plan.Changed = $true
    return $plan
}

# ---------------------------------------------------------------- Codex

function ConvertTo-TomlBasicString([string]$Text) {
    $escaped = $Text -replace '\\', '\\\\'
    $escaped = $escaped -replace '"', '\"'
    return '"' + $escaped + '"'
}

function New-CodexBlock([string]$Command, [string]$NewLine) {
    # A single-quoted TOML literal string needs no escaping, so a Windows path stays readable. If
    # the path itself contains a quote, fall back to a basic string.
    if ($Command.Contains("'")) { $commandLine = 'command = ' + (ConvertTo-TomlBasicString $Command) }
    else { $commandLine = "command = '" + $Command + "'" }
    $lines = @(
        '[[hooks.Stop]]',
        '[[hooks.Stop.hooks]]',
        'type = "command"',
        $commandLine,
        'timeout = 30',
        "statusMessage = 'Graph Memory 记录工作日志'"
    )
    return ($lines -join $NewLine) + $NewLine
}

# Returns the block this script would have appended, or $null. A block is only editable when every
# non-blank line in it is one of the lines New-CodexBlock produces: an element the user edited by
# hand is reported, never rewritten.
function Find-CodexBlock([string]$Text) {
    $lines = [regex]::Split($Text, '(?<=\r\n|\n)')
    $offsets = New-Object System.Collections.ArrayList
    $position = 0
    foreach ($line in $lines) { $null = $offsets.Add($position); $position += $line.Length }
    for ($i = 0; $i -lt $lines.Count; $i++) {
        if ($lines[$i].Trim() -ne '[[hooks.Stop]]') { continue }
        $body = New-Object System.Collections.ArrayList
        $j = $i + 1
        while ($j -lt $lines.Count) {
            $trimmed = $lines[$j].Trim()
            # [[hooks.Stop.hooks]] belongs to this element; any other table header ends it.
            if ($trimmed.StartsWith('[') -and $trimmed -ne '[[hooks.Stop.hooks]]') { break }
            $null = $body.Add($j)
            $j++
        }
        $bodyText = ''
        foreach ($index in $body) { $bodyText += $lines[$index] }
        if ($bodyText -notmatch [regex]::Escape($script:ClaudeMarker)) { continue }
        $editable = $true
        $lastNonBlank = -1
        $command = ''
        foreach ($index in $body) {
            $trimmed = $lines[$index].Trim()
            if (-not $trimmed) { continue }
            $lastNonBlank = $index
            if ($trimmed -eq '[[hooks.Stop.hooks]]') { continue }
            if ($trimmed -eq 'type = "command"') { continue }
            if ($trimmed -eq 'timeout = 30') { continue }
            if ($trimmed -like "statusMessage = 'Graph Memory*") { continue }
            if ($trimmed -match ([regex]::Escape('command = ') + '.*' + [regex]::Escape($script:ClaudeMarker))) {
                $command = $trimmed.Substring(10).Trim().Trim("'").Trim('"')
                continue
            }
            $editable = $false
            break
        }
        $start = $offsets[$i]
        $end = $start
        for ($k = $i; $k -le $lastNonBlank; $k++) { $end += $lines[$k].Length }
        return [pscustomobject]@{ Start = $start; End = $end; Command = $command; Editable = $editable }
    }
    return $null
}

function Get-CodexPlan([string]$Path, [string]$Command) {
    $doc = Read-TextDocument $Path
    $plan = [pscustomobject]@{
        Host = 'codex'; File = $Path; Action = ''; Detail = ''; Fragment = ''
        Changed = $false; DeleteFile = $false; Existed = $doc.Exists
        Text = $doc.Text; Encoding = $doc.Encoding; Bom = $doc.Bom
    }
    $newLine = if ($doc.Text -match "`r`n") { "`r`n" } else { "`n" }
    if (-not $doc.Exists -or -not $doc.Text.Trim()) { $newLine = "`r`n" }
    $block = Find-CodexBlock $doc.Text
    if ($block) {
        if ($mode -ne 'uninstall') {
            if ($block.Command -eq $Command) { $plan.Action = 'exists' }
            else {
                $plan.Action = 'exists-different'
                $plan.Detail = ("已有 Graph Memory 钩子但命令不同：{0}（未修改；先 -Uninstall 再 -Apply 可换成当前路径）" -f $block.Command)
            }
            return $plan
        }
        if (-not $block.Editable) {
            $plan.Action = 'manual'
            $plan.Detail = '该 [[hooks.Stop]] 段里还有其它内容，无法安全自动删除；请手工删掉含 graph-memory-hook.ps1 的那几行。'
            return $plan
        }
        $start = $block.Start
        if ($start -ge 2 -and $doc.Text.Substring($start - 2, 2) -eq "`r`n") { $start -= 2 }
        elseif ($start -ge 1 -and $doc.Text[$start - 1] -eq "`n") { $start -= 1 }
        $text = $doc.Text.Substring(0, $start) + $doc.Text.Substring($block.End)
        if (-not $text.Trim()) {
            $plan.Action = 'remove'
            $plan.DeleteFile = $true
            $plan.Changed = $true
            return $plan
        }
        $plan.Action = 'remove'
        $plan.Text = $text
        $plan.Changed = $true
        return $plan
    }
    if ($mode -eq 'uninstall') { $plan.Action = 'not-present'; return $plan }
    $fragment = New-CodexBlock $Command $newLine
    if (-not $doc.Exists -or -not $doc.Text) {
        $plan.Text = $fragment
        $plan.Fragment = $fragment
        $plan.Action = 'create'
    } else {
        # One blank line between the existing content and the new table; -Uninstall removes exactly
        # this separator again, so the file returns to its original bytes.
        $plan.Text = $doc.Text + $newLine + $fragment
        $plan.Fragment = $newLine + $fragment
        $plan.Action = 'insert'
    }
    $plan.Changed = $true
    return $plan
}

# ---------------------------------------------------------------- apply

# A write that silently does nothing is the worst failure mode for a config tool, so every applied
# plan is read back from disk before the script is allowed to report success.
function Assert-Applied($Plan) {
    if ($Plan.DeleteFile -or $Plan.Action -eq 'remove') {
        $left = Get-Content -LiteralPath $Plan.File -Raw -ErrorAction SilentlyContinue
        if ($null -ne $left -and $left -match 'graph-memory-hook') {
            Exit-WithError 5 ("没有删掉 Graph Memory 钩子：{0} 仍包含它" -f $Plan.File)
        }
        return
    }
    if (-not (Test-Path -LiteralPath $Plan.File)) {
        Exit-WithError 5 ("写入没有生效：{0} 不存在" -f $Plan.File)
    }
    $written = Get-Content -LiteralPath $Plan.File -Raw -ErrorAction SilentlyContinue
    if ($null -eq $written -or $written -notmatch 'graph-memory-hook') {
        Exit-WithError 5 ("写入没有生效：{0} 里找不到 Graph Memory 钩子" -f $Plan.File)
    }
}

function Invoke-Plan($Plan) {
    $outcome = [pscustomobject]@{ Backup = ''; Deleted = $false }
    if ($Plan.DeleteFile) {
        if (Test-Path -LiteralPath $Plan.File) {
            Assert-SafeTarget $Plan.File
            Remove-Item -LiteralPath $Plan.File -Force
            $outcome.Deleted = $true
        }
        return $outcome
    }
    if ($Plan.Existed) { $outcome.Backup = Backup-File $Plan.File }
    Write-TextDocument $Plan.File $Plan.Text $Plan.Encoding $Plan.Bom
    return $outcome
}

function Write-Plan($Plan, $Outcome) {
    Write-Line ''
    Write-Line ('{0}  file: {1}' -f $Plan.Host, $Plan.File)
    Write-Line ('  action: {0}' -f $Plan.Action)
    if ($Plan.Detail) { Write-Line ('  note: {0}' -f $Plan.Detail) }
    if ($Plan.Fragment) {
        if ($Plan.Action -eq 'create') { Write-Line '  + (新文件全文)' }
        $fragmentLines = @($Plan.Fragment -split "`r?`n")
        # The fragment ends with a newline; printing the empty tail would look like a stray edit.
        if ($fragmentLines.Count -gt 1 -and -not $fragmentLines[$fragmentLines.Count - 1]) {
            $fragmentLines = @($fragmentLines[0..($fragmentLines.Count - 2)])
        }
        foreach ($line in $fragmentLines) {
            if ($line) { Write-Line ('  + ' + $line) } else { Write-Line '  + (空行)' }
        }
    }
    if ($Outcome -and $Outcome.Deleted) { Write-Line '  done: 文件已删除（里面只有本钩子）' }
    if ($Outcome -and $Outcome.Backup) { Write-Line ('  backup: {0}' -f $Outcome.Backup) }
    if ($Outcome -and -not $Outcome.Deleted -and $Plan.Changed) {
        if ($Plan.Action -eq 'remove') { Write-Line '  done: 已删掉插入的那一条' }
        else { Write-Line '  done: 已写入' }
    }
    if (-not $Outcome -and $Plan.Changed) { Write-Line '  (dry-run: 未写入；确认无误后加 -Apply)' }
    if ($Plan.Action -eq 'exists') { Write-Line '  done: 已存在等价的 Graph Memory 钩子，跳过' }
}

# ---------------------------------------------------------------- main

$hookPath = Resolve-HookPath
$cliPath = Resolve-CliPath

Write-Line 'Graph Memory host hook installer'
Write-Line ('  mode        : {0}' -f $mode)
Write-Line ('  hosts       : {0}' -f ($hostList -join ', '))
Write-Line ('  profile root: {0}' -f $profileRoot)
Write-Line ('  hook script : {0}' -f $hookPath)
if ($cliPath) { Write-Line ('  cli         : {0}' -f $cliPath) }
else { Write-Line '  cli         : 未找到 graph-memory-cli.exe（钩子会失败并写入 hook-failures）' }
if ($ServiceUrl) { Write-Line ('  service url : {0}' -f $ServiceUrl) }

$changed = 0
foreach ($hostName in $hostList) {
    if ($hostName -eq 'claude') {
        $command = Format-HookCommand $hookPath 'claude-code'
        try { $plan = Get-ClaudePlan (Join-Path (Join-Path $profileRoot '.claude') 'settings.json') $command }
        catch { Exit-WithError 3 $_.Exception.Message }
        $outcome = $null
        if ($mode -ne 'dry-run' -and $plan.Changed) {
            $outcome = Invoke-Plan $plan
            Assert-Applied $plan
            $changed++
        }
        Write-Plan $plan $outcome
    } elseif ($hostName -eq 'codex') {
        $command = Format-HookCommand $hookPath 'codex'
        try { $plan = Get-CodexPlan (Join-Path $codexRoot 'config.toml') $command }
        catch { Exit-WithError 3 $_.Exception.Message }
        $outcome = $null
        if ($mode -ne 'dry-run' -and $plan.Changed) {
            $outcome = Invoke-Plan $plan
            Assert-Applied $plan
            $changed++
        }
        Write-Plan $plan $outcome
        if ($plan.Action -eq 'insert' -or $plan.Action -eq 'create' -or $plan.Action -eq 'exists') {
            Write-Line '  codex: 用户层 hooks 首次启用要在 Codex TUI 里批准一次（默认 Untrusted），批准后写入 hooks.state。'
        }
    } elseif ($hostName -eq 'dsh') {
        $bundle = Join-Path (Split-Path $PSScriptRoot -Parent) 'dsh-plugins\graph-memory-hook'
        Write-Line ''
        Write-Line 'dsh  需要人工安装插件（本脚本不会改 DSH profile）:'
        if (Test-Path -LiteralPath $bundle) { Write-Line ('  bundle: {0}' -f $bundle) }
        else { Write-Line '  bundle: dsh-plugins/graph-memory-hook（在仓库里）' }
        Write-Line '  1) 在 DSH 里启用该插件 bundle，重启会话；插件订阅 turn/end 后自动写入。'
        Write-Line '  2) 还没装插件时，用一行式命令写：'
        Write-Line ('     powershell -NoProfile -ExecutionPolicy Bypass -File {0} -HostName dsh -Outcome "<本次结论>" -Cwd "<工作目录>" -Session $env:DSH_SESSION_ID' -f (Quote-IfNeeded $hookPath))
        Write-Line '  installer: manual-only（未写入任何文件）'
    } elseif ($hostName -eq 'zcode') {
        Write-Line ''
        Write-Line 'zcode  没有可自动写入的钩子（未核实其 hook 能力）:'
        Write-Line ('  回合结束时手动调用：powershell -NoProfile -ExecutionPolicy Bypass -File {0} -HostName zcode -Outcome "<本次结论>" -Cwd "<工作目录>" -Session "<会话标识>"' -f (Quote-IfNeeded $hookPath))
        Write-Line '  installer: manual-only（未写入任何文件）'
    }
}

Write-Line ''
if ($mode -eq 'dry-run') {
    Write-Line '以上是将会发生的精确修改；本次未写入任何文件。确认无误后用 -Apply。'
} else {
    Write-Line ('完成：{0} 个目标有改动。' -f $changed)
}

Write-Line ''
Write-Line '验证这一条是否真的生效：'
Write-Line '  1) 设 $env:GM_HOOK_DEBUG = 1（只影响排查，不需要长期开着）。'
Write-Line '  2) 在宿主里跑一轮真实任务，让它触发一次回合结束（Stop）。'
Write-Line '  3) 看 %LOCALAPPDATA%\GraphMemory\hook-failures\debug.log：应有一行 host=… cwd=… exit=0；'
Write-Line '     失败会写同目录的 <日期>.log（钩子永远 exit 0，"没报错"不等于"写成功"）。'
Write-Line '  4) 打开桌面首页：对应项目应出现卡片，来源显示"来自 <宿主>"；目录没匹配到项目时进"未归属收件箱"。'
Write-Line '  5) 一条都没出现时按顺序查：钩子里的路径是否存在、graph-memory-cli.exe 是否在安装目录、'
Write-Line '     hook 与 MCP 是否指向同一个 GM_SERVICE_DIR / GM_API_URL。'

exit 0
