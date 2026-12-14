"""Release gate — call the examiner, decide pass/fail."""

from __future__ import annotations

from .examiner_client import ExaminerClient


def check_release(
    examiner: ExaminerClient,
    *,
    product_id: str,
    version: int,
    replays: list[dict],
) -> dict:
    """Ask examiner for verdict. Returns verdict dict as-is."""
    return examiner.examine(product_id, version, replays)


def is_release_allowed(verdict: dict) -> bool:
    """True only when verdict is exactly 'pass'."""
    return verdict.get("verdict") == "pass"
