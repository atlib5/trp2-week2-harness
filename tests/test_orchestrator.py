"""Orchestrator tests — full pipeline + gate reject + ledger."""

from __future__ import annotations

import pytest

from harness.db import init_db, open_db
from harness.deployer import Deployer
from harness.examiner_client import ExaminerClient
from harness.fake_world import FakeWorld
from harness.orchestrator import run_new_product
from harness.storage import Storage


class FakeExaminer:
    """Examiner stub — verdict controlled by constructor."""

    def __init__(self, verdict: str = "pass"):
        self.verdict = verdict
        self.calls: list[dict] = []

    def examine(self, product_id: str, version: int, replays: list[dict]) -> dict:
        self.calls.append({
            "product_id": product_id,
            "version": version,
            "replay_count": len(replays),
        })
        if self.verdict == "pass":
            return {"verdict": "pass", "cases": []}
        return {
            "verdict": "fail",
            "cases": [{
                "case_id": "E1", "pass": False,
                "failures": ["mocked failure"],
            }],
        }


@pytest.fixture
def storage(tmp_path):
    conn = open_db(tmp_path / "h.db")
    init_db(conn)
    s = Storage(conn)
    yield s
    conn.close()


def _create_order(storage, order_id="O1", run_id="R1", product_id="halden_trail_refund_desk"):
    storage.create_order(
        order_id=order_id, run_id=run_id, kind="new_product",
        product_id=product_id,
        client_name="Halden Trail", request_text="refund desk",
        world={
            "mcp_url": "http://fake-world.local/mcp",
            "factory_token": "ft",
            "app_token": "at",
            "expires_at": "2027-01-01T00:00:00Z",
        },
    )
    storage.create_run(run_id, order_id)


def test_orchestrator_full_path(storage, tmp_path):
    """Full pipeline: discovery → build → examine (pass) → swap live → report."""
    _create_order(storage, "O1", "R1")
    world = FakeWorld()
    examiner = FakeExaminer(verdict="pass")
    deployer = Deployer(storage)

    try:
        result = run_new_product(
            storage, world, examiner, deployer,
            order_id="O1", run_id="R1",
            db_path=str(tmp_path / "h.db"),
        )

        # Verdict
        assert result["state"] == "live"
        assert result["product_id"] == "halden_trail_refund_desk"

        # Order state
        order = storage.get_order("O1")
        assert order["state"] == "live"

        # Mold persisted
        mold = storage.get_mold("halden_trail_refund_desk", 1)
        assert mold is not None

        # Live release exists
        live = storage.get_live_release("halden_trail_refund_desk")
        assert live is not None
        assert live["version"] == 1
        assert live["port"] == result["port"]

        # mark_build_complete called once
        assert len(world.build_complete_calls) == 1
        bc = world.build_complete_calls[0]
        assert bc["product_id"] == "halden_trail_refund_desk"
        assert bc["version"] == 1
        assert bc["order_id"] == "O1"

        # Examiner called once
        assert len(examiner.calls) == 1
        assert examiner.calls[0]["product_id"] == "halden_trail_refund_desk"
        assert examiner.calls[0]["version"] == 1

        # Ledger: all 4 stages recorded with outcome=ok
        rows = storage.conn.execute(
            "SELECT stage, outcome FROM stage_runs WHERE run_id = ?",
            ("R1",),
        ).fetchall()
        stages = {r["stage"]: r["outcome"] for r in rows}
        for s in ("discover", "build", "examine", "deploy"):
            assert stages.get(s) == "ok", f"missing stage {s}: {stages}"
    finally:
        deployer.shutdown_all()


def test_orchestrator_gate_rejects(storage, tmp_path):
    """Gate rejects: order marked failed; no live release; mark_build_complete not called."""
    _create_order(storage, "O2", "R2")
    world = FakeWorld()
    examiner = FakeExaminer(verdict="fail")
    deployer = Deployer(storage)

    try:
        result = run_new_product(
            storage, world, examiner, deployer,
            order_id="O2", run_id="R2",
            db_path=str(tmp_path / "h.db"),
        )

        assert result["state"] == "failed"
        order = storage.get_order("O2")
        assert order["state"] == "failed"

        # No live release (the app was deployed on a port but never swapped live)
        live = storage.get_live_release("halden_trail_refund_desk")
        assert live is None

        # mark_build_complete not called
        assert len(world.build_complete_calls) == 0

        # Ledger: examine is 'failed'
        rows = storage.conn.execute(
            "SELECT stage, outcome FROM stage_runs WHERE run_id = ?",
            ("R2",),
        ).fetchall()
        stages = {r["stage"]: r["outcome"] for r in rows}
        assert stages.get("examine") == "failed"
    finally:
        deployer.shutdown_all()


def test_worker_process_order_synchronous(storage, tmp_path):
    """worker.process_order is sync and returns the orchestrator result."""
    from harness.worker import process_order

    _create_order(storage, "O3", "R3")
    world = FakeWorld()
    examiner = FakeExaminer(verdict="pass")
    deployer = Deployer(storage)

    try:
        result = process_order(
            storage, world, examiner, deployer,
            order_id="O3", run_id="R3",
            db_path=str(tmp_path / "h.db"),
        )
        assert result is not None
        assert result["state"] == "live"
    finally:
        deployer.shutdown_all()
