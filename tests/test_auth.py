"""Tests for HMAC + bearer + freshness verification."""

from __future__ import annotations

import hashlib
import hmac
import time

import pytest

from harness.auth import AuthError, verify_request

SECRET = "test-secret-do-not-use-in-production"


def make_headers(
    raw_body: bytes,
    secret: str = SECRET,
    *,
    ts: int | None = None,
    tamper_sig: bool = False,
) -> dict[str, str]:
    t = ts if ts is not None else int(time.time())
    payload = f"{t}.".encode("utf-8") + raw_body
    sig = hmac.new(secret.encode("utf-8"), payload, hashlib.sha256).hexdigest()
    if tamper_sig:
        sig = "0" * len(sig)
    return {
        "Authorization": f"Bearer {secret}",
        "X-SimHours-Signature": f"t={t},v1={sig}",
    }


def test_valid_request_passes():
    body = b'{"hello":"world"}'
    headers = make_headers(body)
    verify_request(body, headers, SECRET)


def test_missing_authorization_fails():
    body = b"{}"
    headers = make_headers(body)
    headers.pop("Authorization")
    with pytest.raises(AuthError):
        verify_request(body, headers, SECRET)


def test_wrong_bearer_fails():
    body = b"{}"
    headers = make_headers(body)
    headers["Authorization"] = "Bearer wrong"
    with pytest.raises(AuthError):
        verify_request(body, headers, SECRET)


def test_missing_signature_fails():
    body = b"{}"
    headers = make_headers(body)
    headers.pop("X-SimHours-Signature")
    with pytest.raises(AuthError):
        verify_request(body, headers, SECRET)


def test_forged_signature_fails():
    body = b"{}"
    headers = make_headers(body, tamper_sig=True)
    with pytest.raises(AuthError):
        verify_request(body, headers, SECRET)


def test_tampered_body_fails():
    headers = make_headers(b'{"hello":"world"}')
    tampered = b'{"hello":"WORLD"}'
    with pytest.raises(AuthError):
        verify_request(tampered, headers, SECRET)


def test_stale_timestamp_fails():
    body = b"{}"
    old = int(time.time()) - 600
    headers = make_headers(body, ts=old)
    with pytest.raises(AuthError):
        verify_request(body, headers, SECRET, max_age_seconds=300)


def test_future_timestamp_beyond_window_fails():
    body = b"{}"
    future = int(time.time()) + 600
    headers = make_headers(body, ts=future)
    with pytest.raises(AuthError):
        verify_request(body, headers, SECRET, max_age_seconds=300)


def test_malformed_signature_header_fails():
    body = b"{}"
    headers = {
        "Authorization": f"Bearer {SECRET}",
        "X-SimHours-Signature": "garbage",
    }
    with pytest.raises(AuthError):
        verify_request(body, headers, SECRET)


def test_body_with_different_whitespace_fails():
    """HMAC is over raw bytes; reformatted JSON must fail."""
    original = b'{"a": 1, "b": 2}'
    reformatted = b'{"a":1,"b":2}'
    headers = make_headers(original)
    with pytest.raises(AuthError):
        verify_request(reformatted, headers, SECRET)
