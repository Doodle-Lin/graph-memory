"""AI 员工页（web/staff.js）界面与按钮验收：隔离服务 + headless Chrome。

不碰真实 .task-center，不依赖 8752 或在跑的任务服务：
- 进程内起 scripts/team/server.py 的 Handler，数据目录与员工房间都是临时目录；
- os.startfile 被替换成记录器，绝不真的弹资源管理器；
- 页面通过临时路由 /__h 加载，禁用 EventSource 以便 --dump-dom 在虚拟时间内结束；
- 每个场景直接写出一份 state（走真实引擎的 create/join/release/results 生成，
  旧字段场景则手写旧看板），页面经 /staff/state 读回。
用法：
    python scripts/verify-team-ui.py                 # 全部断言
    python scripts/verify-team-ui.py --only empty     # 只跑某场景（反向验证用）
    python scripts/verify-team-ui.py --shots          # 额外截 1440 / 900 宽截图到 artifacts/team-ui/
退出码：0 全过；1 有失败。
"""
from __future__ import annotations

import argparse
import copy
import hashlib
import html
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import threading
import time
from datetime import datetime, timedelta
from http.server import ThreadingHTTPServer
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
TEAM = REPO / "scripts" / "team"
sys.path.insert(0, str(TEAM))
sys.path.insert(0, str(REPO / "scripts"))
import ui_harness  # noqa: E402
import evidence  # noqa: E402
import office  # noqa: E402
import roundtable as rt  # noqa: E402
import staff  # noqa: E402
import server as team_server  # noqa: E402

RESULTS = []
ONLY = []
KEEP = False
WORK = None
PAGES = {}
FOLDERS = []
SPAWNED = []


def check(ok, msg):
    RESULTS.append((bool(ok), msg))
    print(("PASS  " if ok else "FAIL  ") + msg, flush=True)


def tid(label):
    return hashlib.md5(("team-ui:" + label).encode("utf-8")).hexdigest()


NOW = datetime.now().astimezone()


def ago(seconds):
    return (NOW - timedelta(seconds=seconds)).isoformat(timespec="seconds")


# --------------------------------------------------------------- 隔离服务与浏览器
def build_page(body="", early="", auto_open=False, auto_package=False):
    index = (REPO / "web" / "index.html").read_text(encoding="utf-8")
    head = (
        "<script>window.__earlyErrors=[];"
        "window.addEventListener('error',function(e){window.__earlyErrors.push((e.message||'')+' @'+(e.filename||'').split('/').pop()+':'+e.lineno);});"
        "window.addEventListener('unhandledrejection',function(e){window.__earlyErrors.push('rejection: '+(e.reason&&e.reason.message));});"
        "</script>"
    )
    index = index.replace("<head>", "<head>" + head)
    index = index.replace(
        "<!-- project-roundtable -->",
        '<script>window.EventSource=function(){throw new Error("SSE off in test");};</script>'
        '<script src="staff.js"></script><script src="roundtable.js"></script>',
    )
    if auto_open:
        auto = (
            "<script>var __n=0;var __iv=setInterval(function(){var b=document.getElementById('openResults');"
            "if(b){clearInterval(__iv);b.click();}else if(++__n>80){clearInterval(__iv);}},80);</script>"
        )
        index = index.replace("</body>", auto + "</body>")
    if auto_package:
        auto = (
            "<script>var __pk=0;var __piv=setInterval(function(){var b=document.getElementById('openPackage');"
            "if(b){clearInterval(__piv);b.click();var __pk2=0;var __piv2=setInterval(function(){"
            "var a=document.getElementById('assemblePackage');if(a){clearInterval(__piv2);a.click();}"
            "else if(++__pk2>120){clearInterval(__piv2);}},60);}"
            "else if(++__pk>100){clearInterval(__piv);}},60);</script>"
        )
        index = index.replace("</body>", auto + "</body>")
    if body:
        index = index.replace("</body>", ui_harness.wrap(body) + "</body>")
    return index


class Handler(team_server.Handler):
    def dispatch(self):
        path = self.path.split("?")[0]
        if path in PAGES:
            return self.send(PAGES[path].encode("utf-8"), 200, "text/html")
        # 员工页不依赖任务库；给 app.js 一个空但成功的读接口，页面顶部才显示「已连接」
        # 而不是「演示数据」。不提供任何写接口（只认下面这几个只读路径）。
        if path in STUB_API and self.command in ("GET", "POST"):
            if self.command == "POST":
                try:
                    self.rfile.read(int(self.headers.get("Content-Length", "0")))
                except Exception:  # noqa: BLE001 - 桩服务不关心请求体
                    pass
            return self.send(STUB_API[path])
        return super().dispatch()


STUB_API = {
    "/api/v2/projects": {"projects": []},
    "/api/v2/tasks/list": {"tasks": []},
    "/api/v2/report": {"entries": []},
    "/api/v2/activity": {"gaps": [], "sessions": []},
    "/api/v2/doctor": {"ok": True, "checks": []},
}


def patch_environment():
    global WORK
    WORK = Path(tempfile.mkdtemp(prefix="gm-team-ui-"))
    os.environ["GM_STAFF_NO_WINDOW"] = "1"

    # 记录 folder 动作，绝不真的弹资源管理器。
    os.startfile = lambda path: FOLDERS.append(str(path))

    # 记录一键入职拉起的 join.py 进程，场景结束后清理。
    bad = WORK / "not-an-exe.txt"
    bad.write_text("not executable", encoding="utf-8")
    ok_tool = {"id": "ok", "label": "验收桩", "hint": "验收注入的假工具",
               "path": sys.executable, "argv": [sys.executable, "-c", "pass"]}
    bad_tool = {"id": "bad", "label": "坏工具", "hint": "验收注入启动失败的假工具",
                "path": str(bad), "argv": [str(bad)]}
    ghost_tool = {"id": "ghost", "label": "幽灵", "hint": "本机没有这个工具",
                  "path": str(WORK / "no-such-tool.exe"), "argv": [sys.executable]}
    os.environ["GM_STAFF_TOOLS"] = json.dumps([ok_tool, bad_tool, ghost_tool], ensure_ascii=False)

    # 启动失败路径：不真的去拉起一个必然失败的进程，而是在 hire 处注入服务端错误，
    # 验证前端把错误显示出来并恢复按钮（ok 工具仍会真的拉起 join.py，场景结束清理）。
    real_hire = staff.hire

    def flaky_hire(b, tool_id):
        if tool_id == "bad":
            raise ValueError("启动值守失败：验收注入的启动失败")
        return real_hire(b, tool_id)

    staff.hire = flaky_hire

    orig = subprocess.Popen

    def tracked(*args, **kwargs):
        proc = orig(*args, **kwargs)
        try:
            argv = args[0] if args else kwargs.get("args")
            if isinstance(argv, (list, tuple)) and any("join.py" in str(x) for x in argv):
                SPAWNED.append(proc)
        except Exception:  # noqa: BLE001 - 记录失败不影响启动
            pass
        return proc

    subprocess.Popen = tracked


def kill_spawned():
    for proc in SPAWNED:
        try:
            if proc.poll() is None:
                proc.terminate()
                try:
                    proc.wait(timeout=3)
                except Exception:  # noqa: BLE001
                    proc.kill()
        except Exception:  # noqa: BLE001
            pass
    SPAWNED.clear()


def start_server():
    team_server.data = WORK / "data"
    team_server.data.mkdir(parents=True, exist_ok=True)
    team_server.cache = WORK / "scenarios" / "boot" / "roundtable"
    team_server.cache.mkdir(parents=True, exist_ok=True)
    team_server.errors = {}
    httpd = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    team_server.address = "127.0.0.1:%d" % httpd.server_port
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    return httpd


def run_chrome(html_text, name, window_size="1440,1000", budget=22000, dump=True, shot_path=None):
    PAGES["/__h"] = html_text
    url = "http://%s/__h#/team" % team_server.address
    profile = WORK / "chrome" / (name + "-" + str(time.time_ns()))
    args = [
        ui_harness.find_chrome(), "--headless=new", "--no-sandbox", "--disable-gpu",
        "--disable-crash-reporter", "--force-device-scale-factor=1",
        f"--user-data-dir={profile}", f"--window-size={window_size}",
        f"--virtual-time-budget={budget}",
    ]
    if dump:
        args += ["--dump-dom", url]
    else:
        args += [f"--screenshot={shot_path}", url]
    proc = subprocess.run(args, capture_output=True, text=True, encoding="utf-8",
                          errors="replace", timeout=180)
    if not dump:
        return proc.returncode, ""
    out = proc.stdout or ""
    marker = re.search(re.escape(ui_harness.MARKER) + r"\s*END(.*?)</div>", out, re.S)
    if not marker:
        marker = re.search(re.escape(ui_harness.MARKER) + r"(.*?)</div>", out, re.S)
    block = html.unescape(marker.group(1)) if marker else ""
    lines = [line.strip() for line in block.splitlines() if line.strip().startswith(("PASS", "FAIL"))]
    if not lines:
        lines = ["FAIL  没有拿到断言结果（Chrome rc=%s，页面可能没加载）" % proc.returncode]
    return proc.returncode, "\n".join(lines)


COMMON_JS = r"""
var copied=[], toasts=[], downloads=[], blobs=[];
var __origCreate=URL.createObjectURL.bind(URL);
var __origClick=HTMLAnchorElement.prototype.click;
URL.createObjectURL=function(b){blobs.push(b);return __origCreate(b);};
HTMLAnchorElement.prototype.click=function(){if(this.download)downloads.push({name:this.download});else __origClick.call(this);};
try{Object.defineProperty(navigator,"clipboard",{value:{writeText:function(t){copied.push(String(t));return Promise.resolve();}},configurable:true});}catch(e){}
window.prompt=function(msg,t){copied.push(String(t));return null;};
function qa(sel,root){return Array.prototype.slice.call((root||document).querySelectorAll(sel));}
function tx(el){return el?String(el.textContent||"").replace(/\s+/g," ").trim():"";}
function qtxt(sel,root){return tx((root||document).querySelector(sel));}
function has(sel,needle,root){return qtxt(sel,root).indexOf(needle)>=0;}
function lastToast(){return toasts.length?toasts[toasts.length-1]:"";}
try{var __tel=document.getElementById("toast");if(__tel){new MutationObserver(function(){var s=__tel.textContent||"";if(__tel.classList.contains("on")&&s&&lastToast()!==s)toasts.push(s);}).observe(__tel,{childList:true,characterData:true,subtree:true,attributes:true,attributeFilter:["class"]});}}catch(e){}
function waitToast(part,ms){return until(function(){return lastToast().indexOf(part)>=0;},ms||4000);}
async function click(sel){var el=typeof sel==="string"?q(sel):sel;if(!el)throw new Error("找不到元素 "+sel);el.click();await wait(90);return el;}
function findBtn(root,needle){return qa("button",root).find(function(b){return tx(b).indexOf(needle)>=0;});}
function errorsOk(){var errs=window.__earlyErrors||[];ok(errs.length===0,"页面没有脚本错误"+(errs.length?"："+errs.join(" | "):""));}
"""


def run_scenario(name, js_body, seed, window_size="1440,1000", budget=22000):
    cache = WORK / "scenarios" / name / "roundtable"
    cache.mkdir(parents=True, exist_ok=True)
    team_server.cache = cache
    team_server.errors = {}
    FOLDERS.clear()
    kill_spawned()
    ids = seed(cache) or {}
    body = COMMON_JS + "\nvar IDS=" + json.dumps(ids, ensure_ascii=False) + ";\n" + js_body
    _, block = run_chrome(build_page(body), name + "-harness", window_size, budget)
    for line in block.splitlines():
        if line.startswith(("PASS", "FAIL")):
            check(line.startswith("PASS"), line.split("  ", 1)[-1])
    return list(FOLDERS), ids, block


def shot(name, seed, filename, window_size="1440,1400", open_results=False, wait_ms=9000):
    cache = WORK / "scenarios" / ("shot-" + name) / "roundtable"
    cache.mkdir(parents=True, exist_ok=True)
    team_server.cache = cache
    FOLDERS.clear()
    kill_spawned()
    seed(cache)
    out = REPO / "artifacts" / "team-ui" / filename
    out.parent.mkdir(parents=True, exist_ok=True)
    page = build_page("", auto_open=open_results)
    rc, _ = run_chrome(page, "shot-" + name, window_size, wait_ms, dump=False, shot_path=str(out))
    ok = out.is_file() and out.stat().st_size > 8000
    check(ok, f"截图 {filename}（rc={rc}，{out.stat().st_size if out.is_file() else 0} 字节）")


def shot_package(seed, filename, window_size="1440,1200", wait_ms=12000):
    """打开「整理交付包」并点整理，截交付包弹层。"""
    cache = WORK / "scenarios" / "shot-package" / "roundtable"
    cache.mkdir(parents=True, exist_ok=True)
    team_server.cache = cache
    FOLDERS.clear()
    kill_spawned()
    seed(cache)
    out = REPO / "artifacts" / "team-ui" / filename
    out.parent.mkdir(parents=True, exist_ok=True)
    page = build_page("", auto_package=True)
    rc, _ = run_chrome(page, "shot-package", window_size, wait_ms, dump=False, shot_path=str(out))
    ok = out.is_file() and out.stat().st_size > 8000
    check(ok, f"截图 {filename}（rc={rc}，{out.stat().st_size if out.is_file() else 0} 字节）")


# ---------------------------------------------------------------------- 场景数据
CAP_ALL = {"read": True, "run": True, "write": True}
CAP_CHAT = {"read": False, "run": False, "write": False}


def fresh_team(cache, members):
    root = cache / "personal"
    root.mkdir(parents=True, exist_ok=True)
    b = staff.create("personal", root)
    for name, role, caps in members:
        msg = {"action": "join", "actor": name, "text": role}
        if caps is not None:
            msg["capabilities"] = caps
        staff.employee(b, msg)
    return b, staff.room(b)


def write_state(cache, b):
    rt.write(cache / "employees-personal.json", b)


def seed_empty(cache):
    b, _ = fresh_team(cache, [
        ("alice", "主 AI · 规划与验收", CAP_ALL),
        ("bob", "只回文本的成员（不能读写文件）", CAP_CHAT),
        ("carol", "执行成员", CAP_ALL),
    ])
    b["results"] = []
    write_state(cache, b)
    return {"alice": "alice", "bob": "bob", "carol": "carol"}


def seed_create(cache):
    # 不写 state：页面应显示「创建员工入口」，点击后由真实 create 动作建出空团队。
    return {}


def seed_legacy(cache):
    """旧看板：没有 results / capabilities / assignments / assignedBy / reviewer 等新字段。"""
    b, room = fresh_team(cache, [
        ("alice", "主 AI", None),
        ("bob", "执行成员", None),
    ])
    b.pop("capabilities", None)
    b.pop("results", None)
    plan, work, review = tid("old-plan"), tid("old-work"), tid("old-review")
    t1, t2, t3 = ago(3600), ago(3500), ago(3400)
    b["tickets"] = [
        dict(id=plan, actor="alice", kind="plan", text="写一份发布检查清单", task="", group=plan,
             parent="", attempt=1, status="done", at=t1, updated=t1,
             reply="直接分给 bob：写一份发布检查清单。"),
        dict(id=work, actor="bob", kind="work", text="写一份发布检查清单", task="", group=work,
             parent=plan, attempt=1, status="accepted", at=t2, updated=t2,
             reply="检查清单：1. 备份 2. 回滚演练 3. 冒烟。",
             decision="清单完整，通过。", criteria=["包含回滚步骤"]),
        dict(id=review, actor="alice", kind="review", text="写一份发布检查清单", task="", group=work,
             parent=work, attempt=1, status="done", at=t3, updated=t3, verdict="pass",
             reply="已逐条核对，通过。", criteria=["包含回滚步骤"], proof=["含备份、回滚演练、冒烟三步"]),
    ]
    b["events"].append(dict(actor="项目发起人", text="人工采纳 · 清单完整", at=t3))
    write_state(cache, b)
    return {"plan": plan, "work": work, "review": review}


def seed_results(cache):
    """新契约富场景：results 清单、分工/讨论/复核、待裁决、受阻、待验收、能力差异、篡改文件。"""
    b, room = fresh_team(cache, [
        ("知微", "主 AI · 规划与验收", CAP_ALL),
        ("清源", "执行 · 数据与脚本", CAP_ALL),
        ("砚秋", "只回文本的成员（不能读写文件）", CAP_CHAT),
    ])
    ids = {k: tid(k) for k in (
        "plan1", "work1", "review1", "plan2", "work2", "review2", "work3", "review3",
        "plan3", "work4", "plan4", "work5", "review5", "plan5", "work7", "plan6", "work8",
        "review8", "work9", "gid1", "gid2", "op1a", "op1b", "op1c", "sum1", "op2a", "op2b", "op2c", "sum2",
    )}

    # 清源是已验证常驻且空闲：提供「转交给」目标与「空闲」徽标。
    token, ack = "t" * 32, "c" * 32
    rt.write(room / "presence" / "member-清源.json",
             {"at": rt.clock(), "office": 1, "token": token, "ack": ack, "current": ""})
    b["probes"] = {"清源": {"session": token, "challenge": ack, "verified": True, "at": rt.clock()}}

    def tk(key, kind, actor, text, *, status="pending", at, updated=None, **extra):
        item = dict(id=ids[key], actor=actor, kind=kind, text=text, task="",
                    group=extra.pop("group", ids[key]), parent=extra.pop("parent", ""),
                    attempt=extra.pop("attempt", 1), status=status,
                    at=at, updated=updated or at)
        item.update(extra)
        return item

    goal1 = "整理十二月销售数据，交付 CSV 与结论。"
    goal2 = "实现导出分支并自测。"
    goal3 = "审查导出模块源码。"
    goal4 = "导出报表并交主 AI 验收。"
    goal5 = "整理发布说明。"
    goal6 = "写升级回滚说明。"

    plan1 = tk("plan1", "plan", "知微", goal1, status="done", at=ago(720), updated=ago(700),
               reply="分工：清源核对数据并交付 sales.csv；砚秋写结论摘要。",
               assignments={
                   "清源": {"job": "核对数据并交付 sales.csv", "criteria": ["逐行核对输入并列出合计"],
                            "deliverable": "files", "requires": ["read", "run"], "reviewer": "砚秋"},
                   "砚秋": {"job": "写结论摘要", "criteria": ["引用合计数字"],
                            "deliverable": "text", "requires": ["read"], "reviewer": "清源"},
               })
    work1 = tk("work1", "work", "清源", "核对数据并交付 sales.csv", status="accepted", at=ago(660),
               updated=ago(640), parent=ids["plan1"], reply="已核对 2 行，合计 300，交付 sales.csv。",
               decision="合计正确，验收通过。", criteria=["逐行核对输入并列出合计"],
               deliverable="files", requires=["read", "run"], assignedBy="知微", goal=goal1,
               reviewer="砚秋", managed=True)
    review1 = tk("review1", "review", "砚秋", work1["text"], status="done", at=ago(630), updated=ago(620),
                 parent=ids["work1"], group=ids["work1"], verdict="pass",
                 reply="已逐行核对，合计 300，通过。", criteria=["逐行核对输入并列出合计"],
                 proof=["逐行核对 2 行，合计 300"], delivery=work1["reply"], goal=goal1,
                 deliverable="files", author="清源", reviewer="砚秋")
    work2 = tk("work2", "work", "砚秋", "写结论摘要", status="accepted", at=ago(610), updated=ago(590),
               parent=ids["plan1"], reply="本月合计 300，环比上升 12%。", decision="摘要与数据一致，通过。",
               criteria=["引用合计数字"], deliverable="text", requires=["read"], assignedBy="知微",
               goal=goal1, reviewer="清源")
    review2 = tk("review2", "review", "清源", work2["text"], status="done", at=ago(580), updated=ago(575),
                 parent=ids["work2"], group=ids["work2"], verdict="pass",
                 reply="数字引用正确，通过。", criteria=["引用合计数字"],
                 proof=["摘要引用合计 300，与 sales.csv 一致"], delivery=work2["reply"],
                 goal=goal1, deliverable="text", author="砚秋", reviewer="清源")

    plan2 = tk("plan2", "plan", "知微", goal2, status="done", at=ago(560), updated=ago(550),
               reply="分工：清源实现导出分支并交分支说明。",
               assignments={"清源": {"job": "实现导出分支", "criteria": ["分支可复现"],
                                     "deliverable": "branch", "requires": ["read", "run"], "reviewer": "知微"}})
    work3 = tk("work3", "work", "清源", "实现导出分支", status="accepted", at=ago(540), updated=ago(520),
               parent=ids["plan2"],
               reply="分支 staff/abcd-清源，基准 main，提交 abc123；pytest 3 passed。",
               decision="分支说明完整，通过。", criteria=["分支可复现"], deliverable="branch",
               requires=["read", "run"], assignedBy="知微", goal=goal2, reviewer="知微",
               proof=["分支 staff/abcd-清源，基准 main，提交 abc123",
                      "pytest: 3 passed，未运行 Windows 安装包测试"])
    review3 = tk("review3", "review", "知微", work3["text"], status="done", at=ago(510), updated=ago(505),
                 parent=ids["work3"], group=ids["work3"], verdict="pass",
                 reply="分支与测试记录已核对，通过。", criteria=["分支可复现"],
                 proof=["核对分支 staff/abcd-清源 存在", "pytest 输出 3 passed"],
                 delivery=work3["reply"], goal=goal2, deliverable="branch", author="清源", reviewer="知微")

    plan3 = tk("plan3", "plan", "知微", goal3, status="done", at=ago(420), updated=ago(410),
               reply="分工：砚秋读源码写审查报告，清源复核。",
               assignments={"砚秋": {"job": "读取源码并写审查报告", "criteria": ["指出 3 个问题"],
                                     "deliverable": "text", "requires": ["read"], "reviewer": "清源"}})
    work4 = tk("work4", "work", "砚秋", "读取源码并写审查报告", status="pending", at=ago(400),
               parent=ids["plan3"], criteria=["指出 3 个问题"], deliverable="text",
               requires=["read"], assignedBy="知微", goal=goal3, reviewer="清源", managed=True)

    plan4 = tk("plan4", "plan", "知微", goal4, status="done", at=ago(360), updated=ago(350),
               reply="分工：清源导出报表，交主 AI 验收。",
               assignments={"清源": {"job": "导出报表", "criteria": ["CSV 可解析"],
                                     "deliverable": "files", "requires": ["run"], "reviewer": "知微"}})
    work5 = tk("work5", "work", "清源", "导出报表", status="decision", at=ago(340), updated=ago(330),
               parent=ids["plan4"], reply="报表已交，等待裁决。", reason="验收升级：口径有争议",
               criteria=["CSV 可解析"], deliverable="files", requires=["run"], assignedBy="知微",
               goal=goal4, reviewer="知微", managed=True)
    review5 = tk("review5", "review", "知微", work5["text"], status="done", at=ago(325), updated=ago(320),
                 parent=ids["work5"], group=ids["work5"], verdict="escalate",
                 reply="口径有争议，升级裁决。", criteria=["CSV 可解析"],
                 proof=["已核对 2 行，但口径未定"], delivery=work5["reply"], goal=goal4,
                 deliverable="files", author="清源", reviewer="知微")

    plan5 = tk("plan5", "plan", "知微", goal5, status="done", at=ago(300), updated=ago(290),
               reply="分工：清源整理发布说明。",
               assignments={"清源": {"job": "整理发布说明", "criteria": ["含回滚步骤"],
                                     "deliverable": "text", "requires": [], "reviewer": "知微"}})
    work7 = tk("work7", "work", "清源", "整理发布说明", status="blocked", at=ago(280), updated=ago(270),
               parent=ids["plan5"], reason="缺少发布清单资料，无法继续", criteria=["含回滚步骤"],
               deliverable="text", requires=[], assignedBy="知微", goal=goal5, reviewer="知微")

    plan6 = tk("plan6", "plan", "知微", goal6, status="done", at=ago(250), updated=ago(240),
               reply="分工：清源写发布说明，知微验收。",
               assignments={"清源": {"job": "写发布说明", "criteria": ["包含回滚步骤"],
                                     "deliverable": "text", "requires": [], "reviewer": "知微"}})
    work8 = tk("work8", "work", "清源", "写发布说明", status="done", at=ago(230), updated=ago(220),
               parent=ids["plan6"], reply="发布说明已写好：1. 升级步骤 2. 回滚步骤。",
               criteria=["包含回滚步骤"], deliverable="text", requires=[], assignedBy="知微",
               goal=goal6, reviewer="知微")
    review8 = tk("review8", "review", "知微", work8["text"], status="pending", at=ago(210), updated=ago(210),
                 parent=ids["work8"], group=ids["work8"], criteria=["包含回滚步骤"],
                 delivery=work8["reply"], goal=goal6, deliverable="text", author="清源", reviewer="知微")

    work9 = tk("work9", "work", "清源", "补充发布数据文件", status="accepted", at=ago(200), updated=ago(195),
               reply="补充了报表文件。", decision="已采纳，补交文件。", criteria=[], deliverable="files",
               requires=[], assignedBy="", goal="", reviewer="")

    gid1 = ids["gid1"]
    disc1_issue = "报表口径怎么定：按签收日还是发货日？"
    op1a = tk("op1a", "opinion", "知微", disc1_issue, status="done", at=ago(190), updated=ago(185),
              group=gid1, reply="建议按签收日，和财务口径一致。")
    op1b = tk("op1b", "opinion", "清源", disc1_issue, status="done", at=ago(189), updated=ago(180),
              group=gid1, reply="签收日更稳；发货日会有跨月。")
    op1c = tk("op1c", "opinion", "砚秋", disc1_issue, status="pending", at=ago(188), updated=ago(188),
              group=gid1)
    sum1 = tk("sum1", "summary", "知微", disc1_issue, status="pending", at=ago(187), updated=ago(187),
              group=gid1)

    gid2 = ids["gid2"]
    disc2_issue = "发布窗口定在周五晚上还是周六上午？"
    op2a = tk("op2a", "opinion", "知微", disc2_issue, status="done", at=ago(170), updated=ago(168),
              group=gid2, reply="周五晚上，用户少。")
    op2b = tk("op2b", "opinion", "清源", disc2_issue, status="done", at=ago(169), updated=ago(166),
              group=gid2, reply="周五晚上可回滚。")
    op2c = tk("op2c", "opinion", "砚秋", disc2_issue, status="done", at=ago(168), updated=ago(164),
              group=gid2, reply="周六上午更稳。")
    sum2 = tk("sum2", "summary", "知微", disc2_issue, status="done", at=ago(163), updated=ago(162),
              group=gid2, reply="结论：周五 22:00 发布，保留回滚窗口。")

    tickets = [plan1, work1, review1, work2, review2, plan2, work3, review3, plan3, work4,
               plan4, work5, review5, plan5, work7, plan6, work8, review8, work9,
               op1a, op1b, op1c, sum1, op2a, op2b, op2c, sum2]
    b["tickets"] = tickets

    # 真实文件与归档：work1 文件交付、work2 文本交付（delivery.md）、work5 待裁决文件。
    out1 = room / "output" / ids["work1"]
    out1.mkdir(parents=True, exist_ok=True)
    (out1 / "sales.csv").write_bytes(b"name,amount\nA,100\nB,200\n")
    work1["artifacts"] = evidence.inspect(room, ids["work1"])[1]
    office.release(room, work1)

    office.release(room, work2)  # 文本交付 → results/<name>/delivery.md

    out5 = room / "output" / ids["work5"]
    out5.mkdir(parents=True, exist_ok=True)
    (out5 / "report.csv").write_bytes(b"month,total\n2026-12,300\n")
    work5["artifacts"] = evidence.inspect(room, ids["work5"])[1]
    review5["artifacts"] = copy.deepcopy(work5["artifacts"])
    review1["artifacts"] = copy.deepcopy(work1["artifacts"])
    review2["artifacts"] = copy.deepcopy(work2["artifacts"])

    # work3：分支交付没有文件快照，但保留清单、说明与证据（不生成 delivery.md）。
    day3 = work3["at"][:10]
    rel3 = f"{day3}-清源-{ids['work3']}"
    work3["release"] = rel3
    work3["releasedAt"] = work3["updated"]
    res_dir = room / "results" / rel3
    res_dir.mkdir(parents=True, exist_ok=True)
    rt.write(room / "results" / (rel3 + ".json"), {
        "release": rel3, "id": ids["work3"], "actor": "清源", "author": "清源",
        "at": work3["at"], "acceptedAt": work3["updated"], "task": "",
        "title": work3["text"], "goal": goal2, "criteria": work3["criteria"],
        "proof": work3["proof"], "reviewer": "知微", "deliverable": "branch",
        "delivery": "branch", "reply": work3["reply"], "files": [],
    })

    # work9：清单声称有 gone.md，但归档目录里没有文件 —— 下载必须报错并显示出来。
    day9 = work9["at"][:10]
    rel9 = f"{day9}-清源-{ids['work9']}"
    work9["release"] = rel9
    work9["releasedAt"] = work9["updated"]
    gone = {"sha256": "0" * 64, "size": 10, "ok": True, "detail": "UTF-8 文本 · 10 字符"}
    long_name = "2026-12-18-超长文件名-" + "x" * 120 + "-明细报告.md"
    long_info = {"sha256": "1" * 64, "size": 40, "ok": True, "detail": "UTF-8 文本 · 40 字符"}
    work9["artifacts"] = {"gone.md": gone, long_name: long_info}
    (room / "results" / rel9).mkdir(parents=True, exist_ok=True)
    rt.write(room / "results" / (rel9 + ".json"), {
        "release": rel9, "id": ids["work9"], "actor": "清源", "author": "清源",
        "at": work9["at"], "acceptedAt": work9["updated"], "task": "",
        "title": work9["text"], "goal": "", "criteria": [], "proof": [],
        "reviewer": "", "deliverable": "files", "delivery": "files",
        "reply": work9["reply"], "files": [dict(name="gone.md", **gone), dict(name=long_name, **long_info)],
    })

    b["events"] += [
        {"actor": "项目发起人", "text": "启动值守 · 验收桩 · ok-demo", "at": ago(750)},
        {"actor": "项目发起人", "text": "召集讨论 · " + disc1_issue, "at": ago(190)},
    ]
    # 顶层 results 用真实引擎整理；即使服务端还没接 results 字段，页面也能读到。
    b["results"] = office.results(room, b)
    write_state(cache, b)
    return ids


# -------------------------------------------------------------------- JS 场景脚本
JS_EMPTY = r"""
await until(function(){return q(".staff-top");}, 12000);
ok(!!q(".staff-top"), "空团队页已渲染");
ok(qtxt("#openResults")==="正式成果 0", "正式成果按钮常显并带数量 0：" + qtxt("#openResults"));
ok(has(".staff-top","常驻 0"), "没有常驻记录时如实显示 常驻 0：" + qtxt(".staff-top"));
ok(has(".member[data-member='bob'] .staff-cap","仅对话"), "成员卡显示 bob 的能力声明：仅对话");
ok(has(".member[data-member='alice'] .staff-cap","可读文件"), "成员卡显示 alice 的能力声明");

// 1) 正式成果：空态，不弹系统文件夹
await click("#openResults");
await until(function(){return q("#modal").classList.contains("on");},2000);
ok(q("#modal").classList.contains("on"), "点正式成果会打开页内弹层（不是直接弹文件夹）");
ok(has("#dialog","还没有正式成果"), "空态说明：还没有正式成果");
ok(has("#dialog","当前没有待验收或待裁决的交付"), "空态说明下一步该做什么");
ok(!q("#resultsOpenFolder") && !q("#dialog [data-download]"), "空态不提供打开文件夹/下载假按钮");
ok(!q("#openPackage"), "没有已验收成果时不显示「交付包」按钮（不引导整理空包）");
await click("[data-results-close]");
await until(function(){return !q("#modal").classList.contains("on");},2000);

// 2) 邀请员工：展开/收起、文案、不可用工具、复制命令/邀请
ok(qtxt("#staffHireBtn")==="邀请员工", "邀请员工按钮初始文案");
await click("#staffHireBtn");
ok(qtxt("#staffHireBtn")==="收起邀请" && !q("#staffHire").hidden, "展开后按钮变为收起邀请且面板可见");
ok(q('[data-hire="ghost"]').disabled === true, "不可用工具的启动值守被禁用");
ok(has("#staffHire","本机没有这个工具"), "不可用工具显示原因");
ok(qtxt("#staffInvite")==="复制员工邀请", "邀请按钮改名复制员工邀请：" + qtxt("#staffInvite"));
await click('[data-copytool="ok"]');
ok(await waitToast("已复制启动命令"), "复制命令有明确 toast：" + lastToast());
ok(copied.length && copied[copied.length-1].indexOf("join.py")>=0 && copied[copied.length-1].indexOf("-c pass")>=0,
   "复制命令内容包含 join.py 与工具命令：" + (copied[copied.length-1]||""));
await click("#staffInvite");
ok(await waitToast("已复制员工邀请"), "复制员工邀请有明确 toast：" + lastToast());
ok(copied[copied.length-1].indexOf("常驻式")>=0 && copied[copied.length-1].indexOf("被唤醒式")>=0,
   "邀请文案区分常驻式/被唤醒式，默认引导常驻轮询");
ok(copied[copied.length-1].indexOf("不会自动接单")>=0, "邀请文案写明被唤醒式不会自动接单");

// 3) 唤醒/续岗：只复制，但文案与 toast 说清楚
var wakeBtn = q('.member[data-member="bob"] [data-wake]');
ok(tx(wakeBtn)==="复制唤醒指令", "成员卡按钮明确写复制唤醒指令：" + tx(wakeBtn));
await click(wakeBtn);
ok(await waitToast("已复制唤醒指令"), "唤醒有明确 toast：" + lastToast());
ok(copied[copied.length-1].indexOf("值守一轮")>=0 && copied[copied.length-1].indexOf("bob")>=0,
   "唤醒复制的是发给 bob 的值守一轮指令");
ok(lastToast().indexOf("被唤醒式员工不会自动接单")>=0, "唤醒 toast 提示被唤醒式不会自动接单");
var resumeBtn = q('.member[data-member="bob"] [data-resume]');
await click(resumeBtn);
ok(await waitToast("已复制「bob」的续岗指令"), "续岗指令有明确 toast：" + lastToast());
ok(copied[copied.length-1].indexOf("恢复常驻值守")>=0, "续岗指令要求恢复常驻值守");

// 4) 设为主 AI：必须确认，且改派后可见
await click('.member[data-member="bob"] [data-lead]');
await waitModal(true);
ok(has("#dialog","把主 AI 改派给「bob」？"), "改派主 AI 先弹确认框");
ok(has("#dialog","待处理的规划、汇总与验收会移交"), "确认框解释改派代价");
ok(has(".staff-top","主 AI · alice"), "确认前主 AI 仍是 alice");
await click("#dlgOk");
ok(await until(function(){return has(".staff-top","主 AI · bob");},5000), "确认后主 AI 变为 bob");
ok(await waitToast("主 AI 已改由「bob」担任"), "改派成功有可见反馈：" + lastToast());
ok(!q('.member[data-member="bob"] [data-lead]') && !!q('.member[data-member="alice"] [data-lead]'),
   "新主 AI 不再显示设为主 AI 按钮");
// 移出主 AI：确认框要说明自动改派；这里点取消，不真的移出
await click('.member[data-member="bob"] [data-remove]');
await waitModal(true);
ok(has("#dialog","移出主 AI「bob」？") && has("#dialog","自动把主 AI 改派给下一位成员"),
   "移出主 AI 的确认框说明自动改派与验收移交");
await click("#dialog [data-close]");
await waitModal(false);

// 5) 移出：确认框 + 结果可见
await click('.member[data-member="carol"] [data-remove]');
await waitModal(true);
ok(has("#dialog","移出员工「carol」？"), "移出先弹确认框");
await click("#dlgOk");
ok(await until(function(){return !q('.member[data-member="carol"]');},5000), "确认后 carol 从成员卡消失");
ok(await waitToast("已移出「carol」"), "移出成功有可见反馈：" + lastToast());

// 6) 启动值守：成功/失败都有明确反馈
await click('[data-hire="ok"]');
ok(await waitToast("已启动 验收桩 值守"), "一键启动成功有 toast：" + lastToast());
ok(await until(function(){return !!q(".staff-hired") || qa(".member").some(function(m){return tx(m).indexOf("ok-")>=0;});},5000),
   "启动后有 hired 提示或新成员出现在成员卡");
ok(!q('[data-hire="ok"]').disabled, "启动成功后工具按钮恢复可用");
await click('[data-hire="bad"]');
ok(await waitToast("启动失败",6000), "一键启动失败有明确 toast：" + lastToast());
ok(lastToast().indexOf("启动值守失败")>=0, "启动失败 toast 带服务端原因：" + lastToast());
ok(!q('[data-hire="bad"]').disabled && !q('[data-hire="ok"]').disabled, "启动失败后按钮恢复可点");

// 7) 发送：创建规划待办并清空输入
setVal(q("#staffText"), "整理本周销售数据，输出 CSV 与结论。");
ok(!q("#staffSend").disabled, "有主 AI 且未暂停时发送按钮可用");
await click("#staffSend");
ok(await until(function(){return !!q('.staff-item[data-kind="plan"]');},6000), "发送后动态流出现规划卡");
ok(has('.staff-item[data-kind="plan"]',"等待主 AI 给出分工"), "规划卡明确写等待主 AI 给出分工");
ok(q("#staffText").value==="", "发送成功后清空输入框");
ok(!q("#staffSend").disabled, "发送完成后发送按钮恢复可用");
ok(!q("#staffOverview"), "还没有分工/讨论/复核时不硬造协作进度栏");
// 普通工单的终止：确认框不写讨论语义；这里点取消，保留待办给下面的暂停测试
await click('.staff-item[data-kind="plan"] [data-cancel]');
await waitModal(true);
ok(has("#dialog","终止本组待办？") && !has("#dialog","终止这场讨论？"), "普通工单终止确认不套用讨论语义");
await click("#dialog [data-close]");
await waitModal(false);

// 8) 暂停/恢复：发送按钮禁用并有解释
await click("#toggle");
ok(await until(function(){return q("#staffSend").disabled;},4000), "暂停后发送按钮被禁用");
ok(await waitToast("已暂停团队"), "暂停有可见反馈：" + lastToast());
ok(has(".staff-warn","团队已暂停，恢复后可发送"), "暂停后显示可行动提示");
ok(qtxt("#toggle")==="恢复团队", "暂停后按钮变为恢复团队");
await click("#toggle");
ok(await until(function(){return !q("#staffSend").disabled;},4000), "恢复后发送按钮重新可用");
ok(await waitToast("已恢复团队"), "恢复有可见反馈：" + lastToast());
errorsOk();
"""

JS_CREATE = r"""
await until(function(){return !!q("#createTeam");},12000);
ok(!!q("#createTeam"), "没有团队时显示创建员工入口");
await click("#createTeam");
ok(await until(function(){return !!q(".staff-top");},8000), "点击创建后进入团队页");
ok(has(".staff-top","0 人") && has(".staff-top","主 AI · 待定"), "空团队如实显示 0 人与主 AI 待定");
ok(qtxt("#openResults")==="正式成果 0", "新团队正式成果为 0");
ok(!q("#staffHire").hidden && qtxt("#staffHireBtn")==="收起邀请", "0 人时自动展开邀请面板且按钮显示收起邀请");
ok(q("#staffSend").disabled === true, "没有成员时发送按钮禁用");
ok((q("#staffSend").getAttribute("title")||"").indexOf("先邀请员工")>=0, "禁用原因写在 title：" + (q("#staffSend").getAttribute("title")||""));
errorsOk();
"""

JS_LEGACY = r"""
await until(function(){return q(".staff-top");},12000);
ok(qtxt("#openResults")==="正式成果 1", "旧看板也能从 accepted 工单回退出 1 项成果：" + qtxt("#openResults"));
ok(has(".staff-item[data-tid='"+IDS.plan+"']","分工 · 谁做什么 · 1 项"), "旧 plan 无 assignments 时回退子工单显示分工");
ok(has(".staff-item[data-tid='"+IDS.work+"']","派工 · 由 alice 在规划中分配"), "旧 work 无 assignedBy 时按 parent 回退显示派工人");
ok(has(".staff-item[data-tid='"+IDS.review+"']","复核人 · alice"), "旧 review 无 reviewer 字段时按 actor 显示复核人");
ok(has(".staff-item[data-tid='"+IDS.review+"']","复核对象 · bob 的交付"), "旧 review 无 author 字段时按父工单回退作者");
ok(has(".staff-item[data-tid='"+IDS.work+"']","复核人 · alice"), "旧 work 通过 review 单显示复核人");
ok(has("#staffOverview","alice 验收"), "旧看板协作进度的已通过行也写明复核人");
await click('.staff-results [data-openresults]');
await until(function(){return q("#modal").classList.contains("on");},2000);
ok(has("#dialog","正式成果 · 1 项"), "旧看板从最近验收的按钮也能打开成果弹层并列出 1 项");
ok(has("#dialog","bob") && has("#dialog","检查清单：1. 备份 2. 回滚演练 3. 冒烟。"), "旧文本成果显示作者与正文");
ok(has("#dialog","复核通过 · alice（非作者）"), "旧文本成果显示复核人");
ok(!q("#resultsOpenFolder") && !q("#dialog [data-download]"), "未归档文本成果不提供打开文件夹/下载假按钮");
await click("[data-results-close]");
errorsOk();
"""

JS_RESULTS = r"""
await until(function(){return q(".staff-top");},12000);
ok(qtxt("#openResults")==="正式成果 4", "正式成果按钮显示 results 的 4 项：" + qtxt("#openResults"));
ok(!!q("#staffOverview"), "有工单时显示协作进度栏");
var ov = qtxt("#staffOverview");
ok(ov.indexOf("分工")>=0 && ov.indexOf("讨论")>=0 && ov.indexOf("复核")>=0, "协作进度分为分工/讨论/复核三栏");
ok(ov.indexOf("读取源码并写审查报告")>=0 && ov.indexOf("待执行")>=0, "分工栏显示谁做什么与状态");
ok(ov.indexOf("已回复 2/3")>=0 && ov.indexOf("等待 砚秋")>=0 && ov.indexOf("待汇总")>=0, "讨论栏显示谁回了/还差谁/待汇总");
ok(ov.indexOf("待验收")>=0 && ov.indexOf("知微")>=0, "复核栏显示谁在验收");
ok(ov.indexOf("等你裁决")>=0, "复核栏显示等用户裁决的成果");
ok(ov.indexOf("知微 验收")>=0 && ov.indexOf("验收人未记录")>=0,
   "已通过行写明谁验收；缺复核人时如实写验收人未记录而不是冒充主 AI");

// 分工与能力差异
var p1 = q('.staff-item[data-tid="'+IDS.plan1+'"]');
ok(!!p1 && has('[data-tid="'+IDS.plan1+'"]',"分工 · 谁做什么 · 2 项"), "plan 卡显示 assignments 分工清单");
ok(has('[data-assignee="清源"]',"核对数据并交付 sales.csv",p1) && has('[data-assignee="清源"]',"复核 砚秋",p1),
   "分工行显示任务与复核人");
ok(!!q('[data-assignee="砚秋"] .staff-reqwarn',p1) && has('[data-assignee="砚秋"] .staff-reqwarn',"未声明可读文件",p1),
   "派给仅对话成员且 requires=read 时显示能力不足警告");
ok(has('[data-tid="'+IDS.plan1+'"]',"主 AI 规划"), "plan 回复带主 AI 规划标签");

// 复核与交付
ok(has('[data-tid="'+IDS.work1+'"]',"派工 · 由 知微 在规划中分配"), "work 卡显示派工人、目标与交付形式");
ok(has('[data-tid="'+IDS.work1+'"]',"复核人 · 砚秋") && has('[data-tid="'+IDS.work1+'"]',"非作者")
   && has('[data-tid="'+IDS.work1+'"]',"通过"), "work 卡显示实际复核人、非作者与结论");
ok(has('[data-tid="'+IDS.work1+'"]',"已进正式成果"), "已通过 work 标明已进正式成果");
ok(has('[data-tid="'+IDS.work1+'"]',"验收标准 · 1 条") && has('[data-tid="'+IDS.work1+'"]',"交付文件 · 1 个")
   && has('[data-tid="'+IDS.work1+'"]',"下载 sales.csv"), "work 卡显示验收标准、文件与下载按钮");
ok(has('[data-tid="'+IDS.review8+'"]',"复核人 · 知微") && has('[data-tid="'+IDS.review8+'"]',"复核对象 · 清源 的交付")
   && has('[data-tid="'+IDS.review8+'"]',"非作者"), "review 卡显示复核人与作者，不假设复核人一定是主 AI");
ok(has('[data-tid="'+IDS.review8+'"]',"作者交付说明") && has('[data-tid="'+IDS.review8+'"]',"发布说明已写好"),
   "review 卡展示作者真实交付说明");
ok(has('[data-tid="'+IDS.work4+'"]',"未声明可读文件") && has('[data-tid="'+IDS.work4+'"]',"复核人 · 清源"),
   "work 卡显示能力不足与待复核人");
ok(!!q('[data-tid="'+IDS.work4+'"] [data-transfer]'), "空闲员工存在时待执行受控工单提供转交按钮");
ok(has('[data-tid="'+IDS.work5+'"]',"采纳并归档") && has('[data-tid="'+IDS.work5+'"]',"不采纳 · 终止"),
   "待裁决成果提供采纳并归档 / 不采纳·终止");
ok(has('[data-tid="'+IDS.work7+'"]',"重试") && has('[data-tid="'+IDS.work7+'"]',"受阻或退回原因"),
   "受阻工单显示原因与重试");
ok(has(".member[data-member='清源']","空闲") && has(".member[data-member='清源']","工作区"), "成员卡显示空闲与工作区入口");
ok(has(".member[data-member='砚秋'] .staff-cap","仅对话"), "成员卡显示能力标签");
await click('.member[data-member="清源"] [data-desk]');
ok(await waitToast("已请求打开「清源」的工作区"), "工作区按钮有可见反馈：" + lastToast());

// 讨论聚合
var d1 = '.rt-event[data-gid="'+IDS.gid1+'"]';
ok(has(d1,"已回复 2/3 · 等待 砚秋 · 待汇总"), "讨论卡显示已回复/等待/待汇总：" + qtxt(d1+".dhead"));
ok(has(d1,"等待回复") && has(d1,"复制唤醒指令"), "未回复成员有等待回复与复制唤醒指令");
ok(has(d1,"待汇总") && has(d1,"终止本组"), "待汇总讨论保留终止入口");
var d2 = '.rt-event[data-gid="'+IDS.gid2+'"]';
ok(has(d2,"已回复 3/3") && has(d2,"已汇总") && has(d2,"结论：周五 22:00 发布"), "已收齐的讨论显示汇总人与结论");

// 协作进度里的行可点，点了定位到对应工单
var jumpRow = qa("#staffOverview button").find(function(b){return tx(b).indexOf("等你裁决")>=0;});
ok(!!jumpRow, "协作进度里的待裁决行可点");
await click(jumpRow);
ok(q('[data-tid="'+IDS.work5+'"]').classList.contains("staff-flash"), "点协作进度行会定位并高亮对应工单");

// 正式成果弹层
await click("#openResults");
await until(function(){return q("#modal").classList.contains("on");},2000);
ok(has("#dialog","正式成果 · 4 项"), "成果弹层标题带数量");
ok(qa("#dialog .staff-result-card").length===4, "成果弹层逐项列出 4 项成果");
var c1 = '#dialog [data-result="'+IDS.work1+'"]';
ok(has(c1,"文件成果") && has(c1,"清源") && has(c1,"复核通过 · 砚秋（非作者）"), "文件成果显示类型/作者/复核人");
ok(has(c1,"sales.csv") && has(c1,"24 B") && has(c1,"results/2026"), "文件成果显示文件名、大小与归档路径");
ok(has(c1,"下载 sales.csv") && has(c1,"复制路径"), "文件成果提供下载与复制路径");
ok(has(c1,"打开成果文件夹") && has(c1,"复制归档目录"), "已归档成果提供打开归档目录");
ok(!!q("#resultsOpenFolder"), "有归档成果时工具栏提供打开成果文件夹");
var c2 = '#dialog [data-result="'+IDS.work2+'"]';
ok(has(c2,"文本成果") && has(c2,"本月合计 300，环比上升 12%。") && has(c2,"delivery.md"), "文本成果显示正文与 delivery.md");
var c3 = '#dialog [data-result="'+IDS.work3+'"]';
ok(has(c3,"分支成果") && has(c3,"分支 staff/abcd-清源") && has(c3,"分支与验证证据")
   && has(c3,"pytest: 3 passed"), "分支成果显示分支说明与证据");
ok(!q(c3+" .staff-result-files") && !q(c3+" [data-download]"), "分支成果没有文件表时不渲染空表/下载按钮");
var c9 = '#dialog [data-result="'+IDS.work9+'"]';
ok(has(c9,"gone.md"), "被篡改的成果仍如实列出清单文件");

// 下载：成功校验内容；失败必须显示错误
await click(c9+' [data-download]');
ok(await waitToast("下载失败",5000), "缺失文件下载失败有 toast：" + lastToast());
ok(lastToast().indexOf("交付物缺失或已被修改")>=0, "下载失败 toast 带服务端原因：" + lastToast());
ok(has("#resultsErr","下载失败") && q("#resultsErr").classList.contains("on"), "弹层内也显示下载错误：" + qtxt("#resultsErr"));
ok(downloads.length===0, "下载失败不会触发假下载");
await click(c1+' [data-download]');
ok(await until(function(){return downloads.length>0;},5000), "下载 sales.csv 触发浏览器下载");
ok(downloads.length && downloads[0].name==="sales.csv", "下载文件名正确：" + (downloads[0]&&downloads[0].name));
var bodyTxt = await new Promise(function(resolve){var r=new FileReader();r.onload=function(){resolve(String(r.result));};r.readAsText(blobs[0]);});
ok(bodyTxt==="name,amount\nA,100\nB,200\n", "下载内容与归档文件一致");
ok(await waitToast("已开始下载 sales.csv"), "下载开始有可见反馈：" + lastToast());
await click(c1+' [data-copyresult]');
ok(await waitToast("已复制成果路径"), "复制路径有明确 toast：" + lastToast());
ok(/^\.task-center\/employees\/results\/2026-\d\d-\d\d-清源-[0-9a-f]{32}\/sales\.csv$/.test(copied[copied.length-1]),
   "复制的是相对项目根的成果路径：" + copied[copied.length-1]);
var copyDirBtn = findBtn(q(c1),"复制归档目录");
ok(!!copyDirBtn, "每项成果提供复制归档目录");
await click(copyDirBtn);
ok(/^\.task-center\/employees\/results\/2026-\d\d-\d\d-清源-[0-9a-f]{32}\/$/.test(copied[copied.length-1]),
   "复制归档目录给出目录路径：" + copied[copied.length-1]);
await click("#resultsOpenFolder");
ok(await waitToast("已请求打开成果文件夹"), "打开成果文件夹有可见反馈：" + lastToast());
await click(c1+' [data-openresult-release]');
ok(await waitToast("已请求打开归档目录"), "打开单项成果文件夹有可见反馈：" + lastToast());
await click("[data-results-close]");
await until(function(){return !q("#modal").classList.contains("on");},2000);

// 待裁决：先验证「不采纳 · 终止」表单，再走「采纳并归档」
await click('[data-tid="'+IDS.work5+'"] [data-end]');
await waitModal(true);
ok(has("#dialog","不采纳并终止这项成果？") && has("#dialog","终止理由"), "不采纳打开带理由的确认表单");
await click("#dialog [data-close]");
await waitModal(false);
await click('[data-tid="'+IDS.work5+'"] [data-accept]');
await waitModal(true);
ok(has("#dialog","采纳并归档这项成果？") && has("#dialog","采纳理由"), "采纳打开带理由的表单");
await click("#formGo");
ok(await until(function(){return q("#formErr").classList.contains("on");},2000), "采纳理由留空时表单内报错");
ok(has("#formErr","采纳理由"), "表单错误写明采纳理由必填：" + qtxt("#formErr"));
ok(q("#modal").classList.contains("on"), "校验失败时弹窗不关闭");
setVal(q('#dialog [data-f="text"]'), "符合口径，采纳。");
await click("#formGo");
ok(await waitModal(false), "提交采纳后弹窗关闭");
ok(await until(function(){return qtxt("#openResults")==="正式成果 5";},6000), "采纳后成果数变为 5：" + qtxt("#openResults"));
ok(has('[data-tid="'+IDS.work5+'"]',"已进正式成果"), "采纳后工作卡标记已进正式成果");
ok(await waitToast("已采纳，成果已进入正式成果"), "采纳成功有可见反馈：" + lastToast());
await click("#openResults");
await until(function(){return q("#modal").classList.contains("on");},2000);
var c5 = '#dialog [data-result="'+IDS.work5+'"]';
ok(has("#dialog","正式成果 · 5 项") && !!q(c5), "采纳的成果立即出现在正式成果清单");
ok(has(c5,"人工采纳 · 你") && has(c5,"report.csv") && has(c5,"采纳理由") && has(c5,"符合口径，采纳。"),
   "采纳的成果显示人工采纳、文件与采纳理由");
ok(has(c5,"打开成果文件夹"), "采纳归档后提供打开成果文件夹");
await click(c5+' [data-download]');
ok(await until(function(){return downloads.length>1;},5000), "采纳后的归档文件可下载");
var bodyTxt5 = await new Promise(function(resolve){var r=new FileReader();r.onload=function(){resolve(String(r.result));};r.readAsText(blobs[blobs.length-1]);});
ok(bodyTxt5==="month,total\n2026-12,300\n", "采纳归档后下载内容正确");
await click("[data-results-close]");
await until(function(){return !q("#modal").classList.contains("on");},2000);

// 转交：确认后换人并留接手说明
await click('[data-tid="'+IDS.work4+'"] [data-transfer]');
await waitModal(true);
ok(has("#dialog","转交给「清源」？"), "转交先弹确认框");
await click("#dlgOk");
ok(await until(function(){return qa(".staff-item").some(function(el){return tx(el).indexOf("接手自 砚秋")>=0;});},6000),
   "转交后出现接手自 砚秋 的新工单");
ok(await waitToast("已转交给「清源」"), "转交成功有可见反馈：" + lastToast());

// 重试：受阻工单恢复待执行（清源已有排队任务，会显示排队位次）
await click('[data-tid="'+IDS.work7+'"] [data-retry]');
ok(await until(function(){return !q('[data-tid="'+IDS.work7+'"] [data-retry]');},5000), "重试后不再显示重试按钮");
ok(await waitToast("已重新派发"), "重试有可见反馈：" + lastToast());
ok(!has('[data-tid="'+IDS.work7+'"]',"受阻") && has('[data-tid="'+IDS.work7+'"]',"排队"),
   "重试后工单回到待执行队列：" + qtxt('[data-tid="'+IDS.work7+'"]'));

// 讨论：唤醒复制 + 终止本组（确认框说明讨论语义）
await click('.rt-event[data-gid="'+IDS.gid1+'"] [data-wake]');
ok(await waitToast("已复制唤醒指令"), "讨论卡唤醒有明确 toast：" + lastToast());
ok(copied[copied.length-1].indexOf("砚秋")>=0 && lastToast().indexOf("被唤醒式员工不会自动接单")>=0,
   "讨论卡唤醒复制给砚秋并提示不会自动接单");
await click('.rt-event[data-gid="'+IDS.gid1+'"] [data-cancel]');
await waitModal(true);
ok(has("#dialog","终止这场讨论？") && has("#dialog","未回复的意见将停止"), "讨论卡的终止先确认并说明语义");
await click("#dlgOk");
ok(await until(function(){return has('.rt-event[data-gid="'+IDS.gid1+'"]',"已停止");},6000), "终止后未回复意见显示已停止");
ok(await waitToast("已终止这场讨论"), "终止讨论有可见反馈：" + lastToast());
errorsOk();
"""

JS_NARROW = r"""
await until(function(){return q(".staff-top");},12000);
function overflow(what){
  var bad=[];
  var vw=window.innerWidth;
  qa("#view button, #view .btn").forEach(function(b){
    if(!b.offsetParent)return;
    var r=b.getBoundingClientRect();
    if(r.width>0 && (r.right>vw+1 || r.left<-1)) bad.push(tx(b)+"@"+Math.round(r.left)+"-"+Math.round(r.right));
  });
  ok(bad.length===0, what+"：没有按钮超出视口（"+vw+"px）"+(bad.length?"："+bad.slice(0,4).join(" | "):""));
  ok(document.documentElement.scrollWidth <= vw+1, what+"：页面没有横向滚动（scrollWidth="+document.documentElement.scrollWidth+"）");
  var over=[];
  qa("#view .staff-overview, #view .staff-assign, #view .staff-files, #view .member, #view .staff-item, #view .staff-hire").forEach(function(el){
    if(el.offsetParent && el.scrollWidth>el.clientWidth+3) over.push((el.className||el.tagName)+":"+el.scrollWidth+">"+el.clientWidth);
  });
  ok(over.length===0, what+"：卡片内没有横向溢出"+(over.length?"："+over.slice(0,4).join(" | "):""));
}
overflow("主页面");
await click("#staffHireBtn");
await wait(200);
overflow("展开邀请面板");
// 打开成果弹层，检查弹窗与卡片不溢出
await click("#openResults");
await until(function(){return q("#modal").classList.contains("on");},2000);
var dlg=q("#dialog");
var dr=dlg.getBoundingClientRect();
ok(dr.left>=-1 && dr.right<=window.innerWidth+1, "成果弹层完整落在视口内（"+Math.round(dr.left)+"-"+Math.round(dr.right)+"/"+window.innerWidth+"）");
ok(dlg.scrollWidth<=dlg.clientWidth+3, "成果弹层内部没有横向溢出（"+dlg.scrollWidth+">"+dlg.clientWidth+"）");
var body=q("#dialog .body");
ok(body.scrollWidth<=body.clientWidth+3, "成果弹层内容没有横向溢出（"+body.scrollWidth+">"+body.clientWidth+"）");
var cardOver=qa("#dialog .staff-result-card").filter(function(c){return c.scrollWidth>c.clientWidth+3;});
ok(cardOver.length===0, "成果卡片没有横向溢出");
var btnsOut=qa("#dialog button").filter(function(b){if(!b.offsetParent)return false;var r=b.getBoundingClientRect();return r.right>window.innerWidth+1||r.left<-1;});
ok(btnsOut.length===0, "成果弹层按钮都在视口内"+(btnsOut.length?"："+btnsOut.slice(0,3).map(tx).join("|"):""));
errorsOk();
"""


# ---------------------------------------------------------------------- 断言场景
JS_PACKAGE = r"""
await until(function(){return q(".staff-top");}, 12000);
ok(!!q("#openPackage"), "有已验收成果时顶部出现交付包按钮");
ok(qtxt("#openPackage").indexOf("整理交付包")===0, "还没整理时按钮叫「整理交付包」：" + qtxt("#openPackage"));
ok(!q("#downloadPackage"), "没点开前不直接生成或下载");

await click("#openPackage");
await until(function(){return q("#modal").classList.contains("on");}, 2000);
ok(has("#dialog","最终交付包") && has("#dialog","收进一个文件夹"), "先给交付包说明弹层（不是直接动手）");
ok(!!q("#assemblePackage"), "未整理时给出「整理交付包」按钮");
ok(has("#dialog","README.md") && has("#dialog","deliverables.zip"), "说明讲清包里有什么：README、清单、文件、zip");
ok(has("#dialog","未完成或未通过验收的条目"), "说明明确会列出未完成/未通过的条目");

await click("#assemblePackage");
await until(function(){return !!q("#downloadPackage") && !!q("#openPackageFolder");}, 20000);
ok(q("#modal").classList.contains("on"), "整理完成仍停留在交付包弹层");
ok(has("#dialog","项已验收成果") && has("#dialog","个文件"), "整理后显示成果数与文件数");
ok(has("#dialog",".task-center/employees/deliverables/") && has("#dialog","/staff/package?project_id="),
   "显示文件夹路径与可复制的下载链接");
ok(!!q("#downloadPackage") && !q("#downloadPackage").disabled, "有 zip 时「下载压缩包」按钮可用");
ok(has("#dialog","README.md") && has("#dialog","manifest.json") && has("#dialog","files/")
   && has("#dialog","作者"), "包内结构说明与文件清单（含作者）都在弹层里");
ok(qtxt("#openPackage").indexOf("交付包")===0, "整理后顶部按钮变成「交付包」：" + qtxt("#openPackage"));
ok(!!q("#copyPackageLink") && !!q("#copyPackagePath") && !!q("#assemblePackage"), "有复制链接、复制路径与重新整理按钮");

await click("#downloadPackage");
await until(function(){return (document.body.innerText||"").indexOf("已开始下载交付包压缩包")>=0;}, 4000);
ok((document.body.innerText||"").indexOf("已开始下载交付包压缩包")>=0, "点「下载压缩包」有可见反馈（toast）");

await click("#openPackageFolder");
await wait(900);
errorsOk();
"""

SCENARIOS = {
    "create": (JS_CREATE, seed_create, "1440,1000"),
    "empty": (JS_EMPTY, seed_empty, "1440,1000"),
    "legacy": (JS_LEGACY, seed_legacy, "1440,1000"),
    "results": (JS_RESULTS, seed_results, "1440,1000"),
    "package": (JS_PACKAGE, seed_results, "1440,1000"),
    "narrow900": (JS_NARROW, seed_results, "900,1000"),
    "narrow720": (JS_NARROW, seed_results, "720,1000"),
}


def run_all():
    global RESULTS
    RESULTS = []
    started = time.time()
    selected = ONLY or list(SCENARIOS)
    for name in selected:
        if name not in SCENARIOS:
            check(False, f"未知场景 {name}")
            continue
        js, seed, size = SCENARIOS[name]
        print(f"\n== 场景 {name}（{size}）==", flush=True)
        folders, ids, _ = run_scenario(name, js, seed, window_size=size)
        if name == "empty":
            check(folders == [], "空态点正式成果不会调用 folder（本次 folder 调用：%r）" % (folders,))
        if name == "legacy":
            check(folders == [], "旧看板空归档也不调用 folder（本次 folder 调用：%r）" % (folders,))
        if name == "results":
            norm = [p.replace("\\", "/") for p in folders]
            tails = [p.split("/.task-center/employees/", 1)[-1] for p in norm]
            res_folders = [p for p in tails if p.startswith("results")]
            ws_folders = [p for p in tails if p.startswith("members/")]
            check(len(res_folders) == 2 and any(p == "results" for p in res_folders)
                  and any(p.startswith("results/") for p in res_folders)
                  and len(ws_folders) == 1 and "清源" in ws_folders[0],
                  "文件夹动作确实指向 results 根、单项 release 与成员工作区（共 %d 次：%s）" % (
                      len(norm), " | ".join(tails)))
            state = rt.read(WORK / "scenarios" / "results" / "roundtable" / "employees-personal.json")
            works = {t["id"]: t for t in state["tickets"] if t["kind"] == "work"}
            w5 = works.get(ids.get("work5", ""), {})
            check(w5.get("status") == "accepted" and bool(w5.get("release")),
                  "采纳后服务端把 work5 置为 accepted 并归档 release=%r" % (w5.get("release"),))
            check(any("人工采纳" in e.get("text", "") for e in state.get("events", [])),
                  "采纳动作写入人工采纳事件")
        if name == "package":
            norm = [p.replace("\\", "/") for p in folders]
            check(any(p.endswith("/employees/deliverables") for p in norm),
                  "「打开文件夹」确实指向 deliverables 目录（本次：%s）" % " | ".join(norm[-3:]))
            room = WORK / "scenarios" / "package" / "roundtable" / "personal" / ".task-center" / "employees"
            import zipfile
            zip_path = room / "deliverables.zip"
            names = zipfile.ZipFile(zip_path).namelist() if zip_path.is_file() else []
            check((room / "deliverables" / "README.md").is_file()
                  and (room / "deliverables" / "manifest.json").is_file()
                  and (room / "deliverables" / "files").is_dir()
                  and zip_path.is_file(),
                  "整理后磁盘上确有 deliverables/（README、manifest、files）与 deliverables.zip")
            check("deliverables/README.md" in names and "deliverables/manifest.json" in names
                  and any(n.startswith("deliverables/files/") for n in names),
                  "zip 里有 README、manifest 与 files/ 成果")
            state = right_state("package")
            check(any("整理交付包" in e.get("text", "") for e in state.get("events", [])),
                  "整理动作写入了「整理交付包」事件（留痕可查）")
        if name == "empty":
            state = right_state("empty")
            check(any("启动值守" in e.get("text", "") for e in state.get("events", [])),
                  "启动值守成功事件写入看板")
            check(any(t.get("kind") == "plan" for t in state.get("tickets", [])),
                  "发送目标后看板新增 plan 工单")
        kill_spawned()
    print(f"\n用时 {time.time() - started:.1f}s")


def right_state(name):
    return rt.read(WORK / "scenarios" / name / "roundtable" / "employees-personal.json")


def main():
    global ONLY, KEEP
    parser = argparse.ArgumentParser()
    parser.add_argument("--only", default="", help="逗号分隔的场景名：create,empty,legacy,results,narrow900,narrow720")
    parser.add_argument("--shots", action="store_true", help="额外截 1440/900 宽截图到 artifacts/team-ui/")
    parser.add_argument("--keep", action="store_true", help="保留临时目录（排障用）")
    args = parser.parse_args()
    ONLY = [x.strip() for x in args.only.split(",") if x.strip()]
    KEEP = args.keep
    chrome = ui_harness.find_chrome()
    if not chrome:
        print("找不到 Chrome，无法运行界面验收")
        return 1
    patch_environment()
    httpd = start_server()
    try:
        run_all()
        if args.shots and not ONLY:
            print("\n== 截图 ==", flush=True)
            shot("results-main", seed_results, "team-results-1440.png", "1440,1400", open_results=False)
            shot("results-main-900", seed_results, "team-results-900.png", "900,1400", open_results=False)
            shot("results-modal", seed_results, "team-results-modal-1440.png", "1440,1100", open_results=True)
            shot("results-modal-900", seed_results, "team-results-modal-900.png", "900,1100", open_results=True)
            shot_package(seed_results, "team-package-1440.png", "1440,1200")
            shot("legacy-main", seed_legacy, "team-legacy-1440.png", "1440,1100", open_results=False)
    finally:
        kill_spawned()
        httpd.shutdown()
        httpd.server_close()
        if not KEEP:
            shutil.rmtree(WORK, ignore_errors=True)
        else:
            print("临时目录保留：" + str(WORK))
    failed = [msg for ok, msg in RESULTS if not ok]
    print()
    print(f"{len(RESULTS) - len(failed)}/{len(RESULTS)} 通过" + (f"，{len(failed)} 项失败" if failed else ""))
    for msg in failed:
        print("  FAIL  " + msg)
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
