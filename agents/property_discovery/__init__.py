"""Property Discovery & Recommendation Agent package (Agent 1 — Phase 1)."""

from agents.property_discovery.discovery_agent import extract_property_search_requirements
from agents.property_discovery.matching_service import (
    discover_and_rank_properties,
    rank_property_candidates,
)
from agents.property_discovery.parsers import (
    detect_query_listing_intent,
    run_deterministic_extraction,
)
from agents.property_discovery.security import (
    inspect_discovery_prompt_injection,
    redact_discovery_pii,
)
from schemas.property_discovery_schema import (
    CANONICAL_PROPERTY_CATEGORY_VALUES,
    LAND_PROPERTY_CATEGORIES,
    PropertyCategory,
    PropertyDiscoveryConfigurationError,
    PropertyDiscoveryError,
    PropertyDiscoveryExtractionError,
    PropertyDiscoveryMatchResult,
    PropertyDiscoveryValidationError,
    PropertyListingCandidate,
    PropertyRequirementExtractionInput,
    PropertyRequirementExtractionResult,
    PropertySearchRequirements,
    RankedPropertyRecommendation,
    is_land_category,
    normalize_property_category,
)

__all__ = [
    "CANONICAL_PROPERTY_CATEGORY_VALUES",
    "LAND_PROPERTY_CATEGORIES",
    "PropertyCategory",
    "PropertyDiscoveryConfigurationError",
    "PropertyDiscoveryError",
    "PropertyDiscoveryExtractionError",
    "PropertyDiscoveryMatchResult",
    "PropertyDiscoveryValidationError",
    "PropertyListingCandidate",
    "PropertyRequirementExtractionInput",
    "PropertyRequirementExtractionResult",
    "PropertySearchRequirements",
    "RankedPropertyRecommendation",
    "detect_query_listing_intent",
    "discover_and_rank_properties",
    "extract_property_search_requirements",
    "inspect_discovery_prompt_injection",
    "is_land_category",
    "normalize_property_category",
    "rank_property_candidates",
    "redact_discovery_pii",
    "run_deterministic_extraction",
]
