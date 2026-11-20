# 宿主 hook 自动写入（Claude Code 起步）

目标：任务告一段落时自动写一条工作日志，**不依赖模型在对话里主动调用 MCP**。链路是

```
宿主 hook 事件 → scripts/graph-memory-hook.ps1 → graph-memory-cli.exe log → 本机服务 /api/v1/memories
```

模型是否调用 `memory_write` 取决于它自己；hook 则在事件发生时由宿主触发，所以这条路不要求模型配合。代价是 hook 只能看到宿主给它的数据（会话 id、工作目录、transcript），摘要质量低于模型主动总结。

## 为什么需要 CLI 而不是直接调 MCP

MCP 是给模型用的协议；hook 是进程。`graph-memory-cli.exe` 走服务的 REST 接口，天然幂等（`event_id`）、有超时、有退出码，失败只写本地日志，不会卡住宿主。

## 一条日志是怎么产生的

1. hook 把事件 JSON 写到脚本 stdin；脚本取 `session_id`、`cwd`、`transcript_path`。
2. 脚本从 transcript 末尾 200 行里找**最后一条 assistant 文本**，脱敏（`sk-…`、`Bearer …`、`api_key=`、`token=`、cookie）后压成单行，最多 600 字。
3. CLI 用 `cwd` 调 `POST /api/v1/attribution` 解析项目：
   - 命中 → 写进该项目；
   - 没命中 → 调 `POST /api/v1/projects/inbox`，写进"未归属收件箱（项目待确认）"，并在正文首行写 `项目待确认（目录未匹配任何项目）`。**不猜项目。**
4. `event_id = wl1:{host}:{session}:{project}:{date}:{outcome 的 sha256 前 8 位}`：同一次重试复用同一个 id（服务会重放原结果），换了结论、换了天、换了宿主就是新记录。
5. `kind=work_log`，`status` 默认 `in_progress`（hook 无法判断任务是否真的完成，不谎报 `completed`），`date` 用本机当天、`utc_offset` 用本机当前偏移。

## 接 Claude Code

在 `~/.claude/settings.json`（或项目级 `.claude/settings.json`）里加 `Stop` hook。**Graph Memory 不会自动改你的宿主配置**，桌面"一键接入"只写 MCP 段，不写 hooks：

```json
{
  "hooks": {
    "Stop": [
      {
        "hooks": [
          {
            "type": "command",
            "command": "powershell -NoProfile -ExecutionPolicy Bypass -File \"E:\\workspace\\graph-memory\\scripts\\graph-memory-hook.ps1\""
          }
        ]
      }
    ]
  }
}
```

- 终端的 Claude Code 与 VS Code 扩展共用同一套 hooks；官方说明见 [Claude Code hooks](https://code.claude.com/docs/en/hooks.md)。
- 脚本会自动在 `GM_CLI_EXE`、自身同目录、`artifacts/desktop/`、`PATH` 里找 `graph-memory-cli.exe`；也可以显式传 `-CliExe`。
- 机器上只有 Windows PowerShell 时用 `powershell`，装了 PowerShell 7 可换成 `pwsh`。脚本本身两种都能跑；文件是 UTF-8 **带 BOM**，否则 Windows PowerShell 会按 ANSI 解码中文而报语法错误。
- 服务地址沿用与 MCP 相同的发现规则：`GM_SERVICE_DIR` + `service.json`，或 `GM_API_URL`。要让 hook 和 Agent 写到**同一个工作库**，两者必须指向同一个 `GM_SERVICE_DIR`。

## 验证这一条是否真的生效

```powershell
$cli = "$env:LOCALAPPDATA\GraphMemory\versions\0.4.0\graph-memory-cli.exe"   # 换成你的安装目录
$hook = "<仓库或安装目录>\scripts\graph-memory-hook.ps1"

# 1. 只解析、不写库：仓库自带 sample-claude-hook.json（合成 payload，不含真实内容）
Get-Content .\scripts\sample-claude-hook.json -Raw | powershell -NoProfile -File $hook -DryRun

# 2. 演练一次写入（--dry-run 只打印请求体），确认归属到哪个项目
& $cli log --host claude-code --session demo --cwd . --outcome "演练" --dry-run

# 3. 真写一条，然后在桌面"正在做"或记忆列表里确认
& $cli log --host claude-code --session demo --cwd . --outcome "接入 hook 后第一条自动日志" --json
```

失败排查：`%LOCALAPPDATA%\GraphMemory\hook-failures\<日期>.log` 会记录 CLI 退出码与 stderr 原文；hook 永远返回 0，所以"没报错"不等于"写成功"，要看这个文件或桌面里的记录。

## 边界与已知限制

- 只覆盖 Claude Code（含 VS Code 扩展）。DSH、Codex、ZCode 的事件钩子仍未接入。
- hook 是"回合结束"触发，不是"任务完成"触发：一天里会产生多条 `in_progress`。同会话同日同结论会被 `event_id` 去重，但换了结论就会各记一条。
- 摘要来自 transcript 的最后一段文本，不是结构化结论；质量不如模型主动 `memory_write`。
- 脱敏是正则，不可能穷尽；transcript 里出现未匹配形态的凭据仍可能入库。不要把含密钥的对话当作安全场景。
- 本地任何进程都能调这个服务，hook 不改变这一点；它不是认证机制。

## 排查：hook 明明执行了却没写进库

把环境变量 GM_HOOK_DEBUG=1 设上再跑一次，hook 会把每一次执行（宿主、会话、cwd、解析到的 CLI、服务地址、退出码与输出）追加到 %LOCALAPPDATA%\\GraphMemory\\hook-failures\\debug.log。失败（非零退出）仍然写同目录的按日期文件。
