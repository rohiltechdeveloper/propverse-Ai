"""Standalone live Groq API connectivity diagnostic for PROPVERSE AI.

Uses the project's existing `create_groq_llm()` factory against the real
Groq API endpoint (`https://api.groq.com/openai/v1`) without mocks,
MockTransport, monkeypatching, or cached responses. Never prints `GROQ_API_KEY`.

Usage:
  .\\.venv\\Scripts\\python.exe scripts\\test_groq_connection_live.py
"""

from __future__ import annotations

import os
from pathlib import Path
import sys
import time

PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

import openai  # noqa: E402
from dotenv import load_dotenv  # noqa: E402

from agents.llm_config import (  # noqa: E402
    DEFAULT_ENV_PATH,
    GROQ_BASE_URL,
    _PLACEHOLDER_API_KEYS,
    create_groq_llm,
)

EXPECTED_BASE_URL = "https://api.groq.com/openai/v1"
DIAGNOSTIC_PROMPT = "Reply with exactly: GROQ_CONNECTION_SUCCESS"


class _GroqConfigError(Exception):
    """Raised when required Groq configuration is missing or invalid."""


def _scrub_secret(text: str, secret: str) -> str:
    """Ensure GROQ_API_KEY can never appear in printed error output."""
    if secret and secret in text:
        return text.replace(secret, "[REDACTED]")
    return text


def _categorize_error(exc: Exception) -> tuple[str, bool]:
    """Return (human_readable_category, auth_failed_flag)."""
    if isinstance(exc, _GroqConfigError):
        return f"Missing or invalid configuration ({exc})", False
    if isinstance(exc, openai.AuthenticationError):
        return f"Invalid API key (401): {type(exc).__name__}", True
    if isinstance(exc, openai.PermissionDeniedError):
        return f"Permission issue (403): {type(exc).__name__}", True
    if isinstance(exc, openai.RateLimitError):
        return f"Rate limit (429): {type(exc).__name__}", False
    if isinstance(exc, (openai.BadRequestError, openai.NotFoundError)):
        status = getattr(exc, "status_code", "400/404")
        return f"Invalid/decommissioned model ({status}): {exc}", False
    if isinstance(exc, (openai.APITimeoutError, openai.APIConnectionError)):
        return f"Network/DNS/timeout error: {type(exc).__name__}: {exc}", False
    if isinstance(exc, openai.APIStatusError):
        status = getattr(exc, "status_code", "unknown")
        if status == 401:
            return f"Invalid API key (401): {exc}", True
        if status == 403:
            return f"Permission issue (403): {exc}", True
        if status == 429:
            return f"Rate limit (429): {exc}", False
        if status in (400, 404):
            return f"Invalid/decommissioned model ({status}): {exc}", False
        return f"Groq API status error ({status}): {exc}", False
    return f"Unexpected error ({type(exc).__name__}): {exc}", False


def main() -> int:
    print("=== PROPVERSE AI — Real Live Groq API Connectivity Test ===")
    print("Execution mode: REAL Groq API request (no mocks, MockTransport, monkeypatching, or cache)")

    load_dotenv(dotenv_path=DEFAULT_ENV_PATH, override=False)
    raw_key = os.getenv("GROQ_API_KEY", "").strip()
    configured_model = os.getenv("GROQ_MODEL", "").strip()

    key_ok = bool(raw_key) and raw_key.lower() not in _PLACEHOLDER_API_KEYS
    model_ok = bool(configured_model)
    env_ok = key_ok and model_ok
    endpoint_ok = GROQ_BASE_URL == EXPECTED_BASE_URL

    print(f"Environment configuration: {'PASS' if env_ok else 'FAIL'}")
    print(f"Groq endpoint configuration: {'PASS' if endpoint_ok else 'FAIL'} ({GROQ_BASE_URL})")

    if not env_ok or not endpoint_ok:
        missing = []
        if not key_ok:
            missing.append("Missing or placeholder GROQ_API_KEY")
        if not model_ok:
            missing.append("Missing GROQ_MODEL")
        if not endpoint_ok:
            missing.append(f"Unexpected GROQ_BASE_URL '{GROQ_BASE_URL}'")
        print("API authentication: FAIL")
        print("Actual live model inference: FAIL")
        print("Response received: NO")
        print(f"Model used: {configured_model or 'N/A'}")
        print("Response time: N/A")
        print(f"Exact failure reason: {'; '.join(missing)}")
        return 1

    try:
        llm = create_groq_llm(error_cls=_GroqConfigError)
    except Exception as exc:
        reason, _ = _categorize_error(exc)
        print("API authentication: FAIL")
        print("Actual live model inference: FAIL")
        print("Response received: NO")
        print(f"Model used: {configured_model}")
        print("Response time: N/A")
        print(f"Exact failure reason: {_scrub_secret(reason, raw_key)}")
        return 1

    client_base_url = str(getattr(llm.root_client, "base_url", GROQ_BASE_URL)).rstrip("/")
    if client_base_url != EXPECTED_BASE_URL:
        print("API authentication: FAIL")
        print("Actual live model inference: FAIL")
        print("Response received: NO")
        print(f"Model used: {configured_model}")
        print("Response time: N/A")
        print(f"Exact failure reason: Client base URL mismatch ({client_base_url})")
        return 1

    start = time.perf_counter()
    try:
        response = llm.invoke(DIAGNOSTIC_PROMPT)
        elapsed = time.perf_counter() - start
    except Exception as exc:
        elapsed = time.perf_counter() - start
        reason, auth_failed = _categorize_error(exc)
        safe_reason = _scrub_secret(reason, raw_key)
        auth_status = "FAIL" if auth_failed else "FAIL (unconfirmed due to request error)"
        print(f"API authentication: {auth_status}")
        print("Actual live model inference: FAIL")
        print("Response received: NO")
        print(f"Model used: {configured_model}")
        print(f"Response time: {elapsed:.3f}s")
        print(f"Exact failure reason: {safe_reason}")
        return 1

    content = str(getattr(response, "content", "")).strip()
    meta = getattr(response, "response_metadata", {}) or {}
    actual_model = str(meta.get("model_name") or getattr(llm, "model_name", configured_model))

    if not content:
        print("API authentication: PASS")
        print("Actual live model inference: FAIL")
        print("Response received: NO")
        print(f"Model used: {actual_model}")
        print(f"Response time: {elapsed:.3f}s")
        print("Exact failure reason: Groq API returned an empty response body.")
        return 1

    print("API authentication: PASS")
    print("Actual live model inference: PASS")
    print("Response received: YES")
    print(f"Model used: {actual_model}")
    print(f"Response: {content}")
    print(f"Response time: {elapsed:.3f}s")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
