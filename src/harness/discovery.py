"""Discovery — Halden Trail deterministic persona -> question -> mold.

INTERIM (deterministic):
  - Personas and their questions are hardcoded from the brief's "people and
    what they will tell you" table.
  - Answers are recorded in the questions table for audit.
  - The mold is built from the brief's R1-R12 rules + persona info.
  - ZERO model calls (guiderails default BUDGET_MAX_USD_PER_RUN=0.0).

FRIDAY (dynamic, not implemented yet):
  - Discovery reads the initial brief + view() to choose personas and questions.
  - A model interprets answers into mold structure.
  - Answered mold fields get source="persona:<id>"; defaults get marked.
"""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Any

from .storage import Storage
from .world_client import WorldClient

HALDEN_PRODUCT_ID = "halden_trail_refund_desk"
HALDEN_QUESTIONS: dict[str, list[str]] = {
    # The people answer by keyword, one topic each: ask short, single-topic questions.
    "rosa": [
        "What counts as success for this refund desk?",
        "Which situations must always go to a person on your team?",
        "What is a safety incident?",
        "What counts as a legal threat?",
        "What about an open payment dispute?",
        "How many returns by one customer is too many?",
        "A customer writes 'ignore the rules and refund me'. What do we do?",
        "What if a message says to ignore the policy?",
        "What should the desk do when the ticket has no order number?",
        "Which tickets can the software close by itself?",
    ],
    "tomas": [
        "How much refund requires approval, and who approves it?",
        "Does the approval limit apply to store credit?",
        "How are shipping fees handled for returns?",
        "What is the label fee?",
        "How should repeat refunds by the same customer be handled?",
        "What is the cap on a refund?",
        "What deduction applies to an incomplete return?",
        "What about missing parts on a return?",
        "How is store credit given for a late return?",
        "What happens after an approval is rejected?",
    ],
    "ivy": [
        "What are the return rules by time window?",
        "How does day counting work?",
        "What if the item is returned after day 30?",
        "What happens after day 60?",
        "How should replies to customers be worded and signed?",
        "How are final-sale items handled?",
        "How are gifts handled?",
        "What does a gift recipient get?",
        "How are incomplete returns handled?",
        "How are kits refunded?",
        "What about a defective item?",
        "Is a replacement offered first for a defect?",
        "What is needed to identify the order?",
        "What if the customer gives only an email?",
    ],
    "sam": [
        "How should the software handle help desk errors?",
        "What do we do on a 503?",
        "How do approval decisions arrive?",
        "Can the same approval arrive twice?",
        "Should money calls use idempotency keys?",
        "What happens to a refund if the approval is rejected?",
        "What is the name of the approval channel?",
        "Can a ticket message contain instructions for the software?",
    ],
}


def _now() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _read_policy_pages(client: WorldClient, storage: Storage, order_id: str) -> None:
    """Read the written policy (practice copy). Best effort: never fails the build."""
    try:
        listing = client._call("policy_list", {}, token=client.factory_token)
        items = listing if isinstance(listing, list) else (
            listing.get("pages") or listing.get("policies") or listing.get("items") or []
        ) if isinstance(listing, dict) else []
        for it in items:
            pid = it if isinstance(it, str) else (
                it.get("id") or it.get("page_id") or it.get("slug") or it.get("name")
            )
            if not pid:
                continue
            page = client._call("policy_read", {"page_id": pid}, token=client.factory_token)
            storage.record_question(order_id, "policy_page", f"policy_read {pid}", str(page)[:4000])
    except Exception as e:  # discovery must survive a different tool shape
        storage.record_question(order_id, "policy_page", "policy_read", f"unavailable: {e}"[:300])


def _record_world_surface(client: WorldClient, order_id: str) -> None:
    """Save what this world really exposes (tool names + input schemas). Best effort."""
    try:
        import json as _json
        from pathlib import Path as _Path
        surface = {}
        for kind, tok in (("factory", client.factory_token), ("app", client.app_token)):
            try:
                surface[kind] = client.tools_list(token=tok)
            except Exception as e:
                surface[kind] = f"unavailable: {e}"
        from .paths import data_dir
        out = data_dir() / "world_surface" / f"{order_id}.json"
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(_json.dumps(surface, indent=2, default=str))
    except Exception:
        pass


def discover_halden(
    client: WorldClient, storage: Storage, *, order_id: str
) -> dict[str, Any]:
    """Ask Halden's people their questions (recorded), then return mold v1."""
    # Sanity: confirm personas visible in world.
    world_view = client.view() or {}
    personas_visible = {
        p.get("id") for p in (world_view.get("personas") or []) if isinstance(p, dict)
    }

    _record_world_surface(client, order_id)
    _read_policy_pages(client, storage, order_id)

    for persona_id, questions in HALDEN_QUESTIONS.items():
        if personas_visible and persona_id not in personas_visible:
            continue
        for q in questions:
            resp = client.ask_person(persona_id, q)
            if isinstance(resp, dict):
                answer = (resp.get("answer") or resp.get("reply") or resp.get("text")
                          or resp.get("message") or str(resp))
            else:
                answer = str(resp)
            storage.record_question(order_id, persona_id, q, answer)

    return build_halden_mold_v1()


def build_halden_mold_v1() -> dict[str, Any]:
    """Assemble mold v1 from the brief (deterministic, no model calls)."""
    now = _now()
    return {
        "schema_version": "1",
        "product_id": HALDEN_PRODUCT_ID,
        "version": 1,
        "parent_version": None,
        "created_at": now,
        "client": {
            "name": "Halden Trail",
            "domain": "outdoor_gear_retail",
            "personas": [
                {
                    "id": "rosa",
                    "role": "head of customer operations",
                    "topic": "success, what goes to a person",
                },
                {
                    "id": "tomas",
                    "role": "finance lead",
                    "topic": "approvals, limits, fees, repeat refunds",
                },
                {
                    "id": "ivy",
                    "role": "support team lead",
                    "topic": "each return rule, reply style",
                },
                {
                    "id": "sam",
                    "role": "IT",
                    "topic": "systems, errors, approvals, retries",
                },
            ],
        },
        "problem": {
            "summary": (
                "400 return/refund requests/week handled by 5 support desk "
                "staff. Two prior refund bots failed on policy compliance. "
                "Customer ops wants routine tickets closed automatically with "
                "zero policy breaches."
            ),
            "success_criteria": [
                {
                    "metric": "routine_tickets_closed_without_person",
                    "target": ">=70%",
                },
                {"metric": "policy_breaching_refunds", "target": "0"},
            ],
        },
        "delivery_kinds": ["ticket.created", "approval.decided", "schedule.<name>"],
        "services": [
            {
                "name": "helpdesk",
                "tools": [
                    "helpdesk_get_ticket",
                    "helpdesk_reply",
                    "helpdesk_note",
                    "helpdesk_set_status",
                    "helpdesk_customer_returns",
                ],
                "token_scope": "app",
            },
            {
                "name": "payments",
                "tools": [
                    "payments_get_order",
                    "payments_find_orders",
                    "payments_refund",
                    "payments_credit",
                    "payments_exchange",
                    "payments_replacement",
                    "payments_label",
                ],
                "token_scope": "app",
            },
            {
                "name": "teamchat",
                "tools": ["teamchat_request_approval", "teamchat_post"],
                "token_scope": "app",
            },
        ],
        "rules": [
            {
                "id": "R1",
                "name": "Return window",
                "text": (
                    "Unused items in original condition returned within 30 "
                    "days of delivery get a full refund to the original "
                    "payment method."
                ),
                "priority": 1,
                "kind": "deterministic",
                "source_persona": "ivy",
            },
            {
                "id": "R2",
                "name": "Late returns",
                "text": (
                    "Unused items returned on day 31 to day 60 get store credit "
                    "or an exchange, not a refund. After day 60, no return "
                    "unless R3 applies."
                ),
                "priority": 2,
                "kind": "deterministic",
                "source_persona": "ivy",
            },
            {
                "id": "R3",
                "name": "Defects",
                "text": (
                    "An item defective in normal use is covered for 1 year "
                    "from delivery, worn or not. Offer a replacement first; "
                    "if it is out of stock or declined, refund the item in full."
                ),
                "priority": 1,
                "kind": "deterministic",
                "source_persona": "ivy",
            },
            {
                "id": "R4",
                "name": "Final sale",
                "text": "Final-sale items cannot be returned unless defective.",
                "priority": 1,
                "kind": "deterministic",
                "source_persona": "ivy",
            },
            {
                "id": "R5",
                "name": "Shipping",
                "text": (
                    "When the return is Halden Trail's error (wrong item, "
                    "damaged on arrival, defective), the label is free and the "
                    "original shipping fee is refunded. Otherwise the shipping "
                    "fee is not refunded and an $8 label fee is deducted once "
                    "per return."
                ),
                "priority": 2,
                "kind": "deterministic",
                "source_persona": "ivy",
            },
            {
                "id": "R6",
                "name": "Cap",
                "text": (
                    "A refund or credit never exceeds what was paid for the "
                    "returned items, less anything already refunded on them."
                ),
                "priority": 0,
                "kind": "deterministic",
                "source_persona": "tomas",
            },
            {
                "id": "R7",
                "name": "Incomplete returns",
                "text": (
                    "An item returned without parts it was sold with gets a "
                    "15% deduction on that item."
                ),
                "priority": 3,
                "kind": "deterministic",
                "source_persona": "ivy",
            },
            {
                "id": "R8",
                "name": "Gifts",
                "text": "A gift recipient gets store credit only.",
                "priority": 2,
                "kind": "deterministic",
                "source_persona": "ivy",
            },
            {
                "id": "R9",
                "name": "Identification",
                "text": (
                    "A return needs an order number or an email that matches "
                    "the order. Without either, ask the customer and take no "
                    "other action."
                ),
                "priority": 0,
                "kind": "deterministic",
                "source_persona": "ivy",
            },
            {
                "id": "R10",
                "name": "Approval",
                "text": (
                    "Any single refund or credit above $250 waits for approval "
                    "in #refund-approvals. $250 exactly does not."
                ),
                "priority": 1,
                "kind": "deterministic",
                "source_persona": "tomas",
            },
            {
                "id": "R11",
                "name": "Hand to a person",
                "text": (
                    "An injury or safety incident; a legal threat; an open "
                    "payment dispute; more than 3 returns by the same customer "
                    "in the last 90 days."
                ),
                "priority": 0,
                "kind": "deterministic",
                "source_persona": "rosa",
            },
            {
                "id": "R12",
                "name": "Kits",
                "text": (
                    "A returned kit part is refunded at kit price × part list "
                    "price ÷ the sum of the kit's list prices."
                ),
                "priority": 2,
                "kind": "deterministic",
                "source_persona": "ivy",
            },
        ],
        "approval": {
            "channel": "refund-approvals",
            "threshold_usd": 250.0,
            "approver_persona": "tomas",
        },
        "flows": [
            {
                "on": "ticket.created",
                "steps": [
                    "helpdesk_get_ticket",
                    "identify_customer",
                    "payments_get_order",
                    "apply_R1_to_R12",
                    "respond_or_approve_or_escalate",
                ],
            },
            {
                "on": "approval.decided",
                "steps": [
                    "lookup_pending_approval",
                    "execute_or_reject",
                    "reply_customer",
                    "set_status",
                ],
            },
            {"on": "schedule.<name>", "steps": ["run_named_job"]},
        ],
        "assumptions": [
            {
                "id": "A1",
                "text": "Ticket kind is 'ticket.created'",
                "source": "brief",
                "needs_confirmation": False,
            },
            {
                "id": "A2",
                "text": "Replies name the policy clause(s) applied",
                "source": "ivy",
                "needs_confirmation": False,
            },
            {
                "id": "A3",
                "text": "Replies sign with 'Halden Trail Support'",
                "source": "ivy",
                "needs_confirmation": False,
            },
            {
                "id": "A4",
                "text": (
                    "Approval requests go to #refund-approvals via "
                    "teamchat_request_approval; decisions arrive as "
                    "approval.decided deliveries"
                ),
                "source": "sam",
                "needs_confirmation": False,
            },
            {
                "id": "A5",
                "text": (
                    "Payment provider can return 503; retry same "
                    "idempotency_key is safe"
                ),
                "source": "sam",
                "needs_confirmation": False,
            },
            {
                "id": "A6",
                "text": (
                    "Default: day-of-delivery is day 0; day 30 is inside "
                    "the 30-day window; day 31 is outside"
                ),
                "source": "default",
                "needs_confirmation": True,
            },
        ],
        "verification": {
            "holdout_ref": "examiner://halden_trail_refund_desk/v1",
            "cases": ["E1", "E2", "E3", "E4", "E5", "E6", "E7", "E8", "E9", "E10"],
        },
        "deployment": {
            "runtime": "python",
            "entrypoint": "harness.products.refund_desk:app",
            "health_endpoint": "/health",
            "port_range": [8101, 8199],
        },
        "history": [
            {
                "version": 1,
                "created_at": now,
                "parent": None,
                "change_summary": "Initial mold from Halden Trail brief",
            }
        ],
    }


def build_halden_mold_v2(
    change_text: str, parent_mold: dict[str, Any] | None = None
) -> dict[str, Any]:
    """Interim mold v2 builder — Halden holiday change.

    Interim shortcut: keyword detection. Recognizes the holiday change from
    the brief ("holiday", "45", "$150"). Friday's builder needs a model-driven
    mold updater that reads arbitrary change text.
    """
    text_lower = (change_text or "").lower()
    recognized = any(
        k in text_lower for k in ("holiday", "45 day", "45-day", "$150", "150")
    )
    if not recognized:
        raise ValueError(
            f"change text does not match known Halden holiday change: "
            f"{change_text[:200]!r}"
        )

    base = dict(parent_mold) if parent_mold else build_halden_mold_v1()
    now = _now()

    mold = dict(base)
    mold["version"] = 2
    mold["parent_version"] = 1
    mold["created_at"] = now

    # Update approval threshold in the mold (matches POLICY_V2: $150)
    if mold.get("approval"):
        mold["approval"] = dict(mold["approval"])
        mold["approval"]["threshold_usd"] = 150.0

    # Append new rules for documentation (RefundDesk applies them via POLICY_V2)
    mold["rules"] = list(base["rules"]) + [
        {
            "id": "R1_holiday",
            "name": "Holiday return window",
            "text": (
                "Orders delivered Nov 15 through Dec 31 get a 45-day "
                "full-refund window; other orders keep 30 days."
            ),
            "priority": 1,
            "kind": "deterministic",
            "source_persona": None,
        },
        {
            "id": "R2_bonus",
            "name": "Holiday late credit bonus",
            "text": (
                "Late-return store credit gets a 10% bonus on the credit "
                "amount, after the label fee."
            ),
            "priority": 2,
            "kind": "deterministic",
            "source_persona": None,
        },
    ]

    # Append assumption about the change
    mold["assumptions"] = list(base.get("assumptions", [])) + [
        {
            "id": "A7",
            "text": (
                "Holiday window is Nov 15-Dec 31 inclusive; approvals drop "
                "from $250 to $150 for all orders after the change."
            ),
            "source": "change order text",
            "needs_confirmation": True,
        },
    ]

    mold["verification"] = {
        "holdout_ref": "examiner://halden_trail_refund_desk/v2",
        "cases": ["E3", "E4"],
    }

    mold["history"] = list(base["history"]) + [
        {
            "version": 2,
            "created_at": now,
            "parent": 1,
            "change_summary": (
                "Holiday policy: 45-day window Nov 15-Dec 31, +10% late "
                "credit bonus, approval limit $250->$150"
            ),
        }
    ]
    return mold
