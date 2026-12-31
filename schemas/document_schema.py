"""Pydantic schemas for Dubai Property Document Classification."""

from __future__ import annotations

from pathlib import Path
import re
from typing import Literal, Optional

from pydantic import BaseModel, ConfigDict, Field, field_validator

DocumentType = Literal[
    # Property ownership documents
    "dld_electronic_title_deed",
    "oqood_certificate",
    "property_ownership_certificate",
    "other_ownership_document",
    # Identity documents
    "uae_emirates_id",
    "passport",
    "other_identity_document",
    # Property information documents
    "dubai_property_map",
    "site_plan",
    "plot_plan",
    "property_information_document",
    # Financial and transaction documents
    "mortgage_liability_letter",
    "mortgage_release_letter",
    "mortgage_statement",
    "developer_noc",
    "other_transaction_document",
    # Building and approval documents
    "building_permit",
    "approved_building_plan",
    "building_completion_certificate",
    "occupancy_certificate",
    "building_approval_document",
    # Other categories
    "utility_bill",
    "property_tax_fee_document",
    "unknown",
    "unreadable",
    "unsupported_file",
]

DocumentCategory = Literal[
    "property_ownership",
    "identity",
    "property_information",
    "financial_and_transaction",
    "building_and_approval",
    "other",
]

JurisdictionStatus = Literal[
    "dubai_uae",
    "uae_other",
    "non_uae",
    "uncertain",
    "unknown",
]

ClassificationStatus = Literal[
    "classified",
    "uncertain",
    "unknown",
    "unreadable",
    "unsupported",
]

DocumentQuality = Literal[
    "readable",
    "partially_readable",
    "unreadable",
]

DocumentSourceFormat = Literal[
    "text_based",
    "scanned_ocr",
    "mixed",
    "unknown",
]

DOCUMENT_TYPE_TO_CATEGORY: dict[str, DocumentCategory] = {
    "dld_electronic_title_deed": "property_ownership",
    "oqood_certificate": "property_ownership",
    "property_ownership_certificate": "property_ownership",
    "other_ownership_document": "property_ownership",
    "uae_emirates_id": "identity",
    "passport": "identity",
    "other_identity_document": "identity",
    "dubai_property_map": "property_information",
    "site_plan": "property_information",
    "plot_plan": "property_information",
    "property_information_document": "property_information",
    "mortgage_liability_letter": "financial_and_transaction",
    "mortgage_release_letter": "financial_and_transaction",
    "mortgage_statement": "financial_and_transaction",
    "developer_noc": "financial_and_transaction",
    "other_transaction_document": "financial_and_transaction",
    "building_permit": "building_and_approval",
    "approved_building_plan": "building_and_approval",
    "building_completion_certificate": "building_and_approval",
    "occupancy_certificate": "building_and_approval",
    "building_approval_document": "building_and_approval",
    "utility_bill": "other",
    "property_tax_fee_document": "other",
    "unknown": "other",
    "unreadable": "other",
    "unsupported_file": "other",
}

_SAFE_DOC_ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_\-:.]{0,127}$")
_MIME_TYPE_RE = re.compile(r"^[a-z0-9][a-z0-9!#$&^_.+-]{0,63}/[a-z0-9][a-z0-9!#$&^_.+-]{0,127}$")
_CONTROL_CHAR_RE = re.compile(r"[\x00-\x1f\x7f]")


class OCRMetadata(BaseModel):
    """Optional metadata supplied by an upstream OCR or document extraction service."""

    model_config = ConfigDict(str_strip_whitespace=True, extra="forbid")

    is_scanned: Optional[bool] = None
    ocr_engine: Optional[str] = Field(default=None, max_length=64)
    ocr_confidence: Optional[float] = Field(default=None, ge=0.0, le=1.0)
    page_count: Optional[int] = Field(default=None, ge=1, le=5000)
    language: Optional[str] = Field(default=None, max_length=32)


class DocumentClassificationInput(BaseModel):
    """Validated input contract for the Dubai Document Classification Agent.

    Note: `header_bytes` is optional for backward-compatible text-only callers,
    but future file upload / OCR ingestion services must require and forward the
    leading file bytes (up to 64 bytes) for magic-byte verification.
    """

    model_config = ConfigDict(str_strip_whitespace=True)

    document_id: str = Field(..., min_length=1, max_length=128)
    original_filename: str = Field(..., min_length=1, max_length=255)
    file_extension: str = Field(..., min_length=1, max_length=20)
    mime_type: str = Field(..., min_length=3, max_length=192)
    file_size_bytes: int = Field(..., ge=0)
    extracted_text: str = Field(default="")
    header_bytes: Optional[bytes] = Field(default=None, max_length=64)
    ocr_metadata: Optional[OCRMetadata] = None
    declared_jurisdiction: Optional[str] = Field(default=None, max_length=100)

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

    @field_validator("declared_jurisdiction", mode="before")
    @classmethod
    def _blank_jurisdiction_to_none(cls, value: Optional[str]) -> Optional[str]:
        if value is None:
            return None
        if isinstance(value, str):
            stripped = value.strip()
            return stripped or None
        return value


class DocumentClassificationLLMOutput(BaseModel):
    """Structured output returned directly by the LLM before deterministic policy enforcement."""

    model_config = ConfigDict(str_strip_whitespace=True)

    document_type: DocumentType
    document_category: DocumentCategory
    jurisdiction: JurisdictionStatus
    confidence_score: float = Field(..., ge=0.0, le=1.0)
    detected_indicators: list[str] = Field(default_factory=list)
    issuing_authority_indicators: list[str] = Field(default_factory=list)
    document_source_format: DocumentSourceFormat = "unknown"
    document_quality: DocumentQuality = "readable"
    classification_reason: str = Field(..., min_length=1)
    limitations: list[str] = Field(default_factory=list)


class DocumentClassificationOutput(BaseModel):
    """Final machine-readable output contract for Dubai document classification."""

    model_config = ConfigDict(str_strip_whitespace=True)

    document_id: str = Field(..., min_length=1)
    document_type: DocumentType
    document_category: DocumentCategory
    jurisdiction: JurisdictionStatus
    confidence_score: float = Field(..., ge=0.0, le=1.0)
    classification_status: ClassificationStatus
    detected_indicators: list[str] = Field(default_factory=list)
    issuing_authority_indicators: list[str] = Field(default_factory=list)
    document_source_format: DocumentSourceFormat = "unknown"
    document_quality: DocumentQuality
    potential_security_flags: list[str] = Field(default_factory=list)
    requires_human_review: bool
    classification_reason: str = Field(..., min_length=1)
    limitations: list[str] = Field(default_factory=list)
    authenticity_verified: Literal[False] = False
    legal_ownership_verified: Literal[False] = False

    @field_validator("detected_indicators", "issuing_authority_indicators", "potential_security_flags", "limitations")
    @classmethod
    def _clean_string_list(cls, values: list[str]) -> list[str]:
        return [str(v).strip() for v in values if str(v).strip()]
