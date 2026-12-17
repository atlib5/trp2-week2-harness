"""Check that your model key works: one tiny call, prints latency and tokens.

    uv run python scripts/llm_check.py

Set these first (in .env or the shell), e.g. for Google AI Studio's free tier:
    LLM_API_KEY=<your key>
    LLM_MODEL=<a model AI Studio lists as free, e.g. a Flash or Flash-Lite model>
    LLM_BASE_URL=https://generativelanguage.googleapis.com/v1beta/openai   (default)
    LLM_RPM=5          (requests per minute your free tier allows)
"""
import os
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))
try:
    from dotenv import load_dotenv
    load_dotenv()
except Exception:
    pass

from harness.llm import LLM, config_from

cfg = config_from(None)
if cfg is None:
    sys.exit("No model configured. Set LLM_API_KEY and LLM_MODEL (see this file's docstring).")
print(f"source={cfg.source} model={cfg.model} base={cfg.base_url} rpm={cfg.rpm}")
from harness.llm import LLMError

llm = LLM(cfg)
t0 = time.time()
try:
    out = llm.chat([{"role": "user", "content": "Reply with exactly: ok"}], max_tokens=300)
except LLMError as e:
    msg = str(e)
    hint = ("401/403: the key is wrong, restricted, or not for this provider" if ("401" in msg or "403" in msg) else
            "404/400: the model name is wrong. Run: uv run python scripts/llm_models.py flash" if ("404" in msg or "400" in msg) else
            "429 / retries: you hit the free rate limit. Lower LLM_RPM (try 3) and wait a minute" if ("429" in msg or "retries" in msg) else
            "see the message above")
    sys.exit(f"MODEL CALL FAILED: {msg}\nHint: {hint}")
print(f"reply={out!r} in {time.time() - t0:.1f}s; tokens in/out = {llm.usage.tokens_in}/{llm.usage.tokens_out}")
if out.strip():
    print("MODEL OK")
else:
    print("EMPTY REPLY: the key and model answered but returned no text. This happens with 'thinking' "
          "models when the reply budget is used up. Try adding LLM_REASONING_EFFORT=low to .env and rerun.")
