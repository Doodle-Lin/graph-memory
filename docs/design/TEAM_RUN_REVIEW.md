# 真实团队运行复盘（2026-12-17 14:32–14:47）

> 取证对象：2026-12-17 14:32:20–14:47:04 的一次真实「AI 员工」运行。项目房间 `p-02400a1a`，数据在 `.task-center/employees/`；启动/移出等动作由发起人在页面完成，主 AI 为知微。
>
> **取证口径**：全程只读；未运行 git、未改代码、未在浏览器点击、未执行 `os.startfile`。实时状态取自 `127.0.0.1:8752` 的 `/staff/state` 与磁盘快照。
>
> **两个「现在」**：
> - **基线**：2026-12-18 09:25–09:30 的工作区（与 lead 所述 HEAD 7dea1d3 对应；未运行 git 校验）。
> - **在改**：09:33 起 `team-engine`（task-10）改 `scripts/team/**`、`team-ui`（task-11）改 `web/staff.js`；截至 09:56 两项仍 in_progress（`verify-team-ui.py` 09:56 已出现、仍在跑；`verify-team.py` 09:55 仍在改）。报告把「基线」与「在改（未验收）」分开写，不把在改当已修。
> - 真实服务 PID 80560 启动于 12-17 17:55，仍执行启动时的字节码（`server.py:29-38` 的 `code_stamp` 只在启动/替换时比较）；今天 09:33 后的改动**重启后**才会在真实页面生效。
>
> **取证期间的数据变化**：`.task-center/employees/board.json` 事件数由 71 变为 73（09:33:56、09:42:28 各一条「协议更新 · 房间规则已同步为最新版本」，是 `team-engine` 改 `EMPLOYEE.md` 后被真实服务同步进来的）；`tickets` 仍为 25 张，12-17 的 6 张票内容未变。个人房间的票数在 09:32–09:42 间由 16 变为 17（新增 `ea1a92d6` 的回复与 `18ca9a51` 工单），属于当前正在发生的运行。

## 结论摘要

1. **这轮实际只发生了一件事**：14:32:20 发起人发「能做啥」，14:35:15 知微把问题答成 3 张只读审查工单；3 张全部没有交付（2 张「本轮无法完成」、1 张被移出停止）。不是 AI 拒绝干活，是**派工前不知道谁能读文件**。
2. **分工不缺验收标准，缺的是可核对的分工载体**：3 张 work 各有 4 条 criteria，但 plan 回复只说「引擎、界面、协议对齐三个角度」，没写谁做哪件、交付形式、复核人；plan 回复 1074 字在基线上默认折叠，而 work 卡在上方全展开。
3. **没有讨论；有复核但只看到空交付**：12-17 的 6 张票里 opinion=0、summary=0；2 张 review 都由主 AI 知微做（非作者）、都判 escalate，复核对象是「未完成」文本，不是真实交付；听澜的 work 无复核。12-16 有 1 次「大家好」讨论和 4 次主 AI 复核，说明机制存在，但只在显式触发时发生，且复核始终只在主 AI 一侧。
4. **「成果按钮没有用」是准确的**：12-17 这轮 0 accepted；整个房间 `results/` 目录不存在、`output/` 为空；30 份回执全部只是 `{"status":"ok"}`，没有任何文件交付；12-16 的 4 张 accepted 也全是纯文本。点击「正式成果」的实际效果是**按需创建并打开一个空的 `results` 目录**，成功无提示；「打开交付」从未实现。
5. **问题分层**：能力声明/派工校验、真交叉复核、讨论默认、成果归档统一，是**引擎/协议**问题；分工表、复核关联、成果清单/空态、按钮文案与反馈，是**界面**问题。09:33 起两项任务正在改这些点；截至 09:53 工作区已出现能力校验、reviewer 接单、`results` 顶层字段与成果对话框，但**仍在进行/未验收**，旧房间/旧票不会追溯归档，真实 8752 仍是旧进程，个人房间新工单仍派给了一位当时已离线 205 秒的成员。
6. **一句话**：用户看到的「分工不清、没有讨论复核、成果按钮没用」三个现象，都指向同一件事——**旧的非受控文本流没有分工表、没有复核证据链、没有成果落点**；12-17 恰好全程落在这条旧流里。

## 时间线（12-17）

| 时间 | 事件 | 证据 |
| --- | --- | --- |
| 14:22:59–14:23:05 | 移出 织忆-7042、清源、砚秋 | events 43–45 |
| 14:23:29/30 | 启动值守 Claude Code · claude-1e8f；加入文本「由 Claude Code 值守 · 本机常驻轮询」 | events 46–47；receipt 14:23:30 |
| 14:23:56/57 | 启动值守 Claude Code · claude-4477；同文本 | events 48–49；receipt 14:23:57 |
| 14:26:30 | 听澜加入：「能力、擅长领域与值守方式：被唤醒式。专长：Python/TypeScript 代码审读…」 | event 50；receipt 14:26:30 |
| 14:32:20 | 发起人：「能做啥」 | plan `144e5d63…` text |
| 14:35:15 | 知微回复 1074 字并派 3 张 work | plan `144e5d63…`；work `68672c30…` / `006ddbdc…` / `b4df2df4…` |
| 14:35:33 | claude-4477 回「未完成，如实说明」；系统建 review `3da54797…` | work `006ddbdc…`；review `3da54797…` |
| 14:35:40 | claude-1e8f 回「本轮无法完成该只读审查」；系统建 review `7c3bbc5a…` | work `68672c30…`；review `7c3bbc5a…` |
| 14:38:16/17 | 知微写两条复核，均 escalate；两张 work 转 `decision` | review `7c3bbc5a…` / `3da54797…`；work reason |
| 14:47:00–04 | 移出 claude-1e8f、claude-4477、听澜；听澜的 work `b4df2df4…` 停止，reason「成员已离职」 | events 57–59；work `b4df2df4…` updated=14:47:04 |
| 14:47:14/56 | 启动 claude-7844、claude-0ba1（当前在册成员） | events 60–63 |
| 15:31–18:14 | 6 次「协议更新」；此后无新票 | events 64–69/70 |

12-17 的 6 张票：`144e5d63` plan done；`68672c30` work decision；`006ddbdc` work decision；`b4df2df4` work stopped；`3da54797` review done/escalate；`7c3bbc5a` review done/escalate。**0 accepted、0 artifacts、0 opinion、0 summary**。

---

## 1. 分工不明确

### 现象

- 14:32:20 的 plan 原文是「能做啥」（`144e5d63…`，text）。14:35:15 的回复先答四类活，末尾写：
  > 「【本轮派三件只读审查（不碰源码、不建分支）】分别对应引擎、界面、协议对齐三个角度，互不重复。交付直接回文本即可。」

  **没有写谁负责引擎、谁负责界面、谁负责协议；没有写交付形式、复核人。** 回复同时写明团队是「claude-1e8f、claude-4477（均由一键启动的 Claude Code 常驻轮询）、听澜（被唤醒式）」。
- 同秒落成 3 张 work，分工信息只存在于 work 卡：
  - `68672c30…` → claude-1e8f：「只读审查主工作区… git diff 相对 HEAD 3e6f260… 每条含 文件:行号…」；criteria 4 条（机制覆盖、行号+证据、静态/实跑标注、未改真实房间）。
  - `006ddbdc…` → claude-4477：「只读审查 web/staff.js、web/app.css 与 server.py 的员工页交互…」；criteria 4 条（3-5 条+行号、成品文案、至少 1 处漂移、标注未验证）。
  - `b4df2df4…` → 听澜：「独立核对 SKILL.md（56 行，13:25 版）与 staff.py/join.py/server.py… 给一致性矩阵」；criteria 4 条。
- **3 张 work 的 group 都是各自的 id**（不是 plan 的 group），plan 与 work 没有聚合；base 页面不渲染 `parent`，也没有「分工」区块；criteria 在 base 只显示为 `1. … 2. …`（无「验收标准」标题，base `web/staff.js:370`）。
- 结果：`68672c30` 回复「本轮无法完成该只读审查，如实说明：本次调用是 JSON-only 模式，未向我提供任何源码/diff 内容，且明确禁止调用工具……未运行任何命令，未读取任何文件」；`006ddbdc` 回复「【未完成，如实说明】本轮我处于“只回 JSON、不调工具”的模式……没有 web/staff.js、web/app.css、server.py 的任何内容」；`b4df2df4` 没有回复，14:47:04 被移出后 `stopped`，reason「成员已离职」。
- 知微在复核里自认：
  > 「责任在我：我按「有工具、能读仓库」的会话设题，却派给了「一键启动的 JSON-only 员工」。把他挂在「未完成」上是我的验收口径错误，不是他的能力问题。」（`7c3bbc5a…`）
  > 「责任在我：这张单要求行号级审查，而他的模式拿不到任何源码，任何行号都只能是猜。他拒绝编造行号是对的。」（`3da54797…`）
- 入职声明（原文）：
  - claude-1e8f / claude-4477：「加入团队 · 由 Claude Code 值守 · 本机常驻轮询」——**未声明能否读文件/跑命令**。
  - 听澜：「加入团队 · 能力、擅长领域与值守方式：被唤醒式。专长：Python/TypeScript 代码审读与缺陷定位……」——写了专长与值守方式，**未明确写「能读取项目文件」**。
  - 对比：同一批运行里，`people` 对 claude-* 的专长就是角色串「由 Claude Code 值守 · 本机常驻轮询」，没有任何能力字段。

### 根因

1. **通道能力没有被声明、记录、校验。** 12-17 当时的协议是 56 行版本（`b4df2df4` text 写「SKILL.md（56 行，13:25 版）」），尚未要求入职声明读写能力。到 18:14 的基线协议已经补上：`scripts/team/EMPLOYEE.md:12`「需要读取项目文件的工作……只能派给入职时声明了文件读取能力的成员……一键启动的 CLI 值守默认只回 JSON、读不到工作区」；`:31` 要求 join 文本包含「能力（能否读取项目文件）」。但 **base 引擎仍不校验**：`staff.py` 的 `people[name]` 只存自由文本（base `staff.py:374`）；`plan` 的 assignments 只校验 `who in people`、criteria 格式（base `staff.py:420-446`）；`workload` 只有 busy/idle/offline（base `staff.py:617-633`）。
2. **`--employee` 天生只能回 JSON，无法读仓库。** base `join.py:498-501` 的提示词写明「程序已代办读写和回执。只处理 current，禁止调用工具」；`call_cli` 在临时目录运行（base `join.py:107-113`）；`employee_context` 只提供 people/lead/current/history/memory（base `join.py:332-366`），不含源码。这不是模型能力问题，是通道设计。
3. **被唤醒式成员没有自动接单。** 听澜 14:26 入职后未回复；没有「启动值守」事件，而页面「唤醒」只复制指令（base `web/staff.js:777-783`）、不产生投递记录——**是否有人手工把唤醒指令贴给它的会话，数据无法证明（未验证）**；可验证的是它没有回复、没有 review，14:47 被移出时其 pending work 一律 stop（base `staff.py:233-235`）。
4. **分工没有集中落点。** base `plan` 只按 assignments 逐条 `enqueue` work（base `staff.py:478-481`），不把 assignments 存回 plan；UI 无 plan→work 分工表、无 parent 链接；review 也没有 reviewer 字段。用户要拼出「谁做什么」只能逐张点开 work 卡，再自己把 work 与 plan 关联。
5. **可见性放大器**：plan 回复 1074 字，base `replyHtml` 只对 `review` 或 ≤240 字默认展开（base `web/staff.js:334-346`）；因此解释「派三件」的 plan 回复默认折叠成「回复 · 1074 字」。3 张 work 的任务正文（168–337 字，`text` 不折叠）全展开；work 回复（740/1146 字）默认折叠；review 回复（457/545 字）因 `kind==="review"` 强制展开。用户先看到全展开的 work/review 卡，最后才在折叠块里看到「为什么派」。此外 3 张 work 的 `t.text` 都较长，visual 上像三条独立任务，进一步压过 plan。

### 现在

- **基线**：未修（能力无字段/无校验；plan 不存 assignments；UI 无分工表/复核人）。
- **在改（09:33–09:53，未验收）**：`team-engine` 已在工作区加 `CAPS/DELIVERABLES/DELIVERY_REQUIRES`、`parse_capabilities/capabilities_of/capable_members`、`action=capability`、同名 `join` 续声明、`--employee` 自动声明三项 false（`join.py:429-432`）；`plan` 的 assignments 支持 `deliverable/requires/reviewer`，`plan` 落 `assignments`、work 落 `assignedBy/goal/reviewer`；多人 managed 目标先 discuss；`team-ui` 已加分工表 `assignmentsHtml`、`assignmentLine`、复核人 `reviewerMeta/reviewContext`、能力 chip。**这些都在工作区，未跑完/未提交**；真实 8752 仍是旧进程，`/staff/state` 在 09:42 仍无 `capabilities`/`results` 字段。
- **实时房间的反例（09:32–09:45，独立团队 personal）**：09:36:04 青禾回复 `ea1a92d6`（「我没拿到可执行的完整项目」）：「……本轮我安排原实现者星衡（**当前 idle**）把已验收成果做成自包含单文件 HTML……」；但星衡 presence 最后写入是 **09:32:39**，09:36:04 时已离线 **205 秒**（>90 秒阈值）。09:42 状态：星衡 `offline`、work `18ca9a51…` `pending` 且在其 `queue`；主 AI 青禾在 09:40:08 后也离线。**分工给了当时不在岗的成员，系统不拒绝、不提示、不自动转交**（`check_residents` 只给「工单创建后曾在线」的人开表，base `staff.py:531-545`；09:45 星衡重新验证上线，工单才可能被接走）。这条实时数据说明「按能力/在线派工」在基线甚至旧进程下仍不成立。

### 验收判据

- [ ] `join` 或 `--employee` 能把 `capabilities` 写入 `board.capabilities[name]`（`--employee` 自动写 `{read:false,run:false,write:false}`）；旧成员可不改 `people`，用 `action=capability` 或同名 `join` 补声明；`/staff/state` 返回 `capabilities`。
- [ ] 把需要 `read`/`run` 的 work 派给未声明或对应值为 false 的成员：报错含 **员工名 + 缺的能力 + 可行动建议**，`tickets` 不新增 work；派给声明 true 的成员：work 落库并带 `requires/deliverable/reviewer`。
- [ ] 把 work 派给当前非 resident 且未被显式唤醒的成员：拒绝，或明确落成「等待唤醒」并产生可见提示；不得出现 plan 回复写「当前 idle」而实际 offline。
- [ ] plan/summary 的 `assignments` 完整落盘：每位 `{job, criteria, deliverable, requires, reviewer}`；work 继承 `parent/assignedBy/goal/criteria/deliverable/requires/reviewer`；旧票缺这些字段可读、不崩。
- [ ] 页面 plan 卡出现「分工 · 谁做什么 · N 项」表：姓名、job、交付形式、N 条验收标准、需要能力（含缺失警告）、复核人、查看执行；work 卡显示「由 X 在规划/汇总中分配 · 目标… · 交付形式…」。

---

## 2. 没有 AI 间的讨论和复核

### 现象

- **讨论**：12-17 的 6 张票里 `opinion=0`、`summary=0`。唯一一次讨论在 12-16 17:34–17:58：「大家好」→ 知微/清源/砚秋/织忆-7042 各 1 条 opinion + 1 条 summary（tickets 14–18），而且 4 人主要把它当机制自检。
- **复核**：2 张 review，均由 **知微**（非作者）执行：
  - `7c3bbc5a…` 复核 `68672c30`（claude-1e8f）：逐条对 4 条 criteria 写「未满足/无内容可标/满足」，判定 `escalate`；原文「交付为空，他写明本轮未开始」「我按『有工具、能读仓库』的会话设题，却派给了『一键启动的 JSON-only 员工』」。
  - `3da54797…` 复核 `006ddbdc`（claude-4477）：同样逐条写 4 条，判定 `escalate`；原文「他交的是一份『无法审查』的说明……不是审查结果」。
  - 听澜的 `b4df2df4…` **没有 review**：14:47:04 被移出后直接 `stopped`（reason「成员已离职」）。
- **review 有没有看到真实交付**：没有。两张 work 的 reply 都是「未完成」说明；`output/` 为空、`results/` 不存在、work 无 `artifacts`。复核能看到的只有拒绝文本和工单元数据，所以两条都只能 escalate；这轮没有「可复核的交付」。
- **12-16 对照**：4 张 work 全部 accepted，4 张 review 全部 pass（同样都由知微复核）；讨论 1 次。可见「讨论/复核」并非引擎没有，而是：默认不触发、复核只在主 AI 一侧。
- **界面关联缺失（base）**：review 卡的 `text` 直接复制 work 卡的任务原文（`3da54797.text == 006ddbdc.text`、`7c3bbc5a.text == 68672c30.text`），只在 reply 首句写「复核 68672c30…」；work 卡把 review 的 `reason` 显示为「**转交理由** · 复核 68672c30…」（base `web/staff.js:372`）；卡片不渲染 `parent`/复核人（base `staff.js:348-383`）。用户很容易读成「又派了一张同样的验收单 / 没有复核，只有待你裁决」。
- **并发圆桌是另一条线**：`.task-center/rounds/99e05685…`（title「优化ai员工功能」）有 propose→review→revise→draft 的互评记录，但停在 `phase=check`、`pending=['青禾-4913']`，`board.json` mtime 为 12-17 15:33；它属于圆桌页，不是这次员工房间运行，员工也没有参与。员工房间的「讨论」与「复核」不能借用圆桌的互评。

### 根因

1. **讨论是显式选项，不是默认路径。** 页面输入默认 `plan`（base `staff.js:158-164`），只有 `/讨论` 或 `@` 才变（`:924-925`）；主 AI 只有在 `discuss:true` 时才触发讨论（base `staff.py:468-477`）；协议只写「需要先讨论时改用 discuss 为 true」（base `EMPLOYEE.md:47`）。12-17 发起人写「能做啥」不含 `/讨论`，知微选择派工；引擎不要求「先讨论」。
2. **复核只由主 AI 接单，没有员工互审。** base：只有主 AI 可处理 `review`（`staff.py:412-413`）；work 完成自动给 `b["lead"]` 建 review（`staff.py:489-490`）；没有 `reviewer` 字段；`review` 禁止自验（`staff.py:455`）但仅此一条。
3. **非受控文本工单没有交付清单。** base `staff.py:447-453` 的 `evidence.submit` 只对 `managed` 生效；`review` 只在 `managed` 时校验 `artifacts/proof` 并 `release`（base `staff.py:454-467`）。普通 work 只回文本时，`review` 上下文没有文件（base `join.py:343-357`），只能读 reply。
4. **独立性与汇总质量在 base 仍未修**：`public(b)` 无 viewer（base `staff.py:108-109`），同组先交者的 reply 立即对所有成员可见；`maybe_summary` 仍用议题原文 `first["text"]` 做 summary 正文（base `staff.py:179`；12-17 plan 回复自己也点名「staff.py:106-107 public(b) 仍无 viewer；staff.py:172 summary 取 first["text"]」仍开着）。
5. **界面没有建立 review→work 关系**（base `staff.js:348-383`），且 `reason` 标签一刀切（`:372`）——复核结论在视觉上被并入 work 的「待你裁决」。

### 现在

- **基线**：未修（默认不讨论、无 reviewer、非 managed 无 artifacts、public 无 viewer、summary 原文、UI 无关联）。
- **在改（09:33–09:53，未验收）**：`team-engine` 已加「多人受控目标必须先 discuss」（`staff.py` 约 585-588）、assignments 支持 `reviewer`、work 完成后按 `reviewer` 派 review（09:44 后出现 `can_review()`/`enqueue(b,reviewer,"review",…)`；复核人需非作者、在队、能力满足；`office.results`/`staff.results` 已提供成果清单），review 单带 `author/artifacts/delivery`；非 managed work 若 `output/<id>/` 有文件也记 `artifacts`。`team-ui` 已加 `reviewContext/reviewerMeta/assignmentsHtml`、`验收标准与证据`、`待复核交付文件`。**均在改，未验收**；真实 8752 仍旧进程，09:42 `/staff/state` 的 personal 房间仍 0 条 opinion/summary。
- **实时对照**：personal 房间 17 张票仍是 3 plan / 8 work / 6 review / **0 opinion / 0 summary**；6 次 review 全部由青禾（主 AI）执行。说明只改「多人 managed 先讨论」还不够：**默认问答/目标仍不会产生讨论**，而 12-17 的「能做啥」正是一个没有 `/讨论` 的输入。另：当前主 AI 青禾在 09:40 后离线，复核/接单仍依赖有人值守。

### 验收判据

- [ ] 多人受控目标（≥2 执行人）在 plan 阶段不设 `discuss=true` 直接拆工单：被拒，报错写明「请先讨论……再由 summary 派工；或只派一人」；`tickets` 不新增 work。
- [ ] 讨论收齐后自动生成 summary；summary 带 assignments 才能派工；未收齐不生成（含 stopped 计入的规则有断言）。
- [ ] 有 `reviewer` 的 work：提交后生成的 review 的 `actor == reviewer`（非作者、在队、能力满足）；`reviewer` 缺失/离队/能力不够时回退主 AI；主 AI 也不满足时转 `decision` 并写明原因，**任何路径不得自验**。
- [ ] managed 工单的 review 上下文包含真实交付：`files` 为 output/归档内容、`artifacts` 清单、`delivery` 说明；非 managed 但 `output/<id>/` 有文件时同样带 `artifacts`；`pass` 需 `proof` 逐条对应 criteria，且触发 `release`。
- [ ] 页面：review 卡显示「复核人 · X · 复核对象 · 作者 Y 的交付（非作者）」，可跳到 work；work 卡显示复核人/结论/是否待裁决；`reason` 按状态正确命名（work 的复核意见/受阻、stopped 的停止原因），不再一律「转交理由」。
- [ ] 讨论卡：显示议题（且 summary 正文不是议题原文）、已回复 x/y、等待谁、谁已停止；未提交者看不到同组他人 `reply`（viewer 或等价隔离），已提交者/主 AI 仍可见全量。

---

## 3. 最终成果递交方式不清晰、成果按钮没有用

### 现象

- **12-17 没有成果文件**：6 张票里 0 accepted；`68672c30`、`006ddbdc` 是 `decision`，`b4df2df4` 是 `stopped`；3 张 work 均无 `artifacts`；`output/` 为空；`results/` 目录不存在（`Test-Path` false；房间下只有 `inbox/ members/ output/ presence/ receipts/` + `board.json` + `SKILL.md`）。
- **整个房间都没有过文件成果**：12-16 的 4 张 accepted（`4d86dfbe` 5044 字、`2e32dff7` 4751 字、`212ad08e` 6613 字、`3a622686` 5462 字）也是纯文本，无 `artifacts`。因此房间的「成果」只存在于 `board.json` 的 `tickets[].reply` 里。
- **点击「正式成果」会发生什么**（代码链路，未执行）：
  1. base `web/staff.js:522` `#openResults` → `openFolder({})`（`:683-686`）→ `POST /staff/folder {project_id}`。
  2. base `server.py:226-236`：`actor` 为空 → `staff.office.directory(base,"results")`；`office.py:11-15` 的 `directory()` 会 `path.mkdir(exist_ok=True)` **按需创建 `results/`**；随后 `os.startfile(folder)`；返回 `{"ok":true}`。
  3. 前端 `openFolder` 只在 catch 时 `toast(e.message)`；**成功没有任何提示**。
  - 结论：在 12-17 房间点它，最可能的结果是**新建并打开一个空的 `results` 文件夹**，界面无文字反馈；用户看到的「没有用」= 点完没有成果、只有空窗口。只有 `os.startfile` 本身失败时才会返回 400 并 toast。
- **没有「打开交付」**：全仓检索 `web/staff.js` 无此按钮/动作；12-16 的 `3a622686` 曾建议加「打开交付」，但 `.task-center/STAFF-UX-CONTRACT.md:79` 明确写着「本轮不新增打开交付」。现有入口只有顶栏「正式成果」（全局）和 `artifacts` 存在时的「下载」（base `staff.js:371`）；12-17 的 work 没有 `artifacts`，所以**连下载按钮都没有**。
- **成果与工单对不上**：`office.release` 生成的名字是 `<日期>-<作者>-<工单id>`（`office.py:113-116`），但 base 工单卡不显示 `release`/路径；`results` 有内容时也没有清单；用户只能凭目录名猜。
- **对比当前独立团队**：personal 房间 `results/` 有 6 个归档目录、`output/` 有 6 个工单目录、6 张 accepted 都带 `artifacts`；说明**受控文件流是通的**。12-17 之所以空，是因为整轮是旧的非受控文本流。另：personal 的 plan 回复（09:36）已经在引用 `results/2026-12-17-星衡-c5b996…` 路径，说明当前只能靠「人记住/主 AI 写出路径」找到成果，页面没有稳定入口。

### 根因

1. **三套交付通道并存，去向不同，协议/文档没有把它讲成一张图。**
   - 文本：只回 `reply`（base `EMPLOYEE.md:50`「文本交付可直接写在 text」；但 `docs/TEAM.md:44` 又写「员工交付的文本/补丁写在 output/<待办编号>/」）。
   - 文件（受控）：`draft`→`output/<工单>/`→验收通过→`results/<日期>-<作者>-<工单>/`（base `office.py:105-116`；`evidence.py:123-130` 下载校验）。
   - 分支（代码）：隔离 `worktree` + commit（base `EMPLOYEE.md:53-68`），不进入 `results`。
2. **`results` 只在 `managed` 工单上生成**：base `staff.py:457-466`（managed + review pass）与 `:308-309`（managed + 人工采纳）；非 managed 永不 `release`。12-17 的 6 张票全部没有 `managed` 字段（数据实测），所以即使人工「采纳」，也不会归档。
3. **`results/` 不是创建房间时必有的**：新 `create()` 会建（base `staff.py:102`），但这个房间早于该逻辑；只有点击 `folder` 或第一次 `release` 时才 `mkdir`。没有「空成果」态、没有成果计数。
4. **`folder` 动作是「打开目录」而不是「看成果」**：base `server.py:226-236` 不返回清单、不判断空、不区分是否有成果；成功无反馈（base `staff.js:683-685`）。
5. **UI 没有单票成果入口/成果列表**：base `staff.js` 只有全局 `openResults`（且仅在 `Array.isArray(b.residents)` 时渲染，`:522`）和逐文件下载（`:371`、`:489`）；不渲染 `release`；空成果时没有任何空态文案。
6. **历史数据无迁移**：12-16 的 4 张 accepted 文本、12-17 的 2 张 decision 都是旧流；新代码上线后不会自动把它们变成 `results` 文件。

### 现在

- **基线**：未修（同上）。
- **在改（09:33–09:56，未验收）**：`team-ui` 已写 `resultList()`（从 `state.results` 或 accepted work 回退）、成果清单/弹窗 `resultsDialogHtml`、空态与计数、`查看正式成果`、`采纳并归档`；09:47 起 `#openResults`/`data-openresults` 已接到 `openResults()` 对话框，`openResultsFolder()` 按 release 打开具体成果目录并 toast「已请求打开成果文件夹…」（**不再直接 `openFolder({})`**）。`team-engine` 09:48–09:51 已加 `office.results`/`staff.results`、`server.py` 在 `/staff/state` 返回 `results`（`server.py:340`）、`folder` 支持 `release` 并校验目录存在（`server.py:230-244`）。`verify-team-ui.py` 09:56 已出现（含空态/清单/复制/分工/复核等场景），**两项 task 仍 in_progress、结果未回传，不能算已验收**；真实 8752 仍是 17:55 旧进程，`/staff/state` 09:42 查询时还没有 `results` 字段。
- **旧房间仍是旧结果**：即使新代码上线，项目房间 `p-02400a1a` 的 `results` 仍不存在、`output` 仍为空；12-17/12-16 的旧票没有 `managed/artifacts`，需要显式设计回退（例如 `resultList` 把 accepted + reply 当「文本成果」列出），否则页面只能显示空态——这至少比「弹空文件夹」好，但需要在文案上说清「这轮没有正式成果」。
- **真实 8752 进程未重启**：页面仍跑 17:55 的旧逻辑，验证成果按钮前必须重启或让新实例接管。

### 验收判据

- [ ] 交付路径在协议与 UI 上统一成一张表：文本 / 文件 / 分支；plan 的 `assignments[who].deliverable` 必填或有明确默认；work 卡显示「交付形式」；文本成果有明确落点（建议验收后写入 `results/<release>/response.md`，或 UI 明确标「文本成果 · 仅看板」）。
- [ ] 任意 work 验收通过（人工采纳或 review pass）后：`results/<release>/` 存在，内含全部交付文件 + `manifest`（name,size,sha256,author,time）；`/staff/state` 返回 `results` 清单（或等价 action），下载能核 SHA-256；非 managed 文本同样有归档或明确不归档的标签。
- [ ] 「正式成果」0 条：显示明确空态（例如「还没有正式成果——验收通过的交付会出现在这里」），**不创建空目录、不静默成功、不弹空资源管理器**。
- [ ] 「正式成果」N 条：显示列表（标题/作者/时间/交付形式/复核人/文件大小/下载/打开目录/复制路径）；点击具体条目才 `os.startfile` 对应 release 目录；成功有 toast 或界面变化。
- [ ] 12-17 房间回放（真实旧数据）：打开页面点「正式成果」，看到空态或旧文本成果列表，不报错、不出现「等待中」；两张 decision 工单的按钮文案与实际归档行为一致（能归档或明说不能）。
- [ ] 12-16 的 4 张 accepted 旧票：要么按「文本成果」展示并说明未归档，要么在文档中明确不回填；不得显示为可下载文件。

---

## 4. 页面按钮与 UI 设计审核

> 下表按 **09:30 基线** `web/staff.js`（1049 行）逐个核对；动作以代码与 `/staff/state` 为准。**未在浏览器实际点击/截图**，所以「点了会怎样」是代码路径，不是录制。

### 4.1 按钮逐项

| 按钮（基线位置） | 实际动作 | 判定与问题 |
| --- | --- | --- |
| 创建员工入口 `#createTeam`（474/659） | `POST /staff/create` | 有效；文案「入口」含糊，建议「创建团队」。 |
| 发送 `#staffSend`（551/912-962） | 按文本推断 plan/mention/meeting；`managed` 恒等于 `intent==="plan"`（940） | 有效；**与 placeholder「简单问题主 AI 当场答」（537）冲突**：页面所有 plan 都是 managed，`direct` 分支要求 `not managed`（base `staff.py:417-418`），我用手写 fixture 复现：managed plan 直接作答报「需要 assignments 或发起讨论」，非 managed 才成功。简单问题从页面无直答路径。 |
| 邀请员工 `#staffHireBtn`（523/688-695） | 展开/收起邀请面板 | 有效；是折叠开关，不是动作按钮。 |
| 复制通用邀请 `#staffInvite`（275/733-734） | 复制邀请文本 | 有效；基线文案是「复制通用邀请」，用户口中/当前在改版是「复制员工邀请」，历史文案不一致（在改已统一）。 |
| 启动值守 `[data-hire]`（263/736-760） | `POST /staff/hire` → 起 `join.py --employee` | 有效（工具 available 时）；但**它起的是 JSON-only 值守**，面板只说「本机常驻值守进程」，未提示「只回 JSON、不能读文件」；12-17 的 claude-* 就是被这样起的。 |
| 复制命令 `[data-copytool]`（264/763-768） | 复制 `join.py --employee ... -- <tool>` 命令 | 有效；同样未说明是 JSON-only 通道。 |
| 工作区 `[data-desk]`（317/687） | `POST /staff/folder {actor}` → 打开 `members/<desk>/` | 有效（`desks` 存在时）；文案「工作区」易与项目工作区混淆，建议「打开个人工作区」。 |
| 复制续岗指令 `[data-resume]`（318/774-776） | 复制 `--wait` 续岗指令 | 有效；文案清楚；仅未在线时显示；需用户自己发给原会话。 |
| 仅唤醒一轮 `[data-wake]`（319/777-783） | **只复制**唤醒文本 | 文案问题：看起来像「点了就唤醒」，实际只进剪贴板；且对已验证常驻成员也显示。用户必须自己粘贴到会话。在改版已改「复制唤醒指令」并加 title。 |
| 设为主 AI `[data-lead]`（320/793-795） | `POST /staff/lead` | 有效；无二次确认，一键会把 pending plan/summary/review 移交；误触成本高。 |
| 移出 `[data-remove]`（321/797-819） | `POST /staff/remove`（confirm，文案详细） | 有效；确认后停其 pending 待办并移出；12-17 听澜的 work 就是这样停止的（确认文案有写「停止未完成待办」）。 |
| 唤醒（工单/讨论卡） `[data-wake]`（376/417/777-783） | 同「仅唤醒一轮」，**只复制** | 文案更短「唤醒」，更易被读成已投递；实际不发送到对方会话。 |
| 终止本组 `[data-cancel]`（376/387/439/821-829） | `POST /staff/cancel`（confirm） | 有效；停同 group 全部 pending/blocked。对 work/review 组内通常只有一张票，对 plan 不连带已派 work（work 各自 group）；「本组」在单票上易误解。 |
| 转交给 X `[data-transfer]`（379/785-792） | `POST /staff/transfer`（confirm） | 有效但条件窄：仅 `managed` + `pending` + 在 queue + 未暂停 + 有 idle 非主 AI 成员（base `staff.py:283-291`）。12-17 的 3 张非 managed work **没有改派入口**；非 managed 成员离队只能等移出/停止。 |
| 重试 `[data-retry]`（387/721） | `POST /staff/retry` | 有效，仅 `blocked`。 |
| 采纳 `[data-accept]`（381/831-839） | `POST /staff/resolve {accept:true, text}`（理由必填） | 有效；但对非 managed 不归档（base `staff.py:308-309`），对 `reply=""` 的 decision 也能采纳；不检查是否有可交付内容。在改文案「采纳并归档」对旧票可能过度承诺。 |
| 终止（裁决） `[data-end]`（381/831-839） | `POST /staff/resolve {accept:false, text}` | 有效；理由必填。 |
| 下载 X `[data-download]`（371/489/722-732） | `POST /staff/download {id,name}` | 有效，但**只在有 `artifacts` 时出现**；12-17 的 work 无 artifacts → 没有下载按钮；文本成果无任何下载。 |
| 暂停团队 / 恢复团队 `#toggle`（576/771-772） | `POST /staff/toggle` | 有效；暂停时发送禁用、转交隐藏，但移出/设为主AI/采纳/终止/重试/复制仍可点（manager 允许部分管理动作），界面没有统一说明「暂停时哪些仍可用」。 |
| 附上资料 / 清空（543/545/704-720） | 本地选择 UTF-8 文本，随 plan 发 `inputs` | 有效；`@` 或 `/讨论` 时附件在发送瞬间才报「附带资料时请直接交代目标」（934），未在选完文件时禁用/提示。 |
| 主动巡检 checkbox `#initiative`（569/676-682） | `POST /staff/initiative` | 有效；下方 `staff-auto-state` 会说明前置条件。 |
| 空态 `创建员工入口`（474） | 见上 | 有效；无成员时自动展开邀请面板（663）。 |

### 4.2 结构与文案问题（基线）

1. **主操作过多**：首屏同时有「邀请员工」「发送」两个 primary，面板里「复制通用邀请」「启动值守」也是 primary；四个主按钮，层级被稀释。
2. **复制 vs 动作**：复制类按钮里只有「仅唤醒一轮」「唤醒」不带「复制」，且它们实际只复制；「复制续岗指令」带「复制」。同类动作三种写法。
3. **review/work 关系不可见**：同款卡片、无 parent/复核人/复核对象；work 的 `reason` 一律写「转交理由」（base `staff.js:372`），把复核意见、受阻原因、停止原因都叫「转交理由」；review 的 `text` 复制 work 任务原文，像重复派单。
4. **成果入口语义空**：顶栏「正式成果」实为「打开 results 文件夹」；无计数、无空态、无成功反馈；只在 `residents` 为数组时显示（几乎总显示），与有无成果无关；没有单票「查看/打开交付」。
5. **在线/值守语义与声明冲突（实时证据）**：base `presenceInfo` 用 `residents` 显示「常驻 · 轮询已验证」（`staff.js:48-56`）。personal 房间 09:32：听澜、星衡 `people` 文本明确写「值守方式：被唤醒式；本机无常驻轮询能力」，但两人都是 `residents` 且显示「常驻 · 轮询已验证」；青禾的 presence 里 `current=ea1a92d6…`（已接单）但 age>90 秒，页面会显示「离线/排队第 1 位」，与「正在处理」相反。**声明、presence、实际行为三者没有分开显示。**
6. **分工不可见**：见第 1 节；plan 回复默认折叠，work 卡在上。
7. **小屏/深色/可访问性**：本次未打开浏览器、未截图、未量窄屏；`mact` 一行最多 5 个按钮，900 宽是否溢出**未验证**。

### 4.3 现在

- **基线**：以上问题均在。
- **在改（09:33–09:56，未验收）**：`team-ui` 已改/在改：`复制唤醒指令`、`采纳并归档`/`不采纳 · 终止`、`正式成果` 计数、成果列表/空态（`resultsDialogHtml`）、`查看正式成果`、分工表、复核人/复核对象、能力 chip、`复制路径`、`验收标准与证据`、`待复核交付文件`、`已进正式成果` 标签等；`app.css` 09:42 更新了对应样式；09:47 已把 `#openResults`/`data-openresults` 接到成果对话框（不再是 `openFolder({})`），`openResultsFolder` 按 release 打开目录并 toast；`verify-team-ui.py` 09:56 已出现（空态/清单/复制/分工/复核等场景）。**但截稿时 task-11 仍 in_progress、验证结果未回传**，不能按完成验收。`team-ui` 依赖的 `state.results` 已由 `team-engine` 在 09:50 加进 `server.py` 的 state 返回。
- **实时页面（旧进程）**：仍跑 17:55 字节码，展示的是基线 UI 行为；因此用户当前看到的「成果按钮/按钮文案」仍是旧版。

### 验收判据

- [ ] 复制类按钮统一以「复制」开头；点击 toast 明确「已复制…」；不暗示已投递。若保留「唤醒」动作，必须真投递或改名为「复制唤醒指令」并 toast 提示「请粘贴到该员工会话」。
- [ ] 已验证常驻成员卡不显示「仅唤醒一轮/复制唤醒指令」（或改「重启值守」）；被唤醒式成员显示「复制唤醒指令」并说明不会自动接单。
- [ ] 正式成果按钮带计数：0 → 点击显示空态，不创建目录、不静默；N → 显示清单（标题/作者/时间/交付形式/复核人/大小/下载/复制路径/打开目录）；成功有可见反馈。
- [ ] 每个 `decision` 工单的「采纳」按钮与实际归档一致：能归档写「采纳并归档」并真的生成 results；不能归档写「采纳（文本，不归档）」或先补归档；理由必填；`reply` 为空/无法完成时采纳前有额外确认或禁止。
- [ ] 「终止本组」对单票显示「终止本工单」，confirm 列出将被停止的票（标题+id 短码）；对讨论显示「终止本组待办」及未回复人数。
- [ ] 转交按钮只在有合格 idle 目标且工单确实可转时出现；不可转时给出原因（如「该工单不是受控工单/没有空闲成员」），而不是直接消失。
- [ ] 暂停态：所有可见按钮要么可用且成功，要么禁用且带 title 原因；不允许「点了才报错/没反应」。
- [ ] 成员卡同时显示「声明值守方式」与「当前验证状态」两行（或两个 chip），不得把「被唤醒式」显示成「常驻 · 轮询已验证」而不加说明；`current` 接单中的成员显示「已接单/处理中（最后在线 HH:MM）」。
- [ ] 输入区：说明与真实分诊一致（要么恢复非 managed 直答，要么改文案「简单问题：直接答；目标/附资料：生成可验收成果」）；附件与 `@`/`/讨论` 冲突在选文件时即禁用/提示。
- [ ] `scripts/verify-team-ui.py`（或等价）覆盖上述按钮：每个按钮至少一条点击断言；成果 0 条/N 条、分工表、复核关联、暂停态、900 宽不溢出；每条做一次反向验证。

---

## 5. 当前实时状态（12-18 09:32–09:48 快照）

### 5.1 项目房间 `p-02400a1a`（`.task-center/employees/`，12-17 运行所在）

- 09:32 `/staff/state`：people = 知微（主 AI）、claude-7844、claude-0ba1；`paused=false`；tickets=25；events=71（现 73，见快照说明）；`residents=[]`；`probes={}`。
- presence：`知微` 8 秒前（文件内容只有 `{"at":"…"}`，无 `office/token/ack`，**不算常驻**）；`claude-7844` 29452 秒前（约 8 小时 11 分）；`claude-0ba1` 15271 秒前（约 4 小时 14 分）。`workload` 三人均 `offline`，无 pending。
- 进程：8752 只有 `server.py`（PID 80560，12-17 17:55 起）；**没有** `join.py --employee` 为 claude-7844/0ba1 值守。成员卡会显示离线/未常驻；页面顶部应出现「主 AI 尚未验证常驻，目标可能等待处理」。
- 目录：`results/` 不存在；`output/` 为空；`inbox/` 为空；`receipts/` 30 个（12-17 的 14:23–14:38 回执均 `{"status":"ok"}`）；`presence/` 除 3 个 member 文件外还有 2 个残留 `.tmp`（05:17:55、01:21:33，内容与 0ba1/7844 的 token 相同）。
- 结论：**12-17 房间仍停在 14:47 之后的状态**；旧票不会自动变成成果。`知微` 的 presence 09:44 仍在更新（说明有一个交互会话在写 `{"at"}`），但不能让它变成已验证常驻；如需继续在这个房间运行，需要重启服务/启动 --wait 值守。

### 5.2 独立团队 `personal`（`%LOCALAPPDATA%\GraphMemory\workspace-v1\roundtable\personal\.task-center\employees`，当前真正在跑的）

- 09:42–09:48 快照：people 7（青禾 lead、星衡、听澜、知微、北辰、守拙、守恒）；tickets=17（3 plan / 8 work / 6 review / **0 opinion / 0 summary**）；events=39（09:48）；results=6 个归档目录、output=6；presence 目录 17 个残留 `.tmp`。
- 值守：`--wait` 进程为星衡、青禾、听澜（09:24–09:28 启动，09:45 前星衡/青禾的进程已退出）；09:42 `residents=['听澜']`；星衡 presence 09:32:39 后离线（09:45 重新验证通过）；青禾 09:40:08 后离线；其余 4 人 presence 停在 12-17 17:20–20:31（守拙 17:20:56，知微/北辰/守恒 20:30–20:31），已离线约 13–16 小时。
- 正在发生的事：09:29:23 发起人发「我没拿到可执行的完整项目」（plan `ea1a92d6…`，managed=True）；09:36:04 青禾回复并派 work `18ca9a51…` 给星衡（原文「当前 idle」）；星衡当时已离线 205 秒；09:42 work 仍在 `pending`/queue，无自动转交；09:45 星衡重新验证上线（`probes.星衡.verified=true`），工单可能被接走（**未等到结果**）。
- 第 5 条证据：守恒 18:40:34 自助离职，reason「按新协议更新入职声明：补充「能否读取项目文件」的明确声明，随后立即以同名重新入职，值守不中断」；18:40:35 重新加入，文本首句「能力：可读取项目文件（本机文件读写、可运行命令）」。**这说明能力声明是真实痛点，且是靠人手动重入补的。**
- 值守方式/验证冲突：青禾、星衡、听澜的 `people` 文本都写「被唤醒式；本机无常驻轮询能力」，但听澜/星衡已通过 `--wait` 验证为 `residents`；页面若显示「常驻 · 轮询已验证」而专长文本写「被唤醒式」，两种口径互相矛盾。
- 结论：**新受控流程在 personal 房间是有效的**（文件交付、results 归档、6 次主 AI 复核全部 pass），但「讨论」仍为 0；「派给离线成员」和「声明 vs 验证」仍是当前问题。

### 5.3 并发的圆桌 `99e05685…`

- `phase=check`、`round=1`、`writer=zcode4821`、`pending=['青禾-4913']`；成员含 zcode4821、青禾-4913、claude-1e8f、claude-4477、claude-7844、claude-0ba1；board mtime 12-17 15:33。它是一条有互评/修订/复核的协作线，但停在 check、不属于员工房间；员工房间的「讨论/复核」没有自动接入它。

### 5.4 历史问题 vs 现在仍在

| 问题 | 12-17 当时 | 09:30 基线 | 09:53 实时/在改 |
| --- | --- | --- | --- |
| 入职不声明读写能力 | 是（claude-* 只写「值守」） | 协议已要求（EMPLOYEE.md:12/31），引擎不校验 | task-10 在改（capabilities/action=capability，`--employee` 自动 false）；真实进程仍旧 |
| 分工没有集中载体 | 是（plan 回复不写人名，UI 无分工表） | 是 | task-10/11 在改（plan.assignments + 分工表）；旧票/旧进程未生效 |
| 派给不能读文件的成员 | 是（2/3） | 引擎不校验 | task-10 在改（能力校验）；旧票/旧进程未生效 |
| 派给不在岗成员 | 是（听澜未唤醒） | 引擎只给「曾在线」者看护 | **仍在发生**：18ca9a51 派给离线星衡（09:42 排队；09:45 星衡才重新上线） |
| 讨论 | 0 条 | 默认 plan；讨论需显式 | 多人 managed 先讨论（在改）；实时房间 0 讨论 |
| 交叉复核 | 仅主 AI，2 条 escalate | 仅主 AI | task-10 在改 reviewer 接单（09:44 起出现 `can_review`/reviewer 分支）；未验收 |
| 复核看到真实交付 | 否（交付为空） | 非 managed 只读文本 | managed 附 files/artifacts（在改）；旧票无 |
| 成果按钮 | 弹空目录/静默 | 同 | task-11 在改（09:47 已接成果对话框；清单/空态在写）；真实进程仍旧 |
| 文本成果归档 | 4 张 accepted 无文件 | 同 | task-10 在改（`office.results`/`staff.results`、`server.py:340`）；旧票未回填 |
| 值守声明 vs 验证 | 听澜「被唤醒式」 | base 已把两者混显示 | **仍在**：实时房间星衡/听澜声明被唤醒式却 verified |
| 按钮文案 | 仅唤醒一轮/唤醒只复制 | 同 | task-11 已改「复制唤醒指令」（在改） |

---

## 6. 修复清单（按优先级）

> 标注「在改」的项目是 task-10/task-11 已在工作区动手、但截至 09:56 未完成/未验收的；其余为基线仍缺。**每条判据都可写成断言。**

### 6.1 引擎 / 协议

| 优先级 | 项 | 说明与落点 | 可验收判据（断言） |
| --- | --- | --- | --- |
| P0 | E1 能力声明与派工校验（在改） | 入职/续岗 `capabilities`；`--employee` 自动声明 `read:false,run:false,write:false`；plan 校验 `requires/deliverable` | fixture：A=read:false、B=read:true；把需 read 的 work 派给 A → 报错含 A 与「不能读取项目文件」，无 work 票；派给 B → work 带 requires；无 capabilities 的旧成员按未知拒绝；`/staff/state.capabilities` 可查。 |
| P0 | E2 派工目标必须可接单（新增） | plan 指派时校验目标当前 `workload`/`residents`；离线且非被唤醒式 → 拒绝或标「待唤醒」；`check_residents` 对「创建时即离线」的 pending work 也要有看护或明确告警 | fixture/实时：把 work 派给 offline 成员 → 要么被拒，要么 `state` 显示「等待唤醒」且 5 分钟内转入 watch/自动转交或提醒；对应实时 `18ca9a51` 场景应可解释、可恢复。 |
| P0 | E3 真交叉复核（在改） | review 的 `actor=reviewer`；`can_review` 校验非作者/在队/能力；review 上下文附 `files/artifacts/delivery`；`pass` 需 proof 且 release | fixture：A 的 `reviewer=B`；A 提交后 review.actor==B（≠A、≠lead 优先）；B 的 `employee_context` 含 A 的 files/artifacts；B pass → accepted+results；A 自验被拒。 |
| P0 | E4 输入分诊与讨论默认（在改+新增） | 页面/协议分清「问答」（可直答，不派工）与「受控目标」（附资料/明确交付）；多人 managed 必须先 discuss；summary 派工 | fixture：页面式 plan「能做啥」（managed）有直答路径或先讨论，不产生 3 张 work；多人 managed 无 discuss → 报「请先讨论」；讨论收齐 → summary → 派工。 |
| P0 | E5 成果归档统一与 `results` 清单（在改） | 文本/文件/分支三种交付落点明确；pass 或人工采纳都产出 `results/<release>/` + manifest；`state.results` 返回清单；旧票回退 | fixture：文件 work pass → results 含 files+manifest+sha256；文本 work 采纳 → 归档 response.md 或标记「仅文本」；`state.results` 与磁盘一致；旧 board 无 managed/artifacts 可读不崩。 |
| P1 | E6 讨论质量与独立性 | `summary.text` 不再用议题原文（topic 分离）；`public(viewer)` 隐藏未提交同组 reply；取消讨论写 x/y 计数 | fixture：3 人 opinion，A 交后 B 的 state 看不到 A.reply、交后可见；summary 正文 ≠ 原始议题；cancel 事件含已交/总数。 |
| P1 | E7 接单中状态（--wait） | `presence.current` 接单后、成员处理超过 90 秒时不应判成「离线/排队」；或会话处理期间续写心跳/状态；`check_residents` 与 `workload` 对「已接单」有明确状态 | 实时回放：青禾 09:29 接单、09:36 回复；期间状态应为「处理中/已接单（最后在线 HH:MM）」而非「排队第 1 位」；会话死亡后按约定超时。 |
| P2 | E8 历史房间兼容/迁移 | 旧票无 `managed/capabilities/reviewer/artifacts`；旧 `results` 缺失；新增字段全部带默认 | 用当前 `.task-center/employees/board.json` 副本加载：`staff.sync`/`employee`/UI 不报错；12-17 的 6 张票和 12-16 的 19 张票原样可读。 |
| P2 | E9 presence 临时文件清理 | `rt.write` 用 `<uuid>.tmp` + replace（roundtable.py:22-25）；进程被杀会遗留；项目房间 2 个、personal 17 个 | `staff.sync` 或 join 启动时清理 `presence/*.tmp`（仅普通文件、不跟随链接）；连续运行 N 轮后无新增残留。 |
| P2 | E10 文档对齐 | `docs/TEAM.md:44` 说文本/补丁写在 `output/`，与 base 文本交付只回 reply 不一致；`STAFF-UX-CONTRACT.md:79` 写「不新增打开交付」已过时；`EMPLOYEE.md` 与 `docs/TEAM.md` 需同步新交付路径 | `python scripts/check-docs.py` 0 问题；文档中交付路径表与 `staff.py/office.py` 的 3 条路径逐条对应。 |

### 6.2 界面

| 优先级 | 项 | 说明与落点 | 可验收判据（断言） |
| --- | --- | --- | --- |
| P0 | U1 正式成果：清单 + 空态 + 计数（在改） | 顶栏「正式成果 N」；0 条空态；N 条列表（标题/作者/时间/交付形式/复核人/大小/下载/复制路径/打开目录）；点击具体项才 `os.startfile`；成功有反馈 | 构建 0 成果房间点按钮 → 出现空态文案，`results/` 不被创建；N 成果房间 → 列表 N 行、下载可用；不出现静默成功；`verify-team-ui.py` 两条断言+反向验证。 |
| P0 | U2 分工/复核呈现（在改） | plan 分工表；work 的「由谁分配/目标/交付形式/要求/复核人」；review 的「复核对象 作者/非作者/待复核文件」；`reason` 按状态命名 | DOM 断言：12-17 回放页出现「分工 · 谁做什么」/「复核人 · 知微 · 复核对象 · claude-1e8f（非作者）」；work `68672c30` 的 reason 显示「复核意见/待你裁决」，不出现「转交理由」；旧票无字段时不崩。 |
| P0 | U3 按钮语义与状态（在改+新增） | 复制类统一「复制…」；唤醒只复制须提示；终止按单票/讨论切换；采纳与归档一致；转交条件；暂停态禁用/说明 | 按钮点击断言：`复制唤醒指令` 点击后剪贴板/提示含「已复制…请粘贴到该员工会话」；`采纳并归档` 后 results 真出现；不可转时按钮不存在但有原因；暂停时点击任一可见按钮不出现「无反应/报错」。 |
| P0 | U4 能力与通道提示（在改+新增） | 启动值守/复制命令标明「JSON-only，不可读文件」；成员卡能力 chip（可读/仅对话）；hire 后显示能力；plan 分工表对缺能力显示警告 | DOM：启动 claude 值守后成员卡出现「仅对话/不可读文件」；分工表对需 read 而成员 read:false 显示「未声明可读文件」；`/staff/hire` 返回后提示含通道能力说明。 |
| P1 | U5 值守方式 vs 验证状态（新增） | 成员卡分开展示「声明：被唤醒式/常驻式」与「当前：轮询已验证/未验证/已接单」；`current` 接单显示处理中；lead 离线提示保留 | 实时回放：听澜声明被唤醒式 + 当前已验证 → 同时显示两行不矛盾；青禾持 current 时显示「已接单/处理中」；无 presence 显示「无值守记录」而不是「离线」。 |
| P1 | U6 信息层级与关系（在改） | plan 回复含分工/决定时默认展开或摘要；criteria 有标题；work/review 父子关系可跳转；状态色/徽标区分 accepted/decision/stopped；长回复折叠只折叠正文 | DOM：12-17 回放 plan 卡的「本轮派三件…」不被折叠；`data-find` 从 review 跳到 work；状态为 decision 的卡显示 danger 且有复核结论。 |
| P1 | U7 错误与反馈（在改） | 所有动作失败 toast 中文可行动原因；`folder` 成功/失败都有反馈；启动值守失败原因保留；下载失败提示；打开目录失败不假装成功 | stub/拦截 fetch 断言：`/staff/folder` 成功 → toast「已打开…」；失败 → 原因；`/staff/hire` 不可用 → 按钮禁用 + 原因；`/staff/download` 404 → toast。 |
| P2 | U8 小屏与可访问性（新增） | 1440/900 宽；成员卡 5 按钮不挤；工具行/分工表不溢出；`aria-expanded`、按钮 `title`、键盘可达 | 截图/量 `scrollWidth<=clientWidth`；900 宽无横向溢出；每个 icon/复制按钮有 `title` 或 aria-label；键盘 Tab 可遍历主要动作。 |
| P2 | U9 UI 断言落盘（在改） | `scripts/verify-team-ui.py` 使用隔离服务/临时数据；覆盖 U1–U8；反向验证 | 脚本可一键运行并输出通过数；故意回退旧行为（如 `#openResults` 改回 `openFolder`）时对应断言变红；真实 `.task-center` 不被写入。 |

---

## 7. 未验证与局限

- **未运行 git**：无法核对 HEAD/提交归属、无法还原 12-17 14:32 当时的源码；「当时」的代码行为来自工单原文引用（如 review 引 `join.py:309-325`、plan 引 `staff.py:106-107/172`）与事件，不能保证逐行等于当时文件。
- **未在浏览器实际点击/截图**：所有按钮「点了会怎样」来自代码路径与 `/staff/state` 快照，不是录制；窄屏/深色/可访问性未实测。
- **未执行 `os.startfile` 与 `/staff/folder`**：点「正式成果」会创建并打开空 `results` 是 `office.directory()` + `os.startfile` 的静态结论；未实际观察 Explorer 行为，也未验证 `os.startfile` 在本机是否抛错。
- **为什么派给 claude-***：可核对的是「当时只有两名常驻 + 听澜被唤醒式」「知微按常驻=可执行设题」「复核自认误判」；模型内部权衡无日志，**未验证**。
- **在改状态是流动的**：team-engine / team-ui 在 09:33–09:53 持续写 `scripts/team`、`web/staff.js`、`web/app.css`、`verify-team.py`；`server.py`、`office.py`、`evidence.py`、`EMPLOYEE.md` 也在 09:48–09:51 被继续改。本报告的「在改」标注截稿快照（09:41–09:53），行号以基线为准；合并后需按本报告判据重跑，不以本文档代替验收。
- **实时数据是快照**：项目房间 09:32（presence 09:44 仍在变）、personal 09:42–09:48；之后可能变化。`board.json` 事件 71→73 是协议同步造成的，不是新的业务票。
- **12-16 数据只作对照**：4 accepted / 4 review pass / 1 讨论「大家好」属于上一轮，不是 12-17 这一轮；但它们证明「纯文本成果不归档」是长期状态，不是 12-17 独有。
- **个人房间的 6 次 review 全为青禾（主 AI）**：只能说明「主 AI 复核」在跑，不能证明员工互审有任何一次真实发生（员工房间无 reviewer 字段；在改尚未验收）。
- **未检查**：圆桌 `99e05685` 的完整内容与为何停在 check；`verify-team.py` / `verify-team-ui.py` 的最终通过数（截稿仍在跑）；team-engine/team-ui 的最终提交结果；新 `results` 字段在真实旧房间上的回放（真实进程未重启）。

---

### 附：本次取证用到的关键原文与行号基线

- 数据：`.task-center/employees/board.json`（25 tickets / 71→73 events）；`receipts/` 30 个；`presence/` 3 member + 2 tmp；`output/` 空；`results/` 不存在；`inbox/` 空。
- 基线协议：`scripts/team/EMPLOYEE.md:12`（能力匹配）、`:31`（入职声明）、`:47`（plan）、`:50`（文本交付）、`:51`（review）；`docs/TEAM.md:21`（正式成果）、`:44`（交付路径）、`:50`（唤醒）；`.task-center/STAFF-UX-CONTRACT.md:79`（不新增打开交付）。
- 基线引擎：`staff.py:102`（create 目录）、`:108-109`（public）、`:179`（summary 取议题原文）、`:233-235`（离队停 pending）、`:308-309`（resolve 只对 managed release）、`:334-347`（plan）、`:374`（people 自由文本）、`:412-413`（仅主 AI 处理 plan/summary/review）、`:417-422`（direct 与 assignments）、`:447-453`（managed work 才要文件）、`:454-467`（managed review proof/release）、`:468-477`（discuss）、`:478-481`（plan/summary 派工）、`:485-492`（work→lead review）、`:493-511`（verdict/escalate）、`:531-545`（失联看护）。
- 基线前门：`server.py:29-38`（code stamp）、`:139-160`（watch）、`:226-236`（folder）、`:237-244`（download）、`:326-328`（state 注入）。
- 基线值守：`join.py:107-113`（临时 cwd call_cli）、`:332-366`（employee_context）、`:498-501`（JSON-only prompt）、`:532-546`（files 交付）。
- 基线界面：`web/staff.js:48-64`（presence）、`:158-164`（意图）、`:318-321`（成员卡按钮）、`:334-346`（折叠）、`:370-381`（criteria/download/reason/按钮）、`:522`（正式成果）、`:537/547`（placeholder/说明）、`:683-686`（openFolder/openResults）、`:777-783`（唤醒只复制）、`:940`（managed 恒真）。
- 归档与校验：`office.py:11-15`（按需建目录）、`:105-116`（submit/release）；`evidence.py:123-130`（verified 优先 release）；`roundtable.py:22-25`（tmp+replace）。
