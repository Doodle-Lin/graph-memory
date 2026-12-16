"""AI 员工功能的验收脚本：协议引擎、跨任务值守、主 AI 派工、成果验收。

A 段直测 staff.py 状态机与对抗输入；B 段真起 Rust 服务与 Python 前门，
用 join.py --employee 驱动一个假终端 CLI，从入职一路跑到任务日志回写，再补一条
协作（roundtable）的最小链路，保证"克隆下来就有人管这块"。
用法：python scripts/verify-team.py [--keep]
退出码：0 全过；1 有失败。
"""
import argparse
import json
import shutil
import socket
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.request
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
TEAM = REPO / "scripts" / "team"
SERVICE = REPO / "src-tauri" / "target" / "debug" / "graph-memory-service.exe"
sys.path.insert(0, str(TEAM))
import roundtable as rt  # noqa: E402
import staff  # noqa: E402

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
    root = Path(tempfile.mkdtemp(prefix="gm-team-engine-"))
    try:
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
        check(raises(lambda: staff.employee(b, {"actor": "alice", "id": plan["id"], "text": "方案"}),
                     "需要 assignments"), "派工：规划不带分工也不开讨论，被拒绝")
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
    finally:
        shutil.rmtree(root, ignore_errors=True)


# ---------------------------------------------------------------- B 段：端到端
STUB = r"""
import json, sys
ctx = json.loads(sys.stdin.read().strip().splitlines()[-1])
cur = ctx["current"]
me = cur["actor"]
others = [n for n in ctx["people"] if n != me]
kind, text = cur["kind"], cur["text"]
if kind == "plan":
    if "只讨论" in text:
        msg = {"text": "先听意见", "discuss": True}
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


class Front:
    """Python 前门（server.py）+ Rust 任务服务的组合，负责 /staff/* 与 /roundtable/*。"""

    def __init__(self, data_dir):
        data_dir.mkdir(parents=True, exist_ok=True)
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
        self.rust = rust
        self.port = free_port()
        self.proc = subprocess.Popen([sys.executable, str(TEAM / "server.py"), "--data-dir", str(data_dir),
                                      "--port", str(self.port), "--no-browser"],
                                     stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
        self.base = self.proc.stdout.readline().decode("utf-8", "replace").strip()
        for _ in range(60):
            try:
                self.call("/staff/state", {"project_id": "none"})
                return
            except Exception:
                time.sleep(0.5)
        raise RuntimeError("Python 前门没起来：" + self.base)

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
        self.rust.terminate()
        for p in (self.proc, self.rust):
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
    try:
        front = Front(root / "data")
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

        def run(name):
            runners.append(subprocess.Popen(
                [sys.executable, "-B", str(TEAM / "join.py"), "--employee", "--name", name,
                 str(room), "--", sys.executable, "-B", str(stub)],
                stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True,
                encoding="utf-8", errors="replace"))

        run("staffA")
        wait(lambda: "staffA" in staff_state().get("people", {}), 30, "staffA 入职")
        run("staffB")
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

        front.call("/staff/plan", {"project_id": pid, "text": "做丙功能，升级处理"})
        work = wait(lambda: next((t for t in staff_state()["tickets"] if t["kind"] == "work"
                                  and t["status"] == "decision"), None), 120, "升级转人工")
        check(bool(work.get("reason")), "升级：主 AI 判争议后任务转人工裁决")
        front.call("/staff/resolve", {"project_id": pid, "id": work["id"], "accept": True,
                                      "text": "人工采纳样例"})
        work = next(t for t in staff_state()["tickets"] if t["id"] == work["id"])
        check(work["status"] == "accepted" and work.get("decision") == "人工采纳样例",
              "裁决：发起人可以采纳或终止，理由留档")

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
        wait(lambda: len(front.call("/roundtable/state", {"project_id": pid})["members"]) == 2,
             30, "提案登记")
        front.call("/roundtable/begin", {"project_id": pid, "id": rid})
        check(wait(lambda: front.call("/roundtable/state", {"project_id": pid}).get("phase"),
                   30, "互评阶段") == "review", "协作：两份提案收齐后进入互评")
        front.call("/roundtable/stop", {"project_id": pid, "id": rid})
        check(front.call("/roundtable/state", {"project_id": pid})["phase"] == "stopped",
              "协作：发起人可以直接终止")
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
                if p.returncode not in (0, 1):
                    print("值守进程异常退出：", out[-2000:] if out else "")
        if not ARGS.keep:
            shutil.rmtree(root, ignore_errors=True)


def main():
    check(staff.LIMIT == 3, "约定：每项工作最多三次交付，与 EMPLOYEE.md 一致")
    engine_checks()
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
