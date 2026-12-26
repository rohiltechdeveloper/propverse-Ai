"""Image upload validation, temporary local file storage, and in-memory metadata repository.

Storage Migration Architecture (No Database / No Cloud Storage Yet):
- Image bytes are written only behind the `ImageStorage` protocol (`LocalTemporaryImageStorage`),
  never inside Pydantic models or metadata repositories.
- Image metadata (`ImageUploadMetadata`) is stored behind the `ImageMetadataRepository`
  protocol (`InMemoryImageMetadataRepository`).
- To migrate to S3-compatible object storage + PostgreSQL later, swap
  `LocalTemporaryImageStorage` for an `S3ImageStorage` implementation and
  `InMemoryImageMetadataRepository` for a database repository without changing
  `RepairImageService`, `VisualInspectionService`, or `verify_repair()`.
"""

from __future__ import annotations

from datetime import datetime, timezone
import hashlib
from pathlib import Path
import shutil
import tempfile
from threading import RLock
from typing import TYPE_CHECKING, Literal, Optional, Protocol, Sequence
import uuid

from pydantic import BaseModel, ConfigDict, Field

if TYPE_CHECKING:
    from workflows.repair_job_workflow import RepairJob


def _is_repair_job(job: object) -> bool:
    """Lazy runtime type check to avoid circular imports with workflows.repair_job_workflow."""
    from workflows.repair_job_workflow import RepairJob

    return isinstance(job, RepairJob)

ImageRole = Literal["before", "after"]
AllowedImageFormat = Literal["jpeg", "png", "webp"]

DEFAULT_MAX_IMAGE_BYTES = 5 * 1024 * 1024  # 5 MB per uploaded image

_FORMAT_TO_MIME: dict[AllowedImageFormat, str] = {
    "jpeg": "image/jpeg",
    "png": "image/png",
    "webp": "image/webp",
}

_FORMAT_TO_EXT: dict[AllowedImageFormat, str] = {
    "jpeg": ".jpg",
    "png": ".png",
    "webp": ".webp",
}

_MIME_ALIASES: dict[str, AllowedImageFormat] = {
    "image/jpeg": "jpeg",
    "image/jpg": "jpeg",
    "image/png": "png",
    "image/webp": "webp",
}


class ImageStorageError(Exception):
    """Base error for repair image upload, validation, and storage operations."""


class ImageValidationError(ImageStorageError, ValueError):
    """Raised when uploaded image bytes, format, size, or ownership are invalid."""


class ImageNotFoundError(ImageStorageError, KeyError):
    """Raised when requested image metadata or bytes cannot be found."""


class ImageUploadMetadata(BaseModel):
    """Lightweight Pydantic v2 metadata for an uploaded image (no raw bytes stored)."""

    model_config = ConfigDict(str_strip_whitespace=True)

    image_id: str = Field(..., min_length=1)
    job_id: str = Field(..., min_length=1)
    property_id: str = Field(..., min_length=1)
    technician_id: Optional[str] = None
    role: ImageRole
    image_format: AllowedImageFormat
    content_type: str = Field(..., min_length=1)
    size_bytes: int = Field(..., gt=0)
    original_filename: Optional[str] = None
    storage_key: str = Field(..., min_length=1)
    sha256_checksum: str = Field(..., min_length=64, max_length=64)
    uploaded_at: str = Field(..., min_length=1)
    in_memory_metadata_only: Literal[True] = True


class ImageStorage(Protocol):
    """Abstract storage interface for raw image bytes (local temp now, S3/object store later)."""

    def save_bytes(self, storage_key: str, data: bytes) -> str:
        """Persist raw image bytes under storage_key and return resolved storage_key."""

    def read_bytes(self, storage_key: str) -> bytes:
        """Read raw image bytes for storage_key."""

    def delete_bytes(self, storage_key: str) -> bool:
        """Delete raw image bytes for storage_key; return True if deleted."""

    def exists(self, storage_key: str) -> bool:
        """Return True if raw image bytes exist at storage_key."""

    def cleanup_prefix(self, prefix: str) -> int:
        """Delete all stored objects matching a prefix (e.g. job directory); return count."""


class ImageMetadataRepository(Protocol):
    """Abstract metadata store interface (in-memory now, database repository later)."""

    def add(self, metadata: ImageUploadMetadata) -> ImageUploadMetadata:
        """Store a new ImageUploadMetadata record."""

    def get(self, image_id: str) -> Optional[ImageUploadMetadata]:
        """Fetch metadata by image_id or return None."""

    def list_for_job(
        self,
        job_id: str,
        *,
        role: Optional[ImageRole] = None,
    ) -> list[ImageUploadMetadata]:
        """List metadata records belonging to job_id, optionally filtered by role."""

    def delete(self, image_id: str) -> bool:
        """Delete metadata by image_id; return True if removed."""

    def delete_for_job(self, job_id: str) -> int:
        """Delete all metadata entries associated with job_id; return count removed."""

    def clear(self) -> None:
        """Remove all metadata records."""


class LocalTemporaryImageStorage:
    """Configurable local temporary filesystem implementation of ImageStorage."""

    def __init__(self, base_dir: Optional[Path | str] = None) -> None:
        if base_dir is None:
            self._base_dir = Path(tempfile.mkdtemp(prefix="propverse_repair_images_")).resolve()
            self._owns_temp_dir = True
        else:
            self._base_dir = Path(base_dir).resolve()
            self._base_dir.mkdir(parents=True, exist_ok=True)
            self._owns_temp_dir = False
        self._lock = RLock()

    @property
    def base_dir(self) -> Path:
        return self._base_dir

    def _resolve_safe_path(self, storage_key: str) -> Path:
        clean_key = storage_key.strip().lstrip("/\\")
        if not clean_key:
            raise ImageValidationError("storage_key must be a non-empty relative path.")
        candidate = (self._base_dir / clean_key).resolve()
        if candidate != self._base_dir and self._base_dir not in candidate.parents:
            raise ImageValidationError("storage_key escapes configured temporary storage directory.")
        return candidate

    def save_bytes(self, storage_key: str, data: bytes) -> str:
        with self._lock:
            target = self._resolve_safe_path(storage_key)
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(data)
            return storage_key

    def read_bytes(self, storage_key: str) -> bytes:
        with self._lock:
            target = self._resolve_safe_path(storage_key)
            if not target.is_file():
                raise ImageNotFoundError(f"Stored image bytes not found for key '{storage_key}'.")
            return target.read_bytes()

    def delete_bytes(self, storage_key: str) -> bool:
        with self._lock:
            target = self._resolve_safe_path(storage_key)
            if not target.is_file():
                return False
            target.unlink()
            return True

    def exists(self, storage_key: str) -> bool:
        with self._lock:
            target = self._resolve_safe_path(storage_key)
            return target.is_file()

    def cleanup_prefix(self, prefix: str) -> int:
        with self._lock:
            clean_prefix = prefix.strip().lstrip("/\\")
            if not clean_prefix:
                return 0
            target_dir = self._resolve_safe_path(clean_prefix)
            if not target_dir.exists():
                return 0
            if target_dir.is_file():
                target_dir.unlink()
                return 1
            file_count = sum(1 for item in target_dir.rglob("*") if item.is_file())
            shutil.rmtree(target_dir, ignore_errors=True)
            return file_count

    def cleanup_all(self) -> None:
        """Remove all temporary files stored inside this LocalTemporaryImageStorage."""
        with self._lock:
            if not self._base_dir.exists():
                return
            for child in list(self._base_dir.iterdir()):
                if child.is_dir():
                    shutil.rmtree(child, ignore_errors=True)
                elif child.is_file():
                    child.unlink(missing_ok=True)
            if self._owns_temp_dir:
                shutil.rmtree(self._base_dir, ignore_errors=True)


class InMemoryImageMetadataRepository:
    """Thread-safe in-memory repository for ImageUploadMetadata (no database)."""

    def __init__(self) -> None:
        self._lock = RLock()
        self._by_id: dict[str, ImageUploadMetadata] = {}
        self._by_job: dict[str, list[str]] = {}

    def add(self, metadata: ImageUploadMetadata) -> ImageUploadMetadata:
        with self._lock:
            self._by_id[metadata.image_id] = metadata
            self._by_job.setdefault(metadata.job_id, []).append(metadata.image_id)
            return metadata.model_copy(deep=True)

    def get(self, image_id: str) -> Optional[ImageUploadMetadata]:
        clean = image_id.strip() if isinstance(image_id, str) else ""
        with self._lock:
            item = self._by_id.get(clean)
            return item.model_copy(deep=True) if item is not None else None

    def list_for_job(
        self,
        job_id: str,
        *,
        role: Optional[ImageRole] = None,
    ) -> list[ImageUploadMetadata]:
        clean_job = job_id.strip() if isinstance(job_id, str) else ""
        with self._lock:
            ids = list(self._by_job.get(clean_job, []))
            items = [self._by_id[iid].model_copy(deep=True) for iid in ids if iid in self._by_id]
            if role is not None:
                items = [item for item in items if item.role == role]
            return items

    def delete(self, image_id: str) -> bool:
        clean = image_id.strip() if isinstance(image_id, str) else ""
        with self._lock:
            item = self._by_id.pop(clean, None)
            if item is None:
                return False
            job_ids = self._by_job.get(item.job_id)
            if job_ids is not None and clean in job_ids:
                job_ids.remove(clean)
            return True

    def delete_for_job(self, job_id: str) -> int:
        clean_job = job_id.strip() if isinstance(job_id, str) else ""
        with self._lock:
            ids = self._by_job.pop(clean_job, [])
            removed = 0
            for iid in ids:
                if self._by_id.pop(iid, None) is not None:
                    removed += 1
            return removed

    def clear(self) -> None:
        with self._lock:
            self._by_id.clear()
            self._by_job.clear()


def detect_and_validate_image_format(
    data: bytes,
    *,
    declared_content_type: Optional[str] = None,
    max_size_bytes: int = DEFAULT_MAX_IMAGE_BYTES,
) -> AllowedImageFormat:
    """Validate non-empty image bytes, max size, magic signature, and optional declared MIME."""
    if not isinstance(data, (bytes, bytearray)) or len(data) == 0:
        raise ImageValidationError("Image data must be non-empty bytes.")
    raw = bytes(data)
    if len(raw) > max_size_bytes:
        raise ImageValidationError(
            f"Image size ({len(raw)} bytes) exceeds maximum allowed limit of {max_size_bytes} bytes."
        )

    detected: Optional[AllowedImageFormat] = None
    if len(raw) >= 4 and raw[:3] == b"\xff\xd8\xff":
        # JPEG starts with SOI (FFD8) + marker (FF); require EOI (FFD9) or reasonable length >= 16 bytes
        if len(raw) >= 16:
            detected = "jpeg"
    elif len(raw) >= 24 and raw[:8] == b"\x89PNG\r\n\x1a\n" and b"IHDR" in raw[8:24]:
        detected = "png"
    elif len(raw) >= 16 and raw[:4] == b"RIFF" and raw[8:12] == b"WEBP":
        detected = "webp"

    if detected is None:
        raise ImageValidationError(
            "Unsupported or invalid image data. Only valid JPEG, PNG, and WebP images are accepted."
        )

    if declared_content_type is not None:
        normalized_mime = declared_content_type.strip().lower()
        if normalized_mime not in _MIME_ALIASES:
            raise ImageValidationError(
                f"Unsupported image content_type '{declared_content_type}'. "
                "Allowed types: image/jpeg, image/png, image/webp."
            )
        if _MIME_ALIASES[normalized_mime] != detected:
            raise ImageValidationError(
                f"Declared content_type '{declared_content_type}' does not match detected "
                f"image format '{detected}'."
            )

    return detected


def _utc_iso_now() -> str:
    return datetime.now(timezone.utc).isoformat()


class RepairImageService:
    """Coordinates image validation, temporary byte storage, and metadata repository."""

    def __init__(
        self,
        *,
        storage: Optional[ImageStorage] = None,
        repository: Optional[ImageMetadataRepository] = None,
        max_size_bytes: int = DEFAULT_MAX_IMAGE_BYTES,
    ) -> None:
        if max_size_bytes <= 0:
            raise ValueError("max_size_bytes must be positive.")
        self._storage: ImageStorage = (
            storage if storage is not None else LocalTemporaryImageStorage()
        )
        self._repository: ImageMetadataRepository = (
            repository if repository is not None else InMemoryImageMetadataRepository()
        )
        self._max_size_bytes = max_size_bytes

    def upload_image(
        self,
        *,
        job: RepairJob,
        role: ImageRole,
        data: bytes,
        technician_id: Optional[str] = None,
        content_type: Optional[str] = None,
        filename: Optional[str] = None,
        uploaded_at: Optional[str] = None,
    ) -> ImageUploadMetadata:
        """Validate ownership/format/size, store raw bytes via ImageStorage, and save metadata."""
        if not _is_repair_job(job):
            raise ImageValidationError("job must be a RepairJob instance.")
        if role not in ("before", "after"):
            raise ImageValidationError("role must be 'before' or 'after'.")

        clean_tech = technician_id.strip() if isinstance(technician_id, str) and technician_id.strip() else None
        if (
            clean_tech is not None
            and job.referenced_technician_id is not None
            and clean_tech != job.referenced_technician_id
        ):
            raise ImageValidationError(
                f"Job ownership mismatch: job '{job.job_id}' references technician "
                f"'{job.referenced_technician_id}', not '{clean_tech}'."
            )

        detected_format = detect_and_validate_image_format(
            data,
            declared_content_type=content_type,
            max_size_bytes=self._max_size_bytes,
        )
        raw = bytes(data)
        image_id = f"IMG-{job.job_id}-{uuid.uuid4().hex[:10]}"
        ext = _FORMAT_TO_EXT[detected_format]
        storage_key = f"{job.job_id}/{role}/{image_id}{ext}"
        checksum = hashlib.sha256(raw).hexdigest()
        timestamp = (
            uploaded_at.strip()
            if isinstance(uploaded_at, str) and uploaded_at.strip()
            else _utc_iso_now()
        )
        clean_filename = (
            filename.strip() if isinstance(filename, str) and filename.strip() else None
        )

        self._storage.save_bytes(storage_key, raw)
        metadata = ImageUploadMetadata(
            image_id=image_id,
            job_id=job.job_id,
            property_id=job.property_id,
            technician_id=clean_tech or job.referenced_technician_id,
            role=role,
            image_format=detected_format,
            content_type=_FORMAT_TO_MIME[detected_format],
            size_bytes=len(raw),
            original_filename=clean_filename,
            storage_key=storage_key,
            sha256_checksum=checksum,
            uploaded_at=timestamp,
        )
        return self._repository.add(metadata)

    def get_image_metadata(self, image_id: str) -> ImageUploadMetadata:
        meta = self._repository.get(image_id)
        if meta is None:
            raise ImageNotFoundError(f"Image '{image_id}' metadata not found.")
        return meta

    def get_job_images(
        self,
        job_id: str,
        *,
        role: Optional[ImageRole] = None,
    ) -> list[ImageUploadMetadata]:
        return self._repository.list_for_job(job_id, role=role)

    def load_image_bytes(
        self,
        image_id: str,
        *,
        expected_job_id: Optional[str] = None,
    ) -> bytes:
        meta = self.get_image_metadata(image_id)
        if expected_job_id is not None and meta.job_id != expected_job_id:
            raise ImageValidationError(
                f"Image '{image_id}' belongs to job '{meta.job_id}', not '{expected_job_id}'."
            )
        return self._storage.read_bytes(meta.storage_key)

    def delete_image(self, image_id: str) -> bool:
        meta = self._repository.get(image_id)
        if meta is None:
            return False
        self._storage.delete_bytes(meta.storage_key)
        return self._repository.delete(image_id)

    def cleanup_job_images(self, job_id: str) -> int:
        """Delete all stored image bytes and metadata associated with job_id."""
        clean_job = job_id.strip() if isinstance(job_id, str) else ""
        if not clean_job:
            return 0
        self._storage.cleanup_prefix(clean_job)
        return self._repository.delete_for_job(clean_job)

    def validate_job_images(
        self,
        job: RepairJob,
        images: Sequence[ImageUploadMetadata],
    ) -> list[ImageUploadMetadata]:
        """Ensure every provided ImageUploadMetadata belongs to job and matches technician/property."""
        validated: list[ImageUploadMetadata] = []
        for item in images:
            if not isinstance(item, ImageUploadMetadata):
                raise ImageValidationError("Each uploaded image must be an ImageUploadMetadata instance.")
            if item.job_id != job.job_id:
                raise ImageValidationError(
                    f"Image '{item.image_id}' belongs to job '{item.job_id}', expected '{job.job_id}'."
                )
            if item.property_id != job.property_id:
                raise ImageValidationError(
                    f"Image '{item.image_id}' belongs to property '{item.property_id}', "
                    f"expected '{job.property_id}'."
                )
            if (
                item.technician_id is not None
                and job.referenced_technician_id is not None
                and item.technician_id != job.referenced_technician_id
            ):
                raise ImageValidationError(
                    f"Image '{item.image_id}' technician '{item.technician_id}' does not match "
                    f"job technician '{job.referenced_technician_id}'."
                )
            validated.append(item)
        return validated
