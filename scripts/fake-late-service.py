"""假服务：静态托管 web/，并给 /api/v2/* 返回固定 JSON。
用于验证"服务先不可用、后来可用时，页面能否自己恢复"——前 N 次 /api/v2 请求故意 503。

用法：python fake-late-service.py <port> <webdir> <fail_first>
"""
import json
import sys
from http.server import BaseHTTPRequestHandler, SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

PORT = int(sys.argv[1])
WEB = Path(sys.argv[2]).resolve()
FAIL_FIRST = int(sys.argv[3]) if len(sys.argv) > 3 else 3

STATE = {"api_hits": 0}

CANNED = {
    "/api/v2/projects": {"projects": []},
    "/api/v2/tasks/list": {"tasks": []},
    "/api/v2/report": {"entries": [], "gaps": []},
    "/api/v2/activity": {"sessions": [], "gaps": []},
    "/api/v2/doctor": {"ok": True, "checks": []},
    "/api/service": {"api_url": f"http://127.0.0.1:{PORT}", "data_dir": "fake", "instance_id": "fake", "mode": "keyword-only"},
}


class Handler(SimpleHTTPRequestHandler):
    def __init__(self, *a, **kw):
        super().__init__(*a, directory=str(WEB), **kw)

    def log_message(self, fmt, *args):
        sys.stderr.write("%s - %s\n" % (self.address_string(), fmt % args))

    def _handle_api(self):
        path = self.path.split("?")[0]
        STATE["api_hits"] += 1
        if STATE["api_hits"] <= FAIL_FIRST:
            body = json.dumps({"error": "service not ready"}).encode()
            self.send_response(503)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
            return
        payload = CANNED.get(path)
        if payload is None:
            self.send_response(404)
            self.end_headers()
            return
        body = json.dumps(payload, ensure_ascii=False).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        if self.path.startswith("/api/"):
            return self._handle_api()
        return super().do_GET()

    def do_POST(self):
        if self.path.startswith("/api/"):
            length = int(self.headers.get("Content-Length") or 0)
            if length:
                self.rfile.read(length)
            return self._handle_api()
        self.send_response(404)
        self.end_headers()


ThreadingHTTPServer(("127.0.0.1", PORT), Handler).serve_forever()
