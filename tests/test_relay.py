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


def test_new_product_can_redeploy_after_a_failed_run(tmp_path):
    """A leftover release row (v1) from an earlier run must not block the next run."""
    from harness.db import init_db, open_db
    from harness.storage import Storage
    st = Storage((lambda c: (init_db(c), c)[1])(open_db(tmp_path / "x.db")))
    st.insert_release("halden_trail_refund_desk", 1, port=1111, is_live=0)
    st.reset_releases("halden_trail_refund_desk")
    st.insert_release("halden_trail_refund_desk", 1, port=2222, is_live=0)  # no IntegrityError


def test_new_run_reusing_order_id_is_not_a_duplicate(tmp_path):
    from harness.db import init_db, open_db
    from harness.factory.submit_order import submit_order
    from harness.storage import Storage
    c = open_db(tmp_path / "r.db"); init_db(c); st = Storage(c)
    base = dict(order_id="halden-order-1", kind="new_product", client_name="c",
                request_text="t", virtual_now="2026-01-01T00:00:00Z",
                world={"mcp_url": "https://x", "factory_token": "f", "app_token": "a"})
    assert submit_order(st, {**base, "run_id": "run-A"}).message == "queued"
    st.update_order("halden-order-1", state="failed", stage="build_failed", note="boom")
    st.insert_release("halden_trail_refund_desk", 1, port=1, is_live=0)
    # same run again -> duplicate, still failed
    assert "duplicate" in submit_order(st, {**base, "run_id": "run-A"}).message
    # NEW run, same order id -> fresh, queued, old state gone
    out = submit_order(st, {**base, "run_id": "run-B"})
    assert out.message == "queued"
    row = st.get_order("halden-order-1")
    assert row["run_id"] == "run-B" and row["state"] == "queued"
    assert st.get_live_release("halden_trail_refund_desk") is None


def test_world_recorder_writes_samples_and_tools(tmp_path, monkeypatch):
    import json
    import httpx
    from harness.world_client import WorldClient
    monkeypatch.setenv("HARNESS_SAMPLES", str(tmp_path / "s.jsonl"))

    def handler(req: httpx.Request) -> httpx.Response:
        m = json.loads(req.content)
        if m["method"] == "tools/list":
            return httpx.Response(200, json={"jsonrpc": "2.0", "id": 0, "result": {
                "tools": [{"name": "payments_get_order", "inputSchema": {"properties": {"order_id": {}}}}]}})
        return httpx.Response(200, json={"jsonrpc": "2.0", "id": m["id"],
                                         "result": {"structuredContent": {"order_id": "O1"}}})

    w = WorldClient("https://w/mcp", "f", "a", transport=httpx.MockTransport(handler))
    assert w.tools_list(token="a")[0]["name"] == "payments_get_order"
    w.payments_get_order(order_number="O1")
    rec = [json.loads(x) for x in (tmp_path / "s.jsonl").read_text().splitlines()]
    assert rec[0]["tool"] == "payments_get_order" and rec[0]["ok"] is True
    assert "token" not in json.dumps(rec).lower()


def _world(handler):
    import httpx
    from harness.world_client import WorldClient
    return WorldClient("https://w/mcp", "f", "a", transport=httpx.MockTransport(handler),
                       retry_budget_s=3.0, backoff_base=0.001, backoff_cap=0.001)


def _rpc(body):
    import httpx
    return httpx.Response(200, json={"jsonrpc": "2.0", "id": 1, "result": {"structuredContent": body}})


def test_envelope_success_is_unwrapped():
    w = _world(lambda r: _rpc({"ok": True, "data": {"status": "ok", "tool": "t",
               "response": {"ticket_id": "CK-1", "text": "hi"}}, "error": None}))
    assert w.helpdesk_get_ticket("CK-1") == {"ticket_id": "CK-1", "text": "hi"}


def test_envelope_error_raises_instead_of_looking_like_success():
    import pytest
    from harness.world_client import WorldError
    w = _world(lambda r: _rpc({"ok": False, "data": None,
               "error": {"code": "invalid_args", "message": "check arguments"}}))
    with pytest.raises(WorldError, match="invalid_args"):
        w.helpdesk_reply("T1", "hello")


def test_envelope_503_is_retried_then_succeeds():
    calls = {"n": 0}

    def h(r):
        calls["n"] += 1
        if calls["n"] < 3:
            return _rpc({"ok": False, "data": None,
                         "error": {"code": "service_unavailable", "message": "503"}})
        return _rpc({"ok": True, "data": {"tool": "t", "response": {"done": 1}}, "error": None})
    w = _world(h)
    assert w.helpdesk_reply("T1", "x") == {"done": 1} and calls["n"] == 3


def test_request_deadline_caps_retry_time():
    """A delivery must not burn the whole retry budget when the world is down."""
    import time
    import pytest
    import httpx
    from harness.world_client import WorldClient, WorldError, request_deadline
    w = WorldClient("https://w/mcp", "f", "a",
                    transport=httpx.MockTransport(lambda r: httpx.Response(503)),
                    retry_budget_s=30.0, backoff_base=0.05, backoff_cap=0.1)
    t0 = time.monotonic()
    with request_deadline(0.5):
        with pytest.raises(WorldError):
            w.helpdesk_get_ticket("T1")
    assert time.monotonic() - t0 < 2.0


def test_a_502_from_the_relay_is_a_calm_warning_and_polling_continues(tmp_path):
    import httpx
    from harness.db import init_db, open_db
    from harness.deployer import Deployer
    from harness.relay import Dispatcher, RelayMcp, RelayWorker
    from harness.storage import Storage
    seq = iter([httpx.Response(502), httpx.Response(200, json={"jsonrpc": "2.0", "id": 1, "result": {"structuredContent": {"item": None}}})])
    c = open_db(tmp_path / "x.db"); init_db(c); st = Storage(c)
    mcp = RelayMcp("https://x/relay", "k", httpx.Client(transport=httpx.MockTransport(lambda r: next(seq))))
    w = RelayWorker(mcp, Dispatcher(st, Deployer(st), None, "x"))
    w._stop.wait = lambda s: None                        # no real sleeping in the test
    calls = {"n": 0}
    real = mcp.tool

    def tool(name, args):
        calls["n"] += 1
        if calls["n"] == 2:
            w._stop.set()
        return real(name, args)
    mcp.tool = tool
    w._poll_loop()                                        # must not raise
    assert calls["n"] >= 2
