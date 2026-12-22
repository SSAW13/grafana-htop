"""Read-only process snapshots. No command lines or environment variables."""

import json
import os
import sys
import threading
import time
import urllib.parse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
if os.name == "nt":
    from windows_metrics import sample
else:
    from linux_metrics import sample

snapshot = ([], b"")


def loop():
    global snapshot
    prev = {}
    last = time.monotonic() - 1
    while True:
        t = time.monotonic()
        prev, snapshot = sample(prev, max(t - last, 0.001))
        last = t
        time.sleep(max(0.05, 1 - (time.monotonic() - t)))


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def reply(self, body, typ="application/json"):
        self.send_response(200)
        self.send_header("Content-Type", typ)
        self.send_header("Cache-Control", "no-store")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        if self.headers.get("Host", "").split(":")[0] not in ("127.0.0.1", "localhost"):
            return self.send_error(403)
        url = urllib.parse.urlsplit(self.path)
        rows, metrics = snapshot
        if url.path == "/metrics":
            return self.reply(metrics, "text/plain; version=0.0.4; charset=utf-8")
        args = urllib.parse.parse_qs(url.query)
        if url.path == "/api/v1/status/buildinfo":
            data = {"version": "3.0.0", "revision": "local-live"}
        elif url.path == "/api/v1/query":
            stamp = time.time()
            query = args.get("query", [""])[0].strip()
            if query == "htop_process_cpu_percent":
                data = {
                    "resultType": "vector",
                    "result": [
                        {"metric": lab, "value": [stamp, f"{cpu:.1f}"]} for cpu, lab in rows
                    ],
                }
            elif query in ("1+1", "1 + 1", "vector(1)", "1", "time()"):
                data = {
                    "resultType": "vector",
                    "result": [
                        {
                            "metric": {},
                            "value": [
                                stamp,
                                str(stamp) if query == "time()" else "2" if "+" in query else "1",
                            ],
                        }
                    ],
                }
            else:
                data = {"resultType": "vector", "result": []}
        elif url.path == "/api/v1/label/__name__/values":
            data = ["htop_process_cpu_percent"]
        elif url.path.startswith("/api/v1/"):
            data = []
        else:
            return self.send_error(404)
        return self.reply(
            json.dumps({"status": "success", "data": data}, ensure_ascii=False).encode()
        )

    def do_POST(self):
        n = int(self.headers.get("Content-Length", 0))
        if not 0 <= n <= 8192:
            return self.send_error(413)
        self.path += ("&" if "?" in self.path else "?") + self.rfile.read(n).decode()
        self.do_GET()


if __name__ == "__main__":
    server = ThreadingHTTPServer(("127.0.0.1", 9256), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    loop()
