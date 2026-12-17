"""Translate between the refund desk's internal view and the REAL world.

RefundDesk works in dollars with canonical names (order_number, price_paid,
amount_already_refunded, shipping_fee, delivered_at, open_dispute, ...).
The real Halden world (see the Sim Hours World Viewer) speaks:

  * minor units (US cents) for every amount,
  * order_id (not order_number); payments_find_orders returns order IDS,
  * payments_refund_line / payments_credit_line (or payments_refund / _credit),
  * helpdesk_set_ticket_status (or helpdesk_set_status),
  * an idempotency_key on EVERY write, and a `reason` on money writes,
  * helpdesk_customer_returns(customer, days) by customer id.

Response field names are matched through alias lists. If an order cannot be
understood (no id, no delivery date, no lines, no amounts) we raise
WorldError rather than guess: a wrong guess moves money.
"""

from __future__ import annotations

import hashlib
import logging
from typing import Any

from .world_client import WorldClient, WorldError

log = logging.getLogger(__name__)

REAL_MARKERS = {"payments_refund_line", "payments_credit_line", "helpdesk_set_ticket_status"}


def _first(d: dict, *names: str, default: Any = None) -> Any:
    for n in names:
        if isinstance(d, dict) and d.get(n) not in (None, ""):
            return d[n]
    return default


def _dollars(v: Any) -> float:
    """World minor units -> dollars. None/'' -> 0."""
    if v in (None, ""):
        return 0.0
    if isinstance(v, dict):
        v = _first(v, "amount", "cents", "fee", "value", default=0)
    return round(float(v) / 100.0, 2)


def _cents(amount: float) -> int:
    return int(round(float(amount) * 100))


def _key(*parts: str) -> str:
    return hashlib.sha256("|".join(parts).encode()).hexdigest()[:32]


def _looks_error(res: Any) -> bool:
    if not isinstance(res, dict):
        return False
    if res.get("isError") or res.get("error"):
        return True
    return False


class RealWorld:
    """Same method surface as WorldClient (as used by RefundDesk)."""

    def __init__(self, raw: WorldClient, tool_names: set[str], schemas: dict[str, set[str]]):
        self.raw = raw
        self.names = tool_names
        self.props = schemas
        self._customer_of_order: dict[str, str] = {}
        self._cust_id_of_email: dict[str, str] = {}

    # ---- construction ----
    @staticmethod
    def maybe(raw: WorldClient):
        """RealWorld if the app token's tools look like the real world, else raw."""
        try:
            tools = raw.tools_list(token=raw.app_token)
        except Exception as e:
            log.info("tools/list unavailable (%s); using raw world client", e)
            return raw
        names = {t.get("name") for t in tools if isinstance(t, dict)}
        props = {
            t["name"]: set(((t.get("inputSchema") or {}).get("properties") or {}).keys())
            for t in tools if isinstance(t, dict) and t.get("name")
        }
        real = bool(REAL_MARKERS & names) or "order_id" in props.get("payments_get_order", set())
        log.info("world dialect: %s (%d tools)", "real" if real else "raw", len(names))
        return RealWorld(raw, names, props) if real else raw

    # ---- helpers ----
    def _name(self, *candidates: str) -> str:
        for c in candidates:
            if c in self.names:
                return c
        return candidates[0]

    def _c(self, name: str, args: dict) -> Any:
        return self.raw._call(name, args, token=self.raw.app_token)

    # ---- help desk ----
    def helpdesk_get_ticket(self, ticket_id: str) -> dict:
        raw = self._c("helpdesk_get_ticket", {"ticket_id": ticket_id})
        nested = raw.get("ticket") if isinstance(raw.get("ticket"), dict) else {}
        flat = {**nested, **{k: v for k, v in raw.items() if k != "ticket"}}
        text = raw.get("text") or nested.get("text") or ""   # top-level `text` wins
        cust = _first(flat, "customer_email", "email", "from", "requester_email", "customer")
        cust_id = _first(flat, "customer_id", "customer")
        email = cust if isinstance(cust, str) and "@" in cust else ""
        if isinstance(cust, dict):
            email = _first(cust, "email", default=email)
            cust_id = _first(cust, "id", "customer_id", default=cust_id)
        if email and cust_id and "@" not in str(cust_id):
            self._cust_id_of_email[email.lower()] = str(cust_id)
        return {
            **flat, "ticket_id": raw.get("ticket_id") or ticket_id, "text": text,
            # No email on the ticket? The customer id is just as good a lookup key
            # (payments_find_orders / helpdesk_customer_returns accept either).
            "customer_email": email or (str(cust_id) if cust_id else ""),
            "customer_id": cust_id if cust_id and "@" not in str(cust_id) else None,
            "order_number": _first(flat, "order_id", "order_number", "order"),
        }

    def helpdesk_reply(self, ticket_id: str, text: str) -> dict:
        return self._c("helpdesk_reply", {
            "ticket_id": ticket_id, "text": text,
            "idempotency_key": _key("reply", ticket_id, text)})

    def helpdesk_note(self, ticket_id: str, text: str) -> dict:
        return self._c("helpdesk_note", {
            "ticket_id": ticket_id, "text": text,
            "idempotency_key": _key("note", ticket_id, text)})

    def helpdesk_set_status(self, ticket_id: str, status: str) -> dict:
        return self._c(self._name("helpdesk_set_ticket_status", "helpdesk_set_status"), {
            "ticket_id": ticket_id, "status": status,
            "idempotency_key": _key("status", ticket_id, status)})

    def helpdesk_customer_returns(self, customer_email: str, days: int) -> dict:
        who = self._cust_id_of_email.get((customer_email or "").lower(), customer_email)
        res = self._c("helpdesk_customer_returns", {"customer": who, "days": days})
        if isinstance(res, dict) and isinstance(res.get("count"), int):
            return {"count": res["count"]}
        items = res if isinstance(res, list) else _first(res or {}, "returns", "items", default=[])
        return {"count": len(items) if isinstance(items, list) else 0}

    # ---- payments ----
    def _canon_order(self, raw: dict) -> dict:
        # Real shape: {"order": {id, customer, email, delivered_on, gift,
        #   dispute_open, lines: {"L1": {line_id, paid, list_price, final_sale,
        #   parts, refunded, credited, remaining, ...}}}}  (cents)
        if isinstance(raw.get("order"), dict):
            raw = raw["order"]
        oid = _first(raw, "id", "order_id", "order_number")
        delivered = _first(raw, "delivered_on", "delivered_at", "delivery_date", "delivered")
        raw_lines = _first(raw, "lines", "items", default=[])
        if isinstance(raw_lines, dict):       # keyed by line id
            raw_lines = [{"line_id": k, **v} if isinstance(v, dict) else v
                         for k, v in raw_lines.items()]
        if not oid or not delivered or not isinstance(raw_lines, list) or not raw_lines:
            raise WorldError(f"unrecognised order shape; keys={sorted(raw)[:20]}")
        cust_id = _first(raw, "customer_id", "customer")
        email = _first(raw, "email", "customer_email", default="")
        if isinstance(cust_id, dict):
            email = email or _first(cust_id, "email", default="")
            cust_id = _first(cust_id, "id", "customer_id")
        if isinstance(email, str) and "@" not in email:
            email = ""
        who = str(cust_id) if cust_id else (email or "")
        if who:
            self._customer_of_order[str(oid)] = who
        if email and cust_id:
            self._cust_id_of_email[email.lower()] = str(cust_id)

        ship = _first(raw, "shipping_fee", "shipping", "shipping_paid", "shipping_line",
                      "shipping_cents", default=0)
        lines = []
        for ln in raw_lines:
            paid = _first(ln, "paid", "price_paid", "paid_cents")
            if paid is None:
                raise WorldError(f"unrecognised line shape; keys={sorted(ln)[:20]}")
            parts = []
            for p in _first(ln, "parts", "kit_parts", "kit", default=[]) or []:
                parts.append({**p, "name": _first(p, "name", "title", "sku", "id", default=""),
                              "list_price": _dollars(_first(p, "list_price", "list", default=0))})
            lines.append({
                **ln,
                "line_id": str(_first(ln, "line_id", "id", "sku")),
                "price_paid": _dollars(paid),
                "list_price": _dollars(_first(ln, "list_price", "list", default=0)),
                "amount_already_refunded": _dollars(_first(ln, "refunded", "amount_already_refunded", default=0)),
                "credited": _dollars(_first(ln, "credited", default=0)),
                "remaining": _dollars(_first(ln, "remaining", default=paid)),
                "final_sale": bool(_first(ln, "final_sale", "is_final_sale", default=False)),
                "kit_parts": parts,
            })
        return {
            **raw, "order_number": str(oid), "customer_email": email, "customer_id": who,
            "delivered_at": str(delivered), "shipping_fee": _dollars(ship),
            "gift": bool(_first(raw, "gift", "is_gift", default=False)),
            "open_dispute": bool(_first(raw, "dispute_open", "open_dispute", "dispute", default=False)),
            "lines": lines,
        }

    def payments_get_order(self, *, order_number: str | None = None, email: str | None = None) -> dict:
        if order_number:
            try:
                res = self._c("payments_get_order", {"order_id": order_number})
            except WorldError as e:
                if any(k in str(e).lower() for k in ("not_found", "unknown", "no such", "404")):
                    return {"found": False}
                raise
            if _looks_error(res) or not isinstance(res, dict):
                return {"found": False}
            return self._canon_order(res)
        if email:
            found = self.payments_find_orders(email=email).get("orders") or []
            return found[0] if len(found) == 1 else {"found": False}
        return {"found": False}

    def payments_find_orders(self, *, email: str | None = None, order_number: str | None = None) -> dict:
        res = self._c("payments_find_orders", {"query": email or order_number or ""})
        ids = res if isinstance(res, list) else _first(res or {}, "order_ids", "orders", "ids", default=[])
        orders = []
        for item in ids or []:
            oid = item if isinstance(item, (str, int)) else _first(item, "order_id", "id")
            if oid is None:
                continue
            got = self.payments_get_order(order_number=str(oid))
            if got.get("order_number"):
                orders.append(got)
        return {"orders": orders}

    def _money_write(self, base: str, alt: str, order_number: str, line_id: str,
                     amount: float, key: str, reason: str, extra: dict | None = None) -> Any:
        if _cents(amount) <= 0:     # nothing to pay: never send a zero/negative money call
            log.warning("skipping zero-amount %s on %s/%s", base, order_number, line_id)
            return {"skipped": "amount <= 0"}
        args = {"order_id": order_number, "line_id": line_id, "amount": _cents(amount),
                "reason": reason, "idempotency_key": key, **(extra or {})}
        return self._c(self._name(base, alt), args)

    def payments_refund(self, *, order_number: str, line_id: str, amount: float, idempotency_key: str) -> dict:
        return self._money_write("payments_refund_line", "payments_refund", order_number,
                                 line_id, amount, idempotency_key, "return refund per policy")

    def payments_credit(self, *, order_number: str, line_id: str, amount: float, idempotency_key: str) -> dict:
        who = self._customer_of_order.get(order_number, "")
        return self._money_write("payments_credit_line", "payments_credit", order_number,
                                 line_id, amount, idempotency_key, "store credit per policy",
                                 {"customer": who} if who else None)

    def payments_exchange(self, *, order_number: str, line_id: str, idempotency_key: str) -> dict:
        return self._c("payments_exchange", {"order_id": order_number, "line_id": line_id,
                                             "sku": line_id, "idempotency_key": idempotency_key})

    def payments_replacement(self, *, order_number: str, line_id: str, idempotency_key: str) -> dict:
        try:
            res = self._c("payments_replacement", {"order_id": order_number, "line_id": line_id,
                                                    "idempotency_key": idempotency_key})
        except WorldError as e:
            if "out_of_stock" in str(e).lower():
                return {"out_of_stock": True}
            raise
        if "out_of_stock" in str(res).lower() and _looks_error(res):
            return {"out_of_stock": True}
        return res if isinstance(res, dict) else {"result": res}

    def payments_label(self, *, order_number: str, line_id: str, idempotency_key: str) -> dict:
        return self._c("payments_label", {"order_id": order_number, "line_id": line_id,
                                          "free": True, "idempotency_key": idempotency_key})

    # ---- team chat ----
    def teamchat_request_approval(self, *, channel: str, summary: str, amount: float,
                                  idempotency_key: str) -> dict:
        subject = idempotency_key.split(":")[1] if idempotency_key.startswith("ticket:") else summary[:80]
        res = self._c("teamchat_request_approval", {
            "amount": _cents(amount), "reason": summary, "channel": channel,
            "subject": subject, "idempotency_key": idempotency_key})
        aid = _first(res or {}, "approval_id", "id", "approval")
        return {**(res if isinstance(res, dict) else {}), "approval_id": aid}

    def teamchat_post(self, *, channel: str, text: str, idempotency_key: str) -> dict:
        return self._c("teamchat_post", {"channel": channel, "text": text,
                                         "idempotency_key": idempotency_key})

    def teamchat_get_approval(self, approval_id: str) -> dict:
        return self._c("teamchat_get_approval", {"approval_id": approval_id})

    # anything else (policy_*, ...) passes straight through
    def __getattr__(self, item: str):
        return getattr(self.raw, item)
