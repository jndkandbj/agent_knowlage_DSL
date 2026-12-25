"""Exercise SDK MCP transports through local protocol fixtures."""
import asyncio
from contextlib import contextmanager
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
from pathlib import Path
import queue
import sys
import tempfile
import threading
import time
import unittest

import engine
from mcp_runtime import Pool, http_client_factory, remote_url


TOOL = dict(name='echo',description='echo',inputSchema=dict(type='object',properties={}))


def rpc(message, fail=False):
    method = message.get('method')
    if 'id' not in message:
        return None
    result = ({'protocolVersion':'2025-11-25', 'capabilities':{'tools':{}},
               'serverInfo':{'name':'test-mcp','version':'1'}} if method=='initialize' else
              {'tools':[TOOL]} if method=='tools/list' else
              {'content':[{'type':'text','text':json.dumps(message.get('params',{}).get('arguments',{}))}], 'isError':False})
    if fail and method == 'tools/call':
        return {'jsonrpc':'2.0','id':message['id'],'error':{'code':-32603,'message':'deliberate failure'}}
    return {'jsonrpc':'2.0','id':message['id'],'result':result}


@contextmanager
def http_mcp(transport, fail=False, cross_origin=None):
    events, records, stopping = queue.Queue(), [], threading.Event()
    class Handler(BaseHTTPRequestHandler):
        protocol_version = 'HTTP/1.1'
        def do_GET(self):
            records.append(('GET',self.path,self.headers.get('Authorization'),{}))
            if transport != 'sse':
                self.send_error(405)
                return
            self.send_response(200)
            self.send_header('Content-Type','text/event-stream')
            self.send_header('Cache-Control','no-cache')
            self.send_header('Connection','close')
            self.end_headers()
            endpoint = cross_origin or '/messages'
            self.wfile.write(('event: endpoint\ndata: '+endpoint+'\n\n').encode())
            self.wfile.flush()
            try:
                while not stopping.is_set():
                    try:
                        message = events.get(timeout=.05)
                    except queue.Empty:
                        continue
                    self.wfile.write(('event: message\ndata: '+json.dumps(message)+'\n\n').encode())
                    self.wfile.flush()
            except OSError:
                pass
            self.close_connection = True
        def do_POST(self):
            message = json.loads(self.rfile.read(int(self.headers.get('Content-Length',0))))
            records.append(('POST',self.path,self.headers.get('Authorization'),message))
            response = rpc(message, fail)
            if transport == 'sse':
                if response:
                    events.put(response)
                self.reply(202,b'')
            elif response:
                self.reply(200,json.dumps(response).encode())
            else:
                self.reply(202,b'')
        def do_DELETE(self):
            self.reply(200,b'')
        def reply(self,status,body):
            try:
                self.send_response(status)
                self.send_header('Content-Type','application/json')
                self.send_header('Content-Length',str(len(body)))
                self.end_headers()
                self.wfile.write(body)
            except OSError:
                pass
        def log_message(self,*args):
            pass
    with ThreadingHTTPServer(('127.0.0.1',0),Handler) as server:
        thread = threading.Thread(target=server.serve_forever,kwargs={'poll_interval':.01},daemon=True)
        thread.start()
        try:
            yield dict(name='fixture',transport=transport,url=f'http://127.0.0.1:{server.server_port}/mcp',_token='test-mcp-secret'), records
        finally:
            stopping.set()
            server.shutdown()
            thread.join(3)


class MCPRuntimeTest(unittest.TestCase):
    def setUp(self):
        self.events = []
        self.pool = Pool(Path.cwd(),engine._environment(),lambda k,v:self.events.append((k,v)))
        self.addCleanup(self.pool.close)

    def verify_reuse(self,config,records):
        result = json.loads(self.pool.request(config))
        self.assertEqual(result[0]['name'],'echo')
        for i in range(2):
            answer = json.loads(self.pool.request(config,'echo',{'text':str(i)}))
            self.assertEqual(json.loads(answer['content'][0]['text']),{'text':str(i)})
        self.assertEqual(sum(m.get('method')=='initialize' for _,_,_,m in records),1)
        self.assertEqual(sum(m.get('method')=='tools/call' for _,_,_,m in records),2)
        self.pool.close()
        self.assertTrue(all(not c.thread.is_alive() for c in self.pool.connections.values()))
        self.assertIn('closed',[v['status'] for k,v in self.events])
        self.assertNotIn('cleanup_error',[v['status'] for k,v in self.events])
        self.assertNotIn('test-mcp-secret',json.dumps(self.events))

    def test_streamable_http_reuses_connection_and_sends_bearer(self):
        with http_mcp('streamable_http') as (config,records):
            self.verify_reuse(config,records)
            self.assertTrue(all(auth=='Bearer test-mcp-secret' for method,_,auth,_ in records if method=='POST'))

    def test_sse_reuses_connection_and_sends_bearer(self):
        with http_mcp('sse') as (config,records):
            self.verify_reuse(config,records)
            self.assertEqual(sum(method=='GET' for method,_,_,_ in records),1)

    def test_stdio_reuses_process_and_cleans_up(self):
        with tempfile.TemporaryDirectory() as tmp:
            script = Path(tmp)/'server.py'
            log = Path(tmp)/'calls.jsonl'
            script.write_text('import sys,json\nTOOL='+repr(TOOL)+'\n'+
                'for line in sys.stdin:\n'
                ' m=json.loads(line)\n'
                ' with open(sys.argv[1],"a") as f: f.write(json.dumps(m)+"\\n")\n'
                ' if "id" not in m: continue\n'
                ' method=m.get("method")\n'
                ' r=({"protocolVersion":"2025-11-25","capabilities":{"tools":{}},"serverInfo":{"name":"test","version":"1"}} if method=="initialize" else {"tools":[TOOL]} if method=="tools/list" else {"content":[{"type":"text","text":json.dumps(m.get("params",{}).get("arguments",{}))}]})\n'
                ' print(json.dumps({"jsonrpc":"2.0","id":m["id"],"result":r}),flush=True)\n',encoding='utf-8')
            config = dict(name='stdio',transport='stdio',command=sys.executable,args=[str(script),str(log)])
            self.pool.request(config)
            self.pool.request(config,'echo',{'text':'one'})
            self.pool.request(config,'echo',{'text':'two'})
            self.pool.close()
            records = [json.loads(line) for line in log.read_text().splitlines()]
            self.assertEqual(sum(m.get('method')=='initialize' for m in records),1)
            self.assertEqual(sum(m.get('method')=='tools/call' for m in records),2)
            self.assertFalse(self.pool.connections['stdio'].thread.is_alive())
            self.assertNotIn('cleanup_error',[v['status'] for k,v in self.events])

    def test_failed_request_is_never_retried_or_reconnected(self):
        with http_mcp('streamable_http',fail=True) as (config,records):
            with self.assertRaisesRegex(ValueError,'未自动重试'):
                self.pool.request(config,'echo',{})
            with self.assertRaises(ValueError):
                self.pool.request(config,'echo',{})
            self.assertEqual(sum(m.get('method')=='initialize' for _,_,_,m in records),1)
            self.assertEqual(sum(m.get('method')=='tools/call' for _,_,_,m in records),1)

    def test_remote_url_rejects_credentials_and_invalid_transports(self):
        for url in ['http://example.com/mcp','https://a:b@example.com/mcp','https://a.test/mcp?token=x',
                    'https://a.test/#x','https://a.test:99999','https://a.test/\\host','https://a.test/a b']:
            with self.subTest(url=url):
                with self.assertRaises(ValueError):
                    remote_url(url)
        self.assertEqual(remote_url('http://127.0.0.1:1234/mcp'),'http://127.0.0.1:1234/mcp')

    def test_http_client_blocks_cross_origin_before_sending_request(self):
        async def test():
            async with http_client_factory('https://example.com/mcp')() as client:
                with self.assertRaisesRegex(ValueError,'其他来源'):
                    await client.post('https://other.example.com/tool',headers={'Authorization':'Bearer secret'})
        asyncio.run(test())

    def test_cancel_closes_owner_and_rejects_further_requests(self):
        with http_mcp('streamable_http') as (config,records):
            self.pool.request(config)
            connection = self.pool.connections[config['name']]
            connection.cancel()
            connection.thread.join(3)
            self.assertFalse(connection.thread.is_alive())
            with self.assertRaises(ValueError):
                self.pool.request(config,'echo',{})

    def test_cancel_inflight_call_cleans_up_in_the_owner_task(self):
        started, cleaned, stop = threading.Event(), threading.Event(), threading.Event()
        class Server:
            async def connect(self):
                self.owner = asyncio.current_task()
            async def call_tool(self, name, arguments):
                started.set()
                await asyncio.sleep(60)
            async def cleanup(self):
                if self.owner is asyncio.current_task():
                    cleaned.set()
        pool = Pool(Path.cwd(), {}, factory=lambda *_: Server())
        errors = []
        def request():
            try:
                pool.request(dict(name='slow'), 'echo', {}, stop.is_set)
            except RuntimeError as exc:
                errors.append(str(exc))
        thread = threading.Thread(target=request)
        thread.start()
        try:
            self.assertTrue(started.wait(3))
            stop.set()
            thread.join(3)
            self.assertFalse(thread.is_alive())
            self.assertEqual(errors,['已取消'])
        finally:
            stop.set()
            pool.close()
            thread.join(3)
        self.assertTrue(cleaned.is_set())
        self.assertFalse(pool.connections['slow'].thread.is_alive())


if __name__ == '__main__':
    unittest.main()
