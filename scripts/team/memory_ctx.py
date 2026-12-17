"""员工值守时的项目记忆上下文。

员工处理 work/review 工单时，只看得见团队看板；但产品的核心是记忆检索——
项目任务目标、历史日志、已有交付物都该一并带给模型。本模块从 data 目录的
service.json 找到 Rust 任务服务，用 HTTP 取任务与日志（前门与 Rust 是两套
环境，不能直接 import），再扫员工房间的 output/ 找最近交付。

任何一步失败都静默降级：gather() 返回空 dict，值守进程照常跑。
"""
import http.client
import json
import os
import re
from pathlib import Path


def service_url(data_dir=None):
    """读 <data_dir>/service.json 的 api_url，取不到就返回 None。

    data_dir 缺省取环境变量 GM_DATA_DIR（server.py 启动 join.py 时继承，
    验收脚本里手动指定）。
    """
    try:
        base = Path(data_dir) if data_dir else Path(os.environ["GM_DATA_DIR"])
        port = re.fullmatch(r"http://127\.0\.0\.1:(\d+)", json.loads((base / "service.json").read_text("utf8"))["api_url"])
        if not port:
            return None
        return "http://127.0.0.1:" + port[1]
    except (OSError, ValueError, KeyError, TypeError):
        return None


def _get(url, path):
    """HTTP 取一个 JSON 对象，失败返回 None。"""
    try:
        host, port = url.rsplit("://", 1)[1].rsplit(":", 1)
        conn = http.client.HTTPConnection(host, int(port), timeout=3)
        try:
            conn.request("GET", path)
            res = conn.getresponse()
            if res.status != 200:
                return None
            return json.loads(res.read())
        finally:
            conn.close()
    except (OSError, ValueError):
        return None


def _deliveries(room, current_id, count=3, size=200):
    """扫 room/output/ 下已存在的交付目录（排除当前工单），按 mtime 取最近 count 个。

    每个取首个文件的开头 size 字；没有可读文件的目录只留目录名。
    """
    try:
        out = room / "output"
        dirs = [d for d in out.iterdir() if d.is_dir() and d.name != str(current_id)]
        dirs.sort(key=lambda d: d.stat().st_mtime, reverse=True)
        items = []
        for d in dirs[:count]:
            item = dict(name=d.name)
            first = next((p for p in sorted(d.rglob("*")) if p.is_file()), None)
            if first is not None:
                item["snippet"] = first.read_text("utf-8-sig")[:size]
            items.append(item)
        return items
    except OSError:
        return []


def gather(b, t, room):
    """为当前工单收集项目记忆；返回 dict，缺料时返回 {}。

    b 是员工团队看板（有 project_id/root），t 是当前 ticket，room 是员工房间。
    只有 work/review 且挂着任务时才检索。
    """
    try:
        if t["kind"] not in ("work", "review") or not t["task"]:
            return {}
        url = service_url()
        if not url:
            return {}
        out = {}
        tasks = _get(url, "/api/v2/tasks/list?project_id=" + b["project_id"])
        task = next((x for x in tasks.get("tasks", []) if x["id"] == t["task"]), None) if tasks else None
        if task and task.get("goal"):
            out["task_goal"] = task["goal"]
        report = _get(url, "/api/v2/report")
        logs = []
        if report:
            logs = [e["summary"] for e in report.get("entries", []) if e.get("task_id") == t["task"]][:5]
        if logs:
            out["logs"] = logs
        # 受控目标仅提供本组的已验证文件，避免把无关工单的内容传给执行人。
        items = [] if t.get("managed") else _deliveries(room, t["id"])
        if items:
            out["recent_deliveries"] = items
        return out
    except Exception:  # noqa: BLE001 - 检索失败不能拖垮值守进程
        return {}
