"""`/api/v1` Manager Portal, Units, Tenants, Complaints, Repairs & Approvals routes.

Enforces strict role-based & property-level boundaries:
- Property Managers access ONLY actively assigned properties across owners.
- Property Managers CANNOT approve their own owner-level approval requests.
- Property Managers CANNOT downgrade Tier 1 safety-locked complaints.
- Property Owners CANNOT perform daily complaint triage or force-complete repairs.
- Technicians CANNOT self-verify completed repairs.
- Verified repairs append an immutable `maintenance_records` entry to Property Passport.
"""

from __future__ import annotations

import copy
from datetime import date, datetime
import secrets
from typing import Any, Dict, List, Optional

from fastapi import APIRouter, Depends, Header, HTTPException, Query
from sqlalchemy.orm import Session

from app.constants import SERVICE_TYPES, normalize_skill_to_app
from app.database import get_db
from app.models import Lease, MaintenanceRequest, Property, Role, Unit, User
from app.owner_manager_deps import (
    assert_booking_access,
    assert_property_access,
    authorize_management_authority_actor,
    canonical_role,
    create_notification,
    get_accessible_property_ids,
    get_active_manager_for_property,
    get_or_create_notification_prefs,
    get_or_create_portal_profile,
    get_portal_user,
    lock_property_row,
    normalize_tier,
    paginate_items,
    property_mutex,
    read_ai_snapshot,
    require_canonical_roles,
    sync_role_table,
)
from app.owner_manager_models import (
    ApprovalEvent,
    ComplaintMeta,
    ComplaintNote,
    MaintenanceRecord,
    PropertyAsset,
    RepairApproval,
    RepairCompletionSubmission,
    RepairJob,
    RepairStatusEvent,
    TechnicianAssignment,
    TenantOccupancy,
    TenantRepairVerification,
    UnitDetailMeta,
    utc_now,
)
from app.pro_models import JobExtra, ProProfile
from app.routers.owner_portal import serialize_property_summary
from app.security import hash_password
from app.services.notification_service import (
    dispatch_workflow_notification_events_after_commit,
    enqueue_workflow_outbox_event,
)
from app.services.repair_verification_service import (
    close_verified_repair,
    get_repair_verification_history,
    list_repair_submissions,
    serialize_submission,
    serialize_verification,
    start_repair_rework,
    submit_repair_completion,
    submit_tenant_verification,
    validate_repair_status_bypass_guard,
)
from app.services.tier_workflow_service import (
    _booking_mutex,
    _lock_booking_row,
    assert_repair_start_authorized,
    assign_workflow_booking_by_staff,
    cancel_workflow_booking,
    execute_unified_triage_and_workflow,
    find_booking_by_idempotency_key,
    has_active_workflow,
    record_management_approval,
    validate_staff_status_assigned_transition,
)
from app.schemas_portal import (
    ApprovalCreateIn,
    ApprovalDecisionIn,
    ApprovalResubmitIn,
    ComplaintCreateIn,
    ComplaintNoteCreateIn,
    ComplaintStatusUpdateIn,
    RepairAssignIn,
    RepairCloseIn,
    RepairCompletionIn,
    RepairStatusUpdateIn,
    RepairVerifyIn,
    ReworkCompletionIn,
    ReworkStartIn,
    TenantCreateIn,
    TenantOccupancyCreateIn,
    TenantOccupancyEndIn,
    TenantRepairVerificationIn,
)

router = APIRouter(prefix="/api/v1", tags=["Manager Operations, Repairs & Approvals"])

_TECH_ALLOWED_REPAIR_NEXT: Dict[str, set] = {
    "assigned": {"accepted", "in_progress"},
    "accepted": {"in_progress"},
    "in_progress": {"awaiting_verification", "waiting_for_approval"},
    "rework_required": {"rework_in_progress", "in_progress"},
    "rework_in_progress": {"awaiting_verification"},
    "completed": {"awaiting_verification"},
}

_WORKFLOW_TO_BOOKING_STATUS = {
    "submitted": "open",
    "ai_analyzed": "open",
    "awaiting_approval": "open",
    "approved": "open",
    "technician_assigned": "assigned",
    "in_progress": "in_progress",
    "completed": "completed",
    "awaiting_verification": "in_progress",
    "verified": "completed",
    "rejected": "cancelled",
}


def _serialize_complaint(
    db: Session,
    booking: MaintenanceRequest,
    *,
    include_detail: bool = False,
    mask_tenant: bool = False,
) -> Dict[str, Any]:
    meta = db.get(ComplaintMeta, booking.id)
    prop = db.get(Property, booking.property_id) if booking.property_id else None
    unit = db.get(Unit, meta.unit_id) if meta and meta.unit_id else None
    tenant = db.get(User, booking.raised_by)
    tech = db.get(User, booking.assigned_to) if booking.assigned_to else None
    repair = db.query(RepairJob).filter(RepairJob.booking_id == booking.id).first()

    ai_snap = read_ai_snapshot(db, booking.id)
    ai_triage = ai_snap["ai_triage"] or {}
    tier = normalize_tier((meta.tier if meta and meta.tier else None) or ai_triage.get("tier"))

    item: Dict[str, Any] = {
        "id": booking.id,
        "property_id": booking.property_id,
        "property_name": prop.title if prop else None,
        "unit_id": unit.id if unit else None,
        "unit_number": unit.unit_number if unit else None,
        "title": booking.title,
        "description": booking.description,
        "category": meta.category if meta else booking.service_type,
        "service_type": booking.service_type,
        "priority": booking.priority,
        "tier": tier,
        "severity": (meta.severity if meta and meta.severity else None) or ai_triage.get("ai_severity"),
        "is_emergency": bool((meta and meta.is_emergency) or ai_triage.get("is_emergency")),
        "safety_locked": bool((meta and meta.safety_locked) or tier == "tier_1"),
        "status": meta.workflow_status if meta else booking.status,
        "booking_status": booking.status,
        "tenant": (
            {"id": tenant.id, "name": f"{tenant.name.split()[0]} (Masked)"}
            if tenant and mask_tenant
            else (
                {"id": tenant.id, "name": tenant.name, "email": tenant.email, "phone": tenant.phone}
                if tenant
                else None
            )
        ),
        "assigned_technician": (
            {"id": tech.id, "name": tech.name, "phone": tech.phone} if tech else None
        ),
        "repair_job_id": repair.id if repair else None,
        "ai_status": "analyzed" if ai_triage else "pending",
        "created_at": booking.created_at,
    }

    if include_detail:
        notes = (
            db.query(ComplaintNote)
            .filter(ComplaintNote.booking_id == booking.id)
            .order_by(ComplaintNote.created_at.asc())
            .all()
        )
        approvals = (
            db.query(RepairApproval)
            .filter(RepairApproval.booking_id == booking.id)
            .order_by(RepairApproval.created_at.desc())
            .all()
        )
        item.update(
            {
                "ai_assessment": ai_snap["ai_triage"],
                "workflow": ai_snap["workflow"],
                "visual_inspection": ai_snap["visual_inspection"],
                "evidence_images": ai_snap["repair_images"],
                "notes": [
                    {
                        "id": n.id,
                        "author_user_id": n.author_user_id,
                        "author_role": n.author_role,
                        "note": n.note,
                        "visibility": n.visibility,
                        "created_at": n.created_at,
                    }
                    for n in notes
                ],
                "repair_job": _serialize_repair(db, repair, include_detail=False) if repair else None,
                "approvals": [_serialize_approval(db, a, include_events=False) for a in approvals],
            }
        )
    return item


def _serialize_repair(
    db: Session,
    job: RepairJob,
    *,
    include_detail: bool = False,
) -> Dict[str, Any]:
    prop = db.get(Property, job.property_id)
    unit = db.get(Unit, job.unit_id) if job.unit_id else None
    tech = db.get(User, job.technician_id) if job.technician_id else None
    item: Dict[str, Any] = {
        "id": job.id,
        "booking_id": job.booking_id,
        "property_id": job.property_id,
        "property_name": prop.title if prop else None,
        "unit_id": unit.id if unit else None,
        "unit_number": unit.unit_number if unit else None,
        "title": job.title,
        "description": job.description,
        "priority": job.priority,
        "status": job.status,
        "technician": (
            {"id": tech.id, "name": tech.name, "phone": tech.phone} if tech else None
        ),
        "estimated_cost_aed": float(job.estimated_cost_aed) if job.estimated_cost_aed is not None else None,
        "actual_cost_aed": float(job.actual_cost_aed) if job.actual_cost_aed is not None else None,
        "technician_notes": job.technician_notes,
        "rework_count": job.rework_count,
        "scheduled_at": job.scheduled_at,
        "started_at": job.started_at,
        "completed_at": job.completed_at,
        "verified_at": job.verified_at,
        "verified_by_user_id": job.verified_by_user_id,
        "closed_at": job.closed_at,
        "closed_by_user_id": job.closed_by_user_id,
        "closure_reason": job.closure_reason,
        "last_submission_id": job.last_submission_id,
        "last_verification_id": job.last_verification_id,
        "created_at": job.created_at,
    }
    if include_detail:
        events = (
            db.query(RepairStatusEvent)
            .filter(RepairStatusEvent.repair_job_id == job.id)
            .order_by(RepairStatusEvent.created_at.asc())
            .all()
        )
        assigns = (
            db.query(TechnicianAssignment)
            .filter(TechnicianAssignment.repair_job_id == job.id)
            .order_by(TechnicianAssignment.assigned_at.desc())
            .all()
        )
        subs = (
            db.query(RepairCompletionSubmission)
            .filter(RepairCompletionSubmission.repair_job_id == job.id)
            .order_by(RepairCompletionSubmission.round_number.asc(), RepairCompletionSubmission.id.asc())
            .all()
        )
        vers = (
            db.query(TenantRepairVerification)
            .filter(TenantRepairVerification.repair_job_id == job.id)
            .order_by(TenantRepairVerification.created_at.asc(), TenantRepairVerification.id.asc())
            .all()
        )
        ai_snap = read_ai_snapshot(db, job.booking_id)
        item.update(
            {
                "timeline": [
                    {
                        "id": e.id,
                        "from_status": e.from_status,
                        "to_status": e.to_status,
                        "actor_user_id": e.actor_user_id,
                        "actor_role": e.actor_role,
                        "note": e.note,
                        "created_at": e.created_at,
                    }
                    for e in events
                ],
                "assignment_history": [
                    {
                        "id": a.id,
                        "technician_id": a.technician_id,
                        "assigned_by_user_id": a.assigned_by_user_id,
                        "status": a.status,
                        "notes": a.notes,
                        "assigned_at": a.assigned_at,
                        "ended_at": a.ended_at,
                    }
                    for a in assigns
                ],
                "submissions": [serialize_submission(s) for s in subs],
                "verifications": [serialize_verification(v) for v in vers],
                "evidence_images": ai_snap["repair_images"],
                "visual_inspection": ai_snap["visual_inspection"],
            }
        )
    return item


def _serialize_approval(
    db: Session,
    row: RepairApproval,
    *,
    include_events: bool = True,
) -> Dict[str, Any]:
    prop = db.get(Property, row.property_id)
    owner = db.get(User, row.owner_id)
    requester = db.get(User, row.requested_by_user_id)
    item: Dict[str, Any] = {
        "id": row.id,
        "owner_id": row.owner_id,
        "owner_name": owner.name if owner else None,
        "property_id": row.property_id,
        "property_name": prop.title if prop else None,
        "booking_id": row.booking_id,
        "repair_job_id": row.repair_job_id,
        "requested_by_user_id": row.requested_by_user_id,
        "requested_by_name": requester.name if requester else None,
        "request_type": row.request_type,
        "priority": row.priority,
        "title": row.title,
        "description": row.description,
        "estimated_amount_aed": float(row.estimated_amount_aed) if row.estimated_amount_aed is not None else None,
        "is_emergency_post_review": bool(row.is_emergency_post_review),
        "technician_notes": row.technician_notes,
        "ai_recommendation": row.ai_recommendation,
        "status": row.status,
        "decided_by_user_id": row.decided_by_user_id,
        "decided_by_role": row.decided_by_role,
        "management_authority_at_decision": row.management_authority_at_decision,
        "decision_comment": row.decision_comment,
        "decided_at": row.decided_at,
        "created_at": row.created_at,
    }
    if include_events:
        events = (
            db.query(ApprovalEvent)
            .filter(ApprovalEvent.approval_id == row.id)
            .order_by(ApprovalEvent.created_at.asc())
            .all()
        )
        item["events"] = [
            {
                "id": e.id,
                "booking_id": e.booking_id,
                "property_id": e.property_id,
                "event_type": e.event_type,
                "actor_user_id": e.actor_user_id,
                "actor_role": e.actor_role,
                "management_authority_at_decision": e.management_authority_at_decision,
                "comment": e.comment,
                "created_at": e.created_at,
            }
            for e in events
        ]
    return item


# ---------------------------------------------------------------------------
# Manager Dashboard
# ---------------------------------------------------------------------------

@router.get("/manager/dashboard")
def manager_dashboard(
    db: Session = Depends(get_db),
    user: User = Depends(require_canonical_roles("property_manager", "super_admin")),
):
    accessible = get_accessible_property_ids(db, user)
    if accessible is not None and not accessible:
        properties: List[Property] = []
    elif accessible is not None:
        properties = db.query(Property).filter(Property.id.in_(accessible)).all()
    else:
        properties = db.query(Property).all()

    p_ids = [p.id for p in properties]
    summaries = [serialize_property_summary(db, p) for p in properties]
    total_units = sum(s["total_units"] for s in summaries)

    active_tenants = (
        db.query(TenantOccupancy.tenant_id)
        .filter(TenantOccupancy.property_id.in_(p_ids), TenantOccupancy.status == "active")
        .distinct()
        .count()
        if p_ids
        else 0
    )

    bookings = (
        db.query(MaintenanceRequest)
        .filter(MaintenanceRequest.property_id.in_(p_ids))
        .order_by(MaintenanceRequest.created_at.desc())
        .all()
        if p_ids
        else []
    )
    meta_by_bid = (
        {
            m.booking_id: m
            for m in db.query(ComplaintMeta)
            .filter(ComplaintMeta.booking_id.in_([b.id for b in bookings]))
            .all()
        }
        if bookings
        else {}
    )

    tier_counts = {"tier_1": 0, "tier_2": 0, "tier_3": 0}
    open_complaints = 0
    critical_complaints = 0
    awaiting_review = 0
    for b in bookings:
        meta = meta_by_bid.get(b.id)
        tier = normalize_tier(meta.tier) if meta else None
        if tier in tier_counts:
            tier_counts[tier] += 1
        if b.status in ("open", "assigned", "in_progress"):
            open_complaints += 1
            if tier == "tier_1" or (meta and meta.is_emergency):
                critical_complaints += 1
        if b.status == "open":
            awaiting_review += 1

    repairs = (
        db.query(RepairJob).filter(RepairJob.property_id.in_(p_ids)).all() if p_ids else []
    )
    active_repairs = sum(
        1
        for r in repairs
        if r.status
        in (
            "assigned",
            "accepted",
            "in_progress",
            "waiting_for_approval",
            "rework_required",
            "rework_in_progress",
        )
    )
    awaiting_assignment = sum(1 for r in repairs if r.status == "awaiting_assignment")
    awaiting_verification = sum(
        1
        for r in repairs
        if r.status in ("awaiting_verification", "pending_tenant_verification", "rework_completed")
    )
    completed_repairs = sum(1 for r in repairs if r.status in ("completed", "verified", "closed"))

    approvals = (
        db.query(RepairApproval)
        .filter(
            RepairApproval.property_id.in_(p_ids),
            RepairApproval.status.in_(("pending", "more_info_requested")),
        )
        .order_by(RepairApproval.created_at.desc())
        .all()
        if p_ids
        else []
    )

    tech_users = db.query(User).filter(User.role == Role.service_provider, User.is_active.is_(True)).all()

    return {
        "kpis": {
            "total_assigned_properties": len(properties),
            "total_units_managed": total_units,
            "active_tenants": active_tenants,
            "open_complaints": open_complaints,
            "critical_complaints": critical_complaints,
            "active_repair_jobs": active_repairs,
            "pending_owner_approvals": len(approvals),
            "completed_repairs": completed_repairs,
        },
        "properties": summaries,
        "complaint_overview": {
            "by_tier": tier_counts,
            "awaiting_review": awaiting_review,
            "in_progress": active_repairs,
            "resolved": completed_repairs,
        },
        "daily_operations": {
            "new_complaints": awaiting_review,
            "requiring_technician_assignment": awaiting_assignment,
            "repairs_in_progress": active_repairs,
            "awaiting_verification": awaiting_verification,
        },
        "technician_summary": {
            "total_registered": len(tech_users),
            "active_jobs_assigned": active_repairs,
        },
        "pending_approvals": [_serialize_approval(db, a, include_events=False) for a in approvals[:6]],
        "recent_complaints": [_serialize_complaint(db, b) for b in bookings[:6]],
    }


# ---------------------------------------------------------------------------
# Units, Occupancies & Tenants (NO rental / payment fields)
# ---------------------------------------------------------------------------

@router.get("/manager/units")
def list_manager_units(
    property_id: Optional[int] = None,
    occupied: Optional[bool] = None,
    search: Optional[str] = None,
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=50, ge=1, le=200),
    db: Session = Depends(get_db),
    user: User = Depends(
        require_canonical_roles("property_manager", "property_owner", "super_admin")
    ),
):
    accessible = get_accessible_property_ids(db, user)
    q = db.query(Unit)
    if property_id is not None:
        assert_property_access(db, user, property_id)
        q = q.filter(Unit.property_id == property_id)
    elif accessible is not None:
        if not accessible:
            return paginate_items([], page, page_size)
        q = q.filter(Unit.property_id.in_(accessible))

    rows: List[Dict[str, Any]] = []
    for unit in q.order_by(Unit.property_id.asc(), Unit.unit_number.asc()).all():
        prop = db.get(Property, unit.property_id)
        u_meta = db.get(UnitDetailMeta, unit.id)
        occ = (
            db.query(TenantOccupancy)
            .filter(TenantOccupancy.unit_id == unit.id, TenantOccupancy.status == "active")
            .first()
        )
        tenant = db.get(User, occ.tenant_id) if occ else None
        is_occ = tenant is not None
        if occupied is not None and is_occ != occupied:
            continue
        if search:
            low = search.strip().lower()
            if low not in unit.unit_number.lower() and low not in ((prop.title if prop else "").lower()):
                continue
        active_cmps = (
            db.query(ComplaintMeta.booking_id)
            .join(MaintenanceRequest, MaintenanceRequest.id == ComplaintMeta.booking_id)
            .filter(
                ComplaintMeta.unit_id == unit.id,
                MaintenanceRequest.status.in_(("open", "assigned", "in_progress")),
            )
            .count()
        )
        rows.append(
            {
                "id": unit.id,
                "property_id": unit.property_id,
                "property_name": prop.title if prop else None,
                "unit_number": unit.unit_number,
                "floor": unit.floor,
                "unit_type": u_meta.unit_type if u_meta else None,
                "condition": u_meta.condition if u_meta else "good",
                "occupied": is_occ,
                "tenant_name": tenant.name if tenant else None,
                "active_complaints_count": active_cmps,
            }
        )
    return paginate_items(rows, page, page_size)


@router.get("/manager/units/{unit_id}")
def get_manager_unit_detail(
    unit_id: int,
    db: Session = Depends(get_db),
    user: User = Depends(
        require_canonical_roles("property_manager", "property_owner", "super_admin")
    ),
):
    unit = db.get(Unit, unit_id)
    if not unit:
        raise HTTPException(404, "Unit not found")
    prop = assert_property_access(db, user, unit.property_id)
    u_meta = db.get(UnitDetailMeta, unit.id)
    occupancies = (
        db.query(TenantOccupancy)
        .filter(TenantOccupancy.unit_id == unit.id)
        .order_by(TenantOccupancy.move_in_date.desc())
        .all()
    )
    complaint_ids = [
        r[0] for r in db.query(ComplaintMeta.booking_id).filter(ComplaintMeta.unit_id == unit.id).all()
    ]
    complaints = (
        db.query(MaintenanceRequest).filter(MaintenanceRequest.id.in_(complaint_ids)).all()
        if complaint_ids
        else []
    )
    assets = db.query(PropertyAsset).filter(PropertyAsset.unit_id == unit.id).all()

    return {
        "id": unit.id,
        "property_id": unit.property_id,
        "property_name": prop.title,
        "unit_number": unit.unit_number,
        "floor": unit.floor,
        "unit_type": u_meta.unit_type if u_meta else None,
        "condition": u_meta.condition if u_meta else "good",
        "notes": u_meta.notes if u_meta else None,
        "occupancies": [
            {
                "id": o.id,
                "tenant_id": o.tenant_id,
                "tenant_name": (db.get(User, o.tenant_id).name if db.get(User, o.tenant_id) else None),
                "status": o.status,
                "move_in_date": o.move_in_date,
                "move_out_date": o.move_out_date,
            }
            for o in occupancies
        ],
        "complaints": [_serialize_complaint(db, b) for b in complaints],
        "assets": [
            {"id": a.id, "name": a.name, "category": a.category, "condition": a.condition}
            for a in assets
        ],
    }


@router.post("/manager/occupancies", status_code=201)
def create_tenant_occupancy(
    data: TenantOccupancyCreateIn,
    db: Session = Depends(get_db),
    user: User = Depends(
        require_canonical_roles("property_manager", "property_owner", "super_admin")
    ),
):
    unit = db.get(Unit, data.unit_id)
    if not unit:
        raise HTTPException(404, "Unit not found")
    assert_property_access(db, user, unit.property_id)

    tenant = db.get(User, data.tenant_id)
    if not tenant or canonical_role(tenant.role) != "tenant":
        raise HTTPException(400, "Target user must have tenant role")

    if data.status == "active":
        existing_active = (
            db.query(TenantOccupancy)
            .filter(TenantOccupancy.unit_id == unit.id, TenantOccupancy.status == "active")
            .first()
        )
        if existing_active:
            raise HTTPException(409, "Unit already has an active tenant occupancy")

    occ = TenantOccupancy(
        property_id=unit.property_id,
        unit_id=unit.id,
        tenant_id=tenant.id,
        status=data.status,
        move_in_date=data.move_in_date,
    )
    db.add(occ)
    db.commit()
    db.refresh(occ)
    return {
        "id": occ.id,
        "property_id": occ.property_id,
        "unit_id": occ.unit_id,
        "tenant_id": occ.tenant_id,
        "status": occ.status,
        "move_in_date": occ.move_in_date,
        "move_out_date": occ.move_out_date,
    }


@router.post("/manager/occupancies/{occ_id}/end")
def end_tenant_occupancy(
    occ_id: int,
    data: TenantOccupancyEndIn,
    db: Session = Depends(get_db),
    user: User = Depends(
        require_canonical_roles("property_manager", "property_owner", "super_admin")
    ),
):
    occ = db.get(TenantOccupancy, occ_id)
    if not occ:
        raise HTTPException(404, "Occupancy record not found")
    assert_property_access(db, user, occ.property_id)
    if data.move_out_date < occ.move_in_date:
        raise HTTPException(400, "move_out_date cannot be before move_in_date")
    occ.status = "ended"
    occ.move_out_date = data.move_out_date
    db.commit()
    return {
        "id": occ.id,
        "status": occ.status,
        "move_in_date": occ.move_in_date,
        "move_out_date": occ.move_out_date,
    }


@router.get("/manager/tenants")
def list_manager_tenants(
    property_id: Optional[int] = None,
    unit_id: Optional[int] = None,
    search: Optional[str] = None,
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=50, ge=1, le=200),
    db: Session = Depends(get_db),
    user: User = Depends(
        require_canonical_roles("property_manager", "property_owner", "super_admin")
    ),
):
    accessible = get_accessible_property_ids(db, user)
    q = db.query(TenantOccupancy).filter(TenantOccupancy.status == "active")
    if property_id is not None:
        assert_property_access(db, user, property_id)
        q = q.filter(TenantOccupancy.property_id == property_id)
    elif accessible is not None:
        if not accessible:
            return paginate_items([], page, page_size)
        q = q.filter(TenantOccupancy.property_id.in_(accessible))
    if unit_id is not None:
        q = q.filter(TenantOccupancy.unit_id == unit_id)

    items: List[Dict[str, Any]] = []
    for occ in q.all():
        tenant = db.get(User, occ.tenant_id)
        prop = db.get(Property, occ.property_id)
        unit = db.get(Unit, occ.unit_id)
        if not tenant:
            continue
        if search:
            low = search.strip().lower()
            if low not in tenant.name.lower() and low not in tenant.email.lower():
                continue
        active_cmps = (
            db.query(MaintenanceRequest.id)
            .filter(
                MaintenanceRequest.raised_by == tenant.id,
                MaintenanceRequest.property_id == occ.property_id,
                MaintenanceRequest.status.in_(("open", "assigned", "in_progress")),
            )
            .count()
        )
        items.append(
            {
                "id": tenant.id,
                "name": tenant.name,
                "email": tenant.email,
                "phone": tenant.phone,
                "property_id": occ.property_id,
                "property_name": prop.title if prop else None,
                "unit_id": occ.unit_id,
                "unit_number": unit.unit_number if unit else None,
                "occupancy_status": occ.status,
                "move_in_date": occ.move_in_date,
                "active_complaints_count": active_cmps,
                "is_active": bool(tenant.is_active),
            }
        )
    return paginate_items(items, page, page_size)


@router.post("/tenants", status_code=201)
def create_tenant_account(
    data: TenantCreateIn,
    db: Session = Depends(get_db),
    user: User = Depends(
        require_canonical_roles("property_owner", "property_manager", "super_admin")
    ),
):
    """Create a tenant login account scoped to an owned/assigned property.

    - Strictly forces `Role.tenant` (cannot escalate to owner/manager/admin).
    - Hashes password with bcrypt before saving; never stores plaintext.
    - Returns the initial login credentials ONCE in the response so the owner
      or manager can share them securely with the tenant.
    """
    prop = assert_property_access(db, user, data.property_id)

    unit: Optional[Unit] = None
    if data.unit_id is not None:
        unit = db.get(Unit, data.unit_id)
        if not unit or unit.property_id != prop.id:
            raise HTTPException(400, "Selected unit does not belong to this property")
        existing_active = (
            db.query(TenantOccupancy)
            .filter(TenantOccupancy.unit_id == unit.id, TenantOccupancy.status == "active")
            .first()
        )
        if existing_active:
            raise HTTPException(409, "Selected unit already has an active tenant occupancy")

    email = data.email.lower()
    if db.query(User).filter(User.email == email).first():
        raise HTTPException(409, "An account with this email/username is already registered")

    generated = False
    if data.password:
        plain_password = data.password
    else:
        plain_password = f"Pv@{secrets.token_urlsafe(8)}"
        generated = True

    tenant = User(
        name=data.name.strip(),
        email=email,
        phone=(data.phone or "").strip() or None,
        password_hash=hash_password(plain_password),
        role=Role.tenant,
        is_active=True,
    )
    db.add(tenant)
    db.flush()

    get_or_create_portal_profile(db, tenant.id)
    get_or_create_notification_prefs(db, tenant.id)
    sync_role_table(db, tenant)

    occupancy: Optional[TenantOccupancy] = None
    if unit is not None:
        occupancy = TenantOccupancy(
            property_id=prop.id,
            unit_id=unit.id,
            tenant_id=tenant.id,
            status="active",
            move_in_date=data.move_in_date or date.today(),
        )
        db.add(occupancy)

    create_notification(
        db,
        user_id=user.id,
        title="Tenant Account Created",
        message=f"Created tenant login for {tenant.name} ({tenant.email}) at {prop.title}.",
        notif_type="info",
        entity_type="property",
        entity_id=prop.id,
    )

    db.commit()
    db.refresh(tenant)

    return {
        "tenant": {
            "id": tenant.id,
            "name": tenant.name,
            "email": tenant.email,
            "phone": tenant.phone,
            "role": "tenant",
            "property_id": prop.id,
            "property_name": prop.title,
            "unit_id": unit.id if unit else None,
            "unit_number": unit.unit_number if unit else None,
            "occupancy_status": occupancy.status if occupancy else "unassigned",
            "move_in_date": occupancy.move_in_date if occupancy else None,
            "is_active": bool(tenant.is_active),
        },
        "credentials": {
            "login_email": tenant.email,
            "password": plain_password,
            "role": "tenant",
            "generated": generated,
        },
    }


@router.get("/manager/technicians")
def list_manager_technicians(
    specialty: Optional[str] = None,
    available: Optional[bool] = None,
    search: Optional[str] = None,
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=50, ge=1, le=200),
    db: Session = Depends(get_db),
    _: User = Depends(require_canonical_roles("property_manager", "super_admin")),
):
    techs = db.query(User).filter(User.role == Role.service_provider, User.is_active.is_(True)).all()
    items: List[Dict[str, Any]] = []
    for tech in techs:
        pro = db.get(ProProfile, tech.id)
        pro_data = pro.data if pro and isinstance(pro.data, dict) else {}
        skills_raw = pro_data.get("skills") or [
            normalize_skill_to_app(s) for s in (tech.service_type or "").split(",") if s.strip()
        ]
        is_avail = pro_data.get("available") if "available" in pro_data else None
        if available is not None and is_avail is not available:
            continue
        if specialty:
            sp_low = specialty.strip().lower()
            if not any(sp_low in str(s).lower() for s in skills_raw):
                continue
        if search:
            low = search.strip().lower()
            if low not in tech.name.lower() and not any(low in str(s).lower() for s in skills_raw):
                continue

        active_count = (
            db.query(RepairJob.id)
            .filter(
                RepairJob.technician_id == tech.id,
                RepairJob.status.in_(
                    (
                        "assigned",
                        "accepted",
                        "in_progress",
                        "rework_required",
                        "rework_in_progress",
                    )
                ),
            )
            .count()
        )
        completed_count = (
            db.query(RepairJob.id)
            .filter(
                RepairJob.technician_id == tech.id,
                RepairJob.status.in_(("completed", "verified", "closed")),
            )
            .count()
        )
        items.append(
            {
                "id": tech.id,
                "name": tech.name,
                "email": tech.email,
                "phone": tech.phone,
                "skills": skills_raw,
                "service_area": pro_data.get("service_area"),
                "experience_years": pro_data.get("experience_years"),
                "available": is_avail,
                "active_job_count": active_count,
                "completed_job_count": completed_count,
            }
        )
    return paginate_items(items, page, page_size)


# ---------------------------------------------------------------------------
# Complaints Management
# ---------------------------------------------------------------------------

@router.post("/complaints", status_code=201)
def create_portal_complaint(
    data: ComplaintCreateIn,
    db: Session = Depends(get_db),
    user: User = Depends(
        require_canonical_roles("tenant", "property_manager", "property_owner", "super_admin")
    ),
    idempotency_key: Optional[str] = Header(default=None, alias="Idempotency-Key"),
):
    clean_idem_key = (
        idempotency_key.strip()
        if isinstance(idempotency_key, str) and idempotency_key.strip()
        else None
    )

    if data.booking_id is not None:
        existing_booking = db.get(MaintenanceRequest, data.booking_id)
        if not existing_booking:
            raise HTTPException(404, "Complaint not found")
        assert_booking_access(db, user, existing_booking)
        existing_extra = db.get(JobExtra, existing_booking.id)
        if (
            existing_extra is not None
            and isinstance(existing_extra.data, dict)
            and isinstance(existing_extra.data.get("workflow"), dict)
            and existing_extra.data["workflow"].get("initialized") is True
            and existing_extra.data["workflow"].get("processing_status") == "completed"
        ):
            return _serialize_complaint(db, existing_booking, include_detail=True)

        existing_meta = db.get(ComplaintMeta, existing_booking.id)
        complaint_text = (
            f"{existing_booking.title}\n{existing_booking.description}".strip()
            if existing_booking.description
            else existing_booking.title
        )
        booking, _, _, _, _ = execute_unified_triage_and_workflow(
            db,
            booking_id=existing_booking.id,
            complaint_text=complaint_text,
            resolved_property_id=existing_booking.property_id,
            resolved_unit_id=existing_meta.unit_id if existing_meta else data.unit_id,
            category=data.category.strip(),
            is_retry=True,
            idempotency_key=clean_idem_key,
        )
        return _serialize_complaint(db, booking, include_detail=True)

    if clean_idem_key:
        idem_booking = find_booking_by_idempotency_key(
            db, user_id=user.id, idempotency_key=clean_idem_key
        )
        if idem_booking is not None:
            return _serialize_complaint(db, idem_booking, include_detail=True)

    prop = assert_property_access(db, user, data.property_id)
    if data.unit_id is not None:
        unit = db.get(Unit, data.unit_id)
        if not unit or unit.property_id != prop.id:
            raise HTTPException(400, "Unit does not belong to the specified property")

    if data.service_type != "general" and data.service_type not in SERVICE_TYPES:
        raise HTTPException(400, "Invalid service type")

    # Never trust client-supplied `tier` or `is_emergency` to set authority/safety classifications.
    booking = MaintenanceRequest(
        property_id=prop.id,
        raised_by=user.id,
        title=data.title.strip(),
        description=(data.description or "").strip() or None,
        priority="normal",
        service_type=data.service_type,
        address=prop.address or f"{prop.title}, {prop.area}",
        scheduled_date=data.scheduled_date,
        time_slot=data.time_slot,
        status="open",
    )
    db.add(booking)
    db.commit()
    db.refresh(booking)

    complaint_text = (
        f"{booking.title}\n{booking.description}".strip()
        if booking.description
        else booking.title
    )
    booking, _, _, _, _ = execute_unified_triage_and_workflow(
        db,
        booking_id=booking.id,
        complaint_text=complaint_text,
        resolved_property_id=prop.id,
        resolved_unit_id=data.unit_id,
        category=data.category.strip(),
        is_retry=False,
        idempotency_key=clean_idem_key,
    )

    db.refresh(booking)
    return _serialize_complaint(db, booking, include_detail=True)


@router.get("/complaints")
def list_portal_complaints(
    property_id: Optional[int] = None,
    unit_id: Optional[int] = None,
    tier: Optional[str] = None,
    status: Optional[str] = None,
    category: Optional[str] = None,
    search: Optional[str] = None,
    date_from: Optional[date] = None,
    date_to: Optional[date] = None,
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=20, ge=1, le=100),
    db: Session = Depends(get_db),
    user: User = Depends(
        require_canonical_roles("property_owner", "property_manager", "tenant", "super_admin")
    ),
):
    c_role = canonical_role(user.role)
    q = db.query(MaintenanceRequest)
    if c_role == "tenant":
        q = q.filter(MaintenanceRequest.raised_by == user.id)
    else:
        accessible = get_accessible_property_ids(db, user)
        if property_id is not None:
            assert_property_access(db, user, property_id)
            q = q.filter(MaintenanceRequest.property_id == property_id)
        elif accessible is not None:
            if not accessible:
                return paginate_items([], page, page_size)
            q = q.filter(MaintenanceRequest.property_id.in_(accessible))

    rows = [
        _serialize_complaint(db, b)
        for b in q.order_by(MaintenanceRequest.created_at.desc(), MaintenanceRequest.id.desc()).all()
    ]

    if unit_id is not None:
        rows = [r for r in rows if r["unit_id"] == unit_id]
    if tier:
        t_norm = normalize_tier(tier)
        rows = [r for r in rows if r["tier"] == t_norm]
    if status:
        s_low = status.strip().lower()
        rows = [r for r in rows if (r["status"] or "").lower() == s_low]
    if category:
        c_low = category.strip().lower()
        rows = [r for r in rows if (r["category"] or "").lower() == c_low]
    if date_from:
        rows = [r for r in rows if r["created_at"].date() >= date_from]
    if date_to:
        rows = [r for r in rows if r["created_at"].date() <= date_to]
    if search:
        q_low = search.strip().lower()
        rows = [
            r
            for r in rows
            if q_low in (r["title"] or "").lower()
            or q_low in (r["property_name"] or "").lower()
            or q_low in str(r["id"])
        ]

    return paginate_items(rows, page, page_size)


@router.get("/complaints/{booking_id}")
def get_portal_complaint(
    booking_id: int,
    db: Session = Depends(get_db),
    user: User = Depends(get_portal_user),
):
    booking = db.get(MaintenanceRequest, booking_id)
    if not booking:
        raise HTTPException(404, "Complaint not found")
    assert_booking_access(db, user, booking)
    mask = canonical_role(user.role) == "technician"
    return _serialize_complaint(db, booking, include_detail=True, mask_tenant=mask)


@router.post("/complaints/{booking_id}/notes", status_code=201)
def add_complaint_note(
    booking_id: int,
    data: ComplaintNoteCreateIn,
    db: Session = Depends(get_db),
    user: User = Depends(
        require_canonical_roles("property_manager", "property_owner", "super_admin")
    ),
):
    booking = db.get(MaintenanceRequest, booking_id)
    if not booking:
        raise HTTPException(404, "Complaint not found")
    assert_booking_access(db, user, booking)

    note = ComplaintNote(
        booking_id=booking.id,
        author_user_id=user.id,
        author_role=canonical_role(user.role),
        note=data.note.strip(),
        visibility=data.visibility,
    )
    db.add(note)
    db.commit()
    return _serialize_complaint(db, booking, include_detail=True)


@router.patch("/complaints/{booking_id}/status")
def update_complaint_status(
    booking_id: int,
    data: ComplaintStatusUpdateIn,
    db: Session = Depends(get_db),
    user: User = Depends(require_canonical_roles("property_manager", "super_admin")),
):
    with _booking_mutex(booking_id):
        booking = _lock_booking_row(db, booking_id)
        if not booking:
            raise HTTPException(404, "Complaint not found")
        assert_booking_access(db, user, booking)

        meta = db.get(ComplaintMeta, booking.id)
        if not meta:
            meta = ComplaintMeta(booking_id=booking.id, category=booking.service_type)
            db.add(meta)
            db.flush()

        # Safety Lock: Never allow manual downgrade of Tier 1 or mutation of AI-classified tiers.
        if data.requested_tier:
            req_norm = normalize_tier(data.requested_tier)
            cur_norm = normalize_tier(meta.tier) if meta.tier else None
            if meta.safety_locked or cur_norm == "tier_1":
                if req_norm != "tier_1":
                    raise HTTPException(
                        403,
                        "Tier 1 critical safety complaints cannot be downgraded manually",
                    )
            elif has_active_workflow(db, booking.id) and cur_norm and req_norm != cur_norm:
                raise HTTPException(
                    403,
                    "AI-classified complaint tiers cannot be overridden manually",
                )
            elif not meta.safety_locked and cur_norm is None:
                meta.tier = req_norm

        if data.status == "verified":
            raise HTTPException(
                403,
                "Direct verification via complaint status is disabled pending mandatory tenant verification (Step 1D)",
            )

        linked_repair = db.query(RepairJob).filter(RepairJob.booking_id == booking.id).first()
        if data.status == "completed" and (linked_repair is not None or has_active_workflow(db, booking.id)):
            validate_repair_status_bypass_guard(
                target_status="completed",
                current_repair_status=linked_repair.status if linked_repair is not None else None,
                actor_role=canonical_role(user.role),
            )

        if data.status == "rejected":
            cancel_workflow_booking(
                db,
                booking.id,
                user,
                reason=data.note,
                allow_in_progress=True,
                commit=False,
            )
            meta.workflow_status = "rejected"
        else:
            mapped_booking_status = _WORKFLOW_TO_BOOKING_STATUS.get(data.status)
            if mapped_booking_status == "assigned" or data.status == "technician_assigned":
                validate_staff_status_assigned_transition(db, booking)
                booking.status = "assigned"
            elif mapped_booking_status == "in_progress" or data.status == "in_progress":
                assert_repair_start_authorized(db, booking)
                booking.status = "in_progress"
            elif data.status == "completed":
                if booking.status != "in_progress":
                    raise HTTPException(
                        409,
                        "Complaint cannot be marked completed before authorized repair is in_progress",
                    )
                booking.status = "completed"
            elif data.status == "approved" and has_active_workflow(db, booking.id):
                ex = db.get(JobExtra, booking.id)
                wf = ex.data.get("workflow") if ex and isinstance(ex.data, dict) else {}
                if wf.get("owner_approval_required") and wf.get("owner_approval_status") != "approved":
                    raise HTTPException(
                        409,
                        "Cannot mark complaint approved before authoritative management approval",
                    )
            meta.workflow_status = data.status

        if data.note:
            db.add(
                ComplaintNote(
                    booking_id=booking.id,
                    author_user_id=user.id,
                    author_role=canonical_role(user.role),
                    note=data.note.strip(),
                    visibility="internal",
                )
            )
        cmp_outbox_ids: list[int] = []
        if data.status in ("in_progress", "completed"):
            ev_key = "repair.completion_submitted" if data.status == "completed" else "repair.status_changed"
            cat = "verification" if data.status == "completed" else "repair"
            row_ob = enqueue_workflow_outbox_event(
                db,
                event_identifier=f"{ev_key}:{booking.id}:{data.status}",
                event_key=ev_key,
                category=cat,
                property_id=booking.property_id,
                booking_id=booking.id,
                actor_user_id=user.id,
                payload={"repair_status": data.status, "technician_id": booking.assigned_to},
            )
            if row_ob is not None:
                cmp_outbox_ids.append(row_ob.id)
        db.commit()
        db.refresh(booking)
        dispatch_workflow_notification_events_after_commit(db, event_ids=cmp_outbox_ids or None)
        return _serialize_complaint(db, booking, include_detail=True)


# ---------------------------------------------------------------------------
# Repairs & Verification
# ---------------------------------------------------------------------------

@router.get("/repairs")
def list_portal_repairs(
    property_id: Optional[int] = None,
    status: Optional[str] = None,
    priority: Optional[str] = None,
    technician_id: Optional[int] = None,
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=20, ge=1, le=100),
    db: Session = Depends(get_db),
    user: User = Depends(
        require_canonical_roles("property_owner", "property_manager", "technician", "super_admin")
    ),
):
    c_role = canonical_role(user.role)
    q = db.query(RepairJob)
    if c_role == "technician":
        q = q.filter(RepairJob.technician_id == user.id)
    else:
        accessible = get_accessible_property_ids(db, user)
        if property_id is not None:
            assert_property_access(db, user, property_id)
            q = q.filter(RepairJob.property_id == property_id)
        elif accessible is not None:
            if not accessible:
                return paginate_items([], page, page_size)
            q = q.filter(RepairJob.property_id.in_(accessible))

    if status:
        q = q.filter(RepairJob.status == status)
    if priority:
        q = q.filter(RepairJob.priority == normalize_tier(priority))
    if technician_id is not None and c_role != "technician":
        q = q.filter(RepairJob.technician_id == technician_id)

    rows = q.order_by(RepairJob.created_at.desc(), RepairJob.id.desc()).all()
    return paginate_items([_serialize_repair(db, r) for r in rows], page, page_size)


@router.get("/repairs/{repair_id}")
def get_portal_repair(
    repair_id: int,
    db: Session = Depends(get_db),
    user: User = Depends(
        require_canonical_roles("property_owner", "property_manager", "technician", "super_admin")
    ),
):
    job = db.get(RepairJob, repair_id)
    if not job:
        raise HTTPException(404, "Repair job not found")
    c_role = canonical_role(user.role)
    if c_role == "technician":
        if job.technician_id != user.id:
            raise HTTPException(403, "You can only access your assigned repair jobs")
    else:
        assert_property_access(db, user, job.property_id)
    return _serialize_repair(db, job, include_detail=True)


@router.post("/repairs/{repair_id}/assign")
def assign_repair_technician(
    repair_id: int,
    data: RepairAssignIn,
    db: Session = Depends(get_db),
    user: User = Depends(require_canonical_roles("property_manager", "super_admin")),
):
    job = db.get(RepairJob, repair_id)
    if not job:
        raise HTTPException(404, "Repair job not found")
    assert_property_access(db, user, job.property_id)

    tech = db.get(User, data.technician_id)
    if not tech or canonical_role(tech.role) != "technician":
        raise HTTPException(400, "Target user must have technician role")
    if not tech.is_active:
        raise HTTPException(400, "Target technician user is inactive")

    # Enforce authoritative Tier 1/2/3 workflow approval & technician acceptance gates.
    assign_workflow_booking_by_staff(db, job.booking_id, tech)

    with _booking_mutex(job.booking_id):
        job = db.query(RepairJob).filter(RepairJob.id == repair_id).with_for_update().first()
        if not job:
            raise HTTPException(404, "Repair job not found")
        if data.scheduled_at is not None:
            job.scheduled_at = data.scheduled_at
        if data.estimated_cost_aed is not None:
            job.estimated_cost_aed = data.estimated_cost_aed
        if data.notes:
            latest_assign = (
                db.query(TechnicianAssignment)
                .filter(
                    TechnicianAssignment.repair_job_id == job.id,
                    TechnicianAssignment.technician_id == tech.id,
                    TechnicianAssignment.status == "active",
                )
                .order_by(TechnicianAssignment.id.desc())
                .first()
            )
            if latest_assign is not None:
                latest_assign.notes = data.notes.strip()

        db.commit()
        db.refresh(job)
        return _serialize_repair(db, job, include_detail=True)


@router.patch("/repairs/{repair_id}/status")
def update_repair_status(
    repair_id: int,
    data: RepairStatusUpdateIn,
    db: Session = Depends(get_db),
    user: User = Depends(require_canonical_roles("property_manager", "technician", "super_admin")),
):
    job_peek = db.get(RepairJob, repair_id)
    if not job_peek:
        raise HTTPException(404, "Repair job not found")
    c_role = canonical_role(user.role)

    with _booking_mutex(job_peek.booking_id):
        booking = _lock_booking_row(db, job_peek.booking_id)
        job = db.query(RepairJob).filter(RepairJob.id == repair_id).with_for_update().first()
        if not job or not booking:
            raise HTTPException(404, "Repair job not found")

        if c_role == "technician":
            if job.technician_id != user.id:
                raise HTTPException(403, "You can only update your assigned repair jobs")
            allowed = _TECH_ALLOWED_REPAIR_NEXT.get(job.status, set())
            if data.status not in allowed:
                raise HTTPException(409, f"Cannot move repair from {job.status} to {data.status}")
        else:
            assert_property_access(db, user, job.property_id)

        validate_repair_status_bypass_guard(
            target_status=data.status,
            current_repair_status=job.status,
            actor_role=c_role,
        )

        if data.status == "assigned":
            validate_staff_status_assigned_transition(db, booking)
        elif data.status == "in_progress":
            assert_repair_start_authorized(db, booking)
        elif data.status in ("completed", "awaiting_verification"):
            if booking.status != "in_progress" and job.status not in (
                "in_progress",
                "rework_required",
                "completed",
            ):
                raise HTTPException(
                    409,
                    "Repair work must be authorized and in_progress before completion or verification",
                )

        now = utc_now()
        prev_status = job.status
        if data.status == "cancelled":
            cancel_workflow_booking(
                db, booking.id, user, reason=data.note, allow_in_progress=True, commit=False
            )
            job.status = "cancelled"
        else:
            job.status = data.status
            if data.technician_notes is not None:
                job.technician_notes = data.technician_notes.strip() or None
            if data.estimated_cost_aed is not None and c_role != "technician":
                job.estimated_cost_aed = data.estimated_cost_aed
            if data.actual_cost_aed is not None:
                job.actual_cost_aed = data.actual_cost_aed
            if data.status == "in_progress":
                booking.status = "in_progress"
                if job.started_at is None:
                    job.started_at = now
            elif data.status == "completed":
                booking.status = "completed"
                job.completed_at = now
            elif data.status == "awaiting_verification":
                job.completed_at = now

            meta = db.get(ComplaintMeta, job.booking_id)
            if meta and data.status in (
                "in_progress",
                "completed",
                "awaiting_verification",
                "waiting_for_approval",
            ):
                meta.workflow_status = (
                    "awaiting_approval" if data.status == "waiting_for_approval" else data.status
                )

            db.add(
                RepairStatusEvent(
                    repair_job_id=job.id,
                    from_status=prev_status,
                    to_status=data.status,
                    actor_user_id=user.id,
                    actor_role=c_role,
                    note=(data.note or "").strip() or None,
                )
            )
        rep_outbox_ids: list[int] = []
        if data.status in ("in_progress", "rework_required"):
            row_ob = enqueue_workflow_outbox_event(
                db,
                event_identifier=f"repair.status_changed:{booking.id}:{job.id}:{data.status}:{int(job.rework_count or 0)}",
                event_key="repair.status_changed",
                category="verification" if data.status == "rework_required" else "repair",
                property_id=job.property_id,
                booking_id=booking.id,
                actor_user_id=user.id,
                payload={
                    "repair_job_id": job.id,
                    "repair_status": data.status,
                    "technician_id": job.technician_id,
                },
            )
            if row_ob is not None:
                rep_outbox_ids.append(row_ob.id)
        elif data.status in ("completed", "awaiting_verification"):
            row_comp = enqueue_workflow_outbox_event(
                db,
                event_identifier=f"repair.completion_submitted:{booking.id}:{job.id}:{int(job.rework_count or 0)}",
                event_key="repair.completion_submitted",
                category="verification",
                property_id=job.property_id,
                booking_id=booking.id,
                actor_user_id=user.id,
                payload={
                    "repair_job_id": job.id,
                    "repair_status": data.status,
                    "technician_id": job.technician_id,
                },
            )
            if row_comp is not None:
                rep_outbox_ids.append(row_comp.id)
            if data.status == "awaiting_verification":
                row_ver = enqueue_workflow_outbox_event(
                    db,
                    event_identifier=f"repair.verification_required:{booking.id}:{job.id}:{int(job.rework_count or 0)}",
                    event_key="repair.verification_required",
                    category="verification",
                    property_id=job.property_id,
                    booking_id=booking.id,
                    actor_user_id=user.id,
                    payload={
                        "repair_job_id": job.id,
                        "repair_status": data.status,
                        "technician_id": job.technician_id,
                    },
                )
                if row_ver is not None:
                    rep_outbox_ids.append(row_ver.id)
        db.commit()
        db.refresh(job)
        dispatch_workflow_notification_events_after_commit(db, event_ids=rep_outbox_ids or None)
        return _serialize_repair(db, job, include_detail=True)


@router.post("/repairs/{repair_id}/verify")
def verify_repair_job(
    repair_id: int,
    data: RepairVerifyIn,
    db: Session = Depends(get_db),
    user: User = Depends(
        require_canonical_roles("property_manager", "property_owner", "super_admin")
    ),
):
    job = db.get(RepairJob, repair_id)
    if not job:
        raise HTTPException(404, "Repair job not found")
    assert_property_access(db, user, job.property_id)

    # Phase 2 Step 2 & Step 4 safeguard: Owner/Manager cannot bypass mandatory tenant verification.
    raise HTTPException(
        403,
        "Owner/Manager direct repair verification is disabled; mandatory tenant verification via /tenant-verification is required.",
    )


@router.post("/repairs/{repair_id}/completion")
def submit_repair_completion_endpoint(
    repair_id: int,
    data: RepairCompletionIn,
    db: Session = Depends(get_db),
    user: User = Depends(get_portal_user),
):
    return submit_repair_completion(
        db,
        repair_id=repair_id,
        technician=user,
        work_summary=data.work_summary,
        technician_notes=data.technician_notes,
        actual_cost_aed=data.actual_cost_aed,
        evidence_image_ids=data.evidence_image_ids,
        require_after_evidence=True,
        is_rework=False,
    )


@router.get("/repairs/{repair_id}/submissions")
def list_repair_submissions_endpoint(
    repair_id: int,
    db: Session = Depends(get_db),
    user: User = Depends(get_portal_user),
):
    return list_repair_submissions(db, repair_id=repair_id, user=user)


@router.post("/repairs/{repair_id}/tenant-verification")
def submit_tenant_verification_endpoint(
    repair_id: int,
    data: TenantRepairVerificationIn,
    db: Session = Depends(get_db),
    user: User = Depends(get_portal_user),
):
    return submit_tenant_verification(
        db,
        repair_id=repair_id,
        tenant=user,
        decision=data.decision,
        rating=data.rating,
        rejection_category=data.rejection_category,
        reason=data.reason,
        comments=data.comments,
    )


@router.get("/repairs/{repair_id}/verification-history")
def get_repair_verification_history_endpoint(
    repair_id: int,
    db: Session = Depends(get_db),
    user: User = Depends(get_portal_user),
):
    return get_repair_verification_history(db, repair_id=repair_id, user=user)


@router.post("/repairs/{repair_id}/rework/start")
def start_repair_rework_endpoint(
    repair_id: int,
    data: ReworkStartIn = ReworkStartIn(),
    db: Session = Depends(get_db),
    user: User = Depends(get_portal_user),
):
    return start_repair_rework(
        db,
        repair_id=repair_id,
        technician=user,
        notes=data.notes,
    )


@router.post("/repairs/{repair_id}/rework/completion")
def submit_rework_completion_endpoint(
    repair_id: int,
    data: ReworkCompletionIn,
    db: Session = Depends(get_db),
    user: User = Depends(get_portal_user),
):
    return submit_repair_completion(
        db,
        repair_id=repair_id,
        technician=user,
        work_summary=data.work_summary,
        technician_notes=data.technician_notes,
        actual_cost_aed=data.actual_cost_aed,
        evidence_image_ids=data.evidence_image_ids,
        require_after_evidence=True,
        is_rework=True,
    )


@router.post("/repairs/{repair_id}/close")
def close_verified_repair_endpoint(
    repair_id: int,
    data: RepairCloseIn = RepairCloseIn(),
    db: Session = Depends(get_db),
    user: User = Depends(get_portal_user),
):
    return close_verified_repair(
        db,
        repair_id=repair_id,
        actor=user,
        closure_reason=data.closure_reason,
    )


# ---------------------------------------------------------------------------
# Owner Approvals & Immutable Event Audit Trail
# ---------------------------------------------------------------------------

@router.post("/approvals", status_code=201)
def create_approval_request(
    data: ApprovalCreateIn,
    db: Session = Depends(get_db),
    user: User = Depends(require_canonical_roles("property_manager", "super_admin")),
):
    prop = assert_property_access(db, user, data.property_id)
    if not prop.owner_id:
        raise HTTPException(400, "Property does not have an assigned owner")

    if data.booking_id is not None:
        booking = db.get(MaintenanceRequest, data.booking_id)
        if not booking or booking.property_id != prop.id:
            raise HTTPException(400, "booking_id does not belong to this property")
    if data.repair_job_id is not None:
        job = db.get(RepairJob, data.repair_job_id)
        if not job or job.property_id != prop.id:
            raise HTTPException(400, "repair_job_id does not belong to this property")

    row = RepairApproval(
        owner_id=prop.owner_id,
        property_id=prop.id,
        booking_id=data.booking_id,
        repair_job_id=data.repair_job_id,
        requested_by_user_id=user.id,
        request_type=data.request_type,
        priority=data.priority,
        title=data.title.strip(),
        description=data.description.strip(),
        estimated_amount_aed=data.estimated_amount_aed,
        is_emergency_post_review=data.is_emergency_post_review,
        technician_notes=(data.technician_notes or "").strip() or None,
        ai_recommendation=(data.ai_recommendation or "").strip() or None,
        status="pending",
    )
    db.add(row)
    db.flush()

    db.add(
        ApprovalEvent(
            approval_id=row.id,
            event_type="created",
            actor_user_id=user.id,
            actor_role=canonical_role(user.role),
            comment="Approval request submitted to Property Owner",
        )
    )
    create_notification(
        db,
        user_id=prop.owner_id,
        title=f"Approval needed: {row.title}",
        message=f"{user.name} submitted a {row.request_type.replace('_', ' ')} for {prop.title}.",
        notif_type="critical" if row.is_emergency_post_review else "warning",
        event_key="approval_requested",
        entity_type="approval",
        entity_id=row.id,
    )
    db.commit()
    db.refresh(row)
    return _serialize_approval(db, row)


@router.get("/approvals")
def list_approvals(
    property_id: Optional[int] = None,
    status: Optional[str] = None,
    request_type: Optional[str] = None,
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=20, ge=1, le=100),
    db: Session = Depends(get_db),
    user: User = Depends(
        require_canonical_roles("property_owner", "property_manager", "super_admin")
    ),
):
    accessible = get_accessible_property_ids(db, user)
    q = db.query(RepairApproval)
    if property_id is not None:
        assert_property_access(db, user, property_id)
        q = q.filter(RepairApproval.property_id == property_id)
    elif accessible is not None:
        if not accessible:
            return paginate_items([], page, page_size)
        q = q.filter(RepairApproval.property_id.in_(accessible))
    if status:
        q = q.filter(RepairApproval.status == status)
    if request_type:
        q = q.filter(RepairApproval.request_type == request_type)

    rows = q.order_by(RepairApproval.created_at.desc(), RepairApproval.id.desc()).all()
    return paginate_items([_serialize_approval(db, r) for r in rows], page, page_size)


@router.get("/approvals/{approval_id}")
def get_approval_detail(
    approval_id: int,
    db: Session = Depends(get_db),
    user: User = Depends(
        require_canonical_roles("property_owner", "property_manager", "super_admin")
    ),
):
    row = db.get(RepairApproval, approval_id)
    if not row:
        raise HTTPException(404, "Approval request not found")
    assert_property_access(db, user, row.property_id)
    return _serialize_approval(db, row, include_events=True)


def _decide_approval(
    approval_id: int,
    target_status: str,
    event_type: str,
    comment_required: bool,
    data: ApprovalDecisionIn,
    db: Session,
    user: User,
) -> Dict[str, Any]:
    row_peek = db.get(RepairApproval, approval_id)
    if not row_peek:
        raise HTTPException(404, "Approval request not found")

    cleaned_comment = (data.comment or "").strip() or None
    if comment_required and not cleaned_comment:
        raise HTTPException(400, f"A comment is required for {event_type}")

    if (
        row_peek.booking_id is not None
        and row_peek.request_type == "tier_3_management_approval"
        and has_active_workflow(db, row_peek.booking_id)
        and target_status in ("approved", "rejected")
    ):
        if row_peek.status not in ("pending", "more_info_requested"):
            raise HTTPException(409, f"Approval is already finalized as {row_peek.status}")
        record_management_approval(
            db,
            row_peek.booking_id,
            user,
            decision=target_status,
            note=cleaned_comment,
            expected_approval_id=approval_id,
        )
        refreshed = db.get(RepairApproval, approval_id)
        return _serialize_approval(db, refreshed)

    with property_mutex(row_peek.property_id):
        prop = lock_property_row(db, row_peek.property_id)
        row = (
            db.query(RepairApproval)
            .filter(RepairApproval.id == approval_id)
            .populate_existing()
            .with_for_update()
            .first()
        )
        if not row:
            raise HTTPException(404, "Approval request not found")

        auth_res = authorize_management_authority_actor(
            db, row.property_id, user, prop=prop
        )

        if row.requested_by_user_id == user.id:
            raise HTTPException(403, "Requesters cannot approve or decide their own requests")
        if row.status not in ("pending", "more_info_requested"):
            raise HTTPException(409, f"Approval is already finalized as {row.status}")

        row.status = target_status
        row.decided_by_user_id = user.id
        if target_status in ("approved", "rejected"):
            row.decided_by_role = auth_res.authority_role
            row.management_authority_at_decision = auth_res.authority.value
        row.decision_comment = cleaned_comment
        row.decided_at = utc_now()

        db.add(
            ApprovalEvent(
                approval_id=row.id,
                booking_id=row.booking_id,
                property_id=row.property_id,
                event_type=event_type,
                actor_user_id=user.id,
                actor_role=auth_res.authority_role,
                management_authority_at_decision=auth_res.authority.value,
                comment=cleaned_comment,
            )
        )
        create_notification(
            db,
            user_id=row.requested_by_user_id,
            title=f"Approval {target_status.replace('_', ' ')}: {row.title}",
            message=cleaned_comment or f"Management authority updated approval #{row.id} to {target_status}.",
            notif_type="success" if target_status == "approved" else "warning",
            event_key="info_requested" if target_status == "more_info_requested" else "approval_decided",
            entity_type="approval",
            entity_id=row.id,
        )
        db.commit()
        db.refresh(row)
        return _serialize_approval(db, row)


@router.post("/approvals/{approval_id}/approve")
def approve_request(
    approval_id: int,
    data: ApprovalDecisionIn,
    db: Session = Depends(get_db),
    user: User = Depends(require_canonical_roles("property_owner", "property_manager")),
):
    return _decide_approval(approval_id, "approved", "approved", False, data, db, user)


@router.post("/approvals/{approval_id}/reject")
def reject_request(
    approval_id: int,
    data: ApprovalDecisionIn,
    db: Session = Depends(get_db),
    user: User = Depends(require_canonical_roles("property_owner", "property_manager")),
):
    return _decide_approval(approval_id, "rejected", "rejected", True, data, db, user)


@router.post("/approvals/{approval_id}/request-info")
def request_approval_info(
    approval_id: int,
    data: ApprovalDecisionIn,
    db: Session = Depends(get_db),
    user: User = Depends(require_canonical_roles("property_owner", "property_manager")),
):
    return _decide_approval(
        approval_id, "more_info_requested", "more_info_requested", True, data, db, user
    )


@router.post("/approvals/{approval_id}/resubmit")
def resubmit_approval_request(
    approval_id: int,
    data: ApprovalResubmitIn,
    db: Session = Depends(get_db),
    user: User = Depends(require_canonical_roles("property_manager", "super_admin")),
):
    row = db.get(RepairApproval, approval_id)
    if not row:
        raise HTTPException(404, "Approval request not found")
    assert_property_access(db, user, row.property_id)
    if row.status != "more_info_requested":
        raise HTTPException(409, "Only approvals in more_info_requested can be resubmitted")

    row.status = "pending"
    if data.estimated_amount_aed is not None:
        row.estimated_amount_aed = data.estimated_amount_aed

    db.add(
        ApprovalEvent(
            approval_id=row.id,
            event_type="resubmitted",
            actor_user_id=user.id,
            actor_role=canonical_role(user.role),
            comment=data.explanation.strip(),
        )
    )
    create_notification(
        db,
        user_id=row.owner_id,
        title=f"Approval resubmitted: {row.title}",
        message=data.explanation.strip(),
        notif_type="info",
        event_key="approval_requested",
        entity_type="approval",
        entity_id=row.id,
    )
    db.commit()
    db.refresh(row)
    return _serialize_approval(db, row)
