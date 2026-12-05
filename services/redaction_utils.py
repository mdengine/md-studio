from __future__ import annotations

"""Shared PII & credential redaction utilities across MD Studio services."""

from typing import Any, Callable

from md_generator.security.policy import SecurityPolicy
from md_generator.security.redactor import SecurityRedactor


STUDIO_PII_PATTERNS = [
    {
        "name": "INDIAN_PAN",
        "regex": r"(?<![A-Z0-9])[A-Z]{5}[0-9]{4}[A-Z](?![A-Z0-9])",
        "replacement": "[REDACTED_PAN]",
    },
    {
        "name": "AADHAAR_NUMBER",
        "regex": r"\b\d{4}\s\d{4}\s\d{4}\b",
        "replacement": "[REDACTED_AADHAAR]",
    },
    {
        "name": "PHONE_NUMBER",
        "regex": r"(?:\+?\d{1,3}[-.\s]?)?\(?\d{3}\)?[-.\s]?\d{3}[-.\s]?\d{4}\b",
        "replacement": "[MASKED_PHONE]",
    },
    {
        "name": "JWT_TOKEN",
        "regex": r"\beyJ[A-Za-z0-9_-]+\.eyJ[A-Za-z0-9_-]+\.[A-Za-z0-9_-]+\b",
        "replacement": "[REDACTED_JWT]",
    },
    {
        "name": "GENERIC_API_KEY",
        "regex": r"\b(?:sk-[A-Za-z0-9_-]{16,}|key-[A-Za-z0-9_-]{16,})\b",
        "replacement": "[REDACTED_API_KEY]",
    },
    {
        "name": "BEARER_TOKEN",
        "regex": r"(?i)\bBearer\s+[A-Za-z0-9._-]{12,}",
        "replacement": "Bearer [REDACTED_TOKEN]",
    },
    {
        "name": "PASSWORD_ASSIGN",
        "regex": r"(?i)\b(?:password|passwd|secret|api_key|token)\s*[:=]\s*[\'\"]?[^\s\'\",;]{4,}[\'\"]?",
        "replacement": "secret=[REDACTED_PASSWORD]",
    },
]


def create_studio_security_redactor() -> SecurityRedactor:
    policy = SecurityPolicy(
        enable_secret_redaction=True,
        enable_credential_masking=True,
        enable_pii_masking=True,
        mask_financial_data=True,
        custom_patterns=STUDIO_PII_PATTERNS,
    )
    return SecurityRedactor(policy=policy)


def redact_structure(value: Any, redact_fn: Callable[[str], str]) -> Any:
    """Recursively redacts sensitive strings inside dictionaries and sequences."""
    if isinstance(value, str):
        return redact_fn(value)
    if isinstance(value, list):
        return [redact_structure(v, redact_fn) for v in value]
    if isinstance(value, tuple):
        return tuple(redact_structure(v, redact_fn) for v in value)
    if isinstance(value, dict):
        return {k: redact_structure(v, redact_fn) for k, v in value.items()}
    return value
