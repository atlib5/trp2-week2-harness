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
