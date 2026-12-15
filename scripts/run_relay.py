"""Run the harness over the Sim Hours relay (replaces probe_relay.py).

Usage:  uv run python scripts/run_relay.py
Needs SIMHOURS_RELAY_KEY in .env. Leave it running, THEN press Check health.
"""
import logging
import os
import sys
from pathlib import Path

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

try:
    RelayWorker(RelayMcp(url, key), disp).run_forever()
finally:
    deployer.shutdown_all()
