"""Pydantic schemas for emergency assessment."""

from typing import Optional

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from schemas.complaint_schema import (
    ElectricalExposure,
    FluidCondition,
    HazardStatus,
    ResponseWindow,
    SeverityDegree,
    SeverityLevel,
)


class EmergencyAssessment(BaseModel):
    """Structured output evaluating whether a complaint is an emergency."""

    model_config = ConfigDict(str_strip_whitespace=True)

    is_emergency: bool = Field(
        ...,
        description="Whether the reported issue constitutes an emergency.",
    )
    emergency_type: Optional[str] = Field(
        default=None,
        description="Category of emergency when is_emergency is True.",
    )
    severity: SeverityLevel = Field(
        ...,
        description="Assessed severity level of the situation.",
    )
    immediate_safety_guidance: str = Field(
        ...,
        min_length=1,
        description="Immediate safety instructions for occupants or staff.",
    )
    escalation_required: bool = Field(
        ...,
        description="Whether urgent human or emergency escalation is required.",
    )
    confidence: float = Field(
        ...,
        ge=0.0,
        le=1.0,
        description="Confidence score between 0.0 and 1.0.",
    )
    supporting_evidence: Optional[str] = None
    hazard_status: HazardStatus = "unknown"
    severity_degree: SeverityDegree = "unknown"
    electrical_exposure: ElectricalExposure = "unknown"
    fluid_condition: FluidCondition = "unknown"
    recommended_response_window: Optional[ResponseWindow] = None
    reasoning: Optional[str] = None

    @field_validator("supporting_evidence", "reasoning", mode="before")
    @classmethod
    def _normalize_supporting_evidence(cls, value: Optional[str]) -> Optional[str]:
        if value is None:
            return None
        if isinstance(value, str):
            stripped = value.strip()
            return stripped or None
        return value

    @model_validator(mode="after")
    def validate_emergency_type(self) -> "EmergencyAssessment":
        """Require a non-empty emergency_type whenever is_emergency is True."""
        if self.emergency_type == "":
            self.emergency_type = None
        if self.is_emergency and not self.emergency_type:
            raise ValueError("emergency_type is required when is_emergency is True.")
        return self
