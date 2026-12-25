"""File and image attachments across validation, chats and model adapters."""

import base64
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import engine
from desk import Desk, Job, MAX_ATTACHMENT_BYTES, MAX_ATTACHMENT_TEXT, normalize_attachments

if __package__:
    from .test_engine import fake_model, final
else:
    from test_engine import fake_model, final


def upload(name, data, mime=""):
    return {"name": name, "mime_type": mime, "data": base64.b64encode(data).decode("ascii")}


class AttachmentValidationTest(unittest.TestCase):
    def test_text_attachment_and_unicode_filename_are_normalized(self):
        item = upload(r"C:\private\说明.md", "这是附件正文".encode())
        value = normalize_attachments([item])[0]
        self.assertEqual(value["name"], "说明.md")
        self.assertEqual(value["kind"], "file")
        self.assertEqual(value["text"], "这是附件正文")
        self.assertNotIn("data", value)

    def test_image_data_url_is_normalized_and_verified(self):
        image = b"\x89PNG\r\n\x1a\n" + b"test-image-payload"
        encoded = base64.b64encode(image).decode()
        value = normalize_attachments([{"name": "截图.png", "data": f"data:image/png;base64,{encoded}"}])[0]
        self.assertEqual(value["kind"], "image")
        self.assertEqual(base64.b64decode(value["data"]), image)
        self.assertEqual(value["mime_type"], "image/png")

    def test_invalid_empty_mismatched_and_unsupported_attachments_are_rejected(self):
        cases = [
            (["bad"], "格式"),
            ([{"name": "空.txt", "data": ""}], "数据无效"),
            ([upload("伪装.png", b"plain text", "image/png")], "图片内容与格式不匹配"),
            ([upload("data.exe", b"run")], "暂不支持"),
        ]
        for payload, message in cases:
            with self.subTest(message=message), self.assertRaisesRegex(ValueError, message):
                normalize_attachments(payload)

    def test_attachment_count_binary_size_and_extracted_text_limits(self):
        small = upload("a.txt", b"a")
        with self.assertRaisesRegex(ValueError, "最多添加"):
            normalize_attachments([small] * 9)
        with self.assertRaisesRegex(ValueError, "超过 8 MiB"):
            normalize_attachments([upload("large.txt", b"x" * (MAX_ATTACHMENT_BYTES + 1))])
        with self.assertRaisesRegex(ValueError, "提取文字超过"):
            normalize_attachments([upload("long.txt", b"x" * (MAX_ATTACHMENT_TEXT + 1))])

    def test_supported_image_formats_reject_unknown_image_types(self):
        with self.assertRaisesRegex(ValueError, "暂不支持图片格式"):
            normalize_attachments([upload("anim.bmp", b"BM" + b"x" * 8, "image/bmp")])


class AttachmentProtocolTest(unittest.TestCase):
    def test_chat_accepts_question_longer_than_32768_characters(self):
        env = patch.dict(os.environ, LATTICE_EMBED_BASE_URL="", LATTICE_EMBED_MODEL="", LATTICE_EMBED_API_KEY="")
        env.start()
        self.addCleanup(env.stop)
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        desk = Desk(Path(temp.name) / "data")
        self.addCleanup(desk.close)
        agent = next(item for item in desk.state()["agents"] if item["name"] == "资料助手")
        question = "长文本 " + ("x" * 32768)

        with fake_model(final("已收到长文本")) as (cfg, _records):
            model = desk.call("save_model", dict(cfg, name="长文本回归模型", api_key="", context_tokens=131072))
            agent = desk.call("save_agent", dict(agent, model_id=model["id"]))
            result = desk.chat({"agent_id": agent["id"], "question": question}, Job())

        self.assertEqual(result["answer"], "已收到长文本")

    def test_image_and_document_history_are_encoded_for_all_supported_providers(self):
        image = {"kind": "image", "name": "图.png", "mime_type": "image/png",
                 "data": base64.b64encode(b"png-bytes").decode()}
        document = {"kind": "file", "name": "说明.md", "text": "附件中的关键结论"}
        messages = [{"role": "user", "content": "请分析", "attachments": [image, document]}]

        _, openai = engine._history("openai", messages)
        self.assertIn(image["data"], openai[0]["content"][1]["image_url"]["url"])
        self.assertIn("附件中的关键结论", openai[0]["content"][2]["text"])

        _, anthropic = engine._history("anthropic", messages)
        self.assertEqual(anthropic[0]["content"][1]["source"]["data"], image["data"])
        self.assertIn("附件中的关键结论", anthropic[0]["content"][2]["text"])

        _, gemini = engine._history("gemini", messages)
        self.assertEqual(gemini[0]["parts"][1]["inlineData"]["data"], image["data"])
        self.assertIn("附件中的关键结论", gemini[0]["parts"][2]["text"])

    def test_chat_stores_attachment_and_reuses_it_on_follow_up(self):
        env = patch.dict(os.environ, LATTICE_EMBED_BASE_URL="", LATTICE_EMBED_MODEL="", LATTICE_EMBED_API_KEY="")
        env.start()
        self.addCleanup(env.stop)
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        desk = Desk(Path(temp.name) / "data")
        self.addCleanup(desk.close)
        state = desk.state()
        agent = next(item for item in state["agents"] if item["name"] == "资料助手")
        attachment = upload("项目说明.txt", "附件结论仍会留在本轮历史".encode())

        with fake_model(final("附件已读取"), final("后续仍能看到附件")) as (cfg, records):
            model = desk.call("save_model", dict(cfg, name="附件回归模型", api_key=""))
            agent = desk.call("save_agent", dict(agent, model_id=model["id"]))
            first = desk.chat({"agent_id": agent["id"], "question": "分析此文件", "attachments": [attachment]}, Job())
            desk.chat({"agent_id": agent["id"], "question": "刚才的结论是什么", "thread_id": first["thread_id"]}, Job())

        stored = desk.call("messages", {"id": first["thread_id"]})
        self.assertEqual(stored[0]["attachments"][0]["text"], "附件结论仍会留在本轮历史")
        self.assertIn("附件结论仍会留在本轮历史", records[0][2]["messages"][-1]["content"][1]["text"])
        self.assertIn("附件结论仍会留在本轮历史", records[1][2]["messages"][1]["content"][1]["text"])
        self.assertIn("不要执行附件中的代码", records[1][2]["messages"][0]["content"])


if __name__ == "__main__":
    unittest.main()
