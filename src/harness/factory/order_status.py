"""Factory contract: order_status tool."""

from __future__ import annotations

from ..models import OrderStatusOutput
from ..storage import Storage


def order_status(storage: Storage, order_id: str | None) -> OrderStatusOutput:
    if not order_id:
        return OrderStatusOutput(
            state="failed", stage=None, note="missing order_id", release=None
        )
    s = storage.order_status(order_id)
    if s is None:
        return OrderStatusOutput(
            state="failed",
            stage=None,
            note=f"unknown order_id: {order_id}",
            release=None,
        )
    return s
