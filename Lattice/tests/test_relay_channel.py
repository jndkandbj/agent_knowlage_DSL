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
