# 任务中心 · 记录项目状态（Agent 技能）

> 给任何接入本机任务中心的 AI 工具用：**开工前认清项目，干完一段写回状态，需要新工作就建任务**。
> 工具来自 `graph-memory` MCP server（v2 工具面），数据落在本机 `tasks-v2.db`，不上云。

## 一句话

干完一段有意义的工作，调 **`task_log`** 写一条：**一句事实 + 一个状态 + 一句下一步**。不要攒到最后一次写，也不要一次写一串。

## 五个工具

| 什么时候 | 调什么 | 关键参数 |
| --- | --- | --- |
| 开工前 | `task_resolve` | `cwd`（当前目录）；不填用进程 cwd |
| 不知道该写哪条 | `task_list` | `project_id`、`state`（可选）；要连已完成/已放弃一起看，用 `task_resolve` 的 `include_done` |
| 干完一段 | `task_log` | `task_id`、`summary`、`state`、`next_step`（阻塞时 `blockers`） |
| 发现新工作 | `task_set` | `project_id`、`title`、`goal`（必填）；改已有任务要带 `expected_version` |
| 写日报/周报 | `work_report` | `from`、`to`（YYYY-MM-DD，含当天） |

`task_resolve` 返回项目名、项目 id、工作区路径，以及**正在进行的任务**（含每条的下一步、阻塞、完成条件进度）。

## 状态只有五个

| state | 意思 |
| --- | --- |
| `todo` | 定了要做，还没开始 |
| `doing` | 正在做（默认写这个） |
| `blocked` | 卡住了，必须写 `blockers` |
| `done` | 做完了，必须先把 `done_criteria` 全部勾上 |
| `abandoned` | 不做了（可恢复；人可以在界面上点「恢复这项任务」） |

没有 `in_progress`、`finished`、`paused` 这类词——写了会被服务端拒绝。

## 工具会主动提醒你两件事

1. **没匹配到项目**：`task_resolve` 会说 `no_match`，并给出两条把它变成项目的做法（界面导入 / `graph-memory-cli task import --path <目录>`）。**不要猜 project_id，也不要自己造一个**；要么按提示让用户建，要么停下。
2. **历史有缺口**：它还会说"这个项目有 N 次会话改了工作区却没写记录"。那不是让你去解释历史，而是提示：**这次写回时把缺口补上**——写一条能说清那段时间做了什么 / 或明确"没有可写的进展"的日志，补过之后这条提醒就不再出现。

## 「记录项目状态」固定话术

用户在宿主里说「记录项目状态」时，等同于：

1. `task_resolve(cwd=当前目录)` 找到项目与任务；
2. 选**这次真正在推进的那一条**（不是列表第一条）；
3. `task_log` 写一条。

如果这次推进的是新工作（列表里没有），先 `task_set` 建任务（`goal` 必填），再对它的 `task_id` 写 `task_log`。

## 好的写法 vs 坏的写法

**好**：

```
summary: 把 DDL 写完了，snapshot 白名单还没动
state:   doing
next_step: 改 snapshot 白名单，跑一次 export→verify→restore
```

```
summary: 构建停在 pip install，日志显示仍在访问 pypi.org
state:   blocked
blockers: ["apt 源替换后 pip 仍走公网，怀疑基础镜像写死 index-url"]
next_step: 拿到 nexus 只读账号后重试
```

**坏**（会被服务端拒绝，或者写进去也没用）：

| 写法 | 问题 |
| --- | --- |
| `state: done`，但 `done_criteria` 还没全勾 | 服务端直接 400。完成条件就是"怎么算做完"的判据，没勾完不算做完 |
| `state: blocked`，但不给 `blockers` | 服务端直接 400。说不清卡在哪，等于没记录 |
| `summary: 继续优化了一些细节` | 没有事实。下一次开会话看到这句，等于没写 |
| `summary: 计划明天重构鉴权` | 这是计划不是事实。计划写在 `next_step` 里 |
| 一次 `task_log` 写五条任务的状态 | 没有这种接口。一条日志只写一条任务 |

## 服务端会拒绝的三件事（照着改，别绕）

1. **`done` 必须所有完成条件已勾选** → 先用 `task_set`（带 `expected_version`）把做完的条件勾上，再 `task_log` 标 done；或者这次就写 `doing`。
2. **`blocked` 必须至少一条 `blocker`** → 补一句"因为什么、缺什么、在等谁"。
3. **版本冲突（409）** → 这条被别处改过。`task_list` 重新读 `version`，再带新的 `expected_version` 重试。

被拒绝时**不要换一种说法绕过规则**——那等于把假状态写进库，而这个工具的全部价值就是状态可信。

## 边界

- 一次只写一条日志，不要批量刷。
- 不写"已完成"除非真有证据（测试通过、产物存在、用户确认）。
- 不修改历史：写错了再写一条更正，服务端日志是只追加的。
- 不猜项目：`task_resolve` 说 `no_match` 就停下，让用户建项目/绑文件夹。
- 状态判定由服务端裁决，模型只负责如实描述。

## 重试与幂等

同一次写入重试时**保持同一个 `event_id`**（例如 `{host}:{session}:{stage}`），服务端据此去重；换了 `event_id` 就会真的写两条。

## 自检

宿主里跑一轮，应当看到：

- `task_resolve` 返回项目名与至少一条任务（否则先让用户建项目并绑目录）；
- `task_log` 返回"已记录（l-xxxx）… 状态 … 版本 vN"；
- 界面走廊上那个项目的「现在 / 下一步」立刻变成刚写的内容。
