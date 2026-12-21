"""Serve the project UI and relay task operations to the local Rust service."""
import argparse
import base64
import hashlib
import http.client
import json
import mimetypes
import os
import re
import shlex
import subprocess
import sys
import threading
import time
import uuid
import webbrowser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import roundtable as rt
import staff
import duty
import portfolio
import project_watch
import repair_tree

ROOT = Path(__file__).resolve().parents[2]
lock = threading.RLock()
errors = {}
team_only = False
# 进程启动时的代码指纹。源码更新后 runner 会自动重载，但常驻前门不会：
# 比较这次启动的指纹与磁盘上的当前指纹，页面据此提示「重启生效」。
BOOT_STAMP = ""
# SSE：watch 每轮 sync 后把「项目状态指纹」记下来，订阅连接读到变化就立刻推一帧，
# 页面从 3 秒轮询变成事件驱动；指纹没变不推，帧里只有 key，正文仍走 /staff/state。
_sse_lock = threading.Lock()
_sse_state = {}   # "staff:<pid>" / "rt:<pid>" -> sha256 前 16 位
_sse_waiters = {} # key -> set of threading.Event


def code_stamp():
    """前门自己的代码指纹：连同它 import 的模块一起算。

    一个仍在存活的旧实例不会因为源码更新而获得新行为——它跑的是启动那
    一刻的字节码。所以「复用还是替换」只能以代码是否相同为准，而不是
    进程是否活着：昨天就有一个旧实例把新加的员工入口挡了一下午。"""
    digest = hashlib.sha256()
    for name in ("server.py", "roundtable.py", "staff.py", "join.py", "memory_ctx.py", "worktree.py", "evidence.py", "office.py", "goal_flow.py", "duty.py", "python_check.py", "web_check.py", "browser_check.py", "web_modules.cjs", "repair_tree.py", "pick_directory.py", "portfolio.py", "project_watch.py", "project_update.py"):
        digest.update((rt.HERE / name).read_bytes())
    return digest.hexdigest()[:16]


def code_stale():
    """True when the front door on disk has changed since this process started."""
    return bool(BOOT_STAMP) and code_stamp() != BOOT_STAMP


def retire_stale(info):
    """结束仍在跑旧代码的自家前门。

    只杀记录在案的 pid，并且先核对进程名还是 python：编号会被系统复用，
    锁还被占着本身就是「它活着」的旁证，但多一道核对总比误杀强。"""
    pid = info.get("pid")
    if not isinstance(pid, int) or pid == os.getpid():
        return
    # 用字节比较：tasklist 在中文系统输出 GBK，按文本解码会先崩在解码上
    row = subprocess.run(["tasklist", "/FI", f"PID eq {pid}"],
                         capture_output=True).stdout
    if b"python" in row.lower() and b"graph-memory-service" not in row.lower():
        subprocess.run(["taskkill", "/PID", str(pid), "/F"], capture_output=True)


def backend(path, payload=None):
    info = rt.read(data / "service.json")
    port = re.fullmatch(r"http://127\.0\.0\.1:(\d+)", info["api_url"])
    rt.require(port, "任务服务地址不可用")
    conn = http.client.HTTPConnection("127.0.0.1", int(port[1]), timeout=10)
    try:
        if path == "/api/v2/projects/adopt":
            payload["api_url"] = info["api_url"]
        body = None if payload is None else json.dumps(payload,ensure_ascii=False).encode()
        conn.request("GET" if body is None else "POST", path, body, {"Content-Type":"application/json"})
        res = conn.getresponse()
        return res.status, json.loads(res.read())
    finally:
        conn.close()


def task_api(path, payload=None):
    code, result = backend("/api/v2/"+path,payload)
    rt.require(code == 200, result.get("error","任务中心暂不可用"))
    return result


def open_folder(folder):
    if os.name == "nt":
        os.startfile(folder)
    else:
        cmd = "open" if sys.platform == "darwin" else "xdg-open"
        subprocess.run([cmd, str(folder)], check=True, timeout=15)


def pick_directory(repair=False):
    # Tk (especially Cocoa) must run on the main thread, not an HTTP worker.
    args = [sys.executable, "-B", str(rt.HERE/"pick_directory.py")]
    if repair:
        args.append("--repair")
    proc = subprocess.run(args, capture_output=True)
    rt.require(proc.returncode == 0, "无法打开目录选择窗口，请检查 Python 的 Tk 支持")
    return json.loads(proc.stdout)


def ensure_backend():
    try:
        status, info = backend("/api/service")
        if status == 200 and info["instance_id"] == rt.read(data/"service.json")["instance_id"]:
            return
    except (OSError, ValueError, KeyError, http.client.HTTPException):
        pass
    exe = ROOT/"src-tauri/target/debug"/("graph-memory-service.exe" if os.name == "nt" else "graph-memory-service")
    if not exe.is_file():
        raise SystemExit("未找到任务服务，请先构建 graph-memory-service，或使用 --team-only 启动独立团队。")
    proc = subprocess.Popen([exe,"--data-dir",data,"--port","0"], creationflags=getattr(subprocess,"CREATE_NO_WINDOW",0))
    for _ in range(80):
        time.sleep(.2)
        try:
            if rt.read(data/"service.json")["pid"] == proc.pid and backend("/api/service")[0] == 200:
                return
        except (OSError, ValueError, KeyError, http.client.HTTPException):
            pass
        if proc.poll() is not None:
            break
    raise RuntimeError("任务服务未启动，请检查数据目录与运行中的实例")


def state_file(pid):
    rt.require(isinstance(pid,str) and re.fullmatch(r"[\w-]{1,100}",pid), "项目编号无效")
    return cache/("project-"+pid+".json")


def save(b):
    rt.write(state_file(b["project_id"]), b)


def sync(b):
    if b["phase"] not in rt.END and rt.upgrade(b):
        b["published"]=False
    if rt.resync_skill(b):
        b["published"]=False
    if not b.get("published"):
        rt.publish(b)
        b["published"] = True
        save(b)
    if b["phase"] not in rt.END:
        rt.consume(b, save)
    if b["phase"] == "ready" and not b.get("logged"):
        rt.publish(b)
        summary = next(e["text"] for e in reversed(b["events"]) if e["phase"]=="draft")
        verdict="人工裁决采纳" if b.get("override") else "复核通过，待验收"
        task_api("log",dict(task_id=b["task_id"], actor="项目协作",
                 summary=f'{len(b["members"])} 位成员参与，第 {b["round"]} 轮{verdict}。'+summary[:400],
                 event_id="review-"+b["id"]))
        b["logged"] = True
        save(b)
        # 圆桌 ready 的成果回流：把最终摘要写进记忆库，event_id 幂等，
        # 失败不阻塞协作主流程（下一轮 watch 也不再重发，因为 logged 已置位）。
        try:
            task_api("memory/inject", dict(project_id=b["project_id"],
                                           task_id=b["task_id"], title=b["title"],
                                           summary=summary[:350],
                                           event_id="mem-review-"+b["id"]))
        except Exception:
            pass


def scan_projects(retry_after):
    path=cache/"employees-personal.json"
    if not path.exists():
        return
    # 文件系统慢也不能卡住员工心跳。只在写入变化时短暂占用锁，并核对绑定代次。
    projects=rt.read(path).get("_projects",{})
    for key,p in project_watch.scheduled(projects,retry_after,time.monotonic()):
        try:
            result=project_watch.observe(cache,key,p["directory"],p["binding"])
        except (OSError,ValueError):
            result=dict(issue="读取目录记录失败，请检查工作台数据目录")
        if "files" not in result and p.get("issue")==result["issue"]:
            continue
        with lock:
            b=rt.read(path)
            current=b.get("_projects",{}).get(key,{})
            try:
                changed=project_watch.apply(cache,current,p["binding"],result)
            except (OSError,ValueError):
                current["issue"]="无法保存目录记录，请检查工作台数据目录"
                changed=True
            if changed:
                b["_portfolioVersion"]=uuid.uuid4().hex
                rt.write(path,b)


def watch_projects():
    retry_after={}
    while True:
        try:
            scan_projects(retry_after)
        except Exception as exc:
            print("项目目录同步异常：",exc,flush=True)
        time.sleep(project_watch.INTERVAL)


def watch():
    while True:
        for path in cache.glob("employees-personal.json" if team_only else "employees-*.json"):
            with lock:
                try:
                    staff.sync(path,rt.read(path),task_api)
                    errors.pop(path,None)
                    staff_board=rt.read(path)
                    duty.supervise(path,staff_board)
                    sse_publish("staff:"+staff_board["project_id"],dict(staff.public(staff_board),
                                duty=duty.summary(path,staff_board),workload=staff.workload(staff_board),
                                portfolioVersion=staff_board.get("_portfolioVersion")))
                except Exception as exc:
                    errors[path]=str(exc)
        for path in (() if team_only else cache.glob("project-*.json")):
            with lock:
                try:
                    b = rt.read(path)
                    sync(b)
                    errors.pop(path,None)
                    sse_publish("rt:"+b["project_id"],
                                {k:v for k,v in b.items() if k!="receipts"})
                except Exception as exc:
                    errors[path] = str(exc)
        time.sleep(1)


def sse_publish(key, state):
    """watch 每轮后调用：状态指纹变了就唤醒订阅该 key 的所有 SSE 连接。"""
    digest = hashlib.sha256(json.dumps(state, ensure_ascii=False, sort_keys=True).encode("utf-8")).hexdigest()[:16]
    with _sse_lock:
        if _sse_state.get(key) == digest:
            return
        _sse_state[key] = digest
        events = list(_sse_waiters.get(key, ()))
    for event in events:
        event.set()


def sse_handler(handler, key):
    """一条 SSE 长连接：状态指纹变化推一帧；20 秒没变化发 ping 帧。

    连接断开（浏览器关闭/网络抖动）时清理等待事件；页面侧在断连时
    会自动回退到轮询，所以这里不需要重连逻辑。
    """
    handler.send_response(200)
    handler.send_header("Content-Type", "text/event-stream; charset=utf-8")
    handler.send_header("Cache-Control", "no-store")
    handler.send_header("X-Frame-Options", "DENY")
    handler.send_header("Connection", "close")
    handler.end_headers()
    with _sse_lock:
        event = threading.Event()
        _sse_waiters.setdefault(key, set()).add(event)
        initial = _sse_state.get(key)
    try:
        if initial is not None:
            handler.wfile.write(('data: {"key":"%s"}\n\n' % initial).encode("utf-8"))
            handler.wfile.flush()
        while True:
            if event.wait(20):
                event.clear()
                with _sse_lock:
                    digest = _sse_state.get(key)
                if digest is None:
                    continue
                handler.wfile.write(('data: {"key":"%s"}\n\n' % digest).encode("utf-8"))
            else:
                # 用 data 帧而不是注释：浏览器的 onmessage 才会被触发，
                # 客户端据此刷新 SSE 存活计时；ping 不带 key，前端不触发重绘。
                handler.wfile.write(b'data: {"ping":1}\n\n')
            handler.wfile.flush()
    except (BrokenPipeError, ConnectionResetError, OSError):
        pass
    finally:
        with _sse_lock:
            waiters = _sse_waiters.get(key)
            if waiters:
                waiters.discard(event)
                if not waiters:
                    _sse_waiters.pop(key, None)


def employees(action,body,prepared=None):
    pid=body["project_id"]
    path=state_file(pid).with_name("employees-"+pid+".json")
    b=rt.read(path) if path.exists() else None
    hired=None
    if pid=="personal":
        rt.require(not body.get("task"),"独立团队不能关联项目任务")
    if action.startswith("project"):
        rt.require(pid=="personal","请在独立团队中管理这些项目")
        rt.require(b or action=="projectSave","请先在项目总览添加项目")
        if action in ("projectStatus","projectUpdate"):
            p=portfolio.locate(b,body)
            created=False
            if action=="projectUpdate" and portfolio.note(p,body,external=True):
                b["_portfolioVersion"]=uuid.uuid4().hex
                rt.write(path,b)
                created=True
            return dict(portfolio.status(b,p,staff.workload(b),duty.summary(path,b)),recorded=created)
        if action=="projectReport":
            return portfolio.report(b,staff.workload(b),body,duty.summary(path,b))
        rt.require(action in portfolio.ACTIONS,"未知项目操作")
    if action=="restartServer":
        # 代码更新后由页面发起：只有在登录看护持有 supervisor.lock 时才退出——
        # 由看护在 15 秒内拉起新代码；没有看护就明确拒绝，不把自己停成「什么都打不开」。
        rt.require(code_stale(),"服务已经在运行最新代码")
        probe=duty.lock(cache/"supervisor.lock")
        if probe is not None:
            probe.close()
            rt.require(False,"登录看护未运行，无法自动拉起；请手动重启前门")
        def stop_soon():
            time.sleep(0.8)
            os._exit(0)
        threading.Thread(target=stop_soon,daemon=True).start()
        return {"ok":True,"restarting":True}
    if action=="folder":
        rt.require(b,"请先创建团队")
        base=staff.room(b)
        name=body.get("actor")
        release=body.get("release")
        if release is not None:
            # 打开某条正式成果目录（results/<名称>/）；空结果没有目录时明确报错，不静默建。
            rt.require(isinstance(release,str)
                       and re.fullmatch(r"[0-9-]{10}-[\w-]+-[0-9a-f]{32}",release),
                       "成果目录无效")
            results=staff.office.directory(base,"results")
            folder=rt.child(results,release)
            rt.require(folder.is_dir(),"该成果没有可打开的文件目录")
        elif name is not None:
            rt.require(isinstance(name,str) and name in b["people"],"员工不存在")
            folder=staff.office.home_path(base,b,name)
        elif body.get("package") is True:
            # 打开最终交付包文件夹（deliverables/）：没整理过就明确报错，不静默建空目录。
            folder=rt.child(base,staff.office.PACKAGE_NAME)
            rt.require(folder.is_dir(),"还没有交付包，请先点「整理交付包」")
        else:
            # 正式成果根目录：按需创建，没有成果也返回空目录而不是报错。
            folder=staff.office.directory(base,"results")
        open_folder(folder)
        return {"ok":True}
    if action=="revisionInfo":
        rt.require(b,"请先创建团队")
        root,choices,_=staff.goal_flow.revision_source(staff.room(b),b,body.get("id"))
        return dict(goal=root["text"],task=root.get("task",""),files=choices)
    if action in ("download","preview"):
        rt.require(b,"请先创建团队")
        t=staff.ticket(b,body.get("id"))
        rt.require(t["kind"]=="work" and t.get("artifacts"),"没有可下载的文件")
        files=staff.evidence.verified(staff.room(b),t)
        name=body.get("name")
        rt.require(isinstance(name,str) and name in files,"找不到交付文件")
        if action=="preview":
            return staff.evidence.preview(name,files[name],t["artifacts"][name])
        return dict(text=files[name])
    if action in ("goalPackage","sitePackage"):
        rt.require(b,"团队不存在")
        uid=body.get("id")
        rows=staff.goal_flow.groups(b).get(uid)
        rt.require(rows,"目标不存在")
        stage=staff.goal_flow.inspect(rows)["stage"]
        if action=="goalPackage" and stage=="分项通过" and not rows[0].get("goalFlow"):
            staff.goal_flow.assemble(staff.room(b),b,rows,staff.OWNER)
        else:
            rt.require(stage=="已交付","请先完成总验收")
        zpath=rt.child(staff.goal_flow.folder(staff.room(b),uid),staff.office.PACKAGE_ZIP)
        blob=zpath.read_bytes()
        if stage=="已交付":
            rt.require(hashlib.sha256(blob).hexdigest()==next(x for x in reversed(rows) if x["kind"]=="final")["zipHash"],"交付包已被替换")
        if action=="sitePackage":
            blob=staff.office.site_package(blob)
        prefix="网页成品-" if action=="sitePackage" else "goal-"
        return dict(name=prefix+uid[:10]+".zip",bytes=len(blob),b64=base64.b64encode(blob).decode("ascii"))
    if action=="package":
        # 打包下载：交付包 zip 以 base64 返回（前端做 Blob 下载）；没有就先整理，不静默给空包。
        # 注意变量别叫 data：employees() 里其它分支用的是模块级 data（数据目录），
        # 一旦这里给 data 赋值，Python 会把整个函数的 data 都当局部变量，一键入职就会炸。
        rt.require(b,"请先创建团队")
        zpath=rt.child(staff.room(b),staff.office.PACKAGE_ZIP)
        rt.require(zpath.is_file() and not zpath.is_symlink(),
                   "还没有交付包，请先点「整理交付包」")
        blob=zpath.read_bytes()
        return {"name":staff.office.PACKAGE_ZIP,"bytes":len(blob),
                "b64":base64.b64encode(blob).decode("ascii")}
    if action in ("create","projectSave") and not b and pid=="personal":
        initial={}
        if action=="projectSave":
            portfolio.manage(cache,initial,action,body,prepared)
        root=rt.child(cache,"personal")
        root.mkdir(exist_ok=True)
        b=staff.create(pid,root)
        b.update(initial)
        # 空闲巡检会额外调用模型；新的独立团队需主动开启，不改已有团队的偏好。
        b["proactiveEnabled"]=False
        rt.write(path,b)
        staff.sync(path,b,task_api)
    elif action=="create" and not b:
        p=next((p for p in task_api("projects")["projects"] if p["id"]==pid),None)
        rt.require(p and p["status"]!="archived","请先恢复项目")
        spaces=[w for w in p["workspaces"] if w["role"]!="reference"]
        rt.require(spaces,"请先在项目资料绑定文件夹")
        root=Path(min(spaces,key=lambda w:w["role"]!="main")["path"])
        b=staff.create(pid,root)
        rt.write(path,b)
        staff.sync(path,b,task_api)
    elif action not in ("state","create"):
        rt.require(b,"请先创建团队")
        if action in portfolio.ACTIONS:
            portfolio.manage(cache,b,action,body,prepared)
        elif action=="duty":
            duty.configure(b,body)
        elif action=="quickTeam":
            rt.require(pid=="personal","仅独立团队支持快速组队")
            rt.require(not b["paused"],"请先恢复团队")
            # 在看板锁内核对用户确认的人数。全部登记成功后才统一写盘，
            # 后台看护只会启动已保存的成员，重复请求不会多开值守。
            count=body.get("count")
            target=body.get("target",2)
            rt.require(type(target) is int and 2<=target<=6 and type(count) is int
                       and count>0 and count==target-len(b["people"]),
                       "成员人数已变化，请刷新后重新确认")
            for _ in range(count):
                duty.enroll(b,body.get("tool"),body.get("limit"))
        elif action=="hire" and body.get("autoDuty") is True:
            rt.require(not b["paused"],"请先恢复团队")
            hired=duty.enroll(b,body.get("tool"),body.get("limit"))
        elif action=="hire":
            # 只允许白名单里的工具；命令与参数都来自 staff.detect_tools()，
            # 页面传进来的只有工具 id，不能拼任意命令。
            rt.require((staff.room(b)/"board.json").is_file(),
                       "员工看板不可用，请重新创建团队")
            tool=staff.hire(b,body.get("tool"))
            flags=subprocess.CREATE_NEW_CONSOLE if os.name=="nt" and not os.environ.get("GM_STAFF_NO_WINDOW") else 0
            output=None
            if os.environ.get("GM_STAFF_NO_WINDOW"):
                # 无窗口模式（验收/排障）把子进程输出留在房间 logs/，否则失败只剩“没入职”。
                logs=staff.room(b)/"logs"
                logs.mkdir(exist_ok=True)
                output=open(logs/(tool["name"]+".log"),"ab")
            try:
                subprocess.Popen(tool["args"], cwd=str(staff.room(b)),
                                 creationflags=flags, close_fds=True,
                                 stdin=subprocess.DEVNULL, stdout=output, stderr=output,
                                 # 让 join.py 里的 memory_ctx 能找到 task service；
                                 # 不传的话它只会静默省略项目上下文。
                                 env=staff.runner_environment(body.get("tool"),data))
            except OSError as exc:
                raise ValueError("启动值守失败：" + str(exc))
            finally:
                if output is not None:
                    output.close()
            staff.event(b,staff.OWNER,"启动值守 · "+tool["label"]+" · "+tool["name"])
            hired=tool
        else:
            if body.get("task"):
                tasks=task_api("tasks/list",{"project_id":pid})["tasks"]
                rt.require(any(t["id"]==body["task"] for t in tasks),"任务不属于该项目")
            if action=="plan" and body.get("managed") is True:
                body["goalFlow"]=True
            staff.manager(b,action,body)
        rt.write(path,b)
        staff.sync(path,b,task_api)
    # 成果回流：所有 action 统一在这里检查 work 工单是否新变 accepted，
    # 用 b["injected_works"] 持久化已注入的工单 id（幂等兜底），
    # 即使 join.py 直接改 board 导致 action=state 也逃不过。
    if b and pid!="personal":
        injected = set(b.get("injected_works") or [])
        changed = False
        for t in b.get("tickets", []):
            if t.get("kind") != "work" or t.get("status") != "accepted":
                continue
            if t["id"] in injected:
                continue
            try:
                task_api("memory/inject", dict(project_id=pid, task_id=t.get("task") or "",
                                               title=t["text"][:48],
                                               summary=(t.get("reply") or "")[:350],
                                               event_id="mem-staff-"+t["id"]))
            except Exception:
                pass
            injected.add(t["id"])
            changed = True
        if changed:
            b["injected_works"] = sorted(injected)
            rt.write(path, b)
    if not b:
        return {}
    view=staff.public(b)
    # state 只带最近 200 条动态：board.json 仍保留全量审计，页面不为此每 3 秒
    # 拖一份无限增长的 JSON。讨论/工单仍在 tickets 里，最近动态足够 UI 用。
    view["events"]=list(view.get("events",[]))[-200:]
    env=staff.browser_check.preflight()
    result=dict(view,pythonChecks=staff.python_check.SUPPORTED,
                browserChecks=bool(env["ok"]),browserEnv=env,
                serverStale=code_stale(),
                duty=duty.summary(path,b),findings=staff.findings(b),goals=staff.goal_flow.cards(b),entry=str(staff.room(b)/"SKILL.md"),workload=staff.workload(b),
                runner=str(rt.HERE/"join.py"),pythonPath=sys.executable if os.name!="nt" else "",
                presence=staff.activity(b),residents=staff.residents(b),
                tools=staff.detect_tools(),warning=errors.get(path,""),
                # 正式成果清单恒存在：空结果返回 []，字段含义见 team 任务/EMPLOYEE.md。
                results=staff.results(b),
                # 最终交付包摘要（只读）：是否已整理、是否落后于最新成果、zip 体积。
                package=staff.package_state(b))
    if hired:
        result["hired"]=dict(name=hired["name"],label=hired["label"])
    if pid=="personal":
        result["portfolio"]=portfolio.overview(b,result["goals"],result["workload"],duties=result["duty"])
        command=[sys.executable,"-I","-B",str(rt.HERE/"project_update.py"),"--data-dir",str(cache.parent)]
        result["projectCommand"]=(subprocess.list2cmdline if os.name=="nt" else shlex.join)(command)
    return result


def collaboration(action, body):
    pid = body["project_id"]
    path = state_file(pid)
    b = rt.read(path) if path.exists() else None
    if b and b["phase"] not in rt.END:
        rt.upgrade(b)
    if action == "start":
        seats=body.get("seats",2)
        rt.require(type(seats) is int and 2<=seats<=8,"启动门槛可设为 2 至 8 人")
        rt.require(not b or b["phase"] in rt.END, "项目已有协作进行中")
        project = next((p for p in task_api("projects")["projects"] if p["id"] == pid),None)
        rt.require(project and project["status"] != "archived", "请先恢复项目")
        spaces = [w for w in project["workspaces"] if w["role"] != "reference"]
        rt.require(spaces, "请先绑定一个可写工作区")
        root = Path(min(spaces,key=lambda w:w["role"]!="main")["path"])
        if body.get("task_id"):
            tasks = task_api("tasks/list",{"project_id":pid})["tasks"]
            task = next((t for t in tasks if t["id"]==body["task_id"]),None)
            rt.require(task and task["state"] not in ("done","abandoned"), "请选择未完成的任务")
        else:
            goal = rt.clean(body.get("goal"))
            rt.require(root.is_dir(), "工作区不可用")
            task = task_api("tasks",dict(project_id=pid,title=goal.splitlines()[0][:48],
                            goal=goal,stage="设计",state="todo",
                            done_criteria=[{"text":s.strip()} for s in body.get("criteria","").splitlines() if s.strip()]))
        b = rt.start(root,pid,task,seats)
        save(b)
        sync(b)
    elif action != "state":
        rt.require(b and b["id"] == body["id"], "协作已变化，请刷新")
        if action == "open":
            target = rt.folder(b)
            if b["phase"]=="ready":
                target = rt.child(rt.child(target,"output"),str(b["round"]))
            rt.require(target.is_dir(), "目录不可用")
            open_folder(target)
        else:
            rt.require(b["phase"] not in rt.END, "本次协作已结束")
            if action == "note":
                b["events"].append(dict(actor="项目发起人",phase="note",round=b["round"],
                                        text=rt.clean(body["text"]),at=rt.clock()))
            elif action == "begin":
                rt.begin(b)
                b["events"].append(dict(actor="项目发起人",phase="note",round=b["round"],
                                        text="已手动开始互评",at=rt.clock()))
            elif action in ("pause","resume"):
                rt.availability(b,body.get("actor"),action=="pause")
            elif action in ("accept","extend"):
                rt.decide(b,action,body.get("reason"))
            elif action == "stop":
                b.update(phase="stopped",pending=[],closed=rt.clock())
            else:
                raise ValueError("未知操作")
            b["published"] = False
            save(b)
            sync(b)
    if not b:
        return {}
    return dict({k:v for k,v in b.items() if k!="receipts"},
                entry=str(rt.folder(b)/"SKILL.md"), runner=str(rt.HERE/"join.py"),
                warning=errors.get(path,""))


class Handler(BaseHTTPRequestHandler):
    def log_message(self,*args):
        pass

    def send(self, payload, status=200, mime="application/json"):
        content = payload if isinstance(payload,bytes) else json.dumps(payload,ensure_ascii=False).encode()
        self.send_response(status)
        self.send_header("Content-Type",mime+"; charset=utf-8")
        self.send_header("Cache-Control","no-store")
        self.send_header("X-Frame-Options","DENY")
        self.send_header("Content-Length",str(len(content)))
        self.end_headers()
        self.wfile.write(content)

    def dispatch(self):
        if self.headers.get("Host") != address:
            return self.send_error(403)
        body = None
        path = self.path.split("?")[0]
        if team_only:
            if path.startswith(("/api/", "/roundtable/")):
                return self.send({"error":"独立团队模式未启动项目服务"}, 404)
            if self.command == "GET" and path.startswith("/staff/") and self.path != path+"?project_id=personal":
                return self.send({"error":"仅支持独立团队"}, 400)
        # SSE 订阅：GET 长连接，不走 POST/Origin 校验，也不占全局锁（只读内存事件）。
        if path == "/staff/events" and self.command == "GET":
            pid = re.fullmatch(r"[\w-]{1,100}",
                               self.path.split("project_id=")[1].split("&")[0]) if "project_id=" in self.path else None
            if not pid:
                return self.send_error(400)
            return sse_handler(self, "staff:"+pid[0])
        if path == "/staff/package" and self.command == "GET":
            # 可直接发给人的链接：<本机地址>/staff/package?project_id=<id> 返回交付包 zip。
            # 只有一个人整理出包之后它才可用；没整理就明确说，而不是给一个空包。
            pid = self.path.split("project_id=")[1].split("&")[0] if "project_id=" in self.path else ""
            rt.require(re.fullmatch(r"[\w-]{1,100}", pid) is not None, "缺少 project_id")
            # 与 /staff/state 读取同一个文件（团队看板单独存为 employees-<pid>.json，不是任务状态）。
            file = state_file(pid).with_name("employees-"+pid+".json")
            rt.require(file.exists(), "还没有这个团队")
            b = rt.read(file)
            zpath = rt.child(staff.room(b), staff.office.PACKAGE_ZIP)
            rt.require(zpath.is_file() and not zpath.is_symlink(),
                       "还没有交付包，请先在团队页点「整理交付包」")
            data = zpath.read_bytes()
            self.send_response(200)
            self.send_header("Content-Type", "application/zip")
            self.send_header("Content-Disposition", 'attachment; filename="deliverables.zip"')
            self.send_header("Cache-Control", "no-store")
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)
            return
        if path == "/roundtable/events" and self.command == "GET":
            pid = re.fullmatch(r"[\w-]{1,100}",
                               self.path.split("project_id=")[1].split("&")[0]) if "project_id=" in self.path else None
            if not pid:
                return self.send_error(400)
            return sse_handler(self, "rt:"+pid[0])
        if self.command == "POST":
            if self.headers.get("Origin") != "http://"+address:
                return self.send_error(403)
            size = int(self.headers.get("Content-Length","0"))
            rt.require(0 < size <= 32_000_000, "请求长度无效")
            body = json.loads(self.rfile.read(size))
            rt.require(isinstance(body,dict), "需要 JSON 对象")
            if team_only and body.get("project_id") != "personal":
                return self.send({"error":"仅支持独立团队"}, 400)
        if re.fullmatch(r"/api/v2/[\w/-]+|/api/service",path):
            status, result = backend(path,body)
            if path == "/api/v2/projects" and body is None and status==200:
                for p in result["projects"]:
                    file = state_file(p["id"])
                    if file.exists():
                        b = rt.read(file)
                        p["discussion"] = b["phase"]
            return self.send(result,status)
        if body is not None and path == "/staff/repairTree":
            pid=body["project_id"]
            rt.require(isinstance(pid,str) and re.fullmatch(r"[\w-]{1,100}",pid),"团队编号不正确")
            with lock:
                board=rt.read(state_file(pid).with_name("employees-"+pid+".json"))
                repair_tree.approved(board,body["id"])
            # User selects the repository locally. Neither a model reply nor
            # an HTTP argument may choose a test command or opt into execution.
            repo, test = pick_directory(repair=True)
            if not repo:
                return self.send(dict(cancelled=True))
            return self.send(repair_tree.prepare(board,body["id"],repo,test))
        if body is not None and path == "/roundtable/pick":
            return self.send(pick_directory()[0])
        if body is not None and path.startswith("/staff/"):
            action=path.removeprefix("/staff/")
            rt.require("/" not in action,"未知团队操作")
            if action=="pickProject":
                rt.require(body["project_id"]=="personal","请在独立团队中选择目录")
                return self.send(pick_directory()[0])
            prepared=None
            if action=="projectSave" and "directory" in body:
                rt.require(body["project_id"]=="personal","请在独立团队中绑定目录")
                prepared=project_watch.prepare(cache,body["directory"])
            with lock:
                result=employees(action,body,prepared)
            return self.send(result)
        if body is not None and path.startswith("/roundtable/"):
            with lock:
                return self.send(collaboration(path.split("/")[-1],body))
        if path in ("/","/index.html","/app.css","/app.js","/roundtable.js","/staff.js","/portfolio.js","/portfolio.css"):
            name = path[1:] or "index.html"
            if name == "index.html" and team_only:
                name = "team.html"
            content = (ROOT/"web"/name).read_bytes()
            if name == "team.html":
                workspace = hashlib.sha256(str(cache).encode()).hexdigest()[:16]
                content = content.replace(b"__WORKSPACE__", workspace.encode())
            if name=="index.html":
                content = content.replace(b"<!-- project-roundtable -->",b'<script src="staff.js"></script><script src="roundtable.js"></script>')
            return self.send(content,200,"text/javascript" if name.endswith(".js") else mimetypes.guess_type(name)[0])
        self.send_error(404)

    def do_GET(self):
        try:
            self.dispatch()
        except Exception as exc:
            self.send({"error":str(exc)},400)

    do_POST = do_GET


def default_data_dir():
    if sys.platform == "darwin":
        base = Path.home()/"Library/Application Support"
    elif os.name == "nt":
        base = Path(os.environ["LOCALAPPDATA"])
    else:
        base = Path(os.environ.get("XDG_DATA_HOME") or Path.home()/".local/share")
    return base/"GraphMemory/workspace-v1"


def main():
    global data, cache, address, team_only, BOOT_STAMP
    parser = argparse.ArgumentParser()
    parser.add_argument("--data-dir", type=Path)
    parser.add_argument("--port", type=int, default=8752)
    parser.add_argument("--no-browser", action="store_true")
    parser.add_argument("--team-only", action="store_true", help="只启动我的团队，不需要 Rust 任务服务")
    args = parser.parse_args()
    team_only = args.team_only
    data = (args.data_dir or default_data_dir()).expanduser().resolve()
    cache = data/"roundtable"
    cache.mkdir(parents=True, exist_ok=True)
    stamp = code_stamp()
    BOOT_STAMP = stamp
    guard = duty.lock(cache/"server.lock")
    if not guard:
        try:
            info = rt.read(cache/"ui.json")
        except (OSError, ValueError):
            info = {}
        if info.get("code") == stamp and info.get("team_only", False) == team_only:
            url = info.get("url", "")
            rt.require(re.fullmatch(r"http://127\.0\.0\.1:\d+/", url), "本地地址无效")
            print(url, flush=True)
            if not args.no_browser:
                webbrowser.open(url)
            return
        if os.name != "nt" or team_only or info.get("team_only"):
            raise SystemExit("此数据目录已由另一版本或模式的工作台使用，请先在原窗口按 Ctrl+C 停止。")
        retire_stale(info)
        for _ in range(60):
            guard = duty.lock(cache/"server.lock")
            if guard:
                break
            time.sleep(.5)
        if not guard:
            raise SystemExit("上一个界面进程没有退出，请先停止原工作台后重试")
    with guard:
        if not team_only:
            ensure_backend()
        try:
            server = ThreadingHTTPServer(("127.0.0.1", args.port), Handler)
        except OSError:
            server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        with server:
            address = "127.0.0.1:"+str(server.server_port)
            url = "http://"+address+"/"
            rt.write(cache/"ui.json", dict(url=url, pid=os.getpid(), code=stamp, team_only=team_only))
            print(url, flush=True)
            threading.Thread(target=watch, daemon=True).start()
            threading.Thread(target=watch_projects,daemon=True).start()
            if not args.no_browser:
                webbrowser.open(url)
            try:
                server.serve_forever()
            except KeyboardInterrupt:
                print("工作台已停止。")


if __name__ == "__main__":
    main()
