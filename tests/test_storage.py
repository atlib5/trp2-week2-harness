"""Storage layer tests.

These prove the idempotency guarantees at the SQLite level:
  - order_id idempotency (PRIMARY KEY)
  - request_id idempotency (PRIMARY KEY)
  - one live release per product (partial unique index)
  - atomic live swap (single transaction)
"""

from __future__ import annotations

import sqlite3

import pytest

from harness.db import init_db, open_db
from harness.storage import Storage


def test_open_creates_parent_dir(tmp_path):
    p = tmp_path / "nested" / "dir" / "h.db"
    c = open_db(p)
    try:
        assert p.exists()
    finally:
        c.close()


def test_init_is_idempotent(conn):
    # Running init_db twice must not fail (all statements use IF NOT EXISTS).
    init_db(conn)


def test_order_idempotency(storage):
    ok1 = storage.create_order(
        order_id="O1",
        run_id="R1",
        kind="new_product",
        product_id="halden_refund_desk",
        client_name="Halden Trail",
        request_text="request",
        world=None,
        virtual_now="2026-12-14T06:00:00Z",
    )
    ok2 = storage.create_order(
        order_id="O1",
        run_id="R2",
        kind="new_product",
        product_id="halden_refund_desk",
        client_name="Halden Trail",
        request_text="request",
        world=None,
        virtual_now="2026-12-14T06:00:00Z",
    )
    assert ok1 is True
    assert ok2 is False
    rows = storage.conn.execute(
        "SELECT * FROM orders WHERE order_id='O1'"
    ).fetchall()
    assert len(rows) == 1
    assert rows[0]["run_id"] == "R1"  # first insert wins, second is a no-op


def test_order_status_roundtrip(storage):
    storage.create_order(
        order_id="O2",
        run_id="R2",
        kind="new_product",
        product_id="halden_refund_desk",
        client_name="Halden Trail",
        request_text="request",
        world=None,
        virtual_now="2026-12-14T06:00:00Z",
    )
    storage.update_order("O2", state="building", stage="implement")
    s = storage.order_status("O2")
    assert s is not None
    assert s.state == "building"
    assert s.stage == "implement"
    assert s.release is None


def test_release_unique_live_per_product(storage):
    storage.insert_release("p1", 1, port=8101, is_live=1)
    storage.insert_release("p1", 2, port=8102, is_live=0)
    with pytest.raises(sqlite3.IntegrityError):
        # Would create a second live release for p1 -> partial unique index fires.
        storage.set_release_live("p1", 2, 1)


def test_atomic_swap(storage):
    storage.insert_release("p1", 1, port=8101, is_live=1)
    storage.insert_release("p1", 2, port=8102, is_live=0)
    storage.swap_live("p1", 2)
    live = storage.get_live_release("p1")
    assert live is not None
    assert live["version"] == 2
    assert live["port"] == 8102
    rows = storage.conn.execute(
        "SELECT version, is_live FROM releases "
        "WHERE product_id='p1' ORDER BY version"
    ).fetchall()
    assert [(r[0], r[1]) for r in rows] == [(1, 0), (2, 1)]


def test_delivery_idempotency(storage):
    ok1 = storage.record_delivery(
        request_id="X1",
        product_id="p1",
        kind="ticket.created",
        virtual_now="2026-12-14T06:00:00Z",
        payload={"id": 1},
        served_by_version=1,
        status="handled",
        summary="refunded 172",
        response={"status": "handled"},
        duration_ms=50,
    )
    ok2 = storage.record_delivery(
        request_id="X1",
        product_id="p1",
        kind="ticket.created",
        virtual_now="2026-12-14T06:00:00Z",
        payload={"id": 1},
        served_by_version=1,
        status="handled",
        summary="refunded 172",
        response={"status": "handled"},
        duration_ms=50,
    )
    assert ok1 is True
    assert ok2 is False
    rows = storage.conn.execute(
        "SELECT * FROM deliveries WHERE request_id='X1'"
    ).fetchall()
    assert len(rows) == 1


def test_get_delivery_returns_row(storage):
    storage.record_delivery(
        request_id="X2",
        product_id="p1",
        kind="ticket.created",
        virtual_now="2026-12-14T06:00:00Z",
        payload={"id": 2},
        served_by_version=1,
        status="deferred",
        summary=None,
        response={"status": "deferred"},
        duration_ms=40,
    )
    d = storage.get_delivery("X2")
    assert d is not None
    assert d["status"] == "deferred"
    assert d["served_by_version"] == 1
