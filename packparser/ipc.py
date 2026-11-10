"""Live access to the running desktop app for agents and scripts.

The app runs one small TCP server.  Two protocols share the port:

**JSON lines** (one object per line, both directions)::

    -> {"id": 1, "method": "state", "params": {}, "token": "..."}
    <- {"id": 1, "ok": true, "result": {...}}

**HTTP/1.1** (for any language, browser tool or ``curl``)::

    GET  /help                      method catalogue
    GET  /state                     live state
    POST /call   {"method": "...", "params": {...}}
    header  Authorization: Bearer <token>

Access
------
* **This PC** (loopback): always allowed, no token needed.  The port and token
  are advertised in ``%LOCALAPPDATA%\\pack-parser\\ipc.json``.
* **Other computers**: only when network access is switched on (Tools ->
  Agent access, or ``PACK_PARSER_IPC_HOST=0.0.0.0``).  Every remote request
  must carry the access token (``"token"`` field, ``auth`` method or the
  ``Authorization: Bearer`` header); anything else is rejected with 401.

Methods run in the GUI thread, so a request sees a consistent snapshot.

Client::

    py -3.12 -m packparser.ipc state
    py -3.12 -m packparser.ipc frame.get '{"frame": 120}'
    py -3.12 -m packparser.ipc --host 192.168.1.20 --token XYZ help
"""

from __future__ import annotations

import argparse
import hmac
import json
import os
import secrets
import socket
import sys
from pathlib import Path
from typing import Callable

from PySide6.QtCore import QObject, Signal
from PySide6.QtNetwork import QHostAddress, QTcpServer, QTcpSocket

from .paths import ipc_discovery_path

PROTOCOL = 2
DEFAULT_HOST = "127.0.0.1"
NETWORK_HOST = "0.0.0.0"
DEFAULT_PORT = 5160
MAX_LINE = 8 * 1024 * 1024
HTTP_METHODS = (b"GET ", b"POST ", b"OPTIONS ", b"HEAD ")


def new_token() -> str:
    return secrets.token_urlsafe(18)


def local_addresses() -> list[str]:
    """IPv4 addresses other computers can use to reach this PC."""
    found: list[str] = []
    try:
        for info in socket.getaddrinfo(socket.gethostname(), None, socket.AF_INET):
            address = info[4][0]
            if not address.startswith("127.") and address not in found:
                found.append(address)
    except OSError:
        pass
    try:
        probe = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        probe.connect(("10.255.255.255", 1))
        address = probe.getsockname()[0]
        probe.close()
        if not address.startswith("127.") and address not in found:
            found.insert(0, address)
    except OSError:
        pass
    return found


def discovery_info(host: str, port: int, token: str = "", network: bool = False) -> dict:
    """The document written next to the app's cache for client discovery."""
    return {
        "app": "pack-parser",
        "protocol": PROTOCOL,
        "host": "127.0.0.1" if host in ("0.0.0.0", "") else host,
        "bind": host,
        "port": int(port),
        "token": token,
        "network": bool(network),
        "addresses": local_addresses() if network else [],
        "http": f"http://127.0.0.1:{int(port)}/help",
        "pid": os.getpid(),
        "started": __import__("datetime").datetime.now().isoformat(timespec="seconds"),
    }


def _write_discovery(document: dict) -> Path:
    path = ipc_discovery_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(document, indent=2), encoding="utf-8")
    return path


def _remove_own_discovery() -> None:
    path = ipc_discovery_path()
    try:
        document = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return
    if int(document.get("pid", -1)) == os.getpid():
        try:
            path.unlink()
        except OSError:
            pass


class _Client:
    __slots__ = ("buffer", "authed", "remote")

    def __init__(self, remote: bool):
        self.buffer = b""
        self.remote = remote
        self.authed = not remote


class IpcServer(QObject):
    """JSON-lines + HTTP server that forwards requests to an app handler."""

    clientsChanged = Signal(int)
    requestHandled = Signal(str, bool)

    def __init__(self, handler: Callable[[str, dict], object], parent=None,
                 token: str | None = None, network: bool | None = None):
        super().__init__(parent)
        self._handler = handler
        self._server = QTcpServer(self)
        self._server.newConnection.connect(self._accept)
        self._clients: dict[QTcpSocket, _Client] = {}
        self.token = token or new_token()
        env_host = os.environ.get("PACK_PARSER_IPC_HOST", "").strip()
        if network is None:
            network = env_host not in ("", "127.0.0.1", "localhost")
        self.network = bool(network)
        self.host = DEFAULT_HOST
        self.port = 0
        self.last_error = ""
        self.rejected = 0

    # -- lifecycle ----------------------------------------------------------

    def start(self, port: int | None = None) -> int:
        host = NETWORK_HOST if self.network else DEFAULT_HOST
        if port is None:
            try:
                port = int(os.environ.get("PACK_PARSER_IPC_PORT", DEFAULT_PORT))
            except (TypeError, ValueError):
                port = DEFAULT_PORT
        address = QHostAddress(host)
        if not self._server.listen(address, port):
            # A second instance (or a busy port) still gets a usable channel.
            if not self._server.listen(address, 0):
                self.last_error = self._server.errorString()
                return 0
        self.host = host
        self.port = int(self._server.serverPort())
        self._advertise()
        return self.port

    def _advertise(self) -> None:
        try:
            _write_discovery(discovery_info(self.host, self.port, self.token, self.network))
        except OSError:
            pass

    def set_network(self, enabled: bool) -> int:
        """Switch between this-PC-only and network access (keeps the port)."""
        enabled = bool(enabled)
        if enabled == self.network and self.listening:
            return self.port
        port = self.port or DEFAULT_PORT
        self._close_clients()
        self._server.close()
        self.network = enabled
        return self.start(port)

    def set_token(self, token: str | None = None) -> str:
        """Replace the access token; remote clients must authenticate again."""
        self.token = token or new_token()
        for client in self._clients.values():
            if client.remote:
                client.authed = False
        self._advertise()
        return self.token

    def _close_clients(self) -> None:
        for sock in list(self._clients):
            try:
                sock.disconnectFromHost()
                sock.abort()
            except RuntimeError:
                pass
        self._clients.clear()

    def stop(self) -> None:
        self._close_clients()
        try:
            self._server.close()
        except RuntimeError:
            pass
        _remove_own_discovery()
        self.clientsChanged.emit(0)

    def client_count(self) -> int:
        return len(self._clients)

    @property
    def listening(self) -> bool:
        try:
            return bool(self._server.isListening())
        except RuntimeError:
            return False

    def describe(self) -> dict:
        return {
            "listening": self.listening,
            "port": self.port,
            "network": self.network,
            "addresses": local_addresses() if self.network else ["127.0.0.1"],
            "token": self.token,
            "clients": self.client_count(),
            "rejected": self.rejected,
        }

    # -- connections --------------------------------------------------------

    def _accept(self) -> None:
        while self._server.hasPendingConnections():
            sock = self._server.nextPendingConnection()
            if sock is None:
                break
            remote = not sock.peerAddress().isLoopback()
            if remote and not self.network:
                sock.abort()
                continue
            self._clients[sock] = _Client(remote)
            sock.readyRead.connect(lambda s=sock: self._read(s))
            sock.disconnected.connect(lambda s=sock: self._drop(s))
            self.clientsChanged.emit(len(self._clients))

    def _drop(self, sock: QTcpSocket) -> None:
        if self._clients.pop(sock, None) is not None:
            self.clientsChanged.emit(len(self._clients))
        try:
            sock.deleteLater()
        except RuntimeError:
            pass

    def _token_ok(self, value) -> bool:
        return bool(value) and hmac.compare_digest(str(value), self.token)

    def _read(self, sock: QTcpSocket) -> None:
        try:
            incoming = bytes(sock.readAll())
        except RuntimeError:
            return
        client = self._clients.get(sock)
        if client is None:
            return
        buffer = client.buffer + incoming
        if buffer.startswith(HTTP_METHODS):
            client.buffer = buffer
            self._read_http(sock, client)
            return
        while b"\n" in buffer:
            line, buffer = buffer.split(b"\n", 1)
            if line.strip():
                self._dispatch(sock, client, line)
        if len(buffer) > MAX_LINE:
            buffer = b""
            self._send(sock, {
                "id": None, "ok": False,
                "error": "request too large; use one JSON object per line",
            })
        client.buffer = buffer

    # -- JSON lines ---------------------------------------------------------

    def _call(self, client: _Client, method: str, params: dict, token=None):
        """Authorise, then run one method.  Returns (ok, result_or_error)."""
        if method == "auth":
            if self._token_ok(params.get("token") or token):
                client.authed = True
                return True, {"authenticated": True}
            self.rejected += 1
            return False, "PermissionError: wrong access token"
        if not client.authed and not self._token_ok(token):
            self.rejected += 1
            return False, (
                "PermissionError: this connection needs the access token "
                "(Tools -> Agent access in the app)"
            )
        if method == "access.info":
            info = self.describe()
            info.pop("token", None)
            return True, info
        try:
            return True, self._handler(method, params)
        except Exception as exc:  # noqa: BLE001 - a bad request must not kill the server
            return False, f"{type(exc).__name__}: {exc}"

    def _dispatch(self, sock: QTcpSocket, client: _Client, line: bytes) -> None:
        request_id = None
        method = ""
        try:
            message = json.loads(line.decode("utf-8"))
            if not isinstance(message, dict):
                raise ValueError("request must be a JSON object")
            request_id = message.get("id")
            method = str(message.get("method") or "")
            if not method:
                raise ValueError("missing 'method'")
            params = message.get("params") or {}
            if not isinstance(params, dict):
                params = {"value": params}
            ok, value = self._call(client, method, params, message.get("token"))
        except Exception as exc:  # noqa: BLE001
            ok, value = False, f"{type(exc).__name__}: {exc}"
        response = {"id": request_id, "ok": ok}
        response["result" if ok else "error"] = value
        self._send(sock, response)
        self.requestHandled.emit(method, ok)

    @staticmethod
    def _send(sock: QTcpSocket, payload: dict) -> None:
        try:
            sock.write(
                json.dumps(payload, ensure_ascii=False, default=str).encode("utf-8")
                + b"\n"
            )
            sock.flush()
        except RuntimeError:
            pass

    # -- HTTP ---------------------------------------------------------------

    def _read_http(self, sock: QTcpSocket, client: _Client) -> None:
        buffer = client.buffer
        if b"\r\n\r\n" not in buffer:
            if len(buffer) > 64 * 1024:
                self._http_reply(sock, 431, {"ok": False, "error": "headers too large"})
            return
        head, body = buffer.split(b"\r\n\r\n", 1)
        lines = head.decode("latin-1").split("\r\n")
        try:
            verb, target, _version = lines[0].split(" ", 2)
        except ValueError:
            self._http_reply(sock, 400, {"ok": False, "error": "bad request line"})
            return
        headers = {}
        for line in lines[1:]:
            if ":" in line:
                key, value = line.split(":", 1)
                headers[key.strip().lower()] = value.strip()
        length = int(headers.get("content-length") or 0)
        if length > MAX_LINE:
            self._http_reply(sock, 413, {"ok": False, "error": "body too large"})
            return
        if len(body) < length:
            return  # wait for the rest of the body
        body = body[:length]
        client.buffer = b""
        if verb == "OPTIONS":
            self._http_reply(sock, 204, None)
            return
        auth = headers.get("authorization", "")
        token = auth[7:].strip() if auth.lower().startswith("bearer ") else None
        path = target.split("?", 1)[0].rstrip("/") or "/"
        params: dict = {}
        if path == "/call" and verb == "POST":
            try:
                message = json.loads(body.decode("utf-8") or "{}")
                method = str(message.get("method") or "")
                params = message.get("params") or {}
                token = token or message.get("token")
            except (ValueError, AttributeError):
                self._http_reply(sock, 400, {"ok": False, "error": "body must be JSON"})
                return
        elif verb in ("GET", "HEAD") and path in ("/", "/help"):
            method = "help"
        elif verb in ("GET", "HEAD") and path == "/state":
            method = "state"
        elif verb in ("GET", "HEAD") and path.startswith("/call/"):
            method = path[len("/call/"):]
        else:
            self._http_reply(sock, 404, {
                "ok": False,
                "error": "use GET /help, GET /state or POST /call {method, params}",
            })
            return
        if not method:
            self._http_reply(sock, 400, {"ok": False, "error": "missing 'method'"})
            return
        ok, value = self._call(client, method, params if isinstance(params, dict) else {}, token)
        status = 200 if ok else (401 if str(value).startswith("PermissionError") else 400)
        payload = {"ok": ok, ("result" if ok else "error"): value}
        self._http_reply(sock, status, payload)
        self.requestHandled.emit(method, ok)
        # One request per connection keeps HTTP clients simple and stateless.
        if client.remote:
            client.authed = False

    @staticmethod
    def _http_reply(sock: QTcpSocket, status: int, payload) -> None:
        reasons = {200: "OK", 204: "No Content", 400: "Bad Request", 401: "Unauthorized",
                   404: "Not Found", 413: "Payload Too Large", 431: "Request Header Fields Too Large"}
        body = b"" if payload is None else json.dumps(
            payload, ensure_ascii=False, default=str
        ).encode("utf-8")
        head = (
            f"HTTP/1.1 {status} {reasons.get(status, 'OK')}\r\n"
            "Content-Type: application/json; charset=utf-8\r\n"
            f"Content-Length: {len(body)}\r\n"
            "Access-Control-Allow-Origin: *\r\n"
            "Access-Control-Allow-Headers: Authorization, Content-Type\r\n"
            "Access-Control-Allow-Methods: GET, POST, OPTIONS\r\n"
            "Connection: close\r\n\r\n"
        ).encode("latin-1")
        try:
            sock.write(head + body)
            sock.flush()
            sock.disconnectFromHost()
        except RuntimeError:
            pass


# -- client -----------------------------------------------------------------


def read_discovery() -> dict:
    path = ipc_discovery_path()
    try:
        document = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise ConnectionError(
            f"no running pack-parser IPC server ({path}): {exc}"
        ) from exc
    if not isinstance(document, dict) or not document.get("port"):
        raise ConnectionError(f"invalid IPC discovery file: {path}")
    return document


def request(
    method: str,
    params: dict | None = None,
    *,
    host: str | None = None,
    port: int | None = None,
    token: str | None = None,
    timeout: float = 15.0,
) -> object:
    """Send one request to the running app and return its result.

    Without ``host``/``port`` the local discovery file is used (including its
    token).  ``PACK_PARSER_IPC_HOST`` / ``_PORT`` / ``_TOKEN`` target a remote
    app the same way.
    """
    host = host or os.environ.get("PACK_PARSER_IPC_CLIENT_HOST") or None
    token = token or os.environ.get("PACK_PARSER_IPC_TOKEN") or None
    if host is None or port is None:
        try:
            info = read_discovery()
        except ConnectionError:
            if host is None:
                raise
            info = {}
        host = host or str(info.get("host") or DEFAULT_HOST)
        port = port or int(info.get("port") or DEFAULT_PORT)
        token = token or info.get("token") or None
    message = {"id": 1, "method": str(method), "params": params or {}}
    if token:
        message["token"] = token
    payload = json.dumps(message, ensure_ascii=False).encode("utf-8") + b"\n"
    with socket.create_connection((host, int(port)), timeout=timeout) as connection:
        connection.sendall(payload)
        chunks = bytearray()
        while not chunks.endswith(b"\n"):
            chunk = connection.recv(65536)
            if not chunk:
                break
            chunks.extend(chunk)
    if not chunks:
        raise ConnectionError("the app closed the connection without a reply")
    reply = json.loads(bytes(chunks).decode("utf-8"))
    if not reply.get("ok"):
        raise RuntimeError(str(reply.get("error") or "IPC request failed"))
    return reply.get("result")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="python -m packparser.ipc",
        description="Read and drive the running Pack Parser app.",
    )
    parser.add_argument("method", nargs="?", default="state",
                        help="method, for example state, help or frame.get")
    parser.add_argument("params", nargs="?", default="{}",
                        help="JSON object with method parameters")
    parser.add_argument("--host", default=None, help="remote app address")
    parser.add_argument("--port", type=int, default=None)
    parser.add_argument("--token", default=None, help="access token for remote apps")
    parser.add_argument("--discovery", action="store_true",
                        help="print the discovery document instead of calling")
    args = parser.parse_args(argv)
    try:
        if args.discovery:
            print(json.dumps(read_discovery(), indent=2))
            return 0
        params = json.loads(args.params)
        result = request(
            args.method, params, host=args.host, port=args.port, token=args.token
        )
    except (ConnectionError, RuntimeError, ValueError, OSError) as exc:
        print(f"ipc error: {exc}", file=sys.stderr)
        return 2
    print(json.dumps(result, indent=2, ensure_ascii=False, default=str))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
