"""Broker Phase 3: Listing Intelligence & Property Matching Agent (LangGraph Workflow)."""

from __future__ import annotations

import json
import logging
import re
from typing import Any, Literal, Mapping, NotRequired, Optional, Sequence, TypedDict

from dotenv import load_dotenv
from langchain_openai import ChatOpenAI
from langgraph.graph import END, START, StateGraph
from pydantic import ValidationError

from agents.broker.discovery_adapter import (
    find_matching_clients_for_property,
)
from agents.broker.security import (
    inspect_broker_prompt_injection,
    redact_broker_pii,
    sanitize_broker_error,
)
from agents.llm_config import (
    create_groq_llm,
    invoke_structured_with_json_mode_fallback,
)
from prompts.broker_listing_prompt import (
    BROKER_LISTING_PROMPT_VERSION,
    build_listing_intelligence_messages,
)
from schemas.broker_schema import (
    AuthorizedClientRequirementInput,
    BrokerAIConfigurationError,
    BrokerAIError,
    BrokerAIExecutionError,
    BrokerAIValidationError,
    ListingIntelligenceResult,
    ListingLLMOutput,
    ListingMissingInfoItem,
    MatchedClientRecommendation,
    PropertyListingInput,
)
from schemas.property_discovery_schema import is_land_category, normalize_property_category

logger = logging.getLogger(__name__)

_JSON_FENCE_RE = re.compile(r"```(?:json)?\s*(\{.*?\})\s*```", re.DOTALL | re.IGNORECASE)
_UNVERIFIED_AVAIL_RE = re.compile(
    r"\b(?:available\s+(?:immediately|now|today)|ready\s+(?:to\s+move\s+in\s+now|for\s+immediate\s+possession)|"
    r"confirmed\s+available)\b",
    re.I,
)
_UNVERIFIED_LEGAL_FINANCE_RE = re.compile(
    r"\b(?:dld\s+approved|rera\s+verified|mortgage\s+pre-approved|guaranteed\s+(?:roi|yield|appreciation)|"
    r"estimated\s+market\s+value|valued\s+at)\b",
    re.I,
)


def _create_groq_llm() -> Any:
    """Reuse centralized PropVerse Groq LLM factory."""
    return create_groq_llm(
        error_cls=BrokerAIConfigurationError,
        dotenv_loader=load_dotenv,
        chat_openai_cls=ChatOpenAI,
    )


def _has_confirmed_availability(prop: PropertyListingInput) -> bool:
    return bool(prop.is_available is True or prop.available_from)


def _extract_grounded_highlights(prop: PropertyListingInput) -> list[str]:
    """Build strictly traceable highlights solely from supplied non-null fields."""
    highlights: list[str] = []
    raw_cat = prop.property_type or prop.category
    norm_cat = normalize_property_category(raw_cat) if raw_cat else None
    is_land = is_land_category(norm_cat)

    if raw_cat:
        highlights.append(f"Property category/type: {raw_cat.replace('_', ' ')}")
    highlights.append(
        "Listing purpose: For Sale" if prop.purpose == "SALE" else "Listing purpose: For Rent"
    )
    if not is_land and prop.bedrooms is not None:
        if prop.bedrooms == 0:
            highlights.append("Bedrooms: 0 (Studio layout)")
        else:
            highlights.append(f"Bedrooms: {prop.bedrooms}")
    if not is_land and prop.bathrooms is not None:
        highlights.append(f"Bathrooms: {prop.bathrooms}")
    if prop.built_up_area is not None:
        unit = prop.area_unit or "sqft"
        highlights.append(f"Area: {prop.built_up_area:g} {unit}")
    if prop.locality or prop.location:
        loc_parts = [p for p in (prop.locality, prop.location) if p]
        highlights.append(f"Location: {', '.join(dict.fromkeys(loc_parts))}")
    if not is_land and prop.furnishing_status and prop.furnishing_status != "unknown":
        highlights.append(f"Furnishing: {prop.furnishing_status.replace('_', ' ')}")
    if prop.property_condition:
        highlights.append(f"Condition: {prop.property_condition}")
    if prop.amenities:
        highlights.append(f"Confirmed amenities: {', '.join(prop.amenities)}")
    if prop.additional_features:
        highlights.append(f"Additional features: {', '.join(prop.additional_features)}")
    if prop.purpose == "SALE" and prop.asking_price is not None:
        highlights.append(f"Asking price: {prop.currency} {prop.asking_price:,.0f}")
    if prop.purpose == "RENT" and prop.rental_amount is not None:
        highlights.append(f"Rental price: {prop.currency} {prop.rental_amount:,.0f}")
    if prop.available_from:
        highlights.append(f"Available from: {prop.available_from}")
    elif prop.is_available is True:
        highlights.append("Availability confirmed by source record")

    return highlights


def _build_grounded_descriptions(prop: PropertyListingInput) -> tuple[str, str]:
    """Generate clean, non-hallucinatory sale or rental descriptions strictly from verified inputs."""
    raw_cat = prop.property_type or prop.category or "property"
    cat_label = raw_cat.replace("_", " ")
    norm_cat = normalize_property_category(raw_cat)
    is_land = is_land_category(norm_cat)
    purpose_phrase = "available for sale" if prop.purpose == "SALE" else "available for rent"

    loc_parts = [p for p in (prop.locality, prop.location) if p]
    loc_text = ", ".join(dict.fromkeys(loc_parts)) if loc_parts else None

    if _has_confirmed_availability(prop):
        lead_verb = purpose_phrase
    elif prop.is_available is False:
        lead_verb = "currently marked unavailable (" + ("sale listing" if prop.purpose == "SALE" else "rental listing") + ")"
    else:
        lead_verb = "for sale" if prop.purpose == "SALE" else "for rent"

    spec_bits: list[str] = []
    if not is_land and prop.bedrooms is not None:
        spec_bits.append("studio (0-bedroom)" if prop.bedrooms == 0 else f"{prop.bedrooms}-bedroom")
    spec_bits.append(cat_label)
    if prop.built_up_area is not None:
        spec_bits.append(f"measuring {prop.built_up_area:g} {prop.area_unit or 'sqft'}")

    sentence1 = f"This {' '.join(spec_bits)} is offered {lead_verb}"
    if loc_text:
        sentence1 += f" in {loc_text}"
    sentence1 += "."

    detail_sentences: list[str] = [sentence1]
    extra_specs: list[str] = []
    if not is_land and prop.bathrooms is not None:
        extra_specs.append(f"{prop.bathrooms} bathroom(s)")
    if not is_land and prop.furnishing_status and prop.furnishing_status != "unknown":
        extra_specs.append(f"{prop.furnishing_status.replace('_', ' ')} status")
    if prop.property_condition:
        extra_specs.append(f"condition noted as {prop.property_condition}")
    if extra_specs:
        detail_sentences.append(f"Verified specifications include {', '.join(extra_specs)}.")

    all_features = list(dict.fromkeys([*prop.amenities, *prop.additional_features]))
    if all_features:
        detail_sentences.append(f"Confirmed amenities and features: {', '.join(all_features)}.")

    if prop.purpose == "SALE" and prop.asking_price is not None:
        detail_sentences.append(f"Listed asking price is {prop.currency} {prop.asking_price:,.0f}.")
    elif prop.purpose == "RENT" and prop.rental_amount is not None:
        detail_sentences.append(f"Listed rental amount is {prop.currency} {prop.rental_amount:,.0f}.")

    if prop.available_from:
        detail_sentences.append(f"Availability starts from {prop.available_from}.")

    concise = sentence1
    if prop.purpose == "SALE" and prop.asking_price is not None:
        concise += f" Asking {prop.currency} {prop.asking_price:,.0f}."
    elif prop.purpose == "RENT" and prop.rental_amount is not None:
        concise += f" Rent {prop.currency} {prop.rental_amount:,.0f}."

    return " ".join(detail_sentences), concise


def _detect_listing_missing_info(prop: PropertyListingInput) -> tuple[list[ListingMissingInfoItem], bool]:
    """Identify missing fields cleanly without confusing explicit 0 with absent."""
    missing: list[ListingMissingInfoItem] = []
    raw_cat = prop.property_type or prop.category
    norm_cat = normalize_property_category(raw_cat) if raw_cat else None
    is_land = is_land_category(norm_cat)

    if not prop.category and not prop.property_type:
        missing.append(
            ListingMissingInfoItem(
                field="category_and_property_type",
                why_it_matters="Buyers and tenants filter primarily by property category/type.",
                suggested_information_to_collect="Confirm whether it is an apartment, villa, office, warehouse, or plot.",
            )
        )
    if prop.built_up_area is None:
        missing.append(
            ListingMissingInfoItem(
                field="built_up_area",
                why_it_matters="Size is required for accurate client comparison and Discovery area filtering.",
                suggested_information_to_collect="Provide verified area size and unit (sqft or sqm).",
            )
        )
    if not is_land and prop.bedrooms is None and norm_cat not in {"office", "retail_shop", "warehouse", "factory", "showroom"}:
        missing.append(
            ListingMissingInfoItem(
                field="bedrooms",
                why_it_matters="Bedroom count is a primary search constraint for residential buyers and renters.",
                suggested_information_to_collect="Specify bedroom count (use 0 for studio units).",
            )
        )
    if not prop.locality and not prop.location:
        missing.append(
            ListingMissingInfoItem(
                field="locality",
                why_it_matters="Location/locality drives buyer and tenant matching.",
                suggested_information_to_collect="Confirm the community, district, or locality name.",
            )
        )
    if not prop.amenities:
        missing.append(
            ListingMissingInfoItem(
                field="amenities",
                why_it_matters="Confirmed amenities improve listing clarity and matching precision.",
                suggested_information_to_collect="List confirmed amenities (e.g., parking, balcony, lift, security).",
            )
        )
    if prop.purpose == "SALE" and prop.asking_price is None:
        missing.append(
            ListingMissingInfoItem(
                field="asking_price",
                why_it_matters="Sale buyers require an asking price to evaluate budget fit.",
                suggested_information_to_collect="Confirm the owner-approved asking price and currency.",
            )
        )
    if prop.purpose == "RENT" and prop.rental_amount is None:
        missing.append(
            ListingMissingInfoItem(
                field="rental_amount",
                why_it_matters="Prospective tenants filter strictly by rental budget.",
                suggested_information_to_collect="Confirm the owner-approved rental amount and billing period.",
            )
        )
    if prop.available_from is None and prop.is_available is None:
        missing.append(
            ListingMissingInfoItem(
                field="available_from",
                why_it_matters="Move-in or handover availability prevents misleading prospective clients.",
                suggested_information_to_collect="Confirm current availability status or target move-in date.",
            )
        )

    has_price = (
        (prop.purpose == "SALE" and prop.asking_price is not None)
        or (prop.purpose == "RENT" and prop.rental_amount is not None)
    )
    has_type = bool(raw_cat)
    has_loc = bool(prop.locality or prop.location)
    insufficient = not (has_type and has_loc) and not (has_type and has_price) and prop.built_up_area is None
    return missing, insufficient


def _build_suggested_profile_criteria(prop: PropertyListingInput) -> dict[str, Any]:
    """Generate grounded target buyer/tenant profile criteria without fabricating people."""
    raw_cat = prop.property_type or prop.category
    norm_cat = normalize_property_category(raw_cat) if raw_cat else None
    is_land = is_land_category(norm_cat)
    price = prop.asking_price if prop.purpose == "SALE" else prop.rental_amount

    summary_points: list[str] = []
    if prop.purpose == "SALE":
        summary_points.append("Buyers seeking purchase listings")
    else:
        summary_points.append("Tenants seeking rental listings")
    if raw_cat:
        summary_points.append(f"Clients interested in {raw_cat.replace('_', ' ')}")
    if not is_land and prop.bedrooms is not None:
        summary_points.append(
            "Clients seeking studio units"
            if prop.bedrooms == 0
            else f"Clients seeking {prop.bedrooms}-bedroom properties"
        )
    if prop.locality or prop.location:
        summary_points.append(f"Clients targeting {prop.locality or prop.location}")
    if price is not None:
        summary_points.append(
            f"Clients with verified budget covering {prop.currency} {price:,.0f}"
        )

    return {
        "target_intent": "BUY" if prop.purpose == "SALE" else "RENT",
        "property_category": norm_cat or raw_cat,
        "location": prop.locality or prop.location,
        "bedrooms": None if is_land else prop.bedrooms,
        "minimum_budget": price,
        "currency": prop.currency if price is not None else None,
        "profile_summary": summary_points,
    }


def _recover_listing_llm_output(raw: Any) -> Optional[ListingLLMOutput]:
    if isinstance(raw, ListingLLMOutput):
        return raw
    if isinstance(raw, dict):
        return ListingLLMOutput.model_validate(raw)
    content = getattr(raw, "content", None)
    if isinstance(content, str) and content.strip():
        text = content.strip()
        fence = _JSON_FENCE_RE.search(text)
        if fence:
            text = fence.group(1).strip()
        parsed = json.loads(text)
        return ListingLLMOutput.model_validate(parsed)
    return None


def _invoke_listing_llm_with_retries(
    *,
    llm: Optional[Any],
    verified_payload: Mapping[str, Any],
    untrusted_notes: str,
    max_retries: int = 2,
) -> tuple[ListingLLMOutput, int]:
    messages = build_listing_intelligence_messages(
        verified_listing_payload=verified_payload,
        untrusted_source_description=untrusted_notes,
    )
    client = llm if llm is not None else _create_groq_llm()

    last_exc: Optional[Exception] = None
    attempts = 0
    for attempt in range(1, max_retries + 2):
        attempts = attempt
        try:
            raw = invoke_structured_with_json_mode_fallback(
                client,
                ListingLLMOutput,
                messages,
                logger=logger,
            )
            recovered = _recover_listing_llm_output(raw)
            if recovered is not None:
                return recovered, attempts
            raise BrokerAIExecutionError("LLM returned unexpected empty structured output.")
        except BrokerAIConfigurationError:
            raise
        except Exception as exc:
            last_exc = exc
            if attempt <= max_retries:
                continue
    raise BrokerAIExecutionError(
        f"Listing Intelligence LLM execution failed after {attempts} attempt(s): "
        f"{sanitize_broker_error(str(last_exc or 'unknown error'))}"
    ) from last_exc


class _ListingWorkflowState(TypedDict):
    property_details: PropertyListingInput
    clients: list[AuthorizedClientRequirementInput]
    use_mock: bool
    llm: Optional[Any]
    discovery_agent: Optional[Any]
    max_retries: int
    sanitized_notes: NotRequired[str]
    insufficient_data: NotRequired[bool]
    generated_description: NotRequired[str]
    concise_description: NotRequired[str]
    llm_attempts: NotRequired[int]
    highlights: NotRequired[list[str]]
    missing_information: NotRequired[list[ListingMissingInfoItem]]
    suggested_profile_criteria: NotRequired[dict[str, Any]]
    matching_clients: NotRequired[list[MatchedClientRecommendation]]
    discovery_failed: NotRequired[bool]
    warnings: NotRequired[list[str]]
    visited_nodes: NotRequired[list[str]]
    result: NotRequired[ListingIntelligenceResult]


def _node_validate_property(state: _ListingWorkflowState) -> dict[str, Any]:
    prop = state["property_details"]
    warnings: list[str] = []
    notes = ""
    if prop.description:
        notes, pii_changed = redact_broker_pii(prop.description)
        if pii_changed:
            warnings.append("Sensitive or personal contact details were redacted from property notes.")
        if inspect_broker_prompt_injection(prop.description):
            warnings.append("Untrusted instruction-like content neutralized in property description.")
            notes = ""

    return {
        "sanitized_notes": notes,
        "warnings": warnings,
        "visited_nodes": ["validate_property"],
    }


def _node_generate_description(state: _ListingWorkflowState) -> dict[str, Any]:
    prop = state["property_details"]
    visited = [*state.get("visited_nodes", []), "generate_description"]
    warnings = list(state.get("warnings", []))

    grounded_desc, grounded_concise = _build_grounded_descriptions(prop)
    grounded_highlights = _extract_grounded_highlights(prop)

    if state["use_mock"]:
        return {
            "generated_description": grounded_desc,
            "concise_description": grounded_concise,
            "highlights": grounded_highlights,
            "llm_attempts": 0,
            "warnings": warnings,
            "visited_nodes": visited,
        }

    verified_payload = {
        "property_id": prop.property_id,
        "category": prop.category,
        "purpose": prop.purpose,
        "property_type": prop.property_type,
        "bedrooms": prop.bedrooms,
        "bathrooms": prop.bathrooms,
        "built_up_area": prop.built_up_area,
        "area_unit": prop.area_unit,
        "location": prop.location,
        "locality": prop.locality,
        "amenities": prop.amenities,
        "furnishing_status": prop.furnishing_status,
        "property_condition": prop.property_condition,
        "available_from": prop.available_from,
        "availability_confirmed": _has_confirmed_availability(prop),
        "asking_price": prop.asking_price,
        "rental_amount": prop.rental_amount,
        "currency": prop.currency,
        "additional_features": prop.additional_features,
    }
    llm_out, attempts = _invoke_listing_llm_with_retries(
        llm=state.get("llm"),
        verified_payload=verified_payload,
        untrusted_notes=state.get("sanitized_notes", ""),
        max_retries=state.get("max_retries", 2),
    )

    desc, _ = redact_broker_pii(llm_out.generated_description)
    concise, _ = redact_broker_pii(llm_out.concise_description)
    unsafe_claim = False
    if not _has_confirmed_availability(prop) and (
        _UNVERIFIED_AVAIL_RE.search(desc) or _UNVERIFIED_AVAIL_RE.search(concise)
    ):
        unsafe_claim = True
    if (
        _UNVERIFIED_LEGAL_FINANCE_RE.search(desc)
        and not _UNVERIFIED_LEGAL_FINANCE_RE.search(state.get("sanitized_notes", ""))
    ):
        unsafe_claim = True

    if unsafe_claim:
        warnings.append(
            "Unsupported availability or valuation claim in LLM draft replaced with grounded description."
        )
        desc = grounded_desc
        concise = grounded_concise

    return {
        "generated_description": desc,
        "concise_description": concise,
        "highlights": grounded_highlights,
        "llm_attempts": attempts,
        "warnings": warnings,
        "visited_nodes": visited,
    }


def _node_extract_highlights(state: _ListingWorkflowState) -> dict[str, Any]:
    visited = [*state.get("visited_nodes", []), "extract_highlights"]
    return {
        "highlights": _extract_grounded_highlights(state["property_details"]),
        "visited_nodes": visited,
    }


def _node_detect_missing_info(state: _ListingWorkflowState) -> dict[str, Any]:
    visited = [*state.get("visited_nodes", []), "detect_missing_information"]
    missing, insufficient = _detect_listing_missing_info(state["property_details"])
    warnings = list(state.get("warnings", []))
    if insufficient:
        warnings.append(
            "Available property attributes are insufficient for full market matching; collect missing fields."
        )
    return {
        "missing_information": missing,
        "insufficient_data": insufficient,
        "warnings": warnings,
        "visited_nodes": visited,
    }


def _node_prepare_matching_requirements(state: _ListingWorkflowState) -> dict[str, Any]:
    visited = [*state.get("visited_nodes", []), "prepare_matching_requirements"]
    profile = _build_suggested_profile_criteria(state["property_details"])
    return {
        "suggested_profile_criteria": profile,
        "visited_nodes": visited,
    }


def _node_invoke_discovery_agent(state: _ListingWorkflowState) -> dict[str, Any]:
    visited = [*state.get("visited_nodes", []), "invoke_existing_discovery_agent"]
    warnings = list(state.get("warnings", []))
    clients = state.get("clients", [])
    if not clients:
        warnings.append("No client requirement records supplied; matching_clients is empty.")
        return {
            "matching_clients": [],
            "discovery_failed": False,
            "warnings": warnings,
            "visited_nodes": visited,
        }

    try:
        matches, match_warnings = find_matching_clients_for_property(
            state["property_details"],
            clients,
            discovery_agent=state.get("discovery_agent"),
        )
        for w in match_warnings:
            if w not in warnings:
                warnings.append(w)
        if not matches and "No suitable matching clients found." not in warnings:
            warnings.append("No suitable matching clients found for current listing constraints.")
        return {
            "matching_clients": matches,
            "discovery_failed": False,
            "warnings": warnings,
            "visited_nodes": visited,
        }
    except Exception as exc:
        warnings.append(
            f"Property Discovery matching failed gracefully: {sanitize_broker_error(str(exc))}"
        )
        return {
            "matching_clients": [],
            "discovery_failed": True,
            "warnings": warnings,
            "visited_nodes": visited,
        }


def _node_validate_matches(state: _ListingWorkflowState) -> dict[str, Any]:
    visited = [*state.get("visited_nodes", []), "validate_matches"]
    return {"visited_nodes": visited}


def _node_assemble_listing_result(state: _ListingWorkflowState) -> dict[str, Any]:
    prop = state["property_details"]
    visited = [*state.get("visited_nodes", []), "assemble_listing_result"]
    matches = state.get("matching_clients", [])

    top_reasons: list[str] = []
    for m in matches:
        for reason in m.match_reasons:
            tagged = f"{m.client_reference}: {reason}"
            if tagged not in top_reasons:
                top_reasons.append(tagged)

    proc_status: Literal["completed", "insufficient_data", "partial_failure", "failed"] = "completed"
    if state.get("discovery_failed"):
        proc_status = "partial_failure"
    elif state.get("insufficient_data"):
        proc_status = "insufficient_data"

    result = ListingIntelligenceResult(
        property_id=prop.property_id,
        generated_description=state["generated_description"],
        concise_description=state["concise_description"],
        highlights=state["highlights"],
        missing_information=state["missing_information"],
        suggested_profile_criteria=state["suggested_profile_criteria"],
        matching_clients=matches,
        match_reasons=top_reasons,
        warnings=state.get("warnings", []),
        processing_status=proc_status,
        model_metadata={
            "mode": "mock" if state["use_mock"] else "llm",
            "prompt_version": BROKER_LISTING_PROMPT_VERSION,
            "llm_attempts": state.get("llm_attempts", 0),
            "discovery_reused": True,
            "workflow_nodes": visited,
        },
    )
    return {"result": result, "visited_nodes": visited}


def build_listing_intelligence_graph():
    """Compile the Phase 3 LangGraph StateGraph for Listing Intelligence + Client Matching."""
    graph = StateGraph(_ListingWorkflowState)
    graph.add_node("validate_property", _node_validate_property)
    graph.add_node("generate_description", _node_generate_description)
    graph.add_node("extract_highlights", _node_extract_highlights)
    graph.add_node("detect_missing_information", _node_detect_missing_info)
    graph.add_node("prepare_matching_requirements", _node_prepare_matching_requirements)
    graph.add_node("invoke_existing_discovery_agent", _node_invoke_discovery_agent)
    graph.add_node("validate_matches", _node_validate_matches)
    graph.add_node("assemble_listing_result", _node_assemble_listing_result)

    graph.add_edge(START, "validate_property")
    graph.add_edge("validate_property", "generate_description")
    graph.add_edge("generate_description", "extract_highlights")
    graph.add_edge("extract_highlights", "detect_missing_information")
    graph.add_edge("detect_missing_information", "prepare_matching_requirements")
    graph.add_edge("prepare_matching_requirements", "invoke_existing_discovery_agent")
    graph.add_edge("invoke_existing_discovery_agent", "validate_matches")
    graph.add_edge("validate_matches", "assemble_listing_result")
    graph.add_edge("assemble_listing_result", END)
    return graph.compile()


_LISTING_GRAPH = build_listing_intelligence_graph()


def analyze_broker_listing(
    property_details: PropertyListingInput | Mapping[str, Any],
    *,
    clients: Optional[Sequence[AuthorizedClientRequirementInput | Mapping[str, Any]]] = None,
    use_mock: bool = False,
    llm: Optional[Any] = None,
    discovery_agent: Optional[Any] = None,
    max_retries: int = 2,
) -> ListingIntelligenceResult:
    """Analyze real property details, generate grounded listing text, and find matching clients.

    Raises:
        BrokerAIValidationError: If `property_details` or `clients` fail validation.
        BrokerAIConfigurationError: If live Groq settings are missing/invalid.
        BrokerAIExecutionError: If LLM description generation fails after retries.
    """
    try:
        validated_prop = (
            property_details
            if isinstance(property_details, PropertyListingInput)
            else PropertyListingInput.model_validate(property_details)
        )
        validated_clients = [
            c
            if isinstance(c, AuthorizedClientRequirementInput)
            else AuthorizedClientRequirementInput.model_validate(c)
            for c in (clients or [])
        ]
    except ValidationError as exc:
        raise BrokerAIValidationError(
            f"Invalid broker listing or client input: {sanitize_broker_error(str(exc))}"
        ) from exc

    try:
        final_state = _LISTING_GRAPH.invoke(
            {
                "property_details": validated_prop,
                "clients": validated_clients,
                "use_mock": bool(use_mock),
                "llm": llm,
                "discovery_agent": discovery_agent,
                "max_retries": max(0, min(int(max_retries), 4)),
            }
        )
    except BrokerAIError:
        raise
    except Exception as exc:
        raise BrokerAIExecutionError(
            f"Listing Intelligence workflow failed: {sanitize_broker_error(str(exc))}"
        ) from exc

    return final_state["result"]
