from __future__ import annotations

import threading
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from dataclasses import dataclass, field
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pytest

from hookreel.forward import Target
from hookreel.proxy import RecordingProxy
from hookreel.store import Delivery, Store


@dataclass
class Received:
    method: str
    path: str
    headers: list[tuple[str, str]]
    body: bytes

    def header(self, name: str) -> list[str]:
        return [value for key, value in self.headers if key.lower() == name.lower()]


@dataclass
class Upstream:
    """A stub application that stores what it receives and answers with the configured reply."""

    url: str
    received: list[Received] = field(default_factory=list)
    status: int = 200
    headers: list[tuple[str, str]] = field(default_factory=lambda: [("Content-Type", "text/plain")])
    body: bytes = b"ok"
    chunked: bool = False
    release: threading.Event = field(default_factory=threading.Event)

    def __post_init__(self) -> None:
        self.release.set()


@contextmanager
def serving(server: ThreadingHTTPServer) -> Iterator[None]:
    thread = threading.Thread(target=server.serve_forever, kwargs={"poll_interval": 0.01})
    thread.start()
    try:
        yield
    finally:
        server.shutdown()
        thread.join()
        server.server_close()


@pytest.fixture
def upstream() -> Iterator[Upstream]:
    class Handler(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"

        def __getattr__(self, name: str) -> Callable[[], None]:
            if name.startswith("do_"):
                return self.respond
            raise AttributeError(name)

        def respond(self) -> None:
            body = self.rfile.read(int(self.headers.get("Content-Length", 0)))
            stub.received.append(Received(self.command, self.path, self.headers.items(), body))
            stub.release.wait(10)
            self.send_response_only(stub.status, "Custom Reason")
            for name, value in stub.headers:
                self.send_header(name, value)
            if stub.chunked:
                self.send_header("Transfer-Encoding", "chunked")
                self.end_headers()
                self.wfile.write(b"%x\r\n%s\r\n0\r\n\r\n" % (len(stub.body), stub.body))
                return
            if stub.status not in (204, 304):
                self.send_header("Content-Length", str(len(stub.body)))
            self.end_headers()
            if self.command != "HEAD":
                self.wfile.write(stub.body)

        def log_message(self, format: str, *args: object) -> None:
            pass

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    server.daemon_threads = True
    stub = Upstream(f"http://127.0.0.1:{server.server_port}")
    with serving(server):
        yield stub


@pytest.fixture
def db(tmp_path: Path) -> Path:
    return tmp_path / "state" / "hookreel.db"


@dataclass
class Proxy:
    port: int
    db: Path
    log: list[str]

    def deliveries(self) -> list[Delivery]:
        """Return everything recorded, oldest first."""
        with Store(self.db) as store:
            found = [store.get(summary.id) for summary in reversed(store.recent(1000))]
        return [delivery for delivery in found if delivery is not None]


@pytest.fixture
def start_proxy(db: Path) -> Iterator[Callable[..., Proxy]]:
    running = []

    def start(url: str, **options: float) -> Proxy:
        log: list[str] = []
        server = RecordingProxy(
            ("127.0.0.1", 0),
            Target.parse(url),
            db,
            log.append,
            **options,  # type: ignore[arg-type]
        )
        context = serving(server)
        context.__enter__()
        running.append(context)
        return Proxy(server.server_port, db, log)

    yield start
    for context in running:
        context.__exit__(None, None, None)


@pytest.fixture
def closed_port() -> int:
    """Return a port that nothing listens on."""
    with ThreadingHTTPServer(("127.0.0.1", 0), BaseHTTPRequestHandler) as server:
        return server.server_port
