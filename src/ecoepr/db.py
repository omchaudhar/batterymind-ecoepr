"""SQLite connection, migration and type adapters.

One file, in a folder the producer chooses. No server, no network listener.

Python 3.12 deprecated the built-in date adapters, so every adapter and
converter this package relies on is registered explicitly below.
"""

from __future__ import annotations

import datetime as _dt
import json
import sqlite3
from decimal import Decimal
from pathlib import Path

_SCHEMA_PATH = Path(__file__).with_name("schema.sql")
_adapters_registered = False


def _register_adapters() -> None:
    global _adapters_registered
    if _adapters_registered:
        return

    sqlite3.register_adapter(Decimal, str)
    sqlite3.register_adapter(_dt.date, lambda d: d.isoformat())
    sqlite3.register_adapter(_dt.datetime, lambda d: d.isoformat(sep=" "))

    sqlite3.register_converter("NUMERIC", lambda raw: Decimal(raw.decode()))
    sqlite3.register_converter("DATE", lambda raw: _dt.date.fromisoformat(raw.decode()))
    sqlite3.register_converter(
        "TIMESTAMP", lambda raw: _dt.datetime.fromisoformat(raw.decode())
    )
    _adapters_registered = True


def connect(path: str | Path = ":memory:") -> sqlite3.Connection:
    """Open a database and apply the schema.

    Safe to call on an existing file: the schema is written with
    `CREATE TABLE IF NOT EXISTS`.
    """
    _register_adapters()
    conn = sqlite3.connect(
        str(path),
        detect_types=sqlite3.PARSE_DECLTYPES,
        isolation_level=None,  # explicit transactions; see `transaction()`
    )
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    conn.execute("PRAGMA journal_mode = WAL")
    migrate(conn)
    return conn


def migrate(conn: sqlite3.Connection) -> None:
    conn.executescript(_SCHEMA_PATH.read_text(encoding="utf-8"))


class transaction:
    """Context manager for an explicit transaction.

    `isolation_level=None` puts sqlite3 in autocommit, which makes the
    transaction boundaries visible in the code that owns them rather than
    implicit in the driver.
    """

    def __init__(self, conn: sqlite3.Connection) -> None:
        self.conn = conn

    def __enter__(self) -> sqlite3.Connection:
        self.conn.execute("BEGIN")
        return self.conn

    def __exit__(self, exc_type, exc, tb) -> bool:
        if exc_type is None:
            self.conn.execute("COMMIT")
        else:
            self.conn.execute("ROLLBACK")
        return False


def dumps(value: object) -> str:
    """JSON for a TEXT column, with Decimal and date rendered losslessly."""

    def default(obj: object):
        if isinstance(obj, Decimal):
            return str(obj)
        if isinstance(obj, (_dt.date, _dt.datetime)):
            return obj.isoformat()
        if hasattr(obj, "value"):  # enum
            return obj.value
        raise TypeError(f"cannot serialise {type(obj).__name__}")

    return json.dumps(value, default=default, sort_keys=True, separators=(",", ":"))


def loads(text: str | None) -> object:
    return json.loads(text) if text else None
