"""Pydantic v2 schemas and constants for Broker Phase 4: Property Trust Intelligence."""

from __future__ import annotations

from datetime import datetime, timezone
import re
from typing import Any, Literal, Optional, Union

from pydantic import BaseModel, ConfigDict, Field, field_validator

PROPERTY_TRUST_DISCLAIMER: Literal["AI screening only — not guaranteed legal title verification."] = (
    "AI screening only — not guaranteed legal title verification."
)

TrustRiskSeverity = Literal["CRITICAL", "HIGH", "MEDIUM", "LOW", "INFORMATIONAL"]
MarketingReadinessStatus = Literal[
    "READY_FOR_REVIEW",
    "NOT_READY",
    "PENDING_VERIFICATION",
    "REQUIRES_HUMAN_REVIEW",
    "VERIFICATION_UNAVAILABLE",
]

_CONTROL_CHAR_RE = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]")


def _sanitize_str(value: Any, *, max_len: int = 400) -> Optional[str]:
    if value is None:
        return None
    if isinstance(value, (bytes, bytearray)):
        raise ValueError("Binary bytes are not allowed in PropertyTrustInput.")
    cleaned = _CONTROL_CHAR_RE.sub(" ", str(value)).strip()
    return cleaned[:max_len] if cleaned else None


def _reject_binary_nested(obj: Any) -> Any:
    if isinstance(obj, (bytes, bytearray)):
        raise ValueError("Binary bytes are not allowed inside verification metadata.")
    if isinstance(obj, dict):
        return {str(k): _reject_binary_nested(v) for k, v in obj.items()}
    if isinstance(obj, list):
        return [_reject_binary_nested(v) for v in obj]
    if isinstance(obj, str):
        return _CONTROL_CHAR_RE.sub(" ", obj).strip()
    return obj


def _parse_iso_timestamp(value: Union[datetime, str, None]) -> Optional[str]:
    if value is None:
        return None
    if isinstance(value, datetime):
        dt = value if value.tzinfo else value.replace(tzinfo=timezone.utc)
        return dt.isoformat()
    cleaned = _sanitize_str(value, max_len=80)
    if not cleaned:
        return None
    normalized = cleaned.replace("Z", "+00:00")
    try:
        dt = datetime.fromisoformat(normalized)
    except ValueError as exc:
        raise ValueError(f"Invalid verification_timestamp format: '{cleaned}'.") from exc
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.isoformat()


class PropertyTrustInput(BaseModel):
    """Validated read-only verification record input supplied by authorized FastAPI backend."""

    model_config = ConfigDict(str_strip_whitespace=True, extra="forbid")

    property_id: int = Field(..., ge=1)
    verification_run_id: Optional[Union[str, int]] = None
    verification_status: Optional[str] = Field(default=None, max_length=80)
    verification_timestamp: Optional[Union[datetime, str]] = None

    document_verification_results: list[dict[str, Any]] = Field(default_factory=list, max_length=150)
    pending_documents: list[Union[str, dict[str, Any]]] = Field(default_factory=list, max_length=150)
    failed_verifications: list[Union[str, dict[str, Any]]] = Field(default_factory=list, max_length=150)
    identified_issues: list[Union[str, dict[str, Any]]] = Field(default_factory=list, max_length=250)
    existing_risk_indicators: Union[dict[str, Any], list[Any]] = Field(default_factory=dict)

    human_review_required: Optional[bool] = None
    is_latest: Optional[bool] = None
    superseded_by_run_id: Optional[Union[str, int]] = None

    @field_validator("verification_run_id", "superseded_by_run_id")
    @classmethod
    def _normalize_run_id(cls, value: Optional[Union[str, int]]) -> Optional[str]:
        if value is None:
            return None
        if isinstance(value, int):
            if value < 1:
                raise ValueError("Run ID integers must be >= 1.")
            return str(value)
        cleaned = _sanitize_str(value, max_len=160)
        return cleaned

    @field_validator("verification_timestamp")
    @classmethod
    def _validate_ts(cls, value: Optional[Union[datetime, str]]) -> Optional[str]:
        return _parse_iso_timestamp(value)

    @field_validator(
        "document_verification_results",
        "pending_documents",
        "failed_verifications",
        "identified_issues",
        "existing_risk_indicators",
    )
    @classmethod
    def _guard_nested_payloads(cls, value: Any) -> Any:
        return _reject_binary_nested(value)


class TrustVerificationItem(BaseModel):
    """Traceable per-document or per-check verification status item."""

    model_config = ConfigDict(str_strip_whitespace=True, extra="forbid")

    item_id: Optional[str] = Field(default=None, max_length=160)
    document_type: Optional[str] = Field(default=None, max_length=120)
    status: str = Field(..., min_length=1, max_length=80)
    reason: Optional[str] = Field(default=None, max_length=500)
    source_reference: str = Field(..., min_length=1, max_length=160)
    requires_human_review: bool = False


class TrustIssueDetail(BaseModel):
    """Grounded verification issue preserving source risk vs AI explanation vs missing info."""

    model_config = ConfigDict(str_strip_whitespace=True, extra="forbid")

    issue_id: Optional[str] = Field(default=None, max_length=120)
    title: str = Field(..., min_length=1, max_length=240)
    severity: TrustRiskSeverity
    source_reported_risk: str = Field(..., min_length=1, max_length=500)
    explanation: str = Field(..., min_length=1, max_length=600)
    missing_information_note: Optional[str] = Field(default=None, max_length=400)
    human_review_required: bool = False
    source_reference: Optional[str] = Field(default=None, max_length=160)


class TrustRiskSummary(BaseModel):
    """Neutral summary separating source risk signals, AI explanation, and missing data."""

    model_config = ConfigDict(str_strip_whitespace=True, extra="forbid")

    source_reported_risks: list[str] = Field(default_factory=list)
    severity_counts: dict[TrustRiskSeverity, int] = Field(default_factory=dict)
    highest_severity: Optional[TrustRiskSeverity] = None
    ai_generated_explanation: str = Field(..., min_length=1, max_length=1500)
    missing_information: list[str] = Field(default_factory=list)
    human_review_required: bool = False


class PropertyTrustLLMOutput(BaseModel):
    """Optional strictly non-authoritative narrative summarisation contract from Groq LLM."""

    model_config = ConfigDict(str_strip_whitespace=True, extra="forbid")

    narrative_summary: str = Field(..., min_length=10, max_length=1400)
    readiness_explanation: Optional[str] = Field(default=None, max_length=600)
    broker_guidance_notes: list[str] = Field(default_factory=list, max_length=10)


class PropertyTrustResult(BaseModel):
    """Final validated read-only Property Trust & Marketing Readiness report for brokers."""

    model_config = ConfigDict(str_strip_whitespace=True, extra="forbid")

    property_id: int = Field(..., ge=1)
    verification_run_id: Optional[str] = None
    source_verification_status: str = Field(..., min_length=1, max_length=80)
    verification_timestamp: Optional[str] = None

    pending_verifications: list[TrustVerificationItem] = Field(default_factory=list)
    verified_items: list[TrustVerificationItem] = Field(default_factory=list)
    failed_items: list[TrustVerificationItem] = Field(default_factory=list)
    identified_issues: list[TrustIssueDetail] = Field(default_factory=list)
    risk_summary: TrustRiskSummary

    marketing_readiness: MarketingReadinessStatus
    readiness_reason: str = Field(..., min_length=3, max_length=600)
    recommended_broker_actions: list[str] = Field(default_factory=list)
    human_review_required: bool

    disclaimer: Literal["AI screening only — not guaranteed legal title verification."] = (
        PROPERTY_TRUST_DISCLAIMER
    )
    legal_title_verified: Literal[False] = False
    ownership_legally_established: Literal[False] = False

    processing_status: Literal["completed", "partial_failure", "failed"] = "completed"
    warnings: list[str] = Field(default_factory=list)
    model_metadata: dict[str, Any] = Field(default_factory=dict)
