"""Run-scoped SDK MCP connections, owned and closed by the same async task."""
import asyncio
import contextlib
import json
import queue
import threading
import time
from urllib.parse import urlsplit


def http_client_factory(url):
    # MCP 1 uses httpx, MCP 2 uses httpx2. Both expose the same client surface.
    from importlib import import_module
    from importlib.metadata import version
    httpx = import_module('httpx2' if int(version('mcp').split('.')[0]) >= 2 else 'httpx')
    endpoint = httpx.URL(url)

    async def check_origin(request):
        target = request.url
        if (target.scheme, target.host, target.port) != (endpoint.scheme, endpoint.host, endpoint.port):
            raise ValueError('MCP 禁止将凭据和调用参数发送到其他来源')

    def factory(headers=None, timeout=None, auth=None):
        return httpx.AsyncClient(headers=headers, timeout=timeout, auth=auth,
            follow_redirects=False, event_hooks={'request': [check_origin]})
    return factory


def remote_url(value):
    if not isinstance(value, str) or len(value) > 2048 or any(c.isspace() for c in value):
        raise ValueError('MCP URL 无效')
    try:
        url = urlsplit(value)
        port = url.port
    except ValueError:
        raise ValueError('MCP URL 无效') from None
    if (not url.hostname or url.username is not None or url.password is not None
            or url.query or url.fragment or '\\' in value or any(ord(c) < 32 for c in value)):
        raise ValueError('MCP URL 不能包含凭据、查询参数或片段')
    if url.scheme != 'https' and not (url.scheme == 'http' and url.hostname in ('localhost', '127.0.0.1', '::1')):
        raise ValueError('远程 MCP 须使用 HTTPS，本机回环地址可使用 HTTP')
    return value


def create_server(config, root, environment):
    from agents.mcp import MCPServerStdio, MCPServerSse, MCPServerStreamableHttp
    common = dict(name=config['name'], cache_tools_list=True,
                  client_session_timeout_seconds=40, max_retry_attempts=0)
    transport = config.get('transport', 'stdio')
    if transport == 'stdio':
        import engine
        return MCPServerStdio(params=dict(command=engine._program(config.get('command')),
            args=config.get('args', []), cwd=str(config.get('cwd') or root), env=environment), **common)
    url = remote_url(config.get('url'))
    params = dict(url=url, timeout=15, sse_read_timeout=45, httpx_client_factory=http_client_factory(url))
    if config.get('_token'):
        params['headers'] = {'Authorization': 'Bearer ' + config['_token']}
    if transport == 'sse':
        return MCPServerSse(params=params, **common)
    if transport == 'streamable_http':
        return MCPServerStreamableHttp(params=params, renew_expired_session=False, **common)
    raise ValueError('未知 MCP 传输方式')


class Connection:
    def __init__(self, config, root, environment, emit, factory=create_server):
        self.config, self.root, self.environment = config, root, environment
        self.emit, self.factory = emit, factory
        self.requests = queue.Queue()
        self.ready, self.finished = threading.Event(), threading.Event()
        self.loop = self.task = None
        self.failed = False
        self.thread = threading.Thread(target=self._main, daemon=True, name='lattice-mcp-owner')
        self.thread.start()

    def _main(self):
        try:
            asyncio.run(self._owner())
        except BaseException:
            self.failed = True
            self.emit('mcp', dict(server=self.config['name'], status='error'))
        finally:
            self.finished.set()

    async def _owner(self):
        self.loop, self.task = asyncio.get_running_loop(), asyncio.current_task()
        server, response = None, None
        self.ready.set()
        try:
            while True:
                try:
                    request = self.requests.get_nowait()
                except queue.Empty:
                    await asyncio.sleep(.02)
                    continue
                if request is None:
                    break
                name, arguments, response = request
                if server is None:
                    self.emit('mcp', dict(server=self.config['name'], status='connecting'))
                    server = self.factory(self.config, self.root, self.environment)
                    async with asyncio.timeout(45):
                        await server.connect()
                    self.emit('mcp', dict(server=self.config['name'], status='connected'))
                async with asyncio.timeout(45):
                    value = await server.list_tools() if name is None else await server.call_tool(name, arguments)
                if isinstance(value, list):
                    value = [v.model_dump(by_alias=True, exclude_none=True) for v in value]
                else:
                    value = value.model_dump(by_alias=True, exclude_none=True)
                response.put((True, json.dumps(value, ensure_ascii=False)))
                response = None
        except BaseException:
            # A failed request can have reached the server. Never reconnect/replay it.
            self.failed = True
            self.emit('mcp', dict(server=self.config['name'], status='error'))
            if response is not None:
                response.put((False, 'MCP 连接或调用失败，未自动重试。调用可能已经执行，请先核对服务端结果'))
        finally:
            if server is not None:
                try:
                    await server.cleanup()
                except BaseException:
                    self.emit('mcp', dict(server=self.config['name'], status='cleanup_error'))
                else:
                    self.emit('mcp', dict(server=self.config['name'], status='closed'))

    def cancel(self):
        if self.ready.wait(1) and not self.finished.is_set():
            with contextlib.suppress(RuntimeError):
                self.loop.call_soon_threadsafe(self.task.cancel)

    def request(self, name, arguments, cancelled):
        if self.failed or self.finished.is_set():
            raise ValueError('本轮 MCP 连接已关闭，请核对上次调用结果后重新发起任务')
        response = queue.Queue(maxsize=1)
        self.requests.put((name, arguments, response))
        deadline = time.monotonic() + 92
        while True:
            if cancelled():
                self.cancel()
                raise RuntimeError('已取消')
            try:
                ok, value = response.get(timeout=.05)
                if not ok:
                    raise ValueError(value)
                if len(value.encode('utf-8')) > 1_048_576:
                    raise ValueError('MCP 结果超过 1 MiB，请缩小查询范围')
                return value
            except queue.Empty:
                if self.finished.is_set() or time.monotonic() > deadline:
                    self.cancel()
                    raise ValueError('MCP 连接已中断，未自动重试。请核对服务端结果') from None

    def close(self):
        self.requests.put(None)
        self.thread.join(5)
        if self.thread.is_alive():
            self.cancel()
            self.thread.join(5)
        if self.thread.is_alive():
            self.emit('mcp', dict(server=self.config['name'], status='cleanup_error'))


class Pool:
    def __init__(self, root, environment, emit=lambda *_: None, factory=create_server):
        self.root, self.environment, self.emit, self.factory = root, environment, emit, factory
        self.connections = {}

    def request(self, config, name=None, arguments=None, cancelled=lambda: False):
        if cancelled():
            raise RuntimeError('已取消')
        key = config['name']
        if key not in self.connections:
            self.connections[key] = Connection(config, self.root, self.environment, self.emit, self.factory)
        return self.connections[key].request(name, arguments, cancelled)

    def close(self):
        for connection in self.connections.values():
            connection.close()
