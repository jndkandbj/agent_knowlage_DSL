"""Loopback-only contract tests for optional media and ranking providers."""

import base64
from email import policy
from email.parser import BytesParser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from io import BytesIO
import json
import threading
import unittest
from unittest.mock import patch
import wave

import model_services as services


TOKEN = "mock-local-secret-01234"
PNG = b"\x89PNG\r\n\x1a\nsample"
WAV = b"RIFF\x00\x00\x00\x00WAVE\x00\x01\r\n"


def multipart(headers, body):
    raw = ("Content-Type: " + headers["Content-Type"] + "\r\n\r\n").encode() + body
    msg = BytesParser(policy=policy.default).parsebytes(raw)
    return {part.get_param("name", header="Content-Disposition"): part for part in msg.iter_parts()}


class LocalHandler(BaseHTTPRequestHandler):
    def do_POST(self):
        record = (self.path, self.headers, self.rfile.read(int(self.headers["Content-Length"])))
        self.server.calls.append(record)
        self.send_response(self.server.status)
        self.send_header("Content-Type", "application/json")
        if self.server.status in (302, 307):
            self.send_header("Location", self.server.base + "/redirect/" + TOKEN)
        self.end_headers()
        result = self.server.reply
        self.wfile.write(result if isinstance(result, bytes) else json.dumps(result).encode())

    def log_message(self, *args):
        pass


class ModelServicesTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.http = ThreadingHTTPServer(("127.0.0.1", 0), LocalHandler)
        cls.http.base = f"http://127.0.0.1:{cls.http.server_port}/v1"
        cls.thread = threading.Thread(target=cls.http.serve_forever, args=(0.02,), daemon=True)
        cls.thread.start()
        cls.addClassCleanup(cls.http.server_close)
        cls.addClassCleanup(cls.thread.join)
        cls.addClassCleanup(cls.http.shutdown)

    def setUp(self):
        self.http.calls = []
        self.http.status = 200
        self.http.reply = {"results": [{"index": 1, "relevance_score": 0.99}, {"index": 0}]}
        self.hits = [{"text": "检索记录", "doc_id": "private-id", "score": 1},
                     {"text": "知识图谱", "doc_id": "private-title", "score": 0.5}]

    def config(self, kind="rerank", **changes):
        settings = dict(type=kind, provider="openai", url=self.http.base + "/", model="demo", api_key=TOKEN)
        return dict(settings, **changes)

    def test_validate_is_offline(self):
        for url in ("https://example.org/v2", "http://localhost:9091", "http://[::1]:5555/api",
                    "http://127.1.0.2:1000/v1"):
            self.assertIsNone(services.validate(self.config(url=url)))
        for url in ("", "https://", "http://10.0.0.1", "http://localhost.invalid", "file:///tmp",
                    "http://127.0.0.1:0", "http://localhost:65536", "http://localhost?q=" + TOKEN,
                    "https://user:" + TOKEN + "@example.org", "https://example.org#" + TOKEN,
                    "http://127.0.0.1\\wrong", "https://[::1]invalid", "https://host\n/test"):
            with self.subTest(url=url), self.assertRaises(ValueError) as exc:
                services.validate(self.config(url=url))
            self.assertNotIn(TOKEN, str(exc.exception))
        for changes in ({"type": "chat"}, {"provider": "unknown"}, {"api_key": "abc\r\nfoo"},
                        {"model": " "}, {"model": "abc\n123"}, {"url": None}):
            with self.assertRaises(ValueError):
                services.validate(self.config(**changes))
        self.assertEqual(self.http.calls, [])

    def test_ipv6_default_port_and_connection_error(self):
        with patch.object(services.client, "HTTPConnection") as http:
            http.return_value.request.side_effect = OSError(TOKEN)
            with self.assertRaises(RuntimeError) as exc:
                services.probe(self.config(url="http://[::1]/v1"))
            self.assertNotIn(TOKEN, str(exc.exception))
            self.assertEqual(http.call_args.args, ("::1", 80))
            http.return_value.close.assert_called_once()

    def test_rank_preserves_original_hits_and_omits_metadata(self):
        result = services.rerank(self.config(), "哪条有关联？", self.hits)
        self.assertIs(result[0], self.hits[1])
        self.assertIs(result[1], self.hits[0])
        path, headers, data = self.http.calls[0]
        self.assertEqual(path, "/v1/rerank")
        self.assertEqual(headers["Authorization"], "Bearer " + TOKEN)
        self.assertEqual(headers["User-Agent"], "Lattice/0.5")
        self.assertEqual(json.loads(data), {"model": "demo", "query": "哪条有关联？",
                                           "documents": ["检索记录", "知识图谱"], "top_n": 2})
        self.http.reply = {"results": [{"index": 2, "document": {"text": "replacement"}}]}
        last = {"text": "第三段"}
        self.assertEqual(services.rerank(self.config(), "检索", self.hits + [last]), [last] + self.hits)

    def test_disabled_key_error_is_actionable_and_redacted(self):
        self.http.status = 401
        self.http.reply = {"code": "API_KEY_DISABLED", "message": "disabled " + TOKEN}
        with self.assertRaisesRegex(RuntimeError, "API_KEY_DISABLED") as caught:
            services.probe(self.config())
        self.assertIn("密钥已停用", str(caught.exception))
        self.assertNotIn(TOKEN, str(caught.exception))

    def test_rank_skips_trivial_cases_and_rejects_invalid_indices(self):
        for n in (0, 1):
            self.assertEqual(services.rerank(self.config(), "查找", self.hits[:n]), self.hits[:n])
        self.assertEqual(self.http.calls, [])
        for values in ([], [True], [2], [-1], [1, 1], ["0"], [None]):
            self.http.reply = {"results": [{"index": value} for value in values]}
            with self.subTest(indices=values), self.assertRaises(RuntimeError):
                services.rerank(self.config(), "词", self.hits)

    def test_vision_types_data_urls_and_text_parts(self):
        self.http.reply = {"choices": [{"message": {"content": [
            {"type": "text", "text": "第一行"}, {"type": "text", "text": "第二行"}]}}]}
        cfg = self.config("vllm", url=self.http.base + "/chat/completions/", api_key="")
        for ext, raw, mime in (("PNG", PNG, "png"), ("jpg", b"\xff\xd8\xff", "jpeg"),
                               ("JPEG", b"\xff\xd8\xff", "jpeg"), ("webp", b"RIFF0000WEBP", "webp")):
            self.assertEqual(services.convert(cfg, "private." + ext, raw), "第一行\n第二行")
            path, headers, data = self.http.calls[-1]
            self.assertEqual(path, "/v1/chat/completions")
            self.assertNotIn("Authorization", headers)
            self.assertNotIn(b"private", data)
            payload = json.loads(data)
            self.assertFalse(payload["stream"])
            parts = payload["messages"][0]["content"]
            self.assertEqual(parts[1]["type"], "image_url")
            self.assertEqual(parts[1]["image_url"]["url"],
                             "data:image/" + mime + ";base64," + base64.b64encode(raw).decode())

    def test_audio_multipart_preserves_bytes_omits_original_filename(self):
        self.http.reply = {"text": "  原始录音\n转写内容  "}
        cfg = self.config("asr", model="中文转写")
        samples = {".wav": WAV, ".mp3": b"ID3audio", ".m4a": b"1234ftypM4A ", ".mp4": b"1234ftyp",
                   ".mpeg": b"\xff\xfb", ".mpga": b"\xff\xf3", ".ogg": b"OggS", ".flac": b"fLaC",
                   ".webm": b"\x1aE\xdf\xa3"}
        self.assertEqual(samples.keys(), services.AUDIO_EXTENSIONS)
        for ext, raw in samples.items():
            result = services.convert(cfg, 'private"\r\nX-Unsafe: yes' + ext.upper(), raw)
            self.assertEqual(result, "原始录音\n转写内容")
            path, headers, body = self.http.calls[-1]
            self.assertEqual(path, "/v1/audio/transcriptions")
            self.assertNotIn(b"private", body)
            fields = multipart(headers, body)
            self.assertEqual(fields["file"].get_filename(), "audio" + ext)
            self.assertEqual(fields["model"].get_payload(decode=True).decode(), "中文转写")
            self.assertEqual(fields["file"].get_payload(decode=True), raw)

    def test_invalid_input_rejected_before_upload(self):
        for kind, name, raw in (("asr", "wrong.wav", PNG), ("vllm", "wrong.png", WAV),
                                ("rerank", "photo.png", PNG), ("vllm", "photo.svg", PNG),
                                ("asr", "x.wav", b""), ("vllm", "photo.png", "invalid"),
                                ("asr", "large.wav", WAV + bytes(services.MAX_BYTES))):
            with self.subTest(file=name), self.assertRaises(ValueError):
                services.convert(self.config(kind), name, raw)
        self.assertEqual(self.http.calls, [])

    def test_built_in_samples(self):
        self.assertIn("成功", services.probe(self.config()))
        self.http.reply = {"choices": [{"message": {"content": "OK"}}]}
        self.assertIn("成功", services.probe(self.config("vllm")))
        url = json.loads(self.http.calls[-1][2])["messages"][0]["content"][1]["image_url"]["url"]
        self.assertTrue(base64.b64decode(url.split(",")[1]).startswith(PNG[:8]))
        self.http.reply = {"text": ""}
        self.assertIn("成功", services.probe(self.config("asr")))
        sample = multipart(*self.http.calls[-1][1:])["file"].get_payload(decode=True)
        with wave.open(BytesIO(sample)) as wav:
            self.assertEqual(wav.getnframes(), 8000)
            self.assertEqual(wav.readframes(8000), bytes(16000))
        with self.assertRaises(RuntimeError):
            services.convert(self.config("asr"), "empty.wav", WAV)

    def test_errors_never_echo_server_details_or_follow_redirects(self):
        for i, status in enumerate((302, 307, 401, 403, 429, 500), 1):
            self.http.status = status
            self.http.reply = {"error": TOKEN}
            with self.assertRaisesRegex(RuntimeError, str(status)) as exc:
                services.probe(self.config())
            self.assertNotIn(TOKEN, str(exc.exception))
            self.assertEqual(len(self.http.calls), i)

    def test_invalid_or_truncated_results_are_not_imported(self):
        for result in (TOKEN.encode(), {"error": TOKEN}, [], {"choices": [{"message": None}]},
                       {"choices": [{"finish_reason": "length", "message": {"content": TOKEN}}]},
                       {"choices": [{"message": {"content": "\x00"}}]}):
            self.http.reply = result
            with self.assertRaises(RuntimeError) as exc:
                services.convert(self.config("vllm"), "page.png", PNG)
            self.assertNotIn(TOKEN, str(exc.exception))
        self.http.reply = {"text": "x" * 128}
        with patch.object(services, "_MAX_RESPONSE", 100), self.assertRaisesRegex(RuntimeError, "过大"):
            services.convert(self.config("asr"), "file.wav", WAV)
