"""Additive SQLAlchemy models for Property Owner and Property Manager portals.

Zero existing tables (`users`, `properties`, `units`, `leases`, `payments`,
`maintenance_requests`, `ai_conversations`, `pro_profiles`, `job_extras`) are
altered or dropped. No rental collection, rental income, or accounting fields
are introduced in these portal tables.
"""

from __future__ import annotations

from datetime import date, datetime, timezone
from typing import Any, Optional

from sqlalchemy import (
    Boolean,
    Computed,
    Date,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    JSON,
    LargeBinary,
    Numeric,
    String,
    Text,
    UniqueConstraint,
)
from sqlalchemy.orm import Mapped, mapped_column

from app.database import Base


def utc_now() -> datetime:
    """Return naive UTC timestamp compatible with MySQL DATETIME and SQLite."""
    return datetime.now(timezone.utc).replace(tzinfo=None)


# ---------------------------------------------------------------------------
# 1. Extended User & Property / Unit Metadata
# ---------------------------------------------------------------------------

class UserPortalProfile(Base):
    """Extended Owner & Manager metadata without altering the shared `users` table."""

    __tablename__ = "user_portal_profiles"

    user_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("users.id", ondelete="CASCADE"), primary_key=True
    )
    company_name: Mapped[Optional[str]] = mapped_column(String(160), nullable=True)
    rera_id: Mapped[Optional[str]] = mapped_column(String(80), nullable=True)
    specialization: Mapped[Optional[str]] = mapped_column(String(200), nullable=True)
    certifications: Mapped[Optional[str]] = mapped_column(String(255), nullable=True)
    bio: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    city: Mapped[Optional[str]] = mapped_column(String(100), nullable=True, default="Dubai, UAE")
    timezone: Mapped[str] = mapped_column(String(64), default="Asia/Dubai")
    # Owner maintenance authorization threshold (NOT rental finance)
    approval_threshold_aed: Mapped[float] = mapped_column(Numeric(12, 2), default=5000.00)
    managed_years: Mapped[Optional[int]] = mapped_column(Integer, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utc_now)
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=utc_now, onupdate=utc_now)


class PropertyDetailMeta(Base):
    """Operational & condition metadata extending `properties`."""

    __tablename__ = "property_details"

    property_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("properties.id", ondelete="CASCADE"), primary_key=True
    )
    district: Mapped[Optional[str]] = mapped_column(String(100), nullable=True)
    ownership_scope: Mapped[Optional[str]] = mapped_column(
        String(40), nullable=True, default="full_building"
    )
    floors: Mapped[Optional[int]] = mapped_column(Integer, nullable=True)
    total_units_override: Mapped[Optional[int]] = mapped_column(Integer, nullable=True)
    year_built: Mapped[Optional[int]] = mapped_column(Integer, nullable=True)
    total_area_sqft: Mapped[Optional[int]] = mapped_column(Integer, nullable=True)
    makani_number: Mapped[Optional[str]] = mapped_column(String(40), nullable=True)
    title_deed_number: Mapped[Optional[str]] = mapped_column(String(80), nullable=True)
    master_community: Mapped[Optional[str]] = mapped_column(String(120), nullable=True)
    cooling_system: Mapped[Optional[str]] = mapped_column(String(120), nullable=True)
    bedrooms: Mapped[Optional[int]] = mapped_column(Integer, nullable=True)
    bathrooms: Mapped[Optional[int]] = mapped_column(Integer, nullable=True)
    kitchens: Mapped[Optional[int]] = mapped_column(Integer, nullable=True)
    living_rooms: Mapped[Optional[int]] = mapped_column(Integer, nullable=True)
    dewa_premise_number: Mapped[Optional[str]] = mapped_column(String(40), nullable=True)
    amc_status: Mapped[Optional[str]] = mapped_column(String(120), nullable=True)
    amc_expiry_date: Mapped[Optional[date]] = mapped_column(Date, nullable=True)
    security_desk_phone: Mapped[Optional[str]] = mapped_column(String(40), nullable=True)
    emergency_access_notes: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    maintenance_status: Mapped[str] = mapped_column(String(40), default="healthy")
    health_score: Mapped[int] = mapped_column(Integer, default=100)
    risk_level: Mapped[str] = mapped_column(String(20), default="low")
    summary: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utc_now)
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=utc_now, onupdate=utc_now)


class UnitDetailMeta(Base):
    """Operational condition metadata extending `units`."""

    __tablename__ = "unit_details"

    unit_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("units.id", ondelete="CASCADE"), primary_key=True
    )
    unit_type: Mapped[Optional[str]] = mapped_column(String(40), nullable=True)
    condition: Mapped[str] = mapped_column(String(30), default="good")
    notes: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=utc_now, onupdate=utc_now)


class TenantOccupancy(Base):
    """Tracks unit occupancy history over time WITHOUT rent or payment data."""

    __tablename__ = "tenant_occupancies"
    __table_args__ = (
        Index("ix_tenant_occ_prop_status", "property_id", "status"),
        Index("ix_tenant_occ_unit_status", "unit_id", "status"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    property_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("properties.id", ondelete="CASCADE"), index=True
    )
    unit_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("units.id", ondelete="CASCADE"), index=True
    )
    tenant_id: Mapped[int] = mapped_column(Integer, ForeignKey("users.id"), index=True)
    status: Mapped[str] = mapped_column(String(20), default="active")  # active|ended|upcoming
    move_in_date: Mapped[date] = mapped_column(Date)
    move_out_date: Mapped[Optional[date]] = mapped_column(Date, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utc_now)


# ---------------------------------------------------------------------------
# 2. Immutable Multi-Owner / Multi-Manager Delegation History
# ---------------------------------------------------------------------------

class ManagerAssignment(Base):
    """Append-only historical log of Property Owner -> Property Manager assignments.

    Past rows are never overwritten or deleted when reassigning or removing.
    One manager can actively manage properties belonging to multiple owners.
    """

    __tablename__ = "manager_assignments"
    __table_args__ = (
        Index("ix_mgr_assign_prop_status", "property_id", "status"),
        Index("ix_mgr_assign_mgr_status", "manager_id", "status"),
        Index("ix_mgr_assign_owner_status", "owner_id", "status"),
        Index("uq_mgr_assign_one_active_per_property", "active_property_lock", unique=True),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    owner_id: Mapped[int] = mapped_column(Integer, ForeignKey("users.id"), index=True)
    property_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("properties.id", ondelete="CASCADE"), index=True
    )
    manager_id: Mapped[int] = mapped_column(Integer, ForeignKey("users.id"), index=True)
    # invited | active | declined | ended | removed
    status: Mapped[str] = mapped_column(String(20), default="active", index=True)
    # Enforces at most one 'active' ManagerAssignment row per property at the DB level
    # while permitting unlimited NULL rows for 'ended', 'removed', 'declined', and 'invited'.
    active_property_lock: Mapped[Optional[int]] = mapped_column(
        Integer,
        Computed("CASE WHEN status = 'active' THEN property_id ELSE NULL END", persisted=True),
        nullable=True,
    )
    assigned_by_user_id: Mapped[Optional[int]] = mapped_column(
        Integer, ForeignKey("users.id"), nullable=True
    )
    assigned_at: Mapped[datetime] = mapped_column(DateTime, default=utc_now)
    responded_at: Mapped[Optional[datetime]] = mapped_column(DateTime, nullable=True)
    ended_at: Mapped[Optional[datetime]] = mapped_column(DateTime, nullable=True)
    notes: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    end_reason: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utc_now)


# ---------------------------------------------------------------------------
# 3. Complaints, Notes, Repairs & Technician Assignments
# ---------------------------------------------------------------------------

class ComplaintMeta(Base):
    """Unit link, AI tier snapshot, and safety lock metadata for `maintenance_requests`."""

    __tablename__ = "complaint_meta"

    booking_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("maintenance_requests.id", ondelete="CASCADE"), primary_key=True
    )
    unit_id: Mapped[Optional[int]] = mapped_column(
        Integer, ForeignKey("units.id", ondelete="SET NULL"), nullable=True, index=True
    )
    category: Mapped[str] = mapped_column(String(60), default="General")
    tier: Mapped[Optional[str]] = mapped_column(String(20), nullable=True, index=True)
    severity: Mapped[Optional[str]] = mapped_column(String(20), nullable=True)
    is_emergency: Mapped[bool] = mapped_column(Boolean, default=False)
    safety_locked: Mapped[bool] = mapped_column(Boolean, default=False)
    workflow_status: Mapped[str] = mapped_column(String(40), default="submitted", index=True)
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=utc_now, onupdate=utc_now)


class ComplaintNote(Base):
    """Immutable operational notes posted on a complaint."""

    __tablename__ = "complaint_notes"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    booking_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("maintenance_requests.id", ondelete="CASCADE"), index=True
    )
    author_user_id: Mapped[int] = mapped_column(Integer, ForeignKey("users.id"))
    author_role: Mapped[str] = mapped_column(String(40))
    note: Mapped[str] = mapped_column(Text)
    visibility: Mapped[str] = mapped_column(String(20), default="internal")  # internal|shared
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utc_now)


class RepairJob(Base):
    """Operational repair lifecycle layered onto `maintenance_requests`."""

    __tablename__ = "repair_jobs"
    __table_args__ = (
        Index("ix_repair_jobs_prop_status", "property_id", "status"),
        Index("ix_repair_jobs_tech_status", "technician_id", "status"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    booking_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("maintenance_requests.id", ondelete="CASCADE"), unique=True
    )
    property_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("properties.id", ondelete="CASCADE"), index=True
    )
    unit_id: Mapped[Optional[int]] = mapped_column(
        Integer, ForeignKey("units.id", ondelete="SET NULL"), nullable=True
    )
    technician_id: Mapped[Optional[int]] = mapped_column(
        Integer, ForeignKey("users.id"), nullable=True, index=True
    )
    title: Mapped[str] = mapped_column(String(200))
    description: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    priority: Mapped[str] = mapped_column(String(20), default="tier_3")  # tier_1|tier_2|tier_3
    # awaiting_assignment|assigned|accepted|in_progress|waiting_for_approval|completed|
    # awaiting_verification|verified|rework_required|cancelled
    status: Mapped[str] = mapped_column(String(32), default="awaiting_assignment", index=True)
    estimated_cost_aed: Mapped[Optional[float]] = mapped_column(Numeric(12, 2), nullable=True)
    actual_cost_aed: Mapped[Optional[float]] = mapped_column(Numeric(12, 2), nullable=True)
    technician_notes: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    scheduled_at: Mapped[Optional[datetime]] = mapped_column(DateTime, nullable=True)
    started_at: Mapped[Optional[datetime]] = mapped_column(DateTime, nullable=True)
    completed_at: Mapped[Optional[datetime]] = mapped_column(DateTime, nullable=True)
    verified_at: Mapped[Optional[datetime]] = mapped_column(DateTime, nullable=True)
    verified_by_user_id: Mapped[Optional[int]] = mapped_column(
        Integer, ForeignKey("users.id"), nullable=True
    )
    closed_at: Mapped[Optional[datetime]] = mapped_column(DateTime, nullable=True)
    closed_by_user_id: Mapped[Optional[int]] = mapped_column(
        Integer, ForeignKey("users.id"), nullable=True
    )
    closure_reason: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    last_submission_id: Mapped[Optional[int]] = mapped_column(Integer, nullable=True)
    last_verification_id: Mapped[Optional[int]] = mapped_column(Integer, nullable=True)
    rework_count: Mapped[int] = mapped_column(Integer, default=0)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utc_now)
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=utc_now, onupdate=utc_now)


class RepairStatusEvent(Base):
    """Append-only timeline of repair job transitions and rework rounds."""

    __tablename__ = "repair_status_events"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    repair_job_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("repair_jobs.id", ondelete="CASCADE"), index=True
    )
    from_status: Mapped[Optional[str]] = mapped_column(String(32), nullable=True)
    to_status: Mapped[str] = mapped_column(String(32))
    actor_user_id: Mapped[Optional[int]] = mapped_column(
        Integer, ForeignKey("users.id"), nullable=True
    )
    actor_role: Mapped[Optional[str]] = mapped_column(String(40), nullable=True)
    note: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utc_now)


class RepairCompletionSubmission(Base):
    """Immutable technician completion or rework submission awaiting tenant verification."""

    __tablename__ = "repair_completion_submissions"
    __table_args__ = (
        UniqueConstraint("repair_job_id", "round_number", name="uq_rcs_job_round"),
        Index("ix_rcs_job_status", "repair_job_id", "status"),
        Index("uq_rcs_one_pending_per_job", "active_pending_lock", unique=True),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    repair_job_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("repair_jobs.id", ondelete="CASCADE"), index=True
    )
    booking_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("maintenance_requests.id", ondelete="CASCADE"), index=True
    )
    property_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("properties.id", ondelete="CASCADE"), index=True
    )
    technician_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("users.id"), index=True
    )
    submission_type: Mapped[str] = mapped_column(String(20), default="initial")  # initial|rework
    round_number: Mapped[int] = mapped_column(Integer, default=1)
    work_summary: Mapped[str] = mapped_column(Text)
    technician_notes: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    actual_cost_aed: Mapped[Optional[float]] = mapped_column(Numeric(12, 2), nullable=True)
    evidence_image_ids_json: Mapped[list[str]] = mapped_column(JSON, nullable=False, default=list)
    visual_evidence_snapshot: Mapped[dict[str, Any]] = mapped_column(
        JSON, nullable=False, default=dict
    )
    # pending_verification | approved | rejected | superseded
    status: Mapped[str] = mapped_column(String(32), default="pending_verification", index=True)
    active_pending_lock: Mapped[Optional[int]] = mapped_column(
        Integer,
        Computed(
            "CASE WHEN status = 'pending_verification' THEN repair_job_id ELSE NULL END",
            persisted=True,
        ),
        nullable=True,
    )
    submitted_at: Mapped[datetime] = mapped_column(DateTime, default=utc_now)
    reviewed_at: Mapped[Optional[datetime]] = mapped_column(DateTime, nullable=True)


class TenantRepairVerification(Base):
    """Immutable tenant verification decision (approved/rejected) tied 1:1 to a submission."""

    __tablename__ = "tenant_repair_verifications"
    __table_args__ = (
        UniqueConstraint("submission_id", name="uq_trv_one_verification_per_submission"),
        Index("ix_trv_job_created", "repair_job_id", "created_at"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    repair_job_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("repair_jobs.id", ondelete="CASCADE"), index=True
    )
    submission_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("repair_completion_submissions.id", ondelete="CASCADE"), index=True
    )
    booking_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("maintenance_requests.id", ondelete="CASCADE"), index=True
    )
    property_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("properties.id", ondelete="CASCADE"), index=True
    )
    tenant_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("users.id"), index=True
    )
    decision: Mapped[str] = mapped_column(String(20))  # approved | rejected
    rating: Mapped[Optional[int]] = mapped_column(Integer, nullable=True)
    rejection_category: Mapped[Optional[str]] = mapped_column(String(60), nullable=True)
    reason: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    comments: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utc_now)


class TechnicianAssignment(Base):
    """Append-only history of technician assignments per repair job."""

    __tablename__ = "technician_assignments"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    repair_job_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("repair_jobs.id", ondelete="CASCADE"), index=True
    )
    technician_id: Mapped[int] = mapped_column(Integer, ForeignKey("users.id"), index=True)
    assigned_by_user_id: Mapped[int] = mapped_column(Integer, ForeignKey("users.id"))
    status: Mapped[str] = mapped_column(String(20), default="active")  # active|reassigned|released|completed
    notes: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    assigned_at: Mapped[datetime] = mapped_column(DateTime, default=utc_now)
    ended_at: Mapped[Optional[datetime]] = mapped_column(DateTime, nullable=True)


# ---------------------------------------------------------------------------
# 4. Owner Approvals & Immutable Decision Audit Trail
# ---------------------------------------------------------------------------

class RepairApproval(Base):
    """Owner authorization requests for major repairs and threshold-exceeding work.

    Emergency Tier 1 life-safety actions never block waiting for approval rows.
    """

    __tablename__ = "repair_approvals"
    __table_args__ = (
        Index("ix_approvals_owner_status", "owner_id", "status"),
        Index("ix_approvals_prop_status", "property_id", "status"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    owner_id: Mapped[int] = mapped_column(Integer, ForeignKey("users.id"), index=True)
    property_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("properties.id", ondelete="CASCADE"), index=True
    )
    booking_id: Mapped[Optional[int]] = mapped_column(
        Integer, ForeignKey("maintenance_requests.id", ondelete="SET NULL"), nullable=True
    )
    repair_job_id: Mapped[Optional[int]] = mapped_column(
        Integer, ForeignKey("repair_jobs.id", ondelete="SET NULL"), nullable=True
    )
    requested_by_user_id: Mapped[int] = mapped_column(Integer, ForeignKey("users.id"))
    request_type: Mapped[str] = mapped_column(String(60), default="major_repair_approval")
    priority: Mapped[str] = mapped_column(String(20), default="tier_2")
    title: Mapped[str] = mapped_column(String(200))
    description: Mapped[str] = mapped_column(Text)
    estimated_amount_aed: Mapped[Optional[float]] = mapped_column(Numeric(12, 2), nullable=True)
    is_emergency_post_review: Mapped[bool] = mapped_column(Boolean, default=False)
    technician_notes: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    ai_recommendation: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    # pending | more_info_requested | approved | rejected
    status: Mapped[str] = mapped_column(String(32), default="pending", index=True)
    decided_by_user_id: Mapped[Optional[int]] = mapped_column(
        Integer, ForeignKey("users.id"), nullable=True
    )
    decided_by_role: Mapped[Optional[str]] = mapped_column(String(20), nullable=True)
    management_authority_at_decision: Mapped[Optional[str]] = mapped_column(
        String(20), nullable=True
    )
    decision_comment: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    decided_at: Mapped[Optional[datetime]] = mapped_column(DateTime, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utc_now)
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=utc_now, onupdate=utc_now)


class ApprovalEvent(Base):
    """Immutable audit log of approval lifecycle events."""

    __tablename__ = "approval_events"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    approval_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("repair_approvals.id", ondelete="CASCADE"), index=True
    )
    booking_id: Mapped[Optional[int]] = mapped_column(
        Integer, ForeignKey("maintenance_requests.id", ondelete="SET NULL"), nullable=True, index=True
    )
    property_id: Mapped[Optional[int]] = mapped_column(
        Integer, ForeignKey("properties.id", ondelete="CASCADE"), nullable=True, index=True
    )
    # created | approved | rejected | more_info_requested | resubmitted
    event_type: Mapped[str] = mapped_column(String(40))
    actor_user_id: Mapped[int] = mapped_column(Integer, ForeignKey("users.id"))
    actor_role: Mapped[str] = mapped_column(String(40))
    management_authority_at_decision: Mapped[Optional[str]] = mapped_column(
        String(20), nullable=True
    )
    comment: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utc_now)


# ---------------------------------------------------------------------------
# 5. Property Passport / Digital Maintenance Memory
# ---------------------------------------------------------------------------

class PropertyAsset(Base):
    """Registered MEP and building assets tied to a property."""

    __tablename__ = "property_assets"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    property_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("properties.id", ondelete="CASCADE"), index=True
    )
    unit_id: Mapped[Optional[int]] = mapped_column(
        Integer, ForeignKey("units.id", ondelete="SET NULL"), nullable=True
    )
    name: Mapped[str] = mapped_column(String(160))
    category: Mapped[str] = mapped_column(String(60))
    manufacturer: Mapped[Optional[str]] = mapped_column(String(120), nullable=True)
    model: Mapped[Optional[str]] = mapped_column(String(120), nullable=True)
    serial_number: Mapped[Optional[str]] = mapped_column(String(120), nullable=True)
    installation_date: Mapped[Optional[date]] = mapped_column(Date, nullable=True)
    warranty_expiry: Mapped[Optional[date]] = mapped_column(Date, nullable=True)
    warranty_provider: Mapped[Optional[str]] = mapped_column(String(160), nullable=True)
    last_maintenance_date: Mapped[Optional[date]] = mapped_column(Date, nullable=True)
    condition: Mapped[str] = mapped_column(String(30), default="good")  # good|fair|attention|critical
    notes: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utc_now)
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=utc_now, onupdate=utc_now)


class MaintenanceRecord(Base):
    """Append-only Property Passport / Property Memory maintenance record."""

    __tablename__ = "maintenance_records"
    __table_args__ = (
        Index("ix_maint_rec_prop_type", "property_id", "record_type"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    property_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("properties.id", ondelete="CASCADE"), index=True
    )
    unit_id: Mapped[Optional[int]] = mapped_column(
        Integer, ForeignKey("units.id", ondelete="SET NULL"), nullable=True
    )
    asset_id: Mapped[Optional[int]] = mapped_column(
        Integer, ForeignKey("property_assets.id", ondelete="SET NULL"), nullable=True
    )
    booking_id: Mapped[Optional[int]] = mapped_column(
        Integer, ForeignKey("maintenance_requests.id", ondelete="SET NULL"), nullable=True
    )
    repair_job_id: Mapped[Optional[int]] = mapped_column(
        Integer, ForeignKey("repair_jobs.id", ondelete="SET NULL"), nullable=True
    )
    # preventive | corrective | inspection | emergency | verification
    record_type: Mapped[str] = mapped_column(String(30), index=True)
    category: Mapped[str] = mapped_column(String(60))
    title: Mapped[str] = mapped_column(String(200))
    description: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    performed_by: Mapped[Optional[str]] = mapped_column(String(160), nullable=True)
    performed_at: Mapped[datetime] = mapped_column(DateTime, default=utc_now)
    verification_status: Mapped[Optional[str]] = mapped_column(String(30), nullable=True)
    created_by_user_id: Mapped[Optional[int]] = mapped_column(
        Integer, ForeignKey("users.id"), nullable=True
    )
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utc_now)


class InspectionRecord(Base):
    """Statutory and preventive building inspection records."""

    __tablename__ = "inspection_records"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    property_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("properties.id", ondelete="CASCADE"), index=True
    )
    asset_id: Mapped[Optional[int]] = mapped_column(
        Integer, ForeignKey("property_assets.id", ondelete="SET NULL"), nullable=True
    )
    title: Mapped[str] = mapped_column(String(200))
    inspection_type: Mapped[str] = mapped_column(String(60), default="preventive")
    inspector_name: Mapped[Optional[str]] = mapped_column(String(160), nullable=True)
    # scheduled | passed | conditional | failed | cancelled
    status: Mapped[str] = mapped_column(String(30), default="scheduled")
    scheduled_date: Mapped[Optional[date]] = mapped_column(Date, nullable=True)
    completed_date: Mapped[Optional[date]] = mapped_column(Date, nullable=True)
    next_due_date: Mapped[Optional[date]] = mapped_column(Date, nullable=True)
    findings: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utc_now)
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=utc_now, onupdate=utc_now)


class PropertyDocument(Base):
    """Document metadata for compliance certificates, AMC contracts, and quotes."""

    __tablename__ = "property_documents"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    property_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("properties.id", ondelete="CASCADE"), index=True
    )
    asset_id: Mapped[Optional[int]] = mapped_column(
        Integer, ForeignKey("property_assets.id", ondelete="SET NULL"), nullable=True
    )
    approval_id: Mapped[Optional[int]] = mapped_column(
        Integer, ForeignKey("repair_approvals.id", ondelete="SET NULL"), nullable=True
    )
    title: Mapped[str] = mapped_column(String(200))
    doc_type: Mapped[str] = mapped_column(String(60), default="Other")
    filename: Mapped[str] = mapped_column(String(255))
    storage_key: Mapped[Optional[str]] = mapped_column(String(400), nullable=True)
    mime_type: Mapped[Optional[str]] = mapped_column(String(120), nullable=True)
    size_bytes: Mapped[Optional[int]] = mapped_column(Integer, nullable=True)
    uploaded_by_user_id: Mapped[Optional[int]] = mapped_column(
        Integer, ForeignKey("users.id"), nullable=True
    )
    expires_at: Mapped[Optional[date]] = mapped_column(Date, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utc_now)


# ---------------------------------------------------------------------------
# 6. Notifications, Preferences & JWT Logout Revocation
# ---------------------------------------------------------------------------

class NotificationOutbox(Base):
    """Durable transactional outbox for reliable, idempotent workflow notification dispatch."""

    __tablename__ = "notification_outbox"
    __table_args__ = (
        Index("ix_notif_outbox_status_retry", "status", "next_retry_at"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    event_identifier: Mapped[str] = mapped_column(String(128), unique=True, nullable=False)
    event_key: Mapped[str] = mapped_column(String(60), index=True)
    category: Mapped[str] = mapped_column(String(40), default="system")
    property_id: Mapped[Optional[int]] = mapped_column(
        Integer, ForeignKey("properties.id", ondelete="CASCADE"), nullable=True, index=True
    )
    booking_id: Mapped[Optional[int]] = mapped_column(
        Integer, ForeignKey("maintenance_requests.id", ondelete="SET NULL"), nullable=True, index=True
    )
    actor_user_id: Mapped[Optional[int]] = mapped_column(
        Integer, ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    payload: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False, default=dict)
    # pending | processing | processed | failed | dead_letter
    status: Mapped[str] = mapped_column(String(24), default="pending", index=True)
    attempts: Mapped[int] = mapped_column(Integer, default=0)
    max_attempts: Mapped[int] = mapped_column(Integer, default=3)
    next_retry_at: Mapped[Optional[datetime]] = mapped_column(DateTime, nullable=True)
    last_error: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    processed_at: Mapped[Optional[datetime]] = mapped_column(DateTime, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utc_now)
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=utc_now, onupdate=utc_now)


class Notification(Base):
    """User-scoped notification inbox for Owner, Manager, Tenant & Technician."""

    __tablename__ = "notifications"
    __table_args__ = (
        Index("ix_notifications_user_read", "user_id", "is_read"),
        Index("ix_notifications_user_category", "user_id", "category"),
        UniqueConstraint("user_id", "event_identifier", name="uq_notifications_user_event_id"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    user_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("users.id", ondelete="CASCADE"), index=True
    )
    property_id: Mapped[Optional[int]] = mapped_column(
        Integer, ForeignKey("properties.id", ondelete="CASCADE"), nullable=True, index=True
    )
    booking_id: Mapped[Optional[int]] = mapped_column(
        Integer, ForeignKey("maintenance_requests.id", ondelete="SET NULL"), nullable=True, index=True
    )
    title: Mapped[str] = mapped_column(String(200))
    message: Mapped[str] = mapped_column(Text)
    type: Mapped[str] = mapped_column(String(30), default="info")  # critical|warning|info|success
    category: Mapped[str] = mapped_column(String(40), default="system")
    event_key: Mapped[Optional[str]] = mapped_column(String(60), nullable=True)
    event_identifier: Mapped[Optional[str]] = mapped_column(String(128), nullable=True)
    entity_type: Mapped[Optional[str]] = mapped_column(String(40), nullable=True)
    entity_id: Mapped[Optional[str]] = mapped_column(String(64), nullable=True)
    metadata_json: Mapped[Optional[dict[str, Any]]] = mapped_column("metadata", JSON, nullable=True)
    outbox_event_id: Mapped[Optional[int]] = mapped_column(
        Integer, ForeignKey("notification_outbox.id", ondelete="SET NULL"), nullable=True
    )
    is_read: Mapped[bool] = mapped_column(Boolean, default=False, index=True)
    read_at: Mapped[Optional[datetime]] = mapped_column(DateTime, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utc_now)


class NotificationPreference(Base):
    """Portal notification preferences stored per user."""

    __tablename__ = "notification_preferences"

    user_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("users.id", ondelete="CASCADE"), primary_key=True
    )
    critical_sms_alerts: Mapped[bool] = mapped_column(Boolean, default=True)
    approval_email_alerts: Mapped[bool] = mapped_column(Boolean, default=True)
    weekly_digest: Mapped[bool] = mapped_column(Boolean, default=True)
    ai_predictive_alerts: Mapped[bool] = mapped_column(Boolean, default=True)
    repair_completion_alerts: Mapped[bool] = mapped_column(Boolean, default=True)
    manager_activity_alerts: Mapped[bool] = mapped_column(Boolean, default=True)
    new_complaint_alerts: Mapped[bool] = mapped_column(Boolean, default=True)
    ai_assessment_alerts: Mapped[bool] = mapped_column(Boolean, default=True)
    technician_updates: Mapped[bool] = mapped_column(Boolean, default=True)
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=utc_now, onupdate=utc_now)


class RevokedToken(Base):
    """Tracks explicitly logged-out JWT token JTIs for `/api/v1/auth/logout`."""

    __tablename__ = "revoked_tokens"

    jti: Mapped[str] = mapped_column(String(64), primary_key=True)
    user_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("users.id", ondelete="CASCADE"), index=True
    )
    revoked_at: Mapped[datetime] = mapped_column(DateTime, default=utc_now)
    expires_at: Mapped[Optional[datetime]] = mapped_column(DateTime, nullable=True)


# ---------------------------------------------------------------------------
# 7. Dedicated Role Tables (Synced with Shared `users` Auth Identity Table)
# ---------------------------------------------------------------------------

class Owner(Base):
    """Dedicated Property Owner table linked 1:1 with `users.id`."""

    __tablename__ = "owners"

    user_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("users.id", ondelete="CASCADE"), primary_key=True
    )
    name: Mapped[str] = mapped_column(String(100))
    email: Mapped[str] = mapped_column(String(150), unique=True)
    phone: Mapped[Optional[str]] = mapped_column(String(30), nullable=True)
    company_name: Mapped[Optional[str]] = mapped_column(String(160), nullable=True)
    rera_owner_id: Mapped[Optional[str]] = mapped_column(String(80), nullable=True)
    city: Mapped[Optional[str]] = mapped_column(String(100), nullable=True, default="Dubai, UAE")
    timezone: Mapped[str] = mapped_column(String(64), default="Asia/Dubai")
    approval_threshold_aed: Mapped[float] = mapped_column(Numeric(12, 2), default=5000.00)
    is_active: Mapped[bool] = mapped_column(Boolean, default=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utc_now)
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=utc_now, onupdate=utc_now)


class PropertyManager(Base):
    """Dedicated Property Manager table linked 1:1 with `users.id`."""

    __tablename__ = "property_managers"

    user_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("users.id", ondelete="CASCADE"), primary_key=True
    )
    name: Mapped[str] = mapped_column(String(100))
    email: Mapped[str] = mapped_column(String(150), unique=True)
    phone: Mapped[Optional[str]] = mapped_column(String(30), nullable=True)
    company_name: Mapped[Optional[str]] = mapped_column(String(160), nullable=True)
    certification_id: Mapped[Optional[str]] = mapped_column(String(80), nullable=True)
    specialization: Mapped[Optional[str]] = mapped_column(String(200), nullable=True)
    certifications: Mapped[Optional[str]] = mapped_column(String(255), nullable=True)
    managed_years: Mapped[Optional[int]] = mapped_column(Integer, nullable=True)
    bio: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    city: Mapped[Optional[str]] = mapped_column(String(100), nullable=True, default="Dubai, UAE")
    timezone: Mapped[str] = mapped_column(String(64), default="Asia/Dubai")
    is_active: Mapped[bool] = mapped_column(Boolean, default=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utc_now)
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=utc_now, onupdate=utc_now)


class Tenant(Base):
    """Dedicated Tenant table linked 1:1 with `users.id`."""

    __tablename__ = "tenants"

    user_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("users.id", ondelete="CASCADE"), primary_key=True
    )
    name: Mapped[str] = mapped_column(String(100))
    email: Mapped[str] = mapped_column(String(150), unique=True)
    phone: Mapped[Optional[str]] = mapped_column(String(30), nullable=True)
    city: Mapped[Optional[str]] = mapped_column(String(100), nullable=True)
    is_active: Mapped[bool] = mapped_column(Boolean, default=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utc_now)
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=utc_now, onupdate=utc_now)


class Technician(Base):
    """Dedicated Technician table linked 1:1 with `users.id`."""

    __tablename__ = "technicians"

    user_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("users.id", ondelete="CASCADE"), primary_key=True
    )
    name: Mapped[str] = mapped_column(String(100))
    email: Mapped[str] = mapped_column(String(150), unique=True)
    phone: Mapped[Optional[str]] = mapped_column(String(30), nullable=True)
    service_type: Mapped[Optional[str]] = mapped_column(String(255), nullable=True)
    service_area: Mapped[Optional[str]] = mapped_column(String(200), nullable=True)
    experience_years: Mapped[Optional[int]] = mapped_column(Integer, nullable=True)
    available: Mapped[bool] = mapped_column(Boolean, default=True)
    is_active: Mapped[bool] = mapped_column(Boolean, default=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utc_now)
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=utc_now, onupdate=utc_now)


class AIInsightSnapshot(Base):
    """Cached real Predictive Maintenance Agent output per property (advisory-only)."""

    __tablename__ = "ai_insights_snapshots"
    __table_args__ = (
        Index("ix_ais_property_created", "property_id", "created_at"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    property_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("properties.id", ondelete="CASCADE"), index=True
    )
    triggered_by_user_id: Mapped[Optional[int]] = mapped_column(
        Integer, ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    history_status: Mapped[str] = mapped_column(String(32), default="analyzed")
    analyzed_record_count: Mapped[int] = mapped_column(Integer, default=0)
    excluded_cancelled_count: Mapped[int] = mapped_column(Integer, default=0)
    recommendations_json: Mapped[str] = mapped_column(Text)  # JSON array stored portably across MySQL/SQLite
    advisory_only: Mapped[bool] = mapped_column(Boolean, default=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utc_now)


# ---------------------------------------------------------------------------
# 8. Durable LangGraph Checkpoints & Property Verification Runs
# ---------------------------------------------------------------------------

class LangGraphCheckpoint(Base):
    """Durable SQL-backed LangGraph checkpoint header (zero raw binary document bytes)."""

    __tablename__ = "lg_checkpoints"
    __table_args__ = (
        Index("ix_lg_cp_thread_ns_parent", "thread_id", "checkpoint_ns", "parent_checkpoint_id"),
    )

    thread_id: Mapped[str] = mapped_column(String(160), primary_key=True)
    checkpoint_ns: Mapped[str] = mapped_column(String(160), primary_key=True, default="")
    checkpoint_id: Mapped[str] = mapped_column(String(128), primary_key=True)
    parent_checkpoint_id: Mapped[Optional[str]] = mapped_column(String(128), nullable=True)
    checkpoint_type: Mapped[str] = mapped_column(String(64), nullable=False)
    checkpoint_blob: Mapped[bytes] = mapped_column(LargeBinary(16_777_215), nullable=False)
    metadata_type: Mapped[str] = mapped_column(String(64), nullable=False)
    metadata_blob: Mapped[bytes] = mapped_column(LargeBinary(16_777_215), nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utc_now)


class LangGraphCheckpointBlob(Base):
    """Durable SQL-backed LangGraph serialized channel values."""

    __tablename__ = "lg_checkpoint_blobs"

    thread_id: Mapped[str] = mapped_column(String(160), primary_key=True)
    checkpoint_ns: Mapped[str] = mapped_column(String(160), primary_key=True, default="")
    channel: Mapped[str] = mapped_column(String(128), primary_key=True)
    version: Mapped[str] = mapped_column(String(128), primary_key=True)
    value_type: Mapped[str] = mapped_column(String(64), nullable=False)
    value_blob: Mapped[bytes] = mapped_column(LargeBinary(16_777_215), nullable=False)


class LangGraphCheckpointWrite(Base):
    """Durable SQL-backed LangGraph pending writes for interrupted & resumed steps."""

    __tablename__ = "lg_checkpoint_writes"

    thread_id: Mapped[str] = mapped_column(String(160), primary_key=True)
    checkpoint_ns: Mapped[str] = mapped_column(String(160), primary_key=True, default="")
    checkpoint_id: Mapped[str] = mapped_column(String(128), primary_key=True)
    task_id: Mapped[str] = mapped_column(String(128), primary_key=True)
    write_idx: Mapped[int] = mapped_column(Integer, primary_key=True)
    channel: Mapped[str] = mapped_column(String(128), nullable=False)
    task_path: Mapped[str] = mapped_column(String(255), nullable=False, default="")
    value_type: Mapped[str] = mapped_column(String(64), nullable=False)
    value_blob: Mapped[bytes] = mapped_column(LargeBinary(16_777_215), nullable=False)


class PropertyVerificationRun(Base):
    """Tracks ownership-scoped document verification workflow threads & concurrent resume locks."""

    __tablename__ = "property_verification_runs"
    __table_args__ = (
        Index("ix_pvr_property_status", "property_id", "workflow_status"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    property_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("properties.id", ondelete="CASCADE"), index=True
    )
    owner_user_id: Mapped[Optional[int]] = mapped_column(
        Integer, ForeignKey("users.id", ondelete="SET NULL"), nullable=True, index=True
    )
    initiated_by_user_id: Mapped[Optional[int]] = mapped_column(
        Integer, ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    verification_id: Mapped[str] = mapped_column(String(128), unique=True, nullable=False)
    job_id: Mapped[str] = mapped_column(String(128), unique=True, nullable=False)
    thread_id: Mapped[str] = mapped_column(String(160), unique=True, nullable=False)
    verification_scenario: Mapped[str] = mapped_column(
        String(80), default="property_ownership_verification"
    )
    workflow_status: Mapped[str] = mapped_column(String(40), default="running")
    selected_action: Mapped[Optional[str]] = mapped_column(String(64), nullable=True)
    publication_decision: Mapped[str] = mapped_column(String(40), default="not_evaluated")
    publication_status: Mapped[str] = mapped_column(String(40), default="unpublished")
    risk_level: Mapped[Optional[str]] = mapped_column(String(32), nullable=True)
    risk_score: Mapped[Optional[float]] = mapped_column(Numeric(6, 2), nullable=True)
    risk_summary_json: Mapped[Optional[dict[str, Any]]] = mapped_column(JSON, nullable=True)
    publication_evidence_json: Mapped[Optional[dict[str, Any]]] = mapped_column(JSON, nullable=True)
    final_report_json: Mapped[Optional[dict[str, Any]]] = mapped_column(JSON, nullable=True)
    is_resuming: Mapped[bool] = mapped_column(Boolean, default=False)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utc_now)
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=utc_now, onupdate=utc_now)


# ---------------------------------------------------------------------------
# Marketplace, Broker & User (Buyer / Tenant) Models — Migration 013
# ---------------------------------------------------------------------------

class Broker(Base):
    """Dedicated role table for `broker` users (sales & leasing)."""

    __tablename__ = "brokers"

    user_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("users.id", ondelete="CASCADE"), primary_key=True
    )
    name: Mapped[str] = mapped_column(String(100))
    email: Mapped[str] = mapped_column(String(150), unique=True, index=True)
    phone: Mapped[Optional[str]] = mapped_column(String(30), nullable=True)
    agency_name: Mapped[Optional[str]] = mapped_column(String(160), nullable=True)
    license_number: Mapped[Optional[str]] = mapped_column(String(80), nullable=True)
    specialization: Mapped[Optional[str]] = mapped_column(String(200), nullable=True)
    city: Mapped[Optional[str]] = mapped_column(String(100), nullable=True)
    is_active: Mapped[bool] = mapped_column(Boolean, default=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utc_now)
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=utc_now, onupdate=utc_now)


class PropertyListing(Base):
    """Published sale / rental listing owned by a Property Owner."""

    __tablename__ = "property_listings"
    __table_args__ = (
        Index("ix_listing_status_purpose", "status", "purpose"),
        Index("ix_listing_owner_status", "owner_id", "status"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    property_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("properties.id", ondelete="CASCADE"), index=True
    )
    unit_id: Mapped[Optional[int]] = mapped_column(
        Integer, ForeignKey("units.id", ondelete="SET NULL"), nullable=True
    )
    owner_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("users.id", ondelete="CASCADE"), index=True
    )
    purpose: Mapped[str] = mapped_column(String(20), default="rent")  # sale | rent | both
    status: Mapped[str] = mapped_column(String(24), default="draft")  # draft | active | paused | under_offer | closed
    title: Mapped[str] = mapped_column(String(200))
    description: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    asking_price: Mapped[float] = mapped_column(Numeric(14, 2), default=0)
    security_terms: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    currency: Mapped[str] = mapped_column(String(10), default="AED")
    published_at: Mapped[Optional[datetime]] = mapped_column(DateTime, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utc_now)
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=utc_now, onupdate=utc_now)


class BrokerAssignment(Base):
    """Immutable historical record of Owner -> Broker mandates per property/listing."""

    __tablename__ = "broker_assignments"
    __table_args__ = (
        Index("ix_broker_asg_broker_status", "broker_id", "status"),
        Index("ix_broker_asg_property_status", "property_id", "status"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    property_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("properties.id", ondelete="CASCADE"), index=True
    )
    listing_id: Mapped[Optional[int]] = mapped_column(
        Integer, ForeignKey("property_listings.id", ondelete="SET NULL"), nullable=True
    )
    owner_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("users.id", ondelete="CASCADE"), index=True
    )
    broker_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("users.id", ondelete="CASCADE"), index=True
    )
    status: Mapped[str] = mapped_column(String(20), default="invited")  # invited | active | declined | ended | removed
    mandate_notes: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    assigned_at: Mapped[datetime] = mapped_column(DateTime, default=utc_now)
    responded_at: Mapped[Optional[datetime]] = mapped_column(DateTime, nullable=True)
    ended_at: Mapped[Optional[datetime]] = mapped_column(DateTime, nullable=True)
    end_reason: Mapped[Optional[str]] = mapped_column(String(500), nullable=True)


class SavedProperty(Base):
    """User (Buyer / Tenant) bookmarked listings."""

    __tablename__ = "saved_properties"
    __table_args__ = (
        UniqueConstraint("user_id", "listing_id", name="uq_saved_user_listing"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    user_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("users.id", ondelete="CASCADE"), index=True
    )
    listing_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("property_listings.id", ondelete="CASCADE"), index=True
    )
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utc_now)


class PropertyEnquiry(Base):
    """Buyer / Tenant enquiries & viewing requests on a listing."""

    __tablename__ = "property_enquiries"
    __table_args__ = (
        Index("ix_enquiry_owner_status", "owner_id", "status"),
        Index("ix_enquiry_broker_status", "broker_id", "status"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    listing_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("property_listings.id", ondelete="CASCADE"), index=True
    )
    property_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("properties.id", ondelete="CASCADE"), index=True
    )
    owner_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("users.id", ondelete="CASCADE"), index=True
    )
    broker_id: Mapped[Optional[int]] = mapped_column(
        Integer, ForeignKey("users.id", ondelete="SET NULL"), nullable=True, index=True
    )
    user_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("users.id", ondelete="CASCADE"), index=True
    )
    enquiry_type: Mapped[str] = mapped_column(String(24), default="info")  # info | viewing | availability
    message: Mapped[str] = mapped_column(Text)
    preferred_date: Mapped[Optional[date]] = mapped_column(Date, nullable=True)
    status: Mapped[str] = mapped_column(String(24), default="new")  # new | contacted | scheduled | closed
    response_note: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utc_now)
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=utc_now, onupdate=utc_now)


class PropertyOffer(Base):
    """Offers submitted by a Buyer / Tenant (or assisted by an assigned Broker) on a listing."""

    __tablename__ = "property_offers"
    __table_args__ = (
        Index("ix_offer_owner_status", "owner_id", "status"),
        Index("ix_offer_buyer_status", "buyer_user_id", "status"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    listing_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("property_listings.id", ondelete="CASCADE"), index=True
    )
    property_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("properties.id", ondelete="CASCADE"), index=True
    )
    owner_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("users.id", ondelete="CASCADE"), index=True
    )
    broker_id: Mapped[Optional[int]] = mapped_column(
        Integer, ForeignKey("users.id", ondelete="SET NULL"), nullable=True, index=True
    )
    buyer_user_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("users.id", ondelete="CASCADE"), index=True
    )
    offer_amount: Mapped[float] = mapped_column(Numeric(14, 2))
    counter_amount: Mapped[Optional[float]] = mapped_column(Numeric(14, 2), nullable=True)
    message: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    owner_comment: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    status: Mapped[str] = mapped_column(String(24), default="pending")  # pending | countered | accepted | rejected | withdrawn
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utc_now)
    decided_at: Mapped[Optional[datetime]] = mapped_column(DateTime, nullable=True)


class Deal(Base):
    """Deal created automatically when a Property Owner accepts a PropertyOffer."""

    __tablename__ = "deals"
    __table_args__ = (
        Index("ix_deal_owner_status", "owner_id", "status"),
        Index("ix_deal_buyer_status", "buyer_user_id", "status"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    offer_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("property_offers.id", ondelete="CASCADE"), unique=True
    )
    listing_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("property_listings.id", ondelete="CASCADE"), index=True
    )
    property_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("properties.id", ondelete="CASCADE"), index=True
    )
    owner_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("users.id", ondelete="CASCADE"), index=True
    )
    buyer_user_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("users.id", ondelete="CASCADE"), index=True
    )
    broker_id: Mapped[Optional[int]] = mapped_column(
        Integer, ForeignKey("users.id", ondelete="SET NULL"), nullable=True, index=True
    )
    deal_type: Mapped[str] = mapped_column(String(20), default="rent")  # sale | rent
    agreed_amount: Mapped[float] = mapped_column(Numeric(14, 2))
    status: Mapped[str] = mapped_column(String(24), default="initiated")  # initiated | documents_pending | completed | cancelled
    notes: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utc_now)
    closed_at: Mapped[Optional[datetime]] = mapped_column(DateTime, nullable=True)


# ---------------------------------------------------------------------------
# Broker Automation Foundation (Phase 1) — Migration 014
# ---------------------------------------------------------------------------

class BrokerAutomationEvent(Base):
    """Durable transactional event store for Broker Automation workflows."""

    __tablename__ = "broker_automation_events"
    __table_args__ = (
        Index("ix_bae_status_next_lease", "status", "next_attempt_at", "lease_expires_at"),
        Index("ix_bae_broker_status", "broker_id", "status"),
        Index("ix_bae_owner_status", "owner_id", "status"),
        Index("ix_bae_event_type_status", "event_type", "status"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    event_type: Mapped[str] = mapped_column(String(80), nullable=False, index=True)
    idempotency_key: Mapped[str] = mapped_column(String(160), unique=True, nullable=False)
    property_id: Mapped[Optional[int]] = mapped_column(
        Integer, ForeignKey("properties.id", ondelete="SET NULL"), nullable=True, index=True
    )
    broker_id: Mapped[Optional[int]] = mapped_column(
        Integer, ForeignKey("users.id", ondelete="SET NULL"), nullable=True, index=True
    )
    owner_id: Mapped[Optional[int]] = mapped_column(
        Integer, ForeignKey("users.id", ondelete="SET NULL"), nullable=True, index=True
    )
    handler_role: Mapped[str] = mapped_column(String(20), default="broker", nullable=False)
    listing_id: Mapped[Optional[int]] = mapped_column(Integer, nullable=True, index=True)
    enquiry_id: Mapped[Optional[int]] = mapped_column(Integer, nullable=True, index=True)
    offer_id: Mapped[Optional[int]] = mapped_column(Integer, nullable=True, index=True)
    deal_id: Mapped[Optional[int]] = mapped_column(Integer, nullable=True, index=True)
    actor_user_id: Mapped[Optional[int]] = mapped_column(
        Integer, ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    source: Mapped[str] = mapped_column(String(80), default="api", nullable=False)
    payload_json: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False, default=dict)
    # pending | processing | completed | failed | retry_scheduled | dead_letter
    status: Mapped[str] = mapped_column(String(24), default="pending", nullable=False, index=True)
    attempts: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    max_attempts: Mapped[int] = mapped_column(Integer, default=5, nullable=False)
    next_attempt_at: Mapped[Optional[datetime]] = mapped_column(DateTime, nullable=True, index=True)
    locked_by: Mapped[Optional[str]] = mapped_column(String(120), nullable=True)
    locked_at: Mapped[Optional[datetime]] = mapped_column(DateTime, nullable=True)
    lease_expires_at: Mapped[Optional[datetime]] = mapped_column(DateTime, nullable=True, index=True)
    last_error: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    processed_at: Mapped[Optional[datetime]] = mapped_column(DateTime, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utc_now, nullable=False)
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=utc_now, onupdate=utc_now, nullable=False)


class BrokerAutomationRun(Base):
    """Persistent per-handler execution attempt history and metadata for Broker Automation."""

    __tablename__ = "broker_automation_runs"
    __table_args__ = (
        UniqueConstraint("event_id", "handler_name", "attempt_number", name="uq_bar_event_handler_attempt"),
        Index("ix_bar_broker_status", "broker_id", "status"),
        Index("ix_bar_owner_status", "owner_id", "status"),
        Index("ix_bar_event_status", "event_id", "status"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    event_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("broker_automation_events.id", ondelete="CASCADE"), nullable=False, index=True
    )
    broker_id: Mapped[Optional[int]] = mapped_column(
        Integer, ForeignKey("users.id", ondelete="SET NULL"), nullable=True, index=True
    )
    owner_id: Mapped[Optional[int]] = mapped_column(
        Integer, ForeignKey("users.id", ondelete="SET NULL"), nullable=True, index=True
    )
    handler_role: Mapped[str] = mapped_column(String(20), default="broker", nullable=False)
    property_id: Mapped[Optional[int]] = mapped_column(
        Integer, ForeignKey("properties.id", ondelete="SET NULL"), nullable=True, index=True
    )
    handler_name: Mapped[str] = mapped_column(String(120), nullable=False, index=True)
    attempt_number: Mapped[int] = mapped_column(Integer, default=1, nullable=False)
    # pending | processing | completed | failed | retry_scheduled | dead_letter
    status: Mapped[str] = mapped_column(String(24), default="pending", nullable=False, index=True)
    idempotency_key: Mapped[str] = mapped_column(String(200), nullable=False, index=True)
    worker_id: Mapped[Optional[str]] = mapped_column(String(120), nullable=True)
    started_at: Mapped[Optional[datetime]] = mapped_column(DateTime, nullable=True)
    completed_at: Mapped[Optional[datetime]] = mapped_column(DateTime, nullable=True)
    error_code: Mapped[Optional[str]] = mapped_column(String(80), nullable=True)
    error_message: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    execution_metadata_json: Mapped[Optional[dict[str, Any]]] = mapped_column(JSON, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utc_now, nullable=False)
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=utc_now, onupdate=utc_now, nullable=False)


# ---------------------------------------------------------------------------
# Phase 5 & Phase 6 — Viewing Scheduler & Follow-up Manager — Migration 015
# ---------------------------------------------------------------------------


class PropertyViewing(Base):
    """Broker-coordinated property viewing request, slot & confirmation lifecycle."""

    __tablename__ = "property_viewings"
    __table_args__ = (
        Index("ix_pv_broker_status", "broker_id", "status"),
        Index("ix_pv_property_start", "property_id", "scheduled_start_at"),
        Index("ix_pv_owner_status", "owner_id", "status"),
        Index("ix_pv_handler_role", "handler_role", "status"),
        Index("ix_pv_client_ref", "client_reference"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    property_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("properties.id", ondelete="CASCADE"), nullable=False, index=True
    )
    listing_id: Mapped[Optional[int]] = mapped_column(
        Integer, ForeignKey("property_listings.id", ondelete="SET NULL"), nullable=True, index=True
    )
    enquiry_id: Mapped[Optional[int]] = mapped_column(
        Integer, ForeignKey("property_enquiries.id", ondelete="SET NULL"), nullable=True, index=True
    )
    owner_id: Mapped[Optional[int]] = mapped_column(
        Integer, ForeignKey("users.id", ondelete="SET NULL"), nullable=True, index=True
    )
    broker_id: Mapped[Optional[int]] = mapped_column(
        Integer, ForeignKey("users.id", ondelete="SET NULL"), nullable=True, index=True
    )
    handler_role: Mapped[str] = mapped_column(String(20), default="broker", nullable=False)
    client_user_id: Mapped[Optional[int]] = mapped_column(
        Integer, ForeignKey("users.id", ondelete="SET NULL"), nullable=True, index=True
    )
    client_reference: Mapped[str] = mapped_column(String(120), nullable=False)
    viewing_mode: Mapped[str] = mapped_column(String(20), default="IN_PERSON", nullable=False)  # IN_PERSON | VIRTUAL
    timezone_name: Mapped[str] = mapped_column(String(64), default="Asia/Dubai", nullable=False)

    preferred_date_str: Mapped[Optional[str]] = mapped_column(String(16), nullable=True)
    preferred_time_str: Mapped[Optional[str]] = mapped_column(String(16), nullable=True)
    alternative_date_str: Mapped[Optional[str]] = mapped_column(String(16), nullable=True)
    alternative_time_str: Mapped[Optional[str]] = mapped_column(String(16), nullable=True)
    scheduled_start_at: Mapped[Optional[datetime]] = mapped_column(DateTime, nullable=True, index=True)
    scheduled_end_at: Mapped[Optional[datetime]] = mapped_column(DateTime, nullable=True)
    duration_minutes: Mapped[int] = mapped_column(Integer, default=30, nullable=False)
    buffer_minutes: Mapped[int] = mapped_column(Integer, default=15, nullable=False)

    client_notes: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    # REQUESTED | CHECKING_AVAILABILITY | AWAITING_BROKER_CONFIRMATION | AWAITING_OWNER_CONFIRMATION |
    # CONFIRMED | RESCHEDULE_REQUESTED | CANCELLED | COMPLETED | NO_SHOW | FAILED
    status: Mapped[str] = mapped_column(String(36), default="REQUESTED", nullable=False, index=True)
    availability_status: Mapped[str] = mapped_column(String(32), default="NEEDS_CONFIRMATION", nullable=False)
    requires_owner_confirmation: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    broker_confirmed_at: Mapped[Optional[datetime]] = mapped_column(DateTime, nullable=True)
    owner_confirmed_at: Mapped[Optional[datetime]] = mapped_column(DateTime, nullable=True)
    confirmed_by_user_id: Mapped[Optional[int]] = mapped_column(
        Integer, ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    rejection_reason: Mapped[Optional[str]] = mapped_column(String(500), nullable=True)
    cancellation_reason: Mapped[Optional[str]] = mapped_column(String(500), nullable=True)
    idempotency_key: Mapped[Optional[str]] = mapped_column(String(160), unique=True, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utc_now, nullable=False)
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=utc_now, onupdate=utc_now, nullable=False)


class ViewingConfirmation(Base):
    """Per-participant confirmation state (broker / owner) for a PropertyViewing."""

    __tablename__ = "viewing_confirmations"
    __table_args__ = (
        UniqueConstraint("viewing_id", "participant_role", name="uq_vc_viewing_role"),
        Index("ix_vc_participant", "participant_user_id", "decision"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    viewing_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("property_viewings.id", ondelete="CASCADE"), nullable=False, index=True
    )
    participant_role: Mapped[str] = mapped_column(String(20), nullable=False)  # broker | owner
    participant_user_id: Mapped[Optional[int]] = mapped_column(
        Integer, ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    decision: Mapped[str] = mapped_column(String(20), default="pending", nullable=False)  # pending | confirmed | rejected
    comment: Mapped[Optional[str]] = mapped_column(String(500), nullable=True)
    responded_at: Mapped[Optional[datetime]] = mapped_column(DateTime, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utc_now, nullable=False)
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=utc_now, onupdate=utc_now, nullable=False)


class ViewingCalendarEvent(Base):
    """Internal + external calendar adapter synchronization record for a confirmed viewing."""

    __tablename__ = "viewing_calendar_events"
    __table_args__ = (
        UniqueConstraint("viewing_id", name="uq_vce_viewing_id"),
        UniqueConstraint("idempotency_key", name="uq_vce_idempotency_key"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    viewing_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("property_viewings.id", ondelete="CASCADE"), nullable=False
    )
    provider: Mapped[str] = mapped_column(String(32), default="internal", nullable=False)  # internal | google | outlook
    external_event_id: Mapped[Optional[str]] = mapped_column(String(180), nullable=True)
    # internal_only | synced | pending_provider_config | cancelled | failed
    integration_status: Mapped[str] = mapped_column(String(36), default="internal_only", nullable=False)
    idempotency_key: Mapped[str] = mapped_column(String(160), nullable=False)
    event_title: Mapped[str] = mapped_column(String(240), nullable=False)
    start_at_utc: Mapped[datetime] = mapped_column(DateTime, nullable=False)
    end_at_utc: Mapped[datetime] = mapped_column(DateTime, nullable=False)
    timezone_name: Mapped[str] = mapped_column(String(64), default="Asia/Dubai", nullable=False)
    last_error: Mapped[Optional[str]] = mapped_column(String(500), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utc_now, nullable=False)
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=utc_now, onupdate=utc_now, nullable=False)


class ViewingReminder(Base):
    """Durable scheduled reminders (e.g. 24h / 2h before) for confirmed viewings."""

    __tablename__ = "viewing_reminders"
    __table_args__ = (
        UniqueConstraint("idempotency_key", name="uq_vr_idempotency_key"),
        Index("ix_vr_due_status", "delivery_status", "scheduled_at"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    viewing_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("property_viewings.id", ondelete="CASCADE"), nullable=False, index=True
    )
    recipient_user_id: Mapped[Optional[int]] = mapped_column(
        Integer, ForeignKey("users.id", ondelete="SET NULL"), nullable=True, index=True
    )
    recipient_role: Mapped[str] = mapped_column(String(20), nullable=False)  # broker | owner | client
    reminder_type: Mapped[str] = mapped_column(String(24), nullable=False)  # 24h_before | 2h_before | custom
    channel: Mapped[str] = mapped_column(String(24), default="in_app", nullable=False)  # in_app | email | sms
    scheduled_at: Mapped[datetime] = mapped_column(DateTime, nullable=False, index=True)
    # pending | processing | delivered | failed | retry_scheduled | cancelled
    delivery_status: Mapped[str] = mapped_column(String(24), default="pending", nullable=False, index=True)
    attempts: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    max_attempts: Mapped[int] = mapped_column(Integer, default=3, nullable=False)
    next_attempt_at: Mapped[Optional[datetime]] = mapped_column(DateTime, nullable=True, index=True)
    last_attempted_at: Mapped[Optional[datetime]] = mapped_column(DateTime, nullable=True)
    delivered_at: Mapped[Optional[datetime]] = mapped_column(DateTime, nullable=True)
    failure_reason: Mapped[Optional[str]] = mapped_column(String(500), nullable=True)
    idempotency_key: Mapped[str] = mapped_column(String(180), nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utc_now, nullable=False)
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=utc_now, onupdate=utc_now, nullable=False)


class BrokerFollowupTask(Base):
    """Persistent broker follow-up tasks generated manually, by events, or by overdue scan."""

    __tablename__ = "broker_followup_tasks"
    __table_args__ = (
        UniqueConstraint("idempotency_key", name="uq_bft_idempotency_key"),
        Index("ix_bft_broker_status_due", "broker_id", "status", "due_at"),
        Index("ix_bft_owner_status_due", "owner_id", "status", "due_at"),
        Index("ix_bft_handler_role", "handler_role", "status"),
        Index("ix_bft_enquiry_status", "enquiry_id", "status"),
        Index("ix_bft_viewing_status", "viewing_id", "status"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    broker_id: Mapped[Optional[int]] = mapped_column(
        Integer, ForeignKey("users.id", ondelete="SET NULL"), nullable=True, index=True
    )
    owner_id: Mapped[Optional[int]] = mapped_column(
        Integer, ForeignKey("users.id", ondelete="SET NULL"), nullable=True, index=True
    )
    handler_role: Mapped[str] = mapped_column(String(20), default="broker", nullable=False)
    property_id: Mapped[Optional[int]] = mapped_column(
        Integer, ForeignKey("properties.id", ondelete="SET NULL"), nullable=True, index=True
    )
    enquiry_id: Mapped[Optional[int]] = mapped_column(
        Integer, ForeignKey("property_enquiries.id", ondelete="SET NULL"), nullable=True, index=True
    )
    viewing_id: Mapped[Optional[int]] = mapped_column(
        Integer, ForeignKey("property_viewings.id", ondelete="SET NULL"), nullable=True, index=True
    )
    client_reference: Mapped[str] = mapped_column(String(120), nullable=False)
    # NEW_ENQUIRY_RESPONSE | LEAD_FOLLOWUP | CLIENT_INFORMATION_REQUIRED | VIEWING_CONFIRMATION |
    # VIEWING_RESCHEDULE | VIEWING_REMINDER | CLIENT_REENGAGEMENT | GENERAL_BROKER_FOLLOWUP
    task_type: Mapped[str] = mapped_column(String(40), nullable=False, index=True)
    title: Mapped[str] = mapped_column(String(240), nullable=False)
    description: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    priority: Mapped[str] = mapped_column(String(24), default="MEDIUM", nullable=False)  # HIGH | MEDIUM | LOW
    # PENDING | IN_PROGRESS | COMPLETED | DISMISSED | OVERDUE | CANCELLED
    status: Mapped[str] = mapped_column(String(24), default="PENDING", nullable=False, index=True)
    due_at: Mapped[datetime] = mapped_column(DateTime, nullable=False, index=True)
    timezone_name: Mapped[str] = mapped_column(String(64), default="Asia/Dubai", nullable=False)
    assigned_to: Mapped[int] = mapped_column(
        Integer, ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True
    )
    last_contact_at: Mapped[Optional[datetime]] = mapped_column(DateTime, nullable=True)
    completion_notes: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    dismissal_reason: Mapped[Optional[str]] = mapped_column(String(500), nullable=True)
    suggested_message_draft: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    suggested_message_category: Mapped[Optional[str]] = mapped_column(String(64), nullable=True)
    # none | ai_generated | fallback_template | unavailable
    suggested_message_status: Mapped[str] = mapped_column(String(32), default="none", nullable=False)
    source_event_id: Mapped[Optional[int]] = mapped_column(
        Integer, ForeignKey("broker_automation_events.id", ondelete="SET NULL"), nullable=True
    )
    idempotency_key: Mapped[str] = mapped_column(String(180), nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utc_now, nullable=False)
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=utc_now, onupdate=utc_now, nullable=False)
    completed_at: Mapped[Optional[datetime]] = mapped_column(DateTime, nullable=True)


class BrokerFollowupReminder(Base):
    """Durable reminder schedule attached to a BrokerFollowupTask."""

    __tablename__ = "broker_followup_reminders"
    __table_args__ = (
        UniqueConstraint("idempotency_key", name="uq_bfr_idempotency_key"),
        Index("ix_bfr_due_status", "delivery_status", "scheduled_at"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    task_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("broker_followup_tasks.id", ondelete="CASCADE"), nullable=False, index=True
    )
    broker_id: Mapped[Optional[int]] = mapped_column(
        Integer, ForeignKey("users.id", ondelete="SET NULL"), nullable=True, index=True
    )
    owner_id: Mapped[Optional[int]] = mapped_column(
        Integer, ForeignKey("users.id", ondelete="SET NULL"), nullable=True, index=True
    )
    handler_role: Mapped[str] = mapped_column(String(20), default="broker", nullable=False)
    recipient_user_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True
    )
    channel: Mapped[str] = mapped_column(String(24), default="in_app", nullable=False)
    scheduled_at: Mapped[datetime] = mapped_column(DateTime, nullable=False, index=True)
    # pending | processing | delivered | failed | retry_scheduled | cancelled
    delivery_status: Mapped[str] = mapped_column(String(24), default="pending", nullable=False, index=True)
    attempts: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    max_attempts: Mapped[int] = mapped_column(Integer, default=3, nullable=False)
    next_attempt_at: Mapped[Optional[datetime]] = mapped_column(DateTime, nullable=True, index=True)
    last_attempted_at: Mapped[Optional[datetime]] = mapped_column(DateTime, nullable=True)
    delivered_at: Mapped[Optional[datetime]] = mapped_column(DateTime, nullable=True)
    failure_reason: Mapped[Optional[str]] = mapped_column(String(500), nullable=True)
    idempotency_key: Mapped[str] = mapped_column(String(180), nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utc_now, nullable=False)
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=utc_now, onupdate=utc_now, nullable=False)


class MarketplaceAIInsight(Base):
    """Persisted grounded AI Lead / Listing / Trust insights shared across Owner & Broker portals."""

    __tablename__ = "marketplace_ai_insights"
    __table_args__ = (
        UniqueConstraint("idempotency_key", name="uq_mai_idempotency_key"),
        Index("ix_mai_prop_type", "property_id", "insight_type"),
        Index("ix_mai_enquiry", "enquiry_id"),
        Index("ix_mai_listing", "listing_id"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    property_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("properties.id", ondelete="CASCADE"), nullable=False
    )
    listing_id: Mapped[Optional[int]] = mapped_column(
        Integer, ForeignKey("property_listings.id", ondelete="SET NULL"), nullable=True
    )
    enquiry_id: Mapped[Optional[int]] = mapped_column(
        Integer, ForeignKey("property_enquiries.id", ondelete="SET NULL"), nullable=True
    )
    verification_run_id: Mapped[Optional[str]] = mapped_column(String(128), nullable=True)
    owner_id: Mapped[Optional[int]] = mapped_column(
        Integer, ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    broker_id: Mapped[Optional[int]] = mapped_column(
        Integer, ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    handler_role: Mapped[str] = mapped_column(String(20), default="owner", nullable=False)
    insight_type: Mapped[str] = mapped_column(String(40), nullable=False)  # lead_intelligence | listing_intelligence | property_trust
    status: Mapped[str] = mapped_column(String(32), default="completed", nullable=False)
    summary_text: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    result_json: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False, default=dict)
    idempotency_key: Mapped[str] = mapped_column(String(180), nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utc_now, nullable=False)
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=utc_now, onupdate=utc_now, nullable=False)


class PropertyImage(Base):
    """Gallery photos uploaded by Owner or assigned Broker (4-5 images recommended/max 5)."""

    __tablename__ = "property_images"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    property_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("properties.id", ondelete="CASCADE"), index=True
    )
    uploaded_by_user_id: Mapped[Optional[int]] = mapped_column(
        Integer, ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    filename: Mapped[str] = mapped_column(String(255))
    storage_key: Mapped[str] = mapped_column(String(500))
    mime_type: Mapped[str] = mapped_column(String(64), default="image/jpeg")
    size_bytes: Mapped[int] = mapped_column(Integer, default=0)
    sort_order: Mapped[int] = mapped_column(Integer, default=0)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utc_now)


