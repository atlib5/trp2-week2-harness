"""One-command diagnostics for a finished (or running) run.

    uv run python scripts/diag.py            # prints everything
    uv run python scripts/diag.py > diag.txt # save it, then paste it to me
"""
import collections
import json
import sqlite3
from pathlib import Path

DB = Path("data/harness.db")
import os
SAMPLES = Path(os.environ.get("HARNESS_DATA_DIR") or "data") / "world_samples.jsonl"

print("=== ORDERS (build / change timeline) ===")
c = sqlite3.connect(DB)
c.row_factory = sqlite3.Row
for r in c.execute("select order_id, kind, state, stage, note, virtual_now, created_at, updated_at from orders order by created_at"):
    print(dict(r))

print("\n=== DELIVERIES by status/summary ===")
for r in c.execute("select status, substr(summary,1,90) s, count(*) n from deliveries group by 1,2 order by n desc"):
    print(f"{r['n']:3d}  {r['status']:9s} {r['s']}")

print("\n=== SLOWEST 12 deliveries (ms) ===")
for r in c.execute("select request_id, kind, status, duration_ms, substr(summary,1,60) s from deliveries order by duration_ms desc limit 12"):
    print(f"{r['duration_ms']:7d}  {r['request_id'][:26]:26s} {r['kind']:16s} {r['status']:9s} {r['s']}")

print("\n=== EVERY ticket (match these ids against the debrief's wrong list) ===")
for r in c.execute("select virtual_now, payload_json, kind, status, served_by_version v, substr(summary,1,80) s from deliveries where kind='ticket.created' order by virtual_now"):
    try:
        tid = json.loads(r["payload_json"]).get("ticket_id")
    except Exception:
        tid = "?"
    print(f"{str(r['virtual_now'])[5:16]:12s} {str(tid):8s} v{r['v']} {r['status']:9s} {r['s']}")

print("\n=== GENERIC APP: what the model did, step by step (scope=genstep) ===")
for r in c.execute("select key, response_json from idempotency where scope='genstep' order by created_at, key"):
    try:
        step = json.loads(r["response_json"])
    except Exception:
        continue
    a = step.get("action") or {}
    obs = step.get("observation") or {}
    if a.get("action") == "finish":
        print(f"{r['key'][:44]:44s} FINISH {a.get('status')}: {str(a.get('summary'))[:110]}")
    else:
        state = "ok" if obs.get("ok") else "ERR " + str(obs.get("error"))[:90]
        print(f"{r['key'][:44]:44s} {a.get('tool')} {json.dumps(a.get('args'))[:70]} rule={a.get('rule')} -> {state}")

print("\n=== WORLD SAMPLES ===")
if not SAMPLES.exists():
    print("no data/world_samples.jsonl")
else:
    errs = collections.Counter()
    first_args = {}
    okeys, lkeys, pkeys = set(), set(), set()
    kit = ship = None
    bad = 0
    for line in SAMPLES.read_text().splitlines():
        try:
            r = json.loads(line)
        except Exception:
            bad += 1
            continue
        if not r.get("ok"):
            errs[(r["tool"], str(r["result"])[:100])] += 1
            first_args.setdefault((r["tool"], str(r["result"])[:100]), r.get("args"))
            continue
        if r["tool"] == "payments_get_order":
            o = (r["result"] or {}).get("order") or {}
            okeys |= set(o)
            for ln in (o.get("lines") or {}).values():
                lkeys |= set(ln)
                if ln.get("parts"):
                    pkeys |= {k for p in ln["parts"] for k in p}
                    kit = kit or ln
            for k in o:
                if "ship" in k.lower() and not ship:
                    ship = {k: o[k]}
    print("order keys:", sorted(okeys))
    print("line keys :", sorted(lkeys))
    print("part keys :", sorted(pkeys))
    print("kit line  :", json.dumps(kit)[:600] if kit else None)
    print("shipping  :", ship)
    print("unparseable sample lines:", bad)
    print("tool errors:")
    for (tool, msg), n in errs.most_common(15):
        print(f"  {n:3d} {tool}: {msg}")
        print(f"        e.g. args={json.dumps(first_args.get((tool, msg)))[:300]}")
