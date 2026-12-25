"""Local-only tests for model discovery and pagination handling."""
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import threading
import unittest

import model_discovery


class DiscoveryTest(unittest.TestCase):
    def test_fetches_same_origin_models_and_returns_only_safe_fields(self):
        rows = [{"id": "z-model", "owned_by": "provider", "created": 123},
                {"id": "a-model", "owned_by": "provider", "api_key": "secret"},
                {"id": "secret", "owned_by": "provider"}, {"id": "bad\nmodel"}]
        requests = []

        class Handler(BaseHTTPRequestHandler):
            def do_GET(self):
                requests.append((self.path, self.headers.get("Authorization"), self.headers.get("User-Agent")))
                body = json.dumps({"data": rows}).encode()
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def log_message(self, *args):
                pass

        with ThreadingHTTPServer(("127.0.0.1", 0), Handler) as server:
            thread = threading.Thread(target=server.serve_forever, daemon=True)
            thread.start()
            try:
                result = model_discovery.discover({"type": "chat", "provider": "openai", "model": "gpt-mini",
                                                   "url": f"http://127.0.0.1:{server.server_port}/v1/chat/completions",
                                                   "api_key": "secret"})
            finally:
                server.shutdown()
                thread.join()
        self.assertEqual(result, [{"id": "a-model", "owned_by": "provider"},
                                  {"id": "z-model", "owned_by": "provider"}])
        self.assertEqual(requests[0][0], "/v1/models")
        self.assertEqual(requests[0][1], "Bearer secret")
        self.assertEqual(requests[0][2], model_discovery.USER_AGENT)

    def test_rejects_pagination_and_unsupported_protocol(self):
        with self.assertRaisesRegex(ValueError, "OpenAI 兼容"):
            model_discovery.discover({"provider": "anthropic"})

        class Handler(BaseHTTPRequestHandler):
            def do_GET(self):
                body = b'{"data":[{"id":"first"}],"has_more":true}'
                self.send_response(200)
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def log_message(self, *args):
                pass

        with ThreadingHTTPServer(("127.0.0.1", 0), Handler) as server:
            thread = threading.Thread(target=server.serve_forever, daemon=True)
            thread.start()
            try:
                with self.assertRaisesRegex(RuntimeError, "分页"):
                    model_discovery.discover({"type": "chat", "provider": "openai", "model": "gpt-mini",
                                              "url": f"http://127.0.0.1:{server.server_port}/v1",
                                              "api_key": ""})
            finally:
                server.shutdown()
                thread.join()


if __name__ == "__main__":
    unittest.main()
