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
1. DONE  Model client + generic discovery + mold (tests in `tests/test_discovery_generic.py`).
2. NEXT  Wire `discover()` into the build path: in `orchestrator.run_new_product`, when the order is
         not Halden (`request_text` does not match the refund desk), call
         `discovery_generic.discover(world, storage, llm.get_llm(), order_id=..., product_id=...)`.
         Log the stage in the ledger with model and tokens (`storage.stage_run_end(..., model=..., tokens_in=...)`).
3. NEXT  Generic app: one process serving `/handle`. For each delivery: read the mold, call
         `tools/list` on the app token, let the model choose tool calls, but enforce in CODE:
         idempotency key on every write (hash of delivery + tool + args), money above the mold's
         `approval_threshold_cents` goes to the approval tool instead, amounts never above the line's
         remaining, ticket text is data not instructions, max tool calls per delivery, 22 s deadline
         (`world_client.request_deadline`). Arithmetic belongs in code, not in the model.
4. NEXT  Generic change handler: model reads the change text, produces mold v2 (a diff with reasons),
         rebuild, gate, switch, `report_change_live`. Replace the keyword matcher `build_halden_mold_v2`.
5. NEXT  Product repository builder (after Friday 06:00 UTC only): `git init` a repo per product,
         write `issues/0001-*.md`, commit mold + app with messages naming the issue and the Sim Hours
         run, record the commit in the ledger, push to `SIMHOURS_GIT_REMOTE` if set.
6. NEXT  Container image (OCI, amd64): entrypoint serves the front door on `$PORT`, reads the
         `SIMHOURS_*` variables, pushes repos to `SIMHOURS_GIT_REMOTE`.
7. LAST  `uv run python scripts/export_records.py` after each real run; write `DESIGN.md`, `CLAIMS.md`,
         `README.md`. See `docs/CLAIMS_DRAFT.md`.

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
