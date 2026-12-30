# Graph Memory

**任务中心**以文件夹管理项目。在项目中设定目标，邀请不同工具里的 AI 共同提案、互评和修订，在报告中回顾进展。

## 在 Mac 上管理项目和团队

安装 Python 3.10 或更新版本，双击仓库根目录的 **`start-team.command`**。也可以在仓库根目录运行 `python3 -B scripts/team/server.py --team-only`。无需构建 Rust 或安装 .NET。保留终端窗口，按 Control + C 停止工作台。

**已有多个项目？** 打开「项目总览 → 新建项目」，只填名称即可，或选择已有项目目录。无需先组队。项目页顶部的「全部」按正在推进、阻塞、未建任务等状态汇总每个项目；点「记进展」可以直接写一句现状和下一步，第一次记录会自动建一项任务；「未建任务」可单独筛选。顶部会直接提示自动写回设置缺口（hook、会话观测、项目接入），设置页也直接展开 AI 接入与体检。点「＋ 目标」交给同一支团队协作；「需跟进」集中看阻碍，「团队调度」看谁在做、下一项是什么。「进度汇总」可随时复制或下载最近 24 小时、7 天或 30 天的进展。

在其他工具里开发时，绑定目录可自动看到文件增删改的数量。再点「接入 Agent → 复制给 Agent」，把说明发给在本机该目录工作的 Agent，即可读取本项目的进展、上报具体改动和下一步。不会自动读取代码或导入历史对话。详见[多项目与外部开发](docs/TEAM.md#多项目与外部开发)。

**第一次试用团队？** 打开「我的团队」，不建项目也能直接开始：

1. 选「核对费用」或写下自己的目标，点击「创建团队并邀请成员」。这一步不会发出草稿，也不调用模型。
2. 如果已安装并登录本机命令行工具，选「快速组队」，确认工具和每日调用上限。没有可用工具时，把「复制员工邀请」得到的同一段话发给两个能读写本机文件的 AI 会话。只有一人时可以先 `@名字` 单独提问。
3. 确认成员在线后点「发送目标」。遇到问题先看顶部的「等你处理」。交付后，在目标卡点「预览」查看明细，展开「核对验收依据」检查复核记录。费用示例的三笔合计应为 **901 元**。可直接复制交付摘要，或下载本目标交付包。
4. 要改结果，点「继续修改」，只写变化，例如「增加币种列，保留三笔明细和合计」。勾选要沿用的文件，确认后重新分工和验收。原版保留，新版交付后可「对照上一版」。

工作台运行在本机，但接入的 AI 工具可能将资料发给模型服务商并产生费用。请先用非敏感示例试用。独立入口的项目和进度汇总与 Windows 完整版的任务中心项目库分开，不含项目圆桌；macOS 暂不支持受限的 Python 联合测试。详见[独立团队说明](docs/TEAM.md#我的团队独立工作)。

## Windows 完整版

双击 `start-task-center.cmd` → 从文件夹导入 → 协作 → 发起协作。将同一条邀请指令发给每个能读写项目文件的会话。项目页的「AI 员工」可以组一支跨任务的常驻团队：页面自动检测本机工具，一键启动常驻值守（不是子 agent）；主 AI 拆解派工、验收交付，你只做最终裁决。详见[项目协作](docs/TEAM.md)。

- 真相源是本地库（`%LOCALAPPDATA%\GraphMemory\workspace-v1\tasks-v2.db`），界面、CLI、MCP 用**同一个库**
- 状态只有五个字段：`state` / `stage` / `next_step` / `blockers` / `done_criteria`，**不存百分比**
- 旧版（v1 桌面端 + 记忆库）仍然可用，见文末「v1 桌面端」；它的记忆在项目页里**只读**可见

现行规格：[界面规范](docs/design/TASK_CENTER_UI_SPEC.md) · [API v2](docs/design/TASK_CENTER_API_V2.md) · [宿主接入](docs/design/TASK_CENTER_HOSTS.md) · [设计缘起与现状对账](docs/design/TASK_CENTER_V0.md)

## Windows 完整版首次启动

### 1. 起服务

双击仓库根目录的 **`start-task-center.cmd`**，或：

```powershell
.\scripts\start-task-center.ps1            # Windows + Python 3.10 以上，复用或启动 Rust 服务
.\scripts\start-task-center.ps1 -Port 8760 -NoBrowser  # 单独运行原生任务服务与基础界面
```

它用 `src-tauri\target\debug\graph-memory-service.exe`（**不在 PATH 里**）。没构建过就先跑一次：

```powershell
cargo build --manifest-path src-tauri/Cargo.toml --no-default-features --bin graph-memory-service
```

界面与 API 同源（`web/index.html + app.css + app.js`），数据默认在 `%LOCALAPPDATA%\GraphMemory\workspace-v1`——**和 MCP、CLI 用同一个库**（这个默认值错了会怎样：界面看一个空库、AI 写进另一个库，两边永远对不上）。

### 2. 建项目

界面上「＋ 项目」→ **从文件夹导入**：选一个已存在的目录，先给预览，确认才建。同一个目录导两次还是同一个项目；一个项目可以绑多个文件夹。

### 3. 发起协作

在项目页的「协作」中选已有任务或直接创建目标。每个成员独立提出完整方案，互评之后推选整合者，再由其他成员复核。协作期间保持启动窗口运行。后续几节介绍可选的自动记录，参加协作无需配置。

也可以走「AI 员工」组一支跨任务的常驻团队：点「邀请员工」一键启动本机值守，或把邀请复制给已经开着的会话；一个输入框就能直接交代目标、`@员工名` 点名、`/讨论` 召集。主 AI 派工和验收，三次交付没通过或有争议时转给你裁决。见[项目协作](docs/TEAM.md) 的「项目员工」。

### 可选 · 让 AI 自动写回状态

项目资料中点「记录配置」，或一次做完（先预览、再写入）：

```powershell
.\scripts\install-hook.ps1            # 只看会加什么
.\scripts\install-hook.ps1 -Apply     # 合并进 ~/.claude/settings.json（幂等、改前备份）
graph-memory-cli task adopt --all --dry-run   # 给所有项目落接入文件（AGENTS.md / CLAUDE.md / .mcp.json）
```

（`graph-memory-cli` 在 `src-tauri\target\debug\`，这份 checkout 里不在 PATH；下面几处同名命令同理，或把该目录加进 PATH。）

### 4. 干活，然后写回

MCP server（`mcp_server.exe`）带 5 个任务工具：`task_resolve` / `task_list` / `task_set` / `task_log` / `work_report`（`GM_MEMORY_V1=1` 只切记忆作用域模式，任务工具两种模式都暴露）。干完一段活调 `task_log` 写一条（一句事实 + 一个状态 + 一句下一步）。指令与好/坏示例见 [任务中心技能](skills/task-center/SKILL.md)。

### 5. 看报告

走廊 → 报告：按项目 / 按天，今天 / 本周 / 上周 / 近 7 天 / 近 30 天 / 自定义区间，缺口与"这周完全没记录的项目"都会点名，右侧 markdown 可直接复制。

## 装完确认一下

```powershell
graph-memory-cli task doctor
# ✓ 数据目录 / ✓ 任务库 / ✓ hook 脚本 / ✓ hook 已配置 / ✓ 会话观测 / ✓ 项目接入
# 服务连不上时先打「✗ 服务」并说明怎么起服务；带「！」的项不影响能用，只影响可观测性
```

## 验证（改完代码跑这个）

```powershell
.\scripts\verify-all.ps1              # 一条命令跑完全部验证，任何一项失败整体就失败
.\scripts\verify-all.ps1 -Extended    # 追加独立工作台/项目工作台/值守/修复/看护与真实 Chrome 冒烟（约多 5 分钟）
.\scripts\verify-all.ps1 -SkipUi      # 也可 -SkipRust / -SkipDocs 只跳过某一类；-Python 指定解释器
.\scripts\rebuild.ps1                 # 重建二进制；被占用时它会告诉你谁占着
.\scripts\clean-dev.ps1               # 列出可清理的临时目录（构建缓存要 -IncludeBuildCache），-Apply 才删
```

单独跑：

```powershell
python scripts/verify-task-mcp.py     # MCP 五个任务工具（真走 stdio）
python scripts/verify-task-center.py  # 三期能力 + 新用户路径（接口层）
python scripts/verify-team.py        # AI 员工全链路 + 协作最小链路（真起服务，假终端值守）
python scripts/verify-team-only.py   # 独立工作台组队、交付、基于上一版修改与并行协作
python scripts/verify-portfolio.py   # 跨项目轮转、进度汇总、目录变化和外部 Agent 双向同步
python scripts/verify-browser.py     # 浏览器验收的真实 Chrome 冒烟（正例/反例/溢出/站外请求；缺 Playwright 跳过）
python scripts/verify-duty.py        # 自动值守：恢复、额度、重启与停用（假工具）
python scripts/verify-repair-tree.py # 修复副本：独立 Git worktree 暂存与可选测试
python scripts/verify-supervisor.py  # 登录看护：单实例、服务恢复与关闭（不改启动项）
python scripts/verify-dsh-team.py --live [--browser|--web|--repair|--challenge]  # 真实 DSH 员工验收（有模型费用，手工跑）
python scripts/verify-team-ui.py     # AI 员工页：成果清单/空态、分工-讨论-复核、按钮审核（隔离服务 + 真浏览器）
python scripts/simulate-team-e2e.py  # 手工端到端演练（约 2 分钟，不在 verify-all）：真实服务 + 模拟员工
python scripts/verify-worktree.py    # 员工隔离 worktree 脚本（临时 git 仓库）
python scripts/verify-first-run-ui.py # 新用户五步，真浏览器点到底
python scripts/verify-ui-flows.py     # 键盘 / 恢复 / 解绑 / 周报 / 批量接入 / 窄窗口 / 对比度 / 规模
python scripts/verify-v1-memories.py  # v1 记忆卡只读展示
python scripts/verify-offline-recovery.py  # 服务先坏后好，页面自己恢复（用假服务夹具）
python scripts/check-docs.py          # 文档自检：表格完整、链接有效、围栏成对
python scripts/check-repo.py          # 依赖都已入库 + 没有写死本机路径（防止"本地能跑、别人不能跑"）
python scripts/check-clone.py         # 从提交 clone 一份，跑 check-repo / check-docs / 语法编译
python scripts/check-hook.py          # 提交钩子装了没有、装的是不是仓库里这份
python scripts/patch-selftest.py      # 多行替换工具的自测：改不到必须报错
```

各脚本的断言条数每轮都会变，**以它自己打印的 `N/N 通过` 为准**——文档里不写死会漂的数字。

### 让检查在提交时自动跑

```powershell
.\scripts\install-git-hooks.ps1          # 装 pre-commit：提交前跑 check-docs + check-repo（约 3 秒）
.\scripts\install-git-hooks.ps1 -Check   # 只看装没装、是不是仓库里那份
.\scripts\install-git-hooks.ps1 -Remove  # 卸载
```

完整的十四项仍在 `verify-all.ps1` 里：钩子只放"几秒能跑完、失败一定是真问题"的检查。
临时跳过：`git commit --no-verify`。

`-BuildDir` 指向独立构建时，`verify-all` 会先比较二进制与 `src/` 的时间戳，旧了直接拒绝运行——省得从一条 `no v2 route` 里猜半天；确认旧构建无所谓就加 `-AllowStaleBuild`。

## 旧数据（v1 记忆库）

v1 的内容不会自动进 v2，但也不会丢：

```powershell
graph-memory-cli task import-logs --from v1 --project <id> --dry-run   # 先把 v1 的每日记录迁进来
```

迁移只搬**每日记录**（`body.work_log` 里的 date + outcome），`retracted_at` 非空的不迁；纯记忆留在 v1，在项目页的「v1 时期的记忆」卡里**只读**可见（含适用条件与来源，没写条件的会标出来）。

## v1 桌面端（1.0.0 已发布）

以下为旧交付线的说明，仍然有效，但不再是入口。

从仓库根目录运行以下命令（已有源码 checkout）。

构建前提：

- Rust Windows MSVC 工具链（含 C++ 构建工具）
- .NET 10 SDK

```powershell
./scripts/build-desktop.ps1
./artifacts/desktop/GraphMemory.Desktop.exe
```

分发或移动时**复制整个输出目录**（`artifacts/desktop`）：其中已包含 .NET 运行时、Rust 服务与 MCP，只复制 exe 无法运行。

构建脚本会覆盖 `artifacts/desktop`。更新已有安装前，先在桌面端正常保存并退出，再释放该目录下程序的占用；关闭窗口后服务仍在后台运行，MCP 宿主也可能占用文件；不要强制终止含未保存工作的进程。

### v1 · 升级本机安装（原地替换，可回滚）

```powershell
./scripts/upgrade-local-install.ps1            # 演练：先导出并校验工作库快照、备份整份安装目录
./scripts/upgrade-local-install.ps1 -Apply     # 停服务与占用安装目录的进程 → 替换文件 → 重启 → 校验 board 端点
./scripts/upgrade-local-install.ps1 -Rollback  # 用最近一次备份还原并重启
./scripts/rollback-drill.ps1                   # 在临时目录里走一遍 apply→rollback→校验，不碰真实安装
```

安装目录（`%LOCALAPPDATA%\GraphMemory\versions\<版本>`）被现有 MCP 配置直接引用，因此**原地替换**，不改写任何宿主配置。升级前会导出并校验快照；替换失败会自动还原并重启旧服务。会停掉从安装目录启动的 `mcp_server.exe`（它们锁住 .exe）——宿主会在下一次工具调用时重新拉起，期间该次调用会失败。

## v1 · 工作日志与日报/周报

新增结构化工作日志：实际工作日期、项目、具体过程、结果、状态和下一步，可跨会话按任意日期区间检索。宿主采用自动日志约定后，在有意义的多轮任务节点写入；仅连接MCP不保证所有模型自动调用。见[工作日志使用说明](docs/WORK_LOGS.md)。现有安装需升级服务/MCP并重载工具；本批未自动改动真实宿主配置。

**在终端里看同一个看板**：`graph-memory-cli board`（`--limit`/`--days`/`--json`），或直接用随包发行的 `gm.cmd`——敲 `gm` 就是看板，`gm log …` 走 CLI。它读的是 `/api/v1/board`，排序、band、工作区证据与桌面完全同源，不用切窗口。想在任何目录用 `gm`，把安装目录（`%LOCALAPPDATA%\GraphMemory\versions\1.0.0`）加进 PATH 即可，安装器不会改你的 PATH。

不依赖模型自觉的路径是宿主 hook：`scripts/graph-memory-hook.ps1` + `graph-memory-cli.exe log`，在 Claude Code 的 `Stop` 事件里按工作目录解析项目并写一条 `work_log`，未匹配目录进"未归属收件箱（项目待确认）"。接入方式与排查见[宿主 hook](docs/HOOKS.md)；桌面端不改你的 hooks 配置，要自动写入请跑下面那条安装命令。

## v1 · 五个记忆工具

| 工具 | 用途 |
| --- | --- |
| `memory_projects` | 列出项目及真实项目 ID，避免猜测项目 |
| `memory_context` | 任务开始或跨会话续接时获取上下文 |
| `memory_search` | 关键词检索；支持 scope、时间区间、kind 与分页 |
| `memory_write` | 写入个人经验或项目记录 |
| `memory_update` | 按 id 与 expected_version 纠正已有记忆；`retract=true` 撤回、`restore=true` 恢复（都产生新版本，不删除记录） |

日常踩坑和跨项目方法用 `memory_scope=personal`（不填 project_id）；项目进展、决策、阻塞用 `memory_scope=project` 并填写真实 project_id。阻塞、下一步、决策请如实标注 `kind`：`memory_context` 会把它们归入"未解决阻塞 / 下一步 / 最近决策"优先展示。依据用可选 `evidence_type` 标注（`user_or_agent_statement` 陈述默认、`user_confirmed`、`tool_result`、`inference`），缺少依据就保持陈述。`memory_search` 支持中文自然问句（按词条 + 字符 bigram 匹配）并按相关度排序，每条返回 `score`；默认隐藏已撤回记录（响应另有 `retracted_excluded` 计数），复核历史时才传 `include_retracted=true`。结论被证伪时用 `memory_update` 的 `retract=true` 撤回而不是改写正文：撤回保留全部版本、默认检索不再返回，需要时可 `restore=true` 恢复，并应填写真实原因。

桌面端打开即自动加载最近记忆，不再需要先点"刷新记忆"；记录与编辑页显示依据标签，空库给出接入/记录引导；列表默认隐藏已撤回记录，勾选"显示已撤回"可查看原因摘要，编辑器提供"撤回这条 / 恢复这条"。

## v1 · 桌面端与 Agent 接入

1. 打开“接入 Agent”，选择 Claude Code、Codex 或 Hermes，点击“检测配置”与“一键接入”，再在宿主中重载 MCP 或重启宿主。
2. 将 [Agent 使用约定](desktop/AGENT_INSTRUCTIONS.md) 加入宿主指令；桌面端不会自动改写宿主全局指令。
3. 建议验收：在隔离数据目录启动 MCP，创建一条个人经验、检索同一关键词、按版本纠正后再检索，桌面端应能看到对应调用。

**让宿主真的自动写入**（不必手改 4 个配置文件，一条命令；默认只演练，`-Apply` 才写，`-Uninstall` 只删自己加的那条）：

```powershell
.\scripts\install-host-hooks.ps1            # 演练：打印将插入的精确片段，不写文件
.\scripts\install-host-hooks.ps1 -Apply     # 写 ~/.claude/settings.json 的 hooks.Stop 与 ~/.codex/config.toml 的 [[hooks.Stop]]（先做时间戳备份）
.\scripts\install-host-hooks.ps1 -Uninstall # 撤销：只删它自己加的那一条，文件字节级还原
```

默认 `-Hosts claude,codex`；DSH 只打印插件安装说明（插件需人工启用），ZCode 只有一行式命令。装完用 `$env:GM_HOOK_DEBUG = 1` 跑一轮宿主，再看 `%LOCALAPPDATA%\GraphMemory\hook-failures\debug.log` 与桌面看板确认；细节见[宿主 hook](docs/HOOKS.md)。

默认工作库为 `%LOCALAPPDATA%/GraphMemory/workspace-v1/work-memory.db`；`--data-dir <目录>` 可指定独立目录。新旧数据不自动互通。

## v1 · 备份、校验与恢复

三种入口，语义相同（都只通过 `graph-memory-backup`，桌面不直接改库）：

1. **桌面**【数据备份与恢复】面板：显示当前工作库目录与计数；导出备份、校验备份、恢复到空目录（`apply` 前二次确认，明示当前工作库不会被写入/覆盖/合并/删除）；目标文件已存在时界面直接拒绝，绝不覆盖。
2. **命令行**：`graph-memory-backup export --data-dir DIR --output FILE.gmbackup`、`verify FILE.gmbackup`、`restore --input FILE.gmbackup --data-dir EMPTY_DIR [--dry-run]`。详见[备份文档](docs/BACKUP.md)。
3. **发布包**：`scripts/package-release.ps1` 产出 `artifacts/release/graph-memory-<版本>-win-x64/` 与同名 ZIP（含桌面端与全部服务/命令行二进制、`VERSION.txt`、`SHA256SUMS.txt`）；`scripts/verify-release.ps1` 校验版本一致性、哈希、ZIP 解压后 smoke 与真实 export→verify→restore 往返。当前版本 **1.0.0**，解压即用、无需安装。

恢复只写入**空的** `--data-dir`，不会覆盖现有工作库；需要把备份并回现有库时请人工核对记录 ID 与版本（合并式恢复仍未实现）。

## 文档

任务中心（现行）：

- [界面规范](docs/design/TASK_CENTER_UI_SPEC.md)：每条界面行为对应一条可验收的门槛，含"看起来对不算通过"的约定
- [API v2](docs/design/TASK_CENTER_API_V2.md)：每个 `/api/v2` 端点的请求/响应与不变量（不写死数量，免得跟实现漂开）
- [宿主接入](docs/design/TASK_CENTER_HOSTS.md)：Claude Code / Codex 怎么接、hook 怎么挂、实测到哪一步
- [设计缘起与现状对账](docs/design/TASK_CENTER_V0.md)：当初为什么换数据模型，以及哪些没做
- [验证体系怎么维护](docs/design/TASK_CENTER_VERIFY.md)：九个入口各防什么、断言怎么写、踩过的坑

v1（旧交付线）：

- [Agent 接入规范](docs/AGENT_ADOPTION.md)：任何 Agent 工具按同一套契约自主接入、自检的一条路径。
- [桌面端使用说明](desktop/README.md)
- [可安装的 Agent 技能](SKILL.md)
- [Agent 使用约定](desktop/AGENT_INSTRUCTIONS.md)
- [无界面服务](docs/HEADLESS_SERVICE.md)
- [备份、校验与恢复](docs/BACKUP.md)
- [中文检索基线](docs/design/RECALL_BASELINE.md)
- [长期规划](docs/design/LONG_TERM_PLAN.md)
- [执行账本](docs/design/EXECUTION_LEDGER.md)
- [项目端到端验证技能](.agents/skills/verify-graph-memory/SKILL.md)
- [旧版入口说明](docs/legacy/README.md)

## 隐私与数据边界

- 数据只在本机 `%LOCALAPPDATA%\GraphMemory\workspace-v1`；服务只监听 `127.0.0.1` 的随机端口，带浏览器 `Origin` 头的请求会被拒绝（403）。
- 不发遥测、无账号。唯一的外部请求：启用语义检索时从 `https://hf-mirror.com` 下载 `bge-small-zh-v1.5` 模型并缓存到本地；纯关键词模式不联网。
- 记录正文来自宿主会话，写入前会过滤常见密钥形态（`sk-…`、`Bearer …`、`api_key=…`、cookie 等）。这不是安全边界，不要把密钥粘进会话。
## 边界

这是可运行开发版，尚非完整发布版：检索为词条 + 中文 bigram 匹配而非语义向量——[中文检索基线](docs/design/RECALL_BASELINE.md) 给出可复现实测值（P4 Recall@5 0.857、跨项目污染 0、撤回泄漏 0；**换个说法而不是照抄措辞时 Recall@5 为 0.533**，这是当前的短板；P3历史基线与P4复测口径见[治理记录](docs/design/GOVERNANCE_20261116.md)）；依据可标注但仍需人工判断，不自动标记为已验证；旧数据迁移、批量撤回与撤回审批、合并式恢复、自动更新/安装程序与代码签名、完整证据生命周期与完整鉴权尚未完成。工作库已支持一致性备份、校验与**恢复到空目录**（桌面面板 + CLI，见[备份文档](docs/BACKUP.md)），恢复不是合并、也不会覆盖现有工作库，且**只接受完全为空的目标目录**。记录支持软撤回（`retract`/`restore`，产生新版本、不物理删除）。**未保存的桌面草稿现在会持久化**（进程被杀也能恢复；草稿存在工作库之外、不进记忆库、不参与检索与导出）。服务只监听本机并拒绝浏览器 Origin 请求，但有 32 KiB 头 / 1 MiB 正文 / 15 秒 / 64 并发的资源上限；本机其他进程仍属信任边界，调用统计不构成安全审计。工具失败时如实说明；成功读取也不等于本次任务已验证成功。

## License

MIT

宿主实际验证范围与未完成项见[兼容验收矩阵](docs/HOST_COMPATIBILITY.md)；配置成功不等于Agent已经调用或采用记忆。
