"""Agent access: token rules for remote callers and the HTTP front end."""

from __future__ import annotations

import json
import os
import unittest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QCoreApplication

from packparser.ipc import IpcServer, _Client


class FakeSocket:
    def __init__(self):
        self.data = b""
        self.closed = False

    def write(self, data):
        self.data += bytes(data)

    def flush(self):
        pass

    def disconnectFromHost(self):  # noqa: N802 - Qt name
        self.closed = True


def http_json(raw: bytes) -> tuple[int, dict]:
    head, body = raw.split(b"\r\n\r\n", 1)
    status = int(head.split(b" ")[1])
    return status, json.loads(body.decode("utf-8")) if body else {}


class IpcAccessTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QCoreApplication.instance() or QCoreApplication([])

    def setUp(self):
        self.calls = []

        def handler(method, params):
            self.calls.append((method, params))
            if method == "boom":
                raise ValueError("bad input")
            return {"method": method, "params": params}

        self.server = IpcServer(handler, token="secret-token", network=True)

    def test_local_callers_need_no_token(self):
        ok, value = self.server._call(_Client(remote=False), "state", {})
        self.assertTrue(ok)
        self.assertEqual("state", value["method"])

    def test_remote_callers_need_the_token(self):
        client = _Client(remote=True)
        ok, value = self.server._call(client, "state", {})
        self.assertFalse(ok)
        self.assertIn("PermissionError", value)
        ok, _value = self.server._call(client, "state", {}, token="wrong")
        self.assertFalse(ok)
        ok, value = self.server._call(client, "state", {}, token="secret-token")
        self.assertTrue(ok)
        self.assertEqual(2, self.server.rejected)
        self.assertEqual([("state", {})], self.calls)

    def test_auth_method_unlocks_a_connection_until_the_token_changes(self):
        client = _Client(remote=True)
        ok, _ = self.server._call(client, "auth", {"token": "secret-token"})
        self.assertTrue(ok)
        self.assertTrue(self.server._call(client, "state", {})[0])
        self.server._clients[object()] = client  # registered connection
        self.server.set_token("fresh")
        self.assertFalse(self.server._call(client, "state", {})[0])
        self.server._clients.clear()

    def test_handler_errors_are_reported_not_raised(self):
        ok, value = self.server._call(_Client(remote=False), "boom", {})
        self.assertFalse(ok)
        self.assertIn("bad input", value)

    def test_http_call_with_bearer_token(self):
        sock = FakeSocket()
        client = _Client(remote=True)
        body = json.dumps({"method": "frame.set", "params": {"frame": 7}}).encode()
        client.buffer = (
            b"POST /call HTTP/1.1\r\nHost: x\r\nAuthorization: Bearer secret-token\r\n"
            b"Content-Type: application/json\r\nContent-Length: "
            + str(len(body)).encode() + b"\r\n\r\n" + body
        )
        self.server._read_http(sock, client)
        status, payload = http_json(sock.data)
        self.assertEqual(200, status)
        self.assertTrue(payload["ok"])
        self.assertEqual({"frame": 7}, payload["result"]["params"])
        self.assertTrue(sock.closed)

    def test_http_without_token_is_401_and_get_help_works_locally(self):
        sock = FakeSocket()
        client = _Client(remote=True)
        client.buffer = b"GET /state HTTP/1.1\r\nHost: x\r\n\r\n"
        self.server._read_http(sock, client)
        status, payload = http_json(sock.data)
        self.assertEqual(401, status)
        self.assertFalse(payload["ok"])

        sock = FakeSocket()
        client = _Client(remote=False)
        client.buffer = b"GET /help HTTP/1.1\r\nHost: x\r\n\r\n"
        self.server._read_http(sock, client)
        status, payload = http_json(sock.data)
        self.assertEqual(200, status)
        self.assertEqual("help", payload["result"]["method"])

    def test_http_waits_for_the_whole_body(self):
        sock = FakeSocket()
        client = _Client(remote=False)
        client.buffer = b"POST /call HTTP/1.1\r\nContent-Length: 40\r\n\r\n{\"method\""
        self.server._read_http(sock, client)
        self.assertEqual(b"", sock.data)

    def test_unknown_path_is_404(self):
        sock = FakeSocket()
        client = _Client(remote=False)
        client.buffer = b"GET /nope HTTP/1.1\r\n\r\n"
        self.server._read_http(sock, client)
        self.assertEqual(404, http_json(sock.data)[0])


if __name__ == "__main__":
    unittest.main()
