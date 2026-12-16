#!/usr/bin/env python3
"""验证任务中心（v2）的 MCP 工具面：真起服务、真走 stdio、真落库。

用法：
    python scripts/verify-task-mcp.py                 # 用仓库里的 debug 构建
    python scripts/verify-task-mcp.py --keep           # 保留临时数据目录
退出码：0 全过；1 有失败。

它做的事：
 1. 在临时目录起 graph-memory-service（--web-root web）
 2. 通过 HTTP 建一个项目（绑定本仓库目录）和一个带完成条件的任务
 3. 以 GM_MEMORY_V1=1 启动 mcp_server，stdin 喂 initialize / tools/list / tools/call
 4. 断言：任务工具在列表里、task_resolve 认得出项目、task_log 写得进去、
          done 未勾完被拒、缺 goal 被拒、版本冲突被解释、work_report 有记录
 5. 再从 HTTP 侧独立核对数据库里真的有那条日志（不只信 MCP 的返回）
"""
import argparse
import json
import os
import shutil
import socket
import subprocess
import sys
import tempfile
import time
import urllib.request
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
# 正在被宿主会话占用时，可以用 GM_BUILD_DIR 指向另一份构建产物来跑验证。
BUILD = Path(os.environ.get("GM_BUILD_DIR") or (REPO / "src-tauri" / "target" / "debug"))
SERVICE = BUILD / "graph-memory-service.exe"
MCP = BUILD / "mcp_server.exe"
WEB = REPO / "web"

results = []


def check(ok, msg):
    results.append((bool(ok), msg))
    print(("PASS  " if ok else "FAIL  ") + msg)


def free_port():
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def post(base, path, body):
    data = json.dumps(body, ensure_ascii=False).encode("utf-8")
    req = urllib.request.Request(base + path, data=data, method="POST",
                                 headers={"Content-Type": "application/json; charset=utf-8"})
    with urllib.request.urlopen(req, timeout=10) as r:
        return json.loads(r.read().decode("utf-8"))


def mcp_session(env, messages):
    """把消息按行喂给 mcp_server，拿回逐行解析的结果。"""
    payload = "\n".join(json.dumps(m, ensure_ascii=False) for m in messages) + "\n"
    proc = subprocess.run([str(MCP)], input=payload.encode("utf-8"),
                          stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                          env=env, timeout=60)
    out = []
    for line in proc.stdout.decode("utf-8", "replace").splitlines():
        line = line.strip()
        if not line:
            continue
        try:
            out.append(json.loads(line))
        except json.JSONDecodeError:
            out.append({"raw": line})
    return out


def call(idx, name, args):
    return {"jsonrpc": "2.0", "id": idx, "method": "tools/call",
            "params": {"name": name, "arguments": args}}


def text_of(msg):
    res = msg.get("result") or {}
    content = res.get("content") or [{}]
    return content[0].get("text", ""), bool(res.get("isError"))


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--keep", action="store_true", help="保留临时数据目录")
    a = ap.parse_args()

    for path in (SERVICE, MCP):
        if not path.exists():
            print(f"缺少构建产物：{path}")
            print("先跑：cargo build --manifest-path src-tauri/Cargo.toml --no-default-features "
                  "--bin graph-memory-service --bin mcp_server")
            return 1

    data_dir = Path(tempfile.mkdtemp(prefix="gm-verify-mcp-"))
    port = free_port()
    base = f"http://127.0.0.1:{port}"
    svc = subprocess.Popen([str(SERVICE), "--data-dir", str(data_dir), "--port", str(port),
                            "--web-root", str(WEB)],
                           stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    try:
        for _ in range(80):
            time.sleep(0.1)
            try:
                urllib.request.urlopen(base + "/api/v2/projects", timeout=1)
                break
            except Exception:
                continue

        proj = post(base, "/api/v2/projects", {
            "name": "verify-mcp", "workspaces": [{"path": str(REPO), "role": "main"}]})
        task = post(base, "/api/v2/tasks", {
            "project_id": proj["id"], "title": "让 AI 自己写状态", "goal": "验证 MCP 工具能写回状态",
            "stage": "实现", "state": "doing", "next_step": "跑一次 tools/call",
            "done_criteria": [{"text": "resolve 认得出项目", "done": True},
                              {"text": "log 写得进去", "done": False}]})

        env = dict(os.environ)
        env["GM_API_URL"] = base
        env["GM_MEMORY_V1"] = "1"
        env["GM_ACTOR"] = "verify-script"

        msgs = [
            {"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {}},
            {"jsonrpc": "2.0", "id": 2, "method": "tools/list"},
            call(3, "task_resolve", {"cwd": str(REPO)}),
            call(4, "task_log", {"task_id": task["id"], "summary": "验证脚本写的一条",
                                 "state": "doing", "next_step": "再验 done 会被拒",
                                 "event_id": "verify:1"}),
            call(5, "task_log", {"task_id": task["id"], "summary": "假装做完", "state": "done"}),
            call(6, "task_set", {"project_id": proj["id"], "title": "缺 goal 的任务"}),
            call(7, "work_report", {}),
            call(8, "task_set", {"task_id": task["id"], "expected_version": 999, "title": "版本冲突"}),
        ]
        out = {m.get("id"): m for m in mcp_session(env, msgs)}

        tools = [t["name"] for t in (out.get(2, {}).get("result", {}) or {}).get("tools", [])]
        want = {"task_resolve", "task_list", "task_set", "task_log", "work_report"}
        check(want.issubset(set(tools)), f"工具列表含 5 个任务工具（共 {len(tools)} 个）")

        text, is_err = text_of(out.get(3, {}))
        check(not is_err and "verify-mcp" in text and "让 AI 自己写状态" in text,
              "task_resolve 认出项目与在跑的任务")
        check("下一步：跑一次 tools/call" in text, "task_resolve 带回下一步")
        check("解析用的目录" in text, "task_resolve 回显实际解析用的目录（连错库时一眼可见）")

        # cwd 的三种来源：不给 cwd 但有 GM_CWD / 给一个不属于任何项目的目录
        env_cwd = dict(env)
        env_cwd["GM_CWD"] = str(REPO)
        no_cwd = mcp_session(env_cwd, [call(1, "task_resolve", {})])
        text, is_err = text_of(no_cwd[0])
        check(not is_err and "verify-mcp" in text, "不传 cwd 时用 GM_CWD 兜底")

        stranger = Path(tempfile.mkdtemp(prefix="gm-stranger-"))
        try:
            miss = mcp_session(env, [call(1, "task_resolve", {"cwd": str(stranger)})])
            text, is_err = text_of(miss[0])
            check(not is_err and "未匹配到项目" in text and "不要猜" in text,
                  "目录不在任何项目里时明确 no_match，不猜也不报错")
            check("task import --path" in text, "并且给出怎么把它变成项目的具体办法")
        finally:
            shutil.rmtree(stranger, ignore_errors=True)

        text, is_err = text_of(out.get(4, {}))
        check(not is_err and "已记录" in text, "task_log 写入成功")

        text, is_err = text_of(out.get(5, {}))
        check(is_err and "完成条件还没勾完" in text, "done 未勾完成条件被拒且给出中文指引")

        text, is_err = text_of(out.get(6, {}))
        check(is_err and "必须给 goal" in text, "缺 goal 建任务被拒")

        text, is_err = text_of(out.get(7, {}))
        check(not is_err and "验证脚本写的一条" in text, "work_report 能取到刚写的记录")

        text, is_err = text_of(out.get(8, {}))
        check(is_err and ("版本冲突" in text or "已被别处改过" in text), "版本冲突被解释成人话")

        # 记录完整性：有会话改了文件却没写记录时，task_resolve 要先说这件事
        gap_dir = Path(tempfile.mkdtemp(prefix="gm-verify-gap-"))
        try:
            gap_proj = post(base, "/api/v2/projects", {
                "name": "verify-gap", "workspaces": [{"path": str(gap_dir), "role": "main"}]})
            post(base, "/api/v2/tasks", {
                "project_id": gap_proj["id"], "title": "有产出没写", "goal": "g",
                "stage": "实现", "state": "doing", "next_step": "补记"})
            post(base, "/api/v2/session/open", {
                "session_id": "verify-gap", "host": "verify", "cwd": str(gap_dir)})
            time.sleep(0.05)
            (gap_dir / "changed.txt").write_text("work", encoding="utf-8")
            post(base, "/api/v2/session/close", {"session_id": "verify-gap"})
            gap_out = mcp_session(env, [call(1, "task_resolve", {"cwd": str(gap_dir)})])
            text, is_err = text_of(gap_out[0])
            has_note = "没写记录" in text
            has_advice = "干完一段用 task_log" in text
            check(not is_err and has_note and "补一条 task_log" in text,
                  "task_resolve 会提示未写回的会话")
            # 顺序也断言，但**先断言"存在"**：否则 substring 找不到会抛异常，
            # 让整个脚本以一个 traceback 结束——而调用方只想知道是哪一项失败。
            check(has_note and has_advice and text.index("没写记录") < text.index("干完一段用 task_log"),
                  "提示放在动手建议之前")
        finally:
            shutil.rmtree(gap_dir, ignore_errors=True)

        # 独立核对：不信 MCP 的返回，直接问 HTTP
        rep = post(base, "/api/v2/report", {})
        summaries = [e["summary"] for e in rep["entries"]]
        check(summaries.count("验证脚本写的一条") == 1, "数据库里确实有一条（且只有一条）")
        check("假装做完" not in summaries, "被拒绝的写入没有落库")
        listed = post(base, "/api/v2/tasks/list", {"project_id": proj["id"]})
        changed = [t for t in listed["tasks"] if t["id"] == task["id"]][0]
        check(changed["version"] == 2, f"任务版本推进到 2（实得 {changed['version']}）")
        check(changed["next_step"] == "再验 done 会被拒", "下一步已更新")

        # 不依赖模型自觉的兜底路径：CLI 直接写（hook 用的就是它）
        cli = REPO / "src-tauri" / "target" / "debug" / "graph-memory-cli.exe"
        if cli.exists():
            cli_env = dict(os.environ)
            cli_env["GM_API_URL"] = base
            r = subprocess.run([str(cli), "task", "log", "--id", task["id"],
                                "--summary", "CLI 兜底写的一条", "--actor", "hook",
                                "--state", "doing", "--next", "继续", "--event", "verify:cli"],
                               capture_output=True, text=True, env=cli_env, timeout=30)
            check(r.returncode == 0 and "已记录" in r.stdout, "CLI 也能写（hook 兜底路径）")
            r2 = subprocess.run([str(cli), "task", "ls", "--project", proj["id"]],
                                capture_output=True, text=True, env=cli_env, timeout=30)
            check(r2.returncode == 0 and "让 AI 自己写状态" in r2.stdout, "CLI task ls 读得回来")
            rep2 = post(base, "/api/v2/report", {})
            check(sum(1 for e in rep2["entries"] if e["summary"] == "CLI 兜底写的一条") == 1,
                  "CLI 写入也落了库且只有一条")
        else:
            print("SKIP  CLI 未构建，跳过兜底路径检查")

        # 畸形的 Content-Length 不该把进程弄死：原来是 vec![0u8; N]，一个假头就能 OOM abort。
        bad = subprocess.run([str(MCP)], input=b"Content-Length: 999999999999\r\n\r\n",
                             stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                             env=env, timeout=30)
        bad_text = bad.stdout.decode("utf-8", "replace")
        check("Content-Length" in bad_text and "上限" in bad_text,
              "畸形 Content-Length 被拒绝并说明原因")
        check(bad.returncode == 0,
              f"拒绝之后进程正常退出而不是崩溃（returncode={bad.returncode}）")
    finally:
        svc.terminate()
        try:
            svc.wait(timeout=5)
        except subprocess.TimeoutExpired:
            svc.kill()
        if not a.keep:
            shutil.rmtree(data_dir, ignore_errors=True)
        else:
            print(f"数据留在：{data_dir}")

    failed = [m for ok, m in results if not ok]
    print()
    print(f"{len(results) - len(failed)}/{len(results)} 通过")
    return 0 if not failed else 1


if __name__ == "__main__":
    sys.exit(main())
