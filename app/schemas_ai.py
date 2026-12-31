"""Pydantic request and response schemas for AI triage endpoints."""

from datetime import date, datetime
from typing import Any, Literal, Optional

from pydantic import BaseModel, Field, field_validator

from app.constants import TIME_SLOTS


class ComplaintTriageIn(BaseModel):
    """Request payload for POST /api/ai/triage."""

    booking_id: Optional[int] = Field(default=None, ge=1)
    property_id: Optional[int] = Field(default=None, ge=1)
    unit_id: Optional[int] = Field(default=None, ge=1)
    complaint_text: str = Field(..., min_length=1, max_length=5000)
    title: Optional[str] = Field(default=None, max_length=200)
    address: Optional[str] = Field(default=None, max_length=300)
    scheduled_date: Optional[date] = None
    time_slot: Optional[str] = None

    @field_validator("complaint_text")
    @classmethod
    def validate_complaint_text(cls, value: str) -> str:
        cleaned = value.strip()
        if not cleaned:
            raise ValueError("complaint_text must not be empty or whitespace only.")
        return cleaned

    @field_validator("title", "address")
    @classmethod
    def normalize_optional_text(cls, value: Optional[str]) -> Optional[str]:
        if value is None:
            return None
        cleaned = value.strip()
        return cleaned or None

    @field_validator("time_slot")
    @classmethod
    def validate_time_slot(cls, value: Optional[str]) -> Optional[str]:
        if value is None:
            return None
        cleaned = value.strip().lower()
        if cleaned not in TIME_SLOTS:
            raise ValueError(f"time_slot must be one of: {', '.join(TIME_SLOTS)}")
        return cleaned


class ComplaintAnalysisOut(BaseModel):
    """Structured output mirroring Propverse AI ComplaintAnalysis."""

    issue_type: str
    severity: str
    required_skill: str
    safety_risk: bool
    confidence: float
    recommended_action: str
    affected_component: Optional[str] = None
    current_status: Optional[str] = None
    hazard_status: Optional[str] = None
    severity_degree: Optional[str] = None
    active_maintenance_condition: Optional[bool] = None
    damage_progression: Optional[bool] = None
    essential_service_impact: Optional[bool] = None
    immediate_safety_risk: Optional[bool] = None
    emergency_detected: Optional[bool] = None
    maintenance_urgency: Optional[str] = None
    recommended_response_window: Optional[str] = None
    electrical_exposure: Optional[str] = None
    fluid_condition: Optional[str] = None
    recommended_tier: Optional[str] = None
    reasoning: Optional[str] = None


class EmergencyAssessmentOut(BaseModel):
    """Structured output mirroring Propverse AI EmergencyAssessment."""

    is_emergency: bool
    emergency_type: Optional[str] = None
    severity: str
    immediate_safety_guidance: str
    escalation_required: bool
    confidence: float
    supporting_evidence: Optional[str] = None
    hazard_status: Optional[str] = None
    severity_degree: Optional[str] = None
    electrical_exposure: Optional[str] = None
    fluid_condition: Optional[str] = None
    recommended_response_window: Optional[str] = None
    reasoning: Optional[str] = None


class NotificationEventOut(BaseModel):
    """Persisted in-app notification / alert audit record."""

    event_id: str
    dedup_key: str
    event_type: str
    channel: Optional[str] = None
    recipient_role: str
    recipient_user_id: Optional[int] = None
    recipient_destination: Optional[str] = None
    subject: Optional[str] = None
    message: str
    metadata: Optional[dict[str, Any]] = None
    created_at: str
    external_delivery_sent: bool = False
    delivery_status: str
    error: Optional[str] = None


class JobOfferOut(BaseModel):
    """Targeted technician job offer record."""

    offer_id: str
    booking_id: int
    technician_id: int
    technician_name: Optional[str] = None
    status: Literal["offered", "accepted", "declined", "expired", "cancelled", "released"]
    tier: str
    offered_at: str
    expires_at: Optional[str] = None
    responded_at: Optional[str] = None
    response_reason: Optional[str] = None


class ManagementApprovalRecordOut(BaseModel):
    """Immutable decision-time snapshot for management approvals (Type A or Type B)."""

    booking_id: int
    property_id: Optional[int] = None
    approval_id: Optional[int] = None
    approved_by_user_id: int
    approved_by_role: Literal["owner", "manager"]
    management_authority_at_decision: Literal["owner", "manager"]
    decision: Literal["approved", "rejected"]
    decided_at: str
    comment: Optional[str] = None


class WorkflowStateOut(BaseModel):
    """Complete persisted Tier 1 / Tier 2 / Tier 3 workflow snapshot for a booking."""

    booking_id: int
    property_id: Optional[int] = None
    tier: Optional[str] = None
    processing_status: Literal["completed", "degraded_tier1", "ai_failed"]
    retryable: bool = False
    owner_notification_required: bool
    owner_notified: bool
    platform_emergency_alert_required: bool
    emergency_escalation_active: bool
    platform_alert_status: str
    platform_alert_recipient: Optional[str] = None
    tenant_approval_required: bool
    tenant_approval_status: Literal["not_required", "pending", "approved", "rejected"]
    tenant_approved_at: Optional[str] = None
    tenant_approval_note: Optional[str] = None
    owner_approval_required: bool
    owner_approval_status: Literal["not_required", "pending", "approved", "rejected"]
    owner_approved_at: Optional[str] = None
    owner_approval_note: Optional[str] = None
    management_authority: Optional[Literal["owner", "manager"]] = None
    authority_user_id: Optional[int] = None
    authority_role: Optional[Literal["owner", "manager"]] = None
    management_approval_required: bool = False
    management_approval_status: Literal["not_required", "pending", "approved", "rejected"] = "not_required"
    management_approved_by_user_id: Optional[int] = None
    management_approved_by_role: Optional[Literal["owner", "manager"]] = None
    management_authority_at_decision: Optional[Literal["owner", "manager"]] = None
    management_approved_at: Optional[str] = None
    management_approval_note: Optional[str] = None
    approval_history: list[ManagementApprovalRecordOut] = Field(default_factory=list)
    recommendation_status: str
    recommended_technician_ids: list[int] = Field(default_factory=list)
    no_technician_available: bool = False
    job_offer_status: str
    active_offer_id: Optional[str] = None
    active_offer_technician_id: Optional[int] = None
    offers: list[JobOfferOut] = Field(default_factory=list)
    technician_acceptance_status: Literal[
        "pending",
        "accepted",
        "declined",
        "expired",
        "no_technician_available",
    ]
    final_assignment_status: Literal[
        "unassigned",
        "emergency_dispatched_pending_acceptance",
        "assigned",
        "emergency_unassigned",
        "blocked_no_technician",
        "rejected",
        "cancelled",
    ]
    repair_authorized: bool = False
    emergency_handling_active: bool = False
    is_emergency: bool = False
    maintenance_urgency: Optional[str] = None
    recommended_response_window: Optional[str] = None
    contradiction_detected: bool = False
    uncertainty_detected: bool = False
    requires_human_review: bool = False
    ai_validation_status: Literal["validated", "needs_review", "failed"] = "validated"
    assigned_to: Optional[int] = None
    booking_status: str
    workflow_status: str
    notifications: list[NotificationEventOut] = Field(default_factory=list)


class WorkflowApprovalIn(BaseModel):
    """Tenant or owner approval payload."""

    decision: Literal["approved", "rejected"]
    note: Optional[str] = Field(default=None, max_length=500)

    @field_validator("note")
    @classmethod
    def normalize_note(cls, value: Optional[str]) -> Optional[str]:
        if value is None:
            return None
        cleaned = value.strip()
        return cleaned or None


class OfferRespondIn(BaseModel):
    """Targeted technician offer response payload."""

    decision: Literal["accept", "decline", "expire"]
    reason: Optional[str] = Field(default=None, max_length=500)

    @field_validator("reason")
    @classmethod
    def normalize_reason(cls, value: Optional[str]) -> Optional[str]:
        if value is None:
            return None
        cleaned = value.strip()
        return cleaned or None


class ComplaintTriageOut(BaseModel):
    """Response payload for POST /api/ai/triage."""

    processing_status: Literal["completed", "degraded_tier1", "ai_failed"]
    booking_id: int
    property_id: Optional[int] = None
    unit_id: Optional[int] = None
    raised_by: int
    service_type: str
    priority: str
    booking_status: str
    complaint_analysis: Optional[ComplaintAnalysisOut] = None
    emergency_assessment: Optional[EmergencyAssessmentOut] = None
    tier: Optional[str] = None
    is_emergency: bool = False
    maintenance_urgency: Optional[str] = None
    recommended_response_window: Optional[str] = None
    emergency_escalation_required: bool = False
    owner_manager_notification_required: bool = False
    technician_response_required: Optional[str] = None
    immediate_safety_guidance: Optional[str] = None
    recommended_next_step: Optional[str] = None
    safety_floor_applied: bool = False
    contradiction_detected: bool = False
    uncertainty_detected: bool = False
    requires_human_review: bool = False
    ai_validation_status: Literal["validated", "needs_review", "failed"] = "validated"
    persisted_in: str = "job_extras"
    error: Optional[str] = None
    retryable: bool = False
    workflow: Optional[WorkflowStateOut] = None


class TechnicianMatchIn(BaseModel):
    """Optional parameters for POST /api/ai/recommend-technicians/{booking_id}."""

    max_results: int = Field(default=3, ge=1, le=20)
    service_area: Optional[str] = Field(default=None, max_length=100)
    required_qualifications: Optional[list[str]] = None
    use_llm_reranking: bool = False

    @field_validator("service_area")
    @classmethod
    def normalize_service_area(cls, value: Optional[str]) -> Optional[str]:
        if value is None:
            return None
        cleaned = value.strip()
        return cleaned or None

    @field_validator("required_qualifications")
    @classmethod
    def normalize_qualifications(cls, values: Optional[list[str]]) -> Optional[list[str]]:
        if values is None:
            return None
        cleaned = [item.strip() for item in values if isinstance(item, str) and item.strip()]
        return cleaned or None


class TechnicianRecommendationOut(BaseModel):
    """Ranked technician recommendation returned without auto-assigning."""

    technician_id: int
    name: str
    skills: list[str]
    availability: Literal["available", "on_call", "busy", "unavailable"]
    rating: float
    review_count: int
    is_rated: bool
    service_area: Optional[str] = None
    qualifications: list[str] = Field(default_factory=list)
    estimated_arrival_minutes: Optional[int] = None
    recommendation_reason: str


class TechnicianMatchOut(BaseModel):
    """Response payload for POST /api/ai/recommend-technicians/{booking_id}."""

    booking_id: int
    property_id: Optional[int] = None
    required_skill: str
    tier: Optional[str] = None
    triage_source: Literal["ai_triage", "booking_fallback"]
    eta_available: bool = False
    recommendation_count: int
    no_eligible_technician: bool
    recommendations: list[TechnicianRecommendationOut] = Field(default_factory=list)
    persisted_in: str = "job_extras"


class PredictiveMaintenanceIn(BaseModel):
    """Optional parameters for POST /api/ai/properties/{property_id}/predictive-maintenance."""

    max_records: int = Field(default=50, ge=1, le=200)
    include_cancelled: bool = False


class PredictiveRecommendationOut(BaseModel):
    """Grounded preventive maintenance recommendation returned by Predictive Maintenance Agent."""

    property_id: str
    issue_type: str
    maintenance_pattern: str
    supporting_evidence: list[str] = Field(default_factory=list)
    supporting_complaint_ids: list[str] = Field(default_factory=list)
    risk_level: Literal["low", "medium", "high"]
    suggested_preventive_action: str
    cause_status: Literal["suspected"] = "suspected"
    is_cause_confirmed: Literal[False] = False
    is_future_failure_certain: Literal[False] = False


class PredictiveMaintenanceOut(BaseModel):
    """Advisory-only predictive maintenance report response."""

    property_id: int
    history_status: Literal["empty_history", "analyzed"]
    analyzed_record_count: int
    excluded_cancelled_count: int = 0
    fallback_record_count: int = 0
    max_records_applied: int
    truncated_by_limit: bool = False
    recommendations: list[PredictiveRecommendationOut] = Field(default_factory=list)
    active_emergencies_unaffected: Literal[True] = True
    repair_job_created: Literal[False] = False
    technician_dispatched: Literal[False] = False
    approval_granted: Literal[False] = False
    passport_mutated: Literal[False] = False


VISUAL_INSPECTION_SCOPE_NOTE = (
    "AI visual inspection is an advisory assessment of supplied photographic evidence. "
    "It does not certify repair completion, electrical or gas safety, structural integrity, "
    "regulatory compliance, or absence of hidden defects."
)


class RepairImageMetaOut(BaseModel):
    """Sanitized metadata for an uploaded booking repair image (never exposes storage keys)."""

    image_id: str
    booking_id: int
    property_id: Optional[int] = None
    role: Literal["before", "after"]
    image_format: Literal["jpeg", "png", "webp"]
    content_type: str
    size_bytes: int
    original_filename: Optional[str] = None
    sha256_checksum: str
    uploaded_by_user_id: int
    uploaded_by_role: str
    uploaded_at: datetime
    deduplicated: bool = False
    is_deleted: bool = False
    deleted_at: Optional[datetime] = None


class RepairImageListOut(BaseModel):
    """List of repair image metadata entries for a booking."""

    booking_id: int
    count: int
    images: list[RepairImageMetaOut] = Field(default_factory=list)


class RepairImageDeleteOut(BaseModel):
    """Response metadata confirming physical or soft deletion of a booking image."""

    booking_id: int
    image_id: str
    deletion_mode: Literal["physical", "soft_deleted"]
    deleted_at: datetime


class VisualInspectionIn(BaseModel):
    """Optional parameters for executing visual inspection over stored booking images."""

    repair_description: Optional[str] = Field(default=None, max_length=2000)
    image_ids: Optional[list[str]] = None

    @field_validator("repair_description")
    @classmethod
    def normalize_repair_description(cls, value: Optional[str]) -> Optional[str]:
        if value is None:
            return None
        cleaned = value.strip()
        return cleaned or None

    @field_validator("image_ids")
    @classmethod
    def validate_image_ids(cls, values: Optional[list[str]]) -> Optional[list[str]]:
        if values is None:
            return None
        if len(values) == 0:
            raise ValueError(
                "image_ids cannot be an empty list; omit image_ids to inspect all active booking images."
            )
        cleaned: list[str] = []
        seen: set[str] = set()
        for raw in values:
            item = raw.strip() if isinstance(raw, str) else ""
            if not item:
                raise ValueError("image_ids entries must be non-empty strings.")
            if item in seen:
                raise ValueError(f"Duplicate image_id '{item}' in image_ids.")
            seen.add(item)
            cleaned.append(item)
        return cleaned


class VisualInspectionOut(BaseModel):
    """Advisory AI visual inspection assessment (safety_cleared_by_image is always False)."""

    inspection_id: str
    booking_id: int
    property_id: Optional[int] = None
    issue_type: Literal["plumbing", "electrical", "hvac", "structural", "appliance", "other"]
    inspection_context: Literal["initial_condition", "repair_progress", "post_repair"]
    evidence_completeness: Literal["before_and_after", "before_only", "after_only"]
    inspected_image_ids: list[str] = Field(default_factory=list)
    inspected_image_checksums: dict[str, str] = Field(default_factory=dict)
    inspected_image_roles: dict[str, Literal["before", "after"]] = Field(default_factory=dict)
    visual_observations: list[str] = Field(default_factory=list)
    before_image_quality: Literal["good", "acceptable", "poor", "unusable", "not_provided"]
    after_image_quality: Literal["good", "acceptable", "poor", "unusable", "not_provided"]
    visible_damage: list[str] = Field(default_factory=list)
    apparent_repair_improvement: Literal[
        "significant", "moderate", "partial", "none", "worsened", "indeterminate"
    ]
    evidence_sufficiency: Literal["sufficient", "partial", "insufficient", "unclear"]
    confidence_score: float = Field(..., ge=0.0, le=1.0)
    limitations: list[str] = Field(default_factory=list)
    recommended_action: str
    safety_cleared_by_image: Literal[False] = False
    model_used: Optional[str] = None
    inspected_at: datetime
    scope_note: str = VISUAL_INSPECTION_SCOPE_NOTE


class VisualInspectionHistoryOut(BaseModel):
    """Latest visual inspection and bounded audit history for one booking."""

    booking_id: int
    has_inspection: bool
    latest_inspection: Optional[VisualInspectionOut] = None
    history: list[VisualInspectionOut] = Field(default_factory=list)
    total_inspections_count: int = 0
    history_truncated: bool = False
    image_availability: dict[str, Literal["active", "soft_deleted", "missing_file"]] = Field(
        default_factory=dict
    )


# ---------------------------------------------------------------------------
# Property Discovery & Recommendation (Agent 1 Phases 1 & 2)
# ---------------------------------------------------------------------------


class PropertyDiscoverySearchIn(BaseModel):
    """Natural-language search request anchored strictly to the active Buy/Rent frontend tab."""

    user_query: str = Field(..., min_length=1, max_length=2000)
    active_tab: Literal["buy", "rent"]
    conversation_context: Optional[str] = Field(default=None, max_length=2000)
    max_exact: int = Field(default=20, ge=1, le=50)
    max_near: int = Field(default=10, ge=0, le=25)


class RankedPropertyOut(BaseModel):
    """Public property listing match (zero owner/tenant PII)."""

    property_id: int
    title: str
    listing_type: Literal["sale", "rent"]
    property_category: str
    location: Optional[str] = None
    community: Optional[str] = None
    price: Optional[float] = None
    currency: Optional[str] = None
    budget_period: Optional[str] = None
    bedrooms: Optional[int] = None
    bathrooms: Optional[int] = None
    area_sqft: Optional[float] = None
    furnishing: Optional[str] = None
    parking_spaces: Optional[int] = None
    amenities: list[str] = Field(default_factory=list)
    land_use_category: Optional[str] = None
    match_tier: Literal["exact_match", "near_match"]
    match_score: float = Field(..., ge=0.0, le=100.0)
    match_reasons: list[str] = Field(default_factory=list)
    unmatched_preferences: list[str] = Field(default_factory=list)
    relaxation_notes: list[str] = Field(default_factory=list)


class PropertyDiscoverySearchOut(BaseModel):
    """Structured AI discovery response combining extracted requirements and ranked matches."""

    success: bool
    active_tab: Literal["buy", "rent"]
    normalized_listing_type: Literal["sale", "rent"]
    requirements: Optional[dict[str, Any]] = None
    intent_conflict: dict[str, Any]
    exact_matches: list[RankedPropertyOut] = Field(default_factory=list)
    near_matches: list[RankedPropertyOut] = Field(default_factory=list)
    total_candidates_evaluated: int = 0
    clarification_questions: list[str] = Field(default_factory=list)
    warnings: list[str] = Field(default_factory=list)
    error_code: Optional[str] = None
    error_message: Optional[str] = None


# ---------------------------------------------------------------------------
# Property Document Verification & Auto-Publication Schemas
# ---------------------------------------------------------------------------


class PropertyVerificationDocIn(BaseModel):
    """Submitted document reference or inline text for LangGraph Five-Agent verification."""

    document_id: str = Field(..., min_length=1, max_length=128)
    property_document_id: Optional[int] = Field(default=None, ge=1)
    filename: str = Field(default="document.pdf", min_length=1, max_length=255)
    file_extension: str = Field(default=".pdf", min_length=2, max_length=20)
    mime_type: str = Field(default="application/pdf", min_length=3, max_length=192)
    document_type_hint: Optional[str] = Field(default=None, max_length=80)
    extracted_text: Optional[str] = Field(default=None, max_length=25_000)
    owner_role: Optional[Literal["owner", "buyer", "seller", "borrower", "developer", "tenant", "other"]] = None


class PropertyVerificationEvaluateIn(BaseModel):
    """Request to evaluate Agents 1–5 verification and property auto-publication eligibility."""

    verification_id: Optional[str] = Field(default=None, max_length=128)
    verification_scenario: str = Field(default="property_ownership_verification", max_length=80)
    evaluation_date: Optional[date] = None
    job_id: Optional[str] = Field(default=None, max_length=128)
    thread_id: Optional[str] = Field(default=None, max_length=128)
    document_ids: list[int] = Field(default_factory=list, max_length=50)
    documents: list[PropertyVerificationDocIn] = Field(default_factory=list, max_length=50)


class PropertyVerificationResumeIn(BaseModel):
    """Request to resume an interrupted verification workflow after review or document correction."""

    thread_id: str = Field(..., min_length=1, max_length=128)
    job_id: str = Field(..., min_length=1, max_length=128)
    action: Literal[
        "approve",
        "reject",
        "request_more_documents",
        "request_manual_verification",
        "dismiss_finding",
        "resubmit_documents",
    ]
    decision_notes: str = Field(default="", max_length=1000)
    finding_ids: list[str] = Field(default_factory=list, max_length=100)
    updated_document_ids: list[int] = Field(default_factory=list, max_length=50)
    updated_documents: list[PropertyVerificationDocIn] = Field(default_factory=list, max_length=50)


class PropertyVerificationPublicationOut(BaseModel):
    """Consolidated response showing verification decision, risk summary, and MySQL publication state."""

    property_id: int
    verification_id: str
    job_id: str
    thread_id: str
    workflow_status: str
    selected_action: Optional[str] = None
    publication_decision: str
    publication_status: str
    is_published: bool = False
    interrupted_for_human_review: bool = False
    risk_summary: Optional[dict[str, Any]] = None
    publication_evidence: Optional[dict[str, Any]] = None
    final_report: Optional[dict[str, Any]] = None
    errors: list[dict[str, Any]] = Field(default_factory=list)
    warnings: list[dict[str, Any]] = Field(default_factory=list)


class PropertyDocumentUploadOut(BaseModel):
    """Public metadata for uploaded verification document (never exposes private server path)."""

    id: int
    property_id: int
    title: str
    doc_type: str
    filename: str
    mime_type: str
    size_bytes: int
    page_count: int
    verification: Optional[PropertyVerificationPublicationOut] = None




