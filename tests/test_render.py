from __future__ import annotations

from dataclasses import replace

from hookreel.jsondiff import Change
from hookreel.render import render_delivery, render_diff, render_list
from hookreel.store import Delivery, DeliverySummary

SUMMARY = DeliverySummary(9, "2026-01-02T03:04:05.678Z", "POST", "/hook", 200, 12, None, None, 34)
DELIVERY = Delivery(
    id=9,
    received_at="2026-01-02T03:04:05.678Z",
    method="POST",
    path="/hook",
    request_headers=(("X-Sig", "abc"),),
    request_body='{"name":"Zoë","n":[1]}'.encode(),
    target_url="http://localhost:8000",
    response_status=200,
    response_headers=(("Content-Type", "text/plain"),),
    response_body=b"done\r\n\x1b[2J",
    duration_ms=12,
)
CHANGES = [
    Change("data.lines[].sku", "added", None, "string"),
    Change("id", "type-changed", "string", "number"),
    Change("status", "value-changed", "a\x1b", None),
    Change("old", "removed", "object", None),
]


def test_list_table() -> None:
    failed = replace(
        SUMMARY, id=10, response_status=None, error="timed out", replay_of=9, path="/" + "p" * 80
    )
    assert render_list([failed, SUMMARY]).splitlines() == [
        "ID  RECEIVED (UTC)       METHOD  PATH" + " " * 58 + "STATUS   TIME  SIZE  REPLAY OF",
        "10  2026-01-02 03:04:05  POST    /" + "p" * 56 + "...  failed  12 ms  34 B  #9",
        " 9  2026-01-02 03:04:05  POST    /hook" + " " * 57 + "200     12 ms  34 B",
    ]


def test_empty_list() -> None:
    assert render_list([]) == "No deliveries recorded."


def test_delivery_view() -> None:
    assert render_delivery(replace(DELIVERY, replay_of=3)) == (
        "#9 POST /hook -> 200 (12 ms)\n"
        "Received   2026-01-02T03:04:05.678Z\n"
        "Target     http://localhost:8000\n"
        "Replay of  #3\n"
        "\n"
        "Request\n"
        "  X-Sig: abc\n"
        "\n"
        "  {\n"
        '    "name": "Zoë",\n'
        '    "n": [\n'
        "      1\n"
        "    ]\n"
        "  }\n"
        "\n"
        "Response 200\n"
        "  Content-Type: text/plain\n"
        "\n"
        "  done\n"
        "  \\x1b[2J"
    )


def test_delivery_view_without_response_and_with_binary_body() -> None:
    failed = replace(
        DELIVERY,
        request_body=b"\xff\x00",
        response_status=None,
        response_headers=None,
        response_body=None,
        error="connection refused",
    )
    text = render_delivery(failed)
    assert text.startswith("#9 POST /hook -> failed: connection refused (12 ms)\n")
    assert "(2 bytes of binary data" in text
    assert "Response" not in text


def test_diff_is_grouped_by_change_type() -> None:
    assert render_diff(1, 2, CHANGES, color=False) == (
        "Delivery #1 -> #2\n"
        "\n"
        "Added\n"
        "  + data.lines[].sku  string\n"
        "\n"
        "Removed\n"
        "  - old  object\n"
        "\n"
        "Type changed\n"
        "  ! id  string -> number\n"
        "\n"
        "Value changed\n"
        '  ~ status  "a\\u001b" -> null\n'
        "\n"
        "4 differences: 1 added, 1 removed, 1 type changed, 1 value changed"
    )


def test_diff_colors() -> None:
    text = render_diff(1, 2, CHANGES[:1], color=True)
    assert "\x1b[32m  + data.lines[].sku  string\x1b[0m\n" in text


def test_diff_without_changes() -> None:
    assert render_diff(1, 2, [], color=True) == "No structural differences"
