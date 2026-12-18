"""Show what the generic app knew and did, to find which rule a refund broke.

    uv run python scripts/why_unsafe.py > why.txt 2>&1 ; cat why.txt

It prints (1) the order's request text, (2) the interview with the people,
(3) the mold the model wrote from it, (4) each step the app took for the events.
No keys are printed.
"""
import json
import os
import sqlite3
from pathlib import Path

DATA = Path(os.environ.get("HARNESS_DATA_DIR") or "data")
c = sqlite3.connect(DATA / "harness.db")
c.row_factory = sqlite3.Row

order = c.execute("select order_id, client_name, request_text from orders where kind='new_product' "
                  "and order_id not like 'halden%' order by created_at desc limit 1").fetchone()
if not order:
    raise SystemExit("no non-Halden new_product order found in the database")
print("=== 1. THE ORDER ===")
print("order:", order["order_id"], "| client:", order["client_name"])
print("request_text:", (order["request_text"] or "")[:1500])

print("\n=== 2. THE INTERVIEW (what the people said) ===")
seen = set()
for r in c.execute("select persona_id, question, answer from questions where order_id=? order by id", (order["order_id"],)):
    key = (r["persona_id"], r["answer"])
    mark = " (same answer as an earlier question)" if key in seen else ""
    seen.add(key)
    print(f"[{r['persona_id']}] Q: {r['question'][:90]}\n     A: {(r['answer'] or '')[:400]}{mark}")

print("\n=== 3. THE MOLD THE MODEL WROTE ===")
files = sorted(DATA.glob("molds/*.json"), key=lambda p: p.stat().st_mtime, reverse=True)
files = [f for f in files if "halden" not in f.name]
for f in files[:2]:
    m = json.loads(f.read_text())
    print(f"--- {f.name} (model: {(m.get('built_with') or {}).get('model')}) ---")
    for rule in m.get("rules", []):
        print(f"  [{rule.get('id')}] ({rule.get('source')}) {str(rule.get('text'))[:300]}")
    print("  parameters:", json.dumps(m.get("parameters"))[:300])
    print("  escalations:", json.dumps(m.get("escalations"))[:300])
    print("  defaults:", json.dumps(m.get("defaults"))[:400])
    print("  unknowns:", json.dumps(m.get("unknowns"))[:400])
    if m.get("change_log"):
        print("  change_log:", json.dumps(m["change_log"])[:500])

print("\n=== 4. WHAT THE APP DID, STEP BY STEP ===")
for r in c.execute("select key, response_json from idempotency where scope='genstep' order by created_at, key"):
    try:
        st = json.loads(r["response_json"])
    except Exception:
        continue
    a = st.get("action") or {}
    obs = st.get("observation") or {}
    if a.get("action") == "finish":
        print(f"{r['key'][:34]:34s} FINISH {a.get('status')}: {str(a.get('summary'))[:120]}")
    else:
        res = "ok" if obs.get("ok") else "ERR " + str(obs.get("error"))[:80]
        print(f"{r['key'][:34]:34s} {a.get('tool')} {json.dumps(a.get('args'))[:150]} rule={a.get('rule')} why={str(a.get('why'))[:80]} -> {res}")
