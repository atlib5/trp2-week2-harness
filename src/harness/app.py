"""FastAPI front door — Factory Contract v1.

Endpoints:
  POST /mcp            — JSON-RPC 2.0 MCP: initialize, tools/list, tools/call
  POST /describe       — REST alias
  POST /submit_order   — REST alias
  POST /order_status   — REST alias
  POST /deliver        — REST alias
  GET  /health         — unauthenticated (not part of the contract)

All POSTs except /health require:
  Authorization: Bearer <registration secret>
  X-SimHours-Signature: t=<unix>,v1=<hex HMAC-SHA256 of "<t>.<raw body>">
"""

from __future__ import annotations

import json
import logging
import os
from typing import Any

from fastapi import FastAPI, HTTPException, Request
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import JSONResponse

from .auth import AuthError, verify_request
from .config import Config
from .db import init_db, open_db
from .factory.describe import describe as _describe
from .factory.deliver import deliver as _deliver
from .factory.order_status import order_status as _order_status
from .factory.submit_order import submit_order as _submit_order
from .storage import Storage
from .deployer import Deployer
from .examiner_client import ExaminerClient
from .world_client import WorldClient
from .worker import enqueue

log = logging.getLogger(__name__)


def _make_storage(cfg: Config) -> Storage:
    conn = open_db(cfg.harness_db_path)
    init_db(conn)
    return Storage(conn)


def create_app(
    *,
    secret: str | None = None,
    storage: Storage | None = None,
) -> FastAPI:
    """App factory. Uvicorn --factory can call this with no args."""
    cfg = Config.from_env(require_secret=False)
    effective_secret = (
        secret if secret is not None else cfg.simhours_registration_secret
    )
    effective_storage = storage if storage is not None else _make_storage(cfg)

    app = FastAPI(
        title="TRP2 Week 2 — Delivery Harness Front Door", version="0.1.0"
    )
    app.state.secret = effective_secret
    app.state.storage = effective_storage
    app.state.cfg = cfg
    app.state.deployer = Deployer(effective_storage)
    app.state.examiner = ExaminerClient(
        os.environ.get("EXAMINER_URL", "http://127.0.0.1:8200")
    )

    @app.on_event("shutdown")
    def _shutdown_deployer():
        app.state.deployer.shutdown_all()

    def _start_build(payload: dict, out) -> None:
        """Start the orchestrator for a NEW order only (not duplicates)."""
        if not out.accepted or out.message != "queued":
            return
        w = payload.get("world") or {}
        world = WorldClient(
            w.get("mcp_url") or w.get("url") or "",
            factory_token=w.get("factory_token") or w.get("token") or "",
            app_token=w.get("app_token") or "",
        )
        enqueue(
            app.state.storage, world, app.state.examiner,
            app.state.deployer,
            order_id=payload["order_id"], run_id=payload["run_id"],
            db_path=str(cfg.harness_db_path),
        )

    async def verified_body(request: Request) -> bytes:
        """Read raw body, verify HMAC+bearer, return raw bytes. 401 on failure."""
        raw = await request.body()
        try:
            verify_request(raw, request.headers, app.state.secret)
        except AuthError as e:
            raise HTTPException(status_code=401, detail=str(e))
        return raw

    @app.get("/health")
    async def health():
        return {"ok": True}

    # ----- REST aliases -----

    @app.post("/describe")
    async def describe_endpoint(request: Request):
        await verified_body(request)
        return JSONResponse(_describe().model_dump())

    @app.post("/submit_order")
    async def submit_order_endpoint(request: Request):
        raw = await verified_body(request)
        payload = _parse_json(raw)
        out = _submit_order(app.state.storage, payload)
        _start_build(payload, out)
        return JSONResponse(out.model_dump())

    @app.post("/order_status")
    async def order_status_endpoint(request: Request):
        raw = await verified_body(request)
        payload = _parse_json(raw)
        return JSONResponse(
            _order_status(app.state.storage, payload.get("order_id")).model_dump()
        )

    @app.post("/deliver")
    async def deliver_endpoint(request: Request):
        raw = await verified_body(request)
        payload = _parse_json(raw)
        out = await run_in_threadpool(_deliver, app.state.storage, payload)
        return JSONResponse(out.model_dump())

    # ----- JSON-RPC 2.0 MCP -----

    TOOLS = [
        {
            "name": "describe",
            "description": "Describe this harness (Factory contract v1).",
            "inputSchema": {
                "type": "object",
                "properties": {},
                "additionalProperties": False,
            },
        },
        {
            "name": "submit_order",
            "description": "Submit a new_product or change order. Idempotent by order_id.",
            "inputSchema": {
                "type": "object",
                "properties": {
                    "order_id": {"type": "string"},
                    "run_id": {"type": "string"},
                    "kind": {"enum": ["new_product", "change"]},
                    "product_id": {"type": ["string", "null"]},
                    "client_name": {"type": ["string", "null"]},
                    "request_text": {"type": ["string", "null"]},
                    "world": {"type": ["object", "null"]},
                    "virtual_now": {"type": ["string", "null"]},
                },
                "required": ["order_id", "run_id", "kind"],
            },
        },
        {
            "name": "order_status",
            "description": "Return state/stage/note/release for an order.",
            "inputSchema": {
                "type": "object",
                "properties": {"order_id": {"type": "string"}},
                "required": ["order_id"],
            },
        },
        {
            "name": "deliver",
            "description": "Deliver a traffic event to the product's live version.",
            "inputSchema": {
                "type": "object",
                "properties": {
                    "product_id": {"type": "string"},
                    "request_id": {"type": "string"},
                    "kind": {"type": "string"},
                    "virtual_now": {"type": ["string", "null"]},
                    "payload": {"type": "object"},
                },
                "required": ["product_id", "request_id", "kind", "payload"],
            },
        },
    ]

    def dispatch_tool(name: str, arguments: dict[str, Any]) -> dict[str, Any]:
        if name == "describe":
            return _describe().model_dump()
        if name == "submit_order":
            out = _submit_order(app.state.storage, arguments)
            _start_build(arguments, out)
            return out.model_dump()
        if name == "order_status":
            return _order_status(
                app.state.storage, arguments.get("order_id")
            ).model_dump()
        if name == "deliver":
            return _deliver(app.state.storage, arguments).model_dump()
        raise ValueError(f"unknown tool: {name}")

    @app.post("/mcp")
    async def mcp_endpoint(request: Request):
        raw = await verified_body(request)
        try:
            msg = json.loads(raw) if raw else {}
        except json.JSONDecodeError as e:
            return JSONResponse(
                {
                    "jsonrpc": "2.0",
                    "id": None,
                    "error": {"code": -32700, "message": f"parse error: {e}"},
                },
                status_code=400,
            )

        method = msg.get("method")
        msg_id = msg.get("id")
        params = msg.get("params") or {}

        try:
            if method == "initialize":
                client_version = params.get("protocolVersion", "2024-11-05")
                result = {
                    "protocolVersion": client_version,
                    "capabilities": {"tools": {}},
                    "serverInfo": {
                        "name": "trp2-week2-harness",
                        "version": "0.1.0",
                    },
                }
            elif method == "notifications/initialized":
                return JSONResponse({"jsonrpc": "2.0", "id": msg_id, "result": {}})
            elif method == "tools/list":
                result = {"tools": TOOLS}
            elif method == "tools/call":
                tool_name = params.get("name")
                arguments = params.get("arguments") or {}
                tool_result = await run_in_threadpool(
                    dispatch_tool, tool_name, arguments
                )
                result = {
                    "content": [
                        {"type": "text", "text": json.dumps(tool_result)}
                    ],
                    "structuredContent": tool_result,
                    "isError": False,
                }
            else:
                return JSONResponse(
                    {
                        "jsonrpc": "2.0",
                        "id": msg_id,
                        "error": {
                            "code": -32601,
                            "message": f"method not found: {method}",
                        },
                    }
                )
        except ValueError as e:
            return JSONResponse(
                {
                    "jsonrpc": "2.0",
                    "id": msg_id,
                    "error": {"code": -32602, "message": str(e)},
                }
            )
        except Exception as e:
            log.exception("mcp method=%s failed", method)
            return JSONResponse(
                {
                    "jsonrpc": "2.0",
                    "id": msg_id,
                    "error": {"code": -32603, "message": f"internal: {e}"},
                }
            )

        return JSONResponse({"jsonrpc": "2.0", "id": msg_id, "result": result})

    return app


def _parse_json(raw: bytes) -> dict:
    try:
        return json.loads(raw) if raw else {}
    except json.JSONDecodeError as e:
        raise HTTPException(status_code=400, detail=f"invalid JSON: {e}")
