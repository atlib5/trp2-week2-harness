"""Traffic channel — route a deliver call to the product's live version.

The front door IS the traffic channel. A `deliver` call enters the harness,
this module finds the live release, and forwards to the app's /handle over
localhost HTTP. The app does NOT return served_by_version; we stamp it.

Contract responsibilities handled here:
  - find the current live version (storage.get_live_release)
  - enforce deadline (timeout param)
  - return shaped response {status, served_by_version, summary}
  - map timeouts to "deferred" (so Sim Hours retries with same request_id)
  - map HTTP errors to "rejected" (no retry needed, app is broken)

Idempotency by request_id lives in factory/deliver.py — this module assumes
it is called at most once per request_id.
"""

from __future__ import annotations

import logging
from typing import Any, Callable

import httpx

from .storage import Storage

log = logging.getLogger(__name__)


def route_delivery(
    storage: Storage,
    *,
    product_id: str,
    request_id: str,
    kind: str,
    virtual_now: str,
    payload: dict[str, Any],
    timeout: float = 45.0,  # the live app caps its own retries at ~22 s
    client_factory: Callable[[], httpx.Client] | None = None,
) -> dict[str, Any]:
    """Route one delivery to the live version of `product_id`.

    Returns: {"status": "handled|deferred|rejected",
              "served_by_version": int | None,
              "summary": str}
    """
    live = storage.get_live_release(product_id)
    if live is None:
        return {
            "status": "rejected",
            "served_by_version": None,
            "summary": f"no live version for product {product_id!r}",
            "transient": True,
        }

    port = live.get("port")
    version = live.get("version")
    if port is None:
        return {
            "status": "rejected",
            "served_by_version": version,
            "summary": f"live version {version} has no port registered",
        }

    body = {
        "request_id": request_id,
        "kind": kind,
        "virtual_now": virtual_now,
        "payload": payload,
    }
    url = f"http://127.0.0.1:{port}/handle"

    try:
        client = client_factory() if client_factory else httpx.Client(timeout=timeout)
        with client:
            r = client.post(url, json=body)
    except httpx.TimeoutException:
        log.warning(
            "route timeout: product=%s req=%s version=%s",
            product_id, request_id, version,
        )
        return {
            "status": "deferred",
            "served_by_version": version,
            "summary": f"live app v{version} timed out after {timeout}s",
            "transient": True,
        }
    except Exception as e:
        log.exception("route error: %s", e)
        return {
            "status": "rejected",
            "served_by_version": version,
            "summary": f"route error: {e}",
            "transient": True,
        }

    if r.status_code != 200:
        return {
            "status": "rejected",
            "served_by_version": version,
            "summary": f"live app v{version} returned HTTP {r.status_code}",
            "transient": r.status_code >= 500,
        }

    try:
        data = r.json()
    except Exception as e:
        return {
            "status": "rejected",
            "served_by_version": version,
            "summary": f"live app v{version} returned invalid JSON: {e}",
        }

    status = data.get("status", "handled")
    summary = data.get("summary", "")
    return {
        "status": status,
        "served_by_version": version,
        "summary": summary,
    }
