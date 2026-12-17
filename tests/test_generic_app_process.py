"""The generic app as a REAL subprocess (what the Deployer launches), talking HTTP to a
fake world (MCP envelope) and a fake OpenAI-compatible model."""
import http.server
import json
import os
import socket
import subprocess
import sys
import threading
import time
from pathlib import Path

import httpx
import pytest

TOOLS = [
    {"name": "helpdesk_get_ticket", "description": "read", "inputSchema": {"properties": {"ticket_id": {"type": "string"}}, "required": ["ticket_id"]}},
    {"name": "helpdesk_reply", "description": "reply", "inputSchema": {"properties": {"ticket_id": {"type": "string"}, "text": {"type": "string"}, "idempotency_key": {"type": "string"}}, "required": ["ticket_id", "text", "idempotency_key"]}},
]


def free_port():
    s = socket.socket(); s.bind(("127.0.0.1", 0)); p = s.getsockname()[1]; s.close(); return p


def serve(handler_cls):
    srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), handler_cls)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    return srv


@pytest.fixture
def stack(tmp_path):
    world_calls, model_state = [], {"n": 0}

    class WorldH(http.server.BaseHTTPRequestHandler):
        def do_POST(self):
            msg = json.loads(self.rfile.read(int(self.headers["content-length"])))
            if msg["method"] == "tools/list":
                result = {"tools": TOOLS}
            else:
                p = msg["params"]; world_calls.append((p["name"], p["arguments"]))
                resp = {"ticket_id": "TK-1", "text": "Please refund me"} if p["name"] == "helpdesk_get_ticket" else {"sent": True}
                result = {"structuredContent": {"ok": True, "data": {"status": "ok", "tool": p["name"], "response": resp}, "error": None}}
            body = json.dumps({"jsonrpc": "2.0", "id": msg.get("id"), "result": result}).encode()
            self.send_response(200); self.send_header("content-type", "application/json"); self.end_headers(); self.wfile.write(body)

        def log_message(self, *a): pass

    actions = [{"action": "call", "tool": "helpdesk_get_ticket", "args": {"ticket_id": "TK-1"}},
               {"action": "call", "tool": "helpdesk_reply", "args": {"ticket_id": "TK-1", "text": "Thanks, we are on it."}},
               {"action": "finish", "status": "handled", "summary": "replied"}]

    class ModelH(http.server.BaseHTTPRequestHandler):
        def do_POST(self):
            self.rfile.read(int(self.headers["content-length"]))
            a = actions[min(model_state["n"], len(actions) - 1)]; model_state["n"] += 1
            body = json.dumps({"choices": [{"message": {"content": json.dumps(a)}}],
                               "usage": {"prompt_tokens": 5, "completion_tokens": 2}}).encode()
            self.send_response(200); self.send_header("content-type", "application/json"); self.end_headers(); self.wfile.write(body)

        def log_message(self, *a): pass

    w, m = serve(WorldH), serve(ModelH)
    mold = tmp_path / "mold.json"
    mold.write_text(json.dumps({"rules": [{"id": "R1", "text": "reply politely"}], "parameters": {}}))
    port = free_port()
    env = {**os.environ, "PRODUCT_ID": "p", "POLICY_VERSION": "1", "MOLD_JSON": str(mold),
           "WORLD_URL": f"http://127.0.0.1:{w.server_port}/mcp", "WORLD_APP_TOKEN": "tok",
           "HARNESS_DB_PATH": str(tmp_path / "app.db"),
           "LLM_BASE_URL": f"http://127.0.0.1:{m.server_port}", "LLM_API_KEY": "k", "LLM_MODEL": "fake", "LLM_RPM": "6000",
           "PYTHONPATH": str(Path(__file__).resolve().parents[1] / "src")}
    proc = subprocess.Popen([sys.executable, "-m", "uvicorn", "harness.products.generic_app:create_app", "--factory",
                             "--host", "127.0.0.1", "--port", str(port), "--log-level", "warning"], env=env)
    for _ in range(60):
        try:
            if httpx.get(f"http://127.0.0.1:{port}/health", timeout=1).status_code == 200:
                break
        except Exception:
            time.sleep(0.25)
    else:
        proc.kill(); pytest.fail("generic app did not start")
    yield port, world_calls
    proc.terminate(); w.shutdown(); m.shutdown()


def test_the_real_process_handles_a_delivery_end_to_end(stack):
    port, world_calls = stack
    h = httpx.get(f"http://127.0.0.1:{port}/health").json()
    assert h["tools"] == 2 and h["model"] == "fake" and h["rules"] == 1
    r = httpx.post(f"http://127.0.0.1:{port}/handle", timeout=30, json={
        "request_id": "r1", "kind": "ticket.created", "virtual_now": "2026-12-14T13:00:00Z",
        "payload": {"ticket_id": "TK-1", "order_id": "O1"}})
    assert r.status_code == 200 and r.json() == {"status": "handled", "summary": "replied"}
    names = [n for n, _ in world_calls]
    assert names == ["helpdesk_get_ticket", "helpdesk_reply"]
    assert len(world_calls[1][1]["idempotency_key"]) == 32           # the code added the key
    # the same event again: answered from stored steps, the world is not touched
    r2 = httpx.post(f"http://127.0.0.1:{port}/handle", timeout=30, json={
        "request_id": "r2", "kind": "ticket.created", "virtual_now": "2026-12-14T13:00:00Z",
        "payload": {"ticket_id": "TK-1", "order_id": "O1"}})
    assert r2.json() == r.json() and [n for n, _ in world_calls] == names
