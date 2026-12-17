"""Deployer — spawn a live app subprocess and health-check it.

The deployer:
  1. Spawns `uvicorn harness.products.app:create_app --factory` on the given port
  2. Polls /health up to timeout seconds
  3. On success, inserts a releases row (is_live=0) and remembers the process
  4. On failure, kills the subprocess and raises

Caller (orchestrator, Phase 8) decides when to swap it live via storage.swap_live.

Known limitation (interim): subprocesses are children of the harness process.
If the harness restarts, orphans may remain. Cleanup runs on graceful shutdown
via Deployer.shutdown_all(). Production would use a process supervisor.
"""

from __future__ import annotations

import logging
import os
import subprocess
import sys
import time
from pathlib import Path

import httpx

from .storage import Storage

log = logging.getLogger(__name__)


class Deployer:
    def __init__(self, storage: Storage):
        self.storage = storage
        # port -> subprocess.Popen
        self._processes: dict[int, subprocess.Popen] = {}

    def deploy(
        self,
        product_id: str,
        version: int,
        port: int,
        *,
        world_url: str,
        app_token: str,
        policy_version: int = 1,
        db_path: str | Path | None = None,
        health_timeout: float = 30.0,
        app_module: str = "harness.products.app:create_app",
        extra_env: dict[str, str] | None = None,
    ) -> int:
        """Spawn the live app on `port` and health-check it. Returns the port."""
        if port in self._processes:
            raise RuntimeError(
                f"port {port} already has a managed process (version in flight?)"
            )

        env = os.environ.copy()
        env.update(
            {
                "PRODUCT_ID": product_id,
                "POLICY_VERSION": str(policy_version),
                "WORLD_URL": world_url,
                "WORLD_APP_TOKEN": app_token,
                "HARNESS_DB_PATH": str(db_path or "./data/harness.db"),
                # Make `harness.*` importable in the child process.
                "PYTHONPATH": str(Path(__file__).resolve().parents[1]),
            }
        )

        env.update(extra_env or {})
        proc = subprocess.Popen(
            [
                sys.executable,
                "-m",
                "uvicorn",
                app_module,
                "--factory",
                "--host",
                "127.0.0.1",
                "--port",
                str(port),
                "--log-level",
                "warning",
            ],
            env=env,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
        self._processes[port] = proc

        if not self._wait_healthy(proc, port, timeout=health_timeout):
            # Cleanup and fail
            self.stop(port)
            raise RuntimeError(
                f"live app did not become healthy on port {port} within "
                f"{health_timeout}s"
            )

        # Record release in DB with is_live=0 (caller decides when to swap)
        self.storage.insert_release(
            product_id,
            version,
            port=port,
            is_live=0,
            notes=f"deployed by Deployer on {port}",
        )
        log.info(
            "deployed %s v%d on port %d (pid %d)",
            product_id, version, port, proc.pid,
        )
        return port

    def _wait_healthy(
        self, proc: subprocess.Popen, port: int, *, timeout: float
    ) -> bool:
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            rc = proc.poll()
            if rc is not None:
                log.error("uvicorn exited early with code %s", rc)
                return False
            try:
                r = httpx.get(
                    f"http://127.0.0.1:{port}/health", timeout=1.0
                )
                if r.status_code == 200:
                    return True
            except Exception:
                pass
            time.sleep(0.5)
        return False

    def stop(self, port: int) -> None:
        proc = self._processes.pop(port, None)
        if proc is None:
            return
        try:
            proc.terminate()
            try:
                proc.wait(timeout=5)
            except subprocess.TimeoutExpired:
                proc.kill()
                proc.wait(timeout=2)
        except Exception:
            log.exception("error stopping process on port %d", port)

    def shutdown_all(self) -> None:
        for port in list(self._processes.keys()):
            self.stop(port)

    def managed_ports(self) -> list[int]:
        return list(self._processes.keys())
