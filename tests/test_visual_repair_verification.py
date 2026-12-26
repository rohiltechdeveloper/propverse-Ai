"""Tests for Repair Image Upload, Storage, AI Visual Inspection, and Decision Engine."""

from pathlib import Path
from unittest.mock import MagicMock

import pytest

from schemas.complaint_schema import IssueType
from services import (
    DEFAULT_GROQ_VISION_MODEL,
    GroqVisionProvider,
    ImageNotFoundError,
    ImageUploadMetadata,
    ImageValidationError,
    InMemoryImageMetadataRepository,
    LocalTemporaryImageStorage,
    RepairImageService,
    VisionImageInput,
    VisualInspectionConfigurationError,
    VisualInspectionResult,
    VisualInspectionService,
)
from tests.conftest import make_mock_complaint_llm, make_mock_emergency_llm
from workflows.approval_workflow import run_owner_approval_workflow
from workflows.complaint_workflow import run_complaint_workflow
from workflows.property_maintenance_workflow import run_property_maintenance_workflow
from workflows.property_memory_workflow import create_property_passport
from workflows.repair_job_workflow import RepairJob, create_repair_job, transition_repair_job
from workflows.repair_verification_workflow import (
    RepairVerificationDataError,
    TenantConfirmation,
    verify_repair,
)

# Minimal syntactically valid byte payloads for magic-header validation
_JPEG_BYTES = b"\xff\xd8\xff\xe0\x00\x10JFIF\x00\x01\x01\x00\x00\x01\x00\x01\x00\x00\xff\xd9"
_PNG_BYTES = (
    b"\x89PNG\r\n\x1a\n"
    b"\x00\x00\x00\rIHDR\x00\x00\x00\x01\x00\x00\x00\x01\x08\x02\x00\x00\x00"
    b"\x90wS\xde\x00\x00\x00\x00IEND\xaeB`\x82"
)
_WEBP_BYTES = b"RIFF\x24\x00\x00\x00WEBP" + b"VP8 \x18\x00\x00\x00" + (b"\x00" * 16)


def _build_completed_job(
    complaint_text: str = "The bedroom AC failed and is not cooling at all.",
    *,
    complaint_id: str = "CMP-VIS-1",
    property_id: str = "PROP-VIS-1",
) -> tuple[dict[str, object], RepairJob]:
    wf = run_complaint_workflow(
        complaint_text,
        complaint_id=complaint_id,
        property_id=property_id,
        complaint_llm=make_mock_complaint_llm(),
        emergency_llm=make_mock_emergency_llm(),
    )
    recs = [
        {
            "technician_id": "TECH-VIS-1",
            "name": "Morgan Lee",
            "skills": ["plumbing", "hvac", "electrical"],
            "availability": "available",
            "estimated_arrival_minutes": 15,
            "rating": 4.9,
            "recommendation_reason": "Matched test technician.",
        }
    ]
    approval = run_owner_approval_workflow(
        wf,
        recs,
        owner_contact={"name": "Owner", "email": "owner@example.invalid"},
        approval_decision="approved",
    )
    job = create_repair_job(wf, approval_result=approval, technician_recommendations=recs)
    job = transition_repair_job(job, "scheduled")
    job = transition_repair_job(job, "in_progress")
    job = transition_repair_job(job, "completed")
    return wf, job


def _make_inspection_result(
    job_id: str = "JOB-CMP-VIS-1",
    issue_type: IssueType = "hvac",
    *,
    before_quality: str = "good",
    after_quality: str = "good",
    visible_damage: list[str] | None = None,
    improvement: str = "significant",
    sufficiency: str = "sufficient",
    confidence: float = 0.91,
    image_ids: list[str] | None = None,
) -> VisualInspectionResult:
    return VisualInspectionResult(
        job_id=job_id,
        issue_type=issue_type,
        visual_observations=[
            "Before photo shows frost buildup on indoor evaporator unit.",
            "After photo shows clean drain tray and dry casing without frost.",
        ],
        before_image_quality=before_quality,  # type: ignore[arg-type]
        after_image_quality=after_quality,  # type: ignore[arg-type]
        visible_damage=visible_damage if visible_damage is not None else [],
        apparent_repair_improvement=improvement,  # type: ignore[arg-type]
        evidence_sufficiency=sufficiency,  # type: ignore[arg-type]
        confidence_score=confidence,
        limitations=["Internal refrigerant pressure cannot be observed from photographs."],
        recommended_action="Confirm tenant satisfaction with cooling airflow.",
        inspected_image_ids=image_ids or ["IMG-1", "IMG-2"],
        model_used=DEFAULT_GROQ_VISION_MODEL,
    )


class _FakeVisionProvider:
    """Deterministic injectable VisionProvider for offline unit & workflow tests."""

    def __init__(
        self,
        *,
        result: VisualInspectionResult | None = None,
        error: Exception | None = None,
    ) -> None:
        self.calls: list[list[VisionImageInput]] = []
        self._result = result
        self._error = error

    def inspect(
        self,
        images,
        *,
        job_id: str,
        issue_type: IssueType,
        complaint_description=None,
        repair_description=None,
    ) -> VisualInspectionResult:
        self.calls.append(list(images))
        if self._error is not None:
            raise self._error
        assert self._result is not None
        return self._result.model_copy(
            update={
                "job_id": job_id,
                "issue_type": issue_type,
                "inspected_image_ids": [img.image_id for img in images],
            }
        )


class TestImageUploadAndStorage:
    """Scenarios 1-8: Image formats, sizes, corruption, ownership, metadata, and cleanup."""

    def test_1_valid_jpeg_png_webp_upload_and_storage_without_bytes_in_metadata(
        self, tmp_path: Path
    ) -> None:
        _, job = _build_completed_job()
        storage = LocalTemporaryImageStorage(tmp_path)
        repo = InMemoryImageMetadataRepository()
        service = RepairImageService(storage=storage, repository=repo)

        m_jpg = service.upload_image(
            job=job,
            role="before",
            data=_JPEG_BYTES,
            technician_id="TECH-VIS-1",
            content_type="image/jpeg",
            filename="before_leak.jpg",
            uploaded_at="2026-12-11T10:00:00+00:00",
        )
        m_png = service.upload_image(
            job=job,
            role="after",
            data=_PNG_BYTES,
            technician_id="TECH-VIS-1",
            content_type="image/png",
            filename="after_leak.png",
        )
        m_webp = service.upload_image(
            job=job,
            role="after",
            data=_WEBP_BYTES,
            technician_id="TECH-VIS-1",
            content_type="image/webp",
            filename="after_closeup.webp",
        )

        for meta, raw in ((m_jpg, _JPEG_BYTES), (m_png, _PNG_BYTES), (m_webp, _WEBP_BYTES)):
            assert isinstance(meta, ImageUploadMetadata)
            assert meta.in_memory_metadata_only is True
            assert "data" not in meta.model_dump()
            assert "data_bytes" not in meta.model_dump()
            assert meta.job_id == job.job_id
            assert meta.property_id == job.property_id
            assert meta.technician_id == "TECH-VIS-1"
            assert service.load_image_bytes(meta.image_id) == raw
            assert storage.exists(meta.storage_key) is True

    def test_2_and_4_unsupported_format_and_invalid_image_data_rejected(
        self, tmp_path: Path
    ) -> None:
        _, job = _build_completed_job()
        service = RepairImageService(storage=LocalTemporaryImageStorage(tmp_path))

        # Unsupported GIF signature / MIME
        with pytest.raises(ImageValidationError, match="Unsupported"):
            service.upload_image(
                job=job,
                role="before",
                data=b"GIF89a\x01\x00\x01\x00\x00\x00\x00;",
                content_type="image/gif",
            )

        # Spoofed content_type (PNG bytes declared as JPEG)
        with pytest.raises(ImageValidationError, match="does not match detected"):
            service.upload_image(
                job=job,
                role="after",
                data=_PNG_BYTES,
                content_type="image/jpeg",
            )

        # Corrupted / plain text / empty bytes
        with pytest.raises(ImageValidationError, match="Unsupported or invalid"):
            service.upload_image(job=job, role="after", data=b"not-an-image-at-all")
        with pytest.raises(ImageValidationError, match="non-empty"):
            service.upload_image(job=job, role="after", data=b"")

    def test_3_oversized_image_rejected(self, tmp_path: Path) -> None:
        _, job = _build_completed_job()
        service = RepairImageService(
            storage=LocalTemporaryImageStorage(tmp_path),
            max_size_bytes=32,
        )
        oversized_png = _PNG_BYTES + (b"\x00" * 50)
        with pytest.raises(ImageValidationError, match="exceeds maximum allowed limit"):
            service.upload_image(job=job, role="after", data=oversized_png)

    def test_5_6_7_8_multiple_images_ownership_metadata_and_cleanup(
        self, tmp_path: Path
    ) -> None:
        _, job_1 = _build_completed_job(complaint_id="CMP-OWN-1", property_id="PROP-OWN-1")
        _, job_2 = _build_completed_job(complaint_id="CMP-OWN-2", property_id="PROP-OWN-2")

        storage = LocalTemporaryImageStorage(tmp_path)
        service = RepairImageService(storage=storage)

        b1 = service.upload_image(job=job_1, role="before", data=_JPEG_BYTES, technician_id="TECH-VIS-1")
        b2 = service.upload_image(job=job_1, role="before", data=_PNG_BYTES, technician_id="TECH-VIS-1")
        a1 = service.upload_image(job=job_1, role="after", data=_PNG_BYTES, technician_id="TECH-VIS-1")
        a2 = service.upload_image(job=job_1, role="after", data=_WEBP_BYTES, technician_id="TECH-VIS-1")

        # Technician ownership mismatch on upload rejected
        with pytest.raises(ImageValidationError, match="Job ownership mismatch"):
            service.upload_image(
                job=job_1,
                role="after",
                data=_PNG_BYTES,
                technician_id="TECH-WRONG",
            )

        # Cross-job metadata attachment rejected
        with pytest.raises(ImageValidationError, match="belongs to job"):
            service.validate_job_images(job_2, [a1])
        with pytest.raises(ImageValidationError, match="belongs to job"):
            service.load_image_bytes(a1.image_id, expected_job_id=job_2.job_id)

        assert len(service.get_job_images(job_1.job_id)) == 4
        assert [m.image_id for m in service.get_job_images(job_1.job_id, role="before")] == [b1.image_id, b2.image_id]
        assert [m.image_id for m in service.get_job_images(job_1.job_id, role="after")] == [a1.image_id, a2.image_id]

        # Delete single image
        assert service.delete_image(b1.image_id) is True
        assert storage.exists(b1.storage_key) is False
        with pytest.raises(ImageNotFoundError):
            service.get_image_metadata(b1.image_id)

        # Cleanup all remaining job images
        removed_count = service.cleanup_job_images(job_1.job_id)
        assert removed_count == 3
        assert service.get_job_images(job_1.job_id) == []
        assert storage.exists(a1.storage_key) is False

        storage.cleanup_all()


class TestAIVisualInspectionAndDecisionEngine:
    """Scenarios 9-16 & 18: Groq vision config, mocked AI inspection, and decision rules."""

    def test_9_mocked_groq_vision_provider_builds_multimodal_payload_and_rejects_text_model(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setenv("GROQ_API_KEY", "gsk_test_vision_key")
        monkeypatch.setenv("GROQ_VISION_MODEL", "openai/gpt-oss-20b")

        provider_bad = GroqVisionProvider()
        img = VisionImageInput(
            image_id="IMG-1",
            role="after",
            image_format="png",
            content_type="image/png",
            data_bytes=_PNG_BYTES,
        )
        with pytest.raises(VisualInspectionConfigurationError, match="text-only"):
            provider_bad.inspect([img], job_id="JOB-1", issue_type="hvac")

        # Injected structured multimodal LLM receives image_url data URI
        expected = _make_inspection_result(job_id="JOB-CMP-VIS-1", issue_type="hvac")
        structured = MagicMock()
        structured.invoke.return_value = expected
        llm_mock = MagicMock()
        llm_mock.with_structured_output.return_value = structured

        service = VisualInspectionService(provider=GroqVisionProvider(llm=llm_mock))
        result = service.inspect_images(
            [
                VisionImageInput(
                    image_id="IMG-B",
                    role="before",
                    image_format="jpeg",
                    content_type="image/jpeg",
                    data_bytes=_JPEG_BYTES,
                ),
                img,
            ],
            job_id="JOB-CMP-VIS-1",
            issue_type="hvac",
            complaint_description="AC not cooling",
            repair_description="Cleaned coil and drain",
        )

        assert result.job_id == "JOB-CMP-VIS-1"
        assert result.safety_cleared_by_image is False
        sent_messages = structured.invoke.call_args[0][0]
        content_blocks = sent_messages[1].content
        image_blocks = [b for b in content_blocks if isinstance(b, dict) and b.get("type") == "image_url"]
        assert len(image_blocks) == 2
        assert image_blocks[0]["image_url"]["url"].startswith("data:image/jpeg;base64,")
        assert image_blocks[1]["image_url"]["url"].startswith("data:image/png;base64,")

    def test_10_and_11_low_quality_or_insufficient_evidence_triggers_follow_up(
        self, tmp_path: Path
    ) -> None:
        wf, job = _build_completed_job()
        img_svc = RepairImageService(storage=LocalTemporaryImageStorage(tmp_path))
        before_img = img_svc.upload_image(job=job, role="before", data=_JPEG_BYTES)

        # Only before image & no RepairEvidence -> evidence_pending
        res_before_only = verify_repair(
            job,
            uploaded_images=[before_img],
            image_service=img_svc,
            workflow_state=wf,
        )
        assert res_before_only.verification_status == "evidence_pending"
        assert res_before_only.verified is False

        # Poor/insufficient after image -> follow_up_required
        after_img = img_svc.upload_image(job=job, role="after", data=_PNG_BYTES)
        low_quality_vision = VisualInspectionService(
            provider=_FakeVisionProvider(
                result=_make_inspection_result(
                    after_quality="poor",
                    sufficiency="insufficient",
                    improvement="indeterminate",
                    confidence=0.95,  # High confidence must NOT verify poor evidence!
                )
            )
        )
        res_low = verify_repair(
            job,
            repair_evidence={"repair_description": "Replaced unit filter."},
            tenant_confirmation="pending",
            workflow_state=wf,
            image_service=img_svc,
            visual_inspection_service=low_quality_vision,
        )
        assert res_low.visual_inspection_performed is True
        assert res_low.verification_status == "follow_up_required"
        assert res_low.follow_up_required is True
        assert res_low.verified is False
        assert len(res_low.uploaded_images) == 2

    def test_12_and_13_improvement_pending_vs_tenant_confirm_and_additional_repair(
        self, tmp_path: Path
    ) -> None:
        wf, job = _build_completed_job()
        img_svc = RepairImageService(storage=LocalTemporaryImageStorage(tmp_path))
        img_svc.upload_image(job=job, role="before", data=_JPEG_BYTES)
        img_svc.upload_image(job=job, role="after", data=_PNG_BYTES)

        good_vision = VisualInspectionService(
            provider=_FakeVisionProvider(
                result=_make_inspection_result(
                    improvement="significant",
                    sufficiency="sufficient",
                    confidence=0.92,
                )
            )
        )

        pending_res = verify_repair(
            job,
            repair_evidence={"repair_description": "Cleared blocked drain line."},
            tenant_confirmation="pending",
            workflow_state=wf,
            image_service=img_svc,
            visual_inspection_service=good_vision,
        )
        assert pending_res.verification_status == "tenant_confirmation_pending"
        assert pending_res.verified is False

        confirmed_res = verify_repair(
            job,
            repair_evidence={"repair_description": "Cleared blocked drain line."},
            tenant_confirmation=TenantConfirmation(status="confirmed", comments="Works great."),
            workflow_state=wf,
            image_service=img_svc,
            visual_inspection_service=good_vision,
        )
        assert confirmed_res.verification_status == "verified"
        assert confirmed_res.verified is True
        assert confirmed_res.visual_inspection_performed is True
        assert confirmed_res.visual_inspection is not None
        assert confirmed_res.visual_inspection.safety_cleared_by_image is False

        # Tenant requests additional repair even with positive AI visual result -> follow_up_required
        more_work_res = verify_repair(
            job,
            repair_evidence={"repair_description": "Cleared blocked drain line."},
            tenant_confirmation="additional_repair_requested",
            workflow_state=wf,
            image_service=img_svc,
            visual_inspection_service=good_vision,
        )
        assert more_work_res.verification_status == "follow_up_required"
        assert more_work_res.verified is False
        assert more_work_res.follow_up_required is True

    def test_14_conflicting_ai_and_tenant_results_require_manual_review(
        self, tmp_path: Path
    ) -> None:
        wf, job = _build_completed_job()
        img_svc = RepairImageService(storage=LocalTemporaryImageStorage(tmp_path))
        img_svc.upload_image(job=job, role="before", data=_JPEG_BYTES)
        img_svc.upload_image(job=job, role="after", data=_PNG_BYTES)

        # Case A: Tenant confirms, but AI sees remaining damage and no improvement
        conflict_vision = VisualInspectionService(
            provider=_FakeVisionProvider(
                result=_make_inspection_result(
                    visible_damage=["Visible active drip under evaporator coil"],
                    improvement="none",
                    sufficiency="sufficient",
                    confidence=0.88,
                )
            )
        )
        res_conflict = verify_repair(
            job,
            repair_evidence={"repair_description": "Resealed housing."},
            tenant_confirmation="confirmed",
            workflow_state=wf,
            image_service=img_svc,
            visual_inspection_service=conflict_vision,
        )
        assert res_conflict.verification_status == "follow_up_required"
        assert res_conflict.verified is False
        assert res_conflict.manual_review_required is True
        assert "conflicting evidence" in (res_conflict.review_reason or "").lower()

        # Case B: AI sees clear improvement, but tenant explicitly rejects
        good_vision = VisualInspectionService(
            provider=_FakeVisionProvider(result=_make_inspection_result())
        )
        res_rejected = verify_repair(
            job,
            repair_evidence={"repair_description": "Resealed housing."},
            tenant_confirmation="rejected",
            workflow_state=wf,
            image_service=img_svc,
            visual_inspection_service=good_vision,
        )
        assert res_rejected.verification_status == "verification_rejected"
        assert res_rejected.verified is False
        assert res_rejected.follow_up_required is True
        assert res_rejected.manual_review_required is True

    def test_15_and_16_technician_identity_mismatch_and_tier1_safety_preserved(
        self, tmp_path: Path
    ) -> None:
        wf_t1, job_t1 = _build_completed_job(
            "Water is flooding the living room floor from a burst pipe.",
            complaint_id="CMP-VIS-T1",
            property_id="PROP-VIS-T1",
        )
        img_svc = RepairImageService(storage=LocalTemporaryImageStorage(tmp_path))
        bad_meta = img_svc.upload_image(job=job_t1, role="after", data=_PNG_BYTES)
        tampered_meta = bad_meta.model_copy(update={"technician_id": "TECH-IMPOSTOR"})

        with pytest.raises(RepairVerificationDataError, match="Inconsistent technician reference"):
            verify_repair(
                job_t1,
                uploaded_images=[tampered_meta],
                image_service=img_svc,
                workflow_state=wf_t1,
            )

        # Tier 1 verification never claims emergency safety is cleared by images
        good_meta = img_svc.upload_image(
            job=job_t1, role="after", data=_PNG_BYTES, technician_id="TECH-VIS-1"
        )
        good_vision = VisualInspectionService(
            provider=_FakeVisionProvider(
                result=_make_inspection_result(
                    job_id=job_t1.job_id,
                    issue_type="plumbing",
                    before_quality="not_provided",
                    sufficiency="partial",
                )
            )
        )
        res_t1 = verify_repair(
            job_t1,
            repair_evidence={"repair_description": "Isolated valve and patched burst pipe."},
            tenant_confirmation="confirmed",
            workflow_state=wf_t1,
            uploaded_images=[good_meta],
            image_service=img_svc,
            visual_inspection_service=good_vision,
        )
        assert res_t1.verified is True
        assert res_t1.tier == "Tier 1 - Critical"
        assert res_t1.emergency_cleared is False
        assert res_t1.safety_guidance_delayed is False
        assert res_t1.visual_inspection is not None
        assert res_t1.visual_inspection.safety_cleared_by_image is False
        assert "does not constitute emergency safety clearance" in res_t1.verification_summary.lower()

    def test_18_vision_provider_failure_handled_safely_without_fabrication(
        self, tmp_path: Path
    ) -> None:
        wf, job = _build_completed_job()
        img_svc = RepairImageService(storage=LocalTemporaryImageStorage(tmp_path))
        img_svc.upload_image(job=job, role="before", data=_JPEG_BYTES)
        img_svc.upload_image(job=job, role="after", data=_PNG_BYTES)

        failing_vision = VisualInspectionService(
            provider=_FakeVisionProvider(error=RuntimeError("Groq vision service unavailable"))
        )
        result = verify_repair(
            job,
            repair_evidence={"repair_description": "Cleaned condenser coil."},
            tenant_confirmation="confirmed",
            workflow_state=wf,
            image_service=img_svc,
            visual_inspection_service=failing_vision,
        )

        assert result.visual_inspection_performed is False
        assert result.visual_inspection is None
        assert "Groq vision service unavailable" in (result.visual_inspection_error or "")
        assert result.manual_review_required is True
        assert result.verification_status == "follow_up_required"
        assert result.verified is False
        assert result.repair_job_status == "completed"
        assert result.repair_job_status_unchanged is True


class TestMainWorkflowVisualVerificationIntegration:
    """Scenario 17: End-to-end workflow integration with image upload, vision, and passport."""

    def test_17_main_workflow_uploads_images_runs_vision_and_updates_passport(
        self, tmp_path: Path
    ) -> None:
        passport = create_property_passport("PROP-WF-VIS")
        image_service = RepairImageService(storage=LocalTemporaryImageStorage(tmp_path))
        vision_service = VisualInspectionService(
            provider=_FakeVisionProvider(
                result=_make_inspection_result(
                    job_id="JOB-CMP-WF-VIS",
                    issue_type="hvac",
                    improvement="significant",
                    sufficiency="sufficient",
                )
            )
        )

        result = run_property_maintenance_workflow(
            "The bedroom AC failed and is not cooling at all.",
            complaint_id="CMP-WF-VIS",
            property_id="PROP-WF-VIS",
            complaint_llm=make_mock_complaint_llm(),
            emergency_llm=make_mock_emergency_llm(),
            property_passport=passport,
            technicians=[
                {
                    "technician_id": "TECH-WF-1",
                    "name": "Alex Chen",
                    "skills": ["hvac"],
                    "availability": "available",
                    "estimated_arrival_minutes": 15,
                    "rating": 4.9,
                }
            ],
            owner_contact={"name": "Owner", "email": "owner@example.invalid"},
            approval_decision="approved",
            repair_transitions=["scheduled", "in_progress", "completed"],
            repair_evidence={
                "repair_description": "Replaced capacitor and tested room cooling.",
                "submitted_by_technician_id": "TECH-WF-1",
            },
            repair_images=[
                {
                    "role": "before",
                    "data": _JPEG_BYTES,
                    "content_type": "image/jpeg",
                    "technician_id": "TECH-WF-1",
                    "filename": "ac_before.jpg",
                },
                {
                    "role": "after",
                    "data": _PNG_BYTES,
                    "content_type": "image/png",
                    "technician_id": "TECH-WF-1",
                    "filename": "ac_after.png",
                },
            ],
            image_service=image_service,
            visual_inspection_service=vision_service,
            run_visual_inspection=True,
            tenant_confirmation="confirmed",
        )

        assert result.repair_job is not None
        assert result.repair_job.status == "completed"
        assert result.verification_result is not None
        assert result.verification_result.verification_status == "verified"
        assert result.verification_result.verified is True
        assert result.verification_result.visual_inspection_performed is True
        assert result.verification_result.visual_inspection is not None
        assert result.verification_result.visual_inspection.model_used == DEFAULT_GROQ_VISION_MODEL
        assert len(result.verification_result.uploaded_images) == 2

        assert result.updated_property_passport is not None
        assert result.updated_property_passport.record_count == 1
        rec = result.updated_property_passport.records[0]
        assert rec.verification_status == "verified"
        assert rec.visual_inspection_performed is True
        assert rec.visual_inspection_sufficiency == "sufficient"
        assert len(rec.uploaded_image_ids) == 2
        assert len(rec.evidence_references) == 2
