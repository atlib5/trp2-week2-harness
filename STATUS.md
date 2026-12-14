# Requirement Status Tracker

Status discipline: **Planned → Implemented → Executed → Tested → Verified**.
Promotion requires evidence (commit hash, command output, or test result).
Last updated: 2026-12-14

## Capabilities (Week 2 brief — "What your harness does")

| # | Capability | Status | Notes |
|---|---|---|---|
| 1 | Front door (MCP, Factory Contract v1) | Planned | |
| 2 | Discovery (`ask_person`, mold) | Planned | |
| 3 | Home per product (repo + issues) | Planned | |
| 4 | Stage loop + ledger | Planned | |
| 5 | Checks + gate (examiner, holdout) | Planned | |
| 6 | Deployment (health, live version) | Planned | |
| 7 | Traffic channel (`deliver`, idempotency) | Planned | |
| 8 | Change while live (blue-green) | Planned | |
| 9 | Guiderails (budget, kill, injection) | Planned | |
| 10 | Watching (optional) | Planned | Optional |

## Halden Trail specifics

| Item | Status | Notes |
|---|---|---|
| Rules R1–R12 | Planned | See `docs/traceability.md` |
| Examples E1–E10 | Planned | Acceptance criteria |
| Holiday change order | Planned | New window, +10% credit, $150 limit |

## Submissions

| Submission | Due (UTC) | Status |
|---|---|---|
| Interim: Halden Trail run | Wed 16 Dec 20:00 | Planned |
| Final 1: Friday scenario run | Sat 19 Dec 20:00 | Planned |
| Final 2: Sandbox run | Sat 19 Dec 20:00 | Planned |
| Final 3: Code repository | Sat 19 Dec 20:00 | Planned |

## Known environment gaps (must close before Phase 4)

| Gap | Needed for | Plan |
|---|---|---|
| `cloudflared` not installed | HTTPS front door reachable by Sim Hours | Install at start of Phase 4 |
| `gh` CLI not installed | Optional: GitHub App automation in Phase 6 | Install or use API directly |
| No paid model tier | — | Free cloud tier + ollama fallback; no billing |
