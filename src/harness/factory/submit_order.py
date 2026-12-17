"""Factory contract: submit_order tool.

Accepts an order, stores it (idempotent by order_id), returns within 10 s.
Discovery / build / examine / deploy happens in the background (Phase 6+).
"""

from __future__ import annotations

import logging
from typing import Any

from ..models import SubmitOrderInput, SubmitOrderOutput
from ..storage import Storage

log = logging.getLogger(__name__)


def submit_order(storage: Storage, payload: dict[str, Any]) -> SubmitOrderOutput:
    try:
        inp = SubmitOrderInput(**payload)
    except Exception as e:
        return SubmitOrderOutput(
            accepted=False, product_id=None, message=f"invalid input: {e}"
        )

    if inp.kind not in ("new_product", "change"):
        return SubmitOrderOutput(
            accepted=False, product_id=None, message=f"invalid kind: {inp.kind}"
        )

    if inp.kind == "change" and not inp.product_id:
        return SubmitOrderOutput(
            accepted=False,
            product_id=None,
            message="kind=change requires product_id",
        )

    # Idempotency: same order_id twice = one order.
    if inp.model_gateway:
        from .. import llm
        llm.set_gateway(inp.model_gateway)
    existing = storage.get_order(inp.order_id)
    if inp.kind == "new_product" and existing is None and storage.has_other_runs(inp.run_id):
        # A different scenario/run left its orders, deliveries and keys behind: archive and clear
        # them, so request ids that repeat across scenarios can never replay an old answer.
        log.info("submit_order: new run %s starts; archiving earlier runs", inp.run_id)
        storage.reset_for_new_run(inp.run_id)
    if existing is not None and existing.get("run_id") != inp.run_id:
        # Same order id, different run: Sim Hours reuses ids between runs.
        # This is a NEW order, not a duplicate.
        log.info(
            "submit_order: order_id=%s reused by new run %s (old run %s); resetting",
            inp.order_id, inp.run_id, existing.get("run_id"),
        )
        if inp.kind == "new_product":
            storage.reset_for_new_run(inp.run_id)
        storage.delete_order(inp.order_id)
        existing = None
    if existing is not None:
        log.info("submit_order: duplicate order_id=%s", inp.order_id)
        return SubmitOrderOutput(
            accepted=True,
            product_id=existing.get("product_id"),
            message="already accepted (duplicate order_id)",
        )

    created = storage.create_order(
        order_id=inp.order_id,
        run_id=inp.run_id,
        kind=inp.kind,
        product_id=inp.product_id,
        client_name=inp.client_name,
        request_text=inp.request_text,
        world=inp.world,
        virtual_now=inp.virtual_now,
    )
    if not created:
        # Race: another request inserted between get_order and create_order.
        existing = storage.get_order(inp.order_id)
        return SubmitOrderOutput(
            accepted=True,
            product_id=existing.get("product_id") if existing else None,
            message="already accepted (race)",
        )

    storage.create_run(run_id=inp.run_id, order_id=inp.order_id, budget_usd=0.0)
    log.info(
        "submit_order: accepted order_id=%s kind=%s product_id=%s",
        inp.order_id, inp.kind, inp.product_id,
    )
    return SubmitOrderOutput(
        accepted=True, product_id=inp.product_id, message="queued"
    )
