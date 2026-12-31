"""PROPVERSE AI — Agent 4: Document Cross-Verification Agent.

Compares structured OCR and classification data across multiple submitted property
documents to detect matches, formatting variations, uncertain comparisons, and
contradictions across identity, property identifiers, locations, areas, dates,
financial values, and role-aware ownership fields.

Notice: Cross-verification is NOT authenticity or DLD/ICP legal verification.
"""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor, TimeoutError as FutureTimeoutError
from dataclasses import dataclass, field
from datetime import date, datetime, timezone
from decimal import Decimal, InvalidOperation
import hashlib
import logging
import math
import re
from typing import Any, Mapping, Optional, Sequence
import unicodedata

from pydantic import ValidationError

from agents.document_verification.classification_agent import (
    detect_prompt_injection,
    redact_sensitive_information,
)
from agents.document_verification.completeness_agent import (
    _hash_reference,
    _parse_expiry_date,
    _safe_redact,
)
from agents.llm_config import (
    create_groq_llm,
    invoke_structured_with_json_mode_fallback,
)
from prompts.document_cross_verification_prompt import (
    build_cross_verification_assistance_messages,
)
from schemas.document_completeness_schema import (
    DateFormatPreference,
    DuplicateDocumentGroup,
)
from schemas.document_cross_verification_schema import (
    ComparisonCategory,
    ComparisonEvidenceReference,
    ComparisonStatus,
    CrossVerificationConfiguration,
    CrossVerificationConfigurationError,
    CrossVerificationDocumentInput,
    CrossVerificationErrorDetail,
    CrossVerificationFinding,
    CrossVerificationInputError,
    CrossVerificationInsufficientEvidenceError,
    CrossVerificationLLMAssistanceOutput,
    CrossVerificationLLMError,
    CrossVerificationOutputValidationError,
    CrossVerificationResourceLimitError,
    CrossVerificationScore,
    CrossVerificationSummary,
    CrossVerificationTimeoutError,
    CrossVerificationWarning,
    CurrencyConversionRate,
    DEFAULT_AREA_TOLERANCE_RATIO,
    DEFAULT_FINANCIAL_TOLERANCE_RATIO,
    DocumentCrossVerificationError,
    DocumentCrossVerificationInput,
    DocumentCrossVerificationOutput,
    FieldComparisonRule,
    InvalidComparisonValueError,
    MAX_CV_EXTRACTED_TEXT_CHARS,
    MAX_SUBMITTED_DOCUMENTS,
    MismatchSeverity,
    OverallCrossVerificationStatus,
    UnsupportedComparisonFieldError,
)
from schemas.document_schema import DocumentType
from schemas.ocr_schema import OCRExtractedField, OCRProcessingStatus

logger = logging.getLogger(__name__)

_SQM_TO_SQFT = Decimal("10.763910416709722")
_SQFT_TO_SQM = Decimal("0.09290304")

_ARABIC_DIACRITICS_RE = re.compile(r"[\u064B-\u065F\u0670\u0640]")
_ARABIC_CHAR_RE = re.compile(r"[\u0600-\u06FF\u0750-\u077F\u08A0-\u08FF]")
_LATIN_CHAR_RE = re.compile(r"[A-Za-z]")
_MULTI_SPACE_RE = re.compile(r"\s+")
_AREA_NUM_UNIT_RE = re.compile(
    r"^\s*([+-]?(?:[0-9][0-9,]*\.?[0-9]*|\.[0-9]+)|[Nn][Aa][Nn]|[Ii][Nn][Ff](?:[Ii][Nn][Ii][Tt][Yy])?)\s*([A-Za-z0-9²\.\s]*?)\s*$"
)
_FINANCIAL_NUM_RE = re.compile(
    r"^\s*(?:([A-Za-z]{3}|د\.إ|\$|€|£)\s*)?([+-]?(?:[0-9][0-9,]*\.?[0-9]*|\.[0-9]+)|[Nn][Aa][Nn]|[Ii][Nn][Ff](?:[Ii][Nn][Ii][Tt][Yy])?)(?:\s*([A-Za-z]{3}))?\s*$"
)
_SHARE_PCT_RE = re.compile(
    r"^\s*([0-9][0-9,]*\.?[0-9]*)\s*(%?)\s*$"
)

_AREA_UNIT_ALIASES: dict[str, str] = {
    "sqft": "sqft",
    "sq ft": "sqft",
    "sq.ft": "sqft",
    "sq. ft": "sqft",
    "ft2": "sqft",
    "ft²": "sqft",
    "square feet": "sqft",
    "square foot": "sqft",
    "sqm": "sqm",
    "sq m": "sqm",
    "sq.m": "sqm",
    "sq. m": "sqm",
    "m2": "sqm",
    "m²": "sqm",
    "square meter": "sqm",
    "square meters": "sqm",
    "square metre": "sqm",
    "square metres": "sqm",
}

_CURRENCY_SYMBOL_MAP: dict[str, str] = {
    "د.إ": "AED",
    "$": "USD",
    "€": "EUR",
    "£": "GBP",
}

_SUPPORTED_COMPARISON_STATUSES_SCORED: frozenset[ComparisonStatus] = frozenset(
    {
        "exact_match",
        "normalized_match",
        "formatting_variation",
        "mismatch",
        "uncertain",
        "requires_human_review",
    }
)

_STATUS_SCORE_WEIGHT: dict[ComparisonStatus, float] = {
    "exact_match": 1.0,
    "normalized_match": 1.0,
    "formatting_variation": 0.90,
    "uncertain": 0.35,
    "requires_human_review": 0.25,
    "mismatch": 0.0,
}

_IDENTITY_DOC_TYPES: frozenset[DocumentType] = frozenset(
    {"uae_emirates_id", "passport", "other_identity_document"}
)
_PROPERTY_DOC_TYPES: frozenset[DocumentType] = frozenset(
    {
        "dld_electronic_title_deed",
        "oqood_certificate",
        "property_ownership_certificate",
        "other_ownership_document",
        "dubai_property_map",
        "site_plan",
        "plot_plan",
        "property_information_document",
        "mortgage_liability_letter",
        "mortgage_release_letter",
        "mortgage_statement",
        "developer_noc",
        "other_transaction_document",
        "building_permit",
        "approved_building_plan",
        "building_completion_certificate",
        "occupancy_certificate",
        "building_approval_document",
        "utility_bill",
        "property_tax_fee_document",
    }
)
_GENERIC_LOCATION_STOPWORDS: frozenset[str] = frozenset(
    {"dubai", "uae", "al", "abu", "dhabi", "city", "district", "area", "emirates"}
)
_OWNERSHIP_DOC_TYPES: frozenset[DocumentType] = frozenset(
    {
        "dld_electronic_title_deed",
        "oqood_certificate",
        "property_ownership_certificate",
        "other_ownership_document",
    }
)
_FINANCIAL_DOC_TYPES: frozenset[DocumentType] = frozenset(
    {
        "mortgage_liability_letter",
        "mortgage_release_letter",
        "mortgage_statement",
        "developer_noc",
        "other_transaction_document",
        "oqood_certificate",
        "dld_electronic_title_deed",
    }
)


# ---------------------------------------------------------------------------
# Deterministic Normalization Functions (Publicly Reusable & Tested)
# ---------------------------------------------------------------------------

def normalize_unicode_and_whitespace(value: str) -> str:
    """Apply NFKC Unicode normalization and collapse whitespace cleanly."""
    cleaned = unicodedata.normalize("NFKC", value or "")
    return _MULTI_SPACE_RE.sub(" ", cleaned).strip()


def _normalize_arabic_letters(text: str) -> str:
    """Normalize Arabic character variants ONLY when explicitly configured."""
    out = _ARABIC_DIACRITICS_RE.sub("", text)
    out = (
        out.replace("أ", "ا")
        .replace("إ", "ا")
        .replace("آ", "ا")
        .replace("ى", "ي")
        .replace("ة", "ه")
    )
    return out


def normalize_person_name(
    value: str,
    *,
    enable_arabic_letter_normalization: bool = False,
) -> str:
    """Normalize person/entity name whitespace, punctuation dots, and case safely."""
    base = normalize_unicode_and_whitespace(value)
    if enable_arabic_letter_normalization:
        base = _normalize_arabic_letters(base)
    # Remove periods after initials/titles while keeping letter tokens intact
    base = re.sub(r"\.(?=\s|$)", "", base)
    base = _MULTI_SPACE_RE.sub(" ", base).strip()
    return base.casefold()


def normalize_identity_number(value: str) -> str:
    """Normalize Emirates ID or passport separator formatting without deleting characters."""
    base = normalize_unicode_and_whitespace(value).upper()
    return re.sub(r"[-.\s_]+", "", base)


def normalize_property_reference(value: str) -> str:
    """Normalize property/deed/plot/unit references without dropping meaningful prefix characters."""
    base = normalize_unicode_and_whitespace(value).upper()
    return re.sub(r"[\s\-_]+", "", base)


def normalize_location_name(
    value: str,
    *,
    aliases: Optional[Mapping[str, str]] = None,
    enable_arabic_letter_normalization: bool = False,
) -> tuple[str, bool]:
    """Normalize location/building/developer name and resolve explicitly configured aliases."""
    base = normalize_unicode_and_whitespace(value)
    if enable_arabic_letter_normalization:
        base = _normalize_arabic_letters(base)
    base = re.sub(r"[,;]+", " ", base)
    base = _MULTI_SPACE_RE.sub(" ", base).strip().casefold()
    if aliases and base in aliases:
        target = normalize_unicode_and_whitespace(aliases[base]).casefold()
        return target, True
    return base, False


def normalize_area_measurement(
    raw_value: str,
    explicit_unit: Optional[str] = None,
    *,
    reject_unsupported_units: bool = True,
) -> tuple[Decimal, str]:
    """Parse property area decimal value and canonical unit (`sqft` or `sqm`)."""
    cleaned = normalize_unicode_and_whitespace(raw_value)
    m = _AREA_NUM_UNIT_RE.match(cleaned)
    if not m:
        raise InvalidComparisonValueError("Area measurement cannot be parsed as a valid decimal number.")

    num_str = m.group(1).replace(",", "")
    if num_str.lower() in ("nan", "inf", "+inf", "-inf", "infinity", "+infinity", "-infinity"):
        raise InvalidComparisonValueError("Area measurement cannot be NaN or Infinity.")
    try:
        dec_val = Decimal(num_str)
    except InvalidOperation as exc:
        raise InvalidComparisonValueError("Area measurement is not a valid decimal.") from exc

    if not dec_val.is_finite() or dec_val <= 0:
        raise InvalidComparisonValueError("Area measurement must be a positive finite decimal.")

    unit_raw = (m.group(2) or explicit_unit or "").strip().lower()
    if not unit_raw:
        if reject_unsupported_units:
            raise InvalidComparisonValueError("Area measurement unit is missing or unspecified.")
        return dec_val, "unknown"

    unit_key = _MULTI_SPACE_RE.sub(" ", unit_raw.rstrip("."))
    canonical = _AREA_UNIT_ALIASES.get(unit_key)
    if canonical is None:
        if reject_unsupported_units:
            raise InvalidComparisonValueError(f"Unsupported area unit '{unit_raw}'.")
        return dec_val, unit_key
    return dec_val, canonical


def normalize_date_value(
    raw_value: str,
    *,
    date_format_preference: DateFormatPreference = "strict_unambiguous",
) -> tuple[Optional[date], Optional[str]]:
    """Reuse Agent 3 unambiguous date parser for consistent date handling."""
    cleaned = normalize_unicode_and_whitespace(raw_value)
    return _parse_expiry_date(cleaned, date_format_preference)


def normalize_currency_code(raw_value: Optional[str]) -> Optional[str]:
    """Normalize ISO 4217 3-letter currency code or known symbol."""
    if not raw_value:
        return None
    cleaned = normalize_unicode_and_whitespace(raw_value)
    if cleaned in _CURRENCY_SYMBOL_MAP:
        return _CURRENCY_SYMBOL_MAP[cleaned]
    up = cleaned.upper()
    if len(up) == 3 and up.isalpha():
        return up
    return None


def normalize_financial_amount(
    raw_value: str,
    explicit_currency: Optional[str] = None,
) -> tuple[Decimal, Optional[str]]:
    """Parse decimal financial amount and optional currency safely."""
    cleaned = normalize_unicode_and_whitespace(raw_value)
    m = _FINANCIAL_NUM_RE.match(cleaned)
    if not m:
        raise InvalidComparisonValueError("Financial amount cannot be parsed cleanly.")
    prefix_curr, num_str, suffix_curr = m.group(1), m.group(2).replace(",", ""), m.group(3)
    if num_str.lower() in ("nan", "inf", "+inf", "-inf", "infinity", "+infinity", "-infinity"):
        raise InvalidComparisonValueError("Financial amount cannot be NaN or Infinity.")
    try:
        amount = Decimal(num_str)
    except InvalidOperation as exc:
        raise InvalidComparisonValueError("Financial amount is not a valid decimal.") from exc
    if not amount.is_finite() or amount < 0:
        raise InvalidComparisonValueError("Financial amount must be finite and non-negative.")

    curr = normalize_currency_code(prefix_curr or suffix_curr or explicit_currency)
    return amount, curr


def normalize_ownership_share(raw_value: str) -> Decimal:
    """Normalize ownership percentage (e.g., `50%`, `50.0`) as Decimal percentage [0..100]."""
    cleaned = normalize_unicode_and_whitespace(raw_value)
    m = _SHARE_PCT_RE.match(cleaned)
    if not m:
        raise InvalidComparisonValueError("Ownership share cannot be parsed as percentage.")
    try:
        val = Decimal(m.group(1).replace(",", ""))
    except InvalidOperation as exc:
        raise InvalidComparisonValueError("Ownership share decimal invalid.") from exc
    if not val.is_finite() or val <= 0 or val > Decimal("100"):
        raise InvalidComparisonValueError("Ownership share must be in (0, 100].")
    return val.normalize()


def _mask_sensitive_value(value: str, *, sensitive_pii: bool) -> str:
    """Mask PII values cleanly so full identifiers never appear in evidence or logs."""
    redacted = _safe_redact(value)
    if redacted != value:
        return redacted
    if sensitive_pii:
        compact = value.strip()
        if len(compact) <= 4:
            return "****"
        return f"{compact[:2]}{'*' * max(3, len(compact) - 4)}{compact[-2:]}"
    return redacted


# ---------------------------------------------------------------------------
# Configurable Comparison Rule Templates
# ---------------------------------------------------------------------------

def get_default_cross_verification_rules(
    *,
    config: Optional[CrossVerificationConfiguration] = None,
) -> list[FieldComparisonRule]:
    """Return default deterministic field rules across all 7 comparison categories."""
    cfg = config or CrossVerificationConfiguration()
    arabic_norm = cfg.allow_arabic_letter_normalization
    return [
        # A. Identity
        FieldComparisonRule(
            field_name="identity_number",
            comparison_group="identity",
            applicable_document_types=list(_IDENTITY_DOC_TYPES),
            normalization_strategy="identity_number",
            comparison_strategy="normalized_exact",
            severity_if_mismatch="critical",
            sensitive_pii=True,
            weight=1.5,
        ),
        FieldComparisonRule(
            field_name="passport_number",
            comparison_group="identity",
            applicable_document_types=list(_IDENTITY_DOC_TYPES),
            normalization_strategy="identity_number",
            comparison_strategy="normalized_exact",
            severity_if_mismatch="critical",
            sensitive_pii=True,
            weight=1.5,
        ),
        FieldComparisonRule(
            field_name="full_name",
            comparison_group="identity",
            normalization_strategy="identity_name",
            comparison_strategy="normalized_exact",
            severity_if_mismatch="high",
            enable_arabic_letter_normalization=arabic_norm,
            weight=1.2,
        ),
        FieldComparisonRule(
            field_name="nationality",
            comparison_group="identity",
            applicable_document_types=list(_IDENTITY_DOC_TYPES),
            normalization_strategy="whitespace_case",
            comparison_strategy="normalized_exact",
            severity_if_mismatch="high",
            weight=1.0,
        ),
        FieldComparisonRule(
            field_name="date_of_birth",
            comparison_group="identity",
            applicable_document_types=list(_IDENTITY_DOC_TYPES),
            normalization_strategy="date_iso",
            comparison_strategy="date_exact",
            severity_if_mismatch="critical",
            sensitive_pii=True,
            weight=1.5,
        ),
        FieldComparisonRule(
            field_name="gender",
            comparison_group="identity",
            applicable_document_types=list(_IDENTITY_DOC_TYPES),
            normalization_strategy="whitespace_case",
            comparison_strategy="normalized_exact",
            severity_if_mismatch="high",
            weight=0.8,
        ),
        # B. Property Identifiers
        FieldComparisonRule(
            field_name="title_deed_number",
            comparison_group="property_identifier",
            applicable_document_types=list(_PROPERTY_DOC_TYPES),
            normalization_strategy="property_reference",
            comparison_strategy="normalized_exact",
            severity_if_mismatch="critical",
            weight=1.5,
        ),
        FieldComparisonRule(
            field_name="oqood_reference",
            comparison_group="property_identifier",
            applicable_document_types=list(_PROPERTY_DOC_TYPES),
            normalization_strategy="property_reference",
            comparison_strategy="normalized_exact",
            severity_if_mismatch="critical",
            weight=1.5,
        ),
        FieldComparisonRule(
            field_name="dld_reference",
            comparison_group="property_identifier",
            applicable_document_types=list(_PROPERTY_DOC_TYPES),
            normalization_strategy="property_reference",
            comparison_strategy="normalized_exact",
            severity_if_mismatch="high",
            weight=1.2,
        ),
        FieldComparisonRule(
            field_name="plot_number",
            comparison_group="property_identifier",
            applicable_document_types=list(_PROPERTY_DOC_TYPES),
            normalization_strategy="property_reference",
            comparison_strategy="normalized_exact",
            severity_if_mismatch="high",
            weight=1.2,
        ),
        FieldComparisonRule(
            field_name="land_number",
            comparison_group="property_identifier",
            applicable_document_types=list(_PROPERTY_DOC_TYPES),
            normalization_strategy="property_reference",
            comparison_strategy="normalized_exact",
            severity_if_mismatch="high",
            weight=1.0,
        ),
        FieldComparisonRule(
            field_name="unit_number",
            comparison_group="property_identifier",
            applicable_document_types=list(_PROPERTY_DOC_TYPES),
            normalization_strategy="property_reference",
            comparison_strategy="normalized_exact",
            severity_if_mismatch="high",
            weight=1.2,
        ),
        FieldComparisonRule(
            field_name="property_number",
            comparison_group="property_identifier",
            applicable_document_types=list(_PROPERTY_DOC_TYPES),
            normalization_strategy="property_reference",
            comparison_strategy="normalized_exact",
            severity_if_mismatch="high",
            weight=1.1,
        ),
        # C. Property Location
        FieldComparisonRule(
            field_name="community",
            comparison_group="property_location",
            applicable_document_types=list(_PROPERTY_DOC_TYPES),
            normalization_strategy="location_alias",
            comparison_strategy="alias_aware",
            severity_if_mismatch="high",
            enable_arabic_letter_normalization=arabic_norm,
            weight=1.0,
        ),
        FieldComparisonRule(
            field_name="building_name",
            comparison_group="property_location",
            applicable_document_types=list(_PROPERTY_DOC_TYPES),
            normalization_strategy="location_alias",
            comparison_strategy="alias_aware",
            severity_if_mismatch="high",
            enable_arabic_letter_normalization=arabic_norm,
            weight=1.0,
        ),
        FieldComparisonRule(
            field_name="project_name",
            comparison_group="property_location",
            applicable_document_types=list(_PROPERTY_DOC_TYPES),
            normalization_strategy="location_alias",
            comparison_strategy="alias_aware",
            severity_if_mismatch="high",
            enable_arabic_letter_normalization=arabic_norm,
            weight=1.0,
        ),
        FieldComparisonRule(
            field_name="developer_name",
            comparison_group="property_location",
            applicable_document_types=list(_PROPERTY_DOC_TYPES),
            normalization_strategy="location_alias",
            comparison_strategy="alias_aware",
            severity_if_mismatch="medium",
            enable_arabic_letter_normalization=arabic_norm,
            weight=0.9,
        ),
        FieldComparisonRule(
            field_name="municipality_reference",
            comparison_group="property_location",
            applicable_document_types=list(_PROPERTY_DOC_TYPES),
            normalization_strategy="property_reference",
            comparison_strategy="normalized_exact",
            severity_if_mismatch="medium",
            weight=0.8,
        ),
        # D. Property Area (distinct fields never conflated)
        FieldComparisonRule(
            field_name="property_area",
            comparison_group="property_area",
            applicable_document_types=list(_PROPERTY_DOC_TYPES),
            normalization_strategy="area_measurement",
            comparison_strategy="area_conversion",
            tolerance=cfg.area_tolerance_ratio,
            unit_conversion_policy="sqft_sqm_enabled",
            severity_if_mismatch="high",
            weight=1.2,
        ),
        FieldComparisonRule(
            field_name="plot_area",
            comparison_group="property_area",
            applicable_document_types=list(_PROPERTY_DOC_TYPES),
            normalization_strategy="area_measurement",
            comparison_strategy="area_conversion",
            tolerance=cfg.area_tolerance_ratio,
            unit_conversion_policy="sqft_sqm_enabled",
            severity_if_mismatch="high",
            weight=1.1,
        ),
        FieldComparisonRule(
            field_name="built_up_area",
            comparison_group="property_area",
            applicable_document_types=list(_PROPERTY_DOC_TYPES),
            normalization_strategy="area_measurement",
            comparison_strategy="area_conversion",
            tolerance=cfg.area_tolerance_ratio,
            unit_conversion_policy="sqft_sqm_enabled",
            severity_if_mismatch="high",
            weight=1.0,
        ),
        # E. Dates (same document type compared strictly unless configured otherwise)
        FieldComparisonRule(
            field_name="issue_date",
            comparison_group="date",
            normalization_strategy="date_iso",
            comparison_strategy="date_exact",
            severity_if_mismatch="high",
            same_document_type_only=True,
            weight=0.8,
        ),
        FieldComparisonRule(
            field_name="expiry_date",
            comparison_group="date",
            normalization_strategy="date_iso",
            comparison_strategy="date_exact",
            severity_if_mismatch="high",
            same_document_type_only=True,
            weight=0.9,
        ),
        FieldComparisonRule(
            field_name="registration_date",
            comparison_group="date",
            normalization_strategy="date_iso",
            comparison_strategy="date_exact",
            severity_if_mismatch="high",
            same_document_type_only=True,
            weight=0.9,
        ),
        FieldComparisonRule(
            field_name="contract_date",
            comparison_group="date",
            normalization_strategy="date_iso",
            comparison_strategy="date_exact",
            severity_if_mismatch="high",
            same_document_type_only=True,
            weight=0.8,
        ),
        # F. Financial (concepts kept separate)
        FieldComparisonRule(
            field_name="purchase_value",
            comparison_group="financial",
            applicable_document_types=list(_FINANCIAL_DOC_TYPES),
            normalization_strategy="financial_decimal",
            comparison_strategy="numeric_tolerance",
            tolerance=cfg.financial_tolerance_ratio,
            severity_if_mismatch="high",
            weight=1.2,
        ),
        FieldComparisonRule(
            field_name="outstanding_liability",
            comparison_group="financial",
            applicable_document_types=list(_FINANCIAL_DOC_TYPES),
            normalization_strategy="financial_decimal",
            comparison_strategy="numeric_tolerance",
            tolerance=cfg.financial_tolerance_ratio,
            severity_if_mismatch="high",
            weight=1.1,
        ),
        # G. Role-Aware Ownership
        FieldComparisonRule(
            field_name="owner_name",
            comparison_group="ownership",
            normalization_strategy="identity_name",
            comparison_strategy="role_aware_ownership",
            severity_if_mismatch="high",
            enable_arabic_letter_normalization=arabic_norm,
            weight=1.4,
        ),
        FieldComparisonRule(
            field_name="ownership_share",
            comparison_group="ownership",
            applicable_document_types=list(_OWNERSHIP_DOC_TYPES),
            normalization_strategy="ownership_share",
            comparison_strategy="numeric_tolerance",
            severity_if_mismatch="high",
            weight=1.1,
        ),
    ]


# ---------------------------------------------------------------------------
# Internal Document Snapshot & Extraction Utilities
# ---------------------------------------------------------------------------

@dataclass
class _CVDocumentView:
    document_id: str
    document_type: DocumentType
    owner_role: Optional[str]
    trusted_source: str
    ocr_confidence: Optional[float]
    classification_confidence: Optional[float]
    ocr_status: Optional[OCRProcessingStatus]
    ocr_quality: Optional[str]
    sha256_checksum: Optional[str]
    fields: dict[str, OCRExtractedField]
    redacted_text: str
    security_flags: list[str] = field(default_factory=list)
    human_review_required: bool = False
    is_usable: bool = True


def _map_cv_validation_error(exc: ValidationError) -> DocumentCrossVerificationError:
    for err in exc.errors():
        loc = ".".join(str(p) for p in err.get("loc", ()))
        msg = str(err.get("msg", ""))
        low = msg.lower()
        if "comparison_configuration" in loc or "field_rules" in loc:
            return CrossVerificationConfigurationError(f"Invalid cross-verification configuration: {msg}")
        if any(tok in low for tok in ("exceeds", "max_length", "too_long", "ceiling")):
            return CrossVerificationResourceLimitError(f"Resource limit exceeded: {msg}")
        if any(tok in low for tok in ("nan", "infinity", "finite")):
            return InvalidComparisonValueError(f"Invalid numeric value: {msg}")
    return CrossVerificationInputError("Invalid DocumentCrossVerificationInput payload.")


def _validate_and_coerce_cv_input(
    input_data: DocumentCrossVerificationInput | Mapping[str, Any],
) -> DocumentCrossVerificationInput:
    if isinstance(input_data, DocumentCrossVerificationInput):
        return input_data
    if isinstance(input_data, Mapping):
        if "evaluation_date" not in input_data or input_data.get("evaluation_date") is None:
            raise CrossVerificationInputError("Missing required `evaluation_date` for deterministic comparison.")
        try:
            return DocumentCrossVerificationInput.model_validate(input_data)
        except ValidationError as exc:
            raise _map_cv_validation_error(exc) from exc
    raise CrossVerificationInputError("DocumentCrossVerificationInput or mapping payload is required.")


def _build_document_view(
    doc: CrossVerificationDocumentInput,
    *,
    config: CrossVerificationConfiguration,
) -> tuple[_CVDocumentView, list[CrossVerificationWarning]]:
    warnings: list[CrossVerificationWarning] = []
    sec_flags: list[str] = []
    human_review = False

    clf = doc.classification_result
    if clf is None and doc.ocr_result is not None:
        clf = doc.ocr_result.classification_result

    resolved_type: DocumentType = doc.document_type or (clf.document_type if clf else "unknown")
    clf_conf: Optional[float] = doc.classification_confidence
    if clf_conf is None and clf is not None:
        clf_conf = float(clf.confidence_score)

    ocr_status = doc.ocr_status
    ocr_quality = doc.ocr_quality
    ocr_conf = doc.extraction_confidence
    sha_sum = doc.sha256_checksum
    raw_text = doc.extracted_text

    if doc.ocr_result is not None:
        ocr_status = ocr_status or doc.ocr_result.processing_status
        ocr_quality = ocr_quality or doc.ocr_result.quality_assessment.overall_quality
        if ocr_conf is None:
            ocr_conf = doc.ocr_result.quality_assessment.average_confidence
        if raw_text is None:
            raw_text = doc.ocr_result.combined_text
        if not sha_sum:
            sha_sum = doc.ocr_result.document_metadata.sha256_checksum
        for f in doc.ocr_result.security_assessment.security_flags:
            if f not in sec_flags:
                sec_flags.append(f)
        if doc.ocr_result.requires_human_review:
            human_review = True

    if raw_text and len(raw_text) > MAX_CV_EXTRACTED_TEXT_CHARS:
        raise CrossVerificationResourceLimitError(
            f"Document '{doc.document_id}' extracted_text exceeds ceiling."
        )

    if doc.original_filename and detect_prompt_injection(doc.original_filename):
        sec_flags.append("prompt_injection_suspected")
        human_review = True

    redacted_text = ""
    if raw_text:
        if detect_prompt_injection(raw_text):
            if "prompt_injection_suspected" not in sec_flags:
                sec_flags.append("prompt_injection_suspected")
            human_review = True
        redacted_text = _safe_redact(raw_text)

    for v in doc.document_metadata.values():
        if isinstance(v, str) and detect_prompt_injection(v):
            if "prompt_injection_suspected" not in sec_flags:
                sec_flags.append("prompt_injection_suspected")
            human_review = True

    fields_map: dict[str, OCRExtractedField] = {}
    if doc.ocr_result is not None:
        for item in doc.ocr_result.extracted_fields:
            fields_map.setdefault(item.field_name, item)
    for item in doc.extracted_fields:
        fields_map[item.field_name] = item

    # Determine usability for authoritative comparisons
    is_usable = True
    if doc.processing_status == "failed" or ocr_status in ("failed", "unreadable") or ocr_quality == "unreadable":
        is_usable = False
        human_review = True
        warnings.append(
            CrossVerificationWarning(
                code="LOW_QUALITY_OR_FAILED_OCR",
                message=f"Document '{doc.document_id}' has failed or unreadable OCR and is excluded from confident matches.",
                related_document_id=doc.document_id,
            )
        )
    elif resolved_type in ("unknown", "unreadable", "unsupported_file"):
        is_usable = False
        human_review = True
    elif clf is not None and clf.classification_status in ("uncertain", "unknown", "unreadable", "unsupported"):
        is_usable = False
        human_review = True
    elif clf_conf is not None and clf_conf < config.min_classification_confidence:
        is_usable = False
        human_review = True
        warnings.append(
            CrossVerificationWarning(
                code="LOW_CLASSIFICATION_CONFIDENCE",
                message=f"Document '{doc.document_id}' classification confidence ({clf_conf:.2f}) is below threshold.",
                related_document_id=doc.document_id,
            )
        )

    if ocr_conf is not None and ocr_conf < config.min_ocr_confidence:
        human_review = True
        warnings.append(
            CrossVerificationWarning(
                code="LOW_OCR_CONFIDENCE",
                message=f"Document '{doc.document_id}' OCR confidence ({ocr_conf:.2f}) is below {config.min_ocr_confidence:.2f}; comparison flagged for review.",
                related_document_id=doc.document_id,
            )
        )

    if doc.trusted_source_designation == "client_untrusted":
        if "untrusted_source_classification" not in sec_flags:
            sec_flags.append("untrusted_source_classification")
        human_review = True

    return (
        _CVDocumentView(
            document_id=doc.document_id,
            document_type=resolved_type,
            owner_role=doc.owner_role,
            trusted_source=doc.trusted_source_designation,
            ocr_confidence=ocr_conf,
            classification_confidence=clf_conf,
            ocr_status=ocr_status,
            ocr_quality=ocr_quality,
            sha256_checksum=sha_sum,
            fields=fields_map,
            redacted_text=redacted_text,
            security_flags=sec_flags,
            human_review_required=human_review,
            is_usable=is_usable,
        ),
        warnings,
    )


# ---------------------------------------------------------------------------
# Duplicate Reference Check (Reusing Safe Hash Fingerprints)
# ---------------------------------------------------------------------------

def _detect_cross_doc_duplicates(
    views: Sequence[_CVDocumentView],
) -> tuple[list[DuplicateDocumentGroup], list[CrossVerificationWarning]]:
    groups: list[DuplicateDocumentGroup] = []
    warnings: list[CrossVerificationWarning] = []
    seen_hashes: dict[str, _CVDocumentView] = {}
    seen_doc_ids: dict[str, _CVDocumentView] = {}
    seen_refs: dict[tuple[str, str, str], _CVDocumentView] = {}

    ref_fields = (
        "title_deed_number",
        "oqood_reference",
        "dld_reference",
        "identity_number",
        "passport_number",
    )

    for v in views:
        if v.document_id in seen_doc_ids:
            prim = seen_doc_ids[v.document_id]
            groups.append(
                DuplicateDocumentGroup(
                    group_id=f"CV-DUP-{len(groups) + 1}",
                    document_ids=[prim.document_id, v.document_id],
                    primary_document_id=prim.document_id,
                    duplicate_document_ids=[v.document_id],
                    detection_signal="duplicate_document_id",
                    reason=f"Repeated document_id '{v.document_id}' inside cross-verification input.",
                )
            )
            continue
        seen_doc_ids[v.document_id] = v

        if v.sha256_checksum:
            if v.sha256_checksum in seen_hashes:
                prim = seen_hashes[v.sha256_checksum]
                groups.append(
                    DuplicateDocumentGroup(
                        group_id=f"CV-DUP-{len(groups) + 1}",
                        document_ids=[prim.document_id, v.document_id],
                        primary_document_id=prim.document_id,
                        duplicate_document_ids=[v.document_id],
                        detection_signal="sha256_checksum",
                        reason=f"Documents '{prim.document_id}' and '{v.document_id}' share an identical SHA-256 checksum.",
                    )
                )
                continue
            seen_hashes[v.sha256_checksum] = v

        for rfield in ref_fields:
            fitem = v.fields.get(rfield)
            if fitem is None or v.document_type in ("unknown", "unreadable", "unsupported_file"):
                continue
            raw_val = fitem.normalized_value or fitem.field_value
            if not raw_val:
                continue
            fp = _hash_reference(rfield, raw_val)
            key = (v.document_type, rfield, fp)
            if key in seen_refs and seen_refs[key].document_id != v.document_id:
                prim = seen_refs[key]
                groups.append(
                    DuplicateDocumentGroup(
                        group_id=f"CV-DUP-{len(groups) + 1}",
                        document_ids=[prim.document_id, v.document_id],
                        primary_document_id=prim.document_id,
                        duplicate_document_ids=[v.document_id],
                        detection_signal="repeated_reference",
                        reason=f"Documents '{prim.document_id}' and '{v.document_id}' carry identical {rfield} reference fingerprint (fp:{fp[:8]}).",
                    )
                )
                warnings.append(
                    CrossVerificationWarning(
                        code="REPEATED_DOCUMENT_REFERENCE",
                        message=f"Repeated reference detected for field '{rfield}' across documents.",
                        related_document_id=v.document_id,
                        related_field_name=rfield,
                    )
                )
                break
            seen_refs[key] = v

    return groups, warnings


# ---------------------------------------------------------------------------
# Field Comparison Logic
# ---------------------------------------------------------------------------

def _is_plausible_name_abbreviation(name_a: str, name_b: str) -> bool:
    """Detect non-contradictory abbreviated initials or middle-name omissions safely."""
    toks_a = [t for t in name_a.split() if t]
    toks_b = [t for t in name_b.split() if t]
    if not toks_a or not toks_b:
        return False
    shorter, longer = (toks_a, toks_b) if len(toks_a) <= len(toks_b) else (toks_b, toks_a)
    # Every token in shorter must appear in order or as initial in longer
    j = 0
    matched_tokens = 0
    for s_tok in shorter:
        while j < len(longer):
            l_tok = longer[j]
            j += 1
            if s_tok == l_tok or (len(s_tok) == 1 and l_tok.startswith(s_tok)) or (len(l_tok) == 1 and s_tok.startswith(l_tok)):
                matched_tokens += 1
                break
    return matched_tokens == len(shorter) and len(shorter) >= 1


def _has_cross_script_names(values: Sequence[str]) -> bool:
    has_ara = any(_ARABIC_CHAR_RE.search(v) for v in values)
    has_lat = any(_LATIN_CHAR_RE.search(v) for v in values)
    return has_ara and has_lat


def _find_currency_rate(
    from_curr: str,
    to_curr: str,
    rates: Sequence[CurrencyConversionRate],
) -> Optional[CurrencyConversionRate]:
    for r in rates:
        if r.from_currency == from_curr and r.to_currency == to_curr:
            return r
    return None


def _compare_rule(
    rule: FieldComparisonRule,
    views: Sequence[_CVDocumentView],
    *,
    config: CrossVerificationConfiguration,
    evaluation_date: date,
    finding_idx: int,
) -> tuple[Optional[CrossVerificationFinding], list[CrossVerificationWarning], list[CrossVerificationErrorDetail]]:
    warnings: list[CrossVerificationWarning] = []
    errors: list[CrossVerificationErrorDetail] = []

    candidates: list[tuple[_CVDocumentView, OCRExtractedField]] = []
    role_skipped_notes: list[str] = []

    for v in views:
        if rule.applicable_document_types and v.document_type not in rule.applicable_document_types:
            # Special exception: role-aware ownership also checks identity document `full_name`
            if not (rule.field_name == "owner_name" and v.document_type in _IDENTITY_DOC_TYPES):
                continue

        fitem = v.fields.get(rule.field_name)
        if rule.field_name == "owner_name" and fitem is None and v.document_type in _IDENTITY_DOC_TYPES:
            if v.owner_role in ("buyer", "seller", "borrower", "tenant"):
                role_skipped_notes.append(
                    f"Identity document '{v.document_id}' carries role '{v.owner_role}', not compared as registered owner."
                )
                continue
            fitem = v.fields.get("full_name")

        if fitem is not None and (fitem.field_value or fitem.normalized_value):
            candidates.append((v, fitem))

    if not candidates:
        if not rule.allow_missing:
            return (
                CrossVerificationFinding(
                    finding_id=f"CV-{finding_idx:03d}",
                    comparison_category=rule.comparison_group,
                    field_name=rule.field_name,
                    status="missing_value",
                    severity="medium",
                    comparison_explanation=f"Mandatory comparison field '{rule.field_name}' was not found in submitted documents.",
                    confidence=1.0,
                    human_review_required=True,
                    recommended_action=f"Supply valid '{rule.field_name}' across required documents.",
                    weight=rule.weight,
                ),
                warnings,
                errors,
            )
        return None, warnings, errors

    if len(candidates) == 1:
        if role_skipped_notes:
            v_only, f_only = candidates[0]
            raw_only = f_only.field_value
            masked_only = _mask_sensitive_value(raw_only, sensitive_pii=rule.sensitive_pii)
            return (
                CrossVerificationFinding(
                    finding_id=f"CV-{finding_idx:03d}",
                    comparison_category=rule.comparison_group,
                    field_name=rule.field_name,
                    status="not_applicable",
                    severity="informational",
                    source_document_ids=[v_only.document_id],
                    source_document_types=[v_only.document_type],
                    original_values={v_only.document_id: masked_only},
                    comparison_explanation=" ".join(role_skipped_notes),
                    confidence=1.0,
                    human_review_required=False,
                    recommended_action="No action required; transaction roles are distinct.",
                    weight=rule.weight,
                ),
                warnings,
                errors,
            )
        if not rule.allow_missing or rule.required_sources >= 2 and not rule.allow_missing:
            v_only, f_only = candidates[0]
            return (
                CrossVerificationFinding(
                    finding_id=f"CV-{finding_idx:03d}",
                    comparison_category=rule.comparison_group,
                    field_name=rule.field_name,
                    status="missing_value",
                    severity="medium",
                    source_document_ids=[v_only.document_id],
                    source_document_types=[v_only.document_type],
                    comparison_explanation=f"Field '{rule.field_name}' present in only 1 document; at least {rule.required_sources} sources required.",
                    confidence=0.5,
                    human_review_required=True,
                    recommended_action=f"Obtain corroborating document containing '{rule.field_name}'.",
                    weight=rule.weight,
                ),
                warnings,
                errors,
            )
        return None, warnings, errors

    # If rule requires same_document_type_only (e.g. issue_date / expiry_date across distinct events)
    doc_types_present = {v.document_type for v, _ in candidates}
    if rule.same_document_type_only and len(doc_types_present) > 1:
        evidences = [
            ComparisonEvidenceReference(
                document_id=v.document_id,
                document_type=v.document_type,
                field_name=f.field_name,
                masked_value=_mask_sensitive_value(f.field_value, sensitive_pii=rule.sensitive_pii),
                source_page=f.source_page,
                extraction_confidence=f.confidence_score,
                classification_confidence=v.classification_confidence,
                trusted_source=v.trusted_source,  # type: ignore[arg-type]
            )
            for v, f in candidates
        ]
        return (
            CrossVerificationFinding(
                finding_id=f"CV-{finding_idx:03d}",
                comparison_category=rule.comparison_group,
                field_name=rule.field_name,
                status="not_comparable",
                severity="informational",
                source_document_ids=[v.document_id for v, _ in candidates],
                source_document_types=[v.document_type for v, _ in candidates],
                comparison_explanation=(
                    f"Documents of different types ({', '.join(sorted(doc_types_present))}) represent distinct "
                    f"events and are not assumed to share the same '{rule.field_name}'."
                ),
                confidence=1.0,
                evidence_references=evidences,
                human_review_required=False,
                recommended_action="No action required.",
                weight=rule.weight,
            ),
            warnings,
            errors,
        )

    # Build evidence and normalized entries
    evidences: list[ComparisonEvidenceReference] = []
    orig_masked: dict[str, str] = {}
    norm_map: dict[str, str] = {}
    low_trust_or_quality = any(
        (not v.is_usable)
        or (v.trusted_source == "client_untrusted")
        or (v.ocr_confidence is not None and v.ocr_confidence < config.min_ocr_confidence)
        or (f.confidence_score < config.min_ocr_confidence)
        for v, f in candidates
    )

    raw_values = [f.normalized_value or f.field_value for _, f in candidates]

    # Strategy-specific deterministic comparison
    status: ComparisonStatus
    severity: MismatchSeverity
    explanation: str
    review_req = False
    rec_action = "No action required."
    agreement_conf = 1.0

    strat = rule.normalization_strategy
    if strat == "area_measurement":
        parsed_areas: list[tuple[_CVDocumentView, Decimal, str]] = []
        parse_failed = False
        for v, f in candidates:
            raw_v = f.field_value or f.normalized_value
            unit_field = v.fields.get("area_unit")
            explicit_u = (unit_field.field_value if unit_field else None)
            try:
                dec, unit = normalize_area_measurement(
                    raw_v,
                    explicit_u,
                    reject_unsupported_units=config.reject_unsupported_units,
                )
            except InvalidComparisonValueError as exc:
                parse_failed = True
                errors.append(
                    CrossVerificationErrorDetail(
                        code="INVALID_AREA_VALUE",
                        message=f"Invalid area measurement in '{v.document_id}': {exc}",
                        related_document_id=v.document_id,
                        related_field_name=rule.field_name,
                    )
                )
                status = "not_comparable"
                severity = "medium"
                explanation = f"Could not compare '{rule.field_name}' because area value or unit was invalid."
                review_req = True
                agreement_conf = 0.0
                break
            parsed_areas.append((v, dec, unit))
            norm_map[v.document_id] = f"{dec.normalize()} {unit}"
        if not parse_failed:
            units_seen = {u for _, _, u in parsed_areas}
            if len(units_seen) > 1 and rule.unit_conversion_policy == "strict_no_conversion":
                status = "not_comparable"
                severity = "medium"
                explanation = f"Area units differ ({', '.join(sorted(units_seen))}) under strict no-conversion policy."
                review_req = True
                agreement_conf = 0.5
            else:
                # Convert all to sqft cleanly via Decimal for uniform comparison
                sqft_vals: list[Decimal] = []
                for v, dec, u in parsed_areas:
                    in_sqft = dec * _SQM_TO_SQFT if u == "sqm" else dec
                    sqft_vals.append(in_sqft)
                min_v, max_v = min(sqft_vals), max(sqft_vals)
                rel_diff = (max_v - min_v) / max_v if max_v > 0 else Decimal("0")
                tol = Decimal(str(rule.tolerance))
                if len({f"{d.normalize()}" for d in sqft_vals}) == 1 and len(units_seen) == 1:
                    status = "exact_match"
                    severity = "informational"
                    explanation = f"Property area '{rule.field_name}' matches identically across documents."
                    agreement_conf = 1.0
                elif len(units_seen) > 1 and rel_diff <= Decimal("0.005"):
                    status = "normalized_match"
                    severity = "informational"
                    explanation = "Property area values match across square feet and square metres after unit conversion."
                    agreement_conf = 0.98
                elif rel_diff <= tol:
                    status = "formatting_variation"
                    severity = "low"
                    explanation = f"Property area difference ({float(rel_diff)*100:.2f}%) falls within configured tolerance ({float(tol)*100:.2f}%)."
                    agreement_conf = 0.90
                else:
                    status = "mismatch"
                    severity = rule.severity_if_mismatch
                    explanation = (
                        f"Potential inconsistency detected in '{rule.field_name}': "
                        f"relative difference ({float(rel_diff)*100:.2f}%) exceeds tolerance ({float(tol)*100:.2f}%)."
                    )
                    review_req = True
                    agreement_conf = 0.15
                    rec_action = f"Review architectural/deed measurements for '{rule.field_name}'."

    elif strat == "date_iso":
        parsed_dates: list[tuple[_CVDocumentView, date]] = []
        date_err_code: Optional[str] = None
        for v, f in candidates:
            raw_d = f.normalized_value or f.field_value
            dt, err = normalize_date_value(raw_d, date_format_preference=config.date_format_preference)
            if err is not None or dt is None:
                date_err_code = err
                errors.append(
                    CrossVerificationErrorDetail(
                        code="AMBIGUOUS_OR_INVALID_DATE",
                        message=f"Ambiguous or invalid '{rule.field_name}' in document '{v.document_id}' ({err}).",
                        related_document_id=v.document_id,
                        related_field_name=rule.field_name,
                    )
                )
                break
            parsed_dates.append((v, dt))
            norm_map[v.document_id] = dt.isoformat()

        if date_err_code is not None:
            status = "uncertain"
            severity = "medium"
            explanation = f"Date comparison uncertain due to {date_err_code}."
            review_req = True
            agreement_conf = 0.3
            rec_action = f"Verify explicit calendar date format for '{rule.field_name}'."
        else:
            distinct_dates = {dt for _, dt in parsed_dates}
            if len(distinct_dates) == 1:
                only_dt = next(iter(distinct_dates))
                status = "exact_match" if len(set(raw_values)) == 1 else "normalized_match"
                severity = "informational"
                explanation = f"Date '{rule.field_name}' matches across documents ({only_dt.isoformat()})."
                if rule.field_name == "expiry_date" and only_dt < evaluation_date:
                    warnings.append(
                        CrossVerificationWarning(
                            code="MATCHING_EXPIRED_DATES",
                            message=f"Matching expiry dates ({only_dt.isoformat()}) are before evaluation date {evaluation_date.isoformat()}.",
                            related_field_name=rule.field_name,
                        )
                    )
                    review_req = True
                agreement_conf = 1.0
            else:
                status = "mismatch"
                severity = rule.severity_if_mismatch
                explanation = f"Potential inconsistency detected: '{rule.field_name}' differs across documents of the same type."
                review_req = True
                agreement_conf = 0.1
                rec_action = f"Verify authoritative '{rule.field_name}' across submitted documents."

    elif strat == "financial_decimal":
        parsed_fin: list[tuple[_CVDocumentView, Decimal, Optional[str]]] = []
        fin_err = False
        for v, f in candidates:
            raw_f = f.field_value or f.normalized_value
            c_field = v.fields.get("currency")
            exp_c = c_field.field_value if c_field else None
            try:
                amt, curr = normalize_financial_amount(raw_f, exp_c)
            except InvalidComparisonValueError as exc:
                fin_err = True
                errors.append(
                    CrossVerificationErrorDetail(
                        code="INVALID_FINANCIAL_VALUE",
                        message=f"Invalid numeric financial value in '{v.document_id}': {exc}",
                        related_document_id=v.document_id,
                        related_field_name=rule.field_name,
                    )
                )
                status = "not_comparable"
                severity = "medium"
                explanation = f"Invalid numeric amount for '{rule.field_name}'."
                review_req = True
                agreement_conf = 0.0
                break
            parsed_fin.append((v, amt, curr))
            norm_map[v.document_id] = f"{amt.normalize()} {curr or 'UNSPECIFIED'}"

        if not fin_err:
            currencies = {c for _, _, c in parsed_fin}
            if None in currencies:
                status = "uncertain"
                severity = "medium"
                explanation = f"Currency is missing on one or more '{rule.field_name}' values."
                review_req = True
                agreement_conf = 0.3
                warnings.append(
                    CrossVerificationWarning(
                        code="MISSING_CURRENCY",
                        message=f"Currency unspecified for '{rule.field_name}'.",
                        related_field_name=rule.field_name,
                    )
                )
                rec_action = "Verify currency codes before confirming financial figures."
            elif len(currencies) > 1:
                target_curr = parsed_fin[0][2] or "AED"
                converted_vals: list[Decimal] = []
                conversion_possible = True
                for _, amt, c in parsed_fin:
                    if c == target_curr:
                        converted_vals.append(amt)
                    else:
                        rate_obj = _find_currency_rate(c or "", target_curr, config.currency_conversions)
                        if rate_obj is None:
                            conversion_possible = False
                            break
                        converted_vals.append(amt * Decimal(str(rate_obj.rate)))

                if not conversion_possible:
                    status = "mismatch"
                    severity = rule.severity_if_mismatch
                    explanation = f"Currency mismatch detected for '{rule.field_name}' ({', '.join(sorted(str(x) for x in currencies))}) without configured conversion rate."
                    review_req = True
                    agreement_conf = 0.1
                    rec_action = "Reconcile differing currencies across documents."
                else:
                    min_a, max_a = min(converted_vals), max(converted_vals)
                    rel = (max_a - min_a) / max_a if max_a > 0 else Decimal("0")
                    tol = Decimal(str(rule.tolerance))
                    if rel <= tol:
                        status = "normalized_match"
                        severity = "informational"
                        explanation = f"Financial figures match within tolerance after configured currency conversion to {target_curr}."
                        agreement_conf = 0.95
                    else:
                        status = "mismatch"
                        severity = rule.severity_if_mismatch
                        explanation = f"Potential inconsistency detected in converted '{rule.field_name}' values."
                        review_req = True
                        agreement_conf = 0.15
            else:
                amts = [a for _, a, _ in parsed_fin]
                min_a, max_a = min(amts), max(amts)
                rel = (max_a - min_a) / max_a if max_a > 0 else Decimal("0")
                tol = Decimal(str(rule.tolerance))
                if min_a == max_a:
                    status = "exact_match" if len(set(raw_values)) == 1 else "normalized_match"
                    severity = "informational"
                    explanation = f"Financial field '{rule.field_name}' matches across documents."
                    agreement_conf = 1.0
                elif rel <= tol:
                    status = "formatting_variation"
                    severity = "low"
                    explanation = f"Financial field '{rule.field_name}' is within configured tolerance."
                    agreement_conf = 0.90
                else:
                    status = "mismatch"
                    severity = rule.severity_if_mismatch
                    explanation = f"Potential inconsistency detected in financial field '{rule.field_name}'."
                    review_req = True
                    agreement_conf = 0.1
                    rec_action = f"Reconcile conflicting figures for '{rule.field_name}'."

    elif strat == "ownership_share":
        shares: list[Decimal] = []
        share_err = False
        for v, f in candidates:
            raw_s = f.normalized_value or f.field_value
            try:
                dec_s = normalize_ownership_share(raw_s)
            except InvalidComparisonValueError:
                share_err = True
                status = "not_comparable"
                severity = "medium"
                explanation = "Ownership share could not be parsed cleanly."
                review_req = True
                agreement_conf = 0.0
                break
            shares.append(dec_s)
            norm_map[v.document_id] = f"{dec_s.normalize()}%"
        if not share_err:
            if len(set(shares)) == 1:
                status = "exact_match" if len(set(raw_values)) == 1 else "normalized_match"
                severity = "informational"
                explanation = "Ownership share matches across documents."
                agreement_conf = 1.0
            else:
                status = "mismatch"
                severity = rule.severity_if_mismatch
                explanation = "Potential inconsistency detected in ownership share percentages."
                review_req = True
                agreement_conf = 0.1

    elif strat == "location_alias":
        alias_used = False
        norm_locs: list[str] = []
        for v, f in candidates:
            raw_l = f.normalized_value or f.field_value
            nloc, used = normalize_location_name(
                raw_l,
                aliases=config.location_aliases,
                enable_arabic_letter_normalization=rule.enable_arabic_letter_normalization,
            )
            if used:
                alias_used = True
            norm_locs.append(nloc)
            norm_map[v.document_id] = nloc
        if len(set(norm_locs)) == 1:
            if alias_used:
                status = "formatting_variation"
                severity = "informational"
                explanation = f"Location field '{rule.field_name}' matched using explicitly configured alias mapping."
                agreement_conf = 0.92
            elif len(set(raw_values)) == 1:
                status = "exact_match"
                severity = "informational"
                explanation = f"Location field '{rule.field_name}' matches identically."
                agreement_conf = 1.0
            else:
                status = "normalized_match"
                severity = "informational"
                explanation = f"Location field '{rule.field_name}' matches after whitespace/case normalization."
                agreement_conf = 0.98
        else:
            # Check meaningful non-stopword token overlap for unconfigured potential aliases
            meaningful_sets = [
                {t for t in n.split() if t not in _GENERIC_LOCATION_STOPWORDS}
                for n in norm_locs
                if n
            ]
            meaningful_shared = set.intersection(*meaningful_sets) if meaningful_sets else set()
            is_potential_alias = (
                len(meaningful_shared) >= 2
                or (
                    len(meaningful_shared) >= 1
                    and any(len(s) == len(meaningful_shared) for s in meaningful_sets)
                )
            )
            if is_potential_alias:
                status = "uncertain"
                severity = "medium"
                explanation = (
                    f"Location spelling differs for '{rule.field_name}' without a configured alias mapping; "
                    f"human review required."
                )
                review_req = True
                agreement_conf = 0.45
                rec_action = f"Verify whether '{rule.field_name}' spelling variations refer to the same location."
            else:
                status = "mismatch"
                severity = rule.severity_if_mismatch
                explanation = f"Potential inconsistency detected in '{rule.field_name}'."
                review_req = True
                agreement_conf = 0.1
                rec_action = f"Verify location '{rule.field_name}' across submitted documents."

    elif strat in ("identity_name", "arabic_english_text"):
        norm_names: list[str] = []
        for v, f in candidates:
            raw_n = f.normalized_value or f.field_value
            nname = normalize_person_name(
                raw_n,
                enable_arabic_letter_normalization=rule.enable_arabic_letter_normalization,
            )
            norm_names.append(nname)
            norm_map[v.document_id] = nname
        if len(set(norm_names)) == 1:
            if len(set(raw_values)) == 1:
                status = "exact_match"
                severity = "informational"
                explanation = f"Field '{rule.field_name}' matches identically."
                agreement_conf = 1.0
            else:
                status = "formatting_variation" if any("." in r for r in raw_values) else "normalized_match"
                severity = "informational"
                explanation = f"Field '{rule.field_name}' matches after whitespace/case/punctuation normalization."
                agreement_conf = 0.96
        elif _has_cross_script_names(raw_values):
            status = "uncertain"
            severity = "medium"
            explanation = f"Cross-script Arabic/Latin values present for '{rule.field_name}'; manual verification required."
            review_req = True
            agreement_conf = 0.40
            rec_action = f"Verify Arabic/English transliteration match for '{rule.field_name}'."
        elif len(norm_names) == 2 and _is_plausible_name_abbreviation(norm_names[0], norm_names[1]):
            status = "uncertain"
            severity = "medium"
            explanation = f"Possible name abbreviation or middle-name omission detected for '{rule.field_name}'; fuzzy equivalence is not assumed."
            review_req = True
            agreement_conf = 0.50
            rec_action = f"Confirm abbreviated name identity for '{rule.field_name}'."
        else:
            status = "mismatch"
            severity = rule.severity_if_mismatch
            explanation = f"Potential inconsistency detected in '{rule.field_name}' across submitted documents."
            review_req = True
            agreement_conf = 0.1
            rec_action = f"Review party identity consistency for '{rule.field_name}'."

    else:
        # identity_number, property_reference, whitespace_case
        norm_vals: list[str] = []
        for v, f in candidates:
            raw_v = f.normalized_value or f.field_value
            if strat == "identity_number":
                nval = normalize_identity_number(raw_v)
            elif strat == "property_reference":
                nval = normalize_property_reference(raw_v)
            else:
                nval = normalize_unicode_and_whitespace(raw_v).casefold()
            norm_vals.append(nval)
            norm_map[v.document_id] = _mask_sensitive_value(nval, sensitive_pii=rule.sensitive_pii)

        if len(set(norm_vals)) == 1:
            if len(set(raw_values)) == 1:
                status = "exact_match"
                severity = "informational"
                explanation = f"Reference '{rule.field_name}' matches identically."
                agreement_conf = 1.0
            else:
                status = "formatting_variation" if strat in ("identity_number", "property_reference") else "normalized_match"
                severity = "informational"
                explanation = f"Reference '{rule.field_name}' matches with formatting variation only."
                agreement_conf = 0.97
        else:
            status = "mismatch"
            severity = rule.severity_if_mismatch
            explanation = f"Potential inconsistency detected in '{rule.field_name}'."
            review_req = True
            agreement_conf = 0.05
            rec_action = f"Investigate conflicting '{rule.field_name}' reference across documents."

    # Never confirm high-trust match if any contributing source is unusable, low-OCR-conf, or untrusted!
    if low_trust_or_quality and status in ("exact_match", "normalized_match", "formatting_variation"):
        status = "uncertain"
        severity = "medium"
        explanation = f"{explanation} Marked uncertain because at least one source has low confidence or untrusted provenance."
        review_req = True
        agreement_conf = min(agreement_conf, 0.45)
        rec_action = f"Verify source document extraction and classification trust for '{rule.field_name}'."

    if rule.sensitive_pii:
        # Store masked originals and SHA-256 fingerprint instead of raw PII
        for v, f in candidates:
            raw_v = f.normalized_value or f.field_value
            masked = _mask_sensitive_value(raw_v, sensitive_pii=True)
            orig_masked[v.document_id] = masked
            norm_map[v.document_id] = f"sha256:{_hash_reference(rule.field_name, raw_v)}"
    else:
        for v, f in candidates:
            orig_masked[v.document_id] = _safe_redact(f.field_value)

    for v, f in candidates:
        evidences.append(
            ComparisonEvidenceReference(
                document_id=v.document_id,
                document_type=v.document_type,
                field_name=f.field_name,
                masked_value=orig_masked[v.document_id],
                normalized_value=norm_map.get(v.document_id),
                source_page=f.source_page,
                extraction_confidence=f.confidence_score,
                classification_confidence=v.classification_confidence,
                trusted_source=v.trusted_source,  # type: ignore[arg-type]
            )
        )

    return (
        CrossVerificationFinding(
            finding_id=f"CV-{finding_idx:03d}",
            comparison_category=rule.comparison_group,
            field_name=rule.field_name,
            status=status,
            severity=severity,
            source_document_ids=[v.document_id for v, _ in candidates],
            source_document_types=[v.document_type for v, _ in candidates],
            original_values=orig_masked,
            normalized_values=norm_map,
            comparison_explanation=explanation,
            confidence=round(agreement_conf, 4),
            evidence_references=evidences,
            human_review_required=review_req,
            recommended_action=rec_action,
            weight=rule.weight,
        ),
        warnings,
        errors,
    )


# ---------------------------------------------------------------------------
# Score Calculation, Optional LLM Assistance & Public Entry Point
# ---------------------------------------------------------------------------

def _calculate_cross_verification_score(
    findings: Sequence[CrossVerificationFinding],
) -> CrossVerificationScore:
    comparable = [f for f in findings if f.status in _SUPPORTED_COMPARISON_STATUSES_SCORED]
    if not comparable:
        return CrossVerificationScore(
            score=0.0,
            formula_description=(
                "weighted mean across comparable fields (exact=1.0, normalized=1.0, "
                "formatting_variation=0.90, uncertain=0.35, manual_review=0.25, mismatch=0.0); "
                "insufficient comparable evidence."
            ),
            applicable_comparable_fields=0,
            total_weight=0.0,
            earned_weight=0.0,
            insufficient_evidence=True,
        )

    total_w = sum(f.weight for f in comparable)
    earned_w = sum(_STATUS_SCORE_WEIGHT.get(f.status, 0.0) * f.weight for f in comparable)
    score = round(earned_w / total_w, 4) if total_w > 0 else 0.0
    return CrossVerificationScore(
        score=min(1.0, max(0.0, score)),
        formula_description=(
            "weighted mean across comparable fields (exact=1.0, normalized=1.0, "
            "formatting_variation=0.90, uncertain=0.35, manual_review=0.25, mismatch=0.0)"
        ),
        applicable_comparable_fields=len(comparable),
        total_weight=round(total_w, 4),
        earned_weight=round(earned_w, 4),
        insufficient_evidence=False,
    )


def _run_optional_llm_assistance(
    *,
    validated_input: DocumentCrossVerificationInput,
    overall_status: OverallCrossVerificationStatus,
    score_val: float,
    findings: Sequence[CrossVerificationFinding],
    llm: Optional[Any],
) -> CrossVerificationSummary:
    sanitized_payload = {
        "findings": [
            {
                "finding_id": f.finding_id,
                "category": f.comparison_category,
                "field_name": f.field_name,
                "status": f.status,
                "severity": f.severity,
                "masked_values": f.original_values,
                "explanation": _safe_redact(f.comparison_explanation),
            }
            for f in findings
        ]
    }
    messages = build_cross_verification_assistance_messages(
        verification_id=validated_input.verification_id,
        scenario=validated_input.verification_scenario,
        overall_status=overall_status,
        cross_verification_score=score_val,
        sanitized_payload=sanitized_payload,
    )
    client = llm if llm is not None else create_groq_llm(error_cls=CrossVerificationLLMError)

    def _invoke():
        return invoke_structured_with_json_mode_fallback(
            client,
            CrossVerificationLLMAssistanceOutput,
            messages,
            logger=logger,
        )

    try:
        with ThreadPoolExecutor(max_workers=1) as pool:
            raw_res = pool.submit(_invoke).result(timeout=validated_input.llm_timeout_seconds)
    except (FutureTimeoutError, TimeoutError) as exc:
        raise CrossVerificationTimeoutError(
            f"Optional Cross-Verification LLM timed out after {validated_input.llm_timeout_seconds}s."
        ) from exc
    except DocumentCrossVerificationError:
        raise
    except Exception as exc:
        msg = str(exc).lower()
        if "timeout" in msg:
            raise CrossVerificationTimeoutError(
                f"Optional Cross-Verification LLM timed out after {validated_input.llm_timeout_seconds}s."
            ) from exc
        raise CrossVerificationLLMError("Cross-Verification LLM request failed safely.") from exc

    try:
        if isinstance(raw_res, CrossVerificationLLMAssistanceOutput):
            parsed = raw_res
        elif isinstance(raw_res, Mapping):
            parsed = CrossVerificationLLMAssistanceOutput.model_validate(raw_res)
        else:
            raise CrossVerificationLLMError("Cross-Verification LLM returned unexpected output type.")
    except ValidationError as exc:
        raise CrossVerificationLLMError("Cross-Verification LLM output failed validation.") from exc

    return CrossVerificationSummary(
        narrative_summary=_safe_redact(parsed.narrative_summary),
        inconsistency_explanations=[_safe_redact(x) for x in parsed.inconsistency_explanations],
        suggested_review_questions=[_safe_redact(x) for x in parsed.suggested_review_questions],
        llm_assisted=True,
    )


def _build_deterministic_cv_summary(
    *,
    scenario: str,
    overall_status: OverallCrossVerificationStatus,
    score_val: float,
    findings: Sequence[CrossVerificationFinding],
) -> CrossVerificationSummary:
    explanations = [
        f"{f.field_name} ({f.severity}): {f.comparison_explanation}"
        for f in findings
        if f.status in ("mismatch", "uncertain", "requires_human_review", "missing_value")
    ]
    questions = [f.recommended_action for f in findings if f.human_review_required]
    narrative = (
        f"Cross-verification for scenario '{scenario}' completed with status '{overall_status}' "
        f"and deterministic score {score_val:.4f}. Findings indicate data agreement/inconsistency "
        f"only and do not verify document authenticity or legal ownership."
    )
    return CrossVerificationSummary(
        narrative_summary=narrative,
        inconsistency_explanations=explanations,
        suggested_review_questions=questions,
        llm_assisted=False,
    )


def _emit_safe_cv_log(output: DocumentCrossVerificationOutput) -> None:
    logger.info(
        "Document cross-verification evaluated: verification_id=%s scenario=%s status=%s score=%.4f "
        "comparisons=%d mismatches=%d uncertain=%d review=%s",
        output.verification_id,
        output.scenario,
        output.overall_status,
        output.cross_verification_score,
        output.total_comparisons,
        output.mismatches,
        output.uncertain_comparisons,
        output.human_review_required,
    )


def evaluate_document_cross_verification(
    cross_verif_input: DocumentCrossVerificationInput | Mapping[str, Any],
    *,
    llm: Optional[Any] = None,
) -> DocumentCrossVerificationOutput:
    """Execute deterministic cross-document comparison across Agent 1–3 outputs."""
    validated_input = _validate_and_coerce_cv_input(cross_verif_input)
    config = validated_input.comparison_configuration
    rules = (
        list(config.field_rules)
        if config.field_rules is not None
        else get_default_cross_verification_rules(config=config)
    )

    warnings: list[CrossVerificationWarning] = []
    errors: list[CrossVerificationErrorDetail] = []

    if len(validated_input.submitted_documents) < 2:
        warnings.append(
            CrossVerificationWarning(
                code="INSUFFICIENT_DOCUMENT_COUNT",
                message="Cross-verification requires at least 2 submitted documents for multi-document comparison.",
            )
        )

    views: list[_CVDocumentView] = []
    for doc in validated_input.submitted_documents:
        view, doc_warns = _build_document_view(doc, config=config)
        views.append(view)
        warnings.extend(doc_warns)

    dup_groups, dup_warns = _detect_cross_doc_duplicates(views)
    warnings.extend(dup_warns)

    # Incorporate Agent 3 completeness signals cleanly without re-evaluating completeness
    if validated_input.completeness_result is not None:
        comp = validated_input.completeness_result
        if comp.expired_documents or comp.unreadable_documents:
            warnings.append(
                CrossVerificationWarning(
                    code="UPSTREAM_COMPLETENESS_FLAGS",
                    message=(
                        f"Upstream completeness check flagged unreadable={len(comp.unreadable_documents)} "
                        f"and expired={len(comp.expired_documents)} document(s)."
                    ),
                )
            )
        for dgrp in comp.duplicate_documents:
            if not any(g.primary_document_id == dgrp.primary_document_id and g.duplicate_document_ids == dgrp.duplicate_document_ids for g in dup_groups):
                dup_groups.append(dgrp)

    findings: list[CrossVerificationFinding] = []
    for idx, rule in enumerate(rules, start=1):
        finding, f_warns, f_errs = _compare_rule(
            rule,
            views,
            config=config,
            evaluation_date=validated_input.evaluation_date,
            finding_idx=idx,
        )
        warnings.extend(f_warns)
        errors.extend(f_errs)
        if finding is not None:
            findings.append(finding)

    score_details = _calculate_cross_verification_score(findings)

    exact_cnt = sum(1 for f in findings if f.status == "exact_match")
    norm_cnt = sum(1 for f in findings if f.status == "normalized_match")
    fmt_cnt = sum(1 for f in findings if f.status == "formatting_variation")
    mismatch_cnt = sum(1 for f in findings if f.status == "mismatch")
    missing_cnt = sum(1 for f in findings if f.status == "missing_value")
    uncertain_cnt = sum(1 for f in findings if f.status == "uncertain")
    not_comp_cnt = sum(1 for f in findings if f.status in ("not_comparable", "not_applicable"))

    sev_summary: dict[MismatchSeverity, int] = {
        "informational": 0,
        "low": 0,
        "medium": 0,
        "high": 0,
        "critical": 0,
    }
    for f in findings:
        sev_summary[f.severity] = sev_summary.get(f.severity, 0) + 1

    all_evidence: list[ComparisonEvidenceReference] = []
    for f in findings:
        all_evidence.extend(f.evidence_references)

    human_review_required = bool(
        score_details.insufficient_evidence
        or mismatch_cnt > 0
        or missing_cnt > 0
        or any(f.human_review_required for f in findings)
        or any(v.human_review_required for v in views)
        or bool(dup_groups)
        or bool(errors)
        or (validated_input.require_human_review_for_uncertain_matches and uncertain_cnt > 0)
        or (validated_input.completeness_result is not None and validated_input.completeness_result.human_review_required)
    )

    if score_details.insufficient_evidence:
        if validated_input.fail_on_insufficient_evidence:
            raise CrossVerificationInsufficientEvidenceError(
                "Insufficient comparable fields across submitted documents to evaluate cross-verification."
            )
        overall_status: OverallCrossVerificationStatus = "insufficient_evidence"
    elif mismatch_cnt > 0:
        overall_status = "inconsistent"
    elif human_review_required or uncertain_cnt > 0 or missing_cnt > 0:
        overall_status = "requires_review"
    elif fmt_cnt > 0:
        overall_status = "consistent_with_variations"
    else:
        overall_status = "consistent"

    rec_actions = list(dict.fromkeys(f.recommended_action for f in findings if f.human_review_required))

    if validated_input.enable_llm_assistance or llm is not None:
        summary = _run_optional_llm_assistance(
            validated_input=validated_input,
            overall_status=overall_status,
            score_val=score_details.score,
            findings=findings,
            llm=llm,
        )
    else:
        summary = _build_deterministic_cv_summary(
            scenario=validated_input.verification_scenario,
            overall_status=overall_status,
            score_val=score_details.score,
            findings=findings,
        )

    try:
        output = DocumentCrossVerificationOutput(
            verification_id=validated_input.verification_id,
            scenario=validated_input.verification_scenario,
            overall_status=overall_status,
            cross_verification_score=score_details.score,
            score_details=score_details,
            total_comparisons=len(findings),
            exact_matches=exact_cnt,
            normalized_matches=norm_cnt,
            formatting_variations=fmt_cnt,
            mismatches=mismatch_cnt,
            missing_values=missing_cnt,
            uncertain_comparisons=uncertain_cnt,
            not_comparable_fields=not_comp_cnt,
            severity_summary=sev_summary,
            findings=findings,
            evidence_references=all_evidence,
            duplicate_references=dup_groups,
            human_review_required=human_review_required,
            recommended_actions=rec_actions,
            warnings=warnings,
            errors=errors,
            evaluation_date=validated_input.evaluation_date.isoformat(),
            configuration_version=validated_input.configuration_version,
            evaluation_timestamp=datetime.now(timezone.utc).isoformat(),
            assessment_summary=summary,
        )
    except ValidationError as exc:
        raise CrossVerificationOutputValidationError(
            "Generated DocumentCrossVerificationOutput failed validation."
        ) from exc

    _emit_safe_cv_log(output)
    return output
