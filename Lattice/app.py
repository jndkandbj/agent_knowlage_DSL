"""Loopback transport for the local web browser session."""
import argparse
import json
import os
import time
from pathlib import Path
import secrets
import sys
import threading
from urllib.parse import urlsplit
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from desk import Desk
from storage import dump
from data_safety import Backups, Location, default_home

WEB = Path(__file__).resolve().parent / "web"
DATA = default_home()
SERVICE_STATE = Path(os.environ.get(
    "LATTICE_SERVICE_STATE",
    Path(__file__).resolve().parent.parent / ".lattice-service.json",
))


def write_service_state(server, location):
    payload = {
        "pid": os.getpid(),
        "url": server.url,
        "host": server.host,
        "project": str(Path(__file__).resolve().parent.parent),
        "data_directory": str(location.home),
        "started_at": time.time(),
    }
    try:
        SERVICE_STATE.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    except OSError as exc:
        print(f"无法写入服务状态文件。{exc}", file=sys.stderr, flush=True)


def clear_service_state():
    try:
        if not SERVICE_STATE.is_file():
            return
        payload = json.loads(SERVICE_STATE.read_text(encoding="utf-8"))
        if int(payload.get("pid", -1)) == os.getpid():
            SERVICE_STATE.unlink(missing_ok=True)
    except (OSError, ValueError, TypeError):
        pass

def _is_loopback(host):
    return host in ("127.0.0.1", "localhost", "::1")


def server_config(env=None):
    env = os.environ if env is None else env
    host = (env.get("LATTICE_HOST") or "127.0.0.1").strip()
    try:
        port = int(env.get("LATTICE_PORT") or 0)
    except ValueError:
        raise ValueError("LATTICE_PORT 须为 0 至 65535 的整数") from None
    if not 0 <= port <= 65535:
        raise ValueError("LATTICE_PORT 须为 0 至 65535 的整数")
    origin = (env.get("LATTICE_PUBLIC_ORIGIN") or "").strip().rstrip("/")
    token = env.get("LATTICE_ADMIN_TOKEN") or ""
    if token and len(token) < 32:
        raise ValueError("LATTICE_ADMIN_TOKEN 至少 32 字符")
    if origin:
        parts = urlsplit(origin)
        if parts.scheme not in ("http", "https") or not parts.netloc or parts.path or parts.query or parts.fragment or "*" in origin:
            raise ValueError("LATTICE_PUBLIC_ORIGIN 须为无路径的 http/https 地址，如 https://lattice.example.com")
        if parts.scheme == "http" and not _is_loopback(parts.hostname or ""):
            if env.get("LATTICE_ALLOW_HTTP_PUBLIC_ORIGIN") != "1":
                raise ValueError("公网 PUBLIC_ORIGIN 须使用 https；确需内网 http 请设置 LATTICE_ALLOW_HTTP_PUBLIC_ORIGIN=1")
            print("警告：PUBLIC_ORIGIN 使用 http，管理员令牌可能明文传输", file=sys.stderr, flush=True)
    if not _is_loopback(host):
        if not token:
            raise ValueError("非回环监听必须设置 LATTICE_ADMIN_TOKEN")
        if not origin:
            raise ValueError("非回环监听必须设置 LATTICE_PUBLIC_ORIGIN")
    return dict(host=host, port=port, public_origin=origin, admin_token=token)


class Api(ThreadingHTTPServer):
    request_queue_size = 32

    def __init__(self, desk, host="127.0.0.1", port=0, public_origin="", admin_token=""):
        self.desk = desk
        self.fixed_token = bool(admin_token)
        self.token = admin_token or secrets.token_hex(32)
        self.public_origin = public_origin.rstrip("/")
        super().__init__((host, port), Handler)
        self.host = f"127.0.0.1:{self.server_port}"
        self.allowed_hosts = {self.host, f"localhost:{self.server_port}"}
        self.allowed_origins = {f"http://{self.host}", f"http://localhost:{self.server_port}"}
        if self.public_origin:
            self.allowed_hosts.add(urlsplit(self.public_origin).netloc)
            self.allowed_origins.add(self.public_origin)
        base = self.public_origin or f"http://{self.host}"
        self.url = base + "/" if self.fixed_token else f"{base}/#{self.token}"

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
        if self.headers.get("Host") not in self.server.allowed_hosts:
            return self.send_error(403)
        name = self.path.removeprefix("/") or "index.html"
        if "/" not in name and "\\" not in name and ":" not in name and len(name) < 100:
            p = WEB / name
            typ = {".css":"text/css", ".js":"text/javascript", ".html":"text/html", ".svg":"image/svg+xml"}
            if p.suffix in typ and p.is_file():
                return self.respond(p.read_bytes(), typ[p.suffix] + "; charset=utf-8")
        self.send_error(404)

    def do_POST(self):
        origin = self.headers.get("Origin")
        if (self.headers.get("Host") not in self.server.allowed_hosts or
            (origin is not None and origin not in self.server.allowed_origins) or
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
    parser.add_argument('--data', type=Path, help='显式选择现有数据目录，必须使用绝对路径')
    parser.add_argument('--init-data', action='store_true', help='确认在 --data 指定的空目录创建全新数据')
    parser.add_argument('--list-backups', action='store_true', help='离线列出本数据目录的备份')
    parser.add_argument('--restore', metavar='BACKUP_ID', help='离线从指定备份恢复')
    parser.add_argument('--confirm-restore', action='store_true', help='明确确认离线恢复会替换当前数据')
    parser.add_argument("--desktop", action="store_true")
    args = parser.parse_args()
    if args.init_data and args.data is None:
        parser.error('--init-data 必须与 --data 一起使用')
    if args.restore and not args.confirm_restore:
        parser.error('恢复会替换当前数据，请增加 --confirm-restore 明确确认')
    try:
        config = server_config()
    except ValueError as exc:
        print(f'无法启动智枢。{exc}', file=sys.stderr, flush=True)
        return 1
    location = None
    backups = None
    desk = None
    try:
        location = Location(args.data, initialize=args.init_data, recovery=bool(args.restore or args.list_backups))
        backups = Backups(location.home, identity=location.identity)
        if args.list_backups:
            print(dump(backups.status()), flush=True)
            return
        if args.restore:
            result = backups.restore_offline(args.restore)
            location.commit()
            print(dump(result), flush=True)
            return
        backups.before_open()
        desk = Desk(location.home, demo_resources=True, data_manager=backups)
        location.commit()
        backups.start()
        print(f'数据目录 {location.home}', file=sys.stderr, flush=True)
        print(f'备份目录 {backups.root}', file=sys.stderr, flush=True)
        if not location.is_default:
            print('当前显式使用自定义数据目录，默认工作区未改变', file=sys.stderr, flush=True)
        with Api(desk, **config) as server:
            write_service_state(server, location)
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
    except (ValueError, OSError) as exc:
        print(f'无法启动智枢。{exc}', file=sys.stderr, flush=True)
        return 1
    finally:
        if backups:
            backups.close()
        if desk:
            desk.close()
        if location:
            location.close()
        clear_service_state()


if __name__ == "__main__":
    sys.exit(main())

