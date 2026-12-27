"""Text and JSON views of deliveries and diffs."""

from __future__ import annotations

import base64
import json
from collections.abc import Sequence

from hookreel.jsondiff import Change, ChangeKind, parse_json
from hookreel.store import Delivery, DeliverySummary, Headers

JSON_VERSION = 1

_MAX_PATH_WIDTH = 60
_RESET = "\x1b[0m"
# Change type, heading, line marker, ANSI colour.
_DIFF_GROUPS: tuple[tuple[ChangeKind, str, str, str], ...] = (
    ("added", "Added", "+", "\x1b[32m"),
    ("removed", "Removed", "-", "\x1b[31m"),
    ("type-changed", "Type changed", "!", "\x1b[33m"),
    ("value-changed", "Value changed", "~", "\x1b[36m"),
)


def printable(text: str, *, keep: str = "") -> str:
    """Escape control characters, so recorded data cannot drive the terminal."""
    return "".join(
        char if char.isprintable() or char in keep else char.encode("unicode_escape").decode()
        for char in text
    )


def delivery_line(
    delivery_id: int | None,
    method: str,
    path: str,
    status: int | None,
    duration_ms: int,
    error: str | None,
) -> str:
    """Return the one-line summary of a delivery, for example ``#1 POST /hook -> 200 (8 ms)``."""
    label = "(not recorded)" if delivery_id is None else f"#{delivery_id}"
    result = f"failed: {error}" if status is None else str(status)
    return printable(f"{label} {method} {path} -> {result} ({duration_ms} ms)")


def render_list(deliveries: Sequence[DeliverySummary]) -> str:
    """Return a table of deliveries. Times are UTC."""
    if not deliveries:
        return "No deliveries recorded."
    rows = [("ID", "RECEIVED (UTC)", "METHOD", "PATH", "STATUS", "TIME", "SIZE", "REPLAY OF")]
    for item in deliveries:
        rows.append(
            (
                str(item.id),
                item.received_at[:19].replace("T", " "),
                printable(item.method),
                _shorten(printable(item.path)),
                "failed" if item.response_status is None else str(item.response_status),
                f"{item.duration_ms} ms",
                f"{item.request_bytes} B",
                "" if item.replay_of is None else f"#{item.replay_of}",
            )
        )
    widths = [max(map(len, column)) for column in zip(*rows, strict=True)]
    right_aligned = (0, 5, 6)
    lines = []
    for row in rows:
        cells = [
            cell.rjust(width) if index in right_aligned else cell.ljust(width)
            for index, (cell, width) in enumerate(zip(row, widths, strict=True))
        ]
        lines.append("  ".join(cells).rstrip())
    return "\n".join(lines)


def render_delivery(delivery: Delivery) -> str:
    """Return the full request and response. JSON bodies are indented for reading."""
    lines = [
        delivery_line(
            delivery.id,
            delivery.method,
            delivery.path,
            delivery.response_status,
            delivery.duration_ms,
            delivery.error,
        ),
        f"Received   {delivery.received_at}",
        f"Target     {printable(delivery.target_url)}",
    ]
    if delivery.replay_of is not None:
        lines.append(f"Replay of  #{delivery.replay_of}")
    lines += ["", "Request", *_message_lines(delivery.request_headers, delivery.request_body)]
    if delivery.response_headers is not None:
        lines += ["", f"Response {delivery.response_status}"]
        lines += _message_lines(delivery.response_headers, delivery.response_body or b"")
    return "\n".join(lines)


def render_diff(a: int, b: int, changes: Sequence[Change], *, color: bool) -> str:
    """Return the changes grouped by type, followed by a one-line summary."""
    if not changes:
        return "No structural differences"
    lines = [f"Delivery #{a} -> #{b}", ""]
    totals = []
    for kind, heading, marker, ansi in _DIFF_GROUPS:
        group = [change for change in changes if change.change == kind]
        if not group:
            continue
        totals.append(f"{len(group)} {heading.lower()}")
        lines.append(heading)
        width = max(len(change.path) for change in group)
        for change in group:
            line = f"  {marker} {change.path.ljust(width)}  {_describe(change)}"
            lines.append(f"{ansi}{line}{_RESET}" if color else line)
        lines.append("")
    noun = "difference" if len(changes) == 1 else "differences"
    lines.append(f"{len(changes)} {noun}: {', '.join(totals)}")
    return "\n".join(lines)


def list_json(deliveries: Sequence[DeliverySummary]) -> dict[str, object]:
    return {"version": JSON_VERSION, "deliveries": [vars(item) for item in deliveries]}


def delivery_json(delivery: Delivery) -> dict[str, object]:
    """Return the ``list`` fields plus the target, headers and bodies."""
    response: dict[str, object] | None = None
    if delivery.response_headers is not None:
        response = {
            "headers": delivery.response_headers,
            **_body_json(delivery.response_body or b""),
        }
    return {
        "version": JSON_VERSION,
        "delivery": {
            "id": delivery.id,
            "received_at": delivery.received_at,
            "method": delivery.method,
            "path": delivery.path,
            "response_status": delivery.response_status,
            "duration_ms": delivery.duration_ms,
            "error": delivery.error,
            "replay_of": delivery.replay_of,
            "request_bytes": len(delivery.request_body),
            "target_url": delivery.target_url,
            "request": {"headers": delivery.request_headers, **_body_json(delivery.request_body)},
            "response": response,
        },
    }


def replay_json(delivery: Delivery) -> dict[str, object]:
    return {
        "version": JSON_VERSION,
        "id": delivery.id,
        "replay_of": delivery.replay_of,
        "target_url": delivery.target_url,
        "response_status": delivery.response_status,
        "duration_ms": delivery.duration_ms,
        "error": delivery.error,
    }


def diff_json(a: int, b: int, changes: Sequence[Change]) -> dict[str, object]:
    return {
        "version": JSON_VERSION,
        "a": a,
        "b": b,
        "changes": [
            {
                "path": change.path,
                "change": change.change,
                "from": change.before,
                "to": change.after,
            }
            for change in changes
        ],
    }


def _describe(change: Change) -> str:
    if change.change == "added":
        return str(change.after)
    if change.change == "removed":
        return str(change.before)
    if change.change == "type-changed":
        return f"{change.before} -> {change.after}"
    return f"{json.dumps(change.before)} -> {json.dumps(change.after)}"


def _message_lines(headers: Headers, body: bytes) -> list[str]:
    lines = [printable(f"  {name}: {value}") for name, value in headers]
    if not body:
        return [*lines, "", "  (empty body)"]
    return [*lines, "", *(f"  {line}" for line in _body_text(body).split("\n"))]


def _body_text(body: bytes) -> str:
    try:
        text = body.decode("utf-8")
    except UnicodeDecodeError:
        return f"({len(body)} bytes of binary data, use --json to get them as base64)"
    try:
        text = json.dumps(parse_json(body), indent=2, ensure_ascii=False)
    except (ValueError, RecursionError):
        text = text.replace("\r\n", "\n")
    return printable(text, keep="\n\t")


def _body_json(body: bytes) -> dict[str, object]:
    try:
        return {"body_text": body.decode("utf-8")}
    except UnicodeDecodeError:
        return {"body_base64": base64.b64encode(body).decode("ascii")}


def _shorten(path: str) -> str:
    return path if len(path) <= _MAX_PATH_WIDTH else f"{path[: _MAX_PATH_WIDTH - 3]}..."
