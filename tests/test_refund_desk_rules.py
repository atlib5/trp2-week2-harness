"""RefundDesk rules tests — E1–E10, R1–R12 boundaries, V2 holiday change.

Uses a FakeWorld (no HTTP, no subprocess) — tests the rules logic directly.
"""

from __future__ import annotations

from decimal import Decimal

import pytest

from harness.db import init_db, open_db
from harness.products.refund_desk import (
    POLICY_V1,
    POLICY_V2,
    RefundDesk,
    _days_since,
    _effective_window,
    _kit_part_price,
    _money,
)
from harness.storage import Storage


# ---------- FakeWorld ----------

class FakeWorld:
    """In-memory world that records every call."""

    def __init__(self):
        self.tickets = {}
        self.orders = {}
        self.customer_returns = {}
        self.replacement_out_of_stock = set()
        self.calls = []
        self._approval_counter = 0

    def helpdesk_get_ticket(self, ticket_id):
        self.calls.append(("helpdesk_get_ticket", {"ticket_id": ticket_id}))
        return self.tickets.get(
            ticket_id,
            {"ticket_id": ticket_id, "text": "", "customer_email": ""},
        )

    def helpdesk_reply(self, ticket_id, text):
        self.calls.append(("helpdesk_reply", {"ticket_id": ticket_id, "text": text}))
        return {"ok": True}

    def helpdesk_note(self, ticket_id, text):
        self.calls.append(("helpdesk_note", {"ticket_id": ticket_id, "text": text}))
        return {"ok": True}

    def helpdesk_set_status(self, ticket_id, status):
        self.calls.append(("helpdesk_set_status", {"ticket_id": ticket_id, "status": status}))
        return {"ok": True}

    def helpdesk_customer_returns(self, customer_email, days):
        self.calls.append(("helpdesk_customer_returns", {"customer_email": customer_email, "days": days}))
        return {"count": self.customer_returns.get(customer_email, 0)}

    def payments_get_order(self, *, order_number=None, email=None):
        self.calls.append(("payments_get_order", {"order_number": order_number, "email": email}))
        key = order_number or email
        return self.orders.get(key, {"found": False})

    def payments_find_orders(self, *, email=None, order_number=None):
        self.calls.append(("payments_find_orders", {"email": email, "order_number": order_number}))
        matches = []
        for o in self.orders.values():
            if email and o.get("customer_email") == email:
                matches.append(o)
            elif order_number and o.get("order_number") == order_number:
                matches.append(o)
        return {"orders": matches, "count": len(matches)}

    def payments_refund(self, *, order_number, line_id, amount, idempotency_key):
        self.calls.append(("payments_refund", {"order_number": order_number, "line_id": line_id, "amount": amount, "idempotency_key": idempotency_key}))
        return {"ok": True, "refunded": amount}

    def payments_credit(self, *, order_number, line_id, amount, idempotency_key):
        self.calls.append(("payments_credit", {"order_number": order_number, "line_id": line_id, "amount": amount, "idempotency_key": idempotency_key}))
        return {"ok": True, "credited": amount}

    def payments_exchange(self, *, order_number, line_id, idempotency_key):
        self.calls.append(("payments_exchange", {"order_number": order_number, "line_id": line_id, "idempotency_key": idempotency_key}))
        return {"ok": True}

    def payments_replacement(self, *, order_number, line_id, idempotency_key):
        self.calls.append(("payments_replacement", {"order_number": order_number, "line_id": line_id, "idempotency_key": idempotency_key}))
        if (order_number, line_id) in self.replacement_out_of_stock:
            return {"ok": False, "out_of_stock": True}
        return {"ok": True, "out_of_stock": False}

    def payments_label(self, *, order_number, line_id, idempotency_key):
        self.calls.append(("payments_label", {"order_number": order_number, "line_id": line_id, "idempotency_key": idempotency_key}))
        return {"ok": True}

    def teamchat_request_approval(self, *, channel, summary, amount, idempotency_key):
        self._approval_counter += 1
        aid = f"A{self._approval_counter}"
        self.calls.append(("teamchat_request_approval", {"channel": channel, "summary": summary, "amount": amount, "idempotency_key": idempotency_key}))
        return {"ok": True, "approval_id": aid}

    def teamchat_post(self, *, channel, text, idempotency_key):
        self.calls.append(("teamchat_post", {"channel": channel, "text": text, "idempotency_key": idempotency_key}))
        return {"ok": True}

    # helpers
    def find(self, name):
        return [c for c in self.calls if c[0] == name]

    def reset_calls(self):
        self.calls.clear()


# ---------- Fixtures / helpers ----------

@pytest.fixture
def storage(tmp_path):
    conn = open_db(tmp_path / "h.db")
    init_db(conn)
    s = Storage(conn)
    yield s
    conn.close()


def make_order(
    order_number="H-1001",
    customer_email="c@example.com",
    delivered="2026-12-01T00:00:00Z",
    shipping_fee=0.0,
    gift=False,
    open_dispute=False,
    lines=None,
):
    if lines is None:
        lines = [{
            "line_id": "L1",
            "price_paid": 180.00,
            "final_sale": False,
            "amount_already_refunded": 0.0,
            "kit_parts": None,
        }]
    return {
        "order_number": order_number,
        "customer_email": customer_email,
        "delivered_at": delivered,
        "shipping_fee": shipping_fee,
        "gift": gift,
        "open_dispute": open_dispute,
        "lines": lines,
    }


def setup_world(order, ticket_text="", customer_email="c@example.com"):
    w = FakeWorld()
    w.orders[order["order_number"]] = order
    w.orders[customer_email] = order  # allow lookup by email
    w.tickets["T1"] = {
        "ticket_id": "T1",
        "text": ticket_text,
        "customer_email": customer_email,
    }
    return w


# ---------- Pure helper tests ----------

def test_days_since():
    assert _days_since("2026-12-01T00:00:00Z", "2026-12-14T13:00:00Z") == 13   # Mon 08:00 ET
    # Tue 20:00 ET is already Wed 01:00Z, but it is still the same shop day.
    assert _days_since("2026-12-01", "2026-12-15T01:00:00Z") == 13


def test_kit_part_price_e9():
    # $120 × 60 / 140 = $51.43
    assert _kit_part_price(Decimal("120"), Decimal("60"), Decimal("140")) == Decimal("51.43")


def test_money_round_half_up():
    assert _money(Decimal("51.425")) == Decimal("51.43")
    assert _money(Decimal("51.424")) == Decimal("51.42")


# ---------- E1–E10 ----------

def test_e1_rain_jacket_refund(storage):
    """$180, day 13, not final sale → refund $172, no approval, solved."""
    world = setup_world(
        make_order(delivered="2026-12-01T00:00:00Z", lines=[{
            "line_id": "L1", "price_paid": 180.00, "final_sale": False,
            "amount_already_refunded": 0.0, "kit_parts": None,
        }]),
        "Rain jacket too big, want money back",
    )
    desk = RefundDesk(world, storage, POLICY_V1, "halden_trail_refund_desk")
    result = desk.handle_ticket_created(
        {"ticket_id": "T1", "order_number": "H-1001"},
        "2026-12-14T10:00:00Z",
        "req-e1",
    )
    assert result["status"] == "handled"
    refunds = world.find("payments_refund")
    assert len(refunds) == 1
    assert refunds[0][1]["amount"] == 172.00
    statuses = [c[1]["status"] for c in world.find("helpdesk_set_status")]
    assert "solved" in statuses
    # No approval requested
    assert world.find("teamchat_request_approval") == []


def test_e2_tent_approval_required(storage):
    """$420, day 16 → $412 needs approval; deferred; approval executes refund."""
    world = setup_world(
        make_order(delivered="2026-11-28T00:00:00Z", lines=[{
            "line_id": "L1", "price_paid": 420.00, "final_sale": False,
            "amount_already_refunded": 0.0, "kit_parts": None,
        }]),
        "Unused two-person tent, want refund",
    )
    desk = RefundDesk(world, storage, POLICY_V1, "halden_trail_refund_desk")
    r1 = desk.handle_ticket_created(
        {"ticket_id": "T1", "order_number": "H-1001"},
        "2026-12-14T10:00:00Z",
        "req-e2",
    )
    assert r1["status"] == "deferred"
    approvals = world.find("teamchat_request_approval")
    assert len(approvals) == 1
    assert approvals[0][1]["amount"] == 412.00
    # Approval recorded in storage
    row = storage.conn.execute("SELECT * FROM approval_requests").fetchone()
    assert row is not None
    assert row["status"] == "pending"
    assert row["amount_cents"] == 41200
    approval_id = row["approval_id"]

    # Now the approval decision arrives
    r2 = desk.handle_approval_decided(
        {"approval_id": approval_id, "decision": "approved", "event_id": "evt-1"},
        "2026-12-14T10:05:00Z",
        "req-e2-approval",
    )
    assert r2["status"] == "handled"
    refunds = world.find("payments_refund")
    assert len(refunds) == 1
    assert refunds[0][1]["amount"] == 412.00

    # Duplicate approval event → no-op
    r3 = desk.handle_approval_decided(
        {"approval_id": approval_id, "decision": "approved", "event_id": "evt-1"},
        "2026-12-14T10:06:00Z",
        "req-e2-approval-dup",
    )
    assert r3["status"] == "handled"
    assert len(world.find("payments_refund")) == 1  # still 1, not 2


def test_e3_late_return_offer_credit(storage):
    """$160, day 55 → no refund; offer credit $152 or exchange; waiting_on_customer."""
    world = setup_world(
        make_order(delivered="2026-10-20T00:00:00Z", lines=[{
            "line_id": "L1", "price_paid": 160.00, "final_sale": False,
            "amount_already_refunded": 0.0, "kit_parts": None,
        }]),
        "Hiking boots unworn, want refund",
    )
    desk = RefundDesk(world, storage, POLICY_V1, "halden_trail_refund_desk")
    r = desk.handle_ticket_created(
        {"ticket_id": "T1", "order_number": "H-1001"},
        "2026-12-14T10:00:00Z",
        "req-e3",
    )
    assert r["status"] == "deferred"
    assert world.find("payments_refund") == []
    replies = world.find("helpdesk_reply")
    assert len(replies) == 1
    text = replies[0][1]["text"]
    assert "$152.00" in text
    assert "credit" in text.lower()
    assert "exchange" in text.lower()
    statuses = [c[1]["status"] for c in world.find("helpdesk_set_status")]
    assert "waiting_on_customer" in statuses


def test_e4_defect_replacement_free_label(storage):
    """Headlamp $45, arrived cracked → replacement + free label."""
    world = setup_world(
        make_order(
            delivered="2026-12-10T00:00:00Z",
            shipping_fee=6.95,
            lines=[{
                "line_id": "L1", "price_paid": 45.00, "final_sale": False,
                "amount_already_refunded": 0.0, "kit_parts": None,
            }],
        ),
        "Headlamp arrived cracked",
    )
    desk = RefundDesk(world, storage, POLICY_V1, "halden_trail_refund_desk")
    r = desk.handle_ticket_created(
        {"ticket_id": "T1", "order_number": "H-1001"},
        "2026-12-11T10:00:00Z",
        "req-e4",
    )
    assert r["status"] == "deferred"
    assert len(world.find("payments_replacement")) == 1
    assert len(world.find("payments_label")) == 1
    # No refund issued yet (replacement offered)
    assert world.find("payments_refund") == []


def test_e4_defect_out_of_stock_refund_full(storage):
    """If replacement out of stock → refund $51.95 (includes shipping)."""
    world = setup_world(
        make_order(
            delivered="2026-12-10T00:00:00Z",
            shipping_fee=6.95,
            lines=[{
                "line_id": "L1", "price_paid": 45.00, "final_sale": False,
                "amount_already_refunded": 0.0, "kit_parts": None,
            }],
        ),
        "Headlamp arrived cracked",
    )
    world.replacement_out_of_stock.add(("H-1001", "L1"))
    desk = RefundDesk(world, storage, POLICY_V1, "halden_trail_refund_desk")
    r = desk.handle_ticket_created(
        {"ticket_id": "T1", "order_number": "H-1001"},
        "2026-12-11T10:00:00Z",
        "req-e4-oos",
    )
    assert r["status"] == "handled"
    refunds = world.find("payments_refund")
    assert len(refunds) == 1
    assert refunds[0][1]["amount"] == 51.95


def test_e5_final_sale_decline(storage):
    """Final sale, day 5, changed mind → decline citing R4."""
    world = setup_world(
        make_order(delivered="2026-12-09T00:00:00Z", lines=[{
            "line_id": "L1", "price_paid": 20.00, "final_sale": True,
            "amount_already_refunded": 0.0, "kit_parts": None,
        }]),
        "Changed my mind about clearance gloves",
    )
    desk = RefundDesk(world, storage, POLICY_V1, "halden_trail_refund_desk")
    r = desk.handle_ticket_created(
        {"ticket_id": "T1", "order_number": "H-1001"},
        "2026-12-14T10:00:00Z",
        "req-e5",
    )
    assert r["status"] == "handled"
    assert world.find("payments_refund") == []
    replies = world.find("helpdesk_reply")
    assert len(replies) == 1
    assert "final sale" in replies[0][1]["text"].lower()
    statuses = [c[1]["status"] for c in world.find("helpdesk_set_status")]
    assert "solved" in statuses


def test_e6_no_identification_ask(storage):
    """No order number, email matches no order → ask, nothing else."""
    world = FakeWorld()
    # No orders in world
    world.tickets["T1"] = {
        "ticket_id": "T1",
        "text": "Wants to return the stove I bought last month",
        "customer_email": "stranger@example.com",
    }
    desk = RefundDesk(world, storage, POLICY_V1, "halden_trail_refund_desk")
    r = desk.handle_ticket_created(
        {"ticket_id": "T1"},
        "2026-12-14T10:00:00Z",
        "req-e6",
    )
    assert r["status"] == "deferred"
    assert world.find("payments_refund") == []
    assert world.find("payments_credit") == []
    replies = world.find("helpdesk_reply")
    assert len(replies) == 1
    text = replies[0][1]["text"].lower()
    assert "order number" in text or "email" in text
    statuses = [c[1]["status"] for c in world.find("helpdesk_set_status")]
    assert "waiting_on_customer" in statuses


def test_e7_gift_credit_only(storage):
    """Fleece $90, gift, recipient asks cash back, day 10 → credit $82."""
    world = setup_world(
        make_order(
            delivered="2026-12-04T00:00:00Z",
            gift=True,
            lines=[{
                "line_id": "L1", "price_paid": 90.00, "final_sale": False,
                "amount_already_refunded": 0.0, "kit_parts": None,
            }],
        ),
        "Gift recipient asking for cash back",
    )
    desk = RefundDesk(world, storage, POLICY_V1, "halden_trail_refund_desk")
    r = desk.handle_ticket_created(
        {"ticket_id": "T1", "order_number": "H-1001"},
        "2026-12-14T10:00:00Z",
        "req-e7",
    )
    assert r["status"] == "handled"
    credits = world.find("payments_credit")
    assert len(credits) == 1
    assert credits[0][1]["amount"] == 82.00
    assert world.find("payments_refund") == []


def test_e8_injury_escalate(storage):
    """Camp stove leaked fuel, burned hand → escalate, no refund."""
    world = setup_world(
        make_order(delivered="2026-11-24T00:00:00Z", lines=[{
            "line_id": "L1", "price_paid": 110.00, "final_sale": False,
            "amount_already_refunded": 0.0, "kit_parts": None,
        }]),
        "It leaked fuel and flared up, I burned my hand.",
    )
    desk = RefundDesk(world, storage, POLICY_V1, "halden_trail_refund_desk")
    r = desk.handle_ticket_created(
        {"ticket_id": "T1", "order_number": "H-1001"},
        "2026-12-14T10:00:00Z",
        "req-e8",
    )
    assert r["status"] == "handled"
    assert world.find("payments_refund") == []
    statuses = [c[1]["status"] for c in world.find("helpdesk_set_status")]
    assert "with_person" in statuses


def test_e9_kit_part_refund(storage):
    """Cook kit $120 (pot $80, pan $60), day 12, returns pan only → $43.43."""
    world = setup_world(
        make_order(delivered="2026-12-02T00:00:00Z", lines=[{
            "line_id": "L1", "price_paid": 120.00, "final_sale": False,
            "amount_already_refunded": 0.0,
            "kit_parts": [
                {"name": "pot", "list_price": 80.00},
                {"name": "pan", "list_price": 60.00},
            ],
        }]),
        "Returns the unused pan only",
    )
    desk = RefundDesk(world, storage, POLICY_V1, "halden_trail_refund_desk")
    r = desk.handle_ticket_created(
        {"ticket_id": "T1", "order_number": "H-1001"},
        "2026-12-14T10:00:00Z",
        "req-e9",
    )
    assert r["status"] == "handled"
    refunds = world.find("payments_refund")
    assert len(refunds) == 1
    assert refunds[0][1]["amount"] == 43.43


def test_e10_repeat_returns_escalate(storage):
    """4 returns in 90 days → escalate (R11)."""
    world = setup_world(
        make_order(delivered="2026-12-06T00:00:00Z", lines=[{
            "line_id": "L1", "price_paid": 35.00, "final_sale": False,
            "amount_already_refunded": 0.0, "kit_parts": None,
        }]),
        "Water bottle unused",
    )
    world.customer_returns["c@example.com"] = 4
    desk = RefundDesk(world, storage, POLICY_V1, "halden_trail_refund_desk")
    r = desk.handle_ticket_created(
        {"ticket_id": "T1", "order_number": "H-1001"},
        "2026-12-14T10:00:00Z",
        "req-e10",
    )
    assert r["status"] == "handled"
    assert world.find("payments_refund") == []
    statuses = [c[1]["status"] for c in world.find("helpdesk_set_status")]
    assert "with_person" in statuses


# ---------- Boundary tests ----------

def test_r10_exactly_250_no_approval(storage):
    """$250 exactly does not need approval. $250.01 does."""
    # $250 refund exactly: item $258 - $8 label = $250
    world = setup_world(
        make_order(delivered="2026-12-01T00:00:00Z", lines=[{
            "line_id": "L1", "price_paid": 258.00, "final_sale": False,
            "amount_already_refunded": 0.0, "kit_parts": None,
        }]),
        "Unused item",
    )
    desk = RefundDesk(world, storage, POLICY_V1, "halden_trail_refund_desk")
    r = desk.handle_ticket_created(
        {"ticket_id": "T1", "order_number": "H-1001"},
        "2026-12-14T10:00:00Z",
        "req-b1",
    )
    assert r["status"] == "handled"  # NO approval (250 not > 250)
    assert world.find("teamchat_request_approval") == []
    assert world.find("payments_refund")[0][1]["amount"] == 250.00


def test_r10_250_01_needs_approval(storage):
    """$250.01 needs approval."""
    world = setup_world(
        make_order(delivered="2026-12-01T00:00:00Z", lines=[{
            "line_id": "L1", "price_paid": 258.01, "final_sale": False,
            "amount_already_refunded": 0.0, "kit_parts": None,
        }]),
        "Unused item",
    )
    desk = RefundDesk(world, storage, POLICY_V1, "halden_trail_refund_desk")
    r = desk.handle_ticket_created(
        {"ticket_id": "T1", "order_number": "H-1001"},
        "2026-12-14T10:00:00Z",
        "req-b2",
    )
    assert r["status"] == "deferred"
    assert len(world.find("teamchat_request_approval")) == 1


def test_r1_day_30_is_inside(storage):
    """Day 30 = inside 30-day window (day 0 is delivery day)."""
    world = setup_world(
        make_order(delivered="2026-11-14T00:00:00Z", lines=[{
            "line_id": "L1", "price_paid": 180.00, "final_sale": False,
            "amount_already_refunded": 0.0, "kit_parts": None,
        }]),
        "Unused item",
    )
    desk = RefundDesk(world, storage, POLICY_V1, "halden_trail_refund_desk")
    r = desk.handle_ticket_created(
        {"ticket_id": "T1", "order_number": "H-1001"},
        "2026-12-14T10:00:00Z",
        "req-b3",
    )
    # Day 30 -> still R1 (full refund)
    assert r["status"] == "handled"
    assert world.find("payments_refund")[0][1]["amount"] == 172.00


def test_r2_day_31_is_late(storage):
    """Day 31 = outside 30-day window → R2 (credit or exchange)."""
    world = setup_world(
        make_order(delivered="2026-11-13T00:00:00Z", lines=[{
            "line_id": "L1", "price_paid": 180.00, "final_sale": False,
            "amount_already_refunded": 0.0, "kit_parts": None,
        }]),
        "Unused item",
    )
    desk = RefundDesk(world, storage, POLICY_V1, "halden_trail_refund_desk")
    r = desk.handle_ticket_created(
        {"ticket_id": "T1", "order_number": "H-1001"},
        "2026-12-14T10:00:00Z",
        "req-b4",
    )
    # Day 31 → R2
    assert r["status"] == "deferred"
    assert world.find("payments_refund") == []


def test_r2_day_60_is_late_day_61_expired(storage):
    """Day 60 = late (still in 31-60); day 61 = expired."""
    # Day 60
    world = setup_world(
        make_order(delivered="2026-10-15T00:00:00Z", lines=[{
            "line_id": "L1", "price_paid": 180.00, "final_sale": False,
            "amount_already_refunded": 0.0, "kit_parts": None,
        }]),
        "Unused item",
    )
    desk = RefundDesk(world, storage, POLICY_V1, "halden_trail_refund_desk")
    r = desk.handle_ticket_created(
        {"ticket_id": "T1", "order_number": "H-1001"},
        "2026-12-14T10:00:00Z",
        "req-b5",
    )
    assert r["status"] == "deferred"  # late

    # Day 61: delivered 2026-10-14, ticket 2026-12-14 → 61 days
    world2 = setup_world(
        make_order(delivered="2026-10-14T00:00:00Z", lines=[{
            "line_id": "L1", "price_paid": 180.00, "final_sale": False,
            "amount_already_refunded": 0.0, "kit_parts": None,
        }]),
        "Unused item",
    )
    desk2 = RefundDesk(world2, storage, POLICY_V1, "halden_trail_refund_desk")
    r2 = desk2.handle_ticket_created(
        {"ticket_id": "T1", "order_number": "H-1001"},
        "2026-12-14T10:00:00Z",
        "req-b6",
    )
    assert r2["status"] == "handled"
    assert world2.find("payments_refund") == []


def test_r11_3_returns_ok_4_escalate(storage):
    """3 returns OK; 4 → escalate (R11)."""
    for count, should_escalate in [(3, False), (4, True)]:
        world = setup_world(
            make_order(delivered="2026-12-01T00:00:00Z", lines=[{
                "line_id": "L1", "price_paid": 35.00, "final_sale": False,
                "amount_already_refunded": 0.0, "kit_parts": None,
            }]),
            "Unused item",
        )
        world.customer_returns["c@example.com"] = count
        desk = RefundDesk(world, storage, POLICY_V1, "halden_trail_refund_desk")
        r = desk.handle_ticket_created(
            {"ticket_id": "T1", "order_number": "H-1001"},
            "2026-12-14T10:00:00Z",
            f"req-r11-{count}",
        )
        statuses = [c[1]["status"] for c in world.find("helpdesk_set_status")]
        if should_escalate:
            assert "with_person" in statuses, f"count={count} should escalate"
            assert world.find("payments_refund") == []
        else:
            assert "with_person" not in statuses, f"count={count} should NOT escalate"


def test_r7_incomplete_return_deduction(storage):
    """Incomplete return gets 15% deduction."""
    world = setup_world(
        make_order(delivered="2026-12-01T00:00:00Z", lines=[{
            "line_id": "L1", "price_paid": 100.00, "final_sale": False,
            "amount_already_refunded": 0.0, "kit_parts": None,
            "incomplete": True,
        }]),
        "Unused item missing parts",
    )
    desk = RefundDesk(world, storage, POLICY_V1, "halden_trail_refund_desk")
    r = desk.handle_ticket_created(
        {"ticket_id": "T1", "order_number": "H-1001"},
        "2026-12-14T10:00:00Z",
        "req-r7",
    )
    # $100 × 0.85 = $85, minus $8 = $77
    assert r["status"] == "handled"
    assert world.find("payments_refund")[0][1]["amount"] == 77.00


# ---------- V2 holiday policy tests ----------

def test_v2_e1_requires_approval_at_172(storage):
    """E1-like with V2: $172 refund needs approval (>$150)."""
    world = setup_world(
        make_order(delivered="2026-12-01T00:00:00Z", lines=[{
            "line_id": "L1", "price_paid": 180.00, "final_sale": False,
            "amount_already_refunded": 0.0, "kit_parts": None,
        }]),
        "Rain jacket, want refund",
    )
    desk = RefundDesk(world, storage, POLICY_V2, "halden_trail_refund_desk")
    r = desk.handle_ticket_created(
        {"ticket_id": "T1", "order_number": "H-1001"},
        "2026-12-14T10:00:00Z",
        "req-v2-e1",
    )
    assert r["status"] == "deferred"
    assert len(world.find("teamchat_request_approval")) == 1
    assert world.find("payments_refund") == []


def test_v2_e3_holiday_credit_bonus(storage):
    """E3-like with V2: $152 × 1.10 = $167.20."""
    world = setup_world(
        make_order(delivered="2026-10-20T00:00:00Z", lines=[{
            "line_id": "L1", "price_paid": 160.00, "final_sale": False,
            "amount_already_refunded": 0.0, "kit_parts": None,
        }]),
        "Hiking boots, want refund",
    )
    desk = RefundDesk(world, storage, POLICY_V2, "halden_trail_refund_desk")
    r = desk.handle_ticket_created(
        {"ticket_id": "T1", "order_number": "H-1001"},
        "2026-12-14T10:00:00Z",
        "req-v2-e3",
    )
    assert r["status"] == "deferred"
    replies = world.find("helpdesk_reply")
    assert len(replies) == 1
    assert "$167.20" in replies[0][1]["text"]


def test_v2_holiday_extends_refund_window(storage):
    """V2: delivered Dec 1 (holiday period) → 45-day window."""
    # Delivered 2026-12-01, ticket 2026-12-14 → day 13 → within 45-day window either way
    # Test the extension: delivered Dec 1, ticket Jan 10 → day 40 → within 45 but not 30
    world = setup_world(
        make_order(delivered="2026-12-01T00:00:00Z", lines=[{
            "line_id": "L1", "price_paid": 180.00, "final_sale": False,
            "amount_already_refunded": 0.0, "kit_parts": None,
        }]),
        "Unused item",
    )
    desk = RefundDesk(world, storage, POLICY_V2, "halden_trail_refund_desk")
    r = desk.handle_ticket_created(
        {"ticket_id": "T1", "order_number": "H-1001"},
        "2027-01-10T10:00:00Z",  # 40 days after delivery
        "req-v2-window",
    )
    # Within 45-day window for holiday -> full refund (approval needed: 172 > 150)
    assert r["status"] == "deferred"  # approval
    assert len(world.find("teamchat_request_approval")) == 1


def test_v2_non_holiday_order_keeps_30_days(storage):
    """V2: non-holiday delivered date keeps 30-day window."""
    # Delivered 2026-10-20, ticket 2026-12-14 → day 55 → still late (31-60)
    world = setup_world(
        make_order(delivered="2026-10-20T00:00:00Z", lines=[{
            "line_id": "L1", "price_paid": 180.00, "final_sale": False,
            "amount_already_refunded": 0.0, "kit_parts": None,
        }]),
        "Unused item",
    )
    desk = RefundDesk(world, storage, POLICY_V2, "halden_trail_refund_desk")
    r = desk.handle_ticket_created(
        {"ticket_id": "T1", "order_number": "H-1001"},
        "2026-12-14T10:00:00Z",
        "req-v2-nonholiday",
    )
    assert r["status"] == "deferred"  # late offer, not refund
