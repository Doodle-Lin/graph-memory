"""任务中心三期的验收脚本：P0 正确性 / P1 导入与投影 / P2 会话观测。

真起两个服务（源库与目标库）、真写文件、真走 HTTP，最后从磁盘和数据库两侧核对。
用法：python scripts/verify-task-center.py [--keep]
退出码：0 全过；1 有失败。
"""
import argparse
import json
import os
import shutil
import socket
import sqlite3
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.request
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
SERVICE = REPO / "src-tauri" / "target" / "debug" / "graph-memory-service.exe"
WEB = REPO / "web"
results = []


def check(ok, msg):
    results.append((bool(ok), msg))
    print(("PASS  " if ok else "FAIL  ") + msg)


def free_port():
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


class Service:
    def __init__(self, data_dir):
        self.data_dir = data_dir
        self.port = free_port()
        self.base = f"http://127.0.0.1:{self.port}"
        self.proc = subprocess.Popen(
            [str(SERVICE), "--data-dir", str(data_dir), "--port", str(self.port), "--web-root", str(WEB)],
            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
        )
        for _ in range(100):
            time.sleep(0.1)
            try:
                urllib.request.urlopen(self.base + "/api/v2/projects", timeout=1)
                return
            except Exception:
                continue
        raise RuntimeError("service did not start")

    def call(self, path, body=None, method=None):
        data = None if body is None else json.dumps(body, ensure_ascii=False).encode("utf-8")
        req = urllib.request.Request(
            self.base + path, data=data, method=method or ("POST" if body is not None else "GET"),
            headers={"Content-Type": "application/json; charset=utf-8"})
        try:
            with urllib.request.urlopen(req, timeout=20) as r:
                raw = r.read().decode("utf-8")
                return r.status, (json.loads(raw) if raw else None)
        except urllib.error.HTTPError as e:
            raw = e.read().decode("utf-8", "replace")
            return e.code, (json.loads(raw) if raw else None)

    def stop(self):
        self.proc.terminate()
        try:
            self.proc.wait(timeout=5)
        except subprocess.TimeoutExpired:
            self.proc.kill()


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--keep", action="store_true")
    args = ap.parse_args()
    if not SERVICE.exists():
        print(f"缺少构建产物 {SERVICE}；先 cargo build --bin graph-memory-service")
        return 1

    root = Path(tempfile.mkdtemp(prefix="gm-verify-tc-"))
    src = Service(root / "data-a")
    dst = Service(root / "data-b")
    folder = root / "proj-folder"
    folder.mkdir()
    (folder / "README.md").write_text("# demo\n", encoding="utf-8")
    try:
        # ---------------- P1-1 文件夹导入 ----------------
        status, dry = src.call("/api/v2/projects/import", {"path": str(folder), "dry_run": True})
        check(status == 200 and dry["status"] == "would_create", "导入：dry_run 只回答会发生什么")
        check(len(src.call("/api/v2/projects")[1]["projects"]) == 0, "导入：dry_run 没有建项目")

        status, made = src.call("/api/v2/projects/import", {"path": str(folder)})
        check(made["status"] == "created", "导入：确认后创建项目")
        pid = made["project_id"]
        again = src.call("/api/v2/projects/import", {"path": str(folder)})[1]
        check(again["status"] == "reused" and again["project_id"] == pid, "导入：同一目录再导是复用")
        check(len(src.call("/api/v2/projects")[1]["projects"]) == 1, "导入：没有第二个项目")

        # ---------------- P1-3 接入与撤销 ----------------
        (folder / "AGENTS.md").write_text("原有说明\n", encoding="utf-8")
        # 预览：只说会写什么，不动磁盘
        pre = src.call("/api/v2/projects/adopt", {"project_id": pid, "api_url": src.base, "dry_run": True})[1]
        planned = {a["file"]: a["status"] for a in pre["actions"]}
        check(planned.get("CLAUDE.md") == "created" and not (folder / "CLAUDE.md").exists(),
              "接入：预览说明了会新建 CLAUDE.md，但没有写它")
        status, act = src.call("/api/v2/projects/adopt", {"project_id": pid, "api_url": src.base})
        files = {a["file"]: a["status"] for a in act["actions"]}
        check(files.get("AGENTS.md") == "appended", "接入：已有文件只追加")
        check(files.get("CLAUDE.md") == "created", "接入：没有的文件才新建")
        check("task-center:begin" in (folder / "AGENTS.md").read_text(encoding="utf-8"), "接入：标记段写进了文件")

        (folder / "CLAUDE.md").write_text(
            (folder / "CLAUDE.md").read_text(encoding="utf-8") + "\n我自己加的\n", encoding="utf-8")
        status, undo = src.call("/api/v2/projects/unadopt", {"project_id": pid})
        acts = {a["file"]: a["status"] for a in undo["actions"]}
        check(acts.get("AGENTS.md") == "restored", "撤销：追加过的文件恢复原样")
        check((folder / "AGENTS.md").read_text(encoding="utf-8").strip() == "原有说明", "撤销：内容逐字回到接入前")
        check(acts.get("CLAUDE.md") == "skipped", "撤销：被改过的文件不动")
        check("我自己加的" in (folder / "CLAUDE.md").read_text(encoding="utf-8"), "撤销：人的修改还在")

        # ---------------- P1-2 文档投影 ----------------
        status, task = src.call("/api/v2/tasks", {
            "project_id": pid, "title": "验收任务", "goal": "验证三期能力", "stage": "验证",
            "state": "doing", "next_step": "跑脚本",
            # 必须带完成条件：没有条件的任务标 done 是允许的（当初也没承诺什么），
            # 想验证"没勾完不许 done"，任务就得先有条件。
            "done_criteria": [{"text": "条件一", "done": True}, {"text": "条件二", "done": False}]})
        tid = task["id"]
        src.call("/api/v2/log", {"task_id": tid, "summary": "第一条记录", "actor": "human",
                                 "state": "doing", "next_step": "导出文档"})
        status, exp = src.call("/api/v2/project/export", {"project_id": pid})
        doc = folder / ".task-center" / "status.md"
        check(exp["status"] == "created" and doc.exists(), "投影：文档写进了 .task-center/status.md")
        check("第一条记录" in doc.read_text(encoding="utf-8"), "投影：文档含最近记录")
        check(src.call("/api/v2/project/drift", {"project_id": pid})[1]["status"] == "clean", "投影：刚生成时是 clean")

        edited = doc.read_text(encoding="utf-8").replace("第一条记录", "我手改的")
        doc.write_text(edited, encoding="utf-8")
        drift = src.call("/api/v2/project/drift", {"project_id": pid})[1]
        check(drift["status"] == "edited", "投影：手改后判成 edited")
        again_exp = src.call("/api/v2/project/export", {"project_id": pid})[1]
        check(again_exp["status"] == "edited", "投影：不覆盖手改过的文件")
        check(doc.read_text(encoding="utf-8") == edited, "投影：原文件保持原样")
        check(doc.with_name("status.md.new").exists(), "投影：新内容写到 .new")

        # ---------------- P2 会话观测 ----------------
        status, op = src.call("/api/v2/session/open", {"session_id": "v1", "host": "verify", "cwd": str(folder)})
        check(op["project_id"] == pid, "会话：按目录认出项目")
        time.sleep(0.05)
        (folder / "changed.txt").write_text("work during session", encoding="utf-8")
        closed = src.call("/api/v2/session/close", {"session_id": "v1"})[1]
        check(closed["gap"] is True, "会话：改了文件没写日志 → 记缺口")
        gaps = src.call("/api/v2/activity")[1]["gaps"]
        check(len(gaps) == 1 and gaps[0]["project_id"] == pid, "会话：缺口出现在 activity 里")
        rep = src.call("/api/v2/report", {})[1]
        check(len(rep["gaps"]) == 1 and rep["gaps"][0]["host"] == "verify",
              "报告：缺口也被当作这段时间里的事件列出来")

        time.sleep(0.05)
        src.call("/api/v2/log", {"task_id": tid, "summary": "补记刚才的改动", "actor": "human",
                                 "state": "doing", "event_id": "verify:1"})
        check(len(src.call("/api/v2/activity")[1]["gaps"]) == 0, "会话：补了日志缺口不再成立")

        # ---------------- P0 正确性 ----------------
        code, _ = src.call("/api/v2/log", {"task_id": tid, "summary": "假装完成", "actor": "verify", "state": "done"})
        check(code == 400, "P0：done 未勾完成条件被拒")
        code, _ = src.call("/api/v2/log", {"task_id": tid, "summary": "假装卡住", "actor": "verify", "state": "blocked"})
        check(code == 400, "P0：blocked 没有 blocker 被拒")
        tasks = src.call("/api/v2/tasks/list", {"project_id": pid})[1]["tasks"]
        check(tasks[0]["version"] == 3, f"P0：两次有效写入后版本为 3（实得 {tasks[0]['version']}）")

        code, _ = src.call("/api/v2/tasks", {"task_id": tid, "expected_version": 1, "title": "旧版本写"})
        check(code == 409, "P0：过期版本写入返回 409")

        # 幂等：同一 event_id 写两次只落一条
        body = {"task_id": tid, "summary": "重试的一条", "actor": "verify", "state": "doing", "event_id": "verify:dup"}
        r1 = src.call("/api/v2/log", body)[1]
        r2 = src.call("/api/v2/log", body)[1]
        check(r1["log_id"] == r2["log_id"], "P0：同 event_id 返回同一份结果")

        # ---------------- P1-4 备份与恢复 ----------------
        dump = src.call("/api/v2/backup")[1]
        check(dump["format"] == "task-center-v2", "备份：格式带标识")
        check(dump["counts"]["t2_projects"] == 1, "备份：含真实项目")
        status, dry = dst.call("/api/v2/backup/restore", {"payload": dump, "dry_run": True})
        check(dry["status"] == "would_restore", "备份：恢复到空库先演练")
        # 损坏的备份要在库还空着的时候试，否则先撞上"非空库"的拒绝，测不到校验逻辑。
        bad = {"format": "task-center-v2", "schema_version": 1, "counts": {"t2_tasks": 9}, "tables": {}}
        check(dst.call("/api/v2/backup/restore", {"payload": bad})[0] == 400, "备份：损坏的备份被拒绝")
        status, done = dst.call("/api/v2/backup/restore", {"payload": dump})
        check(done["status"] == "restored", "备份：真恢复到空库")
        dst_tasks = dst.call("/api/v2/tasks/list", {})[1]["tasks"]
        check(len(dst_tasks) == 1 and dst_tasks[0]["title"] == "验收任务", "备份：恢复后任务都在")
        code, _ = dst.call("/api/v2/backup/restore", {"payload": dump})
        check(code == 409, "备份：恢复进非空库被拒绝")

        # ---------------- 收拾：归档（可逆）与删除（显式确认） ----------------
        src.call("/api/v2/projects/archive", {"project_id": pid})
        proj = [p for p in src.call("/api/v2/projects")[1]["projects"] if p["id"] == pid][0]
        check(proj["status"] == "archived", "归档：状态变成 archived")
        check(len(src.call("/api/v2/report", {})[1]["entries"]) >= 1, "归档：记录一条都没删")
        src.call("/api/v2/projects/unarchive", {"project_id": pid})
        proj = [p for p in src.call("/api/v2/projects")[1]["projects"] if p["id"] == pid][0]
        check(proj["status"] == "active", "归档：可以取消")
        check(src.call("/api/v2/projects/remove", {"project_id": pid})[0] == 400, "删除：没确认就拒绝")
        src.call("/api/v2/projects/remove", {"project_id": pid, "confirm": "DELETE"})
        check(len(src.call("/api/v2/projects")[1]["projects"]) == 0, "删除：项目没了")
        check(len(src.call("/api/v2/tasks/list", {})[1]["tasks"]) == 0, "删除：任务一起没了")
        check(len(src.call("/api/v2/report", {})[1]["entries"]) == 0, "删除：日志一起没了")

        # ---------------- 首次使用：从零到走廊（新用户路径坏了最致命） ----------------
        first_dir = Path(tempfile.mkdtemp(prefix="gm-firstrun-"))
        try:
            step = src.call("/api/v2/projects/import", {"path": str(first_dir)})
            check(step[1] and step[1]["status"] == "created", "新用户 1/5：从文件夹建项目")
            fpid = step[1]["project_id"]

            adopted = src.call("/api/v2/projects/adopt", {"project_id": fpid, "api_url": src.base})[1]
            made = {a["file"]: a["status"] for a in adopted["actions"]}
            check(made.get("AGENTS.md") == "created" and (first_dir / "AGENTS.md").exists(),
                  "新用户 2/5：接入文件写进目录")

            first_task = src.call("/api/v2/tasks", {
                "project_id": fpid, "title": "先写第一件事", "goal": "为什么做它",
                "stage": "实现", "state": "doing", "next_step": "做完记录一次"})[1]
            check(first_task["state"] == "doing", "新用户 3/5：建了第一项在跑的工作")

            logged = src.call("/api/v2/log", {
                "task_id": first_task["id"], "summary": "第一次记录状态",
                "actor": "human", "state": "doing", "next_step": "下一步"})[1]
            check(logged["task"]["version"] == 2, "新用户 4/5：写进第一条状态")

            mine = [p for p in src.call("/api/v2/projects")[1]["projects"] if p["id"] == fpid][0]
            check(mine["counts"]["open"] == 1, "新用户 5/5：走廊上这个项目显示 1 项未完成")
        finally:
            shutil.rmtree(first_dir, ignore_errors=True)
    finally:
        src.stop()
        dst.stop()

    # 磁盘侧最后确认一次（服务已停，文件应留在盘上）
    if not args.keep:
        shutil.rmtree(root, ignore_errors=True)

    failed = [m for ok, m in results if not ok]
    print()
    print(f"{len(results) - len(failed)}/{len(results)} 通过")
    return 0 if not failed else 1


if __name__ == "__main__":
    sys.exit(main())
