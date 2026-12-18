"""验证"服务先坏后好"时页面会自己恢复（自动重试），不需要人点。

用一个假服务：前 N 次 /api/v2 请求返回 503，之后正常。页面应当在没人操作的情况下
从"演示数据 + 横幅"变成"真实空库"。这条路径没法用真服务模拟（它一启动就是好的），
所以 fake-late-service.py 是必要的夹具——不要当它没用。

用法：python scripts/verify-offline-recovery.py
"""
import html
import re
import socket
import subprocess
import sys
import tempfile
import time
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
WEB = ROOT / "web"
FAKE = ROOT / "scripts" / "fake-late-service.py"
MARKER = "OFFLINE-RECOVERY"

PROBE = r"""
<script>
(function () {
  var out = [];
  function ok(c, m) { out.push((c ? "PASS  " : "FAIL  ") + m); }
  function wait(ms) { return new Promise(function (r) { setTimeout(r, ms); }); }
  function q(s) { return document.querySelector(s); }
  function paint() {
    var b = document.getElementById("pb");
    if (!b) { b = document.createElement("div"); b.id = "pb"; document.body.appendChild(b); }
    b.textContent = "OFFLINE-RECOVERY END\n" + out.join("\n");
  }
  setTimeout(async function () {
    try {
      await wait(1200);
      ok(LIVE.on === false, "一开始没连上");
      ok(!!q("#demoBanner"), "出了演示数据横幅");
      var recovered = false;
      for (var i = 0; i < 40; i++) { await wait(600); if (LIVE.on) { recovered = true; break; } }
      ok(recovered, "没人点任何按钮，页面自己连上了");
      await wait(500);
      ok(!q("#demoBanner"), "横幅自动消失");
      ok((document.body.innerText || "").indexOf("从工作文件夹开始") >= 0, "渲染的是真实（空库）状态");
    } catch (e) {
      out.push("FAIL  异常: " + (e && e.message));
    }
    paint();
  }, 800);
})();
</script>
"""


def free_port() -> int:
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    port = s.getsockname()[1]
    s.close()
    return port


def find_chrome():
    for p in [
        r"C:\Program Files\Google\Chrome\Application\chrome.exe",
        r"C:\Program Files (x86)\Google\Chrome\Application\chrome.exe",
    ]:
        if Path(p).is_file():
            return p
    import shutil
    return shutil.which("chrome")


def main() -> int:
    chrome = find_chrome()
    if not chrome:
        print("找不到 Chrome")
        return 1
    if not FAKE.is_file():
        print(f"找不到假服务夹具：{FAKE}")
        return 1

    port = free_port()
    base = f"http://127.0.0.1:{port}"
    work = Path(tempfile.mkdtemp(prefix="gm-offline-"))
    harness = WEB / "_offline-harness.html"
    harness.write_text(
        (WEB / "index.html").read_text(encoding="utf-8").replace("</body>", PROBE + "</body>"),
        encoding="utf-8",
    )
    fake = subprocess.Popen(
        [sys.executable, str(FAKE), str(port), str(WEB), "3"],
        stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
    )
    try:
        for _ in range(60):
            try:
                urllib.request.urlopen(f"{base}/index.html", timeout=2).read()
                break
            except Exception:
                time.sleep(0.2)
        dump = subprocess.run(
            [
                chrome, "--headless=new", "--no-sandbox", "--disable-gpu", "--disable-crash-reporter",
                f"--user-data-dir={work / 'chrome'}", "--window-size=1440,900",
                "--virtual-time-budget=90000", "--dump-dom",
                f"{base}/_offline-harness.html",
            ],
            capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=240,
        ).stdout or ""
        m = re.search(re.escape(MARKER) + r"\s*END(.*?)</div>", dump, re.S)
        block = html.unescape(m.group(1)) if m else ""
        lines = [l.strip() for l in block.splitlines() if l.strip().startswith(("PASS", "FAIL"))]
        for line in lines:
            print(line)
        failed = [l for l in lines if l.startswith("FAIL")]
        print()
        if not lines:
            print("没有拿到断言结果——页面可能没跑起来")
            return 1
        print(f"{len(lines) - len(failed)}/{len(lines)} 通过")
        return 1 if failed else 0
    finally:
        fake.terminate()
        try:
            fake.wait(timeout=5)
        except subprocess.TimeoutExpired:
            fake.kill()
        harness.unlink(missing_ok=True)
        import shutil
        shutil.rmtree(work, ignore_errors=True)


if __name__ == "__main__":
    sys.exit(main())
