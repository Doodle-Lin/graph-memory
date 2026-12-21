"""AI 员工功能的验收脚本：协议引擎、跨任务值守、主 AI 派工、成果验收。

A 段直测 staff.py 状态机与对抗输入；B 段真起 Rust 服务与 Python 前门，
用 join.py --employee 驱动一个假终端 CLI，从入职一路跑到任务日志回写，再补一条
协作（roundtable）的最小链路，保证"克隆下来就有人管这块"。
用法：python scripts/verify-team.py [--keep]
退出码：0 全过；1 有失败。
"""
import argparse
import hashlib
import itertools
import json
import os
import re
import shutil
import shlex
import socket
import stat
import subprocess
import sys
import tempfile
import threading
import time
import urllib.error
import urllib.request
import uuid
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from datetime import datetime, timedelta
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
TEAM = REPO / "scripts" / "team"
SERVICE = REPO / "src-tauri" / "target" / "debug" / ("graph-memory-service.exe" if os.name=="nt" else "graph-memory-service")
sys.path.insert(0, str(TEAM))
import roundtable as rt  # noqa: E402
import staff  # noqa: E402
import worktree  # noqa: E402
import join as joiner  # noqa: E402

results = []
ARGS = None


def check(ok, msg):
    results.append((bool(ok), msg))
    print(("PASS  " if ok else "FAIL  ") + msg, flush=True)


def free_port():
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def wait(cond, timeout, what):
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        value = cond()
        if value:
            return value
        time.sleep(0.5)
    raise AssertionError("超时：" + what)


def raises(fn, want):
    try:
        fn()
    except ValueError as exc:
        return want in str(exc)
    return False


# ---------------------------------------------------------------- A 段：引擎直测
def engine_checks():
    root = Path(tempfile.mkdtemp(prefix="gm-team-engine-")).resolve()
    try:
        check(not joiner.restart_needed(), "自愈：值守先记下当前代码指纹，不误报重启")
        joiner.SELF_STAMP = "过时指纹"
        check(joiner.restart_needed(), "自愈：源码更新后值守进程能识别自己已过时")
        joiner.SELF_STAMP = None
        b = staff.create("p1", root)
        room = staff.room(b)
        check(room == root / ".task-center" / "employees" and (room / "SKILL.md").is_file(),
              "入职：房间建在 .task-center/employees，协议随房间复制")
        check(all((room / n).is_dir() for n in ("inbox", "receipts", "presence", "output")),
              "入职：inbox/receipts/presence/output 四个目录齐全")

        staff.employee(b, {"action": "join", "actor": "alice", "text": "擅长后端"})
        check(b["lead"] == "alice", "加入：第一位成员默认担任主 AI")
        check(raises(lambda: staff.manager(b, "meeting", {"text": "就一个人开会"}),
                     "至少需要两位员工"), "讨论：一个人开不起会")
        staff.employee(b, {"action": "join", "actor": "bob", "text": "擅长前端"})
        check(raises(lambda: staff.employee(b, {"action": "join", "actor": "ALICE", "text": "撞名"}),
                     "化名已被使用"), "加入：大小写不同也算重名")
        check(raises(lambda: staff.employee(b, {"action": "join", "actor": "项目发起人", "text": "冒充"}),
                     "化名格式无效"), "加入：不能冒充项目发起人")
        check(raises(lambda: staff.employee(b, {"action": "join", "actor": "带 空格", "text": "x"}),
                     "化名格式无效"), "加入：化名里的空格被拒绝")

        staff.manager(b, "plan", {"text": "目标甲"})
        plan = next(t for t in b["tickets"] if t["kind"] == "plan")
        check(plan["actor"] == "alice" and plan["status"] == "pending", "派工：目标只发给主 AI")
        check(raises(lambda: staff.employee(b, {"actor": "bob", "id": plan["id"], "text": "我也能规划"}),
                     "待办已处理或不属于你"), "派工：别人替主 AI 回答规划被拒绝")
        check(raises(lambda: staff.employee(b, {"actor": "alice", "id": plan["id"], "text": "方案",
                                              "assignments": {"alice": "自己干"}}),
                     "主 AI 不能自派自验"), "派工：主 AI 不能把工作派给自己")
        check(raises(lambda: staff.employee(b, {"actor": "alice", "id": plan["id"], "text": "方案",
                                                "assignments": "乱填"}),
                     "需要 assignments"), "派工：assignments 类型不对按分工校验拒绝")
        staff.employee(b, {"actor": "alice", "id": plan["id"], "text": "这个目标一句话就能答：就是这样。"})
        check(plan["status"] == "done" and not any(t["kind"] == "work" for t in b["tickets"]),
              "分诊：简单目标主 AI 直接作答收单，不产生执行工单")
        staff.manager(b, "plan", {"text": "目标甲"})
        plan = next(t for t in b["tickets"] if t["kind"] == "plan" and t["status"] == "pending")
        staff.employee(b, {"actor": "alice", "id": plan["id"], "text": "方案",
                           "assignments": {"bob": "写页面，要求返工一次"}})
        work = next(t for t in b["tickets"] if t["kind"] == "work")
        check(work["actor"] == "bob" and work["attempt"] == 1 and work["parent"] == plan["id"],
              "派工：分工落成待执行任务，记着来源")
        check(raises(lambda: staff.employee(b, {"actor": "carol", "id": work["id"], "text": "外人"}),
                     "团队暂停或尚未加入"), "执行：未登记的化名不能回复")

        staff.employee(b, {"actor": "bob", "id": work["id"], "text": "第一版"})
        review = next(t for t in b["tickets"] if t["kind"] == "review")
        check(review["actor"] == "alice" and review["parent"] == work["id"],
              "验收：干完活回到主 AI 手里")
        check(raises(lambda: staff.manager(b, "lead", {"actor": "bob"}),
                     "不能由本人验收"), "验收：成果作者升任主 AI 会被拦下")
        check(raises(lambda: staff.employee(b, {"actor": "alice", "id": review["id"],
                                               "text": "不明确", "verdict": "也许吧"}),
                     "pass、change 或 escalate"), "验收：裁决词不在枚举里被拒绝")
        staff.employee(b, {"actor": "alice", "id": review["id"], "text": "样式不对", "verdict": "change"})
        rework = next(t for t in b["tickets"] if t["kind"] == "work" and t["attempt"] == 2)
        check(work["status"] == "returned" and rework["parent"] == review["id"],
              "返工：退回后按第 2 次重新派发")
        staff.employee(b, {"actor": "bob", "id": rework["id"], "text": "第二版"})
        review2 = next(t for t in b["tickets"] if t["kind"] == "review" and t["attempt"] == 2)
        staff.employee(b, {"actor": "alice", "id": review2["id"], "text": "仍不行", "verdict": "change"})
        rework3 = next(t for t in b["tickets"] if t["kind"] == "work" and t["attempt"] == 3)
        staff.employee(b, {"actor": "bob", "id": rework3["id"], "text": "第三版"})
        review3 = next(t for t in b["tickets"] if t["kind"] == "review" and t["attempt"] == 3)
        staff.employee(b, {"actor": "alice", "id": review3["id"], "text": "还是不行", "verdict": "change"})
        check(work["status"] == rework["status"] == "returned" and rework3["status"] == "decision",
              "限次：三次交付都没过，交给人工裁决而不是继续循环")
        staff.manager(b, "resolve", {"id": rework3["id"], "accept": False, "text": "不采用"})
        check(raises(lambda: staff.manager(b, "resolve", {"id": rework3["id"], "accept": True,
                                                          "text": "反悔"}),
                     "此任务已处理"), "裁决：决策已定后不能反复改")

        staff.employee(b, {"action": "join", "actor": "erin", "text": "擅长测试"})
        staff.manager(b, "plan", {"text": "目标乙", "task": "t1"})
        plan2 = next(t for t in b["tickets"] if t["kind"] == "plan" and t["text"] == "目标乙")
        staff.employee(b, {"actor": "alice", "id": plan2["id"], "text": "方案",
                           "assignments": {"erin": "补测试，一次通过", "bob": "顺带升级处理"}})
        erin_work = next(t for t in b["tickets"] if t["kind"] == "work" and t["actor"] == "erin")
        staff.employee(b, {"actor": "erin", "id": erin_work["id"], "text": "测好了"})
        erin_review = next(t for t in b["tickets"] if t["kind"] == "review"
                           and t["parent"] == erin_work["id"])
        staff.employee(b, {"actor": "alice", "id": erin_review["id"], "text": "通过", "verdict": "pass"})
        check(erin_work["status"] == "accepted", "验收：通过即采纳")
        bob_work = next(t for t in b["tickets"] if t["kind"] == "work" and t["actor"] == "bob"
                        and t["status"] == "pending")
        staff.employee(b, {"actor": "bob", "id": bob_work["id"], "text": "做完了"})
        bob_review = next(t for t in b["tickets"] if t["kind"] == "review"
                           and t["parent"] == bob_work["id"])
        staff.employee(b, {"actor": "alice", "id": bob_review["id"], "text": "争议太大",
                           "verdict": "escalate"})
        check(bob_work["status"] == "decision", "验收：主 AI 主动升级同样转人工")

        staff.manager(b, "mention", {"text": "@erin 收个尾"})
        mention = next(t for t in b["tickets"] if t["kind"] == "mention")
        check(mention["actor"] == "erin", "提及：@到的成员收到独立待办")
        check(raises(lambda: staff.manager(b, "mention", {"text": "@路人 闲聊"}),
                     "请用 @员工名"), "提及：@不到的化名整条被拒")
        before = len(b["tickets"])
        staff.employee(b, {"actor": "erin", "id": mention["id"], "text": "收到"})
        check(len(b["tickets"]) == before, "提及：回答不产生新待办（不会自我转发）")

        staff.manager(b, "meeting", {"text": "议题丙"})
        opinions = [t for t in b["tickets"] if t["kind"] == "opinion"]
        check({t["actor"] for t in opinions} == {"alice", "bob", "erin"},
              "讨论：全员各收一条独立意见待办")
        for t in opinions:
            staff.employee(b, {"actor": t["actor"], "id": t["id"], "text": "意见"})
        summary = next(t for t in b["tickets"] if t["kind"] == "summary")
        check(summary["actor"] == "alice", "讨论：意见收齐后汇总回到主 AI")
        staff.employee(b, {"actor": "alice", "id": summary["id"], "text": "结论",
                           "assignments": {"bob": "落实结论"}})
        check(next(t for t in b["tickets"] if t["kind"] == "work" and t["text"] == "落实结论")
              ["actor"] == "bob", "汇总：主 AI 可以带着分工结束讨论")

        staff.manager(b, "plan", {"text": "只讨论：先议一议"})
        plan4 = next(t for t in b["tickets"] if t["kind"] == "plan" and t["status"] == "pending")
        staff.employee(b, {"actor": "alice", "id": plan4["id"], "text": "听大家的", "discuss": True})
        opinions2 = [t for t in b["tickets"] if t["kind"] == "opinion" and t["status"] == "pending"]
        check({t["actor"] for t in opinions2} == {"alice", "bob", "erin"},
              "讨论：主 AI 规划时也可以改为先开会")
        for t in opinions2:
            staff.employee(b, {"actor": t["actor"], "id": t["id"], "text": "意见"})
        summary2 = next(t for t in b["tickets"] if t["kind"] == "summary" and t["status"] == "pending")
        staff.employee(b, {"actor": "alice", "id": summary2["id"], "text": "没有分歧，散会"})
        check(summary2["status"] == "done", "讨论：只汇总不分工也可以收场")
        staff.manager(b, "meeting", {"text": "议题戊：甲乙方案二选一"})
        opinions3 = [t for t in b["tickets"] if t["kind"] == "opinion" and t["status"] == "pending"]
        for t in opinions3:
            staff.employee(b, {"actor": t["actor"], "id": t["id"], "text": "意见"})
        summary3 = next(t for t in b["tickets"] if t["kind"] == "summary" and t["status"] == "pending")
        staff.employee(b, {"actor": "alice", "id": summary3["id"],
                           "text": "两个方案的分歧还没消除", "discuss": True})
        opinions4 = [t for t in b["tickets"] if t["kind"] == "opinion" and t["status"] == "pending"]
        check({t["actor"] for t in opinions4} == {"alice", "bob", "erin"},
              "再议：汇总声明有分歧时会再开一轮意见")
        for t in opinions4:
            staff.employee(b, {"actor": t["actor"], "id": t["id"], "text": "第二轮意见"})
        summary4 = next(t for t in b["tickets"] if t["kind"] == "summary" and t["status"] == "pending")
        staff.employee(b, {"actor": "alice", "id": summary4["id"], "text": "最终结论",
                           "assignments": {"erin": "落实再议结论"}})
        check(summary4["status"] == "done" and
              next(t for t in b["tickets"] if t["kind"] == "work" and t["text"] == "落实再议结论")
              ["actor"] == "erin", "再议：第二轮意见收齐后仍由主 AI 收敛派工")

        staff.manager(b, "toggle", {})
        check(b["paused"] is True, "值守：发起人可以暂停整个团队")
        staff.manager(b, "plan", {"text": "目标丁"})
        plan5 = next(t for t in b["tickets"] if t["kind"] == "plan" and t["status"] == "pending")
        check(raises(lambda: staff.employee(b, {"actor": "alice", "id": plan5["id"], "text": "x",
                                                "assignments": {}}),
                     "团队暂停"), "值守：暂停期间员工的回复被拒绝")
        staff.employee(b, {"action": "join", "actor": "late", "text": "暂停时入职"})
        check("late" in b["people"], "值守：暂停期间仍允许入职登记")
        staff.manager(b, "toggle", {})
        staff.manager(b, "cancel", {"id": plan5["id"]})
        check(plan5["status"] == "stopped", "值守：未开始的指派可以整组终止")

        # ---- 收件与回执：走真实 sync，含坏消息、日志回写与幂等
        state = root / "state.json"
        rt.write(state, b)
        logged = []

        def api(kind, body):
            logged.append((kind, body))
            return {"ok": True}

        inbox = room / "inbox"
        rt.write(inbox / ("m-" + "a" * 32 + ".json"), {"action": "join", "actor": "zoe",
                                                       "text": "文件入职"})
        bad = inbox / "bad.json"
        bad.write_text("{不是json", encoding="utf-8")
        weird = inbox / "有 空格.json"
        weird.write_text("{}", encoding="utf-8")
        staff.sync(state, rt.read(state), api)
        staff.sync(state, rt.read(state), api)
        b = rt.read(state)
        check("zoe" in b["people"] and [f.name for f in inbox.glob("*.json")] == ["有 空格.json"],
              "收件：合法入职被受理，处理完的信件从收件箱移走")
        check((room / "receipts" / ("m-" + "a" * 32 + ".json")).is_file()
              and rt.read(room / "receipts" / ("m-" + "a" * 32 + ".json"))["status"] == "ok"
              and rt.read(room / "receipts" / "bad.json")["status"] != "ok",
              "收件：坏消息拿到错误回执，发送方知道该改哪里")
        check(weird.is_file() and not (room / "receipts" / weird.name).exists(),
              "收件：文件名不合规的信留在原地，不会被当成消息")
        board = rt.read(room / "board.json")
        check("root" not in board and "receipts" not in board and "zoe" in board["people"],
              "看板：公开文件不含主机路径与回执明细")
        once = [body for kind, body in logged if body.get("event_id", "").startswith("staff-")]
        check(len(once) == 1 and once[0]["task_id"] == "t1"
              and once[0]["summary"].startswith("子任务验收通过 · erin"),
              "回写：验收通过的子任务只记一次任务日志")

        (room / "SKILL.md").write_text("过时的房间协议", encoding="utf8")
        staff.sync(state, rt.read(state), api)
        check((room / "SKILL.md").read_bytes() == (rt.HERE / "EMPLOYEE.md").read_bytes()
              and any("协议更新" in e["text"] for e in rt.read(state)["events"]),
              "协议：房间里的旧规则跟随源文件自动刷新，新入职者不会读到旧版")
        engine_contract_checks(root)
        engine_criteria_checks(root)
        engine_offboard_checks(root)
        engine_discussion_checks(root)
        engine_presence_checks(root)
        engine_routing_checks(root)
        engine_review_checks(root)
        engine_results_checks(root)
        engine_compat_checks(root)
        engine_package_checks(root)
    finally:
        shutil.rmtree(root, ignore_errors=True)


def engine_criteria_checks(root):
    """A 段补充：结构化验收标准 criteria 贯穿 plan→work→review。

    独立子房间（contract3）隔离，不干扰 engine_checks / engine_contract_checks
    里既有的断言顺序。
    """
    base = root / "contract3"
    base.mkdir()
    b = staff.create("p3", base)
    staff.employee(b, {"action": "join", "actor": "alice", "text": "主 AI"})
    staff.employee(b, {"action": "join", "actor": "bob", "text": "成员"})

    # 1) dict assignment：work 带 criteria，review 透传
    staff.manager(b, "plan", {"text": "结构化派工"})
    plan = next(t for t in b["tickets"] if t["kind"] == "plan")
    staff.employee(b, {"actor": "alice", "id": plan["id"], "text": "分工",
                       "assignments": {"bob": {"job": "写页面",
                                                "criteria": ["能渲染", "无报错"]}}})
    work = next(t for t in b["tickets"] if t["kind"] == "work")
    check(work.get("criteria") == ["能渲染", "无报错"],
          "结构化验收：dict 分工的 criteria 随 work 待办落地")
    staff.employee(b, {"actor": "bob", "id": work["id"], "text": "交付"})
    review = next(t for t in b["tickets"] if t["kind"] == "review")
    check(review.get("criteria") == ["能渲染", "无报错"],
          "结构化验收：review 单透传 work 的 criteria，验收方有标准可对照")
    staff.employee(b, {"actor": "alice", "id": review["id"], "text": "两条都满足", "verdict": "pass"})
    check(work["status"] == "accepted" and work.get("criteria") == ["能渲染", "无报错"],
          "结构化验收：通过后 work 采纳，criteria 字段不丢")

    # 2) str assignment（旧格式）：不报错，criteria 为空
    staff.manager(b, "plan", {"text": "旧格式派工"})
    plan_old = next(t for t in b["tickets"] if t["kind"] == "plan" and t["status"] == "pending")
    staff.employee(b, {"actor": "alice", "id": plan_old["id"], "text": "分工",
                       "assignments": {"bob": "写样式"}})
    work_old = next(t for t in b["tickets"] if t["kind"] == "work"
                    and t["parent"] == plan_old["id"])
    check(work_old.get("criteria") == [] and work_old["text"] == "写样式",
          "结构化验收：旧格式字符串分工照常可用，criteria 记为空列表")

    # 3) 非法 dict：整条被拒，看板不变
    def snapshot():
        return json.dumps(staff.public(b), ensure_ascii=False, sort_keys=True)

    staff.manager(b, "plan", {"text": "非法验收标准"})
    plan_bad = next(t for t in b["tickets"] if t["kind"] == "plan" and t["status"] == "pending")
    frozen = snapshot()
    check(raises(lambda: staff.employee(b, {"actor": "alice", "id": plan_bad["id"], "text": "x",
                                             "assignments": {"bob": {"job": "",
                                                                     "criteria": ["a"]}}}),
                 "job 需要非空字符串"),
          "结构化验收：job 为空的 dict 分工被拒并说明格式")
    check(raises(lambda: staff.employee(b, {"actor": "alice", "id": plan_bad["id"], "text": "x",
                                             "assignments": {"bob": {"job": "干",
                                                                     "criteria": ["长" * 501]}}}),
                 "单条不超过 500 字"),
          "结构化验收：criteria 单条超 500 字被拒")
    check(raises(lambda: staff.employee(b, {"actor": "alice", "id": plan_bad["id"], "text": "x",
                                             "assignments": {"bob": {"job": "干",
                                                                     "criteria": [str(i) for i in range(11)]}}}),
                 "最多 10 条"),
          "结构化验收：criteria 超过 10 条被拒")
    check(snapshot() == frozen, "结构化验收：非法标准被拒后看板完全不变")


def engine_contract_checks(root):
    """A 段补充：主 AI 主动召集、presence.at、ticket.updated、工具检测与事件去重。

    用独立子房间隔离，避免给 engine_checks() 里既有的 59 条断言制造顺序依赖。
    """
    base = root / "contract"
    base.mkdir()
    b = staff.create("p2", base)
    room = staff.room(b)
    staff.employee(b, {"action": "join", "actor": "alice", "text": "主 AI"})
    staff.employee(b, {"action": "join", "actor": "bob", "text": "成员"})

    def snapshot():
        return json.dumps(staff.public(b), ensure_ascii=False, sort_keys=True)

    frozen = snapshot()
    check(raises(lambda: staff.employee(b, {"action": "meeting", "actor": "bob", "text": "越权开会"}),
                 "仅主 AI 可以召集讨论"),
          "主 AI 协议：非主 AI 写 action=meeting 被拒，原因写明仅主 AI 可以召集讨论")
    check(snapshot() == frozen, "主 AI 协议：非主 AI 召集被拒后看板完全不变")

    staff.manager(b, "toggle", {})
    frozen = snapshot()
    check(raises(lambda: staff.employee(b, {"action": "meeting", "actor": "alice", "text": "暂停开会"}),
                 "团队已暂停"), "主 AI 协议：团队暂停时主 AI 的召集也被拒绝")
    check(snapshot() == frozen, "主 AI 协议：暂停态召集被拒后看板完全不变")
    staff.manager(b, "toggle", {})

    plans_before = sum(1 for t in b["tickets"] if t["kind"] == "plan")
    staff.employee(b, {"action": "meeting", "actor": "alice", "text": "议题：验收口径"})
    opinions = [t for t in b["tickets"] if t["kind"] == "opinion"]
    check(len(opinions) == 2 and {t["actor"] for t in opinions} == {"alice", "bob"}
          and all(t["text"] == "议题：验收口径" and t["status"] == "pending" for t in opinions),
          "主 AI 协议：action=meeting 给每位成员各一条意见待办，正文就是议题")
    check(sum(1 for t in b["tickets"] if t["kind"] == "plan") == plans_before,
          "主 AI 协议：召集讨论不生成 plan 待办")
    check(any("召集讨论" in e["text"] for e in b["events"]),
          "主 AI 协议：召集讨论在看板动态里留痕")

    old_at = (datetime.now().astimezone() - timedelta(seconds=120)).isoformat(timespec="seconds")
    rt.write(room / "presence" / "member-alice.json", {"at": old_at})
    age = staff.activity(b).get("alice")
    check(age is not None and abs(age - 120) <= 3,
          "在线：presence 优先读文件里的 at，120 秒前写入读回约 120 秒（±3）")
    rt.write(room / "presence" / "member-bob.json", {})
    age = staff.activity(b).get("bob")
    check(age is not None and age < 5,
          "在线：presence 只有 {} 时回退文件 mtime，刚写的文件年龄小于 5 秒")

    real_clock = staff.clock
    start = datetime(2026, 1, 1, 0, 0, 0).astimezone()
    seq = itertools.count()
    staff.clock = lambda: (start + timedelta(seconds=next(seq))).isoformat(timespec="seconds")
    try:
        staff.manager(b, "plan", {"text": "更新字段验收"})
        plan = next(t for t in b["tickets"] if t["kind"] == "plan")
        check(bool(plan.get("updated")) and plan["updated"] >= plan["at"],
              "更新时间：新待办同时记 at 与 updated，updated 不早于 at")
        staff.employee(b, {"actor": "alice", "id": plan["id"], "text": "分给 bob",
                           "assignments": {"bob": "做更新字段"}})
        work = next(t for t in b["tickets"] if t["kind"] == "work")
        check(bool(plan.get("updated")) and plan["updated"] >= plan["at"],
              "更新时间：主 AI 回复规划后 updated 仍存在且不早于 at")
        staff.employee(b, {"actor": "bob", "id": work["id"], "text": "做完了"})
        review = next(t for t in b["tickets"] if t["kind"] == "review")
        check(bool(work.get("updated")) and work["updated"] >= work["at"],
              "更新时间：执行交付生成验收后 work.updated 仍存在且不早于 at")
        staff.employee(b, {"actor": "alice", "id": review["id"], "text": "通过", "verdict": "pass"})
        check(work["status"] == "accepted" and bool(work.get("updated"))
              and work["updated"] >= work["at"],
              "更新时间：验收通过采纳后 work.updated 存在且不早于 at")
        staff.manager(b, "plan", {"text": "准备终止的派工"})
        stopped_plan = next(t for t in b["tickets"]
                            if t["kind"] == "plan" and t["text"] == "准备终止的派工")
        staff.manager(b, "cancel", {"id": stopped_plan["id"]})
        check(stopped_plan["status"] == "stopped" and bool(stopped_plan.get("updated"))
              and stopped_plan["updated"] >= stopped_plan["at"],
              "更新时间：终止后 updated 存在且不早于 at")
    finally:
        staff.clock = real_clock

    long_text = "证据" * 110
    staff.manager(b, "mention", {"text": "@bob 交长回复"})
    mention = next(t for t in b["tickets"] if t["kind"] == "mention" and t["status"] == "pending")
    staff.employee(b, {"actor": "bob", "id": mention["id"], "text": long_text})
    reply_event = next(e for e in b["events"] if e.get("tid") == mention["id"])
    check(reply_event["text"] == long_text[:200] + "…" and len(reply_event["text"]) == 201
          and mention["reply"] == long_text,
          "动态：回复事件带 tid 且正文截到 200 字，完整正文仍留在 ticket.reply（UI 去重依赖它）")

    if os.name=="nt":
        import winreg
        from unittest.mock import patch
        key,route="DEEPSEEK_API_KEY","DEEPSEEK_BASE_URL"
        pair={key:"test-only",route:"https://example.invalid"}
        def query(_handle,k):
            return pair[k],winreg.REG_SZ
        with patch.dict(os.environ, {key:"",route:""}),patch.object(winreg,"QueryValueEx",side_effect=query):
            check(staff.dsh_settings()==pair,"DSH：当前环境未继承时仅使用同一来源的用户配置")
            check(not staff.runner_environment("stub",base).get(key),"DSH：不向其他工具注入用户密钥")
            os.environ[key]="different"
            check(not staff.dsh_settings(),"DSH：进程密钥与用户路由不配套时禁止自动拼接")
            os.environ[route]="https://other.invalid"
            check(staff.dsh_settings()=={key:"different",route:"https://other.invalid"},
                  "DSH：成对的进程配置优先")

    stub_tool = base / "stub-tool.py"
    tool_env = json.dumps([
        {"id": "stub", "label": "验收桩", "hint": "验收注入的假工具",
         "path": sys.executable, "argv": [sys.executable, "-B", str(stub_tool)]},
        {"id": "ghost", "label": "幽灵", "argv": [sys.executable],
         "path": str(base / "no-such-tool.exe")},
    ], ensure_ascii=False)
    old_env = os.environ.get("GM_STAFF_TOOLS")
    os.environ["GM_STAFF_TOOLS"] = tool_env
    try:
        tools = {t["id"]: t for t in staff.detect_tools()}
        check(tools.get("stub", {}).get("available") is True
              and tools["stub"]["path"] == sys.executable,
              "工具：GM_STAFF_TOOLS 注入的 stub 被检测为 available，path 指向解释器")
        check(tools.get("ghost", {}).get("available") is False,
              "工具：路径不存在的工具如实标成不可用")
        hired = staff.hire(b, "stub")
        args = hired["args"]
        argv = [sys.executable, "-B", str(stub_tool)]
        check(Path(args[2]).name == "join.py" and args[3] == "--employee",
              "一键入职：启动参数以 join.py --employee 开头")
        check(str(room) in args and args[-len(argv):] == argv,
              "一键入职：参数包含员工房间和注入的 stub argv")
        check(hired["name"] not in b["people"] and hired["label"] == "验收桩"
              and hired["name"].startswith("stub-"),
              "一键入职：化名由工具 id 生成且不与已有成员撞名")
        check(raises(lambda: staff.hire(b, "no-such-tool"), "未知工具"),
              "一键入职：未知工具被拒绝")
        check(raises(lambda: staff.hire(b, "ghost"), "未检测到 幽灵"),
              "一键入职：检测到但不可用的工具被拒绝并说明原因")
    finally:
        if old_env is None:
            os.environ.pop("GM_STAFF_TOOLS", None)
        else:
            os.environ["GM_STAFF_TOOLS"] = old_env


def last_pending(b, kind):
    """取最新一条指定类型且仍 pending 的待办；隔离房间里用它锁定刚创建的工单。"""
    return next(t for t in reversed(b["tickets"])
                if t["kind"] == kind and t["status"] == "pending")


def engine_offboard_checks(root):
    """A 段补充：移出普通成员、移除主 AI 改派、员工自助离职与 sync 回执。

    每个场景使用独立子房间，只直调 staff.py 状态机，不干扰 engine_checks
    既有的断言顺序，也不起服务、不碰真实项目数据。
    """
    # ---- 1) 移出普通成员：停待办、删 presence、留痕、保留历史
    base = root / "offboard"
    base.mkdir()
    b = staff.create("p4", base)
    room = staff.room(b)
    staff.employee(b, {"action": "join", "actor": "alice", "text": "主 AI"})
    staff.employee(b, {"action": "join", "actor": "bob", "text": "成员"})
    staff.employee(b, {"action": "join", "actor": "carol", "text": "成员"})

    rt.write(room / "presence" / "member-bob.json", {"at": rt.clock()})
    rt.write(room / "presence" / "member-alice.json", {"at": rt.clock()})

    staff.manager(b, "mention", {"text": "@bob 历史待办"})
    history = last_pending(b, "mention")
    staff.employee(b, {"actor": "bob", "id": history["id"], "text": "历史回复"})
    staff.manager(b, "mention", {"text": "@bob 未完成待办"})
    pending_mention = last_pending(b, "mention")
    staff.manager(b, "plan", {"text": "派工给 bob"})
    plan = last_pending(b, "plan")
    staff.employee(b, {"actor": "alice", "id": plan["id"], "text": "分工",
                       "assignments": {"bob": "做乙"}})
    pending_work = last_pending(b, "work")
    output_file = room / "output" / pending_work["id"] / "keep.md"
    output_file.parent.mkdir(parents=True)
    output_file.write_text("保留成果", encoding="utf-8")

    before_ids = [t["id"] for t in b["tickets"]]
    staff.manager(b, "remove", {"actor": "bob", "text": "调整"})

    check(set(b["people"]) == {"alice", "carol"} and b["lead"] == "alice",
          "移出：普通成员从 people 移除，主 AI 与其余成员不受影响")
    check(all(t["status"] == "stopped" and t.get("reason") == "调整"
              for t in (pending_mention, pending_work)),
          "移出：名下 pending 待办全部停止并记录原因")
    check([t["id"] for t in b["tickets"]] == before_ids
          and history["status"] == "done" and history.get("reply") == "历史回复"
          and output_file.is_file(),
          "移出：历史 tickets、已完成记录与 output 交付全部保留")
    check(not (room / "presence" / "member-bob.json").exists()
          and (room / "presence" / "member-alice.json").is_file(),
          "移出：被移出者的 presence 文件删除，其他成员的 presence 保留")
    removed_event = b["events"][-1]
    check(removed_event["actor"] == staff.OWNER
          and removed_event["text"].startswith("移出成员 · bob")
          and "主 AI 仍为 alice" in removed_event["text"]
          and "原因：调整" in removed_event["text"],
          "移出：看板动态记「移出成员」，写明旧主 AI 与移出原因")

    frozen = json.dumps(staff.public(b), ensure_ascii=False, sort_keys=True)
    check(raises(lambda: staff.manager(b, "remove", {"actor": "ghost", "text": "x"}), "员工不存在")
          and raises(lambda: staff.manager(b, "remove", {}), "员工不存在"),
          "移出：移除不存在或未指定的员工报「员工不存在」")
    check(json.dumps(staff.public(b), ensure_ascii=False, sort_keys=True) == frozen,
          "移出：不存在的员工被拒后看板完全不变")

    # ---- 1b) 普通成员（成果作者）离队：pending review 停止、work 转人工裁决
    base = root / "author-leave"
    base.mkdir()
    b = staff.create("p4b", base)
    staff.employee(b, {"action": "join", "actor": "alice", "text": "主 AI"})
    staff.employee(b, {"action": "join", "actor": "bob", "text": "作者"})
    staff.manager(b, "plan", {"text": "派工给作者"})
    plan_a = last_pending(b, "plan")
    staff.employee(b, {"actor": "alice", "id": plan_a["id"], "text": "分工",
                       "assignments": {"bob": "交成果"}})
    author_work = last_pending(b, "work")
    staff.employee(b, {"actor": "bob", "id": author_work["id"], "text": "成果已交"})
    author_review = next(t for t in b["tickets"] if t["kind"] == "review"
                         and t["parent"] == author_work["id"])
    check(author_review["status"] == "pending" and author_review["actor"] == "alice"
          and author_work["status"] == "done",
          "作者离队准备：bob 已交付，验收单 pending 挂在主 AI alice 名下")
    staff.manager(b, "remove", {"actor": "bob", "text": "转岗"})
    check(b["lead"] == "alice" and "bob" not in b["people"]
          and author_review["status"] == "stopped"
          and author_review.get("reason") == staff.LEAD_LEFT
          and author_work["status"] == "decision"
          and author_work.get("reason") == staff.LEAD_LEFT_WORK,
          "作者离队：普通成员离队时其待验收成果停止验收并转人工 decision")

    # ---- 1c) 作者已不在 people 但验收单仍 pending（旧看板/竞态）：
    # 直接让主 AI 判 change 也不能抛半状态，应把成果转人工裁决。
    base = root / "review-gone"
    base.mkdir()
    b = staff.create("p4c", base)
    staff.employee(b, {"action": "join", "actor": "alice", "text": "主 AI"})
    staff.employee(b, {"action": "join", "actor": "bob", "text": "作者"})
    staff.manager(b, "plan", {"text": "派工给将离队作者"})
    plan_g = last_pending(b, "plan")
    staff.employee(b, {"actor": "alice", "id": plan_g["id"], "text": "分工",
                       "assignments": {"bob": "交成果"}})
    gone_work = last_pending(b, "work")
    staff.employee(b, {"actor": "bob", "id": gone_work["id"], "text": "成果已交"})
    gone_review = next(t for t in b["tickets"] if t["kind"] == "review"
                       and t["parent"] == gone_work["id"])
    del b["people"]["bob"]
    before_count = len(b["tickets"])
    try:
        staff.employee(b, {"actor": "alice", "id": gone_review["id"],
                           "text": "退回修改", "verdict": "change"})
        handled, detail = True, ""
    except Exception as exc:  # noqa: BLE001 - 失败信息带进断言，不中断整套验收
        handled, detail = False, "（%s: %s）" % (type(exc).__name__, exc)
    check(handled and gone_review["status"] == "done" and gone_work["status"] == "decision"
          and gone_work.get("reason") == "作者已不在团队，请人工裁决",
          "作者离队：旧验收单直接判 change 时转人工裁决，不抛错也不留半状态" + detail)
    check(len(b["tickets"]) == before_count,
          "作者离队：退回已离队作者时不生成新的返工待办")

    # ---- 2) 移除主 AI：改派、review 自验冲突、逐级清空与重新入职
    base = root / "lead"
    base.mkdir()
    b = staff.create("p5", base)
    room = staff.room(b)
    for name, role in (("alice", "主 AI"), ("bob", "成员"), ("carol", "成员")):
        staff.employee(b, {"action": "join", "actor": name, "text": role})
        rt.write(room / "presence" / ("member-" + name + ".json"), {"at": rt.clock()})

    staff.manager(b, "plan", {"text": "计划甲"})
    pending_plan = last_pending(b, "plan")

    staff.manager(b, "meeting", {"text": "议题一"})
    for t in [t for t in b["tickets"] if t["kind"] == "opinion"]:
        staff.employee(b, {"actor": t["actor"], "id": t["id"], "text": "意见"})
    pending_summary = last_pending(b, "summary")

    staff.manager(b, "plan", {"text": "派工丙"})
    plan_c = last_pending(b, "plan")
    staff.employee(b, {"actor": "alice", "id": plan_c["id"], "text": "分工",
                       "assignments": {"carol": "做丙"}})
    carol_work = last_pending(b, "work")
    staff.employee(b, {"actor": "carol", "id": carol_work["id"], "text": "丙交付"})
    review_c = next(t for t in b["tickets"] if t["kind"] == "review"
                    and t["parent"] == carol_work["id"])

    staff.manager(b, "plan", {"text": "派工乙"})
    plan_b = last_pending(b, "plan")
    staff.employee(b, {"actor": "alice", "id": plan_b["id"], "text": "分工",
                       "assignments": {"bob": "做乙"}})
    bob_work = last_pending(b, "work")
    staff.employee(b, {"actor": "bob", "id": bob_work["id"], "text": "乙交付"})
    review_b = next(t for t in b["tickets"] if t["kind"] == "review"
                    and t["parent"] == bob_work["id"])

    staff.manager(b, "mention", {"text": "@bob 保留一"})
    bob_keep = last_pending(b, "mention")
    staff.manager(b, "mention", {"text": "@carol 保留二"})
    carol_keep = last_pending(b, "mention")

    check(pending_plan["status"] == "pending" and pending_plan["actor"] == "alice"
          and pending_summary["status"] == "pending" and pending_summary["actor"] == "alice"
          and review_c["status"] == "pending" and review_c["actor"] == "alice"
          and review_b["status"] == "pending" and review_b["actor"] == "alice",
          "移出主 AI 准备：alice 名下同时挂着 pending 的 plan、summary 与两张 review")
    before_ids = [t["id"] for t in b["tickets"]]
    staff.manager(b, "remove", {"actor": "alice"})

    check(b["lead"] == "bob" and set(b["people"]) == {"bob", "carol"},
          "移除主 AI：按加入顺序把主 AI 改派给下一位成员 bob")
    check(pending_plan["actor"] == "bob" and pending_plan["status"] == "pending"
          and pending_summary["actor"] == "bob" and pending_summary["status"] == "pending",
          "移除主 AI：pending 的 plan 与 summary 改派给新主 AI")
    check(review_c["actor"] == "bob" and review_c["status"] == "pending",
          "移除主 AI：成果作者不是新主 AI 的 pending review 改派给新主 AI")
    check(review_b["status"] == "stopped" and review_b.get("reason") == staff.LEAD_LEFT
          and bob_work["status"] == "decision" and bob_work.get("reason") == staff.LEAD_LEFT_WORK,
          "移除主 AI：新主 AI 自己成果的 review 停止，对应 work 转人工 decision")
    check(bob_keep["status"] == "pending" and carol_keep["status"] == "pending",
          "移除主 AI：其他成员的 pending 待办不受影响")
    check([t["id"] for t in b["tickets"]] == before_ids,
          "移除主 AI：全部历史 tickets 保留，只改状态不删记录")
    check(not (room / "presence" / "member-alice.json").exists()
          and (room / "presence" / "member-bob.json").is_file()
          and (room / "presence" / "member-carol.json").is_file(),
          "移除主 AI：只删除离队者的 presence，其余成员在线记录保留")
    lead_event = b["events"][-1]
    check(lead_event["actor"] == staff.OWNER
          and lead_event["text"].startswith("移出成员 · alice")
          and "主 AI 由 alice 变更为 bob" in lead_event["text"],
          "移除主 AI：动态写清主 AI 由 alice 变更为 bob")

    staff.manager(b, "remove", {"actor": "bob"})
    check(b["lead"] == "carol" and set(b["people"]) == {"carol"},
          "移除主 AI：新主 AI bob 离队后，主 AI 继续按加入顺序交给 carol")
    check(pending_plan["actor"] == "carol" and pending_summary["actor"] == "carol"
          and review_c["status"] == "stopped" and carol_work["status"] == "decision",
          "移除主 AI：接任者 carol 的成果不能自验，review 停止、work 转人工裁决")

    staff.manager(b, "remove", {"actor": "carol"})
    check(b["lead"] == "" and b["people"] == {},
          "移除主 AI：最后一名成员移除后 lead 为空、成员为空")
    check(pending_plan["status"] == "stopped" and pending_plan.get("reason") == staff.DEFAULT_REASON
          and pending_summary["status"] == "stopped"
          and pending_summary.get("reason") == staff.DEFAULT_REASON,
          "移除主 AI：无人接手时 pending 待办全部停止并记默认原因")
    check("主 AI 待定（无其他成员）" in b["events"][-1]["text"],
          "移除主 AI：最后一人离队时动态标明主 AI 待定（无其他成员）")

    staff.employee(b, {"action": "join", "actor": "carol", "text": "重新入职"})
    check(b["lead"] == "carol" and set(b["people"]) == {"carol"}
          and sum(1 for t in b["tickets"] if t["kind"] == "summary") == 1
          and pending_plan["status"] == "stopped",
          "重新入职：0 人团队重新 join 的人成为主 AI，同名可再入职且旧待办不复活、不重复汇总")

    # ---- 3) 员工自助离职：暂停期间也允许，事件与暂停态都正确
    base = root / "leave"
    base.mkdir()
    b = staff.create("p6", base)
    room = staff.room(b)
    staff.employee(b, {"action": "join", "actor": "alice", "text": "主 AI"})
    staff.employee(b, {"action": "join", "actor": "bob", "text": "成员"})
    rt.write(room / "presence" / "member-bob.json", {"at": rt.clock()})
    staff.manager(b, "mention", {"text": "@bob 离职前待办"})
    pending_mention = last_pending(b, "mention")
    staff.manager(b, "toggle", {})
    staff.employee(b, {"action": "leave", "actor": "bob", "text": "不干了"})

    check(b["paused"] is True and "bob" not in b["people"] and b["lead"] == "alice",
          "自助离职：暂停期间员工仍可离职，主 AI 与其余成员不变")
    check(pending_mention["status"] == "stopped" and pending_mention.get("reason") == "不干了",
          "自助离职：名下 pending 待办停止并记录离职原因")
    check(not (room / "presence" / "member-bob.json").exists(),
          "自助离职：presence 文件同步删除")
    leave_event = b["events"][-1]
    check(leave_event["actor"] == "bob" and leave_event["text"].startswith("离职 · bob")
          and "主 AI 仍为 alice" in leave_event["text"]
          and "原因：不干了" in leave_event["text"],
          "自助离职：动态以离职员工名义记「离职」，不写成发起人移出")
    frozen = json.dumps(staff.public(b), ensure_ascii=False, sort_keys=True)
    check(raises(lambda: staff.employee(b, {"action": "leave", "actor": "bob",
                                            "text": "再走一次"}), "尚未加入团队"),
          "自助离职：已离队成员再次 leave 报「尚未加入团队」")
    check(json.dumps(staff.public(b), ensure_ascii=False, sort_keys=True) == frozen,
          "自助离职：重复离职被拒后看板完全不变")

    # ---- 4) 回执路径：inbox 自助离职经 staff.sync 生效并回执 ok
    base = root / "leave-sync"
    base.mkdir()
    b = staff.create("p7", base)
    room = staff.room(b)
    staff.employee(b, {"action": "join", "actor": "alice", "text": "主 AI"})
    staff.employee(b, {"action": "join", "actor": "bob", "text": "成员"})
    rt.write(room / "presence" / "member-bob.json", {"at": rt.clock()})
    staff.manager(b, "mention", {"text": "@bob 待办"})
    pending_mention = last_pending(b, "mention")
    state = base / "state.json"
    rt.write(state, b)
    msg_name = uuid.uuid4().hex + ".json"
    rt.write(room / "inbox" / msg_name, {"action": "leave", "actor": "bob", "text": "家里有事"})
    staff.sync(state, rt.read(state), lambda kind, body: {"ok": True})
    after = rt.read(state)
    receipt = rt.read(room / "receipts" / msg_name)
    stopped = next(t for t in after["tickets"] if t["id"] == pending_mention["id"])
    check(receipt.get("status") == "ok" and not (room / "inbox" / msg_name).exists(),
          "自助离职：inbox 消息经 sync 处理，回执 status=ok 且信件被消费")
    check("bob" not in after["people"] and after["lead"] == "alice"
          and stopped["status"] == "stopped" and stopped.get("reason") == "家里有事",
          "自助离职：sync 受理后成员移除、pending 待办停止并留原因")
    check(not (room / "presence" / "member-bob.json").exists()
          and after["events"][-1]["text"].startswith("离职 · bob"),
          "自助离职：sync 受理后 presence 删除并记离职事件")


def engine_discussion_checks(root):
    """A 段补充：讨论进行中成员被移出/离职后的意见收敛与 summary 生成。"""
    def meeting_room(name, project):
        base = root / name
        base.mkdir()
        b = staff.create(project, base)
        for who in ("alice", "bob", "carol"):
            staff.employee(b, {"action": "join", "actor": who, "text": "成员"})
        staff.manager(b, "meeting", {"text": "议题-" + name})
        opinions = {t["actor"]: t for t in b["tickets"] if t["kind"] == "opinion"}
        return b, opinions

    def summaries(b, group):
        return [t for t in b["tickets"] if t["kind"] == "summary" and t["group"] == group]

    # 1) 其余成员都已回复，bob 被移出后立刻收敛出 summary
    b, opinions = meeting_room("disc-remove", "p8")
    group = opinions["alice"]["group"]
    staff.employee(b, {"actor": "alice", "id": opinions["alice"]["id"], "text": "甲意见"})
    staff.employee(b, {"actor": "carol", "id": opinions["carol"]["id"], "text": "丙意见"})
    check(summaries(b, group) == [], "讨论收敛：还有人未回复时不提前生成 summary")
    staff.manager(b, "remove", {"actor": "bob", "text": "调整"})
    result = summaries(b, group)
    check(len(result) == 1 and result[0]["actor"] == "alice"
          and result[0]["status"] == "pending" and result[0]["text"] == "议题-disc-remove"
          and opinions["bob"]["status"] == "stopped" and opinions["bob"].get("reason") == "调整",
          "讨论收敛：pending 意见的成员被移出后，其余意见收齐即给主 AI 生成 summary")

    # 2) 还有 carol 未回复：bob 离职后暂不 summary，carol 回复后才生成
    b, opinions = meeting_room("disc-leave", "p9")
    group = opinions["alice"]["group"]
    staff.employee(b, {"actor": "alice", "id": opinions["alice"]["id"], "text": "甲意见"})
    staff.employee(b, {"action": "leave", "actor": "bob", "text": "先走"})
    check(summaries(b, group) == [] and opinions["bob"]["status"] == "stopped",
          "讨论收敛：成员离职后仍有未回复者时暂不生成 summary")
    staff.employee(b, {"actor": "carol", "id": opinions["carol"]["id"], "text": "丙意见"})
    result = summaries(b, group)
    check(len(result) == 1 and result[0]["actor"] == "alice"
          and result[0]["status"] == "pending" and result[0]["text"] == "议题-disc-leave",
          "讨论收敛：最后一位成员回复后 summary 才出现并落在主 AI 名下")

    # 3) 主 AI 自己的意见还 pending 时被移出：summary 应交给新主 AI
    b, opinions = meeting_room("disc-lead", "p10")
    group = opinions["alice"]["group"]
    staff.employee(b, {"actor": "bob", "id": opinions["bob"]["id"], "text": "乙意见"})
    staff.employee(b, {"actor": "carol", "id": opinions["carol"]["id"], "text": "丙意见"})
    staff.manager(b, "remove", {"actor": "alice"})
    result = summaries(b, group)
    check(b["lead"] == "bob" and len(result) == 1 and result[0]["actor"] == "bob"
          and result[0]["status"] == "pending"
          and opinions["alice"]["status"] == "stopped",
          "讨论收敛：主 AI 带着未回复意见被移出时，summary 交给新主 AI")

    # 4) 发起人取消讨论组：未回复意见停止，并补出 summary（原先 cancel 不补汇总）
    b, opinions = meeting_room("disc-cancel", "p11")
    group = opinions["alice"]["group"]
    staff.employee(b, {"actor": "alice", "id": opinions["alice"]["id"], "text": "甲意见"})
    staff.manager(b, "cancel", {"id": opinions["bob"]["id"]})
    result = summaries(b, group)
    check(opinions["bob"]["status"] == "stopped" and opinions["carol"]["status"] == "stopped"
          and opinions["alice"]["status"] == "done",
          "取消讨论：终止本组时未回复的意见全部停止，已回复意见保留")
    check(len(result) == 1 and result[0]["actor"] == "alice"
          and result[0]["status"] == "pending" and result[0]["text"] == "议题-disc-cancel"
          and any(e["text"].startswith("终止本组待办") for e in b["events"]),
          "取消讨论：取消后补齐 summary 给主 AI，并记终止事件")


def engine_presence_checks(root):
    """A 段补充：join.py 的 presence token 协议（直接测 beat / owns_presence）。

    真实进程层面的「同名新进程接管 / 记录被删后退出」在 B 段用真实 join.py 验证；
    这里锁住判断函数本身：旧 token 不能覆盖新记录，记录缺失或成员离队即失效。
    """
    base = root / "presence-token"
    base.mkdir()
    b = staff.create("p12", base)
    room = staff.room(b)
    staff.employee(b, {"action": "join", "actor": "alice", "text": "主 AI"})
    staff.employee(b, {"action": "join", "actor": "bob", "text": "成员"})
    rt.write(room / "board.json", staff.public(b))
    token_a = "a" * 32
    token_b = "b" * 32

    check(joiner.beat(room, "bob", token_a, claim=True) is True
          and rt.read(room / "presence" / "member-bob.json").get("token") == token_a
          and bool(rt.read(room / "presence" / "member-bob.json").get("at")),
          "在线记录：join.beat claim=True 写入 at 与进程 token")
    check(joiner.owns_presence(room, "bob", token_a) is True
          and joiner.owns_presence(room, "bob", token_b) is False,
          "在线记录：owns_presence 只认当前 token")
    check(joiner.beat(room, "bob", token_b) is False
          and rt.read(room / "presence" / "member-bob.json").get("token") == token_a,
          "在线记录：旧 token 再 beat 不覆盖新记录并返回 False")
    rt.write(room / "presence" / "member-bob.json", {"at": rt.clock(), "token": token_b})
    check(joiner.owns_presence(room, "bob", token_a) is False
          and joiner.beat(room, "bob", token_a) is False,
          "在线记录：token 被替换后旧进程的 owns_presence/beat 都判定失效")
    (room / "presence" / "member-bob.json").unlink()
    check(joiner.owns_presence(room, "bob", token_b) is False
          and joiner.beat(room, "bob", token_b) is False,
          "在线记录：记录被删除后 owns_presence/beat 返回 False，值守应退出")
    staff.manager(b, "remove", {"actor": "bob"})
    rt.write(room / "board.json", staff.public(b))
    check(joiner.beat(room, "bob", token_b, claim=True) is False,
          "在线记录：已离队成员不能重新 claim 在线记录")

    # 瞬时文件占用（Windows 上别人正读这份文件时 os.replace 会 PermissionError）：
    # 真实演练里 sim-reader 就因此打过「无法写入在线记录，值守结束」并退出。
    # rt.write 重试几次应成功；beat 遇到一次写失败也应重试，不把抖动当成被接管。
    real_replace = os.replace
    seq = {"n": 0}

    def flaky_replace(src, dst):
        seq["n"] += 1
        if seq["n"] <= 2:
            raise PermissionError("file in use (simulated)")
        return real_replace(src, dst)

    os.replace = flaky_replace
    try:
        rt.write(room / "presence" / "member-carol.json", {"at": rt.clock()})
    finally:
        os.replace = real_replace
    check(seq["n"] == 3 and rt.read(room / "presence" / "member-carol.json").get("at"),
          "在线记录：瞬时占用时 rt.write 重试后成功，不丢心跳")

    # 同类瞬时占用也会落在「目录 rename」上：Windows 上新写入的 .js 会被扫描程序
    # 短暂持有，把所在目录改名报 WinError 5（实测 data.js / app.js 必现，过 0.1 秒再试就好）。
    real_rename = Path.rename
    rseq = {"n": 0}

    def flaky_rename(self, target):
        rseq["n"] += 1
        if rseq["n"] <= 2:
            raise PermissionError("scanner holds the file (simulated)")
        return real_rename(self, target)

    Path.rename = flaky_rename
    try:
        rsrc = room / "output" / "rename-src"
        rsrc.mkdir(parents=True, exist_ok=True)
        (rsrc / "app.js").write_text("x", encoding="utf8")
        rt.rename(rsrc, room / "output" / "rename-dst")
    finally:
        Path.rename = real_rename
    check(rseq["n"] == 3 and (room / "output" / "rename-dst" / "app.js").is_file() and not rsrc.exists(),
          "交付：目录重命名遇瞬时占用会重试，不把一次 WinError 5 当成交付失败")

    real_write = rt.write
    calls = {"n": 0}

    def flaky_write(path, obj):
        calls["n"] += 1
        if calls["n"] == 1:
            raise PermissionError("file in use (simulated)")
        return real_write(path, obj)

    rt.write = flaky_write
    try:
        ok = joiner.beat(room, "alice", token_a, claim=True)
    finally:
        rt.write = real_write
    check(ok is True and calls["n"] == 2,
          "在线记录：beat 遇到瞬时写失败会重试，不把一次抖动当成被接管/被移出")

    # 入职竞态：sync 必须先写 board.json 再写 receipts/<msg>.json。
    # 反过来的话，runner 收到 join 的 ok 立刻读看板，读不到刚加入的自己，就会以
    # 「无法写入在线记录」退出（真实演练里偶发过两次：sim-reader 入职后立即退出）。
    with tempfile.TemporaryDirectory() as tmp3:
        sb = staff.create("p14", Path(tmp3))
        sroom = staff.room(sb)
        (sroom / "inbox").mkdir(exist_ok=True)
        msg = sroom / "inbox" / ("a" * 32 + ".json")
        msg.write_text(json.dumps({"action": "join", "actor": "late", "text": "新成员"},
                                  ensure_ascii=False), encoding="utf-8")
        order = []
        orig_write = rt.write

        def tracking(path, obj):
            name = Path(path).name
            if name == "board.json":
                order.append("board")
            elif name == msg.name and Path(path).parent.name == "receipts":
                order.append("receipt")
            return orig_write(path, obj)

        rt.write = tracking
        try:
            staff.sync(Path(tmp3) / "state.json", sb, None)
        finally:
            rt.write = orig_write
        check("late" in rt.read(sroom / "board.json")["people"]
              and "board" in order and "receipt" in order
              and order.index("board") < order.index("receipt"),
              "入职竞态：回执在 board.json 写盘之后才写，runner 拿到 ok 时看板已有自己")


def engine_routing_checks(root):
    """A 段补充：成员能力声明 + 分工里的交付形式/能力要求校验。

    12-17 真实运行把「读源码审查」派给了只能回 JSON 的成员，只能拿到诚实但无用的
    「无法完成」。这里锁住：成员如实声明能力、主 AI 按能力派工、引擎拒绝不匹配并
    给出可行动的改派/附资料/改纯文本提示，同时旧格式 join 与字符串分工保持兼容。
    """
    base = root / "routing"
    base.mkdir()
    b = staff.create("p13", base)
    room = staff.room(b)
    staff.employee(b, {"action": "join", "actor": "alice", "text": "主 AI",
                       "capabilities": {"read": True, "run": True, "write": False}})
    staff.employee(b, {"action": "join", "actor": "bob", "text": "JSON 值守",
                       "capabilities": {"read": False, "run": False, "write": False}})
    staff.employee(b, {"action": "join", "actor": "carol", "text": "可读源码",
                       "capabilities": ["read", "run", "write"]})
    staff.employee(b, {"action": "join", "actor": "dave", "text": "旧格式未声明"})
    staff.employee(b, {"action": "join", "actor": "frank", "text": "待续岗声明"})
    check(staff.capabilities_of(b, "alice") == {"read": True, "run": True, "write": False}
          and staff.capabilities_of(b, "carol") == {"read": True, "run": True, "write": True},
          "能力声明：对象与列表两种写法都归一为 read/run/write 布尔表")
    check("dave" not in b["capabilities"] and staff.capabilities_of(b, "dave") is None,
          "能力声明：旧格式 join 未声明时记为未知，不替成员假定能力")
    check(staff.public(b).get("capabilities", {}).get("carol", {}).get("read") is True,
          "能力声明：公开看板带 capabilities，界面可展示成员能力")
    staff.employee(b, {"action": "capability", "actor": "dave",
                       "capabilities": {"read": True}, "text": "补充声明"})
    check(staff.capabilities_of(b, "dave") == {"read": True, "run": False, "write": False}
          and b["people"]["dave"] == "补充声明",
          "续岗声明：action=capability 只更新能力与简介，不重开工作区")
    staff.employee(b, {"action": "join", "actor": "frank", "text": "续岗补声明",
                       "capabilities": {"read": True, "run": False, "write": False}})
    check(staff.capabilities_of(b, "frank") == {"read": True, "run": False, "write": False}
          and len([n for n in b["people"] if n == "frank"]) == 1,
          "续岗声明：同名 join 带 capabilities 也能补声明，不会重复登记")
    check(raises(lambda: staff.employee(b, {"action": "join", "actor": "eve", "text": "x",
                                            "capabilities": {"read": "yes"}}),
                 "true 或 false"),
          "能力声明：非布尔能力值被拒并说明格式")
    check(raises(lambda: staff.employee(b, {"action": "capability", "actor": "bob",
                                            "capabilities": ["admin"]}), "只支持 read"),
          "能力声明：未知能力项被拒并列出支持项")

    # 受控目标的拒绝提示不能建议一个会被拒的选项：受控目标本来就不允许 text 交付。
    mb_dir = base / "managed"
    mb_dir.mkdir()
    mb = staff.create("p13m", mb_dir)
    staff.employee(mb, {"action": "join", "actor": "mlead", "text": "主 AI",
                        "capabilities": {"read": True, "run": True, "write": False}})
    staff.employee(mb, {"action": "join", "actor": "mjson", "text": "JSON 值守",
                        "capabilities": {"read": False, "run": False, "write": False}})
    staff.manager(mb, "plan", {"text": "只读审查源码", "managed": True})
    mplan = last_pending(mb, "plan")
    merr = None
    try:
        staff.employee(mb, {"actor": "mlead", "id": mplan["id"], "text": "分工",
                            "assignments": {"mjson": {"job": "读源码", "criteria": ["有行号"],
                                                      "deliverable": "files", "requires": ["read"]}}})
    except ValueError as exc:  # noqa: BLE001 - 断言要检查错误文案本身
        merr = str(exc)
    check(merr is not None and "受控目标必须 files 或 branch 交付" in merr
          and "改用纯文本交付" not in merr,
          "能力匹配：受控目标的拒绝提示不再建议纯文本交付（那在受控目标里会被拒）")

    def snapshot():
        return json.dumps(staff.public(b), ensure_ascii=False, sort_keys=True)

    staff.manager(b, "plan", {"text": "审查源码"})
    plan = last_pending(b, "plan")
    ctx = joiner.employee_context(room, b, plan)
    check(ctx["capabilities"]["bob"] == {"read": False, "run": False, "write": False}
          and ctx["capabilities"].get("frank") == {"read": True, "run": False, "write": False}
          and ctx["capabilities"]["alice"]["read"] is True,
          "派工上下文：主 AI 能看到每位成员的能力声明（未声明为 null）")
    frozen = snapshot()
    check(raises(lambda: staff.employee(b, {"actor": "alice", "id": plan["id"], "text": "分工",
                                            "assignments": {"bob": {
                                                "job": "读源码并给 文件:行号", "criteria": ["至少 3 条"],
                                                "requires": ["read"]}}}),
                 "不能读取项目文件"),
          "能力匹配：需要读源码的工单派给 JSON-only 成员被拒并说明原因")
    check(raises(lambda: staff.employee(b, {"actor": "alice", "id": plan["id"], "text": "分工",
                                            "assignments": {"bob": {
                                                "job": "改代码并提交分支", "criteria": ["有 commit"],
                                                "deliverable": "branch"}}}),
                 "不能读取项目文件"),
          "能力匹配：deliverable=branch 隐含 read/run/write，派给 JSON-only 成员被拒")
    check(snapshot() == frozen, "能力匹配：被拒后看板完全不变（原子校验）")
    check(raises(lambda: staff.employee(b, {"actor": "alice", "id": plan["id"], "text": "分工",
                                            "assignments": {"carol": {
                                                "job": "读源码", "requirements": ["read"]}}}),
                 "验收标准"),
          "能力匹配：旧字段拼错（requirements）不会静默放行，按缺少 criteria 拒绝")
    staff.employee(b, {"action": "capability", "actor": "frank", "text": "再声明",
                       "capabilities": {"read": False, "run": False, "write": False}})
    check(raises(lambda: staff.employee(b, {"actor": "alice", "id": plan["id"], "text": "分工",
                                            "assignments": {"frank": {
                                                "job": "读源码", "criteria": ["有证据"],
                                                "requires": ["read"]}}}),
                 "不能读取项目文件"),
          "能力匹配：成员明确声明 read=false 后，需要读文件的工单同样被拒")
    # 能力满足：分工落库交付形式、能力要求、派工人与上游目标，plan 单保留结构化快照
    staff.employee(b, {"actor": "alice", "id": plan["id"], "text": "分工",
                       "assignments": {"carol": {
                           "job": "审查源码并交付报告", "criteria": ["给 文件:行号"],
                           "deliverable": "files", "requires": ["read"]}}})
    work = last_pending(b, "work")
    check(work["actor"] == "carol" and work["deliverable"] == "files"
          and work["requires"] == ["read"] and work["assignedBy"] == "alice"
          and work["goal"] == "审查源码" and work["text"] == "审查源码并交付报告"
          and work["criteria"] == ["给 文件:行号"],
          "分工：work 待办落库交付形式、能力要求、派工人、上游目标与验收标准")
    check(plan.get("assignments", {}).get("carol", {}).get("deliverable") == "files"
          and plan["assignments"]["carol"]["requires"] == ["read"]
          and plan["assignments"]["carol"]["job"] == "审查源码并交付报告",
          "分工：plan 待办保留 assignments 结构化快照，界面无需回溯即可展示")
    check(raises(lambda: staff.employee(b, {"actor": "carol", "id": work["id"],
                                            "text": "只回一段文字"}),
                 "要求文件交付"),
          "交付路径：deliverable=files 的工单只回文本被拒，并说明怎么交文件")

    staff.manager(b, "plan", {"text": "交付形式校验"})
    plan_fmt = last_pending(b, "plan")
    check(raises(lambda: staff.employee(b, {"actor": "alice", "id": plan_fmt["id"], "text": "x",
                                            "assignments": {"carol": {
                                                "job": "做幻灯片", "criteria": ["能看"],
                                                "deliverable": "slides"}}}),
                 "deliverable 只能是"),
          "交付路径：deliverable 不在 text/files/branch 枚举里被拒")
    check(raises(lambda: staff.employee(b, {"actor": "alice", "id": plan_fmt["id"], "text": "x",
                                            "assignments": {"carol": {
                                                "job": "做", "criteria": ["能看"],
                                                "requires": ["fly"]}}}),
                 "只支持 read"),
          "能力匹配：requires 出现未知能力项被拒并列出支持项")
    staff.employee(b, {"actor": "alice", "id": plan_fmt["id"], "text": "x",
                       "assignments": {"carol": {
                           "job": "改代码并提交分支", "criteria": ["有分支与 commit"],
                           "deliverable": "branch"}}})
    work_branch = last_pending(b, "work")
    check(work_branch["deliverable"] == "branch" and work_branch["requires"] == [],
          "交付路径：branch 隐含能力只在派工时校验，不把隐含项写进 work.requires")
    check(raises(lambda: staff.employee(b, {"actor": "carol", "id": work_branch["id"],
                                            "text": "改完了"}),
                 "branch 交付需在 text 写清"),
          "交付路径：branch 交付未写分支/commit 被拒并给出要求")
    staff.employee(b, {"actor": "carol", "id": work_branch["id"],
                       "text": "分支 staff/abc，基准主分支 HEAD，commit deadbeef，测试全过"})
    check(work_branch["status"] == "done" and work_branch.get("reply", "").startswith("分支 staff/abc"),
          "交付路径：branch 交付写清分支、基准、commit 与测试后正常收单")


def engine_review_checks(root):
    """A 段补充：复核人真的不是作者、复核单真的派给指定 reviewer、复核证据可见。

    12-17 真实运行的复核只是主 AI 看一段文字。这里锁住：显式 reviewer 与受控目标
    多人分工的交叉复核都会把 review 单派给非作者；主 AI 不能抢答；复核上下文带
    作者、交付说明、文件清单快照与实际文件；复核人/主 AI 离队时不能派回作者自验。
    """
    import office

    base = root / "review"
    base.mkdir()
    b = staff.create("p14", base)
    room = staff.room(b)
    for name, role, caps in (("alice", "主 AI", {"read": True, "run": True, "write": True}),
                             ("bob", "作者", {"read": False, "run": False, "write": False}),
                             ("carol", "复核", {"read": True, "run": True, "write": False})):
        staff.employee(b, {"action": "join", "actor": name, "text": role, "capabilities": caps})
    staff.manager(b, "plan", {"text": "写报告"})
    plan = last_pending(b, "plan")
    check(raises(lambda: staff.employee(b, {"actor": "alice", "id": plan["id"], "text": "x",
                                            "assignments": {"bob": {
                                                "job": "写报告", "criteria": ["有结论"],
                                                "reviewer": "bob"}}}),
                 "复核人不能是作者"),
          "复核：显式把作者本人指定为复核人被拒")
    check(raises(lambda: staff.employee(b, {"actor": "alice", "id": plan["id"], "text": "x",
                                            "assignments": {"bob": {
                                                "job": "写报告", "criteria": ["有结论"],
                                                "reviewer": "ghost"}}}),
                 "reviewer 请选择已加入的员工"),
          "复核：指定不在团队的复核人被拒并说明")
    staff.employee(b, {"actor": "alice", "id": plan["id"], "text": "分工",
                       "assignments": {"bob": {
                           "job": "写报告", "criteria": ["有结论"], "reviewer": "carol"}}})
    work = last_pending(b, "work")
    check(work["reviewer"] == "carol" and work["assignedBy"] == "alice"
          and plan["assignments"]["bob"]["reviewer"] == "carol",
          "复核：显式 reviewer 落到 work 与 plan.assignments")
    joiner.deliver(room, work["id"], {"report.md": "报告正文 v1"})
    staff.employee(b, {"actor": "bob", "id": work["id"], "text": "交付报告"})
    review = next(t for t in b["tickets"] if t["kind"] == "review" and t["parent"] == work["id"])
    check(review["actor"] == "carol" and review["reviewer"] == "carol"
          and review["author"] == "bob" and review["delivery"] == "交付报告"
          and review["artifacts"].get("report.md", {}).get("sha256")
          and review["artifacts"]["report.md"].get("ok") is True
          and work["reviewer"] == "carol",
          "复核：验收单真正派给指定 reviewer，并带作者、交付说明与文件清单快照")
    check(raises(lambda: staff.employee(b, {"actor": "alice", "id": review["id"],
                                            "text": "我来验", "verdict": "pass"}),
                 "待办已处理或不属于你"),
          "复核：主 AI 不能抢答别人名下的交叉复核单")
    check(raises(lambda: staff.employee(b, {"actor": "bob", "id": review["id"],
                                            "text": "自验", "verdict": "pass"}),
                 "待办已处理或不属于你"),
          "复核：作者本人不能处理自己的复核单")
    ctx = joiner.employee_context(room, b, review)
    check(ctx["work"]["actor"] == "bob" and ctx["work"]["reply"] == "交付报告"
          and ctx["work"]["artifacts"]["report.md"]["sha256"]
          == review["artifacts"]["report.md"]["sha256"]
          and ctx["files"]["report.md"] == "报告正文 v1"
          and "artifacts" in ctx["current"] and ctx["current"]["author"] == "bob",
          "复核证据：复核人上下文带作者、交付、文件清单与实际文件全文")
    staff.employee(b, {"actor": "carol", "id": review["id"], "text": "核对通过", "verdict": "pass"})
    check(work["status"] == "accepted" and review["status"] == "done"
          and review["verdict"] == "pass",
          "复核：指定 reviewer 通过后成果采纳")

    # 普通（非受控）多成员分工：每项都写了验收标准时也自动交叉复核，不退回只靠主 AI
    staff.manager(b, "plan", {"text": "两人结构化分工"})
    plan2 = last_pending(b, "plan")
    staff.employee(b, {"actor": "alice", "id": plan2["id"], "text": "分工",
                       "assignments": {
                           "bob": {"job": "写甲", "criteria": ["甲有结论"]},
                           "carol": {"job": "写乙", "criteria": ["乙有结论"]}}})
    works2 = [t for t in b["tickets"] if t["kind"] == "work" and t["parent"] == plan2["id"]]
    check(len(works2) == 2 and works2[0]["actor"] == "bob" and works2[0]["reviewer"] == "carol"
          and works2[1]["actor"] == "carol" and works2[1]["reviewer"] == "bob"
          and plan2["assignments"]["bob"]["reviewer"] == "carol",
          "普通多成员：带验收标准的分工同样默认交叉复核，复核人不是作者")
    # 旧格式字符串多人分工保持兼容：仍由主 AI 复核，不强行改派
    staff.manager(b, "plan", {"text": "两人旧格式分工"})
    plan3 = last_pending(b, "plan")
    staff.employee(b, {"actor": "alice", "id": plan3["id"], "text": "分工",
                       "assignments": {"bob": "写丙", "carol": "写丁"}})
    works3 = [t for t in b["tickets"] if t["kind"] == "work" and t["parent"] == plan3["id"]]
    check(len(works3) == 2 and all(t["reviewer"] == "alice" for t in works3)
          and all(plan3["assignments"][w]["reviewer"] == "alice" for w in ("bob", "carol")),
          "普通多成员：旧格式字符串分工不自动交叉改派，仍由主 AI 复核并在分工里写明（兼容）")

    # ---- 受控目标多人分工：先讨论，summary 派工后自动交叉复核（A↔B），返工沿用原复核人
    base = root / "review-managed"
    base.mkdir()
    b = staff.create("p15", base)
    room = staff.room(b)
    for name, role in (("alice", "主 AI"), ("bob", "执行"), ("carol", "执行")):
        staff.employee(b, {"action": "join", "actor": name, "text": role})
    staff.manager(b, "plan", {"text": "两人协作", "managed": True})
    plan = last_pending(b, "plan")
    frozen = json.dumps(staff.public(b), ensure_ascii=False, sort_keys=True)
    check(raises(lambda: staff.employee(b, {"actor": "alice", "id": plan["id"], "text": "x",
                                            "assignments": {
                                                "bob": {"job": "做甲", "criteria": ["甲完成"]},
                                                "carol": {"job": "做乙", "criteria": ["乙完成"]}}}),
                 "先讨论"),
          "受控多人：未经讨论直接拆给两人被拒，给出先 discuss 再 summary 派工的提示")
    check(json.dumps(staff.public(b), ensure_ascii=False, sort_keys=True) == frozen,
          "受控多人：直接拆活被拒后看板完全不变")
    staff.employee(b, {"action": "capability", "actor": "alice", "text": "主 AI",
                       "capabilities": {"read": True, "run": True, "write": False}})
    staff.employee(b, {"actor": "alice", "id": plan["id"], "text": "先听意见", "discuss": True})
    opinions = [t for t in b["tickets"] if t["kind"] == "opinion"]
    check(len(opinions) == 3 and any(t["actor"] == "alice" for t in opinions),
          "受控多人：plan discuss=true 后全员各收一条意见待办")
    for item in opinions:
        staff.employee(b, {"actor": item["actor"], "id": item["id"], "text": "意见：" + item["actor"]})
    summary = last_pending(b, "summary")
    staff.employee(b, {"actor": "alice", "id": summary["id"], "text": "按讨论分工",
                       "assignments": {
                           "bob": {"job": "做甲", "criteria": ["甲完成"]},
                           "carol": {"job": "做乙", "criteria": ["乙完成"]}}})
    works = [t for t in b["tickets"] if t["kind"] == "work"]
    check(len(works) == 2 and works[0]["actor"] == "bob" and works[0]["reviewer"] == "carol"
          and works[1]["actor"] == "carol" and works[1]["reviewer"] == "bob"
          and summary["assignments"]["bob"]["reviewer"] == "carol"
          and summary["assignments"]["carol"]["reviewer"] == "bob",
          "受控多人：summary 派工后默认交叉复核，复核人不是作者")
    bob_work, carol_work = works
    office.prepare(room, b)  # 让工作台为两位执行人建好 jobs/<工单>/ 目录
    job = office.job_path(room, b, bob_work)
    joiner.deliver(room, "draft", {"a.md": "bob 成果"}, destination=job)
    staff.employee(b, {"actor": "bob", "id": bob_work["id"], "text": "交付甲"})
    review_b = next(t for t in b["tickets"] if t["kind"] == "review"
                    and t["parent"] == bob_work["id"])
    check(review_b["actor"] == "carol" and review_b["author"] == "bob"
          and review_b["artifacts"]["a.md"]["ok"] is True
          and review_b["delivery"] == "交付甲"
          and review_b["criteria"] == ["甲完成"],
          "受控多人：复核单派给交叉复核人，带真实交付清单、验收标准与说明")
    staff.employee(b, {"actor": "carol", "id": review_b["id"], "text": "补一节", "verdict": "change"})
    rework = next(t for t in b["tickets"] if t["kind"] == "work" and t["attempt"] == 2)
    check(rework["actor"] == "bob" and rework["reviewer"] == "carol"
          and rework["criteria"] == bob_work["criteria"]
          and rework["deliverable"] == bob_work["deliverable"],
          "返工：沿用原复核人、验收标准与交付形式")
    office.prepare(room, b)
    job2 = office.job_path(room, b, rework)
    joiner.deliver(room, "draft", {"a.md": "bob 成果 v2"}, destination=job2)
    staff.employee(b, {"actor": "bob", "id": rework["id"], "text": "补完"})
    review_b2 = next(t for t in b["tickets"] if t["kind"] == "review"
                     and t["parent"] == rework["id"])
    check(review_b2["actor"] == "carol" and review_b2["author"] == "bob",
          "返工：复验单仍派给原交叉复核人，不回到主 AI 名下")
    staff.employee(b, {"actor": "carol", "id": review_b2["id"], "text": "通过",
                       "verdict": "pass", "proof": ["甲完成"]})
    check(rework["status"] == "accepted" and rework.get("reviewer") == "carol",
          "受控多人：交叉复核通过后成果采纳，reviewer 留痕")
    check(carol_work["status"] == "pending" and carol_work["reviewer"] == "bob",
          "受控多人：另一位执行人的工单等待其交叉复核人，未被打扰")

    # ---- branch 交付复核人能力校验：复核人要读 diff 跑测试，必须声明 read+run
    staff.manager(b, "plan", {"text": "分支交付"})
    plan_b = last_pending(b, "plan")
    check(raises(lambda: staff.employee(b, {"actor": "alice", "id": plan_b["id"], "text": "x",
                                            "assignments": {"bob": {
                                                "job": "改代码", "criteria": ["有分支"],
                                                "deliverable": "branch"}}}),
                 "员工 bob 尚未声明能力"),
          "branch 复核：作者 bob 未声明能力时先被派工能力校验拦下")
    staff.employee(b, {"action": "capability", "actor": "bob", "text": "补声明",
                       "capabilities": ["read", "run", "write"]})
    check(raises(lambda: staff.employee(b, {"actor": "alice", "id": plan_b["id"], "text": "x",
                                            "assignments": {"bob": {
                                                "job": "改代码", "criteria": ["有分支"],
                                                "deliverable": "branch", "reviewer": "carol"}}}),
                 "复核人 carol 尚未声明能力"),
          "branch 复核：显式指定未声明能力的复核人被拒并说明原因")
    staff.employee(b, {"action": "capability", "actor": "carol", "text": "补声明",
                       "capabilities": ["read", "run"]})
    staff.employee(b, {"actor": "alice", "id": plan_b["id"], "text": "x",
                       "assignments": {"bob": {
                           "job": "改代码", "criteria": ["有分支"],
                           "deliverable": "branch", "reviewer": "carol"}}})
    wb = last_pending(b, "work")
    check(wb["reviewer"] == "carol", "branch 复核：能力满足的显式复核人落到工单")
    staff.employee(b, {"actor": "bob", "id": wb["id"],
                       "text": "分支 staff/x，基准 abc，commit def，测试通过"})
    rb = next(t for t in b["tickets"] if t["kind"] == "review" and t["parent"] == wb["id"])
    check(rb["actor"] == "carol" and rb["reviewer"] == "carol" and rb["deliverable"] == "branch",
          "branch 复核：复核单派给具备 read/run 的 reviewer")

    # ---- 复核人离队：pending 验收交回主 AI，成果不转人工、也不派回作者
    base = root / "review-leave"
    base.mkdir()
    b = staff.create("p16", base)
    for name in ("alice", "bob", "carol"):
        staff.employee(b, {"action": "join", "actor": name, "text": "成员"})
    staff.manager(b, "plan", {"text": "交叉复核离队"})
    plan = last_pending(b, "plan")
    staff.employee(b, {"actor": "alice", "id": plan["id"], "text": "分工",
                       "assignments": {"bob": {
                           "job": "写", "criteria": ["有"], "reviewer": "carol"}}})
    work = last_pending(b, "work")
    staff.employee(b, {"actor": "bob", "id": work["id"], "text": "交稿"})
    review = next(t for t in b["tickets"] if t["kind"] == "review" and t["parent"] == work["id"])
    staff.manager(b, "remove", {"actor": "carol", "text": "转岗"})
    check(review["status"] == "pending" and review["actor"] == "alice"
          and review["reviewer"] == "alice" and work["status"] == "done"
          and work.get("reviewer") == "alice",
          "复核人离队：pending 验收交回主 AI，成果保持待验收不转人工")
    staff.employee(b, {"actor": "alice", "id": review["id"], "text": "通过", "verdict": "pass"})
    check(work["status"] == "accepted", "复核人离队：主 AI 接手复核后正常采纳")

    # ---- 换主 AI：其他成员名下的交叉复核保持原复核人，不改派给新主 AI（可能是作者）
    base = root / "review-lead-change"
    base.mkdir()
    b = staff.create("p17", base)
    for name in ("alice", "bob", "carol"):
        staff.employee(b, {"action": "join", "actor": name, "text": "成员"})
    staff.manager(b, "plan", {"text": "换主 AI 交叉复核"})
    plan = last_pending(b, "plan")
    staff.employee(b, {"actor": "alice", "id": plan["id"], "text": "分工",
                       "assignments": {"bob": {
                           "job": "写", "criteria": ["有"], "reviewer": "carol"}}})
    work = last_pending(b, "work")
    staff.employee(b, {"actor": "bob", "id": work["id"], "text": "交稿"})
    review = next(t for t in b["tickets"] if t["kind"] == "review" and t["parent"] == work["id"])
    staff.manager(b, "lead", {"actor": "bob"})
    check(b["lead"] == "bob" and review["status"] == "pending"
          and review["actor"] == "carol" and review["reviewer"] == "carol",
          "换主 AI：交叉复核保持原复核人，不派回已是主 AI 的作者自验")
    staff.employee(b, {"actor": "carol", "id": review["id"], "text": "通过", "verdict": "pass"})
    check(work["status"] == "accepted", "换主 AI：原交叉复核人仍可完成验收")

    # ---- 复核人离队且主 AI 也不能复核 branch：转人工并写明可行动原因
    base = root / "review-branch-gone"
    base.mkdir()
    b = staff.create("p18", base)
    staff.employee(b, {"action": "join", "actor": "alice", "text": "主 AI"})
    staff.employee(b, {"action": "join", "actor": "bob", "text": "执行",
                       "capabilities": ["read", "run", "write"]})
    staff.employee(b, {"action": "join", "actor": "carol", "text": "复核",
                       "capabilities": ["read", "run"]})
    staff.manager(b, "plan", {"text": "分支交付离队"})
    plan = last_pending(b, "plan")
    check(raises(lambda: staff.employee(b, {"actor": "alice", "id": plan["id"], "text": "x",
                                            "assignments": {"bob": {
                                                "job": "改代码", "criteria": ["有分支"],
                                                "deliverable": "branch"}}}),
                 "复核人 alice 尚未声明能力"),
          "branch 复核：主 AI 未声明 read/run 时不能默认当 branch 复核人")
    staff.employee(b, {"actor": "alice", "id": plan["id"], "text": "分工",
                       "assignments": {"bob": {
                           "job": "改代码", "criteria": ["有分支"],
                           "deliverable": "branch", "reviewer": "carol"}}})
    wb = last_pending(b, "work")
    staff.manager(b, "remove", {"actor": "carol", "text": "离队"})
    staff.employee(b, {"actor": "bob", "id": wb["id"],
                       "text": "分支 staff/y，基准 abc，commit 1234，测试通过"})
    check(wb["status"] == "decision" and "没有可用的非作者复核人" in wb.get("reason", ""),
          "复核人离队：主 AI 也不能复核 branch 时 work 转人工裁决并写明原因")


def engine_results_checks(root):
    """A 段补充：验收通过后的正式成果归档、清单与对外稳定读取。"""
    import evidence

    base = root / "results"
    base.mkdir()
    b = staff.create("p19", base)
    room = staff.room(b)
    for name, caps in (("alice", {"read": True, "run": True, "write": True}),
                       ("bob", {"read": False, "run": False, "write": False}),
                       ("carol", {"read": False, "run": False, "write": False})):
        staff.employee(b, {"action": "join", "actor": name, "text": "成员", "capabilities": caps})

    # 1) 文件交付：验收通过 → results/<日期-作者-工单>/ 原样快照 + results/<名称>.json 清单
    staff.manager(b, "plan", {"text": "交付文件"})
    plan = last_pending(b, "plan")
    staff.employee(b, {"actor": "alice", "id": plan["id"], "text": "分工",
                       "assignments": {"bob": {
                           "job": "写报告", "criteria": ["有结论"], "deliverable": "files"}}})
    work = last_pending(b, "work")
    joiner.deliver(room, work["id"], {"report.md": "报告正文", "notes/readme.txt": "附注"})
    staff.employee(b, {"actor": "bob", "id": work["id"], "text": "文件已交"})
    review = next(t for t in b["tickets"] if t["kind"] == "review" and t["parent"] == work["id"])
    staff.employee(b, {"actor": "alice", "id": review["id"], "text": "通过", "verdict": "pass"})
    release = work.get("release", "")
    snapshot = room / "results" / release
    manifest_path = room / "results" / (release + ".json")
    manifest = rt.read(manifest_path) if manifest_path.is_file() else {}
    digest = hashlib.sha256("报告正文".encode("utf8")).hexdigest()
    by_name = {item["name"]: item for item in manifest.get("files", [])}
    check(work["status"] == "accepted"
          and re.fullmatch(r"\d{4}-\d{2}-\d{2}-bob-[0-9a-f]{32}", release) is not None,
          "成果：验收通过后生成 results/<日期-作者-工单> 名称并写入 work.release")
    check((snapshot / "report.md").is_file() and (snapshot / "notes" / "readme.txt").is_file()
          and (snapshot / "report.md").read_text("utf8") == "报告正文",
          "成果：文件交付原样快照到 results/<名称>/（保留相对目录）")
    check(manifest.get("release") == release and manifest.get("id") == work["id"]
          and manifest.get("actor") == "bob" and manifest.get("author") == "bob"
          and manifest.get("acceptedAt") and manifest.get("reviewer") == "alice"
          and manifest.get("delivery") == "files"
          and by_name.get("report.md", {}).get("sha256") == digest
          and by_name["report.md"]["size"] == len("报告正文".encode("utf8"))
          and by_name["notes/readme.txt"]["ok"] is True,
          "成果：results/<名称>.json 清单记录文件名、大小、sha256、作者、时间与验收人")
    check(sorted(p.name for p in snapshot.iterdir()) == ["notes", "report.md"],
          "成果：清单落在快照目录之外，不污染交付文件清单")
    entry = next((e for e in staff.results(b) if e["id"] == work["id"]), None)
    check(entry is not None and entry["name"] == release and entry["release"] == release
          and entry["ticket"] == work["id"] and entry["ticket_short"] == work["id"][:8]
          and entry["actor"] == "bob" and entry["author"] == "bob"
          and entry["accepted_at"] == manifest["acceptedAt"]
          and entry["path"] == "results/" + release and entry["dir"] == "results/" + release
          and entry["manifest"] == "results/" + release + ".json"
          and entry["delivery"] == "files" and entry["archived"] is True
          and entry["hasFiles"] is True
          and [f["name"] for f in entry["files"]] == ["notes/readme.txt", "report.md"]
          and all(f["bytes"] == f["size"] for f in entry["files"])
          and entry["files"][1]["sha256"] == digest,
          "成果：state.results 条目字段齐全并与磁盘清单一致（name/ticket/accepted_at/path/files.bytes）")
    csv_text = 'item,amount\r\n"含逗号,和\n换行",001\r\n'
    table = evidence.preview("data.CSV", csv_text, {"ok": True})["table"]
    check(table["rows"] == [["含逗号,和\n换行", "001"]], "预览：保留 CSV 引号内逗号、换行和数字前导零")
    wide = (",".join(str(n) for n in range(18)) + "\n") * 52
    sample = evidence.preview("wide.csv", wide, {"ok": True})
    table = sample["table"]
    check((table["totalColumns"], table["totalRows"], len(table["header"]), len(table["rows"]), len(table["rows"][0]))
          == (18, 51, 16, 50, 16) and sample["text"] == wide, "预览：大表格限制展示范围，保留完整原文及准确行列数")
    invalid = evidence.preview("bad.csv", "a,b\n1", {"ok": False, "detail": "列数不符"})
    check("table" not in invalid and "列数不符" in invalid["warning"], "预览：格式不符时提示并退回纯文本")
    check(evidence.verified(room, work)["report.md"] == "报告正文",
          "成果：归档后 evidence.verified 仍按清单核对原文件")

    # 2) 文本交付：不改 output，验收后自动落 results/<名称>/delivery.md，并进统一结构
    staff.manager(b, "plan", {"text": "交付文本"})
    plan_t = last_pending(b, "plan")
    staff.employee(b, {"actor": "alice", "id": plan_t["id"], "text": "分工",
                       "assignments": {"carol": {"job": "写结论", "criteria": ["有结论"]}}})
    work_t = last_pending(b, "work")
    staff.employee(b, {"actor": "carol", "id": work_t["id"], "text": "纯文本结论：可行"})
    review_t = next(t for t in b["tickets"] if t["kind"] == "review" and t["parent"] == work_t["id"])
    staff.employee(b, {"actor": "alice", "id": review_t["id"], "text": "通过", "verdict": "pass"})
    rel_t = work_t.get("release", "")
    text_digest = hashlib.sha256("纯文本结论：可行".encode("utf8")).hexdigest()
    check(bool(rel_t) and not (room / "output" / work_t["id"]).exists()
          and (room / "results" / rel_t / "delivery.md").is_file()
          and (room / "results" / rel_t / "delivery.md").read_text("utf8") == "纯文本结论：可行"
          and work_t.get("artifacts", {}).get("delivery.md", {}).get("sha256") == text_digest,
          "成果：纯文本交付不改 output，验收后自动落 results/<名称>/delivery.md 并计入 artifacts")
    manifest_t = rt.read(room / "results" / (rel_t + ".json"))
    check(manifest_t.get("delivery") == "text" and manifest_t.get("reply") == "纯文本结论：可行"
          and manifest_t["files"][0]["name"] == "delivery.md"
          and manifest_t["files"][0]["sha256"] == text_digest
          and manifest_t["files"][0]["size"] == len("纯文本结论：可行".encode("utf8")),
          "成果：文本成果清单记 delivery=text 与 delivery.md 校验和")
    entry_t = next(e for e in staff.results(b) if e["id"] == work_t["id"])
    check(entry_t["delivery"] == "text" and entry_t["text"] == "纯文本结论：可行"
          and entry_t["files"][0]["name"] == "delivery.md"
          and entry_t["hasFiles"] is True and entry_t["archived"] is True,
          "成果：state.results 对文本交付也给统一结构（text + files）")
    check(evidence.verified(room, work_t)["delivery.md"] == "纯文本结论：可行",
          "成果：文本成果归档后可稳定读取")
    check(len(staff.results(b)) >= 2
          and staff.results(b)[0]["id"] in (work["id"], work_t["id"]),
          "成果：results 按验收先后列出（最新在前），空结果也不省略字段")

    # 3) 旧看板兼容：无 results 目录、无 release/artifacts 的旧 accepted work 可按需补归档
    legacy_root = root / "results-legacy"
    legacy_root.mkdir()
    b2 = staff.create("p20", legacy_root)
    room2 = staff.room(b2)
    staff.employee(b2, {"action": "join", "actor": "alice", "text": "主 AI"})
    (room2 / "results").rmdir()  # 旧房间没有 results 目录
    old = dict(id="a" * 32, actor="alice", kind="work", text="旧文本成果", status="accepted",
               at="2026-12-17T10:00:00+08:00", updated="2026-12-17T10:00:00+08:00",
               reply="旧文本结论", task="")
    b2["tickets"].append(old)
    listed = staff.results(b2)
    check(len(listed) == 1 and listed[0]["release"] == "" and listed[0]["archived"] is False
          and listed[0]["text"] == "旧文本结论" and listed[0]["files"] == []
          and listed[0]["delivery"] == "none",
          "成果：旧 accepted work（无 release）仍出现在列表，字段安全缺省且不因缺 results 目录报错")
    state = legacy_root / "state.json"
    rt.write(state, b2)
    staff.sync(state, rt.read(state), lambda kind, body: {"ok": True})
    after = rt.read(state)
    old_t = next(t for t in after["tickets"] if t["id"] == "a" * 32)
    rel_old = old_t.get("release", "")
    check(bool(rel_old) and (room2 / "results" / rel_old / "delivery.md").is_file()
          and (room2 / "results" / rel_old / "delivery.md").read_text("utf8") == "旧文本结论"
          and (room2 / "results" / (rel_old + ".json")).is_file(),
          "成果：sync 为旧 accepted work 按需补归档（results 目录按需创建），文本落 delivery.md")
    after["tickets"].append(dict(
        id="e" * 32, actor="alice", kind="work", text="空成果", status="accepted",
        at="2026-12-17T10:05:00+08:00", updated="2026-12-17T10:05:00+08:00", task=""))
    rt.write(state, after)
    staff.sync(state, rt.read(state), lambda kind, body: {"ok": True})
    after = rt.read(state)
    empty_t = next(t for t in after["tickets"] if t["id"] == "e" * 32)
    rel_empty = empty_t.get("release", "")
    m_empty = room2 / "results" / (rel_empty + ".json")
    check(bool(rel_empty) and m_empty.is_file() and rt.read(m_empty).get("files") == []
          and rt.read(m_empty).get("delivery") == "none"
          and next(e for e in staff.results(after) if e["id"] == "e" * 32)["archived"] is True,
          "成果：无文件无文字的空结果也成功归档并写空清单，不报错")


def engine_compat_checks(root):
    """兼容：真实 12-17 看板副本在临时目录加载——旧字段不读坏、可补归档、可列成果。"""
    real = REPO / ".task-center" / "employees" / "board.json"
    with tempfile.TemporaryDirectory(dir=root) as tmp:
        dest = Path(tmp) / "root"
        room = dest / ".task-center" / "employees"
        if real.is_file():
            shutil.copytree(real.parent, room,
                            ignore=shutil.ignore_patterns("__pycache__", "inbox"))
            source = "真实 12-17 看板副本"
        else:
            dest.mkdir()
            staff.create("legacy", dest)
            legacy = dict(project_id="legacy", people={"oldlead": "旧主 AI", "oldauthor": "旧作者"},
                          lead="oldlead", events=[], paused=False,
                          tickets=[
                              dict(id="a" * 32, actor="oldauthor", kind="work", text="旧文本成果",
                                   status="accepted", at="2026-12-17T10:00:00+08:00",
                                   updated="2026-12-17T10:00:00+08:00", reply="旧文本结论", task=""),
                              dict(id="b" * 32, actor="oldlead", kind="review", parent="a" * 32,
                                   text="旧文本成果", status="done", verdict="pass",
                                   at="2026-12-17T10:01:00+08:00",
                                   updated="2026-12-17T10:01:00+08:00", reply="通过", task="")],
                          desks={}, probes={})
            rt.write(room / "board.json", legacy)
            source = "等价旧结构兜底"
        b = rt.read(room / "board.json")
        b["root"] = str(dest)
        state = dest / "state.json"
        rt.write(state, b)
        calls = []

        def api(kind, body):
            calls.append((kind, body))
            return {"ok": True}

        staff.sync(state, rt.read(state), api)
        after = rt.read(state)
        accepted = [t for t in after["tickets"]
                    if t.get("kind") == "work" and t.get("status") == "accepted"]
        check(bool(accepted) and all(t.get("release") for t in accepted),
              "兼容：%s（%d 条 accepted work）经 sync 后全部补归档 release，旧看板可读"
              % (source, len(accepted)))
        listed = staff.results(after)
        check(len(listed) == len(accepted)
              and all(r["id"] and r["name"] == r["release"] and isinstance(r["files"], list)
                      and r["accepted_at"] and r["delivery"] in ("files", "text", "branch", "none")
                      for r in listed),
              "兼容：旧看板可列出 results（release/author/accepted_at/files/delivery 齐全，不读坏）")
        check(any(r["delivery"] == "text" and (room / "results" / r["name"] / "delivery.md").is_file()
                  and (room / "results" / (r["name"] + ".json")).is_file() for r in listed),
              "兼容：旧文本交付补归档出 results/<名称>/delivery.md 与清单")
        reviews = [t for t in after["tickets"]
                   if t.get("kind") == "review" and t.get("status") == "done"]
        ctx = joiner.employee_context(room, after, reviews[-1])
        check(ctx.get("work", {}).get("id") == reviews[-1].get("parent")
              and isinstance(ctx.get("capabilities"), dict)
              and len(ctx["capabilities"]) == len(after["people"]),
              "兼容：旧 review 待办仍能构造复核上下文（新增 work/capabilities 字段不崩）")


# ---------------------------------------------------------------- A 段：记忆上下文（T2）
import memory_ctx  # noqa: E402


def engine_package_checks(root):
    """A 段补充：最终交付包 —— 由主 AI（或发起人）把全部已验收成果整理进一个文件夹 + zip。"""
    import zipfile
    import office
    base = root / "package"
    base.mkdir()
    b = staff.create("pkg", base)
    room = staff.room(b)
    staff.employee(b, {"action": "join", "actor": "lead", "text": "主 AI"})
    staff.employee(b, {"action": "join", "actor": "bob", "text": "执行"})
    staff.employee(b, {"action": "join", "actor": "carol", "text": "复核"})

    def reply(**kw):
        t = b["tickets"][-1]
        staff.employee(b, dict(actor=t["actor"], id=t["id"], text="已核对", **kw))

    # 一项通过验收的文件成果
    staff.manager(b, "plan", {"text": "写报告", "managed": True})
    reply(assignments={"bob": {"job": "写最终报告", "criteria": ["有文件", "有结论"],
                               "deliverable": "files", "reviewer": "carol"}})
    work = b["tickets"][-1]
    office.prepare(room, b)
    joiner.deliver(room, "draft", {"report.md": "结论：一切正常\n"},
                   destination=office.job_path(room, b, work))
    reply()
    reply(verdict="pass", proof=["文件存在", "有结论"])

    # 一项未通过（受阻）的工单——必须如实列进交付包，而不是悄悄丢掉
    staff.manager(b, "plan", {"text": "另一项", "managed": True})
    reply(assignments={"bob": {"job": "查资料", "criteria": ["有引用"],
                               "deliverable": "files", "reviewer": "carol"}})
    t2 = b["tickets"][-1]
    staff.employee(b, {"actor": "bob", "id": t2["id"], "action": "blocked", "text": "缺资料"})

    st = staff.package_state(b)
    check(st["ready"] is False and not (room / "deliverables").exists()
          and "整理" in st["note"],
          "交付包：未整理时 package_state 如实说没有，且不创建目录")

    check(raises(lambda: staff.employee(b, {"action": "assemble", "actor": "bob", "text": "x"}),
                 "仅主 AI 可以整理交付包"),
          "交付包：只有主 AI 能整理（其他成员各写一份会被拒）")

    staff.employee(b, {"action": "assemble", "actor": "lead", "text": "本轮收口"})
    st = staff.package_state(b)
    d = room / "deliverables"
    readme = (d / "README.md").read_text(encoding="utf-8")
    manifest = json.loads((d / "manifest.json").read_text(encoding="utf-8"))
    check(st["ready"] is True and st["count"] == 1 and st["results"] == 1
          and st["stale"] is False and st["generated_by"] == "lead"
          and st["zip"] == "deliverables.zip",
          "交付包：整理后有一个 deliverables/ 文件夹、zip 与可读摘要")
    f0 = manifest["results"][0]["files"][0]
    check(f0["path"].startswith("files/") and (d / f0["path"]).read_text(encoding="utf-8") == "结论：一切正常\n"
          and f0["ok"] is True and f0["sha256"],
          "交付包：已验收文件按作者/工单放进 files/，内容原样且带 sha256")
    check((room / "deliverables.zip").is_file()
          and "deliverables/README.md" in zipfile.ZipFile(room / "deliverables.zip").namelist()
          and any(n.endswith("report.md") for n in zipfile.ZipFile(room / "deliverables.zip").namelist()),
          "交付包：zip 含 README、manifest 与成果文件，可直接发压缩包")
    check("写最终报告" in readme and "缺资料" in readme and "本轮收口" in readme
          and manifest["unfinished"] and manifest["unfinished"][0]["status"] == "blocked",
          "交付包：README 列出分工、未完成项（如实列出 blocked）与整理说明")

    # 新验收一项 → 包标记过期；重新整理（发起人触发）→ 包含 2 项、不重复累计
    staff.manager(b, "plan", {"text": "第三项", "managed": True})
    reply(assignments={"bob": {"job": "补一份说明", "criteria": ["有说明"],
                               "deliverable": "files", "reviewer": "carol"}})
    w3 = b["tickets"][-1]
    office.prepare(room, b)
    joiner.deliver(room, "draft", {"note.md": "补充说明\n"}, destination=office.job_path(room, b, w3))
    reply()
    reply(verdict="pass", proof=["有说明"])
    st = staff.package_state(b)
    check(st["ready"] is True and st["stale"] is True and "新" in st["note"],
          "交付包：出现新成果后标记为过期，并提示重新整理")
    staff.manager(b, "assemble", {"text": "重新整理"})
    st = staff.package_state(b)
    check(st["ready"] is True and st["stale"] is False and st["results"] == 2
          and st["count"] == 2 and st["generated_by"] == "项目发起人",
          "交付包：发起人也能触发重新整理，包内为最新的 2 项且不重复累计")


def memory_ctx_checks():
    """A 段：员工值守的项目记忆上下文。

    用临时 http.server 当假 Rust 服务，只测 memory_ctx.gather 的检索、
    降级与交付物扫描；不需要真服务、不起前门。
    """
    import threading

    entries = [
        {"task_id": "t1", "at": "2026-12-16T12:1%d:00" % i, "actor": "项目团队",
         "summary": "日志%d" % (7 - i)} for i in range(7)
    ] + [{"task_id": "t9", "at": "2026-12-16T12:00:30", "actor": "项目团队",
           "summary": "别家任务"}]
    fake = {"/api/v2/tasks/list": {"tasks": [{"id": "t1", "title": "验收任务",
                                             "goal": "记忆上下文验收目标", "state": "doing"}]},
            "/api/v2/report": {"entries": entries, "gaps": []}}

    class Fake(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def do_GET(self):
            key = self.path.split("?")[0]
            body = json.dumps(fake.get(key, {}), ensure_ascii=False).encode()
            code = 200 if key in fake else 404
            self.send_response(code)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

    server = ThreadingHTTPServer(("127.0.0.1", 0), Fake)
    port = server.server_address[1]
    threading.Thread(target=server.serve_forever, daemon=True).start()
    root = Path(tempfile.mkdtemp(prefix="gm-team-memctx-"))
    data = root / "data"
    data.mkdir()
    (data / "service.json").write_text(json.dumps(
        {"api_url": "http://127.0.0.1:%d" % port}), encoding="utf-8")
    empty = root / "empty"
    empty.mkdir()
    old = os.environ.get("GM_DATA_DIR")
    try:
        os.environ["GM_DATA_DIR"] = str(data)
        room = root / "room"
        out = room / "output"
        out.mkdir(parents=True)
        for name, delay in (("aa11", 0), ("bb22", 0.2), ("cc33", 0.4)):
            d = out / name
            d.mkdir()
            (d / "note.md").write_text(name + " 的交付内容", encoding="utf-8")
            time.sleep(delay)
        # Windows 的 mtime 分辨率不够，0.2 秒的间隔会被抹平；显式错开 3 秒。
        now = time.time()
        for i, name in enumerate(("aa11", "bb22", "cc33")):
            os.utime(out / name, (now + i, now + i))
        cur = "ee44"
        b = {"project_id": "p1"}
        work = {"kind": "work", "task": "t1", "id": cur}

        mem = memory_ctx.gather(b, work, room)
        check(mem.get("task_goal") == "记忆上下文验收目标",
              "记忆：work 工单取到当前任务的 goal")
        check(mem.get("logs") == ["日志7", "日志6", "日志5", "日志4", "日志3"],
              "记忆：logs 只含本任务条目，按时间倒序取最近 5 条")
        check([d["name"] for d in mem.get("recent_deliveries", [])] == ["cc33", "bb22", "aa11"],
              "记忆：recent_deliveries 按 mtime 取最近 3 个交付目录，排除当前工单")
        check(mem["recent_deliveries"][0].get("snippet") == "cc33 的交付内容",
              "记忆：交付摘要取首个文件前 200 字")

        check(memory_ctx.gather(b, {"kind": "mention", "task": "t1", "id": cur}, room) == {},
              "记忆：work/review 之外的 kind 不检索，返回空")
        check(memory_ctx.gather(b, {"kind": "work", "task": "", "id": cur}, room) == {},
              "记忆：没挂任务的工单不检索，返回空")

        os.environ["GM_DATA_DIR"] = str(empty)
        check(memory_ctx.gather(b, work, room) == {},
              "记忆：数据目录里没 service.json 时静默降级为空")
        os.environ["GM_DATA_DIR"] = str(data)
        (data / "service.json").write_text(
            json.dumps({"api_url": "http://127.0.0.1:1"}), encoding="utf-8")
        clean_room = root / "cleanroom" / "output"
        clean_room.mkdir(parents=True)
        check(memory_ctx.gather(b, work, clean_room) == {},
              "记忆：服务连不上时静默降级为空")
        (data / "service.json").write_text(
            json.dumps({"api_url": "http://127.0.0.1:%d" % port}), encoding="utf-8")
    finally:
        if old is None:
            os.environ.pop("GM_DATA_DIR", None)
        else:
            os.environ["GM_DATA_DIR"] = old
        server.shutdown()
        shutil.rmtree(root, ignore_errors=True)


# ---------------------------------------------------------------- C 段：worktree 工具
WORKTREE_DROP_ENV = {
    "GIT_DIR", "GIT_WORK_TREE", "GIT_INDEX_FILE", "GIT_COMMON_DIR",
    "GIT_OBJECT_DIRECTORY", "GIT_ALTERNATE_OBJECT_DIRECTORIES",
    "GIT_NAMESPACE", "GIT_PREFIX", "GIT_CEILING_DIRECTORIES",
    "GIT_SSH_COMMAND", "GIT_ASKPASS", "GIT_TERMINAL_PROMPT", "GIT_EXTERNAL_DIFF",
    "GIT_EDITOR", "GIT_PAGER", "GIT_SEQUENCE_EDITOR", "GIT_SSH_VARIANT",
}


def _git_run(cwd, *args):
    """在临时仓库里跑 git；与 worktree.py 一样丢掉可能重定向仓库的 GIT_* 环境。"""
    env = {key: value for key, value in os.environ.items()
           if key.upper() not in WORKTREE_DROP_ENV
           and not key.upper().startswith("GIT_CONFIG_")}
    return subprocess.run(["git", "-C", str(cwd), *args], capture_output=True,
                          text=True, encoding="utf-8", errors="replace", env=env)


def _cleanup_tree(path):
    """删临时目录；Windows 上 git 只读文件/残留句柄失败时放开写权限再试一次。"""
    try:
        shutil.rmtree(path)
    except OSError:
        def retry(func, target, _exc):
            try:
                os.chmod(target, stat.S_IWRITE)
                func(target)
            except OSError:
                pass
        try:
            if sys.version_info >= (3, 12):
                shutil.rmtree(path, onexc=retry)
            else:
                shutil.rmtree(path, onerror=retry)
        except OSError as exc:
            print("清理：worktree 临时目录清理失败：%s（%s）" % (path, exc), flush=True)
            return False
    return not path.exists()


def worktree_checks():
    """C 段：临时 git 仓库验收 worktree.py 的 create/list/status/remove。

    只建临时仓库，不碰本仓库与真实项目；另用一条总 check 调 scripts/verify-worktree.py
    跑完整自测，避免把整套断言复制进本脚本。
    """
    if not shutil.which("git"):
        print("SKIP  未找到 git 命令，跳过 worktree 验收；请安装 Git 后重试", flush=True)
        return
    tmp = Path(tempfile.mkdtemp(prefix="gm-team-worktree-"))
    try:
        repo = tmp / "repo"
        repo.mkdir()
        init = _git_run(repo, "init", "-q")
        _git_run(repo, "config", "user.name", "Team Verifier")
        _git_run(repo, "config", "user.email", "team@example.com")
        _git_run(repo, "config", "commit.gpgsign", "false")
        (repo / "README.md").write_text("# worktree verify\n", encoding="utf-8")
        (repo / "sub").mkdir()
        (repo / "sub" / "keep.txt").write_text("keep", encoding="utf-8")
        # 故意不写 .gitignore：create 应自动让 .task-center 被忽略，主工作区不脏。
        _git_run(repo, "add", "README.md", "sub/keep.txt")
        commit = _git_run(repo, "commit", "-q", "-m", "init")
        prepared = init.returncode == 0 and commit.returncode == 0
        check(prepared, "worktree：临时 git 仓库初始化并提交初始版本")
        if not prepared:
            return
        base_head = _git_run(repo, "rev-parse", "HEAD").stdout.strip()

        plain = tmp / "plain"
        plain.mkdir()
        keep = plain / "keep.txt"
        keep.write_text("keep", encoding="utf-8")
        non_git = raises(lambda: worktree.create(str(plain), "t1", "alice"), "仅支持 git 项目")
        check(non_git and not (plain / ".task-center").exists()
              and keep.read_text(encoding="utf-8") == "keep",
              "worktree：非 git 目录 create 报错「仅支持 git 项目」，不复制或创建目录")

        subdir = repo / "sub"
        sub_rejected = raises(lambda: worktree.create(str(subdir), "t1", "alice"),
                              "git 仓库根目录")
        check(sub_rejected and not (subdir / ".task-center").exists()
              and raises(lambda: worktree.list_worktrees(str(subdir)), "git 仓库根目录"),
              "worktree：--project 指向仓库子目录被拒绝，要求 git 仓库根")

        # GIT_CONFIG_* 注入 hooksPath：worktree.py 必须丢弃这些环境变量，
        # 不能借 post-checkout 等 hook 在创建 worktree 时执行外部命令。
        hooks = tmp / "hooks"
        hooks.mkdir()
        hook_marker = tmp / "hook-ran.txt"
        hook = hooks / "post-checkout"
        hook.write_text("#!/bin/sh\necho hooked > \"" + hook_marker.as_posix() + "\"\n",
                        encoding="utf-8", newline="\n")
        os.chmod(hook, 0o755)
        hook_env = dict(os.environ)
        hook_env.update({"GIT_CONFIG_COUNT": "1", "GIT_CONFIG_KEY_0": "core.hooksPath",
                         "GIT_CONFIG_VALUE_0": str(hooks)})
        control_wt = tmp / "hook-control-wt"
        control = subprocess.run(
            ["git", "-C", str(repo), "worktree", "add", "-b", "test-hook-control",
             "--", str(control_wt), "HEAD"],
            capture_output=True, text=True, encoding="utf-8", errors="replace", env=hook_env)
        control_ran = control.returncode == 0 and hook_marker.exists()
        if control_wt.exists():
            _git_run(repo, "worktree", "remove", "--force", "--", str(control_wt))
        if _git_run(repo, "show-ref", "--verify", "--quiet",
                    "refs/heads/test-hook-control").returncode == 0:
            _git_run(repo, "branch", "-D", "test-hook-control")
        if hook_marker.exists():
            hook_marker.unlink()

        ticket = "ab12cd34ef"
        alias = "alice"
        branch = "staff/ab12cd34-alice"
        wt = repo / ".task-center" / "employees" / "worktrees" / ticket
        config_keys = ("GIT_CONFIG_COUNT", "GIT_CONFIG_KEY_0", "GIT_CONFIG_VALUE_0")
        saved_config = {key: os.environ.get(key) for key in config_keys}
        try:
            for key in config_keys:
                os.environ[key] = hook_env[key]
            created = worktree.create(str(repo), ticket, alias)
        finally:
            for key, value in saved_config.items():
                if value is None:
                    os.environ.pop(key, None)
                else:
                    os.environ[key] = value
        check(control_ran and not hook_marker.exists(),
              "worktree：GIT_CONFIG_* 注入 hooksPath 不触发 hook（裸 git 对照会触发）")
        check(_git_run(repo, "status", "--porcelain").stdout.strip() == ""
              and _git_run(repo, "check-ignore", "-q", ".task-center").returncode == 0,
              "worktree：无 .gitignore 的仓库自动忽略 .task-center，主工作区保持干净")
        check(Path(created["path"]).resolve() == wt.resolve() and wt.is_dir(),
              "worktree：create 路径固定在 .task-center/employees/worktrees/<ticket>")
        check(created["branch"] == branch
              and _git_run(wt, "branch", "--show-current").stdout.strip() == branch
              and _git_run(wt, "rev-parse", "HEAD").stdout.strip() == base_head,
              "worktree：分支为 staff/<待办前8位>-<化名>，基准默认主工作区 HEAD")

        listed = worktree.list_worktrees(str(repo))
        check(isinstance(listed, list) and [item["ticket"] for item in listed] == [ticket]
              and Path(listed[0]["path"]).resolve() == wt.resolve()
              and listed[0]["branch"] == branch and listed[0]["head"] == base_head,
              "worktree：list 只列本项目员工 worktree，条目含路径、分支与 HEAD")

        st = worktree.status(str(repo), ticket)
        check(Path(st["path"]).resolve() == wt.resolve() and st["branch"] == branch
              and st["head"] == base_head and st["dirty"] is False,
              "worktree：status 返回路径、分支、HEAD，干净 worktree 的 dirty=false")

        marker = wt / "marker.txt"
        marker.write_text("do not overwrite", encoding="utf-8")
        duplicate = raises(lambda: worktree.create(str(repo), ticket, alias), "已存在")
        check(duplicate and marker.is_file()
              and marker.read_text(encoding="utf-8") == "do not overwrite",
              "worktree：重复 create 报错且不覆盖已有目录内容")

        blocked = raises(lambda: worktree.remove(str(repo), ticket), "移除 worktree 失败")
        check(blocked and wt.is_dir(),
              "worktree：有未提交文件的 worktree 默认 remove 被拒绝且目录保留")
        removed = worktree.remove(str(repo), ticket, force=True)
        check(removed.get("removed") is True and not wt.exists(),
              "worktree：--force 移除 worktree 成功")
        branch_kept = _git_run(repo, "show-ref", "--verify", "--quiet",
                               "refs/heads/" + branch).returncode == 0
        check(branch_kept, "worktree：remove 后分支仍保留（分支由使用方按需清理）")
        check(worktree.list_worktrees(str(repo)) == [],
              "worktree：remove 后 list 为空，主工作区不在员工 worktree 列表里")

        # 完整自测作为一条总 check 引用，避免把整套断言搬进本脚本。
        script = REPO / "scripts" / "verify-worktree.py"
        try:
            done = subprocess.run([sys.executable, "-X", "utf8", "-B", str(script)],
                                  capture_output=True, text=True, encoding="utf-8",
                                  # This suite launches dozens of separate Git processes on Windows.
                                  errors="replace", timeout=600)
        except (OSError, subprocess.TimeoutExpired) as exc:
            done = None
            detail = "（%s）" % exc
        else:
            detail = ""
        text = ((done.stdout or "") + (done.stderr or "")) if done else ""
        summary = text.strip().splitlines()[-1] if text.strip() else ""
        matched = re.search(r"(\d+)/(\d+) 项通过", summary)
        check(done is not None and done.returncode == 0 and matched is not None
              and matched.group(1) == matched.group(2),
              "worktree：verify-worktree.py 完整自测全过（%s）%s"
              % (summary or "无输出", detail))
    except Exception as exc:  # noqa: BLE001 - 临时仓库异常也要如实记失败并清理
        check(False, "worktree：验收过程异常 %s: %s" % (type(exc).__name__, exc))
    finally:
        check(_cleanup_tree(tmp), "worktree：清理临时仓库目录")


# ---------------------------------------------------------------- B 段：端到端
STUB = r"""
import json, sys
ctx = json.loads(sys.stdin.read().strip().splitlines()[-1])
if ctx.get("channel") == "roundtable":
    # 圆桌通道：员工名不在 context 里（身份由值守进程写进消息本身），
    # stub 用环境变量 GM_STUB_ACTOR 拿自己的化名来排除自己。
    import os as _os
    me = _os.environ.get("GM_STUB_ACTOR", "员工")
    others = [m for m in (ctx.get("panel") or []) if m != me]
    phase = ctx["phase"]
    if phase == "propose":
        msg = {"text": me + " 的独立提案"}
    elif phase == "review":
        msg = {"text": "互评", "feedback": {m: "意见" for m in others}}
    elif phase == "revise":
        msg = {"text": "回应", "replies": {m: "同意" for m in others},
               "nominate": (ctx.get("panel") or [me])[0]}
    elif phase == "draft":
        msg = {"text": "草稿", "files": {"draft.md": "圆桌成果\n"}}
    else:
        assert ctx["events"] and ctx["files"]["draft.md"].strip()=="圆桌成果"
        msg = {"text": "核对通过", "verdict": "pass"}
    print(json.dumps(msg, ensure_ascii=False))
    sys.exit(0)
cur = ctx["current"]
me = cur["actor"]
others = [n for n in ctx["people"] if n != me]
kind, text = cur["kind"], cur["text"]
if kind == "plan":
    if "只讨论" in text:
        msg = {"text": "先听意见", "discuss": True}
    elif "只派" in text:
        target = text.rsplit("只派", 1)[1].strip()
        msg = {"text": "分工如下", "assignments": {target: "完成 新成员链路"}}
    else:
        msg = {"text": "分工如下", "assignments": {n: "完成 " + text for n in others}}
elif kind == "work":
    if "纯文本交付" in text:
        msg = {"text": "文本成果：分析完毕"}
    else:
        msg = {"text": "交付文件", "files": {"result.md": "第 %d 次成果\n" % cur["attempt"]}}
elif kind == "review":
    if "要求返工一次" in text and cur["attempt"] < 2:
        msg = {"text": "先退回一次", "verdict": "change"}
    elif "升级处理" in text:
        msg = {"text": "该给人裁决", "verdict": "escalate"}
    else:
        msg = {"text": "通过", "verdict": "pass"}
elif kind == "opinion":
    msg = {"text": "意见：可行"}
elif kind == "summary":
    msg = {"text": "汇总：无分歧"}
else:
    msg = {"text": "收到：" + text}
print(json.dumps(msg, ensure_ascii=False))
"""


def kill_joins(room, names):
    """只结束命令行同时带临时房间与测试化名的 join.py。

    覆盖 /staff/hire 拉起、直接由验收启动以及已被移出/离职的测试值守。
    按进程名全杀会误伤用户自己的 python，所以用「join.py + 临时房间 + 化名」
    三重锁定；枚举或结束失败只打印，不能阻塞验收退出（房间删掉后它们也会
    因读不到 board 自行退出）。
    """
    if not room or not names:
        return
    script = ("Get-CimInstance Win32_Process -Filter \"Name='python.exe'\" | "
              "ForEach-Object { \"$($_.ProcessId)`t$($_.CommandLine)\" }")
    try:
        out = subprocess.run(["powershell", "-NoProfile", "-NonInteractive", "-Command", script],
                             capture_output=True, timeout=30)
        lines = out.stdout.replace(b"\x00", b"").decode("utf-8", "replace").splitlines()
    except Exception as exc:  # noqa: BLE001 - 清理失败不能挡住验收结论
        print("清理：无法枚举值守进程（不阻塞退出）：" + repr(exc), flush=True)
        return
    killed = []
    for line in lines:
        if "\t" not in line:
            continue
        head, cmd = line.split("\t", 1)
        try:
            pid = int(head.strip())
        except ValueError:
            continue
        if pid == os.getpid() or "join.py" not in cmd:
            continue
        if str(room) not in cmd or not any(name in cmd for name in names):
            continue
        result = subprocess.run(["taskkill", "/PID", str(pid), "/F"], capture_output=True)
        print("清理：结束测试值守进程 pid=%s（taskkill=%s）" % (pid, result.returncode),
              flush=True)
        killed.append(pid)
    if killed:
        time.sleep(1)
    else:
        print("清理：没有发现仍在运行的测试值守进程（可能已自行退出）", flush=True)


class Front:
    """Python 前门（server.py）+ Rust 任务服务的组合，负责 /staff/* 与 /roundtable/*。"""

    def __init__(self, data_dir, team_dir=TEAM, *, team_only=False):
        data_dir.mkdir(parents=True, exist_ok=True)
        self.rust = None if team_only else self.start_backend(data_dir)
        self.port = free_port()
        args = [sys.executable, "-B", str(team_dir / "server.py"), "--data-dir", str(data_dir),
                "--port", str(self.port), "--no-browser"]
        if team_only:
            args.append("--team-only")
        self.proc = subprocess.Popen(args, stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
        self.base = self.proc.stdout.readline().decode("utf-8", "replace").strip()
        try:
            if not self.base.startswith("http://127.0.0.1:"):
                raise RuntimeError("Python 前门没起来：" + self.base)
            self.call("/staff/state", {"project_id": "personal" if team_only else "none"})
        except Exception:
            self.stop()
            raise

    @staticmethod
    def start_backend(data_dir):
        rust = subprocess.Popen([str(SERVICE), "--data-dir", str(data_dir), "--port", "0"],
                                stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        for _ in range(100):
            time.sleep(0.1)
            info = data_dir / "service.json"
            if info.is_file():
                try:
                    url = rt.read(info)["api_url"]
                    urllib.request.urlopen(url + "/api/service", timeout=1)
                    break
                except Exception:
                    pass
        else:
            rust.terminate()
            raise RuntimeError("Rust 服务没起来")
        return rust

    def call(self, path, body=None):
        data = json.dumps(body or {}, ensure_ascii=False).encode()
        req = urllib.request.Request(self.base + path, data=data, method="POST",
                                     headers={"Content-Type": "application/json",
                                              "Origin": self.base[:-1]})
        try:
            with urllib.request.urlopen(req, timeout=30) as r:
                return json.loads(r.read().decode("utf-8"))
        except urllib.error.HTTPError as e:
            return json.loads(e.read().decode("utf-8", "replace"))

    def stop(self):
        self.proc.terminate()
        if self.rust:
            self.rust.terminate()
        for p in filter(None, (self.proc, self.rust)):
            try:
                p.wait(timeout=5)
            except subprocess.TimeoutExpired:
                p.kill()


def e2e_checks():
    root = Path(tempfile.mkdtemp(prefix="gm-team-e2e-"))
    stub = root / "stub.py"
    stub.write_text(STUB, encoding="utf-8")
    folder = root / "proj"
    folder.mkdir()
    (folder / "README.md").write_text("# demo\n", encoding="utf-8")
    front = None
    runners = []
    room = None
    hired_names = []
    # /staff/hire 的假工具只能从服务端进程的环境里读到；Front 启动前注入。
    saved_env = {k: os.environ.get(k) for k in ("GM_STAFF_TOOLS", "GM_STAFF_NO_WINDOW","PYTHONIOENCODING")}
    os.environ["PYTHONIOENCODING"]="utf-8"
    os.environ["GM_STAFF_TOOLS"] = json.dumps([{
        "id": "stub", "label": "验收桩", "hint": "验收注入的假工具",
        "path": sys.executable, "argv": [sys.executable, "-B", str(stub)],
    }], ensure_ascii=False)
    os.environ["GM_STAFF_NO_WINDOW"] = "1"
    try:
        # 模拟协议升级只改临时副本，避免在线项目同步到测试用的协议。
        sandbox_team=root/"scripts"/"team"
        shutil.copytree(TEAM,sandbox_team,ignore=shutil.ignore_patterns("__pycache__"))
        front = Front(root / "data",sandbox_team)
        made = front.call("/api/v2/projects/import", {"path": str(folder)})
        pid = made["project_id"]
        task = front.call("/api/v2/tasks", {"project_id": pid, "title": "员工验收任务",
                                            "goal": "验证 AI 员工全链路", "stage": "验证",
                                            "state": "doing", "next_step": "值守"})
        tid = task["id"]

        st = front.call("/staff/create", {"project_id": pid})
        room = folder / ".task-center" / "employees"
        check(st["entry"].lower() == str(room / "SKILL.md").lower() and (room / "SKILL.md").is_file()
              and (room / "board.json").is_file(), "团队：员工房间落在项目文件夹里，协议与看板就位")

        def staff_state():
            return front.call("/staff/state", {"project_id": pid})

        def run(name, extra_env=None):
            # 每个值守进程要带自己的化名：stub 用它从 panel 里排除自己
            # （review/revise 的 feedback/replies 不能写给本人）。
            # 验收会反复跑派工/讨论/圆桌，远超手动命令默认的 12 次上限，
            # 因此与一键入职一致传 --limit 0（不限次数），避免值守中途因
            # 「已达调用上限」退出而让后续移出验证误以为是进程不退出。
            env = dict(os.environ)
            env["GM_STUB_ACTOR"] = name
            if extra_env:
                env.update(extra_env)
            proc = subprocess.Popen(
                [sys.executable, "-B", str(TEAM / "join.py"), "--employee", "--name", name,
                 "--limit", "0", str(room), "--", sys.executable, "-B", str(stub)],
                stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True,
                encoding="utf-8", errors="replace", env=env)
            runners.append(proc)
            return proc

        def spawn_logged(name, command, log_name):
            """起一个不占 stdout 管道的测试值守，输出落到房间 logs/ 便于断言。"""
            env = dict(os.environ)
            env["GM_STUB_ACTOR"] = name
            log_path = room / "logs" / log_name
            log_path.parent.mkdir(parents=True, exist_ok=True)
            with open(log_path, "wb") as stream:
                proc = subprocess.Popen(
                    [sys.executable, "-B", str(TEAM / "join.py"), "--employee", "--name", name,
                     "--limit", "0", str(room), "--", *command],
                    stdout=stream, stderr=subprocess.STDOUT, env=env)
            return proc, log_path

        runner_a = run("staffA")
        wait(lambda: "staffA" in staff_state().get("people", {}), 30, "staffA 入职")
        runner_b = run("staffB")
        state = wait(lambda: staff_state() if len(staff_state().get("people", {})) >= 2 else None,
                     30, "staffB 入职")
        check(state["lead"] == "staffA", "值守：先入职的员工默认担任主 AI")
        state = wait(lambda: staff_state() if len(staff_state().get("presence", {})) >= 2 else None,
                     30, "两位成员的心跳")
        check(len(state["presence"]) == 2 and all(v < 60 for v in state["presence"].values()),
              "值守：两位成员都交了心跳")

        front.call("/staff/plan", {"project_id": pid, "task": tid, "text": "做甲功能，要求返工一次"})
        work = wait(lambda: next((t for t in staff_state()["tickets"]
                                  if t["kind"] == "work" and t["status"] == "accepted"
                                  and t["attempt"] == 2), None), 120, "返工后验收通过")
        check(True, "派工：真实值守跑完 派工→执行→退回→返工→验收通过")
        out = room / "output" / work["id"]
        check((out / "result.md").is_file() and "第 2 次成果" in (out / "result.md").read_text("utf-8"),
              "派工：终端交付的文件按待办编号落进 output/")
        state = staff_state()
        done = next(t for t in state["tickets"] if t["id"] == work["id"])
        result = next((r for r in state.get("results", []) if r["id"] == work["id"]), None)
        manifest = room / "results" / (done["release"] + ".json") if done.get("release") else None
        raw = (out / "result.md").read_bytes()
        check(isinstance(state.get("results"), list) and result is not None
              and result["release"] == done["release"]
              and result["ticket"] == work["id"] and result["actor"] == work["actor"]
              and result["path"] == "results/" + done["release"]
              and result["delivery"] == "files"
              and result["files"][0]["name"] == "result.md"
              and result["files"][0]["sha256"] == hashlib.sha256(raw).hexdigest()
              and result["files"][0]["bytes"] == len(raw)
              and manifest is not None and manifest.is_file(),
              "成果：真实值守交付验收后落 results/<名称>/ 与清单，/staff/state 顶层 results 可读")
        dl = front.call("/staff/download", {"project_id": pid, "id": work["id"], "name": "result.md"})
        check(dl.get("text", "").startswith("第 2 次成果"),
              "成果：/staff/download 从正式成果快照稳定读取文件")

        # 最终交付包：一个文件夹收齐全部已验收成果 + zip + 可直接发人的链接（完整走真实前门）
        assembled = front.call("/staff/assemble", {"project_id": pid, "text": "e2e 收口"})
        pkg = assembled.get("package") or {}
        check(pkg.get("ready") is True and pkg.get("results") == 1 and pkg.get("stale") is False
              and pkg.get("zip") == "deliverables.zip" and pkg.get("generated_by") == "项目发起人",
              "交付包：/staff/assemble 把已验收成果整理进一个文件夹并生成 zip")
        pkg_dir = room / "deliverables"
        check((pkg_dir / "README.md").is_file() and (pkg_dir / "manifest.json").is_file()
              and any((pkg_dir / "files").rglob("result.md")),
              "交付包：磁盘上有 deliverables/README.md、manifest.json 与 files/ 成果")
        dlp = front.call("/staff/package", {"project_id": pid})
        import base64 as _b64
        import io
        import zipfile as _zip
        zip_bytes = _b64.b64decode(dlp.get("b64", ""))
        names = _zip.ZipFile(io.BytesIO(zip_bytes)).namelist()
        check(dlp.get("name") == "deliverables.zip" and "deliverables/README.md" in names
              and "deliverables/manifest.json" in names
              and any(n.startswith("deliverables/files/") for n in names),
              "交付包：/staff/package 返回可下载 zip（含 README、清单与成果文件）")
        host = front.base.split("//", 1)[1].rstrip("/")
        req = urllib.request.Request(front.base.rstrip("/") + f"/staff/package?project_id={pid}",
                                     headers={"Host": host})
        with urllib.request.urlopen(req, timeout=20) as resp:
            got = resp.read()
            ctype = resp.headers.get("Content-Type", "")
        check(ctype.startswith("application/zip") and got[:2] == b"PK" and len(got) == len(zip_bytes),
              "交付包：GET /staff/package?project_id= 是可直接发给人的压缩包链接")
        state = staff_state()
        env = state.get("browserEnv")
        check(isinstance(env, dict) and {"ok", "playwright", "chrome", "reason"} <= set(env)
              and state.get("browserChecks") == env["ok"] and state.get("serverStale") is False,
              "浏览器验收：state 报告本机可用性与是否需要重启（当前代码不旧）")
        restart = front.call("/staff/restartServer", {"project_id": pid})
        check("最新代码" in str(restart.get("error", "")),
              "旧代码重启：代码没变时拒绝无意义重启")
        review_done = next((t for t in state["tickets"] if t["kind"] == "review"
                            and t["parent"] == work["id"]), None)
        check(review_done is not None and review_done["author"] == work["actor"]
              and review_done["artifacts"].get("result.md", {}).get("sha256")
              == hashlib.sha256(raw).hexdigest()
              and review_done["delivery"] == "交付文件",
              "复核：真实验收单带作者、交付说明与文件清单快照")
        entry = next((e for e in front.call("/api/v2/report", {})["entries"]
                      if "子任务验收通过" in e.get("summary", "")), None)
        check(entry is not None and entry["task_id"] == tid, "回写：验收通过写进了任务日志")

        front.call("/staff/mention", {"project_id": pid, "text": "@staffB 请确认现状"})
        wait(lambda: any(t["kind"] == "mention" and t["status"] == "done" and "收到" in t["reply"]
                         for t in staff_state()["tickets"]), 60, "提及回复")
        check(True, "提及：被 @ 的员工真实回了话")

        front.call("/staff/meeting", {"project_id": pid, "text": "评审甲功能"})
        wait(lambda: any(t["kind"] == "summary" and t["status"] == "done"
                         for t in staff_state()["tickets"]), 90, "意见汇总")
        check(True, "讨论：主 AI 开讨论、收意见、出汇总全程自动完成")

        front.call("/staff/lead", {"project_id": pid, "actor": "staffB"})
        check(staff_state()["lead"] == "staffB", "值守：主 AI 可以改派")
        front.call("/staff/plan", {"project_id": pid, "task": tid, "text": "做乙功能，一次通过"})
        wait(lambda: next((t for t in staff_state()["tickets"] if t["kind"] == "work"
                           and t["actor"] == "staffA" and t["status"] == "accepted"), None),
             120, "新主 AI 派工验收")
        check(True, "派工：新主 AI 派工、旧主 AI 执行、验收通过的链路成立")

        front.call("/staff/plan", {"project_id": pid, "text": "做戊功能，纯文本交付，一次通过"})
        text_work = wait(lambda: next((t for t in staff_state()["tickets"] if t["kind"] == "work"
                                       and t["status"] == "accepted"
                                       and "纯文本交付" in t["text"]), None), 120, "纯文本工作")
        check(not (room / "output" / text_work["id"]).exists(),
              "派工：只交文本不交文件的活也能走完验收")
        state = staff_state()
        text_row = next(t for t in state["tickets"] if t["id"] == text_work["id"])
        text_result = next((r for r in state.get("results", []) if r["id"] == text_work["id"]), None)
        check(text_result is not None and text_result["release"] == text_row.get("release")
              and text_result["delivery"] == "text"
              and text_result["files"] and text_result["files"][0]["name"] == "delivery.md"
              and (room / "results" / text_row["release"] / "delivery.md").is_file()
              and "文本成果" in (room / "results" / text_row["release"] / "delivery.md").read_text("utf8")
              and not (room / "output" / text_work["id"]).exists(),
              "成果：纯文本交付不改 output，验收后自动落 results/<名称>/delivery.md 并进 state.results")
        dl = front.call("/staff/download", {"project_id": pid, "id": text_work["id"],
                                            "name": "delivery.md"})
        check("文本成果" in dl.get("text", ""),
              "成果：纯文本交付也可通过 /staff/download 稳定读取")
        invalid = front.call("/staff/folder", {"project_id": pid, "release": "../outside"})
        check(invalid.get("error") == "成果目录无效",
              "成果：/staff/folder 的 release 非法时明确报错，不越界打开目录")
        missing = front.call("/staff/folder", {"project_id": pid,
                                               "release": "2026-12-17-nobody-" + "0" * 32})
        check(missing.get("error") == "该成果没有可打开的文件目录",
              "成果：/staff/folder 指向空/不存在的成果时明确报错，不静默建目录")

        front.call("/staff/plan", {"project_id": pid, "text": "做丙功能，升级处理"})
        work = wait(lambda: next((t for t in staff_state()["tickets"] if t["kind"] == "work"
                                  and t["status"] == "decision"), None), 120, "升级转人工")
        check(bool(work.get("reason")), "升级：主 AI 判争议后任务转人工裁决")
        front.call("/staff/resolve", {"project_id": pid, "id": work["id"], "accept": True,
                                      "text": "人工采纳样例"})
        work = next(t for t in staff_state()["tickets"] if t["id"] == work["id"])
        check(work["status"] == "accepted" and work.get("decision") == "人工采纳样例",
              "裁决：发起人可以采纳或终止，理由留档")
        state = staff_state()
        resolved = next(t for t in state["tickets"] if t["id"] == work["id"])
        check(bool(resolved.get("release"))
              and any(r["id"] == work["id"] for r in state["results"]),
              "成果：人工裁决采纳同样归档正式成果并进 results")

        front.call("/staff/toggle", {"project_id": pid})
        check(staff_state()["paused"] is True, "值守：发起人可以暂停整个团队")
        front.call("/staff/plan", {"project_id": pid, "text": "做丁功能，随后终止"})
        plan = next(t for t in staff_state()["tickets"]
                    if t["kind"] == "plan" and t["text"] == "做丁功能，随后终止")
        front.call("/staff/cancel", {"project_id": pid, "id": plan["id"]})
        front.call("/staff/toggle", {"project_id": pid})
        state = staff_state()
        check(next(t for t in state["tickets"] if t["id"] == plan["id"])["status"] == "stopped"
              and state["paused"] is False and set(state["people"]) == {"staffA", "staffB"},
              "终止：暂停挡住处理，整组待办停止后恢复值守，成员没有重复登记")

        check(front.call("/staff/plan", {"project_id": pid, "task": "别人家的任务",
                                         "text": "越权"}).get("error") == "任务不属于该项目",
              "边界：挂到别的项目的任务被拒绝")
        check(front.call("/staff/mention", {"project_id": pid,
                                            "text": "@staffA @staffC 谁在"}).get("error")
              == "请用 @员工名 加空格指定已加入的员工", "边界：@不到的员工整条被拒")

        # ---- SSE：状态变化推帧，不变不推
        sse = urllib.request.urlopen(front.base + "/staff/events?project_id=" + pid, timeout=20)
        first_line = sse.readline().decode("utf-8").strip()
        check(first_line.startswith("data: {") and '"key"' in first_line,
              "SSE：连接建立后先发当前状态指纹帧")
        first_key = json.loads(first_line[5:])["key"]
        front.call("/staff/mention", {"project_id": pid, "text": "@staffA SSE 探活"})
        got = None
        for _ in range(10):
            line = sse.readline().decode("utf-8").strip()
            if not line:
                continue
            if line.startswith("data:"):
                got = json.loads(line[5:])["key"]
                break
        check(got is not None and got != first_key,
              "SSE：看板状态变化后 10 秒内推新指纹帧，且指纹确实变了")
        sse.close()

        # ---- 协作最小链路：start → propose → begin → stop
        front.call("/roundtable/start", {"project_id": pid, "seats": 2,
                                         "goal": "端到端最小协作", "criteria": "能停下来就算"})
        wait(lambda: front.call("/roundtable/state", {"project_id": pid}).get("phase") == "propose",
             30, "协作开始")
        rid = next(p.name for p in (folder / ".task-center" / "rounds").iterdir() if p.is_dir())
        inbox = folder / ".task-center" / "rounds" / rid / "inbox"
        for actor in ("甲一", "乙二"):
            rt.write(inbox / (actor + "-p1.json"), {"actor": actor, "phase": "propose", "round": 1,
                                                    "text": actor + " 的独立提案"})
        # 值守中的员工（staffA/staffB）空闲时会自动加入进行中的圆桌（T1），
        # 所以 members 可能多于手工注入的两人。断言只看甲一/乙二是否都登记，
        # 不限定总数，避免与自动参与的员工互相干扰。
        wait(lambda: {"甲一", "乙二"} <= set(front.call("/roundtable/state", {"project_id": pid})["members"]),
             60, "提案登记")
        front.call("/roundtable/begin", {"project_id": pid, "id": rid})
        check(wait(lambda: front.call("/roundtable/state", {"project_id": pid}).get("phase"),
                   60, "互评阶段") == "review", "协作：两份提案收齐后进入互评")

        # 协议同步：改源 SKILL.md（与 server 共享同一份文件），watch 循环应把
        # 房间里的快照刷新并留痕。测完立即还原源文件，不影响后续断言与生产。
        src_skill = sandbox_team / "SKILL.md"
        original_skill = src_skill.read_bytes()
        room_skill = folder / ".task-center" / "rounds" / rid / "SKILL.md"
        try:
            check(room_skill.read_bytes() == original_skill,
                  "协议同步：进入互评后房间里的仍是启动时的协议快照")
            src_skill.write_bytes(b"\xe4\xb8\xb4\xe6\x97\xb6\xe5\x8d\x8f\xe8\xae\xae v2\n")
            wait(lambda: room_skill.read_bytes() == b"\xe4\xb8\xb4\xe6\x97\xb6\xe5\x8d\x8f\xe8\xae\xae v2\n",
                 30, "圆桌房间协议刷新")
            state = front.call("/roundtable/state", {"project_id": pid})
            check(any(e.get("phase") == "note" and "协议更新" in e.get("text", "")
                      and e["actor"] == "项目发起人" for e in state["events"]),
                  "协议同步：刷新在看板动态里留「协议更新」note 事件")
            check(any(e.get("phase") == "note" and "协议更新" in e.get("text", "")
                      and all(k in e for k in ("actor", "phase", "round", "at"))
                      for e in state["events"]),
                  "协议同步：note 事件结构与其余动态一致（actor/phase/round/at）")
        finally:
            src_skill.write_bytes(original_skill)
        front.call("/roundtable/stop", {"project_id": pid, "id": rid})
        check(front.call("/roundtable/state", {"project_id": pid})["phase"] == "stopped",
              "协作：发起人可以直接终止")

        # ---- 圆桌×员工：值守中的员工空闲时自动参与协作，全程无需手工推进
        front.call("/roundtable/start", {"project_id": pid, "seats": 2,
                                         "goal": "员工自动参与的圆桌", "criteria": "到 ready 就算"})
        wait(lambda: front.call("/roundtable/state", {"project_id": pid}).get("phase") == "propose",
             30, "员工圆桌开始")
        state = wait(lambda: front.call("/roundtable/state", {"project_id": pid})
                     if set(front.call("/roundtable/state", {"project_id": pid})["members"])
                     >= {"staffA", "staffB"} else None, 90, "两位值守员工自动提交提案")
        check({"staffA", "staffB"} <= set(state["members"]),
              "圆桌×员工：空闲值守员工自动登记为协作成员，化名沿用员工名")
        state = wait(lambda: front.call("/roundtable/state", {"project_id": pid})
                     if front.call("/roundtable/state", {"project_id": pid})["phase"] == "ready"
                     else None, 180, "员工协作跑到 ready")
        check(state["phase"] == "ready",
              "圆桌×员工：propose→互评→修订→草稿→复核全程由值守进程自动完成")
        rt_ready = next(p for p in (folder / ".task-center" / "rounds").iterdir()
                        if p.is_dir() and (p / "board.json").is_file()
                        and rt.read(p / "board.json").get("phase") == "ready")
        check((rt_ready / "output" / "1" / "draft.md").is_file()
              and "圆桌成果" in (rt_ready / "output" / "1" / "draft.md").read_text("utf-8"),
              "圆桌×员工：writer 员工的交付文件落在协作 output/ 里")
        front.call("/staff/mention", {"project_id": pid, "text": "@staffA 协作结束后确认"})
        wait(lambda: any(t["kind"] == "mention" and t["status"] == "done" and "确认" in (t.get("reply") or "")
                         for t in staff_state()["tickets"]), 60, "协作后工单回复")
        check(True, "圆桌×员工：参与协作不阻塞员工自己的工单")

        # ---- 一键入职：server 按 GM_STAFF_TOOLS 真拉起 join.py，跑一条新员工链路
        before_people = set(staff_state()["people"])
        check(any(t["id"] == "stub" and t["available"] for t in staff_state()["tools"]),
              "入职：/staff/state 的 tools 含注入的 stub 且 available")
        first = front.call("/staff/hire", {"project_id": pid, "tool": "stub"})
        name1 = (first.get("hired") or {}).get("name")
        check(isinstance(name1, str) and name1.startswith("stub-")
              and name1 not in before_people
              and (first.get("hired") or {}).get("label") == "验收桩",
              "入职：/staff/hire 返回自动生成的化名和工具名，不与已有成员撞名")
        hired_names.append(name1)
        wait(lambda: name1 in staff_state()["people"], 60, "hire 第一位入职")
        check("验收桩" in staff_state()["people"][name1],
              "入职：新成员由 server 拉起的 join.py 自己登记，role 记着值守工具")
        second = front.call("/staff/hire", {"project_id": pid, "tool": "stub"})
        name2 = (second.get("hired") or {}).get("name")
        check(isinstance(name2, str) and name2 != name1,
              "入职：第二次 hire 生成不同的化名")
        hired_names.append(name2)
        wait(lambda: {name1, name2} <= set(staff_state()["people"]), 60, "两位 hire 成员登记")
        wait(lambda: {name1, name2} <= set(staff_state()["presence"]), 60, "hire 成员心跳")
        beats = staff_state()["presence"]
        check(beats[name1] < 60 and beats[name2] < 60,
              "入职：hire 起的常驻进程写 presence，两位新成员都在线")
        ghost = front.call("/staff/hire", {"project_id": pid, "tool": "ghost"})
        check(ghost.get("error") == "未知工具"
              and {name1, name2} <= set(staff_state()["people"]),
              "入职：/staff/hire 未知工具直接报错，不会登记或拉起进程")
        check(any(e["text"].startswith("启动值守 · 验收桩 · ")
                  for e in staff_state()["events"]),
              "入职：看板记录启动值守事件，工具与化名对得上")
        front.call("/staff/lead", {"project_id": pid, "actor": name1})
        check(staff_state()["lead"] == name1, "入职：hire 成员可以被指定为主 AI")
        front.call("/staff/plan", {"project_id": pid, "text": "新成员链路：只派 " + name2})
        work = wait(lambda: next((t for t in staff_state()["tickets"] if t["kind"] == "work"
                                  and t["actor"] == name2 and t["status"] == "accepted"), None),
                    180, "hire 成员链路验收通过")
        check(work["actor"] == name2 and work["status"] == "accepted",
              "入职：hire 成员真实执行 work 待办并验收 accepted")

        # ---- 成果回流：memory/inject 幂等与越权边界
        inj = front.call("/api/v2/memory/inject", {"project_id": pid, "task_id": tid,
                                                   "title": "回流测试", "summary": "幂等校验",
                                                   "event_id": "mem-verify-1"})
        check(inj.get("injected") is True, "回流：首次注入成功写进记忆库")
        inj2 = front.call("/api/v2/memory/inject", {"project_id": pid, "task_id": tid,
                                                    "title": "回流测试", "summary": "幂等校验",
                                                    "event_id": "mem-verify-1"})
        check(inj2.get("injected") is False, "回流：同 event_id 重放被幂等跳过，不产生第二条")
        inj3 = front.call("/api/v2/memory/inject", {"project_id": "no-such-project",
                                                    "task_id": tid, "title": "x",
                                                    "summary": "y", "event_id": "mem-verify-2"})
        check(bool(inj3.get("error")), "回流：不存在的项目被拒绝")
        state = staff_state()
        plan_ticket = next(t for t in state["tickets"]
                           if t["kind"] == "plan" and "新成员链路" in t["text"])
        review = next(t for t in state["tickets"]
                      if t["kind"] == "review" and t["parent"] == work["id"])
        check(plan_ticket["actor"] == name1 and plan_ticket["status"] == "done"
              and review["actor"] == name1 and review.get("verdict") == "pass",
              "入职：两位 hire 成员真实跑完 plan→work→review→pass，主 AI 与执行人都对得上")

        # ---- 移出与自助离职：真实 stub 值守进程停止、state 与 presence 清理
        # 先暂停，保证给被移出/离职成员造的待办不会被值守进程提前做完。
        front.call("/staff/toggle", {"project_id": pid})
        front.call("/staff/mention", {"project_id": pid, "text": "@staffA 移出前未完成待办"})
        pending_a = next(t for t in staff_state()["tickets"] if t["kind"] == "mention"
                         and t["actor"] == "staffA" and t["status"] == "pending")
        removed = front.call("/staff/remove", {"project_id": pid, "actor": "staffA",
                                               "text": "验收移出"})
        check("error" not in removed and "staffA" not in removed.get("people", {})
              and "staffA" not in removed.get("presence", {})
              and removed.get("lead") == name1 and removed.get("paused") is True,
              "移出：/staff/remove 后 state 的 people 与 presence 都不再有该员工")
        stopped_a = next(t for t in removed["tickets"] if t["id"] == pending_a["id"])
        check(stopped_a["status"] == "stopped" and stopped_a.get("reason") == "验收移出"
              and any(e["text"].startswith("移出成员 · staffA")
                      for e in removed.get("events", [])),
              "移出：被移出员工的 pending 待办停止并留原因，看板记「移出成员」")
        try:
            wait(lambda: runner_a.poll() is not None, 30, "staffA 值守进程自行结束")
            exited_a = runner_a.returncode == 0
        except AssertionError:
            exited_a = False
        if not exited_a:
            print("诊断：staffA 值守进程 returncode=%r" % runner_a.returncode, flush=True)
        check(exited_a, "移出：被移出员工的 join.py 进程发现不在 people 后自行退出")
        again = front.call("/staff/remove", {"project_id": pid, "actor": "staffA"})
        check(again.get("error") == "员工不存在" and "staffA" not in staff_state()["people"],
              "移出：重复移出同一员工报「员工不存在」，看板不变")

        front.call("/staff/mention", {"project_id": pid, "text": "@staffB 离职前未完成待办"})
        pending_b = next(t for t in staff_state()["tickets"] if t["kind"] == "mention"
                         and t["actor"] == "staffB" and t["status"] == "pending")
        leave_name = uuid.uuid4().hex + ".json"
        rt.write(room / "inbox" / leave_name,
                 {"action": "leave", "actor": "staffB", "text": "验收自助离职"})

        def leave_applied():
            receipt_file = room / "receipts" / leave_name
            if not receipt_file.is_file():
                return None
            data = staff_state()
            return data if "staffB" not in data["people"] else None

        try:
            state = wait(leave_applied, 30, "inbox 自助离职生效")
            waited = True
        except AssertionError:
            state = staff_state()
            waited = False
        receipt_file = room / "receipts" / leave_name
        receipt = rt.read(receipt_file) if receipt_file.is_file() else {}
        check(receipt.get("status") == "ok"
              and not (room / "inbox" / leave_name).exists(),
              "离职：inbox 里的自助离职消息由 staff.sync 处理，回执 status=ok 且信件被消费")
        stopped_b = next(t for t in state["tickets"] if t["id"] == pending_b["id"])
        check(waited and "staffB" not in state["people"] and "staffB" not in state["presence"]
              and state["lead"] == name1 and state["paused"] is True
              and stopped_b["status"] == "stopped" and stopped_b.get("reason") == "验收自助离职"
              and any(e["actor"] == "staffB" and e["text"].startswith("离职 · staffB")
                      for e in state.get("events", [])),
              "离职：sync 受理后成员与 presence 移除，待办停止留原因并记「离职」事件")
        try:
            wait(lambda: runner_b.poll() is not None, 30, "staffB 值守进程自行结束")
            exited_b = runner_b.returncode == 0
        except AssertionError:
            exited_b = False
        if not exited_b:
            print("诊断：staffB 值守进程 returncode=%r" % runner_b.returncode, flush=True)
        check(exited_b, "离职：被自助离职员工的 join.py 进程同样自行退出")
        front.call("/staff/toggle", {"project_id": pid})

        # ---- H1 圆桌拒收容错：坏 JSON stub 连续 3 次被拒后 join.py 仍存活
        bad_stub = root / "bad_stub.py"
        bad_stub.write_text("print('not-json')\n", encoding="utf-8")
        bad_proc, bad_log = spawn_logged("badRt", [sys.executable, "-B", str(bad_stub)],
                                         "badRt.log")
        bad_rid = None
        try:
            wait(lambda: "badRt" in staff_state().get("people", {}), 30, "坏 stub 入职")
            started_bad = front.call("/roundtable/start", {
                "project_id": pid, "seats": 2, "goal": "坏 stub 圆桌拒收", "criteria": "进程存活"})
            bad_rid = started_bad.get("id")
            try:
                wait(lambda: bad_log.is_file()
                     and "同一项连续 3 次未完成" in bad_log.read_text("utf-8", "replace"),
                     30, "坏 stub 圆桌连续三次被拒")
            except AssertionError:
                pass
            log_text = bad_log.read_text("utf-8", "replace") if bad_log.is_file() else ""
            check(bad_proc.poll() is None and log_text.count("未完成 圆桌") >= 3,
                  "圆桌拒收：坏 JSON 连续 3 次被拒后 join.py 仍存活并跳过该项（不崩溃）")
        finally:
            if bad_proc.poll() is None:
                bad_proc.terminate()
            try:
                bad_proc.wait(timeout=5)
            except subprocess.TimeoutExpired:
                bad_proc.kill()
            if bad_rid:
                front.call("/roundtable/stop", {"project_id": pid, "id": bad_rid})
            if "badRt" in staff_state().get("people", {}):
                front.call("/staff/remove", {"project_id": pid, "actor": "badRt",
                                             "text": "清理坏 stub"})

        # ---- M2 presence token：同名新进程接管 / 记录被删除后旧进程退出
        token_emp = "tokenEmp"
        old_proc, old_log = spawn_logged(token_emp, [sys.executable, "-B", str(stub)],
                                         "tokenEmp-old.log")
        new_proc = None
        try:
            wait(lambda: token_emp in staff_state().get("people", {})
                 and (room / "presence" / ("member-" + token_emp + ".json")).is_file(),
                 30, "token 员工入职并写 presence")
            presence_file = room / "presence" / ("member-" + token_emp + ".json")
            first_presence = rt.read(presence_file)
            check(bool(first_presence.get("token")) and bool(first_presence.get("at")),
                  "在线记录：真实 join.py 写入的 presence 含 token 与 at")
            new_proc, _new_log = spawn_logged(token_emp, [sys.executable, "-B", str(stub)],
                                              "tokenEmp-new.log")

            def presence_token():
                try:
                    return rt.read(presence_file).get("token")
                except (OSError, ValueError):
                    return None

            try:
                wait(lambda: presence_token() not in (None, first_presence["token"]),
                     15, "同名新进程接管 presence token")
                takeover_token = presence_token()
                try:
                    wait(lambda: old_proc.poll() is not None, 15, "旧 token 进程退出")
                    old_exit = old_proc.returncode == 0
                except AssertionError:
                    old_exit = False
                old_text = old_log.read_text("utf-8", "replace") if old_log.is_file() else ""
                check(old_exit and "在线记录已被删除或接管" in old_text
                      and takeover_token != first_presence["token"]
                      and presence_token() == takeover_token
                      and new_proc.poll() is None,
                      "在线记录：同名新进程接管 token 后旧 join.py 退出且不覆盖新 token，新进程继续值守")
            finally:
                front.call("/staff/remove", {"project_id": pid, "actor": token_emp,
                                             "text": "清理 token 员工"})
                try:
                    wait(lambda: new_proc.poll() is not None, 15, "接管后的新进程退出")
                    new_exit = new_proc.returncode == 0
                except AssertionError:
                    new_exit = False
                check(new_exit and not presence_file.exists(),
                      "在线记录：成员被移出后新 join.py 退出，presence 文件被清理")
        finally:
            for proc in (old_proc, new_proc):
                if proc is not None and proc.poll() is None:
                    proc.terminate()
            for proc in (old_proc, new_proc):
                if proc is not None:
                    try:
                        proc.wait(timeout=5)
                    except subprocess.TimeoutExpired:
                        proc.kill()

        del_proc, del_log = spawn_logged("tokenDel", [sys.executable, "-B", str(stub)],
                                         "tokenDel.log")
        try:
            wait(lambda: "tokenDel" in staff_state().get("people", {})
                 and (room / "presence" / "member-tokenDel.json").is_file(),
                 30, "tokenDel 入职并写 presence")
            (room / "presence" / "member-tokenDel.json").unlink()
            try:
                wait(lambda: del_proc.poll() is not None, 15, "presence 被删除后进程退出")
                del_exit = del_proc.returncode == 0
            except AssertionError:
                del_exit = False
            del_text = del_log.read_text("utf-8", "replace") if del_log.is_file() else ""
            check(del_exit and "在线记录已被删除或接管" in del_text,
                  "在线记录：presence 文件被删除后 join.py 自行退出（不崩溃）")
        finally:
            if del_proc.poll() is None:
                del_proc.terminate()
            try:
                del_proc.wait(timeout=5)
            except subprocess.TimeoutExpired:
                del_proc.kill()
            if "tokenDel" in staff_state().get("people", {}):
                front.call("/staff/remove", {"project_id": pid, "actor": "tokenDel",
                                             "text": "清理 tokenDel"})
    finally:
        for p in runners:
            p.terminate()
        if front:
            front.stop()
        for p in runners:
            try:
                out, _ = p.communicate(timeout=5)
            except subprocess.TimeoutExpired:
                p.kill()
            else:
                if p.returncode != 0:
                    print("值守进程异常退出：", out[-2000:] if out else "")
        # 按「临时房间 + 化名」兜底清理，覆盖 hire、直接启动及已移出/离职的测试值守。
        kill_joins(room, hired_names + ["staffA", "staffB", "badRt", "tokenEmp", "tokenDel"])
        for key, value in saved_env.items():
            if value is None:
                os.environ.pop(key, None)
            else:
                os.environ[key] = value
        if not ARGS.keep:
            shutil.rmtree(root, ignore_errors=True)


def managed_checks():
    with tempfile.TemporaryDirectory() as tmp:
        b=staff.create("personal",Path(tmp))
        room=staff.room(b)
        for name in ("Lead","Maker"):
            staff.employee(b,dict(actor=name,action="join",text="常驻"))
        staff.manager(b,"plan",dict(text="统计",managed=True,inputs={"data.csv":"a,b\n1,2"}))
        def reply(**kw):
            t=b["tickets"][-1]
            staff.employee(b,dict(actor=t["actor"],id=t["id"],text="核算",**kw))
        reply(action="blocked")
        check(b["tickets"][-1]["status"]=="blocked","独立团队：缺少输入可明确报告受阻")
        staff.manager(b,"retry",dict(id=b["tickets"][-1]["id"]))
        reply(discuss=True)
        for item in list(b["tickets"]):
            if item["kind"]=="opinion":
                staff.employee(b,dict(actor=item["actor"],id=item["id"],text="同意"))
        check(raises(lambda:reply(assignments={"Maker":"计算"}),"验收标准"),"受控派工：拒绝缺少标准的任务")
        reply(assignments={"Maker":{"job":"求和","criteria":["合计正确"]}})
        work=b["tickets"][-1]
        check(joiner.employee_context(room,b,work)["inputs"]["data.csv"].endswith("1,2"),
              "独立团队：讨论后仍能读取原始数据")
        check(raises(reply,"交付文件"),"执行：不能仅凭自述交付")
        joiner.deliver(room,work["id"],{"bad.json":"{","bad.csv":"x,y\n0","bad.py":"if :"})
        reply()
        review=b["tickets"][-1]
        ctx=joiner.employee_context(room,b,review)
        check(len(joiner.ticket_reports(ctx,review))==3 and raises(lambda:reply(verdict="pass"),"格式"),
              "验收：损坏的 JSON、CSV 和 Python 不能自动通过")
        reply(verdict="change")
        redo=b["tickets"][-1]
        check(redo["criteria"]==work["criteria"] and redo["attempt"]==2,"返工：完整保留原验收标准")
        joiner.deliver(room,redo["id"],{"result.json":'{"sum":3}',"a.py":"x=1","s.csv":"sum\n3"})
        reply()
        ctx=joiner.employee_context(room,b,b["tickets"][-1])
        check("result.json" in ctx["files"] and "data.csv" in ctx["inputs"] and not joiner.ticket_reports(ctx,ctx["current"]),
              "复验：可独立比对实际交付与原始数据")
        check(raises(lambda:reply(verdict="pass"),"proof"),"验收：缺少逐项证据时拒绝通过")
        path=room/"output"/redo["id"]/"result.json"
        path.write_text("{}",encoding="utf8")
        check(raises(lambda:reply(verdict="pass",proof=["3"]),"修改"),"验收：拒绝被替换的文件")
        path.write_text('{"sum":3}',encoding="utf8")
        reply(verdict="pass",proof=["1+2=3"])
        check(redo["status"]=="accepted","独立团队：返工后验收并留存证据")


def office_checks(repair=False):
    import office
    import evidence
    with tempfile.TemporaryDirectory() as tmp:
        b=staff.create("personal",Path(tmp))
        room=staff.room(b)
        state=Path(tmp)/"state.json"
        for actor in ("Lead","Maker","Peer"):
            staff.employee(b,dict(actor=actor,action="join",text="值守"))
        def tick():
            rt.write(state,b)
            staff.sync(state,b,None)
        def reply(**kw):
            t=b["tickets"][-1]
            staff.employee(b,dict(actor=t["actor"],id=t["id"],text="已核对",**kw))
        tick()
        desks=[office.home_path(room,b,n) for n in b["people"]]
        check(len(set(desks))==3 and all((d/"profile.json").exists() for d in desks),"工作区：每次入职均有独立目录")
        for n in b["people"]:
            joiner.beat(room,n,token=n,claim=True)
        tick()
        check(not staff.residents(b),"值守：一次心跳不等于通过验证")
        for n,probe in b["probes"].items():
            joiner.beat(room,n,token=n,ack=probe["challenge"])
        tick()
        check(len(staff.residents(b))==3,"值守：响应看板验证后才允许自动派工")
        with joiner.occupied(room,"Peer","Peer","roundtable"):
            check(staff.workload(b)["Peer"]["roundtable"] and staff.workload(b)["Peer"]["state"]=="busy",
                  "负载：圆桌也占用执行名额")
        staff.manager(b,"plan",dict(managed=True,text="测试工作区"))
        tick()
        reply(assignments={"Maker":{"job":"交付报告","criteria":["内容正确"]}})
        tick()
        work=b["tickets"][-1]
        job=office.job_path(room,b,work)
        check((job/"ticket.json").exists() and job.is_relative_to(desks[1]),"工作区：工单自动落到员工自己的目录")
        joiner.deliver(room,"draft",{"report.md":"成果"},destination=job)
        reply()
        tick()
        (job/"draft"/"report.md").write_text("后改",encoding="utf8")
        check(evidence.verified(room,work)["report.md"]=="成果","工作区：草稿与待验收快照相互隔离")
        reply(verdict="pass",proof=["实际内容匹配"])
        (room/"output"/work["id"]/"report.md").write_text("替换",encoding="utf8")
        check(evidence.verified(room,work)["report.md"]=="成果","归档：正式成果不受暂存区修改影响")
        staff.manager(b,"toggle",{})
        check(not staff.inspect_idle(b),"巡检：暂停期间不会调度")
        staff.manager(b,"toggle",{})
        staff.manager(b,"initiative",dict(enabled=False))
        check(not staff.inspect_idle(b),"巡检：关闭后不会调度")
        staff.manager(b,"initiative",dict(enabled=True))
        tick()
        scan=b["tickets"][-1]
        ctx=joiner.employee_context(room,b,scan)
        check(scan.get("proactive") and scan["actor"]=="Peer" and ctx["original"]["files"]["report.md"]=="成果",
              "巡检：空闲后优先派给非原作者，读取正式快照")
        check(not staff.inspect_idle(b),"巡检：待办期间不重复派工")
        joiner.deliver(room,"draft",{"inspection.md":"已核查"},destination=office.job_path(room,b,scan))
        reply()
        tick()
        finding=dict(issue="缺少单位",evidence="报告只写数值",plan="复查单位")
        check(raises(lambda:reply(verdict="pass",proof=["一","二"],followup={"issue":"无证据"}),"验证计划"),
              "独立验证：缺少核查依据时拒绝创建计划")
        reply(verdict="pass",proof=["已核查","有依据"],followup=finding)
        tick()
        check(staff.findings(b)[0]["status"]=="待安排" and "verifyId" not in scan,
              "独立验证：默认仅记录，不自动消费额外调用")
        staff.manager(b,"followups",dict(enabled=True))
        with joiner.occupied(room,"Maker","Maker","roundtable"):
            check(not staff.inspect_idle(b),"独立验证：不能派给巡检人或忙碌员工")
        tick()
        verify=b["tickets"][-1]
        check(verify["actor"]=="Maker" and verify["verifyOf"]==scan["id"]
              and joiner.employee_context(room,b,verify)["inspection"]["files"]["inspection.md"]=="已核查",
              "独立验证：执行人拿到正式巡检报告")
        check(raises(lambda:staff.manager(b,"archiveFinding",dict(id=scan["id"])),"请先完成"),
              "独立验证：验证中不能直接归档")
        check(raises(lambda:staff.manager(b,"transfer",dict(id=verify["id"],actor="Peer")),"巡检人"),
              "独立验证：不能转交给提问者自证")
        joiner.deliver(room,"draft",{"verification.md":"复查结果"},destination=office.job_path(room,b,verify))
        reply()
        tick()
        check(raises(lambda:reply(verdict="pass",proof=["一","二"]),"outcome"),
              "独立验证：需要主 AI 判定结论")
        if repair:
            reply(verdict="pass",proof=["一","二"],outcome="confirmed")
            tick()
            check(not scan.get("repairId"),"修复：默认关闭")
            staff.manager(b,"repairs",dict(enabled=True))
            tick()
            fix=b["tickets"][-1]
            check(fix.get("repairOf")==verify["id"] and fix["actor"]!=verify["actor"],"修复：确认后另派员工")
            ctx=joiner.employee_context(room,b,fix)
            files={"repair.md":"检查单位","repair.json":json.dumps([dict(file="report.md",old="成果",new="成果（元）")])}
            repaired=staff.repaired_files(ctx["original"]["files"],files)
            check(raises(lambda:staff.repaired_files({"report.md":"成果成果"},files),"唯一匹配"),"修复：拒绝歧义")
            check(raises(lambda:staff.manager(b,"archiveFinding",dict(id=scan["id"])),"停止修复"),"修复：不能提前归档")
            joiner.deliver(room,"draft",repaired,destination=office.job_path(room,b,fix))
            reply()
            tick()
            reply(verdict="pass",proof=["一","二"],followup=finding)
            tick()
            check(staff.findings(b)[0]["status"]=="修复已交付" and not fix.get("finding")
                  and evidence.verified(room,fix)["report.md"]=="成果（元）"
                  and evidence.verified(room,work)["report.md"]=="成果" and not staff.inspect_idle(b),
                  "修复：复核交付、不改原件、不递归")
            return
        staff.manager(b,"repairs",dict(enabled=True))
        reply(verdict="pass",proof=["一","二"],outcome="uncertain",followup=finding)
        tick()
        check(staff.findings(b)[0]["status"]=="证据不足" and not verify.get("finding")
              and not staff.inspect_idle(b),"独立验证：证据不足不自动开第二轮")
        staff.manager(b,"archiveFinding",dict(id=scan["id"]))
        check(not staff.findings(b) and verify.get("release"),"独立验证：归档保留证据")
        check(scan["status"]=="accepted" and scan["release"]!=work["release"],"巡检：跟随独立验收与归档")
        b["lastInspection"]="2000-01-01"
        check(not staff.inspect_idle(b),"巡检：跨天不重复检查旧成果或巡检报告")
        staff.manager(b,"plan",dict(managed=True,text="手动转交"))
        reply(assignments={"Maker":{"job":"调整工作量","criteria":["保留标准"]}})
        tick()
        queued=b["tickets"][-1]
        move=dict(actor="Peer",id=queued["id"])
        with joiner.occupied(room,"Maker","Maker",queued["id"]):
            check(raises(lambda:staff.manager(b,"transfer",move),"正在处理"),"调度：执行中不可转交")
        with joiner.occupied(room,"Peer","Peer","roundtable"):
            check(raises(lambda:staff.manager(b,"transfer",move),"空闲"),"调度：忙碌者不能接手")
        staff.manager(b,"transfer",move)
        replacement=b["tickets"][-1]
        check(queued["status"]=="stopped" and replacement["actor"]=="Peer"
              and replacement["criteria"]==queued["criteria"],"调度：转交保留验收标准并撤销原编号")
        staff.manager(b,"cancel",dict(id=replacement["id"]))
        staff.manager(b,"plan",dict(managed=True,text="自动转交"))
        reply(assignments={"Maker":{"job":"文档","criteria":["有文件"]}})
        reply(action="blocked",runnerFailure=True)
        other=b["tickets"][-1]
        check(other.get("handoff")=="Maker" and other["actor"]=="Peer" and other["criteria"]==["有文件"],
              "接手：工具连续失败后改派给其他常驻员工")
        reply(action="blocked",runnerFailure=True)
        check(other["status"]=="blocked","接手：不来回转派")
        check(len(evidence.signals({"bad.json":"{"},{"a.txt":"<<<<<<< merge","b.py":"# TODO"}))==3,
              "巡检：输入格式、冲突标记和待办标记都有证据")
        check((desks[1]/"memory"/(work["id"]+".json")).is_file(),"工作区：验收记录写入个人历史")
        staff.manager(b,"plan",dict(managed=True,text="模拟失联"))
        reply(assignments={"Maker":{"job":"测试掉线","criteria":["完成"]}})
        tick()
        missing=b["tickets"][-1]
        (room/"presence"/"member-Maker.json").unlink()
        tick()
        check(missing["status"]=="pending","失联：短暂掉线不抢工单")
        b["_watch"][missing["id"]]-=301
        tick()
        check(b["tickets"][-1].get("handoff")=="Maker" and missing["status"]=="stopped",
              "失联：超时后自动转交，新旧工单分开")
        # 普通工单同样受失联看护：不限受控目标，空验收标准也随行转交。
        staff.employee(b,dict(actor="Spare",action="join",text="备用"))
        tick()  # 先发布看板，beat 才认得新成员
        joiner.beat(room,"Spare",token="Spare",claim=True)
        tick()
        joiner.beat(room,"Spare",token="Spare",ack=b["probes"]["Spare"]["challenge"])
        # Maker 的在线记录在前一段已被删除：先认领再补 ack，恢复已验证常驻身份，
        # 否则失联看护根本不会开始观察他名下的工单。
        joiner.beat(room,"Maker",token="Maker",claim=True)
        tick()
        joiner.beat(room,"Maker",token="Maker",ack=b["probes"]["Maker"]["challenge"])
        tick()
        staff.manager(b,"plan",dict(text="普通工单失联"))
        reply(assignments={"Maker":"测试普通掉线"})
        tick()
        plain=b["tickets"][-1]
        (room/"presence"/"member-Maker.json").unlink()
        tick()
        check(plain["status"]=="pending","失联：普通工单短暂掉线也不抢")
        b["_watch"][plain["id"]]-=301
        tick()
        moved=b["tickets"][-1]
        check(plain["status"]=="stopped" and moved["actor"]=="Spare" and moved["handoff"]=="Maker"
              and moved["criteria"]==[], "失联：普通工单超时同样自动转交，空标准随行")
        # 模拟掉线的 Maker 恢复上线，成为受阻单的接手人（probe 已被清掉，需重新验证）
        joiner.beat(room,"Maker",token="Maker",claim=True)
        tick()
        joiner.beat(room,"Maker",token="Maker",ack=b["probes"]["Maker"]["challenge"])
        tick()
        staff.employee(b,dict(actor="Spare",id=moved["id"],action="blocked",text="手动受阻"))
        check(moved["status"]=="blocked","改派：受阻后工单先停在受阻态等处理")
        staff.manager(b,"transfer",dict(actor="Maker",id=moved["id"]))
        taken=b["tickets"][-1]
        check(moved["status"]=="stopped" and taken["actor"]=="Maker" and taken["criteria"]==[]
              and taken["handoff"]=="Spare","改派：值守失联留下的受阻单可转给空闲同事，标准与来源随行")
        staff.manager(b,"cancel",dict(id=taken["id"]))
        staff.offboard(b,"Maker")
        staff.employee(b,dict(action="join",actor="Maker",text="重新加入"))
        check(office.home_path(room,b,"Maker")!=desks[1] and (room/"former"/desks[1].name/"jobs"/work["id"]).is_dir(),
              "离职：旧工作区归档，同名新员工使用独立目录")
        # 巡检也要看能力：branch 成果在隔离 worktree 里，巡检人要能读源码/跑测试。
        with tempfile.TemporaryDirectory() as tmp2:
            ib=staff.create("personal",Path(tmp2))
            ir=staff.room(ib)
            st2=Path(tmp2)/"state.json"
            for actor,caps in (("ILead",{"read":True,"run":True}),
                               ("IWorker",{"read":True,"run":True}),
                               ("IJson",{"read":False,"run":False})):
                staff.employee(ib,dict(actor=actor,action="join",text="值守",capabilities=caps))
            rt.write(st2,ib); staff.sync(st2,ib,None)
            for n in ib["people"]:
                joiner.beat(ir,n,token=n,claim=True)
            rt.write(st2,ib); staff.sync(st2,ib,None)
            for n,probe in ib["probes"].items():
                joiner.beat(ir,n,token=n,ack=probe["challenge"])
            rt.write(st2,ib); staff.sync(st2,ib,None)
            cid="c"*32
            ib["tickets"].append(dict(id=cid,actor="IWorker",kind="work",text="改代码",
                                      status="accepted",release="2026-01-01-IWorker-"+cid,
                                      inspectable=True,deliverable="branch",goal="改代码",
                                      criteria=["有 commit"],group=cid,
                                      at="2026-01-01T00:00:00+08:00"))
            ib["lastInspection"]="2000-01-01"
            check(staff.inspect_idle(ib) and ib["tickets"][-1]["actor"]=="IWorker"
                  and ib["tickets"][-1]["requires"]==["read","run"]
                  and ib["tickets"][-1].get("proactive") is True,
                  "巡检：branch 成果的巡检不会派给只能回 JSON 的成员（退回有能力的作者），并写明 requires")
            ib["tickets"][-1]["status"]="stopped"
            ib["lastInspection"]="2000-01-01"
            next(t for t in ib["tickets"] if t["id"]==cid).pop("inspectionId",None)
            staff.employee(ib,{"action":"capability","actor":"IJson","text":"补声明",
                               "capabilities":{"read":True,"run":True,"write":False}})
            check(staff.inspect_idle(ib) and ib["tickets"][-1]["actor"]=="IJson"
                  and ib["tickets"][-1]["requires"]==["read","run"],
                  "巡检：补声明能力后优先派给能读能跑的非原作者")
        with tempfile.TemporaryDirectory() as old:
            legacy=staff.create("personal",Path(old))
            legacy.update(people={"old":"前版本","other":"前版本"},lead="old",
                          tickets=[dict(id="b"*32,actor="old",kind="work",status="accepted",task="")])
            staff.sync(Path(old)/"cache.json",legacy,None)
            check(len(legacy["desks"])==2 and len(legacy["tickets"])==1,
                  "升级：只创建旧员工目录，不重复派工或伪造历史归档")


def scheduling_checks():
    import duty
    import office
    with tempfile.TemporaryDirectory() as tmp:
        b=staff.create('personal',Path(tmp))
        b['proactiveEnabled']=False
        room=staff.room(b)
        path=Path(tmp)/'state.json'
        def tick():
            rt.write(path,b)
            staff.sync(path,b,None)
        def reply(t,**kw):
            staff.employee(b,dict(actor=t['actor'],id=t['id'],text='核对完成',**kw))
        def plan(**extra):
            staff.manager(b,'plan',dict(text='核对数据',managed=True,goalFlow=True,inputs={'数.txt':'23'}))
            p=b['tickets'][-1]
            reply(p,assignments={'Busy':dict(job='报告',criteria=['核对合计'],requires=['read'],deliverable='files',**extra)})
            return b['tickets'][-1]
        for n in ('Lead','Busy','NoRead','Disabled','Capped','Free','Offline'):
            staff.employee(b,dict(action='join',actor=n,text='值守',capabilities=[] if n=='NoRead' else ['read']))
            if n=='Offline':
                continue
            tick()
            joiner.beat(room,n,token=n,claim=True)
            tick()
            joiner.beat(room,n,token=n,ack=b['probes'][n]['challenge'])
        tick()
        b['_duty']={n:dict(key=n,enabled=n!='Disabled',limit=1,state='值守中',starts=[]) for n in ('Capped','Disabled')}
        rt.write(duty.ledger(path,b['_duty']['Capped']),dict(day=datetime.now().date().isoformat(),used=1))
        active=plan()
        tick()
        check(active['status']=='pending' and staff.workload(b)['Busy']['state']=='queued', '分流：保留可能刚被领取的队首')
        joiner.beat(room,'Busy',token='Busy',current=active['id'])
        pinned=plan(pinned=True)
        waiting=plan()
        later=plan()
        b['paused']=True
        tick()
        check(waiting['status']=='pending','分流：团队暂停不调度')
        b['paused']=False
        tick()
        moved=b['tickets'][-1]
        check(moved['actor']=='Free' and moved['parent']==waiting['id'] and waiting['status']=='stopped'
              and moved['handoff']=='Busy' and moved['group']==waiting['group'] and moved['materials']==waiting['materials']
              and moved['criteria']==waiting['criteria'] and moved['requires']==['read'],
              '分流：跳过无能力、停用、额度用完和离线人选，原组与验收要求随行')
        tick()
        check(all(t['status']=='pending' for t in (active,pinned,later,moved)) and b['tickets'][-1]==moved
              and raises(lambda:reply(waiting),'待办已处理'), '分流：不抢在办和专人，空闲者只接一单，旧编号拒收')
        joiner.deliver(room,'draft',{'report.md':'23'},destination=office.job_path(room,b,moved))
        reply(moved)
        review=b['tickets'][-1]
        reply(review,verdict='pass',proof=['合计 23'])
        tick()
        final=next(t for t in b['tickets'] if t['kind']=='final')
        check(later['status']=='stopped' and b['tickets'][-1]['parent']==later['id'], '分流：空闲后继续接手下一项')
        check(final.get('parts')==[moved['id']] and review['actor']=='Lead', '分流：仅新作者成果进入非作者复核及总验收')
        reply(final,verdict='pass',usage='打开报告',limits='仅样本',proof=['23'])
        package=staff.goal_flow.folder(room,final['parent'])/'deliverables'/'manifest.json'
        entry=rt.read(package)['assignments'][0]
        check(entry['actor']=='Free' and entry['work_id']==moved['id'], '分流：交付清单反映实际完成人')
        reply(pinned,action='blocked')
        check(raises(lambda:staff.manager(b,'retry',dict(id=pinned['id'],clarification='不应修改执行单')),'尚未派工')
              and pinned['status']=='blocked', '补充：不能改写已派发工单')
        staff.manager(b,'plan',dict(text='网页',managed=True,goalFlow=True))
        p=b['tickets'][-1]
        files=dict(job='页面',criteria=['完整'],deliverable='files')
        check(raises(lambda:reply(p,assignments={'Free':files,'Busy':files}),'先讨论') and
              raises(lambda:reply(p,parallel=True,assignments={'Free':files,'NoRead':dict(files,requires=['run'])}),'运行命令')
              and p['status']=='pending','并行分工：必须声明独立，不绕过本机能力校验')
        reply(p,action='blocked')
        check(raises(lambda:staff.manager(b,'retry',dict(id=p['id'],clarification='x'*12000)),'12000')
              and p['text']=='网页' and p['status']=='blocked','补充：超长要求不改变原目标')

        # 文件交叉复核：刻意让轮转复核人正在做别的事，作者已空闲。
        def queued_pair(**spec):
            staff.manager(b,'plan',dict(text='交叉校对',managed=True,goalFlow=True))
            reply(b['tickets'][-1],parallel=True,assignments={'NoRead':dict(files,**spec),'Busy':dict(files,pinned=True)})
            w=b['tickets'][-2]
            office.prepare(room,b)
            joiner.deliver(room,'draft',{'note.txt':'23'},destination=office.job_path(room,b,w))
            reply(w)
            return w,b['tickets'][-1]
        fixed,explicit=queued_pair(reviewer='Busy')
        _,locked=queued_pair(pinned=True)
        writer,review=queued_pair()
        tick()
        check(review['actor']=='Busy' and review.get('autoReviewer') and not explicit.get('autoReviewer')
              and not locked.get('autoReviewer'), '复核分流：新单保留轮转，指定人和专人不参与')
        old=(datetime.now().astimezone()-timedelta(seconds=20)).isoformat(timespec='seconds')
        for t in (explicit,locked,review):
            t['updated']=old
        tick()
        check(review['actor']=='Busy' and staff.workload(b)['NoRead']['state']=='idle',
              '复核分流：只有作者空闲时不自验，也不交给停用、离线、额度耗尽者')
        def add_peer(n):
            staff.employee(b,dict(action='join',actor=n,text='复核员',capabilities=[]))
            tick()
            joiner.beat(room,n,token=n,claim=True)
            tick()
            joiner.beat(room,n,token=n,ack=b['probes'][n]['challenge'])
        joiner.beat(room,'Busy',token='Busy',current=review['id'])
        add_peer('Peer')
        tick()
        check(review['actor']=='Busy' and explicit['actor']=='Busy' and locked['actor']=='Busy',
              '复核分流：在办、指定人和专人任务不被空闲成员抢走')
        joiner.beat(room,'Busy',token='Busy',current=active['id'])
        count=len(b['tickets'])
        tick()
        check(review.get('reviewShift')=='Busy' and review['actor']==review['reviewer']==writer['reviewer']=='Peer'
              and len(b['tickets'])==count and review['parent']==writer['id'] and review['criteria']==writer['criteria']
              and review['artifacts']==writer['artifacts'] and fixed['reviewer']=='Busy',
              '复核分流：忙碌者的排队复核由空闲同事接手，工单数量、证据与标准不变')
        check(raises(lambda:staff.employee(b,dict(actor='Busy',id=review['id'],text='过期',verdict='pass',proof=['23'])),
                     '不属于你'), '复核分流：不再接受原复核人的过期回复')
        review['updated']=old
        peer_busy=staff.enqueue(b,'Peer','mention','答复')
        joiner.beat(room,'Peer',token='Peer',current=peer_busy)
        add_peer('Other')
        tick()
        check(review['actor']=='Peer' and explicit['actor']==locked['actor']=='Busy', '复核分流：同一复核不反复转手')
        reply(review,verdict='pass',proof=['已核对'])
        check(writer['status']=='accepted' and writer['reviewer']=='Peer', '复核分流：新复核人可按原标准完成验收')


def web_checks():
    from unittest.mock import patch
    def inspect(html, **files):
        return staff.web_check.check([dict(id='entry',files={'index.html':html}),dict(id='assets',files=files)])
    check(staff.web_check.check([dict(id='one',files={'todo.md':'index.html'})]) is None,
          '网页：非网页不受影响')
    check(inspect('<img src="assets/logo.svg">',**{'assets/logo.svg':'<svg/>'})['ok'] is None,
          '网页：非平铺项目明确标记未检查')
    html='''<!--<script src="bad.js"></script>--><style>body{content:"url(x)"}</style>
        <link href="./theme%20one.css?v=1#x" rel="stylesheet"><img src="data:image/png;base64,xxx">
        <script src="https://example.invalid/lib.js"></script><template><img src="{{url}}"></template>'''
    files={'theme one.css':'@import url(colors.css);/* url(missing) */',
           'colors.css':'@import "theme one.css";body{background:url(logo.svg#shape)}', 'logo.svg':'<svg/>'}
    out=inspect(html,**files)
    check(out['ok'] and '外部' in out['summary'],'网页：转义文件名、参数、注释、内嵌资源、外部资源和循环 CSS 引用')
    del files['logo.svg']
    out=inspect(html,**files)
    check(not out['ok'] and out['target']=='assets' and 'colors.css' in out['summary'] and 'logo.svg' in out['summary'],
          '网页：定位间接引用的缺图，关联样式作者')
    out=inspect('<script src="scripts/APP.js"></script>',**{'app.js':'ok'})
    check(not out['ok'] and out['target']=='entry' and 'app.js' in out['summary'],'网页：目录或大小写不符给出正确文件名')
    out=inspect('<base href="https://example.invalid/"><img src="remote.svg">')
    check(out['ok'] is None and 'base' in out['summary'],'网页：自定义基地址不误判为本地缺件')
    out=inspect('<link href="theme.css" rel="stylesheet"><img src="x.svg">',**{'theme.css':'body{background:url(x.svg)}'})
    check(not out['ok'] and 'target' not in out,'网页：同一个缺件涉及多个分项不自动归责')
    module='<script type="module" src="view.js"></script>'
    app={'view.js':'import {paint} from "./draw.js"; paint();', 'draw.js':'export const render=1;'}
    with patch.object(staff.web_check.shutil, 'which', return_value=None):
        check('未完整检查' in inspect(module,**app)['summary'],'网页：没有 Node 仍检查 HTML、CSS，明确脚本未核对')
    if not shutil.which('node'):
        print('SKIP  未安装 Node，跳过脚本语法和模块链接验证')
        return
    out=inspect(module,**app)
    check(not out['ok'] and out['target']=='assets' and 'paint' in out['summary'] and 'render' in out['summary'],
          '网页：真实模块链接发现导出不匹配并提示可用名称')
    del app['draw.js']
    out=inspect(module,**app)
    check(not out['ok'] and '找不到模块 ./draw.js' in out['summary'],'网页：模块引用缺失拦截')
    app['draw.js']='export function paint(){}; throw Error("不应运行")'
    out=inspect(module+'<script>throw Error("不应运行")</script><script type="application/json">{}</script>',**app)
    check(out['ok'] and '模块导入导出' in out['summary'],'网页：只解析链接，不执行脚本、不误读数据标签')
    out=inspect('<script src="a.js"></script>',**{'a.js':'const x = ;'})
    check(not out['ok'] and out['target']=='assets' and '语法错误' in out['summary'],'网页：普通脚本语法错误定位到作者')


def stage_checks():
    """Multi-step jobs bind to approved files, not author names, titles or drafts."""
    import copy
    import office
    with tempfile.TemporaryDirectory() as tmp:
        b=staff.create("personal",Path(tmp))
        room=staff.room(b)
        for n in ("Lead","East","West","Sum","Note","Other"):
            staff.employee(b,dict(actor=n,action="join",text="核对表格"))
        def reply(t,**kw):
            staff.employee(b,dict(actor=t["actor"],id=t["id"],text="见附件",**kw))
        def job(*needs):
            return dict(job="交付明细",deliverable="files",criteria=["逐行核对"],dependsOn=list(needs))
        def plan():
            staff.manager(b,"plan",dict(text="汇总",managed=True,goalFlow=True))
            return b["tickets"][-1]
        def launch(t):
            reply(t,assignments=dict(Note=job("Sum"),Sum=job("East","West"),East=job(),West=job()))
            office.prepare(room,b)
            return b["tickets"][-4:]
        def context(w):
            return joiner.employee_context(room,staff.public(b),w)
        def submit(w,value):
            office.prepare(room,b)
            joiner.deliver(room,"draft",{"数据.txt":value},destination=office.job_path(room,b,w))
            reply(w)
            review=b["tickets"][-1]
            assert review["actor"]!=w["actor"] and review["kind"]=="review"
            return review
        def accept(r):
            reply(r,verdict="pass",proof=["核对文件"])
            staff.advance_goals(b)
        def sources(w):
            return [p["files"]["数据.txt"] for p in context(w)["upstream"]]
        root=plan()
        for deps,reason in [(["West","West"],"重复"),(["Other"],"同一份"),(["East"],"自己"),
                            (["West"],"循环"),("West","员工名"),([{}],"员工名")]:
            work=job()
            work["dependsOn"]=deps
            before=copy.deepcopy(b)
            check(raises(lambda:reply(root,assignments=dict(East=work,West=job("East"))),reason) and b==before,
                  "交接：原子拒绝无效依赖 "+str(deps))
        check(raises(lambda:reply(root,assignments=dict(East=job("West"),West=dict(job(),deliverable=""))),"files"),
              "交接：须全部为文件分项")
        note,total,east,west=launch(root)
        check(not note.get("desk") and not total.get("desk") and not staff.workload(b)["Sum"]["queue"] and
              raises(lambda:reply(total),"待办已处理"),"交接：前置未通过时不建工作区、不占队列、不能抢答")
        alternate=plan()
        n2,s2,e2,w2=launch(alternate)
        accept(submit(e2,"另一目标"))
        staff.manager(b,"cancel",dict(id=submit(w2,"停止")["id"]))
        staff.advance_goals(b)
        check(all(w["status"]=="stopped" for w in (w2,n2,s2)) and total["status"]=="waiting",
              "交接：同名目标互不影响，复核取消后跨两级停止")
        reply(submit(east,"错误"),verdict="change")
        east=b["tickets"][-1]
        accept(submit(east,"10"))
        staff.transfer(b,west,"Other","改派")
        west=b["tickets"][-1]
        review=submit(west,"20")
        staff.advance_goals(b)
        check(total["status"]=="waiting" and staff.goal_flow.cards(b)[-1]["stage"]=="复核",
              "交接：返修与改派后未复核不能汇总，等待项不干扰阶段")
        changed=room/"results"/east["release"]/"数据.txt"
        changed.write_text("11",encoding="utf8")
        reply(review,verdict="pass",proof=["20"])
        b["paused"]=True
        check(not staff.advance_goals(b) and total["status"]=="waiting","交接：暂停期间不解锁")
        b["paused"]=False
        staff.advance_goals(b)
        check(total["status"]=="blocked" and raises(lambda:staff.manager(b,"retry",dict(id=total["id"])),"修改"),
              "交接：前置文件变动不传出，须恢复后重试")
        changed.write_text("10",encoding="utf8")
        staff.manager(b,"retry",dict(id=total["id"]))
        check(sources(total)==["10","20"] and total["upstreamIds"]==[east["id"],west["id"]],
              "交接：同名文件不合并，读取的是最新返修与接手者归档")
        staff.transfer(b,total,"West","换人汇总")
        total=b["tickets"][-1]
        review=submit(total,"旧合计")
        check(sources(review)==["10","20"] and context(review)["files"]=={"数据.txt":"旧合计"},
              "交接：汇总转交后复核者同时拿到来源与待验文件")
        reply(review,verdict="change")
        total=b["tickets"][-1]
        check(sources(total)==["10","20"] and context(total)["files"]=={"数据.txt":"旧合计"},
              "交接：汇总退回后能区分旧稿与前置成果")
        review=submit(total,"30")
        changed.write_text("99",encoding="utf8")
        check(raises(lambda:accept(review),"修改") and review["status"]=="pending","交接：复核通过前重新查验前置原件")
        changed.write_text("10",encoding="utf8")
        accept(review)
        check(sources(note)==["30"] and not staff.advance_goals(b),"交接：只传直接来源，重复轮询不二次派发")
        accept(submit(note,"说明"))
        final=b["tickets"][-1]
        note["attempt"]=staff.LIMIT
        before=copy.deepcopy(b)
        check(raises(lambda:reply(final,verdict="change",target=east["id"]),"上限") and before==b,
              "交接：最末项次数用完时全链保持原状")
        note["attempt"]=1
        reply(final,verdict="change",target=east["id"])
        e3,s3,n3=b["tickets"][-3:]
        check([w["status"] for w in (e3,s3,n3)]==["pending","waiting","waiting"] and west["status"]=="accepted",
              "交接：总验收退回重开相关链路，无关项不重跑")
        accept(submit(e3,"15"))
        check(sources(s3)==["15","20"] and context(s3)["files"]=={"数据.txt":"30"},"交接：重新汇总拿到新明细与本项历史版本")
        accept(submit(s3,"35"))
        accept(submit(n3,"说明35"))
        final=b["tickets"][-1]
        s3["upstreamIds"][0]=east["id"]
        check(raises(lambda:context(final),"已变更"),"交接：拒绝含过期来源的总验收")
        s3["upstreamIds"][0]=e3["id"]
        reply(final,verdict="pass",proof=["已读"]*4,usage="查看说明",limits="仅示例")
        check(final["parts"]==[n3["id"],s3["id"],e3["id"],west["id"]] and staff.goal_flow.cards(b)[-1]["stage"]=="已交付",
              "交接：多级返修后只交付四个最新分项")
        n4,s4,e4,w4=launch(plan())
        staff.manager(b,"remove",dict(actor="Sum"))
        staff.advance_goals(b)
        check(n4["status"]==s4["status"]=="stopped" and w4["status"]==e4["status"]=="pending",
              "交接：待接手员工离职不遗留永久等待")


def goal_checks():
    import zipfile
    import office
    with tempfile.TemporaryDirectory() as tmp:
        b=staff.create("personal",Path(tmp))
        room=staff.room(b)
        state=Path(tmp)/"state.json"
        b["proactiveEnabled"]=False
        def tick():
            rt.write(state,b)
            staff.sync(state,b,None)
        def beat(n):
            tick()
            joiner.beat(room,n,token=n,claim=True)
            tick()
            joiner.beat(room,n,token=n,ack=b["probes"][n]["challenge"])
            tick()
        def reply(t=None,**kw):
            t=t or b["tickets"][-1]
            staff.employee(b,dict(actor=t["actor"],id=t["id"],text="已核对",**kw))
        def plan():
            staff.manager(b,"plan",dict(text="同名目标",managed=True,goalFlow=True))
            return b["tickets"][-1]["id"]
        def submit(w,body):
            tick()
            joiner.deliver(room,"draft",body if isinstance(body,dict) else {"report.md":body},destination=office.job_path(room,b,w))
            reply(w)
            review=b["tickets"][-1]
            assert review["actor"]!=w["actor"]
            reply(review,verdict="pass",proof=["核对正文"])
            tick()
        for n in ("Lead","Maker"):
            staff.employee(b,dict(actor=n,action="join",text="值守"))
            beat(n)
        job=dict(job="报告",criteria=["内容准确"])
        if not staff.python_check.SUPPORTED:
            check(raises(lambda: staff.manager(b,"plan",dict(text="测试纯函数",managed=True,testPython=True)),
                         "暂不支持") and not b["tickets"] and not staff.python_check.check([])["ok"],
                  "联合测试：平台无法限制内存时拒绝启用，不创建工单")
        else:
            staff.manager(b,"plan",dict(text="测试纯函数",managed=True,goalFlow=True,testPython=True))
            project=b["tickets"][-1]["id"]
            reply(assignments={"Maker":job})
            impl="def twice(x):\n    return x+x\n"
            files={"calc.py":impl,"test_calc.py":"from calc import twice\nassert twice(2)==5"}
            first=b["tickets"][-1]
            submit(first,files)
            passed=dict(verdict="pass",proof=["核对"],usage="打开 run",limits="例子")
            check(not b["tickets"][-1]["pythonCheck"]["ok"] and raises(lambda:reply(**passed),"联合测试"),
                  "联合测试：错误断言无法被主 AI 强行通过")
            reply(verdict="change",target=first["id"])
            files["test_calc.py"]="from calc import twice\nassert twice(2)==4"
            submit(b["tickets"][-1],files)
            check(b["tickets"][-1]["pythonCheck"]["ok"],"联合测试：修改后重测")
            reply(**passed)
            with zipfile.ZipFile(staff.goal_flow.folder(room,project)/office.PACKAGE_ZIP) as z:
                check(all(z.read("deliverables/run/"+k).decode()==v for k,v in files.items()),
                      "联合测试：合并可运行文件夹仅保留通过版本")
                history=json.loads(z.read("deliverables/manifest.json"))["final"]["pythonHistory"]
                check([r["ok"] for r in history]==[False,True] and "第 2 轮 · 通过" in z.read("deliverables/README.md").decode(),
                      "联合测试：交付包保留两轮验收记录")
            for source in ("import os", "open('sample')", "assert True","assert twice.__globals__"):
                outcome=staff.python_check.check([dict(files={"calc.py":impl,"test_calc.py":"from calc import twice\n"+source})])
                check(not outcome["ok"],"联合测试：拒绝 "+source)
            parts=[dict(files={"calc.py":impl}),dict(files={"test_calc.py":files["test_calc.py"]})]
            check(staff.python_check.check(parts)["ok"],"联合测试：跨两个分项装载实现与测试")
            check(not staff.python_check.check(parts+[dict(files={"CALC.py":impl})])["ok"],
                  "联合测试：拒绝大小写同名文件冲突")
            check(not staff.python_check.check([parts[0]])["ok"],"联合测试：缺少测试脚本不能通过")
            modules={"price.py":"from calc import twice\ndef price(x):\n    return twice(x)+3",
                     "test_price.py":"from price import price\nassert price(2)==7",**files}
            outcome=staff.python_check.check([dict(files=modules)])
            check(outcome["ok"] and set(outcome["files"])==set(modules),"联合测试：两模块两脚本，逆序依赖")
            for patch,want in [
                    ({"calc.py":"from price import price\n"+impl},"循环导入"),
                    ({"extra.py":"def extra(): return 1"},"未调用模块"),
                    ({"test_price.py":"from price import price\nassert True"},"实际调用"),
                    ({"test_price.py":"from price import price\nassert price(2)==8"},"test_price.py 第 2 行"),
                    ({"test_price.py":"from price import missing"},"未定义"),
                    ({"test_price.py":"from price import price as p"},"禁止别名"),
                    ({"price.py":"from os import getcwd\ndef price(x): return x"},"只能从本次"),
                    ({"test_price.py":"from test_calc import twice"},"只能从本次"),
                    ({f"m{i}.py":impl for i in range(9)},"最多 12")]:
                outcome=staff.python_check.check([dict(files={**modules,**patch})])
                check(not outcome["ok"] and want in outcome["summary"],"联合测试：拒绝 "+want)
        # Deterministic scheduler checks. Real Chrome and DSH run separately with --live --browser.
        from unittest.mock import patch
        browser=staff.browser_check
        steps=[dict(click="go"),dict(expect="label",text="14")]
        with patch.object(browser,"SUPPORTED",True), patch.object(browser,"poll") as run, \
             patch.object(browser,"preflight",return_value=dict(ok=True,playwright="test",chrome=True,reason="")):
            def browser_plan():
                staff.manager(b,"plan",dict(text="浏览器演练",managed=True,goalFlow=True,testBrowser=True))
                return b["tickets"][-1]
            def dispatch():
                reply(assignments={"Maker":dict(job,deliverable="files")},browserSteps=steps)
                submit(b["tickets"][-1],{"index.html":"<p>v1</p>"})
                return b["tickets"][-1]
            count=len(b["tickets"])
            with patch.object(browser,"preflight",return_value=dict(ok=False,playwright="",chrome=False,reason="未检测到 Chrome")):
                check(raises(browser_plan,"未检测到 Chrome") and len(b["tickets"])==count,
                      "浏览器：缺少 Chrome 时拒绝开启并说明原因")
            root=browser_plan()
            check(raises(lambda:reply(assignments={"Maker":job}),"browserSteps") and root["status"]=="pending",
                  "浏览器：未定义步骤不能派工")
            check(raises(lambda:browser.validate([dict(click="a[href]"),steps[-1]]),"元素 id") and
                  raises(lambda:browser.validate([dict(eval="x")]),"元素 id") and
                  raises(lambda:browser.validate(steps*7),"12") and
                  raises(lambda:browser.validate(steps[1:]),"至少一次") and
                  raises(lambda:browser.validate(steps[:1]),"expect"),"浏览器：拒绝脚本、任意选择器、超限和缺少断言")
            first=dispatch()
            run.return_value=None
            tick()
            check(first["status"]=="waiting" and first["browserSteps"]==steps and
                  staff.goal_flow.cards(b)[0]["stage"]=="总验收","浏览器：异步验收时主 AI 尚不能接单")
            run.return_value=dict(ok=False,summary="预期 14，实际 21")
            tick()
            revision=b["tickets"][-1]
            check(first.get("webAuto") and revision.get("revisionOf")==first["parts"][0]
                  and "实际 21" in revision["feedback"] and revision["status"]=="pending",
                  "浏览器：失败后只生成一张返工单，不重复总验收")
            submit(revision,{"index.html":"<p>v2</p>"})
            final=b["tickets"][-1]
            run.return_value=dict(ok=False,unavailable=True,summary="启动失败")
            tick()
            check(final["status"]=="blocked" and not final.get("webAuto"),"浏览器：环境故障不消耗返工次数")
            staff.manager(b,"retry",dict(id=final["id"]))
            run.return_value=dict(ok=True,summary="两种宽度通过")
            tick()
            check(final["status"]=="pending" and run.call_args.args[2]==steps,"浏览器：重试仍用最初断言")
            reply(verdict="pass",proof=["已核对"],usage="打开网页",limits="仅预设步骤")
            check([x["ok"] for x in final["browserHistory"]]==[False,True],"浏览器：交付保留两轮验收结果")
            root2=browser_plan()
            first=dispatch()
            run.return_value=dict(ok=False,summary="错误")
            tick()
            submit(b["tickets"][-1],{"index.html":"<p>v2</p>"})
            final=b["tickets"][-1]
            tick()
            check(final["status"]=="blocked" and final["webAuto"] and b["tickets"][-1]==final,
                  "浏览器：第二轮仍失败时停止自动重试")
            # 验收步骤本身写错时：发起人修正步骤并原地重跑，不消耗作者返工次数、不新建工单。
            fixed=[dict(fill="qty",value="3"),dict(click="go"),dict(expect="label",text="6")]
            total=len(b["tickets"])
            check(raises(lambda:staff.manager(b,"retry",dict(id=final["id"],browserSteps=[dict(eval="x")])),"元素 id")
                  and final["status"]=="blocked" and len(b["tickets"])==total,
                  "浏览器：修正后的步骤走同一校验，非法内容不改变看板")
            staff.manager(b,"retry",dict(id=final["id"],browserSteps=fixed))
            check(final["status"]=="waiting" and final["browserSteps"]==fixed and root2["browserSteps"]==fixed
                  and not final.get("webAuto") and len(b["tickets"])==total
                  and staff.goal_flow.cards(b)[0]["stage"]=="总验收",
                  "浏览器：修正验收步骤后原地重跑，不消耗作者返工次数")
            run.return_value=None
            tick()
            check(final["status"]=="waiting" and run.call_args.args[2]==fixed,
                  "浏览器：重跑使用修正后的步骤")
            run.return_value=dict(ok=True,summary="两种宽度通过")
            tick()
            check(final["status"]=="pending","浏览器：新步骤通过后交回主 AI 总验收")
            reply(verdict="pass",proof=["已核对"],usage="打开网页",limits="仅预设步骤")
            check([x["ok"] for x in final["browserHistory"]]==[False,False,True]
                  and final["browserCheck"]["ok"] and staff.goal_flow.cards(b)[0]["stage"]=="已交付",
                  "浏览器：修正步骤的交付保留全部失败轮次与最终通过")
        uid=plan()
        reply(assignments={"Maker":job})
        work=b["tickets"][-1]
        tick()
        def timeout():
            (room/"presence"/"member-Maker.json").unlink()
            tick()
            b["_watch"][work["id"]]-=301
            tick()
        timeout()
        check(work["status"]=="blocked" and work["timeout"],"目标：失联无替补，保留可恢复状态")
        beat("Maker")
        check(work["status"]=="pending" and work["recoveries"]==1,"目标：重新验证值守后自动续办")
        timeout()
        beat("Maker")
        check(work["status"]=="blocked","目标：反复掉线不无限重启")
        staff.manager(b,"retry",dict(id=work["id"]))
        submit(work,"old")
        final=b["tickets"][-1]
        tick()
        check(final["kind"]=="final" and final["parts"]==[work["id"]] and b["tickets"][-1]==final,
              "目标：分项全部通过只发一次总验收")
        reply(verdict="change",target=work["id"])
        new=b["tickets"][-1]
        check(new["revisionOf"]==work["id"] and new["attempt"]==2,"目标：总验收可精准退回")
        submit(new,"revised")
        check(b["tickets"][-1]["kind"]=="final" and b["tickets"][-1]["parts"]==[new["id"]],
              "目标：修改件通过后重新总验收")
        passed=dict(verdict="pass",proof=["按目标核对"],usage="打开报告",limits="仅验证样本")
        check(raises(lambda:reply(**dict(passed,proof=[])),"proof"),"目标：总验收不能无证据通过")
        reply(**passed)
        tick()
        root,choices,files=staff.goal_flow.revision_source(room,b,uid)
        check(list(files.values())==["revised"],"继续修改：总验收曾退回时只沿用最终版本")
        prior=room/"results"/new["release"]/"report.md"
        prior.write_bytes(b"other")
        count=len(b["tickets"])
        check(raises(lambda:staff.manager(b,"plan",dict(text="继续修订",managed=True,basedOn=uid,
                     keep=[choices[0]["key"]])),"已被修改") and len(b["tickets"])==count,
              "继续修改：选好资料后文件发生变化时拒绝派发，不产生工单")
        prior.write_bytes(b"revised")
        staff.employee(b,dict(actor="Peer",action="join",text="值守"))
        beat("Peer")
        other=plan()
        reply(discuss=True)
        for i in range(2):
            for op in list(b["tickets"]):
                if op["kind"]=="opinion" and op["status"]=="pending":
                    reply(op)
            if i==0:
                reply(discuss=True)
        check(raises(lambda:reply(discuss=True),"两轮"),"目标：最多讨论两轮")
        reply(assignments={"Maker":job,"Peer":job})
        a,c=b["tickets"][-2:]
        submit(a,"second-a")
        check(b["tickets"][-1]["kind"]=="review","目标：还有未完成的分项，不提前总验收")
        submit(c,"second-b")
        f=b["tickets"][-1]
        parts=joiner.employee_context(room,b,f)["components"]
        check([p["files"]["report.md"] for p in parts]==["second-a","second-b"],
              "目标：同名文件按工单隔离，主 AI 能读到两份正式成果")
        with zipfile.ZipFile(staff.goal_flow.folder(room,uid)/office.PACKAGE_ZIP) as z:
            bodies=[z.read(n) for n in z.namelist() if n.endswith("/report.md")]
            check(bodies==[b"revised"] and sum(g["title"]=="同名目标" for g in staff.goal_flow.cards(b))==2,
                  "目标：同名目标独立，交付包排除旧版本")
        archive=room/"results"/c["release"]/"report.md"
        archive.write_text("tampered",encoding="utf8")
        try:
            reply(**dict(passed,proof=["A","B"]))
        except ValueError:
            pass
        check(f["status"]=="pending" and not staff.goal_flow.folder(room,other).exists(),
              "目标：归档被替换时拒绝总验收")
        archive.write_bytes(b"second-b")
        reply(verdict="change",target=c["id"])
        submit(b["tickets"][-1],"second-b2")
        reply(verdict="change",target=b["tickets"][-1]["parts"][1])
        tick()
        check(staff.goal_flow.cards(b)[0]["stage"]=="受阻","目标：再次要求整改时停止自动循环")

        project=plan()
        reply(parallel=True,assignments={name:dict(job,deliverable='files') for name in ('Maker','Peer')})
        page,script=b['tickets'][-2:]
        submit(page,{'index.html':'<script src="wrong.js"></script>'})
        submit(script,{'app.js':'document.title="ok";'})
        auto,revision=b['tickets'][-2:]
        check(auto.get('webAuto') and auto['verdict']=='change' and revision['revisionOf']==page['id']
              and revision['actor']=='Maker' and revision['reviewer']=='Peer' and 'app.js' in revision['feedback']
              and 'wrong.js' in joiner.employee_context(room,b,revision)['files']['index.html'],
              '网页：两人分项通过后仅退回错误入口，附原件和实际文件名，保留交叉复核')
        ctx=joiner.employee_context(room,b,revision)
        edit=dict(file="index.html",old="wrong.js",new="app.js")
        delta=dict(changes=[edit])
        fixed=joiner.expand_patch(ctx,delta)["files"]
        check(fixed=={'index.html':'<script src="app.js"></script>'} and "wrong.js" in ctx["files"]["index.html"],
              "返工：仅在副本上替换，保留上次交付")
        multi=dict(ctx,files={**ctx["files"],"note.txt":"AAA"})
        check(joiner.expand_patch(multi,delta)["files"]=={**fixed,"note.txt":"AAA"}
              and joiner.expand_patch(ctx,dict(files=fixed))["files"]==fixed,
              "返工：保留未改文件，兼容完整提交")
        check(raises(lambda:joiner.expand_patch(multi,dict(changes=[edit,dict(file="note.txt",old="AA",new="B")])),
                     "唯一匹配") and multi["files"]=={**ctx["files"],"note.txt":"AAA"}
              and raises(lambda:joiner.expand_patch(ctx,dict(changes=[dict(edit,file="../app.js")])),"原有文件")
              and raises(lambda:joiner.expand_patch(ctx,dict(delta,files=fixed)),"同时提交")
              and raises(lambda:joiner.expand_patch(dict(ctx,current=page),delta),"仅文件返工"),
              "返工：拒绝歧义、越界、混合提交和首次交付替换，整批失败无残留")
        submit(revision,fixed)
        final=b['tickets'][-1]
        check(final['webCheck']['ok'] and final['parts']==[revision['id'],script['id']],
              '网页：修订后复核并重新检查，复用未变分项')
        reply(**dict(passed,proof=['入口','脚本']))
        with zipfile.ZipFile(staff.goal_flow.folder(room,project)/office.PACKAGE_ZIP) as z:
            manifest=json.loads(z.read('deliverables/manifest.json'))
            check(manifest['site']=='site/index.html' and [x['ok'] for x in manifest['final']['webHistory']]==[False,True]
                  and '未运行网页' in z.read('deliverables/README.md').decode() and
                  all(b'wrong.js' not in z.read(n) for n in z.namelist() if n.endswith('index.html')),
                  '网页：交付包保留整改记录，网页与分项原件均不含旧错版')
        project=plan()
        reply(parallel=True,assignments={name:dict(job,deliverable='files') for name in ('Maker','Peer')})
        page,script=b['tickets'][-2:]
        submit(page,{'index.html':'<body>页面</body>','app.js':'a'})
        submit(script,{'APP.JS':'b'})
        final=b['tickets'][-1]
        check(final['status']=='pending' and '重名' in final['webCheck']['summary'] and
              raises(lambda:reply(**dict(passed,proof=['a','b'])),'静态检查') and not staff.goal_flow.folder(room,project).exists(),
              '网页：重名不能猜测作者，交主 AI 协调，不允许强行通过')
        reply(verdict='change',target=script['id'])
        submit(b['tickets'][-1],{'app.js':'still duplicated'})
        blocked=b['tickets'][-1]
        count=len(b['tickets'])
        tick()
        check(blocked['status']=='blocked' and len(b['tickets'])==count and not staff.goal_flow.folder(room,project).exists(),
              '网页：两轮仍失败停止，不再产生派工或交付包')

        project=plan()
        reply(assignments={'Maker':dict(job,deliverable='files')})
        for _ in range(2):
            submit(b['tickets'][-1],{'index.html':'<script src="absent.js"></script>'})
        blocked=b['tickets'][-1]
        request=dict(id=blocked['id'],webTarget=blocked['webCheck']['target'])
        staff.manager(b,'toggle',{})
        check(raises(lambda:staff.manager(b,'retry',request),'暂停'),'网页：暂停时不能要求重派')
        staff.manager(b,'toggle',{})
        check(raises(lambda:staff.manager(b,'retry',dict(id=blocked['id'])),'确认'),
              '网页：必须明确确认返修对象，不能笼统重试失败的总验收')
        staff.manager(b,'retry',request)
        third=b['tickets'][-1]
        submit(third,{'index.html':'<script src="absent.js"></script>'})
        blocked=b['tickets'][-1]
        check(third['attempt']==3 and blocked['status']=='blocked' and
              raises(lambda:staff.manager(b,'retry',dict(id=blocked['id'],webTarget=third['id'])),'上限'),
              '网页：手动重派仍遵守每分项三次上限')

        staff.manager(b,"plan",dict(text="旧目标",managed=True))
        old=b["tickets"][-1]
        reply(assignments={"Maker":job})
        task=b["tickets"][-1]
        reply(action="blocked")
        staff.manager(b,"adoptGoal",dict(id=old["id"]))
        tick()
        check(task.get("goalFlow") and task["status"]=="blocked" and not task.get("timeout"),
              "目标：接管旧目标不重启主动报告的阻塞")
        staff.manager(b,"retry",dict(id=task["id"]))
        tick()
        for name in ("Maker","Peer"):
            (room/"presence"/("member-"+name+".json")).unlink()
        tick()
        b["_watch"][task["id"]]-=301
        tick()
        assert task["status"]=="blocked"
        beat("Peer")
        handoff=b["tickets"][-1]
        check(handoff["actor"]=="Peer" and handoff.get("handoff")=="Maker" and task["status"]=="stopped",
              "目标：超时后有新替补上线也能续办")
        staff.manager(b,"cancel",dict(id=handoff["id"]))
        plan()
        reply(discuss=True)
        tick()
        opinions=b["tickets"][-3:]
        by={t["actor"]:t for t in opinions}
        reply(by["Lead"])
        b["_watch"][by["Maker"]["id"]]-=301
        tick()
        check(by["Maker"]["status"]=="blocked","目标：缺席且意见不足时明确标记受阻")
        reply(by["Peer"])
        tick()
        check(by["Maker"]["status"]=="stopped" and b["tickets"][-1]["kind"]=="summary",
              "目标：两份独立意见到齐后自动汇总，不等待失联成员")


def desktop_wait_checks():
    with tempfile.TemporaryDirectory() as tmp:
        b=staff.create("personal",Path(tmp))
        room=staff.room(b)
        state=Path(tmp)/"state.json"
        staff.employee(b,dict(actor="Desk",action="join",text="桌面值守"))
        def tick():
            rt.write(state,b)
            staff.sync(state,b,None)
        tick()
        def start(*args):
            return subprocess.Popen([sys.executable,"-B",str(TEAM/"join.py"),"--wait",
                "--name","Desk","--seconds","10",*args,str(room)],stdout=subprocess.PIPE)
        def poll_until(proc,cond):
            try:
                for _ in range(60):
                    tick()
                    if cond():
                        return True
                    time.sleep(.2)
                return False
            finally:
                if proc.poll() is None and not cond():
                    proc.terminate()
                    proc.wait()
        first=start()
        assert poll_until(first,lambda:first.poll() is not None)
        result=json.loads(first.communicate()[0])
        check(result["status"]=="verify" and not staff.residents(b),"桌面等待：首次挑战未确认前不算在线")
        proc=start("--session",result["session"],"--confirm",result["confirm"])
        try:
            assert poll_until(proc,lambda:staff.residents(b)==["Desk"])
            check(proc.poll() is None,"桌面等待：确认后继续等待，不空转退出")
            check(staff.workload(b)["Desk"]["state"]=="idle","负载：已验证且无待办时空闲")
            staff.manager(b,"mention",dict(text="@Desk 核对新任务"))
            staff.manager(b,"mention",dict(text="@Desk 第二件"))
            tick()
            answer=json.loads(proc.communicate(timeout=8)[0])
            check(answer["status"]=="pending" and answer["tickets"]==[b["tickets"][-2]["id"]] and answer["queued"]==1,
                  "桌面等待：一次只返回第一项，后续排队")
            load=staff.workload(b)["Desk"]
            check(load["state"]=="busy" and load["current"]==answer["tickets"][0]
                  and load["queue"]==[b["tickets"][-1]["id"]],"负载：区分正在办理和排队工单")
            renew_cmd=answer.get("renew","")
            quoted_python = subprocess.list2cmdline([sys.executable]) if os.name=="nt" else shlex.quote(sys.executable)
            check(renew_cmd.startswith(quoted_python+" ") and "--renew" in renew_cmd
                  and answer["tickets"][0] in renew_cmd and result["session"] in renew_cmd,
                  "续跳：接单返回附带可直接后台执行的续跳命令")
            keeper=subprocess.Popen(renew_cmd if os.name=="nt" else shlex.split(renew_cmd),stdout=subprocess.DEVNULL)
            try:
                beat_file=room/"presence"/"member-Desk.json"
                seen=False
                for _ in range(50):
                    tick()
                    if rt.read(beat_file).get("current")==load["current"]:
                        seen=True
                        break
                    time.sleep(.2)
                check(seen and staff.workload(b)["Desk"]["state"]=="busy",
                      "续跳：办理期间代会话续报忙碌，不因沉默被判失联")
                staff.employee(b,dict(actor="Desk",id=load["current"],text="核对完毕"))
                check(staff.workload(b)["Desk"]["state"]=="queued","负载：上一项结束不误报下一项已开始")
                left=False
                for _ in range(160):
                    tick()
                    if keeper.poll() is not None:
                        left=True
                        break
                    time.sleep(.2)
                check(left,"续跳：工单收束后自行退出，不冒充还在工作")
            finally:
                if keeper.poll() is None:
                    keeper.terminate()
                    keeper.wait()
        finally:
            if proc.poll() is None:
                proc.terminate()
                proc.wait()
        file=room/"presence"/"member-Desk.json"
        old=rt.read(file)
        old["at"]="2000-01-01T00:00:00+00:00"
        rt.write(file,old)
        tick()
        check(not staff.residents(b) and not b["probes"],"桌面等待：心跳过期撤销验证")


def roundtable_unreadable_checks():
    """复核者拿不到交付物时必须如实退回，而不是让值守弃单、圆桌干等。"""
    root = Path(tempfile.mkdtemp(prefix="gm-rt-unread-"))
    try:
        room = root/"proj"/".task-center"/"employees"
        room.mkdir(parents=True)
        rid = uuid.uuid4().hex
        rroom = root/"proj"/".task-center"/"rounds"/rid
        for name in ("inbox", "receipts", "output"):
            (rroom/name).mkdir(parents=True)
        big = rroom/"output"/"1"/"big.txt"
        big.parent.mkdir(parents=True)
        big.write_text("x"*513000, encoding="utf-8")
        rt.write(rroom/"board.json", dict(
            id=rid, phase="check", round=1, members=["甲一","乙二"], panel=["甲一","乙二"],
            pending=["甲一"], writer="乙二", goal="测不可读交付", criteria=[], title="t",
            events=[dict(actor="乙二", phase="draft", round=1, files={"big.txt":"0"*64},
                         text="大交付", at=rt.clock())]))
        stop = threading.Event()
        received = []
        def coordinator():
            while not stop.is_set():
                for msg in (rroom/"inbox").glob("*.json"):
                    received.append(rt.read(msg))
                    rt.write((rroom/"receipts")/msg.name, {"status": "ok"})
                    msg.unlink()
                time.sleep(0.2)
        threading.Thread(target=coordinator, daemon=True).start()
        try:
            ok = joiner.serve_roundtable(str(room), "甲一", ["cmd", "/c", "exit", "1"],
                                         dict(rid=rid, phase="check", round=1,
                                              members=["甲一","乙二"], pending=["甲一"],
                                              panel=["甲一","乙二"], writer="乙二",
                                              goal="测不可读交付", criteria=[], title="t"))
        finally:
            stop.set()
        check(ok is True and received and received[0].get("verdict") == "change"
              and "无法读取交付物" in received[0]["text"],
              "圆桌：交付物超出复核通道时如实退回 change，而不是静默弃单")
    finally:
        shutil.rmtree(root, ignore_errors=True)


def main():
    scheduling_checks()
    office_checks(repair=True)
    web_checks()
    goal_checks()
    stage_checks()
    desktop_wait_checks()
    office_checks()
    managed_checks()
    check(staff.LIMIT == 3, "约定：每项工作最多三次交付，与 EMPLOYEE.md 一致")
    engine_checks()
    roundtable_unreadable_checks()
    memory_ctx_checks()
    worktree_checks()
    if not SERVICE.exists():
        print(f"缺少构建产物 {SERVICE}；B 段跳过，先 cargo build --bin graph-memory-service")
    else:
        e2e_checks()
    failed = [m for ok, m in results if not ok]
    print()
    print(f"{len(results) - len(failed)}/{len(results)} 通过")
    return 0 if not failed else 1


if __name__ == "__main__":
    PARSER = argparse.ArgumentParser()
    PARSER.add_argument("--keep", action="store_true")
    ARGS = PARSER.parse_args()
    sys.exit(main())
