"""Opt-in text connectors. The host routes messages to a bound Agent or workflow."""

import base64
from collections import deque
import hashlib
import hmac
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import re
import secrets
import threading
import time
from urllib import error, parse, request
import xml.etree.ElementTree as ET

from channel_qr import qr_svg

__all__ = ["Gateway", "WechatLink", "qr_svg"]

_FEISHU = "https://open.feishu.cn/open-apis/"
_WECHAT = "https://api.weixin.qq.com/cgi-bin/"
_ILINK = "https://ilinkai.weixin.qq.com/ilink/bot/"
_WECHAT_WAIT = 3.2
_MAX_BODY = 128 * 1024
_MAX_TEXT = 8000
_BUSY = "当前提问较多，请稍后再试。"
_FAILED = "本次回答生成失败，请稍后重试或请管理员检查模型和知识库配置。"


class _NoRedirect(request.HTTPRedirectHandler):
    def redirect_request(self, *args):
        return None


def _json(url, body=None, headers=None, timeout=12):
    """Only called with fixed service hosts. Do not surface raw URLs or bodies."""
    data = None if body is None else json.dumps(body, ensure_ascii=False).encode()
    req = request.Request(url, data=data, headers={"Content-Type": "application/json", **(headers or {})})
    try:
        with request.build_opener(_NoRedirect).open(req, timeout=timeout) as response:
            raw = response.read(1024 * 1024 + 1)
            if len(raw) > 1024 * 1024:
                raise ValueError
            payload = json.loads(raw) if raw else {}
            if not isinstance(payload, dict):
                raise ValueError
            return payload
    except error.HTTPError as exc:
        exc.close()
        raise RuntimeError(f"渠道服务返回 HTTP {exc.code}。") from None
    except TimeoutError:
        raise TimeoutError("渠道服务响应超时。") from None
    except (OSError, ValueError, RecursionError):
        raise RuntimeError("无法连接渠道服务，或响应格式异常。") from None


def _valid_text(value, limit=256):
    return isinstance(value, str) and 0 < len(value) <= limit and value.isprintable() and not value.isspace()


def _required(data, *keys):
    for key in keys:
        if not _valid_text(data.get(key), 4096):
            raise ValueError(f"请检查渠道字段 {key}。")


def _target(agent_id, flow_id):
    """Validate the binding once, before the connector accepts messages."""
    if agent_id in (None, "") and _valid_text(flow_id, 4096):
        return "flow", flow_id
    if flow_id in (None, "") and _valid_text(agent_id, 4096):
        return "agent", agent_id
    raise ValueError("渠道必须绑定一个 Agent 或工作流。")


def _allowed(ids):
    if not isinstance(ids, list) or not ids or any(
        not _valid_text(i) or "*" in i or i.strip() != i for i in ids
    ):
        raise ValueError("请填写允许提问的用户 ID 列表，不能使用通配符。")
    return frozenset(ids)


def _fresh(stamp):
    value = str(stamp)
    if not value.isascii() or not value.isdigit() or len(value) not in (10, 13):
        return False
    return abs(time.time() - int(value[:10])) <= 300


def _clip(text, count=2000):
    text = re.sub(r"[\x00-\x08\x0b\x0c\x0e-\x1f\ud800-\udfff\ufffe\uffff]", "", text)
    data = text.encode()
    if len(data) <= count:
        return text
    note = "\n…（内容过长，请分段提问）"
    return data[:count - len(note.encode())].decode(errors="ignore") + note


class _Inbox:
    """Per-sender FIFO queues. Bound active senders, retained IDs and total jobs."""

    def __init__(self, ask, log):
        self.ask, self.log = ask, log
        self.closed = threading.Event()
        self.lock = threading.Lock()
        self.queues = {}
        self.seen = {}

    def close(self):
        self.closed.set()
        with self.lock:
            self.queues.clear()

    def submit(self, sender, ids, job):
        with self.lock:
            if self.closed.is_set():
                return "busy"
            now = time.monotonic()
            while self.seen and next(iter(self.seen.values())) < now:
                self.seen.pop(next(iter(self.seen)))
            if any(key in self.seen for key in ids):
                return "duplicate"
            if (len(self.seen) >= 8192 or sum(map(len, self.queues.values())) >= 24
                    or (len(self.queues) >= 8 and sender not in self.queues)):
                return "busy"
            self.seen.update((key, now + 610) for key in ids)
            first = sender not in self.queues
            self.queues.setdefault(sender, deque()).append(job)
            if first:
                threading.Thread(target=self._work, args=(sender,), daemon=True).start()
            return "ok"

    def _work(self, sender):
        while True:
            with self.lock:
                if self.closed.is_set() or not self.queues.get(sender):
                    self.queues.pop(sender, None)
                    return
                job = self.queues[sender].popleft()
            try:
                job()
            except Exception:
                self.log(sender.partition(":")[0], "渠道回复失败，请检查网络、应用授权和消息权限。")

    def answer(self, kind, target, text, sender):
        if self.closed.is_set():
            return ""
        if len(text) > _MAX_TEXT:
            return f"消息过长，请将每次提问限制在 {_MAX_TEXT} 个字符内。"
        target_kind, target_id = target
        try:
            result = self.ask(target_id, text, sender)
            if isinstance(result, str) and result.strip():
                return result.strip()
            if target_kind == "flow" and isinstance(result, str):
                self.log(kind, "工作流未返回文字结果。")
                return "工作流已结束，未返回文字结果。"
        except Exception:
            pass
        if target_kind == "flow":
            self.log(kind, "工作流运行失败，请检查渠道绑定和工作流运行记录。")
            return "工作流运行失败，请稍后重试或联系管理员。"
        self.log(kind, "Agent 未能回答，请检查绑定、模型和知识库配置。")
        return _FAILED


class _Callbacks:
    """One running gateway instance. Workers never inherit a restarted gateway."""

    def __init__(self, configs, ask, log):
        self.configs, self.log = configs, log
        self.inbox = _Inbox(ask, log)
        self.lock = threading.Lock()
        self.tokens = {}
        self.replies = {}
        self.reply_lock = threading.Lock()

    def handle(self, method, path, body):
        url = parse.urlsplit(path)
        cfg = self.configs.get(url.path)
        if not cfg or url.netloc or url.scheme:
            return 404, ""
        try:
            if cfg["kind"] == "feishu":
                if method != "POST":
                    return 405, ""
                return self._feishu(cfg, json.loads(body.decode()))
            params = parse.parse_qs(url.query, max_num_fields=20)
            if any(len(v) != 1 for v in params.values()):
                return 400, ""
            return self._wechat(cfg, method, {k: v[0] for k, v in params.items()}, body)
        except (ET.ParseError, ValueError, AttributeError, TypeError, KeyError, RecursionError):
            return 400, ""

    def _access(self, cfg):
        kind = cfg["kind"]
        with self.lock:
            value, expires = self.tokens.get(kind, ("", 0))
            if time.monotonic() < expires:
                return value
            if kind == "feishu":
                response = _json(_FEISHU + "auth/v3/tenant_access_token/internal",
                                 {"app_id": cfg["app_id"], "app_secret": cfg["app_secret"]})
                value = response.get("tenant_access_token")
                lifetime = response.get("expire")
            else:
                response = _json(_WECHAT + "stable_token", {"grant_type": "client_credential",
                                  "appid": cfg["app_id"], "secret": cfg["app_secret"]})
                value = response.get("access_token")
                lifetime = response.get("expires_in")
            if not _valid_text(value, 4096):
                raise RuntimeError("应用授权失败。")
            self.tokens[kind] = value, time.monotonic() + max(0, int(lifetime or 0) - 150)
            return value

    def _feishu(self, cfg, payload):
        if "encrypt" in payload:
            return 415, ""
        verify = payload.get("type") == "url_verification"
        header = payload if verify else payload["header"]
        token = header.get("token")
        if not isinstance(token, str) or not hmac.compare_digest(token.encode(), cfg["token"].encode()):
            return 403, ""
        if verify:
            challenge = payload["challenge"]
            return (200, {"challenge": challenge}) if _valid_text(challenge, 1024) else (400, "")
        if header.get("app_id") != cfg["app_id"] or not _fresh(header.get("create_time")):
            return 403, ""
        if header.get("event_type") != "im.message.receive_v1":
            return 200, {}
        event = payload["event"]
        msg, author = event["message"], event["sender"]
        if (msg.get("message_type") != "text" or msg.get("chat_type") != "p2p"
                or author.get("sender_type") != "user"):
            return 200, {}
        uid = author["sender_id"]["open_id"]
        if uid not in cfg["allowed"]:
            return 200, {}
        message_id, event_id = msg["message_id"], header["event_id"]
        if not re.fullmatch(r"[a-zA-Z0-9_-]{1,256}", message_id) or not _valid_text(event_id):
            return 400, ""
        text = json.loads(msg["content"])["text"].strip()
        if not text:
            return 200, {}
        sender = f"feishu:{cfg['app_id']}:{uid}"

        def reply():
            answer = self.inbox.answer("feishu", cfg["target"], text, sender)
            if self.inbox.closed.is_set():
                return
            access = self._access(cfg)
            if self.inbox.closed.is_set():
                return
            result = _json(_FEISHU + f"im/v1/messages/{message_id}/reply", {
                "msg_type": "text",
                "content": json.dumps({"text": _clip(answer, 12000)}, ensure_ascii=False)
            }, {"Authorization": "Bearer " + access})
            if result.get("code") != 0:
                raise RuntimeError("飞书消息接口未确认发送。")
            self.log("feishu", "已通过飞书回复。")

        result = self.inbox.submit(sender, [("fs-event", event_id), ("fs-msg", message_id)], reply)
        return (503, {}) if result == "busy" else (200, {})

    def _wechat(self, cfg, method, params, body):
        stamp, nonce = params.get("timestamp", ""), params.get("nonce", "")
        if len(stamp) != 10 or not _fresh(stamp) or not _valid_text(nonce):
            return 403, ""
        signature = hashlib.sha1("".join(sorted((cfg["token"], stamp, nonce))).encode()).hexdigest()
        if not hmac.compare_digest(signature.encode(), params.get("signature", "").encode()):
            return 403, ""
        if params.get("encrypt_type") == "aes":
            return 415, ""
        if method == "GET":
            echo = params["echostr"]
            return (200, echo) if _valid_text(echo, 1024) else (400, "")
        raw = body.decode("utf-8-sig")
        # Allow literal markup in user questions while rejecting DTDs.
        if "<!" in re.sub(r"<!\[CDATA\[.*?\]\]>", "", raw, flags=re.S):
            return 400, ""
        root = ET.fromstring(raw)
        if root.tag != "xml" or len({e.tag for e in root}) != len(root):
            return 400, ""
        if root.find("Encrypt") is not None:
            return 415, ""
        user = root.findtext("FromUserName")
        if user not in cfg["allowed"] or root.findtext("MsgType") != "text":
            return 200, "success"
        account, mid = root.findtext("ToUserName"), root.findtext("MsgId")
        if not _valid_text(account) or not _valid_text(mid) or not _fresh(root.findtext("CreateTime")):
            return 400, ""
        text = root.findtext("Content", "").strip()
        if not text:
            return 200, "success"
        sender = f"wechat:{account}:{user}"
        # Settle inline vs. delayed delivery exactly once, even on timeout races.
        ready, decided = threading.Event(), threading.Event()
        response = {}

        def resolve():
            if text == "查看回复":
                with self.reply_lock:
                    cached, expires = self.replies.get(sender, ("", 0))
                response["text"] = cached if expires > time.monotonic() else "暂时没有可查看的延迟回答。"
            else:
                response["text"] = self.inbox.answer("wechat", cfg["target"], text, sender)
            ready.set()
            decided.wait(5)
            if not response.get("late") or self.inbox.closed.is_set():
                return
            content = _clip(response["text"])
            with self.reply_lock:
                self.replies[sender] = content, time.monotonic() + 600
            if not cfg.get("app_id"):
                self.log("wechat", "较慢的回答已就绪，可发送“查看回复”取回。")
                return
            token = self._access(cfg)
            if self.inbox.closed.is_set():
                return
            result = _json(_WECHAT + "message/custom/send?" + parse.urlencode({"access_token": token}),
                           {"touser": user, "msgtype": "text", "text": {"content": content}})
            if result.get("errcode") != 0:
                raise RuntimeError("微信客服接口未确认发送。")
            self.log("wechat", "已通过微信客服接口回复。")

        status = self.inbox.submit(sender, [("wx-msg", mid), ("wx-sig", signature)], resolve)
        if status == "duplicate":
            return 200, "success"
        if status == "busy":
            answer = _BUSY
        elif ready.wait(_WECHAT_WAIT):
            answer = response["text"]
            decided.set()
        else:
            response["late"] = True
            decided.set()
            answer = "正在处理，请稍后发送“查看回复”取回最近一次延迟回答。"
        if self.inbox.closed.is_set():
            return 200, "success"
        xml = ET.Element("xml")
        for field, value in (("ToUserName", user), ("FromUserName", account),
                             ("CreateTime", str(int(time.time()))), ("MsgType", "text"),
                             ("Content", _clip(answer))):
            ET.SubElement(xml, field).text = value
        return 200, ET.tostring(xml, encoding="utf-8")


class _Server(ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = False

    def __init__(self, port, callbacks):
        self.slots = threading.BoundedSemaphore(24)
        self.callbacks = callbacks
        super().__init__(("127.0.0.1", port), _Handler)

    def process_request(self, sock, address):
        if not self.slots.acquire(False):
            self.shutdown_request(sock)
            return
        super().process_request(sock, address)

    def process_request_thread(self, sock, address):
        try:
            sock.settimeout(6)
            super().process_request_thread(sock, address)
        finally:
            self.slots.release()

    def handle_error(self, request_socket, address):
        self.callbacks.log("gateway", "渠道回调处理失败，连接已关闭。")


class _Handler(BaseHTTPRequestHandler):
    server_version = "Lattice"
    sys_version = ""

    def log_message(self, *args):
        pass  # query strings may contain callback signatures

    def _handle(self):
        body = b""
        if self.headers.get("Transfer-Encoding") or len(self.headers.get_all("Content-Length", [])) > 1:
            return self._send(400, "")
        if self.command == "POST":
            length = self.headers.get("Content-Length", "")
            if not re.fullmatch("[0-9]{1,9}", length):
                return self._send(411, "")
            if int(length) > _MAX_BODY:
                # Windows may reset a socket closed with unread request data.
                # Send 413 immediately, then discard at most 1 MiB for 0.5 s.
                self._send(413, "")
                remaining = min(int(length), 1 << 20)
                deadline = time.monotonic() + .5
                try:
                    while remaining and (wait := deadline - time.monotonic()) > 0:
                        self.connection.settimeout(wait)
                        chunk = self.rfile.read1(min(remaining, 16 * 1024))
                        if not chunk:
                            break
                        remaining -= len(chunk)
                except OSError:
                    pass
                return
            body = self.rfile.read(int(length))
            if len(body) != int(length):
                return self._send(400, "")
        try:
            result = self.server.callbacks.handle(self.command, self.path, body)
        except ValueError:
            return self._send(400, "")
        self._send(*result)

    do_GET = do_POST = _handle

    def _send(self, code, value):
        if isinstance(value, dict):
            data, typ = json.dumps(value).encode(), "application/json"
        elif isinstance(value, bytes):
            data, typ = value, "application/xml"
        else:
            data, typ = value.encode(), "text/plain"
        self.send_response(code)
        self.send_header("Content-Type", typ + "; charset=utf-8")
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.end_headers()
        self.wfile.write(data)


class Gateway:
    """Loopback HTTP callbacks for Feishu and WeChat public accounts only."""

    def __init__(self, port: int, configs: list[dict], ask, log):
        if type(port) is not int or not 0 <= port <= 65535:
            raise ValueError("请检查回调端口。")
        self.port, self.ask, self.log = port, ask, log
        self._server = None
        self._thread = None
        self._lock = threading.Lock()
        self._routes = {}
        for item in configs:
            cfg = dict(item)
            _required(cfg, "kind", "token")
            cfg["target"] = _target(cfg.get("agent_id"), cfg.get("flow_id"))
            kind = cfg["kind"]
            if kind not in ("feishu", "wechat") or f"/channels/{kind}" in self._routes:
                raise ValueError("回调渠道应为飞书或微信公众号，每种限一条。")
            if kind == "feishu" or cfg.get("app_id") or cfg.get("app_secret"):
                _required(cfg, "app_id", "app_secret")
            cfg["allowed"] = _allowed(cfg.get("allowed"))
            self._routes[f"/channels/{kind}"] = cfg
        if not self._routes:
            raise ValueError("请至少选择一个渠道。")

    @property
    def running(self):
        return self._server is not None

    def start(self):
        with self._lock:
            if not self._server:
                callbacks = _Callbacks(self._routes, self.ask, self.log)
                server = _Server(self.port, callbacks)
                thread = threading.Thread(target=server.serve_forever, args=(0.1,),
                                          daemon=True, name="lattice-gateway")
                try:
                    thread.start()
                except BaseException:
                    callbacks.inbox.close()
                    server.server_close()
                    raise
                self._server, self._thread = server, thread
                self.port = server.server_port
        return self.port

    def stop(self):
        with self._lock:
            if self._server:
                self._server.callbacks.inbox.close()
                self._server.shutdown()
                self._thread.join()
                self._server.server_close()
                self._server, self._thread = None, None


def _link_post(token, method, body):
    headers = {
        "AuthorizationType": "ilink_bot_token",
        "Authorization": "Bearer " + token,
        "X-WECHAT-UIN": base64.b64encode(str(secrets.randbits(32)).encode()).decode()
    }
    body["base_info"] = {"channel_version": "lattice-1.0.0"}
    return _json(_ILINK + method, body, headers, timeout=40 if method == "getupdates" else 12)


class WechatLink:
    """Personal WeChat iLink Bot login and long polling with a fixed service host."""

    def __init__(self):
        self._qr = None
        self._lock = threading.Lock()
        self._inbox = None

    def begin(self):
        with self._lock:
            self._qr = None
        data = _json(_ILINK + "get_bot_qrcode?bot_type=3")
        if not _valid_text(data.get("qrcode"), 4096) or not _valid_text(data.get("qrcode_img_content"), 858):
            raise RuntimeError("微信 iLink 未返回有效的登录二维码，请确认账号和网络可用。")
        with self._lock:
            self._qr = data["qrcode"]
        return {"qr": data["qrcode_img_content"]}

    def poll(self):
        with self._lock:
            qr = self._qr
        if qr is None:
            raise ValueError("请先获取登录二维码。")
        url = _ILINK + "get_qrcode_status?" + parse.urlencode({"qrcode": qr})
        try:
            result = _json(url, headers={"iLink-App-ClientVersion": "1"}, timeout=38)
        except TimeoutError:
            result = {"status": "wait"}
        status = result.get("status")
        if status not in ("wait", "scaned", "confirmed", "expired"):
            raise RuntimeError("微信 iLink 返回未知的扫码状态，请重新获取二维码。")
        out = {"status": status}
        with self._lock:
            if qr != self._qr:
                return {"status": "expired"}
            if status in ("confirmed", "expired"):
                self._qr = None
            if status == "confirmed":
                keys = ("bot_token", "ilink_bot_id", "ilink_user_id")
                _required(result, *keys)
                out.update({key: result[key] for key in keys})
        return out

    def start(self, credentials, agent_id, allowed, ask, log, *, flow_id=None):
        cfg = {**credentials, "target": _target(agent_id, flow_id)}
        _required(cfg, "bot_token", "ilink_bot_id", "ilink_user_id")
        cfg["allowed"] = _allowed([cfg["ilink_user_id"]] if allowed == [] else allowed)
        inbox = _Inbox(ask, log)
        with self._lock:
            if self.running:
                raise RuntimeError("微信 iLink 已在运行。")
            self._inbox = inbox
            threading.Thread(target=self._poll_loop, args=(cfg, inbox), daemon=True).start()

    @property
    def running(self):
        return bool(self._inbox and not self._inbox.closed.is_set())

    def stop(self):
        with self._lock:
            self._qr = None
            if self._inbox:
                self._inbox.close()
                self._inbox = None

    @classmethod
    def _poll_loop(cls, cfg, inbox):
        cursor = ""
        delay = 1
        try:
            while not inbox.closed.is_set():
                try:
                    result = _link_post(cfg["bot_token"], "getupdates", {"get_updates_buf": cursor})
                    if inbox.closed.is_set():
                        return
                    if result.get("errcode") == -14 or result.get("ret") == -14:
                        inbox.log("ilink", "登录已过期，请重新扫码。")
                        return
                    if result.get("errcode") or result.get("ret"):
                        raise RuntimeError("接收消息失败。")
                    messages = result.get("msgs") or []
                    for msg in messages:
                        try:
                            cls._receive(cfg, inbox, msg)
                        except (TypeError, KeyError, ValueError, AttributeError):
                            inbox.log("ilink", "已忽略格式异常的消息。")
                    cursor = result.get("get_updates_buf") or cursor
                    delay = 1
                    if not messages:
                        inbox.closed.wait(0.4)
                except TimeoutError:
                    inbox.closed.wait(0.2)
                except Exception:
                    if not inbox.closed.is_set():
                        inbox.log("ilink", f"收取消息失败，{delay} 秒后重试。")
                    inbox.closed.wait(delay)
                    delay = min(delay * 2, 30)
        finally:
            inbox.close()

    @staticmethod
    def _receive(cfg, inbox, msg):
        user, mid = msg.get("from_user_id"), msg.get("message_id")
        if msg.get("message_type") != 1 or user not in cfg["allowed"] or not mid:
            return
        if msg.get("create_time_ms") and not _fresh(msg["create_time_ms"]):
            return
        context = msg.get("context_token")
        if not _valid_text(context, 8192):
            return
        items = [i["text_item"]["text"].strip() for i in msg["item_list"] if i.get("type") == 1]
        text = "\n".join(items).strip()
        if not text:
            return
        sender = f"ilink:{cfg['ilink_bot_id']}:{user}"

        def reply():
            answer = inbox.answer("ilink", cfg["target"], text, sender)
            if inbox.closed.is_set():
                return
            result = _link_post(cfg["bot_token"], "sendmessage", {"msg": {
                "from_user_id": "", "to_user_id": user, "context_token": context,
                "client_id": "lattice_" + secrets.token_hex(12),
                "message_type": 2, "message_state": 2,
                "item_list": [{"type": 1, "text_item": {"text": _clip(answer, 4000)}}]
            }})
            if result.get("errcode") or result.get("ret"):
                raise RuntimeError("iLink 未确认发送。")
            inbox.log("ilink", "已通过微信 iLink 回复。")

        if inbox.submit(sender, [(sender, str(mid))], reply) == "busy":
            inbox.log("ilink", "消息队列已满，本条提问未处理。")
