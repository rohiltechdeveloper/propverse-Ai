"""Workflow error hierarchy, bounded retry/backoff logic, and human-review validation."""

from __future__ import annotations

from dataclasses import dataclass
import time
from typing import Callable, TypeVar

from pydantic import ValidationError

from agents.document_verification.completeness_agent import _safe_redact
from schemas.ocr_schema import (
    OCRConfigurationError,
    OCRCorruptedDocumentError,
    OCREncryptedDocumentError,
    OCRInputValidationError,
    OCRResourceLimitError,
    OCRUnsupportedFormatError,
)

T = TypeVar("T")


class WorkflowOrchestrationError(Exception):
    """Base controlled exception for document verification workflow errors."""


class WorkflowValidationError(WorkflowOrchestrationError, ValueError):
    """Raised when top-level workflow inputs fail schema or security validation."""


class WorkflowRecoveryError(WorkflowOrchestrationError):
    """Raised when checkpoint recovery or thread state lookup fails."""


class HumanReviewValidationError(WorkflowOrchestrationError, ValueError):
    """Raised when a submitted human reviewer decision is malformed or unauthorized."""


@dataclass(frozen=True)
class RetryPolicyConfig:
    max_retries: int = 2
    initial_backoff_seconds: float = 0.01
    backoff_multiplier: float = 2.0
    max_backoff_seconds: float = 0.5


_PERMANENT_EXCEPTION_TYPES: tuple[type[BaseException], ...] = (
    WorkflowValidationError,
    HumanReviewValidationError,
    ValidationError,
    ValueError,
    OCRInputValidationError,
    OCRUnsupportedFormatError,
    OCRCorruptedDocumentError,
    OCREncryptedDocumentError,
    OCRResourceLimitError,
    OCRConfigurationError,
)


def is_permanent_failure(exc: BaseException) -> bool:
    """Return True if an exception is deterministic/permanent and must NOT be retried."""
    return isinstance(exc, _PERMANENT_EXCEPTION_TYPES)


def execute_with_bounded_retry(
    fn: Callable[[], T],
    *,
    policy: RetryPolicyConfig,
    on_retry: Callable[[int, Exception], None] | None = None,
) -> tuple[T, int]:
    """Execute `fn` with bounded exponential backoff strictly on transient failures."""
    attempt = 0
    delay = max(0.0, policy.initial_backoff_seconds)
    while True:
        try:
            return fn(), attempt
        except Exception as exc:
            if is_permanent_failure(exc) or attempt >= policy.max_retries:
                raise
            attempt += 1
            if on_retry is not None:
                on_retry(attempt, exc)
            if delay > 0:
                time.sleep(min(delay, policy.max_backoff_seconds))
                delay = min(policy.max_backoff_seconds, delay * policy.backoff_multiplier)


def make_safe_error_record(
    *,
    stage: str,
    code: str,
    message: str,
    document_id: str | None = None,
    recoverable: bool = False,
) -> dict[str, object]:
    return {
        "stage": stage,
        "code": code,
        "message": _safe_redact(message)[:400],
        "document_id": document_id,
        "recoverable": recoverable,
    }
