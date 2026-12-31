"""Pydantic schemas and controlled exceptions for PROPVERSE AI Document Cross-Verification Agent."""

from __future__ import annotations

from datetime import date
import math
import re
from typing import Any, Literal, Optional

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from schemas.document_completeness_schema import (
    ClassificationTrustSource,
    DateFormatPreference,
    DocumentCompletenessOutput,
    DuplicateDocumentGroup,
    MAX_EXTRACTED_TEXT_CHARS,
    MAX_FIELDS_PER_DOCUMENT,
    MAX_IDENTIFIER_LENGTH,
    MAX_PROPERTY_CONTEXT_KEYS,
    MAX_SUBMITTED_DOCUMENTS,
    PropertyVerificationContext,
    VerificationScenario,
)
from schemas.document_schema import ClassificationStatus, DocumentClassificationOutput, DocumentType
from schemas.ocr_schema import OCRDocumentOutput, OCRExtractedField, OCRProcessingStatus

DEFAULT_CROSS_VERIFICATION_CONFIG_VERSION = "2026.1.0-cv-template"
DEFAULT_OCR_CONFIDENCE_THRESHOLD = 0.65
DEFAULT_CLASSIFICATION_CONFIDENCE_THRESHOLD = 0.70
DEFAULT_AREA_TOLERANCE_RATIO = 0.02
DEFAULT_FINANCIAL_TOLERANCE_RATIO = 0.0

MAX_CV_SUBMITTED_DOCUMENTS = MAX_SUBMITTED_DOCUMENTS
MAX_CV_EXTRACTED_TEXT_CHARS = MAX_EXTRACTED_TEXT_CHARS
MAX_CV_FIELDS_PER_DOCUMENT = MAX_FIELDS_PER_DOCUMENT
MAX_CV_FIELD_RULES = 80
MAX_CV_ALIASES = 200
MAX_CV_CURRENCIES = 20

_SAFE_ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_\-:.]{0,127}$")
_SAFE_FIELD_KEY_RE = re.compile(r"^[A-Za-z][A-Za-z0-9_]{0,63}$")
_CONTROL_CHAR_RE = re.compile(r"[\x00-\x1f\x7f]")

_DISALLOWED_DOC_TYPES: frozenset[str] = frozenset(
    {"unknown", "unreadable", "unsupported_file"}
)

ComparisonCategory = Literal[
    "identity",
    "property_identifier",
    "property_location",
    "property_area",
    "date",
    "financial",
    "ownership",
]

NormalizationStrategy = Literal[
    "identity_name",
    "arabic_english_text",
    "identity_number",
    "property_reference",
    "location_alias",
    "area_measurement",
    "date_iso",
    "financial_decimal",
    "currency_code",
    "ownership_share",
    "whitespace_case",
]

ComparisonStrategy = Literal[
    "exact",
    "normalized_exact",
    "alias_aware",
    "numeric_tolerance",
    "area_conversion",
    "role_aware_ownership",
    "date_exact",
]

UnitConversionPolicy = Literal[
    "strict_no_conversion",
    "sqft_sqm_enabled",
]

ComparisonStatus = Literal[
    "exact_match",
    "normalized_match",
    "formatting_variation",
    "mismatch",
    "missing_value",
    "uncertain",
    "not_comparable",
    "not_applicable",
    "requires_human_review",
]

MismatchSeverity = Literal[
    "informational",
    "low",
    "medium",
    "high",
    "critical",
]

OverallCrossVerificationStatus = Literal[
    "consistent",
    "consistent_with_variations",
    "inconsistent",
    "requires_review",
    "insufficient_evidence",
    "failed",
]

OwnerRole = Literal[
    "owner",
    "buyer",
    "seller",
    "borrower",
    "developer",
    "tenant",
    "other",
]


# ---------------------------------------------------------------------------
# Controlled Exception Hierarchy
# ---------------------------------------------------------------------------

class DocumentCrossVerificationError(Exception):
    """Base exception for all Document Cross-Verification Agent errors."""


class CrossVerificationInputError(DocumentCrossVerificationError, ValueError):
    """Raised for invalid inputs, raw bytes, malformed IDs, unsafe filenames, or invalid dates."""


class CrossVerificationConfigurationError(DocumentCrossVerificationError):
    """Raised when comparison rules, aliases, tolerances, or currency configs are invalid."""


class UnsupportedComparisonFieldError(DocumentCrossVerificationError):
    """Raised when a comparison rule references an unsupported field or strategy."""


class InvalidComparisonValueError(DocumentCrossVerificationError):
    """Raised when extracted numeric/area/date values contain NaN, infinity, or invalid units."""


class CrossVerificationResourceLimitError(DocumentCrossVerificationError):
    """Raised when document counts, field counts, rules, or string lengths exceed bounds."""


class CrossVerificationTimeoutError(DocumentCrossVerificationError):
    """Raised when cross-verification or optional Groq assistance exceeds timeout."""


class CrossVerificationLLMError(DocumentCrossVerificationError):
    """Raised when optional Groq LLM assistance fails or returns invalid structured output."""


class CrossVerificationOutputValidationError(DocumentCrossVerificationError):
    """Raised if final output fails Pydantic or integrity validation."""


class CrossVerificationInsufficientEvidenceError(DocumentCrossVerificationError):
    """Raised explicitly if a strict caller requires minimum comparable evidence."""


# ---------------------------------------------------------------------------
# Helper Validators
# ---------------------------------------------------------------------------

def _assert_finite(value: float, label: str) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise InvalidComparisonValueError(f"{label} must be a finite numeric value.")
    fval = float(value)
    if math.isnan(fval) or math.isinf(fval):
        raise InvalidComparisonValueError(f"{label} cannot be NaN or Infinity.")
    return fval


def _validate_flat_scalar_dict(
    raw: Any,
    *,
    label: str,
    max_keys: int = MAX_PROPERTY_CONTEXT_KEYS,
    max_str_len: int = 512,
) -> dict[str, str | int | float | bool | None]:
    if not isinstance(raw, dict):
        raise CrossVerificationInputError(f"{label} must be a dictionary.")
    if len(raw) > max_keys:
        raise CrossVerificationResourceLimitError(
            f"{label} exceeds maximum of {max_keys} keys."
        )
    cleaned: dict[str, str | int | float | bool | None] = {}
    for k, v in raw.items():
        if not isinstance(k, str) or not _SAFE_FIELD_KEY_RE.match(k):
            raise CrossVerificationInputError(f"Invalid key formatting inside {label}.")
        if isinstance(v, (bytes, bytearray, dict, list, tuple, set)):
            raise CrossVerificationInputError(
                f"Nested structures or raw bytes are not allowed inside {label}."
            )
        if isinstance(v, float) and (math.isnan(v) or math.isinf(v)):
            raise InvalidComparisonValueError(f"NaN or Infinity not allowed inside {label}.")
        if isinstance(v, str) and len(v) > max_str_len:
            raise CrossVerificationResourceLimitError(
                f"String value in {label} exceeds {max_str_len} characters."
            )
        cleaned[k] = v
    return cleaned


# ---------------------------------------------------------------------------
# Configuration & Input Schemas
# ---------------------------------------------------------------------------

class FieldComparisonRule(BaseModel):
    """Configurable comparison rule for a single semantic field across documents."""

    model_config = ConfigDict(str_strip_whitespace=True, extra="forbid")

    field_name: str = Field(..., min_length=1, max_length=64)
    comparison_group: ComparisonCategory
    applicable_document_types: list[DocumentType] = Field(default_factory=list, max_length=30)
    normalization_strategy: NormalizationStrategy
    comparison_strategy: ComparisonStrategy
    tolerance: float = Field(default=0.0)
    severity_if_mismatch: MismatchSeverity = "high"
    required_sources: int = Field(default=2, ge=1, le=20)
    allow_missing: bool = True
    require_human_review: bool = True
    unit_conversion_policy: UnitConversionPolicy = "strict_no_conversion"
    weight: float = Field(default=1.0)
    enable_arabic_letter_normalization: bool = False
    sensitive_pii: bool = False
    same_document_type_only: bool = False

    @field_validator("field_name")
    @classmethod
    def _validate_field_name(cls, val: str) -> str:
        if not _SAFE_FIELD_KEY_RE.match(val):
            raise CrossVerificationConfigurationError(
                "Invalid comparison rule field_name formatting."
            )
        return val

    @field_validator("tolerance", mode="before")
    @classmethod
    def _validate_tolerance(cls, val: Any) -> float:
        fval = _assert_finite(val, "tolerance")
        if fval < 0.0 or fval > 1.0:
            raise CrossVerificationConfigurationError("Rule tolerance must be between 0.0 and 1.0.")
        return fval

    @field_validator("weight", mode="before")
    @classmethod
    def _validate_weight(cls, val: Any) -> float:
        fval = _assert_finite(val, "weight")
        if fval <= 0.0 or fval > 10.0:
            raise CrossVerificationConfigurationError("Rule weight must be > 0.0 and <= 10.0.")
        return fval

    @model_validator(mode="after")
    def _validate_rule_consistency(self) -> "FieldComparisonRule":
        for dtype in self.applicable_document_types:
            if dtype in _DISALLOWED_DOC_TYPES:
                raise CrossVerificationConfigurationError(
                    f"Field rule '{self.field_name}' cannot target disallowed type '{dtype}'."
                )
        return self


class CurrencyConversionRate(BaseModel):
    """Explicitly configured, dated conversion rate from a trusted source."""

    model_config = ConfigDict(str_strip_whitespace=True, extra="forbid")

    from_currency: str = Field(..., min_length=3, max_length=8)
    to_currency: str = Field(..., min_length=3, max_length=8)
    rate: float
    effective_date: date
    trusted_source: str = Field(..., min_length=2, max_length=120)

    @field_validator("rate", mode="before")
    @classmethod
    def _validate_rate(cls, val: Any) -> float:
        fval = _assert_finite(val, "conversion_rate")
        if fval <= 0.0:
            raise CrossVerificationConfigurationError("Currency conversion rate must be > 0.")
        return fval

    @field_validator("from_currency", "to_currency")
    @classmethod
    def _upper_curr(cls, val: str) -> str:
        cleaned = val.strip().upper()
        if not cleaned.isalpha():
            raise CrossVerificationConfigurationError("Currency code must be alphabetic.")
        return cleaned


class CrossVerificationConfiguration(BaseModel):
    """Configurable engine policies governing matching, tolerances, and aliases."""

    model_config = ConfigDict(str_strip_whitespace=True, extra="forbid")

    field_rules: Optional[list[FieldComparisonRule]] = None
    location_aliases: dict[str, str] = Field(default_factory=dict)
    date_format_preference: DateFormatPreference = "strict_unambiguous"
    area_tolerance_ratio: float = Field(default=DEFAULT_AREA_TOLERANCE_RATIO)
    financial_tolerance_ratio: float = Field(default=DEFAULT_FINANCIAL_TOLERANCE_RATIO)
    min_ocr_confidence: float = Field(default=DEFAULT_OCR_CONFIDENCE_THRESHOLD)
    min_classification_confidence: float = Field(default=DEFAULT_CLASSIFICATION_CONFIDENCE_THRESHOLD)
    allow_arabic_letter_normalization: bool = False
    currency_conversions: list[CurrencyConversionRate] = Field(default_factory=list, max_length=MAX_CV_CURRENCIES)
    reject_unsupported_units: bool = True

    @field_validator("area_tolerance_ratio", "financial_tolerance_ratio", mode="before")
    @classmethod
    def _validate_ratios(cls, val: Any) -> float:
        fval = _assert_finite(val, "tolerance_ratio")
        if fval < 0.0 or fval > 0.5:
            raise CrossVerificationConfigurationError("Tolerance ratio must be between 0.0 and 0.5.")
        return fval

    @field_validator("min_ocr_confidence", "min_classification_confidence", mode="before")
    @classmethod
    def _validate_thresholds(cls, val: Any) -> float:
        fval = _assert_finite(val, "confidence_threshold")
        if fval < 0.0 or fval > 1.0:
            raise CrossVerificationConfigurationError("Confidence threshold must be between 0.0 and 1.0.")
        return fval

    @field_validator("field_rules")
    @classmethod
    def _validate_rules_list(
        cls, val: Optional[list[FieldComparisonRule]]
    ) -> Optional[list[FieldComparisonRule]]:
        if val is None:
            return None
        if len(val) == 0:
            raise CrossVerificationConfigurationError("Custom field_rules cannot be empty.")
        if len(val) > MAX_CV_FIELD_RULES:
            raise CrossVerificationResourceLimitError(
                f"field_rules exceeds ceiling of {MAX_CV_FIELD_RULES}."
            )
        seen: set[str] = set()
        for rule in val:
            if rule.field_name in seen:
                raise CrossVerificationConfigurationError(
                    f"Duplicate field rule '{rule.field_name}' in configuration."
                )
            seen.add(rule.field_name)
        return val

    @field_validator("location_aliases", mode="before")
    @classmethod
    def _validate_aliases(cls, val: Any) -> dict[str, str]:
        if not isinstance(val, dict):
            raise CrossVerificationConfigurationError("location_aliases must be a dict.")
        if len(val) > MAX_CV_ALIASES:
            raise CrossVerificationResourceLimitError(
                f"location_aliases exceeds ceiling of {MAX_CV_ALIASES}."
            )
        cleaned: dict[str, str] = {}
        for k, v in val.items():
            if not isinstance(k, str) or not isinstance(v, str) or not k.strip() or not v.strip():
                raise CrossVerificationConfigurationError("Alias keys and targets must be non-empty strings.")
            if len(k) > 120 or len(v) > 120:
                raise CrossVerificationResourceLimitError("Alias string exceeds 120 characters.")
            cleaned[k.strip().lower()] = v.strip().lower()
        return cleaned


class CrossVerificationDocumentInput(BaseModel):
    """Structured document record consumed by Cross-Verification Agent (never raw bytes)."""

    model_config = ConfigDict(str_strip_whitespace=True, extra="forbid")

    document_id: str = Field(..., min_length=1, max_length=MAX_IDENTIFIER_LENGTH)
    document_type: Optional[DocumentType] = None
    original_filename: Optional[str] = Field(default=None, max_length=255)
    classification_result: Optional[DocumentClassificationOutput] = None
    ocr_result: Optional[OCRDocumentOutput] = None
    extracted_fields: list[OCRExtractedField] = Field(default_factory=list)
    extracted_text: Optional[str] = None
    extraction_confidence: Optional[float] = Field(default=None)
    classification_confidence: Optional[float] = Field(default=None)
    ocr_status: Optional[OCRProcessingStatus] = None
    ocr_quality: Optional[Literal["readable", "partially_readable", "unreadable"]] = None
    document_metadata: dict[str, str | int | float | bool | None] = Field(default_factory=dict)
    trusted_source_designation: ClassificationTrustSource = "client_untrusted"
    processing_status: Optional[str] = Field(default=None, max_length=64)
    sha256_checksum: Optional[str] = Field(default=None, max_length=128)
    owner_role: Optional[OwnerRole] = None

    @model_validator(mode="before")
    @classmethod
    def _reject_raw_bytes_payload(cls, data: Any) -> Any:
        if isinstance(data, dict):
            if "file_bytes" in data or "raw_bytes" in data:
                raise CrossVerificationInputError(
                    "Raw uploaded document bytes are strictly disallowed in Cross-Verification."
                )
            for k, v in data.items():
                if isinstance(v, (bytes, bytearray)):
                    raise CrossVerificationInputError(
                        f"Binary bytes value rejected for field '{k}' in Cross-Verification."
                    )
        return data

    @field_validator("document_id")
    @classmethod
    def _validate_doc_id(cls, val: str) -> str:
        if _CONTROL_CHAR_RE.search(val) or not _SAFE_ID_RE.match(val):
            raise CrossVerificationInputError("Invalid document_id formatting.")
        return val

    @field_validator("original_filename")
    @classmethod
    def _validate_filename(cls, val: Optional[str]) -> Optional[str]:
        if val is None:
            return None
        from pathlib import Path

        if (
            _CONTROL_CHAR_RE.search(val)
            or "/" in val
            or "\\" in val
            or ".." in val
            or Path(val).name != val
        ):
            raise CrossVerificationInputError(
                "Unsafe original_filename: path separators and traversal are not allowed."
            )
        return val

    @field_validator("extraction_confidence", "classification_confidence", mode="before")
    @classmethod
    def _validate_conf(cls, val: Any) -> Optional[float]:
        if val is None:
            return None
        fval = _assert_finite(val, "confidence")
        if fval < 0.0 or fval > 1.0:
            raise CrossVerificationInputError("Confidence values must be between 0.0 and 1.0.")
        return fval

    @field_validator("extracted_text")
    @classmethod
    def _validate_text_len(cls, val: Optional[str]) -> Optional[str]:
        if val is not None and len(val) > MAX_CV_EXTRACTED_TEXT_CHARS:
            raise CrossVerificationResourceLimitError(
                f"extracted_text exceeds limit of {MAX_CV_EXTRACTED_TEXT_CHARS} characters."
            )
        return val

    @field_validator("extracted_fields")
    @classmethod
    def _validate_fields_len(cls, val: list[OCRExtractedField]) -> list[OCRExtractedField]:
        if len(val) > MAX_CV_FIELDS_PER_DOCUMENT:
            raise CrossVerificationResourceLimitError(
                f"extracted_fields exceeds limit of {MAX_CV_FIELDS_PER_DOCUMENT}."
            )
        return val

    @field_validator("document_metadata", mode="before")
    @classmethod
    def _validate_meta(cls, val: Any) -> dict[str, str | int | float | bool | None]:
        return _validate_flat_scalar_dict(val, label="document_metadata")


class DocumentCrossVerificationInput(BaseModel):
    """Top-level input contract for Agent 4 Document Cross-Verification."""

    model_config = ConfigDict(str_strip_whitespace=True, extra="forbid")

    verification_id: str = Field(..., min_length=1, max_length=MAX_IDENTIFIER_LENGTH)
    verification_scenario: VerificationScenario = "general_property_review"
    submitted_documents: list[CrossVerificationDocumentInput] = Field(default_factory=list)
    completeness_result: Optional[DocumentCompletenessOutput] = None
    property_context: PropertyVerificationContext = Field(default_factory=PropertyVerificationContext)
    comparison_configuration: CrossVerificationConfiguration = Field(
        default_factory=CrossVerificationConfiguration
    )
    evaluation_date: date
    enable_llm_assistance: bool = False
    llm_timeout_seconds: float = Field(default=20.0, gt=0.1, le=120.0)
    evaluation_timeout_seconds: float = Field(default=30.0, gt=0.1, le=120.0)
    require_human_review_for_uncertain_matches: bool = True
    fail_on_insufficient_evidence: bool = False
    configuration_version: str = Field(
        default=DEFAULT_CROSS_VERIFICATION_CONFIG_VERSION, min_length=1, max_length=64
    )

    @field_validator("verification_id")
    @classmethod
    def _validate_verif_id(cls, val: str) -> str:
        if _CONTROL_CHAR_RE.search(val) or not _SAFE_ID_RE.match(val):
            raise CrossVerificationInputError("Invalid verification_id formatting.")
        return val

    @field_validator("submitted_documents")
    @classmethod
    def _validate_doc_count(
        cls, val: list[CrossVerificationDocumentInput]
    ) -> list[CrossVerificationDocumentInput]:
        if len(val) > MAX_SUBMITTED_DOCUMENTS:
            raise CrossVerificationResourceLimitError(
                f"submitted_documents ({len(val)}) exceeds ceiling of {MAX_SUBMITTED_DOCUMENTS}."
            )
        return val


# ---------------------------------------------------------------------------
# Output Schemas
# ---------------------------------------------------------------------------

class ComparisonEvidenceReference(BaseModel):
    """Masked evidence pointer back to exact source document, page, and confidence."""

    model_config = ConfigDict(str_strip_whitespace=True)

    document_id: str
    document_type: DocumentType
    field_name: str
    masked_value: str
    normalized_value: Optional[str] = None
    source_page: Optional[int] = Field(default=None, ge=1)
    extraction_confidence: Optional[float] = Field(default=None, ge=0.0, le=1.0)
    classification_confidence: Optional[float] = Field(default=None, ge=0.0, le=1.0)
    trusted_source: ClassificationTrustSource


class CrossVerificationFinding(BaseModel):
    """Structured finding for one cross-document field comparison."""

    model_config = ConfigDict(str_strip_whitespace=True)

    finding_id: str
    comparison_category: ComparisonCategory
    field_name: str
    status: ComparisonStatus
    severity: MismatchSeverity
    source_document_ids: list[str] = Field(default_factory=list)
    source_document_types: list[DocumentType] = Field(default_factory=list)
    original_values: dict[str, str] = Field(default_factory=dict)
    normalized_values: dict[str, str] = Field(default_factory=dict)
    comparison_explanation: str
    confidence: float = Field(..., ge=0.0, le=1.0)
    evidence_references: list[ComparisonEvidenceReference] = Field(default_factory=list)
    human_review_required: bool = False
    recommended_action: str = "No action required."
    weight: float = Field(default=1.0, gt=0.0)


FieldComparisonResult = CrossVerificationFinding


class CrossVerificationScore(BaseModel):
    """Transparent deterministic agreement score breakdown."""

    model_config = ConfigDict(str_strip_whitespace=True)

    score: float = Field(..., ge=0.0, le=1.0)
    formula_description: str
    applicable_comparable_fields: int = Field(..., ge=0)
    total_weight: float = Field(..., ge=0.0)
    earned_weight: float = Field(..., ge=0.0)
    insufficient_evidence: bool = False


class CrossVerificationWarning(BaseModel):
    """Structured non-fatal warning free of raw sensitive PII."""

    model_config = ConfigDict(str_strip_whitespace=True)

    code: str = Field(..., min_length=1, max_length=64)
    message: str = Field(..., min_length=1, max_length=400)
    related_document_id: Optional[str] = None
    related_field_name: Optional[str] = None


class CrossVerificationErrorDetail(BaseModel):
    """Structured document/value error detail free of raw sensitive PII."""

    model_config = ConfigDict(str_strip_whitespace=True)

    code: str = Field(..., min_length=1, max_length=64)
    message: str = Field(..., min_length=1, max_length=400)
    related_document_id: Optional[str] = None
    related_field_name: Optional[str] = None


class CrossVerificationLLMAssistanceOutput(BaseModel):
    """Strict Pydantic schema returned by optional Groq explanation helper."""

    model_config = ConfigDict(str_strip_whitespace=True)

    narrative_summary: str = Field(..., min_length=1, max_length=1200)
    inconsistency_explanations: list[str] = Field(default_factory=list, max_length=25)
    suggested_review_questions: list[str] = Field(default_factory=list, max_length=25)


class CrossVerificationSummary(BaseModel):
    """Narrative summary kept strictly separate from deterministic verdicts."""

    model_config = ConfigDict(str_strip_whitespace=True)

    narrative_summary: str = Field(..., min_length=1)
    inconsistency_explanations: list[str] = Field(default_factory=list)
    suggested_review_questions: list[str] = Field(default_factory=list)
    llm_assisted: bool = False


class DocumentCrossVerificationOutput(BaseModel):
    """Final machine-readable cross-verification output contract."""

    model_config = ConfigDict(str_strip_whitespace=True)

    verification_id: str = Field(..., min_length=1)
    scenario: VerificationScenario
    overall_status: OverallCrossVerificationStatus
    cross_verification_score: float = Field(..., ge=0.0, le=1.0)
    score_details: CrossVerificationScore
    total_comparisons: int = Field(..., ge=0)
    exact_matches: int = Field(..., ge=0)
    normalized_matches: int = Field(..., ge=0)
    formatting_variations: int = Field(..., ge=0)
    mismatches: int = Field(..., ge=0)
    missing_values: int = Field(..., ge=0)
    uncertain_comparisons: int = Field(..., ge=0)
    not_comparable_fields: int = Field(..., ge=0)
    severity_summary: dict[MismatchSeverity, int] = Field(default_factory=dict)
    findings: list[CrossVerificationFinding] = Field(default_factory=list)
    evidence_references: list[ComparisonEvidenceReference] = Field(default_factory=list)
    duplicate_references: list[DuplicateDocumentGroup] = Field(default_factory=list)
    human_review_required: bool = False
    recommended_actions: list[str] = Field(default_factory=list)
    warnings: list[CrossVerificationWarning] = Field(default_factory=list)
    errors: list[CrossVerificationErrorDetail] = Field(default_factory=list)
    evaluation_date: str
    configuration_version: str
    evaluation_timestamp: str
    assessment_summary: CrossVerificationSummary
    authenticity_verified: Literal[False] = False
    legal_ownership_verified: Literal[False] = False
    government_verified: Literal[False] = False
    fraud_declared: Literal[False] = False
