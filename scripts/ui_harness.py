"""界面验证的公共驱动：起临时服务 → 用真 Chrome 跑一段 harness → 把断言读回来。

harness 是注入到 index.html 里的 <script>，它把结果写成
`UI-HARNESS ... END` 开头的一段文本放在 #pb 里；这里用 --dump-dom 取回来解析。
只解析 #pb 的内容——整页 dump 里也包括 harness 自己的源码，里面有 "PASS"/"FAIL" 字面量。
"""
from __future__ import annotations

import html
import json
import os
import re
import shutil
import socket
import subprocess
import tempfile
import time
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
WEB = ROOT / "web"
MARKER = "UI-HARNESS"


def free_port() -> int:
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    port = s.getsockname()[1]
    s.close()
    return port


def find_chrome() -> str | None:
    for p in [
        "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome",
        r"C:\Program Files\Google\Chrome\Application\chrome.exe",
        r"C:\Program Files (x86)\Google\Chrome\Application\chrome.exe",
        os.path.expandvars(r"%LOCALAPPDATA%\Google\Chrome\Application\chrome.exe"),
    ]:
        if Path(p).is_file():
            return p
    return shutil.which("chrome") or shutil.which("chrome.exe")


def find_service() -> Path | None:
    build = os.environ.get("GM_BUILD_DIR")
    base = Path(build) if build else ROOT / "src-tauri" / "target" / "debug"
    exe = base / ("graph-memory-service.exe" if os.name=="nt" else "graph-memory-service")
    return exe if exe.is_file() else None


def wrap(js_body: str) -> str:
    """把一段场景脚本包成 harness：统一输出格式、捕获异常。"""
    return (
        "<script>\n"
        "(function () {\n"
        "  var out = [];\n"
        '  function ok(c, m) { out.push((c ? "PASS  " : "FAIL  ") + m); }\n'
        "  function wait(ms) { return new Promise(function (r) { setTimeout(r, ms); }); }\n"
        '  function q(s) { return document.querySelector(s); }\n'
        "  function setVal(el, v) {\n"
        '    var proto = el.tagName === "TEXTAREA" ? HTMLTextAreaElement.prototype : HTMLInputElement.prototype;\n'
        '    Object.getOwnPropertyDescriptor(proto, "value").set.call(el, v);\n'
        '    el.dispatchEvent(new Event("input", { bubbles: true }));\n'
        "  }\n"
        "  async function post(path, body) {\n"
        '    var r = await fetch(path, { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body || {}) });\n'
        "    return await r.json();\n"
        "  }\n"
        "  async function waitModal(on) {\n"
        '    for (var i = 0; i < 50; i++) { if (q("#modal") && q("#modal").classList.contains("on") === on) return true; await wait(200); }\n'
        "    return false;\n"
        "  }\n"
        "  // 轮询到条件成立再断言：固定 sleep 在机器忙的时候会抖（verify-all 里就抖过一次）\n"
        "  // 参数可以是 async 函数——不 await 的话 Promise 永远为真，断言就会假通过。\n"
        "  // 按次数轮询，不用 Date.now()：虚拟时间下时钟会瞬间跳过截止点。\n"
        "  async function until(fn, ms) {\n"
        "    var rounds = Math.ceil((ms || 8000) / 150);\n"
        "    for (var i = 0; i < rounds; i++) { try { if (await fn()) return true; } catch (e) {} await wait(150); }\n"
        "    return false;\n"
        "  }\n"
        "  function paint(final) {\n"
        '    var b = document.getElementById("pb");\n'
        '    if (!b) { b = document.createElement("div"); b.id = "pb"; document.body.appendChild(b); }\n'
        '    b.style.cssText = "position:fixed;right:10px;bottom:10px;z-index:99;background:#111;color:#eee;font:12px/1.7 monospace;padding:10px;max-width:900px;white-space:pre-wrap";\n'
        f'    b.textContent = "{MARKER}" + (final ? " END" : "") + "\\n" + out.join("\\n");\n'
        "  }\n"
        '  window.onunhandledrejection = function (e) { out.push("FAIL  未处理的异常: " + (e.reason && e.reason.message)); };\n'
        '  window.addEventListener("error", function (e) { out.push("FAIL  脚本错误: " + e.message); });\n'
        "  setTimeout(async function () {\n"
        "    try {\n"
        f"{js_body}\n"
        "    } catch (e) {\n"
        '      out.push("FAIL  异常: " + (e && e.message));\n'
        "    }\n"
        "    paint(true);\n"
        "  }, 1000);\n"
        "})();\n"
        "</script>"
    )


def run(js_body, budget_ms: int = 40000, keep: bool = False, seed=None, window_size: str = "1440,1000") -> tuple[list[str], str]:
    """跑一段 harness，返回 (断言行, 失败说明)。失败说明为空表示全部通过。

    js_body 可以是字符串，也可以是 callable：后者会收到 {"ws": 主工作区路径, "ws2": 第二个目录}，
    便于需要真实目录存在的场景（比如绑定两个工作区）。
    """
    chrome, service = find_chrome(), find_service()
    if not chrome:
        return [], "找不到 Chrome"
    if not service:
        return [], "找不到 graph-memory-service.exe（先构建，或用 GM_BUILD_DIR 指定）"

    work = Path(tempfile.mkdtemp(prefix="gm-ui-"))
    data, ws, ws2 = work / "data", work / "ws", work / "ws2"
    for d in (data, ws, ws2):
        d.mkdir()
    # seed(data, ws, ws2) 在起服务之前调用：需要预置数据库（比如 v1 库）的场景用得上。
    if seed:
        seed(data, ws, ws2)
    if callable(js_body):
        js_body = js_body({"ws": str(ws).replace("\\", "\\\\"), "ws2": str(ws2).replace("\\", "\\\\")})
    port = free_port()
    base = f"http://127.0.0.1:{port}"
    # 每次运行用独立文件名：两个场景同时跑（并行）会互相覆盖同一份 harness，
    # 症状是断言串到别人的场景里，或者 web/ 里留下一个残留文件。
    harness = WEB / f"_ui-harness-{work.name}.html"
    harness.write_text(
        (WEB / "index.html").read_text(encoding="utf-8").replace("</body>", wrap(js_body) + "</body>"),
        encoding="utf-8",
    )
    proc = subprocess.Popen(
        [str(service), "--data-dir", str(data), "--port", str(port), "--web-root", str(WEB)],
        stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
    )
    try:
        for _ in range(80):
            try:
                urllib.request.urlopen(f"{base}/api/v2/projects", timeout=2).read()
                break
            except Exception:
                time.sleep(0.25)
        else:
            return [], "服务没起来"

        dump = subprocess.run(
            [
                chrome, "--headless=new", "--no-sandbox", "--disable-gpu", "--disable-crash-reporter",
                f"--user-data-dir={work / 'chrome'}", f"--window-size={window_size}",
                f"--virtual-time-budget={budget_ms}", "--dump-dom", f"{base}/{harness.name}",
            ],
            capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=240,
        ).stdout or ""

        block = ""
        m = re.search(re.escape(MARKER) + r"\s*END(.*?)</div>", dump, re.S)
        if not m:
            m = re.search(re.escape(MARKER) + r"(.*?)</div>", dump, re.S)
        if m:
            block = html.unescape(m.group(1))
        lines = [l.strip() for l in block.splitlines() if l.strip().startswith(("PASS", "FAIL"))]
        if not lines:
            return [], "没有拿到断言结果——harness 没跑起来（服务地址 " + base + "）"
        return lines, ""
    finally:
        proc.terminate()
        try:
            proc.wait(timeout=10)
        except Exception:
            proc.kill()
        harness.unlink(missing_ok=True)
        if not keep:
            shutil.rmtree(work, ignore_errors=True)


def report(lines: list[str], note: str = "") -> int:
    for line in lines:
        print(line)
    if note:
        print(note)
    failed = [l for l in lines if l.startswith("FAIL")]
    print()
    if not lines:
        print("没有结果")
        return 1
    if failed:
        print(f"{len(lines) - len(failed)}/{len(lines)} 通过，{len(failed)} 项失败")
        return 1
    print(f"{len(lines)}/{len(lines)} 通过")
    return 0

