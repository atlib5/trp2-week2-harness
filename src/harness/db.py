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
from pathlib import Path

SCHEMA_PATH = Path(__file__).resolve().parents[2] / "docs" / "schemas" / "db.sql"


def open_db(path: Path | str) -> sqlite3.Connection:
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
    return conn


def init_db(conn: sqlite3.Connection, schema_sql: str | None = None) -> None:
    if schema_sql is None:
        schema_sql = SCHEMA_PATH.read_text()
    conn.executescript(schema_sql)
