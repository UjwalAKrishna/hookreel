"""The recording reverse proxy."""

from __future__ import annotations

import json
import os
import re
import socket
import socketserver
import sys
import threading
from collections.abc import Callable
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any

from hookreel.forward import (
    DEFAULT_TIMEOUT_SECONDS,
    Outcome,
    Request,
    Target,
    end_to_end_headers,
    forward,
)
from hookreel.render import delivery_line, printable
from hookreel.store import Headers, Store, StoreError, utc_now

MAX_BODY_BYTES = 10 * 1024 * 1024

_CLIENT_TIMEOUT_SECONDS = 30.0
_MAX_LINE_BYTES = 8192
_MAX_TRAILER_LINES = 100
_CHUNK_SIZE = re.compile(rb"([0-9A-Fa-f]{1,16})[ \t]*(?:;.*)?\r?\n", re.DOTALL)
# After refusing a large body, keep reading this much of it so the client sees the response.
_DRAIN_BYTES = 64 * 1024 * 1024
_DRAIN_TIMEOUT_SECONDS = 1.0


class RecordingProxy(ThreadingHTTPServer):
    """Forwards every request to ``target`` and records it in the database."""

    daemon_threads = True
    request_queue_size = 128
    # On Windows, SO_REUSEADDR would let two proxies share one port without an error.
    allow_reuse_address = os.name != "nt"

    def __init__(
        self,
        address: tuple[str, int],
        target: Target,
        db_path: Path,
        log: Callable[[str], None],
        *,
        timeout: float = DEFAULT_TIMEOUT_SECONDS,
        max_body_bytes: int = MAX_BODY_BYTES,
    ) -> None:
        self.target = target
        self.db_path = db_path
        self.upstream_timeout = timeout
        self.max_body_bytes = max_body_bytes
        self._log = log
        self._log_lock = threading.Lock()
        # Create the schema before the first request and fail early if the database is unusable.
        Store(db_path).close()
        if ":" in address[0]:
            self.address_family = socket.AF_INET6
        super().__init__(address, _ProxyHandler)

    def server_bind(self) -> None:
        # HTTPServer.server_bind looks up the host name in DNS, which can block for seconds.
        socketserver.TCPServer.server_bind(self)
        self.server_name, self.server_port = self.socket.getsockname()[:2]

    def handle_error(self, request: Any, client_address: Any) -> None:
        error = sys.exc_info()[1]
        if isinstance(error, ConnectionError):
            self.log(f"client {client_address[0]} disconnected early")
        else:
            self.log(f"request failed: {type(error).__name__}: {error}")

    def log(self, line: str) -> None:
        with self._log_lock:
            self._log(printable(line))


class _RejectedError(Exception):
    """The request cannot be forwarded. Carries the response for the client."""

    def __init__(self, status: int, message: str) -> None:
        super().__init__(message)
        self.status = status
        self.message = message


class _ProxyHandler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    # The base class assumes HTTP/0.9 until it has parsed the request line, and would then
    # reject a malformed one without sending a status line.
    default_request_version = "HTTP/1.0"
    timeout = _CLIENT_TIMEOUT_SECONDS
    server: RecordingProxy

    def __getattr__(self, name: str) -> Callable[[], None]:
        # The base class dispatches to do_<METHOD>; every method is handled the same way.
        if name.startswith("do_"):
            return self._proxy
        raise AttributeError(name)

    def handle_expect_100(self) -> bool:
        try:
            self._declared_length()
        except _RejectedError as rejection:
            self._reject(rejection)
            return False
        return super().handle_expect_100()

    def log_message(self, format: str, *args: Any) -> None:
        self.server.log(f"client {self.client_address[0]}: {format % args}")

    def log_request(self, code: int | str = "-", size: int | str = "-") -> None:
        """Do nothing: each delivery and each rejection is logged where it is handled."""

    def log_error(self, format: str, *args: Any) -> None:
        # The base class also reports idle keep-alive connections here; those are not errors.
        if not any(isinstance(arg, TimeoutError) for arg in args):
            self.log_message(format, *args)

    def _proxy(self) -> None:
        received_at = utc_now()
        try:
            if not self.path.startswith("/"):
                raise _RejectedError(400, "the request path must start with /")
            body = self._read_body()
        except _RejectedError as rejection:
            self._reject(rejection)
            return
        except TimeoutError:
            self._reject(_RejectedError(408, "timed out while reading the request body"))
            return
        request = Request(self.command, self.path, tuple(self.headers.items()), body)
        outcome = forward(
            self.server.target,
            request,
            client=self.client_address[0],
            timeout=self.server.upstream_timeout,
        )
        delivery_id = self._record(request, outcome, received_at)
        response = outcome.response
        if response is None:
            self._send_json(502, {"error": outcome.error, "delivery": delivery_id})
        else:
            self._send(response.status, response.reason, response.headers, response.body)

    def _record(self, request: Request, outcome: Outcome, received_at: str) -> int | None:
        """Store and log the delivery. A database failure must not lose the response."""
        delivery = outcome.to_delivery(self.server.target, request, received_at)
        delivery_id: int | None = None
        try:
            with Store(self.server.db_path) as store:
                delivery_id = store.add(delivery)
        except StoreError as error:
            self.server.log(f"could not record the delivery: {error}")
        self.server.log(
            delivery_line(
                delivery_id,
                delivery.method,
                delivery.path,
                delivery.response_status,
                delivery.duration_ms,
                delivery.error,
            )
        )
        return delivery_id

    def _declared_length(self) -> int | None:
        """Return the announced body size, or ``None`` for a chunked body."""
        encodings = self.headers.get_all("Transfer-Encoding")
        if encodings:
            if ",".join(encodings).strip().lower() != "chunked":
                raise _RejectedError(501, "unsupported transfer encoding")
            return None
        lengths = {value.strip() for value in self.headers.get_all("Content-Length", [])}
        if not lengths:
            return 0
        text = lengths.pop()
        if lengths or not (text.isascii() and text.isdigit()):
            raise _RejectedError(400, "invalid Content-Length header")
        # Nineteen digits are far over any limit; int() refuses very long strings.
        length = int(text[:19])
        self._check_size(length)
        return length

    def _check_size(self, size: int) -> None:
        limit = self.server.max_body_bytes
        if size > limit:
            raise _RejectedError(413, f"request body is larger than {limit} bytes")

    def _read_body(self) -> bytes:
        length = self._declared_length()
        return self._read_chunked() if length is None else self._read_exactly(length)

    def _read_exactly(self, length: int) -> bytes:
        data = self.rfile.read(length)
        if len(data) < length:
            raise ConnectionAbortedError("client disconnected")
        return data

    def _read_line(self) -> bytes:
        line = self.rfile.readline(_MAX_LINE_BYTES)
        if not line:
            raise ConnectionAbortedError("client disconnected")
        return line

    def _read_chunked(self) -> bytes:
        body = bytearray()
        while True:
            match = _CHUNK_SIZE.fullmatch(self._read_line())
            if match is None:
                raise _RejectedError(400, "malformed chunked body")
            size = int(match[1], 16)
            if size == 0:
                break
            self._check_size(len(body) + size)
            body += self._read_exactly(size)
            if self._read_line() not in (b"\r\n", b"\n"):
                raise _RejectedError(400, "malformed chunked body")
        for _ in range(_MAX_TRAILER_LINES):
            if self._read_line() in (b"\r\n", b"\n"):
                return bytes(body)
        raise _RejectedError(400, "too many trailer lines")

    def _reject(self, rejection: _RejectedError) -> None:
        """Refuse a request without recording it. The connection cannot be reused afterwards."""
        self.server.log(
            f"{self.command} {self.path} rejected: {rejection.status} {rejection.message}"
        )
        self._send_json(rejection.status, {"error": rejection.message}, close=True)
        # Closing with unread data resets the connection and can discard the response.
        self.connection.settimeout(_DRAIN_TIMEOUT_SECONDS)
        remaining = _DRAIN_BYTES
        try:
            while remaining > 0 and (data := self.connection.recv(65536)):
                remaining -= len(data)
        except OSError:
            return

    def _send_json(self, status: int, payload: dict[str, object], *, close: bool = False) -> None:
        if close:
            self.close_connection = True
        body = json.dumps(payload).encode() + b"\n"
        self._send(status, None, (("Content-Type", "application/json"),), body)

    def _send(self, status: int, reason: str | None, headers: Headers, body: bytes) -> None:
        """Write a response, replacing only the headers that describe this connection."""
        bodyless = self.command == "HEAD" or status in (204, 304)
        self.send_response_only(status, reason)
        for name, value in end_to_end_headers(headers, () if bodyless else ("content-length",)):
            self.send_header(name, value)
        if not bodyless:
            self.send_header("Content-Length", str(len(body)))
        if self.close_connection:
            self.send_header("Connection", "close")
        self.end_headers()
        if not bodyless:
            self.wfile.write(body)
