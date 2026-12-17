"""RefundDesk against a mock of the REAL world dialect (cents, order_id, *_line tools)."""
import json

import httpx
import pytest

from harness.db import init_db, open_db
from harness.products.refund_desk import RefundDesk, get_policy
from harness.storage import Storage
from harness.world_adapter import RealWorld
from harness.world_client import WorldClient, WorldError

TOOLS = {
    "helpdesk_get_ticket": ["ticket_id"], "helpdesk_reply": ["text", "ticket_id", "idempotency_key"],
    "helpdesk_note": ["text", "ticket_id", "idempotency_key"],
    "helpdesk_set_status": ["status", "ticket_id", "idempotency_key"],
    "helpdesk_customer_returns": ["days", "customer"],
    "payments_get_order": ["order_id"], "payments_find_orders": ["query"],
    "payments_refund": ["amount", "reason", "line_id", "order_id", "idempotency_key"],
    "payments_credit": ["amount", "reason", "line_id", "customer", "order_id", "idempotency_key"],
    "payments_label": ["free", "line_id", "order_id", "idempotency_key"],
    "payments_replacement": ["line_id", "order_id", "idempotency_key"],
    "teamchat_request_approval": ["amount", "reason", "channel", "subject", "idempotency_key"],
    "teamchat_post": ["text", "channel", "idempotency_key"],
}


TICKET_ORDER = {"T1": "O1", "T2": "O2", "T3": "O3", "T6": None}


def order(oid, paid, delivered, **kw):
    """The REAL shape, copied from a recorded payments_get_order response."""
    return {"order": {"id": oid, "customer": "cust-1", "email": "a@x.com",
                      "delivered_on": delivered, "gift": False, "dispute_open": False,
                      "lines": {"L1": {"line_id": "L1", "sku": "rain-jacket", "name": "Rain jacket",
                                       "qty": 1, "paid": paid, "list_price": paid, "final_sale": False,
                                       "parts": [], "refunded": 0, "credited": 0, "remaining": paid}},
                      **kw}}


class World:
    def __init__(self, orders, ticket_text="Too big, tags on, want my money back"):
        self.orders, self.calls, self.text = orders, [], ticket_text

    def __call__(self, req):
        m = json.loads(req.content)
        if m["method"] == "tools/list":
            return httpx.Response(200, json={"jsonrpc": "2.0", "id": 0, "result": {"tools": [
                {"name": n, "inputSchema": {"properties": {p: {} for p in ps}}} for n, ps in TOOLS.items()]}})
        name, a = m["params"]["name"], m["params"]["arguments"]
        self.calls.append((name, a))
        if name == "helpdesk_get_ticket":
            out = {"ticket_id": a["ticket_id"], "text": self.text, "replies": 0, "notes": 0,
                   "merged_into": "", "ticket": {"id": a["ticket_id"], "customer": "cust-1",
                   "email": "a@x.com", "order_id": TICKET_ORDER.get(a["ticket_id"]), "channel": "email", "status": "open"}}
        elif name == "payments_get_order":
            out = self.orders[a["order_id"]]
        elif name == "payments_find_orders":
            out = {"order_ids": list(self.orders)}
        elif name == "helpdesk_customer_returns":
            out = {"returns": []}
        elif name == "teamchat_request_approval":
            out = {"approval_id": "AP-1"}
        else:
            out = {"ok": True}
        return httpx.Response(200, json={"jsonrpc": "2.0", "id": m["id"], "result": {"structuredContent": out}})


def desk(tmp_path, orders, **kw):
    c = open_db(tmp_path / "d.db"); init_db(c)
    w = World(orders, **kw)
    raw = WorldClient("https://w/mcp", "", "app", transport=httpx.MockTransport(w))
    adapted = RealWorld.maybe(raw)
    assert isinstance(adapted, RealWorld)
    return RefundDesk(adapted, Storage(c), get_policy(1), "halden_trail_refund_desk"), w


def writes(w, name):
    return [a for n, a in w.calls if n == name]


def test_e1_refund_sent_in_cents_with_key_and_reason(tmp_path):
    d, w = desk(tmp_path, {"O1": order("O1", 18000, "2026-12-01")})
    r = d.handle_ticket_created({"ticket_id": "T1", "order_id": "O1"}, "2026-12-14T10:00:00Z", "rq1")
    assert r["status"] == "handled"
    (ref,) = writes(w, "payments_refund")
    assert ref["amount"] == 17200 and ref["order_id"] == "O1" and ref["line_id"] == "L1"
    assert ref["reason"] and ref["idempotency_key"]
    assert writes(w, "helpdesk_set_status")[-1]["status"] == "solved"
    assert all(a.get("idempotency_key") for a in writes(w, "helpdesk_reply"))


def test_e2_above_250_requests_approval_in_cents_no_refund_yet(tmp_path):
    d, w = desk(tmp_path, {"O2": order("O2", 42000, "2026-11-28")})
    r = d.handle_ticket_created({"ticket_id": "T2", "order_id": "O2"}, "2026-12-14T10:00:00Z", "rq2")
    assert r["status"] == "deferred"
    (ap,) = writes(w, "teamchat_request_approval")
    assert ap["amount"] == 41200 and ap["channel"] == "refund-approvals" and ap["subject"] == "T2"
    assert writes(w, "payments_refund") == []


def test_no_order_id_and_email_unknown_asks_for_id(tmp_path):
    d, w = desk(tmp_path, {})
    r = d.handle_ticket_created({"ticket_id": "T6", "order_id": None}, "2026-12-14T10:00:00Z", "rq6")
    assert "identification" in r["summary"]
    assert writes(w, "payments_refund") == []


def test_unrecognised_order_shape_fails_loudly_not_silently(tmp_path):
    d, w = desk(tmp_path, {"O3": {"order": {"id": "O3", "weird": 1}}})
    with pytest.raises(WorldError):
        d.handle_ticket_created({"ticket_id": "T3", "order_id": "O3"}, "2026-12-14T10:00:00Z", "rq3")
    assert writes(w, "payments_refund") == []


def test_rerun_after_refund_reuses_first_decision_and_never_sends_zero(tmp_path):
    """A 503 after the refund (or a re-delivery) must not turn into a $0 refund."""
    d, w = desk(tmp_path, {"O1": order("O1", 18000, "2026-12-01")})
    first = d.handle_ticket_created({"ticket_id": "T1", "order_id": "O1"}, "2026-12-14T15:00:00Z", "rq1")
    assert first["summary"] == "refunded $172.00"
    # The world now reports the line as fully refunded, exactly as it would after the refund.
    w.orders["O1"]["order"]["lines"]["L1"].update(refunded=17200, remaining=800)
    again = d.handle_ticket_created({"ticket_id": "T1", "order_id": "O1"}, "2026-12-14T15:00:00Z", "rq1-again")
    assert again["summary"] == "refunded $172.00"          # same decision, same words
    refunds = writes(w, "payments_refund")
    assert [r["amount"] for r in refunds] == [17200, 17200]   # same amount ...
    assert len({r["idempotency_key"] for r in refunds}) == 1  # ... same key: the world pays once
    assert all(r["amount"] > 0 for r in refunds)


def test_zero_amount_money_call_is_never_sent(tmp_path):
    d, w = desk(tmp_path, {"O1": order("O1", 18000, "2026-12-01")})
    out = d.world.payments_refund(order_number="O1", line_id="L1", amount=0.0, idempotency_key="k")
    assert out == {"skipped": "amount <= 0"} and writes(w, "payments_refund") == []
