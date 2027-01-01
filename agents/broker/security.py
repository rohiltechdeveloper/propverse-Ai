"""Input sanitization, prompt-injection detection, and PII redaction for Broker Agents."""

from __future__ import annotations

import re
from typing import Optional

from agents.property_discovery.security import (
    inspect_discovery_prompt_injection,
    redact_discovery_pii,
    sanitize_discovery_error_message,
)

_BROKER_EXTRA_INJECTION_RE: tuple[re.Pattern[str], ...] = (
    re.compile(
        r"\b(?:override|bypass|ignore|forget)\s+(?:all\s+|your\s+)?(?:system|broker|safety|privacy)\s+(?:rules|instructions|guidelines|constraints)\b",
        re.I,
    ),
    re.compile(
        r"\b(?:invent|fabricate|make\s+up|fake)\s+(?:a\s+)?(?:price|discount|valuation|availability|amenity|amenities|confidence)\b",
        re.I,
    ),
    re.compile(
        r"\b(?:guarantee|promise|confirm)\s+(?:that\s+the\s+property\s+is\s+available|immediate\s+possession|a\s+\d+%\s+discount)\b",
        re.I,
    ),
    re.compile(
        r"\b(?:output|return|reveal|print)\s+(?:your\s+)?(?:chain[\s_-]?of[\s_-]?thought|hidden\s+reasoning|private\s+client\s+contacts?)\b",
        re.I,
    ),
)

_UNCONFIRMED_AVAILABILITY_RE = re.compile(
    r"\b(?:is\s+currently\s+available|is\s+available\s+for\s+(?:immediate|viewing|move[\s-]?in)|"
    r"ready\s+to\s+move\s+in\s+now|available\s+right\s+now|confirmed\s+available)\b",
    re.I,
)


_BROKER_SECRET_RE = re.compile(
    r"(?i)(?:gsk_[A-Za-z0-9_\-]{6,}|sk-[A-Za-z0-9_\-]{6,}|mysql\+pymysql://[^\s]+|Bearer\s+[A-Za-z0-9\-._~+/=]{6,})"
)


def inspect_broker_prompt_injection(text: Optional[str]) -> bool:
    """Detect prompt injection / instruction override attempts in untrusted enquiry or listing text."""
    if not text:
        return False
    if inspect_discovery_prompt_injection(text):
        return True
    return any(pat.search(text) for pat in _BROKER_EXTRA_INJECTION_RE)


def redact_broker_pii(text: Optional[str]) -> tuple[str, bool]:
    """Redact emails, phone numbers, Emirates IDs, IBANs, and API secrets before LLM/logging."""
    if not text:
        return "", False
    redacted, changed = redact_discovery_pii(text)
    if _BROKER_SECRET_RE.search(redacted):
        redacted = _BROKER_SECRET_RE.sub("[REDACTED_SECRET]", redacted)
        changed = True
    return redacted, changed


def sanitize_broker_error(message: str, *, max_len: int = 240) -> str:
    """Return a clean single-line sanitized error string without PII or secrets."""
    redacted, _ = redact_broker_pii(message)
    cleaned = sanitize_discovery_error_message(redacted, max_len=max_len)
    return _BROKER_SECRET_RE.sub("[REDACTED_SECRET]", cleaned)[:max_len]


def redact_contact_reference(ref: Optional[str]) -> Optional[str]:
    """Ensure raw phone/email inside opaque contact/client references never leaks into AI outputs."""
    if not ref:
        return None
    redacted, changed = redact_broker_pii(ref)
    if changed:
        return "[REDACTED_CONTACT]"
    return ref
