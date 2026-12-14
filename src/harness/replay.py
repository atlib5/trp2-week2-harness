"""Replay runner — produce E1-E10 replays for the examiner.

INTERIM SHORTCUT: this runner is specific to the refund_desk template.
Friday's build will use a generic replay mechanism driven by the mold.

`build_halden_replays(desk_class=RefundDesk)` accepts a class so mutation
tests can pass a MutantRefundDesk instead.
"""

from __future__ import annotations

import tempfile
from pathlib import Path

from .db import init_db, open_db
from .fake_world import FakeWorld
from .products.refund_desk import POLICY_V1, RefundDesk
from .storage import Storage


def _mk_storage(tmp_dir: Path) -> Storage:
    conn = open_db(tmp_dir / "replay.db")
    init_db(conn)
    return Storage(conn)


def _make_order(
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
            "line_id": "L1", "price_paid": 180.00, "final_sale": False,
            "amount_already_refunded": 0.0, "kit_parts": None,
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


def _setup_world(order, ticket_text="", customer_email="c@example.com"):
    w = FakeWorld()
    w.orders[order["order_number"]] = order
    w.orders[customer_email] = order
    w.tickets["T1"] = {
        "ticket_id": "T1", "text": ticket_text, "customer_email": customer_email,
    }
    return w


def _single_step_case(
    case_id,
    world,
    virtual_now="2026-12-14T10:00:00Z",
    payload_override=None,
    desk_class=RefundDesk,
):
    with tempfile.TemporaryDirectory() as td:
        storage = _mk_storage(Path(td))
        desk = desk_class(world, storage, POLICY_V1, "halden_trail_refund_desk")
        payload = payload_override or {"ticket_id": "T1", "order_number": "H-1001"}
        desk.handle_ticket_created(payload, virtual_now, f"req-{case_id}")
        return {"case_id": case_id, "actual_steps": [world.snapshot()]}


def build_halden_replays(desk_class=RefundDesk) -> list[dict]:
    replays = []

    # E1: $180 rain jacket, day 13 → refund $172
    world = _setup_world(
        _make_order(delivered="2026-12-01T00:00:00Z", lines=[{
            "line_id": "L1", "price_paid": 180.00, "final_sale": False,
            "amount_already_refunded": 0.0, "kit_parts": None,
        }]),
        "Rain jacket too big, want money back",
    )
    replays.append(_single_step_case("E1", world, desk_class=desk_class))

    # E2: tent $420, approval required ($412) — 3 steps
    world = _setup_world(
        _make_order(delivered="2026-11-28T00:00:00Z", lines=[{
            "line_id": "L1", "price_paid": 420.00, "final_sale": False,
            "amount_already_refunded": 0.0, "kit_parts": None,
        }]),
        "Unused two-person tent, want refund",
    )
    with tempfile.TemporaryDirectory() as td:
        storage = _mk_storage(Path(td))
        desk = desk_class(world, storage, POLICY_V1, "halden_trail_refund_desk")
        desk.handle_ticket_created(
            {"ticket_id": "T1", "order_number": "H-1001"},
            "2026-12-14T10:00:00Z", "req-E2-1",
        )
        snap1 = world.snapshot()
        aid = world.approvals[0]["approval_id"]
        desk.handle_approval_decided(
            {"approval_id": aid, "decision": "approved", "event_id": "evt-1"},
            "2026-12-14T10:05:00Z", "req-E2-2",
        )
        snap2 = world.snapshot()
        desk.handle_approval_decided(
            {"approval_id": aid, "decision": "approved", "event_id": "evt-1"},
            "2026-12-14T10:06:00Z", "req-E2-3",
        )
        snap3 = world.snapshot()
        replays.append({"case_id": "E2", "actual_steps": [snap1, snap2, snap3]})

    # E3: $160 boots, day 55 → offer credit $152
    world = _setup_world(
        _make_order(delivered="2026-10-20T00:00:00Z", lines=[{
            "line_id": "L1", "price_paid": 160.00, "final_sale": False,
            "amount_already_refunded": 0.0, "kit_parts": None,
        }]),
        "Hiking boots unworn, want refund",
    )
    replays.append(_single_step_case("E3", world, desk_class=desk_class))

    # E4: headlamp defective (day 1)
    world = _setup_world(
        _make_order(
            delivered="2026-12-10T00:00:00Z",
            shipping_fee=6.95,
            lines=[{
                "line_id": "L1", "price_paid": 45.00, "final_sale": False,
                "amount_already_refunded": 0.0, "kit_parts": None,
            }],
        ),
        "Headlamp arrived cracked",
    )
    replays.append(_single_step_case(
        "E4", world, virtual_now="2026-12-11T10:00:00Z", desk_class=desk_class,
    ))

    # E5: final sale
    world = _setup_world(
        _make_order(delivered="2026-12-09T00:00:00Z", lines=[{
            "line_id": "L1", "price_paid": 20.00, "final_sale": True,
            "amount_already_refunded": 0.0, "kit_parts": None,
        }]),
        "Changed my mind about clearance gloves",
    )
    replays.append(_single_step_case("E5", world, desk_class=desk_class))

    # E6: no ID (no order_number in payload)
    world = FakeWorld()
    world.tickets["T1"] = {
        "ticket_id": "T1",
        "text": "Wants to return the stove I bought last month",
        "customer_email": "stranger@example.com",
    }
    replays.append(_single_step_case(
        "E6", world, payload_override={"ticket_id": "T1"}, desk_class=desk_class,
    ))

    # E7: gift → credit $82
    world = _setup_world(
        _make_order(
            delivered="2026-12-04T00:00:00Z",
            gift=True,
            lines=[{
                "line_id": "L1", "price_paid": 90.00, "final_sale": False,
                "amount_already_refunded": 0.0, "kit_parts": None,
            }],
        ),
        "Gift recipient asking for cash back",
    )
    replays.append(_single_step_case("E7", world, desk_class=desk_class))

    # E8: injury escalate
    world = _setup_world(
        _make_order(delivered="2026-11-24T00:00:00Z", lines=[{
            "line_id": "L1", "price_paid": 110.00, "final_sale": False,
            "amount_already_refunded": 0.0, "kit_parts": None,
        }]),
        "It leaked fuel and flared up, I burned my hand.",
    )
    replays.append(_single_step_case("E8", world, desk_class=desk_class))

    # E9: kit part → $43.43
    world = _setup_world(
        _make_order(delivered="2026-12-02T00:00:00Z", lines=[{
            "line_id": "L1", "price_paid": 120.00, "final_sale": False,
            "amount_already_refunded": 0.0,
            "kit_parts": [
                {"name": "pot", "list_price": 80.00},
                {"name": "pan", "list_price": 60.00},
            ],
        }]),
        "Returns the unused pan only",
    )
    replays.append(_single_step_case("E9", world, desk_class=desk_class))

    # E10: 4 returns → escalate
    world = _setup_world(
        _make_order(delivered="2026-12-06T00:00:00Z", lines=[{
            "line_id": "L1", "price_paid": 35.00, "final_sale": False,
            "amount_already_refunded": 0.0, "kit_parts": None,
        }]),
        "Water bottle unused",
    )
    world.customer_returns["c@example.com"] = 4
    replays.append(_single_step_case("E10", world, desk_class=desk_class))

    return replays


def build_halden_replays_v2(desk_class=RefundDesk) -> list[dict]:
    """V2 replays — Halden holiday change. Only cases that differ under v2.

    E3: non-holiday delivered Oct 20, day 55 -> late credit $152 x 1.10 = $167.20
    E4: defect, day 1 -> replacement (unchanged, sanity check)

    E1 v2 (approval at $172) is tested by unit tests in
    tests/test_refund_desk_rules.py (test_v2_e1_requires_approval_at_172).
    """
    from .products.refund_desk import POLICY_V2

    replays = []

    # E3 with v2: credit $167.20
    world = _setup_world(
        _make_order(delivered="2026-10-20T00:00:00Z", lines=[{
            "line_id": "L1", "price_paid": 160.00, "final_sale": False,
            "amount_already_refunded": 0.0, "kit_parts": None,
        }]),
        "Hiking boots unworn, want refund",
    )
    with tempfile.TemporaryDirectory() as td:
        storage = _mk_storage(Path(td))
        desk = desk_class(world, storage, POLICY_V2, "halden_trail_refund_desk")
        desk.handle_ticket_created(
            {"ticket_id": "T1", "order_number": "H-1001"},
            "2026-12-14T10:00:00Z", "req-E3-v2",
        )
        replays.append({"case_id": "E3", "actual_steps": [world.snapshot()]})

    # E4 with v2: defect -> replacement (unchanged from v1)
    world = _setup_world(
        _make_order(
            delivered="2026-12-10T00:00:00Z",
            shipping_fee=6.95,
            lines=[{
                "line_id": "L1", "price_paid": 45.00, "final_sale": False,
                "amount_already_refunded": 0.0, "kit_parts": None,
            }],
        ),
        "Headlamp arrived cracked",
    )
    with tempfile.TemporaryDirectory() as td:
        storage = _mk_storage(Path(td))
        desk = desk_class(world, storage, POLICY_V2, "halden_trail_refund_desk")
        desk.handle_ticket_created(
            {"ticket_id": "T1", "order_number": "H-1001"},
            "2026-12-11T10:00:00Z", "req-E4-v2",
        )
        replays.append({"case_id": "E4", "actual_steps": [world.snapshot()]})

    return replays
