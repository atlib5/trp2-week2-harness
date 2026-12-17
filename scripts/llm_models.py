"""List the model ids your API key can use, so you can set LLM_MODEL correctly.

    uv run python scripts/llm_models.py            # all models
    uv run python scripts/llm_models.py flash      # only ids containing "flash"

Needs LLM_API_KEY (and LLM_BASE_URL if you are not using Google AI Studio) in .env.
"""
import os
import sys

import httpx

try:
    from dotenv import load_dotenv
    load_dotenv()
except Exception:
    pass

BASE = (os.environ.get("LLM_BASE_URL") or "https://generativelanguage.googleapis.com/v1beta/openai").rstrip("/")
KEY = os.environ.get("LLM_API_KEY")
if not KEY:
    sys.exit("Set LLM_API_KEY in .env first.")

r = httpx.get(f"{BASE}/models", headers={"Authorization": f"Bearer {KEY}"}, timeout=30)
if r.status_code != 200:
    sys.exit(f"HTTP {r.status_code} from {BASE}/models: {r.text[:300]}")
ids = sorted({(m.get("id") or "").removeprefix("models/") for m in r.json().get("data", [])})
want = sys.argv[1].lower() if len(sys.argv) > 1 else ""
shown = [i for i in ids if want in i.lower()]
print(f"{len(shown)} model ids (use one as LLM_MODEL):")
for i in shown:
    print(" ", i)
