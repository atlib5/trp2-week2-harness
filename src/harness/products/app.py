"""FastAPI live-app wrapper around RefundDesk.

Environment variables (set by the deployer, not .env):
  PRODUCT_ID       e.g. "halden_trail_refund_desk"
  POLICY_VERSION   "1" | "2"
  WORLD_URL        Sim Hours world MCP URL
  WORLD_APP_TOKEN  app-scoped token (NOT factory token)
  HARNESS_DB_PATH  path to the harness SQLite DB (shared for approval context)

Endpoints:
  GET  /health  -> {"ok": true, "product_id", "policy_version"}
  POST /handle  -> body {request_id, kind, virtual_now, payload}
                  returns {status, summary}

The app does NOT set served_by_version — the front door does that.
"""

from __future__ import annotations

import logging
import os
from typing import Any

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse

from ..db import init_db, open_db
from ..storage import Storage
from ..world_client import WorldClient
from .refund_desk import RefundDesk, get_policy

log = logging.getLogger(__name__)


def create_app() -> FastAPI:
    """Uvicorn --factory entrypoint. Reads configuration from env."""
    product_id = os.environ.get("PRODUCT_ID", "halden_trail_refund_desk")
    policy_version = int(os.environ.get("POLICY_VERSION", "1"))
    world_url = os.environ.get("WORLD_URL", "")
    world_app_token = os.environ.get("WORLD_APP_TOKEN", "")
    db_path = os.environ.get("HARNESS_DB_PATH", "./data/harness.db")

    conn = open_db(db_path)
    init_db(conn)
    storage = Storage(conn)

    # Live app only uses app-scope tools. factory_token is empty by design.
    world = WorldClient(world_url, factory_token="", app_token=world_app_token,
                        timeout=15.0, retry_budget_s=20.0, backoff_base=0.3, backoff_cap=2.0)
    # Real world speaks cents / order_id / *_line tools; the adapter translates.
    # Against the fake test world (no tools/list) this returns the client as is.
    from ..world_adapter import RealWorld
    world = RealWorld.maybe(world)
    policy = get_policy(policy_version)
    desk = RefundDesk(world, storage, policy, product_id)

    app = FastAPI(title=f"live app — {product_id} v{policy_version}")
    app.state.desk = desk
    app.state.storage = storage
    app.state.world = world
    app.state.product_id = product_id
    app.state.policy_version = policy_version

    @app.get("/health")
    async def health():
        return {
            "ok": True,
            "product_id": product_id,
            "policy_version": policy_version,
        }

    @app.post("/handle")
    def handle(request_body: dict[str, Any]):
        """Deliver one request. Sync route: FastAPI runs it in a threadpool."""
        from ..world_client import request_deadline

        request_id = request_body.get("request_id", "")
        kind = request_body.get("kind", "")
        virtual_now = request_body.get("virtual_now", "")
        payload = request_body.get("payload") or {}

        try:
            # Short per-delivery retry budget: the front door answers `deferred`
            # and finishes in the background if the world is still down.
            with request_deadline(22.0):
                if kind == "ticket.created":
                    result = desk.handle_ticket_created(payload, virtual_now, request_id)
                elif kind == "approval.decided":
                    result = desk.handle_approval_decided(payload, virtual_now, request_id)
                elif kind.startswith("schedule."):
                    # Scheduled jobs (packing/weekly/daily): nothing for a refund desk.
                    result = {"status": "handled",
                              "summary": f"no scheduled work for refund desk ({kind})"}
                else:
                    result = {"status": "rejected", "summary": f"unsupported kind: {kind}"}
        except Exception as e:
            log.exception("handle error: %s", e)
            return JSONResponse(
                {"status": "rejected", "summary": f"internal error: {e}"},
                status_code=503,  # transient: front door must not cache this
            )

        return result

    return app
