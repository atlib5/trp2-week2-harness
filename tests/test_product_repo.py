"""The harness creates a git repo per product, with issues and commits that name the run."""
import subprocess
from pathlib import Path

import pytest

from harness.product_repo import build_product_repo

MOLD = {"summary": "pantry box desk", "rules": [{"id": "R1", "text": "x", "source": "persona:ana"}],
        "unknowns": ["u"], "built_with": {"model": "m"}}


def git(repo, *a):
    return subprocess.run(["git", *a], cwd=repo, capture_output=True, text=True).stdout.strip()


@pytest.fixture(autouse=True)
def products(tmp_path, monkeypatch):
    monkeypatch.setenv("HARNESS_PRODUCTS_DIR", str(tmp_path / "products"))


def test_a_new_product_gets_its_own_repo_issue_commit_and_tag(tmp_path):
    info = build_product_repo(product_id="larkspur", version=1, run_id="RUN-1", order_id="O-1",
                              mold=MOLD, request_text="Run the box desk.")
    repo = Path(info["path"])
    assert (repo / ".git").is_dir() and (repo / "mold.json").exists() and (repo / "RELEASE.md").exists()
    issue = next((repo / "issues").glob("0001-*.md")).read_text()
    assert "RUN-1" in issue and "Run the box desk." in issue
    msg = git(repo, "log", "-1", "--format=%B")
    assert "closes issue 0001" in msg and "run RUN-1" in msg and "order O-1" in msg
    assert info["tag"] == "v1.0.0" and git(repo, "rev-parse", "v1.0.0") == info["commit_sha"] == git(repo, "rev-parse", "HEAD")
    assert len(info["commit_sha"]) == 40


def test_a_change_order_adds_a_second_issue_commit_and_tag(tmp_path):
    build_product_repo(product_id="larkspur", version=1, run_id="RUN-1", order_id="O-1", mold=MOLD, request_text="r")
    mold2 = {**MOLD, "change_log": [{"field": "limit", "old": 300, "new": 150, "reason": "change order"}]}
    info = build_product_repo(product_id="larkspur", version=2, run_id="RUN-1", order_id="C-1", mold=mold2,
                              request_text="Limit drops to $150.", kind="change")
    repo = Path(info["path"])
    assert sorted(p.name[:4] for p in (repo / "issues").glob("*.md")) == ["0001", "0002"]
    assert "limit: 300 -> 150" in next((repo / "issues").glob("0002-*.md")).read_text()
    assert git(repo, "tag", "--list").split() == ["v1.0.0", "v2.0.0"]
    assert git(repo, "rev-list", "--count", "HEAD") == "2"
    assert "change(larkspur)" in git(repo, "log", "-1", "--format=%s") and "order C-1" in git(repo, "log", "-1", "--format=%B")


def test_building_the_same_version_twice_does_not_add_a_commit(tmp_path):
    a = build_product_repo(product_id="p", version=1, run_id="R", order_id="O", mold=MOLD, request_text="r")
    b = build_product_repo(product_id="p", version=1, run_id="R", order_id="O", mold=MOLD, request_text="r")
    assert a["commit_sha"] == b["commit_sha"] and git(a["path"], "rev-list", "--count", "HEAD") == "1"
