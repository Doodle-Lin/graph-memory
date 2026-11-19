# 无窗口记忆服务

Avalonia 与 MCP 共用此服务，使用方法及边界见 [桌面说明](../desktop/README.md)。当前为可运行开发版，不表示产品设计全部验收完成。

```powershell
cargo build --manifest-path src-tauri/Cargo.toml --no-default-features --bin graph-memory-service --bin mcp_server
./src-tauri/target/debug/graph-memory-service.exe --data-dir "$env:TEMP/graph-memory-demo"
```
必须指定目录；默认随机本机端口，可传 --port。SQLite 独占锁避免同目录多实例，崩溃后自动释放。不下载模型、不注册自启、不导入个人文件、不自动遗忘。

service.json 提供实例、协议、PID、URL、目录，客户端通过 GET /api/service 握手。MCP 设置 GM_MEMORY_V1=1、GM_SERVICE_DIR、GM_SERVICE_EXE 后使用新工具，并按需启动服务；GM_API_URL 保留显式地址方式。

work-memory.db 保存项目、project/personal 范围记忆、修订历史和幂等事件。v1 接口包括 projects、memories、search、context、memories/update、memories/undo、memories/history。更新校验 expected_version，创建要求 event_id。重复事件同内容重放原结果，不同内容报冲突。项目目录用 `POST /api/v1/projects/bind`（`{id,directory}`）：空目录即解除绑定，非空目录唯一，被占用时返回 409 且不改动任何一方；创建和绑定共用同一套规范化（去引号、反斜杠转正斜杠、去尾部斜杠、转小写），因此同一目录不会挂到两个项目上。

未归属记录的归类用 `POST /api/v1/memories/reassign`（`{id, expected_version, project_id}`）：把项目记录移到另一个项目（含从 `inbox` 移出）。它是一次**带版本的移动**——`expected_version` 不符返回 409，个人记录返回 400（没有项目可移），已撤回记录要求先恢复；移动后 `version+1`，旧正文留在 `work_revisions`，并且 `work_memories.project_id` 列与正文同步更新（只改正文会让记录继续出现在旧项目里）。

归属判定用 `POST /api/v1/attribution`（`{cwd}`），只读、不建项目、不写记录：按已绑定目录做**最长前缀匹配**，且要求停在路径分隔符边界上（`e:/work/app` 不会匹配 `e:/work/app2`），返回 `matched`、`method`（`longest_directory_prefix` 或 `none`）、`project`、`candidates`（由具体到宽泛的候选目录）与 `inbox_id`；`cwd` 为空按 400 拒绝，不当作“匹配全部”。匹配不到时调用方用 `POST /api/v1/projects/inbox` 取得（必要时创建）固定项目 `inbox`（名称“未归属收件箱（项目待确认）”），并在正文写明“项目待确认”；该收件箱项目永不带工作目录，也不能被绑定目录（400）。

活跃看板用 `POST /api/v1/board`（`{limit}` 默认 20、上限 50；`window_days` 默认 14、范围 1–365），同样是纯投影、不落库：按项目聚合未撤回记录，返回 `items[]`（`project`、`band`、`status{value,declared_date,stale}`、`latest`、`blockers[]`、`next_steps[]`、`last_activity_at`、`last_activity_source`、`record_count`、`days_since_activity`、`review_required`）与 `total_active`/`truncated`/`projects_without_live_records`/`active_rule`。`band` 取值：`in_progress`（声明日在该记录自己时区今天往前 2 天内且 `in_progress`）、`blocked`（同上但声明 `blocked`，**不合并成进行中**）、`recently_completed`（`completed` 的 `work_log` 在 48 小时内）、`open_items`（72 小时内未撤回的 `blocker`/`next_step`）、`recent_activity`（有其他记录在 `window_days` 内更新）、`stale_activity`（还留有记录但超过窗口）。**只要项目还有未撤回记录就会出现**——真实工作库里多数项目从不写 `work_log`，只按 `work_log` 判定会让看板长期空着；从未有记录、或只有撤回记录的项目不会出现（后者只计入 `projects_without_live_records`）。排序为“有阻塞 → 有下一步 → 最近活动 → 项目 ID”；`stale=true` 表示最新 `work_log` 声明 `in_progress` 但声明日期已早于该记录自己声明的时区当天，界面必须说明“未确认完成”。

## Hook 写入 CLI

`graph-memory-cli.exe log --host <宿主> --session <会话> --outcome <结论> [--cwd <目录>] [--status ...] [--next ...] [--project <id>] [--date/--offset] [--dry-run] [--json]` 是给宿主 hook 用的**单次写入口**，不经过 MCP、不要求模型配合：先 `POST /api/v1/attribution` 解析 `cwd`，命中写该项目，未命中则 `POST /api/v1/projects/inbox` 并在正文首行写“项目待确认（目录未匹配任何项目）”；随后 `POST /api/v1/memories` 写 `kind=work_log`，`event_id` 由宿主/会话/项目/日期/结论哈希组成，重复调用重放原结果。服务地址与 MCP 用同一套发现规则（`GM_SERVICE_DIR`+`service.json`，或 `GM_API_URL`），两者必须指向同一工作目录才能看到同一批记录。退出码：0 已写入（或 `--dry-run`），2 参数不合法未写入，3 服务或 HTTP 失败，4 服务拒绝了复用的事件 ID。每个请求 3 秒超时；`scripts/graph-memory-hook.ps1` 是 Claude Code `Stop` 的封装，仅从 transcript 末尾取最后一条助手文本、脱敏后调用本 CLI，失败写入 `%LOCALAPPDATA%\GraphMemory\hook-failures\` 并始终以 0 退出。

无项目只返回个人经验；有项目只返回本项目与个人经验。上下文保留来源、条件、版本、原案例引用。复制时重新取最新数据。

旧兼容接口使用 service-graph.db，不接触旧 graph.db 或旧全局端口文件。只开启必要的 health/stats/graph/recent/model_status/write/retrieve。新旧模型不自动互通。静态页面及未开放旧接口返回404。

只绑定127.0.0.1，拒绝浏览器Origin请求，尚无完整本机进程身份鉴权。关键词检索，不加载embedding。

请求资源边界（超出即拒绝，不会先读进内存）：请求行+头部合计上限 32 KiB（超出 `431`）；正文上限 1 MiB（超出 `413`，边读边判，谎报超大 `Content-Length` 也会被拒）；单连接读超时 15 秒（`408`）；同时处理连接上限 64（超出 `503`，不排队）；`/api/v1/*` 仅接受 `GET`/`POST`，其它方法返回 `405` 并带 `Allow` 头；畸形请求行/头部返回 `400` 且不影响进程存活。错误响应统一 `application/json; charset=utf-8` 且带 `Content-Length`；拒绝原因与计数写日志、不记正文。正文按声明的 `Content-Length` 切分，因此 `CRLF` 与 `LF-only` 两种行尾的 JSON 请求体都能正确解析。

## MCP 主流程与调用证据

新 MCP 工具通过 /api/v1/agent/call 分发，/api/v1/agent/status 返回每种工具的累计调用、成功次数、最近结果与时间。桌面普通浏览不计为 MCP 调用；调用统计不代表宿主身份或 Agent 采用结果。初始化响应携带记忆使用约定，宿主行为仍需配置指令。失败调用不会增加成功次数；幂等重放算一次成功调用，不等于新增记忆。

上下文最多返回最近 40 条项目记录与 20 条个人经验，超限显式返回 truncated 和总数，正文提示需补充检索。列表搜索目前仍为全表关键词检索，尚未实现大数据量分页。

## 一致性备份

独立 `graph-memory-backup` 工具通过只读事务导出活动工作库并校验文件，使用方法与边界见[备份说明](BACKUP.md)。不需要停止服务；尚无恢复命令。
