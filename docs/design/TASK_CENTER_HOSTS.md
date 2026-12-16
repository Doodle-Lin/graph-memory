# 任务中心 · 宿主接入（S2 现状）

> 2026-11-26。目标：任何 AI 工具接手本项目目录后，**干完一段活能自己把状态写回来**，需要时还能新建任务。
> 工具面见 [API v2 §4.2](TASK_CENTER_API_V2.md)，指令见 [任务中心技能](../../skills/task-center/SKILL.md)。

## 1. 一个必须先满足的前提

MCP server（`mcp_server.exe`）只是个转发层，它要知道**服务在哪**（同一套解析在 `managed_api_base`，见 `src-tauri/src/service_discovery.rs`）：

- 认 `GM_API_URL`（首选）；
- 没有它时按 `GM_SERVICE_DIR` 找 `service.json`（不设就用默认的 `%LOCALAPPDATA%\GraphMemory\workspace-v1`），核对 `instance_id` / `protocol_version` / `data_dir` 一致后才用；
- 再退回 `~/.graph-memory/port` 里的旧端口（最后兜底 `127.0.0.1:9121`）；
- 都没有就用 `GM_SERVICE_EXE`（不设则用同目录的 `graph-memory-service.exe`）**自己拉起一个服务**。

实测过的坑：宿主不传 `GM_API_URL` 时，`task_resolve` 会连到**另一个（通常是空的）实例**，表现是"未匹配到项目"——看起来像工具坏了，其实是连错了库。所以下面每种宿主都写了怎么把 `GM_API_URL` 传进去。

推荐先用启动器把服务跑起来，再让宿主连它：

```powershell
.\start-task-center.cmd                 # 打印出实际 URL，例如 http://127.0.0.1:8752/
```

## 2. 先把接入文件放进项目里（`task adopt`）

指令是必需的（见 §8 的 A/B 实测），所以别靠人记得手抄。两种入口，效果一样：

- **界面**：项目页右上角「接入」，弹出每个文件的处理结果（这一轮已实测：点一下就在工作区里生成了 `AGENTS.md` / `CLAUDE.md` / `.mcp.json`）；
- **命令行**：

```powershell
graph-memory-cli task adopt --project <项目 id> --dry-run   # 先看会写什么
graph-memory-cli task adopt --project <项目 id>             # 真写
```

（`graph-memory-cli` 在仓库的 `src-tauri\target\debug\`，这份 checkout 里不在 PATH；本文其它命令同此。）

它做三件事，规则都是"不破坏已有内容"：

| 文件 | 行为 |
| --- | --- |
| `AGENTS.md`（Codex 读） | 没有就新建（`created`）；已有文件则**追加**带标记的一段（`appended`）；标记段与当前指令一致就跳过（`exists`）；指令文案更新过则**只刷新两个标记之间**的内容（`updated`，段外不动）；标记不完整则不改（`exists`） |
| `CLAUDE.md`（Claude Code 读） | 同上 |
| `.mcp.json`（Claude Code 项目级 MCP） | 没有就新建（含 `GM_API_URL` / `GM_MEMORY_V1` / `GM_ACTOR`）；**已存在则不动**，只打印需要你手动合并的片段 |

两个 md 文件在"读取与写入之间"被人改过时报 `changed` 并不覆盖，重跑一次即可。

实测（隔离目录，2026-11-26）：

```
=== dry-run ===   appended AGENTS.md / created CLAUDE.md / created .mcp.json   （目录里仍然只有 AGENTS.md）
=== 真跑 ===      三个文件都在，AGENTS.md 第一行仍是原来那句话
=== 再跑 ===      exists ×3，标记出现次数 = 1（没有重复追加），.mcp.json 未被改动并打印合并片段
```

补充实测（2026-12-16，隔离服务 + 临时目录，同一命令）：全新目录 → `created` ×3；再跑 → `exists` ×3；把标记段换成旧文案再跑 → `AGENTS.md` 报 `updated`（段外内容没动）；第三次 → `exists`。

## 3. Claude Code（**已实测跑通**）

项目级 `.mcp.json`（放在你的项目根目录，或在临时目录里试）：

```json
{
  "mcpServers": {
    "taskcenter": {
      "command": "E:\\workspace\\graph-memory\\src-tauri\\target\\debug\\mcp_server.exe",
      "args": [],
      "env": {
        "GM_API_URL": "http://127.0.0.1:8752",
        "GM_MEMORY_V1": "1",
        "GM_ACTOR": "claude-code"
      }
    }
  }
}
```

再在项目里放一份 `CLAUDE.md`（内容取 [技能文件](../../skills/task-center/SKILL.md) 的要点），让它知道什么时候调。

非交互验证（我实际跑的命令）：

```powershell
claude -p "这个目录已接入 taskcenter MCP。调 task_resolve(cwd=当前目录) 读出任务，再调 task_log 写一条：summary「Claude Code 已接上任务中心…」，state=doing，next_step「…」。" `
  --mcp-config .mcp.json `
  --allowedTools "mcp__taskcenter__task_resolve" "mcp__taskcenter__task_log"
```

实测结果（2026-11-26，Claude Code 2.1.295）：

- 模型**主动调用了两个工具**（`mcp: taskcenter/task_resolve` → `task_log`）；
- 日志落库：`actor=claude-code`，任务版本 v1 → **v2**，`next_step` 更新；
- HTTP 侧独立核对：该区间只有这一条日志，没有重复写入。

## 4. Codex（**工具可调用，环境待接通**）

Codex 的 MCP 配置在 `~/.codex/config.toml`：

```toml
[mcp_servers.taskcenter]
command = "E:\\workspace\\graph-memory\\src-tauri\\target\\debug\\mcp_server.exe"
args = []

[mcp_servers.taskcenter.env]
GM_API_URL = "http://127.0.0.1:8752"
GM_MEMORY_V1 = "1"
GM_ACTOR = "codex"
```

实测状态：

- `codex exec` 下 **MCP 工具确实被调用**（日志里有 `mcp: taskcenter/task_resolve started/completed`）；
- 但**环境没接通**：用 `-c mcp_servers.taskcenter.env={...}` 传内联表时，Windows 的 npm shim 会把引号吃掉，Codex 报 `invalid type: string ..., expected a map`；改用外部 env 继承也没生效（MCP 子进程拿到了空环境，于是连到空库、回报"未匹配项目"）。
- 结论：**必须把 env 写进 `config.toml`**，不能靠命令行覆盖。这一步会改动全局配置，所以留给你确认：要么我写进 `~/.codex/config.toml`（可逆，我会先备份），要么用隔离的 `CODEX_HOME` 复验（需要复制 `auth.json`）。

## 5. DSH

`dsh-plugins/graph-memory-hook` 目前只覆盖 v1 的 `work_log`（turn end 时按目录写一条）。v2 的接法有两种，都还没做：

1. 在插件里直接调 `task_log`（原生事件、不依赖模型自觉）；
2. 让插件只带 `cwd`，由服务端做归属。

## 6. 不依赖模型自觉的兜底

**命令本身已验证**（`verify-task-mcp.py` 覆盖）：`graph-memory-cli task log` 能写入、`task ls` 读得回来、写入只落一条。

兜底不是"替模型写日志"，而是**让"没写"这件事可被发现**：

1. 宿主在会话开始/结束时调一次 `scripts/host-hook.ps1`；
2. 服务端在 close 时自己核对：这段时间该项目的日志条数、工作区文件有没有变动；
3. 改了却没写 → 记一条缺口，走廊上标 **有产出无记录**（悬停给出原因、来源和时间）；
4. 之后补一条日志，缺口自动不成立——补记录就是修复。

### 6.1 Claude Code 怎么挂

**最省事（一条命令）**：

```powershell
.\scripts\install-hook.ps1            # 只预览：会加哪两条、合并成什么样
.\scripts\install-hook.ps1 -Apply     # 真的写进 ~/.claude/settings.json（改前自动备份）
.\scripts\install-hook.ps1 -Remove -Apply   # 撤掉，别人的 hook 一条不动
```

它做的事：读现有配置 → 只在缺少 `host-hook.ps1` 条目时追加 → 幂等（跑第二次什么都不写）→ 写完自己解析一遍，坏 JSON 就放弃写入。用 `GM_CLAUDE_SETTINGS` 可以指向别的文件（测试用），`-SettingsPath` 同理。

**也可以手工**：设置页「让 AI 自动感知会话」那张卡已经按当前构建算好了脚本路径，点「复制 hook 配置」就能拿到下面这段 JSON，合并进 `~/.claude/settings.json` 即可。

手工写法（Windows 路径按需改）：

```json
{
  "hooks": {
    "SessionStart": [{ "hooks": [{ "type": "command",
      "command": "powershell -NoProfile -ExecutionPolicy Bypass -File E:\\workspace\\graph-memory\\scripts\\host-hook.ps1 -Event start -HostName claude-code" }] }],
    "Stop": [{ "hooks": [{ "type": "command",
      "command": "powershell -NoProfile -ExecutionPolicy Bypass -File E:\\workspace\\graph-memory\\scripts\\host-hook.ps1 -Event stop -HostName claude-code" }] }]
  }
}
```

脚本自己取当前目录、自己记 session id（同一个目录的 start/stop 用同一个 id），
**任何失败都退出 0**——服务没起、CLI 找不到，都不会拖住宿主会话。

### 6.2 Codex / DSH

- **Codex**：没有 Stop 等价钩子，只能靠 MCP 工具自觉（§8 的实测：写回需要指令）。没接观测时，设置页会明说"还没有登记过任何会话"。
- **DSH**：`dsh-plugins/graph-memory-hook` 目前只覆盖 v1 的 work_log；接 v2 需要装插件改 profile，尚未做。

### 6.3 没接 hook 时界面怎么说

这一点是刻意设计的：没有会话记录 ≠ 没有进展。

- 设置页「会话观测」：`还没有登记过任何会话` + `不是没进展，是看不见`；
- 走廊上只陈述事实（`最后记录 N 天前`），**不再写"N 天未更新"**——那句话在没有观测能力时是在编。

实测（真起服务 + 真跑 hook）：

```
第一段会话（claude-code）：改了文件、没写日志 → gap=1  这次会话改动了工作区，但没有写入任何记录
第二段会话（codex）：改了文件、也写了日志     → gap=0
走廊红标：有产出无记录（悬停：原因 · 来源 claude-code · 时间）
补一条日志后红标消失
```

## 7. 复验清单

```powershell
python scripts/verify-task-mcp.py        # 协议层 + 落库
```

宿主层（需要人工各跑一次）：

| 宿主 | 看什么 | 当前 |
| --- | --- | --- |
| Claude Code | 输出里出现 `mcp: taskcenter/task_*`，且界面走廊的"现在"变了 | **通过** |
| Codex | 同上 | 工具被调用，环境未接通 |
| DSH | 同上 | 未接 |

## 8. 指令管"写"，不管你问它"读"（两次实测，2026-11-26 / 11-30）

### 8.1 问"之前做到哪了"——不需要指令

同一个项目（2 个任务、3 条日志，含一个阻塞），在**全新会话**里只问一句「这个项目之前做到哪了？下一步该干什么？」：

| 条件 | 结果 |
| --- | --- |
| 有指令文件（`CLAUDE.md` + `AGENTS.md`） | 答对：3 条日志折叠成进展、18/20 条录音、误唤醒 12→4、完成条件 1/2、降噪卡在"没有地铁场景数据"，还主动说明"11 月其余日期没有日志，不能据此说那些天没做事" |
| **两份指令文件都移走**，只留 `.mcp.json` | **同样答对**：补 2 条录音、写对比报告、降噪任务三选一方案 |

结论：**只读不依赖指令**。工具描述本身（"开工前先调一次…"）就足够让模型在被问及时去查。

### 8.2 让它"干完主动写回"——需要指令

任务换成"在这个目录里建一个 `hello.txt`"，同样环境：

| 条件 | 结果 |
| --- | --- |
| 有 `CLAUDE.md` | 建了文件，**自己调 `task_resolve` + `task_log`**，写日志并标 done（v1→v2） |
| 无指令 | 建了文件，**一次工具都没调**：任务停在 doing，库里没有日志 |

结论：**写入依赖指令**。没有指令时模型没有理由主动去写。

### 8.3 由此得到的结论（比"指令必需"更准确）

- **读**：宿主接了 MCP 就够，模型问到时自己会查；
- **写**：必须有指令文件（`task adopt` 会写进项目），否则"干完不写"是默认行为；
- **谁都不保证"不问就查"**：新会话若直接开工、没人问项目状态，模型可能全程不碰任务中心。这是真缺口，见 §6（hook 兜底）。
- 顺带一个产品细节：Claude Code **也读 `AGENTS.md`**，所以 `task adopt` 同时写 `AGENTS.md` 与 `CLAUDE.md` 是对的，只写一个会漏（我第一次做对照就漏了这一点，结论被污染，重做后才成立）。

限制：都是单次观察（每个条件 1 次），模型固定、任务很小；要下统计结论得多跑几轮。

## 9. 把宿主里旧的 v1 配置迁过来（`scripts/migrate-host-configs.py`）

升级前常见的状态是：每个宿主里各有一条 `graph_memory_v1`，指向不同年代的安装（1.0.0 / 0.4.0，甚至一条指向早就不在的 `127.0.0.1:9121`）。后果是"工具列表里没有任务工具"，或者调用直接失败。

```powershell
python scripts/migrate-host-configs.py            # 演练：只打印将要改什么
python scripts/migrate-host-configs.py --apply    # 备份后写入
```

它做的三件事：

1. **Claude Code**（`~/.claude.json`）：删掉指向死端口/旧 debug 构建的条目，删掉 1.0.0 的 `graph_memory_v1`，新增一条 `taskcenter`；
2. **Codex**（`~/.codex/config.toml`）：把 0.4.0 的 `graph_memory_v1` 换成 `taskcenter`，**并把 env 写进 config.toml**（命令行 `-c` 覆盖在 Windows 上会被 npm shim 吃掉引号）；
3. **数据目录保持不变**（`%LOCALAPPDATA%\GraphMemory\workspace-v1`），所以旧的 `work-memory.db`（记忆/工作日志）原样可用，`tasks-v2.db` 会落在同一个目录。

它会先把两份配置各备份成 `*.bak-<时间戳>`。回滚：

```powershell
# Codex
codex mcp remove taskcenter
# Claude Code：把备份换回去
Copy-Item "$env:USERPROFILE\.claude.json.bak-<时间戳>" "$env:USERPROFILE\.claude.json" -Force
```

**迁移时实际踩到的两件事**（2026-11-30）：

- 旧的 1.0.0 服务进程还占着 `workspace-v1`，发现逻辑校验通过后就用了它——而它**没有 `/api/v2` 路由**，于是 `task_list` 返回 `404 endpoint not enabled in experimental service`。停掉旧进程、删掉残留的 `service.json` 后，新服务接管同一目录，工具立刻正常。
- 服务是**按需拉起**的：MCP server 发现没有活着的服务就用 `GM_SERVICE_EXE` 起一个，会话结束随之退出。所以每个新会话有 1–3 秒冷启动；同时只允许一个写入者（`service-lock.sqlite` 独占锁）。

迁移后的实测：Codex 调 `task_list` → `completed`（"没有任务"，该目录的 v2 库还是空的）、调 `memory_projects` → 返回旧记忆里的「未归属收件箱」；Claude Code 调 `task_list` → "没有任务"。**两边的记忆工具都还在，数据没丢。**

## 10. 一个反复踩到的坑（写下来省下一次）

`task_resolve` 不带 `cwd` 时，服务会依次试 `GM_CWD` / `CLAUDE_PROJECT_DIR` / `PWD` / **服务进程 cwd**。宿主拉起 MCP 时，后面这几个常常不是你的工作目录——所以工具描述里明确建议**显式传 cwd**，返回里也会回显"解析用的目录"，让连错库这件事一眼可见。
