"""Pydantic schemas and controlled exceptions for the PROPVERSE AI OCR & Data Extraction Agent."""

from __future__ import annotations

from pathlib import Path
import re
from typing import Any, Literal, Optional

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from schemas.document_schema import DocumentClassificationOutput, DocumentType

OCRLanguageCode = Literal["eng", "ara"]
OCRProcessingStatus = Literal["success", "partial_success", "unreadable", "unsupported", "failed"]
OCRExtractionMethod = Literal[
    "native_pdf_text",
    "pdf_render_ocr",
    "image_ocr",
    "hybrid",
    "failed",
    "blank",
]
OCRPageQuality = Literal[
    "readable",
    "partially_readable",
    "blank",
    "blurry",
    "low_resolution",
    "unreadable",
    "failed",
]
OCRFieldExtractionMethod = Literal[
    "deterministic_regex",
    "mrz_parser",
    "llm_assisted",
]
OCRFieldValidationStatus = Literal["valid", "unverified", "suspect", "missing"]

DEFAULT_MAX_FILE_SIZE_BYTES = 25 * 1024 * 1024  # 25 MB
DEFAULT_MAX_PDF_PAGES = 50
DEFAULT_MAX_IMAGE_DIMENSION = 10_000
DEFAULT_MAX_IMAGE_PIXELS = 40_000_000  # Decompression-bomb safe ceiling
DEFAULT_RENDER_DPI = 200
DEFAULT_OCR_TIMEOUT_SECONDS = 30.0

_SAFE_DOC_ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_\-:.]{0,127}$")
_MIME_TYPE_RE = re.compile(r"^[a-z0-9][a-z0-9!#$&^_.+-]{0,63}/[a-z0-9][a-z0-9!#$&^_.+-]{0,127}$")
_CONTROL_CHAR_RE = re.compile(r"[\x00-\x1f\x7f]")


# ---------------------------------------------------------------------------
# Controlled OCR Exception Hierarchy
# ---------------------------------------------------------------------------

class OCRProcessingError(Exception):
    """Base controlled exception for all OCR & Data Extraction Agent failures."""


class OCRConfigurationError(OCRProcessingError):
    """Raised when required OCR binaries (Tesseract) or libraries are missing/misconfigured."""


class OCRInputValidationError(OCRProcessingError, ValueError):
    """Raised for malformed metadata, empty files, path traversal, or mismatched sizes."""


class OCRUnsupportedFormatError(OCRProcessingError):
    """Raised when file extension, MIME type, or magic bytes are unsupported/spoofed."""


class OCRCorruptedDocumentError(OCRProcessingError):
    """Raised when a PDF or image cannot be decoded or has a damaged structure."""


class OCREncryptedDocumentError(OCRProcessingError):
    """Raised when a password-protected or encrypted PDF is submitted."""


class OCRResourceLimitError(OCRProcessingError):
    """Raised when file size, PDF pages, image dimensions, or decompression limits are exceeded."""


class OCRTimeoutError(OCRProcessingError):
    """Raised when PDF rendering, OCR execution, or LLM extraction exceeds timeout."""


class OCRLanguageUnavailableError(OCRProcessingError):
    """Raised when a requested strict OCR language pack (e.g., Arabic) is unavailable."""


class OCRExtractionError(OCRProcessingError):
    """Raised when deterministic or LLM-assisted structured extraction fails safely."""


# ---------------------------------------------------------------------------
# Input & Configuration Models
# ---------------------------------------------------------------------------

class OCRProcessingConfig(BaseModel):
    """Configurable resource, rendering, timeout, and extraction bounds."""

    model_config = ConfigDict(extra="forbid")

    max_file_size_bytes: int = Field(default=DEFAULT_MAX_FILE_SIZE_BYTES, ge=1, le=100 * 1024 * 1024)
    max_pdf_pages: int = Field(default=DEFAULT_MAX_PDF_PAGES, ge=1, le=500)
    max_image_dimension: int = Field(default=DEFAULT_MAX_IMAGE_DIMENSION, ge=64, le=20_000)
    max_image_pixels: int = Field(default=DEFAULT_MAX_IMAGE_PIXELS, ge=4096, le=120_000_000)
    render_dpi: int = Field(default=DEFAULT_RENDER_DPI, ge=72, le=600)
    ocr_timeout_seconds: float = Field(default=DEFAULT_OCR_TIMEOUT_SECONDS, gt=0.05, le=300.0)
    min_native_text_chars_per_page: int = Field(default=40, ge=1, le=2000)
    min_confidence_for_success: float = Field(default=0.65, ge=0.0, le=1.0)
    enable_llm_extraction: bool = False
    require_requested_languages: bool = False
    max_llm_text_chars: int = Field(default=12_000, ge=200, le=50_000)


class OCRDocumentInput(BaseModel):
    """Validated raw document byte input contract for the OCR & Data Extraction Agent."""

    model_config = ConfigDict(str_strip_whitespace=True)

    document_id: str = Field(..., min_length=1, max_length=128)
    original_filename: str = Field(..., min_length=1, max_length=255)
    file_extension: str = Field(..., min_length=1, max_length=20)
    mime_type: str = Field(..., min_length=3, max_length=192)
    file_size_bytes: int = Field(..., ge=0)
    file_bytes: bytes = Field(default=b"")
    requested_languages: list[OCRLanguageCode] = Field(default_factory=lambda: ["eng"])
    document_type_hint: Optional[DocumentType] = None
    processing_config: OCRProcessingConfig = Field(default_factory=OCRProcessingConfig)

    @field_validator("document_id")
    @classmethod
    def _validate_document_id(cls, value: str) -> str:
        if _CONTROL_CHAR_RE.search(value) or not _SAFE_DOC_ID_RE.match(value):
            raise ValueError("document_id contains invalid characters or formatting.")
        return value

    @field_validator("original_filename")
    @classmethod
    def _validate_filename(cls, value: str) -> str:
        if (
            _CONTROL_CHAR_RE.search(value)
            or "/" in value
            or "\\" in value
            or ".." in value
            or Path(value).name != value
        ):
            raise ValueError("Unsafe original_filename: path separators and traversal are not allowed.")
        return value

    @field_validator("file_extension")
    @classmethod
    def _normalize_extension(cls, value: str) -> str:
        if _CONTROL_CHAR_RE.search(value) or "/" in value or "\\" in value or ".." in value:
            raise ValueError("Invalid file_extension.")
        cleaned = value.strip().lower()
        if not cleaned.startswith("."):
            cleaned = f".{cleaned}"
        if len(cleaned) < 2 or not re.match(r"^\.[a-z0-9]{1,15}$", cleaned):
            raise ValueError("file_extension must be a valid alphanumeric extension.")
        return cleaned

    @field_validator("mime_type")
    @classmethod
    def _validate_mime_type(cls, value: str) -> str:
        cleaned = value.split(";", 1)[0].strip().lower()
        if _CONTROL_CHAR_RE.search(cleaned) or not _MIME_TYPE_RE.match(cleaned):
            raise ValueError("Invalid mime_type format.")
        return cleaned

    @model_validator(mode="after")
    def _validate_languages(self) -> "OCRDocumentInput":
        if not self.requested_languages:
            self.requested_languages = ["eng"]
        # Preserve unique order
        self.requested_languages = list(dict.fromkeys(self.requested_languages))
        return self


# ---------------------------------------------------------------------------
# Output Models
# ---------------------------------------------------------------------------

class OCRBoundingBox(BaseModel):
    """Optional normalized or pixel bounding box locating an extracted field."""

    page_number: int = Field(..., ge=1)
    x: float = Field(..., ge=0.0)
    y: float = Field(..., ge=0.0)
    width: float = Field(..., ge=0.0)
    height: float = Field(..., ge=0.0)


class OCRPageResult(BaseModel):
    """Page-level OCR / native text extraction result with source traceability."""

    model_config = ConfigDict(str_strip_whitespace=True)

    page_number: int = Field(..., ge=1)
    extracted_text: str = Field(default="")
    extraction_method: OCRExtractionMethod
    confidence_score: float = Field(..., ge=0.0, le=1.0)
    detected_language: Literal["eng", "ara", "eng+ara", "unknown"] = "unknown"
    page_quality: OCRPageQuality = "readable"
    warnings: list[str] = Field(default_factory=list)
    rotation_degrees: int = Field(default=0)
    source_reference: Optional[str] = None


class OCRExtractedField(BaseModel):
    """Structured extracted Dubai property or identity field grounded in OCR output."""

    model_config = ConfigDict(str_strip_whitespace=True)

    field_name: str = Field(..., min_length=1, max_length=100)
    field_value: str = Field(..., min_length=1, max_length=1000)
    normalized_value: Optional[str] = Field(default=None, max_length=1000)
    source_page: Optional[int] = Field(default=None, ge=1)
    confidence_score: float = Field(..., ge=0.0, le=1.0)
    extraction_method: OCRFieldExtractionMethod
    bounding_box: Optional[OCRBoundingBox] = None
    validation_status: OCRFieldValidationStatus = "unverified"
    requires_human_review: bool = False


class OCRDocumentMetadata(BaseModel):
    """Safe technical metadata about the processed document without secrets or raw PII."""

    original_filename: str
    file_extension: str
    mime_type: str
    file_size_bytes: int = Field(..., ge=0)
    detected_format: Literal["pdf", "png", "jpeg", "tiff", "unknown"] = "unknown"
    is_scanned: Optional[bool] = None
    ocr_engine: Optional[str] = None
    available_languages: list[str] = Field(default_factory=list)
    requested_languages: list[str] = Field(default_factory=list)
    missing_languages: list[str] = Field(default_factory=list)
    sha256_checksum: Optional[str] = None


class OCRQualityAssessment(BaseModel):
    """Aggregate quality, readability, and degradation assessment across all pages."""

    overall_quality: Literal["readable", "partially_readable", "unreadable"]
    average_confidence: float = Field(..., ge=0.0, le=1.0)
    blank_pages: list[int] = Field(default_factory=list)
    blurry_pages: list[int] = Field(default_factory=list)
    low_resolution_pages: list[int] = Field(default_factory=list)
    rotated_pages: list[int] = Field(default_factory=list)
    failed_pages: list[int] = Field(default_factory=list)
    missing_language_support: list[str] = Field(default_factory=list)
    quality_warnings: list[str] = Field(default_factory=list)


class OCRSecurityAssessment(BaseModel):
    """Security verification summary produced during validation & extraction."""

    magic_bytes_verified: bool = False
    mime_extension_consistent: bool = False
    active_content_blocked: bool = True
    prompt_injection_detected: bool = False
    pii_detected_and_protected: bool = False
    resource_limits_enforced: bool = True
    security_flags: list[str] = Field(default_factory=list)


class OCRLLMExtractedFieldItem(BaseModel):
    """Strict Pydantic model for optional LLM-assisted structured extraction items."""

    model_config = ConfigDict(str_strip_whitespace=True)

    field_name: str = Field(..., min_length=1, max_length=100)
    field_value: str = Field(..., min_length=1, max_length=500)
    source_page: Optional[int] = Field(default=None, ge=1)
    confidence_score: float = Field(..., ge=0.0, le=1.0)


class OCRLLMExtractionResult(BaseModel):
    """Container model returned by optional Groq LLM extraction fallback."""

    fields: list[OCRLLMExtractedFieldItem] = Field(default_factory=list)


class OCRDocumentOutput(BaseModel):
    """Complete machine-readable output contract for OCR + Data Extraction."""

    model_config = ConfigDict(str_strip_whitespace=True)

    document_id: str = Field(..., min_length=1)
    processing_status: OCRProcessingStatus
    detected_format: Literal["pdf", "png", "jpeg", "tiff", "unknown"]
    total_pages: int = Field(..., ge=0)
    processed_pages: int = Field(..., ge=0)
    page_results: list[OCRPageResult] = Field(default_factory=list)
    extracted_fields: list[OCRExtractedField] = Field(default_factory=list)
    combined_text: str = Field(default="")
    document_metadata: OCRDocumentMetadata
    quality_assessment: OCRQualityAssessment
    security_assessment: OCRSecurityAssessment
    warnings: list[str] = Field(default_factory=list)
    errors: list[str] = Field(default_factory=list)
    requires_human_review: bool = False
    processing_summary: str = Field(..., min_length=1)
    classification_result: Optional[DocumentClassificationOutput] = None
    extra_metadata: dict[str, Any] = Field(default_factory=dict)
