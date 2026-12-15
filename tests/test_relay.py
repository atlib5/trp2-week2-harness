"""Relay worker: health item must be acked AND answered with describe output."""
import json

import httpx

from harness.db import init_db, open_db
from harness.deployer import Deployer
from harness.relay import Dispatcher, RelayMcp, RelayWorker
from harness.storage import Storage


class FakeRelay:
    def __init__(self, items):
        self.items, self.calls = list(items), []

    def __call__(self, request: httpx.Request) -> httpx.Response:
        msg = json.loads(request.content)
        m, p = msg.get("method"), msg.get("params") or {}
        if m != "tools/call":
            return httpx.Response(200, json={"jsonrpc": "2.0", "id": msg.get("id"), "result": {}},
                                  headers={"mcp-session-id": "s1"})
        name, args = p["name"], p["arguments"]
        self.calls.append((name, args))
        if name == "endpoint_inbox_next":
            out = {"item": self.items.pop(0) if self.items else None}
        elif name == "endpoint_inbox_ack":
            out = {"acked": True}
        else:
            out = {"status": "accepted"}
        return httpx.Response(200, json={"jsonrpc": "2.0", "id": msg["id"],
                                         "result": {"structuredContent": out}})


def _worker(tmp_path, items):
    conn = open_db(tmp_path / "h.db"); init_db(conn)
    st = Storage(conn)
    fake = FakeRelay(items)
    mcp = RelayMcp("https://x/relay", "k", httpx.Client(transport=httpx.MockTransport(fake)))
    return RelayWorker(mcp, Dispatcher(st, Deployer(st), None, "x")), fake


def test_health_acked_and_replied(tmp_path):
    w, fake = _worker(tmp_path, [{"message_id": "m1", "kind": "health", "tool": "describe", "args": {}}])
    item = w.mcp.tool("endpoint_inbox_next", {})["item"]
    w.mcp.tool("endpoint_inbox_ack", {"message_id": "m1"})
    w._process(item)
    reply = [a for n, a in fake.calls if n == "endpoint_reply"][0]
    assert reply["message_id"] == "m1"
    assert reply["output"]["contract_version"] == "1"


def test_duplicate_message_id_taken_once(tmp_path):
    w, _ = _worker(tmp_path, [])
    assert w._take("m1") is True
    assert w._take("m1") is False


def test_unknown_tool_replies_error(tmp_path):
    w, fake = _worker(tmp_path, [])
    w._process({"message_id": "m2", "kind": "call", "tool": "nope", "args": {}})
    reply = [a for n, a in fake.calls if n == "endpoint_reply"][0]
    assert reply["error"]["code"] == "handler_error"


def test_contract_output_shapes():
    from harness.models import DeliverOutput, OrderStatusOutput, SubmitOrderOutput
    s = SubmitOrderOutput(accepted=True, message="queued").model_dump()
    assert "product_id" not in s                      # no nulls
    o = OrderStatusOutput(state="live", release={"version": 1}).model_dump()
    assert o == {"state": "live", "release": "1.0.0"}  # string, not object
    d = DeliverOutput(request_id="r", status="handled", served_by_version=1).model_dump()
    assert d["served_by_version"] == "1.0.0" and "summary" not in d


def test_commit_sha_is_hex_never_HEAD():
    import re
    from harness.world_client import resolve_commit_sha
    assert re.fullmatch(r"[0-9a-f]{7,64}", resolve_commit_sha("HEAD"))
    assert resolve_commit_sha("abc1234") == "abc1234"
