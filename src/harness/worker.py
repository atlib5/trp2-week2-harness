"""Worker — runs the orchestrator in a background thread.

Front door's submit_order handler persists the order, then calls `enqueue()`.
The thread runs the orchestrator synchronously (subprocess.Popen, sync SQLite,
sync httpx — all fine from a thread). It closes the world client on exit.
"""

from __future__ import annotations

import logging
import threading

from .orchestrator import run_new_product
from .storage import Storage

log = logging.getLogger(__name__)


def process_order(
    storage: Storage,
    world,
    examiner,
    deployer,
    *,
    order_id: str,
    run_id: str,
    db_path: str | None = None,
) -> dict | None:
    """Synchronous entrypoint — runs the orchestrator for one order.

    Returns the orchestrator result dict, or None on unknown kind.
    Never raises — errors are logged and reflected in order.state.
    """
    order = storage.get_order(order_id)
    if not order:
        log.error("worker: order %s not found", order_id)
        return None

    kind = order.get("kind")
    try:
        if kind == "new_product":
            return run_new_product(
                storage, world, examiner, deployer,
                order_id=order_id, run_id=run_id, db_path=db_path,
            )
        if kind == "change":
            # Phase 9 will add run_change.
            log.warning("worker: change orders not yet implemented (Phase 9)")
            storage.update_order(
                order_id, state="failed", stage="change_unsupported",
                note="change orders not yet implemented",
            )
            return None
        log.error("worker: unknown kind %r", kind)
        storage.update_order(order_id, state="failed", note=f"unknown kind {kind}")
        return None
    except Exception as e:
        log.exception("worker: order %s failed: %s", order_id, e)
        storage.update_order(order_id, state="failed", note=str(e))
        return None
    finally:
        # Close the world client if it supports it (real WorldClient does,
        # FakeWorld doesn't).
        close = getattr(world, "close", None)
        if callable(close):
            try:
                close()
            except Exception:
                log.exception("worker: world.close() raised")


def enqueue(
    storage: Storage,
    world,
    examiner,
    deployer,
    *,
    order_id: str,
    run_id: str,
    db_path: str | None = None,
) -> threading.Thread:
    """Start processing in a daemon thread. Returns immediately."""
    t = threading.Thread(
        target=process_order,
        args=(storage, world, examiner, deployer),
        kwargs={"order_id": order_id, "run_id": run_id, "db_path": db_path},
        daemon=True,
        name=f"worker-{order_id}",
    )
    t.start()
    return t
