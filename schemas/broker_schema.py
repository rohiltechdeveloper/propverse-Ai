"""Shared Pydantic v2 schemas, validation rules, and exceptions for Broker AI Intelligence (Phase 2 & 3)."""

from __future__ import annotations

import re
from typing import Any, Literal, Optional, Union

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from schemas.property_discovery_schema import (
    AreaUnit,
    FurnishingStatus,
    normalize_property_category,
)

MAX_ENQUIRY_CHARS = 4000
MAX_LIST_ITEMS = 30
MAX_TEXT_FIELD_CHARS = 240
MAX_DESCRIPTION_CHARS = 4000

_CONTROL_CHAR_RE = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]")
_CURRENCY_RE = re.compile(r"^[A-Z]{3}$")

EnquiryClassification = Literal[
    "property_purchase_enquiry",
    "property_rental_enquiry",
    "general_property_enquiry",
    "property_viewing_enquiry",
    "existing_enquiry_followup",
    "unclear_insufficient_information",
]

LeadIntent = Literal["BUY", "RENT", "UNKNOWN"]
LeadPriority = Literal["HIGH", "MEDIUM", "LOW", "NEEDS_CLARIFICATION"]
ListingPurpose = Literal["SALE", "RENT"]

VALID_ENQUIRY_CLASSIFICATIONS: frozenset[str] = frozenset(
    {
        "property_purchase_enquiry",
        "property_rental_enquiry",
        "general_property_enquiry",
        "property_viewing_enquiry",
        "existing_enquiry_followup",
        "unclear_insufficient_information",
    }
)


class BrokerAIError(Exception):
    """Base controlled exception for Broker AI Intelligence agents."""


class BrokerAIConfigurationError(BrokerAIError):
    """Raised when required Groq configuration is missing or invalid."""


class BrokerAIValidationError(BrokerAIError, ValueError):
    """Raised when untrusted enquiry or listing inputs fail validation."""


class BrokerAIExecutionError(BrokerAIError):
    """Raised when LLM or workflow execution fails unrecoverably."""


def _clean_text(value: Optional[str], *, max_len: int = MAX_TEXT_FIELD_CHARS) -> Optional[str]:
    if value is None:
        return None
    cleaned = _CONTROL_CHAR_RE.sub(" ", value).strip()
    if not cleaned:
        return None
    return cleaned[:max_len]


def _clean_string_list(items: list[str], *, max_items: int = MAX_LIST_ITEMS) -> list[str]:
    cleaned: list[str] = []
    seen: set[str] = set()
    for raw in items:
        item = _clean_text(raw, max_len=140)
        if not item:
            continue
        low = item.lower()
        if low not in seen:
            seen.add(low)
            cleaned.append(item)
            if len(cleaned) >= max_items:
                break
    return cleaned


def _normalize_area_unit(raw: Optional[str]) -> Optional[AreaUnit]:
    if not raw:
        return None
    low = re.sub(r"[\s.]+", "", raw.strip().lower())
    if low in {"sqft", "ft2", "squarefeet", "squarefoot"}:
        return "sqft"
    if low in {"sqm", "m2", "squaremeters", "squaremeter", "sqmt", "sqmtr"}:
        return "sqm"
    return None


# =====================================================================
# PHASE 2 — LEAD INTELLIGENCE SCHEMAS
# =====================================================================


class EnquiryInput(BaseModel):
    """Validated broker lead enquiry input (incomplete enquiries fully supported)."""

    model_config = ConfigDict(str_strip_whitespace=True, extra="forbid")

    enquiry_id: Union[int, str]
    property_id: Optional[int] = Field(default=None, ge=1)
    enquiry_message: str = Field(..., min_length=1, max_length=MAX_ENQUIRY_CHARS)

    # Personal contact fields are accepted on input but NEVER sent to the LLM.
    client_name: Optional[str] = Field(default=None, max_length=160)
    client_contact_reference: Optional[str] = Field(default=None, max_length=160)

    stated_intent: Optional[str] = Field(default=None, max_length=40)
    stated_budget: Optional[float] = Field(default=None, ge=0.0, le=1e12)
    budget_currency: str = Field(default="INR", max_length=8)
    preferred_location: Optional[str] = Field(default=None, max_length=160)
    property_type: Optional[str] = Field(default=None, max_length=80)
    bedrooms: Optional[int] = Field(default=None, ge=0, le=30)
    area_requirement: Optional[Union[str, float, int]] = None
    preferred_move_in_date: Optional[str] = Field(default=None, max_length=80)
    purchase_timeline: Optional[str] = Field(default=None, max_length=120)
    additional_requirements: list[str] = Field(default_factory=list, max_length=MAX_LIST_ITEMS)
    source_channel: Optional[str] = Field(default=None, max_length=80)

    # Verification gate: only claim availability in reply draft when True
    property_availability_verified: Optional[bool] = None

    @field_validator("enquiry_id")
    @classmethod
    def _validate_enquiry_id(cls, value: Union[int, str]) -> Union[int, str]:
        if isinstance(value, int):
            if value < 1:
                raise ValueError("enquiry_id must be >= 1.")
            return value
        cleaned = _clean_text(str(value), max_len=120)
        if not cleaned:
            raise ValueError("enquiry_id cannot be empty.")
        return cleaned

    @field_validator("enquiry_message")
    @classmethod
    def _validate_message(cls, value: str) -> str:
        cleaned = _CONTROL_CHAR_RE.sub(" ", value).strip()
        if not cleaned:
            raise ValueError("enquiry_message cannot be empty.")
        return cleaned

    @field_validator("budget_currency")
    @classmethod
    def _validate_currency(cls, value: Optional[str]) -> str:
        if not value or not value.strip():
            return "INR"
        upper = value.strip().upper()
        if not _CURRENCY_RE.match(upper):
            raise ValueError("budget_currency must be a 3-letter ISO currency code.")
        return upper

    @field_validator("stated_intent")
    @classmethod
    def _normalize_intent(cls, value: Optional[str]) -> Optional[str]:
        if value is None:
            return None
        low = value.strip().lower()
        if not low:
            return None
        if low in {"buy", "purchase", "sale"}:
            return "BUY"
        if low in {"rent", "lease", "rental", "let"}:
            return "RENT"
        if low in {"unknown", "unspecified", "unsure"}:
            return "UNKNOWN"
        raise ValueError("stated_intent must be one of BUY, RENT, or UNKNOWN.")

    @field_validator("additional_requirements", mode="before")
    @classmethod
    def _coerce_additional_requirements(cls, value: Any) -> list[str]:
        if value is None:
            return []
        if isinstance(value, str):
            parts = [p.strip() for p in re.split(r"[,;\n]+", value) if p.strip()]
            return _clean_string_list(parts)
        if isinstance(value, list):
            return _clean_string_list([str(x) for x in value])
        raise ValueError("additional_requirements must be a list of strings or comma-separated string.")

    @field_validator("area_requirement")
    @classmethod
    def _validate_area_requirement(
        cls, value: Optional[Union[str, float, int]]
    ) -> Optional[Union[str, float, int]]:
        if value is None:
            return None
        if isinstance(value, (int, float)):
            if float(value) <= 0:
                raise ValueError("area_requirement must be positive when numeric.")
            return float(value)
        cleaned = _clean_text(str(value), max_len=100)
        return cleaned


class ExtractedLeadRequirements(BaseModel):
    """Grounded buyer/tenant requirements extracted from the enquiry."""

    model_config = ConfigDict(str_strip_whitespace=True, extra="forbid")

    budget_min: Optional[float] = Field(default=None, ge=0.0, le=1e12)
    budget_max: Optional[float] = Field(default=None, ge=0.0, le=1e12)
    currency: Optional[str] = Field(default=None, max_length=8)
    preferred_location: Optional[str] = Field(default=None, max_length=160)
    property_type: Optional[str] = Field(default=None, max_length=80)
    normalized_category: Optional[str] = Field(default=None, max_length=80)
    bedrooms: Optional[int] = Field(default=None, ge=0, le=30)
    area_min: Optional[float] = Field(default=None, gt=0.0, le=1e9)
    area_max: Optional[float] = Field(default=None, gt=0.0, le=1e9)
    area_unit: Optional[str] = Field(default=None, max_length=24)
    raw_area_requirement: Optional[str] = Field(default=None, max_length=100)
    amenities: list[str] = Field(default_factory=list, max_length=MAX_LIST_ITEMS)
    timeline: Optional[str] = Field(default=None, max_length=120)
    preferred_move_in_date: Optional[str] = Field(default=None, max_length=80)
    additional_conditions: list[str] = Field(default_factory=list, max_length=MAX_LIST_ITEMS)


class LeadLLMAnalysisOutput(BaseModel):
    """Strict structured output expected from the LLM (validated & merged safely)."""

    model_config = ConfigDict(str_strip_whitespace=True, extra="forbid")

    classification: EnquiryClassification
    intent: LeadIntent
    budget_min: Optional[float] = Field(default=None, ge=0.0, le=1e12)
    budget_max: Optional[float] = Field(default=None, ge=0.0, le=1e12)
    currency: Optional[str] = Field(default=None, max_length=8)
    preferred_location: Optional[str] = Field(default=None, max_length=160)
    property_type: Optional[str] = Field(default=None, max_length=80)
    bedrooms: Optional[int] = Field(default=None, ge=0, le=30)
    area_min: Optional[float] = Field(default=None, gt=0.0, le=1e9)
    area_max: Optional[float] = Field(default=None, gt=0.0, le=1e9)
    area_unit: Optional[str] = Field(default=None, max_length=24)
    raw_area_requirement: Optional[str] = Field(default=None, max_length=100)
    amenities: list[str] = Field(default_factory=list, max_length=MAX_LIST_ITEMS)
    timeline: Optional[str] = Field(default=None, max_length=120)
    preferred_move_in_date: Optional[str] = Field(default=None, max_length=80)
    additional_conditions: list[str] = Field(default_factory=list, max_length=MAX_LIST_ITEMS)
    inferred_requirements: dict[str, Any] = Field(default_factory=dict)
    priority: LeadPriority
    priority_reason: str = Field(..., min_length=3, max_length=400)
    missing_information: list[str] = Field(default_factory=list, max_length=MAX_LIST_ITEMS)
    suggested_questions: list[str] = Field(default_factory=list, max_length=MAX_LIST_ITEMS)
    suggested_reply: str = Field(..., min_length=5, max_length=1500)

    @field_validator(
        "amenities",
        "additional_conditions",
        "missing_information",
        "suggested_questions",
        mode="before",
    )
    @classmethod
    def _coerce_null_lists(cls, value: Any) -> list[Any]:
        if value is None:
            return []
        return value

    @field_validator("inferred_requirements", mode="before")
    @classmethod
    def _coerce_inferred_dict(cls, value: Any) -> dict[str, Any]:
        if value is None or value == []:
            return {}
        return value


class LeadIntelligenceResult(BaseModel):
    """Final validated Lead Intelligence output (no fabricated confidence scores or chain-of-thought)."""

    model_config = ConfigDict(str_strip_whitespace=True, extra="forbid")

    enquiry_id: Union[int, str]
    classification: EnquiryClassification
    intent: LeadIntent
    extracted_requirements: ExtractedLeadRequirements
    priority: LeadPriority
    priority_reason: str = Field(..., min_length=3, max_length=500)
    missing_information: list[str] = Field(default_factory=list)
    suggested_questions: list[str] = Field(default_factory=list)
    suggested_reply: str = Field(..., min_length=1, max_length=2000)
    explicit_information: dict[str, Any] = Field(default_factory=dict)
    inferred_information: dict[str, Any] = Field(default_factory=dict)
    processing_status: Literal["completed", "needs_clarification", "failed"]
    warnings: list[str] = Field(default_factory=list)
    model_metadata: dict[str, Any] = Field(default_factory=dict)


# =====================================================================
# PHASE 3 — LISTING INTELLIGENCE & CLIENT MATCHING SCHEMAS
# =====================================================================


class PropertyListingInput(BaseModel):
    """Validated real property details supplied by backend/broker for Listing Intelligence."""

    model_config = ConfigDict(str_strip_whitespace=True, extra="forbid")

    property_id: int = Field(..., ge=1)
    title: Optional[str] = Field(default=None, max_length=240)
    category: Optional[str] = Field(default=None, max_length=80)
    purpose: ListingPurpose
    property_type: Optional[str] = Field(default=None, max_length=80)

    bedrooms: Optional[int] = Field(default=None, ge=0, le=30)
    bathrooms: Optional[int] = Field(default=None, ge=0, le=30)
    built_up_area: Optional[float] = Field(default=None, gt=0.0, le=1e9)
    area_unit: Optional[AreaUnit] = None

    location: Optional[str] = Field(default=None, max_length=160)
    locality: Optional[str] = Field(default=None, max_length=160)
    amenities: list[str] = Field(default_factory=list, max_length=MAX_LIST_ITEMS)
    furnishing_status: Optional[FurnishingStatus] = None
    property_condition: Optional[str] = Field(default=None, max_length=120)
    description: Optional[str] = Field(default=None, max_length=MAX_DESCRIPTION_CHARS)
    available_from: Optional[str] = Field(default=None, max_length=80)

    is_available: Optional[bool] = None
    is_published: bool = True

    asking_price: Optional[float] = Field(default=None, ge=0.0, le=1e12)
    rental_amount: Optional[float] = Field(default=None, ge=0.0, le=1e12)
    currency: str = Field(default="AED", max_length=8)
    additional_features: list[str] = Field(default_factory=list, max_length=MAX_LIST_ITEMS)

    # Authorization controls supplied by backend when filtering clients
    broker_id: Optional[int] = Field(default=None, ge=1)
    active_assigned_broker_ids: Optional[list[int]] = None

    @field_validator("purpose", mode="before")
    @classmethod
    def _normalize_purpose(cls, value: Any) -> str:
        if not isinstance(value, str):
            raise ValueError("purpose must be 'SALE' or 'RENT'.")
        low = value.strip().lower()
        if low in {"sale", "buy", "sell"}:
            return "SALE"
        if low in {"rent", "rental", "lease"}:
            return "RENT"
        raise ValueError("purpose must be 'SALE' or 'RENT'.")

    @field_validator("area_unit", mode="before")
    @classmethod
    def _coerce_area_unit(cls, value: Any) -> Optional[AreaUnit]:
        if value is None or (isinstance(value, str) and not value.strip()):
            return None
        norm = _normalize_area_unit(str(value))
        if norm is None:
            raise ValueError("area_unit must be 'sqft' or 'sqm'.")
        return norm

    @field_validator("furnishing_status", mode="before")
    @classmethod
    def _coerce_furnishing(cls, value: Any) -> Optional[FurnishingStatus]:
        if value is None or (isinstance(value, str) and not value.strip()):
            return None
        low = str(value).strip().lower().replace("-", "_").replace(" ", "_")
        if low in {"furnished", "fully_furnished"}:
            return "furnished"
        if low in {"semi_furnished", "partly_furnished"}:
            return "semi_furnished"
        if low in {"unfurnished", "not_furnished"}:
            return "unfurnished"
        if low == "unknown":
            return "unknown"
        raise ValueError("Unsupported furnishing_status value.")

    @field_validator("currency")
    @classmethod
    def _validate_currency(cls, value: Optional[str]) -> str:
        if not value or not value.strip():
            return "AED"
        upper = value.strip().upper()
        if not _CURRENCY_RE.match(upper):
            raise ValueError("currency must be a 3-letter ISO currency code.")
        return upper

    @field_validator("amenities", "additional_features", mode="before")
    @classmethod
    def _coerce_features(cls, value: Any) -> list[str]:
        if value is None:
            return []
        if isinstance(value, str):
            return _clean_string_list([x.strip() for x in re.split(r"[,;\n]+", value) if x.strip()])
        if isinstance(value, list):
            return _clean_string_list([str(x) for x in value])
        raise ValueError("Expected list of strings or comma-separated string.")

    @model_validator(mode="after")
    def _validate_area_consistency(self) -> "PropertyListingInput":
        if self.built_up_area is not None and self.area_unit is None:
            self.area_unit = "sqft"
        return self


class AuthorizedClientRequirementInput(BaseModel):
    """Sanitized active buyer/tenant requirement record supplied by the backend."""

    model_config = ConfigDict(str_strip_whitespace=True, extra="forbid")

    client_reference: str = Field(..., min_length=1, max_length=120)
    enquiry_id: Optional[Union[int, str]] = None
    assigned_broker_id: Optional[int] = Field(default=None, ge=1)
    broker_assignment_active: bool = True
    intent: LeadIntent = "UNKNOWN"
    min_budget: Optional[float] = Field(default=None, ge=0.0, le=1e12)
    max_budget: Optional[float] = Field(default=None, ge=0.0, le=1e12)
    currency: Optional[str] = Field(default=None, max_length=8)
    preferred_location: Optional[str] = Field(default=None, max_length=160)
    preferred_locations: list[str] = Field(default_factory=list, max_length=10)
    property_type: Optional[str] = Field(default=None, max_length=80)
    bedrooms: Optional[int] = Field(default=None, ge=0, le=30)
    bathrooms: Optional[int] = Field(default=None, ge=0, le=30)
    minimum_area_sqft: Optional[float] = Field(default=None, gt=0.0, le=1e9)
    maximum_area_sqft: Optional[float] = Field(default=None, gt=0.0, le=1e9)
    furnishing: Optional[FurnishingStatus] = None
    amenities: list[str] = Field(default_factory=list, max_length=MAX_LIST_ITEMS)
    client_status: str = Field(default="active", max_length=40)

    @field_validator("intent", mode="before")
    @classmethod
    def _coerce_intent(cls, value: Any) -> str:
        if not value:
            return "UNKNOWN"
        low = str(value).strip().lower()
        if low in {"buy", "sale", "purchase"}:
            return "BUY"
        if low in {"rent", "rental", "lease"}:
            return "RENT"
        if low in {"unknown", "unspecified"}:
            return "UNKNOWN"
        raise ValueError("intent must be BUY, RENT, or UNKNOWN.")

    @field_validator("currency")
    @classmethod
    def _validate_currency(cls, value: Optional[str]) -> Optional[str]:
        if value is None or not value.strip():
            return None
        upper = value.strip().upper()
        if not _CURRENCY_RE.match(upper):
            raise ValueError("currency must be a 3-letter ISO currency code.")
        return upper

    @field_validator("client_reference")
    @classmethod
    def _reject_raw_pii_in_reference(cls, value: str) -> str:
        cleaned = _clean_text(value, max_len=120)
        if not cleaned:
            raise ValueError("client_reference cannot be empty.")
        return cleaned


class ListingMissingInfoItem(BaseModel):
    """Actionable missing listing information item returned to the broker."""

    model_config = ConfigDict(str_strip_whitespace=True, extra="forbid")

    field: str
    why_it_matters: str
    suggested_information_to_collect: str


class MatchedClientRecommendation(BaseModel):
    """Grounded matching client returned via the Property Discovery matching adapter."""

    model_config = ConfigDict(str_strip_whitespace=True, extra="forbid")

    client_reference: str
    enquiry_id: Optional[Union[int, str]] = None
    match_tier: Literal["exact_match", "near_match"]
    matching_fields: list[str] = Field(default_factory=list)
    match_reasons: list[str] = Field(default_factory=list)
    unmatched_preferences: list[str] = Field(default_factory=list)
    relaxation_notes: list[str] = Field(default_factory=list)


class ListingLLMOutput(BaseModel):
    """Strict structured description & highlights output expected from the LLM."""

    model_config = ConfigDict(str_strip_whitespace=True, extra="forbid")

    generated_description: str = Field(..., min_length=10, max_length=3000)
    concise_description: str = Field(..., min_length=10, max_length=600)
    highlights: list[str] = Field(default_factory=list, max_length=20)


class ListingIntelligenceResult(BaseModel):
    """Final validated Listing Intelligence + Client Matching result."""

    model_config = ConfigDict(str_strip_whitespace=True, extra="forbid")

    property_id: int = Field(..., ge=1)
    generated_description: str
    concise_description: str
    highlights: list[str] = Field(default_factory=list)
    missing_information: list[ListingMissingInfoItem] = Field(default_factory=list)
    suggested_profile_criteria: dict[str, Any] = Field(default_factory=dict)
    matching_clients: list[MatchedClientRecommendation] = Field(default_factory=list)
    match_reasons: list[str] = Field(default_factory=list)
    warnings: list[str] = Field(default_factory=list)
    processing_status: Literal["completed", "insufficient_data", "partial_failure", "failed"]
    model_metadata: dict[str, Any] = Field(default_factory=dict)


# =====================================================================
# PHASE 6+ — CHANNEL COMMUNICATION & CALENDAR CONTENT DRAFTING
# =====================================================================

CommunicationChannel = Literal["email", "sms", "whatsapp", "calendar_invite"]


class CommunicationDraftInput(BaseModel):
    """PII-free input for generating Email, SMS, WhatsApp, or Calendar invite copy."""

    model_config = ConfigDict(str_strip_whitespace=True, extra="forbid")

    channel: CommunicationChannel
    category: str = Field(default="followup_after_no_response", max_length=64)
    handler_role: Literal["owner", "broker"] = "owner"
    property_id: Optional[int] = Field(default=None, ge=1)
    property_title: Optional[str] = Field(default=None, max_length=200)
    location: Optional[str] = Field(default=None, max_length=160)
    purpose: Optional[ListingPurpose] = None
    viewing_mode: Optional[Literal["IN_PERSON", "VIRTUAL"]] = None
    scheduled_date: Optional[str] = Field(default=None, max_length=16)
    scheduled_time: Optional[str] = Field(default=None, max_length=16)
    timezone_name: str = Field(default="Asia/Dubai", max_length=64)
    enquiry_context: Optional[str] = Field(default=None, max_length=2000)

    @field_validator("purpose", mode="before")
    @classmethod
    def _coerce_comm_purpose(cls, value: Any) -> Optional[str]:
        if value is None or (isinstance(value, str) and not value.strip()):
            return None
        low = str(value).strip().lower()
        if low in {"sale", "buy", "sell"}:
            return "SALE"
        if low in {"rent", "rental", "lease"}:
            return "RENT"
        return None


class CommunicationLLMOutput(BaseModel):
    """Structured channel copy generated by Groq LLM."""

    model_config = ConfigDict(str_strip_whitespace=True, extra="forbid")

    subject: Optional[str] = Field(default=None, max_length=180)
    message_body: str = Field(..., min_length=10, max_length=2000)
    calendar_summary: Optional[str] = Field(default=None, max_length=200)
    calendar_description: Optional[str] = Field(default=None, max_length=1200)


class CommunicationDraftResult(BaseModel):
    """Final validated channel communication draft (advisory/draft-only, zero PII stored)."""

    model_config = ConfigDict(str_strip_whitespace=True, extra="forbid")

    channel: CommunicationChannel
    category: str
    handler_role: Literal["owner", "broker"]
    subject: str = Field(..., min_length=3, max_length=200)
    message_body: str = Field(..., min_length=10, max_length=2000)
    calendar_summary: Optional[str] = None
    calendar_description: Optional[str] = None
    warnings: list[str] = Field(default_factory=list)
    processing_status: Literal["completed", "fallback_template"] = "completed"
    model_metadata: dict[str, Any] = Field(default_factory=dict)
