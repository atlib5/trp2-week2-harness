"""Factory Contract v1 I/O models.

Only the input/output shapes the contract requires. Storage row shapes
live in storage.py and are plain dicts (sqlite3.Row -> dict).
"""

from __future__ import annotations

from typing import Any

from pydantic import BaseModel


class DescribeResponse(BaseModel):
    contract_version: str = "1"
    name: str
    version: str
    repo_url: str
    harnesses: list[str]
    models: list[str]


class SubmitOrderInput(BaseModel):
    order_id: str
    run_id: str
    kind: str  # "new_product" | "change"
    product_id: str | None = None
    client_name: str | None = None
    request_text: str | None = None
    world: dict[str, Any] | None = None
    virtual_now: str | None = None


class SubmitOrderOutput(BaseModel):
    accepted: bool
    product_id: str | None = None
    message: str


class OrderStatusOutput(BaseModel):
    state: str
    stage: str | None = None
    note: str | None = None
    release: dict[str, Any] | None = None


class DeliverInput(BaseModel):
    product_id: str
    request_id: str
    kind: str
    virtual_now: str | None = None
    payload: dict[str, Any]


class DeliverOutput(BaseModel):
    request_id: str
    status: str  # "handled" | "deferred" | "rejected"
    served_by_version: int | None = None
    summary: str | None = None


# ---------------------------------------------------------------------------
# Mold v1 (validated with pydantic, mirrors docs/schemas/mold.schema.json)
# ---------------------------------------------------------------------------

from datetime import datetime
from typing import Literal


class _Persona(BaseModel):
    id: str
    role: str
    topic: str | None = None


class _Client(BaseModel):
    name: str
    domain: str
    personas: list[_Persona]


class _SuccessCriterion(BaseModel):
    metric: str
    target: str


class _Problem(BaseModel):
    summary: str
    success_criteria: list[_SuccessCriterion]


class _Service(BaseModel):
    name: str
    tools: list[str]
    token_scope: Literal["factory", "app"]


class _Rule(BaseModel):
    id: str
    name: str
    text: str
    priority: int
    kind: Literal["deterministic", "judgment"]
    source_persona: str | None = None


class _Approval(BaseModel):
    channel: str
    threshold_usd: float
    approver_persona: str


class _Flow(BaseModel):
    on: str
    steps: list[str]


class _Assumption(BaseModel):
    id: str
    text: str
    source: str
    needs_confirmation: bool


class _Verification(BaseModel):
    holdout_ref: str
    cases: list[str] = []


class _Deployment(BaseModel):
    runtime: str
    entrypoint: str
    health_endpoint: str | None = None
    port_range: list[int] | None = None


class _HistoryEntry(BaseModel):
    version: int
    created_at: datetime
    parent: int | None = None
    change_summary: str


class MoldModel(BaseModel):
    schema_version: Literal["1"]
    product_id: str
    version: int
    parent_version: int | None = None
    created_at: datetime
    client: _Client
    problem: _Problem
    delivery_kinds: list[str]
    services: list[_Service]
    rules: list[_Rule]
    approval: _Approval | None = None
    flows: list[_Flow]
    assumptions: list[_Assumption]
    verification: _Verification
    deployment: _Deployment
    history: list[_HistoryEntry]
