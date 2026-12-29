import os, sys, tempfile, time, unittest
sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
from app import server_config, Api
from desk import Desk, Job, redact


class ConfigTest(unittest.TestCase):
    def test_defaults(self):
        c = server_config({})
        self.assertEqual((c["host"], c["port"]), ("127.0.0.1", 0))

    def test_non_loopback_requires_token_and_origin(self):
        with self.assertRaises(ValueError):
            server_config({"LATTICE_HOST": "0.0.0.0"})
        with self.assertRaises(ValueError):
            server_config({"LATTICE_HOST": "0.0.0.0", "LATTICE_ADMIN_TOKEN": "x" * 32})
        c = server_config({"LATTICE_HOST": "0.0.0.0", "LATTICE_ADMIN_TOKEN": "x" * 32,
                           "LATTICE_PUBLIC_ORIGIN": "https://lattice.example.com"})
        self.assertEqual(c["public_origin"], "https://lattice.example.com")

    def test_http_public_rejected_unless_allowed(self):
        env = {"LATTICE_HOST": "0.0.0.0", "LATTICE_ADMIN_TOKEN": "x" * 32,
               "LATTICE_PUBLIC_ORIGIN": "http://example.com"}
        with self.assertRaises(ValueError):
            server_config(env)
        server_config(dict(env, LATTICE_ALLOW_HTTP_PUBLIC_ORIGIN="1"))

    def test_short_token_rejected(self):
        with self.assertRaises(ValueError):
            server_config({"LATTICE_ADMIN_TOKEN": "short"})


class DeskFeaturesTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.desk = Desk(self.tmp.name)

    def tearDown(self):
        self.desk.close(); self.tmp.cleanup()

    def test_demo_seed_idempotent_and_reset(self):
        self.assertTrue(self.desk.call("demo_seed", {})["created"])
        self.assertFalse(self.desk.call("demo_seed", {})["created"])
        with self.assertRaises(ValueError):
            self.desk.call("demo_reset", {})
        self.assertTrue(self.desk.call("demo_reset", {"confirm": "RESET_DEMO"})["reset"])
        self.assertFalse(self.desk.call("demo_status", {})["seeded"])
        # 遗留示例不动
        self.assertTrue(any("示例" in b["name"] for b in self.desk.kb.list_bases()))

    def test_demo_reset_with_backup_manager(self):
        # 回归：带真实备份管理器时，demo_reset 经 Desk.call 的 operation
        # 包装进入，快照独占锁不应把自身误判为忙碌。
        from pathlib import Path
        from data_safety import Backups
        with tempfile.TemporaryDirectory() as tmp:
            home = Path(tmp) / "data"
            desk = Desk(home, data_manager=Backups(home))
            try:
                self.assertTrue(desk.call("demo_seed", {})["created"])
                self.assertTrue(desk.call("demo_reset", {"confirm": "RESET_DEMO"})["reset"])
                self.assertFalse(desk.call("demo_status", {})["seeded"])
                self.assertTrue(any("示例" in b["name"] for b in desk.kb.list_bases()))
            finally:
                desk.close()

    def test_setup_status_and_env_key(self):
        st = self.desk.call("setup_status", {})
        self.assertTrue(st["needs_setup"])
        if os.name != "nt":
            with self.assertRaises(ValueError):
                self.desk.call("save_model", dict(name="m", provider="openai", type="chat",
                               model="x", url="https://example.com/v1", api_key="plain"))
            self.desk.call("save_model", dict(name="m2", provider="openai", type="chat",
                           model="deepseek-chat", url="https://api.deepseek.com/v1", api_key_env="TEST_LATTICE_KEY_MISSING"))
            st = self.desk.call("setup_status", {})
            self.assertIn("TEST_LATTICE_KEY_MISSING", st["reason"])
            self.assertIn("只能离线演示", st["reason"])
            os.environ["TEST_LATTICE_KEY"] = "env-secret"
            try:
                self.desk.call("save_model", dict(name="m", provider="openai", type="chat",
                               model="x", url="https://example.com/v1", api_key_env="TEST_LATTICE_KEY"))
                st = self.desk.call("setup_status", {})
                self.assertFalse(st["needs_setup"])
                self.assertNotIn("env-secret", str(st))
                self.desk.call("case_seed", {})
                orch = self.desk.db.get("agent", "demo-procurement-orchestrator")
                self.assertNotEqual(orch["model_id"], "local")
            finally:
                del os.environ["TEST_LATTICE_KEY"]

    def test_demo_agent_binds_both_knowledge_bases(self):
        self.desk.call("demo_seed", {})
        self.desk.call("case_seed", {})
        agent = self.desk.db.get("agent", "demo-agent")
        names = {b["id"]: b["name"] for b in self.desk.kb.list_bases()}
        bound = {names[k] for k in agent["kb_ids"]}
        self.assertIn("演示 · 企业知识库", bound)
        self.assertIn("案例 · 华桥制造采购", bound)

    def test_replay_pagination_redact_retention(self):
        self.desk.call("demo_seed", {})
        lst = self.desk.call("replay_list", {"page": 1, "page_size": 1})
        self.assertEqual((lst["total"], len(lst["items"]), lst["retention_days"]), (2, 1, 3))
        det = self.desk.call("replay_detail", {"kind": "chat_run", "id": "demo-chat-run"})
        self.assertTrue(det["approval_history_available"])
        self.assertEqual(redact({"api_key": "k", "nested": {"token": "t"}}),
                         {"api_key": "***", "nested": {"token": "***"}})
        old = int(time.time() * 1000) - 4 * 24 * 3600 * 1000
        self.desk.db.put("chat_run", dict(id="old-run", status="done", started=old, ended=old, events=[]))
        self.assertGreaterEqual(self.desk.cleanup_replays(), 1)
        self.assertEqual(self.desk.db.get("chat_run", "old-run", True), {})

    def test_approval_callback(self):
        job = Job(); seen = []
        job.on_approval = lambda n, d, ok: seen.append((n, ok))
        import threading, time
        def answer():
            for _ in range(100):
                if job.pending:
                    job.respond(job.pending["id"], True); return
                time.sleep(0.01)
        threading.Thread(target=answer, daemon=True).start()
        self.assertTrue(job.approve("t", {}))
        self.assertEqual(seen, [("t", True)])


if __name__ == "__main__":
    unittest.main()
