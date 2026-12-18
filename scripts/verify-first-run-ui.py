"""新用户五步（全部走界面）：导入 → 接入 → 建任务 → 记录 → 走廊可见。

为什么单独有这个脚本：接口层的五步写在 verify-task-center.py 里，但用户只走界面。
第 38 轮就靠这条路径抓到两个 bug——三步引导的按钮全是死的（注释吞掉了声明），
以及接入成功后背后的页面不刷新。逐项测试抓不到这类问题。

用法：python scripts/verify-first-run-ui.py [--keep]
需要：src-tauri/target/debug/graph-memory-service.exe（或用 GM_BUILD_DIR 指定目录）与 Chrome。
"""
import argparse
import html
import json
import os
import re
import shutil
import socket
import subprocess
import sys
import tempfile
import time
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
WEB = ROOT / "web"
HARNESS = WEB / "_firstrun-harness.html"

HARNESS_JS = r"""
<script>
(function () {
  var WS = "__WORKSPACE__";
  var out = [], done = false;
  function wait(ms) { return new Promise(function (r) { setTimeout(r, ms); }); }
  function ok(c, m) { out.push((c ? "PASS  " : "FAIL  ") + m); }
  function q(s) { return document.querySelector(s); }
  function setVal(el, v) {
    var proto = el.tagName === "TEXTAREA" ? HTMLTextAreaElement.prototype : HTMLInputElement.prototype;
    Object.getOwnPropertyDescriptor(proto, "value").set.call(el, v);
    el.dispatchEvent(new Event("input", { bubbles: true }));
  }
  async function waitModal(on) {
    for (var i = 0; i < 50; i++) { if (q("#modal").classList.contains("on") === on) return true; await wait(200); }
    return false;
  }
  function paint(final) {
    var b = document.getElementById("pb");
    if (!b) { b = document.createElement("div"); b.id = "pb"; document.body.appendChild(b); }
    b.style.cssText = "position:fixed;right:12px;bottom:12px;z-index:99;background:#111;color:#eee;font:12px/1.7 monospace;padding:10px;max-width:800px;white-space:pre-wrap";
    b.textContent = "FIRST-RUN-HARNESS" + (final ? " END" : "") + "\n" + out.join("\n");
  }
  window.onunhandledrejection = function (e) { out.push("FAIL  未处理的异常: " + (e.reason && e.reason.message)); };
  window.addEventListener("error", function (e) { out.push("FAIL  脚本错误: " + e.message); });
  setTimeout(async function () {
    try {
      await wait(1500);
      ok(q("#view").innerText.indexOf("建第一个项目") >= 0, "1. 空库显示「建第一个项目」");
      q("#btnCreateProject").click(); await waitModal(true);
      q("#pickFolder").click(); await wait(500);
      setVal(q('[data-f="path"]'), WS);
      q("#formGo").click(); await wait(1800);
      ok(q("#dialog").innerText.indexOf("确认项目") >= 0, "   从文件夹导入先给预览");
      q("#doImport").click(); await waitModal(false); await wait(1500);
      ok(location.hash.indexOf("#/p/") === 0, "2. 建好后进入项目页");
      ok(q("#view").innerText.indexOf("这个项目要完成什么？") >= 0, "   项目页给出空态引导");
function expandGuide(){ var d = q("details.advanced-setup"); if (d && !d.open) { var s = d.querySelector("summary"); if (s) s.click(); } }
await wait(200); expandGuide(); await wait(200);
ok(q("#view").innerText.indexOf("自动记录") >= 0 && q("#view").innerText.indexOf("生成状态文档") >= 0, "   可选设置里有自动记录与状态文档两项");

      q("#firstAdopt").click(); await wait(1600);
      ok(q("#dialog").innerText.indexOf("接入前的预览") >= 0, "3. 接入先给预览，不直接写");
      q("#doAdopt").click();
      for (var i = 0; i < 25; i++) { await wait(300); if (q("#dialog").innerText.indexOf("接入 AI 工具") >= 0) break; }
      ok(q("#dialog").innerText.indexOf("新建") >= 0, "   写入后给出结果弹窗");
      q("#dialog [data-close]").click(); await wait(1200); expandGuide(); await wait(300);
      ok(q("#view").innerText.indexOf("已完成") >= 0, "   关掉弹窗后卡片标为已完成");
      ok(q("#firstAdopt").innerText.indexOf("查看接入") >= 0, "   按钮变成「查看接入」");

      q("#firstTask").click(); await wait(800);
      setVal(q('[data-f="title"]'), "把登录页换成新设计");
      setVal(q('[data-f="goal"]'), "减少首次登录放弃率");
      q("#formGo").click(); await waitModal(false); await wait(1600);
      ok(q("#view").innerText.indexOf("把登录页换成新设计") >= 0, "4. 任务建出来了");

      q("#btnRecord").click(); await wait(1200);
      setVal(q("#rSum"), "骨架完成，等接口联调");
      setVal(q("#rNext"), "接上接口错误态");
      q("#rGo").click(); await waitModal(false); await wait(1800);
      ok(q("#view").innerText.indexOf("骨架完成，等接口联调") >= 0, "5. 记录写进了时间线");

      location.hash = "#/"; await wait(1600);
      var corridor = q("#view").innerText;
      ok(corridor.indexOf("骨架完成，等接口联调") >= 0, "6. 走廊的「现在」就是刚记的那句");
      ok(corridor.indexOf("接上接口错误态") >= 0, "   走廊也给出下一步");
    } catch (e) {
      out.push("FAIL  异常: " + (e && e.message));
    }
    paint(true);
  }, 1000);
})();
</script>
"""


def free_port():
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    port = s.getsockname()[1]
    s.close()
    return port


def find_chrome():
    for p in [
        r"C:\Program Files\Google\Chrome\Application\chrome.exe",
        r"C:\Program Files (x86)\Google\Chrome\Application\chrome.exe",
        os.path.expandvars(r"%LOCALAPPDATA%\Google\Chrome\Application\chrome.exe"),
    ]:
        if Path(p).is_file():
            return p
    return shutil.which("chrome") or shutil.which("chrome.exe")


def find_service():
    build = os.environ.get("GM_BUILD_DIR")
    base = Path(build) if build else ROOT / "src-tauri" / "target" / "debug"
    exe = base / "graph-memory-service.exe"
    return exe if exe.is_file() else None


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--keep", action="store_true", help="保留临时目录与截图")
    args = ap.parse_args()

    chrome = find_chrome()
    service = find_service()
    if not chrome:
        print("找不到 Chrome，无法跑界面验证")
        return 1
    if not service:
        print("找不到 graph-memory-service.exe（先构建，或用 GM_BUILD_DIR 指定）")
        return 1

    work = Path(tempfile.mkdtemp(prefix="gm-firstrun-"))
    data = work / "data"
    ws = work / "ws"
    data.mkdir()
    ws.mkdir()
    port = free_port()
    base = f"http://127.0.0.1:{port}"

    harness_html = (WEB / "index.html").read_text(encoding="utf-8").replace(
        "</body>", HARNESS_JS.replace("__WORKSPACE__", str(ws).replace("\\", "\\\\")) + "</body>"
    )
    HARNESS.write_text(harness_html, encoding="utf-8")

    proc = subprocess.Popen(
        [str(service), "--data-dir", str(data), "--port", str(port), "--web-root", str(WEB)],
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    try:
        for _ in range(80):
            try:
                urllib.request.urlopen(f"{base}/api/v2/projects", timeout=2).read()
                break
            except Exception:
                time.sleep(0.25)
        else:
            print("服务没起来")
            return 1

        dump = subprocess.run(
            [
                chrome,
                "--headless=new", "--no-sandbox", "--disable-gpu", "--disable-crash-reporter",
                f"--user-data-dir={work / 'chrome'}",
                "--window-size=1440,1000",
                "--virtual-time-budget=35000",
                "--dump-dom",
                f"{base}/_firstrun-harness.html",
            ],
            capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=180,
        ).stdout or ""

        # 只解析 #pb 里的结果。整页 dump 里连 harness 自己的源码都在，
        # 那里面也有 "PASS  " / "FAIL  " 字面量（第一版就是这么多数出 3 条假失败的）。
        marker = "FIRST-RUN-HARNESS"
        block = ""
        m = re.search(re.escape(marker) + r"\s*END(.*?)</div>", dump, re.S)
        if m:
            block = html.unescape(m.group(1))
        else:
            m = re.search(re.escape(marker) + r"(.*?)</div>", dump, re.S)
            if m:
                block = html.unescape(m.group(1))
        lines = [l.strip() for l in block.splitlines() if l.strip().startswith(("PASS", "FAIL"))]
        if not lines:
            print("没有拿到任何断言结果——harness 可能没跑起来。")
            print(dump[:2000])
            return 1
        for line in lines:
            print(line)
        failed = [l for l in lines if l.startswith("FAIL")]

        # 顺手核对磁盘与库：界面上看着对，不代表真写进去了
        projects = json.loads(urllib.request.urlopen(f"{base}/api/v2/projects", timeout=5).read())["projects"]
        files = sorted(p.name for p in ws.iterdir())
        req = urllib.request.Request(f"{base}/api/v2/tasks/list", data=b"{}", headers={"Content-Type": "application/json"})
        tasks = json.loads(urllib.request.urlopen(req, timeout=5).read())["tasks"]
        print()
        print(f"  项目 {len(projects)} 个 / 任务 {len(tasks)} 个 / 工作区文件 {', '.join(files) or '（空）'}")
        if len(projects) != 1 or len(tasks) != 1 or len(files) < 3:
            failed.append("FAIL  磁盘或库对不上：界面说成功了，实际没落全")

        print()
        if failed:
            print(f"{len(lines) - len(failed)}/{len(lines)} 通过，{len(failed)} 项失败")
            return 1
        print(f"{len(lines)}/{len(lines)} 通过")
        return 0
    finally:
        proc.terminate()
        try:
            proc.wait(timeout=10)
        except Exception:
            proc.kill()
        HARNESS.unlink(missing_ok=True)
        if not args.keep:
            shutil.rmtree(work, ignore_errors=True)


if __name__ == "__main__":
    sys.exit(main())
