# TRP2 Week 2 — Delivery Harness Architecture

Design approved: 2026-12-14. Interim deadline: 2026-12-16 20:00 UTC.

## Design principles

1. Deterministic by default. Dates, money, thresholds, ID matching, idempotency,
   routing, gate checks, state transitions = plain code. Models only where
   judgment is required.
2. Minimal viable separation, not distributed systems. One Python process for
   the harness + one Docker container for the examiner.
3. Storage is SQLite + filesystem.
4. Front door must survive without models.
5. Interim reuses Friday infrastructure. No "model answers deliveries directly"
   shortcut.

## Interim vs Friday — reusable vs not

| Component | Interim | Friday |
|---|---|---|
| Front door (MCP + HMAC + idempotency) | Reusable | Reusable |
| Storage layer (SQLite) | Reusable | Reusable |
| Delivery routing + idempotency | Reusable | Reusable |
| Blue-green swap | Reusable | Reusable |
| Mold schema | Reusable | Reusable |
| Model adapter | Reusable | Reusable |
| Discovery questions | Deterministic (persona → predefined list) | Dynamic (model-driven) |
| Examiner checks | Deterministic (R1–R12 → code) | Model-generated from mold |
| App builder | Template (mold → Python module) | Agent stage loop |
| Model calls per Halden delivery | 0 | Only NL interpretation |

## Components

- FRONT DOOR (FastAPI, one process) — HMAC middleware, MCP JSON-RPC handler
  (describe / submit_order / order_status / deliver), background worker,
  discovery runner, deliver router.
- ORCHESTRATOR — build runner, mold generator, gate, deployer, change handler.
- WORLD CLIENT — MCP client to Sim Hours world tools (ask_person, view,
  mark_build_complete, report_change_live, scenario services).
- LIVE APP PROCESSES — Python subprocesses generated from the mold, spawned
  on localhost ports. Each serves its own /handle and /health.
- STORAGE (SQLite) — orders, runs, stage_runs (ledger), molds, releases,
  deliveries, idempotency, approval_requests, questions, issues, mold_commits.
- EXAMINER (Docker, isolated) — own container, own volume, own DB.
  POST /examine → {verdict, failures}. Holds R1–R12 holdout checks.
  Builder has HTTP client, no filesystem access.

The front door IS the traffic channel. `deliver` calls do not leave the
process — they call the live app over localhost HTTP.

## Three flows

### 1. Order → discovery → build → gate → deploy

submit_order returns within 10s. Discovery/build/examine/deploy runs in
background. mark_build_complete is called only after deploy + health check.
order_status shows discovering → building → testing → deploying → live.

### 2. Delivery routing (idempotency)

request_id is PRIMARY KEY in deliveries. Second call returns stored response,
does nothing. Money calls use deterministic idempotency key derived from
(ticket_id, line_id, action). Deadline enforced with asyncio.wait_for around
live-app call. Timeout returns deferred; Sim Hours retries with same request_id
(no double side effect).

### 3. Change order + blue-green

current_live[product_id] = {version, port, release_id} backed by
releases.is_live column (partial unique index per product_id). Swap is two
UPDATEs inside one SQLite transaction. A concurrent reader either sees old
live or new live, never both, never neither. Old version stays alive for
rollback. report_change_live called only after the swap.

## File layout

src/harness/
  __init__.py, config.py, logging_setup.py, db.py, models.py, storage.py,
  auth.py, app.py,
  factory/{__init__,describe,submit_order,order_status,deliver}.py,
  worker.py, world_client.py, discovery.py, mold.py,
  orchestrator.py, examiner_client.py, deployer.py, traffic.py,
  model_adapter.py, guiderails.py,
  products/{__init__,refund_desk}.py

docker/examiner/{Dockerfile,entrypoint.sh}
docs/{traceability.md,architecture.md}
docs/schemas/{mold.schema.json,db.sql}
tests/{conftest,test_auth,test_storage,test_idempotency,test_rules_halden,test_deliveries_halden}.py
scripts/{dev_run.sh,examiner_up.sh,exam_bootstrap.sh}

## Database schema

See docs/schemas/db.sql. Key idempotency constraints enforced by DB:
- orders.order_id PRIMARY KEY (same order_id twice = one order)
- deliveries.request_id PRIMARY KEY (same request_id twice = first result)
- idempotency.key PRIMARY KEY (outbound money calls)

## Mold schema

See docs/schemas/mold.schema.json. Domain-neutral. Holiday change creates
mold v2 (parent_version 1) with new rules + threshold; no code change.

## Examiner isolation

Docker container. Own filesystem, own DB volume, bound to 127.0.0.1:8200.
Builder talks via POST /examine. Cannot read, modify, or enumerate checks.
Failure messages describe symptoms, not assertions.

Mutation testing (Phase 14): plant k bugs in known-good refund desk, run
examiner, count caught. Report "mutants killed / mutants planted".

## Blue-green routing

Data: current_live[product_id] = {version, port, release_id} backed by
releases.is_live with partial unique index per product_id.

Routing: atomic SQLite read, then HTTP POST to app's /handle.

Swap: two UPDATEs in one transaction (clear all is_live for product, set new).

Deployer spawns uvicorn subprocess per version, health-checks, does not kill
old version on swap. Rollback reverses the swap.

No dropped deliveries: in-flight requests complete against version they
routed to. Test: 50 deliveries at 100ms during a swap; assert every
delivery returns valid served_by_version (1 or 2), no rejected.

## Model adapter

Chain: groq → gemini → openrouter → ollama → fake.
No paid provider ever. Provider skipped if key absent.
Ollama on laptop is last resort (3.9 GiB available RAM).
fake provider is deterministic, test-only, never silent fallback in prod.

Guiderails hook: every ModelChain.call checks guiderails.budget_exceeded(run_id)
before calling. Default BUDGET_MAX_USD_PER_RUN=0.00 (no model calls until
operator raises it — correct default for interim).

Interim: 0 model calls per Halden delivery.
Friday: model calls for discovery, build, examiner, NL interpretation only.

## Not doing in Phase 2

- No Python code
- No Dockerfile
- No DB opened
- No model keys configured
- No cloudflared install (Phase 4)
