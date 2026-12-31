"""Pydantic schemas and controlled exceptions for PROPVERSE AI Agent 5: Risk Assessment."""

from __future__ import annotations

from datetime import date
import math
import re
from typing import Any, Literal, Optional

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from schemas.document_completeness_schema import (
    DocumentCompletenessOutput,
    MAX_PROPERTY_CONTEXT_KEYS,
    MAX_SUBMITTED_DOCUMENTS,
    PropertyVerificationContext,
    VerificationScenario,
)
from schemas.document_cross_verification_schema import (
    DocumentCrossVerificationOutput,
    _assert_finite,
    _validate_flat_scalar_dict,
)
from schemas.document_schema import DocumentClassificationOutput, DocumentType
from schemas.ocr_schema import OCRDocumentOutput

DEFAULT_RISK_CONFIGURATION_VERSION = "2026.1.0-risk-template"

MAX_RISK_RULES = 80
MAX_RISK_FINDINGS = 200
MAX_EVIDENCE_REFS_PER_FINDING = 50
MAX_REVIEW_ITEMS = 150

_SAFE_ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_\-:.]{0,127}$")
_SAFE_RULE_ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_\-:.]{0,63}$")
_CONTROL_CHAR_RE = re.compile(r"[\x00-\x1f\x7f]")

RiskSourceTrustDesignation = Literal[
    "ai_engine_trusted",
    "pipeline_generated",
    "human_verified",
    "client_untrusted",
    "external_unverified",
]

RiskCategory = Literal[
    "identity",
    "document",
    "property",
    "ownership",
    "financial",
    "transaction",
    "compliance_requirement",
    "data_quality",
]

RiskSeverity = Literal[
    "informational",
    "low",
    "medium",
    "high",
    "critical",
]

OverallRiskLevel = Literal[
    "informational",
    "low",
    "medium",
    "high",
    "critical",
    "undetermined",
]

RiskAssessmentStatus = Literal[
    "assessed",
    "assessed_with_warnings",
    "requires_review",
    "insufficient_evidence",
    "failed",
]

RiskFindingStatus = Literal[
    "detected",
    "needs_review",
    "confirmed_by_reviewer",
    "dismissed_by_reviewer",
    "unresolved",
]

HumanReviewPriority = Literal[
    "none",
    "recommended",
    "required",
    "immediate_escalation",
]

HumanReviewWorkflowStatus = Literal[
    "pending",
    "in_review",
    "approved_by_reviewer",
    "rejected_by_reviewer",
    "needs_more_information",
    "resolved",
]

ScoreAggregationMethod = Literal[
    "weighted_max_blend",
    "capped_weighted_sum",
]

_VALID_RISK_CATEGORIES: frozenset[str] = frozenset(
    {
        "identity",
        "document",
        "property",
        "ownership",
        "financial",
        "transaction",
        "compliance_requirement",
        "data_quality",
    }
)

DEFAULT_CATEGORY_WEIGHTS: dict[RiskCategory, float] = {
    "identity": 1.2,
    "document": 1.0,
    "property": 1.2,
    "ownership": 1.2,
    "financial": 1.1,
    "transaction": 1.0,
    "compliance_requirement": 1.1,
    "data_quality": 0.55,
}

DEFAULT_SEVERITY_MULTIPLIERS: dict[RiskSeverity, float] = {
    "informational": 0.0,
    "low": 15.0,
    "medium": 38.0,
    "high": 68.0,
    "critical": 95.0,
}


# ---------------------------------------------------------------------------
# Controlled Exception Hierarchy (11 Named Exceptions)
# ---------------------------------------------------------------------------

class RiskAssessmentError(Exception):
    """Base controlled exception for all Agent 5 Risk Assessment failures."""


class RiskAssessmentInputError(RiskAssessmentError):
    """Raised for invalid inputs, raw bytes, traversal filenames, or invalid dates/IDs."""


class RiskConfigurationError(RiskAssessmentError):
    """Raised when risk rules, weights, thresholds, or multipliers are malformed."""


class UnsupportedRiskCategoryError(RiskAssessmentError):
    """Raised when an unsupported risk category is configured or referenced."""


class InvalidRiskEvidenceError(RiskAssessmentError):
    """Raised when submitted evidence references or provenance fields are malformed."""


class RiskAssessmentResourceLimitError(RiskAssessmentError):
    """Raised when document counts, rule counts, finding counts, or payload sizes exceed bounds."""


class RiskAssessmentTimeoutError(RiskAssessmentError):
    """Raised when risk evaluation or optional Groq narrative exceeds configured timeout."""


class RiskAssessmentLLMError(RiskAssessmentError):
    """Raised when optional Groq LLM assistance fails or returns invalid structured output."""


class RiskAssessmentOutputValidationError(RiskAssessmentError):
    """Raised if assembled RiskAssessmentOutput fails invariant or schema checks."""


class RiskAssessmentInsufficientEvidenceError(RiskAssessmentError):
    """Raised only when strict mode rejects insufficient evidence packages."""


class RiskRuleExecutionError(RiskAssessmentError):
    """Raised when a configured deterministic risk rule fails during execution."""


# ---------------------------------------------------------------------------
# Configuration & Input Schemas
# ---------------------------------------------------------------------------

def _assert_risk_finite(val: Any, label: str) -> float:
    from schemas.document_cross_verification_schema import InvalidComparisonValueError

    try:
        return _assert_finite(val, label)
    except InvalidComparisonValueError as exc:
        raise RiskConfigurationError(str(exc)) from exc


def _validate_risk_triggers(val: Any) -> dict[str, str | int | float | bool | None]:
    from schemas.document_cross_verification_schema import (
        CrossVerificationInputError,
        CrossVerificationResourceLimitError,
        InvalidComparisonValueError,
    )

    try:
        return _validate_flat_scalar_dict(val, label="trigger_conditions")
    except CrossVerificationResourceLimitError as exc:
        raise RiskAssessmentResourceLimitError(str(exc)) from exc
    except (CrossVerificationInputError, InvalidComparisonValueError) as exc:
        raise RiskAssessmentInputError(str(exc)) from exc


class RiskRule(BaseModel):
    """Configurable deterministic risk evaluation rule."""

    model_config = ConfigDict(str_strip_whitespace=True, extra="forbid")

    rule_id: str = Field(..., min_length=1, max_length=64)
    rule_name: str = Field(..., min_length=1, max_length=160)
    category: str
    description: str = Field(default="", max_length=600)
    applicable_scenarios: list[VerificationScenario] = Field(default_factory=list, max_length=20)
    trigger_conditions: dict[str, str | int | float | bool | None] = Field(default_factory=dict)
    severity: RiskSeverity = "medium"
    weight: float = Field(default=1.0)
    confidence_requirement: float = Field(default=0.0)
    source_requirements: list[str] = Field(default_factory=list, max_length=20)
    enabled: bool = True
    configuration_version: str = Field(
        default=DEFAULT_RISK_CONFIGURATION_VERSION, min_length=1, max_length=64
    )
    human_review_required: bool = True
    recommended_action: str = Field(..., min_length=1, max_length=400)
    rule_priority: int = Field(default=100, ge=1, le=1000)

    @field_validator("rule_id")
    @classmethod
    def _validate_rule_id(cls, val: str) -> str:
        if _CONTROL_CHAR_RE.search(val) or not _SAFE_RULE_ID_RE.match(val):
            raise RiskConfigurationError("Invalid RiskRule rule_id formatting.")
        return val

    @field_validator("category")
    @classmethod
    def _validate_category(cls, val: str) -> str:
        if val not in _VALID_RISK_CATEGORIES:
            raise UnsupportedRiskCategoryError(f"Unsupported risk category '{val}'.")
        return val

    @field_validator("weight", mode="before")
    @classmethod
    def _validate_weight(cls, val: Any) -> float:
        fval = _assert_risk_finite(val, "rule.weight")
        if fval <= 0.0 or fval > 10.0:
            raise RiskConfigurationError("RiskRule weight must be > 0.0 and <= 10.0.")
        return fval

    @field_validator("confidence_requirement", mode="before")
    @classmethod
    def _validate_conf_req(cls, val: Any) -> float:
        fval = _assert_risk_finite(val, "rule.confidence_requirement")
        if fval < 0.0 or fval > 1.0:
            raise RiskConfigurationError("RiskRule confidence_requirement must be in [0.0, 1.0].")
        return fval

    @field_validator("trigger_conditions", mode="before")
    @classmethod
    def _validate_triggers(cls, val: Any) -> dict[str, str | int | float | bool | None]:
        return _validate_risk_triggers(val)


class RiskAssessmentConfiguration(BaseModel):
    """Configurable category weights, severity multipliers, thresholds, and rules."""

    model_config = ConfigDict(str_strip_whitespace=True, extra="forbid")

    rules: Optional[list[RiskRule]] = None
    category_weights: dict[str, float] = Field(
        default_factory=lambda: dict(DEFAULT_CATEGORY_WEIGHTS)
    )
    severity_multipliers: dict[RiskSeverity, float] = Field(
        default_factory=lambda: dict(DEFAULT_SEVERITY_MULTIPLIERS)
    )
    score_aggregation_method: ScoreAggregationMethod = "weighted_max_blend"
    min_ocr_confidence: float = Field(default=0.65)
    min_classification_confidence: float = Field(default=0.70)
    min_evidence_coverage_for_assessment: float = Field(default=0.25)
    low_max_score: float = Field(default=25.0)
    medium_max_score: float = Field(default=50.0)
    high_max_score: float = Field(default=75.0)
    allow_critical_escalation: bool = True

    @field_validator("rules")
    @classmethod
    def _validate_rules_list(cls, val: Optional[list[RiskRule]]) -> Optional[list[RiskRule]]:
        if val is None:
            return None
        if len(val) > MAX_RISK_RULES:
            raise RiskAssessmentResourceLimitError(
                f"Risk rules count ({len(val)}) exceeds ceiling of {MAX_RISK_RULES}."
            )
        seen: set[str] = set()
        for r in val:
            if r.rule_id in seen:
                raise RiskConfigurationError(f"Duplicate rule_id '{r.rule_id}' in RiskAssessmentConfiguration.")
            seen.add(r.rule_id)
        return val

    @field_validator("category_weights", mode="before")
    @classmethod
    def _validate_cat_weights(cls, val: Any) -> dict[str, float]:
        if not isinstance(val, dict) or not val:
            raise RiskConfigurationError("category_weights must be a non-empty dictionary.")
        cleaned: dict[str, float] = {}
        for k, v in val.items():
            if k not in _VALID_RISK_CATEGORIES:
                raise UnsupportedRiskCategoryError(f"Unsupported risk category '{k}' in category_weights.")
            fval = _assert_risk_finite(v, f"category_weights[{k}]")
            if fval <= 0.0 or fval > 10.0:
                raise RiskConfigurationError(f"Category weight for '{k}' must be in (0.0, 10.0].")
            cleaned[k] = fval
        for req_cat, default_w in DEFAULT_CATEGORY_WEIGHTS.items():
            cleaned.setdefault(req_cat, default_w)
        return cleaned

    @field_validator("severity_multipliers", mode="before")
    @classmethod
    def _validate_sev_mults(cls, val: Any) -> dict[str, float]:
        if not isinstance(val, dict) or not val:
            raise RiskConfigurationError("severity_multipliers must be a non-empty dictionary.")
        cleaned: dict[str, float] = {}
        for k, v in val.items():
            if k not in DEFAULT_SEVERITY_MULTIPLIERS:
                raise RiskConfigurationError(f"Invalid severity '{k}' in severity_multipliers.")
            fval = _assert_risk_finite(v, f"severity_multipliers[{k}]")
            if fval < 0.0 or fval > 100.0:
                raise RiskConfigurationError(f"Severity multiplier '{k}' must be in [0.0, 100.0].")
            cleaned[k] = fval
        return cleaned

    @field_validator(
        "min_ocr_confidence",
        "min_classification_confidence",
        "min_evidence_coverage_for_assessment",
        mode="before",
    )
    @classmethod
    def _validate_unit_floats(cls, val: Any) -> float:
        fval = _assert_risk_finite(val, "threshold")
        if fval < 0.0 or fval > 1.0:
            raise RiskConfigurationError("Confidence and coverage thresholds must be in [0.0, 1.0].")
        return fval

    @model_validator(mode="after")
    def _validate_thresholds_order(self) -> "RiskAssessmentConfiguration":
        for name, v in (
            ("low_max_score", self.low_max_score),
            ("medium_max_score", self.medium_max_score),
            ("high_max_score", self.high_max_score),
        ):
            _assert_risk_finite(v, name)
        if not (0.0 < self.low_max_score < self.medium_max_score < self.high_max_score <= 100.0):
            raise RiskConfigurationError(
                "Risk score thresholds must strictly increase: 0 < low_max < medium_max < high_max <= 100."
            )
        return self


class SourceTrustedClassification(BaseModel):
    """Optional wrapper allowing per-classification provenance trust designation."""

    model_config = ConfigDict(str_strip_whitespace=True, extra="forbid")

    classification: DocumentClassificationOutput
    source_trust: RiskSourceTrustDesignation = "ai_engine_trusted"
    original_filename: Optional[str] = Field(default=None, max_length=255)

    @model_validator(mode="before")
    @classmethod
    def _reject_bytes(cls, data: Any) -> Any:
        if isinstance(data, dict) and ("file_bytes" in data or "raw_bytes" in data):
            raise RiskAssessmentInputError("Raw uploaded bytes are not permitted in RiskAssessmentInput.")
        return data

    @field_validator("original_filename")
    @classmethod
    def _validate_fn(cls, val: Optional[str]) -> Optional[str]:
        if val is None:
            return None
        from pathlib import Path

        if _CONTROL_CHAR_RE.search(val) or "/" in val or "\\" in val or ".." in val or Path(val).name != val:
            raise RiskAssessmentInputError("Unsafe filename detected: traversal/control characters rejected.")
        return val


class SourceTrustedOCR(BaseModel):
    """Optional wrapper allowing per-OCR output provenance trust designation."""

    model_config = ConfigDict(str_strip_whitespace=True, extra="forbid")

    ocr_result: OCRDocumentOutput
    source_trust: RiskSourceTrustDesignation = "pipeline_generated"

    @model_validator(mode="before")
    @classmethod
    def _reject_bytes(cls, data: Any) -> Any:
        if isinstance(data, dict) and ("file_bytes" in data or "raw_bytes" in data):
            raise RiskAssessmentInputError("Raw uploaded bytes are not permitted in RiskAssessmentInput.")
        return data


class RiskAssessmentInput(BaseModel):
    """Top-level input contract consuming Agents 1–4 structured outputs cleanly."""

    model_config = ConfigDict(str_strip_whitespace=True, extra="forbid")

    verification_id: str = Field(..., min_length=1, max_length=128)
    verification_scenario: VerificationScenario = "general_property_review"
    classification_results: list[DocumentClassificationOutput | SourceTrustedClassification] = Field(
        default_factory=list
    )
    ocr_results: list[OCRDocumentOutput | SourceTrustedOCR] = Field(default_factory=list)
    completeness_result: Optional[DocumentCompletenessOutput] = None
    cross_verification_result: Optional[DocumentCrossVerificationOutput] = None
    source_trust_defaults: dict[str, RiskSourceTrustDesignation] = Field(default_factory=dict)
    property_context: PropertyVerificationContext = Field(default_factory=PropertyVerificationContext)
    evaluation_date: date
    risk_configuration: RiskAssessmentConfiguration = Field(default_factory=RiskAssessmentConfiguration)
    enable_llm_assistance: bool = False
    raise_on_llm_error: bool = False
    require_human_review: bool = False
    fail_on_insufficient_evidence: bool = False
    configuration_version: str = Field(
        default=DEFAULT_RISK_CONFIGURATION_VERSION, min_length=1, max_length=64
    )
    assessment_timeout_seconds: float = Field(default=30.0, gt=0.1, le=120.0)
    llm_timeout_seconds: float = Field(default=20.0, gt=0.1, le=120.0)

    @model_validator(mode="before")
    @classmethod
    def _reject_raw_bytes_or_nested_abuse(cls, data: Any) -> Any:
        if isinstance(data, dict):
            if "file_bytes" in data or "raw_bytes" in data:
                raise RiskAssessmentInputError("Raw uploaded document bytes are rejected by RiskAssessmentInput.")
            for k, v in data.items():
                if isinstance(v, (bytes, bytearray)):
                    raise RiskAssessmentInputError(f"Binary bytes rejected in field '{k}'.")
        return data

    @field_validator("verification_id")
    @classmethod
    def _validate_vid(cls, val: str) -> str:
        if _CONTROL_CHAR_RE.search(val) or not _SAFE_ID_RE.match(val):
            raise RiskAssessmentInputError("Invalid verification_id formatting.")
        return val

    @field_validator("classification_results", "ocr_results")
    @classmethod
    def _validate_result_counts(cls, val: list[Any]) -> list[Any]:
        if len(val) > MAX_SUBMITTED_DOCUMENTS:
            raise RiskAssessmentResourceLimitError(
                f"Submitted result list ({len(val)}) exceeds maximum limit of {MAX_SUBMITTED_DOCUMENTS}."
            )
        return val


# ---------------------------------------------------------------------------
# Output Schemas
# ---------------------------------------------------------------------------

class RiskEvidenceReference(BaseModel):
    """Traceable non-PII pointer back to originating agent output/finding."""

    model_config = ConfigDict(str_strip_whitespace=True)

    evidence_id: str
    source_document_id: Optional[str] = None
    source_document_type: Optional[DocumentType] = None
    source_agent: Literal[
        "classification_agent",
        "ocr_agent",
        "completeness_agent",
        "cross_verification_agent",
        "risk_assessment_agent",
    ]
    source_finding_id: Optional[str] = None
    source_field_name: Optional[str] = None
    evidence_status: str
    source_confidence: Optional[float] = Field(default=None, ge=0.0, le=1.0)
    safe_summary: str
    page_number: Optional[int] = Field(default=None, ge=1)


class RiskFinding(BaseModel):
    """Individual deterministic risk finding with traceable evidence and neutral wording."""

    model_config = ConfigDict(str_strip_whitespace=True)

    finding_id: str
    rule_id: str
    category: RiskCategory
    severity: RiskSeverity
    title: str
    description: str
    evidence_references: list[RiskEvidenceReference] = Field(default_factory=list)
    affected_document_ids: list[str] = Field(default_factory=list)
    evidence_confidence: float = Field(..., ge=0.0, le=1.0)
    risk_contribution: float = Field(..., ge=0.0, le=100.0)
    human_review_required: bool = True
    recommended_action: str
    finding_status: RiskFindingStatus = "detected"
    explanation: str


class RiskCategoryAssessment(BaseModel):
    """Aggregated deterministic risk profile for a single risk category."""

    model_config = ConfigDict(str_strip_whitespace=True)

    category: RiskCategory
    category_score: float = Field(..., ge=0.0, le=100.0)
    highest_severity: RiskSeverity
    finding_count: int = Field(..., ge=0)
    finding_ids: list[str] = Field(default_factory=list)
    human_review_required: bool = False


class RiskScoreBreakdown(BaseModel):
    """Mathematical transparency record for overall_risk_score."""

    model_config = ConfigDict(str_strip_whitespace=True)

    overall_score: float = Field(..., ge=0.0, le=100.0)
    aggregation_method: ScoreAggregationMethod
    formula_description: str
    category_scores: dict[RiskCategory, float] = Field(default_factory=dict)
    deduplicated_finding_count: int = Field(..., ge=0)
    suppressed_duplicate_count: int = Field(..., ge=0)
    critical_escalation_triggered: bool = False


class RiskRecommendation(BaseModel):
    """Neutral actionable recommendation derived deterministically from findings."""

    model_config = ConfigDict(str_strip_whitespace=True)

    recommendation_id: str
    related_finding_ids: list[str] = Field(default_factory=list)
    priority: HumanReviewPriority
    category: RiskCategory
    action: str
    rationale: str


class HumanReviewItem(BaseModel):
    """Human review queue item created by deterministic escalation rules."""

    model_config = ConfigDict(str_strip_whitespace=True)

    review_id: str
    finding_id: str
    reason: str
    priority: HumanReviewPriority
    requested_action: str
    affected_documents: list[str] = Field(default_factory=list)
    evidence_references: list[RiskEvidenceReference] = Field(default_factory=list)
    review_status: HumanReviewWorkflowStatus = "pending"


class RiskAssessmentWarning(BaseModel):
    """Structured warning without raw PII."""

    model_config = ConfigDict(str_strip_whitespace=True)

    code: str = Field(..., min_length=1, max_length=64)
    message: str = Field(..., min_length=1, max_length=400)
    related_document_id: Optional[str] = None
    related_rule_id: Optional[str] = None


class RiskAssessmentErrorDetail(BaseModel):
    """Structured processing/LLM fallback record without secrets or raw PII."""

    model_config = ConfigDict(str_strip_whitespace=True)

    code: str = Field(..., min_length=1, max_length=64)
    message: str = Field(..., min_length=1, max_length=400)
    related_document_id: Optional[str] = None
    related_rule_id: Optional[str] = None


class RiskLLMAssistanceOutput(BaseModel):
    """Strict Pydantic contract for optional Groq narrative explanation."""

    model_config = ConfigDict(str_strip_whitespace=True)

    executive_summary: str = Field(..., min_length=1, max_length=1200)
    category_highlights: list[str] = Field(default_factory=list, max_length=16)
    action_explanations: list[str] = Field(default_factory=list, max_length=25)


class RiskAssessmentSummary(BaseModel):
    """Human-readable assessment summary strictly separated from numeric scoring."""

    model_config = ConfigDict(str_strip_whitespace=True)

    executive_summary: str = Field(..., min_length=1)
    category_highlights: list[str] = Field(default_factory=list)
    action_explanations: list[str] = Field(default_factory=list)
    llm_assisted: bool = False


class RiskAssessmentOutput(BaseModel):
    """Final machine-readable risk intelligence output contract."""

    model_config = ConfigDict(str_strip_whitespace=True)

    verification_id: str = Field(..., min_length=1)
    scenario: VerificationScenario
    overall_status: RiskAssessmentStatus
    overall_risk_level: OverallRiskLevel
    overall_risk_score: float = Field(..., ge=0.0, le=100.0)
    evidence_coverage: float = Field(..., ge=0.0, le=1.0)
    assessment_confidence: float = Field(..., ge=0.0, le=1.0)
    category_assessments: list[RiskCategoryAssessment] = Field(default_factory=list)
    risk_findings: list[RiskFinding] = Field(default_factory=list)
    risk_score_breakdown: RiskScoreBreakdown
    severity_summary: dict[RiskSeverity, int] = Field(default_factory=dict)
    recommendations: list[RiskRecommendation] = Field(default_factory=list)
    human_review_items: list[HumanReviewItem] = Field(default_factory=list)
    human_review_required: bool = False
    immediate_escalation_required: bool = False
    warnings: list[RiskAssessmentWarning] = Field(default_factory=list)
    errors: list[RiskAssessmentErrorDetail] = Field(default_factory=list)
    configuration_version: str
    evaluation_date: str
    evaluation_timestamp: str
    assessment_summary: RiskAssessmentSummary
    authenticity_verified: Literal[False] = False
    legal_ownership_verified: Literal[False] = False
    government_verified: Literal[False] = False
    fraud_declared: Literal[False] = False
