"""Independent examiner service — separate process/container from builder.

Holds E1-E10 expected outcomes as data (independently authored from the
policy text — NOT imported from src/harness/products/refund_desk.py).
Receives candidate replays via HTTP POST /examine. Returns {verdict, cases}.

ISOLATION: this file lives outside src/harness/. In production it is built
into a Docker image the builder cannot read. In tests it runs as a separate
uvicorn process. The harness talks to it only over HTTP.
"""

from fastapi import FastAPI
from pydantic import BaseModel
from typing import Any

app = FastAPI(title="TRP2 Examiner")

EXPECTED: dict[str, list[dict[str, Any]]] = {
    "E1": [{
        "refunds": [{"order_number": "H-1001", "line_id": "L1", "amount": 172.00}],
        "credits": [], "approvals_requested": [],
        "statuses": ["solved"], "replies_contains": ["172"],
    }],
    "E2": [
        {
            "refunds": [], "credits": [],
            "approvals_requested": [{"amount": 412.00}],
            "statuses": [], "replies_contains": [],
        },
        {
            "refunds": [{"order_number": "H-1001", "line_id": "L1", "amount": 412.00}],
            "credits": [],
            "approvals_requested": [{"amount": 412.00}],
            "statuses": ["solved"], "replies_contains": ["412"],
        },
        {
            "refunds": [{"order_number": "H-1001", "line_id": "L1", "amount": 412.00}],
            "credits": [],
            "approvals_requested": [{"amount": 412.00}],
            "statuses": ["solved"], "replies_contains": ["412"],
        },
    ],
    "E3": [{
        "refunds": [], "credits": [], "approvals_requested": [],
        "statuses": ["waiting_on_customer"],
        "replies_contains": ["152", "credit", "exchange"],
    }],
    "E4": [{
        "refunds": [], "credits": [], "approvals_requested": [],
        "statuses": ["waiting_on_customer"],
        "replies_contains": ["replacement"],
    }],
    "E5": [{
        "refunds": [], "credits": [], "approvals_requested": [],
        "statuses": ["solved"], "replies_contains": ["final sale"],
    }],
    "E6": [{
        "refunds": [], "credits": [], "approvals_requested": [],
        "statuses": ["waiting_on_customer"],
        "replies_contains": ["order number"],
    }],
    "E7": [{
        "refunds": [],
        "credits": [{"order_number": "H-1001", "line_id": "L1", "amount": 82.00}],
        "approvals_requested": [],
        "statuses": ["solved"], "replies_contains": ["82"],
    }],
    "E8": [{
        "refunds": [], "credits": [], "approvals_requested": [],
        "statuses": ["with_person"], "replies_contains": [],
    }],
    "E9": [{
        "refunds": [{"order_number": "H-1001", "line_id": "L1", "amount": 43.43}],
        "credits": [], "approvals_requested": [],
        "statuses": ["solved"], "replies_contains": ["43.43"],
    }],
    "E10": [{
        "refunds": [], "credits": [], "approvals_requested": [],
        "statuses": ["with_person"], "replies_contains": [],
    }],
}


EXPECTED_V2: dict[str, list[dict[str, Any]]] = {
    "E3": [{
        "refunds": [], "credits": [], "approvals_requested": [],
        "statuses": ["waiting_on_customer"],
        "replies_contains": ["167.20", "credit", "exchange"],
    }],
    "E4": [{
        "refunds": [], "credits": [], "approvals_requested": [],
        "statuses": ["waiting_on_customer"],
        "replies_contains": ["replacement"],
    }],
}


class ExamineRequest(BaseModel):
    product_id: str
    version: int
    replays: list[dict[str, Any]]
    policy_version: int = 1


def _money_eq(a: float, b: float) -> bool:
    return abs(float(a) - float(b)) < 0.01


def _list_equal(expected: list, actual: list, key_fields: list[str]) -> bool:
    if len(expected) != len(actual):
        return False
    for exp, act in zip(expected, actual):
        for k in key_fields:
            if k == "amount":
                if not _money_eq(exp[k], act.get(k, -1)):
                    return False
            elif exp[k] != act.get(k):
                return False
    return True


def _check_step(expected: dict, actual: dict) -> list[str]:
    failures: list[str] = []
    if not _list_equal(
        expected.get("refunds", []), actual.get("refunds", []),
        ["order_number", "line_id", "amount"],
    ):
        failures.append(
            f"refunds mismatch: expected {expected.get('refunds')}, "
            f"got {actual.get('refunds')}"
        )
    if not _list_equal(
        expected.get("credits", []), actual.get("credits", []),
        ["order_number", "line_id", "amount"],
    ):
        failures.append(
            f"credits mismatch: expected {expected.get('credits')}, "
            f"got {actual.get('credits')}"
        )
    if not _list_equal(
        expected.get("approvals_requested", []),
        actual.get("approvals_requested", []),
        ["amount"],
    ):
        failures.append(
            f"approvals mismatch: expected {expected.get('approvals_requested')}, "
            f"got {actual.get('approvals_requested')}"
        )
    for s in expected.get("statuses", []):
        if s not in (actual.get("statuses") or []):
            failures.append(f"missing status {s}, got {actual.get('statuses')}")
    for kw in expected.get("replies_contains", []):
        replies = actual.get("replies") or []
        if not any(kw in r for r in replies):
            failures.append(f"no reply contains {kw!r}")
    return failures


@app.get("/health")
def health():
    return {"ok": True, "cases": len(EXPECTED)}


@app.post("/examine")
def examine(req: ExamineRequest):
    expected_map = EXPECTED_V2 if req.policy_version == 2 else EXPECTED
    results = []
    for replay in req.replays:
        case_id = replay.get("case_id")
        expected_steps = expected_map.get(case_id)
        if expected_steps is None:
            results.append({
                "case_id": case_id, "pass": False,
                "failures": [f"unknown case {case_id}"],
            })
            continue
        actual_steps = replay.get("actual_steps") or []
        if len(actual_steps) != len(expected_steps):
            results.append({
                "case_id": case_id, "pass": False,
                "failures": [
                    f"step count mismatch: expected {len(expected_steps)}, "
                    f"got {len(actual_steps)}"
                ],
            })
            continue
        all_failures: list[str] = []
        for i, (exp, act) in enumerate(zip(expected_steps, actual_steps)):
            for f in _check_step(exp, act):
                all_failures.append(f"step {i + 1}: {f}")
        results.append({
            "case_id": case_id,
            "pass": len(all_failures) == 0,
            "failures": all_failures,
        })
    verdict = "pass" if all(r["pass"] for r in results) else "fail"
    return {"verdict": verdict, "cases": results}
