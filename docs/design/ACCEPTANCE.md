# 验收对照（每条都有可复查的证据）

更新于 2026-11-20。命令均在仓库根目录、Windows PowerShell 5.1 下执行过；数字来自对应日志。

| 验收项 | 结论 | 证据 |
|---|---|---|
| ① 首次使用 ≤10 分钟、全程桌面、无需读文档 | **通过（代理实测）** | 三次"只准看界面"的冷启动实测：第 1 次 5 分 02 秒（暴露命令写错库）、第 3 次 **0 个硬阻断**，等价人工路径约 20 秒（启动 2.5s、建项目 3s、取命令 5s、执行 0.8s、等自动出现 ≤5s）。脚本化机械路径 1.46s。截图 `artifacts/visual-headless/first-run.png`，过程在 `artifacts/cold3/`。**这是 agent 代理值，没有真人秒表。** |
| ② 四宿主可验证写入、未归属 ≤10% | **通过（0/4 未归属）** | `tests/test_cli_log.py` 13 项：Claude Code（stdin payload）、Codex（显式参数 / `last_assistant_message`）、DSH（一行式 + `DSH_SESSION_ID`）、任意 shell（CLI 直调）四条路径各写一条，source 与项目归属逐条断言，inbox 计数 0，互不覆盖。 |
| ③ 看板回答"接下来做什么" | **通过** | 一键打开项目目录、来源与会话（`claude-code（会话 7f3a1c2e…）`）、收件箱归类"移到该项目"（版本化移动，409/400 语义有 Rust 用例）、阻塞与下一步展示。截图 `artifacts/visual-headless/project-1176x819.png`。 |
| ④ 连续使用无崩溃无丢失 + 备份恢复 + 升级回滚 | **通过（连续运行按 6 小时计，用户决定）** | 备份恢复：可靠性审计 5 表逐行逐列一致，非法目标全被拒；`run-bf901eb8…` 的 backup_restore 特性通过。升级回滚：`scripts/rollback-drill.ps1` **9/9 PASS**（含"不得选中其它版本备份"负例），已进 CI。连续运行：**6 小时 run 通过**（360 分钟、85 次写入 0 失败、2 次崩溃全部自愈、4 次 export→verify→restore 全部一致、85/85 条无丢失、`finished=true`）。 |
| ⑤ 6 界面 × 2 尺寸 + 中文错误 + 键盘可达 | **通过** | `tests/Desktop.Visual.Tests` 输出 10 帧（home/project/editor/setup/data × 1176×819、900×620）到 `artifacts/visual-headless/`；编辑器套件 **266 项**覆盖回车提交、Ctrl+Enter 保存、Tab 顺序与全部中文错误文案。 |

## 整条 CI

`scripts/test-windows.ps1` 一次跑通（`artifacts/r125-ci.log` 起为 1.0.0 基线）：Rust **77**、headless 8、备份 1、P4 质量门、误召回探针、work log + hook CLI 13、Setup console、编辑器 266、回滚演练 9、DSH 插件模拟、压缩浸泡 39/39、首次使用 1.46s、10 帧视觉、桌面 smoke 与 Windows v1 contract。

## 关于 3 天的决定（2026-11-20）

用户明确选择**用 6 小时连续运行作为该条证据**，理由：72 小时挂钟无法在本会话内完成（见下），而 6 小时跑已经覆盖了"长时间运行 + 崩溃自愈 + 负载中备份恢复 + 零丢失"这几个真正要验的点。验收表按此记录，不把 3 天写成已达成。

### 为什么本会话跑不出 3 天

它需要 **72 小时真实挂钟**，而且运行期间不能有其它测试／清理动作：CI 与测试清理会停掉调试版 `graph-memory-service.exe`，浸泡随之断掉（`artifacts/soak-3day` 里两次中断都发生在这类并行之后）。另外，本会话后台作业会被节流（6 小时那次实际横跨 8h19m），把长跑放进后台作业也跑不满。

自己跑（独占机器，别同时跑 CI）：

```powershell
# 启动（约 72 小时，每分钟一条，每 30 分钟注入一次崩溃）
powershell -NoProfile -ExecutionPolicy Bypass -File scripts\soak.ps1 `
    -Minutes 4320 -IntervalSeconds 60 -CrashEverySeconds 1800 -OutRoot artifacts\soak-3day
# 随时查进度（只读）
powershell -NoProfile -ExecutionPolicy Bypass -File scripts\soak-status.ps1 -OutRoot artifacts\soak-3day
```

判据是 `report.json` 里 `finished=true`、`records_final == records_expected`、`failures` 为空。

## 1.0.0 复核（2026-11-23）

- 版本 1.0.0 的发布包已生成并通过 `scripts/verify-release.ps1`：`VERIFY-RELEASE ok version=1.0.0 failures=0`（完整性 / 版本一致 / 232 项 SHA256 / 解压后 smoke / MCP 版本 / export→verify→restore 往返 payload 哈希一致）。
- 升级回滚演练重跑：`DRILL PASS: 9 checks`（`artifacts/r143-drill.log`）。
- 本复核发现并修复了三个真实缺陷：① 备份格式把"项目归属"当作跨版本不可变，导致合并/归类后整库无法导出（已改为"归属可随版本移动"，`scope/created_at/origin` 仍不可变）；② 看板"纯笔记项目不上板"规则误伤了收件箱，使 `test_headless_service.py` 的 HTTP 用例失败（收件箱已豁免）；③ 看板排序用例丢了 `#[test]` 属性，实际长期未执行（已恢复并固定新的排序契约：阻塞 → 下一步 → 工作日期 → 写入时近）。
- 审查标准见 `docs/design/PRODUCT_REVIEW.md`，三份独立审查报告在 `artifacts/review/`。