"""Pydantic schemas for technician recommendations."""

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator

AvailabilityStatus = Literal["available", "on_call", "busy", "unavailable"]


class TechnicianRecommendation(BaseModel):
    """Structured recommendation for a candidate maintenance technician."""

    model_config = ConfigDict(str_strip_whitespace=True)

    technician_id: str = Field(
        ...,
        min_length=1,
        description="Unique technician identifier.",
    )
    name: str = Field(
        ...,
        min_length=1,
        description="Technician full name.",
    )
    skills: list[str] = Field(
        ...,
        min_length=1,
        description="List of verified skills held by the technician.",
    )
    availability: AvailabilityStatus = Field(
        ...,
        description="Current dispatch availability status.",
    )
    estimated_arrival_minutes: int = Field(
        ...,
        ge=0,
        description="Estimated arrival time in minutes.",
    )
    rating: float = Field(
        ...,
        ge=0.0,
        le=5.0,
        description="Technician average rating between 0.0 and 5.0.",
    )
    recommendation_reason: str = Field(
        ...,
        min_length=1,
        description="Justification for recommending this technician.",
    )

    @field_validator("skills")
    @classmethod
    def validate_non_empty_skills(cls, values: list[str]) -> list[str]:
        """Ensure each skill entry is stripped and non-empty."""
        cleaned = [skill.strip() for skill in values if skill.strip()]
        if len(cleaned) != len(values):
            raise ValueError("skills entries must be non-empty strings.")
        return cleaned
