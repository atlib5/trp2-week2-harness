"""Model access for the harness (discovery, mold synthesis, request reading).

One small client for any OpenAI-compatible chat endpoint. Where its address
and key come from, in this order:

  1. the order's `model_gateway` (graded runs; metered by Sim Hours)
  2. SIMHOURS_MODEL_OPENAI_BASE_URL / SIMHOURS_MODEL_API_KEY (the sandbox)
  3. LLM_BASE_URL / LLM_API_KEY / LLM_MODEL (development: a free tier)

If none is set, `config_from` returns None and callers use their deterministic
fallback, so the harness still runs (worse) without a model.

Free tiers have low requests-per-minute limits, so the client spaces calls
(LLM_RPM, default 8) and retries 429/5xx with backoff. Costs are NOT computed
here: Sim Hours measures cost per delivery itself when its gateway is used;
we only count calls and tokens.
"""

from __future__ import annotations

import json
import logging
import os
import re
import threading
import time
from dataclasses import dataclass, field
from typing import Any

import httpx

log = logging.getLogger(__name__)

# Google AI Studio's OpenAI-compatible endpoint: a free development option.
# The model id changes often; set LLM_MODEL to one AI Studio lists as free.
DEV_DEFAULT_BASE_URL = "https://generativelanguage.googleapis.com/v1beta/openai"


class LLMError(RuntimeError):
    pass


@dataclass
class LLMConfig:
    base_url: str
    api_key: str
    model: str
    rpm: float = 8.0
    source: str = "dev"          # gateway | sandbox | dev


@dataclass
class Usage:
    calls: int = 0
    errors: int = 0
    tokens_in: int = 0
    tokens_out: int = 0


def _pick(d: dict, *needles: str) -> str | None:
    """First string value whose key contains every needle (case-insensitive)."""
    for k, v in d.items():
        if isinstance(v, str) and all(n in k.lower() for n in needles):
            return v
    return None


def _number(value: str | None, default: float) -> float:
    """A malformed setting (e.g. two .env lines glued together) must not crash the harness."""
    try:
        return float(value) if value not in (None, "") else default
    except ValueError:
        log.warning("ignoring non-numeric setting (using %s)", default)   # never log the value
        return default


def config_from(gateway: dict | None = None, env: dict | None = None) -> LLMConfig | None:
    env = os.environ if env is None else env
    rpm = _number(env.get("LLM_RPM"), 8.0)
    model_env = env.get("LLM_MODEL") or env.get("SIMHOURS_MODEL")

    if isinstance(gateway, dict) and gateway:
        base = _pick(gateway, "openai", "url") or _pick(gateway, "openai", "base") or _pick(gateway, "url")
        key = gateway.get("api_key") or gateway.get("key") or gateway.get("token") or _pick(gateway, "key")
        model = gateway.get("model") or model_env
        models = gateway.get("models")
        if not model and isinstance(models, list) and models:
            model = models[0] if isinstance(models[0], str) else (models[0] or {}).get("id")
        if base and key and model:
            return LLMConfig(base.rstrip("/"), key, model, rpm=max(rpm, 60.0), source="gateway")
        log.warning("model_gateway present but incomplete (keys: %s); set LLM_MODEL if the model is missing",
                    sorted(gateway))

    base = env.get("SIMHOURS_MODEL_OPENAI_BASE_URL")
    key = env.get("SIMHOURS_MODEL_API_KEY")
    if base and key and model_env:
        return LLMConfig(base.rstrip("/"), key, model_env, rpm=max(rpm, 60.0), source="sandbox")

    key = env.get("LLM_API_KEY")
    if key and model_env:
        return LLMConfig((env.get("LLM_BASE_URL") or DEV_DEFAULT_BASE_URL).rstrip("/"), key, model_env,
                         rpm=rpm, source="dev")
    return None


class LLM:
    def __init__(self, cfg: LLMConfig, client: httpx.Client | None = None, sleep=time.sleep):
        self.cfg = cfg
        self.usage = Usage()
        self._c = client or httpx.Client(timeout=60)
        self._sleep = sleep
        self._lock = threading.Lock()
        self._next_ok = 0.0

    @property
    def model(self) -> str:
        return self.cfg.model

    def _space_calls(self) -> None:
        with self._lock:
            now = time.monotonic()
            wait = self._next_ok - now
            self._next_ok = max(now, self._next_ok) + 60.0 / max(self.cfg.rpm, 1.0)
        if wait > 0:
            self._sleep(wait)

    def chat(self, messages: list[dict], *, max_tokens: int = 1200, temperature: float = 0.0) -> str:
        body = {"model": self.cfg.model, "messages": messages,
                "max_tokens": max_tokens, "temperature": temperature}
        # Optional: "thinking" models can spend the whole reply budget thinking.
        # LLM_REASONING_EFFORT (e.g. low) asks the provider to think less.
        effort = os.environ.get("LLM_REASONING_EFFORT")
        if effort:
            body["reasoning_effort"] = effort
        headers = {"Authorization": f"Bearer {self.cfg.api_key}", "Content-Type": "application/json"}
        last = "no attempt"
        for attempt in range(5):
            self._space_calls()
            try:
                r = self._c.post(f"{self.cfg.base_url}/chat/completions", json=body, headers=headers)
            except httpx.TransportError as e:
                last = f"transport: {type(e).__name__}"
                self.usage.errors += 1
                self._sleep(min(2 ** attempt, 20))
                continue
            if r.status_code in (429, 500, 502, 503, 504):
                last = f"HTTP {r.status_code}"
                self.usage.errors += 1
                ra = r.headers.get("retry-after")
                self._sleep(min(float(ra) if ra and ra.replace(".", "").isdigit() else 2 ** (attempt + 1), 30))
                continue
            if r.status_code >= 400:
                self.usage.errors += 1
                raise LLMError(f"model call failed: HTTP {r.status_code}: {r.text[:200]}")
            data = r.json()
            self.usage.calls += 1
            u = data.get("usage") or {}
            self.usage.tokens_in += int(u.get("prompt_tokens") or 0)
            self.usage.tokens_out += int(u.get("completion_tokens") or 0)
            try:
                return data["choices"][0]["message"]["content"] or ""
            except Exception as e:
                raise LLMError(f"unexpected model response: {str(data)[:200]}") from e
        raise LLMError(f"model call gave up after retries ({last})")

    def complete_json(self, system: str, user: str, *, max_tokens: int = 2500) -> Any:
        """Ask for JSON only; tolerate fences/prose; one repair attempt."""
        msgs = [{"role": "system", "content": system + "\nReply with ONE JSON value and nothing else."},
                {"role": "user", "content": user}]
        text = self.chat(msgs, max_tokens=max_tokens)
        for _ in range(2):
            try:
                return parse_json(text)
            except ValueError:
                msgs += [{"role": "assistant", "content": text},
                         {"role": "user", "content": "That was not valid JSON. Return ONLY the JSON value."}]
                text = self.chat(msgs, max_tokens=max_tokens)
        return parse_json(text)


def parse_json(text: str) -> Any:
    t = (text or "").strip()
    t = re.sub(r"^```(?:json)?\s*|\s*```$", "", t, flags=re.S).strip()
    try:
        return json.loads(t)
    except Exception:
        pass
    for open_, close in (("{", "}"), ("[", "]")):
        a, b = t.find(open_), t.rfind(close)
        if a != -1 and b > a:
            try:
                return json.loads(t[a:b + 1])
            except Exception:
                continue
    raise ValueError("no JSON found")


# ---- the order's model_gateway, remembered for the stages that need a model ----
_gateway: dict | None = None
_cached: LLM | None = None
_cached_key: tuple | None = None


def set_gateway(gateway: dict | None) -> None:
    """Called by submit_order. The key is held in memory only and never logged."""
    global _gateway, _cached, _cached_key
    if isinstance(gateway, dict) and gateway:
        _gateway = gateway
        _cached = None
        log.info("model_gateway received (fields: %s)", sorted(gateway))


def get_llm() -> LLM | None:
    """The shared client for this process, or None if no model is configured."""
    global _cached, _cached_key
    cfg = config_from(_gateway)
    if cfg is None:
        return None
    key = (cfg.base_url, cfg.model, cfg.source)
    if _cached is None or _cached_key != key:
        _cached, _cached_key = LLM(cfg), key
        log.info("model: %s via %s", cfg.model, cfg.source)
    return _cached


def child_env() -> dict[str, str]:
    """Environment that lets a deployed app subprocess reach the same model.
    (The gateway key lives only in this process's memory; the child gets it via env.)"""
    cfg = config_from(_gateway)
    if cfg is None:
        return {}
    return {"LLM_BASE_URL": cfg.base_url, "LLM_API_KEY": cfg.api_key,
            "LLM_MODEL": cfg.model, "LLM_RPM": str(cfg.rpm)}
