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
import json
import logging
import threading
import time
from typing import Any

from ..models import DeliverOutput
from ..storage import Storage
from ..traffic import route_delivery

log = logging.getLogger(__name__)

_pending: set[str] = set()          # request_ids being finished in the background
_pending_lock = threading.Lock()
CHANGE_HOLD_S = 40.0                # max wait for a change order's new version
_BG_ATTEMPTS = 120                  # ~10 minutes of background retries
_BG_PAUSE_S = 5.0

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


def _parse_ts(v: Any):
    from datetime import datetime
    try:
        return datetime.fromisoformat(str(v).replace("Z", "+00:00"))
    except Exception:
        return None


def _same_event(kind: str, a: dict, b: dict) -> bool:
    """Is `b` a re-delivery of the event `a` (same ticket / same decision)?"""
    if kind == "ticket.created":
        return a == b or (a.get("ticket_id") is not None and a == b)
    if kind == "approval.decided":
        return (a.get("approval_id") is not None
                and a.get("approval_id") == b.get("approval_id")
                and a.get("decision") == b.get("decision"))
    return False


def _prior_equivalent(storage: Storage, product_id: str, kind: str, inner: dict):
    """First answer to an identical earlier event, so a re-delivery under a new
    request_id returns the SAME answer and causes no new side effects."""
    if kind not in ("ticket.created", "approval.decided"):
        return None
    for row in storage.deliveries_of_kind(product_id, kind):
        try:
            prev = json.loads(row["payload_json"])
        except Exception:
            continue
        if isinstance(prev, dict) and _same_event(kind, prev, inner):
            return row
    return None


def _hold_for_change(storage: Storage, product_id: str, virtual_now: str | None) -> None:
    """A delivery dated AFTER a change order must be served by the new version.
    If the new version is still being built, wait for it (bounded) instead of
    answering with the old policy."""
    deadline = time.monotonic() + CHANGE_HOLD_S
    now_dt = _parse_ts(virtual_now)
    if now_dt is None:
        return
    while time.monotonic() < deadline:
        ch = storage.latest_change_order(product_id)
        if not ch or ch["state"] in ("live", "failed"):
            return
        ch_dt = _parse_ts(ch.get("virtual_now"))
        if ch_dt is None or now_dt < ch_dt:
            return          # this delivery predates the change
        time.sleep(0.5)


def _finish_in_background(storage: Storage, *, request_id: str, product_id: str,
                          kind: str, virtual_now: str, inner: dict) -> None:
    """The world was down for the whole per-delivery budget. Retry until it
    recovers; every write carries a stable idempotency key, so this is safe."""
    def run() -> None:
        try:
            for _ in range(_BG_ATTEMPTS):
                time.sleep(_BG_PAUSE_S)
                routed = route_delivery(storage, product_id=product_id, request_id=request_id,
                                        kind=kind, virtual_now=virtual_now, payload=inner)
                if not routed.get("transient"):
                    storage.record_delivery(
                        request_id=request_id, product_id=product_id, kind=kind,
                        virtual_now=virtual_now, payload=inner,
                        served_by_version=routed["served_by_version"], status=routed["status"],
                        summary=routed["summary"],
                        response={"status": routed["status"], "summary": routed["summary"]},
                        duration_ms=0)
                    log.info("background delivery done request_id=%s: %s", request_id, routed["summary"])
                    return
            log.error("background delivery gave up request_id=%s", request_id)
        finally:
            with _pending_lock:
                _pending.discard(request_id)

    threading.Thread(target=run, daemon=True, name=f"bg-{request_id[:12]}").start()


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

    with _pending_lock:
        still_pending = request_id in _pending
    if still_pending:
        return DeliverOutput(request_id=request_id, status="deferred",
                             served_by_version=None,
                             summary="accepted; finishing in the background")

    if product_id and isinstance(inner, dict):
        prior = _prior_equivalent(storage, product_id, kind or "", inner)
        if prior is not None:
            log.info("deliver: re-delivery of an earlier event, returning the first answer "
                     "request_id=%s (first=%s)", request_id, prior["request_id"])
            storage.record_delivery(
                request_id=request_id, product_id=product_id, kind=kind or "",
                virtual_now=virtual_now, payload=inner,
                served_by_version=prior["served_by_version"], status=prior["status"],
                summary=prior["summary"],
                response={"status": prior["status"], "summary": prior["summary"]},
                duration_ms=int((time.monotonic() - t0) * 1000))
            return DeliverOutput(request_id=request_id, status=prior["status"],
                                 served_by_version=prior["served_by_version"],
                                 summary=prior["summary"])
        _hold_for_change(storage, product_id, virtual_now)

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
            if "no live version" in (result.summary or ""):
                return result
            # World/app unavailable beyond the per-delivery budget: answer now,
            # finish later (idempotent), instead of missing the deadline.
            with _pending_lock:
                _pending.add(request_id)
            _finish_in_background(storage, request_id=request_id, product_id=product_id,
                                  kind=kind or "", virtual_now=virtual_now or "", inner=inner)
            return DeliverOutput(request_id=request_id, status="deferred",
                                 served_by_version=result.served_by_version,
                                 summary="accepted; world unavailable, finishing in the background")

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
