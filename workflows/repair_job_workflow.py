"""Offline prototype for in-memory repair job status tracking in PROPVERSE AI.

NOTE: Production repair lifecycle persistence and authorization belong to the
FastAPI backend (`propverse-ai-backend`). This module is preserved for local
AI-workflow unit tests only.
"""

from typing import Any, Literal, Mapping, Optional, Sequence

from pydantic import BaseModel, ConfigDict, Field

from schemas.complaint_schema import ComplaintAnalysis, IssueType, SeverityLevel
from schemas.emergency_schema import EmergencyAssessment
from schemas.technician_schema import TechnicianRecommendation
from workflows.approval_workflow import ApprovalStatus, OwnerApprovalWorkflowResult

RepairJobStatus = Literal[
    "approval_pending",
    "approval_rejected",
    "approved",
    "scheduled",
    "in_progress",
    "completed",
    "cancelled",
]

AssignmentStatus = Literal[
    "unassigned",
    "offer_pending",
    "assigned_confirmed",
    "dispatch_failed",
    "no_technician_available",
    "cancelled",
    "completed",
]

ALLOWED_TRANSITIONS: dict[RepairJobStatus, frozenset[RepairJobStatus]] = {
    "approval_pending": frozenset({"approved", "approval_rejected"}),
    "approval_rejected": frozenset(),
    "approved": frozenset({"scheduled", "cancelled"}),
    "scheduled": frozenset({"in_progress", "cancelled"}),
    "in_progress": frozenset({"completed", "cancelled"}),
    "completed": frozenset(),
    "cancelled": frozenset(),
}

TERMINAL_STATUSES: frozenset[RepairJobStatus] = frozenset(
    status for status, targets in ALLOWED_TRANSITIONS.items() if not targets
)

_APPROVAL_STATUS_TO_JOB_STATUS: dict[ApprovalStatus, RepairJobStatus] = {
    "approval_pending": "approval_pending",
    "approval_granted": "approved",
    "approval_rejected": "approval_rejected",
}


class RepairJobWorkflowError(Exception):
    """Base exception for errors in the repair job status workflow."""


class RepairJobDataError(RepairJobWorkflowError):
    """Raised when required source workflow data is missing or inconsistent."""


class RepairJobTransitionError(RepairJobWorkflowError):
    """Raised when a requested repair job status transition is invalid."""


class RepairJobStatusEvent(BaseModel):
    """Immutable audit entry for an explicit repair job status state."""

    model_config = ConfigDict(str_strip_whitespace=True)

    status: RepairJobStatus
    previous_status: Optional[RepairJobStatus] = None
    approval_status: ApprovalStatus
    note: str = Field(..., min_length=1)


class RepairJob(BaseModel):
    """Structured, grounded repair job record without dispatch or persistence."""

    model_config = ConfigDict(str_strip_whitespace=True)

    job_id: str = Field(..., min_length=1)
    complaint_id: str = Field(..., min_length=1)
    property_id: str = Field(..., min_length=1)
    tier: str = Field(..., min_length=1)
    issue_type: IssueType
    severity: SeverityLevel
    required_skill: str = Field(..., min_length=1)
    is_emergency: bool
    emergency_escalation_required: bool
    immediate_safety_guidance: str = Field(..., min_length=1)
    safety_guidance_delayed: Literal[False] = False
    approval_status: ApprovalStatus
    status: RepairJobStatus
    recommended_technicians: list[TechnicianRecommendation] = Field(default_factory=list)
    referenced_technician_id: Optional[str] = None
    assignment_status: AssignmentStatus = "unassigned"
    status_history: list[RepairJobStatusEvent] = Field(default_factory=list)
    notification_dispatched: bool = False
    technician_dispatched: bool = False
    persisted: Literal[False] = False


def _extract_required_analysis(workflow_state: Mapping[str, Any]) -> ComplaintAnalysis:
    raw = workflow_state.get("complaint_analysis")
    if isinstance(raw, ComplaintAnalysis):
        return raw
    if isinstance(raw, Mapping):
        try:
            return ComplaintAnalysis.model_validate(raw)
        except Exception as exc:
            raise RepairJobDataError(f"Invalid complaint_analysis in workflow_state: {exc}") from exc
    raise RepairJobDataError("workflow_state must contain a valid complaint_analysis.")


def _extract_required_assessment(workflow_state: Mapping[str, Any]) -> EmergencyAssessment:
    raw = workflow_state.get("emergency_assessment")
    if isinstance(raw, EmergencyAssessment):
        return raw
    if isinstance(raw, Mapping):
        try:
            return EmergencyAssessment.model_validate(raw)
        except Exception as exc:
            raise RepairJobDataError(f"Invalid emergency_assessment in workflow_state: {exc}") from exc
    raise RepairJobDataError("workflow_state must contain a valid emergency_assessment.")


def _extract_technicians(
    technicians: Optional[Sequence[TechnicianRecommendation | Mapping[str, Any]]],
) -> list[TechnicianRecommendation]:
    if technicians is None:
        return []
    if isinstance(technicians, (str, bytes, Mapping)) or not isinstance(technicians, Sequence):
        raise RepairJobDataError("technician_recommendations must be a sequence when provided.")

    validated: list[TechnicianRecommendation] = []
    for item in technicians:
        if isinstance(item, TechnicianRecommendation):
            validated.append(item)
        elif isinstance(item, Mapping):
            try:
                validated.append(TechnicianRecommendation.model_validate(item))
            except Exception as exc:
                raise RepairJobDataError(f"Invalid technician recommendation: {exc}") from exc
        else:
            raise RepairJobDataError(
                "Each technician recommendation must be a TechnicianRecommendation or mapping."
            )
    return validated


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


def _validate_target_status(target_status: Any) -> RepairJobStatus:
    if not isinstance(target_status, str) or not target_status.strip():
        raise RepairJobTransitionError("target_status must be a non-empty string.")
    normalized = target_status.strip().lower()
    if normalized not in ALLOWED_TRANSITIONS:
        raise RepairJobTransitionError(
            f"Unknown repair job status '{target_status}'. "
            f"Allowed statuses: {', '.join(sorted(ALLOWED_TRANSITIONS))}."
        )
    return normalized  # type: ignore[return-value]


def create_repair_job(
    workflow_state: Mapping[str, Any],
    *,
    approval_result: Optional[OwnerApprovalWorkflowResult] = None,
    technician_recommendations: Optional[
        Sequence[TechnicianRecommendation | Mapping[str, Any]]
    ] = None,
    selected_technician_id: Optional[str] = None,
    job_id: Optional[str] = None,
) -> RepairJob:
    """Create a grounded RepairJob record from workflow and Step 7 approval data.

    Args:
        workflow_state: Output state from run_complaint_workflow.
        approval_result: Optional explicit Step 7 OwnerApprovalWorkflowResult. When omitted,
            initial status defaults strictly to 'approval_pending' (never auto-approved).
        technician_recommendations: Optional candidate technicians (reference only; not dispatched).
        selected_technician_id: Optional ID referencing one of the recommended technicians.
        job_id: Optional explicit job identifier; defaults deterministically to 'JOB-<complaint_id>'.

    Returns:
        Validated RepairJob instance in its initial status.
    """
    if not isinstance(workflow_state, Mapping):
        raise RepairJobDataError("workflow_state must be a mapping.")

    complaint_id = str(workflow_state.get("complaint_id", "")).strip()
    property_id = str(workflow_state.get("property_id", "")).strip()
    if not complaint_id or not property_id:
        raise RepairJobDataError("workflow_state must contain non-empty complaint_id and property_id.")

    analysis = _extract_required_analysis(workflow_state)
    assessment = _extract_required_assessment(workflow_state)
    tier = _derive_tier_label(assessment, workflow_state.get("final_result"))
    escalation_required = bool(
        assessment.is_emergency
        or assessment.escalation_required
        or assessment.severity == "critical"
    )

    if approval_result is not None:
        if not isinstance(approval_result, OwnerApprovalWorkflowResult):
            raise RepairJobDataError(
                "approval_result must be an OwnerApprovalWorkflowResult instance."
            )
        if approval_result.complaint_id != complaint_id:
            raise RepairJobDataError(
                f"Inconsistent complaint_id: workflow_state has '{complaint_id}' "
                f"but approval_result has '{approval_result.complaint_id}'."
            )
        if approval_result.property_id != property_id:
            raise RepairJobDataError(
                f"Inconsistent property_id: workflow_state has '{property_id}' "
                f"but approval_result has '{approval_result.property_id}'."
            )
        if approval_result.tier != tier:
            raise RepairJobDataError(
                f"Inconsistent tier: workflow_state has '{tier}' "
                f"but approval_result has '{approval_result.tier}'."
            )
        approval_status: ApprovalStatus = approval_result.approval_status
    else:
        approval_status = "approval_pending"

    raw_techs = (
        technician_recommendations
        if technician_recommendations is not None
        else (
            approval_result.recommended_technicians
            if approval_result is not None and approval_result.recommended_technicians
            else workflow_state.get("technician_recommendations")
        )
    )
    validated_techs = _extract_technicians(raw_techs)

    referenced_tech_id: Optional[str] = None
    if selected_technician_id is not None:
        cleaned_selected = str(selected_technician_id).strip()
        known_ids = {tech.technician_id for tech in validated_techs}
        if not cleaned_selected or cleaned_selected not in known_ids:
            raise RepairJobDataError(
                f"selected_technician_id '{selected_technician_id}' is not present in "
                "supplied technician recommendations."
            )
        referenced_tech_id = cleaned_selected
    elif validated_techs:
        referenced_tech_id = validated_techs[0].technician_id

    resolved_job_id = str(job_id).strip() if job_id is not None else f"JOB-{complaint_id}"
    if not resolved_job_id:
        raise RepairJobDataError("job_id must be a non-empty string when provided.")

    initial_status = _APPROVAL_STATUS_TO_JOB_STATUS[approval_status]
    initial_note = (
        f"Job initialized with status '{initial_status}' from Step 7 approval_status "
        f"'{approval_status}' (reference only; no dispatch or persistence performed)."
    )

    return RepairJob(
        job_id=resolved_job_id,
        complaint_id=complaint_id,
        property_id=property_id,
        tier=tier,
        issue_type=analysis.issue_type,
        severity=assessment.severity,
        required_skill=analysis.required_skill,
        is_emergency=assessment.is_emergency,
        emergency_escalation_required=escalation_required,
        immediate_safety_guidance=assessment.immediate_safety_guidance,
        approval_status=approval_status,
        status=initial_status,
        recommended_technicians=validated_techs,
        referenced_technician_id=referenced_tech_id,
        status_history=[
            RepairJobStatusEvent(
                status=initial_status,
                previous_status=None,
                approval_status=approval_status,
                note=initial_note,
            )
        ],
    )


def transition_repair_job(
    job: RepairJob,
    target_status: str,
    *,
    approval_result: Optional[OwnerApprovalWorkflowResult] = None,
    status_note: Optional[str] = None,
) -> RepairJob:
    """Explicitly advance a RepairJob by one valid status transition.

    Args:
        job: Existing RepairJob record.
        target_status: Explicit next status to transition into.
        approval_result: Explicit Step 7 OwnerApprovalWorkflowResult required when
            transitioning out of 'approval_pending' to 'approved' or 'approval_rejected'.
        status_note: Optional grounded note for the transition audit entry.

    Returns:
        New RepairJob instance with updated status and appended status_history.

    Raises:
        RepairJobDataError: If job or approval_result source data is missing/inconsistent.
        RepairJobTransitionError: If the transition is invalid or lacks explicit approval.
    """
    if not isinstance(job, RepairJob):
        raise RepairJobDataError("job must be a RepairJob instance.")

    next_status = _validate_target_status(target_status)

    if job.status in TERMINAL_STATUSES:
        raise RepairJobTransitionError(
            f"Cannot transition repair job '{job.job_id}' from terminal status '{job.status}'."
        )

    allowed_targets = ALLOWED_TRANSITIONS[job.status]
    if next_status not in allowed_targets:
        raise RepairJobTransitionError(
            f"Invalid transition from '{job.status}' to '{next_status}'. "
            f"Allowed next statuses: {', '.join(sorted(allowed_targets))}."
        )

    updated_approval_status: ApprovalStatus = job.approval_status
    if job.status == "approval_pending":
        if approval_result is None:
            raise RepairJobTransitionError(
                f"Transition from 'approval_pending' to '{next_status}' requires an explicit "
                "Step 7 OwnerApprovalWorkflowResult."
            )
        if not isinstance(approval_result, OwnerApprovalWorkflowResult):
            raise RepairJobDataError(
                "approval_result must be an OwnerApprovalWorkflowResult instance."
            )
        if (
            approval_result.complaint_id != job.complaint_id
            or approval_result.property_id != job.property_id
        ):
            raise RepairJobDataError(
                "approval_result complaint_id/property_id does not match the repair job."
            )

        expected_approval: ApprovalStatus = (
            "approval_granted" if next_status == "approved" else "approval_rejected"
        )
        if approval_result.approval_status != expected_approval:
            raise RepairJobTransitionError(
                f"Cannot transition to '{next_status}' with Step 7 approval_status "
                f"'{approval_result.approval_status}'; expected '{expected_approval}'."
            )
        updated_approval_status = approval_result.approval_status

    note = (
        status_note.strip()
        if isinstance(status_note, str) and status_note.strip()
        else f"Explicit transition from '{job.status}' to '{next_status}' (no dispatch or notification)."
    )

    updated_history = [
        *job.status_history,
        RepairJobStatusEvent(
            status=next_status,
            previous_status=job.status,
            approval_status=updated_approval_status,
            note=note,
        ),
    ]

    return job.model_copy(
        update={
            "approval_status": updated_approval_status,
            "status": next_status,
            "status_history": updated_history,
        }
    )
