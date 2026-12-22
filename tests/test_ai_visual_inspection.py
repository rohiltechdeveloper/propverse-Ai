"""Step 1B integration & reliability tests for AI Visual Inspection Backend foundation.

When TEST_MYSQL_DB_URL is set (pointing strictly to an isolated test schema such as
`propverse_ai_test`), all database tests execute directly against real MySQL 8.0 InnoDB.
"""

from concurrent.futures import ThreadPoolExecutor
from copy import deepcopy
import hashlib
import io
import os
from pathlib import Path
import socket
import threading
import time
from urllib.parse import urlparse

from fastapi.testclient import TestClient
from PIL import Image
import pytest
from pydantic import ValidationError
from sqlalchemy import create_engine, text
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.database import Base, get_db
from app.main import app
from app.models import MaintenanceRequest, Property, PropertyStatus, Role, User
from app.pro_models import JobExtra, ProProfile
from app.schemas_ai import (
    VISUAL_INSPECTION_SCOPE_NOTE,
    VisualInspectionIn,
)
from app.security import create_token, hash_password
from app.services import ai_visual_service, tier_workflow_service
from app.services.ai_triage_service import ComplaintTriageResult
from schemas.complaint_schema import ComplaintAnalysis
from schemas.emergency_schema import EmergencyAssessment
from services.visual_inspection_service import (
    DEFAULT_GROQ_VISION_MODEL,
    VisionImageInput,
    VisualInspectionResult,
)

def _make_jpeg_bytes(
    size: tuple[int, int] = (32, 24),
    color: tuple[int, int, int] = (200, 60, 40),
    *,
    exif_orientation: int | None = None,
) -> bytes:
    img = Image.new("RGB", size, color)
    buf = io.BytesIO()
    save_kwargs: dict = {"format": "JPEG", "quality": 92}
    if exif_orientation is not None:
        exif = img.getexif()
        exif[274] = exif_orientation
        save_kwargs["exif"] = exif.tobytes()
    img.save(buf, **save_kwargs)
    return buf.getvalue()


def _make_png_bytes(
    size: tuple[int, int] = (32, 24),
    color: tuple[int, int, int, int] = (20, 120, 210, 255),
    *,
    mode: str = "RGBA",
) -> bytes:
    img = Image.new(mode, size, color[:3] if mode == "RGB" else color)
    buf = io.BytesIO()
    img.save(buf, format="PNG")
    return buf.getvalue()


def _make_webp_bytes(
    size: tuple[int, int] = (32, 24),
    color: tuple[int, int, int] = (40, 180, 90),
) -> bytes:
    img = Image.new("RGB", size, color)
    buf = io.BytesIO()
    img.save(buf, format="WEBP", quality=90)
    return buf.getvalue()


# Real Pillow-valid test images matching JPEG, PNG, and WebP signatures
JPEG_BYTES = _make_jpeg_bytes((32, 24), (200, 60, 40))
JPEG_BYTES_2 = _make_jpeg_bytes((40, 30), (30, 160, 220))
PNG_BYTES = _make_png_bytes((32, 24), (20, 120, 210, 255))
PNG_BYTES_2 = _make_png_bytes((40, 30), (220, 120, 20, 255))
WEBP_BYTES = _make_webp_bytes((32, 24), (40, 180, 90))
GIF_BYTES = b"GIF89a\x01\x00\x01\x00\x80\x00\x00\x00\x00\x00\xff\xff\xff!\xf9\x04\x01\x00\x00\x00\x00,\x00\x00\x00\x00\x01\x00\x01\x00\x00\x02\x02D\x01\x00;"

_APPROVED_TEST_DB_NAMES = frozenset({"propverse_ai_test", "propverse_ai_step2_test"})


def _assert_safe_test_mysql_url(url: str) -> None:
    parsed = urlparse(url)
    db_name = parsed.path.lstrip("/").lower()
    if not parsed.scheme.startswith("mysql"):
        raise RuntimeError(f"Expected MySQL URL, got '{parsed.scheme}'")
    if db_name not in _APPROVED_TEST_DB_NAMES:
        raise RuntimeError(
            f"REFUSING destructive test setup on non-approved database '{db_name}'!"
        )


@pytest.fixture(autouse=True)
def _reset_guards():
    ai_visual_service.reset_visual_guards()
    yield
    ai_visual_service.reset_visual_guards()


@pytest.fixture()
def visual_session_factory():
    """Provide an isolated SessionLocal backed by MySQL 8.0 when TEST_MYSQL_DB_URL is set."""
    mysql_url = os.getenv("TEST_MYSQL_DB_URL", "").strip()
    if mysql_url:
        _assert_safe_test_mysql_url(mysql_url)
        engine = create_engine(mysql_url, pool_pre_ping=True, pool_size=10, max_overflow=10)
        SessionLocal = sessionmaker(bind=engine, autoflush=False, autocommit=False)
        Base.metadata.drop_all(bind=engine)
        Base.metadata.create_all(bind=engine)
        try:
            yield SessionLocal
        finally:
            Base.metadata.drop_all(bind=engine)
            engine.dispose()
    else:
        engine = create_engine(
            "sqlite:///:memory:",
            connect_args={"check_same_thread": False},
            poolclass=StaticPool,
        )
        SessionLocal = sessionmaker(bind=engine, autoflush=False, autocommit=False)
        Base.metadata.create_all(bind=engine)
        try:
            yield SessionLocal
        finally:
            Base.metadata.drop_all(bind=engine)
            engine.dispose()


def _seed_booking_fixture(SessionLocal, *, status: str = "in_progress", service_type: str = "plumber", with_triage: bool = True):
    with SessionLocal() as db:
        owner = User(
            name="Owner Vis",
            email=f"owner_vis_{status}_{with_triage}@example.com",
            password_hash=hash_password("pass1234"),
            role=Role.owner,
        )
        tenant = User(
            name="Tenant Vis",
            email=f"tenant_vis_{status}_{with_triage}@example.com",
            password_hash=hash_password("pass1234"),
            role=Role.tenant,
        )
        tech = User(
            name="Tech Vis",
            email=f"tech_vis_{status}_{with_triage}@example.com",
            password_hash=hash_password("pass1234"),
            role=Role.service_provider,
            service_type=service_type,
            is_active=True,
        )
        db.add_all([owner, tenant, tech])
        db.flush()
        db.add(ProProfile(user_id=tech.id, data={"complete": True, "available": True, "skills": [service_type]}))
        prop = Property(
            owner_id=owner.id,
            title="Visual Test Prop",
            property_type="apartment",
            area="Marina",
            address="10 Visual Way",
            status=PropertyStatus.rented,
            rent_amount=3000.0,
        )
        db.add(prop)
        db.flush()
        booking = MaintenanceRequest(
            raised_by=tenant.id,
            property_id=prop.id,
            assigned_to=(tech.id if status != "open" else None),
            title="Pipe leak under kitchen sink",
            description="Active dripping under kitchen P-trap.",
            service_type=service_type,
            priority="urgent",
            address="10 Visual Way",
            status=status,
        )
        db.add(booking)
        db.flush()
        if with_triage:
            extra = JobExtra(
                booking_id=booking.id,
                data={
                    "custom_preserved_key": "keep_intact",
                    "ai_triage": {
                        "processing_status": "completed",
                        "tier": "Tier 2 - Urgent",
                        "complaint_analysis": {
                            "issue_type": "plumbing" if service_type == "plumber" else "other",
                            "severity": "urgent",
                            "required_skill": service_type,
                            "safety_risk": False,
                            "confidence": 0.91,
                            "recommended_action": "Tighten/replace sink P-trap.",
                        },
                    },
                },
            )
            db.add(extra)
        db.commit()
        return {
            "owner_id": owner.id,
            "tenant_id": tenant.id,
            "tech_id": tech.id,
            "prop_id": prop.id,
            "booking_id": booking.id,
        }


class _FakeStreamRequest:
    """Minimal ASGI-like request double yielding byte chunks for streaming tests."""

    def __init__(self, chunks: list[bytes], headers: dict[str, str] | None = None):
        self._chunks = chunks
        self.headers = headers or {}
        self.chunks_read = 0

    async def stream(self):
        for ch in self._chunks:
            self.chunks_read += 1
            yield ch


class _StubVisionProvider:
    def __init__(
        self,
        *,
        before_quality: str = "good",
        after_quality: str = "good",
        improvement: str = "significant",
        sufficiency: str = "sufficient",
        confidence: float = 0.87,
        error: Exception | None = None,
        on_inspect=None,
    ):
        self.calls: list[list[VisionImageInput]] = []
        self.last_job_id: str | None = None
        self.last_issue_type: str | None = None
        self._before_quality = before_quality
        self._after_quality = after_quality
        self._improvement = improvement
        self._sufficiency = sufficiency
        self._confidence = confidence
        self._error = error
        self._on_inspect = on_inspect

    def inspect(
        self,
        images,
        *,
        job_id: str,
        issue_type: str,
        complaint_description=None,
        repair_description=None,
    ) -> VisualInspectionResult:
        self.calls.append(list(images))
        self.last_job_id = job_id
        self.last_issue_type = issue_type
        if self._on_inspect is not None:
            self._on_inspect()
        if self._error is not None:
            raise self._error
        return VisualInspectionResult(
            job_id=job_id,
            issue_type=issue_type,  # type: ignore[arg-type]
            visual_observations=["Observed P-trap connection condition."],
            before_image_quality=self._before_quality,  # type: ignore[arg-type]
            after_image_quality=self._after_quality,  # type: ignore[arg-type]
            visible_damage=[] if self._improvement == "significant" else ["Minor moisture trace"],
            apparent_repair_improvement=self._improvement,  # type: ignore[arg-type]
            evidence_sufficiency=self._sufficiency,  # type: ignore[arg-type]
            confidence_score=self._confidence,
            limitations=["Cannot inspect internal pipe pressure from photo."],
            recommended_action="Verify dry operation under normal sink flow.",
            safety_cleared_by_image=False,
            inspected_image_ids=[img.image_id for img in images],
            model_used=DEFAULT_GROQ_VISION_MODEL,
        )


def test_step1c_public_api_routes_mounted_and_openapi_documented():
    """Verify all 5 Step 1C endpoints are mounted and accurately documented in OpenAPI (/docs)."""
    expected_paths = {
        "/api/ai/bookings/{booking_id}/repair-images",
        "/api/ai/bookings/{booking_id}/repair-images/{image_id}",
        "/api/ai/bookings/{booking_id}/visual-inspection",
    }
    spec = app.openapi()
    spec_paths = spec["paths"]
    assert expected_paths.issubset(set(spec_paths.keys()))
    assert set(spec_paths["/api/ai/bookings/{booking_id}/repair-images"].keys()) >= {"post", "get"}
    assert "delete" in spec_paths["/api/ai/bookings/{booking_id}/repair-images/{image_id}"]
    assert set(spec_paths["/api/ai/bookings/{booking_id}/visual-inspection"].keys()) >= {"post", "get"}

    upload_op = spec_paths["/api/ai/bookings/{booking_id}/repair-images"]["post"]
    assert "security" in upload_op
    assert "application/octet-stream" in upload_op["requestBody"]["content"]
    assert {"400", "401", "403", "404", "409", "413", "415"}.issubset(set(upload_op["responses"].keys()))

    inspect_op = spec_paths["/api/ai/bookings/{booking_id}/visual-inspection"]["post"]
    assert "security" in inspect_op
    assert {"400", "401", "403", "404", "409", "429", "502", "503"}.issubset(
        set(inspect_op["responses"].keys())
    )


def test_schema_validation_rules():
    """VisualInspectionIn rejects empty list [] and duplicate IDs while preserving scope_note."""
    with pytest.raises(ValidationError, match="empty list"):
        VisualInspectionIn(image_ids=[])
    with pytest.raises(ValidationError, match="Duplicate"):
        VisualInspectionIn(image_ids=["IMG-1", "IMG-1"])
    valid = VisualInspectionIn(repair_description="  Replaced gasket  ", image_ids=["IMG-1", "IMG-2"])
    assert valid.repair_description == "Replaced gasket"
    assert valid.image_ids == ["IMG-1", "IMG-2"]
    assert "does not certify repair completion" in VISUAL_INSPECTION_SCOPE_NOTE


def test_image_validation_formats_malicious_payloads_and_streaming(tmp_path):
    """JPEG/PNG/WebP succeed; empty, >5MB, spoofed MIME, HTML, EXE, GIF, traversal rejected."""
    assert ai_visual_service.validate_image_bytes(JPEG_BYTES, declared_content_type="image/jpeg") == "jpeg"
    assert ai_visual_service.validate_image_bytes(PNG_BYTES, declared_content_type="image/png") == "png"
    assert ai_visual_service.validate_image_bytes(WEBP_BYTES, declared_content_type="image/webp") == "webp"

    with pytest.raises(ai_visual_service.VisualValidationError):
        ai_visual_service.validate_image_bytes(b"")
    with pytest.raises(ai_visual_service.VisualPayloadTooLargeError):
        ai_visual_service.validate_image_bytes(PNG_BYTES + b"\x00" * (5 * 1024 * 1024))
    with pytest.raises(ai_visual_service.VisualValidationError):
        ai_visual_service.validate_image_bytes(PNG_BYTES, declared_content_type="image/jpeg")
    with pytest.raises(ai_visual_service.VisualValidationError):
        ai_visual_service.validate_image_bytes(b"<html><script>alert(1)</script></html>")
    with pytest.raises(ai_visual_service.VisualValidationError):
        ai_visual_service.validate_image_bytes(b"MZ\x90\x00\x03\x00\x00\x00\x04\x00\x00\x00\xff\xff\x00\x00")
    with pytest.raises(ai_visual_service.VisualValidationError):
        ai_visual_service.validate_image_bytes(GIF_BYTES, declared_content_type="image/gif")
    for bad_name in ("../../etc/passwd", "../a.jpg", "dir/file.png", "dir\\file.jpg", "a\x00.png"):
        with pytest.raises(ai_visual_service.VisualValidationError):
            ai_visual_service._sanitize_original_filename(bad_name)

    # Streaming aborts on oversized chunk without buffering trailing chunks
    import asyncio

    req_over = _FakeStreamRequest(
        [b"\x89PNG" + b"0" * (3 * 1024 * 1024), b"1" * (3 * 1024 * 1024), b"2" * 1024],
        headers={"content-type": "image/png"},
    )
    with pytest.raises(ai_visual_service.VisualPayloadTooLargeError):
        asyncio.run(ai_visual_service.read_validated_image_stream(req_over))
    assert req_over.chunks_read == 2  # aborted before reading chunk 3

    req_ok = _FakeStreamRequest([JPEG_BYTES[:8], JPEG_BYTES[8:]], headers={"content-type": "image/jpeg"})
    raw, fmt, mime = asyncio.run(ai_visual_service.read_validated_image_stream(req_ok))
    assert raw == JPEG_BYTES and fmt == "jpeg" and mime == "image/jpeg"


def test_storage_deduplication_cap_and_commit_failure_cleanup(visual_session_factory, tmp_path, monkeypatch):
    """Stores under private booking path, dedups by (booking, role, sha256), caps at 10, and cleans file on commit failure."""
    seed = _seed_booking_fixture(visual_session_factory)
    bid = seed["booking_id"]

    with visual_session_factory() as db:
        m1 = ai_visual_service.store_booking_repair_image(
            db,
            booking_id=bid,
            role="before",
            data=JPEG_BYTES,
            uploaded_by_user_id=seed["tenant_id"],
            uploaded_by_role="tenant",
            declared_content_type="image/jpeg",
            filename="leak_before.jpg",
            uploads_dir=tmp_path,
        )
        assert m1.deduplicated is False
        assert m1.image_format == "webp"
        assert m1.content_type == "image/webp"
        assert not hasattr(m1, "storage_key")
        # Verify private WebP layout and optimized checksum/size on disk
        ex = db.get(JobExtra, bid)
        sk = ex.data["repair_images"][0]["storage_key"]
        assert sk.startswith(f"bookings/{bid}/before/{m1.image_id}.webp")
        stored_bytes = (tmp_path / sk).read_bytes()
        assert m1.size_bytes == len(stored_bytes)
        assert m1.sha256_checksum == hashlib.sha256(stored_bytes).hexdigest()
        assert m1.sha256_checksum != hashlib.sha256(JPEG_BYTES).hexdigest()

        # Duplicate identical upload -> deduplicated=True, 0 extra files, 0 extra entries
        m1_dup = ai_visual_service.store_booking_repair_image(
            db,
            booking_id=bid,
            role="before",
            data=JPEG_BYTES,
            uploaded_by_user_id=seed["tech_id"],
            uploaded_by_role="service_provider",
            uploads_dir=tmp_path,
        )
        assert m1_dup.deduplicated is True
        assert m1_dup.image_id == m1.image_id
        assert len(list((tmp_path / f"bookings/{bid}/before").iterdir())) == 1

        # Simulate DB commit failure on new PNG upload -> new file unlinked, existing JPEG untouched
        monkeypatch.setattr(db, "commit", lambda: (_ for _ in ()).throw(SQLAlchemyError("simulated commit fail")))
        with pytest.raises(ai_visual_service.VisualServiceError) as exc_info:
            ai_visual_service.store_booking_repair_image(
                db,
                booking_id=bid,
                role="after",
                data=PNG_BYTES,
                uploaded_by_user_id=seed["tech_id"],
                uploaded_by_role="service_provider",
                uploads_dir=tmp_path,
            )
        assert exc_info.value.status_code == 500
        assert (tmp_path / sk).is_file()
        after_dir = tmp_path / f"bookings/{bid}/after"
        assert not after_dir.exists() or len(list(after_dir.iterdir())) == 0

    # Verify max active booking image cap (10)
    with visual_session_factory() as db:
        for idx in range(9):
            payload = _make_jpeg_bytes((24 + idx, 24 + idx), (idx * 25, 100, 210 - idx * 15))
            ai_visual_service.store_booking_repair_image(
                db,
                booking_id=bid,
                role="before",
                data=payload,
                uploaded_by_user_id=seed["tech_id"],
                uploaded_by_role="service_provider",
                uploads_dir=tmp_path,
            )
        with pytest.raises(ai_visual_service.VisualConflictError, match="Maximum active repair image"):
            ai_visual_service.store_booking_repair_image(
                db,
                booking_id=bid,
                role="after",
                data=WEBP_BYTES,
                uploaded_by_user_id=seed["tech_id"],
                uploaded_by_role="service_provider",
                uploads_dir=tmp_path,
            )


def test_deletion_physical_vs_soft_and_status_isolation(visual_session_factory, tmp_path):
    """Unreferenced images physically delete; inspection-referenced images soft-delete keeping history/checksums."""
    seed = _seed_booking_fixture(visual_session_factory)
    bid = seed["booking_id"]

    with visual_session_factory() as db:
        unref = ai_visual_service.store_booking_repair_image(
            db,
            booking_id=bid,
            role="before",
            data=JPEG_BYTES,
            uploaded_by_user_id=seed["tenant_id"],
            uploaded_by_role="tenant",
            uploads_dir=tmp_path,
        )
        ref = ai_visual_service.store_booking_repair_image(
            db,
            booking_id=bid,
            role="after",
            data=PNG_BYTES,
            uploaded_by_user_id=seed["tech_id"],
            uploaded_by_role="service_provider",
            uploads_dir=tmp_path,
        )
        unref_sk = db.get(JobExtra, bid).data["repair_images"][0]["storage_key"]
        ref_sk = db.get(JobExtra, bid).data["repair_images"][1]["storage_key"]

        # Physical deletion for unreferenced image
        del1 = ai_visual_service.delete_booking_repair_image(
            db, booking_id=bid, image_id=unref.image_id, uploads_dir=tmp_path
        )
        assert del1.deletion_mode == "physical"
        assert not (tmp_path / unref_sk).exists()

        # Cross-booking deletion must fail with 404
        with pytest.raises(ai_visual_service.VisualNotFoundError):
            ai_visual_service.delete_booking_repair_image(
                db, booking_id=bid + 999, image_id=ref.image_id, uploads_dir=tmp_path
            )

        # Run visual inspection referencing `ref`
        stub = _StubVisionProvider(improvement="indeterminate", sufficiency="partial")
        ai_visual_service.run_booking_visual_inspection(
            db,
            booking_id=bid,
            triggered_by_user_id=seed["tech_id"],
            triggered_by_role="service_provider",
            uploads_dir=tmp_path,
            vision_service=ai_visual_service.VisualInspectionService(provider=stub),
        )

        # Now deleting `ref` MUST soft-delete and preserve inspection history + checksum
        del2 = ai_visual_service.delete_booking_repair_image(
            db, booking_id=bid, image_id=ref.image_id, uploads_dir=tmp_path
        )
        assert del2.deletion_mode == "soft_deleted"
        assert (tmp_path / ref_sk).is_file()
        # Idempotent repeat delete
        del2_again = ai_visual_service.delete_booking_repair_image(
            db, booking_id=bid, image_id=ref.image_id, uploads_dir=tmp_path
        )
        assert del2_again.deletion_mode == "soft_deleted"

        # Active listing excludes soft-deleted; inspection history preserves checksum & reports soft_deleted
        assert ai_visual_service.list_booking_repair_images(db, bid).count == 0
        hist = ai_visual_service.get_booking_visual_inspection_history(db, bid, uploads_dir=tmp_path)
        assert hist.has_inspection is True
        assert hist.latest_inspection.inspected_image_checksums[ref.image_id] == ref.sha256_checksum
        assert hist.image_availability[ref.image_id] == "soft_deleted"

        # Soft-deleted image excluded from future active inspections -> 409 conflict
        with pytest.raises(ai_visual_service.VisualConflictError):
            ai_visual_service.run_booking_visual_inspection(
                db,
                booking_id=bid,
                triggered_by_user_id=seed["tech_id"],
                triggered_by_role="service_provider",
                uploads_dir=tmp_path,
                vision_service=ai_visual_service.VisualInspectionService(provider=stub),
            )

        # Completed / cancelled bookings reject deletion
        b = db.get(MaintenanceRequest, bid)
        b.status = "completed"
        db.commit()
        with pytest.raises(ai_visual_service.VisualConflictError):
            ai_visual_service.delete_booking_repair_image(
                db, booking_id=bid, image_id=ref.image_id, uploads_dir=tmp_path
            )


def test_ai_bridge_evidence_normalization_limit_and_safety_invariant(visual_session_factory, tmp_path):
    """Covers booking->job_id, untriaged fallback, 3-image cap, before_only/after_only/poor/unusable, context, and safety invariant."""
    # Untriaged painter booking -> issue_type='other'
    seed = _seed_booking_fixture(visual_session_factory, status="open", service_type="painter", with_triage=False)
    bid = seed["booking_id"]

    with visual_session_factory() as db:
        b1 = ai_visual_service.store_booking_repair_image(
            db, booking_id=bid, role="before", data=JPEG_BYTES,
            uploaded_by_user_id=seed["tenant_id"], uploaded_by_role="tenant", uploads_dir=tmp_path
        )
        # 1) Before-only on open booking -> indeterminate + initial_condition + before_only
        stub_overclaim = _StubVisionProvider(
            before_quality="good", after_quality="good", improvement="significant", sufficiency="sufficient", confidence=0.81
        )
        out1 = ai_visual_service.run_booking_visual_inspection(
            db,
            booking_id=bid,
            triggered_by_user_id=seed["tenant_id"],
            triggered_by_role="tenant",
            uploads_dir=tmp_path,
            vision_service=ai_visual_service.VisualInspectionService(provider=stub_overclaim),
        )
        assert stub_overclaim.last_job_id == str(bid)
        assert out1.issue_type == "other"
        assert out1.evidence_completeness == "before_only"
        assert out1.apparent_repair_improvement == "indeterminate"
        assert out1.after_image_quality == "not_provided"
        assert out1.evidence_sufficiency == "partial"
        assert out1.confidence_score == 0.81
        assert out1.safety_cleared_by_image is False
        assert out1.inspection_context == "initial_condition"
        assert any("No after-repair image" in lim for lim in out1.limitations)

        # Assign technician and upload 3 after images (total 4 active -> AI receives strictly 3!)
        b = db.get(MaintenanceRequest, bid)
        b.assigned_to = seed["tech_id"]
        b.status = "in_progress"
        db.commit()

        a1 = ai_visual_service.store_booking_repair_image(
            db, booking_id=bid, role="after", data=PNG_BYTES,
            uploaded_by_user_id=seed["tech_id"], uploaded_by_role="service_provider", uploads_dir=tmp_path
        )
        _a2 = ai_visual_service.store_booking_repair_image(
            db, booking_id=bid, role="after", data=PNG_BYTES_2,
            uploaded_by_user_id=seed["tech_id"], uploaded_by_role="service_provider", uploads_dir=tmp_path
        )
        _a3 = ai_visual_service.store_booking_repair_image(
            db, booking_id=bid, role="after", data=WEBP_BYTES,
            uploaded_by_user_id=seed["tech_id"], uploaded_by_role="service_provider", uploads_dir=tmp_path
        )

        # 2) Unusable images -> insufficient + indeterminate even if LLM tried significant
        stub_unusable = _StubVisionProvider(
            before_quality="unusable", after_quality="unusable", improvement="significant", sufficiency="sufficient", confidence=0.12
        )
        out2 = ai_visual_service.run_booking_visual_inspection(
            db,
            booking_id=bid,
            triggered_by_user_id=seed["tech_id"],
            triggered_by_role="service_provider",
            uploads_dir=tmp_path,
            vision_service=ai_visual_service.VisualInspectionService(provider=stub_unusable),
        )
        assert len(stub_unusable.calls[-1]) == 3
        assert out2.evidence_completeness == "before_and_after"
        assert out2.before_image_quality == "unusable"
        assert out2.after_image_quality == "unusable"
        assert out2.evidence_sufficiency == "insufficient"
        assert out2.apparent_repair_improvement == "indeterminate"
        assert out2.confidence_score == 0.12
        assert out2.inspection_context == "post_repair"

        # 3) Poor images -> unclear; after-only via image_ids -> repair_progress & indeterminate
        stub_poor = _StubVisionProvider(
            before_quality="poor", after_quality="poor", improvement="moderate", sufficiency="sufficient", confidence=0.35
        )
        out3 = ai_visual_service.run_booking_visual_inspection(
            db,
            booking_id=bid,
            triggered_by_user_id=seed["tech_id"],
            triggered_by_role="service_provider",
            inspection_in=VisualInspectionIn(image_ids=[a1.image_id]),
            uploads_dir=tmp_path,
            vision_service=ai_visual_service.VisualInspectionService(provider=stub_poor),
        )
        assert out3.evidence_completeness == "after_only"
        assert out3.before_image_quality == "not_provided"
        assert out3.after_image_quality == "poor"
        assert out3.evidence_sufficiency == "unclear"
        assert out3.apparent_repair_improvement == "indeterminate"
        assert out3.inspection_context == "repair_progress"
        assert any("No before-repair image" in lim for lim in out3.limitations)


def test_reliability_config_timeout_json_fallback_and_overload(visual_session_factory, tmp_path, monkeypatch):
    """Covers missing key, text-only model rejection, blackhole TCP native timeout, json_mode fallback, and 503 overload."""
    seed = _seed_booking_fixture(visual_session_factory)
    bid = seed["booking_id"]
    with visual_session_factory() as db:
        ai_visual_service.store_booking_repair_image(
            db, booking_id=bid, role="before", data=JPEG_BYTES,
            uploaded_by_user_id=seed["tenant_id"], uploaded_by_role="tenant", uploads_dir=tmp_path
        )

    # 1) Missing GROQ_API_KEY -> sanitized 502 without leaking secret
    monkeypatch.setattr(ai_visual_service, "load_dotenv", lambda **_: False)
    monkeypatch.delenv("GROQ_API_KEY", raising=False)
    with visual_session_factory() as db:
        with pytest.raises(ai_visual_service.VisualUpstreamError) as exc_key:
            ai_visual_service.run_booking_visual_inspection(
                db, booking_id=bid, triggered_by_user_id=seed["tech_id"],
                triggered_by_role="service_provider", uploads_dir=tmp_path
            )
        assert exc_key.value.status_code == 502
        assert "configuration" in exc_key.value.detail.lower() or "key" in exc_key.value.detail.lower()

    # 2) Text-only GROQ_VISION_MODEL rejected cleanly (502)
    monkeypatch.setenv("GROQ_API_KEY", "dummy-vision-key")
    monkeypatch.setenv("GROQ_VISION_MODEL", "openai/gpt-oss-20b")
    with visual_session_factory() as db:
        with pytest.raises(ai_visual_service.VisualUpstreamError) as exc_txt:
            ai_visual_service.run_booking_visual_inspection(
                db, booking_id=bid, triggered_by_user_id=seed["tech_id"],
                triggered_by_role="service_provider", uploads_dir=tmp_path
            )
        assert exc_txt.value.status_code == 502
        assert "text-only" in exc_txt.value.detail

    # 3) Native ChatOpenAI HTTP socket timeout (max_retries=0, single connection, client closed)
    from langchain_openai import ChatOpenAI

    srv = socket.socket()
    srv.bind(("127.0.0.1", 0))
    srv.listen(4)
    port = srv.getsockname()[1]
    accept_count = 0
    stop_event = threading.Event()
    conns: list[socket.socket] = []

    def _blackhole():
        nonlocal accept_count
        srv.settimeout(0.1)
        while not stop_event.is_set():
            try:
                c, _ = srv.accept()
                accept_count += 1
                conns.append(c)
            except socket.timeout:
                continue
            except OSError:
                break

    t = threading.Thread(target=_blackhole, daemon=True)
    t.start()

    monkeypatch.setenv("GROQ_VISION_MODEL", DEFAULT_GROQ_VISION_MODEL)
    monkeypatch.setenv("VISION_GROQ_TIMEOUT_SECONDS", "0.2")
    real_chat_openai = ChatOpenAI
    observed_kwargs: list[dict] = []
    closed_clients: list[bool] = []
    orig_close = ai_visual_service._close_owned_client

    def _local_chat_openai(**kwargs):
        kwargs = {**kwargs, "base_url": f"http://127.0.0.1:{port}/v1"}
        observed_kwargs.append(dict(kwargs))
        return real_chat_openai(**kwargs)

    monkeypatch.setattr(ai_visual_service, "ChatOpenAI", _local_chat_openai)
    monkeypatch.setattr(
        ai_visual_service,
        "_close_owned_client",
        lambda c: (closed_clients.append(True), orig_close(c)),
    )

    try:
        t0 = time.monotonic()
        with visual_session_factory() as db:
            with pytest.raises(ai_visual_service.VisualUpstreamError) as exc_to:
                ai_visual_service.run_booking_visual_inspection(
                    db, booking_id=bid, triggered_by_user_id=seed["tech_id"],
                    triggered_by_role="service_provider", uploads_dir=tmp_path
                )
        elapsed = time.monotonic() - t0
    finally:
        stop_event.set()
        for c in conns:
            c.close()
        srv.close()
        t.join(timeout=2)

    assert exc_to.value.status_code == 502
    assert "timeout" in exc_to.value.detail.lower()
    assert elapsed < 2.0
    assert accept_count == 1
    assert observed_kwargs[0]["request_timeout"] == 0.2
    assert observed_kwargs[0]["max_retries"] == 0
    assert len(closed_clients) == 1
    assert ai_visual_service._IN_FLIGHT_VISION_CALLS == 0

    # 4) json_validate_failed fallback via _JsonModeFallbackStructuredProxy
    class _Err400(Exception):
        status_code = 400
        body = {"error": {"code": "json_validate_failed"}}

    methods_called: list[str] = []

    class _MockChatClient(ChatOpenAI):
        def with_structured_output(self, _schema, method="function_calling", **_kw):
            methods_called.append(method)

            class _Runner:
                def invoke(_self, _msgs):
                    if method != "json_mode":
                        raise _Err400("json_validate_failed")
                    return VisualInspectionResult(
                        job_id=str(bid),
                        issue_type="plumbing",
                        visual_observations=["Fallback observation"],
                        before_image_quality="good",
                        after_image_quality="not_provided",
                        apparent_repair_improvement="indeterminate",
                        evidence_sufficiency="partial",
                        confidence_score=0.77,
                        limitations=[],
                        recommended_action="Proceed carefully.",
                        safety_cleared_by_image=False,
                    )

            return _Runner()

    fake_chat = _MockChatClient(
        model=DEFAULT_GROQ_VISION_MODEL,
        api_key="dummy",
        base_url="https://api.groq.com/openai/v1",
    )
    with visual_session_factory() as db:
        out_fb = ai_visual_service.run_booking_visual_inspection(
            db,
            booking_id=bid,
            triggered_by_user_id=seed["tech_id"],
            triggered_by_role="service_provider",
            uploads_dir=tmp_path,
            llm=fake_chat,
        )
    assert out_fb.visual_observations == ["Fallback observation"]
    assert methods_called == ["function_calling", "json_mode"]

    # 5) Concurrency cap overload -> 503
    monkeypatch.setenv("VISION_MAX_CONCURRENT_CALLS", "1")
    entered = threading.Event()
    release = threading.Event()

    def _pause():
        entered.set()
        release.wait(timeout=5)

    stub_slow = _StubVisionProvider(on_inspect=_pause)
    with ThreadPoolExecutor(max_workers=1) as pool:
        fut = pool.submit(
            lambda: (
                lambda db: ai_visual_service.run_booking_visual_inspection(
                    db,
                    booking_id=bid,
                    triggered_by_user_id=seed["tech_id"],
                    triggered_by_role="service_provider",
                    uploads_dir=tmp_path,
                    vision_service=ai_visual_service.VisualInspectionService(provider=stub_slow),
                )
            )(visual_session_factory())
        )
        assert entered.wait(timeout=3)
        with visual_session_factory() as db2:
            with pytest.raises(ai_visual_service.VisualOverloadError) as exc_ov:
                ai_visual_service.run_booking_visual_inspection(
                    db2,
                    booking_id=bid,
                    triggered_by_user_id=seed["tech_id"],
                    triggered_by_role="service_provider",
                    uploads_dir=tmp_path,
                    vision_service=ai_visual_service.VisualInspectionService(provider=_StubVisionProvider()),
                )
            assert exc_ov.value.status_code == 503
        release.set()
        assert fut.result(timeout=5).booking_id == bid


def test_history_truncation_missing_file_checksum_and_tier_workflow_non_mutation(
    visual_session_factory, tmp_path
):
    """Covers 20-record history truncation, missing/corrupt file guards, and zero mutation of Tier 1/2/3 workflow fields."""
    seed = _seed_booking_fixture(visual_session_factory, status="open", with_triage=False)
    bid = seed["booking_id"]

    # Initialize a real Tier 2 workflow on this booking and snapshot before visual operations
    with visual_session_factory() as db:
        b = db.get(MaintenanceRequest, bid)
        ex = JobExtra(booking_id=bid, data={"custom_tag": "preserve"})
        db.add(ex)
        db.flush()
        prop = db.get(Property, seed["prop_id"])
        tier2 = ComplaintTriageResult(
            processing_status="completed",
            tier=tier_workflow_service.TIER_2,
            emergency_escalation_required=False,
            owner_manager_notification_required=True,
            technician_response_required="urgent",
            immediate_safety_guidance="Shut off under-sink valve.",
            recommended_next_step="Urgent plumbing repair.",
            safety_floor_applied=False,
            complaint_analysis=ComplaintAnalysis(
                issue_type="plumbing", severity="urgent", required_skill="plumber",
                safety_risk=False, confidence=0.92, recommended_action="Fix sink leak."
            ),
            emergency_assessment=EmergencyAssessment(
                is_emergency=False, emergency_type=None, severity="urgent",
                immediate_safety_guidance="Shut off under-sink valve.", escalation_required=False, confidence=0.91
            ),
        )
        tier_workflow_service.initialize_tier_workflow_for_booking(db, b, ex, property_obj=prop, triage=tier2)
        db.commit()
        wf_snapshot = deepcopy(db.get(JobExtra, bid).data["workflow"])
        notif_snapshot = deepcopy(db.get(JobExtra, bid).data["notifications"])
        rec_snapshot = deepcopy(db.get(JobExtra, bid).data["technician_recommendations"])

        img = ai_visual_service.store_booking_repair_image(
            db, booking_id=bid, role="before", data=JPEG_BYTES,
            uploaded_by_user_id=seed["tenant_id"], uploaded_by_role="tenant", uploads_dir=tmp_path
        )
        stub = _StubVisionProvider()
        svc = ai_visual_service.VisualInspectionService(provider=stub)
        for _ in range(22):
            ai_visual_service.run_booking_visual_inspection(
                db,
                booking_id=bid,
                triggered_by_user_id=seed["tenant_id"],
                triggered_by_role="tenant",
                uploads_dir=tmp_path,
                vision_service=svc,
            )

        hist = ai_visual_service.get_booking_visual_inspection_history(db, bid, uploads_dir=tmp_path)
        assert hist.total_inspections_count == 22
        assert hist.history_truncated is True
        assert len(hist.history) == ai_visual_service.MAX_VISUAL_INSPECTION_HISTORY == 20
        assert hist.image_availability[img.image_id] == "active"

        # Verify Tier 2 workflow, notifications, recommendations, and booking fields were NEVER modified
        ex_after = db.get(JobExtra, bid)
        b_after = db.get(MaintenanceRequest, bid)
        assert ex_after.data["custom_tag"] == "preserve"
        assert ex_after.data["workflow"] == wf_snapshot
        assert ex_after.data["notifications"] == notif_snapshot
        assert ex_after.data["technician_recommendations"] == rec_snapshot
        assert b_after.status == "open"
        assert b_after.priority == "urgent"
        assert b_after.assigned_to is None

        # Corrupt disk file -> checksum mismatch blocks AI call (409)
        sk = ex_after.data["repair_images"][0]["storage_key"]
        (tmp_path / sk).write_bytes(PNG_BYTES)
        calls_before = len(stub.calls)
        with pytest.raises(ai_visual_service.VisualConflictError, match="Checksum mismatch"):
            ai_visual_service.run_booking_visual_inspection(
                db, booking_id=bid, triggered_by_user_id=seed["tenant_id"],
                triggered_by_role="tenant", uploads_dir=tmp_path, vision_service=svc
            )
        assert len(stub.calls) == calls_before

        # Missing disk file -> 409 & history reports missing_file
        (tmp_path / sk).unlink()
        with pytest.raises(ai_visual_service.VisualConflictError, match="missing from storage"):
            ai_visual_service.run_booking_visual_inspection(
                db, booking_id=bid, triggered_by_user_id=seed["tenant_id"],
                triggered_by_role="tenant", uploads_dir=tmp_path, vision_service=svc
            )
        hist_missing = ai_visual_service.get_booking_visual_inspection_history(db, bid, uploads_dir=tmp_path)
        assert hist_missing.image_availability[img.image_id] == "missing_file"


def test_compression_jpeg_png_webp_metadata_and_ai_webp_delivery(visual_session_factory, tmp_path):
    """JPEG, RGBA PNG, and WebP all optimize to single WebP files, update metadata, and pass valid WebP to AI."""
    seed = _seed_booking_fixture(visual_session_factory)
    bid = seed["booking_id"]

    # Semi-transparent RGBA PNG to ensure alpha is preserved inside optimized WebP
    rgba_img = Image.new("RGBA", (64, 48), (0, 0, 0, 0))
    for x in range(32):
        for y in range(48):
            rgba_img.putpixel((x, y), (20, 140, 220, 180))
    png_buf = io.BytesIO()
    rgba_img.save(png_buf, format="PNG")
    rgba_png_bytes = png_buf.getvalue()

    with visual_session_factory() as db:
        m_jpg = ai_visual_service.store_booking_repair_image(
            db,
            booking_id=bid,
            role="before",
            data=JPEG_BYTES,
            uploaded_by_user_id=seed["tenant_id"],
            uploaded_by_role="tenant",
            declared_content_type="image/jpeg",
            filename="leak_before.jpg",
            uploads_dir=tmp_path,
        )
        m_png = ai_visual_service.store_booking_repair_image(
            db,
            booking_id=bid,
            role="after",
            data=rgba_png_bytes,
            uploaded_by_user_id=seed["tech_id"],
            uploaded_by_role="service_provider",
            declared_content_type="image/png",
            filename="repair_after.png",
            uploads_dir=tmp_path,
        )
        m_webp = ai_visual_service.store_booking_repair_image(
            db,
            booking_id=bid,
            role="after",
            data=WEBP_BYTES,
            uploaded_by_user_id=seed["tech_id"],
            uploaded_by_role="service_provider",
            declared_content_type="image/webp",
            filename="seal_after.webp",
            uploads_dir=tmp_path,
        )

        # Only optimized .webp files stored (no original copies kept)
        before_files = list((tmp_path / f"bookings/{bid}/before").iterdir())
        after_files = list((tmp_path / f"bookings/{bid}/after").iterdir())
        assert len(before_files) == 1 and before_files[0].suffix == ".webp"
        assert len(after_files) == 2 and all(p.suffix == ".webp" for p in after_files)

        ex = db.get(JobExtra, bid)
        entries_by_id = {item["image_id"]: item for item in ex.data["repair_images"]}
        for meta in (m_jpg, m_png, m_webp):
            assert meta.image_format == "webp"
            assert meta.content_type == "image/webp"
            sk = entries_by_id[meta.image_id]["storage_key"]
            assert sk.endswith(".webp")
            disk_bytes = (tmp_path / sk).read_bytes()
            assert meta.size_bytes == len(disk_bytes)
            assert meta.sha256_checksum == hashlib.sha256(disk_bytes).hexdigest()
            with Image.open(io.BytesIO(disk_bytes)) as opened:
                assert opened.format == "WEBP"

        # Alpha transparency from RGBA PNG preserved in stored WebP
        png_disk = (tmp_path / entries_by_id[m_png.image_id]["storage_key"]).read_bytes()
        with Image.open(io.BytesIO(png_disk)) as png_webp:
            assert png_webp.mode == "RGBA"
            assert png_webp.getpixel((5, 5))[3] < 255
            assert png_webp.getpixel((50, 5))[3] == 0

        # AI Visual Inspection receives valid WebP bytes & webp metadata
        stub = _StubVisionProvider()
        ai_visual_service.run_booking_visual_inspection(
            db,
            booking_id=bid,
            triggered_by_user_id=seed["tech_id"],
            triggered_by_role="service_provider",
            uploads_dir=tmp_path,
            vision_service=ai_visual_service.VisualInspectionService(provider=stub),
        )
        received = stub.calls[-1]
        assert len(received) == 3
        for img_in in received:
            assert img_in.image_format == "webp"
            assert img_in.content_type == "image/webp"
            with Image.open(io.BytesIO(img_in.data_bytes)) as ai_img:
                ai_img.load()
                assert ai_img.format == "WEBP"


def test_compression_exif_orientation_aspect_ratio_resize_and_no_enlargement():
    """Applies EXIF orientation, preserves aspect ratio, bounds max dimension to 1920, and avoids enlarging small images."""
    # 1) EXIF Orientation 6 (Rotate 90 CW) on asymmetric 80x40 image -> upright 40x80 portrait
    exif_src = _make_jpeg_bytes((80, 40), (210, 40, 40), exif_orientation=6)
    opt_exif = ai_visual_service.compress_and_optimize_image_to_webp(exif_src, expected_format="jpeg")
    assert opt_exif.final_size == (40, 80)
    with Image.open(io.BytesIO(opt_exif.data)) as upright:
        assert upright.size == (40, 80)
        assert upright.getexif().get(274, 1) == 1

    # 2) Oversized landscape 3840x2160 -> 1920x1080 (exact 16:9 aspect ratio)
    wide_src = _make_jpeg_bytes((3840, 2160), (45, 130, 190))
    opt_wide = ai_visual_service.compress_and_optimize_image_to_webp(wide_src, expected_format="jpeg")
    assert opt_wide.original_size == (3840, 2160)
    assert opt_wide.final_size == (1920, 1080)
    assert max(opt_wide.final_size) == 1920

    # 3) Oversized portrait 2400x3200 -> 1440x1920 (exact 3:4 aspect ratio)
    tall_src = _make_png_bytes((2400, 3200), (120, 180, 60, 255), mode="RGB")
    opt_tall = ai_visual_service.compress_and_optimize_image_to_webp(tall_src, expected_format="png")
    assert opt_tall.original_size == (2400, 3200)
    assert opt_tall.final_size == (1440, 1920)
    assert max(opt_tall.final_size) == 1920

    # 4) Small image 640x480 -> never enlarged
    small_src = _make_jpeg_bytes((640, 480), (90, 90, 140))
    opt_small = ai_visual_service.compress_and_optimize_image_to_webp(small_src, expected_format="jpeg")
    assert opt_small.final_size == (640, 480)
    assert opt_small.quality_used == 85


def test_compression_quality_stepdown_and_two_mb_rejection():
    """Reduces quality progressively from 85 down to >=70 for >2MB outputs and rejects if still >2MB at q=70."""
    # High-entropy 1800x1800 JPEG (<5MB input) exceeds 2MB at q=85 but fits <=2MB after quality stepdown
    noisy_fit_px = hashlib.shake_256(b"propverse-stepdown-1800").digest(1800 * 1800 * 3)
    fit_img = Image.frombytes("RGB", (1800, 1800), noisy_fit_px)
    fit_buf = io.BytesIO()
    fit_img.save(fit_buf, format="JPEG", quality=95)
    fit_jpeg = fit_buf.getvalue()
    assert len(fit_jpeg) <= ai_visual_service.MAX_IMAGE_BYTES

    opt_fit = ai_visual_service.compress_and_optimize_image_to_webp(fit_jpeg, expected_format="jpeg")
    assert 70 <= opt_fit.quality_used < 85
    assert opt_fit.size_bytes <= ai_visual_service.MAX_OPTIMIZED_IMAGE_BYTES
    assert opt_fit.sha256_checksum == hashlib.sha256(opt_fit.data).hexdigest()

    # High-entropy 1400x1400 RGBA WebP (<5MB input) still >2MB even at quality=70 -> rejected (never drops below 70)
    noisy_over_px = hashlib.shake_256(b"propverse-reject-1400-rgba").digest(1400 * 1400 * 4)
    over_img = Image.frombytes("RGBA", (1400, 1400), noisy_over_px)
    over_buf = io.BytesIO()
    over_img.save(over_buf, format="WEBP", quality=90, method=4)
    over_webp = over_buf.getvalue()
    assert len(over_webp) <= ai_visual_service.MAX_IMAGE_BYTES

    with pytest.raises(ai_visual_service.VisualPayloadTooLargeError, match="quality 70"):
        ai_visual_service.compress_and_optimize_image_to_webp(over_webp, expected_format="webp")


def test_compression_rejects_corrupted_images_and_deduplicates_after_webp(visual_session_factory, tmp_path):
    """Corrupted images fail cleanly with zero disk/DB side effects; duplicate detection hashes compressed WebP bytes."""
    seed = _seed_booking_fixture(visual_session_factory)
    bid = seed["booking_id"]

    corrupted_samples = [
        ("image/jpeg", b"\xff\xd8\xff\xe0\x00\x10JFIF\x00\x01\x01\x00\x00\x01\x00\x01\x00\x00\xff\xd9"),
        ("image/jpeg", JPEG_BYTES[:25]),
        (
            "image/png",
            b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR\x00\x00\x00\x01\x00\x00\x00\x01\x08\x02\x00\x00\x00\x90wS\xde\x00\x00\x00\x00IEND\xaeB`\x82",
        ),
        ("image/webp", b"RIFF\x24\x00\x00\x00WEBP" + b"VP8 \x18\x00\x00\x00" + (b"\x00" * 16)),
    ]

    with visual_session_factory() as db:
        for mime, bad_bytes in corrupted_samples:
            with pytest.raises(ai_visual_service.VisualValidationError):
                ai_visual_service.store_booking_repair_image(
                    db,
                    booking_id=bid,
                    role="before",
                    data=bad_bytes,
                    uploaded_by_user_id=seed["tenant_id"],
                    uploaded_by_role="tenant",
                    declared_content_type=mime,
                    uploads_dir=tmp_path,
                )

        assert ai_visual_service.list_booking_repair_images(db, bid).count == 0
        before_dir = tmp_path / f"bookings/{bid}/before"
        assert not before_dir.exists() or len(list(before_dir.iterdir())) == 0

        # Duplicate detection uses final WebP bytes
        first = ai_visual_service.store_booking_repair_image(
            db,
            booking_id=bid,
            role="before",
            data=JPEG_BYTES,
            uploaded_by_user_id=seed["tenant_id"],
            uploaded_by_role="tenant",
            uploads_dir=tmp_path,
        )
        second = ai_visual_service.store_booking_repair_image(
            db,
            booking_id=bid,
            role="before",
            data=JPEG_BYTES,
            uploaded_by_user_id=seed["tech_id"],
            uploaded_by_role="service_provider",
            uploads_dir=tmp_path,
        )
        assert second.deduplicated is True
        assert second.image_id == first.image_id
        assert second.sha256_checksum == first.sha256_checksum
        assert len(list(before_dir.iterdir())) == 1


def _override_client_for_session_factory(SessionLocal):
    def _override_get_db():
        db = SessionLocal()
        try:
            yield db
        finally:
            db.close()

    app.dependency_overrides[get_db] = _override_get_db
    return TestClient(app)


def test_step1c_four_role_authorization_matrix_and_offered_isolation(
    visual_session_factory, tmp_path, monkeypatch
):
    """Covers strict 4-role RBAC across all 5 endpoints: tenant, service_provider, owner, manager, unlinked & offered-only."""
    monkeypatch.setenv("PROPVERSE_UPLOADS_DIR", str(tmp_path))

    with visual_session_factory() as db:
        owner1 = User(name="O1", email="o1_1c@example.com", password_hash=hash_password("p123456"), role=Role.owner)
        owner2 = User(name="O2", email="o2_1c@example.com", password_hash=hash_password("p123456"), role=Role.owner)
        mgr1 = User(name="M1", email="m1_1c@example.com", password_hash=hash_password("p123456"), role=Role.manager)
        mgr2 = User(name="M2", email="m2_1c@example.com", password_hash=hash_password("p123456"), role=Role.manager)
        ten1 = User(name="T1", email="t1_1c@example.com", password_hash=hash_password("p123456"), role=Role.tenant)
        ten2 = User(name="T2", email="t2_1c@example.com", password_hash=hash_password("p123456"), role=Role.tenant)
        tech1 = User(name="Tech1", email="tech1_1c@example.com", password_hash=hash_password("p123456"), role=Role.service_provider, service_type="plumber")
        tech2 = User(name="Tech2", email="tech2_1c@example.com", password_hash=hash_password("p123456"), role=Role.service_provider, service_type="plumber")
        admin = User(name="Adm", email="adm_1c@example.com", password_hash=hash_password("p123456"), role=Role.admin)
        db.add_all([owner1, owner2, mgr1, mgr2, ten1, ten2, tech1, tech2, admin])
        db.flush()

        prop1 = Property(owner_id=owner1.id, manager_id=mgr1.id, title="P1", property_type="apartment", area="A", status=PropertyStatus.rented, rent_amount=1000.0)
        db.add(prop1)
        db.flush()

        b_main = MaintenanceRequest(
            raised_by=ten1.id, property_id=prop1.id, assigned_to=tech1.id,
            title="Sink leak", description="Sink leak", service_type="plumber", status="in_progress", priority="urgent",
        )
        b_unlinked = MaintenanceRequest(
            raised_by=ten1.id, property_id=None, assigned_to=tech1.id,
            title="Unlinked leak", description="Unlinked", service_type="plumber", status="assigned", priority="urgent",
        )
        b_offered = MaintenanceRequest(
            raised_by=ten1.id, property_id=prop1.id, assigned_to=None,
            title="Offered leak", description="Offered", service_type="plumber", status="open", priority="urgent",
        )
        db.add_all([b_main, b_unlinked, b_offered])
        db.flush()
        db.add(JobExtra(booking_id=b_offered.id, data={"workflow": {"active_offer_technician_id": tech2.id, "offers": [{"technician_id": tech2.id, "status": "offered"}]}}))
        db.commit()

        ids = {
            "b_main": b_main.id,
            "b_unlinked": b_unlinked.id,
            "b_offered": b_offered.id,
            "owner1": owner1,
            "owner2": owner2,
            "mgr1": mgr1,
            "mgr2": mgr2,
            "ten1": ten1,
            "ten2": ten2,
            "tech1": tech1,
            "tech2": tech2,
            "admin": admin,
        }
        tokens = {k: create_token(v.id, v.role.value) for k, v in ids.items() if isinstance(v, User)}

    monkeypatch.setattr(
        ai_visual_service,
        "_invoke_vision_service_bounded",
        lambda selected, **kw: VisualInspectionResult(
            job_id=str(kw["booking_id"]),
            issue_type=kw["issue_type"],
            visual_observations=["Observed condition."],
            before_image_quality="good",
            after_image_quality="not_provided",
            visible_damage=[],
            apparent_repair_improvement="significant",
            evidence_sufficiency="sufficient",
            confidence_score=0.88,
            limitations=[],
            recommended_action="Proceed.",
            safety_cleared_by_image=False,
            inspected_image_ids=[i.image_id for i in selected],
            model_used=DEFAULT_GROQ_VISION_MODEL,
        ),
    )

    def _hdr(who: str, mime: str | None = None) -> dict[str, str]:
        h = {"Authorization": f"Bearer {tokens[who]}"}
        if mime:
            h["Content-Type"] = mime
        return h

    client = _override_client_for_session_factory(visual_session_factory)
    try:
        bm = ids["b_main"]
        # 401 when unauthenticated
        assert client.get(f"/api/ai/bookings/{bm}/repair-images").status_code in (401, 403)
        assert client.post(f"/api/ai/bookings/{bm}/repair-images?role=before", content=JPEG_BYTES).status_code in (401, 403)

        # Assigned technician uploads before + after
        r_up = client.post(
            f"/api/ai/bookings/{bm}/repair-images?role=before&filename=leak.jpg",
            content=JPEG_BYTES,
            headers=_hdr("tech1", "image/jpeg"),
        )
        assert r_up.status_code == 200
        img_id = r_up.json()["image_id"]

        # Unrelated / non-tech roles denied upload & delete (403)
        for denied_uploader in ("ten1", "ten2", "owner1", "owner2", "mgr1", "mgr2", "tech2", "admin"):
            assert (
                client.post(
                    f"/api/ai/bookings/{bm}/repair-images?role=before",
                    content=JPEG_BYTES,
                    headers=_hdr(denied_uploader, "image/jpeg"),
                ).status_code
                == 403
            )
            assert (
                client.delete(
                    f"/api/ai/bookings/{bm}/repair-images/{img_id}",
                    headers=_hdr(denied_uploader),
                ).status_code
                == 403
            )

        # Authorized viewers & inspection triggers: ten1, tech1, owner1, mgr1
        for allowed in ("ten1", "tech1", "owner1", "mgr1"):
            assert client.get(f"/api/ai/bookings/{bm}/repair-images", headers=_hdr(allowed)).status_code == 200
            assert client.get(f"/api/ai/bookings/{bm}/visual-inspection", headers=_hdr(allowed)).status_code == 200
            assert client.post(f"/api/ai/bookings/{bm}/visual-inspection", json={}, headers=_hdr(allowed)).status_code == 200

        # Unauthorized viewers & inspection triggers: ten2, tech2, owner2, mgr2, admin
        for denied in ("ten2", "tech2", "owner2", "mgr2", "admin"):
            assert client.get(f"/api/ai/bookings/{bm}/repair-images", headers=_hdr(denied)).status_code == 403
            assert client.get(f"/api/ai/bookings/{bm}/visual-inspection", headers=_hdr(denied)).status_code == 403
            assert client.post(f"/api/ai/bookings/{bm}/visual-inspection", json={}, headers=_hdr(denied)).status_code == 403

        # Offered-only tech2 denied on b_offered; unassigned booking upload denied
        bo = ids["b_offered"]
        assert client.get(f"/api/ai/bookings/{bo}/repair-images", headers=_hdr("tech2")).status_code == 403
        assert client.post(f"/api/ai/bookings/{bo}/repair-images?role=before", content=JPEG_BYTES, headers=_hdr("tech2", "image/jpeg")).status_code == 403
        assert client.post(f"/api/ai/bookings/{bo}/visual-inspection", json={}, headers=_hdr("tech2")).status_code == 403

        # Null property_id denies owner1 & mgr1 while allowing ten1 & assigned tech1
        bu = ids["b_unlinked"]
        assert client.get(f"/api/ai/bookings/{bu}/repair-images", headers=_hdr("owner1")).status_code == 403
        assert client.get(f"/api/ai/bookings/{bu}/repair-images", headers=_hdr("mgr1")).status_code == 403
        assert client.post(f"/api/ai/bookings/{bu}/visual-inspection", json={}, headers=_hdr("owner1")).status_code == 403
        assert client.get(f"/api/ai/bookings/{bu}/repair-images", headers=_hdr("ten1")).status_code == 200
        assert client.get(f"/api/ai/bookings/{bu}/repair-images", headers=_hdr("tech1")).status_code == 200

        # If booking is reassigned to tech2, tech2 STILL cannot delete tech1's uploaded evidence (403)
        with visual_session_factory() as db:
            b_obj = db.get(MaintenanceRequest, bm)
            b_obj.assigned_to = ids["tech2"].id
            db.commit()
        assert client.delete(f"/api/ai/bookings/{bm}/repair-images/{img_id}", headers=_hdr("tech2")).status_code == 403

        # Non-existent booking -> 404
        assert client.get("/api/ai/bookings/999999/repair-images", headers=_hdr("ten1")).status_code == 404
    finally:
        app.dependency_overrides.clear()


def test_step1c_http_upload_compression_errors_and_status_lifecycle(
    visual_session_factory, tmp_path, monkeypatch
):
    """Covers HTTP upload WebP conversion, HTTP 400/409/413/415/422 error codes, deletion, and status rules."""
    monkeypatch.setenv("PROPVERSE_UPLOADS_DIR", str(tmp_path))
    seed = _seed_booking_fixture(visual_session_factory, status="assigned")
    bid = seed["booking_id"]
    tech_hdr = {"Authorization": f"Bearer {create_token(seed['tech_id'], Role.service_provider.value)}"}
    ten_hdr = {"Authorization": f"Bearer {create_token(seed['tenant_id'], Role.tenant.value)}"}

    # Stub vision call for inspection inside router without touching Groq
    monkeypatch.setattr(
        ai_visual_service,
        "_invoke_vision_service_bounded",
        lambda selected, **kw: VisualInspectionResult(
            job_id=str(kw["booking_id"]),
            issue_type=kw["issue_type"],
            visual_observations=["Observed WebP pipe evidence."],
            before_image_quality="good",
            after_image_quality="not_provided",
            visible_damage=["Active drip"],
            apparent_repair_improvement="significant",
            evidence_sufficiency="sufficient",
            confidence_score=0.9,
            limitations=[],
            recommended_action="Repair pipe.",
            safety_cleared_by_image=False,
            inspected_image_ids=[i.image_id for i in selected],
            model_used=DEFAULT_GROQ_VISION_MODEL,
        ),
    )

    client = _override_client_for_session_factory(visual_session_factory)
    try:
        # JPEG -> WebP
        res_jpg = client.post(
            f"/api/ai/bookings/{bid}/repair-images?role=before&filename=b.jpg",
            content=JPEG_BYTES,
            headers={**tech_hdr, "Content-Type": "image/jpeg"},
        )
        assert res_jpg.status_code == 200
        j_data = res_jpg.json()
        assert j_data["image_format"] == "webp" and j_data["content_type"] == "image/webp"
        assert "storage_key" not in j_data

        # Duplicate upload via HTTP -> deduplicated=True
        res_dup = client.post(
            f"/api/ai/bookings/{bid}/repair-images?role=before",
            content=JPEG_BYTES,
            headers={**tech_hdr, "Content-Type": "image/jpeg"},
        )
        assert res_dup.status_code == 200 and res_dup.json()["deduplicated"] is True

        # PNG & WebP after upload on assigned booking
        res_png = client.post(
            f"/api/ai/bookings/{bid}/repair-images?role=after&filename=a.png",
            content=PNG_BYTES,
            headers={**tech_hdr, "Content-Type": "image/png"},
        )
        assert res_png.status_code == 200 and res_png.json()["image_format"] == "webp"
        res_webp = client.post(
            f"/api/ai/bookings/{bid}/repair-images?role=after",
            content=WEBP_BYTES,
            headers={**tech_hdr, "Content-Type": "image/webp"},
        )
        assert res_webp.status_code == 200 and res_webp.json()["image_format"] == "webp"

        # Validation / Error mappings: 422, 400, 413, 415
        assert client.post(f"/api/ai/bookings/{bid}/repair-images?role=invalid", content=JPEG_BYTES, headers=tech_hdr).status_code == 422
        assert client.post(f"/api/ai/bookings/{bid}/repair-images?role=before", content=b"", headers=tech_hdr).status_code == 400
        assert client.post(f"/api/ai/bookings/{bid}/repair-images?role=before", content=JPEG_BYTES[:25], headers={**tech_hdr, "Content-Type": "image/jpeg"}).status_code == 400
        assert client.post(f"/api/ai/bookings/{bid}/repair-images?role=before&filename=../../bad.jpg", content=JPEG_BYTES, headers={**tech_hdr, "Content-Type": "image/jpeg"}).status_code == 400
        assert client.post(f"/api/ai/bookings/{bid}/repair-images?role=before", content=GIF_BYTES, headers={**tech_hdr, "Content-Type": "image/gif"}).status_code == 415
        assert client.post(f"/api/ai/bookings/{bid}/repair-images?role=before", content=b"<html>no</html>", headers=tech_hdr).status_code == 415
        assert client.post(f"/api/ai/bookings/{bid}/repair-images?role=before", content=PNG_BYTES + b"\x00" * (5 * 1024 * 1024), headers={**tech_hdr, "Content-Type": "image/png"}).status_code == 413

        # Trigger inspection via HTTP -> normalization & safety_cleared_by_image=False
        ins = client.post(
            f"/api/ai/bookings/{bid}/visual-inspection",
            json={"repair_description": "Tightened trap", "image_ids": [j_data["image_id"]]},
            headers=ten_hdr,
        )
        assert ins.status_code == 200
        ins_body = ins.json()
        assert ins_body["evidence_completeness"] == "before_only"
        assert ins_body["apparent_repair_improvement"] == "indeterminate"
        assert ins_body["evidence_sufficiency"] == "partial"
        assert ins_body["safety_cleared_by_image"] is False

        # Unreferenced PNG deletes physically; referenced JPEG soft-deletes & stays in history
        del_unref = client.delete(f"/api/ai/bookings/{bid}/repair-images/{res_png.json()['image_id']}", headers=tech_hdr)
        assert del_unref.status_code == 200 and del_unref.json()["deletion_mode"] == "physical"
        del_ref = client.delete(f"/api/ai/bookings/{bid}/repair-images/{j_data['image_id']}", headers=tech_hdr)
        assert del_ref.status_code == 200 and del_ref.json()["deletion_mode"] == "soft_deleted"
        hist = client.get(f"/api/ai/bookings/{bid}/visual-inspection", headers=ten_hdr)
        assert hist.status_code == 200
        assert hist.json()["image_availability"][j_data["image_id"]] == "soft_deleted"

        # Completed booking allows GET + POST over active existing evidence, denies upload/delete (409)
        with visual_session_factory() as db:
            b = db.get(MaintenanceRequest, bid)
            b.status = "completed"
            db.commit()
        assert client.post(f"/api/ai/bookings/{bid}/repair-images?role=after", content=JPEG_BYTES_2, headers={**tech_hdr, "Content-Type": "image/jpeg"}).status_code == 409
        assert client.delete(f"/api/ai/bookings/{bid}/repair-images/{res_webp.json()['image_id']}", headers=tech_hdr).status_code == 409
        assert client.get(f"/api/ai/bookings/{bid}/visual-inspection", headers=ten_hdr).status_code == 200
        assert client.post(f"/api/ai/bookings/{bid}/visual-inspection", json={}, headers=ten_hdr).status_code == 200

        # Cancelled booking denies upload/delete/inspection (409), allows GET history (200)
        with visual_session_factory() as db:
            b = db.get(MaintenanceRequest, bid)
            b.status = "cancelled"
            db.commit()
        assert client.post(f"/api/ai/bookings/{bid}/repair-images?role=before", content=JPEG_BYTES_2, headers=tech_hdr).status_code == 409
        assert client.delete(f"/api/ai/bookings/{bid}/repair-images/{res_webp.json()['image_id']}", headers=tech_hdr).status_code == 409
        assert client.post(f"/api/ai/bookings/{bid}/visual-inspection", json={}, headers=ten_hdr).status_code == 409
        assert client.get(f"/api/ai/bookings/{bid}/visual-inspection", headers=ten_hdr).status_code == 200
    finally:
        app.dependency_overrides.clear()


def test_step1c_http_inspection_rate_limit_errors_and_tier_preservation(
    visual_session_factory, tmp_path, monkeypatch
):
    """Covers HTTP 422/429/502/503 mapping on POST /visual-inspection and non-mutation of workflow/tier state."""
    monkeypatch.setenv("PROPVERSE_UPLOADS_DIR", str(tmp_path))
    seed = _seed_booking_fixture(visual_session_factory, status="in_progress")
    bid = seed["booking_id"]
    tech_hdr = {"Authorization": f"Bearer {create_token(seed['tech_id'], Role.service_provider.value)}"}
    ten_hdr = {"Authorization": f"Bearer {create_token(seed['tenant_id'], Role.tenant.value)}"}

    # Initialize workflow metadata so we verify Tier 1/2/3 workflow remains untouched across HTTP calls
    with visual_session_factory() as db:
        b = db.get(MaintenanceRequest, bid)
        ex = db.get(JobExtra, bid)
        prop = db.get(Property, seed["prop_id"])
        tier2 = ComplaintTriageResult(
            processing_status="completed",
            tier=tier_workflow_service.TIER_2,
            emergency_escalation_required=False,
            owner_manager_notification_required=True,
            technician_response_required="urgent",
            immediate_safety_guidance="Turn off valve.",
            recommended_next_step="Urgent plumber.",
            safety_floor_applied=False,
            complaint_analysis=ComplaintAnalysis(
                issue_type="plumbing", severity="urgent", required_skill="plumber",
                safety_risk=False, confidence=0.9, recommended_action="Fix leak."
            ),
            emergency_assessment=EmergencyAssessment(
                is_emergency=False, emergency_type=None, severity="urgent",
                immediate_safety_guidance="Turn off valve.", escalation_required=False, confidence=0.9
            ),
        )
        b.status = "open"
        b.assigned_to = None
        tier_workflow_service.initialize_tier_workflow_for_booking(db, b, ex, property_obj=prop, triage=tier2)
        b.assigned_to = seed["tech_id"]
        b.status = "in_progress"
        db.commit()
        wf_before = deepcopy(db.get(JobExtra, bid).data["workflow"])

    client = _override_client_for_session_factory(visual_session_factory)
    try:
        # No active images -> 409
        assert client.post(f"/api/ai/bookings/{bid}/visual-inspection", json={}, headers=ten_hdr).status_code == 409
        # Invalid body -> 422
        assert client.post(f"/api/ai/bookings/{bid}/visual-inspection", json={"image_ids": []}, headers=ten_hdr).status_code == 422

        assert client.post(f"/api/ai/bookings/{bid}/repair-images?role=before", content=JPEG_BYTES, headers={**tech_hdr, "Content-Type": "image/jpeg"}).status_code == 200

        # 502 upstream provider error & 503 overload mapped cleanly without leaking secrets
        monkeypatch.setattr(ai_visual_service, "load_dotenv", lambda **_: False)
        monkeypatch.delenv("GROQ_API_KEY", raising=False)
        assert client.post(f"/api/ai/bookings/{bid}/visual-inspection", json={}, headers=ten_hdr).status_code == 502

        monkeypatch.setattr(
            ai_visual_service,
            "_invoke_vision_service_bounded",
            lambda *a, **kw: (_ for _ in ()).throw(ai_visual_service.VisualOverloadError("Overloaded")),
        )
        assert client.post(f"/api/ai/bookings/{bid}/visual-inspection", json={}, headers=ten_hdr).status_code == 503

        # Stub success then hit 429 rate limit
        ai_visual_service.reset_visual_guards()
        monkeypatch.setattr(
            ai_visual_service,
            "_invoke_vision_service_bounded",
            lambda selected, **kw: VisualInspectionResult(
                job_id=str(kw["booking_id"]),
                issue_type=kw["issue_type"],
                visual_observations=["Observed condition."],
                before_image_quality="good",
                after_image_quality="not_provided",
                visible_damage=[],
                apparent_repair_improvement="none",
                evidence_sufficiency="partial",
                confidence_score=0.75,
                limitations=[],
                recommended_action="Continue.",
                safety_cleared_by_image=False,
                inspected_image_ids=[i.image_id for i in selected],
                model_used=DEFAULT_GROQ_VISION_MODEL,
            ),
        )
        for _ in range(10):
            assert client.post(f"/api/ai/bookings/{bid}/visual-inspection", json={}, headers=ten_hdr).status_code == 200
        assert client.post(f"/api/ai/bookings/{bid}/visual-inspection", json={}, headers=ten_hdr).status_code == 429

        with visual_session_factory() as db:
            assert db.get(JobExtra, bid).data["workflow"] == wf_before
    finally:
        app.dependency_overrides.clear()
