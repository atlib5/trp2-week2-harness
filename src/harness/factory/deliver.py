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

import contextlib
import logging
import threading
import time
from typing import Any

from ..models import DeliverOutput
from ..storage import Storage
from ..traffic import route_delivery

log = logging.getLogger(__name__)

_guard = threading.Lock()
_inflight: dict[str, list] = {}  # request_id -> [lock, waiters]


@contextlib.contextmanager
def _request_lock(request_id: str):
    """Serialize concurrent deliveries that share a request_id."""
    with _guard:
        entry = _inflight.setdefault(request_id, [threading.Lock(), 0])
        entry[1] += 1
    entry[0].acquire()
    try:
        yield
    finally:
        entry[0].release()
        with _guard:
            entry[1] -= 1
            if entry[1] == 0:
                _inflight.pop(request_id, None)


def deliver(storage: Storage, payload: dict[str, Any]) -> DeliverOutput:
    rid = payload.get("request_id")
    if not rid:
        return _deliver_locked(storage, payload)
    with _request_lock(str(rid)):
        return _deliver_locked(storage, payload)


def _deliver_locked(storage: Storage, payload: dict[str, Any]) -> DeliverOutput:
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

    if not product_id:
        result = DeliverOutput(
            request_id=request_id,
            status="rejected",
            served_by_version=None,
            summary="missing product_id",
        )
    else:
        # Route to the product's live version (traffic channel).
        # traffic.route_delivery returns {status, served_by_version, summary}.
        routed = route_delivery(
            storage,
            product_id=product_id,
            request_id=request_id,
            kind=kind or "",
            virtual_now=virtual_now or "",
            payload=inner if isinstance(inner, dict) else {"_raw": inner},
        )
        result = DeliverOutput(
            request_id=request_id,
            status=routed["status"],
            served_by_version=routed["served_by_version"],
            summary=routed["summary"],
        )
        if routed.get("transient"):
            # Outage / timeout / app error: do NOT store as the "first result",
            # so Sim Hours' one retry with the same request_id really re-runs it.
            log.warning("deliver: transient failure not cached request_id=%s: %s",
                        request_id, result.summary)
            return result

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
