"""Environment-driven configuration.

Loaded once at process start. Real secrets come from .env (never committed)
via python-dotenv. This module never reads secret files directly.
"""

from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path

from dotenv import load_dotenv

# Silent no-op if no .env exists. Never overwrites already-set env vars.
load_dotenv()


@dataclass(frozen=True)
class Config:
    # --- Sim Hours ---
    simhours_registration_secret: str
    simhours_front_door_url: str
    simhours_harness_name: str

    # --- Model providers (optional; absent = skipped in chain) ---
    groq_api_key: str | None
    gemini_api_key: str | None
    openrouter_api_key: str | None
    ollama_host: str
    ollama_model: str

    # --- Harness runtime ---
    harness_host: str
    harness_port: int
    harness_db_path: Path
    harness_log_level: str

    # --- Guiderails (test mode only) ---
    budget_max_usd_per_run: float
    kill_switch_enabled: bool

    @classmethod
    def from_env(cls, *, require_secret: bool = False) -> "Config":
        secret = os.environ.get("SIMHOURS_REGISTRATION_SECRET", "")
        if require_secret and (
            not secret or secret == "replace-me-once-registered"
        ):
            raise RuntimeError(
                "SIMHOURS_REGISTRATION_SECRET is not set. "
                "Copy .env.example to .env and fill in the registration secret."
            )
        return cls(
            simhours_registration_secret=secret,
            simhours_front_door_url=os.environ.get("SIMHOURS_FRONT_DOOR_URL", ""),
            simhours_harness_name=os.environ.get(
                "SIMHOURS_HARNESS_NAME", "trp2-week2-harness"
            ),
            groq_api_key=os.environ.get("GROQ_API_KEY") or None,
            gemini_api_key=os.environ.get("GEMINI_API_KEY") or None,
            openrouter_api_key=os.environ.get("OPENROUTER_API_KEY") or None,
            ollama_host=os.environ.get("OLLAMA_HOST", "http://127.0.0.1:11434"),
            ollama_model=os.environ.get("OLLAMA_MODEL", "deepseek-coder:6.7b"),
            harness_host=os.environ.get("HARNESS_HOST", "127.0.0.1"),
            harness_port=int(os.environ.get("HARNESS_PORT", "8090")),
            harness_db_path=Path(
                os.environ.get("HARNESS_DB_PATH", "./data/harness.db")
            ),
            harness_log_level=os.environ.get("HARNESS_LOG_LEVEL", "INFO"),
            budget_max_usd_per_run=float(
                os.environ.get("BUDGET_MAX_USD_PER_RUN", "0.0")
            ),
            kill_switch_enabled=os.environ.get(
                "KILL_SWITCH_ENABLED", "false"
            ).lower() == "true",
        )
