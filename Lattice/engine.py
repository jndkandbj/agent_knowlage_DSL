"""Streaming model adapters and local, explicitly granted desktop tools.

There is no ambient project or tool permission. The caller supplies roles,
retrieved context, optional permissions and an approval callback for this turn.
"""

from __future__ import annotations

import contextlib
import ipaddress
import json
import os
from pathlib import Path, PureWindowsPath
import queue
import re
import shutil
import signal
import stat
import subprocess
import tempfile
import threading
import time
from urllib import error, parse, request
from http.client import HTTPException

from model_http import USER_AGENT, http_error


_ENDPOINTS = {
    "openai": ("https://api.openai.com/v1", "/chat/completions"),
    "anthropic": ("https://api.anthropic.com/v1", "/messages"),
    "gemini": ("https://generativelanguage.googleapis.com/v1beta", ""),
}
_MAX_TEXT = 20_000
_MAX_FILE = 1024 * 1024
_MAX_RESPONSE = 12 * 1024 * 1024
_MAX_STEPS = 12
_MAX_CALLS = 24


def _json(value):
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"), allow_nan=False)


def _result(text):
    return text if len(text) <= _MAX_TEXT else text[:_MAX_TEXT] + "\n[输出已截断]"


def _check(cancelled):
    if cancelled():
        raise RuntimeError("已取消")


def _sanitize(text, key):
    if key:
        text = text.replace(key, "[密钥已隐藏]")
    text = re.sub(r"(?i)\b(Bearer\s+|(?:api[_-]?key|access[_-]?token|password|secret)\s*[:=]\s*)[^,\s\x22]+",
                  r"\1[已隐藏]", text)
    return re.sub(r"\bsk-[A-Za-z0-9_-]{12,}", "[密钥已隐藏]", text)


class _Direct(request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def _endpoint(config):
    provider = config.get("provider", "openai")
    if provider not in _ENDPOINTS:
        raise ValueError("仅支持 openai、anthropic 或 gemini 协议")
    model = str(config.get("model") or "").strip()
    key = str(config.get("api_key") or "").strip()
    if not model or len(model) > 256 or any(ord(c) < 32 for c in model):
        raise ValueError("请填写有效的模型名称")
    if key and (not key.isascii() or not key.isprintable()):
        raise ValueError("API 密钥格式不正确")
    default, suffix = _ENDPOINTS[provider]
    url = str(config.get("url") or default).strip().rstrip("/")
    try:
        parsed = parse.urlsplit(url)
        host = parsed.hostname
        parsed.port  # Validate port.
        if not host or parsed.username is not None or parsed.query or parsed.fragment:
            raise ValueError()
        if any(c.isspace() or ord(c) < 32 or c == "\\" for c in url):
            raise ValueError()
    except ValueError:
        raise ValueError("请填写不含账号、参数及片段的模型服务基础地址") from None
    if parsed.scheme != "https":
        local = host == "localhost"
        with contextlib.suppress(ValueError):
            local = ipaddress.ip_address(host).is_loopback
        if parsed.scheme != "http" or not local:
            raise ValueError("远程模型地址必须使用 HTTPS，本机模型可用 http://127.0.0.1")
    headers = {"Content-Type": "application/json", "Accept": "text/event-stream, application/json",
               "User-Agent": USER_AGENT}
    if provider == "gemini":
        if not parsed.path:
            url += "/v1beta"
        model_id = parse.quote(model.removeprefix("models/"), safe="")
        url += f"/models/{model_id}:streamGenerateContent?alt=sse"
        if key:
            headers["x-goog-api-key"] = key
    else:
        if not parsed.path:
            url += "/v1"
        if not url.endswith(suffix):
            url += suffix
        if provider == "anthropic":
            headers["anthropic-version"] = "2023-06-01"
            if key:
                headers["x-api-key"] = key
        elif key:
            headers["Authorization"] = "Bearer " + key
    return provider, model, key, url, headers


def _events(response):
    """Accept normal JSON as well as multi-line SSE frames, comments and pings."""
    if "application/json" in response.headers.get("Content-Type", "").lower():
        body = response.read(_MAX_RESPONSE + 1)
        if len(body) > _MAX_RESPONSE:
            raise ValueError("响应过大")
        payload = json.loads(body)
        yield from (payload if isinstance(payload, list) else [payload])
        return
    size = 0
    frame = []
    while True:
        raw = response.readline(_MAX_RESPONSE + 1)
        size += len(raw)
        if size > _MAX_RESPONSE:
            raise ValueError("响应过大")
        line = raw.decode("utf-8").rstrip("\r\n")
        if not line and frame:
            data = "\n".join(frame)
            frame.clear()
            if data.strip() == "[DONE]":
                return
            if data.strip():
                yield json.loads(data)
        elif line.startswith("data:"):
            frame.append(line[5:].lstrip(" "))
        elif line.startswith("{"):
            yield json.loads(line)
        if not raw:
            return


def _stream(url, headers, body, cancelled, key):
    """Keep cancellation responsive even while a remote endpoint is silent."""
    channel = queue.Queue(maxsize=64)
    stopped = threading.Event()

    def push(value):
        while not stopped.is_set():
            try:
                channel.put(value, timeout=0.2)
                return True
            except queue.Full:
                pass
        return False

    def worker():
        try:
            req = request.Request(url, data=_json(body).encode(), headers=headers, method="POST")
            host = parse.urlsplit(url).hostname
            local = host == "localhost"
            with contextlib.suppress(ValueError):
                local = ipaddress.ip_address(host).is_loopback
            opener = request.build_opener(_Direct(), *([request.ProxyHandler({})] if local else []))
            if stopped.is_set():
                return
            with opener.open(req, timeout=90) as response:
                for event in _events(response):
                    if not push(event):
                        return
            push(None)
        except error.HTTPError as exc:
            try:
                raw = exc.read(8193)
            except (OSError, HTTPException, ValueError):
                raw = b""
            finally:
                exc.close()
            push(http_error(exc.code, raw, key))
        except (ValueError, TypeError, UnicodeError):
            push(RuntimeError("模型服务返回了无效或过大的数据，请检查所选协议"))
        except Exception:
            # Unexpected transport exceptions may contain credentials or URL parameters.
            push(RuntimeError("连接模型服务失败或超时，请检查服务地址、网络和证书"))

    thread = threading.Thread(target=worker, daemon=True, name="model-http")
    _check(cancelled)
    thread.start()
    deadline = time.monotonic() + 600
    try:
        while True:
            _check(cancelled)
            if time.monotonic() > deadline:
                raise RuntimeError("模型响应超时")
            try:
                event = channel.get(timeout=0.15)
            except queue.Empty:
                continue
            if isinstance(event, Exception):
                raise event
            if event is None:
                return
            if not isinstance(event, dict) or event.get("error") or event.get("type") == "error":
                raise RuntimeError("模型服务报告错误，请检查协议、模型及调用额度")
            yield event
    finally:
        stopped.set()


def _history(provider, messages):
    system = []
    turns = []
    for m in messages:
        role, content = m.get("role"), m.get("content")
        attachments = m.get("attachments", ())
        if role not in ("system", "user", "assistant") or not isinstance(content, str):
            raise ValueError("消息须包含有效的角色和文本")
        if role == "system" and provider != "openai":
            system.append(content)
        elif provider == "gemini":
            parts = [{"text": content}] if content else []
            for attachment in attachments:
                if attachment.get("kind") == "image":
                    parts.append({"inlineData": {"mimeType": attachment["mime_type"],
                                                  "data": attachment["data"]}})
                elif attachment.get("kind") == "file":
                    parts.append({"text": f"\n附件《{attachment['name']}》内容\n{attachment.get('text', '')}"})
            turns.append({"role": "model" if role == "assistant" else role, "parts": parts or [{"text": ""}]})
        else:
            if not attachments:
                turns.append({"role": role, "content": content})
                continue
            parts = [{"type": "text", "text": content}] if content else []
            for attachment in attachments:
                if attachment.get("kind") == "image":
                    if provider == "anthropic":
                        parts.append({"type": "image", "source": {"type": "base64",
                                     "media_type": attachment["mime_type"], "data": attachment["data"]}})
                    else:
                        parts.append({"type": "image_url", "image_url": {
                            "url": f"data:{attachment['mime_type']};base64,{attachment['data']}"}})
                elif attachment.get("kind") == "file":
                    parts.append({"type": "text", "text": f"\n附件《{attachment['name']}》内容\n{attachment.get('text', '')}"})
            turns.append({"role": role, "content": parts or [{"type": "text", "text": ""}]})
    if not turns:
        raise ValueError("消息不能为空")
    return "\n\n".join(system), turns


def _payload(provider, model, system, turns, schemas):
    if provider == "openai":
        body = {"model": model, "messages": turns, "stream": True}
        if schemas:
            body["tools"] = [{"type": "function", "function": s} for s in schemas]
    elif provider == "anthropic":
        body = {"model": model, "messages": turns, "stream": True, "max_tokens": 8192}
        if system:
            body["system"] = system
        if schemas:
            body["tools"] = [{"name": s["name"], "description": s["description"],
                              "input_schema": s["parameters"]} for s in schemas]
    else:
        body = {"contents": turns}
        if system:
            body["systemInstruction"] = {"parts": [{"text": system}]}
        if schemas:
            body["tools"] = [{"functionDeclarations": schemas}]
    return body


def _openai(events, show):
    calls = {}
    text, reasoning = [], []
    complete = False
    for e in events:
        choices = e.get("choices")
        if not choices:
            continue
        choice = choices[0]
        if choice.get("finish_reason") in ("length", "content_filter"):
            raise RuntimeError("回答被模型截断，请缩短提问或调整模型")
        complete |= bool(choice.get("finish_reason")) or "message" in choice
        msg = choice.get("delta") or choice.get("message") or {}
        if msg.get("content"):
            text.append(msg["content"])
            show(msg["content"])
        if msg.get("reasoning_content"):
            # Certain compatible APIs require the opaque field on follow-up.
            reasoning.append(msg["reasoning_content"])
        for i, tc in enumerate(msg.get("tool_calls") or []):
            item = calls.setdefault(tc.get("index", i), {
                "id": "", "type": "function", "function": {"name": "", "arguments": ""}})
            item["id"] += tc.get("id") or ""
            fn = tc.get("function") or {}
            item["function"]["name"] += fn.get("name") or ""
            item["function"]["arguments"] += fn.get("arguments") or ""
    if not complete:
        raise RuntimeError("模型流未正常结束，请重试")
    message = {"role": "assistant", "content": "".join(text) or None}
    if reasoning:
        message["reasoning_content"] = "".join(reasoning)
    actions = []
    if calls:
        message["tool_calls"] = list(calls.values())
        for i, t in enumerate(calls.values()):
            t["id"] = t["id"] or f"tool_{i}"
            actions.append((t["id"], t["function"]["name"], t["function"]["arguments"]))
    return message, actions


def _anthropic(events, show):
    blocks, raw = {}, {}
    complete = False
    for e in events:
        kind, idx = e.get("type"), e.get("index", 0)
        if e.get("stop_reason") == "max_tokens" or (e.get("delta") or {}).get("stop_reason") == "max_tokens":
            raise RuntimeError("回答超出模型长度限制")
        if kind == "message_stop":
            complete = True
        elif kind == "content_block_start":
            block = blocks[idx] = dict(e["content_block"])
            if block["type"] == "text" and block.get("text"):
                show(block["text"])
        elif kind == "content_block_delta":
            delta = e["delta"]
            if delta["type"] == "text_delta":
                blocks[idx]["text"] += delta["text"]
                show(delta["text"])
            elif delta["type"] == "input_json_delta":
                raw[idx] = raw.get(idx, "") + delta["partial_json"]
            elif delta["type"] in ("thinking_delta", "signature_delta"):
                field = delta["type"].split("_")[0]
                blocks[idx][field] = blocks[idx].get(field, "") + delta[field]
        elif e.get("content") and kind in (None, "message"):
            complete = True
            for i, b in enumerate(e["content"]):
                blocks[i] = dict(b)
                if b["type"] == "text":
                    show(b["text"])
    if not complete:
        raise RuntimeError("模型流未正常结束，请重试")
    for idx, args in raw.items():
        blocks[idx]["input"] = json.loads(args or "{}")
    ordered = [blocks[i] for i in sorted(blocks)]
    return {"role": "assistant", "content": ordered}, [
        (b["id"], b["name"], b["input"]) for b in ordered if b["type"] == "tool_use"]


def _gemini(events, show):
    parts, calls = [], []
    complete = False
    for e in events:
        if e.get("promptFeedback", {}).get("blockReason"):
            raise RuntimeError("模型服务拒绝了此请求")
        candidates = e.get("candidates") or []
        if not candidates:
            continue
        choice = candidates[0]
        if choice.get("finishReason") not in (None, "STOP"):
            raise RuntimeError("模型未正常完成回答，请检查上下文长度及工具配置")
        complete |= choice.get("finishReason") == "STOP"
        for part in choice.get("content", {}).get("parts", []):
            parts.append(part)  # Keep thoughtSignature on the same part.
            if part.get("text") and not part.get("thought"):
                show(part["text"])
            if "functionCall" in part:
                fn = part["functionCall"]
                calls.append((fn.get("id"), fn["name"], fn.get("args", {})))
    if not complete:
        raise RuntimeError("模型流未正常结束，请重试")
    return {"role": "model", "parts": parts}, calls


def _replies(provider, results):
    if provider == "openai":
        return [{"role": "tool", "tool_call_id": cid, "content": output}
                for cid, name, output, failed in results]
    if provider == "anthropic":
        return [{"role": "user", "content": [
            {"type": "tool_result", "tool_use_id": cid, "content": output, "is_error": failed}
            for cid, name, output, failed in results]}]
    parts = []
    for cid, name, output, failed in results:
        reply = {"name": name, "response": {"error" if failed else "result": output}}
        if cid:
            reply["id"] = cid
        parts.append({"functionResponse": reply})
    return [{"role": "user", "parts": parts}]


_TOOLS = {
    "list_files": ("read", "列出项目内目录。path 使用相对路径，根目录为 .", ("path",)),
    "read_file": ("read", "读取项目内 UTF-8 文件并返回完整文件的 SHA256。可选 start_line 从 1 开始，按返回行号继续读。",
                  ("path", "start_line?")),
    "search_files": ("read", "在项目目录内搜索文本（字面量），最多 80 处。", ("path", "query")),
    "write_file": ("write", "新建或覆盖整个 UTF-8 文件，需确认。保留已有内容时先读取。",
                   ("path", "content")),
    "edit_file": ("write", "精准替换文件中唯一匹配的文本，需确认差异。old_text 必须非空且只出现一次。可用 expected_sha256 检查读取版本。", ("path", "old_text", "new_text", "expected_sha256?")),
    "undo_file_change": ("write", "撤销本应用记录的一次文件修改，需确认。后续内容发生变化时拒绝撤销。", ("change_id",)),
    "list_file_changes": ("write", "列出当前项目最近的文件修改 ID 和状态。", ()),
    "powershell": ("shell", "从项目目录运行 PowerShell 命令，需逐次确认。", ("command",)),
    "git_status": ("git", "查看项目 Git 工作区状态，需确认。", ()),
    "git_diff": ("git", "查看 Git 未暂存差异，staged=true 查看暂存区，需确认。", ("staged?",)),
    "list_skills": ("skills", "列出当前 Agent 已绑定且启用的 Skill 名称。", ()),
    "read_skill": ("skills", "按名称读取已绑定的 Skill 指南，也可用可选 path 读取其 UTF-8 附属文件。指南不授予权限。", ("name", "path?")),
    "mcp_list": ("mcp", "查询指定本地 MCP 服务的工具和参数定义，需确认。", ("server",)),
    "mcp_call": ("mcp", "调用指定 MCP 服务的工具。arguments 为 JSON 对象字符串，需确认。",
                 ("server", "name", "arguments")),
    "ask_agent": ("agents", "向当前 Agent 明确绑定的子 Agent 提问。", ("agent", "prompt")),
    "run_workflow": ("workflows", "运行当前 Agent 明确绑定的工作流，运行前需确认。", ("workflow", "question")),
    "search_knowledge": ("knowledge", "在当前 Agent 已绑定的知识库内补充检索。返回固定来源编号，请据此引用。", ("query",)),
}
_PARAM_TYPES = {"staged": "boolean", "start_line": "integer"}


def _schemas(grants, servers, agents=(), workflows=()):
    schemas = {}
    for name, (category, description, fields) in _TOOLS.items():
        if category not in grants or (category == "mcp" and not servers):
            continue
        if category == "agents" and not agents or category == "workflows" and not workflows:
            continue
        props = {f.rstrip("?"): {"type": _PARAM_TYPES.get(f.rstrip("?"), "string")} for f in fields}
        if "server" in props:
            props["server"]["enum"] = list(servers)
        if "agent" in props:
            props["agent"]["enum"] = list(agents)
        if "workflow" in props:
            props["workflow"]["enum"] = list(workflows)
        params = {"type": "object", "properties": props}
        required = [f for f in fields if not f.endswith("?")]
        if required:
            params["required"] = required
        schemas[name] = {"name": name, "description": description, "parameters": params}
    return schemas


def _args(schema, args):
    if isinstance(args, str):
        args = json.loads(args or "{}")
    params = schema["parameters"]
    props = params["properties"]
    if not isinstance(args, dict) or args.keys() - props.keys() or set(params.get("required", [])) - args.keys():
        raise ValueError("工具参数不符合定义")
    for name, value in args.items():
        expected = {"string": str, "boolean": bool, "integer": int}[props[name]["type"]]
        if type(value) is not expected or (isinstance(value, str) and "\0" in value):
            raise ValueError("工具参数类型错误")
        if "enum" in props[name] and value not in props[name]["enum"]:
            raise ValueError("服务不可用")
    return args


_PRIVATE = {
    ".git", ".svn", ".hg", ".ssh", ".gnupg", ".aws", ".azure", ".kube", ".npmrc", ".netrc",
    ".pypirc", ".docker", ".codex", "id_rsa", "id_ed25519", "credentials", "credentials.json",
    "secrets.json", "secrets.toml", "auth.json", "desktop.ini", "latticedesk",
}
_PRIVATE_SUFFIXES = (".key", ".pfx", ".pem", ".p12", ".jks") + tuple(
    ext + suffix for ext in (".sqlite", ".sqlite3", ".db") for suffix in ("", "-wal", "-shm", "-journal"))
_SKIP_SEARCH = {"node_modules", "__pycache__", ".venv", "venv", "dist", "build"}


def _blocked(name):
    part = name.casefold()
    return (part in _PRIVATE or part.startswith(".env") or part.endswith(_PRIVATE_SUFFIXES)
            or name.endswith((" ", ".")) or bool(re.search(r'[<>:"|?*\x00-\x1f]', name))
            or bool(re.fullmatch(r"(?:con|prn|aux|nul|com[1-9¹²³]|lpt[1-9¹²³]|conin\$|conout\$)(?:\..*)?", part)))


def project_root(project):
    if not project or not Path(project).is_absolute() or not Path(project).is_dir():
        raise ValueError("请选择有效的本地项目目录（绝对路径）")
    root = Path(project).resolve(strict=True)
    if root == root.parent or str(root).startswith("\\\\") or any(_blocked(part) for part in root.parts[1:]):
        raise ValueError("请选用本机项目子目录")
    return root


def _path(root, raw):
    location = PureWindowsPath(raw)
    if not raw or location.drive or location.root or len(raw) > 1000:
        raise ValueError("请使用项目内相对路径")
    target = root
    for part in location.parts:
        if part == ".." or _blocked(part):
            raise ValueError("路径越界或文件受保护")
        target = target / part
        try:
            info = target.lstat()
        except FileNotFoundError:
            continue
        if stat.S_ISLNK(info.st_mode) or getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT:
            raise ValueError("不支持链接和重定向目录")
    resolved = target.resolve()
    if not resolved.is_relative_to(root) or any(_blocked(p) for p in resolved.relative_to(root).parts):
        raise ValueError("路径超出项目或文件受保护")
    return resolved


def _entries(root, directory, cancelled):
    if not directory.is_dir():
        raise ValueError("指定目录不存在")
    for i, entry in enumerate(directory.iterdir()):
        if i >= 2000:
            break
        _check(cancelled)
        try:
            yield _path(root, entry.relative_to(root).as_posix())
        except (OSError, ValueError):
            continue


def _read(path, with_sha256=False):
    if not path.is_file() or path.stat().st_size > _MAX_FILE:
        raise ValueError("仅支持 1 MiB 以内的普通文件")
    with path.open("rb") as stream:
        data = stream.read(_MAX_FILE + 1)
    if len(data) > _MAX_FILE or b"\0" in data:
        raise ValueError("文件过大或为二进制文件")
    try:
        text = data.decode("utf-8-sig")
    except UnicodeError:
        raise ValueError("文件不是 UTF-8 文本") from None
    if with_sha256:
        from file_changes import digest
        return text, digest(data)
    return text


def _search(root, directory, query, cancelled):
    needle = query.casefold()
    if not needle or len(needle) > 512 or not directory.is_dir():
        raise ValueError("请指定有效目录与 1 至 512 个字符的检索词")
    stack = [directory]
    seen, size = 0, 0
    hits = []
    while stack:
        try:
            for entry in _entries(root, stack.pop(), cancelled):
                seen += 1
                if seen > 4000 or size > 48 * _MAX_FILE:
                    return "\n".join(hits + ["[到达检索上限，请缩小目录]"])
                if entry.is_dir():
                    if entry.name.casefold() not in _SKIP_SEARCH:
                        stack.append(entry)
                    continue
                try:
                    text = _read(entry)
                except (ValueError, OSError):
                    continue
                size += len(text)
                for number, line in enumerate(text.splitlines(), 1):
                    if needle in line.casefold():
                        hits.append(f"{entry.relative_to(root).as_posix()}:{number}: {line[:400]}")
                        if len(hits) >= 80:
                            return "\n".join(hits + ["[仅显示前 80 处]"])
        except OSError:
            continue
    return "\n".join(hits) or "未找到匹配项"


SKILL_DIRS = (".agents/skills", "skills")


def skill_files(root, cancelled=lambda: False):
    for relative in SKILL_DIRS:
        try:
            directory = _path(root, relative)
            for entry in _entries(root, directory, cancelled):
                try:
                    path = _path(root, f"{relative}/{entry.name}/SKILL.md")
                    if path.is_file():
                        yield path
                except (OSError, ValueError):
                    continue
        except (OSError, ValueError):
            continue


def _skills(root, cancelled, disabled=(), configured=None):
    if configured is not None:
        result = {}
        for item in configured:
            if not isinstance(item, dict):
                continue
            name, content = item.get("name"), item.get("content")
            if isinstance(name, str) and name and isinstance(content, str):
                files = item.get("files", {})
                result.setdefault(name, {"content": content, "files": files} if isinstance(files, dict) else content)
        return result
    result = {}
    for path in skill_files(root, cancelled):
        if path not in disabled:
            result.setdefault(path.parent.name, path)
    return result


class _Denied(Exception):
    pass


def _atomic_write(path, data):
    path.parent.mkdir(parents=True, exist_ok=True)
    temp = None
    try:
        with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as out:
            temp = Path(out.name)
            out.write(data)
        if path.exists():
            shutil.copymode(path, temp)
        temp.replace(path)
    finally:
        if temp:
            temp.unlink(missing_ok=True)


def _write(root, raw, content, confirm, changes=None, run_id='', old_text=None, expected=''):
    from file_changes import preview, digest
    path = _path(root, raw)
    if path == root:
        raise ValueError("须指定文件")
    previous = None
    if path.exists():
        _read(path)
        previous = path.read_bytes()
    if expected and digest(previous) != expected:
        raise ValueError('文件 SHA256 与读取版本不一致，请重新读取')
    if old_text is not None:
        if not old_text or previous is None:
            raise ValueError('精准编辑需要已存在的文件和非空 old_text')
        text = previous.decode('utf-8')
        if text.count(old_text) != 1:
            raise ValueError('old_text 必须在文件中唯一匹配，请提供更多上下文')
        content = text.replace(old_text, content, 1)
    data = content.encode('utf-8')
    if len(data) > _MAX_FILE:
        raise ValueError("内容最多 1 MiB")
    confirm(('新建' if previous is None else '修改') + '文件差异预览\n' + preview(path, previous, data))
    # Serialize the final check and replace against other application writes.
    import contextlib
    with changes.lock if changes else contextlib.nullcontext():
        if _path(root, raw) != path or (path.read_bytes() if path.exists() else None) != previous:
            raise ValueError("等待审批期间文件已变化，请先重新读取")
        item = changes.prepare(root, path, previous, data, run_id) if changes else None
        _atomic_write(path, data)
        if item:
            changes.finish(item)
    return f"已写入 {raw}（{len(data)} 字节）" + (f" 修改 ID {item['id']}" if item else '')


def _environment():
    # Avoid inheriting application tokens and API keys.
    allow = {"systemroot", "windir", "comspec", "pathext", "path", "temp", "tmp", "home",
             "userprofile", "localappdata", "appdata", "programfiles", "programfiles(x86)",
             "programdata", "lang", "lc_all", "homedrive", "homepath", "username"}
    env = {k: v for k, v in os.environ.items() if k.casefold() in allow}
    env.update(PYTHONIOENCODING="utf-8", GIT_TERMINAL_PROMPT="0", GIT_OPTIONAL_LOCKS="0")
    return env


def _program(command):
    if not isinstance(command, str) or not command.strip():
        raise ValueError("未配置程序路径")
    if Path(command).is_absolute():
        program = Path(command)
    elif "/" not in command and "\\" not in command and ":" not in command:
        # Restrict lookup to absolute entries from PATH, never the project cwd.
        candidates = [Path(entry.strip('"')) for entry in os.get_exec_path() if entry.strip('"')]
        names = [command + ".exe", command] if os.name == "nt" else [command]
        program = next((base / n for base in candidates if base.is_absolute()
                        for n in names if (base / n).is_file()), None)
    else:
        raise ValueError("程序须用绝对路径或 PATH 中的命令名")
    if not program or not program.is_file():
        raise ValueError("找不到所需的可执行程序")
    if os.name == "nt" and program.suffix.lower() != ".exe":
        raise ValueError("请指定 .exe 程序，例如 node.exe 配合脚本参数")
    return str(program.resolve())


@contextlib.contextmanager
def _process(argv, root, cancelled):
    """A single subprocess with bounded output and wall time. No shell expansion."""
    _check(cancelled)
    env = _environment()
    env["GIT_CEILING_DIRECTORIES"] = str(root.parent)
    with subprocess.Popen(argv, cwd=root, env=env, shell=False,
                          stdin=subprocess.DEVNULL,
                          stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                          creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
                          start_new_session=os.name != "nt") as proc:
        output = queue.Queue(maxsize=64)
        stopped = threading.Event()
        deadline = time.monotonic() + 90

        def reader():
            try:
                while not stopped.is_set():
                    data = proc.stdout.read1(8192)
                    while not stopped.is_set():
                        try:
                            output.put(data, timeout=0.2)
                            break
                        except queue.Full:
                            pass
                    if not data or len(data) > _MAX_FILE:
                        break
            except (ValueError, OSError):
                pass

        def receive():
            while True:
                _check(cancelled)
                if time.monotonic() > deadline:
                    raise ValueError("工具运行超时")
                try:
                    data = output.get(timeout=0.12)
                    if len(data) > _MAX_FILE:
                        raise ValueError("工具数据过大")
                    return data
                except queue.Empty:
                    pass

        thread = threading.Thread(target=reader, daemon=True, name="tool-stdout")
        thread.start()
        try:
            yield proc, receive
        finally:
            stopped.set()
            if proc.poll() is None:
                with contextlib.suppress(OSError, subprocess.SubprocessError):
                    if os.name == "nt":
                        kill = Path(os.environ["SystemRoot"]) / "System32" / "taskkill.exe"
                        subprocess.run([str(kill), "/PID", str(proc.pid), "/T", "/F"], timeout=3,
                                       creationflags=subprocess.CREATE_NO_WINDOW, capture_output=True)
                    else:
                        os.killpg(proc.pid, signal.SIGKILL)
                with contextlib.suppress(OSError):
                    proc.kill()
            thread.join(timeout=1)


def _command(argv, root, cancelled):
    with _process(argv, root, cancelled) as (proc, receive):
        data = bytearray()
        while chunk := receive():
            data.extend(chunk)
            if len(data) > _MAX_FILE:
                raise ValueError("命令输出超出 1 MiB，已中止")
        try:
            code = proc.wait(timeout=3)
        except subprocess.TimeoutExpired:
            raise ValueError("命令关闭了输出流但未退出") from None
    return f"退出码 {code}\n" + data.decode("utf-8", errors="replace")


def _perform(name, args, root, servers, confirm, cancelled, disabled_skills, configured_skills,
             delegations):
    if name == "search_knowledge":
        callback = delegations.get(name)
        if not callback:
            raise ValueError("当前 Agent 没有可检索的知识库")
        return callback(args["query"])
    if name == "list_files":
        entries = _entries(root, _path(root, args["path"]), cancelled)
        return "\n".join(sorted(p.name + ("/" if p.is_dir() else "") for p in entries)) or "空目录"
    if name == "read_file":
        start = args.get("start_line", 1)
        if start < 1:
            raise ValueError("start_line 从 1 开始")
        text, sha256 = _read(_path(root, args["path"]), with_sha256=True)
        lines = text.splitlines(keepends=True)[start-1:]
        content = "".join(lines) if lines else "[空文件或已到达文件末尾]"
        return f"文件 SHA256 {sha256}\n\n{content}"
    if name == "search_files":
        return _search(root, _path(root, args["path"]), args["query"], cancelled)
    if name == "write_file":
        return _write(root, args["path"], args["content"], confirm,
                      delegations.get('_file_changes'), delegations.get('_run_id', ''))
    if name == 'edit_file':
        return _write(root, args['path'], args['new_text'], confirm, delegations.get('_file_changes'),
                      delegations.get('_run_id', ''), args['old_text'], args.get('expected_sha256', ''))
    if name in ('list_file_changes', 'undo_file_change'):
        changes = delegations.get('_file_changes')
        if changes is None:
            raise ValueError('当前调用未配置文件修改历史')
        if name == 'list_file_changes':
            return json.dumps(changes.list(root), ensure_ascii=False)
        return changes.undo(root, args['change_id'], confirm, _path)
    if name == "list_skills":
        return "\n".join(sorted(_skills(root, cancelled, disabled_skills, configured_skills))) or "没有已启用的 Skill"
    if name == "read_skill":
        location = _skills(root, cancelled, disabled_skills, configured_skills).get(args["name"])
        if not location:
            raise ValueError("未找到指定技能")
        if isinstance(location, dict):
            resource_path = args.get("path", "").replace("\\", "/")
            if not resource_path:
                text = location.get("content", "")
                resources = location.get("files", {})
                if resources:
                    text += "\n\n可读取的附属文件\n" + "\n".join(sorted(resources))
                return text
            parts = resource_path.split("/")
            if resource_path.startswith("/") or any(part in ("", ".", "..") for part in parts):
                raise ValueError("Skill 附属文件路径无效")
            return location.get("files", {}).get(resource_path, "找不到该 UTF-8 附属文件")
        return location if isinstance(location, str) else _read(location)
    warning = f"工作目录 {root}\n该进程使用本机账号权限，可能访问项目外的文件及网络，输出会返回给模型。"
    if name in ("git_status", "git_diff"):
        argv = [_program("git"), "--no-pager", "-c", "core.fsmonitor=false", "-c", "core.quotePath=false"]
        if name == "git_status":
            argv += ["status", "--short", "--branch", "--", "."]
        else:
            argv += ["diff", "--no-ext-diff", "--no-textconv"]
            if args.get("staged"):
                argv.append("--cached")
            argv += ["--", "."]
        confirm(f"{warning}\n\n{_json(argv)}")
        return _command(argv, root, cancelled)
    if name == "powershell":
        if not args["command"].strip() or len(args["command"]) > 16_000:
            raise ValueError("命令长度必须在 1 至 16000 字符内")
        try:
            program = _program("pwsh")
        except ValueError:
            program = _program("powershell")
        argv = [program, "-NoLogo", "-NoProfile", "-NonInteractive", "-Command",
                "[Console]::OutputEncoding=[Text.Encoding]::UTF8;\n" + args["command"]]
        confirm(f"{warning}\n\n{program} -NoLogo -NoProfile -NonInteractive -Command\n{argv[-1]}")
        return _command(argv, root, cancelled)
    if name in ("mcp_list", "mcp_call"):
        server = servers[args["server"]]
        transport = server.get('transport', 'stdio')
        detail = f"MCP 服务 {_json(args['server'])}\n传输方式 {transport}"
        if transport == 'stdio':
            params = server.get('args', [])
            if not isinstance(params, list) or not all(isinstance(v, str) and '\0' not in v for v in params):
                raise ValueError('MCP 启动参数须为字符串数组')
            argv = [_program(server.get('command')), *params]
            service_root = server.get('cwd') or root
            if not isinstance(service_root, (str, Path)) or not Path(service_root).is_dir():
                raise ValueError('MCP 服务工作目录不存在')
            detail += f"\n{warning}\n启动程序与参数 {_json(argv)}\n工作目录 {Path(service_root).resolve()}"
        else:
            from mcp_runtime import remote_url
            detail += '\n服务地址 ' + remote_url(server.get('url')) + '\n调用参数会发送给该 MCP 服务。'
        callback = delegations.get('_mcp')
        if not callback:
            raise ValueError('MCP 连接管理器未初始化')
        if name == "mcp_list":
            confirm(detail + "\n查询工具清单 tools/list")
            return callback(server, cancelled=cancelled)
        parameters = json.loads(args["arguments"])
        if not isinstance(parameters, dict) or not args["name"]:
            raise ValueError("请提供 MCP 工具名称和 JSON 对象")
        confirm(detail + f"\n调用工具 {_json(args['name'])}\n参数 {_json(parameters)}")
        return callback(server, args['name'], parameters, cancelled=cancelled)
    if name == "ask_agent":
        callback = delegations.get(name)
        if not callback:
            raise ValueError("当前 Agent 未配置子 Agent")
        return callback(args["agent"], args["prompt"])
    if name == "run_workflow":
        callback = delegations.get(name)
        if not callback:
            raise ValueError("当前 Agent 未配置工作流")
        confirm(f"运行已绑定的工作流 {_json(args['workflow'])}\n输入内容\n{args['question']}")
        return callback(args["workflow"], args["question"])
    raise ValueError("未授权使用此工具")


def _action(name, args, root, schemas, servers, emit, approve, cancelled, key, disabled_skills,
            configured_skills, delegations):
    if name not in schemas:
        return "未授权使用此工具，请勿重试", True
    _check(cancelled)
    emit("tool", {"name": name, "status": "running", "summary": "正在处理"})

    def confirm(details):
        _check(cancelled)
        if key and len(key) >= 8 and key in details:
            raise ValueError("操作内容包含模型密钥，已阻止")
        if approve(name, details) is not True:
            raise _Denied()
        _check(cancelled)

    try:
        parsed = _args(schemas[name], args)
        output = _perform(name, parsed, root, servers, confirm, cancelled, disabled_skills,
                          configured_skills, delegations)
        state, summary = "done", "已完成"
    except _Denied:
        state, summary = "denied", "已拒绝"
        output = "用户拒绝操作。请停止该操作，不要换用其他方式重试。"
    except (OSError, subprocess.SubprocessError):
        state, summary = "error", "无法访问文件或启动程序"
        output = summary
    except (UnicodeError, json.JSONDecodeError, TypeError, KeyError, OverflowError):
        state, summary = "error", "工具数据格式不正确"
        output = summary
    except ValueError as exc:
        state, summary = "error", "工具参数或运行状态异常"
        output = str(exc)
    _check(cancelled)
    emit("tool", {"name": name, "status": state, "summary": summary})
    return _result(_sanitize(output, key)), state != "done"


def run(config: dict, messages: list[dict], *, project: str = "", tools=(), mcp=(), disabled_skills=(),
        skill_data=None,
        agents=(), workflows=(), delegations=None,
        emit=lambda kind, data: None, approve=lambda tool, details: False,
        cancelled=lambda: False, budget=None) -> str:
    """Run one user turn through the required OpenAI Agents SDK harness."""
    try:
        from agents_harness import run as sdk_run
    except ImportError as exc:
        raise RuntimeError(
            "Agents SDK 或其依赖未安装完整。请在 Lattice 目录运行 "
            "python -m pip install -r requirements.txt 后重启服务"
        ) from exc
    import sys
    return sdk_run(sys.modules[__name__], config, messages, project=project, tools=tools, mcp=mcp,
                   disabled_skills=disabled_skills, skill_data=skill_data,
                   agents=agents, workflows=workflows, delegations=delegations,
                   emit=emit, approve=approve, cancelled=cancelled, budget=budget)
