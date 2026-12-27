"""SQLite storage for recorded deliveries."""

from __future__ import annotations

import json
import sqlite3
from collections.abc import Iterator
from contextlib import closing, contextmanager
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from types import TracebackType

SCHEMA_VERSION = 1
BUSY_TIMEOUT_SECONDS = 10.0

Headers = tuple[tuple[str, str], ...]

_SCHEMA = """
CREATE TABLE deliveries (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    received_at TEXT NOT NULL,
    method TEXT NOT NULL,
    path TEXT NOT NULL,
    request_headers TEXT NOT NULL,
    request_body BLOB NOT NULL,
    target_url TEXT NOT NULL,
    response_status INTEGER,
    response_headers TEXT,
    response_body BLOB,
    duration_ms INTEGER NOT NULL,
    error TEXT,
    replay_of INTEGER
)
"""


class StoreError(Exception):
    """The database could not be opened, read or written."""


@dataclass(frozen=True)
class NewDelivery:
    """A delivery that has not been stored yet.

    ``target_url`` is the base URL given to ``--to``; ``path`` holds the request path and query.
    The response fields are ``None`` when the target did not answer.
    """

    received_at: str
    method: str
    path: str
    request_headers: Headers
    request_body: bytes
    target_url: str
    response_status: int | None
    response_headers: Headers | None
    response_body: bytes | None
    duration_ms: int
    error: str | None = None
    replay_of: int | None = None


@dataclass(frozen=True)
class Delivery(NewDelivery):
    """A stored delivery."""

    id: int = 0


@dataclass(frozen=True)
class DeliverySummary:
    """The columns needed to list a delivery, without headers and bodies."""

    id: int
    received_at: str
    method: str
    path: str
    response_status: int | None
    duration_ms: int
    error: str | None
    replay_of: int | None
    request_bytes: int


def utc_now() -> str:
    """Return the current time as an ISO 8601 UTC timestamp with milliseconds."""
    now = datetime.now(timezone.utc).isoformat(timespec="milliseconds")
    return now.replace("+00:00", "Z")


class Store:
    """One connection to the delivery database. Use it as a context manager."""

    def __init__(self, path: Path) -> None:
        self.path = path
        with _translate_errors(path):
            _prepare_directory(path.parent)
            self._connection = sqlite3.connect(path, timeout=BUSY_TIMEOUT_SECONDS)
            try:
                self._migrate()
            except BaseException:
                self._connection.close()
                raise

    def __enter__(self) -> Store:
        return self

    def __exit__(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        traceback: TracebackType | None,
    ) -> None:
        self.close()

    def close(self) -> None:
        self._connection.close()

    def add(self, delivery: NewDelivery) -> int:
        """Store a delivery and return its id."""
        with _translate_errors(self.path), self._connection as connection:
            cursor = connection.execute(
                "INSERT INTO deliveries (received_at, method, path, request_headers, request_body,"
                " target_url, response_status, response_headers, response_body, duration_ms,"
                " error, replay_of) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    delivery.received_at,
                    delivery.method,
                    delivery.path,
                    json.dumps(delivery.request_headers),
                    delivery.request_body,
                    delivery.target_url,
                    delivery.response_status,
                    None
                    if delivery.response_headers is None
                    else json.dumps(delivery.response_headers),
                    delivery.response_body,
                    delivery.duration_ms,
                    delivery.error,
                    delivery.replay_of,
                ),
            )
        if cursor.lastrowid is None:
            raise StoreError(f"database {self.path}: insert returned no id")
        return cursor.lastrowid

    def get(self, delivery_id: int) -> Delivery | None:
        """Return one delivery, or ``None`` when the id is unknown."""
        with _translate_errors(self.path):
            row = self._connection.execute(
                "SELECT id, received_at, method, path, request_headers, request_body, target_url,"
                " response_status, response_headers, response_body, duration_ms, error, replay_of"
                " FROM deliveries WHERE id = ?",
                (delivery_id,),
            ).fetchone()
            if row is None:
                return None
            return Delivery(
                id=row[0],
                received_at=row[1],
                method=row[2],
                path=row[3],
                request_headers=_load_headers(row[4]),
                request_body=row[5],
                target_url=row[6],
                response_status=row[7],
                response_headers=None if row[8] is None else _load_headers(row[8]),
                response_body=row[9],
                duration_ms=row[10],
                error=row[11],
                replay_of=row[12],
            )

    def recent(self, limit: int) -> list[DeliverySummary]:
        """Return up to ``limit`` deliveries, newest first."""
        with _translate_errors(self.path):
            rows = self._connection.execute(
                "SELECT id, received_at, method, path, response_status, duration_ms, error,"
                " replay_of, length(request_body) FROM deliveries ORDER BY id DESC LIMIT ?",
                (limit,),
            ).fetchall()
        return [DeliverySummary(*row) for row in rows]

    def count(self) -> int:
        """Return the number of stored deliveries."""
        with _translate_errors(self.path):
            row = self._connection.execute("SELECT count(*) FROM deliveries").fetchone()
        return int(row[0])

    def clear(self) -> int:
        """Delete every delivery, reclaim the file space and return how many were deleted."""
        with _translate_errors(self.path):
            with self._connection as connection:
                deleted = connection.execute("DELETE FROM deliveries").rowcount
            # Deleted rows can hold secrets, so do not leave them in free pages or the WAL file.
            self._connection.execute("VACUUM")
            self._connection.execute("PRAGMA wal_checkpoint(TRUNCATE)").fetchall()
        return deleted

    def _migrate(self) -> None:
        if self._schema_version() == SCHEMA_VERSION:
            return
        self._connection.execute("PRAGMA journal_mode = WAL").fetchall()
        with self._connection as connection:
            connection.execute("BEGIN IMMEDIATE")
            # Another process may have created the schema while this one waited for the lock.
            version = self._schema_version()
            if version == SCHEMA_VERSION:
                return
            if version > SCHEMA_VERSION:
                raise StoreError(
                    f"database {self.path} has schema version {version}, but this hookreel "
                    f"supports up to {SCHEMA_VERSION}; upgrade hookreel"
                )
            if connection.execute("SELECT count(*) FROM sqlite_master").fetchone()[0]:
                raise StoreError(f"{self.path} is a SQLite database that hookreel did not create")
            connection.execute(_SCHEMA)
            connection.execute(f"PRAGMA user_version = {SCHEMA_VERSION}")

    def _schema_version(self) -> int:
        with closing(self._connection.execute("PRAGMA user_version")) as cursor:
            return int(cursor.fetchone()[0])


def _load_headers(text: str) -> Headers:
    return tuple((name, value) for name, value in json.loads(text))


def _prepare_directory(directory: Path) -> None:
    """Create the database directory and keep its contents out of git.

    A ``.gitignore`` of ``*`` would hide a whole project if it landed in a project directory, so it
    is only written to a directory that is new or empty and is not the working directory.
    """
    directory.mkdir(parents=True, exist_ok=True)
    if directory.resolve() == Path.cwd() or any(directory.iterdir()):
        return
    (directory / ".gitignore").write_text("*\n", encoding="utf-8")


@contextmanager
def _translate_errors(path: Path) -> Iterator[None]:
    try:
        yield
    except (sqlite3.Error, OSError) as error:
        raise StoreError(f"database {path}: {error}") from error
