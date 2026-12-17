"""Run the harness over the Sim Hours relay (replaces probe_relay.py).

Usage:  uv run python scripts/run_relay.py
Needs SIMHOURS_RELAY_KEY in .env. Leave it running, THEN press Check health.
"""
import atexit
import logging
import os
import subprocess
import sys
import time
from pathlib import Path
from urllib.parse import urlparse

import httpx

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))

from harness.config import Config
from harness.db import init_db, open_db
from harness.deployer import Deployer
from harness.examiner_client import ExaminerClient
from harness.relay import DEFAULT_RELAY_URL, Dispatcher, RelayMcp, RelayWorker
from harness.storage import Storage

logging.basicConfig(level=logging.INFO,
                    format="%(asctime)s %(levelname)s %(name)s: %(message)s")

cfg = Config.from_env()
key = os.environ["SIMHOURS_RELAY_KEY"]
url = os.environ.get("SIMHOURS_RELAY_URL", DEFAULT_RELAY_URL)

conn = open_db(cfg.harness_db_path)
init_db(conn)
storage = Storage(conn)
deployer = Deployer(storage)
examiner = ExaminerClient(os.environ.get("EXAMINER_URL", "http://127.0.0.1:8200"))
disp = Dispatcher(storage, deployer, examiner, str(cfg.harness_db_path))

ROOT = Path(__file__).resolve().parent.parent
examiner_url = os.environ.get("EXAMINER_URL", "http://127.0.0.1:8200")


def _examiner_ok() -> bool:
    try:
        return httpx.get(examiner_url.rstrip("/") + "/health", timeout=1.5).status_code == 200
    except Exception:
        return False


if not _examiner_ok():
    port = urlparse(examiner_url).port or 8200
    logging.info("examiner not running; starting it on port %s", port)
    proc = subprocess.Popen(
        [sys.executable, "-m", "uvicorn", "examiner_app:app", "--host", "127.0.0.1",
         "--port", str(port), "--app-dir", str(ROOT / "docker" / "examiner")],
        stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
    )
    atexit.register(proc.terminate)
    for _ in range(60):
        if _examiner_ok():
            break
        time.sleep(0.5)
    else:
        sys.exit("FATAL: examiner failed to start; builds would fail at the gate")
logging.info("examiner healthy at %s", examiner_url)

try:
    RelayWorker(RelayMcp(url, key), disp).run_forever()
finally:
    deployer.shutdown_all()
