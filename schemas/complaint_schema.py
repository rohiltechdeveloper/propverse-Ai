"""Pydantic schemas for complaint analysis and structured semantic evidence."""

from typing import Literal, Optional

from pydantic import BaseModel, ConfigDict, Field, field_validator

IssueType = Literal[
    "plumbing",
    "electrical",
    "hvac",
    "structural",
    "appliance",
    "other",
]

SeverityLevel = Literal["routine", "urgent", "critical"]

HazardStatus = Literal[
    "active",
    "suspected",
    "negated",
    "historical",
    "hypothetical",
    "resolved",
    "unknown",
]

SeverityDegree = Literal["minor", "moderate", "severe", "unknown"]

ElectricalExposure = Literal[
    "direct_contact",
    "nearby_wet_area",
    "nearby_dry",
    "unrelated",
    "unknown",
]

FluidCondition = Literal[
    "minor_dripping",
    "significant_dripping",
    "active_leak",
    "continuous_leak",
    "overflowing",
    "accumulated_water",
    "actual_flooding",
    "unknown",
]

ResponseWindow = Literal[
    "routine_schedule",
    "within_24_hours",
    "immediate",
]

RecommendedTier = Literal[
    "Tier 1 - Critical",
    "Tier 2 - Urgent",
    "Tier 3 - Routine",
]


class ReportedHazard(BaseModel):
    """Structured representation of a single hazard mentioned in a complaint."""

    model_config = ConfigDict(str_strip_whitespace=True)

    hazard_type: str = Field(..., min_length=1)
    component: Optional[str] = None
    status: HazardStatus = "active"
    severity_degree: SeverityDegree = "unknown"
    electrical_exposure: ElectricalExposure = "unrelated"
    fluid_condition: FluidCondition = "unknown"
    evidence_summary: Optional[str] = None


class ComplaintAnalysis(BaseModel):
    """Structured output produced by the complaint analysis step."""

    model_config = ConfigDict(str_strip_whitespace=True)

    issue_type: IssueType = Field(
        ...,
        description="Categorized maintenance issue type.",
    )
    severity: SeverityLevel = Field(
        ...,
        description="Severity classification of the complaint.",
    )
    required_skill: str = Field(
        ...,
        min_length=1,
        description="Primary technician skill required to resolve the issue.",
    )
    safety_risk: bool = Field(
        ...,
        description="Whether the complaint indicates a safety hazard.",
    )
    confidence: float = Field(
        ...,
        ge=0.0,
        le=1.0,
        description="Confidence score between 0.0 and 1.0.",
    )
    recommended_action: str = Field(
        ...,
        min_length=1,
        description="Recommended immediate or next action for the issue.",
    )
    # Optional semantic evidence fields (defaulted safely for backward compatibility).
    affected_component: Optional[str] = None
    current_status: HazardStatus = "unknown"
    reported_hazards: list[ReportedHazard] = Field(default_factory=list)
    hazard_status: HazardStatus = "unknown"
    severity_degree: SeverityDegree = "unknown"
    active_maintenance_condition: bool = True
    damage_progression: bool = False
    essential_service_impact: bool = False
    immediate_safety_risk: bool = False
    emergency_detected: bool = False
    maintenance_urgency: Optional[SeverityLevel] = None
    recommended_response_window: Optional[ResponseWindow] = None
    electrical_exposure: ElectricalExposure = "unknown"
    fluid_condition: FluidCondition = "unknown"
    immediate_danger_evidence: Optional[str] = None
    negation_context: Optional[str] = None
    historical_context: Optional[str] = None
    hypothetical_context: Optional[str] = None
    reasoning: Optional[str] = None
    recommended_tier: Optional[RecommendedTier] = None

    @field_validator(
        "affected_component",
        "immediate_danger_evidence",
        "negation_context",
        "historical_context",
        "hypothetical_context",
        "reasoning",
        mode="before",
    )
    @classmethod
    def _blank_to_none(cls, value: Optional[str]) -> Optional[str]:
        if value is None:
            return None
        if isinstance(value, str):
            stripped = value.strip()
            return stripped or None
        return value
