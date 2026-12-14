"""Orchestrator — drives a new_product order from queued to live.

Pipeline:
  queued
    → discovering  (discover_halden + save_mold)
    → building     (deployer.deploy — spawn live app subprocess, health check)
    → testing      (examiner.examine on replays)
    → deploying    (storage.swap_live — traffic routes to it)
    → live         (world.mark_build_complete — tells Sim Hours the shift can start)

Each stage writes a `stage_runs` ledger row.

INTERIM: discovery is deterministic (discover_halden). Friday's build will
make this model-driven. Change orders are Phase 9 (separate entrypoint).
"""

from __future__ import annotations

import json
import logging
import socket
from typing import Any

from .discovery import discover_halden
from .gate import check_release, is_release_allowed
from .mold import save_mold
from .replay import build_halden_replays
from .storage import Storage

log = logging.getLogger(__name__)

DEFAULT_REPO_URL = "https://github.com/atlib5/trp2-week2-harness"


def _find_free_port() -> int:
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    port = s.getsockname()[1]
    s.close()
    return port


def _set_state(
    storage: Storage,
    order_id: str,
    state: str,
    stage: str | None = None,
    note: str | None = None,
) -> None:
    fields: dict[str, Any] = {"state": state}
    if stage is not None:
        fields["stage"] = stage
    if note is not None:
        fields["note"] = note
    storage.update_order(order_id, **fields)


def run_new_product(
    storage: Storage,
    world,
    examiner,
    deployer,
    *,
    order_id: str,
    run_id: str,
    repo_url: str = DEFAULT_REPO_URL,
    commit_sha: str = "HEAD",
    db_path: str | None = None,
) -> dict:
    """Process a new_product order from discovery to live.

    Returns {"state": "live" | "failed", "product_id": ..., ...}.
    Raises only on unrecoverable errors (state is marked failed first).
    """
    order = storage.get_order(order_id)
    if not order:
        raise ValueError(f"unknown order {order_id}")

    product_id = order.get("product_id") or "halden_trail_refund_desk"
    if order.get("product_id") != product_id:
        storage.update_order(order_id, product_id=product_id)

    world_json = order.get("world_json")
    world_data = json.loads(world_json) if world_json else {}
    world_url = world_data.get("mcp_url", "")
    app_token = world_data.get("app_token", "")

    # ---- 1. Discovery ----
    _set_state(storage, order_id, "discovering", "discovery")
    stage_id = storage.stage_run_start(run_id, product_id, "discover")
    try:
        mold = discover_halden(world, storage, order_id=order_id)
        save_mold(storage, mold)
        storage.stage_run_end(
            stage_id, outcome="ok",
            coding_harness="trp2-deterministic",
            notes="mold v1 saved",
        )
    except Exception as e:
        storage.stage_run_end(stage_id, outcome="failed", notes=str(e))
        _set_state(storage, order_id, "failed", "discovery_failed", note=str(e))
        raise

    # ---- 2. Build (deploy the app subprocess on a port, not live yet) ----
    _set_state(storage, order_id, "building", "implement")
    stage_id = storage.stage_run_start(run_id, product_id, "build")
    port = None
    try:
        port = _find_free_port()
        deployer.deploy(
            product_id, version=1, port=port,
            world_url=world_url, app_token=app_token,
            policy_version=1,
            db_path=db_path,
        )
        storage.stage_run_end(
            stage_id, outcome="ok",
            coding_harness="trp2-deterministic",
            notes=f"deployed on port {port}",
        )
    except Exception as e:
        storage.stage_run_end(stage_id, outcome="failed", notes=str(e))
        _set_state(storage, order_id, "failed", "build_failed", note=str(e))
        raise

    # ---- 3. Examine (gate) ----
    _set_state(storage, order_id, "testing", "examine")
    stage_id = storage.stage_run_start(run_id, product_id, "examine")
    try:
        replays = build_halden_replays()
        verdict = check_release(
            examiner, product_id=product_id, version=1, replays=replays
        )
        storage.stage_run_end(
            stage_id,
            outcome="ok" if is_release_allowed(verdict) else "failed",
            coding_harness="examiner",
            notes=verdict.get("verdict", "unknown"),
        )
    except Exception as e:
        storage.stage_run_end(stage_id, outcome="failed", notes=str(e))
        _set_state(storage, order_id, "failed", "examine_failed", note=str(e))
        raise

    # ---- 4. Gate ----
    if not is_release_allowed(verdict):
        _set_state(
            storage, order_id, "failed", "gate_rejected",
            note=f"examiner verdict: {verdict.get('verdict')}",
        )
        return {
            "state": "failed",
            "product_id": product_id,
            "verdict": verdict,
            "port": port,  # still running; caller can stop it if desired
        }

    # ---- 5. Deploy (swap live) ----
    _set_state(storage, order_id, "deploying", "deploy")
    stage_id = storage.stage_run_start(run_id, product_id, "deploy")
    try:
        storage.swap_live(product_id, 1)
        storage.stage_run_end(stage_id, outcome="ok", notes="swapped live")
    except Exception as e:
        storage.stage_run_end(stage_id, outcome="failed", notes=str(e))
        _set_state(storage, order_id, "failed", "deploy_failed", note=str(e))
        raise

    # ---- 6. Report live to Sim Hours ----
    _set_state(storage, order_id, "live", "live")
    try:
        world.mark_build_complete(
            order_id,
            product_id=product_id,
            version=1,
            repo_url=repo_url,
            commit_sha=commit_sha,
            notes="orchestrator completed",
        )
    except Exception as e:
        log.exception("mark_build_complete failed: %s", e)
        storage.update_order(order_id, note=f"mark_build_complete failed: {e}")

    return {
        "state": "live",
        "product_id": product_id,
        "port": port,
    }
