"""Broker Phase 2: Lead Intelligence Agent & LangGraph Workflow."""

from __future__ import annotations

import json
import logging
import re
from typing import Any, Literal, Mapping, NotRequired, Optional, TypedDict

from dotenv import load_dotenv
from langchain_openai import ChatOpenAI
from langgraph.graph import END, START, StateGraph
from pydantic import ValidationError

from agents.broker.security import (
    inspect_broker_prompt_injection,
    redact_broker_pii,
    sanitize_broker_error,
)
from agents.llm_config import (
    create_groq_llm,
    invoke_structured_with_json_mode_fallback,
)
from agents.property_discovery.parsers import (
    _BEDROOM_RE,
    _AMENITY_RULES,
    run_deterministic_extraction,
)
from prompts.broker_lead_prompt import (
    BROKER_LEAD_PROMPT_VERSION,
    build_lead_intelligence_messages,
)
from schemas.broker_schema import (
    BrokerAIConfigurationError,
    BrokerAIError,
    BrokerAIExecutionError,
    BrokerAIValidationError,
    EnquiryClassification,
    EnquiryInput,
    ExtractedLeadRequirements,
    LeadIntelligenceResult,
    LeadIntent,
    LeadLLMAnalysisOutput,
    LeadPriority,
)
from schemas.property_discovery_schema import normalize_property_category

logger = logging.getLogger(__name__)

_INR_CURRENCY_RE = re.compile(r"(?i)(?:\b(?:INR|Rs\.?|rupees?)\b|₹)")
_INR_RANGE_RE = re.compile(
    r"(?i)(?:INR|Rs\.?|₹)?\s*(\d+(?:\.\d+)?)\s*(?:-|to|–)\s*(?:INR|Rs\.?|₹)?\s*(\d+(?:\.\d+)?)\s*(lakhs?|lacs?|crores?|cr)\b"
)
_INR_SINGLE_RE = re.compile(
    r"(?i)(?:budget\s+(?:of|is|up\s+to|around|under|max(?:imum)?)\s*)?(?:INR|Rs\.?|₹)?\s*(\d+(?:\.\d+)?)\s*(lakhs?|lacs?|crores?|cr)\b"
)
_USD_OR_AED_PER_MONTH_RE = re.compile(
    r"(?i)(?:AED|INR|Rs\.?|USD|₹|\$)?\s*(\d{1,3}(?:,\d{3})+|\d+(?:\.\d+)?)\s*(k)?\s*(?:/\s*mo(?:nth)?|per\s+month|monthly|p\.?m\.?)\b"
)
_AREA_SIMPLE_RE = re.compile(
    r"(?i)\b(\d{1,3}(?:,\d{3})+|\d+(?:\.\d+)?)\s*(sq\.?\s*ft\.?|sqft|square\s+feet|sq\.?\s*m\.?|sqm|square\s+met(?:re|er)s?)\b"
)
_URGENT_TIMELINE_RE = re.compile(
    r"(?i)\b(immediate(?:ly)?|urgent(?:ly)?|asap|this\s+week|this\s+month|next\s+week|"
    r"within\s+(?:\d+\s+days?|[12]\s+months?|\d+\s+weeks?)|ready\s+to\s+(?:buy|move)|short\s+notice|tomorrow)\b"
)
_VIEWING_CUE_RE = re.compile(
    r"(?i)\b(viewing|visit|site\s+visit|tour|inspect(?:ion)?|see\s+the\s+(?:property|flat|apartment|villa)|"
    r"schedule\s+(?:a\s+)?(?:visit|viewing|tour)|walk[\s-]*through)\b"
)
_FOLLOWUP_CUE_RE = re.compile(
    r"(?i)\b(follow[\s-]*up|following\s+up|earlier\s+enquiry|previous\s+enquiry|checking\s+(?:back|on)|"
    r"update\s+on\s+my|as\s+discussed|last\s+week\s+i\s+enquired)\b"
)
_LOW_URGENCY_RE = re.compile(
    r"(?i)\b(just\s+(?:browsing|exploring|checking)|no\s+rush|not\s+urgent|next\s+year|6\s+months|later\s+this\s+year)\b"
)
_MOVE_IN_DATE_RE = re.compile(
    r"(?i)\b(?:move[\s-]*in(?:\s+by|\s+on|\s+from)?|available\s+from|starting)\s+([A-Za-z0-9,/\- ]{3,30})"
)
_JSON_FENCE_RE = re.compile(r"```(?:json)?\s*(\{.*?\})\s*```", re.DOTALL | re.IGNORECASE)


def _create_groq_llm() -> Any:
    """Reuse centralized PropVerse Groq LLM factory."""
    return create_groq_llm(
        error_cls=BrokerAIConfigurationError,
        dotenv_loader=load_dotenv,
        chat_openai_cls=ChatOpenAI,
    )


def _scale_indian_unit(val: str, unit: str) -> float:
    base = float(val)
    low = unit.lower()
    if low.startswith("cr"):
        return base * 10_000_000.0
    return base * 100_000.0


def _detect_buy_rent_from_message(text: str) -> tuple[LeadIntent, bool]:
    """Return `(intent, has_internal_conflict)` from text cues."""
    has_buy = bool(
        re.search(
            r"(?i)\b(buy|buying|purchase|purchasing|for\s+sale|resale|down\s+payment|home\s+loan)\b",
            text,
        )
    )
    has_rent = bool(
        re.search(
            r"(?i)\b(rent|renting|rental|lease|leasing|to\s+let|tenant|tenancy|monthly\s+rent|deposit)\b",
            text,
        )
    )
    if has_buy and has_rent:
        return "UNKNOWN", True
    if has_buy:
        return "BUY", False
    if has_rent:
        return "RENT", False
    return "UNKNOWN", False


def _extract_deterministic_lead_hints(enquiry: EnquiryInput, sanitized_message: str) -> dict[str, Any]:
    """Extract deterministic grounding signals from sanitized message and structured fields."""
    msg_intent, msg_conflict = _detect_buy_rent_from_message(sanitized_message)
    conflicts: list[str] = []

    if msg_conflict:
        conflicts.append("Enquiry message mentions both buying and renting.")

    resolved_intent: LeadIntent = msg_intent
    if enquiry.stated_intent and enquiry.stated_intent in ("BUY", "RENT"):
        if msg_intent in ("BUY", "RENT") and msg_intent != enquiry.stated_intent:
            conflicts.append(
                f"Structured stated_intent ({enquiry.stated_intent}) conflicts with message intent ({msg_intent})."
            )
            resolved_intent = "UNKNOWN"
        elif not msg_conflict:
            resolved_intent = enquiry.stated_intent  # type: ignore[assignment]

    # Reuse Agent 1 deterministic parsers for Dubai locations, categories, bedrooms & amenities
    disc = run_deterministic_extraction(sanitized_message)

    # INR / Indian unit budget parsing in addition to Agent 1 AED/USD/EUR parsers
    budget_min = disc.min_budget
    budget_max = disc.max_budget
    currency = disc.currency

    inr_range = _INR_RANGE_RE.search(sanitized_message)
    if inr_range:
        v1 = _scale_indian_unit(inr_range.group(1), inr_range.group(3))
        v2 = _scale_indian_unit(inr_range.group(2), inr_range.group(3))
        budget_min = min(v1, v2)
        budget_max = max(v1, v2)
        currency = "INR"
    elif budget_max is None and budget_min is None:
        inr_single = _INR_SINGLE_RE.search(sanitized_message)
        if inr_single:
            val = _scale_indian_unit(inr_single.group(1), inr_single.group(2))
            budget_max = val
            currency = "INR"
        else:
            monthly_m = _USD_OR_AED_PER_MONTH_RE.search(sanitized_message)
            if monthly_m:
                raw_n = float(monthly_m.group(1).replace(",", ""))
                if monthly_m.group(2):
                    raw_n *= 1000.0
                budget_max = raw_n
                if _INR_CURRENCY_RE.search(monthly_m.group(0)):
                    currency = "INR"

    if currency is None and _INR_CURRENCY_RE.search(sanitized_message):
        currency = "INR"

    if enquiry.stated_budget is not None:
        if budget_max is not None and abs(enquiry.stated_budget - budget_max) / max(enquiry.stated_budget, 1.0) > 0.15:
            conflicts.append(
                f"Structured stated_budget ({enquiry.budget_currency} {enquiry.stated_budget:,.0f}) "
                f"differs from budget mentioned in message ({budget_max:,.0f})."
            )
        else:
            budget_max = enquiry.stated_budget
            if currency is None:
                currency = enquiry.budget_currency

    if (budget_min is not None or budget_max is not None) and currency is None:
        currency = enquiry.budget_currency

    bedrooms = enquiry.bedrooms if enquiry.bedrooms is not None else disc.bedrooms
    if bedrooms is None:
        bed_m = _BEDROOM_RE.search(sanitized_message)
        if bed_m:
            bedrooms = int(bed_m.group(1))
    if enquiry.bedrooms is not None and disc.bedrooms is not None and enquiry.bedrooms != disc.bedrooms:
        conflicts.append(
            f"Structured bedrooms ({enquiry.bedrooms}) conflicts with message bedrooms ({disc.bedrooms})."
        )

    msg_loc = disc.community or disc.location
    preferred_location = enquiry.preferred_location or msg_loc
    if (
        enquiry.preferred_location
        and msg_loc
        and enquiry.preferred_location.strip().lower() not in msg_loc.strip().lower()
        and msg_loc.strip().lower() not in enquiry.preferred_location.strip().lower()
    ):
        conflicts.append(
            f"Structured preferred_location ({enquiry.preferred_location}) differs from message location ({msg_loc})."
        )

    raw_prop_type = enquiry.property_type or disc.property_category
    norm_cat = normalize_property_category(raw_prop_type) if raw_prop_type else None

    area_min = disc.minimum_area
    area_max = disc.maximum_area
    area_unit = disc.area_unit
    raw_area: Optional[str] = str(enquiry.area_requirement) if enquiry.area_requirement is not None else None
    if isinstance(enquiry.area_requirement, (int, float)):
        area_min = float(enquiry.area_requirement)
        area_unit = area_unit or "sqft"
    elif isinstance(enquiry.area_requirement, str):
        am = _AREA_SIMPLE_RE.search(enquiry.area_requirement)
        if am:
            area_min = float(am.group(1).replace(",", ""))
            area_unit = "sqm" if "m" in am.group(2).lower() else "sqft"

    if area_min is None:
        am_msg = _AREA_SIMPLE_RE.search(sanitized_message)
        if am_msg:
            area_min = float(am_msg.group(1).replace(",", ""))
            area_unit = "sqm" if "m" in am_msg.group(2).lower() else "sqft"
            raw_area = raw_area or am_msg.group(0)

    amenities = list(disc.amenities)
    for pat, label in _AMENITY_RULES:
        if re.search(pat, sanitized_message, re.I) and label not in amenities:
            amenities.append(label)

    has_viewing = bool(_VIEWING_CUE_RE.search(sanitized_message))
    has_followup = bool(_FOLLOWUP_CUE_RE.search(sanitized_message))
    urgent_match = _URGENT_TIMELINE_RE.search(sanitized_message)
    low_match = _LOW_URGENCY_RE.search(sanitized_message)
    move_in_match = _MOVE_IN_DATE_RE.search(sanitized_message)

    timeline = enquiry.purchase_timeline or (urgent_match.group(0) if urgent_match else None)
    preferred_move_in = enquiry.preferred_move_in_date or (
        move_in_match.group(1).strip(" .,;") if move_in_match else None
    )

    is_urgent = bool(urgent_match or has_viewing or preferred_move_in)
    is_low_urgency = bool(low_match)

    return {
        "intent": resolved_intent,
        "conflicts": conflicts,
        "budget_min": budget_min,
        "budget_max": budget_max,
        "currency": currency,
        "preferred_location": preferred_location,
        "property_type": raw_prop_type,
        "normalized_category": norm_cat,
        "bedrooms": bedrooms,
        "area_min": area_min,
        "area_max": area_max,
        "area_unit": area_unit,
        "raw_area_requirement": raw_area,
        "amenities": amenities,
        "timeline": timeline,
        "preferred_move_in_date": preferred_move_in,
        "additional_conditions": list(enquiry.additional_requirements),
        "has_viewing_request": has_viewing,
        "has_followup_cue": has_followup,
        "is_urgent": is_urgent,
        "is_low_urgency": is_low_urgency,
    }


def _classify_deterministically(hints: Mapping[str, Any]) -> EnquiryClassification:
    if hints.get("conflicts"):
        return "unclear_insufficient_information"
    if hints.get("has_followup_cue"):
        return "existing_enquiry_followup"
    if hints.get("has_viewing_request"):
        return "property_viewing_enquiry"
    if hints.get("intent") == "BUY":
        return "property_purchase_enquiry"
    if hints.get("intent") == "RENT":
        return "property_rental_enquiry"
    if hints.get("property_type") or hints.get("preferred_location") or hints.get("bedrooms") is not None:
        return "general_property_enquiry"
    return "unclear_insufficient_information"


def _compute_priority(
    *,
    intent: LeadIntent,
    classification: EnquiryClassification,
    hints: Mapping[str, Any],
) -> tuple[LeadPriority, str]:
    conflicts = hints.get("conflicts") or []
    if conflicts:
        return (
            "NEEDS_CLARIFICATION",
            f"Conflicting enquiry signals require broker clarification: {'; '.join(conflicts)}.",
        )
    if intent == "UNKNOWN" or classification == "unclear_insufficient_information":
        return (
            "NEEDS_CLARIFICATION",
            "Intent or core property requirements are incomplete/unclear and require clarification.",
        )

    signals: list[str] = []
    if hints.get("has_viewing_request"):
        signals.append("explicit viewing request")
    if hints.get("timeline"):
        signals.append(f"stated timeline ({hints['timeline']})")
    if hints.get("preferred_move_in_date"):
        signals.append(f"move-in date ({hints['preferred_move_in_date']})")

    if hints.get("is_urgent"):
        return (
            "HIGH",
            f"High priority due to {', '.join(signals) or 'immediate timeline signals'}.",
        )
    if hints.get("is_low_urgency"):
        return (
            "LOW",
            "Exploratory or long-horizon enquiry without immediate timeline urgency.",
        )
    has_core = bool(
        hints.get("budget_max") is not None
        or hints.get("preferred_location")
        or hints.get("property_type")
    )
    if has_core:
        return (
            "MEDIUM",
            "Clear intent with partial or moderate property criteria and no urgent deadline.",
        )
    return (
        "LOW",
        "Minimal urgency signals and limited initial specification.",
    )


def _detect_missing_and_questions(
    *,
    intent: LeadIntent,
    req: ExtractedLeadRequirements,
    conflicts: list[str],
) -> tuple[list[str], list[str]]:
    missing: list[str] = []
    questions: list[str] = []

    if conflicts:
        questions.append(
            f"Could you clarify the conflicting details noted ({'; '.join(conflicts)})?"
        )

    if intent == "UNKNOWN":
        missing.append("buy_or_rent_intent")
        questions.append("Are you looking to purchase or rent a property?")
    if not req.preferred_location:
        missing.append("preferred_location")
        questions.append("Which locality or community do you prefer?")
    if req.budget_max is None and req.budget_min is None:
        missing.append("budget")
        questions.append(
            "What is your target budget range"
            + (" per month/year?" if intent == "RENT" else "?")
        )
    if not req.property_type:
        missing.append("property_type")
        questions.append("What type of property are you considering (e.g., apartment, villa, office, plot)?")
    if req.bedrooms is None and req.normalized_category not in {
        "empty_land",
        "residential_plot",
        "commercial_plot",
        "industrial_plot",
        "office",
        "retail_shop",
        "warehouse",
    }:
        missing.append("bedrooms")
        questions.append("How many bedrooms do you require?")
    if intent == "RENT" and not req.preferred_move_in_date and not req.timeline:
        missing.append("preferred_move_in_date")
        questions.append("When are you planning to move in?")
    elif intent == "BUY" and not req.timeline:
        missing.append("purchase_timeline")
        questions.append("What is your expected purchase timeline?")

    return missing, questions


def _build_safe_draft_reply(
    *,
    enquiry: EnquiryInput,
    intent: LeadIntent,
    req: ExtractedLeadRequirements,
    questions: list[str],
    conflicts: list[str],
) -> str:
    """Build a polite draft reply citing ONLY verified known info without false promises."""
    known_parts: list[str] = []
    if req.property_type:
        known_parts.append(req.property_type.replace("_", " "))
    if req.bedrooms is not None:
        known_parts.append(f"{req.bedrooms} bedroom")
    if req.preferred_location:
        known_parts.append(f"in {req.preferred_location}")

    if intent == "BUY":
        opening = "Thank you for reaching out regarding purchasing"
    elif intent == "RENT":
        opening = "Thank you for reaching out regarding renting"
    else:
        opening = "Thank you for your property enquiry"

    summary = f" {' '.join(known_parts)}" if known_parts else ""
    body_lines = [f"{opening}{summary}."]

    if conflicts:
        body_lines.append("We would like to confirm a couple of details so we assist you accurately:")
    elif enquiry.property_id is not None and not enquiry.property_availability_verified:
        body_lines.append(
            "I will verify current availability and property details with our records before confirming next steps."
        )
    elif enquiry.property_id is not None and enquiry.property_availability_verified:
        body_lines.append(
            "We have noted your interest in the referenced property and can share verified details shortly."
        )

    if questions:
        top_q = " ".join(questions[:3])
        body_lines.append(top_q)
    else:
        body_lines.append("Please let me know your preferred time for a follow-up call or scheduled viewing.")

    return " ".join(body_lines)


def _recover_json_from_llm_response(raw: Any) -> Optional[LeadLLMAnalysisOutput]:
    if isinstance(raw, LeadLLMAnalysisOutput):
        return raw
    if isinstance(raw, dict):
        return LeadLLMAnalysisOutput.model_validate(raw)
    content = getattr(raw, "content", None)
    if isinstance(content, str) and content.strip():
        text = content.strip()
        fence = _JSON_FENCE_RE.search(text)
        if fence:
            text = fence.group(1).strip()
        parsed = json.loads(text)
        return LeadLLMAnalysisOutput.model_validate(parsed)
    return None


def _invoke_lead_llm_with_retries(
    *,
    llm: Optional[Any],
    sanitized_message: str,
    trusted_context: Mapping[str, Any],
    hints: Mapping[str, Any],
    max_retries: int = 2,
) -> tuple[LeadLLMAnalysisOutput, int]:
    """Invoke Groq or injected LLM with bounded retries and invalid-JSON recovery."""
    messages = build_lead_intelligence_messages(
        sanitized_message=sanitized_message,
        trusted_context=trusted_context,
        deterministic_hints=hints,
    )
    client = llm if llm is not None else _create_groq_llm()

    last_exc: Optional[Exception] = None
    attempts = 0
    for attempt in range(1, max_retries + 2):
        attempts = attempt
        try:
            raw = invoke_structured_with_json_mode_fallback(
                client,
                LeadLLMAnalysisOutput,
                messages,
                logger=logger,
            )
            recovered = _recover_json_from_llm_response(raw)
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
        f"Lead Intelligence LLM execution failed after {attempts} attempt(s): "
        f"{sanitize_broker_error(str(last_exc or 'unknown error'))}"
    ) from last_exc


class _LeadWorkflowState(TypedDict):
    enquiry: EnquiryInput
    use_mock: bool
    llm: Optional[Any]
    max_retries: int
    sanitized_message: NotRequired[str]
    hints: NotRequired[dict[str, Any]]
    llm_output: NotRequired[Optional[LeadLLMAnalysisOutput]]
    llm_attempts: NotRequired[int]
    classification: NotRequired[EnquiryClassification]
    intent: NotRequired[LeadIntent]
    extracted_requirements: NotRequired[ExtractedLeadRequirements]
    priority: NotRequired[LeadPriority]
    priority_reason: NotRequired[str]
    missing_information: NotRequired[list[str]]
    suggested_questions: NotRequired[list[str]]
    suggested_reply: NotRequired[str]
    explicit_information: NotRequired[dict[str, Any]]
    inferred_information: NotRequired[dict[str, Any]]
    warnings: NotRequired[list[str]]
    visited_nodes: NotRequired[list[str]]
    result: NotRequired[LeadIntelligenceResult]


def _node_validate_input(state: _LeadWorkflowState) -> dict[str, Any]:
    enquiry = state["enquiry"]
    redacted_msg, pii_changed = redact_broker_pii(enquiry.enquiry_message)
    warnings: list[str] = []
    if pii_changed:
        warnings.append("Personal or sensitive tokens were redacted prior to AI analysis.")
    if inspect_broker_prompt_injection(enquiry.enquiry_message):
        warnings.append("Potential prompt-injection phrasing neutralized inside enquiry message.")

    hints = _extract_deterministic_lead_hints(enquiry, redacted_msg)
    return {
        "sanitized_message": redacted_msg,
        "hints": hints,
        "warnings": warnings,
        "visited_nodes": ["validate_input"],
    }


def _node_classify_enquiry(state: _LeadWorkflowState) -> dict[str, Any]:
    enquiry = state["enquiry"]
    hints = state["hints"]
    visited = [*state.get("visited_nodes", []), "classify_enquiry"]

    if state["use_mock"]:
        cls_val = _classify_deterministically(hints)
        return {
            "llm_output": None,
            "llm_attempts": 0,
            "classification": cls_val,
            "intent": hints["intent"],
            "visited_nodes": visited,
        }

    # Build sanitized trusted context WITHOUT client_name or client_contact_reference!
    trusted_context = {
        "enquiry_id": enquiry.enquiry_id,
        "property_id": enquiry.property_id,
        "stated_intent": enquiry.stated_intent,
        "stated_budget": enquiry.stated_budget,
        "budget_currency": enquiry.budget_currency,
        "preferred_location": enquiry.preferred_location,
        "property_type": enquiry.property_type,
        "bedrooms": enquiry.bedrooms,
        "area_requirement": enquiry.area_requirement,
        "preferred_move_in_date": enquiry.preferred_move_in_date,
        "purchase_timeline": enquiry.purchase_timeline,
        "additional_requirements": enquiry.additional_requirements,
        "source_channel": enquiry.source_channel,
        "property_availability_verified": bool(enquiry.property_availability_verified),
    }

    llm_out, attempts = _invoke_lead_llm_with_retries(
        llm=state.get("llm"),
        sanitized_message=state["sanitized_message"],
        trusted_context=trusted_context,
        hints=hints,
        max_retries=state.get("max_retries", 2),
    )

    # Hard grounding guard: conflicts force UNKNOWN + unclear classification
    conflicts = hints.get("conflicts") or []
    intent: LeadIntent = "UNKNOWN" if conflicts else llm_out.intent
    cls_val: EnquiryClassification = (
        "unclear_insufficient_information" if conflicts else llm_out.classification
    )

    return {
        "llm_output": llm_out,
        "llm_attempts": attempts,
        "classification": cls_val,
        "intent": intent,
        "visited_nodes": visited,
    }


def _node_extract_requirements(state: _LeadWorkflowState) -> dict[str, Any]:
    hints = state["hints"]
    llm_out = state.get("llm_output")
    visited = [*state.get("visited_nodes", []), "extract_requirements"]

    if llm_out is None:
        req = ExtractedLeadRequirements(
            budget_min=hints["budget_min"],
            budget_max=hints["budget_max"],
            currency=hints["currency"],
            preferred_location=hints["preferred_location"],
            property_type=hints["property_type"],
            normalized_category=hints["normalized_category"],
            bedrooms=hints["bedrooms"],
            area_min=hints["area_min"],
            area_max=hints["area_max"],
            area_unit=hints["area_unit"],
            raw_area_requirement=hints["raw_area_requirement"],
            amenities=hints["amenities"],
            timeline=hints["timeline"],
            preferred_move_in_date=hints["preferred_move_in_date"],
            additional_conditions=hints["additional_conditions"],
        )
        explicit = {
            k: v
            for k, v in req.model_dump().items()
            if v is not None and v != [] and k != "normalized_category"
        }
        inferred: dict[str, Any] = {}
    else:
        raw_pt = llm_out.property_type or hints["property_type"]
        req = ExtractedLeadRequirements(
            budget_min=hints["budget_min"] if hints["budget_min"] is not None else llm_out.budget_min,
            budget_max=hints["budget_max"] if hints["budget_max"] is not None else llm_out.budget_max,
            currency=hints["currency"] or llm_out.currency,
            preferred_location=hints["preferred_location"] or llm_out.preferred_location,
            property_type=raw_pt,
            normalized_category=normalize_property_category(raw_pt) if raw_pt else None,
            bedrooms=hints["bedrooms"] if hints["bedrooms"] is not None else llm_out.bedrooms,
            area_min=hints["area_min"] if hints["area_min"] is not None else llm_out.area_min,
            area_max=hints["area_max"] if hints["area_max"] is not None else llm_out.area_max,
            area_unit=hints["area_unit"] or llm_out.area_unit,
            raw_area_requirement=hints["raw_area_requirement"] or llm_out.raw_area_requirement,
            amenities=list(dict.fromkeys([*hints["amenities"], *llm_out.amenities])),
            timeline=hints["timeline"] or llm_out.timeline,
            preferred_move_in_date=hints["preferred_move_in_date"] or llm_out.preferred_move_in_date,
            additional_conditions=list(
                dict.fromkeys([*hints["additional_conditions"], *llm_out.additional_conditions])
            ),
        )
        explicit = {
            k: v
            for k, v in req.model_dump().items()
            if v is not None and v != [] and k != "normalized_category"
        }
        inferred = dict(llm_out.inferred_requirements or {})

    return {
        "extracted_requirements": req,
        "explicit_information": explicit,
        "inferred_information": inferred,
        "visited_nodes": visited,
    }


def _node_categorise_priority(state: _LeadWorkflowState) -> dict[str, Any]:
    hints = state["hints"]
    llm_out = state.get("llm_output")
    visited = [*state.get("visited_nodes", []), "categorise_priority"]
    conflicts = hints.get("conflicts") or []

    det_priority, det_reason = _compute_priority(
        intent=state["intent"],
        classification=state["classification"],
        hints=hints,
    )
    if llm_out is None or conflicts or state["intent"] == "UNKNOWN":
        priority = det_priority
        reason = det_reason
    else:
        priority = llm_out.priority
        reason = llm_out.priority_reason

    return {
        "priority": priority,
        "priority_reason": reason,
        "visited_nodes": visited,
    }


def _node_detect_missing_information(state: _LeadWorkflowState) -> dict[str, Any]:
    hints = state["hints"]
    llm_out = state.get("llm_output")
    visited = [*state.get("visited_nodes", []), "detect_missing_information"]

    det_missing, det_questions = _detect_missing_and_questions(
        intent=state["intent"],
        req=state["extracted_requirements"],
        conflicts=hints.get("conflicts") or [],
    )
    if llm_out is not None and not hints.get("conflicts"):
        missing = list(dict.fromkeys([*det_missing, *llm_out.missing_information]))
        questions = list(dict.fromkeys([*det_questions, *llm_out.suggested_questions]))
    else:
        missing = det_missing
        questions = det_questions

    return {
        "missing_information": missing,
        "suggested_questions": questions,
        "visited_nodes": visited,
    }


def _node_generate_suggested_reply(state: _LeadWorkflowState) -> dict[str, Any]:
    enquiry = state["enquiry"]
    hints = state["hints"]
    llm_out = state.get("llm_output")
    visited = [*state.get("visited_nodes", []), "generate_suggested_reply"]

    draft = _build_safe_draft_reply(
        enquiry=enquiry,
        intent=state["intent"],
        req=state["extracted_requirements"],
        questions=state["suggested_questions"],
        conflicts=hints.get("conflicts") or [],
    )
    if llm_out is not None and not hints.get("conflicts"):
        candidate_reply, _ = redact_broker_pii(llm_out.suggested_reply)
        # Never allow LLM reply to falsely promise unverified availability
        if (
            not enquiry.property_availability_verified
            and re.search(
                r"(?i)\b(is\s+available|available\s+now|ready\s+immediately|guaranteed\s+discount)\b",
                candidate_reply,
            )
        ):
            suggested_reply = draft
        else:
            suggested_reply = candidate_reply
    else:
        suggested_reply = draft

    return {
        "suggested_reply": suggested_reply,
        "visited_nodes": visited,
    }


def _node_validate_output(state: _LeadWorkflowState) -> dict[str, Any]:
    enquiry = state["enquiry"]
    visited = [*state.get("visited_nodes", []), "validate_output"]

    proc_status: Literal["completed", "needs_clarification", "failed"] = (
        "needs_clarification"
        if state["priority"] == "NEEDS_CLARIFICATION" or state["intent"] == "UNKNOWN"
        else "completed"
    )

    result = LeadIntelligenceResult(
        enquiry_id=enquiry.enquiry_id,
        classification=state["classification"],
        intent=state["intent"],
        extracted_requirements=state["extracted_requirements"],
        priority=state["priority"],
        priority_reason=state["priority_reason"],
        missing_information=state["missing_information"],
        suggested_questions=state["suggested_questions"],
        suggested_reply=state["suggested_reply"],
        explicit_information=state["explicit_information"],
        inferred_information=state["inferred_information"],
        processing_status=proc_status,
        warnings=list(state.get("warnings", [])),
        model_metadata={
            "mode": "mock" if state["use_mock"] else "llm",
            "prompt_version": BROKER_LEAD_PROMPT_VERSION,
            "llm_attempts": state.get("llm_attempts", 0),
            "workflow_nodes": visited,
            "pii_excluded_from_llm": True,
        },
    )
    return {"result": result, "visited_nodes": visited}


def build_lead_intelligence_graph():
    """Compile the Phase 2 LangGraph StateGraph for Lead Intelligence."""
    graph = StateGraph(_LeadWorkflowState)
    graph.add_node("validate_input", _node_validate_input)
    graph.add_node("classify_enquiry", _node_classify_enquiry)
    graph.add_node("extract_requirements", _node_extract_requirements)
    graph.add_node("categorise_priority", _node_categorise_priority)
    graph.add_node("detect_missing_information", _node_detect_missing_information)
    graph.add_node("generate_suggested_reply", _node_generate_suggested_reply)
    graph.add_node("validate_output", _node_validate_output)

    graph.add_edge(START, "validate_input")
    graph.add_edge("validate_input", "classify_enquiry")
    graph.add_edge("classify_enquiry", "extract_requirements")
    graph.add_edge("extract_requirements", "categorise_priority")
    graph.add_edge("categorise_priority", "detect_missing_information")
    graph.add_edge("detect_missing_information", "generate_suggested_reply")
    graph.add_edge("generate_suggested_reply", "validate_output")
    graph.add_edge("validate_output", END)
    return graph.compile()


_LEAD_GRAPH = build_lead_intelligence_graph()


def analyze_broker_enquiry(
    enquiry: EnquiryInput | Mapping[str, Any],
    *,
    use_mock: bool = False,
    llm: Optional[Any] = None,
    max_retries: int = 2,
) -> LeadIntelligenceResult:
    """Analyze a buyer/prospective-tenant enquiry into grounded LeadIntelligenceResult.

    Raises:
        BrokerAIValidationError: On invalid or malformed input.
        BrokerAIConfigurationError: When live Groq config is missing/invalid.
        BrokerAIExecutionError: When LLM execution or structured parsing fails after retries.
    """
    try:
        validated = (
            enquiry
            if isinstance(enquiry, EnquiryInput)
            else EnquiryInput.model_validate(enquiry)
        )
    except ValidationError as exc:
        raise BrokerAIValidationError(
            f"Invalid broker enquiry input: {sanitize_broker_error(str(exc))}"
        ) from exc

    try:
        final_state = _LEAD_GRAPH.invoke(
            {
                "enquiry": validated,
                "use_mock": bool(use_mock),
                "llm": llm,
                "max_retries": max(0, min(int(max_retries), 4)),
            }
        )
    except BrokerAIError:
        raise
    except Exception as exc:
        raise BrokerAIExecutionError(
            f"Lead Intelligence workflow failed: {sanitize_broker_error(str(exc))}"
        ) from exc

    return final_state["result"]
