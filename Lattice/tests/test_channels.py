"""Offline connector tests. A local HTTP client simulates both platform gateways."""

import hashlib
from http.client import HTTPConnection
import json
from threading import Event
import threading
import time
import unittest
from unittest.mock import patch
from urllib.parse import urlencode
import xml.etree.ElementTree as ET

import channel_qr
import channels


def stamp(seconds=0):
    return str(int((time.time() + seconds) * 1000))


def ask(agent_id, text, sender):
    return "已回答 <" + text + ">"


class GatewayTest(unittest.TestCase):
    def setUp(self):
        self.wx = {"kind": "wechat", "agent_id": "agent2", "token": "public123", "allowed": ["user2"]}
        self.fs = {"kind": "feishu", "agent_id": "agent1", "token": "verify123", "allowed": ["user1"],
                   "app_id": "app1", "app_secret": "secret1"}
        self.logs, self.calls, self.outgoing = [], [], []
        self.ready = Event()
        self.agent = ask
        self.gateway = channels.Gateway(0, [self.wx, self.fs], self._ask, self._log)
        self.gateway.start()
        self.patch = patch("channels._json", side_effect=self._outgoing)
        self.patch.start()
        self.addCleanup(self.patch.stop)
        self.addCleanup(self.gateway.stop)

    def _ask(self, *args):
        self.calls.append(args)
        return self.agent(*args)

    def _log(self, kind, msg):
        self.logs.append((kind, msg))
        self.ready.set()

    def _outgoing(self, url, body=None, headers=None):
        self.outgoing.append((url, body, headers))
        if url.endswith("tenant_access_token/internal"):
            return {"tenant_access_token": "temporary", "expire": 7200}
        if url.endswith("/reply"):
            return {"code": 0}
        if url.endswith("stable_token"):
            return {"access_token": "wx-example", "expires_in": 7200}
        if "message/custom/send?" in url:
            return {"errcode": 0}
        self.fail("Unrecognized platform call")

    def request(self, path, payload=None):
        conn = HTTPConnection("127.0.0.1", self.gateway.port, timeout=4)
        try:
            if isinstance(payload, dict):
                payload = json.dumps(payload).encode()
            conn.request("GET" if payload is None else "POST", path, body=payload)
            response = conn.getresponse()
            return response.status, response.read().decode()
        finally:
            conn.close()

    def post_fs(self, **options):
        return self.request("/channels/feishu", {
            "schema": "2.0",
            "header": {"token": options.get("token", self.fs["token"]),
                       "app_id": options.get("app_id", "app1"), "create_time": stamp(options.get("offset", 0)),
                       "event_id": options.get("event_id", "event1"), "event_type": "im.message.receive_v1"},
            "event": {"message": {"message_id": options.get("mid", "om_test1"),
                                  "message_type": "text", "chat_type": options.get("chat", "p2p"),
                                  "content": json.dumps({"text": options.get("text", "测试问题")})},
                      "sender": {"sender_type": options.get("typ", "user"),
                                 "sender_id": {"open_id": options.get("user", "user1")}}}
        })

    def wx_url(self, nonce="123", token="public123", offset=0):
        now = str(int(time.time() + offset))
        sign = hashlib.sha1("".join(sorted((nonce, token, now))).encode()).hexdigest()
        return "/channels/wechat?" + urlencode(
            {"nonce": nonce, "timestamp": now, "signature": sign, "echostr": "echo123"})

    def post_wx(self, nonce="123", user="user2", mid="45", text="问答 & 资料", offset=0):
        return self.request(self.wx_url(nonce),
                            (f"<xml><ToUserName>official</ToUserName><FromUserName>{user}</FromUserName>"
                             f"<CreateTime>{int(time.time() + offset)}</CreateTime><MsgType>text</MsgType>"
                             f"<Content><![CDATA[{text}]]></Content><MsgId>{mid}</MsgId></xml>").encode())

    def test_config(self):
        for case in [[], [self.wx, self.wx], [{**self.fs, "allowed": []}],
                     [{**self.wx, "allowed": ["*"]}], [{**self.fs, "token": ""}],
                     [{**self.wx, "app_id": "without-secret"}]]:
            with self.assertRaises(ValueError):
                channels.Gateway(0, case, ask, self._log)
        with self.assertRaises(ValueError):
            channels.Gateway(0, [{**self.wx, "agent_id": "", "flow_id": ""}], ask, self._log)
        with self.assertRaises(ValueError):
            channels.Gateway(0, [{**self.wx, "flow_id": "flow1"}], ask, self._log)
        self.assertTrue(self.gateway.running)
        self.assertEqual(self.gateway.start(), self.gateway.port)
        self.assertEqual(self.gateway._server.server_address[0], "127.0.0.1")
        server, thread = self.gateway._server, self.gateway._thread
        close = server.server_close

        def close_after_join():
            self.assertFalse(thread.is_alive())
            self.assertTrue(server.callbacks.inbox.closed.is_set())
            close()

        with patch.object(server, "server_close", side_effect=close_after_join):
            self.gateway.stop()
        self.assertFalse(self.gateway.running)
        self.assertFalse(thread.is_alive())
        self.assertIsNone(self.gateway._thread)
        self.assertIsNone(self.gateway._server)
        self.gateway.stop()

    def test_gateway_repeated_lifecycle_has_no_thread_exceptions(self):
        failures = []
        previous = threading.excepthook
        threading.excepthook = lambda args: failures.append(args.exc_value)
        try:
            for _ in range(4):
                self.gateway.start()
                thread = self.gateway._thread
                self.gateway.stop()
                self.assertFalse(thread.is_alive())
                self.assertIsNone(self.gateway._server)
                self.assertIsNone(self.gateway._thread)
        finally:
            threading.excepthook = previous
        self.assertEqual(failures, [])

    def test_gateway_start_failure_closes_resources_and_can_retry(self):
        self.gateway.stop()
        created = []

        class StartFailure:
            def __init__(self, target, args, **kwargs):
                self.target, self.args = target, args
                created.append(self)

            def start(self):
                raise RuntimeError("simulated thread start failure")

        with patch("channels.threading.Thread", StartFailure):
            with self.assertRaisesRegex(RuntimeError, "simulated thread start failure"):
                self.gateway.start()
        self.assertIsNone(self.gateway._server)
        self.assertIsNone(self.gateway._thread)
        server = created[0].target.__self__
        self.assertTrue(server.callbacks.inbox.closed.is_set())
        self.assertEqual(server.socket.fileno(), -1)
        self.assertGreater(self.gateway.start(), 0)
        self.gateway.stop()

    def test_flow_routing_and_allowlists(self):
        self.gateway.stop()
        fs = {**self.fs, "agent_id": "", "flow_id": "flow1"}
        wx = {**self.wx, "flow_id": "flow2"}
        del wx["agent_id"]
        self.gateway = channels.Gateway(0, [fs, wx], self._ask, self._log)
        self.gateway.start()
        self.addCleanup(self.gateway.stop)
        self.agent = lambda target, text, sender: f"{target} 的结果 <{text}>"
        self.assertEqual(self.post_fs(user="other")[0], 200)
        self.assertEqual(self.post_fs(chat="group")[0], 200)
        self.assertEqual(self.post_wx(user="other"), (200, "success"))
        self.assertFalse(self.calls)
        self.assertEqual(self.post_fs()[0], 200)
        self.assertTrue(self.ready.wait(2))
        self.assertEqual(json.loads(self.outgoing[-1][1]["content"])["text"], "flow1 的结果 <测试问题>")
        self.assertEqual(self.post_fs()[0], 200)
        status, body = self.post_wx()
        self.assertEqual(status, 200)
        self.assertEqual(ET.fromstring(body).findtext("Content"), "flow2 的结果 <问答 & 资料>")
        self.assertEqual(self.post_wx(nonce="changed"), (200, "success"))
        self.assertEqual(self.calls, [("flow1", "测试问题", "feishu:app1:user1"),
                                      ("flow2", "问答 & 资料", "wechat:official:user2")])

    def test_workflow_empty_and_failure_responses(self):
        self.gateway.stop()
        config = {**self.wx, "agent_id": "", "flow_id": "flow1"}
        self.gateway = channels.Gateway(0, [config], self._ask, self._log)
        self.gateway.start()
        self.addCleanup(self.gateway.stop)
        self.agent = lambda *_: ""
        self.assertIn("未返回文字结果", self.post_wx()[1])

        def fail(*_):
            raise RuntimeError("private run details")

        self.agent = fail
        reply = self.post_wx(nonce="456", mid="999")[1]
        self.assertIn("工作流运行失败", reply)
        self.assertNotIn("private", reply + str(self.logs))
        self.assertNotIn("问答", str(self.logs))

    def test_local_callback_routes(self):
        self.assertEqual(self.request("/")[0], 404)
        self.assertEqual(self.request("/api/agents")[0], 404)
        self.assertEqual(self.request("/channels/feishu")[0], 405)
        self.assertEqual(self.request("/channels/feishu", b"")[0], 400)
        self.assertEqual(self.request("/channels/feishu", b"a" * (128*1024 + 1))[0], 413)
        self.assertEqual(self.request("/channels/feishu", {"encrypt": "x"})[0], 415)
        self.assertFalse(self.calls)

    def test_challenges(self):
        fs_url = "/channels/feishu"
        payload = {"type": "url_verification", "token": self.fs["token"], "challenge": "abc123"}
        status, body = self.request(fs_url, payload)
        self.assertEqual(status, 200)
        self.assertEqual(json.loads(body), {"challenge": "abc123"})
        self.assertEqual(self.request(fs_url, {**payload, "token": "no"})[0], 403)
        self.assertEqual(self.request(self.wx_url()), (200, "echo123"))
        self.assertEqual(self.request(self.wx_url(token="other"))[0], 403)
        self.assertEqual(self.request(self.wx_url(offset=-360))[0], 403)
        self.assertEqual(self.request(self.wx_url() + "&encrypt_type=aes")[0], 415)
        self.assertEqual(self.request(self.wx_url() + "&nonce=extra")[0], 400)
        self.assertFalse(self.calls)

    def test_verification_and_private_only(self):
        for opts in ({"token": "other"}, {"offset": -360}, {"app_id": "other"}):
            self.assertEqual(self.post_fs(**opts)[0], 403)
        for opts in ({"user": "other"}, {"chat": "group"}, {"typ": "app"}):
            self.assertEqual(self.post_fs(**opts)[0], 200)
        self.assertEqual(self.post_wx(user="other"), (200, "success"))
        self.assertEqual(self.post_wx(offset=-400)[0], 400)
        self.assertEqual(self.request(self.wx_url(), b'<!DOCTYPE xml><xml/>')[0], 400)
        self.assertFalse(self.calls)
        self.assertFalse(self.outgoing)

    def test_feishu_async_and_duplicates(self):
        ongoing, unblock = Event(), Event()

        def slow(*args):
            ongoing.set()
            unblock.wait(3)
            return ask(*args)

        self.agent = slow
        self.addCleanup(unblock.set)
        self.assertEqual(self.post_fs()[0], 200)
        self.assertTrue(ongoing.wait(2))
        self.assertFalse(self.outgoing)
        self.post_fs(event_id="event2")
        self.post_fs(mid="om_test2")
        unblock.set()
        self.assertTrue(self.ready.wait(2))
        self.assertEqual(self.calls, [("agent1", "测试问题", "feishu:app1:user1")])
        self.assertEqual(len(self.outgoing), 2)
        url, body, headers = self.outgoing[-1]
        self.assertEqual(url, "https://open.feishu.cn/open-apis/im/v1/messages/om_test1/reply")
        self.assertEqual(headers, {"Authorization": "Bearer temporary"})
        self.assertEqual(json.loads(body["content"])["text"], "已回答 <测试问题>")
        self.ready.clear()
        self.post_fs(event_id="event3", mid="om_test3")
        self.assertTrue(self.ready.wait(2))
        self.assertEqual(len(self.outgoing), 3)  # cached tenant token
        self.assertNotIn("temporary", str(self.logs))
        self.assertNotIn("测试问题", str(self.logs))

    def test_wechat_inline_text_and_dedup(self):
        status, body = self.post_wx()
        self.assertEqual(status, 200)
        xml = ET.fromstring(body)
        self.assertEqual(xml.findtext("ToUserName"), "user2")
        self.assertEqual(xml.findtext("FromUserName"), "official")
        self.assertEqual(xml.findtext("Content"), "已回答 <问答 & 资料>")
        self.assertEqual(self.post_wx(nonce="changed"), (200, "success"))
        self.assertEqual(self.calls, [("agent2", "问答 & 资料", "wechat:official:user2")])
        self.assertFalse(self.outgoing)

    def test_question_with_literal_markup(self):
        original = "<!DOCTYPE html> 代表什么？"
        status, body = self.post_wx(text=original)
        self.assertEqual(status, 200)
        self.assertEqual(ET.fromstring(body).findtext("Content"), "已回答 <" + original + ">")

    def test_same_user_order_and_other_user_isolation(self):
        ongoing, unblock, other, done = Event(), Event(), Event(), Event()

        def delayed(agent, text, sender):
            if text == "first":
                ongoing.set()
                unblock.wait(3)
            elif text == "second":
                done.set()
            else:
                other.set()
            return text

        self.gateway.stop()
        self.gateway = channels.Gateway(0, [{**self.fs, "allowed": ["user1", "user2"]}],
                                        self._ask, self._log)
        self.addCleanup(self.gateway.stop)
        self.addCleanup(unblock.set)
        self.gateway.start()
        self.agent = delayed
        self.post_fs(text="first")
        self.assertTrue(ongoing.wait(2))
        self.post_fs(text="second", event_id="event2", mid="om_m2")
        self.post_fs(text="other", event_id="event3", mid="om_m3", user="user2")
        self.assertTrue(other.wait(2))
        self.assertFalse(done.is_set())
        unblock.set()
        self.assertTrue(done.wait(2))
        self.assertEqual([c[1] for c in self.calls if c[2] == "feishu:app1:user1"], ["first", "second"])
        self.assertEqual([c[1] for c in self.calls if c[2] == "feishu:app1:user2"], ["other"])

    def test_no_delivery_after_stop(self):
        ongoing, unblock, finished = Event(), Event(), Event()

        def delayed(*_):
            ongoing.set()
            unblock.wait(3)
            finished.set()
            return "should not be sent"

        self.agent = delayed
        self.addCleanup(unblock.set)
        self.post_fs()
        self.assertTrue(ongoing.wait(2))
        self.post_fs(event_id="event2", mid="om_m2")
        self.gateway.stop()
        unblock.set()
        self.assertTrue(finished.wait(2))
        self.assertEqual(len(self.calls), 1)
        self.assertEqual(self.outgoing, [])

    def test_feishu_rejected_reply_is_visible(self):
        with patch("channels._json", side_effect=[
                {"tenant_access_token": "temp1", "expire": 7200},
                {"code": 1234, "msg": "sensitive error"}]):
            self.assertEqual(self.post_fs()[0], 200)
            self.assertTrue(self.ready.wait(2))
        self.assertIn("回复失败", str(self.logs))
        self.assertNotIn("sensitive", str(self.logs))

    def test_agent_error_sanitized(self):
        def bad(*_):
            raise RuntimeError("private details")
        self.agent = bad
        answer = self.post_wx()[1]
        self.assertIn("失败", answer)
        self.assertNotIn("private", answer + str(self.logs))

    def test_wechat_late_pull_and_push(self):
        for push in (False, True):
            if push:
                self.gateway.stop()
                config = {**self.wx, "app_id": "wx-app", "app_secret": "wx-secret"}
                self.gateway = channels.Gateway(0, [config], self._ask, self._log)
                self.gateway.start()
                self.addCleanup(self.gateway.stop)
            self.ready.clear()
            release = Event()
            self.addCleanup(release.set)

            def delayed(*args):
                release.wait(2)
                return ask(*args)

            self.agent = delayed
            with patch("channels._WECHAT_WAIT", 0.03):
                self.assertIn("查看回复", self.post_wx()[1])
            release.set()
            self.assertTrue(self.ready.wait(2))
            body = self.post_wx(nonce="456", mid="999", text="查看回复")[1]
            self.assertEqual(ET.fromstring(body).findtext("Content"), "已回答 <问答 & 资料>")
            if push:
                url, body, _ = self.outgoing[-1]
                self.assertTrue(url.endswith("custom/send?access_token=wx-example"))
                self.assertEqual(body["touser"], "user2")
                self.assertEqual(body["text"]["content"], "已回答 <问答 & 资料>")
            else:
                self.assertFalse(self.outgoing)


class LinkTest(unittest.TestCase):
    def setUp(self):
        self.creds = {"bot_token": "token", "ilink_bot_id": "bot01", "ilink_user_id": "me"}
        self.link = channels.WechatLink()
        self.fakes = patch("channels._json")
        self.http = self.fakes.start()
        self.addCleanup(self.fakes.stop)
        self.addCleanup(self.link.stop)

    def test_login(self):
        self.http.side_effect = [
            {"qrcode_img_content": "https://example.test/qr", "qrcode": "opaque+"},
            TimeoutError(), {"status": "scaned"}, {"status": "confirmed", **self.creds, "baseurl": "unused"}]
        self.assertEqual(self.link.begin(), {"qr": "https://example.test/qr"})
        self.assertEqual(self.link.poll(), {"status": "wait"})
        self.assertEqual(self.link.poll(), {"status": "scaned"})
        self.assertTrue(self.http.call_args.args[0].endswith("get_qrcode_status?qrcode=opaque%2B"))
        self.assertEqual(self.link.poll(), {"status": "confirmed", **self.creds})
        with self.assertRaises(ValueError):
            self.link.poll()

    def test_ilink_private_text(self):
        sent, release, next_poll = Event(), Event(), Event()
        message = {"message_type": 1, "from_user_id": "me", "message_id": 1234, "create_time_ms": stamp(),
                   "context_token": "context", "item_list": [{"type": 1, "text_item": {"text": "你好"}}]}
        outgoing, got, logs = [], [], []

        def service(url, body, headers, timeout):
            if url.endswith("sendmessage"):
                outgoing.append((url, body, headers))
                sent.set()
                return {"ret": 0}
            if body["get_updates_buf"] == "":
                return {"get_updates_buf": "next", "msgs": [
                    {**message, "message_type": 2}, {**message, "from_user_id": "another"},
                    {**message, "create_time_ms": stamp(-360)}, message, message]}
            next_poll.set()
            release.wait(3)
            return {"msgs": []}

        self.http.side_effect = service
        self.addCleanup(release.set)
        self.link.start(self.creds, "agent123", [], lambda *a: got.append(a) or "答复",
                        lambda *a: logs.append(a))
        self.assertTrue(self.link.running)
        self.assertTrue(sent.wait(2))
        self.assertTrue(next_poll.wait(2))
        self.link.stop()
        release.set()
        self.assertFalse(self.link.running)
        self.assertEqual(got, [("agent123", "你好", "ilink:bot01:me")])
        self.assertEqual(len(outgoing), 1)
        url, body, headers = outgoing[0]
        self.assertEqual(url, "https://ilinkai.weixin.qq.com/ilink/bot/sendmessage")
        self.assertEqual(headers["Authorization"], "Bearer token")
        self.assertEqual(body["msg"]["context_token"], "context")
        self.assertEqual(body["msg"]["to_user_id"], "me")
        self.assertEqual(body["msg"]["item_list"][0]["text_item"]["text"], "答复")
        self.assertNotIn("token", str(logs))

    def test_ilink_expired_credentials(self):
        self.http.return_value = {"errcode": -14}
        logged = Event()
        self.link.start(self.creds, "agent123", [], ask, lambda *a: logged.set())
        self.assertTrue(logged.wait(1))
        for _ in range(100):
            if not self.link.running:
                break
            time.sleep(0.005)
        self.assertFalse(self.link.running)
        self.assertEqual(self.http.call_count, 1)

    def test_ilink_workflow_binding_validation(self):
        for agent, flow in (("", None), ("agent1", "flow1"), ("", " "), ("", 12)):
            with self.assertRaises(ValueError):
                self.link.start(self.creds, agent, [], ask, lambda *_: None, flow_id=flow)
        self.assertFalse(self.link.running)
        self.http.assert_not_called()

    def test_ilink_flow_target_is_forwarded(self):
        outgoing, got, sent = [], [], Event()
        message = {"message_type": 1, "from_user_id": "me", "message_id": 1234,
                   "create_time_ms": stamp(), "context_token": "context",
                   "item_list": [{"type": 1, "text_item": {"text": "你好"}}]}

        def service(url, body, headers, timeout):
            if url.endswith("sendmessage"):
                outgoing.append(body)
                sent.set()
                return {"ret": 0}
            if body["get_updates_buf"] == "":
                return {"get_updates_buf": "next", "msgs": [
                    {**message, "from_user_id": "other"}, message, message]}
            return {"msgs": []}

        self.http.side_effect = service
        self.link.start(self.creds, "", [], lambda *a: got.append(a) or "工作流结果",
                        lambda *_: None, flow_id="flow1")
        self.assertTrue(self.link.running)
        self.assertTrue(sent.wait(2))
        self.link.stop()
        self.assertEqual(got, [("flow1", "你好", "ilink:bot01:me")])
        self.assertEqual(len(outgoing), 1)
        self.assertEqual(outgoing[0]["msg"]["to_user_id"], "me")
        self.assertEqual(outgoing[0]["msg"]["item_list"][0]["text_item"]["text"], "工作流结果")

    def test_qr_matrices(self):
        # Independent reference matrices, generated in byte mode with ReportLab.
        for size, digest in (
            (17, "0b6afb0a035048e32af7cf8f8e018bd21133bf74838065c9a7ec43093571755b"),
            (134, "b269d9619309d6250d5a17ff1a8170ceebd33c396c3a7b9a3af3d5015454d43d"),
            (271, "547fb4151c15e7a07a720c5ac0a150dfb931b9fc8c4741d3a199c764e2a92efb"),
            (858, "03cc9d35d5235c0aceaa9a894dcc3ba7e7cb35758ee1a4ae860ff83ee5486a23"),
        ):
            bits = bytes(sum(channel_qr._encode("a" * size), []))
            self.assertEqual(hashlib.sha256(bits).hexdigest(), digest)
        svg = channels.qr_svg("https://example.test/qr?access=special-value")
        self.assertTrue(ET.fromstring(svg).tag.endswith("svg"))
        self.assertNotIn("special-value", svg)
        with self.assertRaises(ValueError):
            channels.qr_svg("a" * 859)


if __name__ == "__main__":
    unittest.main()
