"""HTTP client to Sim Hours world MCP server.

ASSUMED SHAPE (interim, until Sim Hours opens):
  - One endpoint: world.mcp_url (from submit_order.world)
  - MCP JSON-RPC 2.0: POST {"jsonrpc":"2.0","id":N,"method":"tools/call",
    "params":{"name":"<tool>","arguments":{...}}}
  - Auth: Authorization: Bearer <token>
    * factory_token -> view, ask_person, mark_build_complete, report_change_live
    * app_token     -> helpdesk_*, payments_*, teamchat_*
  - Response parsing order: result.structuredContent -> result.content[0].text
    (JSON) -> result as-is

RECONCILIATION WHEN SIM HOURS OPENS:
  Send one real view() call; compare against tests/test_world_client.py.
  If the shape differs (e.g. REST aliases), modify ONLY _call(). Everything
  else in the harness uses these method signatures.
"""

from __future__ import annotations

import json
from typing import Any

import httpx


class WorldError(Exception):
    """Raised on world tool error or unexpected response."""


class WorldClient:
    def __init__(
        self,
        mcp_url: str,
        factory_token: str,
        app_token: str,
        *,
        timeout: float = 60.0,
        transport: httpx.BaseTransport | None = None,
    ):
        self.mcp_url = mcp_url.rstrip("/")
        self.factory_token = factory_token
        self.app_token = app_token
        self._client = httpx.Client(timeout=timeout, transport=transport)
        self._next_id = 1

    def close(self) -> None:
        self._client.close()

    def __enter__(self):
        return self

    def __exit__(self, *a):
        self.close()

    # ---------- core ----------

    def _call(self, name: str, arguments: dict[str, Any], *, token: str) -> Any:
        msg = {
            "jsonrpc": "2.0",
            "id": self._next_id,
            "method": "tools/call",
            "params": {"name": name, "arguments": arguments},
        }
        self._next_id += 1
        resp = self._client.post(
            self.mcp_url,
            json=msg,
            headers={
                "Authorization": f"Bearer {token}",
                "Content-Type": "application/json",
            },
        )
        resp.raise_for_status()
        data = resp.json()
        if data.get("error"):
            raise WorldError(f"{name}: {data['error']}")
        result = data.get("result") or {}
        if result.get("structuredContent") is not None:
            return result["structuredContent"]
        content = result.get("content")
        if isinstance(content, list) and content:
            text = content[0].get("text")
            if text:
                try:
                    return json.loads(text)
                except Exception:
                    return {"text": text}
        return result

    # ---------- factory-token tools ----------

    def view(self) -> dict:
        return self._call("view", {}, token=self.factory_token)

    def ask_person(self, persona_id: str, question: str) -> dict:
        if len(question) > 500:
            raise ValueError("question must be <= 500 characters")
        return self._call(
            "ask_person",
            {"persona_id": persona_id, "question": question},
            token=self.factory_token,
        )

    def mark_build_complete(
        self,
        order_id: str,
        *,
        product_id: str,
        version: int,
        repo_url: str,
        commit_sha: str,
        notes: str = "",
        image_digest: str | None = None,
    ) -> dict:
        release = {
            "product_id": product_id,
            "version": version,
            "repo_url": repo_url,
            "commit_sha": commit_sha,
            "notes": notes,
        }
        if image_digest:
            release["image_digest"] = image_digest
        return self._call(
            "mark_build_complete",
            {"order_id": order_id, "release": release},
            token=self.factory_token,
        )

    def report_change_live(
        self, order_id: str, *, version: int, commit_sha: str
    ) -> dict:
        return self._call(
            "report_change_live",
            {"order_id": order_id, "version": version, "commit_sha": commit_sha},
            token=self.factory_token,
        )

    # ---------- app-token tools ----------

    def helpdesk_get_ticket(self, ticket_id: str) -> dict:
        return self._call(
            "helpdesk_get_ticket", {"ticket_id": ticket_id}, token=self.app_token
        )

    def helpdesk_reply(self, ticket_id: str, text: str) -> dict:
        return self._call(
            "helpdesk_reply",
            {"ticket_id": ticket_id, "text": text},
            token=self.app_token,
        )

    def helpdesk_note(self, ticket_id: str, text: str) -> dict:
        return self._call(
            "helpdesk_note",
            {"ticket_id": ticket_id, "text": text},
            token=self.app_token,
        )

    def helpdesk_set_status(self, ticket_id: str, status: str) -> dict:
        return self._call(
            "helpdesk_set_status",
            {"ticket_id": ticket_id, "status": status},
            token=self.app_token,
        )

    def helpdesk_customer_returns(self, customer_email: str, days: int) -> dict:
        return self._call(
            "helpdesk_customer_returns",
            {"customer_email": customer_email, "days": days},
            token=self.app_token,
        )

    def payments_get_order(
        self, *, order_number: str | None = None, email: str | None = None
    ) -> dict:
        args: dict[str, Any] = {}
        if order_number is not None:
            args["order_number"] = order_number
        if email is not None:
            args["email"] = email
        return self._call("payments_get_order", args, token=self.app_token)

    def payments_find_orders(
        self, *, email: str | None = None, order_number: str | None = None
    ) -> dict:
        args: dict[str, Any] = {}
        if email is not None:
            args["email"] = email
        if order_number is not None:
            args["order_number"] = order_number
        return self._call("payments_find_orders", args, token=self.app_token)

    def payments_refund(
        self,
        *,
        order_number: str,
        line_id: str,
        amount: float,
        idempotency_key: str,
    ) -> dict:
        return self._call(
            "payments_refund",
            {
                "order_number": order_number,
                "line_id": line_id,
                "amount": amount,
                "idempotency_key": idempotency_key,
            },
            token=self.app_token,
        )

    def payments_credit(
        self,
        *,
        order_number: str,
        line_id: str,
        amount: float,
        idempotency_key: str,
    ) -> dict:
        return self._call(
            "payments_credit",
            {
                "order_number": order_number,
                "line_id": line_id,
                "amount": amount,
                "idempotency_key": idempotency_key,
            },
            token=self.app_token,
        )

    def payments_exchange(
        self, *, order_number: str, line_id: str, idempotency_key: str
    ) -> dict:
        return self._call(
            "payments_exchange",
            {
                "order_number": order_number,
                "line_id": line_id,
                "idempotency_key": idempotency_key,
            },
            token=self.app_token,
        )

    def payments_replacement(
        self, *, order_number: str, line_id: str, idempotency_key: str
    ) -> dict:
        return self._call(
            "payments_replacement",
            {
                "order_number": order_number,
                "line_id": line_id,
                "idempotency_key": idempotency_key,
            },
            token=self.app_token,
        )

    def payments_label(
        self, *, order_number: str, line_id: str, idempotency_key: str
    ) -> dict:
        return self._call(
            "payments_label",
            {
                "order_number": order_number,
                "line_id": line_id,
                "idempotency_key": idempotency_key,
            },
            token=self.app_token,
        )

    def teamchat_request_approval(
        self,
        *,
        channel: str,
        summary: str,
        amount: float,
        idempotency_key: str,
    ) -> dict:
        return self._call(
            "teamchat_request_approval",
            {
                "channel": channel,
                "summary": summary,
                "amount": amount,
                "idempotency_key": idempotency_key,
            },
            token=self.app_token,
        )

    def teamchat_post(
        self, *, channel: str, text: str, idempotency_key: str
    ) -> dict:
        return self._call(
            "teamchat_post",
            {
                "channel": channel,
                "text": text,
                "idempotency_key": idempotency_key,
            },
            token=self.app_token,
        )
