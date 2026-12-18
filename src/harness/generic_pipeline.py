"""Build and change pipeline for an UNSEEN client (anything that is not Halden Trail).

new product:  interview (discovery_generic) -> mold v1 saved and written to
              data/molds/ -> generic app deployed on a free port -> health gate ->
              swap live -> mark_build_complete.
change order: mold v(N+1) from the live mold and the change text -> second
              instance on a new port (the old one keeps serving) -> gate -> swap
              -> report_change_live.

Known gap (disclosed in CLAIMS.md): there are no hidden holdout checks for an
unseen client, so the gate is only "the app started, sees its tools and has a
model". The Halden pipeline (orchestrator.py) keeps the examiner gate.
"""

from __future__ import annotations

import json
import logging
import os
import re
from pathlib import Path

import httpx

from . import llm as llm_mod
from .discovery_generic import discover, revise_mold
from .product_repo import build_product_repo
from .orchestrator import DEFAULT_REPO_URL, _find_free_port, _set_state
from .storage import Storage

log = logging.getLogger(__name__)
GENERIC_APP = "harness.products.generic_app:create_app"


def is_halden(order: dict) -> bool:
    """The Halden Trail refund desk keeps its hand-built pipeline; anything else is generic.
    Override with HARNESS_CLIENT_MODE=halden|generic."""
    mode = os.environ.get("HARNESS_CLIENT_MODE", "auto").lower()
    if mode in ("halden", "generic"):
        return mode == "halden"
    text = f"{order.get('client_name') or ''} {order.get('request_text') or ''}".lower()
    return "halden" in text


def _slug(text: str) -> str:
    s = re.sub(r"[^a-z0-9]+", "-", (text or "").lower()).strip("-")
    return (s or "product")[:60]


def _write_mold(mold: dict) -> str:
    from .paths import data_dir
    path = data_dir() / "molds" / f"{mold['product_id']}_v{mold['version']}.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(mold, indent=2, default=str))
    return str(path.resolve())


def _gate(port: int) -> tuple[bool, str]:
    try:
        h = httpx.get(f"http://127.0.0.1:{port}/health", timeout=5).json()
    except Exception as e:
        return False, f"health check failed: {e}"
    if not h.get("tools"):
        return False, "the app sees no tools with its token"
    if not h.get("model"):
        return False, "no model is configured for the app (set LLM_* or use the order's model_gateway)"
    return True, f"healthy; {h['tools']} tools, {h.get('rules', 0)} rules, model {h['model']}"


def _stage_end(storage: Storage, stage_id: int, outcome: str, notes: str, *,
               uses_model: bool = False, **kw) -> None:
    llm = llm_mod.get_llm() if uses_model else None
    extra = ({"model": llm.model, "tokens_in": llm.usage.tokens_in, "tokens_out": llm.usage.tokens_out}
             if llm else {})
    storage.stage_run_end(stage_id, outcome=outcome, notes=notes, **extra, **kw)


def _commit_product(storage: Storage, product_id: str, version: int, run_id: str, order_id: str,
                    mold: dict, request_text: str, kind: str, fallback_sha: str) -> tuple[str, str]:
    """Commit this version to the product's own repo. Never fails the build: returns the fallback sha."""
    try:
        info = build_product_repo(product_id=product_id, version=version, run_id=run_id, order_id=order_id,
                                  mold=mold, request_text=request_text, kind=kind)
        return info["commit_sha"], f"product repo {info['path']} @ {info['tag']}"
    except Exception as e:
        log.warning("product repo not created: %s", e)
        return fallback_sha, f"product repo failed: {str(e)[:120]}"


def run_new_product_generic(storage: Storage, world, deployer, *, order_id: str, run_id: str,
                            repo_url: str = DEFAULT_REPO_URL, commit_sha: str = "HEAD",
                            db_path: str | None = None) -> dict:
    order = storage.get_order(order_id)
    if not order:
        raise ValueError(f"unknown order {order_id}")
    product_id = order.get("product_id") or _slug(order.get("client_name") or order_id)
    if order.get("product_id") != product_id:
        storage.update_order(order_id, product_id=product_id)
    wd = json.loads(order["world_json"]) if order.get("world_json") else {}
    world_url, app_token = wd.get("mcp_url", ""), wd.get("app_token", "")
    llm = llm_mod.get_llm()

    _set_state(storage, order_id, "discovering", "discovery")
    sid = storage.stage_run_start(run_id, product_id, "discover")
    try:
        mold = discover(world, storage, llm, order_id=order_id, product_id=product_id,
                        request_text=order.get("request_text") or "")
        _stage_end(storage, sid, "ok", f"mold v1 saved: {len(mold.get('rules', []))} rules, "
                   f"{mold['built_with']['questions_asked']} questions", uses_model=True,
                   coding_harness="trp2-generic-discovery")
    except Exception as e:
        _stage_end(storage, sid, "failed", str(e))
        _set_state(storage, order_id, "failed", "discovery_failed", note=str(e))
        raise

    storage.reset_releases(product_id)
    _set_state(storage, order_id, "building", "implement")
    sid = storage.stage_run_start(run_id, product_id, "build")
    commit_sha, repo_note = _commit_product(storage, product_id, 1, run_id, order_id, mold,
                                            order.get("request_text") or "", "new_product", commit_sha)
    try:
        port = _find_free_port()
        deployer.deploy(product_id, version=1, port=port, world_url=world_url, app_token=app_token,
                        policy_version=1, db_path=db_path, app_module=GENERIC_APP,
                        extra_env={"MOLD_JSON": _write_mold(mold), **llm_mod.child_env()})
        storage.conn.execute("UPDATE releases SET commit_sha = ? WHERE product_id = ? AND version = ?",
                             (commit_sha, product_id, 1))
        _stage_end(storage, sid, "ok", f"generic app deployed on port {port}; {repo_note}",
                   coding_harness="trp2-generic-app", commit_sha=commit_sha)
    except Exception as e:
        _stage_end(storage, sid, "failed", str(e))
        _set_state(storage, order_id, "failed", "build_failed", note=str(e))
        raise

    _set_state(storage, order_id, "testing", "examine")
    sid = storage.stage_run_start(run_id, product_id, "examine")
    ok, note = _gate(port)
    _stage_end(storage, sid, "ok" if ok else "failed", f"health-only gate (no holdout checks): {note}",
               coding_harness="health-gate")
    if not ok:
        _set_state(storage, order_id, "failed", "gate_rejected", note=note)
        return {"state": "failed", "product_id": product_id, "port": port}

    _set_state(storage, order_id, "deploying", "deploy")
    sid = storage.stage_run_start(run_id, product_id, "deploy")
    storage.swap_live(product_id, 1)
    _stage_end(storage, sid, "ok", "swapped live")

    _set_state(storage, order_id, "live", "live")
    try:
        world.mark_build_complete(order_id, product_id=product_id, version=1, repo_url=repo_url,
                                  commit_sha=commit_sha, notes=f"generic pipeline completed; {repo_note}")
    except Exception as e:
        log.exception("mark_build_complete failed: %s", e)
        storage.update_order(order_id, note=f"mark_build_complete failed: {e}")
    return {"state": "live", "product_id": product_id, "port": port}


def run_change_generic(storage: Storage, world, deployer, *, order_id: str, run_id: str,
                       repo_url: str = DEFAULT_REPO_URL, commit_sha: str = "HEAD",
                       db_path: str | None = None) -> dict:
    order = storage.get_order(order_id)
    if not order:
        raise ValueError(f"unknown order {order_id}")
    product_id = order.get("product_id")
    if not product_id:
        _set_state(storage, order_id, "failed", "missing_product_id", note="change order requires product_id")
        raise ValueError("change order has no product_id")
    wd = json.loads(order["world_json"]) if order.get("world_json") else {}
    world_url, app_token = wd.get("mcp_url", ""), wd.get("app_token", "")
    live = storage.get_live_release(product_id)
    parent_version = int(live["version"]) if live else 1
    new_version = parent_version + 1
    llm = llm_mod.get_llm()

    _set_state(storage, order_id, "discovering", "discovery")
    sid = storage.stage_run_start(run_id, product_id, "discover")
    try:
        parent = storage.get_mold(product_id, parent_version)
        if not parent:
            raise ValueError(f"no mold for {product_id} v{parent_version}")
        mold = revise_mold(llm, parent, order.get("request_text") or "", product_id=product_id,
                           version=new_version, order_id=order_id)
        storage.save_mold(product_id, new_version, mold)
        _stage_end(storage, sid, "ok", f"mold v{new_version} saved (parent v{parent_version}); "
                   f"{len(mold.get('change_log', []))} change(s) logged", uses_model=True,
                   coding_harness="trp2-generic-change")
    except Exception as e:
        _stage_end(storage, sid, "failed", str(e))
        _set_state(storage, order_id, "failed", "discovery_failed", note=str(e))
        raise

    _set_state(storage, order_id, "building", "implement")
    sid = storage.stage_run_start(run_id, product_id, "build")
    commit_sha, repo_note = _commit_product(storage, product_id, new_version, run_id, order_id, mold,
                                            order.get("request_text") or "", "change", commit_sha)
    try:
        port = _find_free_port()
        deployer.deploy(product_id, version=new_version, port=port, world_url=world_url,
                        app_token=app_token, policy_version=new_version, db_path=db_path,
                        app_module=GENERIC_APP,
                        extra_env={"MOLD_JSON": _write_mold(mold), **llm_mod.child_env()})
        storage.conn.execute("UPDATE releases SET commit_sha = ? WHERE product_id = ? AND version = ?",
                             (commit_sha, product_id, new_version))
        _stage_end(storage, sid, "ok", f"deployed v{new_version} on port {port}; v{parent_version} keeps serving; "
                   f"{repo_note}", coding_harness="trp2-generic-app", commit_sha=commit_sha)
    except Exception as e:
        _stage_end(storage, sid, "failed", str(e))
        _set_state(storage, order_id, "failed", "build_failed", note=str(e))
        raise

    _set_state(storage, order_id, "testing", "examine")
    sid = storage.stage_run_start(run_id, product_id, "examine")
    ok, note = _gate(port)
    _stage_end(storage, sid, "ok" if ok else "failed", f"health-only gate (no holdout checks): {note}",
               coding_harness="health-gate")
    if not ok:
        _set_state(storage, order_id, "failed", "gate_rejected", note=note)
        return {"state": "failed", "product_id": product_id, "version": new_version, "port": port}

    _set_state(storage, order_id, "deploying", "deploy")
    sid = storage.stage_run_start(run_id, product_id, "deploy")
    storage.swap_live(product_id, new_version)
    _stage_end(storage, sid, "ok", f"swapped to v{new_version}")

    _set_state(storage, order_id, "live", "change_live")
    try:
        world.report_change_live(order_id, version=new_version, commit_sha=commit_sha)
    except Exception as e:
        log.exception("report_change_live failed: %s", e)
        storage.update_order(order_id, note=f"report_change_live failed: {e}")
    return {"state": "live", "product_id": product_id, "version": new_version, "port": port}
