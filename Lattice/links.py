"""Desktop channel settings and opt-in lifetimes. No login material leaves Python."""

from collections import deque
from contextlib import nullcontext
import hashlib
import threading
import time

from channels import Gateway, WechatLink, qr_svg, _allowed
from storage import secret


_PORTS = {"ilink": None, "feishu": 8766, "wechat": 8767}
_FIELDS = ("bot_token", "ilink_bot_id", "ilink_user_id")
_NAMES = {"ilink": "个人微信", "feishu": "飞书", "wechat": "微信公众号"}


class Links:
    def __init__(self, store, ask, run_flow=None, *, gate=None):
        self.store, self.ask, self.run_flow = store, ask, run_flow
        self.gate = gate
        self._lock = getattr(store, "lock", threading.RLock())
        self._log_lock = threading.Lock()
        self._events = deque(maxlen=100)
        self._active = {}
        self._flow_tasks = {}
        self._scan, self._stage, self._svg = None, "", ""

    def _log(self, kind, message):
        with self._log_lock:
            self._events.appendleft({"kind": kind, "message": message, "at": int(time.time() * 1000)})

    def bound_ids(self, target="agent"):
        key = target + "_id"
        with self._lock:
            return list(dict.fromkeys(r[key] for r in self.store.all("channel") if r.get(key)))

    @staticmethod
    def _digest(flow):
        return hashlib.sha256(flow["script"].encode("utf-8")).hexdigest()

    def _check_target(self, row):
        if row.get("flow_id"):
            flow = self.store.get("flow", row["flow_id"])
            if row.get("script_hash") != self._digest(flow):
                raise ValueError("工作流脚本已变更，请重新核对脚本并保存渠道设置。")
            return flow
        return self.store.get("agent", row["agent_id"])

    def script_changed(self, flow_id):
        """Revoke automatic execution on edit, even if the script is later reverted."""
        with self._lock:
            for row in self.store.all("channel"):
                if row.get("flow_id") == flow_id:
                    self._stop(row["id"])
                    row.pop("script_hash", None)
                    self.store.put("channel", row)
                    self._log(row["id"], "绑定的工作流脚本已修改，请重新核对并保存设置后启动。")

    def _running(self, kind):
        return kind in self._active and self._active[kind].running

    def _state(self):
        rows = {r["id"]: r for r in self.store.all("channel")}
        items = {}
        for kind, port in _PORTS.items():
            row = rows.get(kind, {})
            flow_id = row.get("flow_id", "")
            flow = self.store.get("flow", flow_id, missing=True) if flow_id else {}
            items[kind] = {
                "saved": bool(row), "running": self._running(kind),
                "target_type": "flow" if flow_id else "agent", "flow_id": flow_id,
                "needs_review": bool(flow_id and (not flow or row.get("script_hash") != self._digest(flow))),
                "agent_id": row.get("agent_id", ""), "allowed": row.get("allowed", []),
                "app_id": row.get("app_id", ""), "port": row.get("port", port),
                "has_secret": bool(row.get("app_secret")),
                "has_token": bool(row.get("token")),
                "authorized": bool(row.get("bot_token")),
            }
        with self._log_lock:
            events = list(self._events)
        return {"items": items, "events": events, "stage": self._stage, "svg": self._svg}

    def _save(self, kind, data):
        old = self.store.get("channel", kind, missing=True)
        target = data.get("target_type", "flow" if data.get("flow_id") else "agent")
        if target not in ("agent", "flow"):
            raise ValueError("请选择绑定智能体或工作流。")
        key = target + "_id"
        ident = data.get(key)
        other = data.get("agent_id" if target == "flow" else "flow_id")
        if not isinstance(ident, str) or not ident or other not in (None, ""):
            raise ValueError("请只选择一个智能体或工作流。")
        item = self.store.get(target, ident)
        users = data.get("allowed", [])
        if users != [] or kind != "ilink":
            _allowed(users)
        row = {"id": kind, key: ident, "allowed": list(dict.fromkeys(users))}
        if target == "flow":
            if data.get("confirmed") is not True or data.get("script") != item["script"]:
                raise ValueError("请检查并确认当前工作流脚本允许渠道自动运行。")
            row["script_hash"] = self._digest(item)
        if kind == "ilink":
            row.update({field: old[field] for field in _FIELDS if field in old})
        else:
            port = data.get("port", _PORTS[kind])
            if type(port) is not int or not 1024 <= port <= 65535:
                raise ValueError("本机端口需为 1024 到 65535 的整数。")
            if any(r["id"] != kind and r.get("port") == port for r in self.store.all("channel")):
                raise ValueError("另一渠道已使用此端口，请更换。")
            row["port"] = port
            for field in ("app_id", "app_secret", "token"):
                value = data.get(field, "")
                if not isinstance(value, str) or len(value) > 4096:
                    raise ValueError("应用配置字段格式不正确。")
                value = value.strip()
                if field == "app_id":
                    row[field] = value
                elif kind == "wechat" and field == "app_secret" and not row["app_id"] and not value:
                    row[field] = ""
                elif value:
                    row[field] = secret(value)
                else:
                    row[field] = old.get(field, "")
            if row["app_id"] != old.get("app_id") and row["app_id"] and not data.get("app_secret", "").strip():
                raise ValueError("更换 App ID 后请重新填写 App Secret。")
            self._gateway(row)  # validate the decrypted combination without binding
        self.store.put("channel", row)
        self._log(kind, "已保存设置。")

    def _handler(self, row, tasks):
        if not row.get("flow_id"):
            def ask(ident, text, sender):
                with self.gate.operation() if self.gate else nullcontext():
                    with self._lock:
                        if tasks is not None and (self._flow_tasks.get(row['id']) is not tasks
                                or not self._running(row['id']) or ident != row['agent_id'] or not sender):
                            raise ValueError('智能体渠道未启动或绑定已变更。')
                    return self.ask(ident, text, sender)
            return ask
        kind = row["id"]

        def answer(ident, text, sender):
            with self.gate.operation() if self.gate else nullcontext():
                return dispatch(ident, text, sender)

        def dispatch(ident, text, sender):
            with self._lock:
                # A stopped or replaced inbox must never dispatch work on a new binding.
                if (tasks is None or self._flow_tasks.get(kind) is not tasks or not self._running(kind)
                        or ident != row["flow_id"] or not sender or not self.run_flow):
                    raise ValueError("工作流渠道未启动或绑定已变更。")
                flow = self._check_target(row)
                stop = threading.Event()
                tasks.add(stop)
            try:
                return self.run_flow(flow, text, kind, stop)
            finally:
                with self._lock:
                    tasks.discard(stop)

        return answer

    def _gateway(self, row, tasks=None):
        cfg = {**row, "kind": row["id"], "token": secret(row["token"], True),
               "app_secret": secret(row["app_secret"], True)}
        return Gateway(row["port"], [cfg], self._handler(row, tasks), self._log)

    def _start(self, kind, row):
        self._stop(kind)  # retire a connection that expired without an explicit stop
        tasks = set()
        if kind == "ilink":
            if not all(row.get(key) for key in _FIELDS):
                raise ValueError("请先使用微信扫码授权。")
            connection = WechatLink()
            connection.start({key: secret(row[key], True) for key in _FIELDS},
                             row.get("agent_id", ""), row["allowed"], self._handler(row, tasks), self._log,
                             **({"flow_id": row["flow_id"]} if row.get("flow_id") else {}))
            notice = "已启动长轮询。"
        else:
            connection = self._gateway(row, tasks)
            try:
                connection.start()
            except OSError:
                raise ValueError("无法监听回调端口，请检查端口占用或修改后重试。") from None
            notice = f"正在监听 127.0.0.1:{connection.port}/channels/{kind}。"
        self._active[kind] = connection
        self._flow_tasks[kind] = tasks
        self._log(kind, notice)

    def _stop(self, kind):
        conn = self._active.pop(kind, None)
        for stop in self._flow_tasks.pop(kind, ()):
            stop.set()
        if conn:
            conn.stop()
            self._log(kind, "渠道已停止。")

    def _cancel_scan(self):
        if self._scan:
            self._scan.stop()
        self._scan, self._stage, self._svg = None, "", ""

    def _login(self, link):
        # Poll on a daemon thread. No network call holds the desktop store lock.
        stage = "failed"
        try:
            image = qr_svg(link.begin()["qr"])
            with self._lock:
                if self._scan is not link:
                    return
                self._svg, self._stage = image, "wait"
            deadline = time.monotonic() + 180
            while time.monotonic() < deadline:
                with self._lock:
                    if self._scan is not link:
                        return
                result = link.poll()
                with self._lock:
                    if self._scan is not link:
                        return
                    if result["status"] == "confirmed":
                        row = self.store.get("channel", "ilink")
                        self._check_target(row)
                        row.update({key: secret(result[key]) for key in _FIELDS})
                        self.store.put("channel", row)
                        self._log("ilink", "已授权，凭据由 Windows 加密保存。请手动启动。")
                        stage = ""
                        return
                    if result["status"] == "expired":
                        break
                    self._stage = result["status"]
                time.sleep(0.8)
            stage = "expired"
        except Exception:
            with self._lock:
                if self._scan is link:
                    self._log("ilink", "扫码授权失败，请检查网络和 iLink 账号权限。")
        finally:
            with self._lock:
                if self._scan is link:
                    self._scan, self._stage, self._svg = None, stage, ""

    def stop(self):
        with self._lock:
            self._cancel_scan()
            for kind in list(self._active):
                self._stop(kind)

    def call(self, action, data):
        with self._lock:
            if action == "status":
                return self._state()
            kind = data.get("kind")
            if kind not in _NAMES:
                raise ValueError("请选择有效的渠道。")
            if action == "stop":
                self._stop(kind)
            elif action == "clear":
                self._stop(kind)
                if kind == "ilink":
                    self._cancel_scan()
                self.store.remove("channel", kind)
                self._log(kind, "已清除本机绑定和凭据。")
            elif action == "cancel" and kind == "ilink":
                self._cancel_scan()
            elif self._running(kind):
                raise ValueError("请先停止此渠道再修改。")
            elif action == "save":
                if kind == "ilink" and self._scan:
                    raise ValueError("请先完成或取消扫码。")
                self._save(kind, data)
            else:
                row = self.store.get("channel", kind)
                self._check_target(row)
                if action == "scan" and kind == "ilink":
                    self._cancel_scan()
                    self._scan, self._stage = WechatLink(), "loading"
                    threading.Thread(target=self._login, args=(self._scan,), daemon=True).start()
                elif action == "start":
                    if kind == "ilink" and self._scan:
                        raise ValueError("请先完成或取消扫码。")
                    self._start(kind, row)
                else:
                    raise ValueError("不支持此渠道操作。")
            return self._state()
