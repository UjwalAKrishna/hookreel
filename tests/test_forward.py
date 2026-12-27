from __future__ import annotations

import time
from dataclasses import replace
from pathlib import Path

import pytest
from conftest import Upstream

from hookreel.forward import (
    Request,
    Target,
    end_to_end_headers,
    forward,
    replay,
    request_headers_for,
)
from hookreel.store import Delivery, Store

REQUEST = Request("POST", "/hook?x=1", (("Host", "public.test"), ("X-Sig", "abc")), b"\x00{}\xff")


@pytest.mark.parametrize(
    "url",
    [
        "localhost:8000",
        "ftp://localhost",
        "http://",
        "http://localhost:99999",
        "http://localhost:port",
        "http://user:secret@localhost",
        "http://localhost/?q=1",
        "",
    ],
)
def test_invalid_target_urls(url: str) -> None:
    with pytest.raises(ValueError, match="invalid URL") as caught:
        Target.parse(url)
    assert "secret" not in str(caught.value)


@pytest.mark.parametrize(
    ("url", "port", "base_path", "host_header"),
    [
        ("http://localhost", 80, "", "localhost"),
        ("https://app.test/", 443, "", "app.test"),
        ("http://app.test:8000/api/", 8000, "/api", "app.test:8000"),
        ("http://[::1]:8000", 8000, "", "[::1]:8000"),
    ],
)
def test_target_urls(url: str, port: int, base_path: str, host_header: str) -> None:
    target = Target.parse(url)
    assert (target.port, target.base_path, target.host_header) == (port, base_path, host_header)


def test_hop_by_hop_headers_are_dropped() -> None:
    headers = (
        ("Connection", "keep-alive, X-Internal"),
        ("Transfer-Encoding", "chunked"),
        ("X-Internal", "1"),
        ("X-Kept", "2"),
    )
    assert end_to_end_headers(headers) == (("X-Kept", "2"),)


def test_forwarded_headers_extend_those_set_by_a_tunnel() -> None:
    request = replace(
        REQUEST,
        headers=(
            ("Host", "127.0.0.1:4040"),
            ("X-Forwarded-For", "203.0.113.9"),
            ("X-Forwarded-Host", "abc.tunnel.test"),
        ),
    )
    headers = request_headers_for(Target.parse("http://app.test"), request, "127.0.0.1")
    assert [value for name, value in headers if name == "X-Forwarded-For"] == [
        "203.0.113.9, 127.0.0.1"
    ]
    assert [value for name, value in headers if name == "X-Forwarded-Host"] == ["abc.tunnel.test"]


def test_forward_joins_base_path_and_encodes_raw_bytes(upstream: Upstream) -> None:
    request = replace(REQUEST, path="/caf\xc3\xa9%20x?a=b&c=%2F")
    outcome = forward(Target.parse(upstream.url + "/api/"), request)
    assert outcome.error is None
    assert upstream.received[0].path == "/api/caf%C3%A9%20x?a=b&c=%2F"


def test_forward_reports_refused_connection(closed_port: int) -> None:
    for host in ("127.0.0.1", "localhost"):
        outcome = forward(Target.parse(f"http://{host}:{closed_port}"), REQUEST)
        assert outcome.response is None
        assert outcome.error == "connection refused"


def test_localhost_does_not_wait_for_the_ipv6_attempt(upstream: Upstream) -> None:
    started = time.perf_counter()
    outcome = forward(Target.parse(upstream.url.replace("127.0.0.1", "localhost")), REQUEST)
    assert outcome.response is not None
    assert time.perf_counter() - started < 1.5


def test_replay_sends_exact_request_and_records_it(upstream: Upstream, db: Path) -> None:
    target = Target.parse(upstream.url)
    with Store(db) as store:
        original_id = store.add(
            forward(target, REQUEST).to_delivery(target, REQUEST, "2026-01-01T00:00:00.000Z")
        )
        original = store.get(original_id)
        assert original is not None
        upstream.status = 500
        result = replay(store, original, target)
        assert store.get(result.id) == result

    assert isinstance(result, Delivery)
    assert (result.replay_of, result.response_status) == (original_id, 500)
    assert result.received_at != original.received_at
    assert result.request_headers == original.request_headers
    first, second = upstream.received
    assert first == second
    assert second.body == REQUEST.body
    assert second.header("X-Sig") == ["abc"]
