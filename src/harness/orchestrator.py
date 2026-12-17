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

from .discovery import build_halden_mold_v2, discover_halden
from .gate import check_release, is_release_allowed
from .mold import save_mold
from .replay import build_halden_replays, build_halden_replays_v2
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

    # A new product always starts at v1. A previous (failed or finished) run in
    # the same database may have left a release row behind; clear it.
    storage.reset_releases(product_id)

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


def run_change(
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
    """Process a change order: build mold v2, deploy v2, examine v2, swap.

    v1 remains running on its port (rollback-ready).

    Returns {"state": "live" | "failed", "product_id", "version", "port"}.
    """
    order = storage.get_order(order_id)
    if not order:
        raise ValueError(f"unknown order {order_id}")

    product_id = order.get("product_id")
    if not product_id:
        _set_state(storage, order_id, "failed", "missing_product_id",
                   note="change order requires product_id")
        raise ValueError("change order has no product_id")

    change_text = order.get("request_text") or ""
    world_json = order.get("world_json")
    world_data = json.loads(world_json) if world_json else {}
    world_url = world_data.get("mcp_url", "")
    app_token = world_data.get("app_token", "")

    # ---- 1. Discovery: mold v2 ----
    _set_state(storage, order_id, "discovering", "discovery")
    stage_id = storage.stage_run_start(run_id, product_id, "discover")
    try:
        parent_mold = storage.get_mold(product_id, 1)
        mold_v2 = build_halden_mold_v2(change_text, parent_mold=parent_mold)
        save_mold(storage, mold_v2)
        storage.stage_run_end(
            stage_id, outcome="ok",
            coding_harness="trp2-deterministic",
            notes="mold v2 saved (parent v1)",
        )
    except Exception as e:
        storage.stage_run_end(stage_id, outcome="failed", notes=str(e))
        _set_state(storage, order_id, "failed", "discovery_failed", note=str(e))
        raise

    # ---- 2. Build: deploy v2 on a new port (v1 stays alive) ----
    _set_state(storage, order_id, "building", "implement")
    stage_id = storage.stage_run_start(run_id, product_id, "build")
    try:
        port_v2 = _find_free_port()
        deployer.deploy(
            product_id, version=2, port=port_v2,
            world_url=world_url, app_token=app_token,
            policy_version=2,
            db_path=db_path,
        )
        storage.stage_run_end(
            stage_id, outcome="ok",
            coding_harness="trp2-deterministic",
            notes=f"deployed v2 on port {port_v2}",
        )
    except Exception as e:
        storage.stage_run_end(stage_id, outcome="failed", notes=str(e))
        _set_state(storage, order_id, "failed", "build_failed", note=str(e))
        raise

    # ---- 3. Examine v2 ----
    _set_state(storage, order_id, "testing", "examine")
    stage_id = storage.stage_run_start(run_id, product_id, "examine")
    try:
        replays = build_halden_replays_v2()
        verdict = check_release(
            examiner, product_id=product_id, version=2, replays=replays,
            policy_version=2,
        )
        storage.stage_run_end(
            stage_id,
            outcome="ok" if is_release_allowed(verdict) else "failed",
            coding_harness="examiner",
            notes=f"v2 verdict: {verdict.get('verdict', 'unknown')}",
        )
    except Exception as e:
        storage.stage_run_end(stage_id, outcome="failed", notes=str(e))
        _set_state(storage, order_id, "failed", "examine_failed", note=str(e))
        raise

    # ---- 4. Gate ----
    if not is_release_allowed(verdict):
        _set_state(
            storage, order_id, "failed", "gate_rejected",
            note=f"examiner verdict v2: {verdict.get('verdict')}",
        )
        return {
            "state": "failed",
            "product_id": product_id,
            "version": 2,
            "verdict": verdict,
            "port": port_v2,
        }

    # ---- 5. Blue-green swap (atomic, one transaction, two UPDATEs) ----
    _set_state(storage, order_id, "deploying", "deploy")
    stage_id = storage.stage_run_start(run_id, product_id, "deploy")
    try:
        storage.swap_live(product_id, 2)
        # Sanity: confirm v2 is now the live release
        live = storage.get_live_release(product_id)
        if not live or live["version"] != 2:
            raise RuntimeError(
                f"swap_live completed but live is {live and live.get('version')}"
            )
        storage.stage_run_end(
            stage_id, outcome="ok",
            notes=f"swapped to v2 (v1 still running on its port)",
        )
    except Exception as e:
        storage.stage_run_end(stage_id, outcome="failed", notes=str(e))
        _set_state(storage, order_id, "failed", "deploy_failed", note=str(e))
        raise

    # ---- 6. Report change live ----
    _set_state(storage, order_id, "live", "change_live")
    try:
        world.report_change_live(order_id, version=2, commit_sha=commit_sha)
    except Exception as e:
        log.exception("report_change_live failed: %s", e)
        storage.update_order(
            order_id, note=f"report_change_live failed: {e}"
        )

    return {
        "state": "live",
        "product_id": product_id,
        "version": 2,
        "port": port_v2,
    }
