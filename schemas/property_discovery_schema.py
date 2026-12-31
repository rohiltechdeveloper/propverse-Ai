"""Pydantic v2 schemas, canonical Dubai categories, and exceptions for Agent 1 (Property Discovery)."""

from __future__ import annotations

import re
from typing import Literal, Optional

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

FrontendActiveTab = Literal["buy", "rent"]
NormalizedListingType = Literal["sale", "rent"]
BudgetPeriod = Literal["total_price", "annual", "monthly", "unspecified"]
AreaUnit = Literal["sqft", "sqm"]
FurnishingStatus = Literal["furnished", "semi_furnished", "unfurnished", "unknown"]
LandUseCategory = Literal[
    "residential",
    "commercial",
    "industrial",
    "mixed_use",
    "development",
    "investment",
    "agricultural",
    "unspecified",
]

PropertyCategory = Literal[
    # Residential
    "apartment",
    "studio",
    "villa",
    "townhouse",
    "penthouse",
    "duplex",
    "residential_building",
    "residential_plot",
    "residential_land",
    # Commercial
    "office",
    "retail_shop",
    "showroom",
    "commercial_building",
    "commercial_plot",
    "commercial_land",
    "commercial_unit",
    "business_centre",
    "coworking_space",
    # Industrial
    "warehouse",
    "industrial_unit",
    "factory",
    "industrial_land",
    "industrial_plot",
    "workshop",
    "storage_facility",
    "logistics_facility",
    "industrial_building",
    # Land & Plots
    "empty_land",
    "development_land",
    "mixed_use_land",
    "investment_land",
    "agricultural_land",
    # Other
    "hotel_apartment",
    "hotel",
    "mixed_use_property",
    "staff_accommodation",
    "labour_camp",
    "whole_building",
    "unknown",
]

LAND_PROPERTY_CATEGORIES: frozenset[str] = frozenset(
    {
        "empty_land",
        "residential_plot",
        "residential_land",
        "commercial_plot",
        "commercial_land",
        "industrial_plot",
        "industrial_land",
        "development_land",
        "mixed_use_land",
        "investment_land",
        "agricultural_land",
    }
)

PROPERTY_CATEGORY_DISPLAY_NAMES: dict[str, str] = {
    "apartment": "Apartment",
    "studio": "Studio",
    "villa": "Villa",
    "townhouse": "Townhouse",
    "penthouse": "Penthouse",
    "duplex": "Duplex",
    "residential_building": "Residential Building",
    "residential_plot": "Residential Plot",
    "residential_land": "Residential Land",
    "office": "Office",
    "retail_shop": "Retail Shop",
    "showroom": "Showroom",
    "commercial_building": "Commercial Building",
    "commercial_plot": "Commercial Plot",
    "commercial_land": "Commercial Land",
    "commercial_unit": "Commercial Unit",
    "business_centre": "Business Centre",
    "coworking_space": "Co-working Space",
    "warehouse": "Warehouse",
    "industrial_unit": "Industrial Unit",
    "factory": "Factory",
    "industrial_land": "Industrial Land",
    "industrial_plot": "Industrial Plot",
    "workshop": "Workshop",
    "storage_facility": "Storage Facility",
    "logistics_facility": "Logistics Facility",
    "industrial_building": "Industrial Building",
    "empty_land": "Empty Land",
    "development_land": "Development Land",
    "mixed_use_land": "Mixed-use Land",
    "investment_land": "Investment Land",
    "agricultural_land": "Agricultural Land",
    "hotel_apartment": "Hotel Apartment",
    "hotel": "Hotel",
    "mixed_use_property": "Mixed-use Property",
    "staff_accommodation": "Staff Accommodation",
    "labour_camp": "Labour Camp",
    "whole_building": "Whole Building",
    "unknown": "Unknown",
}

MAX_QUERY_CHARS = 2000
MAX_CONTEXT_CHARS = 2000
MAX_PREFERENCE_ITEMS = 20
MAX_LOCATION_ITEMS = 10

_CONTROL_CHAR_RE = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]")
_CURRENCY_RE = re.compile(r"^[A-Z]{3}$")

CANONICAL_PROPERTY_CATEGORY_VALUES: frozenset[str] = frozenset(PROPERTY_CATEGORY_DISPLAY_NAMES.keys())

CATEGORY_NORMALIZATION_MAP: dict[str, str] = {
    # Residential aliases
    "apartment": "apartment",
    "apartments": "apartment",
    "flat": "apartment",
    "flats": "apartment",
    "condo": "apartment",
    "condominium": "apartment",
    "bhk": "apartment",
    "studio": "studio",
    "studios": "studio",
    "studio apartment": "studio",
    "studio flat": "studio",
    "villa": "villa",
    "villas": "villa",
    "independent villa": "villa",
    "townhouse": "townhouse",
    "townhouses": "townhouse",
    "town house": "townhouse",
    "row house": "townhouse",
    "penthouse": "penthouse",
    "penthouses": "penthouse",
    "duplex": "duplex",
    "duplexes": "duplex",
    "residential building": "residential_building",
    "apartment building": "residential_building",
    "residential plot": "residential_plot",
    "villa plot": "residential_plot",
    "residential land": "residential_land",
    # Commercial aliases
    "office": "office",
    "offices": "office",
    "commercial office": "office",
    "office space": "office",
    "fitted office": "office",
    "shell and core office": "office",
    "retail shop": "retail_shop",
    "retail space": "retail_shop",
    "retail unit": "retail_shop",
    "shop": "retail_shop",
    "shops": "retail_shop",
    "storefront": "retail_shop",
    "showroom": "showroom",
    "showrooms": "showroom",
    "commercial building": "commercial_building",
    "office building": "commercial_building",
    "commercial tower": "commercial_building",
    "commercial plot": "commercial_plot",
    "commercial land": "commercial_land",
    "commercial unit": "commercial_unit",
    "commercial space": "commercial_unit",
    "business centre": "business_centre",
    "business center": "business_centre",
    "serviced office": "business_centre",
    "co-working space": "coworking_space",
    "coworking space": "coworking_space",
    "coworking": "coworking_space",
    "co working": "coworking_space",
    # Industrial aliases
    "warehouse": "warehouse",
    "warehouses": "warehouse",
    "storage warehouse": "warehouse",
    "industrial warehouse": "warehouse",
    "industrial unit": "industrial_unit",
    "industrial units": "industrial_unit",
    "industrial space": "industrial_unit",
    "factory": "factory",
    "factories": "factory",
    "manufacturing plant": "factory",
    "industrial land": "industrial_land",
    "industrial plot": "industrial_plot",
    "workshop": "workshop",
    "workshops": "workshop",
    "storage facility": "storage_facility",
    "cold storage": "storage_facility",
    "logistics facility": "logistics_facility",
    "logistics hub": "logistics_facility",
    "industrial building": "industrial_building",
    # Land & Plots
    "empty land": "empty_land",
    "vacant land": "empty_land",
    "vacant plot": "empty_land",
    "open land": "empty_land",
    "empty plot": "empty_land",
    "land plot": "empty_land",
    "land": "empty_land",
    "plot": "empty_land",
    "plots": "empty_land",
    "development land": "development_land",
    "development plot": "development_land",
    "mixed-use land": "mixed_use_land",
    "mixed use land": "mixed_use_land",
    "investment land": "investment_land",
    "investment plot": "investment_land",
    "agricultural land": "agricultural_land",
    "farm land": "agricultural_land",
    # Other
    "hotel apartment": "hotel_apartment",
    "hotel apartments": "hotel_apartment",
    "serviced apartment": "hotel_apartment",
    "hotel": "hotel",
    "mixed-use property": "mixed_use_property",
    "mixed use property": "mixed_use_property",
    "mixed use building": "mixed_use_property",
    "staff accommodation": "staff_accommodation",
    "staff housing": "staff_accommodation",
    "labour camp": "labour_camp",
    "labor camp": "labour_camp",
    "whole building": "whole_building",
    "entire building": "whole_building",
    "full building": "whole_building",
}


class PropertyDiscoveryError(Exception):
    """Base controlled exception for Property Discovery & Recommendation Agent."""


class PropertyDiscoveryConfigurationError(PropertyDiscoveryError):
    """Raised when required Groq configuration is missing or invalid."""


class PropertyDiscoveryValidationError(PropertyDiscoveryError, ValueError):
    """Raised when untrusted search inputs or tab context fail validation."""


class PropertyDiscoveryExtractionError(PropertyDiscoveryError):
    """Raised when requirement extraction encounters an unrecoverable failure."""


def normalize_property_category(raw: Optional[str]) -> Optional[str]:
    """Normalize raw user or LLM category wording to a canonical supported PropertyCategory."""
    if raw is None:
        return None
    cleaned = re.sub(r"[_\-]+", " ", raw.strip().lower())
    cleaned = re.sub(r"\s+", " ", cleaned).strip()
    if not cleaned:
        return None
    underscored = cleaned.replace(" ", "_")
    if underscored in CANONICAL_PROPERTY_CATEGORY_VALUES:
        return underscored
    return CATEGORY_NORMALIZATION_MAP.get(cleaned)


def is_land_category(category: Optional[str]) -> bool:
    """Return True when the canonical property category is land or a plot."""
    return bool(category and category in LAND_PROPERTY_CATEGORIES)


class PropertySearchRequirements(BaseModel):
    """Structured property search requirements extracted from natural language."""

    model_config = ConfigDict(str_strip_whitespace=True, extra="forbid")

    location: Optional[str] = Field(default=None, max_length=160)
    city: Optional[str] = Field(default=None, max_length=100)
    community: Optional[str] = Field(default=None, max_length=120)
    neighbourhood: Optional[str] = Field(default=None, max_length=120)
    preferred_locations: list[str] = Field(default_factory=list, max_length=MAX_LOCATION_ITEMS)

    min_budget: Optional[float] = Field(default=None, ge=0.0, le=1e12)
    max_budget: Optional[float] = Field(default=None, ge=0.0, le=1e12)
    currency: Optional[str] = Field(default=None, max_length=8)
    budget_period: Optional[BudgetPeriod] = None

    property_category: Optional[PropertyCategory] = None
    listing_type: NormalizedListingType

    bedrooms: Optional[int] = Field(default=None, ge=0, le=30)
    bathrooms: Optional[int] = Field(default=None, ge=0, le=30)

    minimum_area: Optional[float] = Field(default=None, gt=0.0, le=1e9)
    maximum_area: Optional[float] = Field(default=None, gt=0.0, le=1e9)
    area_unit: Optional[AreaUnit] = None

    furnishing: Optional[FurnishingStatus] = None
    parking_required: Optional[bool] = None
    minimum_parking_spaces: Optional[int] = Field(default=None, ge=0, le=500)

    amenities: list[str] = Field(default_factory=list, max_length=MAX_PREFERENCE_ITEMS)
    additional_preferences: list[str] = Field(default_factory=list, max_length=MAX_PREFERENCE_ITEMS)

    land_use_category: Optional[LandUseCategory] = None
    preferred_development_type: Optional[str] = Field(default=None, max_length=120)

    @field_validator("currency")
    @classmethod
    def _validate_currency(cls, value: Optional[str]) -> Optional[str]:
        if value is None:
            return None
        upper = value.strip().upper()
        if not upper:
            return None
        if not _CURRENCY_RE.match(upper):
            raise ValueError("currency must be a 3-letter ISO currency code such as AED or USD.")
        return upper

    @field_validator("preferred_locations", "amenities", "additional_preferences")
    @classmethod
    def _clean_string_list(cls, items: list[str]) -> list[str]:
        cleaned: list[str] = []
        seen: set[str] = set()
        for item in items:
            norm = _CONTROL_CHAR_RE.sub("", item).strip()
            if not norm:
                continue
            key = norm.lower()
            if key not in seen:
                seen.add(key)
                cleaned.append(norm[:100])
        return cleaned

    @model_validator(mode="after")
    def _enforce_land_and_range_rules(self) -> "PropertySearchRequirements":
        # Land listings must never fabricate bedrooms, bathrooms, or residential furnishing.
        if is_land_category(self.property_category):
            self.bedrooms = None
            self.bathrooms = None
            self.furnishing = None
        if self.min_budget is not None and self.max_budget is not None and self.min_budget > self.max_budget:
            raise ValueError("min_budget cannot exceed max_budget.")
        if (
            self.minimum_area is not None
            and self.maximum_area is not None
            and self.minimum_area > self.maximum_area
        ):
            raise ValueError("minimum_area cannot exceed maximum_area.")
        return self


class PropertyRequirementExtractionInput(BaseModel):
    """Trusted application input passed to Agent 1 Phase 1 extraction."""

    model_config = ConfigDict(str_strip_whitespace=True, extra="forbid")

    user_query: str = Field(..., min_length=1, max_length=MAX_QUERY_CHARS)
    active_tab: FrontendActiveTab
    conversation_context: Optional[str] = Field(default=None, max_length=MAX_CONTEXT_CHARS)

    @field_validator("active_tab", mode="before")
    @classmethod
    def _normalize_active_tab(cls, value: object) -> str:
        if not isinstance(value, str):
            raise ValueError("active_tab must be 'buy' or 'rent'.")
        lowered = value.strip().lower()
        if lowered not in ("buy", "rent"):
            raise ValueError("active_tab must be 'buy' or 'rent'.")
        return lowered

    @field_validator("user_query")
    @classmethod
    def _validate_query(cls, value: str) -> str:
        cleaned = _CONTROL_CHAR_RE.sub(" ", value).strip()
        if not cleaned:
            raise ValueError("user_query must not be empty.")
        return cleaned

    @field_validator("conversation_context")
    @classmethod
    def _validate_context(cls, value: Optional[str]) -> Optional[str]:
        if value is None:
            return None
        cleaned = _CONTROL_CHAR_RE.sub(" ", value).strip()
        return cleaned or None


class IntentConflictDetail(BaseModel):
    """Represents any conflict between the trusted active tab and the user's request."""

    model_config = ConfigDict(str_strip_whitespace=True, extra="forbid")

    has_conflict: bool = False
    active_tab: FrontendActiveTab
    expected_listing_type: NormalizedListingType
    detected_query_intent: Optional[NormalizedListingType] = None
    llm_proposed_listing_type: Optional[str] = None
    message: Optional[str] = None


class PropertyRequirementLLMOutput(BaseModel):
    """Strict structured-output schema returned by Groq LLM (untrusted until validated & merged)."""

    model_config = ConfigDict(str_strip_whitespace=True, extra="forbid")

    detected_user_intent: Literal["buy", "rent", "sale", "ambiguous", "none"] = "none"
    location: Optional[str] = Field(default=None, max_length=160)
    city: Optional[str] = Field(default=None, max_length=100)
    community: Optional[str] = Field(default=None, max_length=120)
    neighbourhood: Optional[str] = Field(default=None, max_length=120)
    preferred_locations: list[str] = Field(default_factory=list, max_length=MAX_LOCATION_ITEMS)
    min_budget: Optional[float] = Field(default=None, ge=0.0, le=1e12)
    max_budget: Optional[float] = Field(default=None, ge=0.0, le=1e12)
    currency: Optional[str] = Field(default=None, max_length=8)
    budget_period: Optional[BudgetPeriod] = None
    property_category: Optional[str] = Field(default=None, max_length=80)
    bedrooms: Optional[int] = Field(default=None, ge=0, le=30)
    bathrooms: Optional[int] = Field(default=None, ge=0, le=30)
    minimum_area: Optional[float] = Field(default=None, gt=0.0, le=1e9)
    maximum_area: Optional[float] = Field(default=None, gt=0.0, le=1e9)
    area_unit: Optional[AreaUnit] = None
    furnishing: Optional[FurnishingStatus] = None
    parking_required: Optional[bool] = None
    minimum_parking_spaces: Optional[int] = Field(default=None, ge=0, le=500)
    amenities: list[str] = Field(default_factory=list, max_length=MAX_PREFERENCE_ITEMS)
    additional_preferences: list[str] = Field(default_factory=list, max_length=MAX_PREFERENCE_ITEMS)
    land_use_category: Optional[LandUseCategory] = None
    preferred_development_type: Optional[str] = Field(default=None, max_length=120)
    confidence_score: float = Field(default=0.7, ge=0.0, le=1.0)


class PropertyRequirementExtractionResult(BaseModel):
    """Final validated response returned by Agent 1 Phase 1."""

    model_config = ConfigDict(str_strip_whitespace=True, extra="forbid")

    success: bool
    requirements: Optional[PropertySearchRequirements] = None
    active_tab: FrontendActiveTab
    normalized_listing_type: NormalizedListingType
    extracted_fields: list[str] = Field(default_factory=list)
    missing_information: list[str] = Field(default_factory=list)
    clarification_questions: list[str] = Field(default_factory=list)
    intent_conflict: IntentConflictDetail
    confidence_score: float = Field(default=0.0, ge=0.0, le=1.0)
    warnings: list[str] = Field(default_factory=list)
    error_code: Optional[str] = None
    error_message: Optional[str] = None


class PropertyListingCandidate(BaseModel):
    """Sanitized public property listing candidate passed from FastAPI DB layer (no PII)."""

    model_config = ConfigDict(str_strip_whitespace=True, extra="forbid")

    property_id: int = Field(..., ge=1)
    title: str = Field(..., min_length=1, max_length=255)
    listing_type: NormalizedListingType
    property_category: str = Field(..., min_length=1, max_length=80)
    raw_property_type: Optional[str] = Field(default=None, max_length=80)
    status: str = Field(default="available", max_length=40)
    location: Optional[str] = Field(default=None, max_length=160)
    city: Optional[str] = Field(default="Dubai", max_length=100)
    community: Optional[str] = Field(default=None, max_length=120)
    neighbourhood: Optional[str] = Field(default=None, max_length=120)
    sale_price: Optional[float] = Field(default=None, ge=0.0, le=1e12)
    rent_amount: Optional[float] = Field(default=None, ge=0.0, le=1e12)
    currency: Optional[str] = Field(default="AED", max_length=8)
    budget_period: Optional[BudgetPeriod] = None
    bedrooms: Optional[int] = Field(default=None, ge=0, le=30)
    bathrooms: Optional[int] = Field(default=None, ge=0, le=30)
    area_sqft: Optional[float] = Field(default=None, gt=0.0, le=1e9)
    plot_area_sqft: Optional[float] = Field(default=None, gt=0.0, le=1e9)
    furnishing: Optional[FurnishingStatus] = None
    parking_spaces: Optional[int] = Field(default=None, ge=0, le=500)
    amenities: list[str] = Field(default_factory=list, max_length=50)
    land_use_category: Optional[LandUseCategory] = None
    development_type: Optional[str] = Field(default=None, max_length=120)
    is_published: bool = True

    @field_validator("property_category")
    @classmethod
    def _normalize_candidate_category(cls, value: str) -> str:
        norm = normalize_property_category(value)
        return norm or "unknown"


class RankedPropertyRecommendation(BaseModel):
    """Grounded, explainable property match returned by Agent 1 Phase 2."""

    model_config = ConfigDict(str_strip_whitespace=True, extra="forbid")

    property_id: int = Field(..., ge=1)
    title: str
    listing_type: NormalizedListingType
    property_category: str
    location: Optional[str] = None
    community: Optional[str] = None
    price: Optional[float] = None
    currency: Optional[str] = None
    budget_period: Optional[BudgetPeriod] = None
    bedrooms: Optional[int] = None
    bathrooms: Optional[int] = None
    area_sqft: Optional[float] = None
    furnishing: Optional[FurnishingStatus] = None
    parking_spaces: Optional[int] = None
    amenities: list[str] = Field(default_factory=list)
    land_use_category: Optional[LandUseCategory] = None
    match_tier: Literal["exact_match", "near_match"]
    match_score: float = Field(..., ge=0.0, le=100.0)
    match_reasons: list[str] = Field(default_factory=list)
    unmatched_preferences: list[str] = Field(default_factory=list)
    relaxation_notes: list[str] = Field(default_factory=list)


class PropertyDiscoveryMatchResult(BaseModel):
    """Consolidated Phase 1 + Phase 2 result combining extraction and grounded ranking."""

    model_config = ConfigDict(str_strip_whitespace=True, extra="forbid")

    success: bool
    active_tab: FrontendActiveTab
    normalized_listing_type: NormalizedListingType
    requirements: Optional[PropertySearchRequirements] = None
    intent_conflict: IntentConflictDetail
    exact_matches: list[RankedPropertyRecommendation] = Field(default_factory=list)
    near_matches: list[RankedPropertyRecommendation] = Field(default_factory=list)
    total_candidates_evaluated: int = Field(default=0, ge=0)
    clarification_questions: list[str] = Field(default_factory=list)
    warnings: list[str] = Field(default_factory=list)
    error_code: Optional[str] = None
    error_message: Optional[str] = None
