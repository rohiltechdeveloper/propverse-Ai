"""Pydantic schemas for Property Owner and Property Manager `/api/v1` endpoints.

Strictly operational and maintenance-focused: no rental collection, rental
income, tenant payment tracking, or financial accounting fields.
"""

from __future__ import annotations

from datetime import date, datetime
from typing import Any, Dict, List, Literal, Optional

from pydantic import BaseModel, EmailStr, Field


# ---------- Auth & Profile ----------

class PortalLoginIn(BaseModel):
    email: EmailStr
    password: str = Field(min_length=1)


class PortalOwnerRegisterIn(BaseModel):
    name: str = Field(min_length=2, max_length=100)
    email: EmailStr
    phone: Optional[str] = Field(default=None, max_length=30)
    password: str = Field(min_length=8, max_length=128)
    company_name: Optional[str] = Field(default=None, max_length=160)
    rera_id: Optional[str] = Field(default=None, max_length=80)
    city: Optional[str] = Field(default="Dubai, UAE", max_length=100)


class PortalManagerRegisterIn(BaseModel):
    name: str = Field(min_length=2, max_length=100)
    email: EmailStr
    phone: Optional[str] = Field(default=None, max_length=30)
    password: str = Field(min_length=8, max_length=128)
    company_name: Optional[str] = Field(default=None, max_length=160)
    rera_id: Optional[str] = Field(default=None, max_length=80)
    specialization: Optional[str] = Field(default=None, max_length=200)
    city: Optional[str] = Field(default="Dubai, UAE", max_length=100)


class PortalBrokerRegisterIn(BaseModel):
    name: str = Field(min_length=2, max_length=100)
    email: EmailStr
    phone: Optional[str] = Field(default=None, max_length=30)
    password: str = Field(min_length=8, max_length=128)
    agency_name: Optional[str] = Field(default=None, max_length=160)
    license_number: Optional[str] = Field(default=None, max_length=80)
    specialization: Optional[str] = Field(default=None, max_length=200)
    city: Optional[str] = Field(default="Dubai, UAE", max_length=100)


class PortalUserRegisterIn(BaseModel):
    name: str = Field(min_length=2, max_length=100)
    email: EmailStr
    phone: Optional[str] = Field(default=None, max_length=30)
    password: str = Field(min_length=8, max_length=128)
    city: Optional[str] = Field(default="Dubai, UAE", max_length=100)


class PortalProfileUpdateIn(BaseModel):
    name: Optional[str] = Field(default=None, min_length=1, max_length=100)
    phone: Optional[str] = Field(default=None, max_length=30)
    company_name: Optional[str] = Field(default=None, max_length=160)
    rera_id: Optional[str] = Field(default=None, max_length=80)
    specialization: Optional[str] = Field(default=None, max_length=200)
    certifications: Optional[str] = Field(default=None, max_length=255)
    bio: Optional[str] = Field(default=None, max_length=2000)
    city: Optional[str] = Field(default=None, max_length=100)
    timezone: Optional[str] = Field(default=None, max_length=64)


class PortalPasswordChangeIn(BaseModel):
    current_password: Optional[str] = None
    old_password: Optional[str] = None
    new_password: str = Field(min_length=6, max_length=128)


class OwnerThresholdUpdateIn(BaseModel):
    approval_threshold_aed: float = Field(ge=0, le=10000000)


# ---------- Properties & Units ----------

class PortalPropertyCreateIn(BaseModel):
    title: str = Field(min_length=1, max_length=200)
    property_type: str = Field(min_length=1, max_length=50)
    district: str = Field(min_length=1, max_length=100)
    ownership_scope: Optional[
        Literal["single_unit", "multi_unit", "full_building"]
    ] = "full_building"
    address: Optional[str] = Field(default=None, max_length=500)
    owner_id: Optional[int] = None  # Honored for super_admin only
    floors: Optional[int] = Field(default=None, ge=1, le=200)
    total_units_override: Optional[int] = Field(default=None, ge=0, le=5000)
    year_built: Optional[int] = Field(default=None, ge=1900, le=2100)
    total_area_sqft: Optional[int] = Field(default=None, ge=1)
    makani_number: Optional[str] = Field(default=None, max_length=40)
    title_deed_number: Optional[str] = Field(default=None, max_length=80)
    master_community: Optional[str] = Field(default=None, max_length=120)
    cooling_system: Optional[str] = Field(default=None, max_length=120)
    bedrooms: Optional[int] = Field(default=None, ge=0, le=100)
    bathrooms: Optional[int] = Field(default=None, ge=0, le=100)
    kitchens: Optional[int] = Field(default=None, ge=0, le=20)
    living_rooms: Optional[int] = Field(default=None, ge=0, le=20)
    dewa_premise_number: Optional[str] = Field(default=None, max_length=40)
    amc_status: Optional[str] = Field(default=None, max_length=120)
    amc_expiry_date: Optional[date] = None
    security_desk_phone: Optional[str] = Field(default=None, max_length=40)
    emergency_access_notes: Optional[str] = Field(default=None, max_length=2000)
    maintenance_status: Optional[
        Literal["healthy", "watchlist", "attention_required", "critical"]
    ] = "healthy"
    management_authority: Optional[Literal["owner", "manager"]] = "owner"
    summary: Optional[str] = Field(default=None, max_length=2000)


class PortalPropertyUpdateIn(BaseModel):
    # Owners may edit all fields below; managers may edit operational fields only.
    # Neither role can silently overwrite `owner_id` or `manager_id` via PATCH.
    title: Optional[str] = Field(default=None, min_length=1, max_length=200)
    property_type: Optional[str] = Field(default=None, min_length=1, max_length=50)
    district: Optional[str] = Field(default=None, min_length=1, max_length=100)
    ownership_scope: Optional[
        Literal["single_unit", "multi_unit", "full_building"]
    ] = None
    address: Optional[str] = Field(default=None, max_length=500)
    floors: Optional[int] = Field(default=None, ge=1, le=200)
    total_units_override: Optional[int] = Field(default=None, ge=0, le=5000)
    year_built: Optional[int] = Field(default=None, ge=1900, le=2100)
    total_area_sqft: Optional[int] = Field(default=None, ge=1)
    makani_number: Optional[str] = Field(default=None, max_length=40)
    title_deed_number: Optional[str] = Field(default=None, max_length=80)
    master_community: Optional[str] = Field(default=None, max_length=120)
    cooling_system: Optional[str] = Field(default=None, max_length=120)
    bedrooms: Optional[int] = Field(default=None, ge=0, le=100)
    bathrooms: Optional[int] = Field(default=None, ge=0, le=100)
    kitchens: Optional[int] = Field(default=None, ge=0, le=20)
    living_rooms: Optional[int] = Field(default=None, ge=0, le=20)
    dewa_premise_number: Optional[str] = Field(default=None, max_length=40)
    amc_status: Optional[str] = Field(default=None, max_length=120)
    amc_expiry_date: Optional[date] = None
    security_desk_phone: Optional[str] = Field(default=None, max_length=40)
    emergency_access_notes: Optional[str] = Field(default=None, max_length=2000)
    maintenance_status: Optional[
        Literal["healthy", "watchlist", "attention_required", "critical"]
    ] = None
    health_score: Optional[int] = Field(default=None, ge=0, le=100)
    risk_level: Optional[Literal["low", "medium", "high"]] = None
    management_authority: Optional[Literal["owner", "manager"]] = None
    summary: Optional[str] = Field(default=None, max_length=2000)


class PortalUnitCreateIn(BaseModel):
    unit_number: str = Field(min_length=1, max_length=30)
    floor: Optional[int] = None
    unit_type: Optional[str] = Field(default=None, max_length=40)
    condition: Literal["good", "attention", "maintenance"] = "good"
    notes: Optional[str] = Field(default=None, max_length=1000)


class TenantOccupancyCreateIn(BaseModel):
    unit_id: int
    tenant_id: int
    move_in_date: date
    status: Literal["active", "upcoming"] = "active"


class TenantOccupancyEndIn(BaseModel):
    move_out_date: date


class TenantCreateIn(BaseModel):
    name: str = Field(min_length=2, max_length=100)
    email: EmailStr
    phone: Optional[str] = Field(default=None, max_length=30)
    password: Optional[str] = Field(default=None, min_length=8, max_length=128)
    property_id: int
    unit_id: Optional[int] = None
    move_in_date: Optional[date] = None


# ---------- Manager Assignments ----------

class ManagerInviteIn(BaseModel):
    name: str = Field(min_length=1, max_length=100)
    email: EmailStr
    phone: Optional[str] = Field(default=None, max_length=30)
    company: Optional[str] = Field(default=None, max_length=160)
    specialization: Optional[str] = Field(default=None, max_length=200)
    certifications: Optional[str] = Field(default=None, max_length=255)
    property_ids: List[int] = Field(default_factory=list)
    notes: Optional[str] = Field(default=None, max_length=1000)
    temporary_password: Optional[str] = Field(default=None, min_length=6, max_length=128)


class ManagerAssignIn(BaseModel):
    manager_id: int
    notes: Optional[str] = Field(default=None, max_length=1000)
    reason: Optional[str] = Field(default=None, max_length=500)


class ManagerAssignmentPatchIn(BaseModel):
    status: Optional[Literal["active", "declined"]] = None
    notes: Optional[str] = Field(default=None, max_length=1000)


class ManagerAssignmentEndIn(BaseModel):
    status: Literal["ended", "removed"] = "removed"
    end_reason: str = Field(min_length=3, max_length=500)


# ---------- Complaints & Notes ----------

class ComplaintCreateIn(BaseModel):
    booking_id: Optional[int] = Field(default=None, ge=1)
    property_id: int
    unit_id: Optional[int] = None
    category: str = Field(default="General", min_length=1, max_length=60)
    title: str = Field(min_length=1, max_length=200)
    description: Optional[str] = Field(default=None, max_length=4000)
    service_type: str = Field(default="general", max_length=50)
    priority: Literal["low", "normal", "urgent"] = "normal"
    tier: Optional[Literal["tier_1", "tier_2", "tier_3"]] = None
    is_emergency: bool = False
    scheduled_date: Optional[date] = None
    time_slot: Optional[Literal["morning", "afternoon", "evening"]] = None


class ComplaintNoteCreateIn(BaseModel):
    note: str = Field(min_length=1, max_length=2000)
    visibility: Literal["internal", "shared"] = "internal"


class ComplaintStatusUpdateIn(BaseModel):
    status: Literal[
        "submitted",
        "ai_analyzed",
        "awaiting_approval",
        "approved",
        "technician_assigned",
        "in_progress",
        "completed",
        "awaiting_verification",
        "verified",
        "rejected",
    ]
    note: Optional[str] = Field(default=None, max_length=1000)
    requested_tier: Optional[Literal["tier_1", "tier_2", "tier_3"]] = None


# ---------- Repairs & Verification ----------

class RepairAssignIn(BaseModel):
    technician_id: int
    scheduled_at: Optional[datetime] = None
    estimated_cost_aed: Optional[float] = Field(default=None, ge=0)
    notes: Optional[str] = Field(default=None, max_length=1000)


class RepairStatusUpdateIn(BaseModel):
    status: Literal[
        "awaiting_assignment",
        "assigned",
        "accepted",
        "in_progress",
        "waiting_for_approval",
        "completed",
        "awaiting_verification",
        "pending_tenant_verification",
        "rework_required",
        "rework_in_progress",
        "rework_completed",
        "verified",
        "closed",
        "cancelled",
    ]
    note: Optional[str] = Field(default=None, max_length=1000)
    technician_notes: Optional[str] = Field(default=None, max_length=2000)
    estimated_cost_aed: Optional[float] = Field(default=None, ge=0)
    actual_cost_aed: Optional[float] = Field(default=None, ge=0)


class RepairVerifyIn(BaseModel):
    approved: bool
    notes: Optional[str] = Field(default=None, max_length=1000)
    actual_cost_aed: Optional[float] = Field(default=None, ge=0)


class RepairCompletionIn(BaseModel):
    work_summary: str = Field(min_length=3, max_length=2000)
    technician_notes: Optional[str] = Field(default=None, max_length=2000)
    actual_cost_aed: Optional[float] = Field(default=None, ge=0)
    evidence_image_ids: List[str] = Field(default_factory=list, max_length=20)


class ReworkStartIn(BaseModel):
    notes: Optional[str] = Field(default=None, max_length=1000)


class ReworkCompletionIn(BaseModel):
    work_summary: str = Field(min_length=3, max_length=2000)
    technician_notes: Optional[str] = Field(default=None, max_length=2000)
    actual_cost_aed: Optional[float] = Field(default=None, ge=0)
    evidence_image_ids: List[str] = Field(default_factory=list, max_length=20)


class TenantRepairVerificationIn(BaseModel):
    decision: Literal["approved", "rejected"]
    rating: Optional[int] = Field(default=None, ge=1, le=5)
    rejection_category: Optional[
        Literal[
            "incomplete_work",
            "poor_quality",
            "recurring_issue",
            "safety_concern",
            "missing_evidence",
            "other",
        ]
    ] = None
    reason: Optional[str] = Field(default=None, max_length=1500)
    comments: Optional[str] = Field(default=None, max_length=2000)


class RepairCloseIn(BaseModel):
    closure_reason: Optional[str] = Field(default=None, max_length=1000)


# ---------- Approvals ----------

class ApprovalCreateIn(BaseModel):
    property_id: int
    booking_id: Optional[int] = None
    repair_job_id: Optional[int] = None
    request_type: Literal[
        "major_repair_approval",
        "expense_approval",
        "technician_quotation",
        "additional_repair_cost",
        "asset_replacement",
        "emergency_repair_review",
    ] = "major_repair_approval"
    priority: Literal["tier_1", "tier_2", "tier_3"] = "tier_2"
    title: str = Field(min_length=1, max_length=200)
    description: str = Field(min_length=1, max_length=3000)
    estimated_amount_aed: Optional[float] = Field(default=None, ge=0)
    is_emergency_post_review: bool = False
    technician_notes: Optional[str] = Field(default=None, max_length=2000)
    ai_recommendation: Optional[str] = Field(default=None, max_length=2000)


class ApprovalDecisionIn(BaseModel):
    comment: Optional[str] = Field(default=None, max_length=1500)


class ApprovalResubmitIn(BaseModel):
    explanation: str = Field(min_length=3, max_length=2000)
    estimated_amount_aed: Optional[float] = Field(default=None, ge=0)


# ---------- Property Passport ----------

class PropertyAssetCreateIn(BaseModel):
    unit_id: Optional[int] = None
    name: str = Field(min_length=1, max_length=160)
    category: str = Field(min_length=1, max_length=60)
    manufacturer: Optional[str] = Field(default=None, max_length=120)
    model: Optional[str] = Field(default=None, max_length=120)
    serial_number: Optional[str] = Field(default=None, max_length=120)
    installation_date: Optional[date] = None
    warranty_expiry: Optional[date] = None
    warranty_provider: Optional[str] = Field(default=None, max_length=160)
    last_maintenance_date: Optional[date] = None
    condition: Literal["good", "fair", "attention", "critical"] = "good"
    notes: Optional[str] = Field(default=None, max_length=1500)


class PropertyAssetUpdateIn(BaseModel):
    name: Optional[str] = Field(default=None, min_length=1, max_length=160)
    category: Optional[str] = Field(default=None, min_length=1, max_length=60)
    manufacturer: Optional[str] = Field(default=None, max_length=120)
    model: Optional[str] = Field(default=None, max_length=120)
    serial_number: Optional[str] = Field(default=None, max_length=120)
    warranty_expiry: Optional[date] = None
    warranty_provider: Optional[str] = Field(default=None, max_length=160)
    last_maintenance_date: Optional[date] = None
    condition: Optional[Literal["good", "fair", "attention", "critical"]] = None
    notes: Optional[str] = Field(default=None, max_length=1500)


class MaintenanceRecordCreateIn(BaseModel):
    unit_id: Optional[int] = None
    asset_id: Optional[int] = None
    booking_id: Optional[int] = None
    repair_job_id: Optional[int] = None
    record_type: Literal["preventive", "corrective", "inspection", "emergency", "verification"]
    category: str = Field(min_length=1, max_length=60)
    title: str = Field(min_length=1, max_length=200)
    description: Optional[str] = Field(default=None, max_length=2500)
    performed_by: Optional[str] = Field(default=None, max_length=160)
    performed_at: Optional[datetime] = None
    verification_status: Optional[Literal["verified", "pending", "not_applicable"]] = "not_applicable"


class InspectionRecordCreateIn(BaseModel):
    asset_id: Optional[int] = None
    title: str = Field(min_length=1, max_length=200)
    inspection_type: Literal["statutory", "preventive", "safety", "commissioning", "handover"] = (
        "preventive"
    )
    inspector_name: Optional[str] = Field(default=None, max_length=160)
    status: Literal["scheduled", "passed", "conditional", "failed", "cancelled"] = "scheduled"
    scheduled_date: Optional[date] = None
    completed_date: Optional[date] = None
    next_due_date: Optional[date] = None
    findings: Optional[str] = Field(default=None, max_length=2500)


class InspectionRecordUpdateIn(BaseModel):
    status: Optional[Literal["scheduled", "passed", "conditional", "failed", "cancelled"]] = None
    inspector_name: Optional[str] = Field(default=None, max_length=160)
    completed_date: Optional[date] = None
    next_due_date: Optional[date] = None
    findings: Optional[str] = Field(default=None, max_length=2500)


class PropertyDocumentCreateIn(BaseModel):
    asset_id: Optional[int] = None
    approval_id: Optional[int] = None
    title: str = Field(min_length=1, max_length=200)
    doc_type: Literal[
        "Compliance",
        "AMC Contract",
        "Inspection",
        "Warranty",
        "Quotation",
        "Report",
        "Other",
    ] = "Other"
    filename: str = Field(min_length=1, max_length=255)
    mime_type: Optional[str] = Field(default=None, max_length=120)
    size_bytes: Optional[int] = Field(default=None, ge=0, le=50 * 1024 * 1024)
    expires_at: Optional[date] = None


# ---------- Notifications ----------

class NotificationPreferencesUpdateIn(BaseModel):
    critical_sms_alerts: Optional[bool] = None
    approval_email_alerts: Optional[bool] = None
    weekly_digest: Optional[bool] = None
    ai_predictive_alerts: Optional[bool] = None
    repair_completion_alerts: Optional[bool] = None
    manager_activity_alerts: Optional[bool] = None
    new_complaint_alerts: Optional[bool] = None
    ai_assessment_alerts: Optional[bool] = None
    technician_updates: Optional[bool] = None
