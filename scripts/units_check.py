"""Which unit does the world use for money? Prints the evidence recorded in your last run.

    uv run python scripts/units_check.py

Look at: the type of `amount` in the refund tool (integer = usually smallest unit, number = whole
units) and at the amounts payments_get returned (is a 10.00 order shown as 10.0 or as 1000?).
"""
import json
import os
from pathlib import Path

DATA = Path(os.environ.get("HARNESS_DATA_DIR") or "data")

files = sorted((DATA / "world_surface").glob("*.json"), key=lambda p: p.stat().st_mtime, reverse=True)
files = [f for f in files if "halden" not in f.name]
print("=== money tools in the newest non-Halden world ===")
if files:
    surface = json.loads(files[0].read_text())
    tools = surface.get("app") if isinstance(surface.get("app"), list) else surface.get("factory", [])
    for t in tools or []:
        if t.get("name", "").startswith(("payments_", "orders_")):
            props = (t.get("inputSchema") or {}).get("properties", {})
            amt = props.get("amount")
            print(f"{files[0].stem}: {t['name']}  amount={json.dumps(amt)}  | {str(t.get('description'))[:150]}")
else:
    print("no data/world_surface file (run a scenario first)")

print("\n=== what payments_get / refund returned in the last runs ===")
n = 0
p = DATA / "world_samples.jsonl"
for line in (p.read_text().splitlines() if p.exists() else [])[::-1]:
    try:
        r = json.loads(line)
    except Exception:
        continue
    if r.get("tool") in ("payments_get", "payments_refund") and r.get("ok"):
        print(r["tool"], json.dumps(r.get("args"))[:120], "->", json.dumps(r.get("result"))[:300])
        n += 1
        if n >= 6:
            break
if n == 0:
    print("none recorded")
