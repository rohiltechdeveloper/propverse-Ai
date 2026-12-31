"""Public entrypoint for Agent 1: Property Discovery & Recommendation (Phase 1)."""

from __future__ import annotations

from typing import Any, Optional

from pydantic import ValidationError

from agents.property_discovery.extraction_service import run_requirement_extraction_pipeline
from agents.property_discovery.security import sanitize_discovery_error_message
from schemas.property_discovery_schema import (
    PropertyDiscoveryExtractionError,
    PropertyDiscoveryValidationError,
    PropertyRequirementExtractionInput,
    PropertyRequirementExtractionResult,
)


def extract_property_search_requirements(
    user_query: str,
    *,
    active_tab: str,
    conversation_context: Optional[str] = None,
    llm: Optional[Any] = None,
) -> PropertyRequirementExtractionResult:
    """Extract and validate structured Dubai property search requirements from natural language.

    Args:
        user_query: Natural-language property search query from the user.
        active_tab: Authoritative frontend tab state ('buy' or 'rent').
        conversation_context: Optional bounded prior conversation snippet.
        llm: Optional ChatOpenAI-compatible LLM instance for testing or custom injection.

    Returns:
        Validated `PropertyRequirementExtractionResult` with `listing_type` controlled by `active_tab`.

    Raises:
        PropertyDiscoveryValidationError: If `active_tab` is unsupported or query/context fails validation.
        PropertyDiscoveryExtractionError: If an unrecoverable internal failure occurs.
    """
    try:
        validated_input = PropertyRequirementExtractionInput.model_validate(
            {
                "user_query": user_query,
                "active_tab": active_tab,
                "conversation_context": conversation_context,
            }
        )
    except ValidationError as exc:
        raise PropertyDiscoveryValidationError(
            sanitize_discovery_error_message(
                "Invalid property search input or active_tab (expected non-empty query within bounds and active_tab in {'buy', 'rent'})."
            )
        ) from exc

    try:
        return run_requirement_extraction_pipeline(validated_input, llm=llm)
    except PropertyDiscoveryValidationError:
        raise
    except Exception as exc:
        raise PropertyDiscoveryExtractionError(
            f"Property requirement extraction failed cleanly: {sanitize_discovery_error_message(type(exc).__name__)}"
        ) from exc
