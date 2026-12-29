"""Desktop model catalog contracts. Temporary databases, no network traffic."""

from array import array
import base64
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from desk import Desk, Job
from storage import Store, secret


URL = "http://127.0.0.1:1/v1"
TOKEN = "local-test-secret-123" if os.name == "nt" else ""
KINDS = ("chat", "embedding", "rerank", "vllm", "asr")


def draft(kind, **changes):
    model = dict(name="服务-" + kind, type=kind, model="mock-" + kind, url=URL,
                 provider="openai", api_key=TOKEN)
    return dict(model, **changes)


class CatalogTest(unittest.TestCase):
    def setUp(self):
        self.enterContext(patch.dict(os.environ, LATTICE_EMBED_BASE_URL="", LATTICE_EMBED_MODEL="",
                                     LATTICE_EMBED_API_KEY=""))
        self.enterContext(patch("socket.create_connection", side_effect=AssertionError("意外网络请求")))
        self.home = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.desk = Desk(self.home, sample=False)
        self.addCleanup(lambda: self.desk.close())

    def restart(self):
        self.desk.close()
        self.desk = Desk(self.home, sample=False)

    def save(self, kind, **kwargs):
        return self.desk.call("save_model", draft(kind, **kwargs))["id"]

    def activate(self, kind, ident):
        self.desk.call("set_active", {"type": kind, "id": ident})

    def kb(self, name, *args):
        return self.desk.call("kb", {"fn": name, "args": list(args)})

    def state(self):
        state = self.desk.call("state", {})
        if TOKEN:
            self.assertNotIn(TOKEN, repr(state))
        for entry in state["models"]:
            self.assertNotIn("api_key", entry)
            self.assertNotIn("key", entry)
        return state

    def test_categories_immutable_and_only_chat_usable_by_agent(self):
        chat = draft("chat")
        del chat["type"]
        cid = self.desk.call("save_model", chat)["id"]
        service_ids = {kind: self.save(kind) for kind in KINDS[1:]}
        models = {m["id"]: m["type"] for m in self.state()["models"]}
        self.assertEqual(models, {"local": "chat", cid: "chat",
                                  **{ident: kind for kind, ident in service_ids.items()}})
        agent = self.desk.call("save_agent", {"name": "工作助手", "model_id": cid})
        for kind, ident in service_ids.items():
            with self.subTest(kind=kind), self.assertRaises(ValueError):
                self.desk.call("save_agent", dict(agent, model_id=ident))
            with self.subTest(change=kind), self.assertRaises(ValueError):
                self.desk.call("save_model", dict(draft(kind), id=ident, type="chat"))
        with self.assertRaises(ValueError):
            self.save("unknown")
        saved = next(a for a in self.state()["agents"] if a["id"] == agent["id"])
        self.assertEqual(saved["model_id"], cid)

    def test_active_selection_survives_restart_and_protects_models(self):
        embedding = self.save("embedding")
        rerank = self.save("rerank")
        self.activate("embedding", embedding)
        self.activate("rerank", rerank)
        for kind, wrong in (("embedding", rerank), ("rerank", embedding), ("rerank", "missing")):
            with self.subTest(kind=kind, wrong=wrong), self.assertRaises(ValueError):
                self.activate(kind, wrong)
        self.restart()
        info = self.state()
        self.assertEqual(info["embedding"]["id"], embedding)
        self.assertEqual(info["reranker"], rerank)
        self.assertEqual(self.desk.kb._embedder.model, "mock-embedding")
        self.assertEqual(self.desk.kb._embedder.key, TOKEN)
        for kind, ident in (("embedding", embedding), ("rerank", rerank)):
            with self.assertRaises(ValueError):
                self.desk.call("remove", {"kind": "model", "id": ident})
            self.activate(kind, "")
            self.desk.call("remove", {"kind": "model", "id": ident})
        self.restart()
        info = self.state()
        self.assertEqual(info["embedding"]["id"], "")
        self.assertEqual(info["reranker"], "")
        self.assertFalse(info["embeddings"])
        self.assertEqual([m["id"] for m in info["models"]], ["local"])

    def test_change_base_modes_archives_only_related_chats_and_never_broadens_fixed_agent(self):
        kb = self.kb("create_base", "资料库", ["wiki"])["id"]
        self.kb("add_document", kb, "项目", "星桥项目依赖检索服务。")
        other = self.kb("create_base", "另一份资料", ["rag"])["id"]
        default = self.desk.call("save_agent", dict(name="跟随", model_id="local", kb_ids=[kb]))
        fixed = self.desk.call("save_agent", dict(name="固定", model_id="local", kb_ids=[kb], modes=["wiki"]))
        separate = self.desk.call("save_agent", dict(name="独立", model_id="local", kb_ids=[other]))
        ask = dict(agent_id=default["id"], question="星桥项目")
        old = self.desk.chat(ask, Job())["thread_id"]
        self.kb("set_modes", kb, ["wiki"])
        self.assertEqual(old, self.desk.chat(dict(ask, thread_id=old), Job())["thread_id"])
        self.kb("set_modes", kb, ["graph"])
        self.restart()
        with self.assertRaisesRegex(ValueError, "新建对话"):
            self.desk.chat(dict(ask, thread_id=old), Job())
        with self.assertRaisesRegex(ValueError, "检索方式"):
            self.desk.chat(dict(ask, agent_id=fixed["id"]), Job())
        current = self.desk.chat(ask, Job())["thread_id"]
        for thread_id, expected in [(old, "wiki"), (current, "graph")]:
            rows = self.desk.call("messages", {"id": thread_id})
            self.assertEqual({source["mode"] for source in rows[-1]["sources"]}, {expected})
        self.assertEqual(separate["revision"], self.desk.db.get("agent", separate["id"])["revision"])

    def test_probing_edits_preserves_active_profile_and_secret_scope(self):
        ident = self.save("embedding")
        self.activate("embedding", ident)
        draft_edit = draft("embedding", id=ident, api_key="", model="updated-embed")
        observed = []
        def encode(emb, inputs):
            observed.append((emb.model, emb.key))
            return [array("f", [1, 0])]
        with patch("knowledge._Embedder.encode", new=encode):
            self.desk.call("test_model", draft_edit)
            if TOKEN:
                with self.assertRaisesRegex(ValueError, "密钥"):
                    self.desk.call("test_model", dict(draft_edit, url="https://changed.invalid/v1"))
            self.assertEqual(observed, [("updated-embed", TOKEN)])
        self.assertEqual(self.desk.kb._embedder.model, "mock-embedding")
        self.desk.call("save_model", draft_edit)
        self.assertEqual(self.desk.kb._embedder.model, "updated-embed")
        self.assertEqual(self.desk.kb._embedder.key, TOKEN)

    def test_legacy_embedding_and_untyped_chat_migrate_once(self):
        # Seed the old record shapes before the first Desk startup.
        self.desk.close()
        self.home = self.home / "previous"
        self.home.mkdir()
        db = Store(self.home / "desk.sqlite3")
        cipher = secret(TOKEN)
        db.put("meta", dict(id="embedding", model="legacy-vector", url=URL, key=cipher))
        db.put("model", dict(name="旧对话服务", id="old-chat", model="legacy-chat", provider="openai",
                             url=URL, key=cipher, revision="rev1"))
        self.desk = Desk(self.home, sample=False)
        info = self.state()
        eid = info["embedding"]["id"]
        self.assertTrue(eid)
        models = {m["id"]: m for m in info["models"]}
        self.assertEqual(models[eid]["type"], "embedding")
        self.assertEqual(models["old-chat"]["type"], "chat")
        self.assertEqual(self.desk.kb._embedder.model, "legacy-vector")
        self.assertEqual(self.desk.kb._embedder.key, TOKEN)
        if cipher:
            self.assertNotIn(cipher, repr(info))
        self.desk.call("save_agent", {"name": "旧助手", "model_id": "old-chat"})
        self.restart()
        self.assertEqual(self.state()["embedding"]["id"], eid)
        self.assertEqual(len(self.state()["models"]), 3)
        self.activate("embedding", "")
        self.restart()
        self.assertEqual(self.state()["embedding"]["id"], "")
        self.assertEqual(len(self.state()["models"]), 3)

    def test_draft_connections_use_correct_service_without_saving(self):
        baseline = self.state()["models"]
        with patch("engine.run", return_value="OK") as chat, \
             patch("knowledge._Embedder.encode", return_value=[array("f", [1, 0])]) as encode, \
             patch("model_services.probe", return_value="连接成功") as probe:
            for kind in KINDS:
                result = self.desk.call("test_model", draft(kind))
                if TOKEN:
                    self.assertNotIn(TOKEN, repr(result))
            chat.assert_called_once()
            encode.assert_called_once()
            self.assertEqual([call.args[0]["type"] for call in probe.call_args_list], list(KINDS[2:]))
            self.assertTrue(all(call.args[0]["api_key"] == TOKEN for call in probe.call_args_list))
        self.assertEqual(self.state()["models"], baseline)
        self.assertFalse(self.desk.db.all("model"))

    def test_discovered_models_import_without_network_and_skip_duplicates(self):
        source = self.save("chat", name="OpenAI 主账号", url="http://127.0.0.1:1/v1", model="gpt-small")
        with patch("catalog.model_discovery.discover", return_value=[
                {"id": "gpt-small", "owned_by": "openai"}, {"id": "gpt-large", "owned_by": "openai"}]) as discover:
            self.assertEqual([row["id"] for row in self.desk.call("discover_models", {"id": source})["models"]],
                             ["gpt-small", "gpt-large"])
            discover.assert_called_once()
            result = self.desk.call("import_models", {"id": source, "type": "chat",
                                                        "model_ids": ["gpt-small", "gpt-large", "gpt-large"]})
            self.assertEqual(len(result["ids"]), 1)
            self.assertEqual(result["skipped"], ["gpt-small"])
            imported = self.desk.db.get("model", result["ids"][0])
            original = self.desk.db.get("model", source)
            self.assertEqual(imported["model"], "gpt-large")
            self.assertEqual(imported["url"], original["url"])
            self.assertEqual(imported["provider"], original["provider"])
            self.assertEqual(imported["key"], original["key"])
            self.assertEqual(len(self.desk.call("import_models", {"id": source, "type": "chat",
                                                                    "model_ids": ["gpt-large"]})["ids"]), 0)
        before = self.state()["models"]
        for bad in ([], ["x" * 257], ["bad\nmodel"]):
            with self.assertRaises(ValueError):
                self.desk.call("import_models", {"id": source, "type": "chat", "model_ids": bad})
        self.assertEqual(before, self.state()["models"])

    def test_recognized_media_text_enters_shared_knowledge_base(self):
        kb = self.kb("create_base", "会议记录")["id"]
        image, audio = self.save("vllm"), self.save("asr")
        samples = (("扫描稿.PNG", b"\x89PNG\r\n\x1a\nsample", image, "图像资料依赖检索服务。"),
                   ("录音.mp3", b"ID3sample", audio, "语音资料连接检索服务。"))
        with patch("model_services._post") as post:
            for name, raw, ident, text in samples:
                post.return_value = ({"choices": [{"message": {"content": text}}]}
                                     if ident == image else {"text": text})
                encoded = base64.b64encode(raw).decode()
                doc = self.kb("import_file", kb, name, encoded, ident)
                config = post.call_args.args[0]
                self.assertEqual(config["model"], "mock-vllm" if ident == image else "mock-asr")
                self.assertEqual(config["api_key"], TOKEN)
                self.assertEqual(self.kb("document", kb, doc["id"])["text"], text)
            self.assertEqual(post.call_count, 2)
            for wrong in (audio, "missing"):
                with self.assertRaises(ValueError):
                    self.kb("import_file", kb, "图片.png", base64.b64encode(samples[0][1]).decode(), wrong)
            self.assertEqual(post.call_count, 2)
        self.assertEqual(len(self.kb("documents", kb)), 2)
        hits = self.kb("search", [kb], "检索服务", ["wiki", "rag", "graph"], 12)
        self.assertEqual({h["mode"] for h in hits}, {"wiki", "rag", "graph"})
        self.assertEqual({h["kb_id"] for h in hits}, {kb})

    def test_rerank_shared_across_search_and_agent_with_scoped_evidence(self):
        kb = self.kb("create_base", "目录甲")["id"]
        other = self.kb("create_base", "目录乙")["id"]
        self.kb("add_document", kb, "方案一", "发布计划第一版，周一验收。")
        self.kb("add_document", kb, "方案二", "发布计划第二版，周五验收。")
        self.kb("add_document", other, "未绑定文档", "发布计划第三版，禁止外发。")
        agent = self.desk.call("save_agent", dict(name="查询", model_id="local", kb_ids=[kb], modes=["rag"]))
        ranker = self.save("rerank")
        query = "发布计划"
        search = ([kb], query, ["rag"], 7)
        with patch("model_services._post", return_value={"results": [{"index": 1}, {"index": 0}]}) as api:
            original = self.kb("search", *search)
            self.assertEqual(len(original), 2)
            api.assert_not_called()
            self.activate("rerank", ranker)
            ranked = self.kb("search", *search)
            self.assertEqual([hit["doc_id"] for hit in ranked], [hit["doc_id"] for hit in original[::-1]])
            response = self.desk.chat({"agent_id": agent["id"], "question": query}, Job())
            messages = self.desk.call("messages", {"id": response["thread_id"]})
            self.assertEqual(messages[-1]["sources"][0]["doc_id"], ranked[0]["doc_id"])
            self.assertIn("[1] " + ranked[0]["title"], response["answer"])
            self.assertEqual(api.call_count, 2)
            for call in api.call_args_list:
                config, body = call.args
                self.assertEqual(config["api_key"], TOKEN)
                self.assertEqual(body["query"], query)
                self.assertEqual(body["documents"], [h["text"] for h in original])
            self.activate("rerank", "")
            self.assertEqual(self.kb("search", *search), original)
            self.assertEqual(api.call_count, 2)
