"""End-to-end checks for isolated Python workers and parent Agent calls."""

import json
import os
from pathlib import Path
import threading
import time
import unittest
from unittest.mock import patch

import workflow


class WorkflowTest(unittest.TestCase):
    def setUp(self):
        self.steps, self.calls, self.logs = [], [], []

    def ask(self, agent, prompt):
        self.calls.append((agent, prompt))
        return f"{agent}({prompt})"

    def emit(self, kind, data):
        self.assertIn(kind, ("step", "log"))
        (self.logs if kind == "log" else self.steps).append(data)

    def execute(self, script, question="资料", **kwargs):
        return workflow.run(script, question, kwargs.pop("ask", self.ask), self.emit, **kwargs)

    def test_literal_agent_search_index(self):
        script = r'''
raise AssertionError("索引不应执行脚本")
# ask("注释", question)
draft = ask(' 资料助手 ', question)
if draft:
    review = ask(prompt=draft, agent="ab123")
result = ask("复核", question)
ask("资料助手", question)
ask(agent_name, question)
helper.ask("其他方法", question)
ask("\ud800", question)
'''
        self.assertEqual(workflow.agent_refs(script), ("资料助手", "ab123", "复核"))
        self.assertEqual(workflow.agent_refs("if"), ())
        self.assertEqual(workflow.agent_refs('result = "ask(123)"'), ())

    def test_parallel_script_syntax_serial_calls_and_logs(self):
        script = '''
print("处理", question)
source = ask("研究员", question)
if source:
    notes = [ask(name, source) for name in ("核对", "提纲")]
    result = "\\n".join(notes)
print("结束", end="")
'''
        self.assertEqual(self.execute(script), "核对(研究员(资料))\n提纲(研究员(资料))")
        self.assertEqual(self.calls, [("研究员", "资料"), ("核对", "研究员(资料)"), ("提纲", "研究员(资料)")])
        self.assertEqual(self.steps[1], {"agent": "核对", "input": "研究员(资料)", "output": "核对(研究员(资料))"})
        self.assertEqual(self.logs, ["处理 资料", "结束"])

    def test_errors_and_retry(self):
        def retry(agent, prompt):
            self.calls.append((agent, prompt))
            if len(self.calls) == 1:
                raise ValueError("模型忙")
            return "成功"

        script = '''
for attempt in range(2):
    try:
        result = ask("编辑", question)
        break
    except RuntimeError as e:
        print(e)
'''
        self.assertEqual(self.execute(script, ask=retry), "成功")
        self.assertEqual(self.logs, ["模型忙"])
        self.assertIn("模型忙", self.steps[0]["output"])
        self.assertEqual(self.steps[1]["output"], "成功")
        with self.assertRaisesRegex(RuntimeError, "第 2 行.*ZeroDivisionError"):
            self.execute("a = 1\nresult = 1 / 0")
        with self.assertRaisesRegex(RuntimeError, "第 1 行.*SyntaxError"):
            self.execute("if")
        with self.assertRaisesRegex(RuntimeError, "赋给 result"):
            self.execute("print('无返回值')")
        with self.assertRaisesRegex(RuntimeError, "赋给 result"):
            self.execute("result = 8")
        with self.assertRaisesRegex(RuntimeError, "提问"):
            self.execute("result = ask('甲', '')")

    def test_directory_and_environment(self):
        script = '''
import json, os, sys
with open("temp.txt", "w", encoding="utf-8") as f:
    f.write(question)
result = json.dumps([os.getcwd(), "LATTICE_API_KEY" in os.environ, sys.flags.isolated,
                     sys.flags.utf8_mode, sys.stdin.read()])
'''
        with patch.dict(os.environ, LATTICE_API_KEY="example"):
            cwd, inherited, isolated, utf8, stdin = json.loads(self.execute(script))
        self.assertNotEqual(cwd, os.getcwd())
        self.assertFalse(Path(cwd).exists())
        self.assertFalse(inherited)
        self.assertEqual((isolated, utf8, stdin), (1, 1, ""))
        self.assertEqual(self.calls, [])

    def test_large_communication(self):
        question = "中文问答" * 30_000
        result = self.execute("result = ask('甲', question)", question)
        self.assertEqual(result, f"甲({question})")

    def test_timeout_and_cancel(self):
        with self.assertRaisesRegex(RuntimeError, "取消"):
            self.execute("result = 'none'", cancelled=lambda: True)
        start = time.monotonic()
        with self.assertRaisesRegex(RuntimeError, "超时"):
            self.execute("while True:\n    pass", timeout=0.4)
        self.assertLess(time.monotonic() - start, 5)
        with self.assertRaisesRegex(RuntimeError, "取消"):
            self.execute("print('运行中')\nwhile True:\n    pass", cancelled=lambda: bool(self.logs))
        self.assertEqual(self.logs, ["运行中"])

    def test_cancel_inside_ask(self):
        called = threading.Event()
        terminated = threading.Event()

        def wait_model(agent, prompt):
            called.set()
            while not workflow.stopped():
                time.sleep(0.01)
            terminated.set()
            return "取消后不可见"

        with self.assertRaisesRegex(RuntimeError, "取消"):
            self.execute("result = ask('搜索', question)", ask=wait_model, cancelled=called.is_set, timeout=5)
        self.assertTrue(terminated.wait(1))
        self.assertEqual(self.steps, [])
        self.assertFalse(workflow.stopped())

    def test_steps_and_log_limits(self):
        with self.assertRaisesRegex(RuntimeError, "100 步"):
            self.execute("for _ in range(120):\n    result=ask('甲', question)")
        self.assertEqual(len(self.steps), 100)
        self.assertEqual(self.execute("print('字' * 160000)\nresult='完毕'"), "完毕")
        self.assertIn("日志已达上限", self.logs[-1])

    def test_early_exit(self):
        with self.assertRaisesRegex(RuntimeError, "子进程"):
            self.execute("import os\nos._exit(1)")


if __name__ == "__main__":
    unittest.main()
