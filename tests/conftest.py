"""Shared pytest fixtures for storage-layer tests."""

from __future__ import annotations

import pytest

from harness.db import init_db, open_db
from harness.storage import Storage


@pytest.fixture
def conn(tmp_path):
    c = open_db(tmp_path / "harness.db")
    init_db(c)
    yield c
    c.close()


@pytest.fixture
def storage(conn):
    return Storage(conn)


import pytest


@pytest.fixture(autouse=True)
def _no_background_build(monkeypatch):
    """In-process tests must not start the orchestrator; e2e tests run the
    front door as a subprocess and are unaffected."""
    monkeypatch.setattr("harness.app.enqueue", lambda *a, **k: None)
