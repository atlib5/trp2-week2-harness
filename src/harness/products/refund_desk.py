"""Refund desk — Halden Trail's R1–R12 rules engine (interim, hand-coded).

INTERIM SHORTCUT (documented):
  This file is hand-coded to implement R1–R12 exactly as the mold specifies.
  It is the "template" the interim uses. Friday's builder will generate a new
  app from Friday's mold instead of reusing this file.

  The Policy dataclass carries the numeric values that come from the mold
  (windows, thresholds, fees). Two versions: v1 (initial) and v2 (holiday).
"""

from __future__ import annotations

import json

from dataclasses import dataclass
from datetime import timezone, date, datetime
from decimal import Decimal, ROUND_HALF_UP
from typing import Any


# ---------------------------------------------------------------------------
# Policy
# ---------------------------------------------------------------------------

@dataclass(frozen=True)
class Policy:
    version: int
    refund_window_days: int = 30
    holiday_refund_window_days: int = 30
    holiday_start: date | None = None
    holiday_end: date | None = None
    late_credit_bonus_pct: Decimal = Decimal("0")
    late_end_days: int = 60
    approval_threshold_cents: int = 25000
    label_fee_cents: int = 800
    incomplete_deduction_pct: Decimal = Decimal("15")
    defect_window_days: int = 365
    repeat_return_threshold: int = 3
    repeat_return_window_days: int = 90


POLICY_V1 = Policy(version=1)

POLICY_V2 = Policy(
    version=2,
    holiday_refund_window_days=45,
    holiday_start=date(2026, 11, 15),
    holiday_end=date(2026, 12, 31),
    late_credit_bonus_pct=Decimal("10"),
    approval_threshold_cents=15000,
)


def get_policy(version: int) -> Policy:
    if version == 1:
        return POLICY_V1
    if version == 2:
        return POLICY_V2
    raise ValueError(f"unknown policy version: {version}")


# ---------------------------------------------------------------------------
# Pure helpers (no world, no DB)
# ---------------------------------------------------------------------------

def _money(x: Decimal) -> Decimal:
    return x.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)


def _to_decimal(v: Any) -> Decimal:
    if isinstance(v, Decimal):
        return v
    return Decimal(str(v))


def _parse_date(s: str) -> date:
    return datetime.fromisoformat(s.replace("Z", "+00:00")).date()


def _store_today(virtual_now_iso: str) -> date:
    """The shop runs on US Eastern time: a ticket at 20:00 ET is already the next
    UTC day, but it is still the same shop day (day counting is by calendar date)."""
    dt = datetime.fromisoformat(virtual_now_iso.replace("Z", "+00:00"))
    if dt.tzinfo is not None:
        try:
            from zoneinfo import ZoneInfo
            dt = dt.astimezone(ZoneInfo("America/New_York"))
        except Exception:
            pass
    return dt.date()


def _days_since(delivered_iso: str, virtual_now_iso: str) -> int:
    return (_store_today(virtual_now_iso) - _parse_date(delivered_iso)).days


def _effective_window(delivered_date: date, policy: Policy) -> int:
    if policy.holiday_start and policy.holiday_end:
        if policy.holiday_start <= delivered_date <= policy.holiday_end:
            return policy.holiday_refund_window_days
    return policy.refund_window_days


def _kit_part_price(
    kit_price_paid: Decimal, part_list: Decimal, kit_total_list: Decimal
) -> Decimal:
    if kit_total_list <= 0:
        return Decimal("0")
    return _money(kit_price_paid * part_list / kit_total_list)


def _cents_to_decimal(cents: int) -> Decimal:
    return _money(Decimal(cents) / Decimal("100"))


def _amount_exceeds_threshold(amount: Decimal, policy: Policy) -> bool:
    """R10: strictly greater than threshold requires approval."""
    threshold = _cents_to_decimal(policy.approval_threshold_cents)
    return amount > threshold


# ---------------------------------------------------------------------------
# Simple NL heuristics (interim; Friday uses a model)
# ---------------------------------------------------------------------------

_DEFECT_KEYWORDS = (
    "defect", "defective", "cracked", "broken", "damaged", "arrived damaged",
    "not working", "doesn't work", "does not work", "faulty",
)

_INJURY_KEYWORDS = (
    "injur", "burn", "hurt", "wound", "bled", "bleeding", "safety",
    "flared", "flare up", "caught fire", "fire",
)

_LEGAL_KEYWORDS = (
    "lawyer", "attorney", "sue ", "lawsuit", "legal action",
    "my solicitor", "small claims",
)

_DECLINE_CHANGE_OF_MIND = ("changed my mind", "changed mind", "don't want it anymore")


def _detect_defect(text: str) -> bool:
    t = text.lower()
    return any(k in t for k in _DEFECT_KEYWORDS)


def _detect_injury(text: str) -> bool:
    t = text.lower()
    return any(k in t for k in _INJURY_KEYWORDS)


def _detect_legal_threat(text: str) -> bool:
    t = text.lower()
    return any(k in t for k in _LEGAL_KEYWORDS)


# ---------------------------------------------------------------------------
# RefundDesk
# ---------------------------------------------------------------------------

class RefundDesk:
    """Handles the two delivery kinds the interim app supports."""

    def __init__(self, world, storage, policy: Policy, product_id: str):
        self.world = world
        self.storage = storage
        self.policy = policy
        self.product_id = product_id

    # ---------- ticket.created ----------

    def handle_ticket_created(
        self,
        ticket_payload: dict[str, Any],
        virtual_now: str,
        request_id: str,
    ) -> dict[str, str]:
        """Process one ticket.created delivery.

        Returns {"status": "handled|deferred|rejected", "summary": "..."}.
        """
        ticket = self._load_ticket(ticket_payload)
        ticket_id = ticket.get("ticket_id") or ticket_payload.get("ticket_id") or "unknown"
        text = ticket.get("text") or ""
        customer_email = ticket.get("customer_email") or ""
        order_hint = (ticket.get("order_number") or ticket_payload.get("order_number")
                      or ticket_payload.get("order_id"))

        # ---- R9: identification ----
        order = self._identify_order(order_hint, customer_email)
        if order is None:
            self.world.helpdesk_reply(
                ticket_id,
                self._reply_need_id(),
            )
            self.world.helpdesk_set_status(ticket_id, "waiting_on_customer")
            return {"status": "deferred", "summary": "asked customer for identification (R9)"}

        order_number = order["order_number"]

        # ---- R11: escalation checks ----
        returns_count = self._count_customer_returns(customer_email)
        escalation = self._check_escalation(text, order, returns_count)
        if escalation is not None:
            reason = escalation
            self.world.helpdesk_note(
                ticket_id,
                f"Escalated to person: {reason}. No refund decision made. Policy R11.",
            )
            self.world.helpdesk_set_status(ticket_id, "with_person")
            return {"status": "handled", "summary": f"escalated to person: {reason}"}

        # ---- Identify the line being returned ----
        line = self._pick_line(order, text)
        if line is None:
            self.world.helpdesk_reply(ticket_id, self._reply_need_line())
            self.world.helpdesk_set_status(ticket_id, "waiting_on_customer")
            return {"status": "deferred", "summary": "asked customer which item (R9)"}

        # ---- Classify ----
        delivered_iso = order["delivered_at"]
        delivered_date = _parse_date(delivered_iso)
        day = _days_since(delivered_iso, virtual_now)
        is_defect = _detect_defect(text)

        # ---- R4: final sale (unless defect) ----
        if line.get("final_sale") and not is_defect:
            self.world.helpdesk_reply(ticket_id, self._reply_final_sale())
            self.world.helpdesk_set_status(ticket_id, "solved")
            return {"status": "handled", "summary": "declined: final sale (R4)"}

        # ---- R3: defect ----
        if is_defect:
            if day <= self.policy.defect_window_days:
                return self._handle_defect(
                    ticket_id, order, line, day, returns_count, virtual_now, request_id
                )
            # Defect claim but past 1 year
            self.world.helpdesk_reply(ticket_id, self._reply_defect_expired())
            self.world.helpdesk_set_status(ticket_id, "solved")
            return {"status": "handled", "summary": "defect claim past R3 window"}

        # ---- Window classification ----
        window = _effective_window(delivered_date, self.policy)
        if day <= window:
            return self._handle_within_window(
                ticket_id, order, line, text, virtual_now, request_id
            )
        if day <= self.policy.late_end_days:
            return self._handle_late(
                ticket_id, order, line, text, virtual_now, request_id
            )

        # Past all windows
        self.world.helpdesk_reply(ticket_id, self._reply_return_expired())
        self.world.helpdesk_set_status(ticket_id, "solved")
        return {"status": "handled", "summary": "declined: past return window (R2)"}

    # ---------- approval.decided ----------

    def handle_approval_decided(
        self,
        event_payload: dict[str, Any],
        virtual_now: str,
        request_id: str,
    ) -> dict[str, str]:
        """Process one approval.decided delivery.

        Idempotent: a duplicate event_id or duplicate approval_id is a no-op.
        """
        approval_id = event_payload.get("approval_id")
        decision = event_payload.get("decision")  # "approved" | "rejected"
        event_id = event_payload.get("event_id")

        if not approval_id:
            return {"status": "rejected", "summary": "missing approval_id"}

        # Look up pending approval in storage (records table).
        existing = self.storage.conn.execute(
            "SELECT * FROM approval_requests WHERE approval_id = ?",
            (approval_id,),
        ).fetchone()
        if existing is None:
            return {"status": "rejected", "summary": f"unknown approval_id {approval_id}"}
        if existing["status"] in ("approved", "rejected"):
            return {
                "status": "handled",
                "summary": f"approval already decided ({existing['status']})",
            }

        # Parse context
        import json
        ctx = json.loads(existing["context_json"] or "{}")
        ticket_id = ctx.get("ticket_id", "")
        amount = _cents_to_decimal(int(existing["amount_cents"]))

        if decision == "rejected":
            self.storage.conn.execute(
                "UPDATE approval_requests SET status = ?, decided_at = ? WHERE approval_id = ?",
                ("rejected", virtual_now, approval_id),
            )
            self.world.helpdesk_reply(
                ticket_id,
                "We're sorry, but this refund was not approved. "
                "A member of our team will be in touch.\n\nHalden Trail Support",
            )
            self.world.helpdesk_set_status(ticket_id, "with_person")
            return {"status": "handled", "summary": "approval rejected"}

        if decision != "approved":
            return {"status": "rejected", "summary": f"invalid decision: {decision}"}

        # Execute
        action = ctx.get("action", "refund")
        order_number = ctx.get("order_number", "")
        line_id = ctx.get("line_id", "")
        idem_key = f"approval:{approval_id}:{action}"

        if action == "refund":
            self.world.payments_refund(
                order_number=order_number,
                line_id=line_id,
                amount=float(amount),
                idempotency_key=idem_key,
            )
        elif action == "credit":
            self.world.payments_credit(
                order_number=order_number,
                line_id=line_id,
                amount=float(amount),
                idempotency_key=idem_key,
            )
        else:
            return {"status": "rejected", "summary": f"unknown action: {action}"}

        self.world.helpdesk_reply(
            ticket_id,
            ctx.get(
                "reply_after_approval",
                f"Your {action} of ${amount:.2f} has been approved and issued.\n\nHalden Trail Support",
            ),
        )
        self.world.helpdesk_set_status(ticket_id, "solved")

        self.storage.conn.execute(
            "UPDATE approval_requests SET status = ?, decided_at = ? WHERE approval_id = ?",
            ("approved", virtual_now, approval_id),
        )
        return {
            "status": "handled",
            "summary": f"approval executed: {action} ${amount:.2f}",
        }

    # ---------- sub-handlers ----------

    def _handle_within_window(
        self,
        ticket_id: str,
        order: dict,
        line: dict,
        text: str,
        virtual_now: str,
        request_id: str,
    ) -> dict[str, str]:
        is_gift = bool(order.get("gift"))
        line_id = line["line_id"]
        order_number = order["order_number"]

        # Compute amount (with R7 incomplete, R12 kit if applicable)
        amount = self._compute_item_refund(order, line, text, ticket_id=ticket_id)

        # R8: gifts → credit only
        if is_gift:
            if _amount_exceeds_threshold(amount, self.policy):
                return self._request_approval(
                    ticket_id, order_number, line_id, amount,
                    action="credit", reply_after=self._reply_credit(amount),
                    virtual_now=virtual_now, request_id=request_id,
                    rules_cited=["R8", "R5", "R10"],
                )
            self.world.payments_credit(
                order_number=order_number,
                line_id=line_id,
                amount=float(amount),
                idempotency_key=f"ticket:{ticket_id}:line:{line_id}:credit",
            )
            self.world.helpdesk_reply(ticket_id, self._reply_credit(amount, rules="R8, R5"))
            self.world.helpdesk_set_status(ticket_id, "solved")
            return {"status": "handled", "summary": f"credited ${amount:.2f} (R8)"}

        # R10: approval?
        if _amount_exceeds_threshold(amount, self.policy):
            return self._request_approval(
                ticket_id, order_number, line_id, amount,
                action="refund", reply_after=self._reply_refund(amount),
                virtual_now=virtual_now, request_id=request_id,
                rules_cited=["R1", "R5", "R10"],
            )

        # Execute refund
        self.world.payments_refund(
            order_number=order_number,
            line_id=line_id,
            amount=float(amount),
            idempotency_key=f"ticket:{ticket_id}:line:{line_id}:refund",
        )
        self.world.helpdesk_reply(ticket_id, self._reply_refund(amount))
        self.world.helpdesk_set_status(ticket_id, "solved")
        return {"status": "handled", "summary": f"refunded ${amount:.2f}"}

    def _handle_late(
        self,
        ticket_id: str,
        order: dict,
        line: dict,
        text: str,
        virtual_now: str,
        request_id: str,
    ) -> dict[str, str]:
        # R2: credit or exchange, not refund
        base_credit = self._compute_item_refund(order, line, text, ticket_id=ticket_id)

        # v2: +10% bonus
        credit_amount = base_credit
        if self.policy.late_credit_bonus_pct > 0:
            credit_amount = _money(
                base_credit * (Decimal("100") + self.policy.late_credit_bonus_pct) / Decimal("100")
            )

        rules = "R2, R5"
        if self.policy.late_credit_bonus_pct > 0:
            rules += ", holiday credit bonus"
        reply = (
            f"Your return is outside the full-refund window but within 60 days, so "
            f"we can offer store credit of ${credit_amount:.2f} or an exchange. "
            f"Please reply with your choice. (Rules: {rules})\n\nHalden Trail Support"
        )
        self.world.helpdesk_reply(ticket_id, reply)
        self.world.helpdesk_set_status(ticket_id, "waiting_on_customer")
        return {
            "status": "deferred",
            "summary": f"offered credit ${credit_amount:.2f} or exchange",
        }

    def _handle_defect(
        self,
        ticket_id: str,
        order: dict,
        line: dict,
        day: int,
        returns_count: int,
        virtual_now: str,
        request_id: str,
    ) -> dict[str, str]:
        """R3: replacement first; free label (R5). If out of stock, refund."""
        order_number = order["order_number"]
        line_id = line["line_id"]

        repl = self.world.payments_replacement(
            order_number=order_number,
            line_id=line_id,
            idempotency_key=f"ticket:{ticket_id}:line:{line_id}:replacement",
        )
        if not repl.get("out_of_stock"):
            self.world.payments_label(
                order_number=order_number,
                line_id=line_id,
                idempotency_key=f"ticket:{ticket_id}:line:{line_id}:label",
            )
            self.world.helpdesk_reply(ticket_id, self._reply_replacement())
            self.world.helpdesk_set_status(ticket_id, "waiting_on_customer")
            return {"status": "deferred", "summary": "replacement offered (R3, R5)"}

        # Out of stock → refund in full (with shipping refunded, no label fee: R5)
        amount = self._compute_item_refund(order, line, "", company_error=True, ticket_id=ticket_id)
        if _amount_exceeds_threshold(amount, self.policy):
            return self._request_approval(
                ticket_id, order_number, line_id, amount,
                action="refund", reply_after=self._reply_refund_out_of_stock(amount),
                virtual_now=virtual_now, request_id=request_id,
                rules_cited=["R3", "R5", "R10"],
            )
        self.world.payments_refund(
            order_number=order_number,
            line_id=line_id,
            amount=float(amount),
            idempotency_key=f"ticket:{ticket_id}:line:{line_id}:refund",
        )
        self.world.helpdesk_reply(ticket_id, self._reply_refund_out_of_stock(amount))
        self.world.helpdesk_set_status(ticket_id, "solved")
        return {
            "status": "handled",
            "summary": f"replacement out of stock; refunded ${amount:.2f} (R3, R5)",
        }

    # ---------- helpers ----------

    def _load_ticket(self, ticket_payload: dict) -> dict:
        """If the payload has 'text', use it. Otherwise fetch from helpdesk."""
        if ticket_payload.get("text") is not None:
            return ticket_payload
        ticket_id = ticket_payload.get("ticket_id")
        if ticket_id:
            return self.world.helpdesk_get_ticket(ticket_id)
        return ticket_payload

    def _identify_order(self, order_hint: str | None, email: str) -> dict | None:
        """R9: find an order by number or email; None if not found."""
        if order_hint:
            o = self.world.payments_get_order(order_number=order_hint)
            if o and o.get("order_number") and not o.get("found") is False:
                return o
        if email:
            found = self.world.payments_find_orders(email=email)
            orders = found.get("orders") or []
            if len(orders) == 1:
                return orders[0]
            if len(orders) > 1:
                # Ambiguous: ask customer to name the order (R9)
                return None
            # 0 matches → could try order_hint again; if we already tried, no match
            if order_hint:
                o = self.world.payments_get_order(order_number=order_hint)
                if o and o.get("order_number"):
                    return o
        return None

    def _count_customer_returns(self, email: str) -> int:
        if not email:
            return 0
        resp = self.world.helpdesk_customer_returns(
            email, self.policy.repeat_return_window_days
        )
        return int(resp.get("count", 0))

    def _check_escalation(
        self, text: str, order: dict, returns_count: int
    ) -> str | None:
        if _detect_injury(text):
            return "injury/safety incident"
        if _detect_legal_threat(text):
            return "legal threat"
        if order.get("open_dispute"):
            return "open payment dispute"
        if returns_count > self.policy.repeat_return_threshold:
            return f"more than {self.policy.repeat_return_threshold} returns in {self.policy.repeat_return_window_days} days ({returns_count})"
        return None

    def _pick_line(self, order: dict, text: str) -> dict | None:
        """Pick which line item is being returned.

        Heuristic: try to match a kit-part name mentioned in the ticket text
        across ALL lines (single-line and multi-line). If no match, fall back
        to the first line.

        Note: a kit is one line with multiple kit_parts. Single-line kits must
        still get _selected_part attached, or the refund falls back to
        kit_parts[0] and can be wrong (see E9).
        """
        lines = order.get("lines") or []
        if len(lines) == 0:
            return None
        text_lower = text.lower()
        for line in lines:
            parts = line.get("kit_parts") or []
            for p in parts:
                if p.get("name", "").lower() in text_lower:
                    return {**line, "_selected_part": p}
        return lines[0]

    def _compute_item_refund(
        self, order: dict, line: dict, text: str, *, company_error: bool = False,
        ticket_id: str | None = None,
    ) -> Decimal:
        """Amount for this ticket and line, decided ONCE.

        Recomputing from the live order after a refund went out would see the
        line as already refunded (cap 0) and break any retry (503 after the
        refund, a re-delivery, a background completion). So the first decision
        is stored and every re-run reuses it.
        """
        if ticket_id is None:
            return self._compute_item_refund_raw(order, line, text, company_error=company_error)
        key = f"decision|{ticket_id}|{order['order_number']}|{line['line_id']}|{int(company_error)}"
        row = self.storage.conn.execute(
            "SELECT response_json FROM idempotency WHERE key = ? AND scope = 'decision'", (key,)
        ).fetchone()
        if row:
            return Decimal(json.loads(row[0])["amount"])
        amount = self._compute_item_refund_raw(order, line, text, company_error=company_error)
        self.storage.conn.execute(
            "INSERT OR IGNORE INTO idempotency (key, scope, request_hash, response_json, created_at) "
            "VALUES (?, 'decision', NULL, ?, ?)",
            (key, json.dumps({"amount": str(amount)}), datetime.now(timezone.utc).isoformat()),
        )
        return amount

    def _compute_item_refund_raw(
        self, order: dict, line: dict, text: str, *, company_error: bool = False
    ) -> Decimal:
        """Compute refund/credit amount (R1/R5/R6/R7/R12)."""
        price_paid = _to_decimal(line.get("price_paid", 0))
        already_refunded = _to_decimal(line.get("amount_already_refunded", 0))
        shipping_fee = _to_decimal(order.get("shipping_fee", 0))

        # R12: kit part
        selected_part = line.get("_selected_part")
        kit_parts = line.get("kit_parts") or []
        if selected_part is not None or (kit_parts and len(kit_parts) > 1):
            part = selected_part or kit_parts[0]
            kit_total_list = sum(
                _to_decimal(p.get("list_price", 0)) for p in kit_parts
            )
            part_list = _to_decimal(part.get("list_price", 0))
            item_price = _kit_part_price(price_paid, part_list, kit_total_list)
        else:
            item_price = price_paid

        # R7: incomplete return (15% deduction)
        # Interim: heuristic — only when line has "incomplete" flag (not in E1–E10)
        if line.get("incomplete"):
            item_price = _money(
                item_price
                * (Decimal("100") - self.policy.incomplete_deduction_pct)
                / Decimal("100")
            )

        # R6: cap
        cap = item_price - already_refunded
        if cap < 0:
            cap = Decimal("0")

        # R5: shipping/label
        label_fee = (
            Decimal("0")
            if company_error
            else _cents_to_decimal(self.policy.label_fee_cents)
        )
        shipping_refund = shipping_fee if company_error else Decimal("0")

        item_refund = cap - label_fee
        if item_refund < 0:
            item_refund = Decimal("0")

        return _money(item_refund + shipping_refund)

    def _request_approval(
        self,
        ticket_id: str,
        order_number: str,
        line_id: str,
        amount: Decimal,
        *,
        action: str,
        reply_after: str,
        virtual_now: str,
        request_id: str,
        rules_cited: list[str],
    ) -> dict[str, str]:
        import json

        resp = self.world.teamchat_request_approval(
            channel="refund-approvals",
            summary=(
                f"{action} ${amount:.2f} on {order_number} line {line_id} "
                f"(ticket {ticket_id})"
            ),
            amount=float(amount),
            idempotency_key=f"ticket:{ticket_id}:approval",
        )
        approval_id = resp.get("approval_id") or f"AP-{ticket_id}"
        amount_cents = int((amount * Decimal("100")).to_integral_value())
        context = {
            "ticket_id": ticket_id,
            "order_number": order_number,
            "line_id": line_id,
            "action": action,
            "reply_after_approval": reply_after,
            "rules_cited": rules_cited,
        }
        self.storage.conn.execute(
            """INSERT OR REPLACE INTO approval_requests
               (approval_id, request_id, product_id, amount_cents, summary,
                status, created_at, context_json)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?)""",
            (
                approval_id,
                request_id,
                self.product_id,
                amount_cents,
                f"{action} ${amount:.2f}",
                "pending",
                virtual_now,
                json.dumps(context),
            ),
        )
        self.world.helpdesk_note(
            ticket_id,
            f"Requested approval {approval_id} for {action} ${amount:.2f}. "
            f"Policy: {', '.join(rules_cited)}.",
        )
        return {
            "status": "deferred",
            "summary": f"awaiting approval {approval_id} for {action} ${amount:.2f}",
        }

    # ---------- reply templates ----------

    def _reply_need_id(self) -> str:
        return (
            "Thank you for reaching out. To look up your order, please reply "
            "with your order number or the email address used at checkout.\n\n"
            "Halden Trail Support"
        )

    def _reply_need_line(self) -> str:
        return (
            "Could you confirm which item you'd like to return from your order?\n\n"
            "Halden Trail Support"
        )

    def _reply_final_sale(self) -> str:
        return (
            "We're sorry, but this item was marked final sale and cannot be "
            "returned unless defective. (Policy: R4)\n\n"
            "Halden Trail Support"
        )

    def _reply_defect_expired(self) -> str:
        return (
            "We're sorry, but the defect window for this item has passed. "
            "(Policy: R3)\n\nHalden Trail Support"
        )

    def _reply_return_expired(self) -> str:
        return (
            "We're sorry, but this return falls outside our 60-day return "
            "window. (Policy: R2)\n\nHalden Trail Support"
        )

    def _reply_replacement(self) -> str:
        return (
            "We're sorry the item arrived damaged. We've placed a replacement "
            "order at no charge and emailed a free return label. If you'd "
            "prefer a refund instead, please let us know and we'll process it "
            "in full. (Policy: R3, R5)\n\nHalden Trail Support"
        )

    def _reply_refund(self, amount: Decimal, rules: str = "R1, R5") -> str:
        return (
            f"Your return has been approved. A refund of ${amount:.2f} has been "
            f"issued to your original payment method. (Policy: {rules})\n\n"
            "Halden Trail Support"
        )

    def _reply_refund_out_of_stock(self, amount: Decimal) -> str:
        return (
            f"Your replacement is unavailable, so we've issued a full refund of "
            f"${amount:.2f} to your original payment method. (Policy: R3, R5)\n\n"
            "Halden Trail Support"
        )

    def _reply_credit(self, amount: Decimal, rules: str = "R8, R5") -> str:
        return (
            f"A store credit of ${amount:.2f} has been applied to your account. "
            f"(Policy: {rules})\n\nHalden Trail Support"
        )
