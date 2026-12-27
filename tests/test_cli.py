from __future__ import annotations

import http.client
import io
import json
import os
import socket
import subprocess
import sys
from collections.abc import Callable
from pathlib import Path

import pytest
from conftest import Proxy, Upstream

from hookreel.cli import main
from hookreel.proxy import RecordingProxy
from hookreel.store import NewDelivery, Store

EXAMPLES = Path(__file__).parent.parent / "examples"
LIST_KEYS = {
    "id",
    "received_at",
    "method",
    "path",
    "response_status",
    "duration_ms",
    "error",
    "replay_of",
    "request_bytes",
}
Run = Callable[..., "tuple[int, str, str]"]


@pytest.fixture
def run(db: Path, capsys: pytest.CaptureFixture[str]) -> Run:
    def run(*argv: str) -> tuple[int, str, str]:
        try:
            code = main(["--db", str(db), *argv])
        except SystemExit as stop:
            assert isinstance(stop.code, int)
            code = stop.code
        captured = capsys.readouterr()
        return code, captured.out, captured.err

    return run


def add(db: Path, *bodies: bytes, url: str = "http://127.0.0.1:9") -> None:
    with Store(db) as store:
        for body in bodies:
            store.add(
                NewDelivery(
                    received_at="2026-01-02T03:04:05.678Z",
                    method="POST",
                    path="/hook",
                    request_headers=(("X-Sig", "abc"),),
                    request_body=body,
                    target_url=url,
                    response_status=200,
                    response_headers=(("X-App", "1"),),
                    response_body=b"\xff",
                    duration_ms=5,
                )
            )


def test_record_list_show_replay_and_diff(
    run: Run, db: Path, upstream: Upstream, start_proxy: Callable[..., Proxy]
) -> None:
    proxy = start_proxy(upstream.url)
    for name in ("payment-v1.json", "payment-v2.json"):
        connection = http.client.HTTPConnection("127.0.0.1", proxy.port, timeout=10)
        connection.request("POST", "/hooks", (EXAMPLES / name).read_bytes())
        assert connection.getresponse().status == 200
        connection.close()

    code, out, _ = run("list")
    assert code == 0
    assert [line.split()[0] for line in out.splitlines()] == ["ID", "2", "1"]

    code, out, _ = run("show", "1")
    assert code == 0
    assert '"card_last4": "4242"' in out

    code, out, _ = run("replay", "1")
    assert code == 0
    assert out.startswith("#3 POST /hooks -> 200 (")
    assert out.endswith("ms), replay of #1\n")
    assert upstream.received[2] == upstream.received[0]

    code, out, _ = run("diff", "1", "2")
    assert code == 1
    assert "  - data.payment.card_last4  string\n" in out
    assert "  ! data.payment.lines[].amount  number -> string\n" in out
    assert "\x1b" not in out

    code, out, _ = run("diff", "1", "3")
    assert (code, out) == (0, "No structural differences\n")


def test_list_json(run: Run, db: Path) -> None:
    add(db, b"{}", b"[]", b"1")
    code, out, _ = run("list", "--limit", "2", "--json")
    payload = json.loads(out)
    assert code == 0
    assert set(payload) == {"version", "deliveries"}
    assert payload["version"] == 1
    assert [item["id"] for item in payload["deliveries"]] == [3, 2]
    assert all(set(item) == LIST_KEYS for item in payload["deliveries"])


def test_show_json(run: Run, db: Path) -> None:
    add(db, '{"name": "Zoë"}'.encode())
    code, out, _ = run("show", "1", "--json")
    payload = json.loads(out)
    assert code == 0
    assert set(payload) == {"version", "delivery"}
    delivery = payload["delivery"]
    assert set(delivery) == LIST_KEYS | {"target_url", "request", "response"}
    assert delivery["request"] == {"headers": [["X-Sig", "abc"]], "body_text": '{"name": "Zoë"}'}
    assert delivery["response"] == {"headers": [["X-App", "1"]], "body_base64": "/w=="}


def test_diff_json(run: Run, db: Path) -> None:
    add(db, b'{"a": 1, "s": "x"}', b'{"b": null, "s": "y"}')
    code, out, _ = run("diff", "1", "2", "--values", "--json")
    assert code == 1
    assert json.loads(out) == {
        "version": 1,
        "a": 1,
        "b": 2,
        "changes": [
            {"path": "a", "change": "removed", "from": "number", "to": None},
            {"path": "s", "change": "value-changed", "from": "x", "to": "y"},
            {"path": "b", "change": "added", "from": None, "to": "null"},
        ],
    }


def test_replay_exit_codes_and_target(
    run: Run, db: Path, upstream: Upstream, closed_port: int
) -> None:
    add(db, b"{}", url=f"http://127.0.0.1:{closed_port}")
    code, out, _ = run("replay", "1")
    assert code == 2
    assert "failed: connection refused" in out
    upstream.status = 503
    code, out, _ = run("replay", "1", "--to", upstream.url, "--json")
    assert code == 1
    payload = json.loads(out)
    assert payload.pop("duration_ms") >= 0
    assert payload == {
        "version": 1,
        "id": 3,
        "replay_of": 1,
        "target_url": upstream.url,
        "response_status": 503,
        "error": None,
    }


@pytest.mark.parametrize(
    ("argv", "message"),
    [
        (["show", "99"], "no delivery with id 99"),
        (["replay", "99"], "no delivery with id 99"),
        (["diff", "1", "99"], "no delivery with id 99"),
        (["diff", "1", "2"], "the request body of delivery 2 is not valid JSON"),
        (["show", "0"], "'0' is not a number"),
        (["show", "9" * 30], "is not a number"),
        (["list", "--limit", "x"], "'x' is not a number"),
        (["replay", "1", "--to", "localhost:8000"], "must start with http://"),
        (["listen"], "--to"),
        (["listen", "--to", "http://localhost:4040"], "address of the proxy itself"),
        (["listen", "--to", "http://localhost", "--port", "70000"], "'70000' is not a number"),
        ([], "COMMAND"),
    ],
)
def test_errors_exit_with_2(run: Run, db: Path, argv: list[str], message: str) -> None:
    add(db, b"{}", b"a=1")
    code, out, err = run(*argv)
    assert (code, out) == (2, "")
    assert message in err


def test_unusable_database(run: Run, db: Path) -> None:
    db.mkdir(parents=True)
    code, _, err = run("list")
    assert code == 2
    assert err.startswith("hookreel: error: database ")


def test_clear(run: Run, db: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    add(db, b"1", b"2")
    for answer, expected in (("n\n", (0, "Nothing deleted.")), ("", (2, ""))):
        monkeypatch.setattr("sys.stdin", io.StringIO(answer))
        code, out, _ = run("clear")
        assert (code, out.partition("[y/N] ")[2].strip()) == expected
    monkeypatch.setattr("sys.stdin", io.StringIO("y\n"))
    code, out, _ = run("clear")
    assert (code, out.partition("[y/N] ")[2]) == (0, "Deleted 2 deliveries.\n")
    assert run("clear", "--yes")[:2] == (0, "Deleted 0 deliveries.\n")
    assert run("list")[1] == "No deliveries recorded.\n"


def test_listen_stops_cleanly_on_ctrl_c(
    run: Run, db: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    def interrupt(self: RecordingProxy) -> None:
        raise KeyboardInterrupt

    monkeypatch.setattr(RecordingProxy, "serve_forever", interrupt)
    code, out, err = run("listen", "--to", "http://localhost:8000", "--port", "0")
    assert (code, err) == (0, "")
    assert "-> http://localhost:8000\n" in out
    assert out.endswith("Stopped\n")
    code, _, err = run("listen", "--to", "http://app:8000", "--port", "0", "--host", "0.0.0.0")
    assert code == 0
    assert err == "warning: 0.0.0.0 accepts connections from other machines\n"


def test_listen_on_a_used_port(run: Run) -> None:
    with socket.create_server(("127.0.0.1", 0)) as sock:
        port = str(sock.getsockname()[1])
        code, _, err = run("listen", "--to", "http://localhost:1", "--port", port)
    assert code == 2
    assert f"cannot listen on 127.0.0.1:{port}" in err


def test_database_from_environment(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    path = tmp_path / "env" / "custom.db"
    monkeypatch.setenv("HOOKREEL_DB", str(path))
    assert main(["list"]) == 0
    assert path.exists()


def test_module_prints_on_an_ascii_console(db: Path) -> None:
    add(db, '{"name": "Zoë"}'.encode())
    result = subprocess.run(
        [sys.executable, "-m", "hookreel", "--db", str(db), "show", "1"],
        capture_output=True,
        env={**os.environ, "PYTHONIOENCODING": "ascii"},
        check=False,
    )
    assert result.returncode == 0
    assert b'"name": "Zo\\xeb"' in result.stdout


def test_help_explains_signature_tolerance(run: Run) -> None:
    code, out, _ = run("--help")
    assert code == 0
    assert "timestamp tolerance" in " ".join(out.split())


@pytest.mark.parametrize(
    ("variables", "flags", "colored"),
    [
        ({}, [], False),
        ({"FORCE_COLOR": "1"}, [], True),
        ({"FORCE_COLOR": "0"}, [], False),
        ({"FORCE_COLOR": "1", "NO_COLOR": "1"}, [], False),
        ({"FORCE_COLOR": "1"}, ["--no-color"], False),
    ],
)
def test_force_color(
    run: Run,
    db: Path,
    monkeypatch: pytest.MonkeyPatch,
    variables: dict[str, str],
    flags: list[str],
    colored: bool,
) -> None:
    for name in ("FORCE_COLOR", "NO_COLOR"):
        monkeypatch.delenv(name, raising=False)
    for name, value in variables.items():
        monkeypatch.setenv(name, value)
    add(db, b'{"a": 1}', b'{"a": "1"}')
    code, out, _ = run(*flags, "diff", "1", "2")
    assert code == 1
    assert ("\x1b[33m" in out) is colored
