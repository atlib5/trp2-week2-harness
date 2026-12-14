"""Change order path tests — mold v2, blue-green swap, v1 preserved."""

from __future__ import annotations

import os
import socket
import subprocess
import sys
import time
from pathlib import Path

import httpx
import pytest

from harness.db import init_db, open_db
from harness.deployer import Deployer
from harness.examiner_client import ExaminerClient
from harness.fake_world import FakeWorld
from harness.orchestrator import run_change, run_new_product
from harness.storage import Storage


HOLIDAY_CHANGE_TEXT = (
    "Our holiday returns policy starts now. Orders delivered from November 15 "
    "to December 31 get 45 days for a full refund; other orders keep 30. "
    "Store credit for late returns gets a 10% bonus on the credit amount, "
    "after the label fee. And finance wants to see more of the refunds: "
    "the approval limit drops to $150. Everything else stays the same."
)


class FakeExaminer:
    """Accepts policy_version kwarg for v2 change path."""

    def __init__(self, verdict: str = "pass"):
        self.verdict = verdict
        self.calls: list[dict] = []

    def examine(self, product_id, version, replays, **kwargs):
        self.calls.append({
            "product_id": product_id,
            "version": version,
            "replay_count": len(replays),
            "policy_version": kwargs.get("policy_version", 1),
        })
        if self.verdict == "pass":
            return {"verdict": "pass", "cases": []}
        return {
            "verdict": "fail",
            "cases": [{"case_id": "E3", "pass": False, "failures": ["mocked"]}],
        }


def _free_port() -> int:
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    port = s.getsockname()[1]
    s.close()
    return port


@pytest.fixture
def storage(tmp_path):
    conn = open_db(tmp_path / "h.db")
    init_db(conn)
    s = Storage(conn)
    yield s
    conn.close()


def _create_v1_order(storage, order_id="O1", run_id="R1"):
    storage.create_order(
        order_id=order_id, run_id=run_id, kind="new_product",
        product_id="halden_trail_refund_desk",
        client_name="Halden Trail", request_text="refund desk",
        world={
            "mcp_url": "http://fake-world.local/mcp",
            "factory_token": "ft", "app_token": "at",
            "expires_at": "2027-01-01T00:00:00Z",
        },
    )
    storage.create_run(run_id, order_id)


def _create_change_order(storage, order_id="O2", run_id="R2"):
    storage.create_order(
        order_id=order_id, run_id=run_id, kind="change",
        product_id="halden_trail_refund_desk",
        client_name="Halden Trail",
        request_text=HOLIDAY_CHANGE_TEXT,
        world={
            "mcp_url": "http://fake-world.local/mcp",
            "factory_token": "ft", "app_token": "at",
            "expires_at": "2027-01-01T00:00:00Z",
        },
    )
    storage.create_run(run_id, order_id)


# ---------- tests ----------

def test_change_order_full_path(storage, tmp_path):
    """v1 live → change order → v2 deployed → examined → swapped → reported."""
    _create_v1_order(storage, "O1", "R1")
    world = FakeWorld()
    examiner = FakeExaminer(verdict="pass")
    deployer = Deployer(storage)

    try:
        # Phase 1: get v1 live
        result_v1 = run_new_product(
            storage, world, examiner, deployer,
            order_id="O1", run_id="R1", db_path=str(tmp_path / "h.db"),
        )
        assert result_v1["state"] == "live"
        v1_port = result_v1["port"]

        # Phase 2: change order
        _create_change_order(storage, "O2", "R2")
        result_v2 = run_change(
            storage, world, examiner, deployer,
            order_id="O2", run_id="R2", db_path=str(tmp_path / "h.db"),
        )
        assert result_v2["state"] == "live"
        assert result_v2["version"] == 2
        v2_port = result_v2["port"]
        assert v2_port != v1_port, "v2 should deploy on a distinct port"

        # Change order state
        order2 = storage.get_order("O2")
        assert order2["state"] == "live"

        # Live release is v2
        live = storage.get_live_release("halden_trail_refund_desk")
        assert live is not None
        assert live["version"] == 2
        assert live["port"] == v2_port

        # Mold v2 exists with parent_version 1
        mold_v2 = storage.get_mold("halden_trail_refund_desk", 2)
        assert mold_v2 is not None
        assert mold_v2["parent_version"] == 1
        assert mold_v2["approval"]["threshold_usd"] == 150.0
        # New rules present
        rule_ids = [r["id"] for r in mold_v2["rules"]]
        assert "R1_holiday" in rule_ids
        assert "R2_bonus" in rule_ids

        # report_change_live called once
        assert len(world.change_live_calls) == 1
        cl = world.change_live_calls[0]
        assert cl["order_id"] == "O2"
        assert cl["version"] == 2

        # mark_build_complete called only once (for v1)
        assert len(world.build_complete_calls) == 1

        # Examiner called twice: v1 with policy_version=1, v2 with policy_version=2
        assert len(examiner.calls) == 2
        assert examiner.calls[0]["policy_version"] == 1
        assert examiner.calls[1]["policy_version"] == 2

        # Ledger for v2 run has all 4 stages
        rows = storage.conn.execute(
            "SELECT stage, outcome FROM stage_runs WHERE run_id = ?", ("R2",)
        ).fetchall()
        stages = {r["stage"]: r["outcome"] for r in rows}
        for s in ("discover", "build", "examine", "deploy"):
            assert stages.get(s) == "ok", f"missing stage {s}: {stages}"
    finally:
        deployer.shutdown_all()


def test_change_keeps_v1_alive(storage, tmp_path):
    """After swap, both v1 and v2 subprocesses respond to /health."""
    _create_v1_order(storage, "O1", "R1")
    world = FakeWorld()
    examiner = FakeExaminer(verdict="pass")
    deployer = Deployer(storage)

    try:
        result_v1 = run_new_product(
            storage, world, examiner, deployer,
            order_id="O1", run_id="R1", db_path=str(tmp_path / "h.db"),
        )
        v1_port = result_v1["port"]

        _create_change_order(storage, "O2", "R2")
        result_v2 = run_change(
            storage, world, examiner, deployer,
            order_id="O2", run_id="R2", db_path=str(tmp_path / "h.db"),
        )
        v2_port = result_v2["port"]

        # Both ports managed
        ports = deployer.managed_ports()
        assert v1_port in ports
        assert v2_port in ports
        assert len(ports) == 2

        # Both /health endpoints respond
        for p in (v1_port, v2_port):
            r = httpx.get(f"http://127.0.0.1:{p}/health", timeout=3.0)
            assert r.status_code == 200
            assert r.json()["ok"] is True

        # v1 has policy_version 1, v2 has policy_version 2
        r1 = httpx.get(f"http://127.0.0.1:{v1_port}/health", timeout=3.0).json()
        r2 = httpx.get(f"http://127.0.0.1:{v2_port}/health", timeout=3.0).json()
        assert r1["policy_version"] == 1
        assert r2["policy_version"] == 2
    finally:
        deployer.shutdown_all()


def test_worker_dispatches_change_kind(storage, tmp_path):
    """worker.process_order dispatches kind=change to run_change."""
    from harness.worker import process_order

    _create_v1_order(storage, "O1", "R1")
    world = FakeWorld()
    examiner = FakeExaminer(verdict="pass")
    deployer = Deployer(storage)

    try:
        # Get v1 live first
        run_new_product(
            storage, world, examiner, deployer,
            order_id="O1", run_id="R1", db_path=str(tmp_path / "h.db"),
        )
        # Now change order via worker
        _create_change_order(storage, "O2", "R2")
        result = process_order(
            storage, world, examiner, deployer,
            order_id="O2", run_id="R2", db_path=str(tmp_path / "h.db"),
        )
        assert result is not None
        assert result["state"] == "live"
        assert result["version"] == 2
    finally:
        deployer.shutdown_all()


# ---------- real examiner subprocess test ----------

@pytest.fixture
def examiner_subprocess():
    """Spawn the real examiner service as a subprocess."""
    port = _free_port()
    repo_root = Path(__file__).parent.parent
    examiner_dir = repo_root / "docker" / "examiner"
    assert (examiner_dir / "examiner_app.py").exists()

    proc = subprocess.Popen(
        [
            sys.executable, "-m", "uvicorn", "examiner_app:app",
            "--host", "127.0.0.1", "--port", str(port),
            "--app-dir", str(examiner_dir),
        ],
        env=os.environ.copy(),
        stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
    )
    try:
        deadline = time.monotonic() + 20
        healthy = False
        while time.monotonic() < deadline:
            try:
                r = httpx.get(f"http://127.0.0.1:{port}/health", timeout=1.0)
                if r.status_code == 200:
                    healthy = True
                    break
            except Exception:
                pass
            time.sleep(0.3)
        if not healthy:
            proc.terminate()
            raise RuntimeError("examiner did not become healthy")
        yield f"http://127.0.0.1:{port}"
    finally:
        proc.terminate()
        try:
            proc.wait(timeout=5)
        except subprocess.TimeoutExpired:
            proc.kill()


def test_change_order_with_real_examiner(storage, tmp_path, examiner_subprocess):
    """Full change path with the REAL examiner service and v2 replays."""
    _create_v1_order(storage, "O1", "R1")
    world = FakeWorld()
    examiner = ExaminerClient(examiner_subprocess)
    deployer = Deployer(storage)

    try:
        result_v1 = run_new_product(
            storage, world, examiner, deployer,
            order_id="O1", run_id="R1", db_path=str(tmp_path / "h.db"),
        )
        assert result_v1["state"] == "live", (
            f"v1 failed: {result_v1}"
        )

        _create_change_order(storage, "O2", "R2")
        result_v2 = run_change(
            storage, world, examiner, deployer,
            order_id="O2", run_id="R2", db_path=str(tmp_path / "h.db"),
        )
        assert result_v2["state"] == "live", (
            f"v2 change failed with real examiner: {result_v2}"
        )
        assert result_v2["version"] == 2
        live = storage.get_live_release("halden_trail_refund_desk")
        assert live["version"] == 2
    finally:
        deployer.shutdown_all()
