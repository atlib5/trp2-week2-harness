"""Release gate — call the examiner, decide pass/fail."""

from __future__ import annotations

from .examiner_client import ExaminerClient


def check_release(
    examiner: ExaminerClient,
    *,
    product_id: str,
    version: int,
    replays: list[dict],
    policy_version: int = 1,
) -> dict:
    """Ask examiner for verdict. Returns verdict dict as-is.

    Only passes policy_version kwarg when > 1 to keep compatibility with
    fake examiners that do not accept it.
    """
    if policy_version == 1:
        return examiner.examine(product_id, version, replays)
    return examiner.examine(
        product_id, version, replays, policy_version=policy_version
    )


def is_release_allowed(verdict: dict) -> bool:
    """True only when verdict is exactly 'pass'."""
    return verdict.get("verdict") == "pass"
