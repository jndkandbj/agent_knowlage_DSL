"""Local-only integration tests for the document, Wiki, graph and RAG store."""

import io
import json
import os
import sqlite3
import tempfile
import unittest
from urllib.error import HTTPError
from concurrent.futures import ThreadPoolExecutor
from itertools import combinations
from pathlib import Path
from unittest.mock import patch

from knowledge import Knowledge, _Embedder


class KnowledgeTests(unittest.TestCase):
    def setUp(self):
        env = patch.dict(os.environ, {
            "LATTICE_EMBED_BASE_URL": "", "LATTICE_EMBED_MODEL": "", "LATTICE_EMBED_API_KEY": ""})
        env.start()
        self.addCleanup(env.stop)
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.path = Path(tmp.name) / "资料" / "knowledge.sqlite"
        self.k = Knowledge(self.path)
        self.addCleanup(self.k.close)
        self.a = self.k.create_base("工程资料")["id"]
        self.b = self.k.create_base("研究笔记")["id"]

    def test_identity_isolation_and_cascades(self):
        original = "星桥项目依赖检索服务。"
        doc = self.k.add_document(self.a, "项目资料.md", original)
        base = self.k.list_bases()[0]
        self.assertEqual((base["documents"], base["pages"], base["relations"]), (1, 1, 1))
        self.assertEqual(doc["id"], Knowledge(self.path).documents(self.a)[0]["id"])
        page_id = self.k.pages(self.a)[0]["id"]
        edge_id = self.k.graph(self.a)["edges"][0]["id"]
        self.k.edit_page(self.a, page_id, "检索服务版本 3")
        for function, args in (
                (self.k.document, (doc["id"],)),
                (self.k.delete_document, (doc["id"],)),
                (self.k.page, (page_id,)),
                (self.k.edit_page, (page_id, "非法修改")),
                (self.k.restore_page, (page_id, 1)),
                (self.k.delete_edge, (edge_id,)),
                (self.k.add_edge, ("星桥项目", "需要", "服务", doc["id"], "检索服务"))):
            with self.subTest(method=function.__name__), self.assertRaises(KeyError):
                function(self.b, *args)
        self.assertEqual(self.k.history(self.b, page_id), [])
        self.assertEqual(self.k.search([self.b], "检索服务"), [])
        self.assertEqual(self.k.search([], "检索服务"), [])
        self.assertEqual(self.k.search([self.a], "检索服务", []), [])
        self.assertEqual(self.k.document(self.a, doc["id"])["text"], original)
        self.k.delete_document(self.a, doc["id"])
        self.assertEqual(self.k.history(self.a, page_id), [])
        self.assertEqual(self.k.graph(self.a), {"nodes": [], "edges": []})
        self.assertEqual(self.k.search([self.a], "检索服务"), [])
        self.k.add_document(self.b, "草稿", original)
        self.k.delete_base(self.b)
        self.assertEqual(len(self.k.list_bases()), 1)
        db = sqlite3.connect(self.path)
        self.addCleanup(db.close)
        for table in ("documents", "pages", "revisions", "chunks", "edges"):
            self.assertEqual(db.execute(f"SELECT count(*) FROM {table}").fetchone()[0], 0)
        self.assertFalse(db.execute("PRAGMA foreign_key_check").fetchall())

    def test_all_seven_base_modes_and_conditional_embeddings(self):
        modes = ["rag", "wiki", "graph"]
        self.k.set_embedder(_Embedder({"url": "https://example.invalid/v1", "model": "test"}))
        with patch("knowledge.urllib.request.build_opener") as build:
            opened = build.return_value.open
            opened.side_effect = lambda *a, **kw: io.BytesIO(b'{"data":[{"index":0,"embedding":[1,0]}]}')
            for count in range(1, 4):
                for enabled in combinations(modes, count):
                    with self.subTest(modes=enabled):
                        opened.reset_mock()
                        base = self.k.create_base("-".join(enabled), list(reversed(enabled)))
                        self.assertEqual(base["modes"], list(enabled))
                        self.assertEqual(self.k.list_bases()[-1], base)
                        ident = base["id"]
                        doc = self.k.add_document(ident, "测试", "# 项目手册\n星桥项目依赖检索服务。")
                        self.assertEqual(doc["chunks"], int("rag" in enabled))
                        self.assertEqual(doc["pages"], int("wiki" in enabled))
                        self.assertEqual(doc["relations"], int("graph" in enabled))
                        self.assertEqual(opened.call_count, int("rag" in enabled))
                        hits = self.k.search([ident], "星桥项目")
                        self.assertEqual({h["mode"] for h in hits}, set(enabled))
                        self.assertEqual(opened.call_count, 2 * int("rag" in enabled))
                        if "rag" not in enabled:
                            self.assertFalse(self.k.search([ident], "星桥项目", ["rag"]))
                            with self.assertRaisesRegex(ValueError, "RAG"):
                                self.k.reindex_embeddings(ident)
                            opened.assert_not_called()

    def test_base_modes_validation_and_migration(self):
        full = ["rag", "wiki", "graph"]
        self.assertEqual(self.k.list_bases()[0]["modes"], full)
        for invalid in ([], ["other"], ["wiki", "wiki"], ["graph", []], {}, True, "rag"):
            with self.subTest(invalid=invalid):
                with self.assertRaises(ValueError):
                    self.k.create_base("无效", invalid)
                with self.assertRaises(ValueError):
                    self.k.set_modes(self.a, invalid)
        with self.assertRaises(ValueError):
            self.k.set_modes(self.a, None)
        with self.assertRaises(KeyError):
            self.k.set_modes("不存在", ["wiki"])
        self.k.add_document(self.a, "报告", "星桥项目使用数据库。")
        page = self.k.pages(self.a)[0]["id"]
        self.k.edit_page(self.a, page, "星桥项目上线")
        self.k.delete_edge(self.a, self.k.graph(self.a)["edges"][0]["id"])
        old_docs = self.k.documents(self.a)
        old_history = self.k.history(self.a, page)
        # Reproduce the previous schema with real pages, revisions and chunks.
        with sqlite3.connect(self.path) as db:
            db.execute("ALTER TABLE bases DROP COLUMN modes")
            db.execute("ALTER TABLE documents DROP COLUMN indexed_modes")
        db.close()
        with patch("knowledge.urllib.request.build_opener", side_effect=AssertionError("外部请求")):
            upgraded = Knowledge(self.path, {"url": "https://example.invalid/v1", "model": "test"})
            self.addCleanup(upgraded.close)
            self.assertEqual(upgraded.list_bases()[0]["modes"], full)
            upgraded.set_modes(self.a, ["graph"])
            upgraded.set_modes(self.a, full)
            self.assertEqual(upgraded.documents(self.a), old_docs)
            self.assertEqual(upgraded.history(self.a, page), old_history)
            self.assertFalse(upgraded.graph(self.a)["edges"])
            self.assertEqual(len(upgraded.search([self.a], "星桥")), 2)

    def test_modes_are_scoped_per_base_and_preserve_historical_citations(self):
        text = "星桥项目使用数据库。"
        original = self.k.add_document(self.a, "原文", text)
        self.k.add_document(self.b, "第二库", text)
        pid = self.k.pages(self.a)[0]["id"]
        edited = self.k.edit_page(self.a, pid, "星桥项目使用数据库 2.0。")
        old_versions = self.k.history(self.a, pid)
        self.k.delete_edge(self.a, self.k.graph(self.a)["edges"][0]["id"])
        manual = self.k.add_edge(self.a, "星桥项目", "存储于", "数据库", original["id"], text)
        self.k.set_modes(self.a, ["rag"])
        self.k.set_modes(self.b, ["graph"])
        self.assertFalse(self.k.pages(self.a))
        self.assertFalse(self.k.graph(self.a)["edges"])
        self.assertEqual(self.k.document(self.a, original["id"])["text"], text)
        self.assertEqual(self.k.page(self.a, pid), edited)
        self.assertEqual(self.k.history(self.a, pid), old_versions)
        for function, args in ((self.k.edit_page, (pid, "试验")), (self.k.restore_page, (pid, 1)),
                               (self.k.delete_edge, (manual["id"],)),
                               (self.k.add_edge, ("星桥", "使用", "数据库", original["id"], text))):
            with self.subTest(method=function.__name__), self.assertRaisesRegex(ValueError, "未启用"):
                function(self.a, *args)
        self.assertFalse(self.k.search([self.a, self.b], "星桥", ["wiki"]))
        self.assertEqual({(r["kb_id"], r["mode"]) for r in self.k.search([self.a, self.b], "星桥")},
                         {(self.a, "rag"), (self.b, "graph")})
        missed = self.k.add_document(self.a, "补充", "星桥项目调用应用服务。")
        mixed = self.k.search([self.a, self.b], "星桥", limit=2)
        self.assertEqual({h["mode"] for h in mixed}, {"graph", "rag"})
        full = ["rag", "wiki", "graph"]
        enabled = self.k.set_modes(self.a, full)
        self.assertEqual(enabled, self.k.list_bases()[0])
        self.assertEqual(enabled["pages"], 2)
        self.assertEqual(enabled["relations"], 2)
        self.assertEqual(self.k.history(self.a, pid), old_versions)
        self.assertEqual({p["doc_id"] for p in self.k.pages(self.a)}, {original["id"], missed["id"]})
        self.assertEqual({e["relation"] for e in self.k.graph(self.a)["edges"]}, {"存储于", "调用"})
        self.assertIn(manual["id"], {e["id"] for e in self.k.graph(self.a)["edges"]})
        self.assertEqual(self.k.set_modes(self.a, full), enabled)

    def test_rag_backfill_sends_only_missing_documents_and_rolls_back_on_failure(self):
        self.k.set_embedder(_Embedder({"url": "https://example.invalid/v1", "model": "test"}))
        full = ["rag", "wiki", "graph"]
        with patch("knowledge.urllib.request.build_opener") as build:
            opened = build.return_value.open
            success = lambda *a, **kw: io.BytesIO(b'{"data":[{"index":0,"embedding":[1,0]}]}')
            opened.side_effect = success
            self.k.add_document(self.a, "首份", "星桥项目使用数据库。")
            self.k.set_modes(self.a, ["wiki"])
            opened.reset_mock()
            self.k.add_document(self.a, "新增", "星桥项目调用应用服务。")
            self.assertEqual({h["mode"] for h in self.k.search([self.a], "星桥")}, {"wiki"})
            self.assertFalse(self.k.search([self.a], "星桥", ["rag"]))
            with self.assertRaisesRegex(ValueError, "RAG"):
                self.k.reindex_embeddings(self.a)
            opened.assert_not_called()
            opened.side_effect = OSError("连接失败")
            before = self.k.documents(self.a)
            with self.assertRaisesRegex(ValueError, "向量服务"):
                self.k.set_modes(self.a, full)
            self.assertEqual(self.k.list_bases()[0]["modes"], ["wiki"])
            self.assertEqual(self.k.documents(self.a), before)
            opened.side_effect = success
            opened.reset_mock()
            self.k.set_modes(self.a, full)
            self.assertEqual(opened.call_count, 1)
            self.assertEqual(json.loads(opened.call_args.args[0].data)["input"], ["星桥项目调用应用服务。"])
            self.assertEqual([d["chunks"] for d in self.k.documents(self.a)], [1, 1])
            self.k.set_modes(self.a, ["wiki"])
            self.k.set_modes(self.a, full)
            self.assertEqual(opened.call_count, 1)

    def test_wiki_heading_links_revisions(self):
        text = ("# 需求\r\n查看 [[检索服务]]。\r\n## 性能\r\n耗时 10ms。\r\n"
                "```python\r\n# 这是注释\r\n组件依赖缓存\r\n```\r\n## 存储\r\n使用嵌入式数据库。")
        d = self.k.add_document(self.a, "规格", text)
        self.assertEqual(self.k.graph(self.a)["edges"], [])
        first, performance, storage = self.k.pages(self.a)
        self.assertEqual(performance["heading_path"], "需求 / 性能")
        self.assertEqual(storage["title"], "存储")
        self.assertEqual(self.k.page(self.a, performance["id"])["links"][0]["title"], "需求")
        self.k.add_document(self.b, "检索服务", "其他库的页面")
        def linked():
            return {p["title"] for p in self.k.page(self.a, first["id"])["links"]}
        self.assertNotIn("检索服务", linked())
        linked_doc = self.k.add_document(self.a, "检索服务", "依赖项清单")
        self.assertIn("检索服务", linked())
        back = self.k.page(self.a, self.k.pages(self.a)[-1]["id"])
        self.assertEqual([link["id"] for link in back["links"]], [first["id"]])
        self.k.delete_document(self.a, linked_doc["id"])
        self.assertNotIn("检索服务", linked())
        page_id = performance["id"]
        snapshot = self.k.page(self.a, page_id)
        self.assertEqual(snapshot["version"], 1)
        self.assertEqual(self.k.edit_page(self.a, page_id, "新版响应 20ms")["version"], 2)
        self.assertEqual(self.k.edit_page(self.a, page_id, "新版响应 20ms")["version"], 2)
        self.assertTrue(self.k.search([self.a], "新版响应", ["wiki"]))
        self.assertFalse(self.k.search([self.a], "新版响应", ["rag"]))
        with self.assertRaises(KeyError):
            self.k.restore_page(self.a, page_id, 999)
        reverted = self.k.restore_page(self.a, page_id, 1)
        self.assertEqual(reverted["version"], 3)
        self.assertEqual(reverted["text"], snapshot["text"])
        self.assertEqual(self.k.document(self.a, d["id"])["text"], text)
        self.assertFalse(self.k.search([self.a], "新版响应", ["wiki"]))
        self.assertEqual([r["origin"] for r in self.k.history(self.a, page_id)],
                         ["restore", "edit", "import"])

    def test_wiki_detects_stale_edits_and_restores(self):
        self.k.add_document(self.a, "原文", "版本一")
        page = self.k.pages(self.a)[0]
        pid = page["id"]
        v2 = self.k.edit_page(self.a, pid, "版本二", page["version"])
        with self.assertRaisesRegex(ValueError, "新版本"):
            self.k.edit_page(self.a, pid, "过期编辑", page["version"])
        with self.assertRaisesRegex(ValueError, "新版本"):
            self.k.restore_page(self.a, pid, 1, page["version"])
        self.assertEqual(self.k.page(self.a, pid), v2)
        self.assertEqual(len(self.k.history(self.a, pid)), 2)
        v3 = self.k.restore_page(self.a, pid, 1, v2["version"])
        self.assertEqual(v3["text"], "版本一")
        self.assertEqual(v3["version"], 3)

    def test_relations_manual_evidence_and_neighbours(self):
        text = ("星桥项目 -> 依赖 -> 检索服务\n检索服务使用向量库。\n向量库 → 连接 → 磁盘\n"
                "平台不依赖其他组件。数据源依赖谁？\n星桥与归档库之间有映射。")
        d = self.k.add_document(self.a, "依赖表", text)
        self.assertEqual(d["relations"], 3)
        graph = self.k.graph(self.a, "星桥项目")
        self.assertEqual(set(graph["nodes"]), {"星桥项目", "检索服务"})
        self.assertEqual(set(self.k.graph(self.a, "星桥", 2)["nodes"]),
                         {"星桥项目", "检索服务", "向量库"})
        self.assertEqual(self.k.graph(self.a, "不存在"), {"nodes": [], "edges": []})
        for edge in self.k.graph(self.a)["edges"]:
            self.assertEqual(text[edge["start"]:edge["end"]], edge["evidence"])
        with self.assertRaises(ValueError):
            self.k.add_edge(self.a, "星桥项目", "映射", "归档库", d["id"], "不存在的引文")
        edge = self.k.add_edge(self.a, "星桥项目", "映射", "归档库", d["id"], "星桥与归档库之间有映射")
        self.assertEqual(edge["origin"], "manual")
        hit = self.k.search([self.a], "星桥 映射 归档库", ["graph"], 1)[0]
        self.assertEqual(hit["edge_id"], edge["id"])
        self.assertEqual(hit["evidence"], text[hit["start"]:hit["end"]])
        self.k.delete_edge(self.a, edge["id"])
        self.assertEqual(len(self.k.graph(self.a)["edges"]), 3)
        self.assertFalse(self.k.search([self.a], "归档库", ["graph"]))

    def test_rag_and_wiki_return_precise_excerpts_and_scope(self):
        text = ("🧭\n" + "常规文本。" * 220 + "温控标定值为 82°C。"
                + "参考附录。" * 280 + "MicroService依赖Redis。")
        with patch("knowledge.urllib.request.build_opener", side_effect=AssertionError("外部请求")):
            doc = self.k.add_document(self.a, "车间手册", text)
            self.k.add_document(self.b, "对照组", "另一份温控标定值为 30°C。")
            self.assertGreater(doc["chunks"], 3)
            hit = self.k.search([self.a], "温控标定值", ["rag"], limit=1)[0]
            self.assertIn("82°C", hit["text"])
            self.assertEqual(hit["text"], text[hit["start"]:hit["end"]])
            self.assertGreater(hit["bm25"], 0)
            self.assertGreater(hit["cosine"], 0)
            self.assertEqual(hit["doc_id"], doc["id"])
            self.assertNotIn("semantic", hit)
            wiki = self.k.search([self.a], "温控标定值", ["wiki"])[0]
            self.assertIn("82°C", wiki["text"])
            self.assertLessEqual(len(wiki["text"]), 720)
            both = self.k.search([self.a, self.b], "温控标定值", ["rag"])
            self.assertEqual({r["kb_id"] for r in both}, {self.a, self.b})
            mixed = self.k.search([self.a], "microservice", ["rag", "graph", "wiki"], 3)
            self.assertEqual({r["mode"] for r in mixed}, {"rag", "graph", "wiki"})
            json.dumps(mixed, allow_nan=False)

    def test_embeddings_opt_in_and_model_identity(self):
        env = {"LATTICE_EMBED_BASE_URL": "https://example.invalid/v1",
               "LATTICE_EMBED_MODEL": "local-test", "LATTICE_EMBED_API_KEY": "mock-key"}
        with patch.dict(os.environ, env), patch("knowledge.urllib.request.build_opener") as build:
            opened = build.return_value.open
            def encode(request, timeout):
                self.assertEqual(request.full_url, "https://example.invalid/v1/embeddings")
                self.assertEqual(request.get_header("Authorization"), "Bearer mock-key")
                self.assertEqual(request.get_header("User-agent"), "Lattice/0.6")
                items = json.loads(request.data)["input"]
                data = [{"index": i, "embedding": [1, 0] if "苹果" in t or "果实" in t else [0, 1]}
                        for i, t in enumerate(items)]
                return io.BytesIO(json.dumps({"data": data[::-1]}).encode())
            opened.side_effect = encode
            store = Knowledge(self.path)
            store.add_document(self.a, "词表", "# 苹果\n水果\n# 氧气\n气体")
            self.assertEqual(opened.call_count, 1)
            self.assertFalse(store.search([self.b], "果实", ["rag"]))
            self.assertFalse(store.search([self.a], "果实", ["wiki", "graph"]))
            self.assertEqual(opened.call_count, 1)
            results = store.search([self.a], "果实", ["rag"])
            self.assertEqual(len(results), 1)
            self.assertEqual(results[0]["semantic"], 1)
            self.assertIn("苹果", results[0]["text"])
            self.assertEqual(opened.call_count, 2)
            os.environ["LATTICE_EMBED_MODEL"] = "incompatible-test"
            changed = Knowledge(self.path)
            self.assertFalse(changed.search([self.a], "果实", ["rag"]))
            self.assertTrue(changed.search([self.a], "苹果", ["rag"]))
            self.assertEqual(opened.call_count, 2)
            old_pages = changed.pages(self.a)
            self.assertEqual(changed.reindex_embeddings(self.a)["chunks"], 2)
            self.assertEqual(changed.pages(self.a), old_pages)
            self.assertEqual(changed.search([self.a], "果实", ["rag"])[0]["semantic"], 1)
            opened.side_effect = lambda *args, **kwargs: io.BytesIO(b'{"data":[]}')
            with self.assertRaisesRegex(ValueError, "向量服务"):
                changed.add_document(self.a, "坏请求", "无效数据")
            self.assertEqual(len(changed.documents(self.a)), 1)

    def test_embedding_http_error_explains_disabled_key(self):
        key = "mock-local-embedding-secret"
        embedder = _Embedder({"url": "https://example.invalid/v1", "model": "mock", "api_key": key})
        raw = io.BytesIO(json.dumps({"code": "API_KEY_DISABLED", "message": key}).encode())
        error = HTTPError(embedder.url, 401, "Unauthorized", {}, raw)
        with patch("knowledge.urllib.request.build_opener") as build:
            build.return_value.open.side_effect = error
            with self.assertRaisesRegex(ValueError, "密钥已停用") as caught:
                embedder.encode(["本地测试"])
        self.assertIn("API_KEY_DISABLED", str(caught.exception))
        self.assertNotIn(key, str(caught.exception))
        self.assertTrue(raw.closed)

    def test_embedding_config_and_explicit_local_mode(self):
        env = {"LATTICE_EMBED_BASE_URL": "https://env.invalid/v1",
               "LATTICE_EMBED_MODEL": "env-test", "LATTICE_EMBED_API_KEY": "env-only"}
        with patch.dict(os.environ, env), patch("knowledge.urllib.request.build_opener") as build:
            self.assertEqual(_Embedder(None).key, "env-only")
            local = Knowledge(self.path, embedding={})
            self.addCleanup(local.close)
            self.assertIsNone(local._embedder.identity)
            self.assertEqual(local._embedder.key, "")
            local.add_document(self.a, "本地文档", "查询样本")
            self.assertTrue(local.search([self.a], "样本", ["rag"]))
            with self.assertRaisesRegex(ValueError, "配置向量"):
                local.reindex_embeddings(self.a)
            build.assert_not_called()
            config = {"url": "https://configured.invalid/v1/", "model": "custom"}
            explicit = Knowledge(self.path, embedding=config)
            self.addCleanup(explicit.close)
            self.assertEqual(explicit._embedder.url, "https://configured.invalid/v1/embeddings")
            self.assertEqual(explicit._embedder.model, "custom")
            self.assertEqual(explicit._embedder.key, "")
            self.assertEqual(_Embedder({**config, "api_key": "explicit"}).key, "explicit")
            for bad in ([], {"model": "missing-url"}, {"url": "https://missing-model.invalid"},
                        {**config, "url": "http://remote.invalid"}, {**config, "api_key": 3}):
                with self.subTest(config=bad), self.assertRaises(ValueError):
                    _Embedder(bad)
            with self.assertRaises(TypeError):
                local.set_embedder(None)

    def test_switch_during_embedding_keeps_operation_identity(self):
        first = _Embedder({"url": "https://example.invalid/v1", "model": "first"})
        second = _Embedder({"url": "https://example.invalid/v1", "model": "second"})
        offline = _Embedder({})
        db = sqlite3.connect(self.path)
        self.addCleanup(db.close)

        def encode(request, timeout):
            payload = json.loads(request.data)
            # Switch while the old provider is computing its response.
            self.k.set_embedder(second if payload["model"] == "first" else offline)
            return io.BytesIO(b'{"data":[{"index":0,"embedding":[1,0]}]}')

        def stored_id():
            return db.execute("SELECT embedding_id FROM chunks").fetchone()[0]

        with patch("knowledge.urllib.request.build_opener") as build:
            opened = build.return_value.open
            opened.side_effect = encode
            self.k.set_embedder(first)
            self.k.add_document(self.a, "样本", "苹果")
            self.assertEqual(stored_id(), first.identity)
            self.assertIs(self.k._embedder, second)
            self.k.reindex_embeddings(self.a)
            self.assertEqual(stored_id(), second.identity)
            self.assertIs(self.k._embedder, offline)
            self.assertFalse(self.k.search([self.a], "果实", ["rag"]))
            self.k.set_embedder(second)
            original_db = self.k._db

            def switch_before_read(*args, **kwargs):
                self.k.set_embedder(offline)
                return original_db(*args, **kwargs)

            with patch.object(self.k, "_db", side_effect=switch_before_read):
                hits = self.k.search([self.a], "果实", ["rag"])
            self.assertEqual(hits[0]["semantic"], 1)
            self.assertIs(self.k._embedder, offline)
            self.assertEqual(opened.call_count, 3)

    def test_malformed_inputs_and_concurrent_access(self):
        with self.assertRaises(ValueError):
            self.k.create_base(" 工程资料 ")
        for bad_text in ("", " ", None, "a\0b"):
            with self.subTest(bad_text=bad_text), self.assertRaises(ValueError):
                self.k.add_document(self.a, "文档", bad_text)
        with self.assertRaises(ValueError):
            self.k.search([self.a], "查询", ["未知模式"])
        with self.assertRaises(ValueError):
            self.k.search([self.a], "查询", ["rag"], 0)
        with ThreadPoolExecutor(4) as pool:
            docs = list(pool.map(lambda i: self.k.add_document(
                self.a, str(i), f"车间组件{i}依赖机组{i}。"), range(12)))
            self.assertEqual(len({d["id"] for d in docs}), 12)
            page_id = self.k.pages(self.a)[0]["id"]
            pages = list(pool.map(lambda i: self.k.edit_page(self.a, page_id, str(i)), range(12)))
            self.assertEqual(sorted(p["version"] for p in pages), list(range(2, 14)))
        self.assertEqual(self.k.list_bases()[0]["relations"], 12)
        self.assertEqual(len(self.k.history(self.a, page_id)), 13)


if __name__ == "__main__":
    unittest.main()
