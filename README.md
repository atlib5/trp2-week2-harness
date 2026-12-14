# TRP2 Week 2 — The Verified Delivery Harness

A delivery harness that takes a client's natural-language request and turns it into a released, checked, running application, then serves that application's live traffic through its own front door.

## Submissions (all UTC)

| Submission | Due |
|---|---|
| Interim: Halden Trail Sim Hours run | **Wed 16 Dec 20:00** |
| Final 1: Friday scenario Sim Hours run | **Sat 19 Dec 20:00** |
| Final 2: Sandbox Sim Hours run | **Sat 19 Dec 20:00** |
| Final 3: Code repository | **Sat 19 Dec 20:00** |

## Status discipline

Every requirement carries one label:

- **Planned** — design exists, no code
- **Implemented** — code written, not yet run
- **Executed** — code has been run
- **Tested** — relevant tests ran and produced output
- **Verified** — actual results demonstrate the requirement works

A requirement is promoted only with evidence (command output or test result) provided by the operator and recorded in `STATUS.md`.

## Documentation

- [`STATUS.md`](STATUS.md) — current status of each capability and Halden Trail item
- [`docs/traceability.md`](docs/traceability.md) — full requirement matrix mapped to sources

## Development environment

- **Primary machine (development + runs):** laptop — Ubuntu 25.10, Intel i5-8250U, 7.2 GiB RAM, Intel UHD 620
- **Secondary machine:** office desktop (16 GiB RAM) — for later; not used yet
- **Python 3.13 + `uv`** for the harness
- **SQLite** (stdlib `sqlite3`) for the ledger, idempotency store, releases, delivery log
- **Docker** available — used for the examiner isolation boundary
- **Model strategy:** free cloud tier (Groq → Gemini → OpenRouter) with a local `ollama` adapter as last resort. Never paid. Never billed. Never a mandatory external dependency.

## Free-tier policy

No paid API, no billing enabled, no credit purchase without explicit operator approval. If a free-tier allowance is exhausted, the harness stops and reports — it does not silently fall back to a paid provider.
