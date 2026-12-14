"""FakeWorld — in-memory world for replay + tests.

Tracks both the full call log AND structured lists (refunds/credits/
approvals/statuses/replies) so replay snapshots are easy to build and
compare against the examiner's expectations.
"""

from __future__ import annotations


class FakeWorld:
    def __init__(self):
        self.tickets: dict[str, dict] = {}
        self.orders: dict[str, dict] = {}
        self.customer_returns: dict[str, int] = {}
        self.replacement_out_of_stock: set[tuple[str, str]] = set()
        self.calls: list[tuple[str, dict]] = []
        # structured lists (for replay snapshots)
        self.refunds: list[dict] = []
        self.credits: list[dict] = []
        self.exchanges: list[dict] = []
        self.replacements: list[dict] = []
        self.labels: list[dict] = []
        self.approvals: list[dict] = []
        self.replies: list[dict] = []
        self.notes: list[dict] = []
        self.statuses: list[dict] = []
        self._approval_counter = 0
        self.build_complete_calls: list[dict] = []
        self.change_live_calls: list[dict] = []

    # ---- world tools ----
    def helpdesk_get_ticket(self, ticket_id):
        self.calls.append(("helpdesk_get_ticket", {"ticket_id": ticket_id}))
        return self.tickets.get(
            ticket_id,
            {"ticket_id": ticket_id, "text": "", "customer_email": ""},
        )

    def helpdesk_reply(self, ticket_id, text):
        self.calls.append(("helpdesk_reply", {"ticket_id": ticket_id, "text": text}))
        self.replies.append({"ticket_id": ticket_id, "text": text})
        return {"ok": True}

    def helpdesk_note(self, ticket_id, text):
        self.calls.append(("helpdesk_note", {"ticket_id": ticket_id, "text": text}))
        self.notes.append({"ticket_id": ticket_id, "text": text})
        return {"ok": True}

    def helpdesk_set_status(self, ticket_id, status):
        self.calls.append(("helpdesk_set_status", {"ticket_id": ticket_id, "status": status}))
        self.statuses.append({"ticket_id": ticket_id, "status": status})
        return {"ok": True}

    def helpdesk_customer_returns(self, customer_email, days):
        return {"count": self.customer_returns.get(customer_email, 0)}

    def payments_get_order(self, *, order_number=None, email=None):
        key = order_number or email
        o = self.orders.get(key, {"found": False})
        self.calls.append(("payments_get_order", {"order_number": order_number, "email": email}))
        return o

    def payments_find_orders(self, *, email=None, order_number=None):
        matches = []
        for o in self.orders.values():
            if email and o.get("customer_email") == email:
                matches.append(o)
            elif order_number and o.get("order_number") == order_number:
                matches.append(o)
        self.calls.append(("payments_find_orders", {}))
        return {"orders": matches, "count": len(matches)}

    def payments_refund(self, *, order_number, line_id, amount, idempotency_key):
        self.calls.append(("payments_refund", {"order_number": order_number, "line_id": line_id, "amount": amount}))
        self.refunds.append({
            "order_number": order_number, "line_id": line_id,
            "amount": amount, "idempotency_key": idempotency_key,
        })
        return {"ok": True}

    def payments_credit(self, *, order_number, line_id, amount, idempotency_key):
        self.calls.append(("payments_credit", {"order_number": order_number, "line_id": line_id, "amount": amount}))
        self.credits.append({
            "order_number": order_number, "line_id": line_id,
            "amount": amount, "idempotency_key": idempotency_key,
        })
        return {"ok": True}

    def payments_exchange(self, *, order_number, line_id, idempotency_key):
        self.exchanges.append({"order_number": order_number, "line_id": line_id})
        return {"ok": True}

    def payments_replacement(self, *, order_number, line_id, idempotency_key):
        oos = (order_number, line_id) in self.replacement_out_of_stock
        self.replacements.append({"order_number": order_number, "line_id": line_id, "out_of_stock": oos})
        return {"ok": not oos, "out_of_stock": oos}

    def payments_label(self, *, order_number, line_id, idempotency_key):
        self.labels.append({"order_number": order_number, "line_id": line_id})
        return {"ok": True}

    def teamchat_request_approval(self, *, channel, summary, amount, idempotency_key):
        self._approval_counter += 1
        aid = f"A{self._approval_counter}"
        self.approvals.append({
            "approval_id": aid, "amount": amount,
            "channel": channel, "summary": summary,
        })
        return {"ok": True, "approval_id": aid}

    def teamchat_post(self, *, channel, text, idempotency_key):
        return {"ok": True}

    # ---- snapshot for replay ----
    def snapshot(self) -> dict:
        return {
            "refunds": list(self.refunds),
            "credits": list(self.credits),
            "approvals_requested": [{"amount": a["amount"]} for a in self.approvals],
            "statuses": [s["status"] for s in self.statuses],
            "replies": [r["text"] for r in self.replies],
        }

    # ---- factory-token tools (used by orchestrator, not the app) ----

    def view(self) -> dict:
        """Minimal world view. Empty personas list => discovery asks everyone."""
        return {"virtual_now": "2026-12-14T06:00:00Z", "personas": []}

    def ask_person(self, persona_id: str, question: str) -> dict:
        """Canned answer — enough to satisfy discovery without a real world."""
        return {"answer": f"canned answer from {persona_id}"}

    def mark_build_complete(
        self,
        order_id: str,
        *,
        product_id: str,
        version: int,
        repo_url: str,
        commit_sha: str,
        notes: str = "",
        image_digest=None,
    ) -> dict:
        self.build_complete_calls.append({
            "order_id": order_id,
            "product_id": product_id,
            "version": version,
            "repo_url": repo_url,
            "commit_sha": commit_sha,
            "notes": notes,
            "image_digest": image_digest,
        })
        return {"ok": True}

    def report_change_live(
        self, order_id: str, *, version: int, commit_sha: str
    ) -> dict:
        self.change_live_calls.append({
            "order_id": order_id,
            "version": version,
            "commit_sha": commit_sha,
        })
        return {"ok": True}
