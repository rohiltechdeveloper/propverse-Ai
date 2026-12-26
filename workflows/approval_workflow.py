"""Offline prototype for owner/manager alert formatting and approval state payloads.

NOTE: Persistent owner notifications, tenant/owner approvals, and repair authorization
in production belong to the FastAPI backend (`propverse-ai-backend`).
"""

from typing import Any, Literal, Mapping, Optional, Sequence

from pydantic import BaseModel, ConfigDict, Field

from schemas.complaint_schema import ComplaintAnalysis, IssueType, SeverityLevel
from schemas.emergency_schema import EmergencyAssessment
from schemas.technician_schema import TechnicianRecommendation

AlertStatus = Literal["alert_prepared", "missing_contact"]
ApprovalDecisionInput = Literal["pending", "approved", "rejected"]
ApprovalStatus = Literal["approval_pending", "approval_granted", "approval_rejected"]

_DECISION_TO_STATUS: dict[ApprovalDecisionInput, ApprovalStatus] = {
    "pending": "approval_pending",
    "approved": "approval_granted",
    "rejected": "approval_rejected",
}

_CONTACT_CHANNEL_KEYS = ("email", "phone", "whatsapp", "contact", "contact_info")


class OwnerAlert(BaseModel):
    """Structured, grounded alert payload prepared for an owner or property manager."""

    model_config = ConfigDict(str_strip_whitespace=True)

    complaint_id: str = Field(..., min_length=1)
    property_id: str = Field(..., min_length=1)
    tier: str = Field(..., min_length=1)
    issue_type: IssueType
    severity: SeverityLevel
    is_emergency: bool
    emergency_escalation_required: bool
    immediate_safety_guidance: str = Field(..., min_length=1)
    summary: str = Field(..., min_length=1)
    recommended_technicians: list[TechnicianRecommendation] = Field(default_factory=list)
    recipient_name: Optional[str] = None
    recipient_role: Optional[str] = None
    supplied_channels: list[str] = Field(default_factory=list)
    contact_channel_available: bool
    alert_status: AlertStatus
    alert_note: str = Field(..., min_length=1)
    notification_dispatched: Literal[False] = False


class OwnerApprovalWorkflowResult(BaseModel):
    """Structured result combining alert status, explicit approval state, and safety status."""

    model_config = ConfigDict(str_strip_whitespace=True)

    complaint_id: str = Field(..., min_length=1)
    property_id: str = Field(..., min_length=1)
    tier: str = Field(..., min_length=1)
    alert: OwnerAlert
    alert_status: AlertStatus
    approval_decision: ApprovalDecisionInput
    approval_status: ApprovalStatus
    auto_approved: Literal[False] = False
    emergency_escalation_required: bool
    immediate_safety_guidance: str = Field(..., min_length=1)
    safety_guidance_delayed: Literal[False] = False
    owner_manager_notification_required: bool
    recommended_technicians: list[TechnicianRecommendation] = Field(default_factory=list)
    next_step_summary: str = Field(..., min_length=1)
    notification_dispatched: Literal[False] = False
    technician_dispatched: Literal[False] = False


def _coerce_complaint_analysis(raw: Any) -> ComplaintAnalysis:
    """Validate ComplaintAnalysis from workflow state without inventing fields."""
    if isinstance(raw, ComplaintAnalysis):
        return raw
    if isinstance(raw, Mapping):
        return ComplaintAnalysis.model_validate(raw)
    raise ValueError("workflow_state must contain a valid complaint_analysis.")


def _coerce_emergency_assessment(raw: Any) -> EmergencyAssessment:
    """Validate EmergencyAssessment from workflow state without inventing fields."""
    if isinstance(raw, EmergencyAssessment):
        return raw
    if isinstance(raw, Mapping):
        return EmergencyAssessment.model_validate(raw)
    raise ValueError("workflow_state must contain a valid emergency_assessment.")


def _coerce_technicians(
    technicians: Optional[Sequence[TechnicianRecommendation | Mapping[str, Any]]],
) -> list[TechnicianRecommendation]:
    """Validate supplied technician recommendations without fabricating records."""
    if technicians is None:
        return []
    if isinstance(technicians, (str, bytes, Mapping)) or not isinstance(technicians, Sequence):
        raise ValueError("technician_recommendations must be a sequence when provided.")

    validated: list[TechnicianRecommendation] = []
    for item in technicians:
        if isinstance(item, TechnicianRecommendation):
            validated.append(item)
        elif isinstance(item, Mapping):
            validated.append(TechnicianRecommendation.model_validate(item))
        else:
            raise ValueError(
                "Each technician recommendation must be a TechnicianRecommendation or mapping."
            )
    return validated


def _derive_tier_label(assessment: EmergencyAssessment, final_result: Any) -> str:
    """Resolve the PROPVERSE AI tier label while preserving EmergencyAssessment tiers."""
    if isinstance(final_result, Mapping) and isinstance(final_result.get("tier"), str):
        tier_text = final_result["tier"].strip()
        if tier_text:
            return tier_text

    if assessment.is_emergency or assessment.severity == "critical":
        return "Tier 1 - Critical"
    if assessment.severity == "urgent":
        return "Tier 2 - Urgent"
    return "Tier 3 - Routine"


def _parse_owner_contact(
    owner_contact: Optional[Mapping[str, Any]],
) -> tuple[Optional[str], Optional[str], list[str], bool]:
    """Extract supplied owner/manager contact details without inventing missing values."""
    if owner_contact is None:
        return None, None, [], False
    if not isinstance(owner_contact, Mapping):
        raise ValueError("owner_contact must be a mapping when provided.")

    raw_name = owner_contact.get("name")
    recipient_name = str(raw_name).strip() if raw_name is not None and str(raw_name).strip() else None

    raw_role = owner_contact.get("role")
    recipient_role = str(raw_role).strip() if raw_role is not None and str(raw_role).strip() else None

    supplied_channels = [
        key
        for key in _CONTACT_CHANNEL_KEYS
        if owner_contact.get(key) is not None and str(owner_contact.get(key)).strip()
    ]
    return recipient_name, recipient_role, supplied_channels, bool(supplied_channels)


def _normalize_approval_decision(
    approval_decision: Optional[str],
) -> ApprovalDecisionInput:
    """Validate explicit approval decision input; default None to 'pending'."""
    if approval_decision is None:
        return "pending"
    if not isinstance(approval_decision, str):
        raise ValueError(
            "Invalid approval_decision: expected 'pending', 'approved', or 'rejected'."
        )

    normalized = approval_decision.strip().lower()
    if normalized not in _DECISION_TO_STATUS:
        raise ValueError(
            f"Invalid approval_decision '{approval_decision}'. "
            "Allowed values are 'pending', 'approved', or 'rejected'."
        )
    return normalized  # type: ignore[return-value]


def prepare_owner_alert(
    workflow_state: Mapping[str, Any],
    technician_recommendations: Optional[
        Sequence[TechnicianRecommendation | Mapping[str, Any]]
    ] = None,
    *,
    owner_contact: Optional[Mapping[str, Any]] = None,
) -> OwnerAlert:
    """Prepare a grounded owner/manager alert record from workflow outputs.

    Args:
        workflow_state: Output state from run_complaint_workflow (or equivalent mapping).
        technician_recommendations: Optional matched technicians from match_technicians.
        owner_contact: Optional mapping with owner/manager contact channels.

    Returns:
        Structured OwnerAlert indicating whether the alert is prepared or missing contact.
    """
    if not isinstance(workflow_state, Mapping):
        raise ValueError("workflow_state must be a mapping.")

    complaint_id = str(workflow_state.get("complaint_id", "")).strip()
    property_id = str(workflow_state.get("property_id", "")).strip()
    if not complaint_id or not property_id:
        raise ValueError("workflow_state must contain non-empty complaint_id and property_id.")

    analysis = _coerce_complaint_analysis(workflow_state.get("complaint_analysis"))
    assessment = _coerce_emergency_assessment(workflow_state.get("emergency_assessment"))

    raw_techs = (
        technician_recommendations
        if technician_recommendations is not None
        else workflow_state.get("technician_recommendations")
    )
    validated_techs = _coerce_technicians(raw_techs)

    final_result = workflow_state.get("final_result")
    tier = _derive_tier_label(assessment, final_result)
    escalation_required = bool(
        assessment.is_emergency
        or assessment.escalation_required
        or assessment.severity == "critical"
    )

    recipient_name, recipient_role, supplied_channels, has_contact = _parse_owner_contact(
        owner_contact
    )

    if has_contact:
        alert_status: AlertStatus = "alert_prepared"
        target_label = recipient_name or recipient_role or "owner/manager"
        alert_note = (
            f"Alert prepared for {target_label} via {', '.join(supplied_channels)} "
            "(not sent; offline record only)."
        )
    else:
        alert_status = "missing_contact"
        alert_note = (
            "Alert could not be addressed or sent because owner/manager contact details "
            "were not supplied."
        )

    tech_count = len(validated_techs)
    summary = (
        f"[{tier}] Property {property_id}, Complaint {complaint_id}: "
        f"issue_type={analysis.issue_type}, severity={assessment.severity}, "
        f"required_skill={analysis.required_skill}, "
        f"recommended_technicians={tech_count}."
    )

    return OwnerAlert(
        complaint_id=complaint_id,
        property_id=property_id,
        tier=tier,
        issue_type=analysis.issue_type,
        severity=assessment.severity,
        is_emergency=assessment.is_emergency,
        emergency_escalation_required=escalation_required,
        immediate_safety_guidance=assessment.immediate_safety_guidance,
        summary=summary,
        recommended_technicians=validated_techs,
        recipient_name=recipient_name,
        recipient_role=recipient_role,
        supplied_channels=supplied_channels,
        contact_channel_available=has_contact,
        alert_status=alert_status,
        alert_note=alert_note,
    )


def run_owner_approval_workflow(
    workflow_state: Mapping[str, Any],
    technician_recommendations: Optional[
        Sequence[TechnicianRecommendation | Mapping[str, Any]]
    ] = None,
    *,
    owner_contact: Optional[Mapping[str, Any]] = None,
    approval_decision: Optional[str] = None,
) -> OwnerApprovalWorkflowResult:
    """Coordinate owner/manager alert preparation and explicit repair approval state.

    Args:
        workflow_state: Output state from run_complaint_workflow (or equivalent mapping).
        technician_recommendations: Optional matched technicians from match_technicians.
        owner_contact: Optional owner/manager contact mapping.
        approval_decision: Optional explicit decision ('pending', 'approved', or 'rejected').
            Defaults to 'pending'; repairs are never automatically approved.

    Returns:
        Structured OwnerApprovalWorkflowResult preserving Tier 1 safety guidance and
        explicit approval state without sending notifications or dispatching technicians.
    """
    alert = prepare_owner_alert(
        workflow_state,
        technician_recommendations,
        owner_contact=owner_contact,
    )
    decision = _normalize_approval_decision(approval_decision)
    approval_status = _DECISION_TO_STATUS[decision]

    is_tier1_critical = alert.is_emergency or alert.severity == "critical"
    # Owner/manager notification is required across all three triage tiers (Tier 1, Tier 2, Tier 3).
    notification_required = True

    if is_tier1_critical:
        next_step_summary = (
            f"{alert.tier}: Immediate safety guidance and emergency escalation remain active "
            f"without waiting for approval (alert_status={alert.alert_status}, "
            f"approval_status={approval_status}). No real notification or technician dispatch performed."
        )
    elif approval_status == "approval_granted":
        next_step_summary = (
            f"{alert.tier}: Explicit approval granted (alert_status={alert.alert_status}). "
            "Ready for future scheduling/dispatch phase; no technician dispatched in this step."
        )
    elif approval_status == "approval_rejected":
        next_step_summary = (
            f"{alert.tier}: Repair approval rejected (alert_status={alert.alert_status}). "
            "Do not proceed with repair dispatch."
        )
    else:
        next_step_summary = (
            f"{alert.tier}: Awaiting explicit owner/manager approval "
            f"(alert_status={alert.alert_status}, approval_status={approval_status}). "
            "No notification sent and no technician dispatched."
        )

    return OwnerApprovalWorkflowResult(
        complaint_id=alert.complaint_id,
        property_id=alert.property_id,
        tier=alert.tier,
        alert=alert,
        alert_status=alert.alert_status,
        approval_decision=decision,
        approval_status=approval_status,
        emergency_escalation_required=alert.emergency_escalation_required,
        immediate_safety_guidance=alert.immediate_safety_guidance,
        owner_manager_notification_required=notification_required,
        recommended_technicians=alert.recommended_technicians,
        next_step_summary=next_step_summary,
    )
