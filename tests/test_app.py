"""Smoke tests for the FastAPI front door (REST + JSON-RPC MCP)."""

from __future__ import annotations

import hashlib
import hmac
import json
import time
from typing import Any

import pytest
from fastapi.testclient import TestClient

from harness.app import create_app
from harness.db import init_db, open_db
from harness.storage import Storage

SECRET = "test-secret-do-not-use-in-production"


@pytest.fixture
def client(tmp_path):
    conn = open_db(tmp_path / "harness.db")
    init_db(conn)
    storage = Storage(conn)
    app = create_app(secret=SECRET, storage=storage)
    yield TestClient(app)
    conn.close()


def signed_post(client: TestClient, path: str, body: dict) -> Any:
    raw = json.dumps(body, separators=(",", ":")).encode("utf-8")
    t = int(time.time())
    payload = f"{t}.".encode("utf-8") + raw
    sig = hmac.new(SECRET.encode("utf-8"), payload, hashlib.sha256).hexdigest()
    headers = {
        "Authorization": f"Bearer {SECRET}",
        "X-SimHours-Signature": f"t={t},v1={sig}",
        "Content-Type": "application/json",
    }
    return client.post(path, content=raw, headers=headers)


def test_health_no_auth(client):
    r = client.get("/health")
    assert r.status_code == 200
    assert r.json() == {"ok": True}


def test_describe_unauthenticated_rejected(client):
    r = client.post("/describe", content=b"{}")
    assert r.status_code == 401


def test_describe_authenticated(client):
    r = signed_post(client, "/describe", {})
    assert r.status_code == 200
    body = r.json()
    assert body["contract_version"] == "1"
    assert body["name"] == "trp2-week2-harness"
    assert "repo_url" in body
    assert isinstance(body["harnesses"], list)
    assert isinstance(body["models"], list)


def test_submit_order_and_status(client):
    r = signed_post(
        client,
        "/submit_order",
        {
            "order_id": "O1",
            "run_id": "R1",
            "kind": "new_product",
            "client_name": "Halden Trail",
            "request_text": "refund desk",
        },
    )
    assert r.status_code == 200
    assert r.json()["accepted"] is True

    r2 = signed_post(client, "/order_status", {"order_id": "O1"})
    assert r2.status_code == 200
    assert r2.json()["state"] == "queued"


def test_submit_order_idempotent(client):
    body = {"order_id": "O2", "run_id": "R1", "kind": "new_product"}
    r1 = signed_post(client, "/submit_order", body)
    r2 = signed_post(client, "/submit_order", body)
    assert r1.status_code == 200 and r2.status_code == 200
    assert r1.json()["accepted"] is True
    assert r2.json()["accepted"] is True
    msg = r2.json()["message"].lower()
    assert "duplicate" in msg or "already" in msg


def test_submit_order_change_requires_product_id(client):
    r = signed_post(
        client, "/submit_order", {"order_id": "O3", "run_id": "R1", "kind": "change"}
    )
    assert r.status_code == 200
    assert r.json()["accepted"] is False
    assert "product_id" in r.json()["message"]


def test_deliver_idempotent_no_live(client):
    body = {
        "product_id": "p1",
        "request_id": "X1",
        "kind": "ticket.created",
        "payload": {},
    }
    r1 = signed_post(client, "/deliver", body)
    r2 = signed_post(client, "/deliver", body)
    assert r1.status_code == 200 and r2.status_code == 200
    assert r1.json()["status"] == "rejected"
    assert r1.json().get("served_by_version") is None
    # Second call must return the same response (idempotency by request_id).
    assert r2.json()["status"] == r1.json()["status"]
    assert r2.json().get("served_by_version") == r1.json().get("served_by_version")
    assert r2.json()["summary"] == r1.json()["summary"]


def test_mcp_tools_list(client):
    msg = {"jsonrpc": "2.0", "id": 1, "method": "tools/list", "params": {}}
    r = signed_post(client, "/mcp", msg)
    assert r.status_code == 200
    body = r.json()
    assert "result" in body
    names = [t["name"] for t in body["result"]["tools"]]
    assert set(names) == {"describe", "submit_order", "order_status", "deliver"}


def test_mcp_describe_call(client):
    msg = {
        "jsonrpc": "2.0",
        "id": 2,
        "method": "tools/call",
        "params": {"name": "describe", "arguments": {}},
    }
    r = signed_post(client, "/mcp", msg)
    assert r.status_code == 200
    body = r.json()
    assert "result" in body
    sc = body["result"].get("structuredContent") or json.loads(
        body["result"]["content"][0]["text"]
    )
    assert sc["contract_version"] == "1"


def test_mcp_initialize(client):
    msg = {"jsonrpc": "2.0", "id": 0, "method": "initialize", "params": {}}
    r = signed_post(client, "/mcp", msg)
    assert r.status_code == 200
    body = r.json()
    assert "result" in body
    assert "serverInfo" in body["result"]


def test_mcp_unknown_method(client):
    msg = {"jsonrpc": "2.0", "id": 3, "method": "does/not/exist", "params": {}}
    r = signed_post(client, "/mcp", msg)
    assert r.status_code == 200
    body = r.json()
    assert body.get("error", {}).get("code") == -32601
