"""Shared HMAC verification for hosted-gateway callbacks.

The exact bytes received are signed by gateways, so callers must pass
``request.body`` rather than a re-serialised dictionary. Comparisons are always
constant-time; no secret or signature value is logged.
"""

from __future__ import annotations

import hashlib
import hmac
import json


def verify_hmac_signature(
    *,
    payload: dict,
    headers: dict,
    secret: str = "",
    body: bytes = b"",
    header_names: tuple[str, ...] = ("X-Signature", "X-Callback-Signature"),
) -> bool:
    """Return True when a header HMAC-SHA256 matches the raw request body."""

    if not secret:
        return False
    normalised = {str(key).lower(): value for key, value in (headers or {}).items()}
    supplied = ""
    for name in header_names:
        value = normalised.get(name.lower())
        if value:
            supplied = str(value)
            break
    if not supplied:
        return False
    signed = body or json.dumps(
        payload or {}, sort_keys=True, separators=(",", ":")
    ).encode("utf-8")
    expected = hmac.new(str(secret).encode(), signed, hashlib.sha256).hexdigest()
    candidate = supplied.lower()
    if candidate.startswith("sha256="):
        candidate = candidate[7:]
    return hmac.compare_digest(candidate, expected)
