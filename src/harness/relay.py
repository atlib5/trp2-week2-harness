"""Relay transport for the Factory contract v1 front door.

Sim Hours does not call us. We connect OUT to its relay and loop:

    endpoint_inbox_next -> endpoint_inbox_ack -> handle -> endpoint_reply

Item kinds: health, call, webhook, probe. Deadlines run from the item's
sent time (5 s for describe/health), so we ACK first and reply fast.
Nothing is signed over the relay; the relay key is the credential.
"""

from __future__ import annotations

import json
import logging
import threading
from concurrent.futures import ThreadPoolExecutor
from typing import Any, Callable

import httpx

from .deployer import Deployer
from .examiner_client import ExaminerClient
from .factory.deliver import deliver as _deliver
from .factory.describe import describe as _describe
from .factory.order_status import order_status as _order_status
from .factory.submit_order import submit_order as _submit_order
from .storage import Storage
from .worker import enqueue
from .world_client import WorldClient

log = logging.getLogger(__name__)

DEFAULT_RELAY_URL = "https://simhours.10academy.org/api/mcp/relay"


class RelayMcp:
    """Minimal MCP Streamable-HTTP client for the relay."""

    def __init__(self, url: str, key: str, client: httpx.Client | None = None):
        self.url, self.key = url, key
        self.sid: str | None = None
        self._n = 0
        self._lock = threading.Lock()
        self.c = client or httpx.Client(timeout=40)

    def _rpc(self, method: str, params: dict | None = None, notify: bool = False):
        with self._lock:
            self._n += 1
            n = self._n
        msg: dict[str, Any] = {"jsonrpc": "2.0", "method": method}
        if params is not None:
            msg["params"] = params
        if not notify:
            msg["id"] = n
        headers = {
            "Authorization": f"Bearer {self.key}",
            "Content-Type": "application/json",
            "Accept": "application/json, text/event-stream",
        }
        if self.sid:
            headers["Mcp-Session-Id"] = self.sid
        r = self.c.post(self.url, json=msg, headers=headers)
        r.raise_for_status()
        if "mcp-session-id" in r.headers:
            self.sid = r.headers["mcp-session-id"]
        if notify or not r.content:
            return None
        if "text/event-stream" in r.headers.get("content-type", ""):
            for line in r.text.splitlines():
                if line.startswith("data:"):
                    return json.loads(line[5:].strip())
            return None
        return r.json()

    def start(self) -> None:
        self._rpc(
            "initialize",
            {
                "protocolVersion": "2025-03-26",
                "capabilities": {},
                "clientInfo": {"name": "trp2-week2-harness", "version": "0.1.0"},
            },
        )
        self._rpc("notifications/initialized", {}, notify=True)

    def tool(self, name: str, args: dict) -> Any:
        out = self._rpc("tools/call", {"name": name, "arguments": args}) or {}
        if "error" in out:
            raise RuntimeError(f"relay tool {name} error: {out['error']}")
        res = out.get("result", out)
        if isinstance(res, dict) and res.get("structuredContent") is not None:
            return res["structuredContent"]
        try:
            return json.loads(res["content"][0]["text"])
        except Exception:
            return res


class Dispatcher:
    """Maps relay items to the same handlers the HTTPS front door uses."""

    def __init__(self, storage: Storage, deployer: Deployer,
                 examiner: ExaminerClient, db_path: str):
        self.storage, self.deployer = storage, deployer
        self.examiner, self.db_path = examiner, db_path

    def _start_build(self, payload: dict, out) -> None:
        if not out.accepted or out.message != "queued":
            return
        w = payload.get("world") or {}
        mcp_url = w.get("mcp_url") or ""
        # During Check contract the world URL is synthetic: never call it.
        if not str(mcp_url).startswith("https://"):
            log.info("skip background build: synthetic mcp_url=%r", mcp_url)
            return
        world = WorldClient(
            mcp_url,
            factory_token=w.get("factory_token") or "",
            app_token=w.get("app_token") or "",
        )
        enqueue(self.storage, world, self.examiner, self.deployer,
                order_id=payload["order_id"], run_id=payload["run_id"],
                db_path=self.db_path)

    def call(self, tool: str, args: dict) -> dict:
        if tool == "describe":
            return _describe().model_dump()
        if tool == "submit_order":
            out = _submit_order(self.storage, args)
            self._start_build(args, out)
            return out.model_dump()
        if tool == "order_status":
            return _order_status(self.storage, args.get("order_id")).model_dump()
        if tool == "deliver":
            return _deliver(self.storage, args).model_dump()
        raise ValueError(f"unknown tool: {tool}")

    def _webhook(self, item: dict) -> dict:
        """World -> app events over the relay (approval.decided, refund.settled).

        approval.decided is routed to the live app exactly like a delivery, with
        a request_id derived from the webhook/approval id so a repeated event is
        answered from cache and never pays twice.
        """
        log.info("webhook item: %s", json.dumps(item, default=str)[:400])
        body = item.get("body") if isinstance(item.get("body"), dict) else item
        if isinstance(body, str):
            try:
                body = json.loads(body)
            except Exception:
                body = {}
        etype = body.get("type") or item.get("type") or item.get("event")
        data = body.get("data") or item.get("data") or {}
        if etype != "approval.decided" or not isinstance(data, dict):
            return {"received": True}   # refund.settled etc.: nothing to do
        row = self.storage.conn.execute(
            "SELECT product_id FROM releases WHERE is_live = 1 LIMIT 1").fetchone()
        if not row:
            raise RuntimeError("approval.decided but no live release")
        wid = item.get("webhook_id") or item.get("id") or body.get("id")
        req_id = f"hook:{wid}" if wid else f"hook:{data.get('approval_id')}:{data.get('decision')}"
        out = _deliver(self.storage, {
            "product_id": row["product_id"], "request_id": req_id,
            "kind": "approval.decided",
            "virtual_now": body.get("timestamp") or item.get("virtual_now") or "",
            "payload": data})
        return {"received": True, "status": out.status}

    def handle(self, item: dict) -> dict:
        kind = item.get("kind")
        if kind in ("health", "probe"):
            return _describe().model_dump()
        if kind == "call":
            return self.call(item.get("tool") or "", item.get("args") or {})
        if kind == "webhook":
            return self._webhook(item)
        raise ValueError(f"unknown item kind: {kind}")


class RelayWorker:
    def __init__(self, mcp: RelayMcp, dispatcher: Dispatcher,
                 *, pollers: int = 2, workers: int = 8, wait_s: int = 15):
        self.mcp, self.d = mcp, dispatcher
        self.pollers, self.wait_s = pollers, wait_s
        self.pool = ThreadPoolExecutor(max_workers=workers,
                                       thread_name_prefix="relay-h")
        self._seen: set[str] = set()      # message_ids already taken
        self._seen_lock = threading.Lock()
        self._stop = threading.Event()

    def _take(self, mid: str) -> bool:
        with self._seen_lock:
            if mid in self._seen:
                return False
            self._seen.add(mid)
            return True

    def _process(self, item: dict) -> None:
        mid = item["message_id"]
        try:
            output = self.d.handle(item)
            reply = {"message_id": mid, "output": output}
        except Exception as e:
            log.exception("handler failed for %s", mid)
            reply = {"message_id": mid,
                     "error": {"code": "handler_error", "message": str(e)[:200]}}
        # A lost reply means a lost delivery, so retry the reply a few times.
        for attempt in range(1, 9):
            try:
                status = self.mcp.tool("endpoint_reply", reply)
                log.info("replied %s kind=%s tool=%s -> %s", mid, item.get("kind"),
                         item.get("tool"), status)
                return
            except Exception:
                log.warning("endpoint_reply attempt %d failed for %s", attempt, mid)
                self._stop.wait(min(0.5 * 2 ** (attempt - 1), 8))
        log.error("endpoint_reply gave up for %s", mid)

    def _poll_loop(self) -> None:
        while not self._stop.is_set():
            try:
                res = self.mcp.tool("endpoint_inbox_next", {"wait_s": self.wait_s})
                self._bad_polls = 0
                item = res.get("item") if isinstance(res, dict) else None
                if not item:
                    continue
                mid = item["message_id"]
                # ACK first so the relay does not re-offer it after 30 s.
                try:
                    self.mcp.tool("endpoint_inbox_ack", {"message_id": mid})
                except Exception:
                    log.exception("ack failed for %s", mid)
                if not self._take(mid):
                    log.info("duplicate offer %s ignored (already handled)", mid)
                    continue
                self.pool.submit(self._process, item)
            except httpx.TimeoutException:
                log.debug("long-poll timed out; polling again")
            except httpx.HTTPStatusError as e:
                # The relay itself is failing (502/503...): not our bug. Back off and keep polling.
                bad = getattr(self, "_bad_polls", 0) + 1
                self._bad_polls = bad
                wait = min(2 ** min(bad, 4), 15)
                log.warning("relay answered HTTP %s (platform side); polling again in %ss",
                            e.response.status_code, wait)
                self._stop.wait(wait)
            except httpx.TransportError as e:
                # The relay sometimes closes an idle long-poll; just poll again.
                log.warning("relay closed the connection (%s); polling again",
                            type(e).__name__)
                self._stop.wait(1)
            except Exception:
                log.exception("poll loop error; retrying in 2s")
                self._stop.wait(2)

    def run_forever(self) -> None:
        self.mcp.start()
        log.info("relay connected; %d pollers", self.pollers)
        threads = [threading.Thread(target=self._poll_loop, daemon=True,
                                    name=f"relay-poll-{i}")
                   for i in range(self.pollers)]
        for t in threads:
            t.start()
        try:
            while any(t.is_alive() for t in threads):
                self._stop.wait(1)
        except KeyboardInterrupt:
            log.info("stopping")
        finally:
            self._stop.set()
            self.pool.shutdown(wait=False)
