"""Authentication and signature verification for the Factory Contract v1 front door.

The contract requires:
  - Authorization: Bearer <registration secret>
  - X-SimHours-Signature: t=<unix seconds>,v1=<hex HMAC-SHA256 of "<t>.<raw body>">
    keyed with the same secret (RFC 2104)

We compute the HMAC over the exact raw bytes received, BEFORE any JSON parsing,
so JSON key ordering / whitespace differences cannot break verification.
"""

from __future__ import annotations

import hashlib
import hmac
import time
from typing import Mapping


class AuthError(Exception):
    """Raised on any authentication failure. Caller should return 401."""


def parse_signature_header(header: str) -> tuple[int, str]:
    if not header:
        raise AuthError("missing signature header")
    parts: dict[str, str] = {}
    for item in header.split(","):
        item = item.strip()
        if not item or "=" not in item:
            continue
        k, v = item.split("=", 1)
        parts[k.strip()] = v.strip()
    if "t" not in parts or "v1" not in parts:
        raise AuthError("signature header missing t or v1")
    try:
        t = int(parts["t"])
    except ValueError as e:
        raise AuthError(f"invalid timestamp: {e}") from None
    return t, parts["v1"]


def verify_bearer(auth_header: str, secret: str) -> None:
    if not secret:
        raise AuthError("server secret not configured")
    if not auth_header:
        raise AuthError("missing Authorization header")
    if not auth_header.startswith("Bearer "):
        raise AuthError("Authorization must be 'Bearer <secret>'")
    provided = auth_header[len("Bearer "):].strip()
    if not hmac.compare_digest(provided, secret):
        raise AuthError("bearer mismatch")


def verify_hmac(
    raw_body: bytes,
    signature_header: str,
    secret: str,
    *,
    max_age_seconds: int = 300,
) -> None:
    t, provided_hex = parse_signature_header(signature_header)
    now = int(time.time())
    age = abs(now - t)
    if age > max_age_seconds:
        raise AuthError(f"stale timestamp: {age}s old, max {max_age_seconds}s")
    signed_payload = f"{t}.".encode("utf-8") + raw_body
    expected_hex = hmac.new(
        secret.encode("utf-8"), signed_payload, hashlib.sha256
    ).hexdigest()
    if not hmac.compare_digest(expected_hex, provided_hex):
        raise AuthError("signature mismatch")


def verify_request(
    raw_body: bytes,
    headers: Mapping[str, str],
    secret: str,
    *,
    max_age_seconds: int = 300,
) -> None:
    """Raise AuthError if request is not authentic. Returns None on success."""
    # Starlette normalizes header names to lowercase; check both for safety.
    auth = headers.get("authorization") or headers.get("Authorization") or ""
    sig = (
        headers.get("x-simhours-signature")
        or headers.get("X-SimHours-Signature")
        or ""
    )
    verify_bearer(auth, secret)
    if not sig:
        raise AuthError("missing X-SimHours-Signature header")
    verify_hmac(raw_body, sig, secret, max_age_seconds=max_age_seconds)
