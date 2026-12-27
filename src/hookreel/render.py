"""Plain text output."""

from __future__ import annotations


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
