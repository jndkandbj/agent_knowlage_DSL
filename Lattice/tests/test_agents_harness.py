"""Mandatory offline integration tests against the installed Agents SDK."""
import asyncio
import builtins
import json
import os
from pathlib import Path
from types import SimpleNamespace
import tempfile
import threading
import time
import unittest
from unittest.mock import patch

# Deliberately fail collection when the required SDK is absent.
from agents import Agent, RunConfig, Runner, set_trace_processors
from agents.tracing import get_trace_provider

import agents_harness as harness
import engine
from test_engine import MESSAGE, action, delta, fake_model, final, response


CONFIG = {"provider": "openai", "model": "offline", "url": "http://127.0.0.1:1"}


def model_for(config=None, schemas=None, emit=lambda *_: None, cancelled=lambda: False):
    return harness.LatticeModel(engine, config or CONFIG, MESSAGE,
                                schemas=schemas or {}, emit=emit, cancelled=cancelled)


def stream_for(model):
    return model.stream_response(None, MESSAGE, None, [], None, [], None,
                                 previous_response_id=None, conversation_id=None, prompt=None)


class HarnessIntegrationTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.env = patch.dict(os.environ, {"LATTICE_AGENTS_TRACING": ""})
        self.env.start()
        self.addCleanup(self.env.stop)

    def test_engine_requires_real_sdk_runner_and_scoped_tools(self):
        original = Runner.run_streamed
        registered = []

        def capture(agent, *args, **kwargs):
            registered.append({tool.name for tool in agent.tools})
            self.assertEqual(set(agent.model.schemas), registered[-1])
            return original(agent, *args, **kwargs)

        with fake_model(action(("read_file", {"path": "missing.txt"})), final()) as (cfg, records):
            with patch.object(Runner, "run_streamed", side_effect=capture) as run:
                self.assertEqual(engine.run(cfg, MESSAGE, tools=["read"], project=str(self.root)), "完成")
                run.assert_called_once()
        expected = set(engine._schemas(["read"], {}))
        self.assertEqual(registered, [expected])
        sent = {row["function"]["name"] for row in records[0][2]["tools"]}
        self.assertEqual(sent, expected)
        self.assertNotIn("write_file", sent)

    def test_sdk_missing_has_install_message_and_no_fallback(self):
        original = builtins.__import__

        def without_harness(name, *args, **kwargs):
            if name == "agents_harness":
                raise ModuleNotFoundError("No module named 'agents'")
            return original(name, *args, **kwargs)

        with patch("builtins.__import__", side_effect=without_harness):
            with self.assertRaisesRegex(RuntimeError, "python -m pip install -r requirements.txt") as caught:
                engine.run(CONFIG, MESSAGE)
        self.assertIn("重启", str(caught.exception))
        self.assertFalse(hasattr(engine, "_legacy_run"))

    def test_sdk_runtime_import_error_is_not_hidden(self):
        with patch.object(harness, "run", side_effect=ImportError("runtime-specific failure")):
            with self.assertRaisesRegex(ImportError, "runtime-specific failure"):
                engine.run(CONFIG, MESSAGE)

    def test_reported_usage_validates_through_sdk_and_is_emitted_once(self):
        events = []
        frames = [delta('reported', reason='stop'),
                  {'choices': [], 'usage': {'prompt_tokens': 123, 'completion_tokens': 17,
                                           'total_tokens': 140}}]
        with fake_model(response(frames)) as (cfg, records):
            answer = engine.run(dict(cfg, stream_usage=True), MESSAGE,
                                emit=lambda kind, value: events.append((kind, value)))
        self.assertEqual(answer, 'reported')
        self.assertEqual(records[0][2]['stream_options'], {'include_usage': True})
        usage = [value for kind, value in events if kind == 'usage']
        self.assertEqual(len(usage), 1)
        self.assertEqual((usage[0]['input_tokens'], usage[0]['output_tokens'],
                          usage[0]['total_tokens']), (123, 17, 140))

    def test_unauthorized_tool_never_dispatches_or_requests_approval(self):
        with fake_model(action(("write_file", {"path": "blocked", "content": "x"})), final()) as (cfg, records):
            with patch.object(engine, "_action") as invoke, patch.object(engine, "_perform") as perform:
                approvals = []
                engine.run(cfg, MESSAGE, tools=["read"], project=str(self.root),
                           approve=lambda *args: approvals.append(args) or True)
                invoke.assert_not_called()
                perform.assert_not_called()
        self.assertEqual(approvals, [])
        self.assertIn("未授权", records[1][2]["messages"][-1]["content"])
        self.assertFalse((self.root / "blocked").exists())

    def test_tool_approval_denied_allowed_and_cancelled(self):
        call = ("write_file", {"path": "file.txt", "content": "approved"})
        for decision in (False, True, "cancel"):
            with self.subTest(decision=decision):
                cancelled = threading.Event()
                approvals = []

                def approve(*args):
                    approvals.append(args)
                    if decision == "cancel":
                        cancelled.set()
                    return decision is not False

                with fake_model(action(call), final()) as (cfg, records):
                    if decision == "cancel":
                        with self.assertRaisesRegex(RuntimeError, "已取消"):
                            engine.run(cfg, MESSAGE, project=str(self.root), tools=["write"],
                                       approve=approve, cancelled=cancelled.is_set)
                        self.assertEqual(len(records), 1)
                    else:
                        self.assertEqual(engine.run(cfg, MESSAGE, project=str(self.root), tools=["write"],
                                                    approve=approve), "完成")
                self.assertEqual(len(approvals), 1)
                self.assertEqual((self.root / "file.txt").exists(), decision is True)
                if decision is True:
                    self.assertEqual((self.root / "file.txt").read_text(encoding="utf-8"), "approved")
                    (self.root / "file.txt").unlink()

    def test_multiple_tools_keep_sequential_approval_and_side_effects(self):
        active, overlap, completed = 0, [], []
        lock = threading.Lock()

        def invoke(name, raw, *args):
            nonlocal active
            index = json.loads(raw)["content"]
            with lock:
                active += 1
                overlap.append(active)
            time.sleep(0.04)
            with lock:
                completed.append(index)
                active -= 1
            return "ok", False

        calls = [("write_file", {"path": "file.txt", "content": str(i)}) for i in range(3)]
        with fake_model(action(*calls), final()) as (cfg, _):
            with patch.object(engine, "_action", side_effect=invoke):
                engine.run(cfg, MESSAGE, project=str(self.root), tools=["write"])
        self.assertEqual(overlap, [1, 1, 1])
        self.assertEqual(completed, ["0", "1", "2"])

    def test_reused_provider_ids_preserve_both_tool_results(self):
        with fake_model(action(("list_files", {"path": "."})),
                        action(("list_files", {"path": "."})), final()) as (cfg, records):
            engine.run(cfg, MESSAGE, project=str(self.root), tools=["read"])
        results = [m for m in records[-1][2]["messages"] if m["role"] == "tool"]
        self.assertEqual(len(results), 2)
        self.assertEqual([m["tool_call_id"] for m in results], ["call0", "call0"])

    def test_failed_tool_results_preserve_provider_error_flags(self):
        asks = {
            "anthropic": response([
                {"type": "content_block_start", "index": 0, "content_block": {
                    "type": "tool_use", "id": "A", "name": "read_file", "input": {"path": "missing"}}},
                {"type": "message_stop"}]),
            "gemini": response([{"candidates": [{"content": {"parts": [{"functionCall": {
                "id": "G", "name": "read_file", "args": {"path": "missing"}}}]}, "finishReason": "STOP"}]}]),
        }
        answers = {
            "anthropic": response([{"type": "content_block_start", "index": 0,
                                     "content_block": {"type": "text", "text": "done"}},
                                    {"type": "message_stop"}]),
            "gemini": response([{"candidates": [{"content": {"parts": [{"text": "done"}]},
                                                  "finishReason": "STOP"}]}]),
        }
        for provider in asks:
            with self.subTest(provider=provider):
                with fake_model(asks[provider], answers[provider], provider=provider) as (cfg, records):
                    self.assertEqual(engine.run(cfg, MESSAGE, project=str(self.root), tools=["read"]), "done")
                body = records[-1][2]
                if provider == "anthropic":
                    self.assertIs(body["messages"][-1]["content"][0]["is_error"], True)
                else:
                    self.assertIn("error", body["contents"][-1]["parts"][0]["functionResponse"]["response"])

    def test_limits_prevent_extra_tool_side_effects(self):
        for limit in ("_MAX_CALLS", "_MAX_STEPS"):
            with self.subTest(limit=limit):
                with fake_model(action(("list_files", {"path": "."}))) as (cfg, _):
                    with patch.object(engine, limit, 0 if limit == "_MAX_CALLS" else 1):
                        with patch.object(engine, "_action") as invoke:
                            with self.assertRaisesRegex(RuntimeError, "上限"):
                                engine.run(cfg, MESSAGE, project=str(self.root), tools=["read"])
                            invoke.assert_not_called()

    def test_empty_followup_does_not_reuse_previous_text(self):
        first = response([delta("checking", tool_calls=[{"id": "A", "function": {
            "name": "list_files", "arguments": '{"path":"."}'}}], reason="tool_calls")])
        with fake_model(first, final("")) as (cfg, _):
            with self.assertRaisesRegex(RuntimeError, "没有返回可见"):
                engine.run(cfg, MESSAGE, project=str(self.root), tools=["read"])

    def test_tracing_is_opt_in_and_sensitive_data_is_disabled(self):
        class Recorder:
            def __init__(self):
                self.traces, self.spans = [], []

            def on_trace_start(self, trace):
                self.traces.append(trace)

            def on_trace_end(self, trace):
                pass

            def on_span_start(self, span):
                self.spans.append(span)

            def on_span_end(self, span):
                pass

            def shutdown(self, *args, **kwargs):
                pass

            def force_flush(self, *args, **kwargs):
                pass

        recorder = Recorder()
        provider = get_trace_provider()
        original_processors = provider._multi_processor.get_processors()
        set_trace_processors([recorder])
        self.addCleanup(lambda: set_trace_processors(list(original_processors)))
        original = Runner.run_streamed
        configs = []

        def capture(*args, **kwargs):
            configs.append(kwargs["run_config"])
            return original(*args, **kwargs)

        with patch.object(Runner, "run_streamed", side_effect=capture):
            with fake_model(final("private response")) as (cfg, _):
                engine.run(cfg, MESSAGE)
            self.assertEqual(recorder.traces, [])
            self.assertEqual(recorder.spans, [])
            with patch.dict(os.environ, {"LATTICE_AGENTS_TRACING": "1"}):
                with fake_model(action(("read_file", {"path": "private-file"})), final()) as (cfg, _):
                    engine.run(cfg, MESSAGE, tools=["read"], project=str(self.root))
        self.assertTrue(configs[0].tracing_disabled)
        self.assertFalse(configs[1].tracing_disabled)
        self.assertTrue(all(c.trace_include_sensitive_data is False for c in configs))
        self.assertTrue(recorder.traces)
        self.assertTrue(recorder.spans)
        for span in recorder.spans:
            if span.span_data.type == "function":
                self.assertIsNone(span.span_data.input)
                self.assertIsNone(span.span_data.output)


class HarnessAsyncTest(unittest.IsolatedAsyncioTestCase):
    async def test_sdk_delta_arrives_before_provider_finishes(self):
        acknowledged, finished = threading.Event(), threading.Event()
        web_events = []

        def frames(*args):
            try:
                yield delta("first")
                if not acknowledged.wait(2):
                    raise AssertionError("SDK buffered text until provider completion")
                yield delta("second", reason="stop")
            finally:
                finished.set()

        model = model_for(emit=lambda *event: web_events.append(event))
        with patch.object(engine, "_stream", side_effect=frames):
            result = Runner.run_streamed(Agent(name="stream-test", model=model), MESSAGE,
                                         run_config=RunConfig(tracing_disabled=True))
            deltas = []
            async with asyncio.timeout(4):
                async for event in result.stream_events():
                    if event.type == "raw_response_event" and event.data.type == "response.output_text.delta":
                        if not deltas:
                            self.assertFalse(finished.is_set())
                            acknowledged.set()
                        deltas.append(event.data.delta)
        self.assertEqual(deltas, ["first", "second"])
        self.assertEqual(result.final_output, "firstsecond")
        self.assertEqual([e for e in web_events if e[0] == 'delta'], [("delta", "first"), ("delta", "second")])
        self.assertFalse(next(v for k, v in web_events if k == 'usage')['reported'])

    async def test_sdk_final_output_for_all_protocols(self):
        frames = {
            "openai": [delta("visible", reason="stop")],
            "anthropic": [{"type": "content_block_start", "index": 0,
                           "content_block": {"type": "text", "text": "visible"}}, {"type": "message_stop"}],
            "gemini": [{"candidates": [{"content": {"parts": [
                {"text": "hidden", "thought": True}, {"text": "visible"}]}, "finishReason": "STOP"}]}],
        }
        for provider, events in frames.items():
            with self.subTest(provider=provider):
                model = model_for(dict(CONFIG, provider=provider))
                with patch.object(engine, "_stream", side_effect=lambda *args: (item for item in events)):
                    agent = Agent(name="protocol-test", model=model)
                    result = Runner.run_streamed(agent, MESSAGE, run_config=RunConfig(tracing_disabled=True))
                    async for _ in result.stream_events():
                        pass
                self.assertEqual(result.final_output, "visible")
                self.assertEqual(model.answer, "visible")

    async def test_function_tool_does_not_block_event_loop(self):
        entered, release = threading.Event(), threading.Event()
        main_thread = threading.get_ident()

        def blocking(*args):
            self.assertNotEqual(threading.get_ident(), main_thread)
            entered.set()
            if not release.wait(2):
                raise AssertionError("event loop could not release synchronous tool")
            return "result", True

        failures = {}
        tools = harness._function_tools(
            engine, {"read_file": engine._schemas(["read"], {})["read_file"]}, root=None,
            servers={}, emit=lambda *_: None, approve=lambda *_: False, cancelled=lambda: False,
            key="", disabled_skills=(), skill_data=None, delegations={}, output_failures=failures)

        async def heartbeat():
            for _ in range(100):
                if entered.is_set():
                    release.set()
                    return
                await asyncio.sleep(.01)
            raise AssertionError("tool did not start")

        with patch.object(engine, "_action", side_effect=blocking):
            output, _ = await asyncio.gather(
                tools[0].on_invoke_tool(SimpleNamespace(tool_call_id="test"), "{}"), heartbeat())
        self.assertEqual(output, "result")
        self.assertEqual(failures, {"test": True})

    async def test_stream_close_releases_backpressure_and_worker(self):
        exited, saturated = threading.Event(), threading.Event()

        def frames(*args):
            try:
                for i in range(500):
                    if i == 65:
                        saturated.set()
                    yield delta(str(i))
                yield delta(reason="stop")
            finally:
                exited.set()

        with patch.object(engine, "_stream", side_effect=frames):
            stream = stream_for(model_for())
            async with asyncio.timeout(4):
                self.assertEqual((await anext(stream)).type, "response.created")
                while (await anext(stream)).type != "response.output_text.delta":
                    pass
                while not saturated.is_set():
                    await asyncio.sleep(.01)
                await stream.aclose()
        self.assertTrue(exited.is_set())

    async def test_stream_cancel_stops_consumer_without_completed_event(self):
        cancelled, exited = threading.Event(), threading.Event()

        def frames(*args):
            try:
                while True:
                    yield delta("chunk")
                    time.sleep(.002)
            finally:
                exited.set()

        with patch.object(engine, "_stream", side_effect=frames):
            stream = stream_for(model_for(cancelled=cancelled.is_set))
            async with asyncio.timeout(3):
                while (await anext(stream)).type != "response.output_text.delta":
                    pass
                cancelled.set()
                with self.assertRaisesRegex(RuntimeError, "已取消"):
                    await anext(stream)
        self.assertTrue(exited.is_set())

    async def test_provider_exception_and_malformed_protocol_propagate(self):
        for error in (RuntimeError("provider unavailable"), ValueError("invalid provider data")):
            with self.subTest(error=type(error)):
                with patch.object(engine, "_stream", side_effect=error):
                    stream = stream_for(model_for())
                    self.assertEqual((await anext(stream)).type, "response.created")
                    expected = "provider unavailable" if isinstance(error, RuntimeError) else "所选协议不符"
                    with self.assertRaisesRegex(RuntimeError, expected):
                        await anext(stream)


if __name__ == "__main__":
    unittest.main()
