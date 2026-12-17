"""Gate + examiner client + mutation evidence tests."""

from __future__ import annotations

import os
import socket
import subprocess
import sys
import time
from decimal import Decimal
from pathlib import Path

import httpx
import pytest

from harness.examiner_client import ExaminerClient
from harness.gate import check_release, is_release_allowed
from harness.products.refund_desk import RefundDesk
from harness.replay import build_halden_replays


# ---------- mutation: a buggy RefundDesk ----------

class MutantRefundDesk(RefundDesk):
    """Bug: forgets to subtract the $8 label fee on non-company-error returns."""

    def _compute_item_refund_raw(self, order, line, text, *, company_error=False):
        base = super()._compute_item_refund_raw(
            order, line, text, company_error=company_error
        )
        if not company_error:
            return base + Decimal("8.00")
        return base


# ---------- helpers ----------

def _free_port() -> int:
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    port = s.getsockname()[1]
    s.close()
    return port


@pytest.fixture
def examiner_subprocess():
    """Spawn examiner as a subprocess (weaker than Docker but real process isolation)."""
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


# ---------- replay shape ----------

def test_replay_builds_ten_cases():
    replays = build_halden_replays()
    assert len(replays) == 10
    ids = [r["case_id"] for r in replays]
    assert ids == [f"E{i}" for i in range(1, 11)]
    for r in replays:
        if r["case_id"] == "E2":
            assert len(r["actual_steps"]) == 3
        else:
            assert len(r["actual_steps"]) == 1


# ---------- mocked examiner ----------

def test_gate_pass_when_examiner_says_pass():
    replays = build_halden_replays()

    def handler(request):
        assert "/examine" in str(request.url)
        return httpx.Response(200, json={"verdict": "pass", "cases": []})

    transport = httpx.MockTransport(handler)
    client = ExaminerClient("http://examiner.test", transport=transport)
    verdict = check_release(
        client, product_id="halden_trail_refund_desk", version=1, replays=replays
    )
    assert verdict["verdict"] == "pass"
    assert is_release_allowed(verdict) is True


def test_gate_blocks_when_examiner_says_fail():
    replays = build_halden_replays()

    def handler(request):
        return httpx.Response(
            200,
            json={
                "verdict": "fail",
                "cases": [
                    {"case_id": "E1", "pass": False,
                     "failures": ["refunds mismatch: expected 172, got 180"]},
                ],
            },
        )

    transport = httpx.MockTransport(handler)
    client = ExaminerClient("http://examiner.test", transport=transport)
    verdict = check_release(
        client, product_id="halden_trail_refund_desk", version=1, replays=replays
    )
    assert verdict["verdict"] == "fail"
    assert is_release_allowed(verdict) is False


# ---------- real examiner subprocess ----------

def test_examiner_subprocess_passes_real_replays(examiner_subprocess):
    replays = build_halden_replays()
    client = ExaminerClient(examiner_subprocess)
    verdict = check_release(
        client, product_id="halden_trail_refund_desk", version=1, replays=replays
    )
    assert verdict["verdict"] == "pass", verdict
    assert len(verdict["cases"]) == 10
    for c in verdict["cases"]:
        assert c["pass"], f"{c['case_id']} failed: {c.get('failures')}"


def test_mutation_examiner_catches_label_fee_bug(examiner_subprocess):
    """Planted bug (skip label fee) — examiner must say fail and identify the
    affected cases (E1, E2, E7, E9 have non-company-error label fees)."""
    replays = build_halden_replays(desk_class=MutantRefundDesk)
    client = ExaminerClient(examiner_subprocess)
    verdict = check_release(
        client, product_id="halden_trail_refund_desk", version=1, replays=replays
    )
    assert verdict["verdict"] == "fail", (
        f"expected fail on mutant, got: {verdict}"
    )
    failed_cases = {c["case_id"] for c in verdict["cases"] if not c["pass"]}
    # E1, E2, E7, E9 involve label fees (non-company-error) → must fail
    for case_id in ("E1", "E2", "E7", "E9"):
        assert case_id in failed_cases, (
            f"expected {case_id} to fail on mutant, "
            f"failed_cases={failed_cases}"
        )
    # E4 (defect → company error, no label fee) → unaffected → pass
    e4 = next(c for c in verdict["cases"] if c["case_id"] == "E4")
    assert e4["pass"], f"E4 should still pass: {e4.get('failures')}"
