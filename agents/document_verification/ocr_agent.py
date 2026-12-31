"""PROPVERSE AI — OCR & Data Extraction Agent for Dubai Real-Estate Documents.

Executes end-to-end validation, PDF native + Tesseract OCR extraction, document-aware
deterministic field parsing, optional Groq LLM-assisted extraction (with PII redaction),
and seamless integration with the Dubai Document Classification Agent.
"""

from __future__ import annotations

from datetime import datetime, timezone
import logging
import re
from typing import Any, Mapping, Optional, Sequence

from dotenv import load_dotenv
from langchain_openai import ChatOpenAI
from pydantic import ValidationError

from agents.document_verification.classification_agent import (
    classify_document,
    detect_prompt_injection,
    redact_sensitive_information,
)
from agents.llm_config import create_groq_llm, invoke_structured_with_json_mode_fallback
from prompts.ocr_extraction_prompt import build_ocr_extraction_messages
from schemas.document_schema import DocumentClassificationInput, OCRMetadata
from schemas.ocr_schema import (
    OCRConfigurationError,
    OCRDocumentInput,
    OCRDocumentOutput,
    OCRExtractedField,
    OCRExtractionError,
    OCRInputValidationError,
    OCRLLMExtractionResult,
    OCRPageResult,
    OCRProcessingError,
    OCRTimeoutError,
)
from services.document_file_validation import validate_ocr_document_bytes
from services.document_ocr_service import OCREngineBackend, run_document_ocr

logger = logging.getLogger(__name__)

# Deterministic field-extraction patterns (English + Arabic labels; bounded quantifiers).
_EXTRACTION_RULES: tuple[tuple[str, str, re.Pattern[str]], ...] = (
    # Title Deed & Ownership
    ("title_deed_number", "string", re.compile(r"(?i)\b(?:title\s*deed\s*(?:no\.?|number|#)|رقم\s*السند)\s*[:\-]?\s*([A-Z0-9\-/]{3,40})")),
    ("oqood_reference", "string", re.compile(r"(?i)\b(?:oqood\s*(?:ref(?:erence)?|no\.?|number|#)|عقود)\s*[:\-]?\s*([A-Z0-9\-/]{3,40})")),
    ("dld_reference", "string", re.compile(r"(?i)\b(?:dld\s*(?:ref(?:erence)?|no\.?|number)|certificate\s*no\.?)\s*[:\-]?\s*([A-Z0-9\-/]{3,40})")),
    ("owner_name", "string", re.compile(r"(?im)^[^\S\r\n]*(?:owner\s*name|registered\s*owner|المالك)\s*[:\-]\s*([^\r\n]{2,100})$")),
    ("buyer_name", "string", re.compile(r"(?im)^[^\S\r\n]*(?:buyer\s*name|purchaser)\s*[:\-]\s*([^\r\n]{2,100})$")),
    ("developer_name", "string", re.compile(r"(?im)^[^\S\r\n]*(?:developer(?:\s*name)?|master\s*developer)\s*[:\-]\s*([^\r\n]{2,100})$")),
    ("project_name", "string", re.compile(r"(?im)^[^\S\r\n]*(?:project(?:\s*name)?)\s*[:\-]\s*([^\r\n]{2,100})$")),
    ("property_number", "string", re.compile(r"(?i)\b(?:property\s*(?:no\.?|number|ref(?:erence)?))\s*[:\-]?\s*([A-Z0-9\-/]{2,40})")),
    ("plot_number", "string", re.compile(r"(?i)\b(?:plot\s*(?:no\.?|number|#)|رقم\s*الأرض)\s*[:\-]?\s*([A-Z0-9\-/]{2,30})")),
    ("land_number", "string", re.compile(r"(?i)\b(?:land\s*(?:no\.?|number))\s*[:\-]?\s*([A-Z0-9\-/]{2,30})")),
    ("unit_number", "string", re.compile(r"(?i)\b(?:unit(?:\s*(?:no\.?|number|#))?|apartment\s*no\.?|villa\s*no\.?)\s*[:\-]?\s*([A-Z0-9\-]{1,25})")),
    ("building_name", "string", re.compile(r"(?im)^[^\S\r\n]*(?:building(?:\s*name)?|tower)\s*[:\-]\s*([^\r\n]{2,100})$")),
    ("community", "string", re.compile(r"(?im)^[^\S\r\n]*(?:community|area|master\s*community|district|المنطقة)\s*[:\-]\s*([^\r\n]{2,100})$")),
    ("property_type", "string", re.compile(r"(?im)^[^\S\r\n]*(?:property\s*type|type)\s*[:\-]\s*([^\r\n]{2,60})$")),
    ("property_usage", "string", re.compile(r"(?im)^[^\S\r\n]*(?:property\s*usage|usage)\s*[:\-]\s*([^\r\n]{2,60})$")),
    ("property_area", "area", re.compile(r"(?i)\b(?:property\s*area|suite\s*area|total\s*area|built[- ]?up\s*area|area|المساحة)\s*[:\-]?\s*([0-9][0-9,\.]{0,14})\s*(?:sq\.?\s*ft|sq\.?\s*m|sqft|sqm|m2|ft2|متر)?")),
    ("area_unit", "string", re.compile(r"(?i)\b[0-9][0-9,\.]{0,14}\s*(sq\.?\s*ft|sq\.?\s*m|sqft|sqm|m2|ft2)\b")),
    ("ownership_share", "string", re.compile(r"(?i)\b(?:ownership\s*share|share)\s*[:\-]?\s*([0-9]{1,3}(?:\.[0-9]{1,2})?\s*%?)")),
    ("purchase_value", "amount", re.compile(r"(?i)\b(?:purchase\s*value|sale\s*price|contract\s*value|price)\s*[:\-]?\s*(?:AED|USD|د\.إ)?\s*([0-9][0-9,\.]{1,18})")),
    # Identity
    ("full_name", "string", re.compile(r"(?im)^[^\S\r\n]*(?:full\s*name|name|الاسم)\s*[:\-]\s*([^\r\n]{2,100})$")),
    ("identity_number", "id", re.compile(r"\b(784[-.\s_]?\d{4}[-.\s_]?\d{7}[-.\s_]?\d)\b")),
    ("passport_number", "id", re.compile(r"(?i)\b(?:passport\s*(?:no\.?|number|#))\s*[:\-]?\s*([A-Z0-9]{5,15})")),
    ("nationality", "string", re.compile(r"(?im)^[^\S\r\n]*(?:nationality|country\s*of\s*citizenship|الجنسية)\s*[:\-]\s*([^\r\n]{2,60})$")),
    ("date_of_birth", "date", re.compile(r"(?i)\b(?:dob|date\s+of\s+birth|birth\s+date|born)\s*[:\-]?\s*(\d{1,4}[/\-.]\d{1,2}[/\-.]\d{2,4}|\d{1,2}\s+[A-Za-z]{3,9}\s+\d{4})")),
    ("gender", "string", re.compile(r"(?i)\b(?:gender|sex)\s*[:\-]?\s*(male|female|m|f)\b")),
    # Map / Building / Mortgage / NOC / Utility
    ("plan_reference", "string", re.compile(r"(?i)\b(?:plan\s*ref(?:erence)?|drawing\s*(?:no\.?|number))\s*[:\-]?\s*([A-Z0-9\-/]{2,40})")),
    ("municipality_reference", "string", re.compile(r"(?i)\b(?:municipality\s*ref(?:erence)?|dm\s*ref(?:erence)?|trakhees\s*ref)\s*[:\-]?\s*([A-Z0-9\-/]{2,40})")),
    ("bank_name", "string", re.compile(r"(?im)^[^\S\r\n]*(?:bank(?:\s*name)?|lender)\s*[:\-]\s*([^\r\n]{2,100})$")),
    ("borrower_name", "string", re.compile(r"(?im)^[^\S\r\n]*(?:borrower(?:\s*name)?|mortgagor)\s*[:\-]\s*([^\r\n]{2,100})$")),
    ("mortgage_reference", "string", re.compile(r"(?i)\b(?:mortgage\s*(?:ref(?:erence)?|no\.?|number)|loan\s*ref)\s*[:\-]?\s*([A-Z0-9\-/]{2,40})")),
    ("outstanding_liability", "amount", re.compile(r"(?i)\b(?:outstanding\s*(?:liability|balance)|loan\s*balance)\s*[:\-]?\s*(?:AED|USD)?\s*([0-9][0-9,\.]{1,18})")),
    ("currency", "string", re.compile(r"\b(AED|USD|EUR|GBP)\b")),
    ("noc_reference", "string", re.compile(r"(?i)\b(?:noc\s*(?:ref(?:erence)?|no\.?|number))\s*[:\-]?\s*([A-Z0-9\-/]{2,40})")),
    ("building_permit_number", "string", re.compile(r"(?i)\b(?:building\s*permit\s*(?:no\.?|number|ref)?|permit\s*(?:no\.?|number))\s*[:\-]?\s*([A-Z0-9\-/]{2,40})")),
    ("approval_reference", "string", re.compile(r"(?i)\b(?:approval\s*(?:ref(?:erence)?|no\.?|number)|completion\s*certificate\s*no\.?)\s*[:\-]?\s*([A-Z0-9\-/]{2,40})")),
    ("utility_provider", "string", re.compile(r"(?im)^[^\S\r\n]*(?:utility\s*provider|provider)\s*[:\-]\s*([^\r\n]{2,80})$")),
    ("account_reference", "string", re.compile(r"(?i)\b(?:account\s*(?:no\.?|number|ref(?:erence)?)|contract\s*account)\s*[:\-]?\s*([A-Z0-9\-]{4,30})")),
    ("premise_number", "string", re.compile(r"(?i)\b(?:premise\s*(?:no\.?|number)|makani\s*(?:no\.?|number)?)\s*[:\-]?\s*([0-9\-\s]{5,20})")),
    ("billing_period", "string", re.compile(r"(?im)^[^\S\r\n]*(?:billing\s*period|period)\s*[:\-]\s*([^\r\n]{3,60})$")),
    # Dates (ordered clearly so Issue / Registration / Expiry remain distinct)
    ("issue_date", "date", re.compile(r"(?i)\b(?:issue\s*date|issued\s*on)\s*[:\-]?\s*(\d{1,4}[/\-.]\d{1,2}[/\-.]\d{2,4}|\d{1,2}\s+[A-Za-z]{3,9}\s+\d{4})")),
    ("registration_date", "date", re.compile(r"(?i)\b(?:registration\s*date|registered\s*on)\s*[:\-]?\s*(\d{1,4}[/\-.]\d{1,2}[/\-.]\d{2,4}|\d{1,2}\s+[A-Za-z]{3,9}\s+\d{4})")),
    ("contract_date", "date", re.compile(r"(?i)\b(?:contract\s*date)\s*[:\-]?\s*(\d{1,4}[/\-.]\d{1,2}[/\-.]\d{2,4}|\d{1,2}\s+[A-Za-z]{3,9}\s+\d{4})")),
    ("expiry_date", "date", re.compile(r"(?i)\b(?:expiry\s*date|valid\s*until|expires\s*on)\s*[:\-]?\s*(\d{1,4}[/\-.]\d{1,2}[/\-.]\d{2,4}|\d{1,2}\s+[A-Za-z]{3,9}\s+\d{4})")),
)

_TD3_LINE1_RE = re.compile(r"\b(P<[A-Z]{3}[A-Z0-9<]{10,})")
_TD3_LINE2_RE = re.compile(r"\b([A-Z0-9]{9}\d([A-Z]{3})(\d{6})\d([MFX<])(\d{6})\d[A-Z0-9<]{8,})")
_ISSUING_AUTHORITY_MARKERS: tuple[tuple[str, str], ...] = (
    ("Dubai Land Department", "Dubai Land Department"),
    ("دائرة الأراضي والأملاك", "Dubai Land Department"),
    ("Dubai Municipality", "Dubai Municipality"),
    ("Trakhees", "Trakhees"),
    ("Federal Authority for Identity", "Federal Authority for Identity, Citizenship, Customs & Port Security (ICP)"),
    ("DEWA", "Dubai Electricity and Water Authority (DEWA)"),
    ("Dubai Electricity and Water Authority", "Dubai Electricity and Water Authority (DEWA)"),
)


def _normalize_field_value(kind: str, raw_val: str) -> str:
    cleaned = " ".join(raw_val.split()).strip()
    if kind == "date":
        for fmt in ("%d/%m/%Y", "%d-%m-%Y", "%Y-%m-%d", "%Y/%m/%d", "%d %b %Y", "%d %B %Y"):
            try:
                return datetime.strptime(cleaned, fmt).strftime("%Y-%m-%d")
            except ValueError:
                continue
        return cleaned
    if kind in ("area", "amount"):
        return cleaned.replace(",", "")
    if kind == "id":
        return cleaned.upper().replace(" ", "")
    return cleaned


def _format_mrz_date(yymmdd: str, *, assume_future: bool = False) -> str:
    yy = int(yymmdd[0:2])
    mm = yymmdd[2:4]
    dd = yymmdd[4:6]
    century = 2000 if (assume_future or yy <= 30) else 1900
    return f"{century + yy}-{mm}-{dd}"


def extract_structured_fields_deterministic(
    page_results: Sequence[OCRPageResult],
) -> list[OCRExtractedField]:
    """Deterministically extract grounded Dubai property and identity fields from OCR pages."""
    extracted: list[OCRExtractedField] = []
    seen_names: set[str] = set()

    for page in page_results:
        if page.extraction_method in ("failed", "blank") or not page.extracted_text.strip():
            continue
        text = page.extracted_text
        base_conf = round(max(0.1, min(0.98, page.confidence_score)), 3)

        # 1. Regex label extraction
        for field_name, kind, pattern in _EXTRACTION_RULES:
            if field_name in seen_names:
                continue
            match = pattern.search(text)
            if not match:
                continue
            raw_val = match.group(1).strip()
            if not raw_val:
                continue
            seen_names.add(field_name)
            extracted.append(
                OCRExtractedField(
                    field_name=field_name,
                    field_value=raw_val,
                    normalized_value=_normalize_field_value(kind, raw_val),
                    source_page=page.page_number,
                    confidence_score=base_conf,
                    extraction_method="deterministic_regex",
                    validation_status="valid" if base_conf >= 0.70 else "suspect",
                    requires_human_review=base_conf < 0.70,
                )
            )

        # 2. Known issuing authority marker detection
        if "issuing_authority" not in seen_names:
            low = text.lower()
            for marker, normalized_auth in _ISSUING_AUTHORITY_MARKERS:
                if marker.lower() in low or marker in text:
                    seen_names.add("issuing_authority")
                    extracted.append(
                        OCRExtractedField(
                            field_name="issuing_authority",
                            field_value=marker,
                            normalized_value=normalized_auth,
                            source_page=page.page_number,
                            confidence_score=base_conf,
                            extraction_method="deterministic_regex",
                            validation_status="valid" if base_conf >= 0.70 else "suspect",
                            requires_human_review=base_conf < 0.70,
                        )
                    )
                    break

        # 3. Passport TD3 MRZ parsing
        mrz1 = _TD3_LINE1_RE.search(text)
        mrz2 = _TD3_LINE2_RE.search(text)
        if (mrz1 or mrz2) and "mrz_information" not in seen_names:
            mrz_raw = "\n".join(m.group(1) for m in (mrz1, mrz2) if m)
            seen_names.add("mrz_information")
            extracted.append(
                OCRExtractedField(
                    field_name="mrz_information",
                    field_value=mrz_raw,
                    normalized_value=mrz_raw,
                    source_page=page.page_number,
                    confidence_score=base_conf,
                    extraction_method="mrz_parser",
                    validation_status="valid" if base_conf >= 0.70 else "suspect",
                    requires_human_review=base_conf < 0.70,
                )
            )
        if mrz2:
            passport_no = mrz2.group(1)[:9].rstrip("<")
            nat = mrz2.group(2)
            dob_iso = _format_mrz_date(mrz2.group(3), assume_future=False)
            gender_code = mrz2.group(4)
            exp_iso = _format_mrz_date(mrz2.group(5), assume_future=True)
            for fname, fval, fnorm in (
                ("passport_number", passport_no, passport_no),
                ("nationality", nat, nat),
                ("date_of_birth", mrz2.group(3), dob_iso),
                ("gender", gender_code, gender_code),
                ("expiry_date", mrz2.group(5), exp_iso),
            ):
                if fval and fname not in seen_names:
                    seen_names.add(fname)
                    extracted.append(
                        OCRExtractedField(
                            field_name=fname,
                            field_value=fval,
                            normalized_value=fnorm,
                            source_page=page.page_number,
                            confidence_score=base_conf,
                            extraction_method="mrz_parser",
                            validation_status="valid" if base_conf >= 0.70 else "suspect",
                            requires_human_review=base_conf < 0.70,
                        )
                    )

    return extracted


def _create_groq_llm() -> Any:
    return create_groq_llm(
        error_cls=OCRConfigurationError,
        dotenv_loader=load_dotenv,
        chat_openai_cls=ChatOpenAI,
    )


def _run_llm_assisted_extraction(
    *,
    doc_input: OCRDocumentInput,
    page_results: Sequence[OCRPageResult],
    existing_fields: Sequence[OCRExtractedField],
    llm: Optional[Any] = None,
) -> tuple[list[OCRExtractedField], bool, bool]:
    """Optional Groq-assisted field extraction with prompt-injection & PII safeguards."""
    page_blocks = [
        f"[Page {p.page_number}]\n{p.extracted_text}"
        for p in page_results
        if p.extraction_method not in ("failed", "blank") and p.extracted_text.strip()
    ]
    if not page_blocks:
        return [], False, False

    raw_combined = "\n\n".join(page_blocks)
    injection_detected = detect_prompt_injection(raw_combined)
    sanitized_text, pii_redacted = redact_sensitive_information(raw_combined)
    sanitized_text = sanitized_text[: doc_input.processing_config.max_llm_text_chars]

    messages = build_ocr_extraction_messages(
        document_type_hint=doc_input.document_type_hint,
        sanitized_page_text=sanitized_text,
    )
    client = llm if llm is not None else _create_groq_llm()

    try:
        raw_res = invoke_structured_with_json_mode_fallback(
            client,
            OCRLLMExtractionResult,
            messages,
            logger=logger,
        )
        if isinstance(raw_res, OCRLLMExtractionResult):
            parsed = raw_res
        elif isinstance(raw_res, Mapping):
            parsed = OCRLLMExtractionResult.model_validate(raw_res)
        else:
            raise OCRExtractionError("LLM extraction returned unexpected output type.")
    except OCRProcessingError:
        raise
    except Exception as exc:
        name = type(exc).__name__.lower()
        if "timeout" in name or "timeout" in str(exc).lower() or "timed out" in str(exc).lower():
            raise OCRTimeoutError("LLM-assisted OCR extraction timed out.") from exc
        if isinstance(exc, ValidationError):
            raise OCRExtractionError("LLM-assisted OCR extraction returned invalid structured output.") from exc
        raise OCRExtractionError("LLM-assisted OCR extraction service failed.") from exc

    existing_names = {f.field_name for f in existing_fields}
    new_fields: list[OCRExtractedField] = []
    for item in parsed.fields:
        if item.field_name in existing_names:
            continue
        existing_names.add(item.field_name)
        new_fields.append(
            OCRExtractedField(
                field_name=item.field_name,
                field_value=item.field_value,
                normalized_value=item.field_value,
                source_page=item.source_page,
                confidence_score=item.confidence_score,
                extraction_method="llm_assisted",
                validation_status="unverified" if item.confidence_score >= 0.70 else "suspect",
                requires_human_review=injection_detected or item.confidence_score < 0.70,
            )
        )
    return new_fields, injection_detected, pii_redacted


def _emit_safe_ocr_audit_log(output: OCRDocumentOutput) -> None:
    logger.info(
        "document_ocr_audit document_id=%s timestamp=%s status=%s format=%s pages=%d/%d avg_conf=%.3f fields=%d flags=%s",
        output.document_id,
        datetime.now(timezone.utc).isoformat(),
        output.processing_status,
        output.detected_format,
        output.processed_pages,
        output.total_pages,
        output.quality_assessment.average_confidence,
        len(output.extracted_fields),
        ",".join(output.security_assessment.security_flags)
        if output.security_assessment.security_flags
        else "none",
    )


def run_ocr_and_extract(
    document_input: OCRDocumentInput | Mapping[str, Any],
    *,
    ocr_backend: Optional[OCREngineBackend] = None,
    llm: Optional[Any] = None,
) -> OCRDocumentOutput:
    """Validate raw document bytes, run native/OCR extraction, and extract structured Dubai fields."""
    try:
        validated_input = (
            document_input
            if isinstance(document_input, OCRDocumentInput)
            else OCRDocumentInput.model_validate(document_input)
        )
    except ValidationError as exc:
        raise OCRInputValidationError("Invalid OCR document input metadata.") from exc

    validated_binary = validate_ocr_document_bytes(validated_input)

    (
        page_results,
        metadata,
        quality_assessment,
        security_assessment,
        processing_status,
        warnings,
        errors,
    ) = run_document_ocr(
        validated_input,
        validated_binary,
        ocr_backend=ocr_backend,
    )

    # Combine usable page texts in strict page order without duplicate blank/failed clutter
    usable_texts = [
        p.extracted_text.strip()
        for p in sorted(page_results, key=lambda item: item.page_number)
        if p.extraction_method not in ("failed", "blank") and p.extracted_text.strip()
    ]
    combined_text = "\n\n".join(usable_texts)

    # Scan combined OCR text for prompt injection & PII presence cleanly before optional LLM
    if combined_text and detect_prompt_injection(combined_text):
        security_assessment.prompt_injection_detected = True
        if "prompt_injection_suspected" not in security_assessment.security_flags:
            security_assessment.security_flags.append("prompt_injection_suspected")

    if combined_text:
        _, has_pii = redact_sensitive_information(combined_text)
        if has_pii:
            security_assessment.pii_detected_and_protected = True
            if "pii_detected_in_ocr" not in security_assessment.security_flags:
                security_assessment.security_flags.append("pii_detected_in_ocr")

    extracted_fields = extract_structured_fields_deterministic(page_results)

    if (validated_input.processing_config.enable_llm_extraction or llm is not None) and combined_text:
        llm_fields, inj, pii_red = _run_llm_assisted_extraction(
            doc_input=validated_input,
            page_results=page_results,
            existing_fields=extracted_fields,
            llm=llm,
        )
        extracted_fields.extend(llm_fields)
        if inj and "prompt_injection_suspected" not in security_assessment.security_flags:
            security_assessment.prompt_injection_detected = True
            security_assessment.security_flags.append("prompt_injection_suspected")
        if pii_red:
            security_assessment.pii_detected_and_protected = True

    requires_human_review = bool(
        processing_status != "success"
        or quality_assessment.overall_quality != "readable"
        or bool(quality_assessment.missing_language_support)
        or security_assessment.prompt_injection_detected
        or any(f.requires_human_review for f in extracted_fields)
    )

    processed_pages = sum(1 for p in page_results if p.extraction_method != "failed")
    summary = (
        f"Processed {processed_pages}/{len(page_results)} page(s) as {metadata.detected_format.upper()} "
        f"with status '{processing_status}' and {len(extracted_fields)} extracted field(s)."
    )

    output = OCRDocumentOutput(
        document_id=validated_input.document_id,
        processing_status=processing_status,
        detected_format=validated_binary.detected_format,
        total_pages=len(page_results),
        processed_pages=processed_pages,
        page_results=page_results,
        extracted_fields=extracted_fields,
        combined_text=combined_text,
        document_metadata=metadata,
        quality_assessment=quality_assessment,
        security_assessment=security_assessment,
        warnings=warnings,
        errors=errors,
        requires_human_review=requires_human_review,
        processing_summary=summary,
    )
    _emit_safe_ocr_audit_log(output)
    return output


def run_ocr_and_classify_document(
    document_input: OCRDocumentInput | Mapping[str, Any],
    *,
    declared_jurisdiction: Optional[str] = None,
    ocr_backend: Optional[OCREngineBackend] = None,
    ocr_llm: Optional[Any] = None,
    classification_llm: Optional[Any] = None,
) -> OCRDocumentOutput:
    """Run full validated OCR extraction followed by Dubai Document Classification Agent."""
    ocr_output = run_ocr_and_extract(
        document_input,
        ocr_backend=ocr_backend,
        llm=ocr_llm,
    )

    raw_bytes = (
        document_input.file_bytes
        if isinstance(document_input, OCRDocumentInput)
        else document_input.get("file_bytes", b"")
    )
    header_bytes = bytes(raw_bytes[:64])

    # Avoid failing unreadable classification cleanly: classify_document preserves unreadable state too.
    lang_str = "+".join(ocr_output.document_metadata.requested_languages) or None
    ocr_meta = OCRMetadata(
        is_scanned=ocr_output.document_metadata.is_scanned,
        ocr_engine=ocr_output.document_metadata.ocr_engine,
        ocr_confidence=ocr_output.quality_assessment.average_confidence,
        page_count=max(1, ocr_output.total_pages),
        language=lang_str,
    )

    clf_input = DocumentClassificationInput(
        document_id=ocr_output.document_id,
        original_filename=ocr_output.document_metadata.original_filename,
        file_extension=ocr_output.document_metadata.file_extension,
        mime_type=ocr_output.document_metadata.mime_type,
        file_size_bytes=ocr_output.document_metadata.file_size_bytes,
        extracted_text=ocr_output.combined_text,
        header_bytes=header_bytes,
        ocr_metadata=ocr_meta,
        declared_jurisdiction=declared_jurisdiction,
    )

    classification_result = classify_document(clf_input, llm=classification_llm)
    ocr_output.classification_result = classification_result
    if classification_result.requires_human_review:
        ocr_output.requires_human_review = True
    return ocr_output
