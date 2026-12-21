"""Opt-in checks of trusted, flat sites. The board polls a bounded, out-of-process run."""
import importlib.metadata
import importlib.util
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile
import threading
from urllib.parse import unquote

SUPPORTED = importlib.util.find_spec("playwright") is not None
ORIGIN = "https://team-preview.invalid/"
_running = None
_done = {}
_lock = threading.Lock()
_preflight = None


def find_chrome():
    """Locate the Chrome that Playwright's channel="chrome" launches."""
    for p in ("/Applications/Google Chrome.app/Contents/MacOS/Google Chrome",
              r"C:\Program Files\Google\Chrome\Application\chrome.exe",
              r"C:\Program Files (x86)\Google\Chrome\Application\chrome.exe",
              os.path.expandvars(r"%LOCALAPPDATA%\Google\Chrome\Application\chrome.exe")):
        if Path(p).is_file():
            return p
    for name in ("google-chrome", "google-chrome-stable", "chromium", "chromium-browser", "chrome", "chrome.exe"):
        found = shutil.which(name)
        if found:
            return found
    return ""


def preflight():
    """Report whether real-browser acceptance can run here without starting a browser."""
    global _preflight
    if _preflight is not None:
        return dict(_preflight)
    version = ""
    if SUPPORTED:
        try:
            version = importlib.metadata.version("playwright")
        except importlib.metadata.PackageNotFoundError:
            version = "已安装"
    chrome = bool(find_chrome())
    reason = ""
    if not SUPPORTED:
        reason = '未安装 Playwright（python -m pip install "playwright>=1.48"）'
    elif not chrome:
        reason = "未检测到 Chrome"
    _preflight = dict(ok=bool(SUPPORTED and chrome), playwright=version, chrome=chrome, reason=reason)
    return dict(_preflight)


def describe(steps):
    """Compact readable rendering of steps for feedback and logs."""
    parts = []
    for step in steps:
        if "click" in step:
            parts.append("点击 #" + step["click"])
        elif "fill" in step:
            parts.append("填写 #" + step["fill"] + " 为 " + step["value"])
        else:
            parts.append("检查 #" + step["expect"] + " 显示 " + step["text"])
    return " → ".join(parts)


def validate(steps):
    if not isinstance(steps, list) or not 1 <= len(steps) <= 12:
        raise ValueError("派工时请同时提供 1 至 12 步 browserSteps")
    for step in steps:
        if not isinstance(step, dict) or not all(isinstance(v, str) and len(v) <= 160 for v in step.values()):
            raise ValueError("浏览器步骤只接受短文本")
        action = next((k for k in ("click", "fill", "expect") if k in step), None)
        if not action or not re.fullmatch(r"[A-Za-z][A-Za-z0-9_-]{0,63}", step[action]):
            raise ValueError("click、fill、expect 只接受元素 id，不加 #")
        fields = {"click": {"click"}, "fill": {"fill", "value"}, "expect": {"expect", "text"}}
        if set(step) != fields[action] or (action == "expect" and not step["text"].strip()):
            raise ValueError("请使用 click、fill 和 value、expect 和非空 text")
    if "expect" not in steps[-1]:
        raise ValueError("browserSteps 最后一步必须是 expect 文本断言")
    if not any("click" in step or "fill" in step for step in steps):
        raise ValueError("浏览器验收需要至少一次 click 或 fill 操作")
    return steps


def run_page(browser, files, steps, width):
    from playwright.sync_api import Error, expect
    errors = []
    context = browser.new_context(viewport={"width": width, "height": 844},
                                  service_workers="block", accept_downloads=False)
    page = context.new_page()
    page.set_default_timeout(1600)
    page.set_default_navigation_timeout(3500)
    page.on("pageerror", lambda _: errors.append("脚本运行异常"))
    page.on("console", lambda m: errors.append("控制台报错"+("：" + m.text[:90] if m.text else "")) if m.type == "error" else None)
    page.on("download", lambda _: errors.append("不允许下载"))
    page.on("dialog", lambda d: (errors.append("出现弹窗"), d.dismiss()))
    context.on("page", lambda p: (errors.append("不允许新窗口"), p.close()))
    policy = ("default-src 'none'; script-src 'self' 'unsafe-inline'; style-src 'self' 'unsafe-inline'; "
              "img-src 'self' data:; font-src 'self'; connect-src 'self'; base-uri 'none'; "
              "form-action 'none'; frame-src 'none'; worker-src 'none'; object-src 'none'")

    def route(r):
        req = r.request
        url = req.url.split("?", 1)[0]
        name = unquote(url[len(ORIGIN):])
        if not url.startswith(ORIGIN) or name not in files or req.method != "GET":
            errors.append("请求了交付包之外的资源")
            return r.abort()
        kind = {"js": "text/javascript", "mjs": "text/javascript", "html": "text/html",
                "css": "text/css", "json": "application/json", "svg": "image/svg+xml"}
        mime = kind.get(name.rsplit(".", 1)[-1].lower(), "text/plain")
        r.fulfill(body=files[name].encode(), content_type=mime+"; charset=utf-8",
                  headers={"Content-Security-Policy": policy, "X-DNS-Prefetch-Control": "off"})

    context.route("**/*", route)
    context.route_web_socket("**/*", lambda ws: (errors.append("不允许网络连接"), ws.close()))
    trace = []
    current = "打开页面"
    try:
        page.goto(ORIGIN+"index.html", wait_until="load")
        for number, step in enumerate(steps, 1):
            key = next(k for k in ("click", "fill", "expect") if k in step)
            target = page.locator("#"+step[key])
            current = f"第 {number} 步 {key} #{step[key]}"
            if errors:
                break
            if key == "click":
                target.click()
            elif key == "fill":
                target.fill(step["value"])
            else:
                current += " 预期 "+step["text"]
                target.wait_for(state="visible")
                try:
                    expect(target).to_have_text(step["text"], use_inner_text=True, timeout=1600)
                    target.wait_for(state="visible")
                except AssertionError:
                    errors.append("实际 "+target.inner_text()[:120])
                    break
            trace.append(current)
        page.wait_for_timeout(100)
        if page.evaluate("document.documentElement.scrollWidth > innerWidth + 1"):
            errors.append("页面横向溢出")
    except Error:
        errors.append("未找到可操作的唯一元素、页面关闭或超时")
    finally:
        context.close()
    # 站外请求失败时浏览器常先报一条泛化的「控制台报错」；优先给出更具体的原因。
    detail=(next((e for e in errors if e!="控制台报错"), errors[0]) if errors else "")
    return dict(width=width, passed=trace, error=current+" · "+detail if errors else "")


def worker(files, steps):
    from playwright.sync_api import sync_playwright
    validate(steps)
    with sync_playwright() as pw:
        browser = pw.chromium.launch(channel="chrome", headless=True, chromium_sandbox=True,
            timeout=8000, args=["--disable-background-networking", "--host-resolver-rules=MAP * ~NOTFOUND",
                                "--force-webrtc-ip-handling-policy=disable_non_proxied_udp"])
        try:
            runs = []
            for width in (1280, 390):
                row = run_page(browser, files, steps, width)
                runs.append(row)
                if row["error"]:
                    return dict(ok=False, runs=runs, summary=f"{width}px · "+row["error"])
            return dict(ok=True, runs=runs, version=browser.version,
                        summary=f"Chrome 桌面 1280px、窄屏 390px 各通过 {len(steps)} 步，未发现横向溢出。")
        finally:
            browser.close()


def check(parts, steps):
    files = {k: v for p in parts for k, v in p["files"].items()}
    if sum(len(v.encode()) for v in files.values()) > 512000:
        return dict(ok=False, summary="网页超过 512 KB，请精简后再验收")
    env = {k: os.environ[k] for k in ("SystemRoot", "WINDIR", "TEMP", "TMP", "PATH", "HOME",
           "USERPROFILE", "LOCALAPPDATA", "PROGRAMFILES", "PROGRAMFILES(X86)") if k in os.environ}
    try:
        with tempfile.TemporaryFile() as src, tempfile.TemporaryFile() as dst:
            src.write(json.dumps(dict(files=files, steps=steps)).encode())
            src.seek(0)
            proc = subprocess.run([sys.executable, "-B", str(Path(__file__).resolve())], stdin=src,
                                  stdout=dst, stderr=subprocess.DEVNULL, env=env, timeout=35)
            if not proc.returncode:
                dst.seek(0)
                return json.load(dst)
    except subprocess.TimeoutExpired:
        return dict(ok=False, unavailable=True, summary="浏览器验收超过 35 秒，已停止")
    except (OSError, ValueError):
        pass
    return dict(ok=False, unavailable=True, summary="无法完成浏览器验收，请检查 Chrome 和 Playwright 1.48+ 后重试")


def poll(uid, parts, steps):
    """One browser at a time. No board access from the background thread."""
    global _running

    def run():
        global _running
        try:
            result = check(parts, steps)
        except Exception:
            result = dict(ok=False, unavailable=True, summary="浏览器验收进程异常，请重试")
        with _lock:
            if len(_done) >= 32:
                _done.pop(next(iter(_done)))
            _done[uid] = result
            _running = None

    with _lock:
        if uid in _done:
            return _done.pop(uid)
        if _running is None:
            _running = uid
            threading.Thread(target=run, daemon=True).start()
        return None


if __name__ == "__main__":
    print(json.dumps(worker(**json.load(sys.stdin))))
