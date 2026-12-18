"""全栈端到端演练（隔离环境）：真实 Rust 服务 + server.py 前门 + join.py --employee 值守 + 模拟 AI 员工。

两幕，对应上轮修过的真实问题：
  A. 分工按能力：主 AI 先把「读 calc.py 找缺陷」派给只回 JSON 的 sim-json → 引擎拒绝（回执报错、不建工单）；
     主 AI 收到拒绝后自纠，改派给能读文件的 sim-reader，sim-json 复核；交付→复核→验收→成果归档。
  B. 讨论→汇总→分工→交叉复核：多成员受控目标先 discuss（opinion→summary），
     summary 里派两人交叉复核，交付→复核→成果归档。

只读真实代码；数据/房间都在临时目录。跑完清理自己起的进程。
用法：python scripts/simulate-team-e2e.py
"""
import hashlib
import importlib.util
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
import uuid
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
TEAM = REPO / "scripts" / "team"
WEB = REPO / "web"

STUB = r'''
import json, os, sys
from pathlib import Path

ctx = json.loads(sys.stdin.read().strip().splitlines()[-1])
cur = ctx["current"]; kind = cur["kind"]; text = cur.get("text") or ""; me = cur["actor"]
people = list(ctx["people"]); others = [n for n in people if n != me]
state = Path(os.environ["SIM_STATE"]); state.mkdir(parents=True, exist_ok=True)

def once(key):
    p = state / (key + ".n")
    n = int(p.read_text()) + 1 if p.exists() else 1
    p.write_text(str(n))
    return n

review_assign = {
    "sim-reader": {
        "job": "只读审查 proj/calc.py 的缺陷，交付 calc_review.md 与 calc_summary.json",
        "criteria": ["指出至少 1 个真实缺陷并给出 文件:行号", "引用证据原文，不编造", "写明未验证的部分"],
        "deliverable": "files", "requires": ["read"], "reviewer": "sim-json",
    }
}
sales_assign = {
    "sim-json": {
        "job": "核对 sales.csv 的每行金额与总计，交付 summary.json",
        "criteria": ["总计金额正确并列出计算过程", "JSON 可解析且字段齐全"],
        "deliverable": "files", "reviewer": "sim-reader",
    },
    "sim-reader": {
        "job": "根据 sales.csv 与 summary.json 写结论与风险，交付 sales_report.md",
        "criteria": ["结论引用具体数字", "至少写一条风险或假设"],
        "deliverable": "files", "requires": ["read"], "reviewer": "sim-json",
    },
}

if kind == "plan":
    if "自纠" in text:
        n = once("plan-self-" + cur["id"])
        if n == 1:
            msg = {"text": "分工：把只读审查 calc.py 交给 sim-json。",
                   "assignments": {"sim-json": {
                       "job": "只读审查 calc.py 的缺陷",
                       "criteria": ["指出至少 1 个真实缺陷并给出 文件:行号"],
                       "deliverable": "files", "requires": ["read"]}}}
        else:
            msg = {"text": "分工：改派给能读文件的 sim-reader，由 sim-json 复核。", "assignments": review_assign}
    elif "讨论" in text:
        msg = {"text": "先听全员意见，再在汇总里分工。", "discuss": True}
    else:
        msg = {"text": "分工如下", "assignments": review_assign}
elif kind == "opinion":
    msg = {"text": "意见：先核对数据与边界条件（除零、负数、空值）再下结论；保留一条未验证项。分歧点：是否需要压力测试（本轮不做）。"}
elif kind == "summary":
    msg = {"text": "汇总：一致意见是先核对再下结论。保留分歧：是否做压力测试（本轮不做）。分工如下，每项带验收标准与复核人。", "assignments": sales_assign}
elif kind == "work":
    if cur.get("proactive"):
        msg = {"text": "已交付 inspection.md。", "files": {
            "inspection.md": "# 巡检报告\n\n已对照原目标与交付文件核对：calc_review.md 与 calc_summary.json 一致，证据可复核。\n\n## 发现\n- 建议：给 ratio 增加除零处理，discount 校验 pct 范围。\n\n## 未覆盖\n- 未运行测试。\n"}}
    elif "calc.py" in text or "calc_review" in text:
        msg = {"text": "已交付 calc_review.md 与 calc_summary.json。", "files": {
            "calc_review.md": "## calc.py 审查\n\n1. 文件:行号 calc.py:3 —— ratio 未检查除零：b==0 时抛 ZeroDivisionError。\n2. 文件:行号 calc.py:7 —— discount 未校验 pct 范围，pct<0 会加价。\n\n未验证：未运行测试，仅静态阅读。\n",
            "calc_summary.json": "{\"file\": \"calc.py\", \"issues\": [{\"line\": 3, \"kind\": \"divide-by-zero\"}, {\"line\": 7, \"kind\": \"range\"}], \"unverified\": [\"未运行测试\"]}\n",
        }}
    elif "sales_report" in text:
        msg = {"text": "已交付 sales_report.md。", "files": {
            "sales_report.md": "## 销售核对结论\n\n- 两行金额合计：20 + 5 = **25**。\n- 风险：样本只有 2 行，单价口径未说明是否含税。\n",
        }}
    else:
        msg = {"text": "已交付 summary.json。", "files": {
            "summary.json": "{\"rows\": [{\"sku\": \"A\", \"qty\": 2, \"price\": 10, \"amount\": 20}, {\"sku\": \"B\", \"qty\": 1, \"price\": 5, \"amount\": 5}], \"total\": 25}\n",
        }}
elif kind == "review":
    crit = cur.get("criteria") or []
    proof = ["已逐条核对：" + c for c in crit] if crit else ["已核对交付与证据"]
    msg = {"text": "对照验收标准逐条核对，交付与证据一致，通过。", "verdict": "pass", "proof": proof}
else:
    msg = {"text": "收到：" + text}
print(json.dumps(msg, ensure_ascii=False))
'''


def load_verify_team():
    spec = importlib.util.spec_from_file_location("vt", REPO / "scripts" / "verify-team.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def main() -> int:
    vt = load_verify_team()
    root = Path(tempfile.mkdtemp(prefix="gm-sim-team-"))
    data = root / "data"
    proj = root / "proj"
    proj.mkdir(parents=True)
    (proj / "calc.py").write_text(
        "def ratio(a, b):\n    return a / b\n\n\ndef discount(price, pct):\n    return price * (1 - pct / 100)\n",
        encoding="utf-8",
    )
    (proj / "sales.csv").write_text("sku,qty,price\nA,2,10\nB,1,5\n", encoding="utf-8")
    stub = root / "stub.py"
    stub.write_text(STUB, encoding="utf-8")
    sim_state = root / "sim-state"
    sim_state.mkdir()

    saved = {k: os.environ.get(k) for k in ("GM_STAFF_TOOLS", "GM_STAFF_NO_WINDOW", "PYTHONIOENCODING")}
    os.environ["PYTHONIOENCODING"] = "utf-8"
    os.environ["GM_STAFF_NO_WINDOW"] = "1"
    front = None
    runners = []
    names = ["sim-lead", "sim-reader", "sim-json"]
    room = proj / ".task-center" / "employees"

    def state(pid):
        return front.call("/staff/state", {"project_id": pid})

    def wait_for(fn, timeout=120, label=""):
        deadline = time.time() + timeout
        last = None
        while time.time() < deadline:
            try:
                got = fn()
            except Exception as exc:  # noqa: BLE001
                last = exc
                got = None
            if got:
                return got
            time.sleep(1.5)
        print(f"TIMEOUT 等待 {label}（最后错误：{last}）")
        return None

    def start(name, role):
        env = dict(os.environ, GM_STUB_ACTOR=name, SIM_STATE=str(sim_state), GM_DATA_DIR=str(data))
        log = open(root / f"{name}.log", "wb")
        proc = subprocess.Popen(
            [sys.executable, "-B", str(TEAM / "join.py"), "--employee", "--name", name,
             "--limit", "0", "--role", role, str(room), "--", sys.executable, "-B", str(stub)],
            stdout=log, stderr=subprocess.STDOUT, env=env,
        )
        runners.append((proc, log))
        return proc

    def declare(name, caps, text):
        msg = {"action": "capability", "actor": name, "capabilities": caps, "text": text}
        fn = room / "inbox" / (uuid.uuid4().hex + ".json")
        fn.write_text(json.dumps(msg, ensure_ascii=False), encoding="utf-8")

    try:
        front = vt.Front(data, TEAM)
        made = front.call("/api/v2/projects/import", {"path": str(proj)})
        pid = made["project_id"]
        print(f"项目：{pid}  工作区：{proj}")
        st = front.call("/staff/create", {"project_id": pid})
        print(f"团队：{st.get('entry')}")

        start("sim-lead", "主 AI · 能读文件、能跑命令")
        wait_for(lambda: "sim-lead" in state(pid).get("people", {}), 60, "sim-lead 入职")
        start("sim-reader", "审查员 · 能读文件、能跑命令")
        wait_for(lambda: len(state(pid).get("people", {})) >= 2, 60, "sim-reader 入职")
        start("sim-json", "汇总员 · 只回 JSON，读不到文件")
        wait_for(lambda: len(state(pid).get("people", {})) >= 3, 60, "sim-json 入职")
        print(f"成员：{list(state(pid).get('people', {}).keys())}")

        declare("sim-lead", {"read": True, "run": True, "write": False}, "主 AI：能读项目文件与跑命令")
        declare("sim-reader", {"read": True, "run": True, "write": False}, "审查员：能读项目文件与跑命令")
        wait_for(lambda: (state(pid).get("capabilities") or {}).get("sim-reader", {}).get("read") is True, 30, "能力声明")
        caps = state(pid).get("capabilities", {})
        print("能力声明：" + "；".join(f"{n} read={c.get('read')} run={c.get('run')} write={c.get('write')}" for n, c in caps.items()))

        # ---------- 幕 A：能力拦截 + 自纠 ----------
        print("\n=== 幕 A：派工给不能读文件的成员 → 应被拒；主 AI 自纠后走通 ===")
        front.call("/staff/plan", {"project_id": pid, "managed": True,
                                   "text": "【演练·自纠】只读审查 proj/calc.py 的缺陷，给出 文件:行号与证据，交付文件。"})
        # 等着两件事：拒绝出现在值守日志里；然后 plan 被再次处理并派出 work
        deadline = time.time() + 150
        rejected = False
        work_a = None
        while time.time() < deadline:
            st = state(pid)
            tickets = st.get("tickets", [])
            plan = next((t for t in tickets if t["kind"] == "plan" and "自纠" in (t.get("text") or "")), None)
            if work_a is None:
                work_a = next((t for t in tickets if t["kind"] == "work" and "calc.py" in (t.get("text") or "")), None)
            if plan and plan.get("assignments") and any("calc.py" in a.get("job", "") for a in plan["assignments"].values()):
                rejected = True if not rejected else rejected
            if work_a and work_a.get("status") == "accepted":
                break
            time.sleep(2)
        log_a = (root / "sim-lead.log").read_text(encoding="utf-8", errors="replace")
        reject_lines = [l for l in log_a.splitlines() if "不能" in l and ("读取" in l or "能力" in l or "工单" in l)]
        st = state(pid)
        tickets = st.get("tickets", [])
        plan = next((t for t in tickets if t["kind"] == "plan" and "自纠" in (t.get("text") or "")), None)
        work_a = next((t for t in tickets if t["kind"] == "work" and "calc.py" in (t.get("text") or "")), None)
        review_a = next((t for t in tickets if t["kind"] == "review" and work_a and t.get("parent") == work_a["id"]), None)
        print("拒绝日志：" + (reject_lines[0] if reject_lines else "（没抓到）"))
        print("plan 状态：", plan.get("status") if plan else None,
              "| assignments:", list((plan or {}).get("assignments", {}).keys()),
              "| work:", work_a.get("status") if work_a else None,
              "| actor:", work_a.get("actor") if work_a else None,
              "| reviewer:", (work_a or {}).get("reviewer"))
        print("review：", review_a.get("actor") if review_a else None,
              "verdict=", review_a.get("verdict") if review_a else None,
              "author=", review_a.get("author") if review_a else None)
        print("成果数：", len(st.get("results", [])))

        # ---------- 幕 B：讨论 → 汇总 → 交叉复核 ----------
        print("\n=== 幕 B：多人受控目标先讨论，再分工与交叉复核 ===")
        front.call("/staff/plan", {"project_id": pid, "managed": True,
                                   "text": "【演练·讨论】核对 sales.csv 的每行金额与总计并写结论，需要两位执行人，交付文件。"})
        deadline = time.time() + 180
        while time.time() < deadline:
            st = state(pid)
            results = st.get("results", [])
            if len(results) >= 3:
                break
            time.sleep(2)
        st = state(pid)
        tickets = st.get("tickets", [])
        plan_b = next((t for t in tickets if t["kind"] == "plan" and "讨论" in (t.get("text") or "")), None)
        opinions = [t for t in tickets if t["kind"] == "opinion"]
        summary_b = next((t for t in tickets if t["kind"] == "summary"), None)
        works_b = [t for t in tickets if t["kind"] == "work" and ("sales" in (t.get("text") or "") or "结论" in (t.get("text") or ""))]
        reviews_b = [t for t in tickets if t["kind"] == "review" and t.get("parent") in {w["id"] for w in works_b}]
        print("plan:", plan_b.get("status") if plan_b else None,
              "| 议题组 opinion 数：", len({t["group"] for t in opinions}),
              "| opinion 状态：", sorted({t["status"] for t in opinions}))
        print("summary:", summary_b.get("status") if summary_b else None,
              "| assignments:", list((summary_b or {}).get("assignments", {}).keys()))
        for w in works_b:
            print(f"  work {w['actor']:10s} status={w['status']:8s} reviewer={w.get('reviewer')} deliverable={w.get('deliverable')}")
        for r in reviews_b:
            print(f"  review {r['actor']:10s} status={r['status']:6s} author={r.get('author')} reviewer={r.get('reviewer')} verdict={r.get('verdict')}")

        # ---------- 成果与落盘 ----------
        print("\n=== 成果 ===")
        st = state(pid)
        results = st.get("results", [])
        for r in results:
            files = ", ".join(f"{f['name']}({f['bytes']}B,{f['sha256'][:8]}…)" for f in r.get("files", []))
            print(f"  {r['release']}  作者={r['author']} 验收人={r['reviewer']} delivery={r['delivery']} files=[{files}]")
        ok_disk = True
        for r in results:
            d = room / "results" / r["release"]
            m = room / "results" / (r["release"] + ".json")
            if not d.is_dir() or not m.is_file():
                ok_disk = False
                continue
            for f in r.get("files", []):
                p = d / f["name"]
                if not p.is_file() or hashlib.sha256(p.read_bytes()).hexdigest() != f["sha256"]:
                    ok_disk = False
        print("落盘校验（目录/清单/文件 sha256）：", "OK" if ok_disk and len(results) >= 3 else "有缺失")
        print("results 目录：", sorted(p.name for p in (room / "results").iterdir()) if (room / "results").is_dir() else "（不存在）")

        # ---------- 截图（团队页）----------
        # 团队页会开 SSE 长连接，--virtual-time-budget 等不到网络空闲。
        # 用本地代理转发到前门，把 /staff/events 直接 503，并在页面里禁掉 EventSource，
        # 让它走 3 秒轮询兜底（与 verify-team-ui.py 同样的办法）。
        try:
            import http.server
            import threading
            import urllib.error
            import urllib.request

            fb = front.base.rstrip("/")
            class _Proxy(http.server.BaseHTTPRequestHandler):
                def log_message(self, *a):
                    pass
                def _send(self, code, data, ctype="application/json"):
                    self.send_response(code)
                    self.send_header("Content-Type", ctype)
                    self.send_header("Content-Length", str(len(data)))
                    self.end_headers()
                    self.wfile.write(data)
                def _forward(self, method):
                    if self.path.startswith("/staff/events"):
                        return self._send(503, b"{}")
                    length = int(self.headers.get("Content-Length") or 0)
                    body = self.rfile.read(length) if length else None
                    req = urllib.request.Request(fb + self.path, data=body, method=method, headers={
                        "Content-Type": self.headers.get("Content-Type", "application/json"),
                        "Origin": fb})
                    try:
                        with urllib.request.urlopen(req, timeout=30) as r:
                            return self._send(r.status, r.read(), r.headers.get("Content-Type", "application/json"))
                    except urllib.error.HTTPError as e:
                        return self._send(e.code, e.read())
                def do_GET(self):
                    path = self.path.split("?")[0]
                    if path in ("/", "/index.html"):
                        html = (WEB / "index.html").read_text(encoding="utf-8")
                        html = html.replace("<!-- project-roundtable -->",
                                            '<script>window.EventSource=function(){throw new Error("sse off in sim");};</script>'
                                            '<script src="staff.js"></script><script src="roundtable.js"></script>')
                        return self._send(200, html.encode("utf-8"), "text/html; charset=utf-8")
                    if path in ("/app.js", "/app.css", "/staff.js", "/roundtable.js"):
                        p = WEB / path[1:]
                        return self._send(200, p.read_bytes(),
                                          "text/javascript" if path.endswith(".js") else "text/css")
                    return self._forward("GET")
                def do_POST(self):
                    return self._forward("POST")

            proxy = http.server.ThreadingHTTPServer(("127.0.0.1", 0), _Proxy)
            threading.Thread(target=proxy.serve_forever, daemon=True).start()
            pbase = f"http://127.0.0.1:{proxy.server_port}"
            chrome = None
            for c in (r"C:\Program Files\Google\Chrome\Application\chrome.exe",
                      r"C:\Program Files (x86)\Google\Chrome\Application\chrome.exe"):
                if Path(c).is_file():
                    chrome = c
                    break
            shot_dir = REPO / "artifacts" / "team-sim"
            shot_dir.mkdir(parents=True, exist_ok=True)
            shot = shot_dir / "sim-team-1440.png"
            if chrome:
                r = subprocess.run([chrome, "--headless=new", "--no-sandbox", "--disable-gpu", "--disable-crash-reporter",
                                    f"--user-data-dir={root / 'chrome'}", "--hide-scrollbars", "--window-size=1440,1300",
                                    "--virtual-time-budget=25000", f"--screenshot={shot}",
                                    f"{pbase}/#/p/{pid}/staff"], capture_output=True, timeout=120)
                print("截图：", shot, shot.is_file(), "rc=", r.returncode)
            else:
                print("找不到 Chrome，跳过截图")
            proxy.shutdown()
        except Exception as exc:  # noqa: BLE001
            print("截图失败（不影响结论）：", exc)
        # 整理结论
        problems = []
        if not reject_lines:
            problems.append("幕 A 没抓到能力拦截的拒绝日志")
        if not work_a or work_a.get("actor") != "sim-reader" or work_a.get("status") != "accepted":
            problems.append("幕 A 改派后未验收通过")
        if not review_a or review_a.get("actor") == work_a.get("actor"):
            problems.append("幕 A 复核人不应是作者")
        if len(results) < 3:
            problems.append(f"成果数应至少 3，实际 {len(results)}")
        if not ok_disk:
            problems.append("成果落盘校验失败")
        if not (summary_b and plan_b and opinions):
            problems.append("幕 B 讨论/汇总链不完整")
        print("\n结论：" + ("全部符合预期" if not problems else "有问题：" + "；".join(problems)))
        return 0 if not problems else 1
    finally:
        for proc, log in runners:
            try:
                proc.terminate()
                proc.wait(timeout=5)
            except Exception:
                try:
                    proc.kill()
                except Exception:
                    pass
            try:
                log.close()
            except Exception:
                pass
        if front is not None:
            try:
                front.stop()
            except Exception:
                pass
        # 清理本次起的值守进程（按房间路径精确匹配，不误伤）
        try:
            out = subprocess.run(["powershell", "-NoProfile", "-NonInteractive", "-Command",
                                  "Get-CimInstance Win32_Process -Filter \"Name='python.exe'\" | ForEach-Object { \"$($_.ProcessId)`t$($_.CommandLine)\" }"],
                                 capture_output=True, timeout=30).stdout.decode("utf-8", "replace")
            for line in out.splitlines():
                if "\t" in line and "join.py" in line and str(room) in line:
                    pid_s = line.split("\t")[0]
                    subprocess.run(["taskkill", "/PID", pid_s, "/F"], capture_output=True)
        except Exception:
            pass
        if "--keep" not in sys.argv and not locals().get("problems"):
            shutil.rmtree(root, ignore_errors=True)
        else:
            print("保留目录（排查用）：", root)


if __name__ == "__main__":
    sys.exit(main())
