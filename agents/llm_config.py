"""Centralized Groq LLM configuration and factory for PROPVERSE AI agents."""

import json
import logging
import os
from pathlib import Path
from typing import Any, Callable, Sequence, Type

from dotenv import load_dotenv
from langchain_core.messages import BaseMessage, HumanMessage
from langchain_openai import ChatOpenAI
from pydantic import BaseModel

PROJECT_ROOT = Path(__file__).resolve().parent.parent
DEFAULT_ENV_PATH = PROJECT_ROOT / ".env"
GROQ_BASE_URL = "https://api.groq.com/openai/v1"
# Verified via Groq /openai/v1/models for openai/gpt-oss-20b (max_completion_tokens=65536).
# 4096 gives ample headroom for reasoning + complete structured JSON without overflowing.
DEFAULT_MAX_COMPLETION_TOKENS = 4096
MAX_ALLOWED_COMPLETION_TOKENS = 65536

_PLACEHOLDER_API_KEYS: frozenset[str] = frozenset(
    {
        "your_groq_api_key_here",
        "your_openai_api_key_here",
        "your-openai-api-key",
        "changeme",
        "replace_me",
    }
)


def _resolve_max_completion_tokens(error_cls: Type[Exception]) -> int:
    """Resolve and validate GROQ_MAX_COMPLETION_TOKENS from environment."""
    raw = os.getenv("GROQ_MAX_COMPLETION_TOKENS", "").strip()
    if not raw:
        return DEFAULT_MAX_COMPLETION_TOKENS
    try:
        parsed = int(raw)
    except ValueError as exc:
        raise error_cls(
            "Invalid GROQ_MAX_COMPLETION_TOKENS configuration: must be a positive integer."
        ) from exc
    if parsed <= 0 or parsed > MAX_ALLOWED_COMPLETION_TOKENS:
        raise error_cls(
            f"Invalid GROQ_MAX_COMPLETION_TOKENS configuration: must be between 1 and {MAX_ALLOWED_COMPLETION_TOKENS}."
        )
    return parsed


def create_groq_llm(
    *,
    error_cls: Type[Exception],
    dotenv_loader: Callable[..., Any] = load_dotenv,
    chat_openai_cls: Type[Any] = ChatOpenAI,
) -> Any:
    """Load Groq settings from project-root .env / environment and create an LLM client."""
    dotenv_loader(dotenv_path=DEFAULT_ENV_PATH, override=False)

    api_key = os.getenv("GROQ_API_KEY", "").strip()
    model = os.getenv("GROQ_MODEL", "").strip()

    missing_or_invalid: list[str] = []
    if not api_key or api_key.lower() in _PLACEHOLDER_API_KEYS:
        missing_or_invalid.append("GROQ_API_KEY")
    if not model:
        missing_or_invalid.append("GROQ_MODEL")

    if missing_or_invalid:
        fields = ", ".join(missing_or_invalid)
        raise error_cls(
            f"Missing or invalid required Groq configuration: {fields}. "
            "Set valid values in your environment or project-root .env file."
        )

    max_completion_tokens = _resolve_max_completion_tokens(error_cls)

    return chat_openai_cls(
        model=model,
        api_key=api_key,
        base_url=GROQ_BASE_URL,
        temperature=0,
        max_completion_tokens=max_completion_tokens,
    )


def is_groq_json_validate_failed_error(exc: Exception) -> bool:
    """Return True strictly for Groq HTTP 400 `json_validate_failed` structured-output errors."""
    status_code = getattr(exc, "status_code", None)
    body = getattr(exc, "body", None)
    body_code = None
    if isinstance(body, dict):
        body_code = body.get("code")
        if not body_code and isinstance(body.get("error"), dict):
            body_code = body["error"].get("code")
    if body_code == "json_validate_failed":
        return True
    msg = str(exc)
    if (status_code == 400 or "Error code: 400" in msg) and (
        "json_validate_failed" in msg or "Failed to validate JSON" in msg
    ):
        return True
    return False


def _build_json_mode_fallback_messages(
    messages: Sequence[BaseMessage],
    schema_cls: Type[BaseModel],
) -> list[BaseMessage]:
    """Append compact JSON-mode schema requirements without adding a third LLM agent call."""
    schema_props = list((schema_cls.model_json_schema().get("properties") or {}).keys())
    required_fields = list(schema_cls.model_json_schema().get("required") or [])
    instruction = (
        f"Return ONLY a valid JSON object matching `{schema_cls.__name__}`. "
        f"Required keys: {json.dumps(required_fields)}. "
        f"Allowed keys: {json.dumps(schema_props)}. "
        "For unmentioned scalar fields set null, for unmentioned lists set [], and for unmentioned dict/object fields set {}. Never invent facts."
    )
    return [*list(messages), HumanMessage(content=instruction)]


def _should_fallback_to_json_mode(exc: Exception) -> bool:
    if is_groq_json_validate_failed_error(exc):
        return True
    status_code = getattr(exc, "status_code", None)
    msg = str(exc)
    if (status_code == 400 or "Error code: 400" in msg) and "invalid JSON schema" in msg:
        return True
    return False


def invoke_structured_with_json_mode_fallback(
    client: Any,
    schema_cls: Type[BaseModel],
    messages: Sequence[BaseMessage],
    *,
    logger: logging.Logger | None = None,
) -> Any:
    """Invoke primary structured output; retry once with `json_mode` strictly on Groq schema/validation 400 errors."""
    structured_llm = client.with_structured_output(schema_cls)
    try:
        return structured_llm.invoke(messages)
    except Exception as primary_exc:
        if not _should_fallback_to_json_mode(primary_exc):
            raise
        if logger is not None:
            logger.warning(
                "Groq structured-output 400 for %s; running single json_mode fallback.",
                schema_cls.__name__,
            )
        fallback_messages = _build_json_mode_fallback_messages(messages, schema_cls)
        try:
            try:
                fallback_llm = client.with_structured_output(schema_cls, method="json_mode")
            except TypeError:
                fallback_llm = client.with_structured_output(schema_cls)
            return fallback_llm.invoke(fallback_messages)
        except Exception:
            raise primary_exc from None
