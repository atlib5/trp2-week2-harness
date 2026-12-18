"""Shared pytest fixtures for storage-layer tests."""

from __future__ import annotations

# Tests must not depend on a developer's .env. harness.config calls load_dotenv() on import
# and never overrides a variable that is already set, so pin these BEFORE anything imports it.
# (An empty value counts as "not configured".) This also keeps tests from using a real model key.
import os
import tempfile

os.environ["HARNESS_DATA_DIR"] = tempfile.mkdtemp(prefix="harness-test-data-")
os.environ["HARNESS_PRODUCTS_DIR"] = tempfile.mkdtemp(prefix="harness-test-products-")
os.environ.pop("PRODUCT_GIT_REMOTE", None)

for _k, _v in {
    "HARNESS_CLIENT_MODE": "auto",
    "LLM_API_KEY": "", "LLM_MODEL": "", "LLM_BASE_URL": "", "LLM_RPM": "", "LLM_REASONING_EFFORT": "",
    "SIMHOURS_MODEL_API_KEY": "", "SIMHOURS_MODEL_OPENAI_BASE_URL": "", "SIMHOURS_MODEL": "",
}.items():
    os.environ[_k] = _v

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
