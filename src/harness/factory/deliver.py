"""Factory contract: deliver tool.

Contract:
  - Input: product_id, request_id, kind, virtual_now, payload.
  - Output: request_id, status, served_by_version, summary.
  - Same request_id twice returns the first result and changes nothing.
  - Routes to the live version of the product.

Phase 4: idempotency store + lookup is implemented; routing to a live app is
Phase 8. Without a live app we return status="rejected" — a valid contract
shape. Once the deployer exists, the "no live app" branch is replaced.
"""

from __future__ import annotations

import logging
import time
from typing import Any

from ..models import DeliverOutput
from ..storage import Storage

log = logging.getLogger(__name__)


def deliver(storage: Storage, payload: dict[str, Any]) -> DeliverOutput:
    t0 = time.monotonic()
    request_id = payload.get("request_id")
    product_id = payload.get("product_id")
    kind = payload.get("kind")
    virtual_now = payload.get("virtual_now")
    inner = payload.get("payload") or {}

    if not request_id:
        return DeliverOutput(
            request_id=str(request_id or ""),
            status="rejected",
            served_by_version=None,
            summary="missing request_id",
        )

    # Idempotency: if we've seen this request_id, return the first result.
    existing = storage.get_delivery(request_id)
    if existing is not None:
        log.info("deliver: duplicate request_id=%s", request_id)
        return DeliverOutput(
            request_id=request_id,
            status=existing["status"],
            served_by_version=existing["served_by_version"],
            summary=existing["summary"],
        )

    live = storage.get_live_release(product_id) if product_id else None
    if live is None:
        result = DeliverOutput(
            request_id=request_id,
            status="rejected",
            served_by_version=None,
            summary=f"no live version for product_id={product_id!r}",
        )
    else:
        # Phase 8 replaces this branch with an HTTP call to the live app.
        result = DeliverOutput(
            request_id=request_id,
            status="rejected",
            served_by_version=live["version"],
            summary="live-app routing not yet implemented (Phase 8)",
        )

    duration_ms = int((time.monotonic() - t0) * 1000)
    storage.record_delivery(
        request_id=request_id,
        product_id=product_id or "",
        kind=kind or "",
        virtual_now=virtual_now,
        payload=inner if isinstance(inner, dict) else {"_raw": inner},
        served_by_version=result.served_by_version,
        status=result.status,
        summary=result.summary,
        response=result.model_dump(),
        duration_ms=duration_ms,
    )
    return result
