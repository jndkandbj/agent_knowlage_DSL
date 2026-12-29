"""Alma 式远程连接：配对一次性/限次、撤销、停用、状态、密文、自建校验、权限、审计、窄屏。"""
import base64
import json
import os
import tempfile
import time
import unittest
from pathlib import Path

import relay_channel as rc
from tests.test_relay_channel import FakeDesk


def make_channel(home):
    os.environ["LATTICE_RELAY_STATE"] = os.path.join(home, "state.json")
    return rc.RelayChannel(FakeDesk(home), lambda ch, task: None, log=lambda *a: None)


def hello(channel, device="phone-1", enroll="bad", priv=13579):
    eph_pub = rc._b64u(rc._point_bytes(rc._mul(24680)))
    nonce = rc._b64u(b"0123456789abcdef")
    transcript = "|".join(["jarvis-hello/v1", device, eph_pub, nonce]).encode()
    session = rc.Session(lambda obj: None)
    ok = channel._handle_hello(session, {
        "deviceId": device, "devicePub": rc.spki_b64(rc._mul(priv)),
        "enroll": enroll, "ephPub": eph_pub, "nonce": nonce,
        "sig": base64.b64encode(rc.ecdsa_sign(priv, transcript)).decode()})
    return ok, session


class RemoteAlmaTest(unittest.TestCase):
    def setUp(self):
        self.home = tempfile.TemporaryDirectory()
        self.addCleanup(self.home.cleanup)
        self.addCleanup(os.environ.pop, "LATTICE_RELAY_STATE", None)
        self.ch = make_channel(self.home.name)

    def test_01_pairing_one_time_and_expiry(self):
        code = self.ch.new_pairing_code()
        payload = json.loads(rc._b64u_dec(code.split(".", 1)[1]))
        self.assertLessEqual(payload["exp"] - time.time() * 1000, rc.PAIR_TTL_MS)
        ok, _ = hello(self.ch, enroll=payload["enroll"])
        self.assertTrue(ok)
        ok2, _ = hello(self.ch, device="phone-2", enroll=payload["enroll"])
        self.assertFalse(ok2)  # 一次性，成功后失效
        self.ch.refresh_pairing_code()
        self.ch.enroll["exp"] = int(time.time() * 1000) - 1
        ok3, _ = hello(self.ch, device="phone-3", enroll=self.ch.enroll["secret"])
        self.assertFalse(ok3)  # 过期

    def test_02_pairing_attempt_limit(self):
        self.ch.new_pairing_code()
        for i in range(rc.PAIR_MAX_ATTEMPTS):
            ok, _ = hello(self.ch, device=f"bad-{i}", enroll="wrong")
            self.assertFalse(ok)
        self.assertIsNone(self.ch.enroll)  # 超限作废

    def test_03_revoke_kills_session(self):
        code = self.ch.new_pairing_code()
        payload = json.loads(rc._b64u_dec(code.split(".", 1)[1]))
        ok, session = hello(self.ch, enroll=payload["enroll"])
        self.assertTrue(ok and session.ready)
        self.assertTrue(self.ch.revoke_device("phone-1"))
        self.assertFalse(session.ready)
        self.assertNotIn(session, self.ch.sessions)

    def test_04_disable_enable(self):
        st = self.ch.set_disabled(True)
        self.assertTrue(st["disabled"] and not st["connected"] and st["pairing"] is None)
        ok, _ = hello(self.ch)
        self.assertFalse(ok)
        st = self.ch.set_disabled(False)
        self.assertFalse(st["disabled"])

    def test_05_status_shape_no_secrets(self):
        self.ch.connected = True
        st = self.ch.status()
        for key in ("disabled", "pairing", "pairing_qr", "devices",
                    "encryption", "identity", "audit"):
            self.assertIn(key, st)
        self.assertIn("<svg", st["pairing_qr"])
        blob = json.dumps(st)
        self.assertNotIn(self.ch.state["agentPriv"], blob)
        self.assertNotIn(self.ch.state["connectCode"], blob)

    def test_06_ciphertext_only(self):
        sent = []
        a, b = rc.Session(sent.append), rc.Session(lambda obj: None)
        a.k_out = b.k_in = bytes(range(32))
        a.seal({"type": "sync", "secret": "明文不应出现"})
        self.assertNotIn("明文不应出现", json.dumps(sent[0], ensure_ascii=False))
        self.assertEqual(b.open(sent[0])["secret"], "明文不应出现")

    def test_07_self_hosted_validation(self):
        self.assertEqual(rc.RelayChannel.validate_relay_url("wss://relay.example.com/"),
                         "https://relay.example.com")
        for bad in ("http://relay.example.com", "ws://x", "ftp://x", "", "relay.example.com"):
            with self.assertRaises(ValueError):
                rc.RelayChannel.validate_relay_url(bad)

    def test_08_encryption_no_off_switch(self):
        st = self.ch.status()
        self.assertTrue(st["encryption"]["enabled"])
        self.assertIn("不可关闭", st["encryption"]["note"])
        js = (Path(__file__).parent.parent / "web" / "remote.js").read_text(encoding="utf-8")
        self.assertNotIn("关闭加密", js)
        self.assertNotIn("手机解锁", js)  # 不做假入口
        self.assertNotIn("另一台电脑", js)

    def test_09_audit_log(self):
        self.ch.refresh_pairing_code()
        self.ch.set_disabled(True)
        events = [a["event"] for a in self.ch.status()["audit"]]
        self.assertIn("pair_created", events)
        self.assertIn("relay_disabled", events)

    def test_10_narrow_screen_and_blur_qr(self):
        web = Path(__file__).parent.parent / "web"
        css = (web / "remote.css").read_text(encoding="utf-8")
        js = (web / "remote.js").read_text(encoding="utf-8")
        self.assertIn("@media(max-width:640px)", css)
        self.assertIn("rc-blur", js)
        self.assertIn("点击显示二维码", js)
        for section in ("配对手机", "已配对设备", "端到端加密", "自建中继服务器", "身份"):
            self.assertIn(section, js)


if __name__ == "__main__":
    unittest.main()
