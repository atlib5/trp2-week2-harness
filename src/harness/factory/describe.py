"""Factory contract: describe tool."""

from __future__ import annotations

from ..models import DescribeResponse

REPO_URL = "https://github.com/atlib5/trp2-week2-harness"
HARNESS_VERSION = "0.1.0"


def describe() -> DescribeResponse:
    """Return harness identity. Answers within 5 s (contract F3)."""
    return DescribeResponse(
        contract_version="1",
        name="trp2-week2-harness",
        version=HARNESS_VERSION,
        repo_url=REPO_URL,
        # What coding harnesses / models we route to. Interim is deterministic
        # (0 model calls per Halden delivery); Friday adds real model routing.
        harnesses=["trp2-deterministic"],
        models=["fake"],
    )
