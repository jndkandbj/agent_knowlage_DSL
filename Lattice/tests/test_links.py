"""Offline tests for channel binding and desktop lifecycle."""
import json
import os
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest.mock import patch

from links import Links
from storage import Store, secret


class FakeGateway:
    def __init__(self, port, configs, ask, log):
        self.port, self.configs, self.ask, self.log = port, configs, ask, log
        self._running = False

    @property
    def running(self):
        return self._running

    def start(self):
        self._running = True
        return self.port

    def stop(self):
        self._running = False


class FakeLink:
    instances = []

    def __init__(self):
        self._running = False
        self.__class__.instances.append(self)

    def start(self, credentials, agent_id, allowed, ask, log, *, flow_id=None):
        self.credentials, self.agent_id, self.allowed = credentials, agent_id, allowed
        self.flow_id, self.ask = flow_id, ask
        self._running = True

    @property
    def running(self):
        return self._running

    def stop(self):
        self._running = False


class LinksTest(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.store = Store(Path(self.temp.name) / "data.sqlite3")
        self.store.put("agent", {"id": "a1", "name": "资料助手"})
        self.store.put("agent", {"id": "a2", "name": "验收专员"})
        self.links = Links(self.store, lambda *args: "ok")
        if os.name != "nt":
            # Portable tests don't have Windows DPAPI.
            self.fake_cipher = patch("links.secret", side_effect=lambda v, decrypt=False: v[::-1])
            self.fake_cipher.start()
            self.addCleanup(self.fake_cipher.stop)
        self.addCleanup(self.links.stop)

    def status(self, kind):
        return self.links.call("status", {})["items"][kind]

    def save(self, kind="feishu", **extra):
        data = {"kind": kind, "agent_id": "a1", "allowed": ["user-a"]}
        if kind != "ilink":
            data.update(port=8768, app_id="app", app_secret="fake-secret-17", token="fake-token-31")
        data.update(extra)
        return self.links.call("save", data)

    def test_empty_status_is_redacted_and_agent_must_exist(self):
        state = self.links.call("status", {})
        self.assertEqual(set(state["items"]), {"ilink", "feishu", "wechat"})
        self.assertFalse(state["items"]["feishu"]["saved"])
        with self.assertRaisesRegex(ValueError, "记录不存在"):
            self.links.call("save", {"kind": "feishu", "agent_id": "missing",
                                     "allowed": ["u"], "port": 8766,
                                     "app_id": "app", "app_secret": "secret", "token": "token"})

    def test_save_replaces_credentials_only_when_supplied(self):
        self.save()
        row = self.store.get("channel", "feishu")
        view = self.links.call("status", {})
        self.assertNotIn("app_secret", view["items"]["feishu"])
        for key, value in (("app_secret", "fake-secret-17"), ("token", "fake-token-31")):
            self.assertNotIn(value, str(row))
            self.assertNotIn(value, str(view))
            if os.name == "nt":
                self.assertEqual(secret(row[key], True), value)
        with self.assertRaisesRegex(ValueError, "App Secret"):
            self.save(app_id="different", app_secret="")
        self.links.call("save", {"kind": "feishu", "agent_id": "a1", "allowed": ["user-b"],
                                 "port": 8768, "app_id": "app"})
        changed = self.store.get("channel", "feishu")
        self.assertEqual(changed["app_secret"], row["app_secret"])
        self.assertEqual(changed["token"], row["token"])
        self.assertEqual(changed["allowed"], ["user-b"])

    def test_port_conflict_and_lifecycle(self):
        self.save("feishu", port=8766)
        with self.assertRaisesRegex(ValueError, "端口"):
            self.save("wechat", port=8766)
        self.save("wechat", port=8767, agent_id="a2")
        self.assertEqual(set(self.links.bound_ids()), {"a1", "a2"})
        with patch("links.Gateway", FakeGateway):
            self.links.call("start", {"kind": "feishu"})
            self.links.call("start", {"kind": "wechat"})
            self.assertTrue(self.status("feishu")["running"])
            self.assertFalse(Links(self.store, self.links.ask).call("status", {})["items"]["feishu"]["running"])
            with self.assertRaisesRegex(ValueError, "停止"):
                self.links.call("save", {"kind": "feishu", "agent_id": "a1", "allowed": ["u"],
                                         "port": 8766, "app_id": "app", "app_secret": "x", "token": "x"})
            self.links.call("stop", {"kind": "feishu"})
            self.assertFalse(self.status("feishu")["running"])
            self.assertTrue(self.status("wechat")["running"])
            self.links.stop()
            self.assertFalse(self.status("wechat")["running"])

    def test_clear_removes_record_and_bound_id(self):
        self.save()
        self.assertEqual(self.links.bound_ids(), ["a1"])
        self.links.call("clear", {"kind": "feishu"})
        self.assertFalse(self.status("feishu")["saved"])
        self.assertEqual(self.links.bound_ids(), [])

    @patch('links.Gateway', FakeGateway)
    def test_retired_agent_callbacks_are_rejected_after_restart(self):
        self.save()
        self.links.call('start', dict(kind='feishu'))
        previous = self.links._active['feishu'].ask
        self.assertEqual(previous('a1', 'current', 'sender'), 'ok')
        self.links.call('stop', dict(kind='feishu'))
        with self.assertRaisesRegex(ValueError, '未启动'):
            previous('a1', 'stopped', 'sender')
        self.links.call('start', dict(kind='feishu'))
        with self.assertRaisesRegex(ValueError, '未启动'):
            previous('a1', 'retired', 'sender')
        self.assertEqual(self.links._active['feishu'].ask('a1', 'new', 'sender'), 'ok')

    @patch('links.Gateway', FakeGateway)
    def test_channel_callback_participates_in_data_maintenance(self):
        from data_safety import Gate, MaintenanceBusy
        self.links.gate = Gate()
        calls = []
        self.links.ask = lambda *args: calls.append(self.links.gate.active) or 'ok'
        self.save()
        self.links.call('start', dict(kind='feishu'))
        callback = self.links._active['feishu'].ask
        with self.links.gate.exclusive():
            with self.assertRaises(MaintenanceBusy):
                callback('a1', 'during restore', 'sender')
        self.assertEqual(calls, [])
        self.assertEqual(callback('a1', 'idle', 'sender'), 'ok')
        self.assertEqual(calls, [1])

    def test_flow_binding_requires_one_existing_target_and_confirmed_current_script(self):
        self.save("ilink")
        previous = self.store.get("channel", "ilink")
        flow = self.store.put("flow", dict(id="f1", name="消息处理", script="result = question"))
        cfg = dict(kind="ilink", target_type="flow", flow_id=flow["id"], allowed=[],
                   script=flow["script"], confirmed=True)
        for invalid in (dict(agent_id="a1"), dict(target_type="agent"), dict(target_type="other"),
                        dict(flow_id=""), dict(flow_id="missing"), dict(confirmed=False),
                        dict(confirmed=1), dict(script="result = 'stale'")):
            with self.subTest(invalid=invalid), self.assertRaises(ValueError):
                self.links.call("save", dict(cfg, **invalid))
        for omitted in ("confirmed", "script", "flow_id"):
            with self.subTest(omitted=omitted), self.assertRaises(ValueError):
                self.links.call("save", {key: value for key, value in cfg.items() if key != omitted})
        self.assertEqual(self.store.get("channel", "ilink"), previous)

    @patch("links.WechatLink", FakeLink)
    def test_legacy_ilink_authorization_survives_agent_to_flow_and_back(self):
        from links import secret as encrypt

        auth = dict(bot_token="dummy-token", ilink_bot_id="test-bot", ilink_user_id="test-user")
        self.store.put("channel", dict(id="ilink", agent_id="a1", allowed=[],
                                       **{key: encrypt(value) for key, value in auth.items()}))
        flow = self.store.put("flow", dict(id="f1", name="消息处理", script="result = question"))
        self.links.run_flow = lambda item, text, kind, stop: (item["id"], text, kind)
        channel = {"kind": "ilink"}
        self.assertEqual(self.status("ilink")["target_type"], "agent")
        self.links.call("start", channel)
        self.assertEqual(FakeLink.instances[-1].agent_id, "a1")
        self.links.call("stop", channel)

        self.links.call("save", dict(channel, target_type="flow", flow_id=flow["id"], allowed=[],
                                     confirmed=True, script=flow["script"]))
        view = self.status("ilink")
        self.assertTrue(view["authorized"])
        self.assertEqual((view["target_type"], view["flow_id"], view["agent_id"]), ("flow", "f1", ""))
        self.assertEqual(self.links.bound_ids(), [])
        self.assertEqual(self.links.bound_ids("flow"), ["f1"])
        self.assertNotIn("script_hash", view)
        self.assertNotIn(flow["script"], str(view))
        for value in auth.values():
            self.assertNotIn(value, str(view))
        self.links.call("start", channel)
        link = FakeLink.instances[-1]
        self.assertEqual((link.credentials, link.agent_id, link.flow_id, link.allowed), (auth, "", "f1", []))
        self.assertEqual(link.ask("f1", "消息", "ilink:bot:me"), ("f1", "消息", "ilink"))
        self.links.call("stop", channel)

        self.save("ilink", target_type="agent", agent_id="a2")
        self.assertEqual(self.links.bound_ids(), ["a2"])
        self.assertEqual(self.links.bound_ids("flow"), [])
        self.assertFalse(self.status("ilink")["needs_review"])
        self.assertNotIn("script_hash", self.store.get("channel", "ilink"))
        self.links.call("start", channel)
        agent = FakeLink.instances[-1]
        self.assertEqual((agent.credentials, agent.agent_id, agent.flow_id), (auth, "a2", None))
        self.assertEqual(agent.ask("a2", "消息", "ilink:bot:me"), "ok")
        with self.assertRaises(ValueError):
            link.ask("f1", "旧渠道消息", "ilink:bot:me")

    @patch("links.Gateway", FakeGateway)
    @patch.dict(os.environ, LATTICE_EMBED_BASE_URL="", LATTICE_EMBED_MODEL="", LATTICE_EMBED_API_KEY="")
    def test_flow_script_edit_revokes_all_channel_bindings_until_reconfirmed(self):
        from desk import Desk

        app = Desk(Path(self.temp.name) / "application", sample=False)
        self.addCleanup(app.close)
        flow = app.call("save_flow", dict(name="交付复核", script="result = question", question="默认输入"))
        ident = flow["id"]
        cfg = dict(target_type="flow", flow_id=ident, allowed=["demo-user"], action="save",
                   confirmed=True, script=flow["script"], token="demo-token")
        fs = dict(cfg, kind="feishu", app_id="cli_demo", app_secret="demo-secret")
        wx = dict(cfg, kind="wechat")
        app.call("channels", fs)
        app.call("channels", wx)
        with self.assertRaisesRegex(ValueError, "绑定"):
            app.call("remove", dict(kind="flow", id=ident))
        app.call("save_flow", dict(id=ident, name="新版复核", question="编辑器输入",
                                  script=flow["script"], tags=["验收"], favorite=True))
        app.call("organize_flows", dict(ids=[ident], folder="交付", archived=True))
        for kind in ("feishu", "wechat"):
            view = app.call("channels", dict(action="start", kind=kind))["items"][kind]
            self.assertFalse(view["needs_review"])
            self.assertTrue(view["running"])
        app.call("save_flow", dict(id=ident, description="仅修改说明"))
        self.assertTrue(app.call("channels", {"action": "status"})["items"]["feishu"]["running"])

        for script in ("result = question.upper()", flow["script"]):
            app.call("save_flow", dict(id=ident, script=script))
            items = app.call("channels", {"action": "status"})["items"]
            for kind in ("feishu", "wechat"):
                self.assertFalse(items[kind]["running"])
                self.assertTrue(items[kind]["needs_review"])
                with self.assertRaisesRegex(ValueError, "脚本"):
                    app.call("channels", dict(action="start", kind=kind))
        with self.assertRaisesRegex(ValueError, "绑定"):
            app.call("remove", dict(kind="flow", id=ident))
        app.call("channels", dict(fs, token="", app_secret=""))
        items = app.call("channels", dict(action="start", kind="feishu"))["items"]
        self.assertTrue(items["feishu"]["running"])
        self.assertFalse(items["feishu"]["needs_review"])
        self.assertTrue(items["wechat"]["needs_review"])
        for kind in ("feishu", "wechat"):
            app.call("channels", dict(action="clear", kind=kind))
        app.call("remove", dict(kind="flow", id=ident))
        self.assertFalse(app.call("state", {})["flows"])

    @patch.dict(os.environ, LATTICE_EMBED_BASE_URL="", LATTICE_EMBED_MODEL="", LATTICE_EMBED_API_KEY="")
    def test_feishu_via_desktop_to_bound_knowledge(self):
        from desk import Desk

        app = Desk(Path(self.temp.name) / "application")
        self.addCleanup(app.close)
        state = app.call("state", {})
        agent = next(a for a in state["agents"] if a["name"] == "资料助手")
        cfg = dict(kind="feishu", agent_id=agent["id"], allowed=["ou_demo"], port=8766,
                   app_id="cli_demo", token="mock-token", app_secret="mock-secret")
        app.call("channels", dict(cfg, action="save"))
        # Bind an ephemeral port in tests to avoid relying on free local port 8766.
        gateway = app.links._gateway(app.db.get("channel", "feishu"))
        gateway.port = 0
        self.addCleanup(gateway.stop)
        sent, ready = [], threading.Event()

        def platform(url, body, headers=None):
            if url.endswith("/internal"):
                return {"tenant_access_token": "mock-access", "expire": 7200}
            sent.append(json.loads(body["content"])["text"])
            ready.set()
            return {"code": 0}

        event = {"schema": "2.0", "header": {
            "token": cfg["token"], "app_id": cfg["app_id"], "event_id": "e1",
            "create_time": str(int(time.time() * 1000)), "event_type": "im.message.receive_v1"},
            "event": {"message": {"message_id": "om_01", "message_type": "text", "chat_type": "p2p",
                                  "content": json.dumps({"text": "星桥项目计划何时内测？"})},
                      "sender": {"sender_type": "user", "sender_id": {"open_id": "ou_demo"}}}}
        from http.client import HTTPConnection
        with patch("channels._json", side_effect=platform):
            client = HTTPConnection("127.0.0.1", gateway.start(), timeout=5)
            try:
                client.request("POST", "/channels/feishu", json.dumps(event).encode())
                self.assertEqual(client.getresponse().status, 200)
                self.assertTrue(ready.wait(5))
            finally:
                client.close()
        self.assertIn("6 月 18 日", sent[0])
        self.assertEqual(app.call("state", {})["threads"], [])
        thread = app.db.all("thread")[0]
        self.assertTrue(thread["external"])
        self.assertEqual(thread["agent_id"], agent["id"])
        sources = app.db.messages(thread["id"])[-1]["sources"]
        self.assertEqual({s["kb_id"] for s in sources}, set(agent["kb_ids"]))

    def wait_for_stage(self, expected):
        end = time.monotonic() + 5
        while time.monotonic() < end:
            state = self.links.call("status", {})
            if state["stage"] == expected:
                return state
            time.sleep(.01)
        self.fail("未等到扫码状态 " + expected)

    def test_ilink_requires_authorization_and_keeps_binding(self):
        self.save("ilink", allowed=[])
        with self.assertRaisesRegex(ValueError, "扫码"):
            self.links.call("start", {"kind": "ilink"})
        auth = {"bot_token": "dummy-token", "ilink_bot_id": "test-bot", "ilink_user_id": "test-user"}
        qr = {"qrcode": "dummy-id", "qrcode_img_content": "local-demo"}
        with patch("channels._json", side_effect=[qr, dict(auth, status="confirmed")]):
            self.links.call("scan", {"kind": "ilink"})
            view = self.wait_for_stage("")
        self.assertTrue(view["items"]["ilink"]["authorized"])
        self.assertFalse(view["items"]["ilink"]["running"])
        self.assertFalse(view["svg"])
        for value in auth.values():
            self.assertNotIn(value, str(view))
            self.assertNotIn(value, str(self.store.get("channel", "ilink")))
        self.save("ilink", agent_id="a2")
        with patch("links.WechatLink", FakeLink):
            self.links.call("start", {"kind": "ilink"})
            self.assertTrue(self.status("ilink")["running"])
            self.assertEqual(FakeLink.instances[-1].credentials, auth)
            self.assertEqual(FakeLink.instances[-1].agent_id, "a2")
            self.assertEqual(FakeLink.instances[-1].allowed, ["user-a"])
            self.links.call("stop", {"kind": "ilink"})

    def test_ilink_cancel_and_error_redact_qr(self):
        self.save("ilink", allowed=[])
        with patch("channels._json", side_effect=RuntimeError("hidden-marker")):
            self.links.call("scan", {"kind": "ilink"})
            view = self.wait_for_stage("failed")
        self.assertNotIn("hidden-marker", str(view))
        self.assertFalse(view["svg"])
        waiting, release, done = threading.Event(), threading.Event(), threading.Event()

        def pending(url, **kwargs):
            if "get_bot_qrcode?" in url:
                return {"qrcode": "pending-id", "qrcode_img_content": "pending-content"}
            waiting.set()
            release.wait(5)
            done.set()
            return dict(status="confirmed", bot_token="dummy", ilink_bot_id="bot", ilink_user_id="u")

        with patch("channels._json", side_effect=pending):
            self.links.call("scan", {"kind": "ilink"})
            self.assertTrue(waiting.wait(4))
            self.assertIn("<svg", self.wait_for_stage("wait")["svg"])
            with self.assertRaisesRegex(ValueError, "扫码"):
                self.save("ilink")
            self.assertFalse(self.links.call("cancel", {"kind": "ilink"})["svg"])
            release.set()
            self.assertTrue(done.wait(2))
        self.assertFalse(self.status("ilink")["authorized"])


if __name__ == "__main__":
    unittest.main()
