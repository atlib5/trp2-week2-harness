"""HTTP client for the examiner service."""

from __future__ import annotations

import httpx


class ExaminerClient:
    def __init__(self, base_url: str, timeout: float = 30.0, transport=None):
        self.base_url = base_url.rstrip("/")
        self.timeout = timeout
        self._transport = transport

    def _client(self):
        if self._transport is not None:
            return httpx.Client(transport=self._transport, timeout=self.timeout)
        return httpx.Client(timeout=self.timeout)

    def health(self) -> dict:
        with self._client() as c:
            r = c.get(f"{self.base_url}/health")
            r.raise_for_status()
            return r.json()

    def examine(
        self,
        product_id: str,
        version: int,
        replays: list[dict],
        *,
        policy_version: int = 1,
    ) -> dict:
        with self._client() as c:
            r = c.post(
                f"{self.base_url}/examine",
                json={
                    "product_id": product_id,
                    "version": version,
                    "replays": replays,
                    "policy_version": policy_version,
                },
            )
            r.raise_for_status()
            return r.json()
