from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Any


class PrivacyGateError(Exception):
    """Raised when an external payload violates privacy policy."""


@dataclass
class RedactionRule:
    category: str
    pattern: re.Pattern[str]
    replacement: str


REDACTION_RULES: list[RedactionRule] = [
    RedactionRule(
        category="private_key",
        pattern=re.compile(
            r"-----BEGIN [A-Z0-9 ]*PRIVATE KEY-----[\s\S]*?-----END [A-Z0-9 ]*PRIVATE KEY-----"
        ),
        replacement="[REDACTED_PRIVATE_KEY]",
    ),
    RedactionRule(
        category="api_key",
        pattern=re.compile(r"\bAIza[0-9A-Za-z\-_]{20,}\b"),
        replacement="[REDACTED_API_KEY]",
    ),
    RedactionRule(
        category="api_key",
        pattern=re.compile(r"\bsk-(?:proj-|live-|test-)?[0-9A-Za-z\-_]{16,}\b"),
        replacement="[REDACTED_API_KEY]",
    ),
    RedactionRule(
        category="api_key",
        pattern=re.compile(r"\bgh[pousr]_[0-9A-Za-z]{20,}\b"),
        replacement="[REDACTED_API_KEY]",
    ),
    RedactionRule(
        category="api_key",
        pattern=re.compile(r"\bxox[baprs]-[0-9A-Za-z\-]{10,}\b"),
        replacement="[REDACTED_API_KEY]",
    ),
    RedactionRule(
        category="api_key",
        pattern=re.compile(r"\bAKIA[0-9A-Z]{16}\b"),
        replacement="[REDACTED_AWS_KEY]",
    ),
    RedactionRule(
        category="bearer_token",
        pattern=re.compile(r"\bBearer\s+[A-Za-z0-9\-._~+/]+=*", re.IGNORECASE),
        replacement="Bearer [REDACTED_TOKEN]",
    ),
    RedactionRule(
        category="env_secret",
        pattern=re.compile(
            r"(?im)^(\s*(?:[A-Z0-9_]*?(?:API_KEY|SECRET|PASSWORD|PASSWD|TOKEN|PRIVATE_KEY|ACCESS_KEY|AUTH_TOKEN|CLIENT_SECRET))\s*[:=]\s*)([\"']?)([^\s\"'#]+)\2"
        ),
        replacement=r"\1[REDACTED_SECRET]",
    ),
    RedactionRule(
        category="email",
        pattern=re.compile(r"\b[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}\b"),
        replacement="[REDACTED_EMAIL]",
    ),
    RedactionRule(
        category="phone",
        pattern=re.compile(
            r"(?<!\w)(?:\+?1[-.\s]?)?(?:\(\d{3}\)|\d{3})[-.\s]\d{3}[-.\s]\d{4}(?!\w)"
        ),
        replacement="[REDACTED_PHONE]",
    ),
]


def redact_text(text: str) -> dict[str, Any]:
    """Scan and redact API keys, secrets, emails, and phone numbers locally."""
    redacted = text
    counts: dict[str, int] = {}

    for rule in REDACTION_RULES:
        redacted, n = rule.pattern.subn(rule.replacement, redacted)
        if n > 0:
            counts[rule.category] = counts.get(rule.category, 0) + n

    redactions = [
        {"category": cat, "count": count} for cat, count in counts.items()
    ]
    return {
        "redacted_text": redacted,
        "redactions": redactions,
        "had_redactions": bool(redactions),
    }


def validate_external_payload(
    prompt: str,
    approved: bool,
    attach_image: bool = False,
    image_explicitly_approved: bool = False,
) -> None:
    if not approved:
        raise PrivacyGateError(
            "External Gemini call blocked: explicit user approval is required."
        )
    if not prompt.strip():
        raise PrivacyGateError("Prompt cannot be empty.")
    if attach_image and not image_explicitly_approved:
        raise PrivacyGateError(
            "Image attachment blocked: you must explicitly check the image opt-in box."
        )
