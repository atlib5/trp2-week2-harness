"""Blocker 2 (outage retry / no caching of failures) and blocker 3 (non-blocking front door)."""
import asyncio
import hashlib
import hmac
import json
import threading
import time

import httpx
import pytest

from harness.app import create_app
from harness.db import init_db, open_db
from harness.factory import deliver as deliver_mod
from harness.factory.deliver import deliver
from harness.storage import Storage
from harness.world_client import WorldClient, WorldError

SECRET = "s3cret"


@pytest.fixture
def storage(tmp_path):
    conn = open_db(tmp_path / "h.db")
    init_db(conn)
    return Storage(conn)


# ---------- WorldClient retry ----------

def _world(handler, **kw):
    return WorldClient(
        "http://world/mcp", "ft", "at",
        transport=httpx.MockTransport(handler), sleep=lambda s: None, **kw,
    )


def _ok(data):
    return httpx.Response(200, json={"jsonrpc": "2.0", "id": 1, "result": {"structuredContent": data}})


def test_retries_503_then_succeeds():
    calls = {"n": 0}

    def handler(req):
        calls["n"] += 1
        return httpx.Response(503) if calls["n"] <= 3 else _ok({"ok": True})

    assert _world(handler).helpdesk_reply("T1", "hi") == {"ok": True}
    assert calls["n"] == 4


def test_retries_jsonrpc_503_error_and_timeout():
    seq = iter(["err503", "timeout", "ok"])

    def handler(req):
        step = next(seq)
        if step == "timeout":
            raise httpx.ReadTimeout("slow")
        if step == "err503":
            return httpx.Response(200, json={"jsonrpc": "2.0", "id": 1, "error": {"code": -32000, "message": "503 service unavailable"}})
        return _ok({"ok": True})

    assert _world(handler).helpdesk_note("T1", "n") == {"ok": True}


def test_gives_up_after_budget():
    calls = {"n": 0}

    def handler(req):
        calls["n"] += 1
        return httpx.Response(503)

    with pytest.raises(WorldError, match="gave up"):
        _world(handler, retry_budget_s=3.0).helpdesk_reply("T1", "hi")
    assert 1 < calls["n"] < 20


def test_does_not_retry_client_errors():
    calls = {"n": 0}

    def handler(req):
        calls["n"] += 1
        return httpx.Response(400)

    with pytest.raises(httpx.HTTPStatusError):
        _world(handler).helpdesk_reply("T1", "hi")
    assert calls["n"] == 1


def test_money_retry_reuses_same_idempotency_key():
    keys = []

    def handler(req):
        keys.append(json.loads(req.content)["params"]["arguments"]["idempotency_key"])
        return httpx.Response(503) if len(keys) < 3 else _ok({"ok": True})

    _world(handler).payments_refund(order_number="H-1", line_id="L1", amount=10.0, idempotency_key="ticket:T1:line:L1:refund")
    assert keys == ["ticket:T1:line:L1:refund"] * 3


# ---------- deliver: failures are not "the first result" ----------

PAYLOAD = {"product_id": "p", "request_id": "r1", "kind": "ticket.created", "payload": {}}


@pytest.fixture(autouse=True)
def _isolate_background(monkeypatch):
    """Background completion is global state: keep it fast and isolated per test."""
    monkeypatch.setattr(deliver_mod, "_BG_PAUSE_S", 0.01)
    with deliver_mod._pending_lock:
        deliver_mod._pending.clear()
    yield
    with deliver_mod._pending_lock:
        deliver_mod._pending.clear()


def test_transient_failure_is_answered_deferred_then_finished_in_background(storage, monkeypatch):
    results = iter([
        {"status": "rejected", "served_by_version": 1, "summary": "HTTP 503", "transient": True},
        {"status": "handled", "served_by_version": 1, "summary": "refunded $172.00"},
    ])
    monkeypatch.setattr(deliver_mod, "route_delivery", lambda *a, **k: next(results))
    first = deliver(storage, dict(PAYLOAD))
    assert first.status == "deferred"                  # answered at once, within the deadline
    assert storage.get_delivery("r1") is None          # the failure itself is not cached
    for _ in range(200):                               # background finishes the real work
        row = storage.get_delivery("r1")
        if row:
            break
        time.sleep(0.02)
    assert row and row["status"] == "handled" and row["summary"] == "refunded $172.00"


def test_redelivery_under_new_request_id_returns_first_answer_without_rerouting(storage, monkeypatch):
    n = {"c": 0}

    def route(*a, **k):
        n["c"] += 1
        return {"status": "handled", "served_by_version": 1, "summary": "refunded $172.00"}

    monkeypatch.setattr(deliver_mod, "route_delivery", route)
    body = {"product_id": "p", "kind": "ticket.created", "payload": {"ticket_id": "TK-1", "order_id": "O1"}}
    a = deliver(storage, {**body, "request_id": "first"})
    b = deliver(storage, {**body, "request_id": "again-with-new-id"})
    assert n["c"] == 1                                  # the app was not asked again
    assert (b.status, b.summary) == (a.status, a.summary)
    assert storage.get_delivery("again-with-new-id")["summary"] == "refunded $172.00"
    # a different ticket is NOT mistaken for a re-delivery
    deliver(storage, {**body, "request_id": "x", "payload": {"ticket_id": "TK-2", "order_id": "O2"}})
    assert n["c"] == 2


def test_delivery_after_change_waits_for_new_version(storage, monkeypatch):
    storage.create_order(order_id="chg", run_id="r", kind="change", product_id="p",
                         virtual_now="2026-12-14T15:00:00Z")
    monkeypatch.setattr(deliver_mod, "CHANGE_HOLD_S", 5.0)
    seen = {}

    def route(*a, **k):
        seen["state"] = storage.latest_change_order("p")["state"]
        return {"status": "handled", "served_by_version": 2, "summary": "ok"}

    monkeypatch.setattr(deliver_mod, "route_delivery", route)
    threading.Timer(0.6, lambda: storage.update_order("chg", state="live")).start()
    deliver(storage, {"product_id": "p", "request_id": "late", "kind": "ticket.created",
                      "virtual_now": "2026-12-14T16:00:00Z", "payload": {"ticket_id": "T9"}})
    assert seen["state"] == "live"                      # waited for v2
    # a delivery dated BEFORE the change is not held
    storage.update_order("chg", state="building")
    t0 = time.monotonic()
    deliver(storage, {"product_id": "p", "request_id": "early", "kind": "ticket.created",
                      "virtual_now": "2026-12-14T14:00:00Z", "payload": {"ticket_id": "T8"}})
    assert time.monotonic() - t0 < 1.0


def test_final_result_is_cached_including_deferred(storage, monkeypatch):
    n = {"c": 0}

    def route(*a, **k):
        n["c"] += 1
        return {"status": "deferred", "served_by_version": 1, "summary": "awaiting approval A-1"}

    monkeypatch.setattr(deliver_mod, "route_delivery", route)
    a = deliver(storage, dict(PAYLOAD))
    b = deliver(storage, dict(PAYLOAD))
    assert a == b and n["c"] == 1                       # second call changes nothing


def test_concurrent_same_request_id_runs_once(storage, monkeypatch):
    n = {"c": 0}

    def route(*a, **k):
        n["c"] += 1
        time.sleep(0.3)
        return {"status": "handled", "served_by_version": 1, "summary": "ok"}

    monkeypatch.setattr(deliver_mod, "route_delivery", route)
    out = []
    ts = [threading.Thread(target=lambda: out.append(deliver(storage, dict(PAYLOAD)))) for _ in range(5)]
    [t.start() for t in ts]; [t.join() for t in ts]
    assert n["c"] == 1 and len(out) == 5 and all(o.status == "handled" for o in out)


# ---------- front door stays responsive while a delivery is slow ----------

def _signed(path, body):
    raw = json.dumps(body).encode()
    t = int(time.time())
    sig = hmac.new(SECRET.encode(), f"{t}.".encode() + raw, hashlib.sha256).hexdigest()
    return dict(url=path, content=raw, headers={
        "Authorization": f"Bearer {SECRET}",
        "X-SimHours-Signature": f"t={t},v1={sig}",
        "Content-Type": "application/json",
    })


async def test_order_status_answers_while_deliver_is_slow(storage, monkeypatch):
    """A slow delivery must not freeze the event loop (describe / order_status /
    the change-order submit_order all share it)."""
    def slow_route(*a, **k):
        time.sleep(1.5)
        return {"status": "handled", "served_by_version": 1, "summary": "ok"}

    monkeypatch.setattr(deliver_mod, "route_delivery", slow_route)
    app = create_app(secret=SECRET, storage=storage)
    transport = httpx.ASGITransport(app=app)

    max_gap = 0.0
    stop = False

    async def heartbeat():
        nonlocal max_gap
        last = time.monotonic()
        while not stop:
            await asyncio.sleep(0.02)
            now = time.monotonic()
            max_gap = max(max_gap, now - last)
            last = now

    async with httpx.AsyncClient(transport=transport, base_url="http://t") as c:
        hb = asyncio.create_task(heartbeat())
        slow = asyncio.create_task(c.post(**_signed("/deliver", dict(PAYLOAD))))
        await asyncio.sleep(0.1)
        r = await c.post(**_signed("/order_status", {"order_id": "nope"}))
        assert r.status_code == 200
        assert (await slow).json()["status"] == "handled"
        stop = True
        await hb
    assert max_gap < 0.5, f"event loop was blocked for {max_gap:.2f}s by a slow delivery"


def test_a_new_scenario_run_archives_and_clears_the_previous_one(storage, tmp_path, monkeypatch):
    from harness.factory.submit_order import submit_order
    monkeypatch.setenv("HARNESS_DATA_DIR", str(tmp_path / "data"))
    base = dict(kind="new_product", client_name="c", request_text="t", virtual_now="2026-01-01T00:00:00Z",
                world={"mcp_url": "https://x", "factory_token": "f", "app_token": "a"})
    submit_order(storage, {**base, "order_id": "halden-order-1", "run_id": "run-A"})
    storage.record_delivery(request_id="TK-1", product_id="p", kind="ticket.created", virtual_now=None,
                            payload={"ticket_id": "TK-1"}, served_by_version=1, status="handled",
                            summary="old answer", response={}, duration_ms=1)
    out = submit_order(storage, {**base, "order_id": "other-order", "run_id": "run-B"})   # different id AND run
    assert out.message == "queued"
    assert storage.get_delivery("TK-1") is None                      # the old answer can no longer be replayed
    assert (tmp_path / "data" / "archive").exists()                  # but it was kept as evidence
