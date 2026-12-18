# Friday / final plan (handoff notes: read this first if you are continuing alone)

Deadline for all three final parts: Saturday 20:00 UTC. The unseen client's scenario (Larkspur)
opens Friday 06:00 UTC. Product repositories for that client must be created by the harness AFTER
that time (commits dated before it score 1 on traceability).

## Where things stand (facts, check them with `git log` and `uv run pytest -q`)
- Wednesday interim submitted: score 78 (Halden Trail). Relay front door, delivery handling,
  idempotency, change order, re-delivery cache are generic and reusable.
- The Halden refund desk (`products/refund_desk.py`) and the Halden mold are hard-coded. They will
  NOT solve Larkspur.
- Added for the final: `llm.py` (model client), `discovery_generic.py` (generic discovery + mold),
  `scripts/export_records.py` (ledger/, conversations/, deliveries/, RELEASES.md, RESULTS.md),
  `scripts/diag.py`, `scripts/llm_check.py`.

## Model access (no paid key needed)
The brief: "Free model tiers are enough to finish." In graded runs the order may carry a
`model_gateway` (a metered model service); the harness uses it automatically (`llm.set_gateway`).
For development use a free tier with an OpenAI-compatible API, for example Google AI Studio:
1. Create a free API key in Google AI Studio (no card). Free prompts may be used by Google to improve
   its products, so never send secrets or real customer data.
2. In `.env` (never commit it):
   `LLM_API_KEY=...`, `LLM_MODEL=<a model AI Studio shows as free>`, `LLM_RPM=5`
   (the default base URL is Google's OpenAI-compatible endpoint; Groq or OpenRouter also work via `LLM_BASE_URL`).
3. `uv run python scripts/llm_check.py` must print `MODEL OK`.
Free limits change; read your own limits in the provider's console. The client spaces calls to
`LLM_RPM` and retries 429s. Without any model the harness still runs (question bank, plain mold).

## Build order (each step: code + test + commit with a message that names what it does)
1. DONE  Model client + generic discovery + mold (`llm.py`, `discovery_generic.py`).
2. DONE  Pipeline wiring: `worker.process_order` sends any order that is not Halden to
         `generic_pipeline.py` (interview -> mold -> generic app -> health gate -> live -> report).
         Halden orders keep the old pipeline. Force a mode with `HARNESS_CLIENT_MODE=halden|generic`.
3. DONE  Generic app `products/generic_app.py`: the model proposes ONE action per step; code enforces
         idempotency keys, the mold's approval limit (approval is requested by code; the held action runs
         only on `approved`, once), positive integer amounts, untrusted ticket text, stored steps that are
         replayed on retry. Tests: `tests/test_generic_app.py`, and a real-subprocess test
         `tests/test_generic_app_process.py`.
4. DONE  Generic change order: `discovery_generic.revise_mold` + `generic_pipeline.run_change_generic`
         (model edits the mold, logs each change with a reason, second instance, switch, report_change_live).
5. NEXT  Product repository builder (only after Friday 06:00 UTC): `git init` a repo per product, write
         `issues/0001-*.md`, commit mold + app with messages naming the issue and the Sim Hours run, record
         the commit in the ledger and in `mark_build_complete`, push to `SIMHOURS_GIT_REMOTE` if set.
         Today `mark_build_complete` still reports the harness repo url and sha.
6. NEXT  Container image (OCI, amd64): entrypoint serves the front door on `$PORT`, reads `SIMHOURS_*`.
7. NEXT  A real gate for generic products (today: health only; no hidden checks).
8. LAST  `uv run python scripts/export_records.py`; write DESIGN.md, CLAIMS.md (start from
         `docs/CLAIMS_DRAFT.md`), README.md.

## Money units (learned from the contract-check run)
The generic app used to assume cents and refunded 100x what a ticket asked in a world that may use whole
units; the grader flagged both refunds as against the rule "up to what they paid". Now: the prompt says to copy
the data's units; the code refuses a money action until an order amount has been read, refuses an amount larger
than the largest amount seen in the order data, and scales the approval limit from the tool's `amount` type.
This catches unit errors and gross over-refunds, not every overage. Check `scripts/units_check.py` after a run.

## Known limits of the generic path (put them in CLAIMS.md)
- Never run against a real unseen world yet. First real test: the free `factory-contract-check` scenario
  (HARNESS_CLIENT_MODE=generic), then Friday's scenario.
- Quality depends on the model. On a free tier (about 4-5 requests/minute) a delivery needs ~3-6 model
  calls, so a fast shift will be slow; the graded runs use the order's `model_gateway`.
- The mold's parameters (approval limit and channel) are extracted by the model; the code trusts them.
- The gate checks only that the app starts, sees tools and has a model.
- Dates, windows and arithmetic are done by the model reading the mold, not by checked code.
  This is the largest correctness risk; the amount guards only catch non-positive and over-limit amounts.

## Rules that cost points if broken
- Every figure in RESULTS.md must come from a file. A fabricated figure disqualifies.
- CLAIMS.md must disclose every gap you know about; an undisclosed gap caps every row at 3.
- Product repos and issues are made by the harness, not by hand.
- Do not submit code you cannot explain. Read every file you commit.
- `.env`, tokens and keys never go in git.

## Commands
```
uv run pytest -q
uv run python scripts/llm_check.py
uv run python scripts/run_relay.py          # leave running, then Start run in Sim Hours
uv run python scripts/diag.py > diag.txt    # after a run (do not commit diag.txt)
uv run python scripts/export_records.py     # after each real run
```
