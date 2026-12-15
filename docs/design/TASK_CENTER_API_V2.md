# 任务中心 API v2（S1 实现记录）

> 2026-11-26。S1 已落地：数据模型 + `/api/v2/*` + CLI 写入。本文是这一层的契约。设计背景见 [TASK_CENTER_V0.md](TASK_CENTER_V0.md)，界面规范见 [TASK_CENTER_UI_SPEC.md](TASK_CENTER_UI_SPEC.md)。

## 0. 为什么是第二个数据库文件

`graph-memory-backup` 的快照会**拒绝**它不认识的表（[backup_io/snapshot.rs](../../src-tauri/src/backup_io/snapshot.rs)）。把 v2 的业务表塞进已发布的 `work-memory.db` 会让所有 1.0.0 安装的导出一夜之间失效。

所以：**`tasks-v2.db` 与 `work-memory.db` 并列**，v1 的表、路由、语义一个字没动。代价是 v2 暂时没有备份格式（S5 补），这条写在已知缺口里。

## 1. 数据模型

| 表 | 字段 |
| --- | --- |
| `t2_projects` | id、name（唯一）、status、created_at |
| `t2_workspaces` | project_id、path（唯一）、role — **一个项目多文件夹，一个文件夹只属于一个项目** |
| `t2_tasks` | id、project_id、title、goal、state、stage、next_step、blockers(JSON)、done_criteria(JSON)、version、created_at、updated_at |
| `t2_logs` | id、task_id、project_id、at、actor、summary、state_after、next_after、evidence(JSON) — **append-only** |
| `t2_events` | event_id、response — 重试幂等 |

`state ∈ {todo, doing, blocked, done, abandoned}`。`stage` 是自由文本，UI 建议 `设计/实现/验证/发布`。

## 2. 端点

| 方法 | 路径 | 说明 |
| --- | --- | --- |
| GET | `/api/v2/projects` | 项目 + 工作区 + 计数（total/open/blocked/done） |
| POST | `/api/v2/projects` | `{name, workspaces:[{path, role}]}`；重名 409，文件夹被别的项目占用 409 |
| POST | `/api/v2/projects/bind` | `{project_id, path, role}` 追加工作区 |
| POST | `/api/v2/workspaces/remove` | `{project_id, path}` → **只删绑定**：任务、日志、会话一条不动。删掉最后一个时返回 `remaining:0` 并说明"按目录认项目会失效" |
| POST | `/api/v2/v1/memories` | `{project_id}` → **只读**列出 v1 里同名项目的记忆（title/content/source/conditions/created_at），按时间倒序；`retracted_at` 非空的**不返回**，只在 `retracted` 里计数。同名多个 v1 项目时 `matched:false` 并说明不替你选 |
| POST | `/api/v2/import/v1-logs` | `{project_id, dry_run?}` → 把 v1 的**每日记录**迁进 v2，挂在「v1 历史记录（迁移）」这个 `done` 任务下。注意 v1 的每日记录**嵌在 `body.work_log` 里**（`date`/`utc_offset`/`outcome`），也有少数放在顶层——两种都认。`at` = 当天 12:00 + 记录自己的偏移，摘要前置 `〔v1·仅日期〕`，actor 固定 `v1-migration`，`event_id=v1:<id>` 保证幂等。**`retracted_at` 非空的记录不迁**，只计数；纯记忆（无 `work_log`）也不迁 |
| POST | `/api/v2/projects/import` | `{path, name?, dry_run?}` → `created` / `reused` / `would_create` / `needs_confirm`。同一目录导两次是同一个项目 |
| POST | `/api/v2/projects/archive` · `/unarchive` | `{project_id}` → 改状态，记录一条不删；走廊默认不显示归档项目 |
| POST | `/api/v2/projects/rename` | `{project_id, name}` → 改名。名字唯一，撞了返回 409（与新建项目同一句错误） |
| POST | `/api/v2/projects/remove` | `{project_id, confirm:"DELETE"}` → 连任务/日志/会话一起删，不可撤销；没有 confirm 返回 400 |
| POST | `/api/v2/projects/unadopt` | `{project_id, dry_run?}` → 追加过的恢复原文、新建的删除、**被改过的不碰** |
| POST | `/api/v2/projects/adoption` | `{project_id}` → 主工作区里 `AGENTS.md` / `CLAUDE.md` / `.mcp.json` 在不在、是不是我们写的（看标记段）；外加 `status.md` 是否存在。界面用它把已经做过的事标成"已完成" |
| POST | `/api/v2/project/export` | `{project_id, dry_run?}` → 写 `<主工作区>/.task-center/status.md`；文件被手改过则只写 `.new`。分段固定为 **在跑 / 已完成 / 已放弃 / 未写回的会话 / 最近记录**：做完和放弃分开，仍然成立的会话缺口单独列出来并写明"补一条 `task_log` 就消失" |
| POST | `/api/v2/project/drift` | `{project_id}` → `clean` / `stale` / `edited` / `missing`，附说明 |
| POST | `/api/v2/session/open` | `{session_id, host, cwd}` → 按目录认项目；认不出就明说 |
| POST | `/api/v2/session/close` | `{session_id}` → 服务端核对"这次会话有没有日志 / 工作区有没有变动"，改了没写记一条缺口 |
| GET | `/api/v2/activity` | 最近 200 个会话 + **仍然成立**的缺口。每个会话带 `logs_after`（会话结束后该项目又写了多少条记录）——**这不是"这次会话被写回了"**：日志没有会话 id，归因做不到，界面据此只说"之后有 N 条记录" |
| GET | `/api/v2/doctor` | 体检：`{ok, checks:[{key, level: ok/warn/fail, label, detail, fix}]}`。检查项：数据目录（**是否与启动器 / MCP 的默认库一致**）、任务库、hook 脚本、hook 配置、会话观测、项目接入。判断只此一份，CLI 与设置页共用；`fail` 才算"必须修"，`warn` 影响的是可观测性 |
| GET | `/api/v2/backup` | 导出整库 JSON（`format` / `schema_version` / 每表行数） |
| POST | `/api/v2/backup/restore` | `{payload, dry_run?}` → 只允许恢复进空库；先验格式/版本/表/行数，再一个事务写入 |
| POST | `/api/v2/projects/adopt` | `{project_id, api_url, dry_run?}` → 把 `AGENTS.md` / `CLAUDE.md` / `.mcp.json` 落到每个工作区。**只追加不覆盖**；已有标记段但文案过期时报 `updated` 并**只替换两个标记之间的内容**（段外一字不改）——否则改了指令也到不了已接入的项目；`.mcp.json` 已存在则只返回合并片段；`dry_run` 只报告不写盘 |
| POST | `/api/v2/resolve` | `{cwd}` → 最长前缀匹配的工作区；匹配不到返回 `project_id:null` **并说明不猜** |
| POST | `/api/v2/tasks` | 无 `task_id` = 新建；有 `task_id` + `expected_version` = 更新（版本不符 409） |
| POST | `/api/v2/tasks/list` | `{project_id?, state?}`，阻塞优先排序 |
| POST | `/api/v2/log` | **"记录项目状态"的唯一入口**：`{task_id, summary, actor, state?, next_step?, blockers?, evidence?, event_id?}` |
| POST | `/api/v2/report` | `{from?, to?, project_id?}` → 明细，附"没有记录 ≠ 没工作"的口径 |
| POST | `/api/v2/handoff` | `{project_id, task_id?}` → 一段可粘贴的续接摘要（目标 / 下一步 / 卡在 / 最近三条 / 工作区） |
| POST | `/api/v2/open-folder` | `{project_id, path?}` → 在资源管理器打开该项目**已绑定**的工作区 |
| POST | `/api/v2/evidence` | `{project_id}` → 主工作区的 git 证据（分支 / 未提交数 / 领先远端 / 最近提交）；不是仓库就返回 `available:false` + 原因 |

路径用 POST 而不是 GET 带查询串，沿用 v1 的既有约束（[static_server.rs](../../src-tauri/src/static_server.rs) 的 handler 会丢弃 query string）。

## 3. 服务端强制的诚实规则

这些不是文案，是 400：

1. **建任务必须有 `goal`**——"没有存在理由的任务就是一条笔记"。
2. **`state=done` 必须所有 `done_criteria` 已勾选**。
3. **`state=blocked` 必须至少一条 `blocker`**。
4. **更新必须带读到的 `expected_version`**，否则 409，不覆盖别人的写入。
5. **`event_id` 相同不写第二条**，直接返回上次的响应（hook 重试安全）。
6. **目录匹配不到项目时不猜**，返回 `project_id:null` 与原因。
7. **会起进程的接口不接受任意路径**：`open-folder` 只接受该项目已绑定的工作区，未绑定一律 400，路径不存在 404，非 Windows 501——先校验再 spawn，绝不把用户没绑定过的路径交给 `explorer.exe`。

错误信息保持**英文**（对 MCP / CLI 稳定可判），中文翻译放在界面层（`web/index.html` 的 `ERROR_HINTS`）；未命中翻译规则的原文照旧显示，不糊弄成"出了点问题"。

## 4. CLI（写入路径）

```powershell
# 建任务（项目先由 UI/接口建好）
graph-memory-cli task add --project p-xxxx --title "任务数据模型" --goal "让任务成为一等公民" `
  --stage 设计 --criteria "DDL 评审;备份白名单同步" --next "写 S1 的 DDL"

# 记录状态（人和 AI 走同一个接口）
graph-memory-cli task log --id t-xxxx --summary "DDL 写完，备份白名单还没动" `
  --actor claude-code --state doing --next "改 snapshot 白名单" --event "host:session:stage1"

# 看任务
graph-memory-cli task ls --project p-xxxx
```

`GM_API_URL` 可指向任意实例（`--data-dir` 起的隔离服务也行），`--json` 出原始响应。

### 4.2 MCP 工具面（S2 已实现）

和记忆工具共用**同一个** MCP server（`GM_MEMORY_V1=1` 时是 5 个记忆工具 + 5 个任务工具，共 10 个）。拆成两个 server 意味着宿主多接一次，而这两类能力在同一个会话里必须同框：认出项目 → 看任务 → 干活 → 写回状态。

| 工具 | 作用 |
| --- | --- |
| `task_resolve` | `{cwd?, include_done?}` → 项目 + 在跑的任务（含下一步、阻塞、完成条件进度）；匹配不到明确说 `no_match`，不猜，**并给出两条把它变成项目的具体做法**（界面导入 / `task import --path`）。**仍然成立的会话缺口会一并警告**（"有 N 次会话改了工作区却没写记录"），并且提示补一条 `task_log` 就消失 |
| `task_list` | `{project_id?, state?}`，按 阻塞→进行中→未开始→已完成→已放弃 排序 |
| `task_set` | 建/改任务；新建要 `goal`；改要 `task_id + expected_version` |
| `task_log` | **"记录项目状态"的唯一入口**；`actor` 缺省取 `GM_ACTOR`，`event_id` 缺省自动生成（重试请自带） |
| `work_report` | `{from?, to?, project_id?}` → 日志明细，缺口如实说明 |

服务端的硬规则在这里被翻译成人话再返回给模型（`state=done` 缺完成条件、`state=blocked` 缺 blocker、版本冲突、缺 `goal`、id 不存在），提示它**照着改**而不是换说法绕过。

复现验证（真起服务 + 真走 stdio + HTTP 侧独立核对数据库）：

```powershell
python scripts/verify-task-mcp.py
# 18/18 通过：工具在位、resolve 认出项目、log 落库且只有一条、被拒的写入没有落库、版本推进到 2
```

各宿主的接入方式与实测现状（Claude Code 已跑通、Codex 环境待接通、DSH 未接）见 [宿主接入](TASK_CENTER_HOSTS.md)。

## 5. 验证证据（本机实测）

| 证据 | 结果 |
| --- | --- |
| `cargo test --no-default-features --lib` | **86 passed**（含新增 9 个任务用例；v1 的 77 个未回归） |
| 真实进程 + HTTP | 建项目（2 个工作区）→ 建任务（2 条完成条件）→ `resolve` 取最深工作区 → 写日志（状态变更 + 下一步）→ 同 `event_id` 重试不重复 → `done` 被 400 拒绝 → 报告聚合正确 |
| 中文往返 | `{"name":"车载语音打标"}` 原样存取 |
| CLI 真实调用 | `task add` / `task log` / `task ls` 全通；`--state done` 被拒时退出码 4 并给出中文原因 |
| 文件隔离 | 同一数据目录下 `work-memory.db` 与 `tasks-v2.db` 并存，v1 不受影响 |

顺手修的一个真实缺陷：`--project --title x` 会把 `--title` 当成项目 ID，现在缺值直接报"缺哪个参数"。

## 6. 界面接入（原型已接真实数据）

```powershell
# 推荐：用启动器（自动选端口、起服务、开浏览器）
.\start-task-center.cmd
# 或者
.\scripts\start-task-center.ps1 -Port 8760 -NoBrowser

# 等价的手工命令（注意服务不在 PATH 里，要用相对路径）
.\src-tauri\target\debug\graph-memory-service.exe --data-dir %TEMP%\tc --port 8738 --web-root web
```

界面与 `/api/v2` **同源托管**（`web/` 下三个文件：index.html + app.css + app.js），浏览器不需要任何跨域放行。

为什么必须同源：另一种做法是给浏览器加 CORS 头或 Origin 白名单，那会削弱"本机服务不接受浏览器 Origin"的既有边界（[static_server.rs](../../src-tauri/src/static_server.rs) 的 403 规则）。同源托管一行代码都不用放宽。

界面的两种数据源，侧栏左下角**永远写明是哪一种**，不伪装：

| 打开方式 | 行为 |
| --- | --- |
| `http(s)://`（服务托管） | 读真实数据；建项目、绑文件夹、新建任务、记录状态全部直接写库 |
| `file://`（双击打开） | 退回演示数据，左下角写"演示数据 · 未连接服务" |

验证钩子：打开 `#/?selftest=1` 时页面自己调 `task_log` 写一条（仅在原型里，用来证明"界面 → 接口 → 库"这条链路通）。

## 7. 验证证据（含界面闭环）

| 证据 | 结果 |
| --- | --- |
| `cargo test --no-default-features --lib` | **86 passed**（含 9 个任务用例；v1 的 77 个无回归） |
| 真实进程 + HTTP | 建项目（2 工作区）→ 建任务（3 条件）→ resolve 取最深工作区 → 写日志 → 同 event_id 重试不重复 → done 被 400 拒绝 → 报告聚合 |
| CLI 真实调用 | `task add` / `task log` / `task ls` 全通；`done` 被拒时退出码 4 + 中文原因 |
| **界面读真实数据** | 服务托管页截图为 CLI 写入的真实内容（项目、阻塞、三个宿主的最近写入时间） |
| **界面写真实数据** | `#/?selftest=1`：报告条数 5 → 6，新条目 `actor=human`、任务名正确，走廊首卡"现在"即为该条目 |
| 中文往返 | `{"name":"车载语音打标"}` 原样存取 |
| 文件隔离 | `work-memory.db` 与 `tasks-v2.db` 并存，v1 不受影响 |

## 8. 已知缺口（下一步）

| 缺口 | 归属 |
| --- | --- |
| `tasks-v2.db` 没有备份/恢复格式 | S5 |
| 项目创建只能走接口 / 界面 prompt，CLI 没有 `project add` | S2 |
| MCP v2 工具面（`project_resolve` / `task_list` / `task_set` / `task_log` / `work_report`） | S2 |
| 新建任务/建项目用 `prompt()`，不是正式表单 | S3 打磨 |
| 无删除/归档任务、无工作区解绑（有意为之，先禁止破坏性操作） | 待定 |
| `stage` 未做枚举校验（自由文本） | 待定 |
| 时间戳全部 UTC RFC3339，日报按 UTC 日期分组（与 v1 的"当地工作日"口径不一致） | S4 必须统一 |
| 界面文件仍在 `docs/design/`，发布前要移到 `web/` 并有 `index.html` | S3 打磨 |
