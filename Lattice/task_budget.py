"""Task-wide limits shared by summaries, child agents and workflows."""
import threading
import time

DEFAULTS = dict(timeout_seconds=900, max_calls=48, max_tool_calls=96, max_tokens=250000)


def limits(value=None):
    if value is None:
        return dict(DEFAULTS)
    if not isinstance(value, dict) or set(value) - set(DEFAULTS):
        raise ValueError('任务预算字段无效')
    result = dict(DEFAULTS, **value)
    for key, maximum in dict(timeout_seconds=86400, max_calls=1000, max_tool_calls=2000, max_tokens=10000000).items():
        number = result[key]
        if isinstance(number, bool) or not isinstance(number, int) or not 1 <= number <= maximum:
            raise ValueError('任务预算必须为范围内的正整数')
    return result


class TaskBudget:
    def __init__(self, config=None):
        self.limits = limits(config)
        self.started = time.monotonic()
        self.lock = threading.RLock()
        self.calls = self.tool_calls = self.charged_tokens = self.reported_tokens = 0
        self.unknown_requests = self.reserved = 0
        self.reason = ''

    def _fail(self, reason):
        self.reason = self.reason or ('整项任务预算已用尽，停止后续执行。' + reason + '。已完成结果保留，请检查后再发起新任务')
        raise RuntimeError(self.reason)

    def check(self):
        with self.lock:
            if self.reason:
                raise RuntimeError(self.reason)
            if time.monotonic() - self.started >= self.limits['timeout_seconds']:
                self._fail('达到时间上限')

    def begin(self, estimated_input, output_reserve):
        with self.lock:
            self.check()
            if self.calls >= self.limits['max_calls']:
                self._fail('达到模型请求次数上限')
            reservation = estimated_input + output_reserve
            if self.charged_tokens + self.reserved + reservation > self.limits['max_tokens']:
                self._fail('剩余 token 预算不足以容纳下一次请求的估算输入和输出预留')
            self.calls += 1
            self.reserved += reservation
            return reservation

    def finish(self, reservation, usage):
        with self.lock:
            self.reserved -= reservation
            actual = usage.get('total_tokens')
            if actual is None:
                self.unknown_requests += 1
                actual = reservation
            else:
                self.reported_tokens += actual
            self.charged_tokens += actual

    def tool(self):
        with self.lock:
            self.check()
            if self.charged_tokens + self.reserved >= self.limits['max_tokens']:
                self._fail('达到 token 用量上限')
            if self.tool_calls >= self.limits['max_tool_calls']:
                self._fail('达到工具调用次数上限')
            self.tool_calls += 1

    def snapshot(self):
        with self.lock:
            return dict(limits=self.limits, calls=self.calls, tool_calls=self.tool_calls,
                        charged_tokens=self.charged_tokens, reported_tokens=self.reported_tokens,
                        unknown_requests=self.unknown_requests, reserved_tokens=self.reserved,
                        elapsed_ms=int((time.monotonic()-self.started)*1000), reason=self.reason)
