"""AI connection smoke tests against a local fake OpenAI-compatible server."""

from __future__ import annotations

import json
import threading
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from packparser.ui.agent import normalize_endpoint, probe_connection

KEY = "test-connection-key-1234"


class FakeAPI(BaseHTTPRequestHandler):
    def log_message(self, *_args):
        pass

    def do_GET(self):  # noqa: N802
        if self.headers.get("Authorization") != f"Bearer {KEY}":
            body = json.dumps({"error": {"message": "bad key"}}).encode()
            self.send_response(401)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
            return
        if self.path in ("/models", "/v1/models"):
            body = json.dumps({"data": [{"id": "test-model"}]}).encode()
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
            return
        self.send_response(404)
        self.end_headers()


class FakeHTML(BaseHTTPRequestHandler):
    def log_message(self, *_args):
        pass

    def do_GET(self):  # noqa: N802
        body = b"<!DOCTYPE html><html><body>not an API</body></html>"
        self.send_response(200)
        self.send_header("Content-Type", "text/html")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)


class AgentConnectionTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.api = ThreadingHTTPServer(("127.0.0.1", 0), FakeAPI)
        cls.api_thread = threading.Thread(target=cls.api.serve_forever, daemon=True)
        cls.api_thread.start()
        cls.api_base = f"http://127.0.0.1:{cls.api.server_address[1]}"
        cls.html = ThreadingHTTPServer(("127.0.0.1", 0), FakeHTML)
        cls.html_thread = threading.Thread(target=cls.html.serve_forever, daemon=True)
        cls.html_thread.start()
        cls.html_base = f"http://127.0.0.1:{cls.html.server_address[1]}"

    @classmethod
    def tearDownClass(cls):
        for server in (cls.api, cls.html):
            server.shutdown()
            server.server_close()

    def test_normalize_endpoint(self):
        self.assertEqual(normalize_endpoint('"sk-abc"', '"https://x.example/v1/"'),
                         ("sk-abc", "https://x.example/v1"))
        self.assertEqual(normalize_endpoint("Bearer sk-abc", "https://x.example/v1"),
                         ("sk-abc", "https://x.example/v1"))
        key, base = normalize_endpoint("https://x.example/v1", "")
        self.assertEqual((key, base), ("", "https://x.example/v1"))

    def test_valid_key_connects(self):
        self.assertEqual(probe_connection(KEY, self.api_base + "/v1"), "")

    def test_bad_key_is_reported_without_echoing_it(self):
        message = probe_connection("wrong-connection-key", self.api_base + "/v1")
        self.assertIn("401", message)
        self.assertNotIn("wrong-connection-key", message)

    def test_html_endpoint_is_not_accepted_as_api(self):
        message = probe_connection(KEY, self.html_base)
        self.assertIn("web page", message.lower())


if __name__ == "__main__":
    unittest.main()
