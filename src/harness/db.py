"""SQLite connection and schema initialization.

Every connection uses:
  - autocommit (isolation_level=None) so transactions are explicit
  - WAL mode for concurrent read/write
  - foreign keys ON
  - 5s busy timeout

The schema is at docs/schemas/db.sql and is idempotent (IF NOT EXISTS).
"""

from __future__ import annotations

import sqlite3
import threading
from pathlib import Path

SCHEMA_PATH = Path(__file__).resolve().parents[2] / "docs" / "schemas" / "db.sql"


class LockedConnection:
    """sqlite3 connection shared by many threads. Every statement takes an RLock;
    Storage's transactions hold the same lock for their whole duration, so a
    blue-green swap can never interleave with another thread's statements."""

    def __init__(self, conn: sqlite3.Connection):
        self._conn = conn
        self.lock = threading.RLock()

    def execute(self, *a, **k):
        with self.lock:
            return self._conn.execute(*a, **k)

    def executescript(self, *a, **k):
        with self.lock:
            return self._conn.executescript(*a, **k)

    def __getattr__(self, name):
        return getattr(self._conn, name)


def open_db(path: Path | str) -> "LockedConnection":
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(
        str(path),
        isolation_level=None,
        # FastAPI runs handlers on worker threads; SQLite by default forbids
        # cross-thread use. WAL + BEGIN IMMEDIATE already serialize writes
        # at the DB level, so this flag is safe.
        check_same_thread=False,
    )
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("PRAGMA foreign_keys=ON")
    conn.execute("PRAGMA busy_timeout=5000")
    return LockedConnection(conn)


def init_db(conn: sqlite3.Connection, schema_sql: str | None = None) -> None:
    if schema_sql is None:
        schema_sql = SCHEMA_PATH.read_text()
    conn.executescript(schema_sql)
    _migrate(conn)

def _migrate(conn: sqlite3.Connection) -> None:
    """Add columns introduced after initial schema (SQLite has no IF NOT EXISTS for ALTER)."""
    migrations = [
        ("approval_requests", "context_json", "TEXT"),
    ]
    for table, column, definition in migrations:
        existing = {
            row[1] for row in conn.execute(f"PRAGMA table_info({table})").fetchall()
        }
        if column not in existing:
            conn.execute(f"ALTER TABLE {table} ADD COLUMN {column} {definition}")

