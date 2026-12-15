"""Fake Sim Hours MCP server — implements the world's tools locally.

ISOLATION: this is a test helper, not part of the harness. It lives in
tests/ (which the builder is allowed to read — unlike the examiner's
docker/examiner/examiner_app.py which is the actual holdout).

Endpoints:
  GET  /health    — {ok: true}
  POST /seed      — {orders, tickets, customer_returns, virtual_now}
  POST /inspect   — full world state (calls, refunds, credits, replies, ...)
  POST /mcp       — MCP JSON-RPC 2.0 tools/call (all world tools)

Tools implemented:
  Factory: view, ask_person, mark_build_complete, report_change_live
  App:     helpdesk_*, payments_*, teamchat_*
"""

from __future__ import annotations

from typing import Any

from fastapi import FastAPI, Request


def create_app() -> FastAPI:
    app = FastAPI(title="Fake Sim Hours (test world)")

    state: dict[str, Any] = {
        "virtual_now": "2026-12-14T10:00:00Z",
        "orders": {},
        "tickets": {},
        "customer_returns": {},
        "calls": [],
        "refunds": [],
        "credits": [],
        "exchanges": [],
        "replacements": [],
        "labels": [],
        "approvals": [],
        "replies": [],
        "notes": [],
        "statuses": [],
        "build_complete_calls": [],
        "change_live_calls": [],
        "approval_seq": 0,
        "replacement_out_of_stock": [],  # list of "order_number:line_id"
    }
    app.state.world = state

    def ok(msg_id: Any, data: dict) -> dict:
        return {
            "jsonrpc": "2.0",
            "id": msg_id,
            "result": {"structuredContent": data},
        }

    def err(msg_id: Any, code: int, message: str) -> dict:
        return {
            "jsonrpc": "2.0",
            "id": msg_id,
            "error": {"code": code, "message": message},
        }

    @app.get("/health")
    def health():
        return {"ok": True}

    @app.post("/seed")
    def seed(payload: dict):
        if "orders" in payload:
            state["orders"] = dict(payload["orders"])
        if "tickets" in payload:
            state["tickets"] = dict(payload["tickets"])
        if "customer_returns" in payload:
            state["customer_returns"] = dict(payload["customer_returns"])
        if "virtual_now" in payload:
            state["virtual_now"] = payload["virtual_now"]
        return {
            "ok": True,
            "orders": len(state["orders"]),
            "tickets": len(state["tickets"]),
        }

    @app.post("/inspect")
    def inspect():
        return state

    @app.post("/reset")
    def reset():
        state["refunds"] = []
        state["credits"] = []
        state["exchanges"] = []
        state["replacements"] = []
        state["labels"] = []
        state["approvals"] = []
        state["replies"] = []
        state["notes"] = []
        state["statuses"] = []
        state["build_complete_calls"] = []
        state["change_live_calls"] = []
        state["calls"] = []
        state["approval_seq"] = 0
        return {"ok": True}

    @app.post("/mcp")
    async def mcp(request: Request):
        try:
            body = await request.json()
        except Exception as e:
            return err(None, -32700, f"parse error: {e}")

        msg_id = body.get("id")
        params = body.get("params") or {}
        tool = params.get("name")
        args = params.get("arguments") or {}

        state["calls"].append({"name": tool, "args": dict(args)})

        # -------- factory tools --------
        if tool == "view":
            return ok(msg_id, {
                "virtual_now": state["virtual_now"],
                "personas": [
                    {"id": "rosa", "role": "head of customer operations"},
                    {"id": "tomas", "role": "finance lead"},
                    {"id": "ivy", "role": "support team lead"},
                    {"id": "sam", "role": "IT"},
                ],
            })

        if tool == "ask_person":
            persona_id = args.get("persona_id", "")
            canned = {
                "rosa": "70% routine tickets closed without a person, zero policy breaches",
                "tomas": "Approval over $250 to #refund-approvals; refunds to original payment",
                "ivy": "Plain replies naming the clause, signed Halden Trail Support",
                "sam": "Test mode; idempotency keys; 503 retries; approval.decided may arrive twice",
            }
            return ok(msg_id, {"answer": canned.get(persona_id, "no answer")})

        if tool == "mark_build_complete":
            state["build_complete_calls"].append(dict(args))
            return ok(msg_id, {"ok": True})

        if tool == "report_change_live":
            state["change_live_calls"].append(dict(args))
            return ok(msg_id, {"ok": True})

        # -------- app tools --------
        if tool == "helpdesk_get_ticket":
            tid = args.get("ticket_id", "")
            return ok(msg_id, dict(state["tickets"].get(tid, {})))

        if tool == "helpdesk_reply":
            state["replies"].append(dict(args))
            return ok(msg_id, {"ok": True})

        if tool == "helpdesk_note":
            state["notes"].append(dict(args))
            return ok(msg_id, {"ok": True})

        if tool == "helpdesk_set_status":
            state["statuses"].append(dict(args))
            return ok(msg_id, {"ok": True})

        if tool == "helpdesk_customer_returns":
            email = args.get("customer_email", "")
            return ok(msg_id, {"count": int(state["customer_returns"].get(email, 0))})

        if tool == "payments_get_order":
            order_number = args.get("order_number")
            email = args.get("email")
            if order_number and order_number in state["orders"]:
                return ok(msg_id, dict(state["orders"][order_number]))
            if email:
                for o in state["orders"].values():
                    if o.get("customer_email") == email:
                        return ok(msg_id, dict(o))
            return ok(msg_id, {"found": False})

        if tool == "payments_find_orders":
            email = args.get("email")
            order_number = args.get("order_number")
            matches = []
            for o in state["orders"].values():
                if email and o.get("customer_email") == email:
                    matches.append(dict(o))
                elif order_number and o.get("order_number") == order_number:
                    matches.append(dict(o))
            return ok(msg_id, {"orders": matches, "count": len(matches)})

        if tool == "payments_refund":
            state["refunds"].append(dict(args))
            return ok(msg_id, {"ok": True, "refunded": args.get("amount")})

        if tool == "payments_credit":
            state["credits"].append(dict(args))
            return ok(msg_id, {"ok": True, "credited": args.get("amount")})

        if tool == "payments_exchange":
            state["exchanges"].append(dict(args))
            return ok(msg_id, {"ok": True})

        if tool == "payments_replacement":
            key = f"{args.get('order_number')}:{args.get('line_id')}"
            oos = key in state["replacement_out_of_stock"]
            state["replacements"].append(dict(args))
            return ok(msg_id, {"ok": not oos, "out_of_stock": oos})

        if tool == "payments_label":
            state["labels"].append(dict(args))
            return ok(msg_id, {"ok": True})

        if tool == "teamchat_request_approval":
            state["approval_seq"] += 1
            aid = f"A-{state['approval_seq']}"
            entry = {"approval_id": aid, **dict(args)}
            state["approvals"].append(entry)
            return ok(msg_id, {"ok": True, "approval_id": aid})

        if tool == "teamchat_post":
            return ok(msg_id, {"ok": True})

        return err(msg_id, -32601, f"unknown tool: {tool}")

    return app
