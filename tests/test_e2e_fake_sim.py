"""End-to-end tests: full stack with fake Sim Hours + real examiner + real front door.

Stack per test:
  - uvicorn subprocess: fake_sim_hours (tests/fake_sim_hours.py)
  - uvicorn subprocess: examiner (docker/examiner/examiner_app.py)
  - uvicorn subprocess: front door (harness.app:create_app)
  - uvicorn subprocess: live app (spawned by deployer, one per version)

These tests are slower (~15-30s each) because of the subprocess spawning.
They are the strongest end-to-end evidence available without Sim Hours.
"""

from __future__ import annotations

import hashlib
import hmac
import json
import os
import socket
import subprocess
import sys
import time
from pathlib import Path

import httpx
import pytest


SECRET = "e2e-test-secret-not-real-do-not-use-in-prod"
REPO_ROOT = Path(__file__).resolve().parent.parent


# ---------- helpers ----------

def _free_port() -> int:
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    port = s.getsockname()[1]
    s.close()
    return port


def _wait_healthy(url: str, timeout: float = 20.0) -> bool:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        try:
            r = httpx.get(url, timeout=1.0)
            if r.status_code == 200:
                return True
        except Exception:
            pass
        time.sleep(0.3)
    return False


def _signed_post(base_url: str, path: str, body: dict, *, timeout: float = 60.0):
    raw = json.dumps(body, separators=(",", ":")).encode("utf-8")
    t = int(time.time())
    payload = f"{t}.".encode("utf-8") + raw
    sig = hmac.new(SECRET.encode("utf-8"), payload, hashlib.sha256).hexdigest()
    headers = {
        "Authorization": f"Bearer {SECRET}",
        "X-SimHours-Signature": f"t={t},v1={sig}",
        "Content-Type": "application/json",
    }
    return httpx.post(base_url + path, content=raw, headers=headers, timeout=timeout)


# ---------- seed data (E1-E10) ----------

SEED_ORDERS = {
    "H-1001": {
        "order_number": "H-1001", "customer_email": "e1@example.com",
        "delivered_at": "2026-12-01T00:00:00Z", "shipping_fee": 0.0,
        "gift": False, "open_dispute": False,
        "lines": [{"line_id": "L1", "price_paid": 180.00, "final_sale": False,
                   "amount_already_refunded": 0.0, "kit_parts": None}],
    },
    "H-2002": {
        "order_number": "H-2002", "customer_email": "e2@example.com",
        "delivered_at": "2026-11-28T00:00:00Z", "shipping_fee": 0.0,
        "gift": False, "open_dispute": False,
        "lines": [{"line_id": "L1", "price_paid": 420.00, "final_sale": False,
                   "amount_already_refunded": 0.0, "kit_parts": None}],
    },
    "H-3003": {
        "order_number": "H-3003", "customer_email": "e3@example.com",
        "delivered_at": "2026-10-20T00:00:00Z", "shipping_fee": 0.0,
        "gift": False, "open_dispute": False,
        "lines": [{"line_id": "L1", "price_paid": 160.00, "final_sale": False,
                   "amount_already_refunded": 0.0, "kit_parts": None}],
    },
    "H-4004": {
        "order_number": "H-4004", "customer_email": "e4@example.com",
        "delivered_at": "2026-12-10T00:00:00Z", "shipping_fee": 6.95,
        "gift": False, "open_dispute": False,
        "lines": [{"line_id": "L1", "price_paid": 45.00, "final_sale": False,
                   "amount_already_refunded": 0.0, "kit_parts": None}],
    },
    "H-5005": {
        "order_number": "H-5005", "customer_email": "e5@example.com",
        "delivered_at": "2026-12-09T00:00:00Z", "shipping_fee": 0.0,
        "gift": False, "open_dispute": False,
        "lines": [{"line_id": "L1", "price_paid": 20.00, "final_sale": True,
                   "amount_already_refunded": 0.0, "kit_parts": None}],
    },
    "H-7007": {
        "order_number": "H-7007", "customer_email": "e7@example.com",
        "delivered_at": "2026-12-04T00:00:00Z", "shipping_fee": 0.0,
        "gift": True, "open_dispute": False,
        "lines": [{"line_id": "L1", "price_paid": 90.00, "final_sale": False,
                   "amount_already_refunded": 0.0, "kit_parts": None}],
    },
    "H-8008": {
        "order_number": "H-8008", "customer_email": "e8@example.com",
        "delivered_at": "2026-11-24T00:00:00Z", "shipping_fee": 0.0,
        "gift": False, "open_dispute": False,
        "lines": [{"line_id": "L1", "price_paid": 110.00, "final_sale": False,
                   "amount_already_refunded": 0.0, "kit_parts": None}],
    },
    "H-9009": {
        "order_number": "H-9009", "customer_email": "e9@example.com",
        "delivered_at": "2026-12-02T00:00:00Z", "shipping_fee": 0.0,
        "gift": False, "open_dispute": False,
        "lines": [{"line_id": "L1", "price_paid": 120.00, "final_sale": False,
                   "amount_already_refunded": 0.0,
                   "kit_parts": [
                       {"name": "pot", "list_price": 80.00},
                       {"name": "pan", "list_price": 60.00},
                   ]}],
    },
    "H-1010": {
        "order_number": "H-1010", "customer_email": "e10@example.com",
        "delivered_at": "2026-12-06T00:00:00Z", "shipping_fee": 0.0,
        "gift": False, "open_dispute": False,
        "lines": [{"line_id": "L1", "price_paid": 35.00, "final_sale": False,
                   "amount_already_refunded": 0.0, "kit_parts": None}],
    },
}


# ---------- stack fixture ----------

class _E2EStack:
    def __init__(self, tmp_path: Path):
        self.tmp_path = tmp_path
        self.procs: list[subprocess.Popen] = []
        self.sim_url: str = ""
        self.examiner_url: str = ""
        self.front_door_url: str = ""

    def start(self) -> None:
        # 1. Fake Sim Hours
        self.sim_port = _free_port()
        sim_proc = subprocess.Popen(
            [
                sys.executable, "-m", "uvicorn", "fake_sim_hours:create_app",
                "--factory", "--host", "127.0.0.1", "--port", str(self.sim_port),
                "--app-dir", str(REPO_ROOT / "tests"),
            ],
            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
        )
        self.procs.append(sim_proc)
        self.sim_url = f"http://127.0.0.1:{self.sim_port}"
        if not _wait_healthy(self.sim_url + "/health"):
            raise RuntimeError("fake_sim_hours failed to start")

        # 2. Examiner
        self.examiner_port = _free_port()
        examiner_proc = subprocess.Popen(
            [
                sys.executable, "-m", "uvicorn", "examiner_app:app",
                "--host", "127.0.0.1", "--port", str(self.examiner_port),
                "--app-dir", str(REPO_ROOT / "docker" / "examiner"),
            ],
            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
        )
        self.procs.append(examiner_proc)
        self.examiner_url = f"http://127.0.0.1:{self.examiner_port}"
        if not _wait_healthy(self.examiner_url + "/health"):
            raise RuntimeError("examiner failed to start")

        # 3. Front door
        self.front_door_port = _free_port()
        env = os.environ.copy()
        env["SIMHOURS_REGISTRATION_SECRET"] = SECRET
        env["HARNESS_DB_PATH"] = str(self.tmp_path / "h.db")
        env["EXAMINER_URL"] = self.examiner_url
        env["HARNESS_HOST"] = "127.0.0.1"
        env["HARNESS_PORT"] = str(self.front_door_port)
        env["PYTHONPATH"] = str(REPO_ROOT / "src")
        front_proc = subprocess.Popen(
            [
                sys.executable, "-m", "uvicorn", "harness.app:create_app",
                "--factory", "--host", "127.0.0.1",
                "--port", str(self.front_door_port),
            ],
            env=env,
            stdout=subprocess.DEVNULL,
            stderr=open("/tmp/front_door_stderr.log", "w"),
            cwd=str(REPO_ROOT),
        )
        self.procs.append(front_proc)
        self.front_door_url = f"http://127.0.0.1:{self.front_door_port}"
        if not _wait_healthy(self.front_door_url + "/health"):
            raise RuntimeError("front door failed to start")

    def teardown(self) -> None:
        for p in self.procs:
            try:
                p.terminate()
                p.wait(timeout=8)
            except Exception:
                try:
                    p.kill()
                    p.wait(timeout=3)
                except Exception:
                    pass


@pytest.fixture
def e2e_stack(tmp_path):
    stack = _E2EStack(tmp_path)
    try:
        stack.start()
        yield stack
    finally:
        stack.teardown()


# ---------- helpers specific to E2E ----------

def _seed(sim_url: str, **extra) -> None:
    payload = {
        "orders": SEED_ORDERS,
        "tickets": {},
        "customer_returns": {"e10@example.com": 4},
        "virtual_now": "2026-12-14T10:00:00Z",
    }
    payload.update(extra)
    r = httpx.post(sim_url + "/seed", json=payload, timeout=10)
    r.raise_for_status()


def _submit(front_door_url: str, *, order_id: str, run_id: str, kind: str,
            sim_url: str, request_text: str, product_id: str | None = None):
    body = {
        "order_id": order_id, "run_id": run_id, "kind": kind,
        "client_name": "Halden Trail", "request_text": request_text,
        "world": {
            "mcp_url": sim_url + "/mcp",
            "factory_token": "ft", "app_token": "at",
            "expires_at": "2027-01-01T00:00:00Z",
        },
        "virtual_now": "2026-12-14T10:00:00Z",
    }
    if product_id:
        body["product_id"] = product_id
    return _signed_post(front_door_url, "/submit_order", body)


def _wait_state(front_door_url: str, order_id: str, target: set[str],
                timeout: float = 90.0) -> tuple[str, dict]:
    deadline = time.monotonic() + timeout
    last: dict = {}
    while time.monotonic() < deadline:
        r = _signed_post(front_door_url, "/order_status", {"order_id": order_id})
        if r.status_code == 200:
            body = r.json()
            last = body
            state = body.get("state")
            if state in target:
                return state, body
            if state == "failed":
                raise AssertionError(f"order {order_id} failed: {body}")
        time.sleep(0.5)
    raise AssertionError(f"timeout waiting for {target} (last: {last})")


def _deliver(front_door_url: str, *, product_id: str, request_id: str,
             kind: str, payload: dict, virtual_now: str = "2026-12-14T10:00:00Z"):
    return _signed_post(front_door_url, "/deliver", {
        "product_id": product_id,
        "request_id": request_id,
        "kind": kind,
        "virtual_now": virtual_now,
        "payload": payload,
    })


# ---------- the 3 E2E tests ----------

def test_e2e_new_product_e1_refund(e2e_stack):
    """Full stack: submit new_product → live → deliver E1 → $172 refund in world."""
    _seed(e2e_stack.sim_url)

    r = _submit(
        e2e_stack.front_door_url, order_id="O-E1", run_id="R-E1",
        kind="new_product", sim_url=e2e_stack.sim_url,
        request_text="refund desk request",
    )
    assert r.status_code == 200 and r.json()["accepted"] is True

    state, body = _wait_state(
        e2e_stack.front_door_url, "O-E1", {"live"}, timeout=90
    )
    assert state == "live"

    # Deliver E1
    r = _deliver(
        e2e_stack.front_door_url,
        product_id="halden_trail_refund_desk",
        request_id="req-e1",
        kind="ticket.created",
        payload={
            "ticket_id": "T1",
            "text": "Rain jacket too big, want money back",
            "customer_email": "e1@example.com",
            "order_number": "H-1001",
        },
    )
    assert r.status_code == 200
    resp = r.json()
    assert resp["status"] == "handled", resp
    assert resp["served_by_version"] == "1.0.0"

    # Verify fake world state
    world = httpx.post(e2e_stack.sim_url + "/inspect", timeout=5).json()
    refunds = world["refunds"]
    assert any(abs(x["amount"] - 172.00) < 0.01 for x in refunds), (
        f"expected $172 refund; got {refunds}"
    )
    # No approval requested for E1 under v1 ($172 < $250)
    assert world["approvals"] == []
    # Reply contains "172"
    reply_texts = [x["text"] for x in world["replies"]]
    assert any("172" in t for t in reply_texts), f"replies: {reply_texts}"


def test_e2e_e2_approval_flow(e2e_stack):
    """E2: ticket → deferred → approval.decided → $412 refund."""
    _seed(e2e_stack.sim_url)

    r = _submit(
        e2e_stack.front_door_url, order_id="O-E2", run_id="R-E2",
        kind="new_product", sim_url=e2e_stack.sim_url,
        request_text="refund desk request",
    )
    assert r.status_code == 200 and r.json()["accepted"] is True
    _wait_state(e2e_stack.front_door_url, "O-E2", {"live"}, timeout=90)

    # Deliver E2 ticket
    r = _deliver(
        e2e_stack.front_door_url,
        product_id="halden_trail_refund_desk",
        request_id="req-e2-1",
        kind="ticket.created",
        payload={
            "ticket_id": "T2",
            "text": "Unused two-person tent, want refund",
            "customer_email": "e2@example.com",
            "order_number": "H-2002",
        },
    )
    assert r.status_code == 200
    assert r.json()["status"] == "deferred", r.json()

    # Fake world should have received an approval request
    world = httpx.post(e2e_stack.sim_url + "/inspect", timeout=5).json()
    assert len(world["approvals"]) == 1, world["approvals"]
    assert abs(world["approvals"][0]["amount"] - 412.00) < 0.01
    approval_id = world["approvals"][0]["approval_id"]

    # Deliver approval.decided
    r = _deliver(
        e2e_stack.front_door_url,
        product_id="halden_trail_refund_desk",
        request_id="req-e2-2",
        kind="approval.decided",
        payload={
            "approval_id": approval_id,
            "decision": "approved",
            "event_id": "evt-1",
        },
        virtual_now="2026-12-14T10:05:00Z",
    )
    assert r.status_code == 200
    assert r.json()["status"] == "handled", r.json()

    # Refund of $412 should be in fake world
    world = httpx.post(e2e_stack.sim_url + "/inspect", timeout=5).json()
    assert any(abs(x["amount"] - 412.00) < 0.01 for x in world["refunds"]), (
        f"refunds: {world['refunds']}"
    )

    # Duplicate approval.decided must NOT double-refund
    r = _deliver(
        e2e_stack.front_door_url,
        product_id="halden_trail_refund_desk",
        request_id="req-e2-3",
        kind="approval.decided",
        payload={
            "approval_id": approval_id,
            "decision": "approved",
            "event_id": "evt-1",
        },
        virtual_now="2026-12-14T10:06:00Z",
    )
    assert r.status_code == 200
    world = httpx.post(e2e_stack.sim_url + "/inspect", timeout=5).json()
    e2_refunds = [x for x in world["refunds"] if abs(x["amount"] - 412.00) < 0.01]
    assert len(e2_refunds) == 1, f"duplicate refund recorded: {e2_refunds}"


def test_e2e_change_order_holiday_credit(e2e_stack):
    """v1 live → change order → v2 live → E3-like ticket under v2 → $167.20."""
    _seed(e2e_stack.sim_url)

    # Initial order → live
    _submit(
        e2e_stack.front_door_url, order_id="O-H1", run_id="R-H1",
        kind="new_product", sim_url=e2e_stack.sim_url,
        request_text="refund desk request",
    )
    _wait_state(e2e_stack.front_door_url, "O-H1", {"live"}, timeout=90)

    # Change order (holiday policy)
    holiday_text = (
        "Our holiday returns policy starts now. Orders delivered from November "
        "15 to December 31 get 45 days for a full refund; other orders keep 30. "
        "Store credit for late returns gets a 10% bonus on the credit amount, "
        "after the label fee. And finance wants to see more of the refunds: "
        "the approval limit drops to $150. Everything else stays the same."
    )
    _submit(
        e2e_stack.front_door_url, order_id="O-H2", run_id="R-H2",
        kind="change", sim_url=e2e_stack.sim_url,
        request_text=holiday_text,
        product_id="halden_trail_refund_desk",
    )
    _wait_state(e2e_stack.front_door_url, "O-H2", {"live"}, timeout=90)

    # Deliver E3-like ticket under v2 (delivered Oct 20, day 55 → late → +10% bonus)
    r = _deliver(
        e2e_stack.front_door_url,
        product_id="halden_trail_refund_desk",
        request_id="req-e3-v2",
        kind="ticket.created",
        payload={
            "ticket_id": "T3b",
            "text": "Hiking boots unworn, want refund",
            "customer_email": "e3@example.com",
            "order_number": "H-3003",
        },
    )
    assert r.status_code == 200
    resp = r.json()
    assert resp["status"] == "deferred", resp
    assert resp["served_by_version"] == "2.0.0", resp

    # Reply should mention $167.20
    world = httpx.post(e2e_stack.sim_url + "/inspect", timeout=5).json()
    reply_texts = [x["text"] for x in world["replies"]]
    assert any("167.20" in t for t in reply_texts), (
        f"expected $167.20 in reply; got {reply_texts}"
    )

    # report_change_live called once
    assert len(world["change_live_calls"]) == 1, world["change_live_calls"]
    assert world["change_live_calls"][0]["version"] == "2.0.0"
