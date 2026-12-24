"""OpenAI Agents SDK bridge for Lattice's existing model/tool harness.

The bridge deliberately keeps the provider adapters and tool policy in
``engine.py``.  Agents SDK owns the turn loop and tool dispatch, while this
module translates Responses-format input/output to the three protocols that
Lattice already supports.
"""

from __future__ import annotations

import asyncio
import json
import threading
import time
from typing import Any

from agents import Agent, FunctionTool, ModelSettings, Runner, Usage
from agents.items import TResponseInputItem, TResponseStreamEvent
from agents.models.interface import Model, ModelTracing
from agents.models.interface import ModelResponse
from openai.types.responses import (
    Response,
    ResponseCompletedEvent,
    ResponseCreatedEvent,
    ResponseFunctionToolCall,
    ResponseOutputItemAddedEvent,
    ResponseOutputItemDoneEvent,
    ResponseOutputMessage,
    ResponseOutputText,
)


def _plain(item: Any) -> Any:
    """Return a JSON-like object for SDK Pydantic objects and dictionaries."""
    if isinstance(item, dict):
        return item
    if hasattr(item, "model_dump"):
        return item.model_dump(by_alias=True, exclude_none=True)
    return item


def _content_text(content: Any) -> str:
    if isinstance(content, str):
        return content
    if not isinstance(content, list):
        return str(content or "")
    parts = []
    for part in content:
        part = _plain(part)
        if not isinstance(part, dict):
            continue
        value = part.get("text") or part.get("value")
        if isinstance(value, str):
            parts.append(value)
            continue
        if part.get("type") in ("input_image", "image_url"):
            parts.append("[图片附件]")
    return "".join(parts)


def _initial_messages(value: str | list[TResponseInputItem]) -> list[dict]:
    if isinstance(value, str):
        return [{"role": "user", "content": value}]
    messages = []
    for raw in value:
        item = _plain(raw)
        if not isinstance(item, dict):
            continue
        role = item.get("role")
        if role not in ("system", "user", "assistant"):
            continue
        content = _content_text(item.get("content", ""))
        message = {"role": role, "content": content}
        if item.get("attachments"):
            message["attachments"] = item["attachments"]
        messages.append(message)
    return messages


def _response(output: list[Any], model: str, response_id: str) -> Response:
    return Response(
        id=response_id,
        created_at=time.time(),
        model=model,
        object="response",
        output=output,
        parallel_tool_calls=False,
        tool_choice="auto",
        tools=[],
        status="completed",
    )


class LatticeModel(Model):
    """Agents SDK Model backed by Lattice's existing synchronous adapters."""

    def __init__(self, engine, config, messages, *, project, schemas, servers,
                 skill_data, disabled_skills, emit, approve, cancelled,
                 delegations):
        self.engine = engine
        self.config = config
        self.initial = messages
        self.project = project
        self.schemas = schemas
        self.servers = servers
        self.skill_data = skill_data
        self.disabled_skills = disabled_skills
        self.emit = emit
        self.approve = approve
        self.cancelled = cancelled
        self.delegations = delegations or {}
        self.provider, self.model, self.key, self.url, self.headers = engine._endpoint(config)
        self._system, self._turns = engine._history(self.provider, messages)
        self._initialized = False
        self._handled_outputs: set[str] = set()
        self._pending_names: dict[str, str] = {}
        # The Agents SDK requires call IDs to be unique across its whole run.
        # Provider histories have a different contract and must keep the IDs
        # returned by the provider.  Keep the two namespaces separate.
        self._provider_call_ids: dict[str, str] = {}
        self._response_number = 0
        self._tool_calls = 0
        self._call_counter = 0
        self._answer = []
        self._response_text_started = False

    @property
    def answer(self):
        return "".join(self._answer)

    def _append_sdk_outputs(self, input_value):
        """Append tool results emitted by Runner after the previous response."""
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
            self._turns.extend(
                self.engine._replies(self.provider, [(provider_cid, name, output, False)])
            )
            self._handled_outputs.add(cid)

    def _show(self, content):
        if not isinstance(content, str) or not content:
            return
        self.engine._check(self.cancelled)
        if self._answer and not self._response_text_started:
            content = "\n\n" + content
        self._response_text_started = True
        self._answer.append(content)
        self.emit("delta", content)

    def _request(self, input_value):
        self.engine._check(self.cancelled)
        self._append_sdk_outputs(input_value)
        self._response_text_started = False
        adapter = {"openai": self.engine._openai,
                   "anthropic": self.engine._anthropic,
                   "gemini": self.engine._gemini}[self.provider]
        body = self.engine._payload(self.provider, self.model, self._system,
                                    self._turns, list(self.schemas.values()))
        with __import__("contextlib").closing(
                self.engine._stream(self.url, self.headers, body, self.cancelled, self.key)) as events:
            reply, calls = adapter(events, self._show)
        self.engine._check(self.cancelled)
        if not calls and not self._answer:
            raise RuntimeError("模型没有返回可见的回答")
        if calls:
            self._tool_calls += len(calls)
            if self._tool_calls > self.engine._MAX_CALLS:
                raise RuntimeError("已达到本轮工具调用上限，请确认已完成的步骤后再继续")
            normalized = []
            for index, (cid, name, arguments) in enumerate(calls):
                self._call_counter += 1
                new_id = f"lattice_call_{id(self):x}_{self._call_counter}"
                normalized.append((new_id, name, arguments))
                self._provider_call_ids[new_id] = cid
            calls = normalized
            self._turns.append(reply)
            for cid, name, _ in calls:
                self._pending_names[cid] = name
        return reply, calls

    def _output_items(self, reply, calls):
        items = []
        text = reply.get("content") if isinstance(reply, dict) else None
        if self.provider == "anthropic" and isinstance(text, list):
            text = "".join(block.get("text", "") for block in text
                            if isinstance(block, dict) and block.get("type") == "text")
        if isinstance(text, str) and text:
            items.append(ResponseOutputMessage(
                id=f"msg_{self._response_number}",
                content=[ResponseOutputText(annotations=[], text=text, type="output_text")],
                role="assistant", status="completed", type="message"))
        for index, (cid, name, arguments) in enumerate(calls):
            if not isinstance(arguments, str):
                arguments = json.dumps(arguments, ensure_ascii=False)
            items.append(ResponseFunctionToolCall(
                arguments=arguments, call_id=cid or f"call_{self._response_number}_{index}",
                name=name, type="function_call", status="completed"))
        return items

    async def get_response(self, system_instructions, input, model_settings, tools,
                           output_schema, handoffs, tracing, *, previous_response_id,
                           conversation_id, prompt):
        reply, calls = await asyncio.to_thread(self._request, input)
        self._response_number += 1
        output = self._output_items(reply, calls)
        response_id = f"lattice_{self._response_number}"
        return ModelResponse(output=output, usage=Usage(requests=1), response_id=response_id)

    async def stream_response(self, system_instructions, input, model_settings, tools,
                              output_schema, handoffs, tracing, *, previous_response_id,
                              conversation_id, prompt):
        result = await self.get_response(system_instructions, input, model_settings, tools,
                                         output_schema, handoffs, tracing,
                                         previous_response_id=previous_response_id,
                                         conversation_id=conversation_id, prompt=prompt)
        response = _response(result.output, self.model, result.response_id or "lattice")
        sequence = 0
        yield ResponseCreatedEvent(response=response, sequence_number=sequence,
                                   type="response.created")
        sequence += 1
        for index, item in enumerate(result.output):
            yield ResponseOutputItemAddedEvent(item=item, output_index=index,
                                               sequence_number=sequence,
                                               type="response.output_item.added")
            sequence += 1
            yield ResponseOutputItemDoneEvent(item=item, output_index=index,
                                              sequence_number=sequence,
                                              type="response.output_item.done")
            sequence += 1
        yield ResponseCompletedEvent(response=response, sequence_number=sequence,
                                     type="response.completed")


def _function_tools(engine, schemas, tool_definitions, *, root, servers, emit, approve, cancelled,
                    key, disabled_skills, skill_data, delegations):
    tools = []
    for name, schema in tool_definitions.items():
        async def invoke(_context, raw, _name=name):
            if not schemas:
                raise RuntimeError("本次会话未启用工具，已阻止模型的工具请求")
            output, _failed = engine._action(
                _name, raw, root, schemas, servers, emit, approve, cancelled, key,
                disabled_skills, skill_data, delegations)
            return output
        tools.append(FunctionTool(
            name=name,
            description=schema["description"],
            params_json_schema=schema["parameters"],
            on_invoke_tool=invoke,
            strict_json_schema=True,
        ))
    return tools


def _run_in_new_loop(coro_factory):
    """Run a coroutine from synchronous code, including an active event loop."""
    try:
        asyncio.get_running_loop()
    except RuntimeError:
        return asyncio.run(coro_factory())
    result = []
    failure = []

    def worker():
        try:
            result.append(asyncio.run(coro_factory()))
        except BaseException as exc:  # Re-raise on the caller's thread.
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
        cancelled=lambda: False) -> str:
    """Run one turn through Agents SDK while preserving Lattice's public contract."""
    engine._check(cancelled)
    provider, model, key, url, headers = engine._endpoint(config)
    root = None
    servers = {}
    if tools:
        root = engine.project_root(project) if project else __import__("pathlib").Path(__import__("tempfile").gettempdir()).resolve()
        if "mcp" in tools:
            for server in mcp or ():
                label = server.get("name") if isinstance(server, dict) else None
                if not isinstance(label, str) or not label.strip() or label in servers:
                    raise ValueError("MCP 服务须有唯一的名称")
                servers[label] = server
    schemas = engine._schemas(tools or (), servers, agents, workflows)
    all_grants = {entry[0] for entry in engine._TOOLS.values()}
    tool_definitions = engine._schemas(all_grants, servers, agents, workflows)
    model_adapter = LatticeModel(
        engine, config, messages, project=project, schemas=schemas, servers=servers,
        skill_data=skill_data, disabled_skills=disabled_skills, emit=emit,
        approve=approve, cancelled=cancelled, delegations=delegations)
    sdk_tools = _function_tools(
        engine, schemas, tool_definitions, root=root, servers=servers, emit=emit, approve=approve,
        cancelled=cancelled, key=key, disabled_skills=disabled_skills,
        skill_data=skill_data, delegations=delegations or {})
    agent = Agent(
        name="Lattice",
        instructions=None,
        tools=sdk_tools,
        model=model_adapter,
        model_settings=ModelSettings(parallel_tool_calls=False),
    )
    async def consume():
        result = Runner.run_streamed(agent, messages, max_turns=engine._MAX_STEPS)
        async for _ in result.stream_events():
            pass
    try:
        _run_in_new_loop(consume)
    except Exception as exc:
        message = str(exc)
        if (
            not schemas
            and tool_definitions
            and "Error running tool" in message
            and "本次会话未启用工具，已阻止模型的工具请求" in message
        ):
            raise RuntimeError("本次会话未启用工具，已阻止模型的工具请求") from None
        raise
    engine._check(cancelled)
    return model_adapter.answer

