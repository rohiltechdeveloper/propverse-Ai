"""Pydantic schemas and controlled exceptions for PROPVERSE AI Document Completeness Agent."""

from __future__ import annotations

from datetime import date
import re
from typing import Any, Literal, Optional

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from schemas.document_schema import ClassificationStatus, DocumentClassificationOutput, DocumentType
from schemas.ocr_schema import OCRDocumentOutput, OCRExtractedField, OCRProcessingStatus

DEFAULT_COMPLETENESS_CONFIGURATION_VERSION = "2026.1.0-template"
DEFAULT_CONFIDENCE_THRESHOLD = 0.70

MAX_SUBMITTED_DOCUMENTS = 100
MAX_REQUIREMENTS_COUNT = 60
MAX_EXTRACTED_TEXT_CHARS = 12_000
MAX_FIELDS_PER_DOCUMENT = 100
MAX_CONDITIONS_PER_REQUIREMENT = 20
MAX_PROPERTY_CONTEXT_KEYS = 30
MAX_IDENTIFIER_LENGTH = 128

_SAFE_ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_\-:.]{0,127}$")
_SAFE_FIELD_KEY_RE = re.compile(r"^[A-Za-z][A-Za-z0-9_]{0,63}$")
_CONTROL_CHAR_RE = re.compile(r"[\x00-\x1f\x7f]")

_DISALLOWED_REQUIREMENT_TYPES: frozenset[str] = frozenset(
    {"unknown", "unreadable", "unsupported_file"}
)

VerificationScenario = Literal[
    "property_ownership_verification",
    "property_purchase_verification",
    "property_sale_transfer_verification",
    "off_plan_property_verification",
    "mortgage_related_verification",
    "rental_tenancy_verification",
    "general_property_review",
]

SubmissionStatus = Literal[
    "submitted",
    "pending_upload",
    "failed",
    "withdrawn",
]

ClassificationTrustSource = Literal[
    "ai_engine_trusted",
    "ocr_pipeline",
    "human_verified",
    "client_untrusted",
]

RequirementMatchStatus = Literal[
    "matched",
    "missing",
    "duplicate",
    "unreadable",
    "incomplete",
    "uncertain_match",
    "not_applicable",
    "requires_manual_review",
]

SubmittedDocEvaluationStatus = Literal[
    "matched",
    "duplicate",
    "unreadable",
    "incomplete",
    "uncertain_match",
    "unmatched",
    "processing_failed",
    "requires_manual_review",
]

ExpiryStatus = Literal[
    "valid",
    "expired",
    "expiry_unknown",
    "expiry_not_applicable",
    "expiry_requires_review",
]

OverallCompletenessStatus = Literal[
    "complete",
    "incomplete",
    "needs_review",
    "unreadable_submission",
    "failed",
]

DateFormatPreference = Literal[
    "strict_unambiguous",
    "dd_mm_yyyy",
    "mm_dd_yyyy",
]


# ---------------------------------------------------------------------------
# Controlled Exception Hierarchy
# ---------------------------------------------------------------------------

class DocumentCompletenessError(Exception):
    """Base controlled exception for all Document Completeness Agent errors."""


class DocumentCompletenessInputError(DocumentCompletenessError, ValueError):
    """Raised for invalid input payloads, malformed IDs, missing evaluation_date, or unsafe filenames."""


class InvalidRequirementConfigurationError(DocumentCompletenessError):
    """Raised when document requirement configuration rules are malformed or inconsistent."""


class UnsupportedVerificationScenarioError(DocumentCompletenessError, ValueError):
    """Raised when a verification scenario is unsupported."""


class InvalidDocumentAssessmentError(DocumentCompletenessError):
    """Raised when submitted document metadata or classification evidence is structurally invalid."""


class DocumentMatchingError(DocumentCompletenessError):
    """Raised when deterministic document matching encounters an unrecoverable state."""


class DocumentCompletenessResourceLimitError(DocumentCompletenessError):
    """Raised when document counts, requirement counts, text lengths, or nesting ceilings are exceeded."""


class DocumentCompletenessTimeoutError(DocumentCompletenessError):
    """Raised when completeness evaluation or optional LLM assistance exceeds configured timeout."""


class DocumentCompletenessLLMError(DocumentCompletenessError):
    """Raised when optional Groq LLM assistance fails or produces invalid structured output."""


class DocumentCompletenessOutputValidationError(DocumentCompletenessError):
    """Raised if final completeness output fails invariant or schema validation."""


# ---------------------------------------------------------------------------
# Configuration & Input Models
# ---------------------------------------------------------------------------

class RequirementCondition(BaseModel):
    """Structured condition controlling when a DocumentRequirement applies."""

    model_config = ConfigDict(str_strip_whitespace=True, extra="forbid")

    field: str = Field(..., min_length=1, max_length=64)
    operator: Literal["eq", "ne", "in", "not_in", "is_true", "is_false", "exists"]
    value: Optional[str | int | float | bool | list[str]] = None

    @field_validator("field")
    @classmethod
    def _validate_field_name(cls, val: str) -> str:
        if not _SAFE_FIELD_KEY_RE.match(val):
            raise ValueError("Condition field name must be alphanumeric/underscore identifier.")
        return val

    @model_validator(mode="after")
    def _validate_operator_value(self) -> "RequirementCondition":
        if self.operator in ("in", "not_in") and not isinstance(self.value, list):
            raise ValueError(f"Operator '{self.operator}' requires a list of allowed string values.")
        if self.operator in ("eq", "ne") and self.value is None:
            raise ValueError(f"Operator '{self.operator}' requires a comparison value.")
        return self


class DocumentRequirement(BaseModel):
    """Configurable document requirement definition within a verification template."""

    model_config = ConfigDict(str_strip_whitespace=True, extra="forbid")

    requirement_id: str = Field(..., min_length=1, max_length=64)
    document_type: DocumentType
    display_name: str = Field(..., min_length=1, max_length=160)
    description: str = Field(default="", max_length=600)
    required: bool = True
    applicable_conditions: list[RequirementCondition] = Field(
        default_factory=list, max_length=MAX_CONDITIONS_PER_REQUIREMENT
    )
    accepted_document_types: list[DocumentType] = Field(default_factory=list, max_length=20)
    minimum_quantity: int = Field(default=1, ge=0, le=20)
    maximum_quantity: int = Field(default=1, ge=1, le=20)
    expiry_check_required: bool = False
    allow_alternative_document: bool = False
    alternative_document_types: list[DocumentType] = Field(default_factory=list, max_length=20)
    allow_shared_document: bool = False
    confidence_threshold: float = Field(default=DEFAULT_CONFIDENCE_THRESHOLD, ge=0.0, le=1.0)
    required_fields: list[str] = Field(default_factory=list, max_length=30)
    verification_notes: Optional[str] = Field(default=None, max_length=600)
    configuration_version: str = Field(
        default=DEFAULT_COMPLETENESS_CONFIGURATION_VERSION, min_length=1, max_length=64
    )

    @field_validator("requirement_id")
    @classmethod
    def _validate_req_id(cls, val: str) -> str:
        if _CONTROL_CHAR_RE.search(val) or not _SAFE_ID_RE.match(val):
            raise ValueError("Invalid requirement_id formatting.")
        return val

    @model_validator(mode="after")
    def _validate_requirement_rules(self) -> "DocumentRequirement":
        if self.document_type in _DISALLOWED_REQUIREMENT_TYPES:
            raise InvalidRequirementConfigurationError(
                f"Requirement '{self.requirement_id}' cannot target disallowed type '{self.document_type}'."
            )
        if not self.accepted_document_types:
            self.accepted_document_types = [self.document_type]
        for dtype in self.accepted_document_types:
            if dtype in _DISALLOWED_REQUIREMENT_TYPES:
                raise InvalidRequirementConfigurationError(
                    f"Requirement '{self.requirement_id}' accepted_document_types cannot include '{dtype}'."
                )
        for alt in self.alternative_document_types:
            if alt in _DISALLOWED_REQUIREMENT_TYPES:
                raise InvalidRequirementConfigurationError(
                    f"Requirement '{self.requirement_id}' alternative_document_types cannot include '{alt}'."
                )
        if self.alternative_document_types and not self.allow_alternative_document:
            raise InvalidRequirementConfigurationError(
                f"Requirement '{self.requirement_id}' defines alternative_document_types while allow_alternative_document is False."
            )
        if self.required and self.minimum_quantity < 1:
            raise InvalidRequirementConfigurationError(
                f"Required requirement '{self.requirement_id}' must have minimum_quantity >= 1."
            )
        if self.maximum_quantity < self.minimum_quantity:
            raise InvalidRequirementConfigurationError(
                f"Requirement '{self.requirement_id}' has maximum_quantity ({self.maximum_quantity}) < minimum_quantity ({self.minimum_quantity})."
            )
        return self


class PropertyVerificationContext(BaseModel):
    """Structured property and transaction attributes evaluated by requirement conditions."""

    model_config = ConfigDict(str_strip_whitespace=True, extra="forbid")

    property_type: Optional[str] = Field(default=None, max_length=64)
    transaction_type: Optional[str] = Field(default=None, max_length=64)
    is_off_plan: Optional[bool] = None
    has_mortgage: Optional[bool] = None
    is_developer_transfer: Optional[bool] = None
    is_tenanted: Optional[bool] = None
    declared_jurisdiction: Optional[str] = Field(default=None, max_length=100)
    metadata: dict[str, str | int | float | bool | None] = Field(default_factory=dict)

    @field_validator("metadata", mode="before")
    @classmethod
    def _validate_metadata_bounds(
        cls, value: Any
    ) -> dict[str, str | int | float | bool | None]:
        if not isinstance(value, dict):
            raise DocumentCompletenessInputError("property_context.metadata must be a dict.")
        if len(value) > MAX_PROPERTY_CONTEXT_KEYS:
            raise DocumentCompletenessResourceLimitError(
                f"property_context.metadata exceeds maximum of {MAX_PROPERTY_CONTEXT_KEYS} entries."
            )
        cleaned: dict[str, str | int | float | bool | None] = {}
        for k, v in value.items():
            if not isinstance(k, str) or not _SAFE_FIELD_KEY_RE.match(k):
                raise DocumentCompletenessInputError("Unsafe key in property_context.metadata.")
            if isinstance(v, (bytes, bytearray, dict, list, tuple, set)):
                raise DocumentCompletenessInputError("Nested structures or bytes are not allowed in property_context.metadata.")
            if isinstance(v, str) and len(v) > 256:
                raise DocumentCompletenessResourceLimitError("property_context.metadata string value exceeds 256 characters.")
            cleaned[k] = v
        return cleaned


class SubmittedDocumentInput(BaseModel):
    """Normalized submission entry wrapping existing OCR and/or Classification outputs."""

    model_config = ConfigDict(str_strip_whitespace=True, extra="forbid")

    document_id: str = Field(..., min_length=1, max_length=MAX_IDENTIFIER_LENGTH)
    original_filename: Optional[str] = Field(default=None, max_length=255)
    display_identifier: Optional[str] = Field(default=None, max_length=255)
    submission_status: SubmissionStatus = "submitted"
    classification_result: Optional[DocumentClassificationOutput] = None
    classification_source: ClassificationTrustSource = "ai_engine_trusted"
    ocr_result: Optional[OCRDocumentOutput] = None
    extracted_fields: list[OCRExtractedField] = Field(default_factory=list)
    extracted_text: Optional[str] = None
    ocr_status: Optional[OCRProcessingStatus] = None
    ocr_quality: Optional[Literal["readable", "partially_readable", "unreadable"]] = None
    ocr_confidence: Optional[float] = Field(default=None, ge=0.0, le=1.0)
    document_metadata: dict[str, str | int | float | bool | None] = Field(default_factory=dict)
    sha256_checksum: Optional[str] = Field(default=None, max_length=128)

    @field_validator("document_id")
    @classmethod
    def _validate_doc_id(cls, val: str) -> str:
        if _CONTROL_CHAR_RE.search(val) or not _SAFE_ID_RE.match(val):
            raise DocumentCompletenessInputError("Invalid submitted document_id formatting.")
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
            raise DocumentCompletenessInputError(
                "Unsafe original_filename: path separators and traversal are not allowed."
            )
        return val

    @field_validator("extracted_text")
    @classmethod
    def _validate_text_limit(cls, val: Optional[str]) -> Optional[str]:
        if val is not None and len(val) > MAX_EXTRACTED_TEXT_CHARS:
            raise DocumentCompletenessResourceLimitError(
                f"Submitted document extracted_text exceeds ceiling of {MAX_EXTRACTED_TEXT_CHARS} characters."
            )
        return val

    @field_validator("extracted_fields")
    @classmethod
    def _validate_fields_limit(cls, val: list[OCRExtractedField]) -> list[OCRExtractedField]:
        if len(val) > MAX_FIELDS_PER_DOCUMENT:
            raise DocumentCompletenessResourceLimitError(
                f"Submitted document extracted_fields exceeds ceiling of {MAX_FIELDS_PER_DOCUMENT} items."
            )
        return val

    @field_validator("document_metadata", mode="before")
    @classmethod
    def _validate_doc_metadata(
        cls, val: Any
    ) -> dict[str, str | int | float | bool | None]:
        if not isinstance(val, dict):
            raise DocumentCompletenessInputError("submitted document_metadata must be a dict.")
        if len(val) > MAX_PROPERTY_CONTEXT_KEYS:
            raise DocumentCompletenessResourceLimitError(
                f"document_metadata exceeds ceiling of {MAX_PROPERTY_CONTEXT_KEYS} entries."
            )
        for k, v in val.items():
            if not isinstance(k, str) or not _SAFE_FIELD_KEY_RE.match(k):
                raise DocumentCompletenessInputError("Invalid key in submitted document_metadata.")
            if isinstance(v, (bytes, bytearray, dict, list, tuple, set)):
                raise DocumentCompletenessInputError("Nested structures or bytes are not allowed in document_metadata.")
            if isinstance(v, str) and len(v) > 512:
                raise DocumentCompletenessResourceLimitError("document_metadata string value exceeds 512 characters.")
        return val


class DocumentCompletenessInput(BaseModel):
    """Top-level input contract for Document Completeness Agent evaluation."""

    model_config = ConfigDict(str_strip_whitespace=True, extra="forbid")

    verification_id: str = Field(..., min_length=1, max_length=MAX_IDENTIFIER_LENGTH)
    verification_scenario: VerificationScenario
    submitted_documents: list[SubmittedDocumentInput] = Field(default_factory=list)
    requirement_configuration: Optional[list[DocumentRequirement]] = None
    property_context: PropertyVerificationContext = Field(default_factory=PropertyVerificationContext)
    evaluation_date: date
    date_format_preference: DateFormatPreference = "strict_unambiguous"
    configuration_version: str = Field(
        default=DEFAULT_COMPLETENESS_CONFIGURATION_VERSION, min_length=1, max_length=64
    )
    enable_llm_assistance: bool = False
    llm_timeout_seconds: float = Field(default=20.0, gt=0.1, le=120.0)
    evaluation_timeout_seconds: float = Field(default=30.0, gt=0.1, le=120.0)
    require_human_review_for_uncertain_matches: bool = True

    @field_validator("verification_id")
    @classmethod
    def _validate_verif_id(cls, val: str) -> str:
        if _CONTROL_CHAR_RE.search(val) or not _SAFE_ID_RE.match(val):
            raise DocumentCompletenessInputError("Invalid verification_id formatting.")
        return val

    @field_validator("submitted_documents")
    @classmethod
    def _validate_doc_count(cls, val: list[SubmittedDocumentInput]) -> list[SubmittedDocumentInput]:
        if len(val) > MAX_SUBMITTED_DOCUMENTS:
            raise DocumentCompletenessResourceLimitError(
                f"submitted_documents ({len(val)}) exceeds maximum allowed count ({MAX_SUBMITTED_DOCUMENTS})."
            )
        return val

    @field_validator("requirement_configuration")
    @classmethod
    def _validate_req_config(
        cls, val: Optional[list[DocumentRequirement]]
    ) -> Optional[list[DocumentRequirement]]:
        if val is None:
            return None
        if len(val) == 0:
            raise InvalidRequirementConfigurationError(
                "Custom requirement_configuration cannot be an empty list; omit or pass valid requirements."
            )
        if len(val) > MAX_REQUIREMENTS_COUNT:
            raise DocumentCompletenessResourceLimitError(
                f"requirement_configuration ({len(val)}) exceeds ceiling of {MAX_REQUIREMENTS_COUNT} requirements."
            )
        seen_ids: set[str] = set()
        for req in val:
            if req.requirement_id in seen_ids:
                raise InvalidRequirementConfigurationError(
                    f"Duplicate requirement_id '{req.requirement_id}' in requirement_configuration."
                )
            seen_ids.add(req.requirement_id)
        return val


# ---------------------------------------------------------------------------
# Output Models
# ---------------------------------------------------------------------------

class DocumentRequirementResult(BaseModel):
    """Per-requirement evaluation status and matched document traceability."""

    model_config = ConfigDict(str_strip_whitespace=True)

    requirement_id: str
    document_type: DocumentType
    display_name: str
    required: bool
    is_applicable: bool
    applicability_reason: Optional[str] = None
    status: RequirementMatchStatus
    matched_document_ids: list[str] = Field(default_factory=list)
    alternative_used: bool = False
    satisfied_count: int = Field(..., ge=0)
    required_count: int = Field(..., ge=0)
    missing_count: int = Field(..., ge=0)
    human_review_required: bool = False
    notes: list[str] = Field(default_factory=list)


class SubmittedDocumentAssessment(BaseModel):
    """Assessment of one submitted document across OCR, classification, expiry, and matching."""

    model_config = ConfigDict(str_strip_whitespace=True)

    document_id: str
    safe_display_identifier: str
    submission_status: SubmissionStatus
    classified_document_type: DocumentType
    classification_status: ClassificationStatus
    classification_confidence: float = Field(..., ge=0.0, le=1.0)
    classification_source: ClassificationTrustSource
    ocr_status: Optional[OCRProcessingStatus] = None
    ocr_quality: Optional[Literal["readable", "partially_readable", "unreadable"]] = None
    evaluation_status: SubmittedDocEvaluationStatus
    matched_requirement_ids: list[str] = Field(default_factory=list)
    duplicate_of_document_id: Optional[str] = None
    duplicate_reason: Optional[str] = None
    expiry_status: ExpiryStatus = "expiry_not_applicable"
    expiry_date_iso: Optional[str] = None
    missing_expected_fields: list[str] = Field(default_factory=list)
    human_review_required: bool = False
    security_flags: list[str] = Field(default_factory=list)
    notes: list[str] = Field(default_factory=list)


class DuplicateDocumentGroup(BaseModel):
    """Deterministic duplicate cluster using safe non-PII detection metadata."""

    model_config = ConfigDict(str_strip_whitespace=True)

    group_id: str
    document_ids: list[str] = Field(default_factory=list)
    primary_document_id: str
    duplicate_document_ids: list[str] = Field(default_factory=list)
    detection_signal: str
    reason: str


class DocumentCompletenessWarning(BaseModel):
    """Structured warning without raw PII or unredacted OCR content."""

    model_config = ConfigDict(str_strip_whitespace=True)

    code: str = Field(..., min_length=1, max_length=64)
    message: str = Field(..., min_length=1, max_length=400)
    related_document_id: Optional[str] = None
    related_requirement_id: Optional[str] = None


class DocumentCompletenessErrorDetail(BaseModel):
    """Structured processing/document error record without raw secrets or PII."""

    model_config = ConfigDict(str_strip_whitespace=True)

    code: str = Field(..., min_length=1, max_length=64)
    message: str = Field(..., min_length=1, max_length=400)
    related_document_id: Optional[str] = None
    related_requirement_id: Optional[str] = None


class CompletenessLLMAssistanceOutput(BaseModel):
    """Strict Pydantic schema for optional Groq narrative and reviewer suggestions."""

    model_config = ConfigDict(str_strip_whitespace=True)

    narrative_summary: str = Field(..., min_length=1, max_length=1000)
    unsatisfied_explanations: list[str] = Field(default_factory=list, max_length=20)
    suggested_alternatives: list[str] = Field(default_factory=list, max_length=20)


class DocumentCompletenessSummary(BaseModel):
    """Human-readable summary separated strictly from deterministic verification status."""

    model_config = ConfigDict(str_strip_whitespace=True)

    narrative_summary: str = Field(..., min_length=1)
    unsatisfied_explanations: list[str] = Field(default_factory=list)
    suggested_alternatives: list[str] = Field(default_factory=list)
    llm_assisted: bool = False


class DocumentCompletenessOutput(BaseModel):
    """Final machine-readable completeness assessment contract."""

    model_config = ConfigDict(str_strip_whitespace=True)

    verification_id: str = Field(..., min_length=1)
    scenario: VerificationScenario
    overall_status: OverallCompletenessStatus
    completeness_score: float = Field(..., ge=0.0, le=1.0)
    total_requirements: int = Field(..., ge=0)
    required_requirements: int = Field(..., ge=0)
    satisfied_requirements: int = Field(..., ge=0)
    missing_requirements: list[str] = Field(default_factory=list)
    duplicate_documents: list[DuplicateDocumentGroup] = Field(default_factory=list)
    unreadable_documents: list[str] = Field(default_factory=list)
    incomplete_documents: list[str] = Field(default_factory=list)
    expired_documents: list[str] = Field(default_factory=list)
    not_applicable_requirements: list[str] = Field(default_factory=list)
    uncertain_matches: list[str] = Field(default_factory=list)
    human_review_required: bool = False
    requirement_results: list[DocumentRequirementResult] = Field(default_factory=list)
    document_assessments: list[SubmittedDocumentAssessment] = Field(default_factory=list)
    warnings: list[DocumentCompletenessWarning] = Field(default_factory=list)
    errors: list[DocumentCompletenessErrorDetail] = Field(default_factory=list)
    configuration_version: str
    evaluation_timestamp: str
    assessment_summary: DocumentCompletenessSummary
    authenticity_verified: Literal[False] = False
    legal_ownership_verified: Literal[False] = False
    government_verified: Literal[False] = False
