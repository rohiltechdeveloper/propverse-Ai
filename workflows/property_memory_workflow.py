"""In-memory Digital Property Passport / Property Memory workflow for PROPVERSE AI.

Note: Property memory in this module is strictly in-memory and deterministic; it is not
persisted across application restarts and does not mutate upstream workflow records.
"""

from collections import defaultdict
import re
from typing import Any, Literal, Mapping, Optional, Sequence

from pydantic import BaseModel, ConfigDict, Field

from schemas.complaint_schema import ComplaintAnalysis, IssueType, SeverityLevel
from schemas.emergency_schema import EmergencyAssessment
from schemas.technician_schema import TechnicianRecommendation
from schemas.workflow_schema import (
    PropertyIsolationError,
    PropertyMemoryDataError,
    PropertyMemoryError,
)
from workflows.approval_workflow import ApprovalStatus, OwnerApprovalWorkflowResult
from workflows.repair_job_workflow import RepairJob, RepairJobStatus
from workflows.repair_verification_workflow import (
    RepairVerificationResult,
    TenantConfirmationStatus,
    VerificationStatus,
)


class RecurringIssueSummary(BaseModel):
    """Possible recurring issue identified across multiple records for one property."""

    model_config = ConfigDict(str_strip_whitespace=True)

    issue_type: IssueType
    required_skill: str = Field(..., min_length=1)
    occurrence_count: int = Field(..., ge=2)
    complaint_ids: list[str] = Field(..., min_length=2)
    matching_basis: str = Field(..., min_length=1)
    root_cause_confirmed: Literal[False] = False
    summary: str = Field(..., min_length=1)


class PropertyMaintenanceRecord(BaseModel):
    """Grounded maintenance history entry composed solely from supplied workflow outputs."""

    model_config = ConfigDict(str_strip_whitespace=True)

    complaint_id: str = Field(..., min_length=1)
    property_id: str = Field(..., min_length=1)
    complaint_text: Optional[str] = None
    complaint_analysis: Optional[ComplaintAnalysis] = None
    emergency_assessment: Optional[EmergencyAssessment] = None
    tier: str = Field(..., min_length=1)
    issue_type: IssueType
    severity: SeverityLevel
    required_skill: str = Field(..., min_length=1)
    is_emergency: bool
    emergency_escalation_required: bool
    immediate_safety_guidance: str = Field(..., min_length=1)
    safety_guidance_delayed: Literal[False] = False
    approval_status: Optional[ApprovalStatus] = None
    repair_job_id: Optional[str] = None
    repair_job_status: Optional[RepairJobStatus] = None
    referenced_technician_id: Optional[str] = None
    verification_status: Optional[VerificationStatus] = None
    evidence_references: list[str] = Field(default_factory=list)
    uploaded_image_ids: list[str] = Field(default_factory=list)
    visual_inspection_performed: bool = False
    visual_inspection_sufficiency: Optional[str] = None
    tenant_confirmation_status: Optional[TenantConfirmationStatus] = None
    recorded_at: Optional[str] = None


class PropertyPassport(BaseModel):
    """In-memory Digital Property Passport isolated by property_id."""

    model_config = ConfigDict(str_strip_whitespace=True)

    property_id: str = Field(..., min_length=1)
    records: list[PropertyMaintenanceRecord] = Field(default_factory=list)
    record_count: int = Field(default=0, ge=0)
    recurring_issues: list[RecurringIssueSummary] = Field(default_factory=list)
    in_memory_only: Literal[True] = True
    persisted: Literal[False] = False
    emergency_resolved_by_history: Literal[False] = False


def _normalize_skill_key(skill: str) -> str:
    """Normalize a required_skill label for deterministic recurring-issue grouping."""
    cleaned = re.sub(r"[\s\-/]+", "_", skill.strip().lower())
    return re.sub(r"_+", "_", cleaned).strip("_")


def _extract_analysis(workflow_state: Mapping[str, Any]) -> ComplaintAnalysis:
    raw = workflow_state.get("complaint_analysis")
    if isinstance(raw, ComplaintAnalysis):
        return raw
    if isinstance(raw, Mapping):
        try:
            return ComplaintAnalysis.model_validate(raw)
        except Exception as exc:
            raise PropertyMemoryDataError(f"Invalid complaint_analysis: {exc}") from exc
    raise PropertyMemoryDataError("workflow_state must contain a valid complaint_analysis.")


def _extract_assessment(workflow_state: Mapping[str, Any]) -> EmergencyAssessment:
    raw = workflow_state.get("emergency_assessment")
    if isinstance(raw, EmergencyAssessment):
        return raw
    if isinstance(raw, Mapping):
        try:
            return EmergencyAssessment.model_validate(raw)
        except Exception as exc:
            raise PropertyMemoryDataError(f"Invalid emergency_assessment: {exc}") from exc
    raise PropertyMemoryDataError("workflow_state must contain a valid emergency_assessment.")


def _derive_tier_label(assessment: EmergencyAssessment, final_result: Any) -> str:
    if isinstance(final_result, Mapping) and isinstance(final_result.get("tier"), str):
        tier_text = final_result["tier"].strip()
        if tier_text:
            return tier_text
    if assessment.is_emergency or assessment.severity == "critical":
        return "Tier 1 - Critical"
    if assessment.severity == "urgent":
        return "Tier 2 - Urgent"
    return "Tier 3 - Routine"


def _extract_first_technician_id(
    technicians: Optional[Sequence[TechnicianRecommendation | Mapping[str, Any]]],
) -> Optional[str]:
    if not technicians:
        return None
    if isinstance(technicians, (str, bytes, Mapping)) or not isinstance(technicians, Sequence):
        raise PropertyMemoryDataError("technician_recommendations must be a sequence when provided.")
    first = technicians[0]
    if isinstance(first, TechnicianRecommendation):
        return first.technician_id
    if isinstance(first, Mapping):
        validated = TechnicianRecommendation.model_validate(first)
        return validated.technician_id
    raise PropertyMemoryDataError(
        "Each technician recommendation must be a TechnicianRecommendation or mapping."
    )


def _validate_cross_object_consistency(
    target_property_id: str,
    complaint_id: str,
    workflow_property_id: str,
    *,
    approval_result: Optional[OwnerApprovalWorkflowResult],
    repair_job: Optional[RepairJob],
    verification_result: Optional[RepairVerificationResult],
) -> None:
    """Enforce property isolation and identifier consistency across supplied workflow objects."""
    if workflow_property_id != target_property_id:
        raise PropertyIsolationError(
            f"Property isolation violation: passport is for '{target_property_id}' "
            f"but workflow_state is for '{workflow_property_id}'."
        )

    if approval_result is not None:
        if not isinstance(approval_result, OwnerApprovalWorkflowResult):
            raise PropertyMemoryDataError(
                "approval_result must be an OwnerApprovalWorkflowResult instance."
            )
        if approval_result.property_id != target_property_id:
            raise PropertyIsolationError(
                f"Property isolation violation: approval_result is for '{approval_result.property_id}', "
                f"expected '{target_property_id}'."
            )
        if approval_result.complaint_id != complaint_id:
            raise PropertyMemoryDataError(
                f"Inconsistent complaint_id: workflow_state has '{complaint_id}' "
                f"but approval_result has '{approval_result.complaint_id}'."
            )

    if repair_job is not None:
        if not isinstance(repair_job, RepairJob):
            raise PropertyMemoryDataError("repair_job must be a RepairJob instance.")
        if repair_job.property_id != target_property_id:
            raise PropertyIsolationError(
                f"Property isolation violation: repair_job is for '{repair_job.property_id}', "
                f"expected '{target_property_id}'."
            )
        if repair_job.complaint_id != complaint_id:
            raise PropertyMemoryDataError(
                f"Inconsistent complaint_id: workflow_state has '{complaint_id}' "
                f"but repair_job has '{repair_job.complaint_id}'."
            )

    if verification_result is not None:
        if not isinstance(verification_result, RepairVerificationResult):
            raise PropertyMemoryDataError(
                "verification_result must be a RepairVerificationResult instance."
            )
        if verification_result.property_id != target_property_id:
            raise PropertyIsolationError(
                f"Property isolation violation: verification_result is for "
                f"'{verification_result.property_id}', expected '{target_property_id}'."
            )
        if verification_result.complaint_id != complaint_id:
            raise PropertyMemoryDataError(
                f"Inconsistent complaint_id: workflow_state has '{complaint_id}' "
                f"but verification_result has '{verification_result.complaint_id}'."
            )
        if repair_job is not None and verification_result.job_id != repair_job.job_id:
            raise PropertyMemoryDataError(
                f"Inconsistent job_id: repair_job has '{repair_job.job_id}' "
                f"but verification_result has '{verification_result.job_id}'."
            )


def _compute_recurring_issues(
    records: Sequence[PropertyMaintenanceRecord],
    *,
    min_occurrences: int = 2,
) -> list[RecurringIssueSummary]:
    """Deterministically group records by (issue_type, normalized required_skill)."""
    if min_occurrences < 2:
        raise PropertyMemoryDataError("min_occurrences must be at least 2.")

    grouped: dict[tuple[IssueType, str], list[PropertyMaintenanceRecord]] = defaultdict(list)
    for rec in records:
        key = (rec.issue_type, _normalize_skill_key(rec.required_skill))
        grouped[key].append(rec)

    summaries: list[RecurringIssueSummary] = []
    for (issue_type, skill_key), items in sorted(grouped.items()):
        distinct_complaint_ids: list[str] = []
        seen_ids: set[str] = set()
        for item in items:
            if item.complaint_id not in seen_ids:
                seen_ids.add(item.complaint_id)
                distinct_complaint_ids.append(item.complaint_id)

        if len(distinct_complaint_ids) < min_occurrences:
            continue

        representative_skill = items[0].required_skill
        count = len(distinct_complaint_ids)
        summaries.append(
            RecurringIssueSummary(
                issue_type=issue_type,
                required_skill=representative_skill,
                occurrence_count=count,
                complaint_ids=distinct_complaint_ids,
                matching_basis=(
                    "Grouped by matching issue_type and normalized required_skill across "
                    f"at least {min_occurrences} distinct complaint records."
                ),
                summary=(
                    f"Possible recurring {issue_type} issue (required_skill={representative_skill}) "
                    f"observed across {count} complaints ({', '.join(distinct_complaint_ids)}). "
                    "Root cause is not confirmed from complaint history alone."
                ),
            )
        )

    return summaries


def create_property_passport(property_id: str) -> PropertyPassport:
    """Create an empty in-memory PropertyPassport for the supplied property_id."""
    if not isinstance(property_id, str) or not property_id.strip():
        raise PropertyMemoryDataError("property_id must be a non-empty string.")

    return PropertyPassport(property_id=property_id.strip())


def add_maintenance_record(
    passport: PropertyPassport,
    workflow_state: Mapping[str, Any],
    *,
    approval_result: Optional[OwnerApprovalWorkflowResult] = None,
    repair_job: Optional[RepairJob] = None,
    verification_result: Optional[RepairVerificationResult] = None,
    technician_recommendations: Optional[
        Sequence[TechnicianRecommendation | Mapping[str, Any]]
    ] = None,
    recorded_at: Optional[str] = None,
) -> PropertyPassport:
    """Add a grounded PropertyMaintenanceRecord to an isolated PropertyPassport.

    Does not mutate existing workflow objects, trigger notifications, dispatch technicians,
    or persist records outside process memory.
    """
    if not isinstance(passport, PropertyPassport):
        raise PropertyMemoryDataError("passport must be a PropertyPassport instance.")
    if not isinstance(workflow_state, Mapping):
        raise PropertyMemoryDataError("workflow_state must be a mapping.")

    complaint_id = str(workflow_state.get("complaint_id", "")).strip()
    wf_property_id = str(workflow_state.get("property_id", "")).strip()
    if not complaint_id or not wf_property_id:
        raise PropertyMemoryDataError(
            "workflow_state must contain non-empty complaint_id and property_id."
        )

    _validate_cross_object_consistency(
        passport.property_id,
        complaint_id,
        wf_property_id,
        approval_result=approval_result,
        repair_job=repair_job,
        verification_result=verification_result,
    )

    analysis = _extract_analysis(workflow_state)
    assessment = _extract_assessment(workflow_state)
    tier = _derive_tier_label(assessment, workflow_state.get("final_result"))
    escalation_required = bool(
        assessment.is_emergency
        or assessment.escalation_required
        or assessment.severity == "critical"
    )

    raw_text = workflow_state.get("complaint_text")
    complaint_text = str(raw_text).strip() if raw_text is not None and str(raw_text).strip() else None

    approval_status: Optional[ApprovalStatus] = (
        approval_result.approval_status
        if approval_result is not None
        else (repair_job.approval_status if repair_job is not None else None)
    )
    repair_job_id = (
        repair_job.job_id
        if repair_job is not None
        else (verification_result.job_id if verification_result is not None else None)
    )
    repair_job_status = (
        repair_job.status
        if repair_job is not None
        else (verification_result.repair_job_status if verification_result is not None else None)
    )

    referenced_tech_id = (
        verification_result.referenced_technician_id
        if verification_result is not None and verification_result.referenced_technician_id
        else (
            repair_job.referenced_technician_id
            if repair_job is not None and repair_job.referenced_technician_id
            else (
                _extract_first_technician_id(technician_recommendations)
                or (
                    _extract_first_technician_id(approval_result.recommended_technicians)
                    if approval_result is not None
                    else None
                )
                or _extract_first_technician_id(workflow_state.get("technician_recommendations"))
            )
        )
    )

    verification_status: Optional[VerificationStatus] = (
        verification_result.verification_status if verification_result is not None else None
    )
    evidence_refs: list[str] = (
        list(verification_result.repair_evidence.evidence_references)
        if verification_result is not None and verification_result.repair_evidence is not None
        else []
    )
    if verification_result is not None and verification_result.uploaded_images:
        for img in verification_result.uploaded_images:
            if img.storage_key not in evidence_refs:
                evidence_refs.append(img.storage_key)
    uploaded_img_ids: list[str] = (
        [img.image_id for img in verification_result.uploaded_images]
        if verification_result is not None and verification_result.uploaded_images
        else []
    )
    vis_performed = bool(
        verification_result.visual_inspection_performed
        if verification_result is not None
        else False
    )
    vis_sufficiency = (
        verification_result.visual_inspection.evidence_sufficiency
        if verification_result is not None and verification_result.visual_inspection is not None
        else None
    )
    tenant_conf_status: Optional[TenantConfirmationStatus] = (
        verification_result.tenant_confirmation.status
        if verification_result is not None
        else None
    )
    cleaned_recorded_at = (
        recorded_at.strip() if isinstance(recorded_at, str) and recorded_at.strip() else None
    )

    record = PropertyMaintenanceRecord(
        complaint_id=complaint_id,
        property_id=passport.property_id,
        complaint_text=complaint_text,
        complaint_analysis=analysis,
        emergency_assessment=assessment,
        tier=tier,
        issue_type=analysis.issue_type,
        severity=assessment.severity,
        required_skill=analysis.required_skill,
        is_emergency=assessment.is_emergency,
        emergency_escalation_required=escalation_required,
        immediate_safety_guidance=assessment.immediate_safety_guidance,
        approval_status=approval_status,
        repair_job_id=repair_job_id,
        repair_job_status=repair_job_status,
        referenced_technician_id=referenced_tech_id,
        verification_status=verification_status,
        evidence_references=evidence_refs,
        uploaded_image_ids=uploaded_img_ids,
        visual_inspection_performed=vis_performed,
        visual_inspection_sufficiency=vis_sufficiency,
        tenant_confirmation_status=tenant_conf_status,
        recorded_at=cleaned_recorded_at,
    )

    updated_records = [*passport.records, record]
    updated_recurring = _compute_recurring_issues(updated_records)

    return passport.model_copy(
        update={
            "records": updated_records,
            "record_count": len(updated_records),
            "recurring_issues": updated_recurring,
        }
    )


def get_property_history(
    passport: PropertyPassport,
    *,
    property_id: Optional[str] = None,
    issue_type: Optional[IssueType] = None,
) -> list[PropertyMaintenanceRecord]:
    """Return isolated maintenance history records for the requested property."""
    if not isinstance(passport, PropertyPassport):
        raise PropertyMemoryDataError("passport must be a PropertyPassport instance.")

    if property_id is not None:
        cleaned_id = str(property_id).strip()
        if not cleaned_id or cleaned_id != passport.property_id:
            raise PropertyIsolationError(
                f"Property isolation violation: requested history for '{property_id}' "
                f"from passport '{passport.property_id}'."
            )

    records = [rec for rec in passport.records if rec.property_id == passport.property_id]
    if issue_type is not None:
        records = [rec for rec in records if rec.issue_type == issue_type]
    return records


def find_recurring_issues(
    passport: PropertyPassport,
    *,
    min_occurrences: int = 2,
) -> list[RecurringIssueSummary]:
    """Identify possible recurring issues supported by multiple records in a passport."""
    if not isinstance(passport, PropertyPassport):
        raise PropertyMemoryDataError("passport must be a PropertyPassport instance.")
    return _compute_recurring_issues(passport.records, min_occurrences=min_occurrences)


def build_property_history_context(
    passport: PropertyPassport,
    *,
    property_id: Optional[str] = None,
) -> dict[str, Any]:
    """Build grounded property history context compatible with WorkflowState.property_memory."""
    history = get_property_history(passport, property_id=property_id)
    recurring = find_recurring_issues(passport)

    return {
        "property_id": passport.property_id,
        "record_count": len(history),
        "recent_complaints": [
            {
                "complaint_id": rec.complaint_id,
                "issue_type": rec.issue_type,
                "severity": rec.severity,
                "tier": rec.tier,
                "required_skill": rec.required_skill,
                "is_emergency": rec.is_emergency,
                "repair_job_status": rec.repair_job_status,
                "verification_status": rec.verification_status,
                "tenant_confirmation_status": rec.tenant_confirmation_status,
                "recorded_at": rec.recorded_at,
            }
            for rec in history
        ],
        "recurring_issues": [item.model_dump() for item in recurring],
        "has_prior_emergencies": any(rec.is_emergency for rec in history),
        "in_memory_only": True,
        "emergency_resolved_by_history": False,
    }
