"""Run real saved workflows from local callbacks with offline platform replies."""
import hashlib
from http.client import HTTPConnection
import json
import os
from queue import Queue
import tempfile
import threading
import time
import unittest
from unittest.mock import patch
from urllib.parse import urlencode
import xml.etree.ElementTree as ET

import channels
from desk import Desk, Job
import links


class ChannelDelivery(unittest.TestCase):
    def setUp(self):
        self.replace(patch.dict(os.environ, LATTICE_EMBED_BASE_URL="", LATTICE_EMBED_MODEL="",
                                LATTICE_EMBED_API_KEY=""))
        if os.name != "nt":
            self.replace(patch("links.secret", side_effect=lambda text, decrypt=False: text[::-1]))
        self.outbox = Queue()
        self.replace(patch("channels._json", side_effect=self.platform))
        # Keep the normal save/start path while allowing the OS to choose a free test port.
        self.replace(patch("links.Gateway", side_effect=lambda port, *a, **kw: channels.Gateway(0, *a, **kw)))
        home = tempfile.TemporaryDirectory()
        self.addCleanup(home.cleanup)
        self.desk = Desk(home.name)
        self.addCleanup(self.desk.close)

    def replace(self, mock):
        mock.start()
        self.addCleanup(mock.stop)

    def platform(self, url, body, headers=None):
        if url.endswith("/internal"):
            return {"tenant_access_token": "offline", "expire": 7200}
        if url.endswith("/reply"):
            self.outbox.put(json.loads(body["content"])["text"])
            return {"code": 0}
        self.fail("Unexpected platform call")

    def bind(self, kind, script):
        self.flow = self.desk.call("save_flow", dict(name="渠道测试", script=script, question="桌面默认输入"))
        cfg = dict(kind=kind, target_type="flow", flow_id=self.flow["id"], confirmed=True,
                   script=script, allowed=["ou_demo"], token="offline")
        if kind == "feishu":
            cfg.update(app_id="app", app_secret="fake")
        self.desk.call("channels", dict(cfg, action="save"))
        if kind == "ilink":
            # Simulate an authorized local account, without contacting a QR service.
            row = self.desk.db.get("channel", kind)
            row.update({k: links.secret(v) for k, v in dict(
                bot_token="fake", ilink_bot_id="bot", ilink_user_id="ou_demo").items()})
            self.desk.db.put("channel", row)
        self.desk.call("channels", dict(kind=kind, action="start"))

    def post(self, kind, body, query=""):
        conn = HTTPConnection("127.0.0.1", self.desk.links._active[kind].port, timeout=10)
        try:
            conn.request("POST", "/channels/" + kind + query, body.encode())
            response = conn.getresponse()
            self.assertEqual(response.status, 200)
            return response.read()
        finally:
            conn.close()

    def post_feishu(self, question):
        event = dict(schema="2.0", header=dict(token="offline", app_id="app", event_id="evt",
                     create_time=str(int(time.time() * 1000)), event_type="im.message.receive_v1"),
                     event=dict(message=dict(message_id="om_msg", message_type="text", chat_type="p2p",
                                             content=json.dumps({"text": question})),
                                sender=dict(sender_type="user", sender_id={"open_id": "ou_demo"})))
        self.post("feishu", json.dumps(event))

    def only_run(self, channel, question, status="done"):
        runs = self.desk.call("runs", {"id": self.flow["id"]})
        self.assertEqual(len(runs), 1)
        self.assertEqual(runs[0]["channel"], channel)
        run = self.desk.call("run_detail", {"id": runs[0]["id"]})
        self.assertEqual(run["status"], status, run.get("error"))
        self.assertEqual(run["channel"], channel)
        self.assertEqual(run["question"], question)
        self.assertEqual(run["script"], self.flow["script"])
        self.assertEqual(self.desk.db.get("flow", self.flow["id"])["question"], "桌面默认输入")
        self.assertEqual(self.desk.db.all("thread"), [])
        return run

    def test_feishu_two_agents_and_local_history(self):
        self.bind("feishu", '''facts = ask("资料助手", question)
print("本机日志")
review = ask("验收专员", "验收标准：" + facts)
result = "复核完成" if review and "6 月 18 日" in facts else "请核对"
''')
        question = "星桥项目计划何时内测？"
        self.post_feishu(question)
        self.assertEqual(self.outbox.get(timeout=10), "复核完成")
        run = self.only_run("feishu", question)
        self.assertEqual(run["result"], "复核完成")
        self.assertIn(["log", "本机日志"], run["events"])
        steps = [v for k, v in run["events"] if k == "step"]
        self.assertEqual([s["agent"] for s in steps], ["资料助手", "验收专员"])
        self.assertEqual(steps[0]["input"], question)
        self.assertEqual(steps[1]["input"], "验收标准：" + steps[0]["output"])

    def test_feishu_script_exception_is_local_only(self):
        self.bind("feishu", 'print("内部日志")\nraise ValueError("内部详情")')
        self.post_feishu("检查")
        answer = self.outbox.get(timeout=10)
        self.assertTrue(answer)
        self.assertNotRegex(answer, "内部|ValueError|Traceback")
        run = self.only_run("feishu", "检查", "error")
        self.assertIn("内部详情", run["error"])
        events = self.desk.call("channels", {"action": "status"})["events"]
        self.assertNotIn("内部", str(events))

    def check_inflight_cancellation(self, interrupt):
        # Wait for the child itself to announce readiness, not merely the queued job.
        ready = threading.Event()
        emit = Job.emit

        def notify(job, kind, data):
            emit(job, kind, data)
            if kind == "log" and data == "已开始":
                ready.set()

        self.bind("feishu", 'import time\nprint("已开始")\ntime.sleep(30)\nresult = "已完成"')
        with patch.object(Job, "emit", notify):
            self.post_feishu("待取消")
            self.assertTrue(ready.wait(10))
            running = self.desk.call("runs", {"id": self.flow["id"]})[0]
            self.assertEqual(running["status"], "running")
            with self.assertRaisesRegex(ValueError, "等待当前运行结束"):
                self.desk.call("remove", {"kind": "run", "id": running["id"]})
            interrupt()
            deadline = time.monotonic() + 5
            while time.monotonic() < deadline:
                runs = self.desk.call("runs", {"id": self.flow["id"]})
                if runs and runs[0]["status"] != "running":
                    break
                time.sleep(.025)
        self.only_run("feishu", "待取消", "cancelled")
        self.assertTrue(self.outbox.empty())
        state = self.desk.call("channels", {"action": "status"})["items"]["feishu"]
        self.assertFalse(state["running"])
        return state

    def test_stop_channel_cancels_running_script(self):
        state = self.check_inflight_cancellation(
            lambda: self.desk.call("channels", {"kind": "feishu", "action": "stop"}))
        self.assertFalse(state["needs_review"])

    def test_editing_flow_cancels_inflight_channel_script(self):
        state = self.check_inflight_cancellation(
            lambda: self.desk.call("save_flow", {"id": self.flow["id"], "script": 'result = "新脚本"'}))
        self.assertTrue(state["needs_review"])
        with self.assertRaises(ValueError):
            self.desk.call("channels", {"kind": "feishu", "action": "start"})

    def test_public_account_message_is_plain_input(self):
        self.bind("wechat", 'result = "收到 " + question')
        now = str(int(time.time()))
        signature = hashlib.sha1("".join(sorted(("offline", now, "test"))).encode()).hexdigest()
        query = "?" + urlencode(dict(timestamp=now, nonce="test", signature=signature))
        question = '报价 < 100 & 型号 "A"'
        xml = (f"<xml><ToUserName>official</ToUserName><FromUserName>ou_demo</FromUserName>"
               f"<CreateTime>{now}</CreateTime><MsgType>text</MsgType>"
               f"<Content><![CDATA[{question}]]></Content><MsgId>42</MsgId></xml>")
        with patch("channels._WECHAT_WAIT", 8):
            reply = ET.fromstring(self.post("wechat", xml, query))
        self.assertEqual(reply.findtext("Content"), "收到 " + question)
        self.only_run("wechat", question)

    def test_personal_wechat_reply(self):
        question = "核对资料"
        msg = {"message_type": 1, "message_id": 3, "context_token": "demo", "from_user_id": "ou_demo",
               "item_list": [{"type": 1, "text_item": {"text": question}}]}

        def local_link(token, method, body):
            if method == "getupdates":
                return {"msgs": [] if body["get_updates_buf"] else [msg], "get_updates_buf": "next"}
            if method == "sendmessage":
                self.outbox.put(body["msg"])
                return {"ret": 0}
            self.fail("Unexpected iLink request")

        self.replace(patch("channels._link_post", side_effect=local_link))
        self.addCleanup(self.desk.links.stop)
        self.bind("ilink", 'result = "处理 " + question')
        reply = self.outbox.get(timeout=10)
        self.assertEqual(reply["to_user_id"], "ou_demo")
        self.assertEqual(reply["item_list"][0]["text_item"]["text"], "处理 " + question)
        self.only_run("ilink", question)


if __name__ == "__main__":
    unittest.main()
