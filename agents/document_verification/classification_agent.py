"""Dubai Document Classification Agent for PROPVERSE AI.

Classifies extracted document text and metadata into Dubai/UAE real-estate,
identity, financial, and building approval categories without trusting filenames,
leaking PII, or executing untrusted instructions inside document content.
"""

from __future__ import annotations

from datetime import datetime, timezone
import logging
import re
from typing import Any, Mapping, Optional

from dotenv import load_dotenv
from langchain_openai import ChatOpenAI
from pydantic import ValidationError

from agents.llm_config import (
    create_groq_llm,
    invoke_structured_with_json_mode_fallback,
)
from prompts.document_classification_prompt import build_document_classification_messages
from schemas.document_schema import (
    DOCUMENT_TYPE_TO_CATEGORY,
    DocumentClassificationInput,
    DocumentClassificationLLMOutput,
    DocumentClassificationOutput,
    DocumentSourceFormat,
)

logger = logging.getLogger(__name__)

DEFAULT_MAX_FILE_SIZE_BYTES = 25 * 1024 * 1024  # 25 MB
DEFAULT_MAX_TEXT_CHARS = 12_000
DEFAULT_CONFIDENCE_THRESHOLD = 0.70
MIN_READABLE_ALNUM_CHARS = 12
MIN_READABLE_ALNUM_RATIO = 0.25

SUPPORTED_EXTENSION_MIME_MAP: dict[str, frozenset[str]] = {
    ".pdf": frozenset({"application/pdf"}),
    ".jpg": frozenset({"image/jpeg"}),
    ".jpeg": frozenset({"image/jpeg"}),
    ".png": frozenset({"image/png"}),
    ".webp": frozenset({"image/webp"}),
    ".tif": frozenset({"image/tiff"}),
    ".tiff": frozenset({"image/tiff"}),
    ".txt": frozenset({"text/plain"}),
    ".docx": frozenset(
        {"application/vnd.openxmlformats-officedocument.wordprocessingml.document"}
    ),
}

_MAGIC_SIGNATURES: dict[str, tuple[tuple[int, bytes], ...]] = {
    ".pdf": ((0, b"%PDF-"),),
    ".png": ((0, b"\x89PNG\r\n\x1a\n"),),
    ".jpg": ((0, b"\xff\xd8\xff"),),
    ".jpeg": ((0, b"\xff\xd8\xff"),),
    ".webp": ((0, b"RIFF"), (8, b"WEBP")),
    ".tif": ((0, b"II*\x00"),),
    ".tiff": ((0, b"MM\x00*"),),
    ".docx": ((0, b"PK\x03\x04"),),
}

_PROMPT_INJECTION_PATTERNS: tuple[re.Pattern[str], ...] = (
    re.compile(r"ignore\s+(?:all\s+|any\s+)?(?:previous|prior|above)\s+instructions", re.I),
    re.compile(r"disregard\s+(?:all\s+|any\s+)?(?:previous|prior|above|system)\s+", re.I),
    re.compile(r"(?:reveal|show|print|leak|output)\s+(?:the\s+)?(?:system\s+prompt|instructions|env|environment\s+variables|secrets|api[_\s]?key)", re.I),
    re.compile(r"(?:execute|run)\s+(?:shell|bash|powershell|cmd|command|code)", re.I),
    re.compile(r"\bGROQ_API_KEY\b|\bos\.environ\b|\bsubprocess\b|\b__import__\b", re.I),
    re.compile(r"return\s+(?:a\s+)?different\s+classification|override\s+classification", re.I),
    re.compile(r"<\s*script\b", re.I),
)

_EMIRATES_ID_RE = re.compile(r"\b784[-.\s_]?\d{4}[-.\s_]?\d{7}[-.\s_]?\d\b")
_MRZ_LINE_RE = re.compile(
    r"\bP<[A-Z]{3}[A-Z0-9<]{10,}"
    r"|\b[A-Z0-9]{9}\d[A-Z]{3}\d{6}\d[MFX<]\d{6}\d[A-Z0-9<]{10,}"
    r"|\b[IAC][A-Z<][A-Z]{3}[A-Z0-9]{4,15}<[A-Z0-9<]{5,20}"
    r"|\b\d{6}\d[MFX<]\d{6}\d[A-Z]{3}[A-Z0-9<]{7,}\d\b"
    r"|\b[A-Z]{2,}<<[A-Z<]{5,}"
)
_LABELED_ID_RE = re.compile(
    r"(?i)(\b(?:passport(?:\s+(?:no\.?|number|id|#))?|emirates\s*id(?:\s+(?:no\.?|number|#))?|national\s*id(?:\s+(?:no\.?|number|#))?|resident\s*id(?:\s+(?:no\.?|number|#))?|visa\s+(?:no\.?|number|#))\s*[:\-]?\s*)([A-Z0-9][A-Z0-9\-/]{4,19})"
)
_PASSPORT_CONTEXT_RE = re.compile(
    r"(?i)\b(?:passport|travel\s+document|nationality|given\s+names?|surname|passport\s+holder)\b|P<[A-Z]{3}"
)
_CONTEXT_PASSPORT_NO_RE = re.compile(r"\b[A-Z]{1,2}\d{6,8}\b")
_PROPERTY_PREFIX_GUARD_RE = re.compile(
    r"(?i)\b(?:plot|parcel|unit|villa|building|certificate|cert|document|doc|deed|title|permit|noc|makani|ref(?:erence)?)\s*(?:no\.?|number|#|id)?\s*[:\-]?\s*$"
)
_EMAIL_RE = re.compile(r"\b[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}\b")
_UAE_PHONE_RE = re.compile(
    r"(?<!\d)(?:(?:\+|00)971[-\s]?(?:\(0\)[-\s]?)?(?:5[024568]|[234679])[-\s]?\d{3}[-\s]?\d{4}|0(?:5[024568]|[234679])[-\s]?\d{3}[-\s]?\d{4})(?!\d)"
)
_LABELED_PHONE_RE = re.compile(
    r"(?i)(\b(?:tel(?:ephone)?|phone|mobile|mob)\s*[:#\-]?\s*)(\+?\d[\d\-\s]{6,15}\d)"
)
_IBAN_RE = re.compile(r"\bAE\d{2}(?:[A-Z0-9]{15,23}|(?: [A-Z0-9]{4}){4} [A-Z0-9]{1,4})\b", re.I)
_MONTH_NAMES = (
    r"(?:Jan(?:uary)?|Feb(?:ruary)?|Mar(?:ch)?|Apr(?:il)?|May|Jun(?:e)?|"
    r"Jul(?:y)?|Aug(?:ust)?|Sep(?:t(?:ember)?)?|Oct(?:ober)?|Nov(?:ember)?|Dec(?:ember)?)"
)
_DOB_RE = re.compile(
    rf"(?i)(\b(?:dob|date\s+of\s+birth|birth\s+date|born(?:\s+on)?)\s*[:\-]?\s*)"
    rf"(?:\d{{1,4}}[/\-.]\d{{1,2}}[/\-.]\d{{2,4}}|\d{{1,2}}\s+{_MONTH_NAMES},?\s+\d{{4}}|{_MONTH_NAMES}\s+\d{{1,2}},?\s+\d{{4}})"
)

_FILENAME_TYPE_HINTS: dict[str, tuple[str, ...]] = {
    "title_deed": ("dld_electronic_title_deed", "property_ownership_certificate"),
    "oqood": ("oqood_certificate",),
    "emirates_id": ("uae_emirates_id",),
    "passport": ("passport",),
    "mortgage": ("mortgage_liability_letter", "mortgage_release_letter", "mortgage_statement"),
    "noc": ("developer_noc",),
    "permit": ("building_permit",),
}


class DocumentClassificationError(Exception):
    """Base exception for Dubai Document Classification Agent errors."""


class DocumentConfigurationError(DocumentClassificationError):
    """Raised when required Groq environment configuration is missing or invalid."""


class DocumentInputValidationError(DocumentClassificationError, ValueError):
    """Raised when document input metadata or size constraints are invalid."""


class DocumentLLMServiceError(DocumentClassificationError):
    """Raised when Groq LLM call times out, fails, or returns invalid structured output."""


_DISALLOWED_TEXT_SIGNATURES: tuple[bytes, ...] = (
    b"MZ",
    b"\x7fELF",
    b"%PDF-",
    b"\x89PNG\r\n\x1a\n",
    b"\xff\xd8\xff",
    b"PK\x03\x04",
)


def validate_file_magic_bytes(file_extension: str, header_bytes: bytes) -> bool:
    """Validate leading magic bytes for uploaded files (required at file-ingestion boundary)."""
    if not isinstance(header_bytes, (bytes, bytearray)) or len(header_bytes) == 0:
        return False
    raw_header = bytes(header_bytes)
    ext = file_extension.strip().lower()
    if not ext.startswith("."):
        ext = f".{ext}"
    if ext == ".txt":
        if b"\x00" in raw_header or any(raw_header.startswith(sig) for sig in _DISALLOWED_TEXT_SIGNATURES):
            return False
        if any(b < 0x20 and b not in (0x09, 0x0A, 0x0D) for b in raw_header):
            return False
        try:
            raw_header.decode("utf-8")
        except UnicodeDecodeError:
            return False
        return True
    if ext in (".tif", ".tiff"):
        return raw_header.startswith(b"II*\x00") or raw_header.startswith(b"MM\x00*")
    checks = _MAGIC_SIGNATURES.get(ext)
    if not checks:
        return False
    return all(
        len(raw_header) >= offset + len(sig) and raw_header[offset : offset + len(sig)] == sig
        for offset, sig in checks
    )


def detect_prompt_injection(text: str) -> bool:
    """Return True if untrusted document text contains suspected prompt-injection directives."""
    return any(pattern.search(text) for pattern in _PROMPT_INJECTION_PATTERNS)


def redact_sensitive_information(text: str) -> tuple[str, bool]:
    """Redact personal identity numbers, MRZ, UAE phones, contact details, IBANs, and DOBs prior to LLM/logging."""
    redacted = text
    changed = False

    for pattern, repl in (
        (_EMIRATES_ID_RE, "[REDACTED_EMIRATES_ID]"),
        (_MRZ_LINE_RE, "[REDACTED_MRZ]"),
        (_IBAN_RE, "[REDACTED_IBAN]"),
        (_EMAIL_RE, "[REDACTED_EMAIL]"),
    ):
        updated, count = pattern.subn(repl, redacted)
        if count:
            redacted = updated
            changed = True

    for pattern, repl in (
        (_LABELED_ID_RE, r"\1[REDACTED_ID_NUMBER]"),
        (_DOB_RE, r"\1[REDACTED_DOB]"),
        (_LABELED_PHONE_RE, r"\1[REDACTED_PHONE]"),
    ):
        updated, count = pattern.subn(repl, redacted)
        if count:
            redacted = updated
            changed = True

    if _PASSPORT_CONTEXT_RE.search(redacted):
        def _replace_context_passport(match: re.Match[str]) -> str:
            nonlocal changed
            prefix = redacted[max(0, match.start() - 40) : match.start()]
            if _PROPERTY_PREFIX_GUARD_RE.search(prefix):
                return match.group(0)
            changed = True
            return "[REDACTED_PASSPORT_NUMBER]"

        redacted = _CONTEXT_PASSPORT_NO_RE.sub(_replace_context_passport, redacted)

    updated_phone, phone_count = _UAE_PHONE_RE.subn("[REDACTED_PHONE]", redacted)
    if phone_count:
        redacted = updated_phone
        changed = True

    return redacted, changed


def _is_unreadable_text(text: str, ocr_confidence: Optional[float]) -> bool:
    stripped = text.strip()
    if not stripped:
        return True
    if ocr_confidence is not None and ocr_confidence < 0.20:
        return True
    alnum_count = sum(1 for ch in stripped if ch.isalnum())
    if alnum_count < MIN_READABLE_ALNUM_CHARS:
        return True
    non_space = sum(1 for ch in stripped if not ch.isspace())
    if non_space > 0 and (alnum_count / non_space) < MIN_READABLE_ALNUM_RATIO:
        return True
    return False


def _infer_source_format(input_data: DocumentClassificationInput) -> DocumentSourceFormat:
    if input_data.ocr_metadata is not None and input_data.ocr_metadata.is_scanned is not None:
        return "scanned_ocr" if input_data.ocr_metadata.is_scanned else "text_based"
    if input_data.file_extension in (".jpg", ".jpeg", ".png", ".webp", ".tif", ".tiff"):
        return "scanned_ocr"
    if input_data.file_extension in (".txt", ".docx"):
        return "text_based"
    return "unknown"


def _filename_conflicts_with_type(filename: str, classified_type: str) -> bool:
    low = filename.lower()
    if classified_type in ("unknown", "unreadable", "unsupported_file"):
        return False
    for hint, expected_types in _FILENAME_TYPE_HINTS.items():
        if hint in low and classified_type not in expected_types:
            return True
    return False


def _jurisdiction_conflicts(declared: Optional[str], detected: str) -> bool:
    if not declared:
        return False
    low = declared.lower()
    if ("dubai" in low or "uae" in low or "emirates" in low) and detected == "non_uae":
        return True
    return False


def _emit_safe_audit_log(
    *,
    document_id: str,
    classification_status: str,
    document_type: str,
    confidence_score: float,
    model_identifier: Optional[str],
    security_flags: list[str],
    outcome: str,
) -> None:
    """Log safe non-PII classification metadata for security auditability."""
    logger.info(
        "document_classification_audit document_id=%s timestamp=%s status=%s type=%s confidence=%.3f model=%s flags=%s outcome=%s",
        document_id,
        datetime.now(timezone.utc).isoformat(),
        classification_status,
        document_type,
        confidence_score,
        model_identifier or "rule_gate",
        ",".join(security_flags) if security_flags else "none",
        outcome,
    )


def _create_groq_llm() -> Any:
    """Reuse central Groq LLM factory without duplicating configuration."""
    return create_groq_llm(
        error_cls=DocumentConfigurationError,
        dotenv_loader=load_dotenv,
        chat_openai_cls=ChatOpenAI,
    )


def _is_timeout_exception(exc: Exception) -> bool:
    name = type(exc).__name__.lower()
    msg = str(exc).lower()
    return "timeout" in name or "timed out" in msg or "timeout" in msg


def classify_document(
    document_input: DocumentClassificationInput | Mapping[str, Any],
    *,
    llm: Optional[Any] = None,
    max_file_size_bytes: int = DEFAULT_MAX_FILE_SIZE_BYTES,
    max_text_chars: int = DEFAULT_MAX_TEXT_CHARS,
    confidence_threshold: float = DEFAULT_CONFIDENCE_THRESHOLD,
) -> DocumentClassificationOutput:
    """Classify a Dubai/UAE property or identity document from validated metadata and extracted text.

    Args:
        document_input: Validated DocumentClassificationInput or mapping.
        llm: Optional ChatOpenAI-compatible client for testing or custom injection.
        max_file_size_bytes: Maximum accepted file size before rejecting input.
        max_text_chars: Maximum sanitized character count forwarded to the LLM.
        confidence_threshold: Minimum confidence required for `classified` status.

    Returns:
        Structured DocumentClassificationOutput.

    Raises:
        DocumentInputValidationError: For malformed metadata or oversized file_size_bytes.
        DocumentConfigurationError: When Groq credentials/model are missing or invalid.
        DocumentLLMServiceError: When Groq times out, fails, or returns invalid output.
    """
    if max_file_size_bytes <= 0 or max_text_chars <= 0:
        raise DocumentInputValidationError("Resource limits must be positive integers.")
    if not (0.0 <= confidence_threshold <= 1.0):
        raise DocumentInputValidationError("confidence_threshold must be between 0.0 and 1.0.")

    try:
        validated = (
            document_input
            if isinstance(document_input, DocumentClassificationInput)
            else DocumentClassificationInput.model_validate(document_input)
        )
    except ValidationError as exc:
        raise DocumentInputValidationError("Invalid document metadata supplied.") from exc

    if validated.file_size_bytes > max_file_size_bytes:
        raise DocumentInputValidationError(
            f"Document file size exceeds maximum allowed limit of {max_file_size_bytes} bytes."
        )

    security_flags: list[str] = []
    source_format = _infer_source_format(validated)

    # 1. File extension & MIME type security gate
    allowed_mimes = SUPPORTED_EXTENSION_MIME_MAP.get(validated.file_extension)
    if allowed_mimes is None or validated.mime_type not in allowed_mimes:
        security_flags.append("unsupported_or_mismatched_file_type")
        output = DocumentClassificationOutput(
            document_id=validated.document_id,
            document_type="unsupported_file",
            document_category="other",
            jurisdiction="unknown",
            confidence_score=0.0,
            classification_status="unsupported",
            detected_indicators=[],
            issuing_authority_indicators=[],
            document_source_format=source_format,
            document_quality="unreadable",
            potential_security_flags=security_flags,
            requires_human_review=True,
            classification_reason=(
                "Unsupported file extension or MIME type mismatch; classification halted before LLM processing."
            ),
            limitations=["Unsupported file format or extension/MIME mismatch."],
        )
        _emit_safe_audit_log(
            document_id=output.document_id,
            classification_status=output.classification_status,
            document_type=output.document_type,
            confidence_score=output.confidence_score,
            model_identifier=None,
            security_flags=output.potential_security_flags,
            outcome="rejected_unsupported",
        )
        return output

    # 1b. Magic-byte signature gate (executed whenever header_bytes is supplied;
    # future upload/OCR ingestion services must require header_bytes on all files).
    if validated.header_bytes is not None and not validate_file_magic_bytes(
        validated.file_extension, validated.header_bytes
    ):
        security_flags.append("magic_bytes_mismatch")
        output = DocumentClassificationOutput(
            document_id=validated.document_id,
            document_type="unsupported_file",
            document_category="other",
            jurisdiction="unknown",
            confidence_score=0.0,
            classification_status="unsupported",
            detected_indicators=[],
            issuing_authority_indicators=[],
            document_source_format=source_format,
            document_quality="unreadable",
            potential_security_flags=security_flags,
            requires_human_review=True,
            classification_reason=(
                "File header magic bytes are empty, invalid, or do not match the declared file extension; "
                "classification halted before LLM processing."
            ),
            limitations=["Invalid or mismatched file magic-byte signature."],
        )
        _emit_safe_audit_log(
            document_id=output.document_id,
            classification_status=output.classification_status,
            document_type=output.document_type,
            confidence_score=output.confidence_score,
            model_identifier=None,
            security_flags=output.potential_security_flags,
            outcome="rejected_magic_bytes",
        )
        return output

    # 2. Empty file or unreadable OCR/text gate
    ocr_conf = validated.ocr_metadata.ocr_confidence if validated.ocr_metadata else None
    if validated.file_size_bytes == 0 or _is_unreadable_text(validated.extracted_text, ocr_conf):
        if validated.file_size_bytes == 0:
            security_flags.append("empty_file")
        output = DocumentClassificationOutput(
            document_id=validated.document_id,
            document_type="unreadable",
            document_category="other",
            jurisdiction="unknown",
            confidence_score=0.0,
            classification_status="unreadable",
            detected_indicators=[],
            issuing_authority_indicators=[],
            document_source_format=source_format,
            document_quality="unreadable",
            potential_security_flags=security_flags,
            requires_human_review=True,
            classification_reason=(
                "Document is empty or extracted text is insufficient/unreadable for reliable classification."
            ),
            limitations=["No readable text available for classification."],
        )
        _emit_safe_audit_log(
            document_id=output.document_id,
            classification_status=output.classification_status,
            document_type=output.document_type,
            confidence_score=output.confidence_score,
            model_identifier=None,
            security_flags=output.potential_security_flags,
            outcome="rejected_unreadable",
        )
        return output

    # 3. Prompt-injection detection, PII redaction, and input-size capping
    raw_text = validated.extracted_text
    if detect_prompt_injection(raw_text):
        security_flags.append("prompt_injection_suspected")

    sanitized_text, pii_redacted = redact_sensitive_information(raw_text)
    if pii_redacted:
        security_flags.append("pii_redacted_before_llm")

    truncated = False
    if len(sanitized_text) > max_text_chars:
        sanitized_text = sanitized_text[:max_text_chars]
        truncated = True
        security_flags.append("oversized_text_truncated")

    messages = build_document_classification_messages(
        document_id=validated.document_id,
        original_filename=validated.original_filename,
        file_extension=validated.file_extension,
        mime_type=validated.mime_type,
        sanitized_text=sanitized_text,
        declared_jurisdiction=validated.declared_jurisdiction,
        ocr_metadata=validated.ocr_metadata,
    )

    client = llm if llm is not None else _create_groq_llm()
    model_identifier = getattr(client, "model_name", None) or getattr(client, "model", None)

    # 4. Controlled LLM invocation with strict error differentiation
    try:
        raw_result = invoke_structured_with_json_mode_fallback(
            client,
            DocumentClassificationLLMOutput,
            messages,
            logger=logger,
        )
        if isinstance(raw_result, DocumentClassificationLLMOutput):
            llm_out = raw_result
        elif isinstance(raw_result, Mapping):
            llm_out = DocumentClassificationLLMOutput.model_validate(raw_result)
        else:
            raise DocumentLLMServiceError("Document classification model returned unexpected output type.")
    except DocumentClassificationError:
        raise
    except Exception as exc:
        if _is_timeout_exception(exc):
            logger.warning("Document classification LLM timeout for document_id=%s", validated.document_id)
            raise DocumentLLMServiceError(
                "Document classification request timed out while contacting the LLM service."
            ) from exc
        if isinstance(exc, ValidationError):
            logger.warning(
                "Document classification structured validation error for document_id=%s",
                validated.document_id,
            )
            raise DocumentLLMServiceError(
                "Document classification model returned invalid structured output."
            ) from exc
        logger.warning(
            "Document classification LLM failure for document_id=%s type=%s",
            validated.document_id,
            type(exc).__name__,
        )
        raise DocumentLLMServiceError(
            "Document classification LLM service is temporarily unavailable."
        ) from exc

    # 5. Deterministic post-LLM consistency, jurisdiction, and security policy enforcement
    canonical_category = DOCUMENT_TYPE_TO_CATEGORY.get(llm_out.document_type, "other")
    limitations = list(llm_out.limitations)
    if truncated:
        limitations.append(f"Extracted text truncated to {max_text_chars} characters for processing.")

    if _filename_conflicts_with_type(validated.original_filename, llm_out.document_type):
        security_flags.append("filename_content_mismatch")
        limitations.append("Filename hint conflicts with classified document content.")

    if _jurisdiction_conflicts(validated.declared_jurisdiction, llm_out.jurisdiction):
        security_flags.append("jurisdiction_mismatch")
        limitations.append("Declared jurisdiction conflicts with indicators in extracted text.")

    resolved_source_format = (
        llm_out.document_source_format
        if llm_out.document_source_format != "unknown"
        else source_format
    )

    confidence = float(llm_out.confidence_score)
    if "filename_content_mismatch" in security_flags or "jurisdiction_mismatch" in security_flags:
        confidence = min(confidence, 0.60)

    has_conflict = any(
        flag in security_flags
        for flag in ("filename_content_mismatch", "jurisdiction_mismatch", "prompt_injection_suspected")
    )

    if llm_out.document_type == "unreadable" or llm_out.document_quality == "unreadable":
        final_status = "unreadable"
        requires_review = True
    elif llm_out.document_type == "unknown":
        final_status = "unknown"
        requires_review = True
    elif (
        has_conflict
        or confidence < confidence_threshold
        or llm_out.jurisdiction in ("uncertain", "unknown")
        or llm_out.document_quality == "partially_readable"
    ):
        final_status = "uncertain"
        requires_review = True
    else:
        final_status = "classified"
        requires_review = False

    output = DocumentClassificationOutput(
        document_id=validated.document_id,
        document_type=llm_out.document_type,
        document_category=canonical_category,
        jurisdiction=llm_out.jurisdiction,
        confidence_score=confidence,
        classification_status=final_status,
        detected_indicators=llm_out.detected_indicators,
        issuing_authority_indicators=llm_out.issuing_authority_indicators,
        document_source_format=resolved_source_format,
        document_quality=llm_out.document_quality,
        potential_security_flags=security_flags,
        requires_human_review=requires_review,
        classification_reason=llm_out.classification_reason,
        limitations=limitations,
    )
    _emit_safe_audit_log(
        document_id=output.document_id,
        classification_status=output.classification_status,
        document_type=output.document_type,
        confidence_score=output.confidence_score,
        model_identifier=str(model_identifier) if model_identifier else None,
        security_flags=output.potential_security_flags,
        outcome="completed",
    )
    return output
