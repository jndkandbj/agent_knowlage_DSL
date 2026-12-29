"""Trusted local Python workflows. Agents execute only via parent-side RPC."""

from __future__ import annotations

import ast
import contextlib
from functools import lru_cache
import json
import math
import os
from pathlib import Path
import queue
import re
import signal
import subprocess
import sys
import tempfile
import threading
import time


_MAX_PACKET = 3_000_000
_MAX_TEXT = 200_000
_MAX_STEPS = 100
_MAX_LOGS = 100_000
_LOCAL = threading.local()


@lru_cache(maxsize=128)
def agent_refs(script: str) -> tuple[str, ...]:
    """List literal ask targets for search without evaluating user code."""
    try:
        tree = ast.parse(script)
    except (SyntaxError, ValueError, RecursionError):
        # A script saved by another Python version should still be editable.
        return ()
    found = []
    for node in ast.walk(tree):
        if not (isinstance(node, ast.Call) and isinstance(node.func, ast.Name)
                and node.func.id == "ask"):
            continue
        arg = node.args[0] if node.args else next(
            (kw.value for kw in node.keywords if kw.arg == "agent"), None)
        if isinstance(arg, ast.Constant) and isinstance(arg.value, str):
            name = arg.value.strip()
            if 0 < len(name) <= 256 and not re.search(r"[\ud800-\udfff]", name):
                found.append((node.lineno, node.col_offset, name))
    return tuple(dict.fromkeys(name for _, _, name in sorted(found)))


def stopped() -> bool:
    """A callback can pass this function into a cancellable model invocation."""
    flag = getattr(_LOCAL, "flag", None)
    return bool(flag and flag.is_set())


def _windows_job(proc):
    """Keep worker descendants in a kill-on-close job, including after app exit."""
    import ctypes as c
    from ctypes import wintypes as w

    class Limits(c.Structure):
        _fields_ = [
            ("process_time", c.c_int64), ("job_time", c.c_int64), ("flags", w.DWORD),
            ("min_ws", c.c_size_t), ("max_ws", c.c_size_t), ("active_processes", w.DWORD),
            ("affinity", c.c_size_t), ("priority", w.DWORD), ("scheduling", w.DWORD),
        ]

    class JobInfo(c.Structure):
        _fields_ = [
            ("limits", Limits), ("io_counters", c.c_uint64 * 6),
            ("process_memory", c.c_size_t), ("job_memory", c.c_size_t),
            ("peak_process_memory", c.c_size_t), ("peak_job_memory", c.c_size_t),
        ]

    api = c.WinDLL("kernel32", use_last_error=True)
    api.CreateJobObjectW.argtypes = [w.LPVOID, w.LPCWSTR]
    api.CreateJobObjectW.restype = w.HANDLE
    api.SetInformationJobObject.argtypes = [w.HANDLE, c.c_int, w.LPVOID, w.DWORD]
    api.SetInformationJobObject.restype = w.BOOL
    api.AssignProcessToJobObject.argtypes = [w.HANDLE, w.HANDLE]
    api.AssignProcessToJobObject.restype = w.BOOL
    api.CloseHandle.argtypes = [w.HANDLE]
    api.CloseHandle.restype = w.BOOL
    handle = api.CreateJobObjectW(None, None)
    if not handle:
        raise c.WinError(c.get_last_error())
    info = JobInfo()
    info.limits.flags = 0x2000  # JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE
    if (not api.SetInformationJobObject(handle, 9, c.byref(info), c.sizeof(info))
            or not api.AssignProcessToJobObject(handle, int(proc._handle))):
        reason = c.get_last_error()
        api.CloseHandle(handle)
        raise c.WinError(reason)
    return lambda: api.CloseHandle(handle)


@contextlib.contextmanager
def _worker():
    # No parent tokens, configuration or application paths are passed as input.
    env = {k: v for k, v in os.environ.items() if k.lower() in {
        "windir", "systemroot", "comspec", "pathext", "lang", "lc_all",
    }}
    interpreter = Path(sys.executable).resolve()
    if interpreter.name.casefold() == "pythonw.exe":
        interpreter = interpreter.with_name("python.exe")
    worker = Path(__file__).resolve().with_name("flow_worker.py")
    with tempfile.TemporaryDirectory(prefix="lattice-flow-", ignore_cleanup_errors=True) as cwd:
        env.update(TEMP=cwd, TMP=cwd, TMPDIR=cwd, HOME=cwd, USERPROFILE=cwd)
        env["PATH"] = os.pathsep.join([str(interpreter.parent), os.defpath])
        args = [str(interpreter), "-I", "-X", "utf8", "-u", str(worker)]
        with subprocess.Popen(args, cwd=cwd, env=env, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                              stderr=subprocess.DEVNULL, bufsize=65_536, start_new_session=os.name != "nt",
                              creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0)) as proc:
            release = None
            try:
                if os.name == "nt":
                    try:
                        release = _windows_job(proc)
                    except OSError as exc:
                        raise RuntimeError("无法建立 Windows 工作流进程组，脚本未执行") from exc
                yield proc
            finally:
                if release:
                    release()
                elif os.name != "nt":
                    with contextlib.suppress(OSError):
                        os.killpg(proc.pid, signal.SIGKILL)
                if proc.poll() is None:
                    with contextlib.suppress(OSError):
                        proc.kill()
                proc.wait(timeout=5)


def _invoke(ask, agent, prompt, stop, check):
    answer = queue.Queue(maxsize=1)

    def execute():
        _LOCAL.flag = stop
        try:
            if stopped():
                return
            text = ask(agent, prompt)
            if not isinstance(text, str):
                raise TypeError("Agent 须返回文本")
            if len(text) > _MAX_TEXT:
                raise ValueError("Agent 结果超过 200000 个字符")
            answer.put({"output": text})
        except Exception as exc:
            answer.put({"error": (str(exc) or type(exc).__name__)[:3000]})
        finally:
            del _LOCAL.flag

    check()
    threading.Thread(target=execute, daemon=True, name="workflow-agent").start()
    while True:
        check()
        try:
            return answer.get(timeout=0.05)
        except queue.Empty:
            pass


def _serve(proc, script, question, ask, emit, stop, check):
    inbound, outbound = queue.Queue(maxsize=16), queue.Queue(maxsize=4)

    def receive():
        while not stop.is_set():
            try:
                packet = proc.stdout.readline(_MAX_PACKET + 1)
            except (ValueError, OSError):
                packet = b""
            while not stop.is_set():
                try:
                    inbound.put(packet, timeout=0.1)
                    break
                except queue.Full:
                    continue
            if not packet or len(packet) > _MAX_PACKET:
                return

    def write():
        while not stop.is_set():
            try:
                data = outbound.get(timeout=0.1)
            except queue.Empty:
                continue
            try:
                while data and not stop.is_set():
                    n = proc.stdin.write(data)
                    if not n:
                        return
                    data = data[n:]
                proc.stdin.flush()
            except (ValueError, OSError):
                return

    def send(data):
        packet = json.dumps(data, ensure_ascii=False).encode() + b"\n"
        if len(packet) > _MAX_PACKET:
            raise ValueError("工作流消息过大")
        try:
            outbound.put_nowait(packet)
        except queue.Full:
            raise RuntimeError("工作流未读取响应") from None

    for fn in (receive, write):
        threading.Thread(target=fn, daemon=True, name="workflow-" + fn.__name__).start()
    check()
    send({"script": script, "question": question})
    steps, logs, characters = 0, 0, 0
    while True:
        check()
        try:
            packet = inbound.get(timeout=0.05)
        except queue.Empty:
            continue
        if not packet:
            raise RuntimeError("工作流子进程在返回 result 前已退出")
        if len(packet) > _MAX_PACKET:
            raise RuntimeError("工作流消息过大")
        try:
            event = json.loads(packet)
            kind = event["type"]
        except (KeyError, TypeError, ValueError, RecursionError):
            raise RuntimeError("工作流输出格式异常，请使用 print 记录日志") from None
        if kind == "ask":
            agent, prompt = event.get("agent"), event.get("prompt")
            if not (isinstance(agent, str) and 0 < len(agent) <= 256 and
                    isinstance(prompt, str) and 0 < len(prompt) <= _MAX_TEXT):
                raise RuntimeError("工作流的 Agent 或提问无效")
            steps += 1
            if steps > _MAX_STEPS:
                raise RuntimeError("本次工作流已达 100 步调用上限")
            emit("step_start", {"index": steps, "agent": agent, "status": "running",
                                "input_summary": prompt[:500], "input": prompt})
            started = time.monotonic()
            response = _invoke(ask, agent, prompt, stop, check)
            check()
            output = response.get("output") if "output" in response else "调用失败 · " + response["error"]
            failed = "error" in response
            emit("step_end", {"index": steps, "agent": agent,
                              "status": "error" if failed else "done",
                              "input_summary": prompt[:500], "input": prompt,
                              "output_summary": output[:500], "output": output,
                              "error": response.get("error", "") if failed else "",
                              "elapsed_ms": int((time.monotonic() - started) * 1000)})
            emit("step", {"agent": agent, "input": prompt, "output": output})
            send(response)
            continue
        text = event.get("text")
        if not isinstance(text, str) or len(text) > _MAX_TEXT:
            raise RuntimeError("工作流输出须为 200000 字符以内的文本")
        if kind == "result":
            return text
        if kind == "error":
            raise RuntimeError(text)
        if kind != "log":
            raise RuntimeError("工作流输出类型未知")
        logs += 1
        characters += len(text)
        if logs <= 1000 and characters <= _MAX_LOGS:
            emit("log", text)
        elif logs == 1001 or characters - len(text) <= _MAX_LOGS < characters:
            emit("log", "[日志已达上限，后续日志省略]")


def run(script: str, question: str, ask, emit=lambda kind, data: None,
        cancelled=lambda: False, timeout=600) -> str:
    """Execute a user-approved script. This is not a security sandbox.

    ask(name_or_id, prompt) runs serially in the parent. For full cancellation
    it should observe workflow.stopped() while waiting on a model response.
    """
    if not isinstance(script, str) or not script.strip() or len(script) > _MAX_TEXT:
        raise ValueError("脚本须为 1 至 200000 字符的 Python 代码")
    if not isinstance(question, str) or len(question) > _MAX_TEXT:
        raise ValueError("输入须为 200000 字符以内的文本")
    if not isinstance(timeout, (float, int)) or not math.isfinite(timeout) or timeout <= 0:
        raise ValueError("超时须为正秒数")
    deadline = time.monotonic() + timeout
    stop = threading.Event()

    def check():
        if cancelled():
            raise RuntimeError("已取消")
        if time.monotonic() >= deadline:
            raise RuntimeError("工作流运行超时")

    check()
    with _worker() as proc:
        try:
            return _serve(proc, script, question, ask, emit, stop, check)
        finally:
            stop.set()
