"""Storage layer — thin wrappers over SQLite for the harness's core tables.

Idempotency is enforced at the database level:
  - orders.order_id PRIMARY KEY         (same order_id twice = one order)
  - deliveries.request_id PRIMARY KEY   (same request_id twice = first result)
  - idempotency.key PRIMARY KEY         (outbound money calls)
  - releases: partial unique index on (product_id) WHERE is_live = 1

Concurrency:
  - swap_live() uses BEGIN IMMEDIATE + two UPDATEs in one transaction
  - a concurrent reader sees either old live or new live, never both, never none
"""

from __future__ import annotations

import json
import sqlite3
from datetime import datetime, timezone
from typing import Any

from .models import OrderStatusOutput


def now_iso() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


class _Transaction:
    """Explicit transaction context. BEGIN IMMEDIATE serializes writers."""

    def __init__(self, conn: sqlite3.Connection, immediate: bool = True):
        self.conn = conn
        self.immediate = immediate

    def __enter__(self):
        self._lock = getattr(self.conn, "lock", None)
        if self._lock is not None:
            self._lock.acquire()
        try:
            self.conn.execute("BEGIN IMMEDIATE" if self.immediate else "BEGIN")
        except BaseException:
            if self._lock is not None:
                self._lock.release()
            raise
        return self

    def __exit__(self, exc_type, exc, tb):
        try:
            self.conn.execute("COMMIT" if exc_type is None else "ROLLBACK")
        finally:
            if self._lock is not None:
                self._lock.release()


class Storage:
    def __init__(self, conn: sqlite3.Connection):
        self.conn = conn

    # ---------- orders ----------
    def reset_for_new_run(self, keep_run_id: str) -> None:
        """Sim Hours reuses order/request ids in every run of a scenario.

        When a new run starts, forget everything that belonged to earlier runs
        (orders, deliveries, idempotency keys, approvals, releases) so cached
        answers from an old world can never be replayed into the new one.
        The ledger (stage_runs, questions, molds) is kept as history.
        """
        self._archive_previous_runs(keep_run_id)
        for table in ("deliveries", "idempotency", "approval_requests", "releases"):
            self.conn.execute(f"DELETE FROM {table}")
        self.conn.execute("DELETE FROM runs WHERE run_id != ?", (keep_run_id,))
        self.conn.execute("DELETE FROM orders WHERE run_id != ?", (keep_run_id,))

    def _archive_previous_runs(self, keep_run_id: str) -> None:
        """Before forgetting an earlier run, keep its evidence (deliveries, releases,
        orders) in data/archive/<run_id>/*.jsonl: the final grades them per run."""
        try:
            import json as _json
            from pathlib import Path as _Path
            runs = [r[0] for r in self.conn.execute(
                "SELECT DISTINCT run_id FROM orders WHERE run_id != ?", (keep_run_id,)).fetchall()]
            if not runs:
                return
            from .paths import data_dir
            out = data_dir() / "archive" / "_".join(sorted(runs))[:120]
            out.mkdir(parents=True, exist_ok=True)
            for table in ("orders", "deliveries", "releases"):
                rows = [dict(r) for r in self.conn.execute(f"SELECT * FROM {table}").fetchall()]
                if rows:
                    with open(out / f"{table}.jsonl", "a", encoding="utf-8") as f:
                        for row in rows:
                            f.write(_json.dumps(row, default=str) + "\n")
        except Exception:
            pass   # archiving must never block a run

    def has_other_runs(self, run_id: str) -> bool:
        row = self.conn.execute("SELECT 1 FROM orders WHERE run_id != ? LIMIT 1", (run_id,)).fetchone()
        return row is not None

    def delete_order(self, order_id: str) -> None:
        self.conn.execute("DELETE FROM runs WHERE order_id = ?", (order_id,))
        self.conn.execute("DELETE FROM orders WHERE order_id = ?", (order_id,))

    def get_order(self, order_id: str) -> dict | None:
        row = self.conn.execute(
            "SELECT * FROM orders WHERE order_id = ?", (order_id,)
        ).fetchone()
        return dict(row) if row else None

    def create_order(
        self,
        *,
        order_id: str,
        run_id: str,
        kind: str,
        product_id: str | None = None,
        client_name: str | None = None,
        request_text: str | None = None,
        world: dict[str, Any] | None = None,
        virtual_now: str | None = None,
    ) -> bool:
        """Return True if newly created; False if order_id already exists."""
        now = now_iso()
        world_json = json.dumps(world) if world is not None else None
        try:
            self.conn.execute(
                """INSERT INTO orders (
                    order_id, run_id, kind, product_id, client_name,
                    request_text, world_json, virtual_now, state, stage,
                    note, release_json, created_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                (
                    order_id,
                    run_id,
                    kind,
                    product_id,
                    client_name,
                    request_text,
                    world_json,
                    virtual_now,
                    "queued",
                    None,
                    None,
                    None,
                    now,
                    now,
                ),
            )
            return True
        except sqlite3.IntegrityError:
            return False

    def update_order(self, order_id: str, **fields: Any) -> None:
        allowed = {"state", "stage", "note", "release_json", "product_id"}
        keys = [k for k in fields if k in allowed]
        if not keys:
            return
        sets = ", ".join(f"{k} = ?" for k in keys)
        vals: list[Any] = [fields[k] for k in keys]
        vals.append(now_iso())
        vals.append(order_id)
        self.conn.execute(
            f"UPDATE orders SET {sets}, updated_at = ? WHERE order_id = ?", vals
        )

    def order_status(self, order_id: str) -> OrderStatusOutput | None:
        row = self.get_order(order_id)
        if not row:
            return None
        release = json.loads(row["release_json"]) if row["release_json"] else None
        return OrderStatusOutput(
            state=row["state"],
            stage=row["stage"],
            note=row["note"],
            release=release,
        )

    # ---------- runs ----------
    def create_run(
        self, run_id: str, order_id: str, budget_usd: float = 0.0
    ) -> None:
        self.conn.execute(
            """INSERT OR IGNORE INTO runs (run_id, order_id, started_at, budget_usd)
               VALUES (?, ?, ?, ?)""",
            (run_id, order_id, now_iso(), budget_usd),
        )

    # ---------- releases ----------
    def insert_release(
        self,
        product_id: str,
        version: int,
        *,
        commit_sha: str | None = None,
        port: int | None = None,
        is_live: int = 0,
        notes: str | None = None,
    ) -> None:
        self.conn.execute(
            """INSERT INTO releases (
                product_id, version, commit_sha, port, is_live, notes, deployed_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?)""",
            (product_id, version, commit_sha, port, is_live, notes, now_iso()),
        )

    def reset_releases(self, product_id: str) -> None:
        """A new_product order starts at v1: drop leftovers from earlier runs."""
        self.conn.execute("DELETE FROM releases WHERE product_id = ?", (product_id,))

    def get_live_release(self, product_id: str) -> dict | None:
        row = self.conn.execute(
            "SELECT * FROM releases WHERE product_id = ? AND is_live = 1",
            (product_id,),
        ).fetchone()
        return dict(row) if row else None

    def set_release_live(
        self, product_id: str, version: int, is_live: int
    ) -> None:
        """Raises sqlite3.IntegrityError if another version is already live."""
        self.conn.execute(
            "UPDATE releases SET is_live = ? WHERE product_id = ? AND version = ?",
            (is_live, product_id, version),
        )

    def swap_live(self, product_id: str, new_version: int) -> None:
        """Atomically swap the live version. Two UPDATEs, one transaction."""
        with _Transaction(self.conn):
            self.conn.execute(
                "UPDATE releases SET is_live = 0 "
                "WHERE product_id = ? AND is_live = 1",
                (product_id,),
            )
            self.conn.execute(
                "UPDATE releases SET is_live = 1 "
                "WHERE product_id = ? AND version = ?",
                (product_id, new_version),
            )

    # ---------- deliveries ----------
    def get_delivery(self, request_id: str) -> dict | None:
        row = self.conn.execute(
            "SELECT * FROM deliveries WHERE request_id = ?", (request_id,)
        ).fetchone()
        return dict(row) if row else None

    def deliveries_of_kind(self, product_id: str, kind: str) -> list[dict]:
        rows = self.conn.execute(
            "SELECT * FROM deliveries WHERE product_id = ? AND kind = ? "
            "AND status IN ('handled','deferred') ORDER BY received_at ASC",
            (product_id, kind),
        ).fetchall()
        return [dict(r) for r in rows]

    def latest_change_order(self, product_id: str) -> dict | None:
        row = self.conn.execute(
            "SELECT order_id, virtual_now, state FROM orders WHERE kind = 'change' "
            "AND product_id = ? ORDER BY created_at DESC LIMIT 1", (product_id,)
        ).fetchone()
        return dict(row) if row else None

    def record_delivery(
        self,
        *,
        request_id: str,
        product_id: str,
        kind: str,
        virtual_now: str | None,
        payload: dict[str, Any],
        served_by_version: int | None,
        status: str,
        summary: str | None,
        response: dict[str, Any],
        duration_ms: int,
    ) -> bool:
        """Return True if newly recorded; False if request_id already exists."""
        try:
            self.conn.execute(
                """INSERT INTO deliveries (
                    request_id, product_id, kind, virtual_now, payload_json,
                    received_at, served_by_version, status, summary,
                    response_json, duration_ms
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                (
                    request_id,
                    product_id,
                    kind,
                    virtual_now,
                    json.dumps(payload),
                    now_iso(),
                    served_by_version,
                    status,
                    summary,
                    json.dumps(response),
                    duration_ms,
                ),
            )
            return True
        except sqlite3.IntegrityError:
            return False

    # ---------- questions (discovery audit) ----------
    def record_question(
        self,
        order_id: str,
        persona_id: str,
        question: str,
        answer: str | None,
    ) -> None:
        self.conn.execute(
            """INSERT INTO questions (order_id, persona_id, question, answer, asked_at, answered_at)
               VALUES (?, ?, ?, ?, ?, ?)""",
            (order_id, persona_id, question, answer, now_iso(), now_iso() if answer else None),
        )

    def get_questions(self, order_id: str) -> list[dict]:
        rows = self.conn.execute(
            "SELECT * FROM questions WHERE order_id = ? ORDER BY id", (order_id,)
        ).fetchall()
        return [dict(r) for r in rows]

    # ---------- molds ----------
    def save_mold(self, product_id: str, version: int, mold: dict) -> None:
        self.conn.execute(
            """INSERT OR REPLACE INTO molds
               (product_id, version, created_at, mold_json, parent_version)
               VALUES (?, ?, ?, ?, ?)""",
            (
                product_id,
                version,
                mold["created_at"],
                json.dumps(mold),
                mold.get("parent_version"),
            ),
        )

    def get_mold(self, product_id: str, version: int) -> dict | None:
        row = self.conn.execute(
            "SELECT mold_json FROM molds WHERE product_id = ? AND version = ?",
            (product_id, version),
        ).fetchone()
        return json.loads(row["mold_json"]) if row else None

    def list_molds(self, product_id: str) -> list[int]:
        rows = self.conn.execute(
            "SELECT version FROM molds WHERE product_id = ? ORDER BY version",
            (product_id,),
        ).fetchall()
        return [r["version"] for r in rows]

    # ---------- stage_runs (ledger) ----------
    def stage_run_start(self, run_id: str, product_id: str, stage: str) -> int:
        """Insert an open stage_run row. Returns its id."""
        cur = self.conn.execute(
            """INSERT INTO stage_runs
               (run_id, product_id, stage, started_at)
               VALUES (?, ?, ?, ?)""",
            (run_id, product_id, stage, now_iso()),
        )
        return cur.lastrowid

    def stage_run_end(
        self, stage_run_id: int, *, outcome: str, **fields: Any
    ) -> None:
        """Close a stage_run row with ended_at + outcome + optional fields."""
        allowed = {
            "tokens_in", "tokens_out", "cost_usd", "commit_sha",
            "model", "coding_harness", "notes",
        }
        sets = ["ended_at = ?", "outcome = ?"]
        vals: list[Any] = [now_iso(), outcome]
        for k, v in fields.items():
            if k in allowed:
                sets.append(f"{k} = ?")
                vals.append(v)
        vals.append(stage_run_id)
        self.conn.execute(
            f"UPDATE stage_runs SET {', '.join(sets)} WHERE id = ?", vals
        )
