# 活跃项目看板与跨工具自动写入

讨论稿 v0，2026-11-19。由四人角色（架构侦察 / 需求 / 多宿主集成 / 数据契约）分头产出、红队评审后合并，事实条目区分"读码核实"与"推断"。本文只定义需求、设计与优化顺序，**不含已实现代码**，不改变现有 v1 五工具契约。

## 0. 结论摘要

方向值得做，但用户原始设想的顺序是反的。三个判断：

1. **看板是"派生视图 + 指路器"，不是记忆保险。** 它只能解决"决定去哪个项目"和"上次做到哪"，无法补救漏写，也无法重建别人已经关掉的会话。把这点写进文案，否则第一次"卡片上什么都没有"就会毁掉信任。
2. **真正的阻塞不在看板，而在项目归属。** `work_projects` 有 `directory` 列、服务端做非空唯一规范化（[memory_store.rs:511-538](../../src-tauri/src/memory_store.rs#L511)），但桌面建项目只提交 `name`（[MainWindow.axaml.cs:354](../../desktop/GraphMemory.Desktop/MainWindow.axaml.cs#L354)），`ProjectItem` 也只有 `Id/Name`（[同文件:12](../../desktop/GraphMemory.Desktop/MainWindow.axaml.cs#L12)）。今天所有项目的目录都是空的，"这条记录属于哪个项目"只能让模型猜。**先修这个，否则看板与自动写入会一起废。**
3. **自动写入不能等模型自觉。** 现状是"接入 MCP + 宿主指令"靠模型主动调 `memory_write`，仓库自己承认不保证（[HOST_COMPATIBILITY.md:56](../HOST_COMPATIBILITY.md#L56)）。要"完成任务自动更新"，必须走宿主事件钩子 → 本地 CLI → 现有 REST 写入入口，绕开 MCP 与模型。

## 1. 需求定义

### 1.1 用户到底丢了什么

五类，只有前四类在记忆里，第五类在操作系统里：

| # | 丢失的东西 | 归属 | 看板能解决吗 |
|---|---|---|---|
| 1 | 目标：当初为什么开这个任务 | 记忆 | 只有记录写了才有 |
| 2 | 状态：做到哪一步、哪些已失效 | 记忆 | 是（读最新 work_log） |
| 3 | 下一步：下一个动作是什么 | 记忆 | 是（读 next_step/阻塞） |
| 4 | 证据：改了哪些文件、哪条命令过了 | 记忆 | 只显示摘要，不给全文 |
| 5 | 现场：回到哪个窗口、哪个会话 | 宿主/OS | 只能"指路"，不能保证恢复 |

两类问题要分开：**信息丢失**靠写入覆盖率，**上下文切换成本**靠看板排序与跳转。二者都做不到时，看板会退化成"又一个我忘了看的东西"。

### 1.2 可验收场景

| # | 场景 | 操作 | 期望 | 时限 |
|---|---|---|---|---|
| S1 | 早上开工 | 开看板 | 首屏 ≤7 条，每条有一句"下一步"；不必点进任何项目 | ≤10 秒能说出下一步 |
| S2 | 被打断后回来 | 开看板 | 能看到"3 小时前"的进展与下一步，不用重读正文 | ≤15 秒 |
| S3 | 跨工具接力 | Codex 干完，Claude 新会话 | 卡片显示"最新进展来自 Codex"（仅当 `source` 声明了宿主） | 一次刷新内 |
| S4 | 多项目并行 | 看板排序 | 阻塞 > 有下一步 > 新鲜度，前三名稳定不跳 | 无需手动排序 |
| S5 | 周末复盘 | 时间窗筛选 | "进行中 / 刚结束"分开，已完成不混入进行中 | 单次查询 |
| S6 | 误判纠错 | 卡片是废记录 | 一次点击"这条不相关"即可撤回，下次刷新消失 | 2 次点击 |
| S7 | 空态 | 没有写入 | 明示"未观察到写入"与接入引导，不显示 0 进度 | 立即 |

### 1.3 "活跃"的可计算定义（防看板变收件箱）

项目 P 出现在看板，当且仅当存在 P 范围未撤回记录，且满足任一：

- 最新 work_log 的 `date`（**字段名是 `date`，不是 `work_date`**，见 [work_log.rs:15](../../src-tauri/src/work_log.rs#L15)，`work_date` 只是查询口径名）落在 `[今天-2, 今天]` 且 `status ∈ {in_progress, blocked}`；
- 存在未撤回的 `next_step` 或 `blocker`，且其 `updated_at ≤ 72h`；
- 最新 work_log 为 `completed` 且 `updated_at ≤ 48h` → 归入"刚结束"区，5 天后不再出现。

只保留两档状态（**有未闭合的下一步/阻塞** vs **没有**）。不做四档降级、不做 score 展示；排序规则见 §3.4。

**必须不出现**：只有 note/decision 且 7 天无更新；completed 超 48h 仍在"进行中"；一条记录都没有的占位项目；只有 personal 记录；测试/噪声记录；只有 `memory_projects` 查询从来没有写入过的项目。

### 1.4 信息架构

**每条必须显示**（按信息价值降序）：项目名 → 下一步（1 条；没有就写"未记录下一步"，不省略该行）→ 阻塞（有则独立一行并标记）→ 最新进展（最近 work_log 的 `outcome`，1 行、约 60 字、可展开到 3 行）→ 相对时间（可切到 `date` 绝对值）→ 依据标签 → 来源工具（无声明则写"未声明"）→ 状态。

**不显示**：记录总数、调用次数、内部 score、ID/版本主展示位、个人经验、图谱、正文全文、完整决策列表。状态不只用颜色承载。

形态取舍：**默认"续接列表"**（每项目一行），卡片网格只作为"多项目并行"的可选视图。理由是列表在 7 条以内比卡片更快扫读，也天然压住"看板=任务板"的膨胀冲动。

### 1.5 "点击切回"的语义分档

用户原话是"点击就可以切换到对应的应用"。分三档，MVP 只承诺前两档：

| 档 | 行为 | 依据 | 承诺 |
|---|---|---|---|
| A | 复制续接摘要 + 打开项目目录 | 已有复制路径（`MainWindow.axaml.cs:392` 附近的复制背景）；目录需先修 §3.1-B1 | 一定能做到 |
| B | 在正确目录开一个正确工具的新会话（`wt -d <dir> claude` 之类） | 桌面已有 `Process.Start` 先例（[BackupClient.cs:64-73](../../desktop/GraphMemory.Desktop/BackupClient.cs#L64)） | 做到，但要显式确认后再执行 |
| C | 恢复同一个会话（`claude --resume <id>`） | Claude Code 已核实有 `--resume`（[官方 hooks 文档](https://code.claude.com/docs/en/hooks.md)）；DSH 本地 README 有 sessionController resume；Codex `resume` 未核实 | 有句柄才显示该按钮 |
| D | 把窗口抢到前台（`SetForegroundWindow`） | 全仓无先例；前台锁只能 best-effort | **不进验收**，最多标"实验" |

失败处理硬规则：拿不到会话句柄就明说"未能恢复该会话，以下是它的最新进展与下一步"，**绝不显示"已恢复"**；一次点击只做一件事；任何切换动作都不得写入或撤回记忆（纠错必须是用户的第二个显式动作）。

### 1.6 非目标与度量

非目标：团队协作/负责人/截止日期/子任务状态机；后台扫描聊天；自动 git 操作；MCP 自动建项目；跨设备同步；自动把记录标成"已验证"；用语义检索替换现有检索（那是独立批次）。

度量（可观测，均为设定值，尚未实测）：看板加载 P95 ≤1.5 s（10 项目/1000 记录，固定硬件并记录配置）；抽样 10 次"10 秒内说出下一步"≥8 次；"未记录下一步"的条目占比 ≤30% 且可见；活跃误报（显示进行中其实已完成）≤10%；自动写入被判为废记录 ≤10%/周；切换失败 100% 显示原因。

## 2. 现状事实（读码核实）

- 存储：`work-memory.db`，四张快照表 + `agent_activity`（[snapshot.rs:42-50](../../src-tauri/src/backup_io/snapshot.rs#L42)）。业务字段全在记录 `body` JSON 里；`work_log` 五字段全必填且 `deny_unknown_fields`（[work_log.rs:11-24](../../src-tauri/src/work_log.rs#L11)）——**往 `work_log` 里加 `session`/`tool` 键会直接 400**。
- 写入：`POST /api/v1/memories`（event_id 幂等）/ `memories/update`（expected_version，冲突 409，见 [memory_store.rs:752](../../src-tauri/src/memory_store.rs#L752)）。**这就是 hook 要用的入口，不需要 MCP、不需要模型配合。** 注意：`graph_memory/`（Python，端口 9121）是旧架构，不属于当前产品；当前服务随机端口 + `service.json` 发现。
- 更新约束：`memory_update` 的 `content` 必填（[memory_store.rs:767](../../src-tauri/src/memory_store.rs#L767)），"合并当天进展"实际是"用新正文覆盖旧正文 + 版本 +1"；复用 `event_id` 但正文变了会报冲突（[同文件:695-699](../../src-tauri/src/memory_store.rs#L695)）。
- 接口：`/api/v1/*` 的 handler 只传 body、丢弃 query string（[static_server.rs:1131-1152](../../src-tauri/src/static_server.rs#L1131)）→ 带参数的只读端点必须用 POST。
- 契约：**不新增第六个 MCP 工具**是既有决策（[DATA_LIFECYCLE_P1.md:37-39](DATA_LIFECYCLE_P1.md#L37)）。看板因此只做桌面消费的 REST 端点。
- 备份：快照对未知表直接拒绝（[snapshot.rs:246-281](../../src-tauri/src/backup_io/snapshot.rs#L246)），`agent_activity` 被容忍但**不入快照**（[同文件:286](../../src-tauri/src/backup_io/snapshot.rs#L286)）→ 给它加列会影响恢复建表，不是免费改动。
- 桌面：无 MVVM，单窗 code-behind + 4 个 `IsVisible` 面板（`MainWindow.axaml:27/49/68/94`），已有 10 秒定时刷新调用统计（`MainWindow.axaml.cs:53-67`）——看板可复用这个定时器。
- 宿主：只有 Claude Code / Codex / Hermes 三条接入书写点（[agent_connector.rs:20-75](../../src-tauri/src/agent_connector.rs#L20)）；ZCode / DSH / VS Code 无现成接入。

## 3. 设计

### 3.1 三个前置（不做完，看板没有意义）

**B1 项目↔目录绑定闭环。** 桌面建项目时拾取目录（服务端接口已支持）。存量项目允许目录为空，但要在看板和接入引导里显式标"未绑定目录 → 自动归属不可用"。

**B2 归属判定：按 cwd 匹配，匹配不到不猜。** hook/插件带 `cwd` 调 `GET /api/v1/projects`，按最长前缀匹配 `directory`；匹配不到就写进固定项目 **未归属收件箱**（`项目待确认` 写在正文），**绝不猜 project_id**。这条同时服务多个需求：记忆归属、看板聚合、后续"这个目录最近在干什么"。

**B3 自动写入与 MCP 验证分开建证。** 隔离验收环境里"禁用 hooks 和自动记忆"（[HOST_COMPATIBILITY.md:51](../HOST_COMPATIBILITY.md#L51)）是**验收手段**，为了让调用证据只可能来自 MCP；不是产品禁令。由此得出真实约束：hook 链路必须有自己的独立验收脚本与合成库，不能借用 MCP 那套证据，也不能让 hook 写进 MCP 验收库。

### 3.2 数据与接口

- **看板端点**：`POST /api/v1/board`（POST 是因为 query 会被丢弃），body `{limit, window_days, include_sessions}`，返回 `{generated_at, truncated, items[]}`；每条含 `project{id,name,directory}`、`status`、`latest{memory_id,version,outcome,updated_at,source,evidence_type}`、`blockers[]`、`next_steps[]`、`last_activity_at`、`sessions[]`（可选）、`jump`。只返回当前版本（`work_memories.body` 即最新），撤回记录一律排除。
- **聚合方式：实时聚合，不做派生表。** 规模是"几十项目 × 每天几条"，`json_extract` 全扫千行级即可；派生表要付一致性、迁移、备份里多一份可重建数据的代价。只在实测 P95 >100 ms 时加**进程内** memo（不入库、不进备份）。可用表达式索引加速且不影响备份（[snapshot.rs](../../src-tauri/src/backup_io/snapshot.rs) 只校验表，不校验索引）：
  ```sql
  CREATE INDEX IF NOT EXISTS idx_wl_kind ON work_memories(json_extract(body,'$.kind'), project_id)
    WHERE memory_scope='project';
  ```
- **presence（哪个工具的哪个会话正开着这个项目）走 sidecar**：`<data_dir>/presence.json`，`tmp+rename` 原子写（沿用 `service.json` 做法），与 `service.json` 一样被备份排除。**不塞 body**（`Memory` 是固定结构，心跳会产生版本膨胀并污染检索），**不加表**（要改备份白名单与恢复建表），**不给 `agent_activity` 加列**（恢复建表不含新列，会造成恢复后崩溃）。字段：`session_id / host_kind / project_id / cwd / last_seen / resumable / resume_hint`。
- **采用证据也进 sidecar**（"点卡片后新会话真的调了 memory_context"这类计数），2 分钟窗口过期即丢，不进库、不进备份。

### 3.3 自动写入契约

- **复用 `kind=work_log`，不新增 kind**（新增 kind 会牵动 search/context/桌面显示多处白名单）。`work_log.date` 是工作日，排序与新鲜度用 `updated_at`。
- **每项目每日一条 canonical work_log**。同会话同日继续推进 → 读最新版本，正文分段追加 + `next_steps` 保序并集，`memory_update` 带 `expected_version`；409 则重读重算，重试 1 次，仍冲突就**新写一条**（不覆盖、不重试风暴）。不同会话各写各的，读侧折叠前 3 条——从根上避免两个宿主抢同一行。
- **`event_id`**：`wl1:{host}:{session_id}:{project_id}:{date}:{outcome_hash8}`；重试必须复用同一 ID 与同一请求体（与 [Agent 使用约定](../../desktop/AGENT_INSTRUCTIONS.md)同款语义）。
- **噪音规则收紧到两条硬条件**：①`status` 变了，或 ②`next_steps` 变了，或 ③距上次成功写入 ≥10 分钟且 outcome ≥20 字。纯问答/纯只读不写。每会话每日现有上限 6 条**降为不设条数上限但只允许一条 canonical**（追加而非新增），避免一天刷出六条流水账。
- **hook 执行纪律**：命令必须自带超时（≤3 s）且 stdout 不阻塞宿主；只读 transcript 末尾 N 字节；正则脱敏 `sk-`、`Bearer`、`api_key=`、cookie 后再摘要；**禁止整段落库**；写入失败静默降级为本地日志（`artifacts/hook-failures/`），不打断宿主。
- **悬挂 `in_progress` 回收**：`date` 早于今天 → 标 `stale`（卡片显示"上次声明进行中，未确认完成"）；超 72 h 且无 presence → 降权到列表尾部（不是删除，不是改成 completed）。

### 3.4 排序（确定性，纯规则）

`阻塞未闭合` > `有下一步` > `last_activity_at 新` > `project_id` 升序打破平局。`stale`/`dormant` 不参与主排序，收到"其他 N 个"折叠区。

### 3.5 各宿主链路优先级

| 优先级 | 链路 | 理由 | 置信度 |
|---|---|---|---|
| **P0** | Claude Code `Stop` hook（终端与 VS Code 插件共用同一套 hooks，官方文档明确） | 事件确定、配置点已被"一键接入"接管、能直接产出真实记录；顺手覆盖 VS Code 插件 | 高（[hooks.md](https://code.claude.com/docs/en/hooks.md) 已核实事件名） |
| P1 | DSH 插件挂 `turn/end` / `tool/result` | 原生事件、无外部进程、可同挂 MCP | 中高（本机 checkout 已核实） |
| P2 | Codex lifecycle hooks / `notify` | 官方站不可达，事件名与载荷未核实 | 低，先只读探测配置结构 |
| P3 | ZCode | 无可核实文档 | 未知，只做"目录 + 窗口聚焦"兜底，不承诺回会话 |

Claude Code hook 载荷里的 `session_id` / `transcript_path` / `cwd` 字段名**未核实**（文档页抓取被截断），P0 第一件事是用合成会话打印一次真实载荷，再写解析。

### 3.6 桌面交互

续接列表默认展开在首页顶部，复用现有 10 秒定时器（`MainWindow.axaml.cs:53-67`）；每行右侧"继续"按钮按 §1.5 A→B→C 降级选择，点击前显示将执行的命令；失败就地显示原因，不弹模态、不清空列表。空态区分两种："没有任何记录"（给接入引导）与"有记录但没有活跃项目"（给时间窗放宽提示）——二者文案不同。

## 4. 优化顺序

1. **O1 归属与噪音先于一切功能**（B1/B2 + §3.3 噪音规则）。归属错了，看板是错的；噪音多了，`memory_context` 只取最近 40 条项目记录（[memory_store.rs:594](../../src-tauri/src/memory_store.rs#L594)）会被流水账挤满，续接质量反而下降。
2. **O2 检索换说法召回 0.533 是"想不起"的真短板**（[RECALL_BASELINE.md](RECALL_BASELINE.md)）。看板按项目组织能绕开一部分，但"我记得上周改过那个东西"这类查询仍会失败。这条属于既有 L4 批次，不能借看板之名合并进来。
3. **O3 结果型排序替代规则排序**：等有真实点击数据后，用"卡内被点开/被采纳"做轻量重排；在此之前不要上 LLM 判断活跃度。
4. **O4 性能**：先测 P95，再决定是否加进程内 memo；不预先建派生表。
5. **O5 采用证据闭环**：sidecar 计数记录"点卡后 N 分钟内该项目的 `memory_context` 成功次数"，这是唯一能证明"看板真的省了思考"的本地信号，且零 schema 成本。

## 5. 风险与反向意见

- **最脆弱假设**：hook 稳定触发且能产出可复用摘要。它一旦不稳，看板长期只反映一个工具，且看起来"很正常"。
- **假 dormant**：没插桩的工具不会被 presence 看见。因此**缺失 presence 只做中性显示"未见活动会话（可能未接入）"，绝不当成"已关闭/不活跃"降权**。
- **Jira 化**：看板一旦引入手工"活跃/归档"开关或项目状态列，一个月内就变成第二个任务系统。守住"纯派生、内容必须可追溯到记录 ID+版本、取不到就不显示（禁止默认文案填充）"。
- **备份白名单**：任何加表/加列的冲动先问"恢复后旧二进制还能导出吗"；本设计的选择是全部避开。
- **hook 让宿主变慢/卡住**、**宿主升级覆盖配置**（现有 `.graph-memory-*.bak` 备份 + 幂等重注入 + 启动自检可用）、**多宿主同项目重复写**（`event_id` 含宿主名 + 读侧折叠）。

## 6. 一周最小端到端切片（可证伪）

输入：4 个项目（2 个绑定目录、2 个留空作对照）；1 个 Claude Code 会话 + 1 个 DSH 会话真实工作 3 天；hook 打开；看板只读；全部用隔离数据目录。

| 判据 | 门槛 |
|---|---|
| V1 归属正确率 | ≥18/20 条记录落在正确项目（含"未归属收件箱"算正确） |
| V2 可追溯性 | 卡片 100% 带记录 ID+版本；0 例把撤回记录当活跃 |
| V3 记录有用率 | 人工判"值得保留" ≥60% |
| V4 真实省时 | 点卡后 10 分钟内该项目的 `memory_context` 成功 ≥1 次，且新会话与摘要一致 ≥2/3 |
| V5 无静默丢失 | 关掉桌面 30 分钟后，hook 要么写入成功要么显式报不可用，静默丢失 = 0 |

V1/V2/V5 全过才继续做列表 UI 与跳转；**若 V3 <40% 或 V4 = 0/3，说明"自动写入 + 看板"并不减少思考，应退回"单一 memory_context + 手动记一条"**。这个切片能在不写任何新 UI 的情况下证伪整个方向。

## 7. 未验证项

- 未运行任何程序：服务、hook、桌面均未实测；所有 `path:line` 为静态读码结论。
- `/api/v1/*` 丢弃 query、`json_extract` 依赖 bundled SQLite 的 JSON1 特性、表达式索引不被备份校验拒绝——均为读码推断。
- Claude Code hook 载荷字段名、Codex hooks 事件名、VS Code 插件是否有独立深链、DSH 会话深链 URL、ZCode 全部能力：未核实。
- 排序权重、新鲜度阈值、"未归属收件箱"的命名与位置：未用真实数据回放校准。
- 多 DPI / 最小窗口下的列表布局：既有已知未验证项，本设计继承。

## 8. 与路线图的挂接（建议，未开工）

按 [GOVERNANCE_20261116.md](GOVERNANCE_20261116.md) 的纪律"一个交付批次只推进一个明确能力"，建议单列批次 **P6（活跃看板）**，任务按依赖排序：

| ID | 任务 | 依赖 | 独立验收 |
|---|---|---|---|
| P6-A | 项目目录绑定：桌面建项目拾取目录；存量项目标未绑定 | 无 | 接口往返含目录；桌面往返；未绑定项目有显式标记 |
| P6-B | 归属判定 + 未归属收件箱（cwd 最长前缀，不猜项目） | P6-A | 20 条合成记录归属正确率 ≥18；匹配不到进收件箱且正文标注 |
| P6-C | `POST /api/v1/board` 实时聚合 + 表达式索引 | P6-B | 契约测试；P95 ≤1.5 s（10 项目/1000 记录）；撤回记录 0 泄漏 |
| P6-D | Claude Code `Stop` hook → 本地 CLI → REST；独立验收脚本 | P6-B | 真实合成会话产出 1 条 canonical；超时不阻塞宿主；脱敏断言；静默丢失 0 |
| P6-E | 桌面续接列表 + 三档"继续"按钮 | P6-C | 键盘可达；失败文案；点击后命令先显示后执行 |
| P6-F | DSH 插件（`turn/end`）/ Codex 只读探测 | P6-D | 每宿主独立证据；未核实宿主标注实验性 |

P6-D 是关键路径：**没有它，P6-C/P6-E 只是空看板**。

### P6-A 进度（2026-11-19，已实现并本地验证）

- 服务端：新增 `POST /api/v1/projects/bind`（`{id,directory}`；空目录=解除绑定；非空目录唯一，被占用返回 409 且双方都不改动）。创建与绑定共用同一个 `normalized_directory`（去引号、反斜杠转正斜杠、去尾部斜杠、转小写），所以同一目录不会因拼法不同挂到两个项目。
- 桌面：新建项目可点"浏览…"拾取或直接填工作目录；项目标题下有"绑定目录…/更换目录…/解除绑定"；左侧项目列表与标题下方都显示"未绑定目录"；目录冲突被翻成"这个目录已绑定到另一个项目……"，而不是落到通用的"记录已被其他会话修改"提示（该提示只适用于记录版本冲突）。
- 验证（本地、隔离数据目录，全部实际运行）：`cargo test --no-default-features --lib` 64 项通过（新增目录规范化/唯一/解绑 1 项）；`tests/Desktop.Editor.Tests` 236 项通过（新增 10 项：列表标记、视图提示、绑定落库、409 后双方不变、解绑）；`tests/test_headless_service.py` 7 项通过（真实 HTTP 往返含 409，只使用既有两个项目以保持计数断言有效）；桌面 `--smoke-test` exit 0（含创建与改绑目录断言）。
- 未做：未推送远端、未替换用户安装、未在真实工作库上执行；`artifacts/desktop` 因用户正在运行的 `mcp_server.exe` 占用未覆盖，本轮验证发布到 `artifacts/desktop-p6a`。
- 仍待用户动作：存量真实项目目录为空，需要手动绑定一次，否则 P6-B 的 cwd 归属无从匹配。

### P6-B 进度（2026-11-19，已实现并本地验证）

- 服务端 `POST /api/v1/attribution`（`{cwd}`）：只读解析，最长前缀 + 路径分隔符边界（`e:/work/app` 不匹配 `e:/work/app2`），嵌套项目取更深的一层；返回 `candidates` 便于解释"为什么归到这个项目"；`cwd` 为空 400，绝不当作匹配全部。
- 服务端 `POST /api/v1/projects/inbox`：幂等创建固定项目 `inbox`（名称"未归属收件箱（项目待确认）"），供匹配不到的记录落位；该收件箱不带目录，绑定目录返回 400，避免它变成"垃圾桶项目也能被 cwd 抢走"。
- 验证（本地、隔离数据目录）：Rust 65 项通过（新增 1 项覆盖边界、嵌套、大小写/斜杠、空 cwd、收件箱幂等与不可绑定）；`tests/test_headless_service.py` 8 项通过（新增真实 HTTP 用例：20 条合成 cwd 全部命中预期归属，含 `app2`/`app20`/`appx`/`e:/work`/`e:/` 等反例）。
- 未做：hook/CLI 尚未调用这两个端点（P6-D），桌面也还没把收件箱项目单独标识；这些属于后续批次。
- 环境备注：本轮编辑器回归曾在与 Python 套件并行时卡住超过 10 分钟，改为直接运行 Release DLL（CI 同款入口）后 236 项通过、exit 0；并行跑多套服务测试在本机不稳定，串行执行才作为证据。

### P6-C 进度（2026-11-19，已实现并本地验证）

- 服务端 `POST /api/v1/board`（`{limit}`，默认 20、上限 50）是纯投影，不落库：按项目聚合未撤回记录，输出 `items[]`（`project`、`band`、`status{value,declared_date,stale}`、`latest`、`blockers[]`、`next_steps[]`、`last_activity_at`、`last_activity_source`、`review_required`）与 `total_active`/`truncated`/`projects_without_live_records`/`active_rule`。入选与排序规则见 [无界面服务说明](../../docs/HEADLESS_SERVICE.md)；只有撤回记录的项目计入 `projects_without_live_records` 而不出现在看板上。
- 桌面首页顶部"正在做"列表：项目名 / 下一步 / 阻塞 / 最近活动 + 来源；点一行切到那个项目，不写库、不撤回任何记录。若项目是别的宿主新建而本地列表还没有，先重读一次项目再切换。
- **一个被测试逼出来的设计修正**：最初把看板刷新挂在 10 秒调用统计定时器上，结果 headless 编辑器套件出现"打完 PASS 仍 exit 4"和直接卡死两种症状；根因是后台 async 定时刷新的续体和测试手动泵 dispatcher 相互干扰，也让关闭路径多了一层竞态。改成只在打开/刷新/切换范围时重读后，243 项通过、exit 0。产品上也更合理：看板不该跟着调用统计的定时器跑。
- 验证（本地、串行、隔离数据目录）：66 项 Rust（新增看板投影/排序/撤回排除/分页/过期标记 1 项）；243 项编辑与草稿（新增 7 项：面板可见性、下一步文案、band 文案、来源标签、点击切项目、撤回后消失、空看板隐藏）；8 项真实 HTTP/MCP（新增看板断言含排序与撤回）；102 项配置、备份 CLI、工作日志 MCP、P4 质量门槛、30 条误召回探针、桌面 smoke 全部通过。
- 未做：在场（presence）与"哪个会话正在做"、dormant 降级、hook 自动写入（P6-D）、桌面端翻页（当前显示前 7 条 + "另有 N 个未显示"）。

### P6-D 进度（2026-11-19，已实现并本地验证，仅 Claude Code）

- 新增 `graph-memory-cli.exe log`：hook 用的单次写入口，不经过 MCP。先 `POST /api/v1/attribution` 解析 `cwd`，命中写该项目，未命中走 `POST /api/v1/projects/inbox` 且正文首行写"项目待确认（目录未匹配任何项目）"；再 `POST /api/v1/memories` 写 `kind=work_log`。`event_id = wl1:{host}:{session}:{project}:{date}:{outcome 哈希}`，重复调用重放原结果，换结论/换天/换宿主才是新记录。退出码 0/2/3/4，每个请求 3 秒超时。
- 纯逻辑（事件 ID、参数校验、正文与标题组装、本地偏移格式）挪进 `hook_log.rs`，用 `--lib` 单测覆盖；CLI 只剩参数解析与 HTTP。
- 实例发现抽成 `service_discovery` 模块，`mcp_server` 改为引用同一份实现——否则 hook 可能写到与 Agent 不同的工作库。
- `scripts/graph-memory-hook.ps1`：Claude Code `Stop` 封装，读 stdin 事件、从 transcript 末尾取最后一条助手文本、脱敏（`sk-`/`Bearer`/`api_key=`/`token=`/cookie）、600 字截断后调 CLI；失败写 `%LOCALAPPDATA%\GraphMemory\hook-failures\` 并**始终 exit 0**，不阻塞宿主。文件必须是 UTF-8 **带 BOM**，否则 Windows PowerShell 按 ANSI 解码中文会直接语法错误（本轮实测踩到）。
- 验证：`tests/test_cli_log.py` 7 项通过（命中归属写入、重复调用不重复、换结论新增、未匹配进收件箱并标注、四类非法参数都不写、`--dry-run` 不写、`--json` 结构、真实调用 hook 脚本并断言密钥被脱敏）；Rust 5 项新单测覆盖事件 ID 稳定性/敏感性、参数校验、正文与标题规则。
- 未做：DSH（`turn/end`）、Codex、ZCode 的钩子；**没有改动用户真实的 `~/.claude/settings.json`**；hook 是"回合结束"触发而非"任务完成"，一天会积累多条 `in_progress`；脱敏是正则，无法穷尽。接入步骤与排查见 [宿主 hook](../HOOKS.md)。

### P6-E 进度（2026-11-19，已实现并本地验证）

- 看板每行原有"继续"按钮：**只打开该项目绑定的工作目录**（`Launcher.LaunchDirectoryInfoAsync`），由用户在那个目录里开自己的工具；目录不存在、系统未打开都给出具体原因，不静默失败。
- 卡片动作（P6-F 修正）：未绑定目录的卡片不再禁用，而是把按钮换成"**绑定目录…**"，点它就是给这个项目绑目录，绑完即可用"继续"。禁用按钮只是把死路装饰了一下，不能让人往前走。
- 来源标签拆开显示：hook 写入的 `source` 是 `宿主:会话`，界面写成"来自 claude-code（会话 abcdef12…）"——回答"这是谁写的、哪个会话"，长会话 ID 截断显示。
- 明确不做 C/D 档（`claude --resume <id>` 恢复具体会话、`SetForegroundWindow` 抢前台）：前者需要可靠会话句柄与显式确认，后者受前台锁限制、仓库无先例；宁可在文案上少承诺，也不做一个点了没反应的按钮。
- 验证：编辑器套件 249 项通过、exit 0（新增 6 项：无目录禁用继续、禁用原因文案、点击未绑定项目不静默失败、有目录可继续、来源标签含宿主与会话、会话 ID 不得整段显示）。

### P6-F 进度（2026-11-19，看板覆盖面 + 接入规范 + 真实数据视觉验证）

用户反馈两点：①看板看不到真正在做的项目；②应当有一份规范，让任何 Agent 工具自主接入。只读导出真实工作库核对：4 个项目、13 条记录，其中只有 1 条 `work_log`，3 个项目从未写过工作日志、2 个项目没有绑定目录。按原规则（只看 work_log/阻塞/下一步）看板必然为空——这不是界面 bug，是判定口径脱离了真实数据。

- 服务端：`band` 增加 `recent_activity`（`window_days` 默认 14，可传 1–365）与 `stale_activity`；只要项目还有未撤回记录就会出现；`blocked` 单独成档、不再并入"进行中"。卡片新增 `record_count` 与 `days_since_activity`。
- 桌面：状态标签补齐（有更新/很久没动/阻塞中），已结束不显示"下一步"；来源截断加悬浮全文；看板列表加 MaxHeight + 滚动，最小窗口（900×620）下不再压住底部按钮。
- 接入规范：[docs/AGENT_ADOPTION.md](../AGENT_ADOPTION.md) 给出 MCP 配置（JSON/TOML/YAML）、必须写进宿主指令的四条规则、hook 一行命令、自检清单与失败边界。`graph-memory-cli adopt --host <name>` 把这些原样打印，`graph-memory-cli projects` 让 Agent 取真实项目 ID 而不是猜；`scripts/graph-memory-hook.ps1` 增加 `-HostName/-Outcome/-Cwd/-Session/-Status/-Next`，任何能执行命令的工具都能写记录（不再只限 Claude Code）。
- 视觉验证：新增 `scripts/capture-window.ps1`（PrintWindow + 屏幕回退 + 可选改窗口尺寸），对真实工作库的**副本**截取 1176×819 与 916×659 两种尺寸；证据 `artifacts/visual-real2-normal.png`、`artifacts/visual-real3-min.png`。副本由 `graph-memory-backup restore` 生成，未触碰真实工作库。
- 验证：71 项 Rust、8 项 HTTP/MCP、10 项 hook CLI、249 项编辑器、102 项配置、备份与工作日志套件、P4 门槛、30 探针、桌面 smoke 全部通过。
- 仍未做：DSH / Codex / ZCode 的插件级事件（它们现在只能靠工具自己调用那条命令）、会话级"继续"（`--resume`）、stale_activity 的桌面筛选与翻页。