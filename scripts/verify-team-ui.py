"""AI 员工页（web/staff.js）界面与按钮验收：隔离服务 + headless Chrome。

不碰真实 .task-center，不依赖 8752 或在跑的任务服务：
- 进程内起 scripts/team/server.py 的 Handler，数据目录与员工房间都是临时目录；
- team_server.open_folder 被替换成记录器，绝不真的弹资源管理器；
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
import join as joiner  # noqa: E402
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
def build_page(body="", early="", auto_open=False, auto_package=False, standalone=False):
    page = "team.html" if standalone else "index.html"
    index = (REPO / "web" / page).read_text(encoding="utf-8").replace("__WORKSPACE__", "isolated")
    head = (
        "<script>window.__earlyErrors=[];window.EventSource=undefined;"
        "window.addEventListener('error',function(e){window.__earlyErrors.push((e.message||'')+' @'+(e.filename||'').split('/').pop()+':'+e.lineno);});"
        "window.addEventListener('unhandledrejection',function(e){window.__earlyErrors.push('rejection: '+(e.reason&&e.reason.message));});"
        "</script>"
    )
    index = index.replace("<head>", "<head>" + head)
    index = index.replace(
        "<!-- project-roundtable -->",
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
    def send_header(self, keyword, value):
        # Only this test fixture is embedded in the narrow viewport below.
        if self.path == "/__narrow" and keyword == "X-Frame-Options":
            value = "SAMEORIGIN"
        super().send_header(keyword, value)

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
    team_server.open_folder = lambda path: FOLDERS.append(str(path))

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
    width, height = map(int, window_size.split(","))
    # Chrome can clamp the headless window to 500px even when it crops the PNG to 390px.
    # Give the app a real narrow layout viewport; relay only the test result to --dump-dom.
    if width < 500:
        # A same-origin document, not about:srcdoc: the workspace uses real history navigation.
        PAGES["/__narrow"] = html_text
        html_text = f"""<!doctype html><meta charset="utf-8"><body style="margin:0">
          <iframe style="display:block;border:0" width="{width}" height="{height}" src="/__narrow#/team"
           onload="const doc=this.contentDocument; const obs=new MutationObserver(()=>{{
             const result=doc.getElementById('pb');
             if(result){{obs.disconnect();document.body.append(result.cloneNode(true));}}
           }});obs.observe(doc.body,{{childList:true,subtree:true}})"></iframe>"""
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
    width = int(window_size.split(",")[0])
    # Windows 的 headless Chrome 把 --window-size 当外框尺寸，布局视口固定少 16px
    # （实测 1280→1264、1440→1424、900→884、720→704）；macOS 上是精确值。
    # 窄屏走 iframe 固定宽度，不受这个差异影响。滚动条本身用 --hide-scrollbars 管不到它。
    layout = width if (os.name != "nt" or width < 500) else width - 16
    viewport = f'ok(innerWidth==={layout},"实际布局宽度 "+innerWidth+"px，预期 {layout}px");'
    body = COMMON_JS + viewport + "\nvar IDS=" + json.dumps(ids, ensure_ascii=False) + ";\n" + js_body
    page = build_page(body, standalone=name in (
        "recover", "standalone", "single", "quick", "attention", "delivery", "comparison", "blocked",
        "webcheck", "progress", "progressDesktop", "staged", "stagedDesktop",
        "browser",
        "portfolio", "portfolioDesktop", "portfolioFirst", "lineup", "lineupDesktop"))
    tools = os.environ["GM_STAFF_TOOLS"]
    try:
        if name == "standalone":
            os.environ["GM_STAFF_TOOLS"] = "[]"
        _, block = run_chrome(page, name + "-harness", window_size, budget)
    finally:
        os.environ["GM_STAFF_TOOLS"] = tools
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


def seed_portfolio(cache):
    ids = seed_empty(cache)
    directory = cache.parent / ("外部项目 " + "longname" * 8)
    (directory / "src").mkdir(parents=True)
    ids.update(directory=str(directory), cwd=str(directory / "src"))
    return ids


def seed_lineup(cache):
    b, _ = fresh_team(cache, [("alice", "规划", CAP_CHAT), ("bob", "执行", CAP_CHAT)])
    for name in ("门店周报", "客户服务", "秋季发布"):
        team_server.portfolio.manage(cache, b, "projectSave", dict(name=name))
    keys = list(b["_projects"])
    for i, title in [(0,"合并收入"), (0,"算平均数"), (1,"整理问题目录"), (2,"确认主持人"+"abc"*50), (2,"核对会场")]:
        staff.manager(b, "plan", dict(projectKey=keys[i], text=title, managed=True, goalFlow=True))
    write_state(cache,b)
    return {"urgent": b["tickets"][3]["id"], "first": b["tickets"][0]["id"], "next": b["tickets"][2]["id"]}


def seed_single(cache):
    b, _ = fresh_team(cache, [("alice", "主 AI", CAP_ALL)])
    write_state(cache, b)
    return {}


def seed_webcheck(cache):
    b, room = fresh_team(cache, [("alice", "规划", CAP_CHAT), ("bob", "网页", CAP_CHAT)])
    def reply(**kw):
        t = b["tickets"][-1]
        staff.employee(b, dict(actor=t["actor"], id=t["id"], text="按文件核对", **kw))
    def webpage(fix):
        staff.manager(b, "plan", dict(text="交付可打开的网页", managed=True, goalFlow=True))
        plan = b["tickets"][-1]["id"]
        reply(assignments={"bob":dict(job="页面", criteria=["能打开"], deliverable="files")})
        bad = '<script src="old-' + 'x'*120 + '.js"></script>'
        for page in [bad, "<body>已修复</body>" if fix else bad]:
            office.prepare(room, b)
            joiner.deliver(room, "draft", {"index.html":page}, destination=office.job_path(room,b,b["tickets"][-1]))
            reply()
            reply(verdict="pass", proof=["已核对正文"])
            staff.advance_goals(b)
        if fix:
            reply(verdict="pass", proof=["核对页面"], usage="查看网页", limits="未运行")
        return plan
    done = webpage(True)
    current = next(t["id"] for t in reversed(b["tickets"]) if t["kind"] == "work")
    blocked = webpage(False)
    assert b["tickets"][-1]["status"] == "blocked"
    write_state(cache, b)
    return {"done": done, "blocked": blocked, "current": current}


def seed_browser(cache):
    """浏览器验收：一个已交付（首轮失败→修订→第二轮通过）+ 一个两轮失败被阻止（步骤写错，可修正重跑）。"""
    b, room = fresh_team(cache, [("知微", "主 AI · 规划与验收", CAP_CHAT), ("清源", "网页 · 只回 JSON", CAP_CHAT)])
    steps = [dict(fill="qty", value="7"), dict(click="calc"), dict(expect="result", text="14")]
    wrong = [dict(fill="qty", value="3"), dict(click="calc"), dict(expect="result", text="99")]
    failed = ["第 1 步 fill #qty", "第 2 步 click #calc"]
    fail = dict(ok=False, runs=[dict(width=1280, passed=failed, error="第 3 步 expect #result 预期 14 · 实际 21")],
                summary="1280px · 第 3 步 expect #result 预期 14 · 实际 21")
    ok_result = dict(ok=True, runs=[dict(width=1280, passed=failed + ["第 3 步 expect #result 预期 14"], error=""),
                                    dict(width=390, passed=failed + ["第 3 步 expect #result 预期 14"], error="")],
                     summary="Chrome 桌面 1280px、窄屏 390px 各通过 3 步，未发现横向溢出。", version="test")
    answers = []

    def fake_poll(uid, parts, given):
        assert given in (steps, wrong), given
        return answers.pop(0) if answers else None

    real_poll = staff.browser_check.poll
    staff.browser_check.poll = fake_poll

    def reply(t, **kw):
        staff.employee(b, dict(actor=t["actor"], id=t["id"], text="已核对", **kw))

    def deliver(t, html):
        office.prepare(room, b)
        joiner.deliver(room, "draft", {"index.html": html}, destination=office.job_path(room, b, t))
        reply(t)
        reply(b["tickets"][-1], verdict="pass", proof=["已核对全文"])

    def tick():
        staff.advance_goals(b)

    try:
        # 1) 已交付：首轮浏览器拦截 → 退回原作者 → 第二轮双宽度通过
        staff.manager(b, "plan", dict(text="交付双倍计算器", managed=True, goalFlow=True, testBrowser=True))
        plan = b["tickets"][-1]
        reply(plan, assignments={"清源": dict(job="单文件页面", criteria=["输入 7 显示 14"], deliverable="files")},
              browserSteps=steps)
        work = b["tickets"][-1]
        answers.append(fail)
        deliver(work, "<p>v1</p>")
        tick(); tick()
        revision = next(t for t in b["tickets"] if t.get("revisionOf") == work["id"])
        answers.append(ok_result)
        deliver(revision, "<p>v2</p>")
        tick(); tick()
        final = b["tickets"][-1]
        assert final["kind"] == "final" and final["status"] == "pending" and final.get("browserCheck", {}).get("ok"), final
        reply(final, verdict="pass", proof=["结果正确"], usage="双击 index.html", limits="仅验证预设步骤")
        done = plan["id"]
        # 2) 步骤写错：两轮失败被阻止；发起人可修正步骤原地重跑
        staff.manager(b, "plan", dict(text="交付离线小工具", managed=True, goalFlow=True, testBrowser=True))
        plan2 = b["tickets"][-1]
        reply(plan2, assignments={"清源": dict(job="单文件页面", criteria=["能计算"], deliverable="files")},
              browserSteps=wrong)
        w2 = b["tickets"][-1]
        answers.extend([fail, fail])
        deliver(w2, "<p>a</p>")
        tick(); tick()
        rev2 = next(t for t in b["tickets"] if t.get("revisionOf") == w2["id"])
        deliver(rev2, "<p>b</p>")
        tick(); tick()
        blocked = b["tickets"][-1]
        assert blocked["kind"] == "final" and blocked["status"] == "blocked" and blocked.get("webAuto") \
               and blocked.get("browserCheck") and not blocked["browserCheck"]["ok"] \
               and blocked["browserCheck"].get("target") == rev2["id"], blocked
    finally:
        staff.browser_check.poll = real_poll
    write_state(cache, b)
    return dict(done=done, blocked=blocked["id"], plan=plan2["id"], steps=steps, wrong=wrong)


def seed_progress(cache, shift=False):
    names = ["知微", "清源", "砚秋", "观秋", "晨光"]
    b, room = fresh_team(cache, [(n, "协作", CAP_CHAT) for n in names])
    def plan():
        staff.manager(b, "plan", dict(text="整理年度销售报告", managed=True, goalFlow=True))
        return b["tickets"][-1]

    def reply(t, text, **kwargs):
        staff.employee(b, dict(actor=t["actor"], id=t["id"], text=text, **kwargs))

    blocked = plan()
    reply(blocked, "请确认统计范围", action="blocked")
    active = plan()
    jobs = ["清洗销售明细", "核对各季度汇总", "撰写分析摘要", "整理口径说明"]
    reply(active, "各自交付一份文件", parallel=True, assignments={
        n: dict(job=job, deliverable="files", criteria=["包含统计范围"],
                reviewer="晨光" if n=="观秋" and not shift else "") for n, job in zip(names[1:], jobs)})
    works = b["tickets"][-4:]
    office.prepare(room, b)
    for i, work in enumerate(works[:3]):
        joiner.deliver(room, "draft", {f"part{i}.txt": "统计范围：全年"}, destination=office.job_path(room, b, work))
        reply(work, "已整理")
        if i == 0:
            reply(b["tickets"][-1], "已核对", verdict="pass", proof=["统计范围为全年"])
        if i == 1:
            reply(b["tickets"][-1], "补充季度拆分", verdict="change")
    review = b["tickets"][-1]
    if shift:
        review["updated"] = ago(20)
    redo = b["tickets"][-2]
    for n in names:
        current = {redo["actor"]: redo["id"], works[3]["actor"]: works[3]["id"]}.get(n, "")
        rt.write(room / "presence" / f"member-{n}.json",
                 dict(at=rt.clock(), office=1, token="t"*32, ack="c"*32, current=current))
        b.setdefault("probes", {})[n] = dict(session="t"*32, challenge="c"*32, verified=True, at=rt.clock())
    write_state(cache, b)
    # 隔离的 UI 服务没有启动后台 watch，像服务一样同步一次后再让浏览器读状态。
    staff.sync(cache / "employees-personal.json", b, team_server.task_api)
    return dict(shift=shift, blocked=blocked["id"], active=active["id"], old=works[1]["id"], redo=redo["id"], review=review["id"])


def seed_staged(cache):
    names = ["知微", "清源", "砚秋", "晨光"]
    b, room = fresh_team(cache, [(n, "协作", CAP_CHAT) for n in names])

    def reply(t, **kw):
        staff.employee(b, dict(actor=t["actor"], id=t["id"], text="按要求核对表格", **kw))

    def submit(t, files):
        office.prepare(room, b)
        joiner.deliver(room, "draft", files, destination=office.job_path(room, b, t))
        reply(t)
        return b["tickets"][-1]

    def plan(title, jobs):
        staff.manager(b, "plan", dict(text=title, managed=True, goalFlow=True))
        t = b["tickets"][-1]
        reply(t, assignments={name:dict(job=job, deliverable="files", criteria=["逐项核对原始金额"], dependsOn=deps)
                              for name, (job, deps) in zip(names[1:], jobs)})
        return t["id"]

    previous = plan("核对出差费用，列出明细和合计", [("整理差旅费", [])])
    reply(submit(b["tickets"][-1], {"费用.csv":"项目,金额\n车票,326\n住宿,480\n餐费,95\n"}), verdict="pass", proof=["三项金额一致"])
    staff.advance_goals(b)
    reply(b["tickets"][-1], verdict="pass", proof=["合计 901 元"], usage="查看费用明细", limits="未核验票据")
    active = plan("核对两家门店的收入，汇总每日合计和全周总额\n东店 320、180 元，西店 210、140 元。按门店交付明细。", [
        ("整理东店收入明细，核对小计", []), ("整理西店收入明细，核对小计", []),
        ("读取两份明细，汇总每日合计和全周总额", names[1:3])])
    east, west, total = b["tickets"][-3:]
    reply(submit(east, {"东店.csv":"日期,收入\n周一,320\n周二,180\n"}), verdict="pass", proof=["东店共 500 元"])
    review = submit(west, {"西店.csv":"日期,收入\n周一,210\n周二,140\n"})
    for n in names:
        rt.write(room / "presence" / f"member-{n}.json", dict(at=rt.clock(), office=1, token="t"*32, ack="c"*32,
                 current=review["id"] if n == review["actor"] else ""))
        b.setdefault("probes", {})[n] = dict(session="t"*32, challenge="c"*32, verified=True, at=rt.clock())
    write_state(cache, b)
    staff.sync(cache / "employees-personal.json", b, team_server.task_api)
    return dict(previous=previous, active=active, east=east["id"], total=total["id"])


def seed_blocked(cache):
    b, _ = fresh_team(cache, [("alice", "规划", CAP_CHAT), ("bob", "执行", CAP_CHAT)])
    staff.manager(b, "plan", dict(text="交付网页作品", managed=True, goalFlow=True, inputs={"说明.txt":"原稿"}))
    t = b["tickets"][0]
    staff.employee(b, dict(actor="alice", id=t["id"], action="blocked", text="请确认验收范围"))
    write_state(cache, b)
    return {"id": t["id"]}


def seed_attention(cache):
    b, _ = fresh_team(cache, [])
    first, second = [team_server.duty.enroll(b, 'ok', 5)['name'] for _ in range(2)]
    rec = b['_duty'][first]
    rec['state'] = '今日额度已用完'
    ledger = team_server.duty.ledger(cache / 'employees-personal.json', rec)
    rt.write(ledger, dict(day=datetime.now().date().isoformat(), used=5))
    team_server.duty.configure(b, dict(actor=second, enabled=False, limit=5))
    staff.manager(b, 'mention', dict(text=f'@{first} @{second} 请分别答复'))
    write_state(cache, b)
    return dict(first=first, second=second)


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


def seed_results(cache, comparison=False):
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
    if comparison:
        (out1 / "base.txt").write_text("original", encoding="utf-8")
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


def seed_delivery(cache, comparison=False):
    ids = seed_results(cache, comparison)
    b = rt.read(cache / "employees-personal.json")
    keys = ("plan2", "work3", "review3", "plan1", "work1", "review1", "work2", "review2")
    b["tickets"] = [staff.ticket(b, ids[k]) for k in keys]
    plan = staff.ticket(b, ids["plan1"])
    plan.update(goalFlow=True, managed=True)
    ids["answer"] = tid("answer")
    b["tickets"].insert(0, dict(plan, id=ids["answer"], group=ids["answer"], text="说明核对口径",
                                assignments={}, reply="完整答复。" * 100 + "最后一句。"))
    staff.advance_goals(b)
    final = b["tickets"][-1]
    assert final["kind"] == "final" and final["parts"] == [ids["work1"], ids["work2"]]
    staff.finish_goal(b, final, dict(verdict="pass", proof=["两笔金额分别为 100 和 200。", "摘要与明细合计一致。"],
                                     usage="用表格软件打开 sales.csv，结论见 delivery.md。",
                                     limits="仅核对所给明细，未验证上月原始数据。"),
                      "十二月销售额合计 300，明细与摘要中的金额一致。")
    b["results"] = office.results(staff.room(b), b)
    write_state(cache, b)
    return ids


def seed_comparison(cache):
    ids = seed_delivery(cache, True)
    b = rt.read(cache / "employees-personal.json")
    room = staff.room(b)
    plan_id, work_id = tid("revision"), tid("changed")
    plan = dict(staff.ticket(b, ids["plan1"]), id=plan_id, group=plan_id,
                basedOn=ids["plan1"], changeRequest="更新金额")
    work = dict(staff.ticket(b, ids["work1"]), id=work_id, group=work_id, parent=plan_id)
    work.pop("release")
    path = room / "output" / work_id
    path.mkdir()
    (path / "sales.csv").write_bytes(b"name,amount\nA,110\nB,200\n")
    (path / "note.txt").write_bytes(b"updated")
    (path / "base.txt").write_bytes(b"original")
    work["artifacts"] = evidence.inspect(room, work_id)[1]
    office.release(room, work)
    b["tickets"].extend((plan, work))
    staff.advance_goals(b)
    staff.finish_goal(b, b["tickets"][-1], dict(verdict="pass", proof=["110+200=310"],
                      usage="查看明细", limits="仅核对两笔"), "合计 310")
    b["results"] = office.results(room, b)
    write_state(cache, b)
    return ids


# -------------------------------------------------------------------- JS 场景脚本
JS_EMPTY = r"""
await until(function(){return q(".staff-top");}, 12000);
ok(!!q(".staff-top"), "空团队页已渲染");
ok(qtxt("#openResults")==="正式成果 0", "正式成果按钮常显并带数量 0：" + qtxt("#openResults"));
ok(has(".staff-top","常驻 0"), "没有常驻记录时如实显示 常驻 0：" + qtxt(".staff-top"));
ok(has(".member[data-member='bob'] .staff-cap","可交付代码和文档"), "成员卡显示 bob 的能力声明：可交付代码和文档");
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
function chooseTool(id){var sel=q("#localTool");sel.value=id;sel.dispatchEvent(new Event("change"));}
await click('[data-dkey="local-tools"] summary');
chooseTool("ghost");
ok(q('[data-hire="ghost"]').disabled === true, "不可用工具的启动值守被禁用");
ok(has("#staffHire","本机没有这个工具"), "不可用工具显示原因");
ok(qtxt("#staffInvite")==="复制员工邀请", "邀请按钮改名复制员工邀请：" + qtxt("#staffInvite"));
chooseTool("ok");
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
chooseTool("bad");
await click('[data-hire="bad"]');
ok(await waitToast("启动失败",6000), "一键启动失败有明确 toast：" + lastToast());
ok(lastToast().indexOf("启动值守失败")>=0, "启动失败 toast 带服务端原因：" + lastToast());
ok(!q('[data-hire="bad"]').disabled, "启动失败后按钮恢复可点");
chooseTool("ok");
ok(!q('[data-hire="ok"]').disabled, "启动失败后可以换用其他工具");

// 7) 发送：创建规划待办并清空输入
setVal(q("#staffText"), "整理本周销售数据，输出 CSV 与结论。");
ok(!q("#staffSend").disabled, "有主 AI 且未暂停时发送按钮可用");
await click("#staffSend");
ok(await until(function(){return !!q('.staff-item[data-kind="plan"]');},6000), "发送后动态流出现规划卡");
ok(has('.staff-item[data-kind="plan"]',"等待主 AI 给出分工"), "规划卡明确写等待主 AI 给出分工");
ok(q("#staffText").value==="", "发送成功后清空输入框");
ok(q("#staffSend").disabled, "发送完成后不会再发送空白目标");
setVal(q("#staffText"),"下一个目标");
ok(!q("#staffOverview"), "还没有分工/讨论/复核时不硬造协作进度栏");
ok(has(".goal-strip","等待成员上线") && !!q(".staff-attention [data-wake]"), "未接单不标为推进中，顶部直接提供唤醒指令");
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
ok(has("#sendReason","团队已暂停，恢复后可发送"), "暂停后显示可行动提示");
ok(qtxt("#toggle")==="恢复团队", "暂停后按钮变为恢复团队");
await click("#resumeTeam");
ok(await until(function(){return !q("#staffSend").disabled;},4000), "恢复后发送按钮重新可用");
ok(await waitToast("已恢复团队"), "恢复有可见反馈：" + lastToast());
errorsOk();
"""

JS_RECOVER = r"""
await until(()=>q('#createTeam'),8000);
q('.staff-page').remove();
const desc=Object.getOwnPropertyDescriptor(Element.prototype,'innerHTML');
Object.defineProperty(Element.prototype,'innerHTML',{...desc,set(value){
  if(this.classList.contains('staff-page') && value.includes('createTeam')){
    Object.defineProperty(Element.prototype,'innerHTML',desc);
    throw new Error('模拟首次显示失败');
  }
  desc.set.call(this,value);
}});
window.mountStaff({id:'personal',tasks:[]},q('#teamSlot'));
ok(await until(()=>has('.staff-page','暂时无法显示团队状态')&&has('#teamConnection','显示异常'),2000), '首次显示失败不留在加载中，也不误报连接断开');
ok(await until(()=>q('#createTeam')&&has('#teamConnection','已连接本机'),6500), '无需更改团队数据或手动刷新，自动重试后可创建团队');
errorsOk();
"""

JS_CREATE = r"""
await until(function(){return !!q("#createTeam");},12000);
ok(!!q("#createTeam"), "没有团队时显示创建员工入口");
ok(qa("[data-example]").length===5 && has('.start-examples','分组核算再汇总'), "可试用五个示例，包含分步协作");
await click('[data-example="0"]');
var example=q("#staffText").value;
ok(example.includes("326") && example.includes("验收"), "示例填入目标、资料与验收要求");
if(q("#teamConnection")){
  ok(has("#teamConnection", "已连接本机") && !q("#app"), "独立入口直达本机团队");
  ok(sessionStorage.getItem("gm.draft.isolated.personal")===example, "草稿按工作区保留在当前标签页");
  ok(q("main").scrollWidth<=q("main").clientWidth, "首次协作在窄屏无横向溢出");
}
await click("#createTeam");
ok(await until(function(){return !!q(".staff-top");},8000), "点击创建后进入团队页");
ok(has(".staff-top","0 人") && has(".staff-top","主 AI · 待定"), "空团队如实显示 0 人与主 AI 待定");
ok(qtxt("#openResults")==="正式成果 0", "新团队正式成果为 0");
ok(q("#staffText").value===example, "创建团队保留草稿");
ok(!q("#initiative").checked, "新独立团队默认不启用会额外调用模型的巡检");
if(q("#teamConnection")){
  ok(!performance.getEntriesByType("resource").some(r=>r.name.includes("/api/")), "独立入口不调用任务库");
  ok(q("main").scrollWidth<=q("main").clientWidth, "邀请面板在窄屏无横向溢出");
  ok(!q("#quickTeam") && has("#staffHire","分别发给两个"), "未安装工具时说明要邀请两个会话，不显示无法使用的快速组队");
  await click("#staffInvite");
  ok(copied.at(-1).includes("常驻式") && !copied.at(-1).includes("326"), "复制的邀请含接单方式，不包含私人目标");
}
ok(!q("#staffHire").hidden && qtxt("#staffHireBtn")==="收起邀请", "0 人时自动展开邀请面板且按钮显示收起邀请");
ok(q("#staffSend").disabled === true, "没有成员时发送按钮禁用");
ok((q("#staffSend").getAttribute("title")||"").indexOf("先邀请员工")>=0, "禁用原因写在 title：" + (q("#staffSend").getAttribute("title")||""));
errorsOk();
"""

JS_QUICK = r"""
await until(()=>q("#createTeam"),12000);
await click("#createTeam");
await until(()=>q("#quickTeam"),5000);
setVal(q("#staffText"), "只保存，请勿发送");
ok(!q('#quickTool option[value="ghost"]') && q("#quickTool").value==="ok", "快速组队只展示可用工具");
setVal(q("#quickLimit"), "0");
await click("#quickTeam");
ok(!q("#modal.on"), "额度无效不能进入启动确认");
setVal(q("#quickLimit"), "6");
await click("#quickTeam");
ok(has("#dialog","启动 2 名成员") && has("#dialog","合计 12 次") && has("#dialog","产生费用"), "确认前说明人数、每日总次数与费用风险");
await click("#dialog [data-close]");
ok(!q(".member") && q("#quickLimit").value==="6", "取消不启动成员，保留选择");
q("#quickTool").value="bad";
await click("#quickTeam");
await click("#dlgOk");
ok(await waitToast("启动失败") && !q("#dlgOk").disabled && !q(".member"), "工具启动失败后可以修改重试");
await click("#dialog [data-close]");
q("#quickTool").value="ok";
await click("#quickTeam");
await click("#dlgOk");
ok(await until(()=>qa(".member").length===2,5000), "确认后恰好两位成员");
ok(q("#staffHire").hidden && q("#staffText").value==="只保存，请勿发送", "组队后自动收起邀请，草稿仍在");
ok(has(".staff-top","常驻 0") && has(".staff-starting","正在确认接单状态"), "尚未通过常驻验证时不显示接单成功");
ok(qa(".staff-duty").every(d=>tx(d).includes("0 / 6 次")), "每位新成员都使用确认的上限");
ok(q("main").scrollWidth<=q("main").clientWidth, "组队后窄屏无横向溢出");
await click("#staffHireBtn");
q("#quickTarget").value="6";
await click("#quickTeam");
ok(has("#dialog","启动 4 名成员") && has("#dialog","合计 24 次"), "扩充至六人只确认新增的四人和新增额度");
await click("#dlgOk");
ok(await until(()=>qa(".member").length===6 && !q("#quickTeam"),5000), "已达六人不再提示快速扩充");
errorsOk();
"""

JS_WEBCHECK = r"""
await until(()=>q('.goal-web'),12000);
ok(qa('.goal-web').length===2 && has('.goal-panel','第 1 轮 · 已退回给 bob') && has('.goal-panel','第 2 轮 · 未通过'), '窄屏可回看两轮静态检查与准确退回对象');
ok(has('.goal-panel','找不到 old-') && has('.goal-panel','工作台未运行网页') && !q('[data-goal-zip]') && !q('[data-site-zip]'), '报告实际错误与未运行边界，不提供失败交付包');
ok(!q('[data-retry]') && has('.goal-panel','再让 bob 修一次') && q('main').scrollWidth<=q('main').clientWidth, '长路径不溢出，不能原地重试失败的总验收');
function pick(id){const el=q('#goalPicker');el.value=id;el.dispatchEvent(new Event('change'));}
await click('#openResults');
ok(qa('.staff-shipped [data-open-goal]').length===1 && has('.staff-shipped','目标 1 · 交付可打开的网页'), '同名目标只把总验收通过的列入已交付清单');
ok(has('.staff-result-list','仅分项通过'), '受阻目标的归档明确标记未整体交付');
ok(has('.staff-result-list','历史分项，已被替代') && !q('.staff-inboxrow [data-download]') && q('.staff-inboxrow [data-version]').dataset.version===IDS.done, '首页指向已交付网页而非单个文件，旧件标为历史分项');
ok(q('.staff-shipped').scrollWidth<=q('.staff-shipped').clientWidth && q('.staff-shipped button').getBoundingClientRect().bottom<=innerHeight, '窄屏交付入口可见且不横向溢出');
await click('.staff-shipped [data-open-goal]');
ok(q('#goalPicker').value===IDS.done && !q('#modal.on'), '从正式成果直接定位到正确的交付版');
ok(has('.goal-panel','第 2 轮 · 通过') && has('.goal-panel','site/index.html') && q('[data-goal-zip]'), '已修正版显示检查历史、正确入口和下载按钮');
ok(q('.goal-site .primary').dataset.siteZip===IDS.done && has('.goal-site','保留整个 site') && q('main').scrollWidth<=q('main').clientWidth,'窄屏优先展示网页成品，提示不要只下载单个文件');
ok(qa('[data-revise]').length===1 && q('.goal-site [data-revise]').getBoundingClientRect().bottom<=innerHeight,'下载与继续修改在同一处，首屏即可操作');
await click('[data-site-zip]');
ok(await until(()=>downloads[0]?.name==='网页成品-'+IDS.done.slice(0,10)+'.zip') && blobs[0].type==='application/zip','点击成品下载正确版本的网页压缩包');
await click('[data-goal-zip]');
ok(await until(()=>downloads[1]?.name==='goal-'+IDS.done.slice(0,10)+'.zip') && blobs[1].size>blobs[0].size,'完整验收包仍可单独下载');
await click('[data-copydelivery]');
ok(copied.at(-1).includes('site/index.html') && copied.at(-1).includes('未运行网页'), '复制交付摘要保留网页入口和未验证边界');
pick(IDS.blocked);
await click('.goal-panel [data-web-retry]');
ok(await until(()=>has('.goal-panel', 'bob · 执行') && !q('[data-web-retry]'),5000), '人工确认后只重派原分项');
errorsOk();
"""

JS_PROGRESS = r"""
await until(()=>q('.goal-panel'),12000);
const work=id=>'.goal-worklist [data-find="'+id+'"]';
const alertFor=id=>'.staff-attention [data-find="'+id+'"]';
const clarify='.staff-attention [data-clarify="'+IDS.blocked+'"]';
function pick(id){const el=q('#goalPicker');el.value=id;el.dispatchEvent(new Event('change'));}
ok(q('#goalPicker').value===IDS.active && has('.staff-attention','目标 1 · 整理年度销售报告'), '同名目标的待办标明对应序号');
ok(qa('.goal-worklist button').length===4 && has('.goal-strip','1 / 4 分项通过') && has('.goal-worklist','清源 · 执行 · 已通过'), '四项进度与已通过数一致');
ok(!q(work(IDS.old)) && has(work(IDS.redo),'第 2 次 · 处理中') && has(work(IDS.redo),'核对各季度汇总'), '返修只显示当前一轮和实际执行人');
const reviewState=IDS.shift?'观秋 已提交 → 清源 复核 · 等待接单（接替 晨光）':'观秋 已提交 → 晨光 复核 · 排队第 1 位';
ok(has(work(IDS.review),reviewState) && has('.goal-worklist','晨光 · 执行 · 处理中'), IDS.shift?'空闲非作者接手排队的复核，原员工继续执行':'区分同一员工手里的工作与排队中的指定复核');
ok(document.documentElement.scrollWidth<=innerWidth && !q('.staff-inboxrow'), '多分项窄屏不溢出，未完成的目标不在首页推荐分项下载');
ok(IDS.shift?has('.staff-count','待接单 1')&&!has('.staff-count','排队'):has('.staff-count','排队 1'), '团队概览区分等待接单与排队');
await click(work(IDS.review));
const reviewCard='[data-tid="'+IDS.review+'"]';
ok(q(reviewCard).classList.contains('staff-flash'), '点击复核进度定位实际复核单');
ok(IDS.shift?has(reviewCard,'等待接单')&&has(reviewCard,'接替 晨光'):has(reviewCard,'排队第 1 位'), '工单和分项卡显示一致的接单状态和交接记录');
setVal(q('#staffText'),'不发送的另一个目标');
pick(IDS.active);
await click(alertFor(IDS.blocked));
ok(q('#goalPicker').value===IDS.blocked && q('#goalScope').getAttribute('aria-pressed')==='true' && !q('[data-tid="'+IDS.active+'"]'), '跨目标处理时卡片同步切换，保留只看本目标');
q('.staff-page').remove();window.mountStaff({id:'personal',tasks:[]},q('#teamSlot'));
await until(()=>q('#goalPicker'),5000);
ok(q('#goalPicker').value===IDS.blocked && q('#staffText').value==='不发送的另一个目标', '同一标签页重新进入后找回目标和普通草稿');
await click(clarify);
ok(has('#dialog','目标 1 · 整理年度销售报告') && q('#dialog').scrollWidth<=q('#dialog').clientWidth,'补充前可确认具体目标，窗口不溢出');
setVal(q('[data-f="clarification"]'),'按自然年统计');
await click('#dialog [data-close]');
pick(IDS.active);
await click(clarify);
ok(q('[data-f="clarification"]').value==='按自然年统计','跨目标查看后重新打开，补充内容未丢失');
await click('#formGo');
ok(await until(()=>!q(clarify) && q('#goalPicker').value===IDS.blocked && has('.goal-strip','规划'),5000),'补充成功后自动回到正确的目标，无需手动切换');
pick(IDS.active);
ok(qa('.goal-worklist button').length===4 && q('#staffText').value==='不发送的另一个目标','其他目标和草稿未被覆盖');
errorsOk();
"""

JS_PORTFOLIO_FIRST = r"""
await until(()=>q('#createTeam'),12000);
await click('#projectsTab');
ok(has('#pfCards','从一个项目开始') && q('#pfReport').disabled && has('#pfSchedule','组建团队'),'未建团队也能找到接入项目入口，空汇总禁用');
await click('[data-pf=add]');
setVal(q('#pfName'),'先行项目');
await click('.pf-submit button');
ok(await until(()=>!q('dialog')&&has('#pfCards','先行项目')) && has('#pfStats','1 个项目'),'首次创建项目不用先注册员工');
await click('[data-pf=new]');
ok(q('#staffProject').selectedOptions[0].textContent==='先行项目' && q('#staffSend').disabled && has('#sendReason','先邀请员工'),'没有员工时保留项目归属，提示如何开始');
setVal(q('#staffText'),'待团队就位后发送');
await click('#projectsTab');
await click('[data-pf=new]');
ok(q('#staffText').value==='待团队就位后发送' && document.documentElement.scrollWidth<=innerWidth,'切换总览后保留未发送草稿，无横向溢出');
errorsOk();
"""

JS_PORTFOLIO = r"""
await until(()=>q('.staff-page #staffText'),12000);
const visible=s=>!!q(s)?.getClientRects().length;
const fits=()=>document.documentElement.scrollWidth<=innerWidth && ['main','.pf-dialog .staff-preview-body'].every(s=>!q(s)||q(s).scrollWidth<=q(s).clientWidth);
const sel=(k,act)=>'[data-project="'+k+'"]'+(act?' [data-pf="'+act+'"]':'');
const select=(s,v)=>{q(s).value=v;q(s).dispatchEvent(new Event('change',{bubbles:true}));};
const close=()=>click('dialog [data-close]');
const submit=async()=>{await click('.pf-submit button');if(!await until(()=>!q('dialog'),2200))throw Error('保存失败 '+qtxt('.pf-error'));};
const add=async(name,path)=>{
  await click('#pfAdd');setVal(q('#pfName'),name);if(path)setVal(q('#pfPath'),path);
  await submit();return qa('[data-project]').find(el=>tx(el).includes(name)).dataset.project;
};
await click('#projectsTab');
ok(visible('#portfolio')&&!visible('#staffText')&&fits(),'切换总览和团队，未创建项目时显示引导');
const a=await add('甲站',IDS.directory), b=await add('乙站'+'abcdef'.repeat(9));
ok(has('#pfStats','2 个项目') && fits(),'目录项目和超长名称项目都能建，不撑破页面');
await click(sel(a,'agent'));
ok(has('dialog',IDS.directory)&&has('dialog','--project '+a)&&fits(),'接入说明展示匹配本项目的命令、路径和权限范围');
await click('#pfCopyAgent');await close();
ok(copied.at(-1).includes('--project '+a)&&copied.at(-1).includes('--summary')&&!copied.at(-1).includes(b),'复制给 Agent 的是本项目读写进展说明');
await click(sel(b,'note'));
setVal(q('#pfSummary'),'乙站资料单独保留');setVal(q('#pfBlocker'),'需要负责人回复');
await submit();
const external=await post('/staff/projectUpdate',{project_id:'personal',key:a,cwd:IDS.cwd,actor:'外部编辑',summary:'已梳理首页目录',next:'请 @bob 核对'+'y'.repeat(80)});
ok(external.recorded && await until(()=>has(sel(a),'外部推进')) && has(sel(b),'需要负责人回复') && fits(),'外部 Agent 上报自动出现，另一项目的阻碍仍单独显示');
await click('[data-filter=risk]');
ok(qa('[data-project]').length===1&&visible(sel(b)),'只看需要跟进的项目');
await click('[data-filter=all]');setVal(q('#pfSearch'),'甲站');
ok(visible(sel(a))&&!visible(sel(b)),'按项目搜索');setVal(q('#pfSearch'),'');
await click('#pfReport');
ok(await until(()=>has('#pfText','已梳理首页目录'))&&q('#pfStyle').value==='brief'&&has('#pfText','需跟进 1')&&!q('#pfAttach')&&fits(),'默认项目速览包含最新事实与风险，不把全局汇总附到目标');
select('#pfDays','1');select('#pfStyle','detail');
ok(await until(()=>has('#pfText','最近 24 小时动态')) && has('#pfText','乙站资料单独保留') && fits(),'快速切换时段和详略，最后选择生效');
await click('#pfCopyReport');await click('#pfDownload');
ok(copied.at(-1)===q('#pfText').textContent && downloads.at(-1).name.endsWith('.txt') && await blobs.at(-1).text()===copied.at(-1),'复制、下载与当前汇总一致');await close();
await click(sel(a,'new'));setVal(q('#staffText'),'先做一版');
await click('#projectsTab');await click('#pfCompact');
ok(qa('.pf-skim').length===2 && fits(),'紧凑浏览两个项目，长文本不溢出');
await click(sel(a,'toggle'));
ok(visible(sel(a,'continue')) && fits() && q(sel(a)).getBoundingClientRect().top<innerHeight/2,'紧凑视图展开定位到项目，显示来自外部的下一步');
await click(sel(a,'report'));
ok(await until(()=>has('#pfText','外部编辑')) && !has('#pfText','乙站') && !q('#pfAttach'),'卡片简报仅供查看，只含本项目');await close();
await click(sel(a,'continue'));
ok(has('dialog','不会自动派工')&&fits(),'加入下一步前明确确认，不会自动派工');await submit();
const text=q('#staffText').value;
ok(text.startsWith('先做一版') && text.includes('核对') && q('#staffProject').value===a && has('#staffSend','发送目标') && !q('[data-select-goal]') && !qtxt('#inputNames'),'下一步保留原草稿，点名当作文字，既未发出也未自动附简报');
for(let n=0;n<2;n++){
  await click('#projectBrief');
  if(!await until(()=>q('#pfAttach')&&!q('#pfAttach').disabled))throw Error('简报未就绪');
  await click('#pfAttach');
}
ok(qtxt('#inputNames')==='项目简报.txt' && fits(),'预览确认后更新同一简报，不重复附加');
select('#staffProject',b);
ok(!q('#staffText').value && !qtxt('#inputNames') && fits(),'另一个项目看不到这份草稿和附件');
setVal(q('#staffText'),'乙站独立草稿');select('#staffProject',a);
ok(q('#staffText').value===text && has('#inputNames','项目简报.txt'),'切回项目时原稿与附件保留');
await click('#staffSend');
ok(await until(()=>visible('#toProject'))&&has('.goal-caption','甲站')&&has('.pf-context','已梳理首页目录')&&fits(),'派工后可从目标看同项目最新进展');
await click('#newGoal');await click('#projectBrief');
if(!await until(()=>q('#pfAttach')&&!q('#pfAttach').disabled))throw Error('简报未就绪');
const snapshot=qtxt('#pfText');
const notify=(actor,summary,done)=>post('/staff/projectUpdate',{project_id:'personal',key:a,cwd:IDS.cwd,actor,summary,done});
await notify('校对','刚核对空状态',true);
ok(await until(()=>visible('#pfStale'))&&q('#pfAttach').disabled&&qtxt('#pfText')===snapshot&&fits(),'有新进展不覆盖正在看的简报，提醒刷新后再附');
await click('#pfRefresh');
ok(await until(()=>has('#pfText','刚核对空状态'))&&!q('#pfAttach').disabled&&!visible('#pfStale'),'原地刷新后可确认最新简报');
await click('#pfAttach');
const writing=q('#staffText'),longText='每一条都要确认\n'.repeat(30);
setVal(writing,longText);writing.focus();writing.setSelectionRange(90,94);writing.scrollTop=198;
const beforeScroll=writing.scrollTop;
await notify('外部编辑','已检查移动端换行',false);
ok(await until(()=>has('.pf-context','已检查移动端换行'))&&q('#staffText')===writing&&document.activeElement===writing&&writing.value===longText&&
  writing.selectionStart===90&&writing.selectionEnd===94&&beforeScroll>0&&writing.scrollTop===beforeScroll&&qtxt('#inputNames')==='项目简报.txt'&&fits(),
  '外部进展刷新目标提示，不重建输入框、不丢长草稿、滚动位置、选区和附件');
await click('#toProject');
ok(visible(sel(a,'move')) && has(sel(a),'总验收 0/1') && fits(),'从目标返回项目自动展开，未验收不计为交付');
await click('#pfQueue>summary');
ok(has('.pf-roster','甲站 · 规划')&&fits(),'调度面板展示接单人和项目');
await click(sel(a,'edit'));await click('#pfArchive');await click('.pf-submit button');
ok(await until(()=>has('.pf-error','还有团队待办')) && fits(),'有待办不能误归档，提示可见');await close();
await click(sel(a,'move'));select('#pfMoveTo',b);await submit();
await click(sel(b,'toggle'));
ok(has(sel(b),'总验收 0/1')&&!has(sel(a),'总验收 0/1')&&has('.pf-roster','乙站')&&fits(),'移动目标后进度和调度一起变更');
await click(sel(b,'goal'));await click('#newGoal');
ok(q('#staffProject').value===b && q('#staffText').value==='乙站独立草稿'&&!has('.pf-context','已梳理首页目录') && fits(),'跳转到新归属，显示该项目草稿，不串上下文');
await click('#projectsTab');await click(sel(a,'clear'));await submit();
await click(sel(a,'edit'));await click('#pfArchive');await submit();
ok(!visible(sel(a))&&has('[data-filter=archived]','1'),'结束跟进后可归档，无需删除历史');
await click('[data-filter=archived]');await click(sel(a,'restore'));await submit();
ok(visible(sel(a))&&has(sel(a),'已梳理首页目录')&&!visible(sel(a,'continue'))&&fits(),'恢复项目不会重开已结束的跟进');
errorsOk();
"""

JS_LINEUP = r"""
await until(()=>q('#pfQueue'),12000);
const fit=()=>document.documentElement.scrollWidth<=innerWidth&&q('.pf-roster').scrollWidth<=q('.pf-roster').clientWidth;
const titles=()=>qa('.pf-queued span').map(tx).join(' / ');
await click('#pfQueue>summary');
await click('.pf-lineup>summary');
ok(qa('.pf-queued').length===5 && /合并收入.*整理问题目录.*确认主持人.*算平均数.*核对会场/.test(titles()) && fit(),
   '展开完整待接单队列，按项目轮转，长标题不横向溢出');
ok(qa('[data-pf=prefer]').map(el=>el.dataset.key).join()===[IDS.next,IDS.urgent].join(),'每个后续项目只有第一项可优先');
await click('[data-pf=prefer][data-key="'+IDS.urgent+'"]');
ok(await until(()=>q('[data-pf=unprefer]')?.dataset.key===IDS.urgent) && q('#pfQueue').open && q('.pf-lineup').open &&
   /确认主持人.*合并收入.*整理问题目录.*核对会场.*算平均数/.test(titles()) && fit(), '优先下一项的结果立即可见，保持队列展开');
await click('[data-pf=unprefer]');
ok(await until(()=>!q('[data-pf=unprefer]')) && /合并收入.*整理问题目录.*确认主持人.*算平均数.*核对会场/.test(titles()) && fit(),
   '接单前可取消优先，恢复原队列');
await click('[data-pf=prefer][data-key="'+IDS.next+'"]');
ok(await until(()=>q('[data-pf=unprefer]')?.dataset.key===IDS.next) && has('.pf-queued','整理问题目录') && fit(), '重新优先另一个项目，不绕过同项目的第一项');
errorsOk();
"""

JS_STAGED = r"""
await until(()=>q('.goal-panel'),12000);
const visible=s=>!!q(s)?.getClientRects().length;
const fits=()=>document.documentElement.scrollWidth<=innerWidth && q('main').scrollWidth<=q('main').clientWidth;
const ticket=id=>'[data-tid="'+id+'"]';
function choose(id){
  if(innerWidth>800)q('[data-select-goal="'+id+'"]').click();
  else{const el=q('#goalPicker');el.value=id;el.dispatchEvent(new Event('change'));}
}
ok(innerWidth>800?visible('.goal-nav-list')&&!visible('#goalPicker'):!visible('.goal-nav-list')&&visible('#goalPicker'), '窄屏使用下拉，桌面显示目标列表');
ok(visible('#newGoal') && !visible('#staffText') && !visible('#teamManagement') && fits(), '先看进度，不用越过编辑框和成员列表');
ok(has('.goal-strip','复核') && has('.goal-worklist','会自动交接') && has('.goal-work[data-state="waiting"]','已通过 1/2') && !q('.staff-attention'), '有一份待复核，汇总等待且不误报失联');
ok(has('.goal-work[data-state="waiting"] small','晨光 复核 砚秋') && !has('.goal-work[data-state="waiting"] small','清源'), '等待只列出仍要做的那次复核');
await click('.goal-work[data-state="waiting"]');
ok(visible(ticket(IDS.total)) && has(ticket(IDS.total),'东店.csv') && !q(ticket(IDS.total)+' [data-wake]') && fits(), '等待项打开对应工单，能看到来源文件，不能提前唤醒');
await click(ticket(IDS.total)+' [data-find="'+IDS.east+'"]');
ok(visible(ticket(IDS.east)) && q(ticket(IDS.east)).classList.contains('staff-flash') && visible(ticket(IDS.east)+' [data-preview]'), '从汇总工单直达前置明细和预览入口');
const top=q(ticket(IDS.east)).getBoundingClientRect().top;
ok(top>=Math.max(0,q('.staff-feed').getBoundingClientRect().top)-1 && top<innerHeight, '长工单跳转后抬头可见');
await click('.goal-activity>summary');
await click('#manageTeam');
ok(visible('#toggle') && visible('#initiative') && visible('#openPackage') && qa('.member').length===4 && fits(), '成员、巡检、暂停和全队汇编均能找到');
await click('#manageTeam');
await click('#newGoal');
ok(visible('#staffText') && document.activeElement===q('#staffText') && visible('[data-example="4"]'), '一键新建并聚焦，组队后也有示例');
await click('[data-example="4"]');
ok(q('#staffText').value.includes('第三人') && fits(), '分组示例实际可填入，编辑时没有横向溢出');
setVal(q('#staffText'),'核对 x.y+tag@example.com 的费用');
ok(has('#staffSend','发送目标') && !visible('#staffSuggest'), '包含邮箱不误变成点名提问');
choose(IDS.previous);
ok(visible('.goal-site [data-goal-zip]') && visible('.goal-site [data-revise]') && !visible('#staffText') && has('#newGoal','继续草稿'), '切换到旧目标后能下载、修改，未发送草稿仍可见');
choose(IDS.active);
ok(q('[data-select-goal][aria-current="true"]').dataset.selectGoal===IDS.active && visible('.goal-worklist'), '切换后目标列表和右侧进度一致');
await click('#newGoal');
ok(q('#staffText').value.includes('example.com'),'草稿未被切换覆盖');
setVal(q('#staffText'),'请@知微 复核 x.y+tag@example.com 的费用');
await click('#staffSend');
ok(await until(()=>visible('.staff-item[data-kind="mention"]') && !visible('#staffText'),5000) && fits(), '有目标时提问会展开并跳转到工单，不把邮箱当成另一个人');
await click('.goal-activity>summary');
await click('#newGoal');
setVal(q('#staffText'),'/讨论 还需要哪些资料？');
await click('#staffSend');
ok(await until(()=>visible('.staff-feed .discussion.staff-flash'),5000) && fits(), '发起讨论也会展开并定位对话');
await click('#newGoal');
setVal(q('#staffText'),'核对新一期费用');
q('#staffSend').click();
setVal(q('#staffText'),'这是下一条草稿');
ok(await until(()=>has('.goal-panel h2','新一期费用'),5000) && visible('#staffText') && q('#staffText').value==='这是下一条草稿', '发送途中输入新内容不被旧请求清空');
await click('#newGoal');
ok(has('#newGoal','继续草稿') && !visible('#staffText') && fits(),'收起编辑后仍能找到草稿');
errorsOk();
"""

JS_BLOCKED = r"""
await until(()=>q('[data-clarify]'),12000);
ok(has('.staff-item[data-kind="plan"]','规划受阻，尚未派工') && has('.staff-item[data-kind="plan"]','受阻原因') && !has('main','直接作答或转为讨论'), '受阻不误报直接作答或转交');
ok(has('main','成员仍能交付完整代码和文档'), '本机权限全关时说明仍能交付代码');
await click('[data-clarify]');
ok(has('#dialog','保留原目标和资料') && has('#dialog','请确认验收范围'), '重新规划前展示原因和资料去向');
setVal(q('[data-f="clarification"]'), '只交付网页源文件');
await click('#formGo');
ok(await until(()=>!q('[data-clarify]') && has('main','只交付网页源文件'),5000), '补充要求后回到规划');
ok(q('main').scrollWidth<=q('main').clientWidth, '受阻处理窄屏不溢出');
errorsOk();
"""

JS_ATTENTION = r"""
await until(()=>q(".staff-attention"),12000);
ok(has(".staff-attention","今日 5 次调用已用完") && has(".staff-attention","自动值守已停用"), "区分额度耗尽和手动停用");
ok(!q("[data-wake]") && !q("[data-resume]"), "自动值守不引导用户去找不存在的外部会话");
window.prompt=()=>"7";
await click('.staff-attention [data-quota="'+IDS.first+'"]');
ok(await until(()=>has('.member[data-member="'+IDS.first+'"]',"5 / 7 次"),5000), "顶部调整额度后保留已用次数");
await click('.staff-attention [data-duty="'+IDS.second+'"]');
ok(await until(()=>!q(".staff-attention") && has(".staff-starting",IDS.second),5000), "恢复后待办提示更新为等待接单验证");
errorsOk();
"""

JS_SINGLE = r"""
await until(function(){return q("#staffSend");},12000);
var badDraft="@未加入的成员 请核对这三笔费用";
setVal(q("#staffText"), badDraft);
await click("#staffSend");
ok(await until(()=>has("#toast", "发送失败"),5000), "指定未入职员工时显示发送失败");
ok(q("#staffText").value===badDraft && sessionStorage.getItem("gm.draft.isolated.personal")===badDraft && !q("#staffSend").disabled, "发送失败保留草稿，可以修改重试");
setVal(q("#staffText"), "核对这三笔费用");
ok(q("#staffSend").disabled && has("#sendReason", "执行成员"), "只有主 AI 时说明为什么不能直接发目标");
await click("#inviteNext");
ok(!q("#staffHire").hidden && document.activeElement===q("#staffInvite"), "邀请成员直接定位到复制邀请");
setVal(q("#staffText"), "/讨论 如何复核？");
ok(q("#staffSend").disabled && has("#sendReason", "至少需要两位"), "单人不能发起全员讨论");
setVal(q("#staffText"), "核对这三笔费用");
await click("#askLead");
ok(q("#staffText").value==="@alice 核对这三笔费用" && !q("#staffSend").disabled, "一键改为单独提问，保留正文");
var enter=new KeyboardEvent("keydown", {key:"Enter", cancelable:true});
q("#staffText").dispatchEvent(enter);
ok(!enter.defaultPrevented && !q("#staffSend").disabled, "独立入口回车换行，不会误发");
q("#staffText").dispatchEvent(new KeyboardEvent("keydown",{key:"Enter",metaKey:true}));
ok(await until(()=>!!q('.staff-item[data-kind="mention"]'),5000), "快捷键发出单人提问");
ok(!q("#staffText").value && !sessionStorage.getItem("gm.draft.isolated.personal"), "只有成功发送后才清空文字草稿");
await click("#quickTeam");
ok(has("#dialog","启动 1 名成员"), "单人时只确认补一名成员");
await click("#dlgOk");
ok(await until(()=>qa(".member").length===2,5000) && has(".staff-top","主 AI · alice") && qa(".staff-duty").length===1, "补齐团队保留原主 AI 和原接入方式");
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

JS_DELIVERY = r"""
await until(function(){return q(".goal-delivery");},12000);
ok(has(".goal-panel","已交付") && has(".goal-panel","合计 300") && has(".goal-panel","未验证上月"),"已交付目标显示结论、用法和未验证范围");
ok(qa(".goal-delivery [data-preview]").length===2 && has(".goal-delivery","sales.csv") && has(".goal-delivery","delivery.md") && !has(".goal-delivery","分支"),"仅列出总验收对应的两个文件，不混入其他目标");
ok(q("main").scrollWidth<=q("main").clientWidth,"手机宽度交付卡无横向溢出");
await click(".goal-evidence summary");
ok(has(".goal-evidence","复核通过 · 砚秋（非作者）") && has(".goal-evidence","逐行核对 2 行") && has(".goal-evidence","两笔金额分别为 100 和 200。") && has(".goal-evidence","摘要与明细合计一致。"),"分项复核及总验收证据可以单独核对");
await click("[data-copydelivery]");
ok(copied.at(-1).includes("未验证上月") && copied.at(-1).includes("两笔金额") && copied.at(-1).includes("delivery.md") && !copied.at(-1).includes("分支"),"交付摘要包含限制、文件和依据且不混入其他目标");
await click('.goal-delivery [data-preview][data-file="sales.csv"]');
await until(function(){return q(".staff-preview table");},4000);
ok(qa(".staff-preview tbody tr").length===2 && qtxt(".staff-preview th")==="name" && qtxt(".staff-preview tr:last-child td:last-child")==="200","直接查看真实 CSV 表头与两笔明细");
ok(q(".staff-preview").scrollWidth<=q(".staff-preview").clientWidth,"手机宽度预览无横向溢出");
await click(".staff-preview [data-toggle]");
var csv="name,amount\nA,100\nB,200\n";
ok(!q(".staff-preview pre").hidden && q(".staff-preview pre").textContent===csv,"表格可切换至完整原文");
await click(".staff-preview [data-copy]");
ok(copied.at(-1)===csv,"复制的是完整文件而非摘要");
await click(".staff-preview [data-save]");
ok(downloads[0]?.name==="sales.csv" && await blobs[0].text()===csv,"可从预览下载原文件");
await click(".staff-preview [data-close]");
await click('.goal-delivery [data-preview][data-file="delivery.md"]');
await until(function(){return q(".staff-preview pre");},4000);
ok(!q(".staff-preview table") && has(".staff-preview pre","环比上升 12%"),"Markdown 只展示原文，不残留之前的表格");
await click(".staff-preview [data-close]");
function pick(id){var el=q("#goalPicker");el.value=id;el.dispatchEvent(new Event("change"));}
pick(IDS.plan2);
ok(!q(".goal-delivery") && !q(".goal-evidence") && !q("[data-copydelivery]") && has(".goal-panel","分项通过"),"仅分项通过不展示总验收结果");
pick(IDS.answer);
await click("[data-copydelivery]");
ok(has(".goal-summary","最后一句。") && copied.at(-1)==="完整答复。".repeat(100)+"最后一句。","超过 460 字的答复完整展示且可复制");
pick(IDS.plan1);
setVal(q("#staffText"),"另一个未发送的任务");
await click("[data-revise]");
await until(()=>q("#revisionText"),4000);
ok(q("#revisionSend").disabled && has(".revision-choices","sales.csv") && has(".revision-choices","delivery.md") && has("#revisionCount","2 份"),"修改前展示沿用资料，空要求不能发送");
ok(q(".staff-revise").scrollWidth<=q(".staff-revise").clientWidth,"修改窗口窄屏无横向溢出");
const visibleSend=()=>{const r=q('#revisionSend').getBoundingClientRect();return r.top>0 && r.bottom<=Math.min(innerHeight,q('.staff-revise').getBoundingClientRect().bottom);};
ok(visibleSend() && q('.revision-choices').clientHeight>40,'短屏保留文件选择区域，发送按钮完整可见');
await click(".revision-choices label:nth-child(2) input");
setVal(q("#revisionText"),"加上每笔金额的占比");
var first=new DataTransfer();first.items.add(new File(["补充"],"初稿.txt"));
q("#revisionFiles").files=first.files;q("#revisionFiles").dispatchEvent(new Event("change"));
await click(".staff-revise [data-close]");
ok(q("#staffText").value==="另一个未发送的任务" && q("#goalPicker").options.length===3,"取消修改不发送、不覆盖已有草稿");
await click("[data-revise]");
await until(()=>q("#revisionText"),4000);
ok(q("#revisionText").value==="加上每笔金额的占比" && has("#revisionCount","2 份") && has("#revisionAdded","初稿.txt"),"同一目标再次打开保留修改要求、文件选择和补充资料");
var extra=new DataTransfer();extra.items.add(new File(["a".repeat(120000)],"new.txt"));
q("#revisionFiles").files=extra.files;q("#revisionFiles").dispatchEvent(new Event("change"));
ok(q("#revisionSend").disabled && has("#revisionError","120 KB"),"补充资料与沿用文件统一计算上限");
ok(visibleSend() && q('#revisionError').getBoundingClientRect().bottom<innerHeight,'超限原因和发送操作不需要滚动寻找');
await click("#revisionClear");
var bad=new DataTransfer();bad.items.add(new File([new Uint8Array([255])],"wrong.txt"));
q("#revisionFiles").files=bad.files;q("#revisionFiles").dispatchEvent(new Event("change"));
await click("#revisionSend");
ok(await until(()=>has("#revisionError","UTF-8"),4000) && q("#revisionText").value.includes("占比") && !q("#revisionClear").disabled,"补充文件不可读时保留修改要求，允许更正");
await click("#revisionClear");
await click("#revisionSend");
await until(()=>!q(".staff-revise"),4000);
ok(has(".goal-panel h2","加上每笔金额的占比") && has(".goal-versions","查看上一版") && q("#staffText").value==="另一个未发送的任务","提交后定位到修改版，不覆盖普通目标草稿");
await click("[data-version]");
ok(has(".goal-delivery","sales.csv") && has(".goal-versions","查看修改版"),"上一版依旧可以下载且可切回修改版");
await click("[data-version]");
ok(has(".goal-panel h2","加上每笔金额的占比"),"修改版和原版双向可达");
errorsOk();
"""


JS_COMPARISON = r"""
await until(()=>q(".version-compare"),8000);
await click('details[data-dkey^="diff-"] summary');
ok(has(".version-compare","新增") && has(".version-compare","移除") && qa("[data-diff]").length===1,"区分新增、移除和修改，只为唯一配对的文件提供对照");
const pairs=qa('.version-pair').slice(1);
ok(pairs.at(-1).innerText.includes('未变') && pairs.filter(r=>r.querySelectorAll('[data-preview]').length===2).every(r=>new Set(Array.from(r.querySelectorAll('[data-preview]'),x=>x.dataset.file)).size===1),'变化排在未变文件前，按同名文件严格对齐');
await click("[data-diff]");
await until(()=>q(".staff-diff pre"),4000);
ok(qa(".staff-diff pre").map(p=>p.textContent).join("/")==="A,100/A,110" && has(".staff-diff","第 2 行"),"只展示发生变化的范围，略过相同的表头和末行");
ok(q(".staff-diff").scrollWidth<=q(".staff-diff").clientWidth && q("main").scrollWidth<=q("main").clientWidth,"窄屏对照没有横向溢出");
await click(".staff-diff [data-close]");
errorsOk();
"""

JS_RESULTS = r"""
await until(function(){return q(".staff-top");},12000);
ok(has(".staff-attention","口径有争议") && !!q('.staff-attention [data-retry="'+IDS.work7+'"]'), "首页列出裁决原因及受阻重试入口");
await click('.staff-attention [data-find="'+IDS.work5+'"]');
ok(q('[data-tid="'+IDS.work5+'"]').classList.contains("staff-flash"), "从顶部定位到裁决工单，不直接采纳");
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
   "派给可交付代码和文档成员且 requires=read 时显示能力不足警告");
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
ok(has('[data-tid="'+IDS.work7+'"]',"重试") && has('[data-tid="'+IDS.work7+'"]',"受阻原因"),
   "受阻工单显示原因与重试");
ok(has(".member[data-member='清源']","空闲") && has(".member[data-member='清源']","工作区"), "成员卡显示空闲与工作区入口");
ok(has(".member[data-member='砚秋'] .staff-cap","可交付代码和文档"), "成员卡显示能力标签");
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

await click(c2+" [data-copytext]");
ok(copied.at(-1)==="本月合计 300，环比上升 12%。","正式成果可直接复制文字正文");
await click(c9+" [data-preview]");
await until(function(){return q('.staff-preview [role=alert]');},4000);
ok(has(".staff-preview","交付物缺失或已被修改") && !q(".staff-preview pre") && !q(".staff-preview [data-save]"),"篡改的文件不展示预览或下载入口");
await click(".staff-preview [data-close]");
ok(q("#modal.on") && q(c9),"关闭预览返回原成果列表");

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

// 重试恢复原先位置：清源尚未接单，这张单比新转交的那张更早。
await click('[data-tid="'+IDS.work7+'"] [data-retry]');
ok(await until(function(){return !q('[data-tid="'+IDS.work7+'"] [data-retry]');},5000), "重试后不再显示重试按钮");
ok(await waitToast("已重新派发"), "重试有可见反馈：" + lastToast());
ok(!has('[data-tid="'+IDS.work7+'"]',"受阻") && has('[data-tid="'+IDS.work7+'"]',"等待接单")
   && qa('.staff-item').some(el=>tx(el).includes('接手自 砚秋')&&tx(el).includes('排队第 2 位')),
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
ok(qtxt("#openPackage").indexOf("汇编全队成果")===0, "还没整理时按钮叫「汇编全队成果」：" + qtxt("#openPackage"));
ok(!q("#downloadPackage"), "没点开前不直接生成或下载");

await click("#openPackage");
await until(function(){return q("#modal").classList.contains("on");}, 2000);
ok(has("#dialog","团队总包") && has("#dialog","收进一个文件夹") && has("#dialog","历史版本"), "先给交付包说明弹层（不是直接动手）");
ok(!!q("#assemblePackage"), "未整理时给出「整理交付包」按钮");
ok(has("#dialog","README.md") && has("#dialog","deliverables.zip"), "说明讲清包里有什么：README、清单、文件、zip");
ok(has("#dialog","未完成或未通过验收的条目"), "说明明确会列出未完成/未通过的条目");

await click("#assemblePackage");
await until(function(){return !!q("#downloadPackage") && !!q("#openPackageFolder");}, 20000);
ok(q("#modal").classList.contains("on"), "整理完成仍停留在交付包弹层");
ok(has("#dialog","项已验收成果") && has("#dialog","个文件") && has("#dialog","已交付目标"), "整理后显示成果数、文件数与目标成品入口提示");
ok(has("#dialog",".task-center/employees/deliverables/") && has("#dialog","/staff/package?project_id="),
   "显示文件夹路径与可复制的下载链接");
ok(!!q("#downloadPackage") && !q("#downloadPackage").disabled, "有 zip 时「下载压缩包」按钮可用");
ok(has("#dialog","README.md") && has("#dialog","manifest.json") && has("#dialog","files/")
   && has("#dialog","作者"), "包内结构说明与文件清单（含作者）都在弹层里");
ok(qtxt("#openPackage").indexOf("团队总包")===0, "整理后顶部按钮变成「团队总包」：" + qtxt("#openPackage"));
ok(!!q("#copyPackageLink") && !!q("#copyPackagePath") && !!q("#assemblePackage"), "有复制链接、复制路径与重新整理按钮");

await click("#downloadPackage");
await until(function(){return (document.body.innerText||"").indexOf("已开始下载交付包压缩包")>=0;}, 4000);
ok((document.body.innerText||"").indexOf("已开始下载交付包压缩包")>=0, "点「下载压缩包」有可见反馈（toast）");

await click("#openPackageFolder");
await wait(900);
errorsOk();
"""

JS_BROWSER = r"""
await until(()=>q(".goal-panel"),12000);
// 1) 新目标：浏览器验收勾选、与 Python 联合测试互斥（composer 在窄屏下先展开）
await click('#newGoal');
await until(()=>q('#testBrowser'),4000);
ok(q('#testBrowser') && q('#testPython'), "本机可用时显示浏览器验收勾选");
ok(q('#browserScope').hidden && qa('label.staff-auto').some(l=>tx(l).includes('总验收前用 Chrome 实测网页')), "未勾选时不展开说明，标题写明用途");
await click('#testPython');
ok(q('#testPython').checked && !q('#pythonScope').hidden, "勾选 Python 联合测试展开说明");
await click('#testBrowser');
ok(q('#testBrowser').checked && !q('#testPython').checked && !q('#browserScope').hidden && q('#pythonScope').hidden,
   "浏览器验收与 Python 联合测试互斥，勾选后展开适用范围");
await click('#testBrowser');
ok(q('#browserScope').hidden && !q('#testBrowser').checked, "取消勾选后说明收起");
// 2) 已交付目标：两轮浏览器验收结果、仅预设步骤边界、复制摘要
function pick(id){const el=q('#goalPicker');el.value=id;el.dispatchEvent(new Event('change'));}
pick(IDS.done);
await until(()=>has('.goal-panel','已交付'),4000);
ok(has('.goal-panel','浏览器只验证了预设步骤') && has('.goal-panel','site/index.html'), "已交付网页说明只验证预设步骤，并指明入口");
ok(has('.goal-panel','浏览器验收 · 第 1 轮 · 已退回') && has('.goal-panel','第 3 步 expect #result 预期 14 · 实际 21')
   && has('.goal-panel','浏览器验收 · 第 2 轮 · 通过') && has('.goal-panel','1280px · 通过 3 / 3 步'),
   "展示两轮浏览器验收：失败轮的实际结果与通过轮的两个宽度");
ok(has('.goal-panel','填写 #qty 为 7') && has('.goal-panel','点击 #calc') && has('.goal-panel','检查 #result 显示 14'),
   "浏览器验收步骤以人读形式列出");
await click('[data-copydelivery]');
ok(copied.at(-1).includes('浏览器验收 · Chrome 桌面') && copied.at(-1).includes('网页静态检查：')
   && !copied.at(-1).includes('未运行网页'), "启用浏览器验收的摘要写实测结果，不再写未运行网页");
// 3) 步骤写错的阻止目标：修正步骤并重跑
pick(IDS.plan);
await until(()=>has('.goal-panel','受阻'),4000);
ok(has('.goal-panel','可修正验收步骤并重跑') && q('[data-browser-steps]') && has('.goal-panel','再让 清源 修一次'),
   "浏览器两轮失败后同时提供原作者返工与修正步骤两条路");
await click('[data-browser-steps]');
await waitModal(true);
ok(has('#dialog','修正验收步骤并重跑') && has('#dialog','不消耗作者返工次数'), "修正步骤先弹表单并说明代价");
ok(q('#dialog [data-f="steps"]').value.includes('"text":"99"'), "表单预填当前（写错的）步骤");
setVal(q('#dialog [data-f="steps"]'), 'not json');
await click('#formGo');
ok(await until(()=>q('#formErr').classList.contains('on'),2000) && has('#formErr','不是合法的 JSON') && q('#modal').classList.contains('on'),
   "非法 JSON 不提交，错误留在表单里");
setVal(q('#dialog [data-f="steps"]'), JSON.stringify([{fill:"qty",value:"3"},{click:"calc"},{expect:"result",text:"6"}]));
await click('#formGo');
ok(await until(()=>!q('#modal').classList.contains('on'),4000), "提交后关闭表单");
ok(await until(()=>has('.goal-panel','检查 #result 显示 6'),5000), "目标面板换成修正后的步骤");
ok(has('.goal-panel','浏览器验收 · 第 2 轮 · 通过') && has('.goal-panel','1280px · 通过 3 / 3 步') && !q('[data-browser-steps]'),
   "新步骤重跑通过，不再显示受阻操作");
ok(has('.goal-summary','下一步由主 AI 对照原始目标'), "重跑通过后回到主 AI 总验收，而不是宣布交付");
ok(await waitToast('验收步骤已更新'), "修正步骤有明确 toast：" + lastToast());
errorsOk();
"""

JS_STALE = r"""
await until(()=>q(".staff-top"),12000);
ok(!!q("#restartServer") && has(".staff-stale","运行的是旧代码"), "服务运行旧代码时页面提示并提供重启按钮");
ok(has(".staff-stale","重启后新功能才生效"), "提示说明为什么要重启");
await click("#restartServer");
ok(await waitToast("重启失败：登录看护未运行"), "没有登录看护时拒绝自动重启并说明原因：" + lastToast());
ok(q("#restartServer") && !q("#restartServer").disabled && has(".staff-stale","旧代码"), "被拒后按钮恢复可用、页面没有误刷新");
errorsOk();
"""

SCENARIOS = {
    "lineup": (JS_LINEUP, seed_lineup, "320,560"),
    "lineupDesktop": (JS_LINEUP, seed_lineup, "1280,900"),
    "portfolio": (JS_PORTFOLIO, seed_portfolio, "320,560"),
    "portfolioDesktop": (JS_PORTFOLIO, seed_portfolio, "1280,900"),
    "portfolioFirst": (JS_PORTFOLIO_FIRST, seed_create, "390,844"),
    "staged": (JS_STAGED, seed_staged, "320,740"),
    "stagedDesktop": (JS_STAGED, seed_staged, "1280,900"),
    "webcheck": (JS_WEBCHECK, seed_webcheck, "390,850"),
    "browser": (JS_BROWSER, seed_browser, "390,850"),
    "stale": (JS_STALE, seed_empty, "1440,1000"),
    "progress": (JS_PROGRESS, seed_progress, "360,800"),
    "progressDesktop": (JS_PROGRESS, lambda cache: seed_progress(cache, shift=True), "1280,900"),
    "blocked": (JS_BLOCKED, seed_blocked, "390,850"),
    "attention": (JS_ATTENTION, seed_attention, "390,850"),
    "quick": (JS_QUICK, seed_create, "390,850"),
    "recover": (JS_RECOVER, seed_create, "390,850"),
    "standalone": (JS_CREATE, seed_create, "390,850"),
    "single": (JS_SINGLE, seed_single, "900,1000"),
    "create": (JS_CREATE, seed_create, "1440,1000"),
    "empty": (JS_EMPTY, seed_empty, "1440,1000"),
    "legacy": (JS_LEGACY, seed_legacy, "1440,1000"),
    "comparison": (JS_COMPARISON, seed_comparison, "390,850"),
    "delivery": (JS_DELIVERY, seed_delivery, "320,560"),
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
        # 只在本场景内替换环境依赖：浏览器可用性 / 重跑结果 / 代码是否过期。
        patches, seen_browser = [], []
        if name == "browser":
            patches.append((staff.browser_check, "preflight",
                            lambda: dict(ok=True, playwright="test", chrome=True, reason="")))
            def rerun_poll(uid, parts, given):
                seen_browser.append(given)
                return dict(ok=True, runs=[dict(width=1280, passed=["第 1 步 fill #qty", "第 2 步 click #calc", "第 3 步 expect #result 预期 6"], error=""),
                                            dict(width=390, passed=["第 1 步 fill #qty", "第 2 步 click #calc", "第 3 步 expect #result 预期 6"], error="")],
                            summary="Chrome 桌面 1280px、窄屏 390px 各通过 3 步，未发现横向溢出。", version="test")
            patches.append((staff.browser_check, "poll", rerun_poll))
        if name == "stale":
            patches.append((team_server, "code_stale", lambda: True))
        saved = [(obj, attr, getattr(obj, attr)) for obj, attr, _ in patches]
        for obj, attr, value in patches:
            setattr(obj, attr, value)
        try:
            folders, ids, _ = run_scenario(name, js, seed, window_size=size)
        finally:
            for obj, attr, value in saved:
                setattr(obj, attr, value)
        if name == "browser":
            board = right_state(name)
            plan2 = staff.ticket(board, ids["plan"])
            final = staff.ticket(board, ids["blocked"])
            want = [dict(fill="qty", value="3"), dict(click="calc"), dict(expect="result", text="6")]
            check(plan2["browserSteps"] == want and final["browserSteps"] == want
                  and final["status"] == "pending" and final.get("browserCheck", {}).get("ok") is True
                  and final.get("browserHistory") and final["browserHistory"][0]["ok"] is False
                  and seen_browser and seen_browser[-1] == want,
                  "修正步骤落盘：计划与总验收都换成新步骤，重跑通过且保留失败轮次")
        if name in ("lineup", "lineupDesktop"):
            b = right_state(name)
            check(len(b["tickets"]) == 5 and staff.pending_for(staff.public(b), "alice")[0]["id"] == ids["next"],
                  "队列设置持久化且员工实际读取顺序一致，不生成额外派工")
        if name in ("portfolio", "portfolioDesktop"):
            board = right_state(name)
            tickets = board["tickets"]
            check(len(tickets) == 1 and tickets[0]["kind"] == "plan" and
                  board["_projects"][tickets[0]["projectKey"]]["name"].startswith("乙站"),
                  "只发出一次规划，移动目标后归属已落盘")
            inputs = evidence.inputs(staff.room(board), tickets[0]) if tickets else {}
            check(list(inputs) == ["项目简报.txt"] and "已梳理首页目录" in inputs["项目简报.txt"] and
                  "乙站" not in inputs["项目简报.txt"] and ids["directory"] not in inputs["项目简报.txt"],
                  "实际发送的简报只含原项目，不含绑定路径和其他项目进展")
        if name in ("standalone", "create", "quick", "portfolioFirst"):
            check(not right_state(name)["tickets"], "创建团队不发送草稿、不产生工单")
        if name == "blocked":
            t, = right_state(name)["tickets"]
            check(t["id"]==ids["id"] and t["sources"]==["说明.txt"] and t["text"]==t["goal"] and
                  t["pastBlocks"][0]["reason"]=="请确认验收范围" and t["status"]=="pending", "原单与资料、受阻历史保留")
        if name == "delivery":
            plan = right_state(name)["tickets"][-1]
            check(plan.get("basedOn") == ids["plan1"] and plan["sources"] == ["上版1-sales.csv"]
                  and "十二月销售" in plan["text"] and "占比" in plan["text"],
                  "只带入选中的文件，保留原始要求并追加修改要求")
        if name == "single":
            check([t["kind"] for t in right_state(name)["tickets"]] == ["mention"], "只创建一条提问，未派工")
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
    parser.add_argument("--only", default="", help="逗号分隔的场景名：" + ",".join(SCENARIOS))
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
