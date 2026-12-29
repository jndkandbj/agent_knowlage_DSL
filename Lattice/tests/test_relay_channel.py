"""Relay 渠道离线测试：加密原语、E2E 握手、审批桥。"""
import base64
import json
import os
import tempfile
import threading
import time
import unittest

import relay_channel as rc


class CryptoTest(unittest.TestCase):
    def test_aes_gcm_known_vector(self):
        ct = rc.aes_gcm_encrypt(bytes(32), bytes(12), bytes(16))
        self.assertEqual(
            ct.hex(),
            "cea7403d4d606b6e074ec5d3baf39d18d0d1c8a799996bf0265b98b5d48ab919")
        self.assertEqual(rc.aes_gcm_decrypt(bytes(32), bytes(12), ct), bytes(16))
        with self.assertRaises(ValueError):
            rc.aes_gcm_decrypt(bytes(32), bytes(12), ct[:-1] + b"\x00")

    def test_ecdsa_and_spki(self):
        priv = 987654321
        pub = rc._mul(priv)
        sig = rc.ecdsa_sign(priv, b"jarvis")
        self.assertTrue(rc.ecdsa_verify(pub, b"jarvis", sig))
        self.assertFalse(rc.ecdsa_verify(pub, b"jarvis!", sig))
        self.assertEqual(rc.parse_spki_b64(rc.spki_b64(pub)), pub)

    def test_session_replay_window(self):
        sent = []
        a, b = rc.Session(sent.append), rc.Session(lambda obj: None)
        a.k_out = b.k_in = bytes(range(32))
        a.seal({"type": "sync"})
        self.assertEqual(b.open(sent[0]), {"type": "sync"})
        self.assertIsNone(b.open(sent[0]))  # 重放被拒


class FakeDesk:
    def __init__(self, home):
        self.home = home
        self.db = type("DB", (), {"all": lambda self, kind: [
            {"id": "a1", "name": "资料助手"}]})()

    def chat(self, d, job, sender=""):
        assert sender.startswith("relay:")
        return {"answer": "内测时间见示例手册。"}


class HandshakeTest(unittest.TestCase):
    def test_pairing_rpc_and_approval(self):
        with tempfile.TemporaryDirectory() as home:
            os.environ["LATTICE_RELAY_STATE"] = os.path.join(home, "state.json")
            self.addCleanup(os.environ.pop, "LATTICE_RELAY_STATE", None)
            channel = rc.RelayChannel(FakeDesk(home), lambda ch, task: None,
                                      log=lambda *a: None)
            code = channel.new_pairing_code()
            payload = json.loads(rc._b64u_dec(code.split(".", 1)[1]))
            self.assertEqual(payload["rt"], channel.routing_token)

            # 模拟手机：设备密钥 + 临时 ECDH + 签名 hello
            device_priv = 13579
            eph_priv = 24680
            eph_pub = rc._b64u(rc._point_bytes(rc._mul(eph_priv)))
            nonce = rc._b64u(b"0123456789abcdef")
            transcript = "|".join(
                ["jarvis-hello/v1", "phone-1", eph_pub, nonce]).encode()
            frames = []
            session = rc.Session(frames.append)
            ok = channel._handle_hello(session, {
                "deviceId": "phone-1",
                "devicePub": rc.spki_b64(rc._mul(device_priv)),
                "enroll": payload["enroll"], "ephPub": eph_pub,
                "nonce": nonce,
                "sig": base64.b64encode(
                    rc.ecdsa_sign(device_priv, transcript)).decode()})
            self.assertTrue(ok)
            self.assertEqual(frames[0]["t"], "hello_ack")
            # 手机侧派生密钥并解密 sync_snapshot
            ack = frames[0]
            shared = rc._mul(eph_priv, rc._parse_point(
                rc._b64u_dec(ack["ephPub"])))[0].to_bytes(32, "big")
            salt = (nonce + "|" + ack["nonce"]).encode()
            phone = rc.Session(lambda obj: None)
            phone.k_out = rc.hkdf(shared, salt, b"jarvis-session/v1 phone->pc")
            phone.k_in = rc.hkdf(shared, salt, b"jarvis-session/v1 pc->phone")
            channel._handle_rpc(session, {"type": "sync"})
            snapshot = phone.open(frames[-1])
            self.assertEqual(snapshot["type"], "sync_snapshot")

            # 审批桥：请求推到手机，批准后返回 True
            task = {"id": "task-x", "title": "t", "status": "running", "log": []}
            result = {}
            thread = threading.Thread(target=lambda: result.update(
                ok=channel.request_approval(task, "shell", "删除临时文件")))
            thread.start()
            deadline = time.time() + 5
            approval = None
            while time.time() < deadline:
                for frame in frames:
                    if frame.get("t") == "enc":
                        try:
                            msg = phone.open(frame)
                        except Exception:
                            continue
                        if msg and msg.get("type") == "approval_request":
                            approval = msg
                if approval:
                    break
                time.sleep(0.05)
            self.assertIsNotNone(approval)
            channel._handle_rpc(session, {
                "type": "approval_decision", "id": approval["id"],
                "decision": "approved"})
            thread.join(5)
            self.assertTrue(result["ok"])


if __name__ == "__main__":
    unittest.main()


class StateSyncTest(unittest.TestCase):
    def test_snapshot_sanitized_and_ops(self):
        import types
        with tempfile.TemporaryDirectory() as home:
            os.environ["LATTICE_RELAY_STATE"] = os.path.join(home, "state.json")
            self.addCleanup(os.environ.pop, "LATTICE_RELAY_STATE", None)
            desk = FakeDesk(home)
            records = {
                "agent": [{"id": "a1", "name": "资料助手", "model_id": "local",
                           "kb_ids": ["k1"], "modes": ["rag"], "tools": [],
                           "prompt": "secret-prompt", "mcp": [{"token": "x"}]}],
                "thread": [{"id": "t1", "title": "会话", "agent_id": "a1",
                            "agent_name": "资料助手", "project": "/home/secret"}],
                "mcp": [{"id": "m1", "name": "svc", "transport": "stdio",
                         "enabled": True, "token": "tok", "cwd": "/secret"}],
                "skill": [],
            }
            desk.db = types.SimpleNamespace(
                all=lambda kind: records.get(kind, []),
                flows=lambda: [{"id": "f1", "name": "流", "script": "secret-script",
                                "run_count": 1, "last_run": None}],
                messages=lambda tid, limit=200: [
                    {"role": "user", "text": "hi", "at": 1}],
                runs=lambda fid: [{"id": "r1", "status": "done"}],
                get=lambda kind, ident: {"id": ident, "status": "done",
                                         "result": "ok", "script": "x",
                                         "events": [["log", "done"]]})
            desk.kb = types.SimpleNamespace(
                list_bases=lambda: [{"id": "k1", "name": "库", "modes": ["rag"],
                                     "documents": 1}],
                documents=lambda kb: [{"id": "d1", "title": "doc", "text": "full"}])
            desk.catalog = types.SimpleNamespace(state=lambda: {
                "models": [{"id": "local", "name": "本地", "provider": "local",
                            "model": "m", "type": "chat", "has_key": False,
                            "url": "http://internal", "key": "k"}],
                "embeddings": False, "embedding": {}, "reranker": ""})
            desk.links = types.SimpleNamespace(_state=lambda: {
                "items": {"feishu": {"saved": True, "running": True,
                                     "app_id": "aid", "allowed": ["u1"],
                                     "has_secret": True}},
                "events": [{"kind": "feishu", "message": "ok", "at": 1}],
                "svg": "<svg/>"})
            desk.jobs = {}
            desk.active_threads = set()
            desk.running_flows = {}
            channel = rc.RelayChannel(desk, lambda ch, task: None,
                                      log=lambda *a: None)
            snap = channel._snapshot()
            blob = json.dumps(snap, ensure_ascii=False)
            for leaked in ("secret-prompt", "secret-script", "/home/secret",
                           "http://internal", "aid", "<svg"):
                self.assertNotIn(leaked, blob)
            self.assertEqual(snap["agents"][0]["name"], "资料助手")
            self.assertTrue(snap["channels"]["feishu"]["running"])
            self.assertTrue(snap["mcp"][0]["has_token"])
            # select_agent + get_thread + stop_task
            sent = []
            session = rc.Session(sent.append)
            session.k_out = bytes(32)
            session.ready = True
            channel.sessions.add(session)
            channel._handle_rpc(session, {"type": "select_agent", "agentId": "a1"})
            self.assertEqual(channel.selected_agent_id, "a1")
            channel._handle_rpc(session, {"type": "get_thread", "threadId": "t1"})
            channel._handle_rpc(session, {"type": "get_kb_docs", "kbId": "k1"})
            channel._handle_rpc(session, {"type": "get_flow_runs", "flowId": "f1"})
            cancelled = []
            job = types.SimpleNamespace(cancel=lambda: cancelled.append(1))
            channel.tasks["task-1"] = {"id": "task-1", "title": "t",
                                       "status": "running", "log": [], "job": job}
            channel._handle_rpc(session, {"type": "stop_task", "taskId": "task-1"})
            self.assertEqual(cancelled, [1])


class StreamingTest(unittest.TestCase):
    def test_delta_tool_sources_push(self):
        with tempfile.TemporaryDirectory() as home:
            os.environ["LATTICE_RELAY_STATE"] = os.path.join(home, "state.json")
            self.addCleanup(os.environ.pop, "LATTICE_RELAY_STATE", None)
            channel = rc.RelayChannel(FakeDesk(home), lambda ch, task: None,
                                      log=lambda *a: None)
            sent = []
            session = rc.Session(sent.append)
            session.k_out = bytes(32)
            session.ready = True
            channel.sessions.add(session)
            phone = rc.Session(lambda obj: None)
            phone.k_in = bytes(32)
            task = {"id": "task-s", "title": "t", "status": "running",
                    "log": [], "agent_name": "资料助手", "started": 1}
            channel.on_job_event(task, "tool",
                                 {"name": "search", "status": "running",
                                  "summary": "正在检索"})
            channel.on_job_event(task, "delta", "内测")
            channel.on_job_event(task, "delta", "时间")
            channel._flush_delta(task)
            channel.on_job_event(task, "sources", [{"title": "示例手册"}])
            msgs = [phone.open(f) for f in sent if f.get("t") == "enc"]
            types = [m["type"] for m in msgs if m]
            self.assertIn("tool_event", types)
            self.assertIn("task_update", types)
            delta = [m for m in msgs if m and m["type"] == "assistant_delta"]
            self.assertEqual(delta[-1]["partial"], "内测时间")
            src = [m for m in msgs if m and m["type"] == "sources"]
            self.assertEqual(src[-1]["titles"], ["示例手册"])


class RemoteControlPageTest(unittest.TestCase):
    def _channel(self, home):
        os.environ["LATTICE_RELAY_STATE"] = os.path.join(home, "state.json")
        self.addCleanup(os.environ.pop, "LATTICE_RELAY_STATE", None)
        return rc.RelayChannel(FakeDesk(home), lambda ch, task: None,
                               log=lambda *a: None)

    def test_status_refresh_and_revoke(self):
        with tempfile.TemporaryDirectory() as home:
            os.environ.pop("LATTICE_RELAY_AGENT", None)
            channel = self._channel(home)
            st = channel.status()
            self.assertEqual(st["agent"], "演示助手")  # 默认绑在线模型演示助手
            self.assertTrue(st["enabled"])
            self.assertFalse(st["connected"])
            self.assertIsNone(st["pairing"])  # 未连接不发码
            self.assertEqual(st["devices"], [])
            self.assertNotIn("agentPriv", json.dumps(st))

            channel.connected = True
            st = channel.status()
            self.assertTrue(st["pairing"]["code"].startswith("JARVIS1."))
            self.assertGreater(st["pairing"]["expires_at"], time.time() * 1000)
            old = st["pairing"]["code"]
            refreshed = channel.refresh_pairing_code()
            self.assertNotEqual(refreshed["code"], old)

            channel.state["devices"]["phone-9"] = {
                "pub": "x", "name": "测试手机", "pairedAt": 123}
            channel._save_state()
            st = channel.status()
            self.assertEqual(st["devices"][0]["name"], "测试手机")
            self.assertFalse(st["devices"][0]["online"])
            self.assertTrue(channel.revoke_device("phone-9"))
            self.assertFalse(channel.revoke_device("phone-9"))
            self.assertEqual(channel.status()["devices"], [])


class FullMobileRpcTest(unittest.TestCase):
    def test_case_replay_model_kb_flow_rpcs(self):
        import types
        with tempfile.TemporaryDirectory() as home:
            os.environ["LATTICE_RELAY_STATE"] = os.path.join(home, "state.json")
            self.addCleanup(os.environ.pop, "LATTICE_RELAY_STATE", None)
            desk = FakeDesk(home)
            calls = []
            desk.case_status = lambda: {"seeded": True, "cases": []}
            desk.case_run = lambda d: {"status": "archived"}
            desk.replay_list = lambda d: {"items": [], "total": 0}
            desk.catalog = types.SimpleNamespace(
                search=lambda ids, q, modes, limit: [
                    {"title": "手册", "text": "6月18日", "secret": "x"}],
                set_default=lambda d: calls.append(("default", d)) or True,
                test=lambda d: "ok")
            desk.db = types.SimpleNamespace(
                all=lambda kind: [{"id": "a1", "name": "资料助手"}],
                get=lambda kind, ident: {"id": ident, "script": "result=1",
                                         "question": "q"})
            desk.start = lambda fn, kind="": calls.append(("start", kind)) or {"id": "j1"}
            desk.run_flow = lambda d, job, channel="": {}
            desk.jobs = {}; desk.active_threads = set(); desk.running_flows = {}
            channel = rc.RelayChannel(desk, lambda ch, task: None, log=lambda *a: None)
            sent = []
            session = rc.Session(sent.append)
            session.k_out = session.k_in = bytes(32)
            session.ready = True
            channel.sessions.add(session)
            for msg in ({"type": "kb_search", "kbIds": ["k1"], "query": "内测"},
                        {"type": "case_status"}, {"type": "case_run"},
                        {"type": "replay_list"},
                        {"type": "model_set_default", "modelType": "chat", "modelId": "m1"},
                        {"type": "run_flow", "flowId": "f1", "question": "跑"}):
                channel._handle_rpc(session, msg)
            deadline = time.time() + 5
            types_seen = set()
            while time.time() < deadline and len(types_seen) < 6:
                for frame in sent:
                    opened = session.open(frame)
                    if opened:
                        types_seen.add(opened["type"])
                        self.assertNotIn("secret", json.dumps(opened))
                sent.clear()
                time.sleep(0.05)
            self.assertTrue({"kb_hits", "case_status_result", "case_result",
                             "replay_list_result", "model_set_default_result",
                             "flow_started"} <= types_seen)
            self.assertIn(("start", "run_flow"), calls)
