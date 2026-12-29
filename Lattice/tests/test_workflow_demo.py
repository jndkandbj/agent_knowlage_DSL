"""采购工作流四步串联演示 8 项验证。"""
import json
import os
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
import procurement_case as pc
from desk import Desk, Job


class WorkflowDemoTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.desk = Desk(self.tmp.name)
        self.desk.call("case_seed", {})
        self.prompts = []

        def fake_complete(agent, model, prompt, job, **kw):
            self.prompts.append((agent["name"], prompt, list(agent.get("child_agent_ids", []))))
            if agent["name"] == "采购编排 Agent":
                # 模型故意给错 decision，确定性规则须覆盖
                return json.dumps({"selected_supplier": "恒力工业", "total": 99999,
                                   "needs_approval": True}, ensure_ascii=False), []
            return f"{agent['name']}结果", []
        self.desk.complete = fake_complete

    def tearDown(self):
        self.desk.close()
        self.tmp.cleanup()

    def run_flow(self, resume_id=None, retry=False):
        flow = self.desk.db.get("flow", "demo-procurement-flow")
        d = dict(id=flow["id"], script=flow["script"], question=flow["question"], confirmed=True)
        if resume_id:
            d.update(resume_id=resume_id, retry_uncertain=retry)
        return self.desk.run_flow(d, Job())

    def test_01_four_steps_order(self):
        self.run_flow()
        self.assertEqual([p[0] for p in self.prompts],
                         ["报价抽取 Agent", "知识核价 Agent", "比价复核 Agent", "采购编排 Agent"])
        self.assertEqual(self.prompts[-1][2], [])  # 编排只汇总不派活

    def test_02_variable_passing(self):
        self.run_flow()
        self.assertIn("MAT-001", self.prompts[0][1])
        self.assertIn("报价抽取 Agent结果", self.prompts[1][1])
        self.assertIn("知识核价 Agent结果", self.prompts[2][1])
        self.assertIn("比价复核 Agent结果", self.prompts[3][1])

    def test_03_step_events(self):
        out = self.run_flow()
        run = self.desk.db.get("run", out["id"])
        starts = [d for k, d in run["events"] if k == "step_start"]
        ends = [d for k, d in run["events"] if k == "step_end"]
        self.assertEqual([d["index"] for d in starts], [1, 2, 3, 4])
        self.assertEqual([d["status"] for d in ends], ["done"] * 4)
        self.assertTrue(all("elapsed_ms" in d and d["input_summary"] for d in ends))
        self.assertEqual(len(run["planned_steps"]), 4)

    def test_04_failure_and_resume(self):
        orig = self.desk.complete
        calls = {"n": 0}

        def flaky(agent, model, prompt, job, **kw):
            calls["n"] += 1
            if agent["name"] == "比价复核 Agent" and calls["n"] <= 3:
                raise RuntimeError("模拟复核失败")
            return orig(agent, model, prompt, job, **kw)
        self.desk.complete = flaky
        with self.assertRaises(Exception):
            self.run_flow()
        failed = [r for r in self.desk.db.all("run") if r["status"] == "error"][0]
        ends = [d for k, d in failed["events"] if k == "step_end"]
        self.assertEqual(ends[-1]["status"], "error")
        self.assertEqual(len(failed["planned_steps"]), 4)  # 后续未执行可定位
        out = self.run_flow(resume_id=failed["id"], retry=True)
        self.assertIn("瑞明科技", out["result"])

    def test_05_idempotent_archive(self):
        self.run_flow()
        self.run_flow()
        self.desk.call("case_run", {})
        cases = self.desk.db.all("procurement_case")
        self.assertEqual(len(cases), 1)
        self.assertTrue(cases[0]["input_hash"])
        self.assertTrue(cases[0]["id"].endswith(cases[0]["input_hash"][:16]))

    def test_06_rules_override_model(self):
        out = self.run_flow()
        result = json.loads(out["result"])
        self.assertEqual(result["selected_supplier"], "瑞明科技")
        self.assertEqual(result["total"], 12450)
        self.assertFalse(result["needs_approval"])
        self.assertEqual(result["decision_source"], "deterministic_rules")

    def test_07_eval_24_regression(self):
        report = self.desk.call("eval_run", {"sync": True})
        self.assertEqual(report["cases"], 24)
        self.assertTrue(report["passed"])

    def test_08_mode_label_and_seed_upgrade(self):
        flow = self.desk.db.get("flow", "demo-procurement-flow")
        flow["script"] = 'result = ask("采购编排 Agent", question)'
        self.desk.db.put("flow", flow)
        self.desk.call("case_seed", {})  # 幂等升级演示脚本
        upgraded = self.desk.db.get("flow", "demo-procurement-flow")
        self.assertEqual(upgraded["script"], pc.WORKFLOW_SCRIPT)
        out = self.run_flow()
        run = self.desk.db.get("run", out["id"])
        self.assertEqual(run["mode"], "offline")
        self.assertEqual(json.loads(out["result"])["mode"], "offline")


if __name__ == "__main__":
    unittest.main()
