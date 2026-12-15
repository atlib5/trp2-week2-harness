"""Tests for WorldClient using httpx.MockTransport.

These pin the exact JSON-RPC bytes the client sends — the reconciliation
reference for when Sim Hours opens.
"""

from __future__ import annotations

import json

import httpx
import pytest

from harness.world_client import WorldClient, WorldError

URL = "https://world.example.test/mcp"
FACTORY = "factory-token-xyz"
APP = "app-token-abc"


def make_client(handler) -> WorldClient:
    transport = httpx.MockTransport(handler)
    return WorldClient(URL, FACTORY, APP, transport=transport)


def test_view_sends_expected_bytes():
    seen: dict = {}

    def handler(request: httpx.Request) -> httpx.Response:
        seen["url"] = str(request.url)
        seen["auth"] = request.headers.get("authorization")
        seen["body"] = json.loads(request.content)
        return httpx.Response(
            200,
            json={
                "jsonrpc": "2.0",
                "id": 1,
                "result": {
                    "structuredContent": {
                        "virtual_now": "2026-12-14T06:00:00Z",
                        "personas": [{"id": "rosa"}],
                    }
                },
            },
        )

    with make_client(handler) as c:
        out = c.view()

    assert seen["url"] == URL
    assert seen["auth"] == f"Bearer {FACTORY}"
    assert seen["body"]["method"] == "tools/call"
    assert seen["body"]["params"]["name"] == "view"
    assert seen["body"]["params"]["arguments"] == {}
    assert out["virtual_now"] == "2026-12-14T06:00:00Z"


def test_view_parses_content_text_fallback():
    def handler(request):
        return httpx.Response(
            200,
            json={
                "jsonrpc": "2.0",
                "id": 1,
                "result": {
                    "content": [
                        {"type": "text", "text": json.dumps({"hello": "world"})}
                    ]
                },
            },
        )

    with make_client(handler) as c:
        out = c.view()
    assert out == {"hello": "world"}


def test_ask_person_validates_length():
    def handler(request):
        raise AssertionError("should not be called")

    with make_client(handler) as c:
        with pytest.raises(ValueError):
            c.ask_person("rosa", "x" * 501)


def test_ask_person_sends_persona_and_question():
    seen = {}

    def handler(request):
        seen["body"] = json.loads(request.content)
        return httpx.Response(
            200,
            json={
                "jsonrpc": "2.0",
                "id": 1,
                "result": {"structuredContent": {"answer": "ok"}},
            },
        )

    with make_client(handler) as c:
        c.ask_person("rosa", "What counts as success?")
    assert seen["body"]["params"]["name"] == "ask_person"
    assert seen["body"]["params"]["arguments"] == {
        "persona_id": "rosa",
        "question": "What counts as success?",
    }


def test_app_token_used_for_helpdesk():
    seen = {}

    def handler(request):
        seen["auth"] = request.headers.get("authorization")
        return httpx.Response(
            200,
            json={
                "jsonrpc": "2.0",
                "id": 1,
                "result": {"structuredContent": {"ticket": {}}},
            },
        )

    with make_client(handler) as c:
        c.helpdesk_get_ticket("T1")
    assert seen["auth"] == f"Bearer {APP}"


def test_mark_build_complete_shape():
    seen = {}

    def handler(request):
        seen["body"] = json.loads(request.content)
        return httpx.Response(
            200,
            json={
                "jsonrpc": "2.0",
                "id": 1,
                "result": {"structuredContent": {"ok": True}},
            },
        )

    with make_client(handler) as c:
        c.mark_build_complete(
            "O1",
            product_id="halden_trail_refund_desk",
            version=1,
            repo_url="https://github.com/atlib5/trp2-week2-harness",
            commit_sha="abc1234",
            notes="initial release",
        )
    args = seen["body"]["params"]["arguments"]
    assert args["order_id"] == "O1"
    assert args["release"]["product_id"] == "halden_trail_refund_desk"
    assert args["release"]["version"] == "1.0.0"
    assert args["release"]["commit_sha"] == "abc1234"
    assert args["release"]["notes"] == "initial release"


def test_world_error_raised():
    def handler(request):
        return httpx.Response(
            200,
            json={
                "jsonrpc": "2.0",
                "id": 1,
                "error": {"code": -32000, "message": "boom"},
            },
        )

    with make_client(handler) as c:
        with pytest.raises(WorldError, match="boom"):
            c.view()


def test_http_error_propagates():
    def handler(request):
        return httpx.Response(500, text="server error")

    with make_client(handler) as c:
        with pytest.raises(httpx.HTTPStatusError):
            c.view()


def test_payments_refund_sends_idempotency_key():
    seen = {}

    def handler(request):
        seen["body"] = json.loads(request.content)
        return httpx.Response(
            200,
            json={
                "jsonrpc": "2.0",
                "id": 1,
                "result": {"structuredContent": {"ok": True}},
            },
        )

    with make_client(handler) as c:
        c.payments_refund(
            order_number="H-1001",
            line_id="L1",
            amount=172.00,
            idempotency_key="ticket:T1:line:L1:refund",
        )
    args = seen["body"]["params"]["arguments"]
    assert args["amount"] == 172.0
    assert args["idempotency_key"] == "ticket:T1:line:L1:refund"


def test_teamchat_request_approval_shape():
    seen = {}

    def handler(request):
        seen["body"] = json.loads(request.content)
        return httpx.Response(
            200,
            json={
                "jsonrpc": "2.0",
                "id": 1,
                "result": {"structuredContent": {"approval_id": "A1"}},
            },
        )

    with make_client(handler) as c:
        c.teamchat_request_approval(
            channel="#refund-approvals",
            summary="refund $412 on H-2001",
            amount=412.00,
            idempotency_key="ticket:T2:approval",
        )
    args = seen["body"]["params"]["arguments"]
    assert args["channel"] == "#refund-approvals"
    assert args["amount"] == 412.0
