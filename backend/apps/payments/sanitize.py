"""Sanitisation for raw provider payloads and audit metadata.

Provider payloads are stored for reconciliation, but secrets and personal data
must never enter the database or logs. This module is deliberately centralized:
every caller (services, transitions, webhooks) uses the same redaction rules.
"""

from __future__ import annotations

import re

# Free-text audit reasons can accidentally contain a phone number or a secret
# copied from a provider message. Scrub before writing an append-only event.
_PHONE_RE = re.compile(r"(?<!\d)(?:\+?254|0)7\d{8}(?!\d)")
_CREDENTIAL_RE = re.compile(
    r"(?i)\b(secret|token|password|passkey|authorization|signature|pin|cvv)\b\s*[:=]\s*\S+"
)


def scrub_text(value) -> str:
    """Mask phone numbers and inline credentials in an audit reason."""

    text = _CREDENTIAL_RE.sub(lambda match: f"{match.group(1)}=***", str(value))
    return _PHONE_RE.sub("***", text)


def mask_phone(value: str) -> str:
    """Store only enough of a payer phone to match a callback and reconcile."""

    digits = "".join(character for character in value if character.isdigit())
    if len(digits) < 7:
        return "***"
    return f"{digits[:4]}***{digits[-4:]}"


SENSITIVE_KEYS = (
    "phone",
    "msisdn",
    "name",
    "email",
    "secret",
    "token",
    "password",
    "passkey",
    "authorization",
    "signature",
    "pin",
    "cvv",
    "card",
)


def redact_payload(value):
    """Return a copy with sensitive keys and values masked."""

    if isinstance(value, dict):
        return {
            key: (
                "***"
                if any(marker in str(key).lower() for marker in SENSITIVE_KEYS)
                else redact_payload(item)
            )
            for key, item in value.items()
        }
    if isinstance(value, (list, tuple)):
        return [redact_payload(item) for item in value]
    return value
