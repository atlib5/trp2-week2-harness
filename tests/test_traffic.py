"""Traffic channel tests: mocked HTTP + real subprocess smoke."""

from __future__ import annotations

import socket
from pathlib import Path

import httpx
import pytest

from harness.db import init_db, open_db
from harness.storage import Storage
from harness.traffic import route_delivery


# ---------- fixtures ----------

@pytest.fixture
def storage(tmp_path):
    conn = open_db(tmp_path / "h.db")
    init_db(conn)
    s = Storage(conn)
    yield s
    conn.close()


def _find_free_port() -> int:
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    port = s.getsockname()[1]
    s.close()
    return port


# ---------- mocked-transport traffic tests ----------

def test_route_rejects_no_live_version(storage):
    result = route_delivery(
        storage,
        product_id="halden_trail_refund_desk",
        request_id="X1",
        kind="ticket.created",
        virtual_now="2026-12-14T10:00:00Z",
        payload={"ticket_id": "T1"},
    )
    assert result["status"] == "rejected"
    assert result["served_by_version"] is None
    assert "no live" in result["summary"].lower()


def test_route_forwards_to_live_app(storage):
    storage.insert_release("halden_trail_refund_desk", 1, port=8101, is_live=1)

    seen = {}

    def handler(request: httpx.Request) -> httpx.Response:
        seen["url"] = str(request.url)
        seen["body"] = request.read().decode("utf-8")
        return httpx.Response(200, json={"status": "handled", "summary": "refunded $172.00"})

    transport = httpx.MockTransport(handler)

    def client_factory():
        return httpx.Client(transport=transport)

    result = route_delivery(
        storage,
        product_id="halden_trail_refund_desk",
        request_id="X2",
        kind="ticket.created",
        virtual_now="2026-12-14T10:00:00Z",
        payload={"ticket_id": "T1", "text": "rain jacket"},
        client_factory=client_factory,
    )
    assert seen["url"] == "http://127.0.0.1:8101/handle"
    assert "X2" in seen["body"]
    assert result["status"] == "handled"
    assert result["served_by_version"] == 1
    assert "172" in result["summary"]


def test_route_timeout_returns_deferred(storage):
    storage.insert_release("halden_trail_refund_desk", 1, port=8101, is_live=1)

    def handler(request):
        raise httpx.TimeoutException("timed out")

    transport = httpx.MockTransport(handler)

    def client_factory():
        return httpx.Client(transport=transport)

    result = route_delivery(
        storage,
        product_id="halden_trail_refund_desk",
        request_id="X3",
        kind="ticket.created",
        virtual_now="2026-12-14T10:00:00Z",
        payload={},
        client_factory=client_factory,
    )
    assert result["status"] == "deferred"
    assert result["served_by_version"] == 1
    assert "timed out" in result["summary"].lower()


def test_route_http_error_returns_rejected(storage):
    storage.insert_release("halden_trail_refund_desk", 1, port=8101, is_live=1)

    def handler(request):
        return httpx.Response(500, text="server exploded")

    transport = httpx.MockTransport(handler)

    def client_factory():
        return httpx.Client(transport=transport)

    result = route_delivery(
        storage,
        product_id="halden_trail_refund_desk",
        request_id="X4",
        kind="ticket.created",
        virtual_now="2026-12-14T10:00:00Z",
        payload={},
        client_factory=client_factory,
    )
    assert result["status"] == "rejected"
    assert result["served_by_version"] == 1
    assert "500" in result["summary"]


def test_route_switches_to_new_live_version(storage):
    """After swap, deliveries route to the new port and version."""
    storage.insert_release("halden_trail_refund_desk", 1, port=8101, is_live=1)
    storage.insert_release("halden_trail_refund_desk", 2, port=8102, is_live=0)

    seen = []

    def handler(request):
        seen.append(str(request.url))
        return httpx.Response(
            200, json={"status": "handled", "summary": "ok"}
        )

    transport = httpx.MockTransport(handler)

    def client_factory():
        return httpx.Client(transport=transport)

    # Before swap: routes to v1
    r1 = route_delivery(
        storage,
        product_id="halden_trail_refund_desk",
        request_id="X5",
        kind="ticket.created",
        virtual_now="2026-12-14T10:00:00Z",
        payload={},
        client_factory=client_factory,
    )
    assert r1["served_by_version"] == 1
    assert "8101" in seen[-1]

    # Swap
    storage.swap_live("halden_trail_refund_desk", 2)

    # After swap: routes to v2
    r2 = route_delivery(
        storage,
        product_id="halden_trail_refund_desk",
        request_id="X6",
        kind="ticket.created",
        virtual_now="2026-12-14T10:00:00Z",
        payload={},
        client_factory=client_factory,
    )
    assert r2["served_by_version"] == 2
    assert "8102" in seen[-1]


# ---------- real subprocess smoke test ----------

def test_deployer_spawns_healthy_app_and_stops(tmp_path):
    """Real uvicorn subprocess: deploy, health check, releases row, stop."""
    from harness.deployer import Deployer

    db_path = tmp_path / "h.db"
    conn = open_db(db_path)
    init_db(conn)
    storage = Storage(conn)

    port = _find_free_port()
    deployer = Deployer(storage)

    try:
        deployer.deploy(
            "halden_trail_refund_desk",
            1,
            port,
            world_url="http://127.0.0.1:9999",  # never called in this test
            app_token="fake-app-token",
            policy_version=1,
            db_path=str(db_path),
            health_timeout=30.0,
        )

        # Real HTTP health check
        r = httpx.get(f"http://127.0.0.1:{port}/health", timeout=3.0)
        assert r.status_code == 200
        body = r.json()
        assert body["ok"] is True
        assert body["product_id"] == "halden_trail_refund_desk"
        assert body["policy_version"] == 1

        # Release row exists with is_live=0
        row = storage.conn.execute(
            "SELECT * FROM releases WHERE port = ?", (port,)
        ).fetchone()
        assert row is not None
        assert row["is_live"] == 0
        assert row["version"] == 1

        # Swap live -> traffic should route to it
        storage.swap_live("halden_trail_refund_desk", 1)
        live = storage.get_live_release("halden_trail_refund_desk")
        assert live is not None
        assert live["port"] == port

    finally:
        deployer.shutdown_all()
        conn.close()

    # After shutdown, port should not respond
    with pytest.raises(Exception):
        httpx.get(f"http://127.0.0.1:{port}/health", timeout=1.0)
