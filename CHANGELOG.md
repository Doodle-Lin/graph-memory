# 变更记录

格式：`## [版本] - 日期`，只记录用户可感知的变化与必须知道的行为约定。

## [1.0.0] - 2026-11-23

第一个可发布版本。定位：**本地优先**的记忆与看板工具，用宿主 hook 自动记录、用看板回答"接着做什么"。

### 记录与看板

- 看板按"工作日期"排序（回填的历史会话不会因为写入时间而霸占第一屏），卡片显示上次结论、下一步、阻塞、以及**工作区证据**（分支、未提交改动数、领先/落后、最后提交时间）。
- 看板分两段：进行中/有待办/阻塞/有更新/很久没动，与"最近完成"分开。
- 只有历史笔记的项目不再计入"正在做"（它们仍可搜索、仍在左侧项目列表里）。
- 收件箱归类：`移到该项目` 是**带版本的移动**（`version+1`，旧正文留在版本历史）。
- 项目合并：`POST /api/v1/projects/merge` 把同一产品的多个 worktree 项目合并为一个，逐条留痕；空项目可删，非空拒绝。

### 自动写入（不再依赖模型自觉）

- `scripts/install-host-hooks.ps1`：一条命令给 **Claude Code**（`~/.claude/settings.json`）与 **Codex**（`~/.codex/config.toml`）装上回合结束钩子。默认 dry-run，写前备份，`-Uninstall` 卸载后与原文件**字节一致**，保留你已有的 Stop hook / notify / mcp_servers 与文件编码。桌面接入页有对应按钮（装上自动写入 / 取消自动写入）。
- `scripts/graph-memory-hook.ps1`：宿主通用入口，支持 `-ServiceUrl` 固定服务地址、`last_assistant_message` 优先、`GM_HOOK_DEBUG=1` 时把每次执行写进 `hook-failures\debug.log`。
- `scripts/graph-memory-log.ps1`：一行式写入，供 DSH / ZCode / 任意 shell 在收尾时调用。
- DSH：`dsh-plugins/graph-memory-hook/`（bundle 源码，**未随安装包安装**；需在 DSH 里自行启用）。ZCode 目前没有已核实的 hook 能力，只能一行式。

### 命令行

- `graph-memory-cli board [--limit N] [--days N] [--json]`：终端里的看板，与桌面同源（同一 `/api/v1/board`）。
- `gm`（随包发行）：`gm` = 看板，`gm --limit 5` = 带选项，`gm log …` = CLI 透传。无需任何环境变量即可找到默认库。
- `graph-memory-cli adopt --host <host> [--format json|toml]`：打印宿主接入片段。

### 数据与备份

- `graph-memory-backup export / verify / restore`：恢复只写空目录，绝不覆盖现有工作库；导出->校验->恢复往返后重新导出的 payload 哈希一致。
- **项目归属允许跨版本变化**（移动/合并是显式操作），而 `scope`、`created_at`、`origin_memory_id` 仍不可变；旧版本保留旧项目 id。
- 导入：`scripts/backfill-sessions.mjs` 从 Claude Code / Codex / DSH / ZCode 的本地会话只读扫描，按**仓库根**（解析 worktree 指针）建项目并回填工作日志，默认 dry-run、`event_id` 确定性、可重复运行。

### 修复（发布前发现的阻断项）

- `scripts/package-release.ps1` 缺 UTF-8 BOM，在 Windows PowerShell 5.1 下**无法解析**（中文被按 ANSI 解码），发布包根本打不出来。已修复并加入脚本级 BOM 检查习惯。
- CLI 在无 `GM_*` 环境下会退回历史端口 9121 并报"服务不可用"，而托管服务健康。现在按 显式 `GM_API_URL` → `GM_SERVICE_DIR` → `%LOCALAPPDATA%\GraphMemory\workspace-v1` → 历史端口 依次发现，必要时用同目录的 `graph-memory-service.exe` 拉起。
- 升级脚本在服务满载时过早判定"启动失败"：就绪等待 25s→60s、回滚恢复等待 20s→40s。

### 升级注意（1.0.0）

- 安装目录带版本号，宿主配置里的 MCP 路径不会自动跟着变。升级后请运行
  `scripts/upgrade-local-install.ps1 -Apply -RepointHosts`（会先备份宿主配置），否则 Agent 会继续用旧构建且不报错。
  不带 `-RepointHosts` 时脚本也会把这些条目列出来。

### 已知限制（发布时明确不承诺）

- **未在真实宿主回合里验证过**：钩子安装器与 hook 脚本通过临时 HOME 与隔离服务测试，但没有跨真实 Claude Code / Codex 回合的端到端证据。首次启用 Codex 钩子需要在 TUI 里批准一次信任。
- DSH 插件未安装、未验证；ZCode 无 hook 能力。
- 无自动更新、无代码签名、无安装器（提供 ZIP + 校验和，靠 `scripts/upgrade-local-install.ps1` 原地升级与回滚）。
- 单机单人：无账号、无同步、无多人协作。（这是 1.0.0 发布时的边界；当前开发版的任务中心已在项目内提供 AI 协作与员工值守，见 README。）
- 启用语义检索时会从 `https://hf-mirror.com` 下载 embedding 模型（`bge-small-zh-v1.5`）到本地缓存；纯关键词模式不联网。
- 3 天连续运行未跑满（以 6 小时连续运行作为替代证据，详见 `docs/design/ACCEPTANCE.md`）。
