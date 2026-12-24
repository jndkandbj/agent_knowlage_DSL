"""Loopback transport for a single Windows desktop session."""
import argparse
import json
import os
from pathlib import Path
import secrets
import sys
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from desk import Desk
from storage import dump

WEB = Path(__file__).resolve().parent / "web"
DATA = Path(os.getenv("LOCALAPPDATA", Path.home())) / "LatticeDesk"


class Api(ThreadingHTTPServer):
    # WebView2 can open more connections for the initial assets than the
    # default TCPServer backlog of five when Windows is under load.
    request_queue_size = 32

    def __init__(self, desk):
        self.desk = desk
        self.token = secrets.token_hex(32)
        super().__init__(("127.0.0.1", 0), Handler)
        self.host = f"127.0.0.1:{self.server_port}"
        self.url = f"http://{self.host}/#{self.token}"

    def handle_error(self, request, client_address):
        pass


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def respond(self, raw, mime, status=200):
        self.send_response(status)
        self.send_header("Content-Type", mime)
        self.send_header("Content-Length", str(len(raw)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("X-Frame-Options", "DENY")
        self.send_header("Referrer-Policy", "no-referrer")
        self.send_header("Content-Security-Policy",
                         "default-src 'none'; script-src 'self'; style-src 'self' 'unsafe-inline'; "
                         "img-src 'self' data:; connect-src 'self'; base-uri 'none'; frame-ancestors 'none'; "
                         "form-action 'none'; object-src 'none'")
        self.end_headers()
        self.wfile.write(raw)

    def do_GET(self):
        if self.headers.get("Host") != self.server.host:
            return self.send_error(403)
        name = self.path.removeprefix("/") or "index.html"
        if "/" not in name and "\\" not in name and ":" not in name and len(name) < 100:
            p = WEB / name
            typ = {".css":"text/css", ".js":"text/javascript", ".html":"text/html", ".svg":"image/svg+xml"}
            if p.suffix in typ and p.is_file():
                return self.respond(p.read_bytes(), typ[p.suffix] + "; charset=utf-8")
        self.send_error(404)

    def do_POST(self):
        if (self.headers.get("Host") != self.server.host or
            self.headers.get("Origin", "http://"+self.server.host) != "http://"+self.server.host or
            not secrets.compare_digest(self.headers.get("X-Lattice-Token", "").encode(), self.server.token.encode())
            or not self.path.startswith("/api/")):
            return self.send_error(403)
        try:
            length = int(self.headers.get("Content-Length", "0"))
            if not 0 < length <= 24 * 1024 * 1024:
                raise ValueError("请求过大，请分批导入")
            data = json.loads(self.rfile.read(length))
            if not isinstance(data, dict):
                raise ValueError("请求格式错误")
            result = self.server.desk.call(self.path[5:], data)
            payload, status = dump({"data": result}), 200
        except Exception as exc:
            payload, status = dump({"error": str(exc)[:2000] or "操作失败"}), 400
        self.respond(payload.encode(), "application/json; charset=utf-8", status)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--data", type=Path, default=DATA)
    parser.add_argument("--desktop", action="store_true")
    args = parser.parse_args()
    desk = Desk(args.data, demo_resources=True)
    with Api(desk) as server:
        print(server.url, flush=True)
        if args.desktop:
            def watch():
                sys.stdin.readline()
                server.shutdown()
            threading.Thread(target=watch, daemon=True).start()
        try:
            server.serve_forever(.15)
        except KeyboardInterrupt:
            pass
        finally:
            desk.close()


if __name__ == "__main__":
    main()
