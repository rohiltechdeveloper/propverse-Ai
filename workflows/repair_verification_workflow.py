"""Offline prototype for repair verification combining evidence, AI vision, and tenant confirmation.

NOTE: Production evidence upload persistence and tenant confirmation APIs belong to
the FastAPI backend (`propverse-ai-backend`), while AI visual analysis is provided by
`services.visual_inspection_service`.
"""

from typing import Any, Literal, Mapping, Optional, Sequence

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from services.image_storage import (
    ImageStorageError,
    ImageUploadMetadata,
    RepairImageService,
)
from services.visual_inspection_service import (
    VisualInspectionError,
    VisualInspectionResult,
    VisualInspectionService,
)
from workflows.repair_job_workflow import RepairJob, RepairJobStatus

TenantConfirmationStatus = Literal[
    "confirmed",
    "rejected",
    "pending",
    "additional_repair_requested",
]

VerificationStatus = Literal[
    "evidence_pending",
    "tenant_confirmation_pending",
    "verified",
    "verification_rejected",
    "follow_up_required",
]

_ALLOWED_CONFIRMATION_STATUSES: frozenset[str] = frozenset(
    {"confirmed", "rejected", "pending", "additional_repair_requested"}
)
_NON_VERIFIABLE_JOB_STATUSES: frozenset[RepairJobStatus] = frozenset(
    {"approval_rejected", "cancelled"}
)


class RepairVerificationError(Exception):
    """Base exception for errors in the repair verification workflow."""


class RepairVerificationDataError(RepairVerificationError, ValueError):
    """Raised when source repair job or workflow data is missing or inconsistent."""


class RepairVerificationInputError(RepairVerificationError, ValueError):
    """Raised when evidence or tenant confirmation input is invalid."""


class RepairEvidence(BaseModel):
    """Structured technician-submitted repair evidence grounded strictly in inputs."""

    model_config = ConfigDict(str_strip_whitespace=True)

    repair_description: Optional[str] = None
    evidence_references: list[str] = Field(default_factory=list)
    submitted_at: Optional[str] = None
    submitted_by_technician_id: Optional[str] = None
    visual_inspection_performed: Literal[False] = False

    @field_validator("evidence_references")
    @classmethod
    def validate_evidence_references(cls, values: list[str]) -> list[str]:
        """Reject blank reference entries without inventing paths."""
        cleaned = [ref.strip() for ref in values if ref.strip()]
        if len(cleaned) != len(values):
            raise ValueError("evidence_references entries must be non-empty strings.")
        return cleaned

    @model_validator(mode="after")
    def require_description_or_reference(self) -> "RepairEvidence":
        """Normalize empty optional strings and require at least one evidence item."""
        if self.repair_description == "":
            self.repair_description = None
        if self.submitted_at == "":
            self.submitted_at = None
        if self.submitted_by_technician_id == "":
            self.submitted_by_technician_id = None

        if not self.repair_description and not self.evidence_references:
            raise ValueError(
                "RepairEvidence requires a non-empty repair_description or at least one evidence reference."
            )
        return self


class TenantConfirmation(BaseModel):
    """Explicit tenant confirmation record; never inferred or fabricated."""

    model_config = ConfigDict(str_strip_whitespace=True)

    status: TenantConfirmationStatus
    comments: Optional[str] = None
    confirmed_at: Optional[str] = None
    additional_repair_requested: bool = False

    @model_validator(mode="after")
    def normalize_optional_fields(self) -> "TenantConfirmation":
        """Normalize blank optional strings and sync additional_repair_requested flag."""
        if self.comments == "":
            self.comments = None
        if self.confirmed_at == "":
            self.confirmed_at = None
        if self.status == "additional_repair_requested":
            self.additional_repair_requested = True
        return self


class RepairVerificationResult(BaseModel):
    """Structured verification outcome preserving RepairJob and Tier 1 safety fields."""

    model_config = ConfigDict(str_strip_whitespace=True)

    job_id: str = Field(..., min_length=1)
    complaint_id: str = Field(..., min_length=1)
    property_id: str = Field(..., min_length=1)
    referenced_technician_id: Optional[str] = None
    repair_job_status: RepairJobStatus
    tier: str = Field(..., min_length=1)
    is_emergency: bool
    emergency_escalation_required: bool
    immediate_safety_guidance: str = Field(..., min_length=1)
    safety_guidance_delayed: Literal[False] = False
    emergency_cleared: Literal[False] = False
    evidence_provided: bool
    repair_evidence: Optional[RepairEvidence] = None
    uploaded_images: list[ImageUploadMetadata] = Field(default_factory=list)
    visual_inspection_performed: bool = False
    visual_inspection: Optional[VisualInspectionResult] = None
    visual_inspection_error: Optional[str] = None
    tenant_confirmation: TenantConfirmation
    verification_status: VerificationStatus
    verified: bool
    follow_up_required: bool
    manual_review_required: bool = False
    review_reason: Optional[str] = None
    verification_summary: str = Field(..., min_length=1)
    repair_job_status_unchanged: Literal[True] = True
    notification_dispatched: Literal[False] = False
    technician_dispatched: Literal[False] = False
    persisted: Literal[False] = False


def _coerce_evidence(
    raw: Optional[RepairEvidence | Mapping[str, Any]],
) -> Optional[RepairEvidence]:
    """Validate optional repair evidence without fabricating fields."""
    if raw is None:
        return None
    if isinstance(raw, RepairEvidence):
        return raw
    if isinstance(raw, Mapping):
        try:
            return RepairEvidence.model_validate(raw)
        except Exception as exc:
            raise RepairVerificationInputError(f"Invalid repair_evidence: {exc}") from exc
    raise RepairVerificationInputError(
        "repair_evidence must be a RepairEvidence instance, mapping, or None."
    )


def _coerce_tenant_confirmation(
    raw: Optional[TenantConfirmation | Mapping[str, Any] | str],
) -> TenantConfirmation:
    """Validate explicit tenant confirmation input; default None to 'pending'."""
    if raw is None:
        return TenantConfirmation(status="pending")
    if isinstance(raw, TenantConfirmation):
        return raw
    if isinstance(raw, str):
        normalized = raw.strip().lower()
        if normalized not in _ALLOWED_CONFIRMATION_STATUSES:
            raise RepairVerificationInputError(
                f"Invalid tenant confirmation status '{raw}'. "
                "Allowed values are 'confirmed', 'rejected', 'additional_repair_requested', or 'pending'."
            )
        return TenantConfirmation(status=normalized)  # type: ignore[arg-type]
    if isinstance(raw, Mapping):
        raw_status = raw.get("status")
        if not isinstance(raw_status, str) or raw_status.strip().lower() not in _ALLOWED_CONFIRMATION_STATUSES:
            raise RepairVerificationInputError(
                "tenant_confirmation mapping must include status 'confirmed', 'rejected', "
                "'additional_repair_requested', or 'pending'."
            )
        normalized_payload = dict(raw)
        normalized_payload["status"] = raw_status.strip().lower()
        try:
            return TenantConfirmation.model_validate(normalized_payload)
        except Exception as exc:
            raise RepairVerificationInputError(f"Invalid tenant_confirmation: {exc}") from exc
    raise RepairVerificationInputError(
        "tenant_confirmation must be 'confirmed', 'rejected', 'additional_repair_requested', "
        "'pending', a TenantConfirmation, mapping, or None."
    )


def _coerce_uploaded_images(
    raw_images: Optional[Sequence[ImageUploadMetadata | Mapping[str, Any]]],
) -> list[ImageUploadMetadata]:
    if raw_images is None:
        return []
    if isinstance(raw_images, (str, bytes, Mapping)) or not isinstance(raw_images, Sequence):
        raise RepairVerificationInputError("uploaded_images must be a sequence when provided.")
    validated: list[ImageUploadMetadata] = []
    for item in raw_images:
        if isinstance(item, ImageUploadMetadata):
            validated.append(item)
        elif isinstance(item, Mapping):
            try:
                validated.append(ImageUploadMetadata.model_validate(item))
            except Exception as exc:
                raise RepairVerificationInputError(f"Invalid uploaded image metadata: {exc}") from exc
        else:
            raise RepairVerificationInputError(
                "Each uploaded image must be an ImageUploadMetadata instance or mapping."
            )
    return validated


def _validate_source_consistency(
    repair_job: RepairJob,
    evidence: Optional[RepairEvidence],
    uploaded_images: Sequence[ImageUploadMetadata],
    visual_inspection: Optional[VisualInspectionResult],
    workflow_state: Optional[Mapping[str, Any]],
) -> None:
    """Ensure grounded identifiers match across RepairJob, evidence, images, inspection, and workflow_state."""
    if repair_job.status in _NON_VERIFIABLE_JOB_STATUSES:
        raise RepairVerificationDataError(
            f"Cannot verify repair job '{repair_job.job_id}' with status '{repair_job.status}'."
        )

    if (
        evidence is not None
        and evidence.submitted_by_technician_id is not None
        and repair_job.referenced_technician_id is not None
        and evidence.submitted_by_technician_id != repair_job.referenced_technician_id
    ):
        raise RepairVerificationDataError(
            f"Inconsistent technician reference: RepairJob references "
            f"'{repair_job.referenced_technician_id}' but evidence was submitted by "
            f"'{evidence.submitted_by_technician_id}'."
        )

    for img in uploaded_images:
        if img.job_id != repair_job.job_id:
            raise RepairVerificationDataError(
                f"Inconsistent image job_id: RepairJob has '{repair_job.job_id}' "
                f"but image '{img.image_id}' has '{img.job_id}'."
            )
        if img.property_id != repair_job.property_id:
            raise RepairVerificationDataError(
                f"Inconsistent image property_id: RepairJob has '{repair_job.property_id}' "
                f"but image '{img.image_id}' has '{img.property_id}'."
            )
        if (
            img.technician_id is not None
            and repair_job.referenced_technician_id is not None
            and img.technician_id != repair_job.referenced_technician_id
        ):
            raise RepairVerificationDataError(
                f"Inconsistent technician reference on image '{img.image_id}': RepairJob references "
                f"'{repair_job.referenced_technician_id}' but image has '{img.technician_id}'."
            )

    if visual_inspection is not None and visual_inspection.job_id != repair_job.job_id:
        raise RepairVerificationDataError(
            f"Inconsistent visual inspection job_id: RepairJob has '{repair_job.job_id}' "
            f"but inspection has '{visual_inspection.job_id}'."
        )

    if workflow_state is not None:
        if not isinstance(workflow_state, Mapping):
            raise RepairVerificationDataError("workflow_state must be a mapping when provided.")
        wf_complaint_id = str(workflow_state.get("complaint_id", "")).strip()
        wf_property_id = str(workflow_state.get("property_id", "")).strip()
        if not wf_complaint_id or not wf_property_id:
            raise RepairVerificationDataError(
                "workflow_state must contain non-empty complaint_id and property_id."
            )
        if wf_complaint_id != repair_job.complaint_id:
            raise RepairVerificationDataError(
                f"Inconsistent complaint_id: RepairJob has '{repair_job.complaint_id}' "
                f"but workflow_state has '{wf_complaint_id}'."
            )
        if wf_property_id != repair_job.property_id:
            raise RepairVerificationDataError(
                f"Inconsistent property_id: RepairJob has '{repair_job.property_id}' "
                f"but workflow_state has '{wf_property_id}'."
            )


def _determine_verification_outcome(
    has_evidence: bool,
    confirmation: TenantConfirmation,
    *,
    visual_inspection: Optional[VisualInspectionResult] = None,
    visual_inspection_error: Optional[str] = None,
) -> tuple[VerificationStatus, bool, bool, bool, Optional[str], str]:
    """Deterministic decision engine combining evidence, AI visual inspection, and tenant input."""
    if confirmation.status == "rejected":
        if has_evidence:
            return (
                "verification_rejected",
                False,
                True,
                bool(
                    visual_inspection is not None
                    and visual_inspection.evidence_sufficiency == "sufficient"
                    and visual_inspection.apparent_repair_improvement in ("significant", "moderate")
                ),
                (
                    "Conflicting evidence: AI visual inspection indicated repair improvement, "
                    "but tenant explicitly rejected the repair."
                    if (
                        visual_inspection is not None
                        and visual_inspection.evidence_sufficiency == "sufficient"
                        and visual_inspection.apparent_repair_improvement in ("significant", "moderate")
                    )
                    else None
                ),
                "Tenant rejected the repair despite submitted evidence; follow-up is required.",
            )
        return (
            "follow_up_required",
            False,
            True,
            False,
            None,
            "Tenant rejected the repair and no repair evidence was supplied; follow-up is required.",
        )

    if confirmation.additional_repair_requested or confirmation.status == "additional_repair_requested":
        return (
            "follow_up_required",
            False,
            True,
            bool(
                visual_inspection is not None
                and visual_inspection.evidence_sufficiency == "sufficient"
                and visual_inspection.apparent_repair_improvement in ("significant", "moderate")
            ),
            (
                "Tenant requested additional repair work even with visual inspection evidence."
                if visual_inspection is not None
                else None
            ),
            "Tenant requested additional repair work; positive visual observations cannot override tenant dissatisfaction.",
        )

    if not has_evidence:
        note = (
            "Repair evidence is pending. Technician completion or tenant confirmation alone "
            "cannot verify completion without submitted evidence."
        )
        return "evidence_pending", False, False, False, None, note

    if visual_inspection_error is not None:
        if confirmation.status == "confirmed":
            return (
                "follow_up_required",
                False,
                True,
                True,
                f"Automated visual inspection failed ({visual_inspection_error}); manual review required.",
                "Visual inspection could not complete for uploaded repair images; manual review required before verifying.",
            )
        return (
            "tenant_confirmation_pending",
            False,
            False,
            True,
            f"Automated visual inspection failed ({visual_inspection_error}); manual review recommended.",
            "Repair evidence was submitted, but automated visual inspection failed; awaiting tenant confirmation and manual review.",
        )

    if visual_inspection is not None:
        # Conflicting evidence: tenant confirms, yet AI sees remaining damage or no improvement/worsening.
        has_negative_or_conflicting_visuals = (
            visual_inspection.apparent_repair_improvement in ("none", "worsened")
            or bool(visual_inspection.visible_damage)
        )
        if confirmation.status == "confirmed" and has_negative_or_conflicting_visuals:
            return (
                "follow_up_required",
                False,
                True,
                True,
                "Conflicting evidence: tenant confirmed repair, but AI visual inspection noted remaining visible damage or no improvement.",
                "Manual review required due to conflict between tenant confirmation and visual inspection observations.",
            )

        # Insufficient / low-quality / unclear visual evidence -> follow-up required.
        low_quality = (
            visual_inspection.before_image_quality == "unusable"
            or visual_inspection.after_image_quality in ("poor", "unusable", "not_provided")
            or visual_inspection.evidence_sufficiency in ("insufficient", "unclear")
        )
        if low_quality:
            return (
                "follow_up_required",
                False,
                True,
                confirmation.status == "confirmed",
                "Uploaded visual evidence quality or sufficiency is insufficient/unclear.",
                "Uploaded repair images are insufficient or unclear to confirm completion; clearer after-repair evidence is required.",
            )

        if visual_inspection.apparent_repair_improvement in ("none", "worsened", "indeterminate"):
            return (
                "follow_up_required",
                False,
                True,
                True,
                f"Visual inspection reported improvement status '{visual_inspection.apparent_repair_improvement}'.",
                "Visual inspection did not show clear repair improvement; manual review or follow-up repair is required.",
            )

        # Positive clear visual evidence: combine deterministically with tenant confirmation.
        if confirmation.status == "confirmed":
            return (
                "verified",
                True,
                False,
                False,
                None,
                "Clear visual inspection evidence and explicit tenant confirmation support repair verification (photos alone do not certify technical safety).",
            )

        return (
            "tenant_confirmation_pending",
            False,
            False,
            False,
            None,
            "Visual inspection observed repair improvement; awaiting explicit tenant confirmation.",
        )

    if confirmation.status == "confirmed":
        return (
            "verified",
            True,
            False,
            False,
            None,
            "Repair evidence was submitted and explicitly confirmed by the tenant (no visual image inspection performed).",
        )

    return (
        "tenant_confirmation_pending",
        False,
        False,
        False,
        None,
        "Repair evidence was submitted; awaiting explicit tenant confirmation.",
    )


def verify_repair(
    repair_job: RepairJob,
    *,
    repair_evidence: Optional[RepairEvidence | Mapping[str, Any]] = None,
    tenant_confirmation: Optional[TenantConfirmation | Mapping[str, Any] | str] = None,
    workflow_state: Optional[Mapping[str, Any]] = None,
    uploaded_images: Optional[Sequence[ImageUploadMetadata | Mapping[str, Any]]] = None,
    image_service: Optional[RepairImageService] = None,
    visual_inspection: Optional[VisualInspectionResult] = None,
    visual_inspection_service: Optional[VisualInspectionService] = None,
    complaint_text: Optional[str] = None,
    run_visual_inspection: bool = False,
) -> RepairVerificationResult:
    """Evaluate repair completion deterministically from report, images, AI vision, and tenant input.

    Does not mutate or advance repair_job.status, send notifications,
    or treat visual inspection / tenant confirmation as emergency safety clearance.
    """
    if not isinstance(repair_job, RepairJob):
        raise RepairVerificationDataError("repair_job must be a RepairJob instance.")

    evidence = _coerce_evidence(repair_evidence)
    confirmation = _coerce_tenant_confirmation(tenant_confirmation)

    if uploaded_images is None and image_service is not None:
        images_meta = image_service.get_job_images(repair_job.job_id)
    else:
        images_meta = _coerce_uploaded_images(uploaded_images)

    if visual_inspection is not None and not isinstance(visual_inspection, VisualInspectionResult):
        raise RepairVerificationInputError(
            "visual_inspection must be a VisualInspectionResult instance."
        )

    _validate_source_consistency(
        repair_job, evidence, images_meta, visual_inspection, workflow_state
    )

    resolved_inspection: Optional[VisualInspectionResult] = visual_inspection
    inspection_error: Optional[str] = None
    inspection_performed = visual_inspection is not None

    if resolved_inspection is None and images_meta and (
        run_visual_inspection or visual_inspection_service is not None
    ):
        if image_service is None:
            inspection_error = "image_service is required to load uploaded image bytes for visual inspection."
        else:
            vision_svc = (
                visual_inspection_service
                if visual_inspection_service is not None
                else VisualInspectionService()
            )
            try:
                resolved_inspection = vision_svc.inspect_job_uploads(
                    repair_job,
                    images_meta,
                    image_service=image_service,
                    complaint_description=complaint_text,
                    repair_description=evidence.repair_description if evidence else None,
                )
                inspection_performed = True
            except (VisualInspectionError, ImageStorageError) as exc:
                inspection_error = str(exc)
                resolved_inspection = None
                inspection_performed = False
            except Exception as exc:
                inspection_error = str(exc)
                resolved_inspection = None
                inspection_performed = False

    has_after_image = any(img.role == "after" for img in images_meta)
    has_evidence = (evidence is not None) or has_after_image or (resolved_inspection is not None)

    (
        verification_status,
        verified,
        follow_up_required,
        manual_review_required,
        review_reason,
        summary,
    ) = _determine_verification_outcome(
        has_evidence,
        confirmation,
        visual_inspection=resolved_inspection,
        visual_inspection_error=inspection_error,
    )

    if repair_job.is_emergency or repair_job.severity == "critical":
        summary = (
            f"{summary} {repair_job.tier}: Immediate safety guidance and emergency escalation "
            "remain active; repair verification does not constitute emergency safety clearance."
        )

    return RepairVerificationResult(
        job_id=repair_job.job_id,
        complaint_id=repair_job.complaint_id,
        property_id=repair_job.property_id,
        referenced_technician_id=repair_job.referenced_technician_id,
        repair_job_status=repair_job.status,
        tier=repair_job.tier,
        is_emergency=repair_job.is_emergency,
        emergency_escalation_required=repair_job.emergency_escalation_required,
        immediate_safety_guidance=repair_job.immediate_safety_guidance,
        evidence_provided=has_evidence,
        repair_evidence=evidence,
        uploaded_images=images_meta,
        visual_inspection_performed=inspection_performed,
        visual_inspection=resolved_inspection,
        visual_inspection_error=inspection_error,
        tenant_confirmation=confirmation,
        verification_status=verification_status,
        verified=verified,
        follow_up_required=follow_up_required,
        manual_review_required=manual_review_required,
        review_reason=review_reason,
        verification_summary=summary,
    )
