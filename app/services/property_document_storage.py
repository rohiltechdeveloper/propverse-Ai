"""Secure private upload, magic-byte/PDF/image validation, and retrieval for Property Documents."""

from __future__ import annotations

import logging
import os
from pathlib import Path
import re
from typing import Optional
import uuid

from fastapi import Request

from app.services.ai_discovery_service import _ensure_propverse_ai_on_path

logger = logging.getLogger(__name__)

_ensure_propverse_ai_on_path()

from schemas.ocr_schema import (  # noqa: E402
    OCRConfigurationError,
    OCRCorruptedDocumentError,
    OCREncryptedDocumentError,
    OCRInputValidationError,
    OCRProcessingConfig,
    OCRResourceLimitError,
    OCRUnsupportedFormatError,
    OCRDocumentInput,
)
from services.document_file_validation import (  # noqa: E402
    OCR_SUPPORTED_EXTENSIONS,
    validate_ocr_document_bytes,
)

DEFAULT_DOCUMENT_UPLOADS_DIR = Path("uploads")
DEFAULT_MAX_PROPERTY_DOC_BYTES = 10 * 1024 * 1024  # 10 MB safety cap per upload
_MIME_TO_DEFAULT_EXT: dict[str, str] = {
    "application/pdf": ".pdf",
    "image/png": ".png",
    "image/jpeg": ".jpg",
    "image/tiff": ".tiff",
}


class PropertyDocumentStorageError(Exception):
    """Controlled upload/storage exception with HTTP status code."""

    status_code: int = 400

    def __init__(self, detail: str, *, status_code: Optional[int] = None) -> None:
        super().__init__(detail)
        if status_code is not None:
            self.status_code = status_code
        self.detail = detail


class PropertyDocumentUnsupportedMediaError(PropertyDocumentStorageError):
    status_code = 415


class PropertyDocumentPayloadTooLargeError(PropertyDocumentStorageError):
    status_code = 413


class PropertyDocumentNotFoundError(PropertyDocumentStorageError):
    status_code = 404


def _resolve_doc_uploads_root(uploads_dir: Optional[Path | str] = None) -> Path:
    if uploads_dir is not None:
        return Path(uploads_dir).resolve()
    env_dir = os.getenv("PROPVERSE_UPLOADS_DIR", "").strip()
    if env_dir:
        return Path(env_dir).resolve()
    return DEFAULT_DOCUMENT_UPLOADS_DIR.resolve()


def _resolve_safe_doc_path(uploads_root: Path, storage_key: str) -> Path:
    clean_key = (storage_key or "").strip().lstrip("/\\")
    if not clean_key or "\x00" in clean_key or ".." in Path(clean_key).parts:
        raise PropertyDocumentStorageError("Invalid document storage reference.", status_code=400)
    resolved_root = uploads_root.resolve()
    candidate = (resolved_root / clean_key).resolve()
    if candidate != resolved_root and resolved_root not in candidate.parents:
        raise PropertyDocumentStorageError("Invalid storage reference boundary.", status_code=400)
    return candidate


def sanitize_upload_filename(filename: Optional[str]) -> str:
    """Validate original filename strictly, blocking path traversal and control bytes."""
    raw = str(filename or "").strip()
    if not raw:
        raise PropertyDocumentStorageError("Filename is required.", status_code=400)
    if "\x00" in raw or "/" in raw or "\\" in raw or ".." in raw or Path(raw).name != raw:
        raise PropertyDocumentStorageError(
            "Unsafe filename: path separators and '..' are not allowed.", status_code=400
        )
    if len(raw) > 200 or re.search(r"[\x00-\x1f\x7f]", raw):
        raise PropertyDocumentStorageError("Filename contains invalid control characters or exceeds length limit.", status_code=400)
    return raw


def _validate_pdf_structure_fallback(raw_bytes: bytes, *, mime_type: str) -> int:
    """Validate PDF signature, encryption, active JS, and basic structure when PyMuPDF is absent."""
    from agents.document_verification.classification_agent import (
        SUPPORTED_EXTENSION_MIME_MAP,
        validate_file_magic_bytes,
    )

    if mime_type not in SUPPORTED_EXTENSION_MIME_MAP.get(".pdf", frozenset()):
        raise PropertyDocumentUnsupportedMediaError(
            f"MIME type '{mime_type}' does not match declared '.pdf' format."
        )
    if not validate_file_magic_bytes(".pdf", raw_bytes[:64]):
        raise PropertyDocumentUnsupportedMediaError(
            "File magic-byte signature does not match declared '.pdf' format."
        )
    if len(raw_bytes) < 32 or (b"%%EOF" not in raw_bytes and b"/Type" not in raw_bytes):
        raise PropertyDocumentStorageError("PDF document is corrupted or truncated.", status_code=400)
    if b"/Encrypt" in raw_bytes:
        raise PropertyDocumentStorageError(
            "Encrypted or password-protected PDF documents cannot be processed.",
            status_code=400,
        )
    if b"/JavaScript" in raw_bytes or b"/JS" in raw_bytes or b"/EmbeddedFiles" in raw_bytes:
        raise PropertyDocumentStorageError(
            "PDF contains blocked active JavaScript or embedded files.",
            status_code=400,
        )
    return max(1, len(re.findall(rb"/Type\s*/Page\b", raw_bytes)))


def validate_property_document_bytes(
    *,
    filename: str,
    declared_mime_type: Optional[str],
    raw_bytes: bytes,
    max_bytes: int = DEFAULT_MAX_PROPERTY_DOC_BYTES,
) -> tuple[str, str, str, int]:
    """Validate filename, extension, MIME, size, magic bytes, and PDF/image structure.

    Returns `(safe_filename, extension, canonical_mime_type, page_count)`.
    """
    safe_name = sanitize_upload_filename(filename)
    ext = Path(safe_name).suffix.lower()
    if ext not in OCR_SUPPORTED_EXTENSIONS:
        raise PropertyDocumentUnsupportedMediaError(
            f"Unsupported document format '{ext}'. Allowed formats: PDF, PNG, JPG/JPEG, TIFF."
        )

    clean_mime = (declared_mime_type or "").split(";", 1)[0].strip().lower()
    if not clean_mime:
        raise PropertyDocumentUnsupportedMediaError("Declared Content-Type / MIME type is required.")

    if len(raw_bytes) == 0:
        raise PropertyDocumentStorageError("Uploaded document is empty (0 bytes).", status_code=400)
    if len(raw_bytes) > max_bytes:
        raise PropertyDocumentPayloadTooLargeError(
            f"Uploaded document ({len(raw_bytes)} bytes) exceeds limit of {max_bytes} bytes."
        )

    probe_id = f"UPL-{uuid.uuid4().hex[:12]}"
    try:
        doc_in = OCRDocumentInput(
            document_id=probe_id,
            original_filename=safe_name,
            file_extension=ext,
            mime_type=clean_mime,
            file_size_bytes=len(raw_bytes),
            file_bytes=raw_bytes,
            processing_config=OCRProcessingConfig(max_file_size_bytes=max_bytes),
        )
        validated = validate_ocr_document_bytes(doc_in)
    except OCRConfigurationError:
        if ext == ".pdf":
            pages = _validate_pdf_structure_fallback(raw_bytes, mime_type=clean_mime)
            return safe_name, ext, clean_mime, pages
        raise
    except OCRResourceLimitError as exc:
        raise PropertyDocumentPayloadTooLargeError(str(exc)) from exc
    except OCRUnsupportedFormatError as exc:
        raise PropertyDocumentUnsupportedMediaError(str(exc)) from exc
    except OCREncryptedDocumentError as exc:
        raise PropertyDocumentStorageError(str(exc), status_code=400) from exc
    except (OCRCorruptedDocumentError, OCRInputValidationError, ValueError) as exc:
        raise PropertyDocumentStorageError(str(exc), status_code=400) from exc

    if validated.has_active_pdf_js or validated.has_embedded_files:
        raise PropertyDocumentStorageError(
            "PDF contains blocked active JavaScript or embedded files.",
            status_code=400,
        )

    return safe_name, ext, clean_mime, validated.page_count


async def read_limited_request_stream(
    request: Request,
    *,
    max_bytes: int = DEFAULT_MAX_PROPERTY_DOC_BYTES,
) -> bytes:
    """Stream raw HTTP body up to `max_bytes` without requiring `python-multipart`."""
    buf = bytearray()
    async for chunk in request.stream():
        if not chunk:
            continue
        if len(buf) + len(chunk) > max_bytes:
            raise PropertyDocumentPayloadTooLargeError(
                f"Uploaded document exceeds maximum allowed size of {max_bytes} bytes."
            )
        buf.extend(chunk)
    return bytes(buf)


def store_property_document_bytes(
    *,
    property_id: int,
    raw_bytes: bytes,
    extension: str,
    uploads_dir: Optional[Path | str] = None,
) -> str:
    """Persist validated original document bytes atomically under server-controlled storage_key."""
    root = _resolve_doc_uploads_root(uploads_dir)
    clean_ext = extension.lower() if extension.startswith(".") else f".{extension.lower()}"
    if clean_ext not in OCR_SUPPORTED_EXTENSIONS:
        raise PropertyDocumentUnsupportedMediaError(f"Unsupported extension '{clean_ext}'.")

    rel_key = f"property_documents/prop_{int(property_id)}/{uuid.uuid4().hex}{clean_ext}"
    dest = _resolve_safe_doc_path(root, rel_key)
    dest.parent.mkdir(parents=True, exist_ok=True)
    tmp_path = dest.with_name(f".tmp_{uuid.uuid4().hex}_{dest.name}")
    try:
        tmp_path.write_bytes(raw_bytes)
        os.replace(tmp_path, dest)
    except Exception:
        if tmp_path.exists():
            tmp_path.unlink(missing_ok=True)
        raise
    return rel_key


def read_stored_property_document_bytes(
    storage_key: str,
    *,
    uploads_dir: Optional[Path | str] = None,
) -> bytes:
    """Retrieve original document bytes strictly via validated server-controlled storage_key."""
    root = _resolve_doc_uploads_root(uploads_dir)
    target = _resolve_safe_doc_path(root, storage_key)
    if not target.is_file():
        raise PropertyDocumentNotFoundError("Stored property document file could not be found.")
    return target.read_bytes()
