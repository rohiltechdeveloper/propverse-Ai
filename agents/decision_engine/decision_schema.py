"""Pydantic schemas and controlled exceptions for PROPVERSE AI Decision Engine."""

from __future__ import annotations

import re
from typing import Any, Literal, Optional

from pydantic import BaseModel, ConfigDict, Field, field_validator

from schemas.document_completeness_schema import DocumentCompletenessOutput, VerificationScenario
from schemas.document_cross_verification_schema import DocumentCrossVerificationOutput
from schemas.document_schema import DocumentClassificationOutput
from schemas.ocr_schema import OCRDocumentOutput
from schemas.risk_assessment_schema import RiskAssessmentOutput

DEFAULT_DECISION_CONFIG_VERSION = "2026.1.0-decision-template"

_SAFE_ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_\-:.]{0,127}$")
_CONTROL_CHAR_RE = re.compile(r"[\x00-\x1f\x7f]")

DecisionAction = Literal[
    "CONTINUE_VERIFICATION",
    "RETRY_OCR",
    "REQUEST_MISSING_DOCUMENT",
    "REQUEST_CLEARER_DOCUMENT",
    "REQUEST_MANUAL_VERIFICATION",
    "FLAG_CROSS_VERIFICATION_MISMATCH",
    "ESCALATE_CRITICAL_RISK",
    "WAIT_FOR_HUMAN_REVIEW",
    "GENERATE_FINAL_REPORT",
    "STOP_WITH_ERROR",
]


class DecisionEngineError(Exception):
    """Base controlled exception for Decision Engine failures."""


class DecisionInputError(DecisionEngineError):
    """Raised when DecisionEngineInput is invalid or contains raw bytes."""


class DecisionConfigurationError(DecisionEngineError):
    """Raised when DecisionPolicyConfig has invalid bounds or rules."""


class DecisionPolicyConfig(BaseModel):
    """Configurable deterministic policy thresholds for action selection."""

    model_config = ConfigDict(str_strip_whitespace=True, extra="forbid")

    max_ocr_retries: int = Field(default=1, ge=0, le=5)
    min_ocr_confidence_threshold: float = Field(default=0.65, ge=0.0, le=1.0)
    min_classification_confidence_threshold: float = Field(default=0.70, ge=0.0, le=1.0)
    require_review_on_any_mismatch: bool = True
    escalate_on_critical_risk: bool = True
    allow_optional_llm_explanation: bool = False
    configuration_version: str = Field(
        default=DEFAULT_DECISION_CONFIG_VERSION, min_length=1, max_length=64
    )


class DecisionEngineInput(BaseModel):
    """Validated input consuming Agents 1–5 outputs plus workflow retry/error state."""

    model_config = ConfigDict(str_strip_whitespace=True, extra="forbid")

    verification_id: str = Field(..., min_length=1, max_length=128)
    verification_scenario: VerificationScenario = "general_property_review"
    classification_results: list[DocumentClassificationOutput] = Field(default_factory=list)
    ocr_results: list[OCRDocumentOutput] = Field(default_factory=list)
    completeness_result: Optional[DocumentCompletenessOutput] = None
    cross_verification_result: Optional[DocumentCrossVerificationOutput] = None
    risk_assessment_result: Optional[RiskAssessmentOutput] = None
    ocr_retry_count: int = Field(default=0, ge=0, le=10)
    transient_ocr_error_doc_ids: list[str] = Field(default_factory=list)
    non_recoverable_ocr_doc_ids: list[str] = Field(default_factory=list)
    fatal_error_messages: list[str] = Field(default_factory=list)
    policy_config: DecisionPolicyConfig = Field(default_factory=DecisionPolicyConfig)
    enable_llm_explanation: bool = False

    @field_validator("verification_id")
    @classmethod
    def _validate_vid(cls, val: str) -> str:
        if _CONTROL_CHAR_RE.search(val) or not _SAFE_ID_RE.match(val):
            raise DecisionInputError("Invalid verification_id formatting.")
        return val


class DecisionLLMExplanationOutput(BaseModel):
    """Strict non-authoritative Pydantic model if optional LLM narrative is requested."""

    model_config = ConfigDict(str_strip_whitespace=True)

    narrative_explanation: str = Field(..., min_length=1, max_length=800)


class DecisionOutput(BaseModel):
    """Deterministic action decision record produced by Decision Engine."""

    model_config = ConfigDict(str_strip_whitespace=True)

    decision_id: str
    verification_id: str
    selected_action: DecisionAction
    reason_code: str = Field(..., min_length=1, max_length=64)
    safe_explanation: str = Field(..., min_length=1, max_length=600)
    supporting_finding_ids: list[str] = Field(default_factory=list)
    supporting_document_ids: list[str] = Field(default_factory=list)
    recommended_tools: list[str] = Field(default_factory=list)
    requires_human_review: bool = False
    escalation_required: bool = False
    llm_assisted_explanation: Optional[str] = None
    configuration_version: str = DEFAULT_DECISION_CONFIG_VERSION
    authenticity_verified: Literal[False] = False
    legal_ownership_verified: Literal[False] = False
    fraud_declared: Literal[False] = False
