"""Typed workflow state schema for LangGraph orchestration."""

import operator
from typing import Annotated, Any, NotRequired, Optional, TypedDict

from schemas.complaint_schema import ComplaintAnalysis
from schemas.emergency_schema import EmergencyAssessment
from schemas.technician_schema import TechnicianRecommendation


class PropertyMemoryError(Exception):
    """Base exception for errors in property maintenance memory / history handling."""


class PropertyMemoryDataError(PropertyMemoryError, ValueError):
    """Raised when required source history data is missing, invalid, or inconsistent."""


class PropertyIsolationError(PropertyMemoryError, ValueError):
    """Raised when a record or query violates per-property isolation boundaries."""


class WorkflowState(TypedDict):
    """Shared state passed across LangGraph workflow nodes."""

    complaint_id: str
    property_id: str
    complaint_text: str
    complaint_analysis: NotRequired[Optional[ComplaintAnalysis]]
    emergency_assessment: NotRequired[Optional[EmergencyAssessment]]
    property_memory: NotRequired[Optional[dict[str, Any]]]
    technician_recommendations: NotRequired[list[TechnicianRecommendation]]
    emergency_escalation_required: NotRequired[bool]
    final_result: NotRequired[Optional[dict[str, Any]]]
    errors: NotRequired[Annotated[list[str], operator.add]]
