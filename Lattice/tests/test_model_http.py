"""Offline checks for diagnostics. No service calls or real credentials."""

import json
import unittest

from model_http import MAX_ERROR_BYTES, USER_AGENT, http_error


TOKEN = "test-private-local-token-123"


def body(value):
    return json.dumps(value, ensure_ascii=False).encode()


class HttpErrorTest(unittest.TestCase):
    def test_actual_app_user_agent(self):
        self.assertEqual(USER_AGENT, "Lattice/0.2")

    def test_disabled_key_is_actionable(self):
        error = http_error(401, body({"code": "API_KEY_DISABLED", "message": "API key is disabled"}))
        self.assertIsInstance(error, RuntimeError)
        self.assertIn("密钥已停用", str(error))
        self.assertIn("API_KEY_DISABLED", str(error))

    def test_gateway_status_hints(self):
        cases = {
            502: "模型网关或其上游服务异常",
            503: "模型服务暂时不可用",
            504: "模型上游响应超时",
        }
        for status, phrase in cases.items():
            for raw in (b"", b"<html>private-gateway-page</html>",
                        body({"message": "gateway failure", "request": "private-request-body"})):
                with self.subTest(status=status, raw=raw):
                    text = str(http_error(status, raw))
                    self.assertIn(f"HTTP {status}", text)
                    self.assertIn(phrase, text)
                    self.assertNotIn("请检查服务配置", text)
                    self.assertNotIn("private-gateway-page", text)
                    self.assertNotIn("private-request-body", text)

    def test_gateway_error_details_redact_key_and_ignore_request(self):
        raw = body({"error_code": "origin_bad_gateway",
                    "message": "upstream unavailable " + TOKEN,
                    "request": {"messages": "private-request-body", "api_key": TOKEN}})
        text = str(http_error(502, raw, TOKEN))
        self.assertIn("origin_bad_gateway", text)
        self.assertIn("模型网关或其上游服务异常", text)
        self.assertNotIn(TOKEN, text)
        self.assertNotIn("private-request-body", text)

    def test_cloudflare_signature_rejection(self):
        for value in (1010, "1010"):
            text = str(http_error(403, body({"error_code": value, "detail": "blocked"})))
            self.assertIn("客户端标识被服务拒绝", text)
            self.assertIn("1010", text)
        self.assertIn("1010", str(http_error(403, body({"error_name": "browser_signature_banned"}))))

    def test_nested_error_fields_only(self):
        text = str(http_error(404, body({"error": {"code": "model_not_found", "type": "invalid_request",
                                                  "message": "Model is unavailable", "debug": TOKEN},
                                         "headers": {"secret": TOKEN}, "trace": TOKEN}), TOKEN))
        for phrase in ("model_not_found", "invalid_request", "Model is unavailable"):
            self.assertIn(phrase, text)
        self.assertNotIn(TOKEN, text)
        self.assertNotIn("headers", text)
        self.assertNotIn("debug", text)

    def test_explicit_and_pattern_credentials_redacted(self):
        message = (f"bad key {TOKEN} Bearer bearer-private-token sk-abcdefghijklmnopqrst "
                   'api_key="another-secret" password=private-password '
                   "https://user:pass@example.org/v1?token=private-url-token")
        text = str(http_error(401, body({"message": message}), TOKEN))
        for secret in (TOKEN, "bearer-private-token", "sk-abcdefghijklmnopqrst", "another-secret",
                       "private-password", "private-url-token", "user:pass"):
            self.assertNotIn(secret, text)
        self.assertIn("隐藏", text)

    def test_redaction_before_display_truncation(self):
        key = "local-key-" + "z" * 200
        message = "a" * 450 + key
        text = str(http_error(401, body({"message": message}), key))
        self.assertNotIn("local-key-", text)
        self.assertNotIn("z" * 20, text)

    def test_long_error_is_bounded(self):
        text = str(http_error(400, body({"code": "c" * 500, "message": "m" * 6000,
                                        "detail": "d" * 1000, "title": "t" * 1000})))
        self.assertLessEqual(len(text), 900)
        huge = body({"message": "x" * (MAX_ERROR_BYTES + 1000)})
        self.assertNotIn("x" * 20, str(http_error(400, huge)))

    def test_html_is_never_echoed(self):
        for raw in (b"<html><body>private-page</body></html>",
                    b" \n<!DOCTYPE html><script>private-page</script>"):
            text = str(http_error(403, raw))
            self.assertIn("网页或访问验证", text)
            self.assertNotIn("private-page", text)
            self.assertNotIn("<", text)

    def test_redirect_does_not_echo_body(self):
        text = str(http_error(302, body({"message": TOKEN, "code": "API_KEY_DISABLED"})))
        self.assertIn("不允许重定向", text)
        self.assertNotIn(TOKEN, text)
        self.assertNotIn("API_KEY_DISABLED", text)

    def test_malformed_and_unexpected_payloads(self):
        for raw in (b"not-json-private", b"{broken-private", b"null", b"[]", b'"private"',
                    b"\xff\xfe", b"[" * 5000, None, body({"error": [], "code": {"secret": TOKEN}})):
            with self.subTest(raw=repr(raw)[:40]):
                text = str(http_error(500, raw, TOKEN))
                self.assertIn("HTTP 500", text)
                self.assertNotIn(TOKEN, text)
                self.assertNotIn("private", text)

    def test_control_and_formatting_characters_are_removed(self):
        text = str(http_error(400, body({"message": "bad\n\r\t\u0000\u007f\u202evalue"})))
        self.assertIn("bad value", text)
        for char in ("\n", "\r", "\t", "\x00", "\x7f", "\u202e"):
            self.assertNotIn(char, text)

    def test_top_level_allowlist(self):
        text = str(http_error(400, body({"code": "bad_request", "message": "message-text",
                                        "detail": "detail-text", "title": "title-text",
                                        "request": "private-body", "api_key": TOKEN})))
        for value in ("bad_request", "message-text", "detail-text", "title-text"):
            self.assertIn(value, text)
        self.assertNotIn("private-body", text)
        self.assertNotIn(TOKEN, text)


if __name__ == "__main__":
    unittest.main()
