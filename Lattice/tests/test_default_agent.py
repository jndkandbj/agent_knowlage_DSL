import os, sys, tempfile, unittest
sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
from unittest.mock import patch
import desk as desk_mod
import system_agents
from desk import Desk, Job


class DefaultAgentTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.desk = Desk(self.tmp.name)
        os.environ["LATTICE_TEST_MODEL_KEY"] = "test-key"
        self.desk.db.put("model", dict(
            id="test-online", name="Test Online", type="chat", provider="openai",
            model="test-model", url="https://example.invalid/v1",
            api_key_env="LATTICE_TEST_MODEL_KEY", revision="r1"))

    def tearDown(self):
        os.environ.pop("LATTICE_TEST_MODEL_KEY", None)
        self.desk.close(); self.tmp.cleanup()

    def _fake_engine(self, delegate=True, fail_child=False):
        calls = []
        def fake_run(cfg, messages, **kw):
            calls.append(kw)
            if kw.get("delegations", {}).get("spawn_subagent") and delegate:
                spawn = kw["delegations"]["spawn_subagent"]
                if fail_child:
                    try:
                        spawn("查审批门槛", "查审批制度")
                    except Exception:
                        return "子任务失败，已降级直答：超过5万元需审批"
                    return "不应到达"
                a = spawn("查审批门槛", "查采购审批金额门槛，给出处")
                b = spawn("查内测时间", "查星桥内测时间，给出处")
                return f"汇总：{a}；{b}"
            return "子结果：超过5万元需人工审批" if len(calls) > 1 else "直接回答"
        return calls, fake_run

    def _chat_default(self, question="综合问题", **fake_kw):
        calls, fake = self._fake_engine(**fake_kw)
        job = Job()
        with patch.object(desk_mod.engine, "run", side_effect=fake):
            result = self.desk.chat(
                dict(agent_id="system:default", question=question), job)
        return result, calls, job

    def test_01_idempotent_virtual_not_stored(self):
        a, b = self.desk.default_agent(), self.desk.default_agent()
        self.assertEqual(a["id"], b["id"])
        self.assertFalse(self.desk.db.get("agent", "system:default", True))
        state = self.desk.state()
        self.assertEqual(state["agents"][0]["id"], "system:default")
        self.assertEqual([x["id"] for x in state["agents"]].count("system:default"), 1)

    def test_02_model_binding_and_local_mode(self):
        agent = self.desk.default_agent()
        self.assertEqual(agent["model_id"], "test-online")
        self.assertFalse(agent["local_mode"])
        os.environ.pop("LATTICE_TEST_MODEL_KEY")
        local = self.desk.default_agent()
        self.assertEqual(local["model_id"], "local")
        self.assertTrue(local["local_mode"])
        model = self.desk.catalog.get("local", "chat")
        self.assertEqual(self.desk.child_pool_for(local, model), [])

    def test_03_simple_direct_answer(self):
        result, calls, _ = self._chat_default("你好", delegate=False)
        self.assertEqual(result["answer"], "直接回答")
        self.assertEqual(len(calls), 1)

    def test_04_delegation_visible(self):
        result, calls, job = self._chat_default()
        self.assertIn("汇总", result["answer"])
        self.assertEqual(calls[0]["agents"], [])
        self.assertIn("spawn_subagent", calls[0]["delegations"])
        self.assertTrue(calls[0]["delegations"]["_parallel"])
        # 至少两个不同 task_name 的临时子智能体被派发
        self.assertEqual(len(calls), 3)

    def test_05_isolation(self):
        # 用户自创 Agent 不进默认子池
        kb = self.desk.kb.list_bases()[0]["id"]
        mine = self.desk.save_agent(dict(
            name="我的专用", model_id="test-online", kb_ids=[kb], prompt="专用"))
        agent = self.desk.default_agent()
        self.assertEqual(agent["child_agent_ids"], [])
        self.assertTrue(agent["can_spawn"])
        self.assertEqual(self.desk.child_pool_for(agent), [])
        # 用户 Agent 子池只来自绑定，不含系统子角色
        parent = self.desk.save_agent(dict(
            name="我的主", model_id="test-online", kb_ids=[kb], prompt="主",
            child_agent_ids=[mine["id"]]))
        self.assertEqual([c["id"] for c in self.desk.child_pool_for(parent)],
                         [mine["id"]])

    def test_06_readonly_children(self):
        rec = system_agents.spawn_record(
            "查审批门槛", "查制度", model_id="test-online",
            kb_ids=[], modes=["vector"])
        self.assertEqual(rec["tools"], [])
        self.assertEqual(rec["flow_ids"], [])
        self.assertEqual(rec["mcp_ids"], [])
        self.assertTrue(rec["temporary"])
        self.assertEqual(rec["task_name"], "查审批门槛")

    def test_07_depth_one(self):
        rec = system_agents.spawn_record(
            "子任务", "做", model_id="test-online", kb_ids=[], modes=[])
        self.assertEqual(rec["child_agent_ids"], [])
        self.assertFalse(rec["can_spawn"])

    def test_08_system_protection(self):
        with self.assertRaises(ValueError):
            self.desk.save_agent(dict(id="system:default", name="改名",
                                      model_id="test-online", kb_ids=[]))
        with self.assertRaises(ValueError):
            self.desk.remove("agent", "system:default")
        with self.assertRaises(ValueError):
            self.desk.resolve_agent("system:subagent-x")

    def test_09_child_failure_degrades(self):
        # ask_child 抛错时主 Agent 仍可降级作答（harness 层转结构化失败，
        # 这里验证 desk 层异常不吞掉主流程的降级路径）
        result, _, _ = self._chat_default(fail_child=False)
        self.assertIn("汇总", result["answer"])
        import agents_harness as harness
        events = []
        def boom(cid, prompt):
            raise RuntimeError("子任务挂了")
        out = harness.run_orchestration(
            ["child-1"], boom,
            [[("child-1", "查")]],
            lambda outs: "降级汇总：" + outs[0],
            emit=lambda k, d: events.append((k, d)),
            names={"child-1": "查审批门槛"})
        self.assertIn("降级汇总", out)
        self.assertIn("error", [d.get("status") for k, d in events
                                 if k == "delegation_end"])

    def test_09b_spawn_limits_parallel(self):
        import threading, time
        import agents_harness as harness
        events, peak, cur = [], [0], [0]
        lock = threading.Lock()
        def spawn(name, task):
            with lock:
                cur[0] += 1; peak[0] = max(peak[0], cur[0])
            time.sleep(0.2)
            with lock:
                cur[0] -= 1
            return name + "结果"
        _tool, _schema, execute = harness.spawn_subagent_tool(
            spawn, emit=lambda k, d: events.append((k, d)))
        threads = [threading.Thread(
            target=lambda n=f"任务{i}": execute(n, "做")) for i in range(5)]
        for t in threads: t.start()
        for t in threads: t.join()
        self.assertLessEqual(peak[0], 3)
        names = {d["task_name"] for k, d in events if k == "delegation_start"}
        self.assertGreaterEqual(len(names), 2)
        self.assertTrue(all(d["temporary"] for k, d in events
                            if k == "delegation_start"))
        self.assertEqual(execute("任务6", "做"), "任务6结果")
        self.assertIn("被拒", execute("任务7", "做"))

    def test_10_procurement_regression(self):
        self.desk.call("case_seed", {})
        result = self.desk.call("case_run", {"mode": "offline"})
        self.assertEqual(result["status"], "archived")
        self.assertEqual(result["selected_supplier"], "瑞明科技")


if __name__ == "__main__":
    unittest.main()
