"""Strict pre-OCR file validation service reusing PROPVERSE AI magic-byte utilities."""

from __future__ import annotations

from dataclasses import dataclass
import hashlib
import io
import warnings
from typing import Literal, Optional

from schemas.ocr_schema import (
    OCRCorruptedDocumentError,
    OCRDocumentInput,
    OCREncryptedDocumentError,
    OCRInputValidationError,
    OCRResourceLimitError,
    OCRUnsupportedFormatError,
)

OCR_SUPPORTED_EXTENSIONS: frozenset[str] = frozenset(
    {".pdf", ".png", ".jpg", ".jpeg", ".tif", ".tiff"}
)

_EXT_TO_FORMAT: dict[str, Literal["pdf", "png", "jpeg", "tiff"]] = {
    ".pdf": "pdf",
    ".png": "png",
    ".jpg": "jpeg",
    ".jpeg": "jpeg",
    ".tif": "tiff",
    ".tiff": "tiff",
}


@dataclass(frozen=True)
class ValidatedDocumentBinary:
    """Result of validating raw bytes, signature, structure, and security limits prior to OCR."""

    document_id: str
    detected_format: Literal["pdf", "png", "jpeg", "tiff"]
    header_bytes: bytes
    sha256_checksum: str
    page_count: int
    has_active_pdf_js: bool = False
    has_embedded_files: bool = False
    security_flags: tuple[str, ...] = ()


def _require_pil_image():
    try:
        from PIL import Image, UnidentifiedImageError
    except ImportError as exc:
        raise OCRCorruptedDocumentError(
            "Pillow library is required for image validation but is not installed."
        ) from exc
    return Image, UnidentifiedImageError


def _require_fitz():
    try:
        import fitz  # PyMuPDF
    except ImportError as exc:
        from schemas.ocr_schema import OCRConfigurationError

        raise OCRConfigurationError(
            "PyMuPDF (`pymupdf`) is required for PDF processing. Install via `pip install pymupdf`."
        ) from exc
    return fitz


def validate_ocr_document_bytes(doc_input: OCRDocumentInput) -> ValidatedDocumentBinary:
    """Validate extension, MIME, size, magic bytes, PDF structure/encryption, and image dimensions."""
    from agents.document_verification.classification_agent import (
        SUPPORTED_EXTENSION_MIME_MAP,
        validate_file_magic_bytes,
    )

    config = doc_input.processing_config
    ext = doc_input.file_extension
    mime = doc_input.mime_type
    raw = doc_input.file_bytes

    if ext not in OCR_SUPPORTED_EXTENSIONS:
        raise OCRUnsupportedFormatError(
            f"Unsupported document extension '{ext}' for OCR processing."
        )

    allowed_mimes = SUPPORTED_EXTENSION_MIME_MAP.get(ext, frozenset())
    if mime not in allowed_mimes:
        raise OCRUnsupportedFormatError(
            f"MIME type '{mime}' does not match declared file extension '{ext}'."
        )

    if len(raw) == 0 or doc_input.file_size_bytes == 0:
        raise OCRInputValidationError("Document file bytes are empty (0 bytes).")

    if len(raw) != doc_input.file_size_bytes:
        raise OCRInputValidationError(
            "Declared file_size_bytes does not match actual byte payload length."
        )

    if len(raw) > config.max_file_size_bytes:
        raise OCRResourceLimitError(
            f"Document size ({len(raw)} bytes) exceeds maximum allowed limit ({config.max_file_size_bytes} bytes)."
        )

    header = raw[:64]
    if not validate_file_magic_bytes(ext, header):
        raise OCRUnsupportedFormatError(
            f"File magic-byte signature does not match declared '{ext}' format."
        )

    checksum = hashlib.sha256(raw).hexdigest()
    detected_format = _EXT_TO_FORMAT[ext]
    sec_flags: list[str] = []

    if detected_format == "pdf":
        fitz = _require_fitz()
        try:
            doc = fitz.open(stream=raw, filetype="pdf")
        except Exception as exc:
            raise OCRCorruptedDocumentError("PDF document is corrupted or unreadable.") from exc

        try:
            if getattr(doc, "needs_pass", False) or getattr(doc, "is_encrypted", False):
                # Some PDFs report is_encrypted even with empty user password; needs_pass guarantees locked.
                if getattr(doc, "needs_pass", False):
                    raise OCREncryptedDocumentError(
                        "Encrypted or password-protected PDF documents cannot be processed."
                    )

            page_count = int(doc.page_count)
            if page_count <= 0:
                raise OCRCorruptedDocumentError("PDF contains zero pages.")
            if page_count > config.max_pdf_pages:
                raise OCRResourceLimitError(
                    f"PDF page count ({page_count}) exceeds maximum allowed limit ({config.max_pdf_pages})."
                )

            # Inspect raw PDF bytes safely for active JavaScript/embedded file indicators without executing anything.
            has_js = b"/JavaScript" in raw or b"/JS" in raw
            has_embedded = b"/EmbeddedFiles" in raw or (doc.embfile_count() > 0 if hasattr(doc, "embfile_count") else False)
            if has_js:
                sec_flags.append("pdf_active_javascript_detected_blocked")
            if has_embedded:
                sec_flags.append("pdf_embedded_files_detected_blocked")

            # Verify first page header/tree is readable to catch truncated/malformed PDFs early.
            _ = doc.load_page(0)
        finally:
            doc.close()

        return ValidatedDocumentBinary(
            document_id=doc_input.document_id,
            detected_format="pdf",
            header_bytes=header,
            sha256_checksum=checksum,
            page_count=page_count,
            has_active_pdf_js=has_js,
            has_embedded_files=has_embedded,
            security_flags=tuple(sec_flags),
        )

    # Image formats: PNG, JPEG, TIFF with decompression bomb & dimension protection
    Image, UnidentifiedImageError = _require_pil_image()
    prev_limit = Image.MAX_IMAGE_PIXELS
    Image.MAX_IMAGE_PIXELS = config.max_image_pixels
    try:
        with warnings.catch_warnings():
            warnings.simplefilter("error", Image.DecompressionBombWarning)
            try:
                with Image.open(io.BytesIO(raw)) as verify_img:
                    verify_img.verify()
                with Image.open(io.BytesIO(raw)) as img:
                    n_frames = max(1, int(getattr(img, "n_frames", 1)))
                    if n_frames > config.max_pdf_pages:
                        raise OCRResourceLimitError(
                            f"Image frame count ({n_frames}) exceeds limit ({config.max_pdf_pages})."
                        )
                    for frame_idx in range(n_frames):
                        img.seek(frame_idx)
                        w, h = img.size
                        if w <= 0 or h <= 0:
                            raise OCRCorruptedDocumentError("Image has invalid zero dimensions.")
                        if w > config.max_image_dimension or h > config.max_image_dimension:
                            raise OCRResourceLimitError(
                                f"Image dimensions ({w}x{h}) exceed maximum allowed ({config.max_image_dimension})."
                            )
                        if w * h > config.max_image_pixels:
                            raise OCRResourceLimitError(
                                f"Image pixel count ({w * h}) exceeds limit ({config.max_image_pixels})."
                            )
                        img.load()
            except (OCRResourceLimitError, OCRCorruptedDocumentError):
                raise
            except (Image.DecompressionBombError, Image.DecompressionBombWarning) as exc:
                raise OCRResourceLimitError(
                    "Image triggers decompression-bomb protection limits."
                ) from exc
            except (UnidentifiedImageError, OSError, SyntaxError, ValueError, EOFError) as exc:
                raise OCRCorruptedDocumentError(
                    "Image payload is corrupted or unreadable."
                ) from exc
    finally:
        Image.MAX_IMAGE_PIXELS = prev_limit

    return ValidatedDocumentBinary(
        document_id=doc_input.document_id,
        detected_format=detected_format,
        header_bytes=header,
        sha256_checksum=checksum,
        page_count=n_frames,
        security_flags=tuple(sec_flags),
    )
