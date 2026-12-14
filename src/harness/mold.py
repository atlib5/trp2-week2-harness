"""Mold validation and persistence helpers.

Validation uses pydantic MoldModel (in models.py). Domain-neutral; the
schema lives at docs/schemas/mold.schema.json.
"""

from __future__ import annotations

from typing import Any

from pydantic import ValidationError

from .models import MoldModel
from .storage import Storage


def validate_mold(mold: dict[str, Any]) -> list[str]:
    """Return list of validation error strings. Empty = valid."""
    try:
        MoldModel.model_validate(mold)
        return []
    except ValidationError as e:
        return [
            f"{'.'.join(str(p) for p in err['loc'])}: {err['msg']}"
            for err in e.errors()
        ]


def save_mold(storage: Storage, mold: dict[str, Any]) -> None:
    errs = validate_mold(mold)
    if errs:
        raise ValueError(f"mold invalid: {errs}")
    storage.save_mold(mold["product_id"], mold["version"], mold)


def load_reference_mold(path) -> dict[str, Any]:
    import json
    from pathlib import Path

    return json.loads(Path(path).read_text())
