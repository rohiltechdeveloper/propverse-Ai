"""Step 1B Backend integration service for repair image storage and AI Visual Inspection.

Backend owns streaming validation, private filesystem storage, MySQL JobExtra persistence,
Groq Vision HTTP timeout/concurrency safeguards, and post-AI evidence normalization.
AI Engine (`Propverse AI/services/visual_inspection_service.py`) handles multimodal
reasoning without touching MySQL or offline prototype workflows.
"""

from collections import deque
from concurrent.futures import ThreadPoolExecutor
import copy
from dataclasses import dataclass
from datetime import datetime, timezone
import hashlib
import io
import logging
import os
from pathlib import Path
from threading import Lock
import time
from typing import Any, Literal, Mapping, Optional, Sequence
import uuid
import warnings

from fastapi import Request
from langchain_openai import ChatOpenAI
from PIL import Image, ImageOps, UnidentifiedImageError
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session, lazyload
from sqlalchemy.orm.attributes import flag_modified

from app.models import MaintenanceRequest
from app.pro_models import JobExtra
from app.schemas_ai import (
    RepairImageDeleteOut,
    RepairImageListOut,
    RepairImageMetaOut,
    VISUAL_INSPECTION_SCOPE_NOTE,
    VisualInspectionHistoryOut,
    VisualInspectionIn,
    VisualInspectionOut,
)
from app.services.ai_technician_service import load_triage_inputs_for_booking
from app.services.ai_triage_service import (
    _ensure_propverse_ai_on_path,
    _sanitize_error_message,
)
from app.services.tier_workflow_service import (
    _booking_mutex,
    _get_or_create_locked_job_extra_row,
    _utc_now_iso,
)

_ensure_propverse_ai_on_path()

from agents.llm_config import (  # noqa: E402
    DEFAULT_ENV_PATH,
    GROQ_BASE_URL,
    _PLACEHOLDER_API_KEYS,
    invoke_structured_with_json_mode_fallback,
)
from dotenv import load_dotenv  # noqa: E402
from schemas.complaint_schema import IssueType  # noqa: E402
from services.image_storage import (  # noqa: E402
    DEFAULT_MAX_IMAGE_BYTES,
    ImageValidationError,
    detect_and_validate_image_format,
)
from services.visual_inspection_service import (  # noqa: E402
    DEFAULT_GROQ_VISION_MODEL,
    MAX_GROQ_VISION_IMAGES,
    _TEXT_ONLY_GROQ_MODELS,
    GroqVisionProvider,
    VisionImageInput,
    VisualInspectionConfigurationError,
    VisualInspectionError,
    VisualInspectionResult,
    VisualInspectionService,
    VisualInspectionValidationError,
    _select_representative_images,
)

logger = logging.getLogger(__name__)

MAX_IMAGE_BYTES = DEFAULT_MAX_IMAGE_BYTES
MAX_OPTIMIZED_IMAGE_BYTES = 2 * 1024 * 1024  # 2 MB optimized WebP output limit
MAX_IMAGE_DIMENSION = 1920
WEBP_INITIAL_QUALITY = 85
WEBP_MIN_QUALITY = 70
WEBP_QUALITY_STEP = 5
MAX_BOOKING_IMAGES = 10
MAX_VISUAL_INSPECTION_HISTORY = 20
DEFAULT_VISION_TIMEOUT_SECONDS = 30.0
DEFAULT_VISION_MAX_CONCURRENT_CALLS = 4
DEFAULT_VISION_RATE_LIMIT_MAX_REQUESTS = 10
DEFAULT_VISION_RATE_LIMIT_WINDOW_SECONDS = 60.0
DEFAULT_VISION_RATE_LIMIT_MAX_KEYS = 2000
_RATE_SWEEP_INTERVAL = 64

DEFAULT_UPLOADS_DIR = Path("uploads")

_ALLOWED_ISSUE_TYPES: frozenset[str] = frozenset(
    {"plumbing", "electrical", "hvac", "structural", "appliance", "other"}
)
_PIL_FORMAT_TO_ALLOWED: dict[str, Literal["jpeg", "png", "webp"]] = {
    "JPEG": "jpeg",
    "PNG": "png",
    "WEBP": "webp",
}
_FORMAT_TO_EXT: dict[str, str] = {"jpeg": ".jpg", "png": ".png", "webp": ".webp"}
_FORMAT_TO_MIME: dict[str, str] = {
    "jpeg": "image/jpeg",
    "png": "image/png",
    "webp": "image/webp",
}

# Process-local concurrency cap & rate-limiter state (NOT shared across multiple Uvicorn workers).
_CONCURRENCY_LOCK = Lock()
_IN_FLIGHT_VISION_CALLS = 0

_RATE_LOCK = Lock()
_RATE_BUCKETS: dict[tuple[int, int], deque[float]] = {}
_RATE_CALL_COUNT = 0

_CHAT_OPENAI_CLS = ChatOpenAI

# Single shared fallback executor used strictly for non-ChatOpenAI injected test doubles/mocks.
# Normal ChatOpenAI vision calls run natively with request_timeout + max_retries=0 on the caller
# thread without spawning extra threads; cancelling a Future does not cancel blocking Python stubs.
_SHARED_VISION_FALLBACK_EXECUTOR = ThreadPoolExecutor(
    max_workers=DEFAULT_VISION_MAX_CONCURRENT_CALLS,
    thread_name_prefix="vision-fallback",
)


class VisualServiceError(Exception):
    """Base service-layer exception carrying an HTTP status code and sanitized message."""

    status_code: int = 500

    def __init__(self, detail: str, *, status_code: Optional[int] = None) -> None:
        super().__init__(detail)
        if status_code is not None:
            self.status_code = status_code
        self.detail = detail


class VisualValidationError(VisualServiceError):
    status_code = 400


class VisualUnsupportedMediaError(VisualValidationError):
    status_code = 415


class VisualPermissionError(VisualServiceError):
    status_code = 403


class VisualPayloadTooLargeError(VisualServiceError):
    status_code = 413


class VisualNotFoundError(VisualServiceError):
    status_code = 404


class VisualConflictError(VisualServiceError):
    status_code = 409


class VisualRateLimitError(VisualServiceError):
    status_code = 429


class VisualUpstreamError(VisualServiceError):
    status_code = 502


class VisualOverloadError(VisualServiceError):
    status_code = 503


def reset_visual_guards() -> None:
    """Reset process-local rate-limiter and concurrency counters (for isolated tests)."""
    global _RATE_CALL_COUNT, _IN_FLIGHT_VISION_CALLS
    with _RATE_LOCK:
        _RATE_BUCKETS.clear()
        _RATE_CALL_COUNT = 0
    with _CONCURRENCY_LOCK:
        _IN_FLIGHT_VISION_CALLS = 0


def _resolve_uploads_root(uploads_dir: Optional[Path | str] = None) -> Path:
    if uploads_dir is not None:
        return Path(uploads_dir).resolve()
    env_dir = os.getenv("PROPVERSE_UPLOADS_DIR", "").strip()
    if env_dir:
        return Path(env_dir).resolve()
    return DEFAULT_UPLOADS_DIR.resolve()


def _resolve_safe_storage_path(uploads_root: Path, storage_key: str) -> Path:
    clean_key = (storage_key or "").strip().lstrip("/\\")
    if not clean_key or "\x00" in clean_key:
        raise VisualValidationError("Invalid storage key.")
    resolved_root = uploads_root.resolve()
    candidate = (resolved_root / clean_key).resolve()
    if candidate != resolved_root and resolved_root not in candidate.parents:
        raise VisualValidationError("Storage path escapes configured upload directory.")
    return candidate


def _sanitize_original_filename(filename: Optional[str]) -> Optional[str]:
    """Validate optional client filename, rejecting path traversal or control/null characters."""
    if filename is None:
        return None
    raw = str(filename).strip()
    if not raw:
        return None
    if "\x00" in raw or "/" in raw or "\\" in raw or ".." in raw or Path(raw).name != raw:
        raise VisualValidationError("Unsafe filename: path separators and '..' are not allowed.")
    if len(raw) > 200:
        raise VisualValidationError("Filename exceeds maximum length of 200 characters.")
    return raw


def _parse_optional_declared_content_type(raw_header: Optional[str]) -> Optional[str]:
    if raw_header is None:
        return None
    cleaned = raw_header.split(";", 1)[0].strip().lower()
    if not cleaned or cleaned == "application/octet-stream":
        return None
    return cleaned


def _lock_booking_row(db: Session, booking_id: int) -> Optional[MaintenanceRequest]:
    """Acquire FOR UPDATE lock strictly on MaintenanceRequest without locking joined User rows."""
    return (
        db.query(MaintenanceRequest)
        .options(
            lazyload(MaintenanceRequest.provider),
            lazyload(MaintenanceRequest.customer),
        )
        .filter(MaintenanceRequest.id == booking_id)
        .populate_existing()
        .with_for_update()
        .first()
    )


async def read_validated_image_stream(
    request: Request,
    *,
    max_size_bytes: int = MAX_IMAGE_BYTES,
    declared_content_type: Optional[str] = None,
) -> tuple[bytes, Literal["jpeg", "png", "webp"], str]:
    """Stream request bytes up to 5 MB without multipart/UploadFile and validate image format.

    Immediately aborts streaming if total bytes exceed `max_size_bytes`.
    """
    buffer = bytearray()
    total = 0
    async for chunk in request.stream():
        if not chunk:
            continue
        total += len(chunk)
        if total > max_size_bytes:
            raise VisualPayloadTooLargeError(
                f"Uploaded image exceeds maximum allowed size of {max_size_bytes} bytes."
            )
        buffer.extend(chunk)

    raw_bytes = bytes(buffer)
    effective_mime = _parse_optional_declared_content_type(
        declared_content_type
        if declared_content_type is not None
        else request.headers.get("content-type")
    )
    fmt = validate_image_bytes(
        raw_bytes,
        declared_content_type=effective_mime,
        max_size_bytes=max_size_bytes,
    )
    return raw_bytes, fmt, _FORMAT_TO_MIME[fmt]


def validate_image_bytes(
    data: bytes,
    *,
    declared_content_type: Optional[str] = None,
    max_size_bytes: int = MAX_IMAGE_BYTES,
) -> Literal["jpeg", "png", "webp"]:
    """Validate non-empty bytes, size cap, magic signature, and declared MIME using AI helper."""
    try:
        fmt = detect_and_validate_image_format(
            data,
            declared_content_type=declared_content_type,
            max_size_bytes=max_size_bytes,
        )
    except ImageValidationError as exc:
        msg = str(exc)
        if "exceeds maximum allowed limit" in msg:
            raise VisualPayloadTooLargeError(msg) from exc
        if msg.startswith("Unsupported image content_type") or (
            msg.startswith("Unsupported or invalid image data")
            and not (
                len(data) >= 3
                and (
                    data[:3] == b"\xff\xd8\xff"
                    or data[:8] == b"\x89PNG\r\n\x1a\n"
                    or (len(data) >= 12 and data[:4] == b"RIFF" and data[8:12] == b"WEBP")
                )
            )
        ):
            raise VisualUnsupportedMediaError(msg) from exc
        raise VisualValidationError(msg) from exc
    return fmt  # type: ignore[return-value]


@dataclass(frozen=True)
class OptimizedWebPImage:
    """Result of EXIF-corrected, dimension-bounded WebP compression."""

    data: bytes
    image_format: Literal["webp"]
    content_type: Literal["image/webp"]
    size_bytes: int
    sha256_checksum: str
    quality_used: int
    original_size: tuple[int, int]
    final_size: tuple[int, int]


def compress_and_optimize_image_to_webp(
    data: bytes,
    *,
    expected_format: Optional[str] = None,
) -> OptimizedWebPImage:
    """Decode JPEG/PNG/WebP safely, apply EXIF orientation, downscale >1920px, and encode WebP <= 2 MB."""
    if not isinstance(data, (bytes, bytearray)) or len(data) == 0:
        raise VisualValidationError("Image data must be non-empty bytes.")
    raw = bytes(data)
    if len(raw) > MAX_IMAGE_BYTES:
        raise VisualPayloadTooLargeError(
            f"Uploaded image exceeds maximum allowed size of {MAX_IMAGE_BYTES} bytes."
        )

    try:
        with warnings.catch_warnings():
            warnings.simplefilter("error", Image.DecompressionBombWarning)

            with Image.open(io.BytesIO(raw)) as verify_img:
                pil_fmt = (verify_img.format or "").upper()
                normalized_pil_fmt = _PIL_FORMAT_TO_ALLOWED.get(pil_fmt)
                if normalized_pil_fmt is None:
                    raise VisualValidationError(
                        "Unsupported or invalid image format. Only valid JPEG, PNG, and WebP images are accepted."
                    )
                if expected_format is not None and normalized_pil_fmt != expected_format:
                    raise VisualValidationError(
                        f"Decoded image format '{normalized_pil_fmt}' does not match '{expected_format}'."
                    )
                verify_img.verify()

            with Image.open(io.BytesIO(raw)) as img:
                if getattr(img, "is_animated", False):
                    img.seek(0)
                img.load()
                transposed = ImageOps.exif_transpose(img)
                if transposed is not img:
                    transposed.load()

                if transposed.mode in ("RGBA", "RGB"):
                    working = transposed
                elif transposed.mode in ("P", "LA", "PA") or "transparency" in transposed.info:
                    working = transposed.convert("RGBA")
                else:
                    working = transposed.convert("RGB")

                orig_w, orig_h = working.size
                if orig_w <= 0 or orig_h <= 0:
                    raise VisualValidationError("Corrupted image has invalid dimensions.")

                if orig_w > MAX_IMAGE_DIMENSION or orig_h > MAX_IMAGE_DIMENSION:
                    scale = MAX_IMAGE_DIMENSION / float(max(orig_w, orig_h))
                    new_w = min(MAX_IMAGE_DIMENSION, max(1, round(orig_w * scale)))
                    new_h = min(MAX_IMAGE_DIMENSION, max(1, round(orig_h * scale)))
                    resized = working.resize((new_w, new_h), Image.Resampling.LANCZOS)
                else:
                    new_w, new_h = orig_w, orig_h
                    resized = working

                encoded: bytes = b""
                quality_used = WEBP_INITIAL_QUALITY
                for quality in range(WEBP_INITIAL_QUALITY, WEBP_MIN_QUALITY - 1, -WEBP_QUALITY_STEP):
                    out_buf = io.BytesIO()
                    resized.save(out_buf, format="WEBP", quality=quality, method=4)
                    candidate = out_buf.getvalue()
                    encoded = candidate
                    quality_used = quality
                    if len(candidate) <= MAX_OPTIMIZED_IMAGE_BYTES:
                        return OptimizedWebPImage(
                            data=candidate,
                            image_format="webp",
                            content_type="image/webp",
                            size_bytes=len(candidate),
                            sha256_checksum=hashlib.sha256(candidate).hexdigest(),
                            quality_used=quality_used,
                            original_size=(orig_w, orig_h),
                            final_size=(new_w, new_h),
                        )

                raise VisualPayloadTooLargeError(
                    f"Compressed WebP image ({len(encoded)} bytes) still exceeds maximum allowed output limit of "
                    f"{MAX_OPTIMIZED_IMAGE_BYTES} bytes at quality {WEBP_MIN_QUALITY}."
                )
    except VisualServiceError:
        raise
    except (
        Image.DecompressionBombError,
        Image.DecompressionBombWarning,
        UnidentifiedImageError,
        OSError,
        SyntaxError,
        ValueError,
        EOFError,
        IndexError,
        RuntimeError,
        TypeError,
    ) as exc:
        raise VisualValidationError("Corrupted or invalid image file.") from exc


def _atomic_write_bytes(target_path: Path, data: bytes) -> None:
    """Write bytes via temp file + atomic os.replace; never leave partial files behind."""
    target_path.parent.mkdir(parents=True, exist_ok=True)
    tmp_path = target_path.with_name(f".{target_path.name}.{uuid.uuid4().hex[:8]}.tmp")
    try:
        with open(tmp_path, "wb") as fh:
            fh.write(data)
            fh.flush()
            os.fsync(fh.fileno())
        os.replace(tmp_path, target_path)
    except Exception:
        try:
            tmp_path.unlink(missing_ok=True)
        except OSError:
            pass
        raise


def _to_image_meta_out(entry: Mapping[str, Any], *, deduplicated: bool = False) -> RepairImageMetaOut:
    return RepairImageMetaOut(
        image_id=str(entry["image_id"]),
        booking_id=int(entry["booking_id"]),
        property_id=(int(entry["property_id"]) if entry.get("property_id") is not None else None),
        role=entry["role"],
        image_format=entry["image_format"],
        content_type=str(entry["content_type"]),
        size_bytes=int(entry["size_bytes"]),
        original_filename=entry.get("original_filename"),
        sha256_checksum=str(entry["sha256_checksum"]),
        uploaded_by_user_id=int(entry["uploaded_by_user_id"]),
        uploaded_by_role=str(entry["uploaded_by_role"]),
        uploaded_at=entry["uploaded_at"],
        deduplicated=deduplicated,
        is_deleted=bool(entry.get("is_deleted", False)),
        deleted_at=entry.get("deleted_at"),
    )


def store_booking_repair_image(
    db: Session,
    *,
    booking_id: int,
    role: Literal["before", "after"],
    data: bytes,
    uploaded_by_user_id: int,
    uploaded_by_role: str,
    declared_content_type: Optional[str] = None,
    filename: Optional[str] = None,
    uploads_dir: Optional[Path | str] = None,
) -> RepairImageMetaOut:
    """Validate, deduplicate, write to private disk storage, and persist metadata in JobExtra."""
    if role not in ("before", "after"):
        raise VisualValidationError("role must be 'before' or 'after'.")

    clean_filename = _sanitize_original_filename(filename)
    normalized_mime = _parse_optional_declared_content_type(declared_content_type)
    detected_format = validate_image_bytes(
        data,
        declared_content_type=normalized_mime,
        max_size_bytes=MAX_IMAGE_BYTES,
    )
    optimized = compress_and_optimize_image_to_webp(
        bytes(data),
        expected_format=detected_format,
    )
    stored_bytes = optimized.data
    stored_format = optimized.image_format
    stored_mime = optimized.content_type
    checksum = optimized.sha256_checksum
    uploads_root = _resolve_uploads_root(uploads_dir)

    with _booking_mutex(booking_id):
        booking = _lock_booking_row(db, booking_id)
        if booking is None:
            raise VisualNotFoundError(f"Booking #{booking_id} not found")
        if booking.status in ("completed", "cancelled"):
            raise VisualConflictError(
                f"Cannot upload repair images for {booking.status} booking #{booking_id}"
            )
        if role == "after" and (booking.status == "open" or booking.assigned_to is None):
            raise VisualConflictError(
                "After-repair images require an assigned technician and active repair state"
            )

        extra_row = _get_or_create_locked_job_extra_row(db, booking_id, create_if_missing=True)
        assert extra_row is not None
        extra_data = copy.deepcopy(extra_row.data) if isinstance(extra_row.data, dict) else {}
        repair_images: list[dict[str, Any]] = [
            dict(item)
            for item in (extra_data.get("repair_images") or [])
            if isinstance(item, Mapping)
        ]

        # Active deduplication on (booking_id, role, sha256_checksum)
        for existing in repair_images:
            if (
                not bool(existing.get("is_deleted", False))
                and int(existing.get("booking_id", -1)) == int(booking_id)
                and existing.get("role") == role
                and existing.get("sha256_checksum") == checksum
            ):
                if not db.new and not db.dirty and not db.deleted:
                    db.rollback()
                return _to_image_meta_out(existing, deduplicated=True)

        active_count = sum(1 for item in repair_images if not bool(item.get("is_deleted", False)))
        if active_count >= MAX_BOOKING_IMAGES:
            if not db.new and not db.dirty and not db.deleted:
                db.rollback()
            raise VisualConflictError(
                f"Maximum active repair image limit ({MAX_BOOKING_IMAGES}) reached for booking #{booking_id}"
            )

        image_id = f"IMG-{booking_id}-{uuid.uuid4().hex[:10]}"
        ext = _FORMAT_TO_EXT[stored_format]
        storage_key = f"bookings/{booking_id}/{role}/{image_id}{ext}"
        target_path = _resolve_safe_storage_path(uploads_root, storage_key)
        now_iso = _utc_now_iso()

        entry: dict[str, Any] = {
            "image_id": image_id,
            "booking_id": int(booking_id),
            "property_id": (int(booking.property_id) if booking.property_id is not None else None),
            "uploaded_by_user_id": int(uploaded_by_user_id),
            "uploaded_by_role": str(uploaded_by_role),
            "role": role,
            "image_format": stored_format,
            "content_type": stored_mime,
            "size_bytes": optimized.size_bytes,
            "original_filename": clean_filename,
            "storage_key": storage_key,
            "sha256_checksum": checksum,
            "uploaded_at": now_iso,
            "deleted_at": None,
            "is_deleted": False,
        }

        _atomic_write_bytes(target_path, stored_bytes)
        try:
            repair_images.append(entry)
            extra_data["repair_images"] = repair_images
            extra_row.data = extra_data
            flag_modified(extra_row, "data")
            db.flush()
            db.commit()
        except SQLAlchemyError as exc:
            try:
                target_path.unlink(missing_ok=True)
            except OSError:
                pass
            if not db.in_transaction():
                pass
            else:
                db.rollback()
            logger.error("Failed to persist image metadata for booking %s: %s", booking_id, type(exc).__name__)
            raise VisualServiceError(
                "Database persistence failed while saving repair image metadata",
                status_code=500,
            ) from exc
        except Exception:
            try:
                target_path.unlink(missing_ok=True)
            except OSError:
                pass
            raise

        return _to_image_meta_out(entry, deduplicated=False)


def list_booking_repair_images(
    db: Session,
    booking_id: int,
    *,
    role: Optional[Literal["before", "after"]] = None,
    include_deleted: bool = False,
) -> RepairImageListOut:
    """List repair image metadata for a booking without mutating database state."""
    booking = db.get(MaintenanceRequest, booking_id)
    if booking is None:
        raise VisualNotFoundError(f"Booking #{booking_id} not found")

    extra_row = db.get(JobExtra, booking_id)
    extra_data = extra_row.data if (extra_row is not None and isinstance(extra_row.data, Mapping)) else {}
    raw_images = extra_data.get("repair_images") or []
    items: list[RepairImageMetaOut] = []
    for entry in raw_images:
        if not isinstance(entry, Mapping):
            continue
        if int(entry.get("booking_id", -1)) != int(booking_id):
            continue
        if not include_deleted and bool(entry.get("is_deleted", False)):
            continue
        if role is not None and entry.get("role") != role:
            continue
        items.append(_to_image_meta_out(entry, deduplicated=False))

    return RepairImageListOut(
        booking_id=int(booking_id),
        count=len(items),
        images=items,
    )


def _image_is_referenced_in_inspections(extra_data: Mapping[str, Any], image_id: str) -> bool:
    latest = extra_data.get("visual_inspection")
    if isinstance(latest, Mapping) and image_id in (latest.get("inspected_image_ids") or []):
        return True
    history = extra_data.get("visual_inspection_history") or []
    for item in history:
        if isinstance(item, Mapping) and image_id in (item.get("inspected_image_ids") or []):
            return True
    return False


def delete_booking_repair_image(
    db: Session,
    *,
    booking_id: int,
    image_id: str,
    expected_uploader_user_id: Optional[int] = None,
    uploads_dir: Optional[Path | str] = None,
) -> RepairImageDeleteOut:
    """Delete an unreferenced image physically or soft-delete an inspection-referenced image."""
    clean_id = (image_id or "").strip()
    if not clean_id:
        raise VisualNotFoundError("Image not found")

    uploads_root = _resolve_uploads_root(uploads_dir)

    with _booking_mutex(booking_id):
        booking = _lock_booking_row(db, booking_id)
        if booking is None:
            raise VisualNotFoundError(f"Booking #{booking_id} not found")
        if booking.status in ("completed", "cancelled"):
            raise VisualConflictError(
                f"Cannot delete repair images for {booking.status} booking #{booking_id}"
            )

        extra_row = _get_or_create_locked_job_extra_row(db, booking_id, create_if_missing=False)
        if extra_row is None or not isinstance(extra_row.data, dict):
            raise VisualNotFoundError(f"Image '{clean_id}' not found on booking #{booking_id}")

        extra_data = copy.deepcopy(extra_row.data)
        repair_images: list[dict[str, Any]] = [
            dict(item)
            for item in (extra_data.get("repair_images") or [])
            if isinstance(item, Mapping)
        ]

        target_idx = next(
            (
                idx
                for idx, item in enumerate(repair_images)
                if item.get("image_id") == clean_id
                and int(item.get("booking_id", -1)) == int(booking_id)
            ),
            None,
        )
        if target_idx is None:
            raise VisualNotFoundError(f"Image '{clean_id}' not found on booking #{booking_id}")

        target_entry = repair_images[target_idx]
        if (
            expected_uploader_user_id is not None
            and int(target_entry.get("uploaded_by_user_id", -1)) != int(expected_uploader_user_id)
        ):
            if not db.new and not db.dirty and not db.deleted:
                db.rollback()
            raise VisualPermissionError("Technicians can only delete their own uploaded evidence")

        if bool(target_entry.get("is_deleted", False)):
            existing_deleted_at = target_entry.get("deleted_at") or _utc_now_iso()
            if not db.new and not db.dirty and not db.deleted:
                db.rollback()
            return RepairImageDeleteOut(
                booking_id=int(booking_id),
                image_id=clean_id,
                deletion_mode="soft_deleted",
                deleted_at=existing_deleted_at,
            )

        now_iso = _utc_now_iso()
        referenced = _image_is_referenced_in_inspections(extra_data, clean_id)
        if referenced:
            target_entry["is_deleted"] = True
            target_entry["deleted_at"] = now_iso
            repair_images[target_idx] = target_entry
            extra_data["repair_images"] = repair_images
            extra_row.data = extra_data
            flag_modified(extra_row, "data")
            db.commit()
            return RepairImageDeleteOut(
                booking_id=int(booking_id),
                image_id=clean_id,
                deletion_mode="soft_deleted",
                deleted_at=now_iso,
            )

        storage_key = str(target_entry.get("storage_key") or "")
        repair_images.pop(target_idx)
        extra_data["repair_images"] = repair_images
        extra_row.data = extra_data
        flag_modified(extra_row, "data")
        db.commit()

        if storage_key:
            try:
                file_path = _resolve_safe_storage_path(uploads_root, storage_key)
                file_path.unlink(missing_ok=True)
            except OSError:
                logger.warning("Failed to unlink unreferenced image file '%s'", storage_key)

        return RepairImageDeleteOut(
            booking_id=int(booking_id),
            image_id=clean_id,
            deletion_mode="physical",
            deleted_at=now_iso,
        )


def _resolve_timeout_seconds(override: Optional[float] = None) -> float:
    if override is not None:
        return max(0.05, float(override))
    raw = os.getenv("VISION_GROQ_TIMEOUT_SECONDS", "").strip()
    if raw:
        try:
            parsed = float(raw)
            if parsed > 0:
                return parsed
        except ValueError:
            logger.warning("Invalid VISION_GROQ_TIMEOUT_SECONDS=%r; using default.", raw)
    return DEFAULT_VISION_TIMEOUT_SECONDS


def _resolve_max_concurrent_calls() -> int:
    raw = os.getenv("VISION_MAX_CONCURRENT_CALLS", "").strip()
    if raw:
        try:
            parsed = int(raw)
            if parsed > 0:
                return parsed
        except ValueError:
            logger.warning("Invalid VISION_MAX_CONCURRENT_CALLS=%r; using default.", raw)
    return DEFAULT_VISION_MAX_CONCURRENT_CALLS


def _prune_stale_buckets_locked(cutoff: float, max_keys: int) -> None:
    stale = [k for k, dq in _RATE_BUCKETS.items() if not dq or dq[-1] <= cutoff]
    for k in stale:
        _RATE_BUCKETS.pop(k, None)
    if len(_RATE_BUCKETS) > max_keys:
        by_oldest = sorted(
            _RATE_BUCKETS.items(),
            key=lambda item: item[1][-1] if item[1] else float("-inf"),
        )
        for evict_key, _ in by_oldest[: len(_RATE_BUCKETS) - max_keys]:
            _RATE_BUCKETS.pop(evict_key, None)


def enforce_visual_rate_limit(
    user_id: int,
    booking_id: int,
    *,
    max_requests: Optional[int] = None,
    window_seconds: Optional[float] = None,
) -> None:
    """Process-local sliding-window rate limiter per `(user_id, booking_id)`.

    Not globally shared across multiple Uvicorn/OS worker processes.
    """
    global _RATE_CALL_COUNT

    limit = max_requests
    if limit is None:
        raw_limit = os.getenv("VISION_RATE_LIMIT_MAX_REQUESTS", "").strip()
        try:
            limit = int(raw_limit) if raw_limit else DEFAULT_VISION_RATE_LIMIT_MAX_REQUESTS
        except ValueError:
            limit = DEFAULT_VISION_RATE_LIMIT_MAX_REQUESTS
    if limit <= 0:
        return

    window = window_seconds
    if window is None:
        raw_win = os.getenv("VISION_RATE_LIMIT_WINDOW_SECONDS", "").strip()
        try:
            window = float(raw_win) if raw_win else DEFAULT_VISION_RATE_LIMIT_WINDOW_SECONDS
        except ValueError:
            window = DEFAULT_VISION_RATE_LIMIT_WINDOW_SECONDS
    if window <= 0:
        return

    now = time.monotonic()
    cutoff = now - window
    key = (int(user_id), int(booking_id))

    with _RATE_LOCK:
        _RATE_CALL_COUNT += 1
        bucket = _RATE_BUCKETS.get(key)
        if bucket is not None:
            while bucket and bucket[0] <= cutoff:
                bucket.popleft()
            if not bucket:
                _RATE_BUCKETS.pop(key, None)
                bucket = None

        if _RATE_CALL_COUNT % _RATE_SWEEP_INTERVAL == 0 or len(_RATE_BUCKETS) >= DEFAULT_VISION_RATE_LIMIT_MAX_KEYS:
            _prune_stale_buckets_locked(cutoff, DEFAULT_VISION_RATE_LIMIT_MAX_KEYS)
            bucket = _RATE_BUCKETS.get(key)

        if bucket is not None and len(bucket) >= limit:
            raise VisualRateLimitError(
                "Too many visual inspection requests for this booking; please try again shortly."
            )

        if bucket is None:
            if len(_RATE_BUCKETS) >= DEFAULT_VISION_RATE_LIMIT_MAX_KEYS:
                _prune_stale_buckets_locked(cutoff, DEFAULT_VISION_RATE_LIMIT_MAX_KEYS - 1)
            bucket = deque()
            _RATE_BUCKETS[key] = bucket
        bucket.append(now)


def _resolve_issue_type_for_booking(
    booking: MaintenanceRequest,
    extra_row: Optional[JobExtra],
) -> IssueType:
    """Resolve validated IssueType from persisted ai_triage or deterministic booking fallback."""
    if extra_row is not None and isinstance(extra_row.data, Mapping):
        ai_triage = extra_row.data.get("ai_triage")
        if isinstance(ai_triage, Mapping):
            ca = ai_triage.get("complaint_analysis")
            if isinstance(ca, Mapping):
                raw_issue = ca.get("issue_type")
                if isinstance(raw_issue, str) and raw_issue.strip() in _ALLOWED_ISSUE_TYPES:
                    return raw_issue.strip()  # type: ignore[return-value]
    fallback_analysis, _, _, _ = load_triage_inputs_for_booking(booking, extra_row)
    return fallback_analysis.issue_type


class _JsonModeFallbackStructuredProxy:
    """Adapts a timed ChatOpenAI client to reuse `invoke_structured_with_json_mode_fallback`."""

    def __init__(self, base_client: ChatOpenAI) -> None:
        self._base_client = base_client

    def with_structured_output(self, schema_cls: type[Any]) -> "_JsonModeRunnable":
        return _JsonModeRunnable(self._base_client, schema_cls)


class _JsonModeRunnable:
    def __init__(self, base_client: ChatOpenAI, schema_cls: type[Any]) -> None:
        self._base_client = base_client
        self._schema_cls = schema_cls

    def invoke(self, messages: Sequence[Any]) -> Any:
        return invoke_structured_with_json_mode_fallback(
            self._base_client,
            self._schema_cls,
            messages,
            logger=logger,
        )


def _create_timed_vision_client(
    *,
    timeout_seconds: float,
    vision_model: Optional[str] = None,
) -> tuple[ChatOpenAI, str]:
    """Create fresh ChatOpenAI vision client with native request_timeout + max_retries=0."""
    load_dotenv(dotenv_path=DEFAULT_ENV_PATH, override=False)

    api_key = os.getenv("GROQ_API_KEY", "").strip()
    if not api_key or api_key.lower() in _PLACEHOLDER_API_KEYS:
        raise VisualInspectionConfigurationError(
            "Missing or invalid required Groq configuration: GROQ_API_KEY."
        )

    resolved_model = (
        vision_model.strip()
        if isinstance(vision_model, str) and vision_model.strip()
        else os.getenv("GROQ_VISION_MODEL", DEFAULT_GROQ_VISION_MODEL).strip()
    )
    if not resolved_model:
        resolved_model = DEFAULT_GROQ_VISION_MODEL

    if resolved_model.lower() in _TEXT_ONLY_GROQ_MODELS:
        raise VisualInspectionConfigurationError(
            f"Configured model '{resolved_model}' is text-only and does not support image inputs. "
            f"Use a multimodal vision model such as '{DEFAULT_GROQ_VISION_MODEL}'."
        )

    client = ChatOpenAI(
        model=resolved_model,
        api_key=api_key,
        base_url=GROQ_BASE_URL,
        temperature=0,
        request_timeout=timeout_seconds,
        max_retries=0,
    )
    return client, resolved_model


def _close_owned_client(client: Any) -> None:
    root_client = getattr(client, "root_client", None)
    close_fn = getattr(root_client, "close", None)
    if callable(close_fn):
        try:
            close_fn()
        except Exception:
            pass


def _is_timeout_exception(exc: Exception) -> bool:
    cur: Optional[BaseException] = exc
    seen: set[int] = set()
    while cur is not None and id(cur) not in seen:
        seen.add(id(cur))
        cls_name = type(cur).__name__.lower()
        msg = str(cur).lower()
        if isinstance(cur, TimeoutError) or "timeout" in cls_name or "timed out" in msg:
            return True
        cur = cur.__cause__ or cur.__context__
    return False


def _determine_inspection_context(
    booking_status: str,
    *,
    has_before: bool,
    has_after: bool,
) -> Literal["initial_condition", "repair_progress", "post_repair"]:
    if booking_status == "completed" or (has_before and has_after):
        return "post_repair"
    if booking_status == "open" or (has_before and not has_after and booking_status == "assigned"):
        return "initial_condition"
    return "repair_progress"


def _normalize_visual_inspection_result(
    raw: VisualInspectionResult,
    *,
    selected_inputs: Sequence[VisionImageInput],
    booking_status: str,
) -> dict[str, Any]:
    """Enforce Backend evidence-completeness, quality-clamping, and safety invariants."""
    role_map: dict[str, Literal["before", "after"]] = {
        img.image_id: img.role for img in selected_inputs
    }
    has_before = any(img.role == "before" for img in selected_inputs)
    has_after = any(img.role == "after" for img in selected_inputs)

    if has_before and has_after:
        completeness: Literal["before_and_after", "before_only", "after_only"] = "before_and_after"
    elif has_before:
        completeness = "before_only"
    else:
        completeness = "after_only"

    before_quality = raw.before_image_quality if has_before else "not_provided"
    after_quality = raw.after_image_quality if has_after else "not_provided"

    improvement = raw.apparent_repair_improvement
    sufficiency = raw.evidence_sufficiency
    limitations = list(raw.limitations)

    if completeness == "before_only":
        improvement = "indeterminate"
        msg = "No after-repair image provided to verify repair completion."
        if msg not in limitations:
            limitations.append(msg)
        if sufficiency == "sufficient":
            sufficiency = "partial"
    elif completeness == "after_only":
        improvement = "indeterminate"
        msg = "No before-repair image provided for baseline comparison."
        if msg not in limitations:
            limitations.append(msg)
        if sufficiency == "sufficient":
            sufficiency = "partial"

    provided_qualities = [
        q for q in (before_quality, after_quality) if q != "not_provided"
    ]
    if provided_qualities:
        if all(q == "unusable" for q in provided_qualities):
            sufficiency = "insufficient"
            if completeness == "before_and_after":
                improvement = "indeterminate"
        elif any(q == "unusable" for q in provided_qualities):
            if sufficiency == "sufficient":
                sufficiency = "partial"
        elif all(q == "poor" for q in provided_qualities):
            if sufficiency in ("sufficient", "partial"):
                sufficiency = "unclear"

    inspection_context = _determine_inspection_context(
        booking_status,
        has_before=has_before,
        has_after=has_after,
    )

    return {
        "issue_type": raw.issue_type,
        "inspection_context": inspection_context,
        "evidence_completeness": completeness,
        "inspected_image_ids": [img.image_id for img in selected_inputs],
        "inspected_image_roles": role_map,
        "visual_observations": list(raw.visual_observations),
        "before_image_quality": before_quality,
        "after_image_quality": after_quality,
        "visible_damage": list(raw.visible_damage),
        "apparent_repair_improvement": improvement,
        "evidence_sufficiency": sufficiency,
        "confidence_score": float(raw.confidence_score),
        "limitations": limitations,
        "recommended_action": raw.recommended_action,
        "safety_cleared_by_image": False,
        "model_used": raw.model_used,
        "scope_note": VISUAL_INSPECTION_SCOPE_NOTE,
    }


def _invoke_vision_service_bounded(
    selected_inputs: Sequence[VisionImageInput],
    *,
    booking_id: int,
    issue_type: IssueType,
    complaint_description: Optional[str],
    repair_description: Optional[str],
    timeout_seconds: float,
    vision_service: Optional[VisualInspectionService] = None,
    llm: Optional[Any] = None,
    vision_model: Optional[str] = None,
) -> VisualInspectionResult:
    """Run AI Engine VisualInspectionService with bounded concurrency and native HTTP timeout."""
    global _IN_FLIGHT_VISION_CALLS

    max_concurrent = _resolve_max_concurrent_calls()
    with _CONCURRENCY_LOCK:
        if _IN_FLIGHT_VISION_CALLS >= max_concurrent:
            raise VisualOverloadError(
                "Visual inspection service is temporarily overloaded; please try again shortly."
            )
        _IN_FLIGHT_VISION_CALLS += 1

    owned_client: Optional[ChatOpenAI] = None
    try:
        if vision_service is not None:
            future = _SHARED_VISION_FALLBACK_EXECUTOR.submit(
                vision_service.inspect_images,
                selected_inputs,
                job_id=str(booking_id),
                issue_type=issue_type,
                complaint_description=complaint_description,
                repair_description=repair_description,
            )
            return future.result(timeout=timeout_seconds)

        if llm is not None:
            if isinstance(llm, _CHAT_OPENAI_CLS):
                proxy: Any = _JsonModeFallbackStructuredProxy(llm)
                provider = GroqVisionProvider(
                    llm=proxy,
                    vision_model=vision_model or getattr(llm, "model_name", None),
                )
                service = VisualInspectionService(provider=provider)
                return service.inspect_images(
                    selected_inputs,
                    job_id=str(booking_id),
                    issue_type=issue_type,
                    complaint_description=complaint_description,
                    repair_description=repair_description,
                )

            provider = GroqVisionProvider(llm=llm, vision_model=vision_model)
            service = VisualInspectionService(provider=provider)
            future = _SHARED_VISION_FALLBACK_EXECUTOR.submit(
                service.inspect_images,
                selected_inputs,
                job_id=str(booking_id),
                issue_type=issue_type,
                complaint_description=complaint_description,
                repair_description=repair_description,
            )
            return future.result(timeout=timeout_seconds)

        owned_client, resolved_model = _create_timed_vision_client(
            timeout_seconds=timeout_seconds,
            vision_model=vision_model,
        )
        proxy_llm = _JsonModeFallbackStructuredProxy(owned_client)
        provider = GroqVisionProvider(llm=proxy_llm, vision_model=resolved_model)
        service = VisualInspectionService(provider=provider)
        return service.inspect_images(
            selected_inputs,
            job_id=str(booking_id),
            issue_type=issue_type,
            complaint_description=complaint_description,
            repair_description=repair_description,
        )
    finally:
        if owned_client is not None:
            _close_owned_client(owned_client)
        with _CONCURRENCY_LOCK:
            _IN_FLIGHT_VISION_CALLS = max(0, _IN_FLIGHT_VISION_CALLS - 1)


def run_booking_visual_inspection(
    db: Session,
    *,
    booking_id: int,
    triggered_by_user_id: int,
    triggered_by_role: str,
    inspection_in: Optional[VisualInspectionIn] = None,
    uploads_dir: Optional[Path | str] = None,
    vision_service: Optional[VisualInspectionService] = None,
    llm: Optional[Any] = None,
    vision_model: Optional[str] = None,
    timeout_seconds: Optional[float] = None,
) -> VisualInspectionOut:
    """Execute 14-step lock-safe, cancellation-safe, normalized visual inspection for a booking."""
    params = inspection_in or VisualInspectionIn()
    uploads_root = _resolve_uploads_root(uploads_dir)

    # 1-3: Read booking, validate lifecycle, load active repair_images
    booking = db.get(MaintenanceRequest, booking_id)
    if booking is None:
        raise VisualNotFoundError(f"Booking #{booking_id} not found")
    if booking.status == "cancelled":
        raise VisualConflictError(
            f"Cannot run visual inspection for cancelled booking #{booking_id}"
        )

    extra_row = db.get(JobExtra, booking_id)
    extra_data = extra_row.data if (extra_row is not None and isinstance(extra_row.data, Mapping)) else {}
    active_entries: list[dict[str, Any]] = [
        dict(item)
        for item in (extra_data.get("repair_images") or [])
        if isinstance(item, Mapping)
        and int(item.get("booking_id", -1)) == int(booking_id)
        and not bool(item.get("is_deleted", False))
    ]
    by_id = {str(item["image_id"]): item for item in active_entries if item.get("image_id")}

    if params.image_ids is not None:
        chosen_entries: list[dict[str, Any]] = []
        for iid in params.image_ids:
            if iid not in by_id:
                raise VisualNotFoundError(
                    f"Active image '{iid}' not found on booking #{booking_id}"
                )
            chosen_entries.append(by_id[iid])
    else:
        chosen_entries = active_entries

    if not chosen_entries:
        raise VisualConflictError(
            f"No active repair images available for booking #{booking_id}"
        )

    # 4-5: Load image bytes & verify SHA-256 BEFORE releasing snapshot and BEFORE calling AI
    loaded_inputs: list[VisionImageInput] = []
    checksum_by_id: dict[str, str] = {}
    for entry in chosen_entries:
        iid = str(entry["image_id"])
        storage_key = str(entry.get("storage_key") or "")
        expected_sha = str(entry.get("sha256_checksum") or "")
        file_path = _resolve_safe_storage_path(uploads_root, storage_key)
        if not file_path.is_file():
            raise VisualConflictError(
                f"Referenced image file for '{iid}' is missing from storage"
            )
        raw_bytes = file_path.read_bytes()
        actual_sha = hashlib.sha256(raw_bytes).hexdigest()
        if not expected_sha or actual_sha != expected_sha:
            raise VisualConflictError(
                f"Checksum mismatch for image '{iid}'; aborting inspection"
            )
        loaded_inputs.append(
            VisionImageInput(
                image_id=iid,
                role=entry["role"],
                image_format=entry["image_format"],
                content_type=str(entry["content_type"]),
                data_bytes=raw_bytes,
            )
        )
        checksum_by_id[iid] = expected_sha

    selected_inputs, _ = _select_representative_images(
        loaded_inputs, max_images=MAX_GROQ_VISION_IMAGES
    )
    selected_checksums = {
        img.image_id: checksum_by_id[img.image_id] for img in selected_inputs
    }

    issue_type = _resolve_issue_type_for_booking(booking, extra_row)
    complaint_description = (booking.description or booking.title or "").strip() or None
    initial_status = booking.status
    effective_timeout = _resolve_timeout_seconds(timeout_seconds)

    # 6: Release clean read snapshot BEFORE external Groq Vision HTTP call
    if not db.new and not db.dirty and not db.deleted:
        db.rollback()

    # 7: Execute Vision AI cleanly outside DB locks
    try:
        raw_result = _invoke_vision_service_bounded(
            selected_inputs,
            booking_id=booking_id,
            issue_type=issue_type,
            complaint_description=complaint_description,
            repair_description=params.repair_description,
            timeout_seconds=effective_timeout,
            vision_service=vision_service,
            llm=llm,
            vision_model=vision_model,
        )
    except VisualServiceError:
        raise
    except TimeoutError as exc:
        logger.warning(
            "Visual inspection timed out for booking %s after %.1fs",
            booking_id,
            effective_timeout,
        )
        raise VisualUpstreamError(
            "TimeoutError: Visual inspection exceeded the request timeout."
        ) from exc
    except (
        VisualInspectionConfigurationError,
        VisualInspectionValidationError,
        VisualInspectionError,
        ValueError,
    ) as exc:
        if _is_timeout_exception(exc):
            raise VisualUpstreamError(
                "TimeoutError: Visual inspection exceeded the request timeout."
            ) from exc
        safe_msg = _sanitize_error_message(exc)
        logger.warning("Visual inspection failed for booking %s: %s", booking_id, safe_msg)
        raise VisualUpstreamError(safe_msg) from exc
    except Exception as exc:
        safe_msg = _sanitize_error_message(exc)
        logger.warning("Unexpected visual inspection failure for booking %s: %s", booking_id, safe_msg)
        raise VisualUpstreamError(safe_msg) from exc

    normalized = _normalize_visual_inspection_result(
        raw_result,
        selected_inputs=selected_inputs,
        booking_status=initial_status,
    )

    # 8-14: Re-acquire booking mutex + InnoDB FOR UPDATE locks, recheck cancellation/images, persist
    inspection_id = f"VIS-{booking_id}-{uuid.uuid4().hex[:10]}"
    inspected_at = _utc_now_iso()

    with _booking_mutex(booking_id):
        locked_booking = _lock_booking_row(db, booking_id)
        if locked_booking is None:
            raise VisualNotFoundError(f"Booking #{booking_id} not found")
        if locked_booking.status == "cancelled":
            if not db.new and not db.dirty and not db.deleted:
                db.rollback()
            raise VisualConflictError(
                f"Booking #{booking_id} was cancelled during visual inspection; result not persisted"
            )

        locked_extra = _get_or_create_locked_job_extra_row(db, booking_id, create_if_missing=True)
        assert locked_extra is not None
        locked_data = copy.deepcopy(locked_extra.data) if isinstance(locked_extra.data, dict) else {}

        current_active_by_id = {
            str(item["image_id"]): item
            for item in (locked_data.get("repair_images") or [])
            if isinstance(item, Mapping)
            and int(item.get("booking_id", -1)) == int(booking_id)
            and not bool(item.get("is_deleted", False))
            and item.get("image_id")
        }
        for req_id, req_sha in selected_checksums.items():
            cur_entry = current_active_by_id.get(req_id)
            if cur_entry is None or str(cur_entry.get("sha256_checksum") or "") != req_sha:
                if not db.new and not db.dirty and not db.deleted:
                    db.rollback()
                raise VisualConflictError(
                    f"Image '{req_id}' was deleted or modified during visual inspection; result not persisted"
                )

        record: dict[str, Any] = {
            "inspection_id": inspection_id,
            "booking_id": int(booking_id),
            "property_id": (
                int(locked_booking.property_id)
                if locked_booking.property_id is not None
                else None
            ),
            "triggered_by_user_id": int(triggered_by_user_id),
            "triggered_by_role": str(triggered_by_role),
            "inspected_at": inspected_at,
            "repair_description_used": params.repair_description,
            "inspected_image_checksums": selected_checksums,
            **normalized,
        }

        history: list[dict[str, Any]] = [
            dict(item)
            for item in (locked_data.get("visual_inspection_history") or [])
            if isinstance(item, Mapping)
        ]
        prev_total = int(locked_data.get("visual_inspection_total_count") or len(history))
        total_count = prev_total + 1
        history.append(record)

        truncated = bool(locked_data.get("visual_inspection_truncated", False))
        oldest_pruned_at = locked_data.get("visual_inspection_oldest_pruned_at")
        if len(history) > MAX_VISUAL_INSPECTION_HISTORY:
            pruned = history[:-MAX_VISUAL_INSPECTION_HISTORY]
            history = history[-MAX_VISUAL_INSPECTION_HISTORY:]
            truncated = True
            oldest_pruned_at = pruned[-1].get("inspected_at") or oldest_pruned_at

        locked_data["visual_inspection"] = record
        locked_data["visual_inspection_history"] = history
        locked_data["visual_inspection_total_count"] = total_count
        locked_data["visual_inspection_truncated"] = truncated
        locked_data["visual_inspection_oldest_pruned_at"] = oldest_pruned_at

        try:
            locked_extra.data = locked_data
            flag_modified(locked_extra, "data")
            db.flush()
            db.commit()
        except SQLAlchemyError as exc:
            db.rollback()
            logger.error("Failed to persist visual inspection for booking %s: %s", booking_id, type(exc).__name__)
            raise VisualServiceError(
                "Database persistence failed while saving visual inspection results",
                status_code=500,
            ) from exc

        return VisualInspectionOut(**record)


def get_booking_visual_inspection_history(
    db: Session,
    booking_id: int,
    *,
    uploads_dir: Optional[Path | str] = None,
) -> VisualInspectionHistoryOut:
    """Return latest visual inspection, bounded history, and image availability without DB writes."""
    booking = db.get(MaintenanceRequest, booking_id)
    if booking is None:
        raise VisualNotFoundError(f"Booking #{booking_id} not found")

    uploads_root = _resolve_uploads_root(uploads_dir)
    extra_row = db.get(JobExtra, booking_id)
    extra_data = extra_row.data if (extra_row is not None and isinstance(extra_row.data, Mapping)) else {}

    repair_images_by_id: dict[str, Mapping[str, Any]] = {
        str(item["image_id"]): item
        for item in (extra_data.get("repair_images") or [])
        if isinstance(item, Mapping) and item.get("image_id")
    }

    raw_history = [
        item
        for item in (extra_data.get("visual_inspection_history") or [])
        if isinstance(item, Mapping)
    ]
    raw_latest = extra_data.get("visual_inspection")
    if not raw_history and isinstance(raw_latest, Mapping):
        raw_history = [raw_latest]

    history_models = [VisualInspectionOut(**item) for item in raw_history]
    latest_model = (
        VisualInspectionOut(**raw_latest)
        if isinstance(raw_latest, Mapping)
        else (history_models[-1] if history_models else None)
    )

    availability: dict[str, Literal["active", "soft_deleted", "missing_file"]] = {}
    referenced_ids: list[str] = []
    for rec in history_models:
        for iid in rec.inspected_image_ids:
            if iid not in referenced_ids:
                referenced_ids.append(iid)
    if latest_model is not None:
        for iid in latest_model.inspected_image_ids:
            if iid not in referenced_ids:
                referenced_ids.append(iid)

    for iid in referenced_ids:
        img_meta = repair_images_by_id.get(iid)
        if img_meta is None:
            availability[iid] = "missing_file"
        elif bool(img_meta.get("is_deleted", False)):
            availability[iid] = "soft_deleted"
        else:
            storage_key = str(img_meta.get("storage_key") or "")
            try:
                file_path = _resolve_safe_storage_path(uploads_root, storage_key)
                availability[iid] = "active" if file_path.is_file() else "missing_file"
            except VisualServiceError:
                availability[iid] = "missing_file"

    total_count = int(extra_data.get("visual_inspection_total_count") or len(history_models))
    truncated = bool(extra_data.get("visual_inspection_truncated", False))

    return VisualInspectionHistoryOut(
        booking_id=int(booking_id),
        has_inspection=latest_model is not None,
        latest_inspection=latest_model,
        history=history_models,
        total_inspections_count=total_count,
        history_truncated=truncated,
        image_availability=availability,
    )


__all__ = [
    "MAX_BOOKING_IMAGES",
    "MAX_GROQ_VISION_IMAGES",
    "MAX_IMAGE_BYTES",
    "MAX_IMAGE_DIMENSION",
    "MAX_OPTIMIZED_IMAGE_BYTES",
    "MAX_VISUAL_INSPECTION_HISTORY",
    "OptimizedWebPImage",
    "VisualConflictError",
    "VisualNotFoundError",
    "VisualOverloadError",
    "VisualPayloadTooLargeError",
    "VisualPermissionError",
    "VisualRateLimitError",
    "VisualServiceError",
    "VisualUnsupportedMediaError",
    "VisualUpstreamError",
    "VisualValidationError",
    "compress_and_optimize_image_to_webp",
    "delete_booking_repair_image",
    "enforce_visual_rate_limit",
    "get_booking_visual_inspection_history",
    "list_booking_repair_images",
    "read_validated_image_stream",
    "reset_visual_guards",
    "run_booking_visual_inspection",
    "store_booking_repair_image",
    "validate_image_bytes",
]
