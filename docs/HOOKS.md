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

## 一条命令接入（推荐，Claude Code + Codex）

装完 Graph Memory 后**没有任何宿主会自动写入**，所以看板上只剩旧库迁来的笔记。把"自动写入"变成一条命令，而不是手工编辑 4 个配置文件：

```powershell
.\scripts\install-host-hooks.ps1                 # 演练（默认）：只打印将要做出的精确修改
.\scripts\install-host-hooks.ps1 -Apply          # 写入；写前备份 <file>.bak-YYYYMMDD-HHMMSS
.\scripts\install-host-hooks.ps1 -Uninstall      # 只移除它自己加的那一条
.\scripts\install-host-hooks.ps1 -Hosts codex    # 只做一个宿主（默认 claude,codex）
```

它做的事（全部可预期）：

| 宿主 | 目标文件 | 改动 | 反向 |
| --- | --- | --- | --- |
| Claude Code | `~/.claude/settings.json` | `hooks.Stop` 里加一条 `{"hooks":[{"type":"command","command":"powershell … graph-memory-hook.ps1 -HostName claude-code"}]}` | 只删这一条 |
| Codex | `~/.codex/config.toml` | 追加 `[[hooks.Stop]]` + `[[hooks.Stop.hooks]]`（`type="command"`、`timeout=30`、`statusMessage`） | 只删这一段 |
| DSH | — | **不写文件**，只打印插件安装说明（插件要人工启用） | — |
| ZCode | — | **不写文件**，只打印一行式命令 | — |

要点：

- **默认 `-DryRun`**：不加 `-Apply` 就只打印将要插入的片段（Claude 的片段是紧凑一行，就是最终插进文件的那串字符），一个字节都不写。`-Apply` 与 `-Uninstall` 同时给会直接报错；`-DryRun` 可与它们并存，此时仍然只演练。
- **只做最小文本拼接，不重新格式化你的文件**：不把 JSON 解析后又整份重写、不重排缩进、不转义中文；`-Uninstall` 把插入的那段原文整段剪掉，所以文件**回到字节完全一致**（文件被外部重新格式化过时退回结构化删除，可能留下空的 `hooks` 容器）。文件是 UTF-16 或带 BOM 的 UTF-8，会保持原编码。
- **幂等**：已经有等价的 Graph Memory 钩子时输出 `action: exists` 并跳过，不产生第二份备份。已有钩子但路径不同（例如升级后换了安装目录）会输出 `action: exists-different` 并**不修改**，先 `-Uninstall` 再 `-Apply` 即可换成当前路径。
- **保留其它内容**：其它键、你已有的 `Stop` 钩子、Codex 的 `notify`（本机被 computer-use 占用）与 `mcp_servers` 表都不动。
- **拒绝猜测**：JSON 不合法、`hooks` 不是对象、`hooks.Stop` 不是数组 → 退出码 3，文件一个字节不改。Codex 那个 `[[hooks.Stop]]` 段里如果有你手写的其它行，`-Uninstall` 会输出 `action: manual` 让你手工删，不会整段删掉。
- **不打印也不复制密钥**：只读你要改的那个配置文件、只回显自己插入的片段；不会碰 `%LOCALAPPDATA%\GraphMemory\workspace-v1`（遇到就拒绝写入）。
- 退出码：0 正常（含演练）；2 参数错误；3 拒绝修改；4 找不到 `graph-memory-hook.ps1`。

参数：`-HookScript <路径>` 指定要接的 hook（默认用**本脚本同目录**的 `graph-memory-hook.ps1`；仓库里的脚本和安装目录里的 hook 都可以，安装目录里 hook 与 `graph-memory-cli.exe` 同目录，CLI 会被自动发现）；`-ServiceUrl http://127.0.0.1:<端口>` 把服务地址写进命令（桌面用 `--service-url` 或临时数据目录时**必须带**，否则钩子写进别的库，看板看不见）；`-PowerShellExe pwsh` 让宿主改调 PowerShell 7；`-ProfileRoot D:\tmp\home`（别名 `-Home`）换一个用户目录，测试与演示用它才不会动你真实配置。

> `graph-memory-hook.ps1`、`graph-memory-log.ps1`、`install-host-hooks.ps1` 与 `gm.cmd` 都随安装包分发（1.0.0 起），装完即可在安装目录直接运行，要从仓库 `scripts\` 取；想接安装目录里的 hook 就加 `-HookScript "$env:LOCALAPPDATA\GraphMemory\versions\1.0.0\graph-memory-hook.ps1"`（CLI 会自动在旁边找到）。

装完先自测一遍（用临时目录，不碰真实配置）：

```powershell
python -X utf8 scripts\test-host-hooks-installer.py
```

### 装完后怎么确认真的写进去了

1. `$env:GM_HOOK_DEBUG = 1`（只用于排查，不必长期开）。
2. 在宿主里跑一轮真实任务，让它触发一次回合结束（`Stop`）。
3. 看 `%LOCALAPPDATA%\GraphMemory\hook-failures\debug.log`：应有一行 `host=… session=… cwd=… cli=… api=… exit=0`；失败会另写同目录 `<日期>.log`（钩子永远 `exit 0`，"没报错"不等于"写成功"）。
4. 打开桌面首页：对应项目出现卡片，来源显示"来自 <宿主>"；目录没匹配到任何项目时进"未归属收件箱（项目待确认）"。
5. 一条都没出现时按顺序查：钩子里的路径是否存在 → `graph-memory-cli.exe` 是否在安装目录 → hook 与 MCP 是否指向同一个 `GM_SERVICE_DIR` / `GM_API_URL`。

Codex 额外一步：用户层钩子默认 `Untrusted`，第一次要在 Codex TUI 里批准一次（批准后写入 `hooks.state`），否则事件不会触发。

## 接 Claude Code（手工方式，等价于上面的安装器）

在 `~/.claude/settings.json`（或项目级 `.claude/settings.json`）里加 `Stop` hook。**桌面端的"一键接入"只写 MCP 段、不写 hooks**；hooks 要么用上面的 `install-host-hooks.ps1 -Apply`（推荐），要么手工加这一条：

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
$cli = "$env:LOCALAPPDATA\GraphMemory\versions\1.0.0\graph-memory-cli.exe"   # 换成你的安装目录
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

- Claude Code（含 VS Code 扩展）与 Codex 的 `Stop` 钩子可以一条命令装上（见上）；**DSH 的插件仍需人工启用**，ZCode 没有任何已核实的钩子能力，两者只能用一行式命令手写。
- hook 是"回合结束"触发，不是"任务完成"触发：一天里会产生多条 `in_progress`。同会话同日同结论会被 `event_id` 去重，但换了结论就会各记一条。
- 摘要来自 transcript 的最后一段文本，不是结构化结论；质量不如模型主动 `memory_write`。
- 脱敏是正则，不可能穷尽；transcript 里出现未匹配形态的凭据仍可能入库。不要把含密钥的对话当作安全场景。
- 本地任何进程都能调这个服务，hook 不改变这一点；它不是认证机制。

## 排查：hook 明明执行了却没写进库

把环境变量 GM_HOOK_DEBUG=1 设上再跑一次，hook 会把每一次执行（宿主、会话、cwd、解析到的 CLI、服务地址、退出码与输出）追加到 %LOCALAPPDATA%\\GraphMemory\\hook-failures\\debug.log。失败（非零退出）仍然写同目录的按日期文件。
