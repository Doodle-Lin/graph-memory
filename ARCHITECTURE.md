# Graph Memory 架构入口

当前入口是 `start-task-center.cmd`。在项目中管理文件夹、任务和协作。报告汇总任务日志，设置管理服务和可选的自动记录。

- [项目协作说明与设计取舍](docs/TEAM.md)
- `web/` 提供项目界面。`scripts/team/server.py` 复用本机 Rust 服务，转发任务请求并处理项目协作。直接使用 Rust 的 `--web-root` 只提供基础任务界面。
- `src-tauri/src/tasks.rs` 管理 v2 项目、工作区、任务和日志。协作关联任务 ID，复核通过后追加日志。协作文件与任务库分别保存。
- `scripts/team/roundtable.py` 处理发言和复核。每个项目当前会话的恢复数据在服务数据目录的 `roundtable/` 下，成员通过项目里的 `.task-center/rounds/` 交换文件。
- 员工与协作已打通：值守中的员工空闲时自动参与进行中的圆桌（`join.py serve_roundtable`），成果验收通过或协作 ready 时摘要回流记忆库；界面员工页从 3 秒轮询升级为 SSE 推送、断流回退轮询。
- `scripts/team/staff.py` 处理跨任务的项目员工：入职、派工、执行、验收与人工裁决。房间在项目里的 `.task-center/employees/`，终端值守复用 `join.py --employee`。
- `scripts/team/memory_ctx.py` 给值守员工注入项目上下文（任务目标、最近日志、交付摘要）；`/api/v2/memory/inject`（`tasks.rs`）把验收通过/协作就绪的成果摘要幂等回流进 v1 记忆库。
- Avalonia 桌面端与 v1 记忆库保留为旧版入口。项目资料可只读查阅匹配的历史记忆。

- [使用与构建](README.md)
- [服务协议、实例发现与数据边界](docs/HEADLESS_SERVICE.md)
- [桌面行为与当前限制](desktop/README.md)
- [长期规划](docs/design/LONG_TERM_PLAN.md)与[实际验收台账](docs/design/EXECUTION_LEDGER.md)

原 Tauri、向量图谱及七工具架构见[旧架构归档](docs/legacy/ARCHITECTURE.md)。旧架构的优化成果不代表 v1 已实现；两种数据模型不自动互通。
