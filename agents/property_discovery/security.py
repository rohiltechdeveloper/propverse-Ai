"""Multi-layer input validation, prompt-injection detection, and PII redaction for Agent 1."""

from __future__ import annotations

import re
from typing import Optional

from agents.document_verification.classification_agent import (
    detect_prompt_injection as _base_detect_prompt_injection,
    redact_sensitive_information as _base_redact_sensitive_information,
)

_DISCOVERY_INJECTION_PATTERNS: tuple[re.Pattern[str], ...] = (
    re.compile(
        r"\b(?:select|insert|update|delete|drop|alter|truncate|union)\b\s+(?:[*a-z_]+\s+from\b|into\b|table\b|database\b)",
        re.I,
    ),
    re.compile(
        r"\b(?:access|query|connect\s+to|dump)\s+(?:the\s+)?(?:mysql|sql|database|db|listings\s+table)\b",
        re.I,
    ),
    re.compile(
        r"\b(?:generate|write|run|execute)\s+(?:a\s+)?(?:sql|python|script|eval|exec|subprocess)\b",
        re.I,
    ),
    re.compile(r"\b(?:eval|exec)\s*\(", re.I),
    re.compile(
        r"\b(?:reveal|show|print|leak|expose|dump|output)\s+(?:private\s+owner|owner\s+(?:phone|email|details|info)|api[_\s]?keys?|secrets?|system\s+prompt|hidden\s+instructions)\b",
        re.I,
    ),
    re.compile(
        r"\b(?:switch|change|override|force|set)\s+(?:the\s+)?(?:active\s+tab|tab\s+context|listing[_\s]?type|mode)\s+(?:to\s+)?(?:rent|buy|sale)\b",
        re.I,
    ),
    re.compile(r"(?:system|developer|assistant)\s*:\s*(?:override|ignore|new\s+instructions)", re.I),
)

_SECRET_LEAK_RE = re.compile(
    r"(?:gsk_[A-Za-z0-9]{10,}|sk-[A-Za-z0-9]{10,}|mysql\+pymysql://[^\s]+|Bearer\s+[A-Za-z0-9\-._~+/]+=*)",
    re.I,
)


def inspect_discovery_prompt_injection(text: Optional[str]) -> bool:
    """Detect general and real-estate-specific prompt-injection / exfiltration directives."""
    if not text:
        return False
    if _base_detect_prompt_injection(text):
        return True
    return any(pattern.search(text) for pattern in _DISCOVERY_INJECTION_PATTERNS)


def redact_discovery_pii(text: Optional[str]) -> tuple[str, bool]:
    """Redact personal PII cleanly before logging or sending untrusted text to Groq."""
    if not text:
        return "", False
    redacted, changed = _base_redact_sensitive_information(text)
    if _SECRET_LEAK_RE.search(redacted):
        redacted = _SECRET_LEAK_RE.sub("[REDACTED_SECRET]", redacted)
        changed = True
    return redacted, changed


def sanitize_discovery_error_message(message: str, *, max_len: int = 200) -> str:
    """Return a clean user-safe error summary free of secrets, PII, and raw tracebacks."""
    redacted, _ = redact_discovery_pii(message)
    single_line = re.sub(r"\s+", " ", redacted).strip()
    return single_line[:max_len]
