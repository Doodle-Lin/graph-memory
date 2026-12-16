"""Serve the project UI and relay task operations to the local Rust service."""
import argparse
import hashlib
import http.client
import json
import mimetypes
import os
import re
import subprocess
import threading
import time
import webbrowser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import roundtable as rt
import staff

ROOT = Path(__file__).resolve().parents[2]
lock = threading.RLock()
errors = {}


def code_stamp():
    """前门自己的代码指纹：连同它 import 的模块一起算。

    一个仍在存活的旧实例不会因为源码更新而获得新行为——它跑的是启动那
    一刻的字节码。所以「复用还是替换」只能以代码是否相同为准，而不是
    进程是否活着：昨天就有一个旧实例把新加的员工入口挡了一下午。"""
    digest = hashlib.sha256()
    for name in ("server.py", "roundtable.py", "staff.py", "join.py"):
        digest.update((rt.HERE / name).read_bytes())
    return digest.hexdigest()[:16]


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


def ensure_backend():
    try:
        status, info = backend("/api/service")
        if status == 200 and info["instance_id"] == rt.read(data/"service.json")["instance_id"]:
            return
    except (OSError, ValueError, KeyError, http.client.HTTPException):
        pass
    exe = ROOT/"src-tauri/target/debug/graph-memory-service.exe"
    proc = subprocess.Popen([exe,"--data-dir",data,"--port","0"], creationflags=subprocess.CREATE_NO_WINDOW)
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


def watch():
    while True:
        for path in cache.glob("employees-*.json"):
            with lock:
                try:
                    staff.sync(path,rt.read(path),task_api)
                    errors.pop(path,None)
                except Exception as exc:
                    errors[path]=str(exc)
        for path in cache.glob("project-*.json"):
            with lock:
                try:
                    b = rt.read(path)
                    sync(b)
                    errors.pop(path,None)
                except Exception as exc:
                    errors[path] = str(exc)
        time.sleep(1)


def employees(action,body):
    pid=body["project_id"]
    path=state_file(pid).with_name("employees-"+pid+".json")
    b=rt.read(path) if path.exists() else None
    if action=="create" and not b:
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
        if body.get("task"):
            tasks=task_api("tasks/list",{"project_id":pid})["tasks"]
            rt.require(any(t["id"]==body["task"] for t in tasks),"任务不属于该项目")
        staff.manager(b,action,body)
        rt.write(path,b)
        staff.sync(path,b,task_api)
    if not b:
        return {}
    return dict(staff.public(b),entry=str(staff.room(b)/"SKILL.md"),
                runner=str(rt.HERE/"join.py"),presence=staff.activity(b),warning=errors.get(path,""))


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
            os.startfile(target)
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
        if self.command == "POST":
            if self.headers.get("Origin") != "http://"+address:
                return self.send_error(403)
            size = int(self.headers.get("Content-Length","0"))
            rt.require(0 < size <= 32_000_000, "请求长度无效")
            body = json.loads(self.rfile.read(size))
            rt.require(isinstance(body,dict), "需要 JSON 对象")
        if re.fullmatch(r"/api/v2/[\w/-]+|/api/service",path):
            status, result = backend(path,body)
            if path == "/api/v2/projects" and body is None and status==200:
                for p in result["projects"]:
                    file = state_file(p["id"])
                    if file.exists():
                        b = rt.read(file)
                        p["discussion"] = b["phase"]
            return self.send(result,status)
        if body is not None and path == "/roundtable/pick":
            import tkinter as tk
            from tkinter.filedialog import askdirectory
            window = tk.Tk()
            window.withdraw()
            window.attributes("-topmost", True)
            try:
                return self.send(askdirectory(parent=window, mustexist=True) or "")
            finally:
                window.destroy()
        if body is not None and path.startswith("/staff/"):
            with lock:
                return self.send(employees(path.split("/")[-1],body))
        if body is not None and path.startswith("/roundtable/"):
            with lock:
                return self.send(collaboration(path.split("/")[-1],body))
        if path in ("/","/index.html","/app.css","/app.js","/roundtable.js","/staff.js"):
            name = path[1:] or "index.html"
            content = (ROOT/"web"/name).read_bytes()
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


if __name__=="__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--data-dir",type=Path,required=True)
    parser.add_argument("--port",type=int,default=8752)
    parser.add_argument("--no-browser",action="store_true")
    args = parser.parse_args()
    data = args.data_dir.resolve()
    cache = data/"roundtable"
    cache.mkdir(parents=True,exist_ok=True)
    import msvcrt
    guard = (cache/"server.lock").open("a+b")
    guard.seek(0)
    stamp = code_stamp()
    acquired = False
    try:
        msvcrt.locking(guard.fileno(),msvcrt.LK_NBLCK,1)
        acquired = True
    except OSError:
        try:
            info = rt.read(cache/"ui.json")
        except (OSError, ValueError):
            info = {}
        if info.get("code") == stamp:
            url = info.get("url","")
            rt.require(re.fullmatch(r"http://127\.0\.0\.1:\d+/",url),"本地地址无效")
            if not args.no_browser:
                webbrowser.open(url)
            raise SystemExit(0)
        # 记录在案的实例跑的是旧代码：替换它，而不是把用户送回旧界面。
        retire_stale(info)
        for _ in range(60):
            try:
                msvcrt.locking(guard.fileno(),msvcrt.LK_NBLCK,1)
                acquired = True
                break
            except OSError:
                time.sleep(.5)
    rt.require(acquired,"上一个界面进程没有退出，请在任务管理器结束 python 进程后重试")
    ensure_backend()
    try:
        server = ThreadingHTTPServer(("127.0.0.1",args.port),Handler)
    except OSError:
        server = ThreadingHTTPServer(("127.0.0.1",0),Handler)
    address = "127.0.0.1:"+str(server.server_port)
    url = "http://"+address+"/"
    rt.write(cache/"ui.json",{"url":url,"pid":os.getpid(),"code":stamp})
    print(url,flush=True)
    threading.Thread(target=watch,daemon=True).start()
    if not args.no_browser:
        webbrowser.open(url)
    server.serve_forever()
