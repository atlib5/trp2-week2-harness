"""Records the REAL relay item format and the world's tool schemas. Does not reply."""
import json, os, pathlib, time
import httpx

BASE = os.environ.get("SIMHOURS_RELAY_URL", "https://simhours.10academy.org/api/mcp/relay")
KEY = os.environ["SIMHOURS_RELAY_KEY"]
DURATION = int(os.environ.get("PROBE_SECONDS", "420"))


class Mcp:
    def __init__(self, url, token):
        self.url, self.token, self.sid, self.n = url, token, None, 0
        self.c = httpx.Client(timeout=40)

    def rpc(self, method, params=None, notify=False):
        self.n += 1
        msg = {"jsonrpc": "2.0", "method": method}
        if params is not None:
            msg["params"] = params
        if not notify:
            msg["id"] = self.n
        h = {"Authorization": f"Bearer {self.token}", "Content-Type": "application/json",
             "Accept": "application/json, text/event-stream"}
        if self.sid:
            h["Mcp-Session-Id"] = self.sid
        r = self.c.post(self.url, json=msg, headers=h)
        if "mcp-session-id" in r.headers:
            self.sid = r.headers["mcp-session-id"]
        if notify or not r.content:
            return None
        if "text/event-stream" in r.headers.get("content-type", ""):
            for line in r.text.splitlines():
                if line.startswith("data:"):
                    return json.loads(line[5:].strip())
        return r.json()

    def start(self):
        out = self.rpc("initialize", {"protocolVersion": "2025-03-26", "capabilities": {},
                                      "clientInfo": {"name": "probe", "version": "0"}})
        self.rpc("notifications/initialized", {}, notify=True)
        return out

    def tool(self, name, args):
        out = self.rpc("tools/call", {"name": name, "arguments": args}) or {}
        res = out.get("result", out)
        if isinstance(res, dict) and res.get("structuredContent") is not None:
            return res["structuredContent"]
        try:
            return json.loads(res["content"][0]["text"])
        except Exception:
            return res


def find_world(o):
    if isinstance(o, dict):
        if "mcp_url" in o and "factory_token" in o:
            return o
        for v in o.values():
            w = find_world(v)
            if w:
                return w
    elif isinstance(o, list):
        for v in o:
            w = find_world(v)
            if w:
                return w


relay = Mcp(BASE, KEY)
print("initialize:", json.dumps(relay.start())[:300])
tl = relay.rpc("tools/list") or {}
print("relay tools:", [t["name"] for t in tl.get("result", {}).get("tools", [])])

out = pathlib.Path("probe_out"); out.mkdir(exist_ok=True)
seen_world = False
end = time.time() + DURATION
print(f"listening {DURATION}s -- press Check health / Start run now")
while time.time() < end:
    res = relay.tool("endpoint_inbox_next", {"wait_s": 20})
    item = (res or {}).get("item") if isinstance(res, dict) else None
    if not item:
        print(".", end="", flush=True)
        continue
    print("\nITEM:", json.dumps(item)[:400])
    with open(out / "relay_items.jsonl", "a") as f:
        f.write(json.dumps(item) + "\n")
    w = find_world(item)
    if w and str(w["mcp_url"]).startswith("https://") and not seen_world:
        seen_world = True
        try:
            world = Mcp(w["mcp_url"], w["factory_token"])
            world.start()
            tools = world.rpc("tools/list")
            (out / "world_tools.json").write_text(json.dumps(tools, indent=1))
            (out / "world_view.json").write_text(json.dumps(world.tool("view", {}), indent=1))
            print("saved world_tools.json and world_view.json")
        except Exception as e:
            print("world probe failed:", e)
print("done")
