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
llm = LLM(cfg)
t0 = time.time()
out = llm.chat([{"role": "user", "content": "Reply with exactly: ok"}], max_tokens=20)
print(f"reply={out!r} in {time.time() - t0:.1f}s; tokens in/out = {llm.usage.tokens_in}/{llm.usage.tokens_out}")
print("MODEL OK" if out.strip() else "EMPTY REPLY: check the model name")
