"""Discovery tests with mocked world."""

from __future__ import annotations

import json

import httpx

from harness.db import init_db, open_db
from harness.discovery import (
    HALDEN_PRODUCT_ID,
    HALDEN_QUESTIONS,
    discover_halden,
)
from harness.storage import Storage
from harness.world_client import WorldClient

URL = "https://world.example.test/mcp"
FACTORY = "f"
APP = "a"


def make_mock_world(answers_by_persona: dict[str, str]) -> httpx.MockTransport:
    """Return a transport that answers view + ask_person from a dict."""

    def handler(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content)
        name = body["params"]["name"]
        args = body["params"]["arguments"]
        if name == "view":
            return httpx.Response(
                200,
                json={
                    "jsonrpc": "2.0",
                    "id": body["id"],
                    "result": {
                        "structuredContent": {
                            "virtual_now": "2026-12-14T06:00:00Z",
                            "personas": [
                                {"id": pid, "role": "tester"}
                                for pid in HALDEN_QUESTIONS
                            ],
                        }
                    },
                },
            )
        if name == "ask_person":
            pid = args["persona_id"]
            return httpx.Response(
                200,
                json={
                    "jsonrpc": "2.0",
                    "id": body["id"],
                    "result": {
                        "structuredContent": {
                            "answer": answers_by_persona.get(pid, "no answer")
                        }
                    },
                },
            )
        raise AssertionError(f"unexpected tool: {name}")

    return httpx.MockTransport(handler)


def test_discover_halden_records_questions(tmp_path):
    conn = open_db(tmp_path / "h.db")
    init_db(conn)
    storage = Storage(conn)
    transport = make_mock_world({"rosa": "answer-from-rosa"})
    client = WorldClient(URL, FACTORY, APP, transport=transport)

    mold = discover_halden(client, storage, order_id="O1")

    assert mold["product_id"] == HALDEN_PRODUCT_ID
    assert mold["version"] == 1

    qs = [q for q in storage.get_questions("O1") if q["persona_id"] != "policy_page"]
    total_expected = sum(len(q) for q in HALDEN_QUESTIONS.values())
    assert len(qs) == total_expected
    # All personas answered
    persona_ids = {q["persona_id"] for q in qs}
    assert persona_ids == set(HALDEN_QUESTIONS)
    conn.close()


def test_discover_halden_returns_valid_mold(tmp_path):
    from harness.mold import validate_mold

    conn = open_db(tmp_path / "h.db")
    init_db(conn)
    storage = Storage(conn)
    client = WorldClient(
        URL, FACTORY, APP, transport=make_mock_world({})
    )
    mold = discover_halden(client, storage, order_id="O1")
    errs = validate_mold(mold)
    assert errs == []
    conn.close()
