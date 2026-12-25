"""Offline protocol and tool integration checks. No real API calls or user projects."""

import json
from contextlib import contextmanager
import os
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from unittest.mock import patch

import engine


MESSAGE = [{"role": "system", "content": "系统"}, {"role": "user", "content": "你好"}]
TOKEN = "test-private-123"


def response(body, status=200, **headers):
    if isinstance(body, list):
        raw = ": ping\n\n" + "".join("data: " + json.dumps(v) + "\r\n\r\n" for v in body)
        raw += "data: [DONE]\n\n"
        kind = "text/event-stream"
    else:
        raw = json.dumps(body)
        kind = "application/json; charset=utf-8"
    return status, {"Content-Type": kind, **headers}, raw.encode("utf-8")


def delta(content=None, reason=None, **extra):
    return {"choices": [{"delta": {"content": content, **extra}, "finish_reason": reason}]}


def action(*calls):
    values = [{"id": f"call{i}", "function": {"name": name, "arguments": json.dumps(args)}}
              for i, (name, args) in enumerate(calls)]
    return response([delta(tool_calls=values, reason="tool_calls")])


def final(content="完成"):
    return response({"choices": [{"message": {"content": content}}]})


@contextmanager
def fake_model(*responses, provider="openai", delay=0):
    records = []

    class Handler(BaseHTTPRequestHandler):
        def do_POST(self):
            index = len(records)
            payload = self.rfile.read(int(self.headers.get("Content-Length")))
            records.append((self.path, self.headers, json.loads(payload)))
            if index >= len(responses):
                self.send_error(500)
                return
            if delay:
                time.sleep(delay)
            code, headers, data = responses[index]
            try:
                self.send_response(code)
                for key, value in headers.items():
                    self.send_header(key, value)
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)
            except OSError:
                pass

        def log_message(self, *args):
            pass

    with ThreadingHTTPServer(("127.0.0.1", 0), Handler) as http:
        runner = threading.Thread(target=http.serve_forever, kwargs={"poll_interval": 0.01}, daemon=True)
        runner.start()
        try:
            yield ({"model": "test-model", "api_key": TOKEN, "provider": provider,
                    "url": f"http://127.0.0.1:{http.server_port}"}, records)
        finally:
            http.shutdown()
            runner.join()


class EngineTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        self.project = str(self.root)
        self.events = []
        self.approved = []

    def emit(self, kind, data):
        self.events.append((kind, data))

    def approve(self, name, details):
        self.approved.append((name, details))
        return True

    def simulate(self, calls, tools, **kwargs):
        with fake_model(action(*calls), final()) as (config, records):
            text = engine.run(config, MESSAGE, project=self.project, tools=tools,
                              emit=self.emit, **kwargs)
            self.assertEqual(text, "完成")
            return [row["content"] for row in records[-1][2]["messages"] if row["role"] == "tool"]

    def test_openai_stream_and_context(self):
        frames = [delta(reasoning_content="不可见"), delta("你"), delta("好", reason="stop")]
        history = MESSAGE + [{"role": "assistant", "content": "历史"}, {"role": "user", "content": "后续"}]
        with fake_model(response(frames)) as (config, records):
            self.assertEqual(engine.run(config, history, emit=self.emit), "你好")
        self.assertEqual([e for e in self.events if e[0] == 'delta'], [("delta", "你"), ("delta", "好")])
        self.assertFalse(next(v for k, v in self.events if k == 'usage')['reported'])
        path, headers, body = records[0]
        self.assertEqual(path, "/v1/chat/completions")
        self.assertEqual(headers["Authorization"], "Bearer " + TOKEN)
        self.assertEqual(headers["User-Agent"], "Lattice/0.6")
        self.assertNotIn("tools", body)
        self.assertEqual(body["messages"], history)

    def test_split_arguments_and_hidden_reasoning(self):
        (self.root / "a.txt").write_text("线索", encoding="utf-8")
        frames = [
            delta("先查看。", reasoning_content="内部中间数据", tool_calls=[
                {"index": 0, "id": "call", "function": {"name": "read_file", "arguments": '{"pa'}}]),
            delta(tool_calls=[{"index": 0, "function": {"arguments": 'th":"a.txt"}'}}], reason="tool_calls"),
        ]
        with fake_model(response(frames), final("完成。")) as (config, records):
            answer = engine.run(config, MESSAGE, project=self.project, tools=["read"], emit=self.emit)
        self.assertEqual(answer, "先查看。\n\n完成。")
        self.assertEqual("".join(data for k, data in self.events if k == "delta"), answer)
        self.assertNotIn("内部中间数据", repr(self.events))
        from file_changes import digest
        self.assertEqual(records[-1][2]["messages"][-1]["content"],
                         "文件 SHA256 " + digest((self.root / "a.txt").read_bytes()) + "\n\n线索")
        self.assertEqual(records[-1][2]["messages"][-2]["reasoning_content"], "内部中间数据")

    def test_anthropic_native_tools(self):
        ask = [
            {"type": "content_block_start", "index": 0,
             "content_block": {"type": "tool_use", "name": "list_files", "id": "A", "input": {}}},
            {"type": "content_block_delta", "index": 0,
             "delta": {"type": "input_json_delta", "partial_json": '{"path":"."}'}},
            {"type": "message_stop"},
        ]
        answer = [
            {"type": "content_block_start", "index": 0, "content_block": {"type": "text", "text": ""}},
            {"type": "content_block_delta", "index": 0, "delta": {"type": "text_delta", "text": "空"}},
            {"type": "message_stop"},
        ]
        with fake_model(response(ask), response(answer), provider="anthropic") as (cfg, records):
            self.assertEqual(engine.run(cfg, MESSAGE, project=self.project, tools=["read"]), "空")
        path, headers, body = records[0]
        self.assertEqual(path, "/v1/messages")
        self.assertEqual(headers["x-api-key"], TOKEN)
        self.assertEqual(body["system"], "系统")
        self.assertEqual(body["messages"], MESSAGE[1:])
        self.assertIn("input_schema", body["tools"][0])
        result = records[-1][2]["messages"][-1]["content"][0]
        self.assertEqual((result["type"], result["tool_use_id"], result["content"]), ("tool_result", "A", "空目录"))

    def test_gemini_native_tools_and_signature(self):
        def frame(*parts):
            return {"candidates": [{"content": {"parts": parts}, "finishReason": "STOP"}]}
        signature = {"thoughtSignature": "opaque",
                     "functionCall": {"id": "id1", "name": "list_files", "args": {"path": "."}}}
        answer = frame({"text": "不可见", "thought": True}, {"text": "结束"})
        with fake_model(response([frame(signature)]), response([answer]), provider="gemini") as (cfg, records):
            self.assertEqual(engine.run(cfg, MESSAGE, project=self.project, tools=["read"]), "结束")
        path, headers, body = records[0]
        self.assertEqual(path, "/v1beta/models/test-model:streamGenerateContent?alt=sse")
        self.assertEqual(headers["x-goog-api-key"], TOKEN)
        self.assertEqual(body["systemInstruction"]["parts"][0]["text"], "系统")
        turns = records[-1][2]["contents"]
        self.assertEqual(turns[-2]["parts"][0], signature)
        self.assertEqual(turns[-1]["parts"][0]["functionResponse"]["id"], "id1")

    def test_model_error_secret_and_redirect(self):
        with fake_model(response({"message": TOKEN}, 401)) as (cfg, records):
            with self.assertRaisesRegex(RuntimeError, "401") as caught:
                engine.run(cfg, MESSAGE)
            self.assertNotIn(TOKEN, str(caught.exception))
        with fake_model(response({}, 302, Location="/different")) as (cfg, records):
            with self.assertRaisesRegex(RuntimeError, "302"):
                engine.run(cfg, MESSAGE)
            self.assertEqual(len(records), 1)
        for url in ("http://model.example/v1", "https://user:pass@model.example", "https://foo/?q=123",
                    "file:///demo", "https://bad port/v1", "http://127.0.0.1.invalid"):
            with self.assertRaises(ValueError):
                engine.run({"url": url, "model": "test"}, MESSAGE)

    def test_model_error_explains_disabled_key_and_redacts_details(self):
        payload = {"error": {"code": "API_KEY_DISABLED", "message": "disabled " + TOKEN}}
        with fake_model(response(payload, 401)) as (cfg, records):
            with self.assertRaisesRegex(RuntimeError, "密钥已停用") as caught:
                engine.run(cfg, MESSAGE)
            self.assertIn("API_KEY_DISABLED", str(caught.exception))
            self.assertNotIn(TOKEN, str(caught.exception))

    def test_partial_stream_cannot_launch_actions(self):
        call = {"function": {"name": "write_file", "arguments": '{"path":"x","content":"X"}'}}
        with fake_model(response([delta(tool_calls=[call])])) as (cfg, records):
            with self.assertRaisesRegex(RuntimeError, "未正常结束"):
                engine.run(cfg, MESSAGE, tools=["write"], project=self.project, approve=self.approve)
        self.assertEqual(self.approved, [])

    def test_no_grants_and_unexpected_tool(self):
        call = ("write_file", {"path": "test.txt", "content": "danger"})
        with fake_model(action(call)) as (cfg, records):
            with self.assertRaisesRegex(RuntimeError, "未启用工具"):
                engine.run(cfg, MESSAGE, project=self.project, tools=[], approve=self.approve)
        self.assertIn("未授权", self.simulate([call], ["read"], approve=self.approve)[0])
        self.assertFalse((self.root / "test.txt").exists())
        self.assertEqual(self.approved, [])

    def test_scoped_search_read_and_skills(self):
        (self.root / "a.txt").write_text("一\n秘密\n" + TOKEN, encoding="utf-8")
        (self.root / ".env.local").write_text("秘密ENV", encoding="utf-8")
        for base, name in ((".agents/skills", "alpha"), ("skills", "beta")):
            folder = self.root / base / name
            folder.mkdir(parents=True)
            (folder / "SKILL.md").write_text("技能 " + name, encoding="utf-8")
        values = self.simulate([
            ("list_files", {"path": "."}),
            ("read_file", {"path": "a.txt", "start_line": 2}),
            ("search_files", {"path": ".", "query": "秘密"}),
            ("list_skills", {}),
            ("read_skill", {"name": "alpha"}),
            ("read_skill", {"name": "beta"}),
        ], ["read", "skills"])
        self.assertNotIn(".env", values[0])
        self.assertNotIn("一", values[1])
        self.assertNotIn(TOKEN, repr(values))
        self.assertNotIn(TOKEN, repr(self.events))
        self.assertIn("a.txt:2", values[2])
        self.assertNotIn("ENV", values[2])
        self.assertEqual(values[3:], ["alpha\nbeta", "技能 alpha", "技能 beta"])

    def test_paths_and_non_utf8(self):
        (self.root / "file").write_bytes(b"\xff\xfe")
        paths = ["../outside.txt", r"..\outside", "/rooted", "C:/rooted", r"\\server\folder",
                 ".git/config", ".env", "secrets.json", "test.pem", "test:stream", "CON", "file", ""]
        results = self.simulate([("write_file", {"path": path, "content": "X"}) for path in paths],
                                ["write"], approve=self.approve)
        self.assertTrue(all("已写入" not in result for result in results))
        self.assertEqual(self.approved, [])
        self.assertEqual((self.root / "file").read_bytes(), b"\xff\xfe")

    def test_symlink_scope(self):
        target = self.root / "data"
        target.mkdir()
        link = self.root / "link"
        try:
            link.symlink_to(target, target_is_directory=True)
        except OSError:
            if os.name != "nt":
                self.skipTest("当前设备不允许创建符号链接")
            # Non-administrator Windows installations often only allow junctions.
            import _winapi
            _winapi.CreateJunction(str(target), str(link))
        with self.assertRaisesRegex(ValueError, "链接"):
            engine._path(self.root, "link/demo")

    def test_explicit_each_write_and_denial(self):
        call = ("write_file", {"path": "d/demo.md", "content": "文件内容"})
        denied = self.simulate([call], ["write"])
        self.assertIn("拒绝", denied[0])
        self.assertFalse((self.root / "d").exists())
        changed_call = ("write_file", {"path": "d/demo.md", "content": "更新后的文件内容"})
        both = self.simulate([call, changed_call], ["write"], approve=self.approve)
        self.assertIn("已写入", both[1])
        self.assertEqual((self.root / "d" / "demo.md").read_text(encoding="utf-8"), "更新后的文件内容")
        self.assertEqual(len(self.approved), 2)
        self.assertIn("文件内容", self.approved[0][1])
        self.assertIn("原 SHA256", self.approved[1][1])
        self.assertIn("新 SHA256", self.approved[1][1])
        self.assertIn("---", self.approved[1][1])
        self.assertIn("-文件内容", self.approved[1][1])
        self.assertIn("+更新后的文件内容", self.approved[1][1])

    def test_change_while_waiting(self):
        path = self.root / "demo.txt"
        path.write_bytes(b"initial")

        def altered(*_):
            path.write_bytes(b"changed")
            return True

        result = self.simulate([("write_file", {"path": "demo.txt", "content": "changed by model"})],
                               ["write"], approve=altered)
        self.assertIn("已变化", result[0])
        self.assertEqual(path.read_bytes(), b"changed")

    def test_cancel_preflight_and_during_request(self):
        with fake_model(final()) as (cfg, records):
            with self.assertRaisesRegex(RuntimeError, "已取消"):
                engine.run(cfg, MESSAGE, cancelled=lambda: True)
            self.assertFalse(records)
        with fake_model(final(), delay=2.5) as (cfg, records):
            start = time.monotonic()
            with self.assertRaisesRegex(RuntimeError, "已取消"):
                engine.run(cfg, MESSAGE, cancelled=lambda: bool(records))
            self.assertLess(time.monotonic() - start, 2.3)

    def test_mcp_stdio_and_approval(self):
        server = self.root / "sample.py"
        server.write_text('''
import sys, os, json
for line in sys.stdin:
    message = json.loads(line)
    if "id" not in message:
        continue
    if message["method"] == "initialize":
        answer = {"protocolVersion": "2025-06-18", "capabilities": {"tools": {}},
                  "serverInfo": {"name": "test", "version": "1"}}
    elif message["method"] == "tools/list":
        answer = {"tools": [{"name":"echo", "inputSchema": {"type": "object"}}]}
    elif message["method"] == "tools/call":
        assert "LATTICE_SHOULD_NOT_BE_PRESENT" not in os.environ
        answer = {"content": [{"type":"text", "text": message["params"]["arguments"]["q"]}]}
    else:
        continue
    print(json.dumps({"jsonrpc": "2.0", "id": message["id"], "result": answer}), flush=True)
''', encoding="utf-8")
        services = [{"name": "local", "command": sys.executable, "args": [str(server)]}]
        calls = [("mcp_list", {"server": "local"}),
                 ("mcp_call", {"server": "local", "name": "echo", "arguments": '{"q":"测试"}'})]
        with patch.dict(os.environ, LATTICE_SHOULD_NOT_BE_PRESENT="private"):
            results = self.simulate(calls, ["mcp"], mcp=services, approve=self.approve)
        self.assertIn("echo", results[0])
        self.assertIn("测试", results[1])
        self.assertEqual([a[0] for a in self.approved], ["mcp_list", "mcp_call"])
        self.assertIn("测试", self.approved[1][1])
        with patch("engine.subprocess.Popen", side_effect=AssertionError("未同意启动")):
            self.assertIn("拒绝", self.simulate(calls[:1], ["mcp"], mcp=services)[0])

    @unittest.skipUnless(shutil.which("git"), "需要 Git")
    def test_git(self):
        clean = {k: v for k, v in os.environ.items() if not k.startswith("GIT_CONFIG_")}
        subprocess.run([engine._program("git"), "init", "--quiet"], cwd=self.root, check=True, env=clean)
        (self.root / "example.md").write_text("demo", encoding="utf-8")
        outputs = self.simulate([("git_status", {}), ("git_diff", {"staged": True})],
                                ["git"], approve=self.approve)
        self.assertIn("example.md", outputs[0])
        self.assertIn("退出码 0", outputs[1])
        self.assertEqual(len(self.approved), 2)

    @unittest.skipUnless(shutil.which("pwsh") or shutil.which("powershell"), "需要 PowerShell")
    def test_shell_execution_and_denial(self):
        call = ("powershell", {"command": "Write-Output '本机测试'"})
        with patch("engine.subprocess.Popen", side_effect=AssertionError("未同意启动")):
            self.assertIn("拒绝", self.simulate([call], ["shell"])[0])
        answer = self.simulate([call], ["shell"], approve=self.approve)[0]
        self.assertIn("本机测试", answer)
        self.assertIn(call[1]["command"], self.approved[0][1])


if __name__ == "__main__":
    unittest.main()
