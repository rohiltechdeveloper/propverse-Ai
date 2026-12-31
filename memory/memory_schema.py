"""Schemas, access context, and controlled exceptions for PROPVERSE AI Property Memory."""

from __future__ import annotations

import re
from typing import Literal, Optional

from pydantic import BaseModel, ConfigDict, Field, field_validator

_SAFE_ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_\-:.]{0,127}$")
_CONTROL_CHAR_RE = re.compile(r"[\x00-\x1f\x7f]")


class PropertyMemoryError(Exception):
    """Base controlled exception for Property Memory errors."""


class PropertyIsolationViolationError(PropertyMemoryError):
    """Raised when an actor or job attempts cross-property memory access."""


class PropertyMemoryAccessError(PropertyMemoryError):
    """Raised when memory access lacks authorization or valid property reference."""


class PropertyMemoryStorageError(PropertyMemoryError):
    """Raised when saving or querying property history fails cleanly."""


class MemoryAccessContext(BaseModel):
    """Strict isolation and authorization context required on all memory operations."""

    model_config = ConfigDict(str_strip_whitespace=True, extra="forbid")

    actor_id: str = Field(..., min_length=1, max_length=128)
    actor_role: str = Field(default="ai_orchestrator", min_length=1, max_length=64)
    allowed_property_reference: Optional[str] = Field(default=None, max_length=128)

    @field_validator("actor_id")
    @classmethod
    def _check_actor(cls, val: str) -> str:
        if _CONTROL_CHAR_RE.search(val):
            raise PropertyMemoryAccessError("Unsafe control characters in actor_id.")
        return val


class ReviewerMemoryDecision(BaseModel):
    """Preserved human reviewer decision distinct from AI outputs."""

    model_config = ConfigDict(str_strip_whitespace=True)

    review_id: str
    action: str
    reviewer_id: Optional[str] = None
    notes: str = ""
    decided_at: str
    provenance: Literal["human_reviewer"] = "human_reviewer"


class PropertyMemoryRecord(BaseModel):
    """Single historical verification snapshot stored per isolated property_reference."""

    model_config = ConfigDict(str_strip_whitespace=True)

    property_reference: str = Field(..., min_length=1, max_length=128)
    verification_id: str = Field(..., min_length=1, max_length=128)
    job_id: str = Field(..., min_length=1, max_length=128)
    scenario: str
    evaluation_date: str
    recorded_at: str
    document_ids: list[str] = Field(default_factory=list)
    document_types: list[str] = Field(default_factory=list)
    finding_summaries: list[str] = Field(default_factory=list)
    overall_risk_level: Optional[str] = None
    overall_risk_score: Optional[float] = Field(default=None, ge=0.0, le=100.0)
    selected_decision_action: Optional[str] = None
    reviewer_decisions: list[ReviewerMemoryDecision] = Field(default_factory=list)
    source_provenance: Literal["ai_workflow"] = "ai_workflow"
    ai_findings_human_verified: Literal[False] = False

    @field_validator("property_reference", "verification_id", "job_id")
    @classmethod
    def _validate_ids(cls, val: str) -> str:
        if _CONTROL_CHAR_RE.search(val) or not _SAFE_ID_RE.match(val):
            raise PropertyMemoryAccessError("Invalid identifier formatting in PropertyMemoryRecord.")
        return val


class PropertyHistoricalContext(BaseModel):
    """Retrieved property history bundle preserving isolation, provenance, and freshness."""

    model_config = ConfigDict(str_strip_whitespace=True)

    property_reference: str
    record_count: int = Field(..., ge=0)
    previous_verification_ids: list[str] = Field(default_factory=list)
    previous_document_references: list[str] = Field(default_factory=list)
    previous_finding_summaries: list[str] = Field(default_factory=list)
    previous_risk_levels: list[str] = Field(default_factory=list)
    reviewer_decisions: list[ReviewerMemoryDecision] = Field(default_factory=list)
    records: list[PropertyMemoryRecord] = Field(default_factory=list)
    latest_recorded_at: Optional[str] = None
    has_stale_history: bool = False
    stale_threshold_days: int = 180
    historical_ai_findings_unverified: Literal[True] = True
    old_documents_require_fresh_validation: Literal[True] = True
    storage_backend: str = "in_memory_dev_adapter"
