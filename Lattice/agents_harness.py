"""Agents SDK schedules turns and tools, engine.py adapts providers and policies.

Only visible provider text becomes SDK streaming events. Desk.complete() keeps
its existing interface, including tool approval and cancellation callbacks.
"""
from __future__ import annotations

import asyncio
from contextlib import closing
import json
import os
from pathlib import Path
import queue
import tempfile
import threading
import time
from typing import Any
from conversation import request_cost
from provider_usage import ReportedUsage

from agents import Agent, FunctionTool, ModelSettings, RunConfig, Runner, Usage
from agents.models.interface import Model, ModelResponse
from agents.run_config import ToolExecutionConfig
from openai.types.responses import (
    Response, ResponseCompletedEvent, ResponseContentPartAddedEvent,
    ResponseContentPartDoneEvent, ResponseCreatedEvent, ResponseFunctionToolCall,
    ResponseOutputItemAddedEvent, ResponseOutputItemDoneEvent,
    ResponseOutputMessage, ResponseOutputText, ResponseTextDeltaEvent, ResponseTextDoneEvent,
)


def _plain(item: Any) -> Any:
    if hasattr(item, "model_dump"):
        return item.model_dump(by_alias=True, exclude_none=True)
    return item


def _response(output, model, response_id, status="completed", usage=None):
    reported = usage.data() if usage else {}
    counts = None
    if reported.get('reported'):
        counts = dict(input_tokens=reported.get('input_tokens') or 0,
                      output_tokens=reported.get('output_tokens') or 0,
                      total_tokens=reported.get('total_tokens') or 0,
                      input_tokens_details={'cached_tokens': 0, 'cache_write_tokens': 0},
                      output_tokens_details={'reasoning_tokens': 0})
    return Response(
        id=response_id, created_at=time.time(), model=model, object="response",
        output=output, parallel_tool_calls=False, tool_choice="auto", tools=[], status=status, usage=counts,
    )


class LatticeModel(Model):
    """Translate synchronous provider streams into incremental SDK events."""

    def __init__(self, engine, config, messages, *, schemas, emit, cancelled, budget=None):
        self.budget = budget
        self.engine = engine
        self.config = config
        self.usage = ReportedUsage(config.get('provider', 'openai'))
        self.schemas = schemas
        self.emit = emit
        self.cancelled = cancelled
        self.provider, self.model, self.key, self.url, self.headers = engine._endpoint(config)
        self._system, self._turns = engine._history(self.provider, messages)
        self._handled_outputs: set[str] = set()
        self._pending_names: dict[str, str] = {}
        self.output_failures: dict[str, bool] = {}
        # SDK IDs must be unique for the run. Provider histories must keep the
        # original IDs, including providers that reuse IDs on later turns.
        self._provider_call_ids: dict[str, str] = {}
        self._response_number = 0
        self._tool_calls = 0
        self._call_counter = 0
        self._answer: list[str] = []
        self._response_text_started = False

    @property
    def answer(self):
        return "".join(self._answer)

    def _append_sdk_outputs(self, input_value):
        if isinstance(input_value, str):
            return
        for raw in input_value:
            item = _plain(raw)
            if not isinstance(item, dict) or item.get("type") != "function_call_output":
                continue
            cid = item.get("call_id") or item.get("id")
            if not cid or cid in self._handled_outputs:
                continue
            name = self._pending_names.get(cid, "")
            provider_cid = self._provider_call_ids.get(cid, cid)
            output = item.get("output", "")
            if not isinstance(output, str):
                output = json.dumps(output, ensure_ascii=False)
            failed = self.output_failures.pop(cid, False)
            self._turns.extend(
                self.engine._replies(self.provider, [(provider_cid, name, output, failed)])
            )
            self._handled_outputs.add(cid)

    def _show(self, content):
        if self._answer and not self._response_text_started:
            content = "\n\n" + content
        self._response_text_started = True
        self._answer.append(content)
        self.emit("delta", content)

    def _request(self, input_value, on_text=lambda text: None, stopped=None):
        def cancelled():
            return self.cancelled() or (stopped is not None and stopped.is_set())

        self.engine._check(cancelled)
        self._append_sdk_outputs(input_value)
        self._response_text_started = False
        text = []

        def show(content):
            if not isinstance(content, str):
                raise ValueError("invalid response")
            if content:
                self.engine._check(cancelled)
                text.append(content)
                self._show(content)
                on_text(content)

        adapter = {"openai": self.engine._openai,
                   "anthropic": self.engine._anthropic,
                   "gemini": self.engine._gemini}[self.provider]
        body = self.engine._payload(self.provider, self.model, self._system,
                                    self._turns, list(self.schemas.values()))
        reserve = self.config.get('output_tokens', 4096)
        capacity = self.config.get('context_tokens', 32768)
        if request_cost(self._system, self._turns, list(self.schemas.values())) + reserve > capacity:
            raise RuntimeError('本轮工具结果或输入超过上下文预算，已停止继续请求。请拆分任务或提高模型上下文配置')
        if self.provider == 'openai':
            body[self.config.get('output_parameter', 'max_tokens')] = reserve
            if self.config.get('stream_usage', False):
                body['stream_options'] = {'include_usage': True}
        elif self.provider == 'anthropic':
            body['max_tokens'] = reserve
        else:
            body['generationConfig'] = {'maxOutputTokens': reserve}
        self.usage = ReportedUsage(self.provider)
        reservation = self.budget.begin(request_cost(self._system, self._turns, list(self.schemas.values())), reserve) if self.budget else None
        def observed(events):
            for value in events:
                self.usage.observe(value)
                yield value
        try:
            with closing(self.engine._stream(self.url, self.headers, body, cancelled, self.key)) as events:
                reply, calls = adapter(observed(events), show)
        except (TypeError, AttributeError, KeyError, IndexError, ValueError):
            raise RuntimeError("模型响应格式与所选协议不符") from None
        finally:
            self.emit('usage', dict(self.usage.data(), provider=self.provider,
                                   request=self._response_number, purpose='answer'))
            if self.budget:
                self.budget.finish(reservation, self.usage.data())
                self.emit('budget', self.budget.snapshot())
        self.engine._check(cancelled)
        if not calls and not text:
            raise RuntimeError("模型没有返回可见的回答")
        if calls:
            if not self.schemas:
                raise RuntimeError("本次会话未启用工具，已阻止模型的工具请求")
            self._tool_calls += len(calls)
            if self._tool_calls > self.engine._MAX_CALLS or self._response_number >= self.engine._MAX_STEPS:
                raise RuntimeError("已达到本轮工具调用上限，请确认已完成的步骤后再继续")
            normalized = []
            for cid, name, arguments in calls:
                if not isinstance(name, str) or not name:
                    raise RuntimeError("模型工具请求缺少名称")
                self._call_counter += 1
                new_id = f"lattice_call_{id(self):x}_{self._call_counter}"
                normalized.append((new_id, name, arguments))
                self._provider_call_ids[new_id] = cid
                self._pending_names[new_id] = name
            calls = normalized
            self._turns.append(reply)
        return "".join(text), calls

    def _output_items(self, text, calls):
        items = []
        if text:
            items.append(ResponseOutputMessage(
                id=f"msg_{self._response_number}",
                content=[ResponseOutputText(annotations=[], text=text, type="output_text")],
                role="assistant", status="completed", type="message"))
        for cid, name, arguments in calls:
            if not isinstance(arguments, str):
                arguments = json.dumps(arguments, ensure_ascii=False)
            items.append(ResponseFunctionToolCall(
                arguments=arguments, call_id=cid, name=name,
                type="function_call", status="completed"))
        return items

    async def get_response(self, system_instructions, input, model_settings, tools,
                           output_schema, handoffs, tracing, *, previous_response_id,
                           conversation_id, prompt):
        self._response_number += 1
        text, calls = await asyncio.to_thread(self._request, input)
        reported = self.usage.data()
        return ModelResponse(output=self._output_items(text, calls), usage=Usage(requests=1,
                             input_tokens=reported['input_tokens'] or 0,
                             output_tokens=reported['output_tokens'] or 0,
                             total_tokens=reported['total_tokens'] or 0),
                             response_id=f"lattice_{self._response_number}")

    async def stream_response(self, system_instructions, input, model_settings, tools,
                              output_schema, handoffs, tracing, *, previous_response_id,
                              conversation_id, prompt):
        self._response_number += 1
        response_id = f"lattice_{self._response_number}"
        message_id = f"msg_{self._response_number}"
        sequence = 0

        def event(event_class, **fields):
            nonlocal sequence
            result = event_class(sequence_number=sequence, **fields)
            sequence += 1
            return result

        yield event(ResponseCreatedEvent, type="response.created",
                    response=_response([], self.model, response_id, "in_progress"))
        channel = queue.Queue(maxsize=64)
        stopped = threading.Event()

        def publish(kind, value):
            while not stopped.is_set():
                try:
                    channel.put((kind, value), timeout=0.05)
                    return
                except queue.Full:
                    pass

        def worker():
            try:
                result = self._request(input, lambda text: publish("delta", text), stopped)
                publish("result", result)
            except BaseException as exc:
                publish("error", exc)

        task = asyncio.create_task(asyncio.to_thread(worker))
        started = False
        try:
            while True:
                self.engine._check(self.cancelled)
                try:
                    kind, value = channel.get_nowait()
                except queue.Empty:
                    await asyncio.sleep(0.01)
                    continue
                if kind == "error":
                    raise value
                if kind == "result":
                    text, calls = value
                    break
                if not started:
                    started = True
                    yield event(ResponseOutputItemAddedEvent, type="response.output_item.added",
                                output_index=0, item=ResponseOutputMessage(
                                    id=message_id, content=[], role="assistant",
                                    status="in_progress", type="message"))
                    yield event(ResponseContentPartAddedEvent, type="response.content_part.added",
                                item_id=message_id, output_index=0, content_index=0,
                                part=ResponseOutputText(annotations=[], text="", type="output_text"))
                yield event(ResponseTextDeltaEvent, type="response.output_text.delta",
                            item_id=message_id, output_index=0, content_index=0, logprobs=[], delta=value)

            output = self._output_items(text, calls)
            for index, item in enumerate(output):
                if index == 0 and started:
                    yield event(ResponseTextDoneEvent, type="response.output_text.done",
                                item_id=message_id, output_index=0, content_index=0, logprobs=[], text=text)
                    yield event(ResponseContentPartDoneEvent, type="response.content_part.done",
                                item_id=message_id, output_index=0, content_index=0, part=item.content[0])
                else:
                    yield event(ResponseOutputItemAddedEvent, type="response.output_item.added",
                                output_index=index, item=item)
                yield event(ResponseOutputItemDoneEvent, type="response.output_item.done",
                            output_index=index, item=item)
            yield event(ResponseCompletedEvent, type="response.completed",
                        response=_response(output, self.model, response_id, usage=self.usage))
        finally:
            # Release producers waiting on a full queue and stop the provider
            # consumer when the SDK closes or cancels the stream early.
            stopped.set()
            await asyncio.shield(task)


def _function_tools(engine, schemas, *, root, servers, emit, approve, cancelled,
                    key, disabled_skills, skill_data, delegations, output_failures):
    tools = []
    for name, schema in schemas.items():
        async def invoke(context, raw, _name=name):
            if delegations.get('_budget'):
                delegations['_budget'].tool()
            output, failed = await asyncio.to_thread(
                engine._action, _name, raw, root, schemas, servers, emit, approve,
                cancelled, key, disabled_skills, skill_data, delegations)
            output_failures[context.tool_call_id] = failed
            return output

        tools.append(FunctionTool(
            name=name, description=schema["description"],
            params_json_schema=schema["parameters"], on_invoke_tool=invoke,
            strict_json_schema=True,
        ))
    return tools


def _run_in_new_loop(coro_factory):
    """Run a coroutine from synchronous code, including an active event loop."""
    try:
        asyncio.get_running_loop()
    except RuntimeError:
        return asyncio.run(coro_factory())
    result, failure = [], []

    def worker():
        try:
            result.append(asyncio.run(coro_factory()))
        except BaseException as exc:
            failure.append(exc)

    thread = threading.Thread(target=worker, daemon=True, name="lattice-agents-runner")
    thread.start()
    thread.join()
    if failure:
        raise failure[0]
    return result[0] if result else None


def run(engine, config: dict, messages: list[dict], *, project: str = "", tools=(), mcp=(),
        disabled_skills=(), skill_data=None, agents=(), workflows=(), delegations=None,
        emit=lambda kind, data: None, approve=lambda tool, details: False,
        cancelled=lambda: False, budget=None) -> str:
    original_cancelled = cancelled
    def cancelled():
        if budget:
            budget.check()
        return original_cancelled()
    engine._check(cancelled)
    root, servers = None, {}
    if tools:
        if not isinstance(tools, (list, tuple, set, frozenset)) or set(tools) - {s[0] for s in engine._TOOLS.values()}:
            raise ValueError("未知的项目工具类别")
        root = engine.project_root(project) if project else Path(tempfile.gettempdir()).resolve()
        if "mcp" in tools:
            for server in mcp or ():
                label = server.get("name") if isinstance(server, dict) else None
                if not isinstance(label, str) or not label.strip() or label in servers:
                    raise ValueError("MCP 服务须有唯一的名称")
                servers[label] = server
    schemas = engine._schemas(tools or (), servers, agents, workflows)
    model = LatticeModel(engine, config, messages, schemas=schemas, emit=emit, cancelled=cancelled, budget=budget)
    from mcp_runtime import Pool
    pool = Pool(root, engine._environment(), emit)
    callbacks = dict(delegations or {}, _mcp=pool.request, _budget=budget)
    sdk_tools = _function_tools(
        engine, schemas, root=root, servers=servers, emit=emit, approve=approve,
        cancelled=cancelled, key=model.key, disabled_skills=disabled_skills,
        skill_data=skill_data, delegations=callbacks, output_failures=model.output_failures)
    agent = Agent(name="Lattice", instructions=None, tools=sdk_tools, model=model,
                  model_settings=ModelSettings(parallel_tool_calls=False))

    def tool_error(args):
        model.output_failures[args.call_id] = True
        if args.kind == "tool_not_found":
            return "未授权使用此工具，请勿重试"
        return "工具执行失败，请检查工具配置"

    run_config = RunConfig(
        workflow_name="Lattice",
        tracing_disabled=os.getenv("LATTICE_AGENTS_TRACING", "").strip().lower() not in {"1", "true", "yes"},
        trace_include_sensitive_data=False,
        tool_not_found_behavior="return_error_to_model", tool_error_formatter=tool_error,
        # Preserve sequential approvals even if a provider emits several calls.
        tool_execution=ToolExecutionConfig(max_function_tool_concurrency=1),
    )

    async def consume():
        result = Runner.run_streamed(agent, messages, max_turns=engine._MAX_STEPS, run_config=run_config)
        try:
            async for _ in result.stream_events():
                pass
        except Exception:
            # SDK tool execution can wrap cancellation in UserError. Keep the
            # public cancellation contract used by Desk and workflow callers.
            engine._check(cancelled)
            raise

    try:
        _run_in_new_loop(consume)
    finally:
        pool.close()
    engine._check(cancelled)
    return model.answer

