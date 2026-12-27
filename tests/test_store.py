from __future__ import annotations

import re
import sqlite3
from contextlib import closing
from dataclasses import replace
from pathlib import Path

import pytest

from hookreel.store import SCHEMA_VERSION, NewDelivery, Store, StoreError, utc_now

DELIVERY = NewDelivery(
    received_at="2026-01-02T03:04:05.678Z",
    method="POST",
    path="/hooks?source=test",
    request_headers=(("X-Tag", "one"), ("Host", "example.test"), ("x-tag", "two")),
    request_body=bytes(range(256)),
    target_url="http://127.0.0.1:8000",
    response_status=200,
    response_headers=(("Set-Cookie", "a=1"), ("Set-Cookie", "b=2")),
    response_body=b"\x00\xff",
    duration_ms=12,
)


@pytest.fixture
def db(tmp_path: Path) -> Path:
    return tmp_path / "state" / "hookreel.db"


def test_round_trip_preserves_bytes_and_duplicate_headers(db: Path) -> None:
    with Store(db) as store:
        delivery_id = store.add(DELIVERY)
    with Store(db) as store:
        stored = store.get(delivery_id)
    assert stored is not None
    assert stored.id == delivery_id
    for name in NewDelivery.__dataclass_fields__:
        assert getattr(stored, name) == getattr(DELIVERY, name)


def test_failed_delivery_keeps_null_response(db: Path) -> None:
    failed = replace(
        DELIVERY,
        response_status=None,
        response_headers=None,
        response_body=None,
        error="connection refused",
        replay_of=7,
    )
    with Store(db) as store:
        stored = store.get(store.add(failed))
    assert stored is not None
    assert (stored.response_status, stored.response_headers, stored.response_body) == (
        None,
        None,
        None,
    )
    assert (stored.error, stored.replay_of) == ("connection refused", 7)


def test_unknown_id_returns_none(db: Path) -> None:
    with Store(db) as store:
        assert store.get(1) is None


def test_recent_is_newest_first_and_limited(db: Path) -> None:
    with Store(db) as store:
        ids = [store.add(DELIVERY) for _ in range(3)]
        recent = store.recent(2)
    assert [summary.id for summary in recent] == [ids[2], ids[1]]
    assert recent[0].request_bytes == 256


def test_clear_removes_data_from_disk(db: Path) -> None:
    secret = b"do-not-keep-this-value"
    with Store(db) as store:
        store.add(replace(DELIVERY, request_body=secret))
        store.add(DELIVERY)
        assert store.count() == 2
        assert store.clear() == 2
        assert store.recent(10) == []
        files = list(db.parent.glob("hookreel.db*"))
        assert not any(secret in file.read_bytes() for file in files)


def test_database_uses_wal_and_schema_version(db: Path) -> None:
    Store(db).close()
    with closing(sqlite3.connect(db)) as connection:
        assert connection.execute("PRAGMA journal_mode").fetchone() == ("wal",)
        assert connection.execute("PRAGMA user_version").fetchone() == (SCHEMA_VERSION,)


def test_new_directory_gets_gitignore(db: Path) -> None:
    Store(db).close()
    assert (db.parent / ".gitignore").read_text(encoding="utf-8") == "*\n"


def test_directory_with_other_files_is_not_ignored(tmp_path: Path) -> None:
    (tmp_path / "app.py").touch()
    Store(tmp_path / "hookreel.db").close()
    assert not (tmp_path / ".gitignore").exists()


def test_working_directory_is_not_ignored(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.chdir(tmp_path)
    Store(Path("hookreel.db")).close()
    assert not (tmp_path / ".gitignore").exists()


def test_newer_schema_is_rejected(db: Path) -> None:
    Store(db).close()
    with closing(sqlite3.connect(db)) as connection:
        connection.execute(f"PRAGMA user_version = {SCHEMA_VERSION + 1}")
    with pytest.raises(StoreError, match="upgrade hookreel"):
        Store(db)


def test_foreign_database_is_rejected(tmp_path: Path) -> None:
    path = tmp_path / "other.db"
    with closing(sqlite3.connect(path)) as connection:
        connection.execute("CREATE TABLE users (id INTEGER)")
    with pytest.raises(StoreError, match="did not create"):
        Store(path)


def test_file_that_is_not_a_database_is_rejected(tmp_path: Path) -> None:
    path = tmp_path / "notes.txt"
    path.write_text("plain text, long enough to be read as a header\n" * 4, encoding="utf-8")
    with pytest.raises(StoreError, match="not a database"):
        Store(path)


def test_utc_now_format() -> None:
    assert re.fullmatch(r"\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d\.\d{3}Z", utc_now())
