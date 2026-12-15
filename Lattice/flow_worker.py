"""Private stdio peer for workflow.run. It executes trusted Python as this user."""

import io
import json
import sys
import threading
import traceback


_INPUT = sys.stdin.buffer
_OUTPUT = sys.stdout.buffer
_WRITE = threading.Lock()
_CALL = threading.Lock()
_SCRIPT_NAME = "<工作流>"
_MAX_TEXT = 200_000


def _send(kind, **fields):
    data = json.dumps({"type": kind, **fields}, ensure_ascii=False, allow_nan=False)
    raw = data.encode("utf-8", "replace") + b"\n"
    with _WRITE:
        _OUTPUT.write(raw)
        _OUTPUT.flush()


def _read():
    line = _INPUT.readline(3_000_000)
    if not line or not line.endswith(b"\n"):
        raise RuntimeError("工作流控制通道已关闭")
    return json.loads(line)


class _Log(io.TextIOBase):
    """Keep protocol frames separate from print() and ordinary Python logging."""

    def __init__(self):
        super().__init__()
        self.pending = ""
        self.lock = threading.RLock()

    @property
    def encoding(self):
        return "utf-8"

    def writable(self):
        return True

    def write(self, value):
        if not isinstance(value, str):
            raise TypeError("日志须为字符串")
        with self.lock:
            self.pending += value
            while "\n" in self.pending or len(self.pending) >= 8000:
                count = self.pending.find("\n", 0, 8000)
                end = count + 1 if count >= 0 else 8000
                text = self.pending[:end].rstrip("\r\n")
                self.pending = self.pending[end:]
                if text:
                    _send("log", text=text)
        return len(value)

    def flush(self):
        with self.lock:
            if self.pending:
                _send("log", text=self.pending)
                self.pending = ""


def _ask(agent, prompt):
    if not isinstance(agent, str) or not agent.strip() or len(agent) > 256:
        raise ValueError("ask 的第一个参数须为 Agent 名称或 ID")
    if not isinstance(prompt, str) or not prompt.strip() or len(prompt) > _MAX_TEXT:
        raise ValueError("ask 的提问须为 1 至 200000 字符的文本")
    with _CALL:
        sys.stdout.flush()
        _send("ask", agent=agent.strip(), prompt=prompt)
        response = _read()
        if "error" in response:
            raise RuntimeError(response["error"])
        return response["output"]


def _main():
    initial = _read()
    logs = _Log()
    sys.stdin = io.StringIO("")
    sys.stdout = sys.stderr = logs
    scope = {"__name__": "__main__", "question": initial["question"], "ask": _ask}
    try:
        code = compile(initial["script"], _SCRIPT_NAME, "exec")
        exec(code, scope)
        result = scope.get("result")
        if not isinstance(result, str):
            raise ValueError("脚本结束前请将最终文本赋给 result")
        if len(result) > _MAX_TEXT:
            raise ValueError("最终结果不能超过 200000 个字符")
    except BaseException as exc:
        logs.flush()
        line = getattr(exc, "lineno", None)
        if not line:
            frames = traceback.extract_tb(exc.__traceback__)
            line = next((f.lineno for f in reversed(frames) if f.filename == _SCRIPT_NAME), None)
        location = f"第 {line} 行 · " if line else ""
        _send("error", text=location + type(exc).__name__ + " · " + str(exc)[:3000])
    else:
        logs.flush()
        _send("result", text=result)


if __name__ == "__main__":
    _main()
