"""One git repository per product, built by the harness while it builds the product.

products/<product_id>/            (a separate git repo; not part of the harness repo)
    mold.json                     the specification this version was built from
    README.md, RELEASE.md         what it is, which run/order/harness commit built it
    issues/0001-<slug>.md         the issue each commit closes (request text, acceptance, change log)
Commits name the issue, the Sim Hours run and the order; every version is tagged vN.0.0.

Honest limits (see CLAIMS.md): the deployable app is the harness's generic app, selected by
the mold, so the product repo holds the mold, not generated source code. Issues are files in
the repo, not a hosted tracker. Nothing is pushed unless PRODUCT_GIT_REMOTE is set.
A failure here never fails a build: the caller treats the commit sha as optional.
"""

from __future__ import annotations

import hashlib
import json
import logging
import os
import re
import subprocess
from pathlib import Path

log = logging.getLogger(__name__)


def products_dir() -> Path:
    return Path(os.environ.get("HARNESS_PRODUCTS_DIR") or "products")


def _git(repo: Path, *args: str, check: bool = True) -> str:
    r = subprocess.run(["git", *args], cwd=repo, capture_output=True, text=True, timeout=60,
                       env={**os.environ, "GIT_AUTHOR_NAME": "trp2-harness", "GIT_AUTHOR_EMAIL": "harness@localhost",
                            "GIT_COMMITTER_NAME": "trp2-harness", "GIT_COMMITTER_EMAIL": "harness@localhost"})
    if check and r.returncode != 0:
        raise RuntimeError(f"git {' '.join(args)} failed: {r.stderr.strip()[:300]}")
    return r.stdout.strip()


def _slug(text: str) -> str:
    return (re.sub(r"[^a-z0-9]+", "-", (text or "").lower()).strip("-") or "issue")[:40]


def _harness_sha() -> str:
    try:
        root = Path(__file__).resolve().parents[2]
        return subprocess.run(["git", "rev-parse", "HEAD"], cwd=root, capture_output=True, text=True,
                              timeout=10).stdout.strip() or "unknown"
    except Exception:
        return "unknown"


def build_product_repo(*, product_id: str, version: int, run_id: str, order_id: str, mold: dict,
                       request_text: str, kind: str = "new_product") -> dict:
    """Create/extend the product repo and commit this version. Returns {"commit_sha", "path", "tag"}.
    Idempotent: if the version tag already exists the existing commit is returned."""
    repo = products_dir() / product_id
    repo.mkdir(parents=True, exist_ok=True)
    if not (repo / ".git").exists():
        _git(repo, "init", "-q", "-b", "main")
    tag = f"v{version}.0.0"
    if _git(repo, "tag", "--list", tag, check=False):
        return {"commit_sha": _git(repo, "rev-list", "-n", "1", tag), "path": str(repo), "tag": tag}

    issues = repo / "issues"
    issues.mkdir(exist_ok=True)
    number = len(list(issues.glob("*.md"))) + 1
    title = (f"Build the {mold.get('summary') or product_id}" if kind == "new_product"
             else f"Apply change order {order_id}")
    issue_name = f"{number:04d}-{_slug(title)}.md"
    change_log = mold.get("change_log") or []
    (issues / issue_name).write_text("\n".join([
        f"# Issue {number:04d}: {title[:120]}", "",
        f"- opened by: harness, Sim Hours run `{run_id}`, order `{order_id}` ({kind})",
        "- status: closed by the commit that adds this file", "",
        "## Request", (request_text or "(none)").strip()[:2000], "",
        "## Acceptance",
        "- the mold lists every rule with the person who said it; assumptions are under `defaults` with a reason, "
        "gaps under `unknowns`",
        "- money rules, approval limits and channels come from the mold, not from the code", "",
        *(["## Changes made", *[f"- {c.get('field')}: {c.get('old')} -> {c.get('new')} ({c.get('reason')})"
                                for c in change_log]] if change_log else []), ""]))

    mold_text = json.dumps(mold, indent=2, default=str)
    (repo / "mold.json").write_text(mold_text)
    (repo / "README.md").write_text(
        f"# {product_id}\n\nBuilt by the TRP2 harness from an interview with the client's people.\n"
        f"The deployable app is the harness's generic app driven by `mold.json` "
        f"({len(mold.get('rules', []))} rules, {len(mold.get('unknowns', []))} unknowns).\n")
    (repo / "RELEASE.md").write_text("\n".join([
        f"# Release {tag}", "", f"- product: {product_id}", f"- Sim Hours run: {run_id}", f"- order: {order_id} ({kind})",
        f"- mold sha256: {hashlib.sha256(mold_text.encode()).hexdigest()[:16]}",
        f"- built with model: {(mold.get('built_with') or {}).get('model')}",
        f"- harness commit: {_harness_sha()}", ""]))

    _git(repo, "add", "-A")
    verb = "feat" if kind == "new_product" else "change"
    msg = (f"{verb}({product_id}): {tag} {'from interview' if kind == 'new_product' else 'from change order'}, "
           f"closes issue {number:04d} [run {run_id}, order {order_id}]\n\n"
           f"Issue: issues/{issue_name}\nRun: {run_id}\nOrder: {order_id}\nHarness: {_harness_sha()}\n")
    _git(repo, "commit", "-q", "-m", msg)
    _git(repo, "tag", tag)
    sha = _git(repo, "rev-parse", "HEAD")
    remote = os.environ.get("PRODUCT_GIT_REMOTE")
    if remote:
        try:
            if "origin" not in _git(repo, "remote").split():
                _git(repo, "remote", "add", "origin", remote.format(product_id=product_id))
            _git(repo, "push", "-q", "origin", "main", "--tags")
        except Exception as e:                      # pushing is best effort
            log.warning("push failed (repo is committed locally): %s", e)
    return {"commit_sha": sha, "path": str(repo), "tag": tag}
