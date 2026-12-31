"""Complaint Intelligence Agent for classifying residential maintenance issues."""

import logging
from typing import Any, Mapping, Optional

from dotenv import load_dotenv
from langchain_openai import ChatOpenAI

from agents.llm_config import (
    create_groq_llm,
    invoke_structured_with_json_mode_fallback,
)
from prompts.complaint_prompt import build_complaint_messages
from schemas.complaint_schema import ComplaintAnalysis

logger = logging.getLogger(__name__)


class ComplaintAgentError(Exception):
    """Base exception for errors raised by the Complaint Intelligence Agent."""


class ComplaintConfigurationError(ComplaintAgentError):
    """Raised when required Groq environment configuration is missing."""


class ComplaintAnalysisError(ComplaintAgentError):
    """Raised when the LLM fails to produce a valid ComplaintAnalysis."""


def _create_groq_llm() -> Any:
    """Load Groq configuration from project-root .env and create a Groq LLM client."""
    return create_groq_llm(
        error_cls=ComplaintConfigurationError,
        dotenv_loader=load_dotenv,
        chat_openai_cls=ChatOpenAI,
    )


def analyze_complaint(
    complaint_text: str,
    *,
    property_memory: Optional[Mapping[str, Any]] = None,
    llm: Optional[Any] = None,
) -> ComplaintAnalysis:
    """Analyze a tenant maintenance complaint into a structured ComplaintAnalysis.

    Args:
        complaint_text: Natural-language maintenance complaint from a tenant.
        property_memory: Optional isolated property maintenance history context dict.
        llm: Optional ChatOpenAI-compatible client supporting `.with_structured_output()`.

    Returns:
        Validated ComplaintAnalysis instance.

    Raises:
        ValueError: If complaint_text is empty/whitespace-only or property_memory is invalid.
        ComplaintConfigurationError: If Groq configuration is missing or invalid.
        ComplaintAnalysisError: If LLM invocation or structured output validation fails.
    """
    if not isinstance(complaint_text, str) or not complaint_text.strip():
        raise ValueError("complaint_text must be a non-empty string.")
    if property_memory is not None and not isinstance(property_memory, Mapping):
        raise ValueError("property_memory must be a mapping when provided.")

    cleaned_text = complaint_text.strip()
    messages = build_complaint_messages(cleaned_text, property_memory=property_memory)
    client = llm if llm is not None else _create_groq_llm()

    try:
        result = invoke_structured_with_json_mode_fallback(
            client,
            ComplaintAnalysis,
            messages,
            logger=logger,
        )
        if isinstance(result, ComplaintAnalysis):
            return result
        if isinstance(result, dict):
            return ComplaintAnalysis.model_validate(result)
        raise ComplaintAnalysisError(
            f"Unexpected structured output type returned by LLM: {type(result).__name__}"
        )
    except ComplaintAgentError:
        raise
    except Exception as exc:
        raise ComplaintAnalysisError(
            f"Failed to analyze complaint with LLM: {exc}"
        ) from exc
