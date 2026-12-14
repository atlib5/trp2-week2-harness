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
