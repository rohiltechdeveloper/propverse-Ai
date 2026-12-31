"""PROPVERSE AI — Agent 3: Document Completeness Agent.

Evaluates whether a submitted Dubai real-estate document package satisfies configurable
scenario requirements using deterministic classification/OCR evidence matching,
duplicate detection, expiry checking, resource/PII/prompt-injection guardrails, and
strictly optional Groq narrative assistance.

Note: Completeness is NOT authenticity. This agent never verifies document
authenticity, DLD API records, government registration, or legal property ownership.
"""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor, TimeoutError as FutureTimeoutError
from dataclasses import dataclass, field
from datetime import date, datetime, timezone
import hashlib
import logging
import re
from typing import Any, Mapping, Optional, Sequence

from pydantic import ValidationError

from agents.document_verification.classification_agent import (
    detect_prompt_injection,
    redact_sensitive_information,
)
from agents.llm_config import (
    create_groq_llm,
    invoke_structured_with_json_mode_fallback,
)
from prompts.document_completeness_prompt import build_completeness_assistance_messages
from schemas.document_completeness_schema import (
    DEFAULT_COMPLETENESS_CONFIGURATION_VERSION,
    MAX_EXTRACTED_TEXT_CHARS,
    MAX_REQUIREMENTS_COUNT,
    MAX_SUBMITTED_DOCUMENTS,
    CompletenessLLMAssistanceOutput,
    DateFormatPreference,
    DocumentCompletenessError,
    DocumentCompletenessErrorDetail,
    DocumentCompletenessInput,
    DocumentCompletenessInputError,
    DocumentCompletenessLLMError,
    DocumentCompletenessOutput,
    DocumentCompletenessOutputValidationError,
    DocumentCompletenessResourceLimitError,
    DocumentCompletenessSummary,
    DocumentCompletenessTimeoutError,
    DocumentCompletenessWarning,
    DocumentRequirement,
    DocumentRequirementResult,
    DuplicateDocumentGroup,
    ExpiryStatus,
    InvalidRequirementConfigurationError,
    OverallCompletenessStatus,
    PropertyVerificationContext,
    RequirementCondition,
    RequirementMatchStatus,
    SubmittedDocEvaluationStatus,
    SubmittedDocumentAssessment,
    SubmittedDocumentInput,
    UnsupportedVerificationScenarioError,
    VerificationScenario,
)
from schemas.document_schema import ClassificationStatus, DocumentType
from schemas.ocr_schema import OCRExtractedField, OCRProcessingStatus

logger = logging.getLogger(__name__)

_EXPIRY_APPLICABLE_TYPES: frozenset[DocumentType] = frozenset(
    {
        "uae_emirates_id",
        "passport",
        "other_identity_document",
        "developer_noc",
        "building_permit",
        "occupancy_certificate",
    }
)

_IDENTITY_REF_FIELDS: frozenset[str] = frozenset(
    {
        "title_deed_number",
        "oqood_reference",
        "dld_reference",
        "identity_number",
        "passport_number",
        "mortgage_reference",
        "noc_reference",
        "building_permit_number",
        "account_reference",
    }
)

_NUMERIC_SLASH_OR_DASH_DATE_RE = re.compile(r"^(\d{1,2})[/\-.](\d{1,2})[/\-.](\d{4})$")
_ISO_DATE_RE = re.compile(r"^(\d{4})[/\-.](\d{1,2})[/\-.](\d{1,2})$")
_UNDERSCORE_SAFE_EID_RE = re.compile(r"(?<![0-9])784[-.\s_]?\d{4}[-.\s_]?\d{7}[-.\s_]?\d(?![0-9])")
_UNDERSCORE_SAFE_IBAN_RE = re.compile(r"(?<![A-Za-z0-9])AE\d{2}[A-Z0-9]{15,23}(?![A-Za-z0-9])", re.I)


def get_default_requirement_template(
    scenario: VerificationScenario,
    configuration_version: str = DEFAULT_COMPLETENESS_CONFIGURATION_VERSION,
) -> list[DocumentRequirement]:
    """Return a configurable default document template for `scenario`."""
    ver = configuration_version
    if scenario == "property_ownership_verification":
        return [
            DocumentRequirement(
                requirement_id="REQ-OWN-TITLE",
                document_type="dld_electronic_title_deed",
                display_name="Ownership Proof (Title Deed)",
                description="Primary property ownership document for non-off-plan properties.",
                required=True,
                applicable_conditions=[
                    RequirementCondition(field="is_off_plan", operator="ne", value=True),
                ],
                allow_alternative_document=True,
                alternative_document_types=["property_ownership_certificate"],
                verification_notes="Conditional on non-off-plan property.",
                configuration_version=ver,
            ),
            DocumentRequirement(
                requirement_id="REQ-OWN-OQOOD",
                document_type="oqood_certificate",
                display_name="Off-Plan Registration (Oqood)",
                description="Conditional initial sale registration when property is off-plan.",
                required=True,
                applicable_conditions=[
                    RequirementCondition(field="is_off_plan", operator="is_true"),
                ],
                verification_notes="Applies only when property_context.is_off_plan is True.",
                configuration_version=ver,
            ),
            DocumentRequirement(
                requirement_id="REQ-OWN-IDENTITY",
                document_type="uae_emirates_id",
                display_name="Owner Identity Document",
                description="Owner Emirates ID or accepted passport alternative.",
                required=True,
                allow_alternative_document=True,
                alternative_document_types=["passport", "other_identity_document"],
                expiry_check_required=True,
                configuration_version=ver,
            ),
            DocumentRequirement(
                requirement_id="REQ-OWN-MORTGAGE",
                document_type="mortgage_liability_letter",
                display_name="Mortgage Status Document",
                description="Conditional mortgage liability, statement, or release letter.",
                required=True,
                applicable_conditions=[
                    RequirementCondition(field="has_mortgage", operator="is_true"),
                ],
                allow_alternative_document=True,
                alternative_document_types=["mortgage_release_letter", "mortgage_statement"],
                configuration_version=ver,
            ),
            DocumentRequirement(
                requirement_id="REQ-OWN-MAP",
                document_type="dubai_property_map",
                display_name="Property Site / Plot Map (Optional)",
                description="Optional supporting spatial or plot information.",
                required=False,
                allow_alternative_document=True,
                alternative_document_types=["site_plan", "plot_plan"],
                configuration_version=ver,
            ),
        ]

    if scenario == "property_purchase_verification":
        return [
            DocumentRequirement(
                requirement_id="REQ-PUR-TITLE",
                document_type="dld_electronic_title_deed",
                display_name="Property Ownership / Registration Document",
                description="Existing Title Deed, Ownership Certificate, or Oqood.",
                required=True,
                allow_alternative_document=True,
                alternative_document_types=["property_ownership_certificate", "oqood_certificate"],
                configuration_version=ver,
            ),
            DocumentRequirement(
                requirement_id="REQ-PUR-NOC",
                document_type="developer_noc",
                display_name="Developer No Objection Certificate",
                description="Conditional developer NOC for developer transfers.",
                required=True,
                applicable_conditions=[
                    RequirementCondition(field="is_developer_transfer", operator="is_true"),
                ],
                expiry_check_required=True,
                configuration_version=ver,
            ),
            DocumentRequirement(
                requirement_id="REQ-PUR-MORTGAGE",
                document_type="mortgage_liability_letter",
                display_name="Mortgage Finance Letter",
                description="Conditional mortgage letter when transaction involves financing.",
                required=True,
                applicable_conditions=[
                    RequirementCondition(field="has_mortgage", operator="is_true"),
                ],
                allow_alternative_document=True,
                alternative_document_types=["mortgage_statement"],
                configuration_version=ver,
            ),
            DocumentRequirement(
                requirement_id="REQ-PUR-IDENTITY",
                document_type="uae_emirates_id",
                display_name="Party Identity Document",
                description="Emirates ID or valid passport.",
                required=True,
                allow_alternative_document=True,
                alternative_document_types=["passport", "other_identity_document"],
                expiry_check_required=True,
                configuration_version=ver,
            ),
        ]

    if scenario == "property_sale_transfer_verification":
        return [
            DocumentRequirement(
                requirement_id="REQ-SALE-TITLE",
                document_type="dld_electronic_title_deed",
                display_name="Seller Ownership Proof",
                description="Title Deed or ownership certificate.",
                required=True,
                allow_alternative_document=True,
                alternative_document_types=["property_ownership_certificate"],
                configuration_version=ver,
            ),
            DocumentRequirement(
                requirement_id="REQ-SALE-NOC",
                document_type="developer_noc",
                display_name="Developer Transfer NOC",
                description="Conditional NOC for developer-governed transfers.",
                required=True,
                applicable_conditions=[
                    RequirementCondition(field="is_developer_transfer", operator="is_true"),
                ],
                expiry_check_required=True,
                configuration_version=ver,
            ),
            DocumentRequirement(
                requirement_id="REQ-SALE-MORTGAGE-CLEAR",
                document_type="mortgage_release_letter",
                display_name="Mortgage Clearance / Liability Document",
                description="Conditional release or liability letter when property is mortgaged.",
                required=True,
                applicable_conditions=[
                    RequirementCondition(field="has_mortgage", operator="is_true"),
                ],
                allow_alternative_document=True,
                alternative_document_types=["mortgage_liability_letter"],
                configuration_version=ver,
            ),
            DocumentRequirement(
                requirement_id="REQ-SALE-IDENTITY",
                document_type="uae_emirates_id",
                display_name="Seller Identity Document",
                description="Emirates ID or passport.",
                required=True,
                allow_alternative_document=True,
                alternative_document_types=["passport", "other_identity_document"],
                expiry_check_required=True,
                configuration_version=ver,
            ),
            DocumentRequirement(
                requirement_id="REQ-SALE-UTILITY",
                document_type="utility_bill",
                display_name="Recent Utility Clearance / Bill (Optional)",
                description="Optional supporting utility bill.",
                required=False,
                configuration_version=ver,
            ),
        ]

    if scenario == "off_plan_property_verification":
        return [
            DocumentRequirement(
                requirement_id="REQ-OFF-OQOOD",
                document_type="oqood_certificate",
                display_name="Off-Plan Oqood Certificate",
                description="Primary off-plan registration document.",
                required=True,
                configuration_version=ver,
            ),
            DocumentRequirement(
                requirement_id="REQ-OFF-IDENTITY",
                document_type="uae_emirates_id",
                display_name="Purchaser Identity Document",
                description="Emirates ID or valid passport.",
                required=True,
                allow_alternative_document=True,
                alternative_document_types=["passport", "other_identity_document"],
                expiry_check_required=True,
                configuration_version=ver,
            ),
            DocumentRequirement(
                requirement_id="REQ-OFF-NOC",
                document_type="developer_noc",
                display_name="Developer NOC (Optional)",
                description="Optional developer no-objection letter.",
                required=False,
                expiry_check_required=True,
                configuration_version=ver,
            ),
            DocumentRequirement(
                requirement_id="REQ-OFF-PERMIT",
                document_type="building_permit",
                display_name="Building Approval / Permit (Optional)",
                description="Optional construction approval or plan.",
                required=False,
                allow_alternative_document=True,
                alternative_document_types=["approved_building_plan"],
                configuration_version=ver,
            ),
        ]

    if scenario == "mortgage_related_verification":
        return [
            DocumentRequirement(
                requirement_id="REQ-MTG-LETTER",
                document_type="mortgage_liability_letter",
                display_name="Mortgage Liability / Finance Letter",
                description="Bank liability, release letter, or mortgage statement.",
                required=True,
                allow_alternative_document=True,
                alternative_document_types=["mortgage_release_letter", "mortgage_statement"],
                configuration_version=ver,
            ),
            DocumentRequirement(
                requirement_id="REQ-MTG-TITLE",
                document_type="dld_electronic_title_deed",
                display_name="Collateral Property Proof",
                description="Title Deed, Ownership Certificate, or Oqood.",
                required=True,
                allow_alternative_document=True,
                alternative_document_types=["property_ownership_certificate", "oqood_certificate"],
                configuration_version=ver,
            ),
            DocumentRequirement(
                requirement_id="REQ-MTG-IDENTITY",
                document_type="uae_emirates_id",
                display_name="Borrower Identity Document",
                description="Emirates ID or valid passport.",
                required=True,
                allow_alternative_document=True,
                alternative_document_types=["passport", "other_identity_document"],
                expiry_check_required=True,
                configuration_version=ver,
            ),
        ]

    if scenario == "rental_tenancy_verification":
        return [
            DocumentRequirement(
                requirement_id="REQ-RNT-OWNERSHIP",
                document_type="dld_electronic_title_deed",
                display_name="Landlord Ownership Proof",
                description="Title Deed, Ownership Certificate, or Oqood.",
                required=True,
                allow_alternative_document=True,
                alternative_document_types=["property_ownership_certificate", "oqood_certificate"],
                configuration_version=ver,
            ),
            DocumentRequirement(
                requirement_id="REQ-RNT-IDENTITY",
                document_type="uae_emirates_id",
                display_name="Landlord / Tenant Identity",
                description="Emirates ID or valid passport.",
                required=True,
                allow_alternative_document=True,
                alternative_document_types=["passport", "other_identity_document"],
                expiry_check_required=True,
                configuration_version=ver,
            ),
            DocumentRequirement(
                requirement_id="REQ-RNT-UTILITY",
                document_type="utility_bill",
                display_name="Utility Account Reference (Optional)",
                description="Optional recent utility invoice.",
                required=False,
                configuration_version=ver,
            ),
        ]

    if scenario == "general_property_review":
        return [
            DocumentRequirement(
                requirement_id="REQ-GEN-OWNERSHIP",
                document_type="dld_electronic_title_deed",
                display_name="Primary Property Document",
                description="Any recognized property ownership registration document.",
                required=True,
                allow_alternative_document=True,
                alternative_document_types=[
                    "property_ownership_certificate",
                    "oqood_certificate",
                    "other_ownership_document",
                ],
                configuration_version=ver,
            ),
            DocumentRequirement(
                requirement_id="REQ-GEN-IDENTITY",
                document_type="uae_emirates_id",
                display_name="Supporting Identity Document (Optional)",
                description="Optional Emirates ID or passport.",
                required=False,
                allow_alternative_document=True,
                alternative_document_types=["passport", "other_identity_document"],
                expiry_check_required=True,
                configuration_version=ver,
            ),
            DocumentRequirement(
                requirement_id="REQ-GEN-INFO",
                document_type="dubai_property_map",
                display_name="Property Plan / Information (Optional)",
                description="Optional map or site plan.",
                required=False,
                allow_alternative_document=True,
                alternative_document_types=[
                    "site_plan",
                    "plot_plan",
                    "property_information_document",
                ],
                configuration_version=ver,
            ),
        ]

    raise UnsupportedVerificationScenarioError(f"Unsupported verification scenario '{scenario}'.")


@dataclass
class _NormalizedDoc:
    document_id: str
    safe_display_id: str
    submission_status: str
    classified_type: DocumentType
    classification_status: ClassificationStatus
    classification_confidence: float
    classification_source: str
    ocr_status: Optional[OCRProcessingStatus]
    ocr_quality: Optional[str]
    ocr_confidence: Optional[float]
    extracted_fields: dict[str, OCRExtractedField]
    redacted_text: str
    text_digest: Optional[str]
    reference_fingerprints: dict[str, str]
    sha256_checksum: Optional[str]
    expiry_raw: Optional[str]
    expiry_status: ExpiryStatus = "expiry_not_applicable"
    expiry_date_iso: Optional[str] = None
    evaluation_status: SubmittedDocEvaluationStatus = "unmatched"
    matched_requirement_ids: list[str] = field(default_factory=list)
    duplicate_of_document_id: Optional[str] = None
    duplicate_reason: Optional[str] = None
    missing_expected_fields: list[str] = field(default_factory=list)
    human_review_required: bool = False
    security_flags: list[str] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)


def _hash_reference(label: str, raw_val: str) -> str:
    norm = re.sub(r"[^A-Z0-9]", "", raw_val.upper())
    digest = hashlib.sha256(f"{label}:{norm}".encode("utf-8")).hexdigest()
    return digest[:16]


def _safe_redact(text: str) -> str:
    redacted, _ = redact_sensitive_information(text)
    redacted = _UNDERSCORE_SAFE_EID_RE.sub("[REDACTED_EMIRATES_ID]", redacted)
    redacted = _UNDERSCORE_SAFE_IBAN_RE.sub("[REDACTED_IBAN]", redacted)
    return redacted


def _map_validation_error(exc: ValidationError) -> DocumentCompletenessError:
    errs = exc.errors()
    for err in errs:
        loc = ".".join(str(part) for part in err.get("loc", ()))
        msg = str(err.get("msg", ""))
        low_msg = msg.lower()
        if "verification_scenario" in loc:
            return UnsupportedVerificationScenarioError(
                "Unsupported or invalid verification_scenario specified."
            )
        if "requirement_configuration" in loc or "applicable_conditions" in loc or "requirement_id" in loc:
            return InvalidRequirementConfigurationError(f"Invalid requirement configuration: {msg}")
        if any(tok in low_msg for tok in ("exceeds", "maximum allowed", "max_length", "too_long")):
            return DocumentCompletenessResourceLimitError(f"Input resource limit exceeded: {msg}")
    return DocumentCompletenessInputError("Invalid DocumentCompletenessInput payload.")


def _validate_and_coerce_input(
    input_data: DocumentCompletenessInput | Mapping[str, Any],
) -> DocumentCompletenessInput:
    if isinstance(input_data, DocumentCompletenessInput):
        validated = input_data
    elif isinstance(input_data, Mapping):
        if "evaluation_date" not in input_data or input_data.get("evaluation_date") is None:
            raise DocumentCompletenessInputError(
                "Missing required `evaluation_date` for deterministic completeness evaluation."
            )
        try:
            validated = DocumentCompletenessInput.model_validate(input_data)
        except ValidationError as exc:
            raise _map_validation_error(exc) from exc
    else:
        raise DocumentCompletenessInputError(
            "DocumentCompletenessInput or mapping payload is required."
        )

    if len(validated.submitted_documents) > MAX_SUBMITTED_DOCUMENTS:
        raise DocumentCompletenessResourceLimitError(
            f"submitted_documents exceeds limit of {MAX_SUBMITTED_DOCUMENTS}."
        )
    if (
        validated.requirement_configuration is not None
        and len(validated.requirement_configuration) > MAX_REQUIREMENTS_COUNT
    ):
        raise DocumentCompletenessResourceLimitError(
            f"requirement_configuration exceeds limit of {MAX_REQUIREMENTS_COUNT}."
        )
    return validated


def _extract_fields_map(doc: SubmittedDocumentInput) -> dict[str, OCRExtractedField]:
    field_map: dict[str, OCRExtractedField] = {}
    if doc.ocr_result is not None:
        for item in doc.ocr_result.extracted_fields:
            field_map.setdefault(item.field_name, item)
    for item in doc.extracted_fields:
        field_map[item.field_name] = item
    return field_map


def _normalize_submitted_document(doc: SubmittedDocumentInput) -> _NormalizedDoc:
    sec_flags: list[str] = []
    notes: list[str] = []
    human_review = False

    clf = doc.classification_result
    if clf is None and doc.ocr_result is not None:
        clf = doc.ocr_result.classification_result

    ocr_status: Optional[OCRProcessingStatus] = doc.ocr_status
    ocr_quality: Optional[str] = doc.ocr_quality
    ocr_confidence: Optional[float] = doc.ocr_confidence
    raw_text = doc.extracted_text
    sha256_sum = doc.sha256_checksum
    orig_name = doc.original_filename

    if doc.ocr_result is not None:
        ocr_status = ocr_status or doc.ocr_result.processing_status
        ocr_quality = ocr_quality or doc.ocr_result.quality_assessment.overall_quality
        if ocr_confidence is None:
            ocr_confidence = doc.ocr_result.quality_assessment.average_confidence
        if raw_text is None:
            raw_text = doc.ocr_result.combined_text
        if not sha256_sum:
            sha256_sum = doc.ocr_result.document_metadata.sha256_checksum
        if not orig_name:
            orig_name = doc.ocr_result.document_metadata.original_filename
        for flag in doc.ocr_result.security_assessment.security_flags:
            if flag not in sec_flags:
                sec_flags.append(flag)
        if doc.ocr_result.requires_human_review:
            human_review = True

    if raw_text is not None and len(raw_text) > MAX_EXTRACTED_TEXT_CHARS:
        raise DocumentCompletenessResourceLimitError(
            f"Document '{doc.document_id}' extracted text exceeds ceiling of {MAX_EXTRACTED_TEXT_CHARS} characters."
        )

    safe_label_src = doc.display_identifier or orig_name or doc.document_id
    if detect_prompt_injection(safe_label_src):
        sec_flags.append("prompt_injection_suspected")
        human_review = True
        safe_display = f"Document {doc.document_id}"
    else:
        safe_display = _safe_redact(safe_label_src)[:120]

    redacted_text = ""
    text_digest: Optional[str] = None
    if raw_text:
        if detect_prompt_injection(raw_text):
            if "prompt_injection_suspected" not in sec_flags:
                sec_flags.append("prompt_injection_suspected")
            human_review = True
        redacted_text, pii_changed = redact_sensitive_information(raw_text)
        if pii_changed and "pii_redacted" not in sec_flags:
            sec_flags.append("pii_redacted")
        normalized_body = re.sub(r"\s+", " ", raw_text.strip().lower())
        if len(normalized_body) >= 48:
            text_digest = hashlib.sha256(normalized_body.encode("utf-8")).hexdigest()[:16]

    for v in doc.document_metadata.values():
        if isinstance(v, str) and detect_prompt_injection(v):
            if "prompt_injection_suspected" not in sec_flags:
                sec_flags.append("prompt_injection_suspected")
            human_review = True

    if clf is not None:
        classified_type: DocumentType = clf.document_type
        classification_status: ClassificationStatus = clf.classification_status
        classification_confidence = float(clf.confidence_score)
        for flag in clf.potential_security_flags:
            if flag not in sec_flags:
                sec_flags.append(flag)
        if clf.requires_human_review:
            human_review = True
        if not orig_name and clf.detected_indicators:
            notes.append(f"Classification indicators count: {len(clf.detected_indicators)}.")
    else:
        classified_type = "unreadable" if (ocr_status in ("failed", "unreadable") or ocr_quality == "unreadable") else "unknown"
        classification_status = "unreadable" if classified_type == "unreadable" else "unknown"
        classification_confidence = 0.0
        human_review = True
        notes.append("No classification result supplied; document cannot be auto-confirmed.")

    effective_source = doc.classification_source
    if effective_source == "client_untrusted" and clf is not None:
        if "untrusted_client_classification" not in sec_flags:
            sec_flags.append("untrusted_client_classification")
        human_review = True
        notes.append("Classification marked as client_untrusted; requires AI or human verification.")

    fields_map = _extract_fields_map(doc)
    ref_fingerprints: dict[str, str] = {}
    for ref_key in _IDENTITY_REF_FIELDS:
        item = fields_map.get(ref_key)
        if item is not None:
            val = item.normalized_value or item.field_value
            if val and len(re.sub(r"[^A-Za-z0-9]", "", val)) >= 3:
                ref_fingerprints[ref_key] = _hash_reference(ref_key, val)

    meta_ref = doc.document_metadata.get("reference_number")
    if isinstance(meta_ref, str) and len(meta_ref.strip()) >= 3:
        ref_fingerprints["metadata_reference"] = _hash_reference("metadata_reference", meta_ref)

    expiry_raw: Optional[str] = None
    expiry_field = fields_map.get("expiry_date")
    if expiry_field is not None:
        expiry_raw = expiry_field.normalized_value or expiry_field.field_value
    elif isinstance(doc.document_metadata.get("expiry_date"), str):
        expiry_raw = str(doc.document_metadata["expiry_date"])

    return _NormalizedDoc(
        document_id=doc.document_id,
        safe_display_id=safe_display,
        submission_status=doc.submission_status,
        classified_type=classified_type,
        classification_status=classification_status,
        classification_confidence=classification_confidence,
        classification_source=effective_source,
        ocr_status=ocr_status,
        ocr_quality=ocr_quality,
        ocr_confidence=ocr_confidence,
        extracted_fields=fields_map,
        redacted_text=redacted_text,
        text_digest=text_digest,
        reference_fingerprints=ref_fingerprints,
        sha256_checksum=sha256_sum,
        expiry_raw=expiry_raw,
        human_review_required=human_review,
        security_flags=sec_flags,
        notes=notes,
    )


def _parse_expiry_date(
    raw_value: str,
    date_pref: DateFormatPreference,
) -> tuple[Optional[date], Optional[str]]:
    """Parse expiry date safely, rejecting ambiguous numeric dates unless configured."""
    cleaned = raw_value.strip()
    if not cleaned:
        return None, "empty_expiry"

    iso_match = _ISO_DATE_RE.match(cleaned)
    if iso_match:
        y, m, d = int(iso_match.group(1)), int(iso_match.group(2)), int(iso_match.group(3))
        try:
            return date(y, m, d), None
        except ValueError:
            return None, "invalid_calendar_date"

    for fmt in ("%d %b %Y", "%d %B %Y", "%b %d, %Y", "%B %d, %Y"):
        try:
            return datetime.strptime(cleaned, fmt).date(), None
        except ValueError:
            continue

    slash_match = _NUMERIC_SLASH_OR_DASH_DATE_RE.match(cleaned)
    if slash_match:
        a, b, year = int(slash_match.group(1)), int(slash_match.group(2)), int(slash_match.group(3))
        if a > 12 and 1 <= b <= 12:
            try:
                return date(year, b, a), None
            except ValueError:
                return None, "invalid_calendar_date"
        if b > 12 and 1 <= a <= 12:
            try:
                return date(year, a, b), None
            except ValueError:
                return None, "invalid_calendar_date"
        if a <= 12 and b <= 12:
            if date_pref == "dd_mm_yyyy":
                try:
                    return date(year, b, a), None
                except ValueError:
                    return None, "invalid_calendar_date"
            if date_pref == "mm_dd_yyyy":
                try:
                    return date(year, a, b), None
                except ValueError:
                    return None, "invalid_calendar_date"
            return None, "ambiguous_numeric_date"

    return None, "unsupported_date_format"


def _assess_expiry_for_doc(
    ndoc: _NormalizedDoc,
    *,
    evaluation_date: date,
    date_pref: DateFormatPreference,
    force_expiry_check: bool,
) -> tuple[Optional[DocumentCompletenessWarning], Optional[DocumentCompletenessErrorDetail]]:
    applies = force_expiry_check or (ndoc.classified_type in _EXPIRY_APPLICABLE_TYPES)
    if not applies:
        ndoc.expiry_status = "expiry_not_applicable"
        ndoc.expiry_date_iso = None
        return None, None

    if not ndoc.expiry_raw:
        ndoc.expiry_status = "expiry_unknown"
        ndoc.expiry_date_iso = None
        if force_expiry_check:
            ndoc.human_review_required = True
            ndoc.notes.append("Expiry date is missing; manual verification required.")
            return (
                DocumentCompletenessWarning(
                    code="EXPIRY_UNKNOWN",
                    message=f"Expiry date missing for document '{ndoc.document_id}'.",
                    related_document_id=ndoc.document_id,
                ),
                None,
            )
        return None, None

    parsed, parse_err = _parse_expiry_date(ndoc.expiry_raw, date_pref)
    if parse_err is not None or parsed is None:
        ndoc.expiry_status = "expiry_requires_review"
        ndoc.human_review_required = True
        reason = (
            "Expiry date is ambiguous under strict format rules and requires review."
            if parse_err == "ambiguous_numeric_date"
            else "Expiry date format is invalid or malformed."
        )
        ndoc.notes.append(reason)
        err = DocumentCompletenessErrorDetail(
            code="INVALID_EXPIRY_DATE" if parse_err != "ambiguous_numeric_date" else "AMBIGUOUS_EXPIRY_DATE",
            message=f"{reason} (document '{ndoc.document_id}').",
            related_document_id=ndoc.document_id,
        )
        return None, err

    ndoc.expiry_date_iso = parsed.isoformat()
    if parsed < evaluation_date:
        ndoc.expiry_status = "expired"
        ndoc.human_review_required = True
        ndoc.notes.append(f"Document expired on {parsed.isoformat()} before evaluation date {evaluation_date.isoformat()}.")
        return (
            DocumentCompletenessWarning(
                code="DOCUMENT_EXPIRED",
                message=f"Document '{ndoc.document_id}' expired on {parsed.isoformat()}.",
                related_document_id=ndoc.document_id,
            ),
            None,
        )

    ndoc.expiry_status = "valid"
    return None, None


def _detect_duplicates(
    docs: Sequence[_NormalizedDoc],
) -> tuple[list[DuplicateDocumentGroup], list[DocumentCompletenessWarning]]:
    """Identify duplicate submissions deterministically without leaking raw PII."""
    groups: list[DuplicateDocumentGroup] = []
    warnings: list[DocumentCompletenessWarning] = []
    marked_duplicate: dict[str, tuple[str, str, str]] = {}

    def _register_pair(primary: _NormalizedDoc, dup: _NormalizedDoc, signal: str, reason: str) -> None:
        if dup.document_id in marked_duplicate or dup.document_id == primary.document_id:
            return
        root_id = primary.document_id
        while root_id in marked_duplicate:
            root_id = marked_duplicate[root_id][0]
        marked_duplicate[dup.document_id] = (root_id, signal, reason)
        dup.evaluation_status = "duplicate"
        dup.duplicate_of_document_id = root_id
        dup.duplicate_reason = reason
        dup.human_review_required = True
        dup.notes.append(reason)

    seen_doc_ids: dict[str, _NormalizedDoc] = {}
    seen_hashes: dict[str, _NormalizedDoc] = {}
    seen_refs: dict[tuple[str, str, str], _NormalizedDoc] = {}
    seen_text_digests: dict[tuple[str, str], _NormalizedDoc] = {}

    ordered = sorted(
        docs,
        key=lambda d: (
            0 if d.submission_status == "submitted" else 1,
            0 if (d.ocr_status not in ("failed", "unreadable") and d.ocr_quality != "unreadable") else 1,
            -d.classification_confidence,
        ),
    )

    for ndoc in ordered:
        if ndoc.document_id in seen_doc_ids:
            _register_pair(
                seen_doc_ids[ndoc.document_id],
                ndoc,
                "duplicate_document_id",
                f"Duplicate submission identifier matching document '{ndoc.document_id}'.",
            )
            continue
        seen_doc_ids[ndoc.document_id] = ndoc

        if ndoc.sha256_checksum:
            if ndoc.sha256_checksum in seen_hashes:
                prim = seen_hashes[ndoc.sha256_checksum]
                _register_pair(
                    prim,
                    ndoc,
                    "sha256_checksum",
                    f"Identical SHA-256 file checksum matching '{prim.document_id}'.",
                )
                continue
            seen_hashes[ndoc.sha256_checksum] = ndoc

        ref_matched = False
        if ndoc.classified_type not in ("unknown", "unreadable", "unsupported_file"):
            for ref_name, fp in ndoc.reference_fingerprints.items():
                key = (ndoc.classified_type, ref_name, fp)
                if key in seen_refs:
                    prim = seen_refs[key]
                    _register_pair(
                        prim,
                        ndoc,
                        "normalized_reference",
                        f"Matched normalized {ref_name} fingerprint for '{ndoc.classified_type}' with '{prim.document_id}' (ref_fp:{fp[:8]}).",
                    )
                    ref_matched = True
                    break
            if not ref_matched:
                for ref_name, fp in ndoc.reference_fingerprints.items():
                    seen_refs[(ndoc.classified_type, ref_name, fp)] = ndoc
            if ref_matched:
                continue

        if ndoc.text_digest and ndoc.classified_type not in ("unknown", "unreadable", "unsupported_file"):
            tkey = (ndoc.classified_type, ndoc.text_digest)
            if tkey in seen_text_digests:
                prim = seen_text_digests[tkey]
                both_have_distinct_refs = bool(
                    prim.reference_fingerprints
                    and ndoc.reference_fingerprints
                    and prim.reference_fingerprints != ndoc.reference_fingerprints
                )
                if not both_have_distinct_refs:
                    _register_pair(
                        prim,
                        ndoc,
                        "identical_content_signature",
                        f"Identical extracted content signature for '{ndoc.classified_type}' matching '{prim.document_id}'.",
                    )
                    continue
            else:
                seen_text_digests[tkey] = ndoc

    clusters: dict[tuple[str, str], list[str]] = {}
    cluster_reason: dict[tuple[str, str], str] = {}
    for dup_id, (prim_id, signal, reason) in marked_duplicate.items():
        ckey = (prim_id, signal)
        clusters.setdefault(ckey, []).append(dup_id)
        cluster_reason[ckey] = reason

    for idx, ((prim_id, signal), dup_ids) in enumerate(clusters.items(), start=1):
        grp = DuplicateDocumentGroup(
            group_id=f"DUP-{idx}",
            document_ids=[prim_id, *dup_ids],
            primary_document_id=prim_id,
            duplicate_document_ids=dup_ids,
            detection_signal=signal,
            reason=cluster_reason[(prim_id, signal)],
        )
        groups.append(grp)
        warnings.append(
            DocumentCompletenessWarning(
                code="DUPLICATE_DOCUMENT_DETECTED",
                message=f"Duplicate document(s) detected for '{prim_id}' via {signal}.",
                related_document_id=dup_ids[0],
            )
        )

    return groups, warnings


def _resolve_context_value(ctx: PropertyVerificationContext, field_name: str) -> Any:
    if hasattr(ctx, field_name) and field_name != "metadata":
        return getattr(ctx, field_name)
    return ctx.metadata.get(field_name)


def _evaluate_requirement_conditions(
    req: DocumentRequirement,
    ctx: PropertyVerificationContext,
) -> tuple[bool, Optional[str]]:
    if not req.applicable_conditions:
        return True, None
    for cond in req.applicable_conditions:
        actual = _resolve_context_value(ctx, cond.field)
        op = cond.operator
        expected = cond.value
        matched = False
        if op == "is_true":
            matched = actual is True
        elif op == "is_false":
            matched = actual is False
        elif op == "exists":
            matched = actual is not None and actual != ""
        elif op == "eq":
            matched = actual == expected
        elif op == "ne":
            matched = actual != expected
        elif op == "in":
            matched = isinstance(expected, list) and actual in expected
        elif op == "not_in":
            matched = isinstance(expected, list) and actual not in expected
        if not matched:
            return (
                False,
                f"Condition not met: '{cond.field}' ({op}) did not match property context.",
            )
    return True, None


def _evaluate_initial_doc_readiness(
    ndoc: _NormalizedDoc,
    *,
    confidence_threshold: float,
) -> tuple[Optional[DocumentCompletenessWarning], Optional[DocumentCompletenessErrorDetail]]:
    if ndoc.evaluation_status == "duplicate":
        return None, None

    if ndoc.submission_status == "failed" or ndoc.ocr_status == "failed":
        ndoc.evaluation_status = "processing_failed"
        ndoc.human_review_required = True
        ndoc.notes.append("OCR or document submission processing failed; flagged for review.")
        return None, DocumentCompletenessErrorDetail(
            code="OCR_OR_SUBMISSION_FAILED",
            message=f"Processing failed for submitted document '{ndoc.document_id}'.",
            related_document_id=ndoc.document_id,
        )

    if ndoc.submission_status == "withdrawn":
        ndoc.evaluation_status = "unmatched"
        ndoc.notes.append("Document submission marked as withdrawn.")
        return DocumentCompletenessWarning(
            code="DOCUMENT_WITHDRAWN",
            message=f"Document '{ndoc.document_id}' was withdrawn before verification.",
            related_document_id=ndoc.document_id,
        ), None

    if ndoc.submission_status == "pending_upload":
        ndoc.evaluation_status = "incomplete"
        ndoc.human_review_required = True
        ndoc.notes.append("Document upload is pending.")
        return DocumentCompletenessWarning(
            code="DOCUMENT_PENDING_UPLOAD",
            message=f"Document '{ndoc.document_id}' upload is incomplete/pending.",
            related_document_id=ndoc.document_id,
        ), None

    if (
        ndoc.ocr_status == "unreadable"
        or ndoc.ocr_quality == "unreadable"
        or ndoc.classification_status == "unreadable"
        or ndoc.classified_type == "unreadable"
    ):
        ndoc.evaluation_status = "unreadable"
        ndoc.human_review_required = True
        ndoc.notes.append("Document is unreadable; OCR quality insufficient to verify content.")
        return DocumentCompletenessWarning(
            code="DOCUMENT_UNREADABLE",
            message=f"Submitted document '{ndoc.document_id}' is unreadable.",
            related_document_id=ndoc.document_id,
        ), None

    if ndoc.classification_status == "unsupported" or ndoc.classified_type == "unsupported_file":
        ndoc.evaluation_status = "requires_manual_review"
        ndoc.human_review_required = True
        ndoc.notes.append("Submitted file type is unsupported or rejected by pre-check.")
        return None, DocumentCompletenessErrorDetail(
            code="UNSUPPORTED_DOCUMENT_TYPE",
            message=f"Document '{ndoc.document_id}' has unsupported file/type classification.",
            related_document_id=ndoc.document_id,
        )

    if ndoc.expiry_status == "expired":
        ndoc.evaluation_status = "requires_manual_review"
        ndoc.human_review_required = True
        return None, None

    if (
        ndoc.classification_source == "client_untrusted"
        or ndoc.classified_type == "unknown"
        or ndoc.classification_status in ("uncertain", "unknown")
        or ndoc.classification_confidence < confidence_threshold
    ):
        ndoc.evaluation_status = "uncertain_match"
        ndoc.human_review_required = True
        ndoc.notes.append(
            f"Classification '{ndoc.classified_type}' ({ndoc.classification_status}, "
            f"confidence={ndoc.classification_confidence:.2f}) is uncertain or below threshold {confidence_threshold:.2f}."
        )
        return DocumentCompletenessWarning(
            code="UNCERTAIN_CLASSIFICATION",
            message=f"Document '{ndoc.document_id}' classification is uncertain or low-confidence.",
            related_document_id=ndoc.document_id,
        ), None

    if ndoc.ocr_status == "partial_success" or ndoc.ocr_quality == "partially_readable":
        ndoc.human_review_required = True
        ndoc.notes.append("Partial OCR readability detected; human verification advised.")

    return None, None


def _match_documents_to_requirements(
    *,
    requirements: Sequence[DocumentRequirement],
    docs: Sequence[_NormalizedDoc],
    context: PropertyVerificationContext,
    require_review_uncertain: bool,
) -> tuple[list[DocumentRequirementResult], list[DocumentCompletenessWarning]]:
    warnings: list[DocumentCompletenessWarning] = []
    indexed_reqs = list(enumerate(requirements))
    ordered_reqs = sorted(indexed_reqs, key=lambda pair: (0 if pair[1].required else 1, pair[0]))

    used_document_ids: set[str] = set()
    results_by_idx: dict[int, DocumentRequirementResult] = {}

    for orig_idx, req in ordered_reqs:
        is_applicable, app_reason = _evaluate_requirement_conditions(req, context)
        if not is_applicable:
            results_by_idx[orig_idx] = DocumentRequirementResult(
                requirement_id=req.requirement_id,
                document_type=req.document_type,
                display_name=req.display_name,
                required=req.required,
                is_applicable=False,
                applicability_reason=app_reason,
                status="not_applicable",
                matched_document_ids=[],
                alternative_used=False,
                satisfied_count=0,
                required_count=0,
                missing_count=0,
                human_review_required=False,
                notes=[app_reason or "Condition not applicable."],
            )
            continue

        allowed_primary = set(req.accepted_document_types)
        allowed_alts = set(req.alternative_document_types) if req.allow_alternative_document else set()
        all_target_types = allowed_primary | allowed_alts

        matched_ids: list[str] = []
        alternative_used = False
        req_review = False
        req_notes: list[str] = []

        unusable_reasons: list[SubmittedDocEvaluationStatus] = []
        expired_candidate = False
        uncertain_candidate = False
        duplicate_candidate = False

        for pass_types, is_alt_pass in ((allowed_primary, False), (allowed_alts, True)):
            if not pass_types or len(matched_ids) >= req.maximum_quantity:
                continue
            for ndoc in docs:
                if len(matched_ids) >= req.maximum_quantity:
                    break
                if ndoc.document_id in matched_ids:
                    continue
                if not req.allow_shared_document and ndoc.document_id in used_document_ids:
                    continue
                if ndoc.classified_type not in pass_types:
                    continue

                if ndoc.evaluation_status in ("processing_failed", "unreadable"):
                    unusable_reasons.append("unreadable")
                    req_notes.append(f"Candidate '{ndoc.document_id}' was unreadable/failed OCR.")
                    continue
                if ndoc.evaluation_status == "duplicate":
                    duplicate_candidate = True
                    continue
                if ndoc.expiry_status == "expired":
                    expired_candidate = True
                    req_notes.append(f"Candidate '{ndoc.document_id}' is expired ({ndoc.expiry_date_iso}).")
                    continue
                if ndoc.expiry_status == "expiry_requires_review":
                    req_review = True
                    req_notes.append(f"Candidate '{ndoc.document_id}' has ambiguous/invalid expiry date.")
                    continue
                if req.expiry_check_required and ndoc.expiry_status == "expiry_unknown":
                    ndoc.evaluation_status = "incomplete"
                    ndoc.missing_expected_fields.append("expiry_date")
                    unusable_reasons.append("incomplete")
                    req_notes.append(f"Candidate '{ndoc.document_id}' missing required expiry_date.")
                    continue
                if ndoc.evaluation_status == "incomplete":
                    unusable_reasons.append("incomplete")
                    continue
                if (
                    ndoc.evaluation_status == "uncertain_match"
                    or ndoc.classification_confidence < req.confidence_threshold
                ):
                    uncertain_candidate = True
                    req_notes.append(
                        f"Candidate '{ndoc.document_id}' confidence ({ndoc.classification_confidence:.2f}) "
                        f"is uncertain or below {req.confidence_threshold:.2f}."
                    )
                    if ndoc.evaluation_status == "unmatched":
                        ndoc.evaluation_status = "uncertain_match"
                        ndoc.human_review_required = True
                    continue

                if req.required_fields:
                    missing_f = [f for f in req.required_fields if f not in ndoc.extracted_fields]
                    if missing_f:
                        ndoc.evaluation_status = "incomplete"
                        ndoc.missing_expected_fields = sorted(set(ndoc.missing_expected_fields + missing_f))
                        ndoc.human_review_required = True
                        unusable_reasons.append("incomplete")
                        req_notes.append(
                            f"Candidate '{ndoc.document_id}' missing expected field(s): {', '.join(missing_f)}."
                        )
                        continue

                matched_ids.append(ndoc.document_id)
                ndoc.matched_requirement_ids.append(req.requirement_id)
                ndoc.evaluation_status = "matched"
                used_document_ids.add(ndoc.document_id)
                if is_alt_pass:
                    alternative_used = True
                    req_notes.append(
                        f"Matched using accepted alternative document type '{ndoc.classified_type}'."
                    )

        req_count = req.minimum_quantity if req.required else 0
        satisfied_count = len(matched_ids)
        missing_count = max(0, req_count - satisfied_count)

        if satisfied_count >= req.minimum_quantity and req.minimum_quantity > 0:
            req_status: RequirementMatchStatus = "matched"
        elif not req.required and satisfied_count > 0:
            req_status = "matched"
        elif "unreadable" in unusable_reasons:
            req_status = "unreadable"
            req_review = True
        elif "incomplete" in unusable_reasons:
            req_status = "incomplete"
            req_review = True
        elif expired_candidate or req_review:
            req_status = "requires_manual_review"
            req_review = True
        elif uncertain_candidate:
            req_status = "uncertain_match"
            req_review = True if require_review_uncertain else False
        elif duplicate_candidate and satisfied_count == 0:
            req_status = "duplicate"
            req_review = True
        else:
            req_status = "missing"
            if not req.required:
                req_notes.append("Optional document not provided.")

        extra_matching = [
            d.document_id
            for d in docs
            if d.classified_type in all_target_types
            and d.evaluation_status == "unmatched"
            and d.document_id not in matched_ids
        ]
        if extra_matching:
            req_review = True
            req_notes.append(
                f"Additional matching submission(s) exceed maximum quantity ({req.maximum_quantity}): {', '.join(extra_matching)}."
            )
            warnings.append(
                DocumentCompletenessWarning(
                    code="EXCESS_DOCUMENTS_FOR_REQUIREMENT",
                    message=f"Additional document(s) submitted beyond quantity limit for '{req.requirement_id}'.",
                    related_requirement_id=req.requirement_id,
                )
            )

        results_by_idx[orig_idx] = DocumentRequirementResult(
            requirement_id=req.requirement_id,
            document_type=req.document_type,
            display_name=req.display_name,
            required=req.required,
            is_applicable=True,
            applicability_reason=None,
            status=req_status,
            matched_document_ids=matched_ids,
            alternative_used=alternative_used,
            satisfied_count=satisfied_count,
            required_count=req_count,
            missing_count=missing_count,
            human_review_required=req_review,
            notes=req_notes,
        )

    return [results_by_idx[i] for i in range(len(requirements))], warnings


def _calculate_completeness_score(requirement_results: Sequence[DocumentRequirementResult]) -> float:
    applicable_required = [
        r for r in requirement_results if r.is_applicable and r.required and r.required_count > 0
    ]
    if not applicable_required:
        return 1.0 if requirement_results else 0.0
    total_credit = sum(
        min(r.satisfied_count, r.required_count) / float(r.required_count)
        for r in applicable_required
    )
    return round(total_credit / float(len(applicable_required)), 4)


def _run_optional_llm_assistance(
    *,
    validated_input: DocumentCompletenessInput,
    overall_status: OverallCompletenessStatus,
    completeness_score: float,
    requirement_results: Sequence[DocumentRequirementResult],
    document_assessments: Sequence[SubmittedDocumentAssessment],
    requirements: Sequence[DocumentRequirement],
    llm: Optional[Any],
) -> DocumentCompletenessSummary:
    req_alts = {
        r.requirement_id: list(r.alternative_document_types)
        for r in requirements
        if r.allow_alternative_document and r.alternative_document_types
    }
    sanitized_findings = {
        "requirements": [
            {
                "requirement_id": r.requirement_id,
                "display_name": _safe_redact(r.display_name),
                "required": r.required,
                "is_applicable": r.is_applicable,
                "status": r.status,
                "configured_alternatives": req_alts.get(r.requirement_id, []),
                "notes": [_safe_redact(n) for n in r.notes[:5]],
            }
            for r in requirement_results
        ],
        "documents": [
            {
                "document_id": d.document_id,
                "classified_type": d.classified_document_type,
                "evaluation_status": d.evaluation_status,
                "expiry_status": d.expiry_status,
                "missing_expected_fields": d.missing_expected_fields,
            }
            for d in document_assessments
        ],
    }

    messages = build_completeness_assistance_messages(
        verification_id=validated_input.verification_id,
        scenario=validated_input.verification_scenario,
        overall_status=overall_status,
        completeness_score=completeness_score,
        sanitized_findings=sanitized_findings,
    )

    client = llm if llm is not None else create_groq_llm(error_cls=DocumentCompletenessLLMError)

    def _invoke():
        return invoke_structured_with_json_mode_fallback(
            client,
            CompletenessLLMAssistanceOutput,
            messages,
            logger=logger,
        )

    try:
        with ThreadPoolExecutor(max_workers=1) as pool:
            raw_res = pool.submit(_invoke).result(timeout=validated_input.llm_timeout_seconds)
    except (FutureTimeoutError, TimeoutError) as exc:
        raise DocumentCompletenessTimeoutError(
            f"Optional completeness LLM assistance timed out after {validated_input.llm_timeout_seconds}s."
        ) from exc
    except DocumentCompletenessError:
        raise
    except Exception as exc:
        msg = str(exc).lower()
        if "timeout" in msg:
            raise DocumentCompletenessTimeoutError(
                f"Optional completeness LLM assistance timed out after {validated_input.llm_timeout_seconds}s."
            ) from exc
        raise DocumentCompletenessLLMError(
            "Completeness LLM assistance request failed cleanly."
        ) from exc

    try:
        if isinstance(raw_res, CompletenessLLMAssistanceOutput):
            parsed = raw_res
        elif isinstance(raw_res, Mapping):
            parsed = CompletenessLLMAssistanceOutput.model_validate(raw_res)
        else:
            raise DocumentCompletenessLLMError(
                "Completeness LLM assistance returned an unexpected output type."
            )
    except ValidationError as exc:
        raise DocumentCompletenessLLMError(
            "Completeness LLM assistance output failed schema validation."
        ) from exc

    return DocumentCompletenessSummary(
        narrative_summary=_safe_redact(parsed.narrative_summary),
        unsatisfied_explanations=[_safe_redact(x) for x in parsed.unsatisfied_explanations],
        suggested_alternatives=[_safe_redact(x) for x in parsed.suggested_alternatives],
        llm_assisted=True,
    )


def _build_deterministic_summary(
    *,
    scenario: str,
    overall_status: OverallCompletenessStatus,
    completeness_score: float,
    requirement_results: Sequence[DocumentRequirementResult],
    requirements: Sequence[DocumentRequirement],
) -> DocumentCompletenessSummary:
    req_map = {r.requirement_id: r for r in requirements}
    explanations: list[str] = []
    alternatives: list[str] = []

    for res in requirement_results:
        if not res.is_applicable or res.status == "matched" or not res.required:
            continue
        explanations.append(f"{res.display_name} ({res.requirement_id}): status is '{res.status}'.")
        cfg = req_map.get(res.requirement_id)
        if cfg and cfg.allow_alternative_document and cfg.alternative_document_types:
            alternatives.append(
                f"For {res.requirement_id}, accepted alternatives include: "
                f"{', '.join(cfg.alternative_document_types)}."
            )

    narrative = (
        f"Scenario '{scenario}' evaluated with status '{overall_status}' and "
        f"completeness score {completeness_score:.2f}. Completeness check does not "
        f"verify authenticity or legal ownership."
    )
    return DocumentCompletenessSummary(
        narrative_summary=narrative,
        unsatisfied_explanations=explanations,
        suggested_alternatives=alternatives,
        llm_assisted=False,
    )


def _emit_safe_completeness_log(output: DocumentCompletenessOutput) -> None:
    logger.info(
        "Document completeness evaluated: verification_id=%s scenario=%s status=%s score=%.4f "
        "satisfied=%d/%d duplicates=%d unreadable=%d expired=%d review=%s",
        output.verification_id,
        output.scenario,
        output.overall_status,
        output.completeness_score,
        output.satisfied_requirements,
        output.required_requirements,
        len(output.duplicate_documents),
        len(output.unreadable_documents),
        len(output.expired_documents),
        output.human_review_required,
    )


def evaluate_document_completeness(
    completeness_input: DocumentCompletenessInput | Mapping[str, Any],
    *,
    llm: Optional[Any] = None,
) -> DocumentCompletenessOutput:
    """Evaluate a property document package against configurable completeness requirements."""
    validated_input = _validate_and_coerce_input(completeness_input)
    requirements = (
        list(validated_input.requirement_configuration)
        if validated_input.requirement_configuration is not None
        else get_default_requirement_template(
            validated_input.verification_scenario,
            validated_input.configuration_version,
        )
    )

    warnings: list[DocumentCompletenessWarning] = []
    errors: list[DocumentCompletenessErrorDetail] = []

    if not validated_input.submitted_documents:
        warnings.append(
            DocumentCompletenessWarning(
                code="EMPTY_SUBMISSION",
                message="No documents were submitted for completeness evaluation.",
            )
        )

    normalized_docs = [_normalize_submitted_document(doc) for doc in validated_input.submitted_documents]

    expiry_required_types: set[DocumentType] = set()
    min_threshold_by_type: dict[DocumentType, float] = {}
    for req in requirements:
        target_types = list(req.accepted_document_types) + (
            list(req.alternative_document_types) if req.allow_alternative_document else []
        )
        for dtype in target_types:
            if req.expiry_check_required:
                expiry_required_types.add(dtype)
            prev = min_threshold_by_type.get(dtype)
            if prev is None or req.confidence_threshold < prev:
                min_threshold_by_type[dtype] = req.confidence_threshold

    for ndoc in normalized_docs:
        exp_warn, exp_err = _assess_expiry_for_doc(
            ndoc,
            evaluation_date=validated_input.evaluation_date,
            date_pref=validated_input.date_format_preference,
            force_expiry_check=ndoc.classified_type in expiry_required_types,
        )
        if exp_warn:
            warnings.append(exp_warn)
        if exp_err:
            errors.append(exp_err)

    duplicate_groups, dup_warnings = _detect_duplicates(normalized_docs)
    warnings.extend(dup_warnings)

    for ndoc in normalized_docs:
        thresh = min_threshold_by_type.get(ndoc.classified_type, 0.70)
        w, e = _evaluate_initial_doc_readiness(ndoc, confidence_threshold=thresh)
        if w:
            warnings.append(w)
        if e:
            errors.append(e)

    requirement_results, match_warnings = _match_documents_to_requirements(
        requirements=requirements,
        docs=normalized_docs,
        context=validated_input.property_context,
        require_review_uncertain=validated_input.require_human_review_for_uncertain_matches,
    )
    warnings.extend(match_warnings)

    document_assessments = [
        SubmittedDocumentAssessment(
            document_id=d.document_id,
            safe_display_identifier=d.safe_display_id,
            submission_status=d.submission_status,  # type: ignore[arg-type]
            classified_document_type=d.classified_type,
            classification_status=d.classification_status,
            classification_confidence=d.classification_confidence,
            classification_source=d.classification_source,  # type: ignore[arg-type]
            ocr_status=d.ocr_status,
            ocr_quality=d.ocr_quality,  # type: ignore[arg-type]
            evaluation_status=d.evaluation_status,
            matched_requirement_ids=d.matched_requirement_ids,
            duplicate_of_document_id=d.duplicate_of_document_id,
            duplicate_reason=d.duplicate_reason,
            expiry_status=d.expiry_status,
            expiry_date_iso=d.expiry_date_iso,
            missing_expected_fields=d.missing_expected_fields,
            human_review_required=d.human_review_required,
            security_flags=d.security_flags,
            notes=d.notes,
        )
        for d in normalized_docs
    ]

    applicable_required = [r for r in requirement_results if r.is_applicable and r.required]
    satisfied_required = [r for r in applicable_required if r.status == "matched"]
    missing_reqs = [
        r.requirement_id
        for r in requirement_results
        if r.is_applicable and r.required and r.status == "missing"
    ]
    not_applicable_reqs = [r.requirement_id for r in requirement_results if not r.is_applicable]

    unreadable_docs = [
        d.document_id for d in normalized_docs if d.evaluation_status in ("unreadable", "processing_failed")
    ]
    incomplete_docs = [d.document_id for d in normalized_docs if d.evaluation_status == "incomplete"]
    expired_docs = [d.document_id for d in normalized_docs if d.expiry_status == "expired"]
    uncertain_docs = [d.document_id for d in normalized_docs if d.evaluation_status == "uncertain_match"]

    completeness_score = _calculate_completeness_score(requirement_results)

    human_review_required = bool(
        not validated_input.submitted_documents
        or any(r.human_review_required for r in requirement_results)
        or any(d.human_review_required for d in normalized_docs)
        or bool(duplicate_groups)
        or bool(unreadable_docs)
        or bool(incomplete_docs)
        or bool(expired_docs)
        or (validated_input.require_human_review_for_uncertain_matches and bool(uncertain_docs))
        or bool(errors)
    )

    all_required_satisfied = len(satisfied_required) == len(applicable_required)
    if normalized_docs and len(unreadable_docs) == len(normalized_docs) and not satisfied_required:
        overall_status: OverallCompletenessStatus = "unreadable_submission"
    elif not all_required_satisfied or missing_reqs:
        overall_status = "incomplete"
    elif human_review_required:
        overall_status = "needs_review"
    else:
        overall_status = "complete"

    if overall_status == "complete" and (completeness_score < 1.0 or human_review_required):
        overall_status = "needs_review"

    if validated_input.enable_llm_assistance or llm is not None:
        summary = _run_optional_llm_assistance(
            validated_input=validated_input,
            overall_status=overall_status,
            completeness_score=completeness_score,
            requirement_results=requirement_results,
            document_assessments=document_assessments,
            requirements=requirements,
            llm=llm,
        )
    else:
        summary = _build_deterministic_summary(
            scenario=validated_input.verification_scenario,
            overall_status=overall_status,
            completeness_score=completeness_score,
            requirement_results=requirement_results,
            requirements=requirements,
        )

    try:
        output = DocumentCompletenessOutput(
            verification_id=validated_input.verification_id,
            scenario=validated_input.verification_scenario,
            overall_status=overall_status,
            completeness_score=completeness_score,
            total_requirements=len(requirement_results),
            required_requirements=len(applicable_required),
            satisfied_requirements=len(satisfied_required),
            missing_requirements=missing_reqs,
            duplicate_documents=duplicate_groups,
            unreadable_documents=unreadable_docs,
            incomplete_documents=incomplete_docs,
            expired_documents=expired_docs,
            not_applicable_requirements=not_applicable_reqs,
            uncertain_matches=uncertain_docs,
            human_review_required=human_review_required,
            requirement_results=requirement_results,
            document_assessments=document_assessments,
            warnings=warnings,
            errors=errors,
            configuration_version=validated_input.configuration_version,
            evaluation_timestamp=datetime.now(timezone.utc).isoformat(),
            assessment_summary=summary,
        )
    except ValidationError as exc:
        raise DocumentCompletenessOutputValidationError(
            "Generated DocumentCompletenessOutput failed validation."
        ) from exc

    _emit_safe_completeness_log(output)
    return output

