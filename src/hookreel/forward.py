"""HTTP forwarding shared by the recording proxy and replay."""

from __future__ import annotations

import errno
import http.client
import os
import selectors
import socket
import ssl
import string
import time
from collections.abc import Collection
from contextlib import suppress
from dataclasses import dataclass, replace
from urllib.parse import quote, urlsplit

from hookreel.store import Delivery, Headers, NewDelivery, Store, utc_now

DEFAULT_TIMEOUT_SECONDS = 30.0
LOCAL_CLIENT = "127.0.0.1"

HOP_BY_HOP_HEADERS = frozenset(
    {
        "connection",
        "keep-alive",
        "proxy-authenticate",
        "proxy-authorization",
        "proxy-connection",
        "te",
        "trailer",
        "transfer-encoding",
        "upgrade",
    }
)
# Rebuilt for the target, or already answered by the proxy (Expect: 100-continue).
_REPLACED_REQUEST_HEADERS = frozenset(
    {"host", "content-length", "expect", "x-forwarded-for", "x-forwarded-host"}
)
_CONNECT_STARTED = frozenset({0, errno.EINPROGRESS, errno.EWOULDBLOCK, errno.EAGAIN})
_METHODS_WITH_BODY = frozenset({"POST", "PUT", "PATCH"})


@dataclass(frozen=True)
class Target:
    """The base URL that requests are forwarded to."""

    url: str
    scheme: str
    host: str
    port: int
    base_path: str

    @classmethod
    def parse(cls, url: str) -> Target:
        """Validate a base URL. Raises ``ValueError`` with a message meant for the user."""
        try:
            parts = urlsplit(url)
            port = parts.port
        except ValueError as error:
            raise ValueError(f"invalid URL {url!r}: {error}") from error
        if parts.scheme not in ("http", "https"):
            raise ValueError(f"invalid URL {url!r}: it must start with http:// or https://")
        if not parts.hostname:
            raise ValueError(f"invalid URL {url!r}: the host is missing")
        if parts.username is not None or parts.password is not None:
            raise ValueError("invalid URL: credentials in the URL are not supported")
        if parts.query or parts.fragment:
            raise ValueError(f"invalid URL {url!r}: remove the query string or fragment")
        if port is None:
            port = 443 if parts.scheme == "https" else 80
        return cls(
            url=url.rstrip("/"),
            scheme=parts.scheme,
            host=parts.hostname,
            port=port,
            base_path=parts.path.rstrip("/"),
        )

    @property
    def host_header(self) -> str:
        host = f"[{self.host}]" if ":" in self.host else self.host
        default_port = 443 if self.scheme == "https" else 80
        return host if self.port == default_port else f"{host}:{self.port}"


@dataclass(frozen=True)
class Request:
    """A request as it was received, before any header filtering."""

    method: str
    path: str
    headers: Headers
    body: bytes


@dataclass(frozen=True)
class Response:
    status: int
    reason: str
    headers: Headers
    body: bytes


@dataclass(frozen=True)
class Outcome:
    """The result of forwarding a request. Exactly one of ``response`` and ``error`` is set."""

    response: Response | None
    error: str | None
    duration_ms: int

    def to_delivery(
        self, target: Target, request: Request, received_at: str, replay_of: int | None = None
    ) -> NewDelivery:
        response = self.response
        return NewDelivery(
            received_at=received_at,
            method=request.method,
            path=request.path,
            request_headers=request.headers,
            request_body=request.body,
            target_url=target.url,
            response_status=None if response is None else response.status,
            response_headers=None if response is None else response.headers,
            response_body=None if response is None else response.body,
            duration_ms=self.duration_ms,
            error=self.error,
            replay_of=replay_of,
        )


def forward(
    target: Target,
    request: Request,
    *,
    client: str = LOCAL_CLIENT,
    timeout: float = DEFAULT_TIMEOUT_SECONDS,
) -> Outcome:
    """Send a request to the target. Network failures are returned, not raised."""
    started = time.perf_counter()
    response: Response | None = None
    error: str | None = None
    try:
        response = _send(target, request, client, timeout)
    except ConnectionRefusedError:
        error = "connection refused"
    except TimeoutError:
        error = f"timed out after {timeout:g} s"
    except (OSError, http.client.HTTPException, ValueError) as failure:
        error = f"{type(failure).__name__}: {failure}"
    return Outcome(response, error, round((time.perf_counter() - started) * 1000))


def replay(
    store: Store,
    delivery: Delivery,
    target: Target,
    *,
    timeout: float = DEFAULT_TIMEOUT_SECONDS,
) -> Delivery:
    """Send a recorded request again and record the result as a new delivery."""
    request = Request(
        delivery.method, delivery.path, delivery.request_headers, delivery.request_body
    )
    received_at = utc_now()
    outcome = forward(target, request, timeout=timeout)
    record = outcome.to_delivery(target, request, received_at, replay_of=delivery.id)
    new_id = store.add(record)
    return replace(delivery, **{**vars(record), "id": new_id})


def end_to_end_headers(headers: Headers, exclude: Collection[str] = ()) -> Headers:
    """Drop hop-by-hop headers, including those named by ``Connection``, and ``exclude``."""
    dropped = HOP_BY_HOP_HEADERS.union(exclude)
    for name, value in headers:
        if name.lower() == "connection":
            dropped = dropped.union(token.strip().lower() for token in value.split(","))
    return tuple((name, value) for name, value in headers if name.lower() not in dropped)


def request_headers_for(target: Target, request: Request, client: str) -> Headers:
    """Build the headers sent to the target from the headers that were received."""
    received: dict[str, list[str]] = {}
    for name, value in request.headers:
        received.setdefault(name.lower(), []).append(value)

    headers = [("Host", target.host_header)]
    headers += end_to_end_headers(request.headers, _REPLACED_REQUEST_HEADERS)
    if request.body or "content-length" in received or request.method in _METHODS_WITH_BODY:
        headers.append(("Content-Length", str(len(request.body))))
    headers.append(("X-Forwarded-For", ", ".join([*received.get("x-forwarded-for", []), client])))
    # A tunnel in front of the proxy already sets the public host name, so keep it.
    public_host = received.get("x-forwarded-host") or received.get("host")
    if public_host:
        headers.append(("X-Forwarded-Host", public_host[0]))
    headers.append(("Connection", "close"))
    return tuple(headers)


def _send(target: Target, request: Request, client: str, timeout: float) -> Response:
    connection = http.client.HTTPConnection(target.host, target.port, timeout=timeout)
    try:
        connection.sock = _connect(target, timeout)
        connection.putrequest(
            request.method,
            _request_target(target, request.path),
            skip_host=True,
            skip_accept_encoding=True,
        )
        for name, value in request_headers_for(target, request, client):
            connection.putheader(name, value)
        # A target may answer and close before it has read the whole body; use that answer.
        with suppress(BrokenPipeError, ConnectionResetError, ConnectionAbortedError):
            connection.endheaders(request.body or None)
        with connection.getresponse() as response:
            return Response(
                response.status, response.reason, tuple(response.getheaders()), response.read()
            )
    finally:
        connection.close()


def _request_target(target: Target, path: str) -> str:
    """Join the paths. Raw non-ASCII bytes, which http.client refuses, are percent-encoded."""
    return target.base_path + quote(path.encode("latin-1"), safe=string.punctuation)


def _connect(target: Target, timeout: float) -> socket.socket:
    if target.host == "localhost":
        sock = _connect_localhost(target.port, timeout)
    else:
        sock = socket.create_connection((target.host, target.port), timeout)
    sock.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
    if target.scheme == "http":
        return sock
    try:
        return ssl.create_default_context().wrap_socket(sock, server_hostname=target.host)
    except BaseException:
        sock.close()
        raise


def _connect_localhost(port: int, timeout: float) -> socket.socket:
    """Try the IPv6 and IPv4 loopback addresses at the same time.

    Windows takes about two seconds to refuse a connection, so trying ``::1`` first would add that
    delay to every request for an app that listens only on ``127.0.0.1``.
    """
    failure: OSError = ConnectionRefusedError("connection refused")
    deadline = time.monotonic() + timeout
    pending: list[socket.socket] = []
    try:
        with selectors.DefaultSelector() as selector:
            for family, kind, protocol, _, address in socket.getaddrinfo(
                "localhost", port, type=socket.SOCK_STREAM
            ):
                try:
                    sock = socket.socket(family, kind, protocol)
                except OSError as error:
                    failure = error
                    continue
                sock.setblocking(False)
                code = sock.connect_ex(address)
                if code not in _CONNECT_STARTED:
                    sock.close()
                    failure = OSError(code, os.strerror(code))
                    continue
                pending.append(sock)
                selector.register(sock, selectors.EVENT_WRITE)
            while pending:
                ready = selector.select(max(0.0, deadline - time.monotonic()))
                if not ready:
                    raise TimeoutError("timed out")
                for key, _ in ready:
                    sock = next(item for item in pending if item is key.fileobj)
                    selector.unregister(sock)
                    pending.remove(sock)
                    code = sock.getsockopt(socket.SOL_SOCKET, socket.SO_ERROR)
                    if code == 0:
                        sock.settimeout(timeout)
                        return sock
                    sock.close()
                    failure = OSError(code, os.strerror(code))
        raise failure
    finally:
        for sock in pending:
            sock.close()
