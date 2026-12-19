"""Live view of a running (or finished) run. Open a SECOND terminal and run:

    uv run python scripts/watch.py          # refreshes every 10 s; Ctrl+C to stop
    uv run python scripts/watch.py --once   # print once and exit

It only reads data/harness.db, so it cannot disturb the run.
"""
import json
import os
import sqlite3
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

DB = Path(os.environ.get("HARNESS_DB_PATH") or "data/harness.db")


def show():
    c = sqlite3.connect(f"file:{DB}?mode=ro", uri=True)
    c.row_factory = sqlite3.Row
    print(f"=== {datetime.now(timezone.utc):%H:%M:%S} UTC  (Ctrl+C to stop) ===")

    print("\nORDERS (new_product must reach live; a change order must reach change_live)")
    for r in c.execute("select order_id, kind, state, stage, note, updated_at from orders order by created_at"):
        flag = "  <-- FAILED" if r["state"] == "failed" else ""
        print(f"  {r['order_id'][:26]:26s} {r['kind']:12s} {r['state']:11s} {str(r['stage']):14s} {r['updated_at']}"
              f"{flag} {str(r['note'] or '')[:100]}")

    rows = c.execute("select status, count(*) n from deliveries group by status").fetchall()
    total = sum(r["n"] for r in rows)
    print(f"\nDELIVERIES answered so far: {total}   " + "  ".join(f"{r['status']}={r['n']}" for r in rows))
    slow = c.execute("select count(*) from deliveries where duration_ms > 30000").fetchone()[0]
    print(f"  slower than 30 s: {slow}   (many of these = the model is too slow)")
    for r in c.execute("select kind, status, duration_ms, substr(summary,1,90) s from deliveries order by received_at desc limit 5"):
        print(f"  {r['kind']:16s} {r['status']:9s} {r['duration_ms']:>6} ms  {r['s']}")

    steps = c.execute("select key, response_json from idempotency where scope='genstep' order by created_at desc limit 400").fetchall()
    errs, last = 0, []
    for r in steps:
        try:
            st = json.loads(r["response_json"])
        except Exception:
            continue
        a, obs = st.get("action") or {}, st.get("observation") or {}
        if a.get("action") != "finish" and not obs.get("ok", True):
            errs += 1
            if len(last) < 4:
                last.append(f"  {r['key'][:30]:30s} {a.get('tool')} -> {str(obs.get('error'))[:90]}")
    print(f"\nMODEL STEPS stored: {len(steps)}   refused/failed steps: {errs}")
    for line in last:
        print(line)
    print("\nHealthy: orders reach live, deliveries keep rising, few failed steps. "
          "Worry if: an order says FAILED, deliveries stop rising for 5+ minutes, or most steps fail.")


if __name__ == "__main__":
    once = "--once" in sys.argv
    while True:
        try:
            if not once:
                print("\033[2J\033[H", end="")
            show()
        except Exception as e:
            print("could not read the database yet:", e)
        if once:
            break
        time.sleep(10)
