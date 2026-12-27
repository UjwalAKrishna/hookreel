from __future__ import annotations

import http.client
import json
import socket
import time
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor

import pytest
from conftest import Proxy, Upstream

StartProxy = Callable[..., Proxy]


def send(
    proxy: Proxy,
    method: str = "POST",
    path: str = "/hook",
    body: object = b"{}",
    headers: dict[str, str] | None = None,
) -> tuple[http.client.HTTPResponse, bytes]:
    connection = http.client.HTTPConnection("127.0.0.1", proxy.port, timeout=10)
    try:
        connection.request(method, path, body, headers or {})  # type: ignore[arg-type]
        response = connection.getresponse()
        return response, response.read()
    finally:
        connection.close()


def send_raw(proxy: Proxy, data: bytes) -> bytes:
    with socket.create_connection(("127.0.0.1", proxy.port), timeout=10) as sock:
        sock.sendall(data)
        received = b""
        while chunk := sock.recv(65536):
            received += chunk
        return received


def wait_for_log(proxy: Proxy, text: str) -> None:
    deadline = time.monotonic() + 5
    while not any(text in line for line in proxy.log):
        assert time.monotonic() < deadline, proxy.log
        time.sleep(0.01)


def test_request_is_forwarded_and_recorded(upstream: Upstream, start_proxy: StartProxy) -> None:
    proxy = start_proxy(upstream.url)
    body = bytes(range(256))
    raw = (
        b"POST /hooks/pay?mode=test HTTP/1.1\r\nHost: public.test\r\nX-Signature: t=1,v1=ab\r\n"
        b"X-Dup: one\r\nX-Dup: two\r\nConnection: close\r\nContent-Length: 256\r\n\r\n" + body
    )
    assert send_raw(proxy, raw).startswith(b"HTTP/1.1 200 ")

    received = upstream.received[0]
    assert (received.method, received.path, received.body) == ("POST", "/hooks/pay?mode=test", body)
    assert received.header("X-Signature") == ["t=1,v1=ab"]
    assert received.header("X-Dup") == ["one", "two"]
    assert received.header("Host") == [upstream.url.removeprefix("http://")]
    assert received.header("X-Forwarded-For") == ["127.0.0.1"]
    assert received.header("X-Forwarded-Host") == ["public.test"]

    [delivery] = proxy.deliveries()
    assert delivery.request_body == body
    assert delivery.request_headers == (
        ("Host", "public.test"),
        ("X-Signature", "t=1,v1=ab"),
        ("X-Dup", "one"),
        ("X-Dup", "two"),
        ("Connection", "close"),
        ("Content-Length", "256"),
    )
    assert (delivery.response_status, delivery.response_body) == (200, b"ok")
    assert proxy.log == [f"#1 POST /hooks/pay?mode=test -> 200 ({delivery.duration_ms} ms)"]


@pytest.mark.parametrize("chunked", [False, True])
def test_response_is_returned_unchanged(
    upstream: Upstream, start_proxy: StartProxy, chunked: bool
) -> None:
    upstream.status = 422
    upstream.headers = [("X-App", "1"), ("Set-Cookie", "a=1"), ("Set-Cookie", "b=2")]
    upstream.body = b"\x00\xfe binary"
    upstream.chunked = chunked
    response, body = send(start_proxy(upstream.url))
    assert (response.status, response.reason, body) == (422, "Custom Reason", upstream.body)
    assert response.getheaders() == [*upstream.headers, ("Content-Length", str(len(body)))]


@pytest.mark.parametrize("method", ["GET", "DELETE", "PROPFIND", "HEAD"])
def test_any_method_is_forwarded(upstream: Upstream, start_proxy: StartProxy, method: str) -> None:
    response, body = send(start_proxy(upstream.url), method, body=None)
    assert response.status == 200
    assert response.getheader("Content-Length") == "2"
    assert body == (b"" if method == "HEAD" else b"ok")
    assert upstream.received[0].method == method
    assert upstream.received[0].header("Content-Length") == []


def test_redirect_and_empty_responses(upstream: Upstream, start_proxy: StartProxy) -> None:
    proxy = start_proxy(upstream.url)
    upstream.status, upstream.headers = 302, [("Location", "/next")]
    response, _ = send(proxy)
    assert (response.status, response.getheader("Location")) == (302, "/next")
    upstream.status, upstream.headers = 204, []
    response, body = send(proxy)
    assert (response.status, response.getheaders(), body) == (204, [], b"")
    assert len(upstream.received) == 2


def test_connection_is_reused(upstream: Upstream, start_proxy: StartProxy) -> None:
    proxy = start_proxy(upstream.url)
    connection = http.client.HTTPConnection("127.0.0.1", proxy.port, timeout=10)
    for _ in range(2):
        connection.request("POST", "/hook", b"{}")
        assert connection.getresponse().read() == b"ok"
    connection.close()
    assert len(proxy.deliveries()) == 2


def test_upstream_down_is_recorded(start_proxy: StartProxy, closed_port: int) -> None:
    proxy = start_proxy(f"http://127.0.0.1:{closed_port}")
    response, body = send(proxy, body=b"payload")
    assert response.status == 502
    assert json.loads(body) == {"error": "connection refused", "delivery": 1}
    [delivery] = proxy.deliveries()
    assert (delivery.response_status, delivery.error) == (None, "connection refused")
    assert delivery.request_body == b"payload"
    assert "-> failed: connection refused" in proxy.log[0]


def test_upstream_timeout_is_recorded(upstream: Upstream, start_proxy: StartProxy) -> None:
    upstream.release.clear()
    proxy = start_proxy(upstream.url, timeout=0.2)
    response, _ = send(proxy)
    upstream.release.set()
    assert response.status == 502
    assert proxy.deliveries()[0].error == "timed out after 0.2 s"


@pytest.mark.parametrize("chunked", [False, True])
def test_body_over_the_limit(upstream: Upstream, start_proxy: StartProxy, chunked: bool) -> None:
    proxy = start_proxy(upstream.url, max_body_bytes=1000)
    size = 3_000_000
    body = iter([b"x" * size]) if chunked else b"x" * size
    response, _ = send(proxy, body=body)
    assert response.status == 413
    assert proxy.deliveries() == []
    assert upstream.received == []


def test_body_at_the_limit(upstream: Upstream, start_proxy: StartProxy) -> None:
    response, _ = send(start_proxy(upstream.url, max_body_bytes=1000), body=b"x" * 1000)
    assert response.status == 200


def test_expect_continue(upstream: Upstream, start_proxy: StartProxy) -> None:
    proxy = start_proxy(upstream.url, max_body_bytes=10)
    head = (
        b"POST / HTTP/1.1\r\nExpect: 100-continue\r\nConnection: close\r\n"
        b"Content-Length: %d\r\n\r\n"
    )
    accepted = send_raw(proxy, head % 2 + b"{}")
    assert accepted.startswith(b"HTTP/1.1 100 Continue\r\n\r\nHTTP/1.1 200 ")
    assert upstream.received[0].header("Expect") == []
    with socket.create_connection(("127.0.0.1", proxy.port), timeout=10) as sock:
        sock.sendall(head % 11)
        assert sock.recv(65536).startswith(b"HTTP/1.1 413 ")


def test_chunked_request_body(upstream: Upstream, start_proxy: StartProxy) -> None:
    proxy = start_proxy(upstream.url)
    raw = (
        b"POST /hook HTTP/1.1\r\nTransfer-Encoding: chunked\r\nConnection: close\r\n\r\n"
        b"3;ext=1\r\nabc\r\nA\r\n0123456789\r\n0\r\nX-Trailer: 1\r\n\r\n"
    )
    assert send_raw(proxy, raw).startswith(b"HTTP/1.1 200 ")
    assert upstream.received[0].body == b"abc0123456789"
    assert upstream.received[0].header("Content-Length") == ["13"]
    assert upstream.received[0].header("Transfer-Encoding") == []


@pytest.mark.parametrize(
    ("raw", "status"),
    [
        (b"POST / HTTP/1.1\r\nTransfer-Encoding: chunked\r\n\r\nzz\r\n", 400),
        (b"POST / HTTP/1.1\r\nTransfer-Encoding: chunked\r\n\r\n1\r\nabc\r\n", 400),
        (b"POST / HTTP/1.1\r\nTransfer-Encoding: gzip, chunked\r\n\r\n", 501),
        (b"POST / HTTP/1.1\r\nContent-Length: -1\r\n\r\n", 400),
        (b"POST / HTTP/1.1\r\nContent-Length: 1\r\nContent-Length: 2\r\n\r\nab", 400),
        (b"POST / HTTP/1.1\r\nContent-Length: " + b"9" * 5000 + b"\r\n\r\n", 413),
        (b"POST hook HTTP/1.1\r\n\r\n", 400),
        (b"NOT A VALID REQUEST LINE\r\n\r\n", 400),
    ],
)
def test_malformed_requests(
    upstream: Upstream, start_proxy: StartProxy, raw: bytes, status: int
) -> None:
    proxy = start_proxy(upstream.url)
    with socket.create_connection(("127.0.0.1", proxy.port), timeout=10) as sock:
        sock.sendall(raw)
        reply = sock.recv(65536)
    assert reply.startswith(f"HTTP/1.1 {status} ".encode())
    assert len(proxy.log) == 1
    assert proxy.deliveries() == []
    assert send(proxy)[0].status == 200


def test_client_disconnect_during_body(upstream: Upstream, start_proxy: StartProxy) -> None:
    proxy = start_proxy(upstream.url)
    with socket.create_connection(("127.0.0.1", proxy.port), timeout=10) as sock:
        sock.sendall(b"POST / HTTP/1.1\r\nContent-Length: 100\r\n\r\npartial")
    wait_for_log(proxy, "disconnected early")
    assert proxy.deliveries() == []
    assert send(proxy)[0].status == 200


def test_client_disconnect_before_response(upstream: Upstream, start_proxy: StartProxy) -> None:
    upstream.release.clear()
    upstream.body = b"x" * 1_000_000
    proxy = start_proxy(upstream.url)
    with socket.create_connection(("127.0.0.1", proxy.port), timeout=10) as sock:
        sock.sendall(b"POST /gone HTTP/1.1\r\nContent-Length: 2\r\n\r\n{}")
    upstream.release.set()
    wait_for_log(proxy, "#1 POST /gone -> 200")
    assert send(proxy)[0].status == 200


def test_concurrent_requests_are_each_recorded_once(
    upstream: Upstream, start_proxy: StartProxy
) -> None:
    proxy = start_proxy(upstream.url)
    bodies = [str(number).encode() for number in range(40)]
    with ThreadPoolExecutor(20) as pool:
        statuses = list(pool.map(lambda body: send(proxy, body=body)[0].status, bodies))
    assert statuses == [200] * 40
    assert sorted(delivery.request_body for delivery in proxy.deliveries()) == sorted(bodies)
    assert len(proxy.log) == 40


def test_response_is_returned_when_recording_fails(
    upstream: Upstream, start_proxy: StartProxy
) -> None:
    proxy = start_proxy(upstream.url)
    for file in proxy.db.parent.glob("hookreel.db*"):
        file.unlink()
    proxy.db.mkdir()
    response, body = send(proxy)
    assert (response.status, body) == (200, b"ok")
    assert "could not record the delivery" in proxy.log[0]
    assert proxy.log[1].startswith("(not recorded) POST /hook -> 200")


def test_log_escapes_control_characters(upstream: Upstream, start_proxy: StartProxy) -> None:
    proxy = start_proxy(upstream.url)
    send_raw(proxy, b"GET /\x1b[31m HTTP/1.1\r\nConnection: close\r\n\r\n")
    assert proxy.log[0].startswith("#1 GET /\\x1b[31m -> 200")
