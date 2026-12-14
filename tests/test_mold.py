"""Mold validation tests against MoldModel (mirrors schema)."""

from __future__ import annotations

from harness.discovery import build_halden_mold_v1
from harness.mold import validate_mold


def test_halden_mold_is_valid():
    mold = build_halden_mold_v1()
    errs = validate_mold(mold)
    assert errs == [], f"unexpected validation errors: {errs}"


def test_mold_missing_field_is_rejected():
    mold = build_halden_mold_v1()
    mold.pop("rules")
    errs = validate_mold(mold)
    assert any("rules" in e for e in errs)


def test_mold_bad_schema_version_is_rejected():
    mold = build_halden_mold_v1()
    mold["schema_version"] = "2"
    errs = validate_mold(mold)
    assert errs


def test_mold_bad_rule_kind_is_rejected():
    mold = build_halden_mold_v1()
    mold["rules"][0]["kind"] = "fuzzy"
    errs = validate_mold(mold)
    assert any("kind" in e for e in errs)


def test_mold_bad_service_token_scope_is_rejected():
    mold = build_halden_mold_v1()
    mold["services"][0]["token_scope"] = "other"
    errs = validate_mold(mold)
    assert errs


def test_reference_json_matches_build():
    import json
    from pathlib import Path

    ref = json.loads(
        Path("docs/molds/halden_trail_refund_desk_v1.json").read_text()
    )
    built = build_halden_mold_v1()
    # created_at differs by seconds — compare everything else
    ref.pop("created_at", None)
    built.pop("created_at", None)
    ref["history"][0].pop("created_at", None)
    built["history"][0].pop("created_at", None)
    assert ref == built
