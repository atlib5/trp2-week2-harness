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

from .models import version_str
import re as _re
import subprocess as _sp
from pathlib import Path as _Path

_HEX = _re.compile(r"^[0-9a-fA-F]{7,64}$")
_sha_cache: str | None = None


def resolve_commit_sha(value: str | None = None) -> str:
    """Contract needs 7-64 hex chars. Turn "HEAD"/None into the real git sha."""
    global _sha_cache
    if value and _HEX.match(value):
        return value
    if _sha_cache is None:
        try:
            root = _Path(__file__).resolve().parents[2]
            out = _sp.run(["git", "rev-parse", "HEAD"], cwd=root, capture_output=True,
                          text=True, timeout=5).stdout.strip()
            _sha_cache = out if _HEX.match(out) else "0000000"
        except Exception:
            _sha_cache = "0000000"
    return _sha_cache

import contextvars
import contextlib
import json
import os
import threading
import time
from typing import Any, Callable

import httpx


_DEADLINE: contextvars.ContextVar = contextvars.ContextVar("world_deadline", default=None)


@contextlib.contextmanager
def request_deadline(seconds: float):
    """Cap total retry time of every world call made inside this block."""
    tok = _DEADLINE.set(time.monotonic() + seconds)
    try:
        yield
    finally:
        _DEADLINE.reset(tok)


class WorldError(Exception):
    """Raised on world tool error or unexpected response."""


class _Transient(Exception):
    """Internal: a failure worth retrying (503 etc.)."""


class WorldClient:
    def __init__(
        self,
        mcp_url: str,
        factory_token: str,
        app_token: str,
        *,
        timeout: float = 60.0,
        transport: httpx.BaseTransport | None = None,
        retry_budget_s: float = 45.0,
        backoff_base: float = 0.5,
        backoff_cap: float = 5.0,
        sleep: Callable[[float], None] = time.sleep,
    ):
        self.retry_budget_s = retry_budget_s
        self.backoff_base = backoff_base
        self.backoff_cap = backoff_cap
        self._sleep = sleep
        self._id_lock = threading.Lock()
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

    _RETRY_STATUS = {429, 502, 503, 504}

    @staticmethod
    def _is_transient_error(err: Any) -> bool:
        text = str(err).lower()
        return any(k in text for k in ("503", "502", "504", "unavailable", "temporar", "overloaded",
                                       "timed out", "timeout", "gave up after", "connection reset",
                                       "connection refused", "remote protocol"))

    # ---------- recording (to learn the REAL world's shapes) ----------

    _RECORDED_PREFIXES = ("helpdesk_", "payments_", "teamchat_", "policy_",
                          "orders_", "subscription_", "kitchen_", "view",
                          "ask_person", "mark_", "report_")

    def _record(self, name: str, arguments: dict, outcome: Any, ok: bool) -> None:
        """Append a redacted sample of a service call to data/world_samples.jsonl.

        Best effort and size-capped; never raises. Tokens are never written.
        """
        try:
            if not name.startswith(self._RECORDED_PREFIXES):
                return
            from .paths import data_dir
            path = _Path(os.environ.get("HARNESS_SAMPLES") or (data_dir() / "world_samples.jsonl"))
            path.parent.mkdir(parents=True, exist_ok=True)
            if path.exists() and path.stat().st_size > 1_500_000:
                return
            rec = {"tool": name, "args": arguments, "ok": ok,
                   "result": str(outcome)[:6000] if not ok else outcome}
            line = json.dumps(rec, default=str)
            if len(line) > 12000:   # never write a truncated (invalid) JSON line
                rec["result"] = str(rec["result"])[:6000]
                line = json.dumps(rec, default=str)
            with open(path, "a", encoding="utf-8") as f:
                f.write(line + "\n")
        except Exception:
            pass

    def call_tool(self, name: str, arguments: dict[str, Any]) -> Any:
        """Call any live-app tool by name with the app token (generic apps)."""
        return self._call(name, arguments, token=self.app_token)

    def tools_list(self, *, token: str) -> list[dict]:
        """MCP tools/list for one token (what this token may call, with schemas)."""
        resp = self._client.post(
            self.mcp_url,
            json={"jsonrpc": "2.0", "id": 0, "method": "tools/list", "params": {}},
            headers={"Authorization": f"Bearer {token}",
                     "Content-Type": "application/json"},
        )
        resp.raise_for_status()
        return ((resp.json().get("result") or {}).get("tools")) or []

    def _call(self, name: str, arguments: dict[str, Any], *, token: str) -> Any:
        try:
            out = self._call_raw(name, arguments, token=token)
        except Exception as e:
            self._record(name, arguments, e, ok=False)
            raise
        self._record(name, arguments, out, ok=True)
        return out

    def _call_raw(self, name: str, arguments: dict[str, Any], *, token: str) -> Any:
        """One world tool call. Retries 502/503/504/429, timeouts and connection
        errors with exponential backoff until retry_budget_s is spent. Safe for
        money calls because every one carries a stable idempotency_key."""
        with self._id_lock:
            msg_id = self._next_id
            self._next_id += 1
        msg = {
            "jsonrpc": "2.0",
            "id": msg_id,
            "method": "tools/call",
            "params": {"name": name, "arguments": arguments},
        }
        waited = 0.0
        attempt = 0
        started = time.monotonic()
        while True:
            try:
                resp = self._client.post(
                    self.mcp_url,
                    json=msg,
                    headers={
                        "Authorization": f"Bearer {token}",
                        "Content-Type": "application/json",
                    },
                )
                if resp.status_code in self._RETRY_STATUS:
                    raise _Transient(f"{name}: HTTP {resp.status_code}")
                resp.raise_for_status()
                data = resp.json()
                if data.get("error"):
                    if self._is_transient_error(data["error"]):
                        raise _Transient(f"{name}: {data['error']}")
                    raise WorldError(f"{name}: {data['error']}")
                payload = self._unwrap(name, self._extract(data.get("result") or {}))
                break
            except (httpx.TransportError, _Transient) as e:
                attempt += 1
                delay = min(self.backoff_cap, self.backoff_base * (2 ** (attempt - 1)))
                dl = _DEADLINE.get()
                limit = self.retry_budget_s if dl is None else min(
                    self.retry_budget_s, max(0.0, dl - started))
                if (time.monotonic() - started) + delay > limit:
                    raise WorldError(
                        f"{name}: gave up after {attempt} attempts: {e}"
                    ) from e
                waited += delay
                self._sleep(delay)
        return payload

    @staticmethod
    def _extract(result: dict) -> Any:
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

    def _unwrap(self, name: str, out: Any) -> Any:
        """The real world answers HTTP 200 for everything and puts the verdict in
        an envelope: {"ok", "data": {"response": ...}, "error": {"code","message"}}.
        A tool error must raise (never look like success); 503-style errors are
        retried with the same idempotency key by the caller's loop."""
        if not (isinstance(out, dict) and "ok" in out and ("data" in out or "error" in out)):
            return out  # plain payload (fake world / older shape)
        err = out.get("error")
        if out.get("ok") is False or err:
            err = err if isinstance(err, dict) else {"message": str(err)}
            text = f"{name}: {err.get('code')}: {err.get('message')}"
            if self._is_transient_error(text):
                raise _Transient(text)
            raise WorldError(text)
        data = out.get("data")
        if isinstance(data, dict) and "response" in data and "tool" in data:
            return data["response"]
        return data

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
            "version": version_str(version),
            "repo_url": repo_url,
            "commit_sha": resolve_commit_sha(commit_sha),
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
            {"order_id": order_id, "version": version_str(version), "commit_sha": resolve_commit_sha(commit_sha)},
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
