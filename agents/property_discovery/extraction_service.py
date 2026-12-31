"""Modular NLU extraction, LLM merge, tab-conflict detection & validation service (Agent 1 Phase 1)."""

from __future__ import annotations

import logging
from typing import Any, Mapping, Optional

from dotenv import load_dotenv
from langchain_openai import ChatOpenAI
from pydantic import ValidationError

from agents.llm_config import create_groq_llm, invoke_structured_with_json_mode_fallback
from agents.property_discovery.parsers import (
    DeterministicExtractionDraft,
    _parse_currency,
    run_deterministic_extraction,
)
from agents.property_discovery.security import (
    inspect_discovery_prompt_injection,
    redact_discovery_pii,
    sanitize_discovery_error_message,
)
from prompts.property_discovery_prompt import build_property_discovery_messages
from schemas.property_discovery_schema import (
    FrontendActiveTab,
    IntentConflictDetail,
    NormalizedListingType,
    PropertyDiscoveryConfigurationError,
    PropertyRequirementExtractionInput,
    PropertyRequirementExtractionResult,
    PropertyRequirementLLMOutput,
    PropertySearchRequirements,
    is_land_category,
    normalize_property_category,
)

logger = logging.getLogger(__name__)


def _create_groq_llm() -> Any:
    """Reuse centralized PropVerse Groq LLM factory without duplicating configuration."""
    return create_groq_llm(
        error_cls=PropertyDiscoveryConfigurationError,
        dotenv_loader=load_dotenv,
        chat_openai_cls=ChatOpenAI,
    )


def _normalize_tab_to_listing_type(active_tab: FrontendActiveTab) -> NormalizedListingType:
    return "sale" if active_tab == "buy" else "rent"


def _classify_llm_error(exc: Exception) -> tuple[str, str]:
    """Map LLM exceptions to controlled error codes and sanitized warning text."""
    if isinstance(exc, PropertyDiscoveryConfigurationError):
        return (
            "LLM_UNAVAILABLE_FALLBACK",
            "LLM service configuration is unavailable; deterministic extraction fallback used.",
        )
    name = type(exc).__name__.lower()
    msg = str(exc).lower()
    if "timeout" in name or "timed out" in msg or "timeout" in msg:
        return (
            "LLM_TIMEOUT_FALLBACK",
            "LLM extraction timed out; deterministic extraction fallback used.",
        )
    if "ratelimit" in name or "rate limit" in msg or "429" in msg:
        return (
            "LLM_RATE_LIMIT_FALLBACK",
            "LLM rate limit reached; deterministic extraction fallback used.",
        )
    if isinstance(exc, ValidationError) or "json" in msg or "unexpected structured" in msg:
        return (
            "LLM_INVALID_OUTPUT_FALLBACK",
            "LLM returned malformed or invalid structured output; deterministic extraction fallback used.",
        )
    return (
        "LLM_UNAVAILABLE_FALLBACK",
        f"LLM extraction unavailable ({sanitize_discovery_error_message(type(exc).__name__)}); deterministic fallback used.",
    )


def _merge_string_lists(*lists: list[str], limit: int) -> list[str]:
    merged: list[str] = []
    seen: set[str] = set()
    for lst in lists:
        for item in lst:
            norm = item.strip()
            if not norm:
                continue
            low = norm.lower()
            if low not in seen:
                seen.add(low)
                merged.append(norm)
                if len(merged) >= limit:
                    return merged
    return merged


def _build_conflict_message(active_tab: FrontendActiveTab) -> str:
    if active_tab == "buy":
        return "You are currently in the Buy section. Please switch to the Rent tab to search for rental properties."
    return "You are currently in the Rent section. Please switch to the Buy tab to search for properties for sale."


def _map_llm_intent(raw_intent: Optional[str]) -> Optional[str]:
    if not raw_intent or raw_intent == "none":
        return None
    if raw_intent in ("buy", "sale"):
        return "sale"
    if raw_intent == "rent":
        return "rent"
    if raw_intent == "ambiguous":
        return "ambiguous"
    return None


def _invoke_llm_extraction(
    *,
    sanitized_query: str,
    active_tab: FrontendActiveTab,
    expected_listing_type: NormalizedListingType,
    sanitized_context: Optional[str],
    llm: Optional[Any],
) -> tuple[Optional[PropertyRequirementLLMOutput], Optional[str], Optional[str]]:
    """Invoke Groq LLM safely and return (parsed_output, fallback_error_code, warning)."""
    messages = build_property_discovery_messages(
        sanitized_query=sanitized_query,
        active_tab=active_tab,
        expected_listing_type=expected_listing_type,
        sanitized_context=sanitized_context,
    )
    try:
        client = llm if llm is not None else _create_groq_llm()
        raw = invoke_structured_with_json_mode_fallback(
            client,
            PropertyRequirementLLMOutput,
            messages,
            logger=logger,
        )
        if isinstance(raw, PropertyRequirementLLMOutput):
            return raw, None, None
        if isinstance(raw, Mapping):
            return PropertyRequirementLLMOutput.model_validate(raw), None, None
        raise ValueError(f"Unexpected structured output type: {type(raw).__name__}")
    except Exception as exc:
        code, warn = _classify_llm_error(exc)
        logger.warning("Property discovery LLM fallback triggered (%s)", code)
        return None, code, warn


def _collect_extracted_fields(req: PropertySearchRequirements) -> list[str]:
    fields: list[str] = ["listing_type"]
    for name in (
        "location",
        "city",
        "community",
        "neighbourhood",
        "preferred_locations",
        "min_budget",
        "max_budget",
        "currency",
        "budget_period",
        "property_category",
        "bedrooms",
        "bathrooms",
        "minimum_area",
        "maximum_area",
        "area_unit",
        "furnishing",
        "parking_required",
        "minimum_parking_spaces",
        "amenities",
        "additional_preferences",
        "land_use_category",
        "preferred_development_type",
    ):
        val = getattr(req, name)
        if val is not None and val != [] and val != "":
            fields.append(name)
    return fields


def _compute_missing_and_clarifications(
    req: PropertySearchRequirements,
) -> tuple[list[str], list[str]]:
    missing: list[str] = []
    questions: list[str] = []

    if req.property_category is None or req.property_category == "unknown":
        missing.append("property_category")
        questions.append(
            "What type of property are you looking for (for example: apartment, villa, office, warehouse, or land plot)?"
        )

    if not req.location and not req.preferred_locations:
        missing.append("location")
        questions.append("Which area or community in Dubai do you prefer?")

    if req.min_budget is None and req.max_budget is None:
        missing.append("budget")
        if req.listing_type == "rent":
            questions.append("What is your budget range and preferred rental period (monthly or annual)?")
        else:
            questions.append("What is your target budget range?")

    if req.property_category is not None and is_land_category(req.property_category):
        if req.land_use_category is None and req.property_category == "empty_land":
            missing.append("land_use_category")
            questions.append("Do you have a preferred land-use type (residential, commercial, industrial, or development)?")

    # Never ask Buy vs Rent because active_tab already establishes listing_type!
    return missing, questions


def _backfill_draft_from_context(
    det_draft: DeterministicExtractionDraft,
    ctx_draft: DeterministicExtractionDraft,
) -> None:
    """Merge missing deterministic fields from prior safe conversation context without overriding user_query."""
    if det_draft.property_category is None and ctx_draft.property_category is not None:
        det_draft.property_category = ctx_draft.property_category
    if det_draft.location is None and ctx_draft.location is not None:
        det_draft.location = ctx_draft.location
        det_draft.community = ctx_draft.community
        det_draft.neighbourhood = ctx_draft.neighbourhood
        det_draft.city = det_draft.city or ctx_draft.city
    elif det_draft.city is None and ctx_draft.city is not None:
        det_draft.city = ctx_draft.city
    det_draft.preferred_locations = _merge_string_lists(
        det_draft.preferred_locations,
        ctx_draft.preferred_locations,
        limit=10,
    )
    if det_draft.min_budget is None and det_draft.max_budget is None:
        det_draft.min_budget = ctx_draft.min_budget
        det_draft.max_budget = ctx_draft.max_budget
    if det_draft.currency is None:
        det_draft.currency = ctx_draft.currency
    if det_draft.budget_period is None:
        det_draft.budget_period = ctx_draft.budget_period
    if det_draft.minimum_area is None and det_draft.maximum_area is None:
        det_draft.minimum_area = ctx_draft.minimum_area
        det_draft.maximum_area = ctx_draft.maximum_area
        det_draft.area_unit = det_draft.area_unit or ctx_draft.area_unit
    if not is_land_category(det_draft.property_category):
        if det_draft.bedrooms is None:
            det_draft.bedrooms = ctx_draft.bedrooms
        if det_draft.bathrooms is None:
            det_draft.bathrooms = ctx_draft.bathrooms
        if det_draft.furnishing is None:
            det_draft.furnishing = ctx_draft.furnishing
    if det_draft.parking_required is None:
        det_draft.parking_required = ctx_draft.parking_required
    if det_draft.minimum_parking_spaces is None:
        det_draft.minimum_parking_spaces = ctx_draft.minimum_parking_spaces
    det_draft.amenities = _merge_string_lists(det_draft.amenities, ctx_draft.amenities, limit=20)
    det_draft.additional_preferences = _merge_string_lists(
        det_draft.additional_preferences,
        ctx_draft.additional_preferences,
        limit=20,
    )
    if det_draft.land_use_category is None and (
        is_land_category(det_draft.property_category) or det_draft.property_category is None
    ):
        det_draft.land_use_category = ctx_draft.land_use_category
    if det_draft.preferred_development_type is None and (
        is_land_category(det_draft.property_category) or det_draft.property_category is None
    ):
        det_draft.preferred_development_type = ctx_draft.preferred_development_type


def run_requirement_extraction_pipeline(
    validated_input: PropertyRequirementExtractionInput,
    *,
    llm: Optional[Any] = None,
) -> PropertyRequirementExtractionResult:
    """Execute the full NLU, security, merge, conflict-detection, and validation pipeline."""
    active_tab: FrontendActiveTab = validated_input.active_tab
    expected_listing_type: NormalizedListingType = _normalize_tab_to_listing_type(active_tab)
    warnings: list[str] = []

    # 1. Security inspection & PII redaction before logging/LLM
    query_injection = inspect_discovery_prompt_injection(validated_input.user_query)
    context_injection = inspect_discovery_prompt_injection(validated_input.conversation_context)
    if query_injection or context_injection:
        warnings.append(
            "Suspicious instruction-like input detected inside search text and safely ignored."
        )

    sanitized_query, query_pii = redact_discovery_pii(validated_input.user_query)
    sanitized_context, context_pii = redact_discovery_pii(validated_input.conversation_context)
    if query_pii or context_pii:
        warnings.append("Personal or sensitive details were redacted before AI processing.")

    # 2. Deterministic NLU extraction on sanitized query (with safe context backfill if clean)
    combined_text_for_checks = sanitized_query if not sanitized_context else f"{sanitized_query}\n{sanitized_context}"
    det_draft: DeterministicExtractionDraft = run_deterministic_extraction(sanitized_query)
    if sanitized_context and not context_injection:
        ctx_draft = run_deterministic_extraction(sanitized_context)
        _backfill_draft_from_context(det_draft, ctx_draft)
    explicit_currency = det_draft.currency or _parse_currency(combined_text_for_checks)

    # 3. LLM-assisted extraction (with controlled fallback on error/unavailable)
    llm_out, fallback_code, fallback_warn = _invoke_llm_extraction(
        sanitized_query=sanitized_query,
        active_tab=active_tab,
        expected_listing_type=expected_listing_type,
        sanitized_context=sanitized_context or None,
        llm=llm,
    )
    if fallback_warn:
        warnings.append(fallback_warn)

    # 4. Tab Conflict Detection (Active frontend tab always takes priority!)
    llm_intent = _map_llm_intent(llm_out.detected_user_intent) if llm_out else None
    det_intent = det_draft.detected_query_intent

    if llm_intent and llm_intent != expected_listing_type and det_intent in (None, expected_listing_type):
        warnings.append(
            f"Model-suggested listing intent ('{llm_intent}') was ignored; active '{active_tab}' tab context remains authoritative."
        )

    if det_intent in ("sale", "rent") and det_intent != expected_listing_type:
        conflict_msg = _build_conflict_message(active_tab)
        return PropertyRequirementExtractionResult(
            success=False,
            requirements=None,
            active_tab=active_tab,
            normalized_listing_type=expected_listing_type,
            extracted_fields=[],
            missing_information=[],
            clarification_questions=[conflict_msg],
            intent_conflict=IntentConflictDetail(
                has_conflict=True,
                active_tab=active_tab,
                expected_listing_type=expected_listing_type,
                detected_query_intent=det_intent,
                llm_proposed_listing_type=llm_intent,
                message=conflict_msg,
            ),
            confidence_score=0.95,
            warnings=warnings,
            error_code="TAB_INTENT_CONFLICT",
            error_message=conflict_msg,
        )

    if det_intent == "ambiguous":
        warnings.append(
            f"Query contains both buy and rent wording; keeping active '{active_tab}' tab ('{expected_listing_type}')."
        )

    # 5. Merge deterministic & validated LLM proposals (deterministic wins on explicit unambiguous matches)
    llm_norm_cat = normalize_property_category(llm_out.property_category) if llm_out else None
    if llm_out and llm_out.property_category and llm_norm_cat is None:
        warnings.append("Unrecognized property category from LLM was ignored.")
        if det_draft.property_category is None:
            llm_norm_cat = "unknown"

    resolved_category = det_draft.property_category or llm_norm_cat

    # Guard against fixed Dubai Marina assumption or non-requested fabrication if query didn't mention Marina
    llm_loc = llm_out.location if llm_out else None
    llm_comm = llm_out.community if llm_out else None
    llm_neigh = llm_out.neighbourhood if llm_out else None
    if det_draft.location is None and llm_loc and llm_loc.lower() not in combined_text_for_checks.lower():
        llm_loc = None
        llm_comm = None
        llm_neigh = None
        warnings.append("Unverified LLM-suggested location not present in query was discarded.")

    resolved_location = det_draft.location or llm_loc
    resolved_city = det_draft.city or (llm_out.city if llm_out else None)
    resolved_community = det_draft.community or llm_comm
    resolved_neighbourhood = det_draft.neighbourhood or llm_neigh
    resolved_preferred_locations = _merge_string_lists(
        det_draft.preferred_locations,
        [loc for loc in (llm_out.preferred_locations if llm_out else []) if loc.lower() in combined_text_for_checks.lower()],
        limit=10,
    )

    resolved_min_budget = det_draft.min_budget if det_draft.min_budget is not None else (llm_out.min_budget if llm_out else None)
    resolved_max_budget = det_draft.max_budget if det_draft.max_budget is not None else (llm_out.max_budget if llm_out else None)
    if (
        resolved_min_budget is not None
        and resolved_max_budget is not None
        and resolved_min_budget > resolved_max_budget
    ):
        warnings.append("Conflicting budget bounds detected (min_budget exceeded max_budget); cleared conflicting LLM bound.")
        if det_draft.min_budget is not None and det_draft.max_budget is None:
            resolved_max_budget = None
        elif det_draft.max_budget is not None and det_draft.min_budget is None:
            resolved_min_budget = None
        else:
            resolved_min_budget = None
            resolved_max_budget = None

    # Never invent currency if omitted
    resolved_currency = explicit_currency
    if resolved_currency is None and llm_out and llm_out.currency:
        if llm_out.currency.lower() in combined_text_for_checks.lower():
            resolved_currency = llm_out.currency.upper()
        else:
            warnings.append("Omitted currency was kept null rather than assumed.")

    resolved_budget_period = det_draft.budget_period or (llm_out.budget_period if llm_out else None)
    if resolved_budget_period is None and (resolved_min_budget is not None or resolved_max_budget is not None):
        resolved_budget_period = "total_price" if expected_listing_type == "sale" else "unspecified"

    resolved_min_area = det_draft.minimum_area if det_draft.minimum_area is not None else (llm_out.minimum_area if llm_out else None)
    resolved_max_area = det_draft.maximum_area if det_draft.maximum_area is not None else (llm_out.maximum_area if llm_out else None)
    resolved_area_unit = det_draft.area_unit or (llm_out.area_unit if llm_out else None)
    if resolved_min_area is not None and resolved_max_area is not None and resolved_min_area > resolved_max_area:
        warnings.append("Conflicting area bounds detected; cleared unverified bound.")
        resolved_max_area = None

    # Land vs non-land semantics
    if is_land_category(resolved_category):
        resolved_bedrooms = None
        resolved_bathrooms = None
        resolved_furnishing = None
    else:
        resolved_bedrooms = det_draft.bedrooms if det_draft.bedrooms is not None else (llm_out.bedrooms if llm_out else None)
        resolved_bathrooms = det_draft.bathrooms if det_draft.bathrooms is not None else (llm_out.bathrooms if llm_out else None)
        resolved_furnishing = det_draft.furnishing or (llm_out.furnishing if llm_out else None)

    resolved_parking_req = det_draft.parking_required if det_draft.parking_required is not None else (llm_out.parking_required if llm_out else None)
    resolved_parking_spaces = (
        det_draft.minimum_parking_spaces
        if det_draft.minimum_parking_spaces is not None
        else (llm_out.minimum_parking_spaces if llm_out else None)
    )
    if resolved_parking_spaces is not None and resolved_parking_req is None:
        resolved_parking_req = resolved_parking_spaces > 0

    resolved_amenities = _merge_string_lists(
        det_draft.amenities,
        list(llm_out.amenities) if llm_out else [],
        limit=20,
    )
    resolved_prefs = _merge_string_lists(
        det_draft.additional_preferences,
        list(llm_out.additional_preferences) if llm_out else [],
        limit=20,
    )

    resolved_land_use = det_draft.land_use_category or (
        llm_out.land_use_category if llm_out and is_land_category(resolved_category) else None
    )
    resolved_dev_type = det_draft.preferred_development_type or (
        llm_out.preferred_development_type if llm_out and is_land_category(resolved_category) else None
    )

    try:
        requirements = PropertySearchRequirements(
            location=resolved_location,
            city=resolved_city,
            community=resolved_community,
            neighbourhood=resolved_neighbourhood,
            preferred_locations=resolved_preferred_locations,
            min_budget=resolved_min_budget,
            max_budget=resolved_max_budget,
            currency=resolved_currency,
            budget_period=resolved_budget_period,
            property_category=resolved_category,  # type: ignore[arg-type]
            listing_type=expected_listing_type,
            bedrooms=resolved_bedrooms,
            bathrooms=resolved_bathrooms,
            minimum_area=resolved_min_area,
            maximum_area=resolved_max_area,
            area_unit=resolved_area_unit,
            furnishing=resolved_furnishing,
            parking_required=resolved_parking_req,
            minimum_parking_spaces=resolved_parking_spaces,
            amenities=resolved_amenities,
            additional_preferences=resolved_prefs,
            land_use_category=resolved_land_use,
            preferred_development_type=resolved_dev_type,
        )
    except ValidationError as exc:
        logger.warning("PropertySearchRequirements validation error: %s", type(exc).__name__)
        return PropertyRequirementExtractionResult(
            success=False,
            requirements=None,
            active_tab=active_tab,
            normalized_listing_type=expected_listing_type,
            extracted_fields=[],
            missing_information=[],
            clarification_questions=["Please clarify your property search criteria using valid numbers and units."],
            intent_conflict=IntentConflictDetail(
                has_conflict=False,
                active_tab=active_tab,
                expected_listing_type=expected_listing_type,
                detected_query_intent=det_intent if det_intent in ("sale", "rent") else None,
                llm_proposed_listing_type=llm_intent,
            ),
            confidence_score=0.0,
            warnings=warnings,
            error_code="REQUIREMENTS_VALIDATION_ERROR",
            error_message="Extracted requirements failed schema validation.",
        )

    extracted_fields = _collect_extracted_fields(requirements)
    missing_info, clarifications = _compute_missing_and_clarifications(requirements)

    # Confidence calculation grounded in extracted coverage & fallback state
    signal_count = max(0, len(extracted_fields) - 1)  # exclude always-present listing_type
    det_conf = min(0.95, 0.35 + (0.12 * signal_count)) if signal_count > 0 else 0.25
    if llm_out is not None and fallback_code is None:
        confidence = round(min(0.98, max(det_conf, llm_out.confidence_score)), 3)
    else:
        confidence = round(det_conf, 3)

    return PropertyRequirementExtractionResult(
        success=True,
        requirements=requirements,
        active_tab=active_tab,
        normalized_listing_type=expected_listing_type,
        extracted_fields=extracted_fields,
        missing_information=missing_info,
        clarification_questions=clarifications,
        intent_conflict=IntentConflictDetail(
            has_conflict=False,
            active_tab=active_tab,
            expected_listing_type=expected_listing_type,
            detected_query_intent=det_intent if det_intent in ("sale", "rent") else None,
            llm_proposed_listing_type=llm_intent,
            message=None,
        ),
        confidence_score=confidence,
        warnings=warnings,
        error_code=fallback_code,
        error_message=None,
    )
