"""`/api/v1` Owner Portal, Properties, Units & Immutable Manager Assignment routes.

Strictly excludes rental income, rent collection, owner payouts, and accounting.
"""

from __future__ import annotations

import secrets
from datetime import timedelta
from typing import Any, Dict, List, Optional

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy.orm import Session

from app.database import get_db
from app.models import (
    Lease,
    MaintenanceRequest,
    ManagementAuthority,
    Property,
    PropertyStatus,
    Role,
    Unit,
    User,
)
from app.owner_manager_deps import (
    assert_property_access,
    canonical_role,
    create_notification,
    get_accessible_property_ids,
    get_active_manager_for_property,
    get_or_create_portal_profile,
    get_portal_user,
    lock_property_row,
    normalize_tier,
    paginate_items,
    property_mutex,
    require_canonical_roles,
    sync_role_table,
    validate_manager_authority_target,
)
from app.owner_manager_models import (
    ComplaintMeta,
    MaintenanceRecord,
    ManagerAssignment,
    PropertyAsset,
    PropertyDetailMeta,
    RepairApproval,
    RepairJob,
    TenantOccupancy,
    UnitDetailMeta,
    UserPortalProfile,
    utc_now,
)
from app.schemas_portal import (
    ManagerAssignIn,
    ManagerAssignmentEndIn,
    ManagerAssignmentPatchIn,
    ManagerInviteIn,
    PortalPropertyCreateIn,
    PortalPropertyUpdateIn,
    PortalUnitCreateIn,
)
from app.security import hash_password

router = APIRouter(prefix="/api/v1", tags=["Owner Portal & Properties"])


def _count_unit_occupancy(db: Session, property_id: int) -> Dict[str, int]:
    unit_ids = [row[0] for row in db.query(Unit.id).filter(Unit.property_id == property_id).all()]
    total_units = len(unit_ids)
    if not unit_ids:
        return {"total_units": 0, "occupied_units": 0, "vacant_units": 0}
    occ_unit_ids = {
        row[0]
        for row in db.query(TenantOccupancy.unit_id)
        .filter(TenantOccupancy.property_id == property_id, TenantOccupancy.status == "active")
        .all()
    }
    lease_unit_ids = {
        row[0]
        for row in db.query(Lease.unit_id)
        .filter(Lease.unit_id.in_(unit_ids), Lease.is_active.is_(True))
        .all()
    }
    occupied = len(occ_unit_ids | lease_unit_ids)
    return {
        "total_units": total_units,
        "occupied_units": occupied,
        "vacant_units": max(0, total_units - occupied),
    }


def serialize_property_summary(
    db: Session,
    prop: Property,
    *,
    include_sensitive: bool = True,
) -> Dict[str, Any]:
    detail = db.get(PropertyDetailMeta, prop.id)
    occ = _count_unit_occupancy(db, prop.id)
    if detail and detail.total_units_override is not None and occ["total_units"] == 0:
        occ["total_units"] = int(detail.total_units_override)
        occ["vacant_units"] = max(0, occ["total_units"] - occ["occupied_units"])

    owner = db.get(User, prop.owner_id) if prop.owner_id else None
    manager = get_active_manager_for_property(db, prop.id)

    open_bookings = (
        db.query(MaintenanceRequest.id)
        .filter(
            MaintenanceRequest.property_id == prop.id,
            MaintenanceRequest.status.in_(("open", "assigned", "in_progress")),
        )
        .all()
    )
    open_ids = [row[0] for row in open_bookings]
    critical_count = 0
    if open_ids:
        critical_count = (
            db.query(ComplaintMeta.booking_id)
            .filter(
                ComplaintMeta.booking_id.in_(open_ids),
                ComplaintMeta.tier == "tier_1",
            )
            .count()
        )

    return {
        "id": prop.id,
        "owner_id": prop.owner_id,
        "owner_name": owner.name if owner else None,
        "title": prop.title,
        "property_type": prop.property_type,
        "district": (detail.district if detail and detail.district else prop.area),
        "address": prop.address,
        "status": prop.status.value if isinstance(prop.status, PropertyStatus) else str(prop.status),
        "total_units": occ["total_units"],
        "occupied_units": occ["occupied_units"],
        "vacant_units": occ["vacant_units"],
        "ownership_scope": detail.ownership_scope if detail else "full_building",
        "floors": detail.floors if detail else None,
        "bedrooms": detail.bedrooms if detail else None,
        "bathrooms": detail.bathrooms if detail else None,
        "kitchens": detail.kitchens if detail else None,
        "living_rooms": detail.living_rooms if detail else None,
        "year_built": detail.year_built if detail else None,
        "total_area_sqft": detail.total_area_sqft if detail else None,
        "makani_number": detail.makani_number if detail else None,
        "title_deed_number": (detail.title_deed_number if detail and include_sensitive else None),
        "master_community": detail.master_community if detail else None,
        "cooling_system": detail.cooling_system if detail else None,
        "dewa_premise_number": (detail.dewa_premise_number if detail and include_sensitive else None),
        "amc_status": detail.amc_status if detail else None,
        "amc_expiry_date": detail.amc_expiry_date if detail else None,
        "security_desk_phone": (detail.security_desk_phone if detail and include_sensitive else None),
        "emergency_access_notes": (
            detail.emergency_access_notes if detail and include_sensitive else None
        ),
        "maintenance_status": detail.maintenance_status if detail else "healthy",
        "health_score": int(detail.health_score) if detail else 100,
        "risk_level": detail.risk_level if detail else "low",
        "management_authority": (
            prop.management_authority.value
            if isinstance(prop.management_authority, ManagementAuthority)
            else str(prop.management_authority or "owner")
        ),
        "summary": detail.summary if detail else None,
        "active_manager": (
            {"id": manager.id, "name": manager.name, "email": manager.email}
            if manager
            else None
        ),
        "open_complaints_count": len(open_ids),
        "critical_complaints_count": critical_count,
        "created_at": prop.created_at,
    }


def serialize_assignment(db: Session, row: ManagerAssignment) -> Dict[str, Any]:
    prop = db.get(Property, row.property_id)
    mgr = db.get(User, row.manager_id)
    owner = db.get(User, row.owner_id)
    return {
        "id": row.id,
        "owner_id": row.owner_id,
        "owner_name": owner.name if owner else None,
        "property_id": row.property_id,
        "property_name": prop.title if prop else None,
        "manager_id": row.manager_id,
        "manager_name": mgr.name if mgr else None,
        "manager_email": mgr.email if mgr else None,
        "status": row.status,
        "assigned_by_user_id": row.assigned_by_user_id,
        "assigned_at": row.assigned_at,
        "responded_at": row.responded_at,
        "ended_at": row.ended_at,
        "notes": row.notes,
        "end_reason": row.end_reason,
    }


# ---------------------------------------------------------------------------
# Owner Dashboard
# ---------------------------------------------------------------------------

@router.get("/owner/dashboard")
def owner_dashboard(
    db: Session = Depends(get_db),
    user: User = Depends(require_canonical_roles("property_owner", "super_admin")),
):
    prop_ids = get_accessible_property_ids(db, user)
    prop_q = db.query(Property)
    if prop_ids is not None:
        if not prop_ids:
            properties: List[Property] = []
        else:
            properties = prop_q.filter(Property.id.in_(prop_ids)).all()
    else:
        properties = prop_q.all()

    p_ids = [p.id for p in properties]
    summaries = [serialize_property_summary(db, p) for p in properties]
    total_units = sum(s["total_units"] for s in summaries)
    occupied_units = sum(s["occupied_units"] for s in summaries)
    avg_health = (
        round(sum(s["health_score"] for s in summaries) / len(summaries))
        if summaries
        else 0
    )

    active_manager_ids = {
        s["active_manager"]["id"] for s in summaries if s["active_manager"] is not None
    }

    bookings = (
        db.query(MaintenanceRequest)
        .filter(MaintenanceRequest.property_id.in_(p_ids))
        .order_by(MaintenanceRequest.created_at.desc())
        .all()
        if p_ids
        else []
    )
    meta_by_bid = {
        m.booking_id: m
        for m in db.query(ComplaintMeta)
        .filter(ComplaintMeta.booking_id.in_([b.id for b in bookings]))
        .all()
    } if bookings else {}

    tier_counts = {"tier_1": 0, "tier_2": 0, "tier_3": 0, "unclassified": 0}
    open_complaints = 0
    critical_complaints = 0
    for b in bookings:
        meta = meta_by_bid.get(b.id)
        tier = normalize_tier(meta.tier) if meta else None
        if tier in ("tier_1", "tier_2", "tier_3"):
            tier_counts[tier] += 1
        else:
            tier_counts["unclassified"] += 1
        if b.status in ("open", "assigned", "in_progress"):
            open_complaints += 1
            if tier == "tier_1" or (meta and meta.is_emergency):
                critical_complaints += 1

    approvals = (
        db.query(RepairApproval)
        .filter(RepairApproval.property_id.in_(p_ids))
        .order_by(RepairApproval.created_at.desc())
        .all()
        if p_ids
        else []
    )
    pending_approvals = [a for a in approvals if a.status in ("pending", "more_info_requested")]

    active_repairs = (
        db.query(RepairJob)
        .filter(
            RepairJob.property_id.in_(p_ids),
            RepairJob.status.in_(
                (
                    "assigned",
                    "accepted",
                    "in_progress",
                    "waiting_for_approval",
                    "awaiting_verification",
                    "pending_tenant_verification",
                    "rework_required",
                    "rework_in_progress",
                    "rework_completed",
                )
            ),
        )
        .count()
        if p_ids
        else 0
    )

    prop_names = {p.id: p.title for p in properties}
    recent_complaints = [
        {
            "id": b.id,
            "property_id": b.property_id,
            "property_name": prop_names.get(b.property_id),
            "title": b.title,
            "tier": normalize_tier(meta_by_bid[b.id].tier) if b.id in meta_by_bid else None,
            "status": meta_by_bid[b.id].workflow_status if b.id in meta_by_bid else b.status,
            "created_at": b.created_at,
        }
        for b in bookings[:6]
    ]

    pending_approval_items = [
        {
            "id": a.id,
            "property_id": a.property_id,
            "property_name": prop_names.get(a.property_id),
            "title": a.title,
            "request_type": a.request_type,
            "priority": a.priority,
            "estimated_amount_aed": float(a.estimated_amount_aed) if a.estimated_amount_aed is not None else None,
            "is_emergency_post_review": bool(a.is_emergency_post_review),
            "status": a.status,
            "created_at": a.created_at,
        }
        for a in pending_approvals[:5]
    ]

    # Monthly repair trend (completed vs pending) from real DB records only
    monthly_map: Dict[str, Dict[str, Any]] = {}
    records = (
        db.query(MaintenanceRecord)
        .filter(MaintenanceRecord.property_id.in_(p_ids))
        .all()
        if p_ids
        else []
    )
    for rec in records:
        key = rec.performed_at.strftime("%Y-%m")
        entry = monthly_map.setdefault(
            key, {"month": key, "preventive": 0, "reactive": 0, "completed": 0, "pending": 0}
        )
        if rec.record_type == "preventive":
            entry["preventive"] += 1
        else:
            entry["reactive"] += 1
        entry["completed"] += 1
    for b in bookings:
        key = b.created_at.strftime("%Y-%m")
        entry = monthly_map.setdefault(
            key, {"month": key, "preventive": 0, "reactive": 0, "completed": 0, "pending": 0}
        )
        if b.status != "completed" and b.status != "cancelled":
            entry["pending"] += 1

    # High-risk / attention assets as factual maintenance alerts (no fabricated AI confidence!)
    risk_assets = (
        db.query(PropertyAsset)
        .filter(
            PropertyAsset.property_id.in_(p_ids),
            PropertyAsset.condition.in_(("attention", "critical")),
        )
        .limit(5)
        .all()
        if p_ids
        else []
    )

    return {
        "kpis": {
            "total_properties": len(properties),
            "total_units": total_units,
            "occupied_units": occupied_units,
            "vacant_units": max(0, total_units - occupied_units),
            "active_managers": len(active_manager_ids),
            "open_complaints": open_complaints,
            "critical_complaints": critical_complaints,
            "pending_approvals": len(pending_approvals),
            "active_repairs": active_repairs,
            "average_health_score": avg_health,
        },
        "complaints_by_tier": tier_counts,
        "maintenance_activity": sorted(monthly_map.values(), key=lambda r: r["month"])[-6:],
        "recent_complaints": recent_complaints,
        "pending_approvals": pending_approval_items,
        "attention_assets": [
            {
                "id": a.id,
                "property_id": a.property_id,
                "property_name": prop_names.get(a.property_id),
                "name": a.name,
                "category": a.category,
                "condition": a.condition,
                "warranty_expiry": a.warranty_expiry,
            }
            for a in risk_assets
        ],
        "properties_preview": summaries[:6],
    }


# ---------------------------------------------------------------------------
# Properties & Units (`/api/v1/properties`)
# ---------------------------------------------------------------------------

@router.get("/properties")
def list_portal_properties(
    district: Optional[str] = None,
    property_type: Optional[str] = None,
    status: Optional[str] = None,
    maintenance_status: Optional[str] = None,
    search: Optional[str] = None,
    sort_by: str = Query(default="title"),
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=20, ge=1, le=100),
    db: Session = Depends(get_db),
    user: User = Depends(get_portal_user),
):
    return _list_properties_impl(
        district=district,
        property_type=property_type,
        status=status,
        maintenance_status=maintenance_status,
        search=search,
        sort_by=str(sort_by),
        page=page,
        page_size=page_size,
        db=db,
        user=user,
    )


def _list_properties_impl(
    *,
    district: Optional[str],
    property_type: Optional[str],
    status: Optional[str],
    maintenance_status: Optional[str],
    search: Optional[str],
    sort_by: str,
    page: int,
    page_size: int,
    db: Session,
    user: User,
) -> Dict[str, Any]:
    accessible = get_accessible_property_ids(db, user)
    if accessible is not None and not accessible:
        return paginate_items([], page, page_size)

    q = db.query(Property)
    if accessible is not None:
        q = q.filter(Property.id.in_(accessible))
    include_sensitive = canonical_role(user.role) in ("property_owner", "property_manager", "super_admin")
    rows = [
        serialize_property_summary(db, p, include_sensitive=include_sensitive)
        for p in q.all()
    ]

    if district:
        d_low = district.strip().lower()
        rows = [r for r in rows if (r["district"] or "").lower() == d_low or d_low in (r["district"] or "").lower()]
    if property_type:
        t_low = property_type.strip().lower()
        rows = [r for r in rows if (r["property_type"] or "").lower() == t_low]
    if status:
        s_low = status.strip().lower()
        rows = [r for r in rows if (r["status"] or "").lower() == s_low]
    if maintenance_status:
        m_low = maintenance_status.strip().lower()
        rows = [r for r in rows if (r["maintenance_status"] or "").lower() == m_low]
    if search:
        q_low = search.strip().lower()
        rows = [
            r
            for r in rows
            if q_low in (r["title"] or "").lower()
            or q_low in (r["address"] or "").lower()
            or q_low in (r["district"] or "").lower()
        ]

    if sort_by == "complaints_desc":
        rows.sort(key=lambda r: r["open_complaints_count"], reverse=True)
    elif sort_by == "health_asc":
        rows.sort(key=lambda r: r["health_score"])
    else:
        rows.sort(key=lambda r: (r["title"] or "").lower())

    return paginate_items(rows, page, page_size)


@router.post("/properties", status_code=201)
def create_portal_property(
    data: PortalPropertyCreateIn,
    db: Session = Depends(get_db),
    user: User = Depends(require_canonical_roles("property_owner", "super_admin")),
):
    c_role = canonical_role(user.role)
    owner_id = user.id if c_role == "property_owner" else (data.owner_id or user.id)
    owner = db.get(User, owner_id)
    if not owner:
        raise HTTPException(404, "Owner user not found")
    if data.owner_id is not None and c_role == "super_admin" and owner.role != Role.owner:
        raise HTTPException(400, "Referenced owner_id user must have owner role")
    if data.management_authority == "manager":
        raise HTTPException(
            400,
            "Cannot create property with management_authority='manager' before assigning an active manager",
        )

    prop = Property(
        title=data.title.strip(),
        property_type=data.property_type.strip(),
        area=data.district.strip(),
        address=(data.address or "").strip() or None,
        status=PropertyStatus.available,
        owner_id=owner_id,
        management_authority=ManagementAuthority.owner,
    )
    db.add(prop)
    db.flush()

    detail = PropertyDetailMeta(
        property_id=prop.id,
        district=data.district.strip(),
        ownership_scope=data.ownership_scope or "full_building",
        floors=data.floors,
        bedrooms=data.bedrooms,
        bathrooms=data.bathrooms,
        kitchens=data.kitchens,
        living_rooms=data.living_rooms,
        total_units_override=data.total_units_override,
        year_built=data.year_built,
        total_area_sqft=data.total_area_sqft,
        makani_number=(data.makani_number or "").strip() or None,
        title_deed_number=(data.title_deed_number or "").strip() or None,
        master_community=(data.master_community or "").strip() or None,
        cooling_system=(data.cooling_system or "").strip() or None,
        dewa_premise_number=(data.dewa_premise_number or "").strip() or None,
        amc_status=(data.amc_status or "").strip() or None,
        amc_expiry_date=data.amc_expiry_date,
        security_desk_phone=(data.security_desk_phone or "").strip() or None,
        emergency_access_notes=(data.emergency_access_notes or "").strip() or None,
        maintenance_status=data.maintenance_status or "healthy",
        summary=(data.summary or "").strip() or None,
    )
    db.add(detail)
    db.commit()
    db.refresh(prop)
    return serialize_property_summary(db, prop)


@router.get("/properties/{property_id}")
def get_portal_property(
    property_id: int,
    db: Session = Depends(get_db),
    user: User = Depends(get_portal_user),
):
    prop = assert_property_access(db, user, property_id)
    include_sensitive = canonical_role(user.role) in ("property_owner", "property_manager", "super_admin")
    return serialize_property_summary(db, prop, include_sensitive=include_sensitive)


@router.patch("/properties/{property_id}")
def update_portal_property(
    property_id: int,
    data: PortalPropertyUpdateIn,
    db: Session = Depends(get_db),
    user: User = Depends(
        require_canonical_roles("property_owner", "property_manager", "super_admin")
    ),
):
    with property_mutex(property_id):
        prop = lock_property_row(db, property_id)
        assert_property_access(db, user, property_id)
        c_role = canonical_role(user.role)

        # Property Managers may update operational fields only (never ownership or identity fields)
        owner_only_fields = (
            "title",
            "property_type",
            "district",
            "ownership_scope",
            "address",
            "floors",
            "bedrooms",
            "bathrooms",
            "kitchens",
            "living_rooms",
            "total_units_override",
            "year_built",
            "total_area_sqft",
            "makani_number",
            "title_deed_number",
            "master_community",
            "dewa_premise_number",
            "management_authority",
        )
        if c_role == "property_manager":
            attempted = [
                f
                for f in owner_only_fields
                if getattr(data, f) is not None
                or (f == "management_authority" and f in data.model_fields_set)
            ]
            if attempted:
                raise HTTPException(
                    403,
                    f"Property managers cannot modify owner-level fields: {', '.join(attempted)}",
                )

        if "management_authority" in data.model_fields_set:
            if data.management_authority is None:
                raise HTTPException(422, "management_authority cannot be null")
            if data.management_authority == "manager":
                validate_manager_authority_target(db, prop)
            prop.management_authority = ManagementAuthority(data.management_authority)

        detail = db.get(PropertyDetailMeta, prop.id)
        if not detail:
            detail = PropertyDetailMeta(property_id=prop.id, district=prop.area)
            db.add(detail)
            db.flush()

        if data.title is not None:
            prop.title = data.title.strip()
        if data.property_type is not None:
            prop.property_type = data.property_type.strip()
        if data.district is not None:
            prop.area = data.district.strip()
            detail.district = data.district.strip()
        if data.address is not None:
            prop.address = data.address.strip() or None

        for field in (
            "ownership_scope",
            "floors",
            "bedrooms",
            "bathrooms",
            "kitchens",
            "living_rooms",
            "total_units_override",
            "year_built",
            "total_area_sqft",
            "makani_number",
            "title_deed_number",
            "master_community",
            "cooling_system",
            "dewa_premise_number",
            "amc_status",
            "amc_expiry_date",
            "security_desk_phone",
            "emergency_access_notes",
            "maintenance_status",
            "health_score",
            "risk_level",
            "summary",
        ):
            value = getattr(data, field)
            if value is not None:
                setattr(detail, field, value.strip() if isinstance(value, str) else value)

        db.commit()
        db.refresh(prop)
        return serialize_property_summary(db, prop)


@router.get("/properties/{property_id}/units")
def list_portal_property_units(
    property_id: int,
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=50, ge=1, le=200),
    db: Session = Depends(get_db),
    user: User = Depends(
        require_canonical_roles("property_owner", "property_manager", "super_admin")
    ),
):
    assert_property_access(db, user, property_id)
    units = (
        db.query(Unit)
        .filter(Unit.property_id == property_id)
        .order_by(Unit.unit_number.asc())
        .all()
    )
    items: List[Dict[str, Any]] = []
    for unit in units:
        u_meta = db.get(UnitDetailMeta, unit.id)
        occ = (
            db.query(TenantOccupancy)
            .filter(TenantOccupancy.unit_id == unit.id, TenantOccupancy.status == "active")
            .first()
        )
        tenant_id = occ.tenant_id if occ else None
        if tenant_id is None:
            lease = (
                db.query(Lease)
                .filter(Lease.unit_id == unit.id, Lease.is_active.is_(True))
                .first()
            )
            tenant_id = lease.tenant_id if lease else None
        tenant = db.get(User, tenant_id) if tenant_id else None

        active_complaints = (
            db.query(ComplaintMeta.booking_id)
            .join(MaintenanceRequest, MaintenanceRequest.id == ComplaintMeta.booking_id)
            .filter(
                ComplaintMeta.unit_id == unit.id,
                MaintenanceRequest.status.in_(("open", "assigned", "in_progress")),
            )
            .count()
        )
        items.append(
            {
                "id": unit.id,
                "property_id": unit.property_id,
                "unit_number": unit.unit_number,
                "floor": unit.floor,
                "unit_type": u_meta.unit_type if u_meta else None,
                "condition": u_meta.condition if u_meta else "good",
                "occupied": tenant is not None,
                "tenant_display_name": tenant.name if tenant else None,
                "active_complaints_count": active_complaints,
            }
        )
    return paginate_items(items, page, page_size)


@router.post("/properties/{property_id}/units", status_code=201)
def create_portal_unit(
    property_id: int,
    data: PortalUnitCreateIn,
    db: Session = Depends(get_db),
    user: User = Depends(
        require_canonical_roles("property_owner", "property_manager", "super_admin")
    ),
):
    assert_property_access(db, user, property_id)
    dup = (
        db.query(Unit)
        .filter(Unit.property_id == property_id, Unit.unit_number == data.unit_number.strip())
        .first()
    )
    if dup:
        raise HTTPException(409, f"Unit {data.unit_number} already exists in this property")

    unit = Unit(property_id=property_id, unit_number=data.unit_number.strip(), floor=data.floor)
    db.add(unit)
    db.flush()
    db.add(
        UnitDetailMeta(
            unit_id=unit.id,
            unit_type=(data.unit_type or "").strip() or None,
            condition=data.condition,
            notes=(data.notes or "").strip() or None,
        )
    )
    db.commit()
    db.refresh(unit)
    return {
        "id": unit.id,
        "property_id": unit.property_id,
        "unit_number": unit.unit_number,
        "floor": unit.floor,
        "unit_type": data.unit_type,
        "condition": data.condition,
        "occupied": False,
        "tenant_display_name": None,
        "active_complaints_count": 0,
    }


# ---------------------------------------------------------------------------
# Property Manager Delegation & Immutable Assignment History
# ---------------------------------------------------------------------------

@router.post("/owner/managers/invite", status_code=201)
def invite_property_manager(
    data: ManagerInviteIn,
    db: Session = Depends(get_db),
    user: User = Depends(require_canonical_roles("property_owner", "super_admin")),
):
    owned_props: List[Property] = []
    for pid in data.property_ids:
        owned_props.append(assert_property_access(db, user, pid))

    email = data.email.lower()
    manager = db.query(User).filter(User.email == email).first()
    if manager and canonical_role(manager.role) != "property_manager":
        raise HTTPException(400, "A user with this email already exists with a different role")
    if manager and not manager.is_active:
        raise HTTPException(400, "Target property manager user is inactive")

    created_new = False
    if not manager:
        pw_to_hash = data.temporary_password or secrets.token_urlsafe(24)
        manager = User(
            name=data.name.strip(),
            email=email,
            phone=(data.phone or "").strip() or None,
            password_hash=hash_password(pw_to_hash),
            role=Role.manager,
            is_active=True,
        )
        db.add(manager)
        db.flush()
        created_new = True

    profile = get_or_create_portal_profile(db, manager.id)
    if data.company:
        profile.company_name = data.company.strip()
    if data.specialization:
        profile.specialization = data.specialization.strip()
    if data.certifications:
        profile.certifications = data.certifications.strip()
    sync_role_table(db, manager)

    assignments: List[ManagerAssignment] = []
    for prop in owned_props:
        existing_invite = (
            db.query(ManagerAssignment)
            .filter(
                ManagerAssignment.property_id == prop.id,
                ManagerAssignment.manager_id == manager.id,
                ManagerAssignment.status.in_(("invited", "active")),
            )
            .first()
        )
        if existing_invite:
            assignments.append(existing_invite)
            continue
        row = ManagerAssignment(
            owner_id=prop.owner_id or user.id,
            property_id=prop.id,
            manager_id=manager.id,
            status="invited",
            assigned_by_user_id=user.id,
            assigned_at=utc_now(),
            notes=(data.notes or "").strip() or None,
        )
        db.add(row)
        db.flush()
        assignments.append(row)
        create_notification(
            db,
            user_id=manager.id,
            title=f"Property management invitation: {prop.title}",
            message=f"{user.name} invited you to manage {prop.title}.",
            notif_type="info",
            event_key="manager_invited",
            entity_type="assignment",
            entity_id=row.id,
        )

    db.commit()
    return {
        "manager": {
            "id": manager.id,
            "name": manager.name,
            "email": manager.email,
            "phone": manager.phone,
            "company_name": profile.company_name,
            "specialization": profile.specialization,
            "certifications": profile.certifications,
            "created_new_account": created_new,
        },
        "assignments": [serialize_assignment(db, a) for a in assignments],
    }


@router.get("/owner/managers")
def list_owner_managers(
    db: Session = Depends(get_db),
    user: User = Depends(require_canonical_roles("property_owner", "super_admin")),
):
    prop_ids = get_accessible_property_ids(db, user)
    q = db.query(ManagerAssignment)
    if prop_ids is not None:
        if not prop_ids:
            return {"items": []}
        q = q.filter(ManagerAssignment.property_id.in_(prop_ids))
    all_assignments = q.all()

    mgr_ids = {a.manager_id for a in all_assignments}
    if prop_ids is not None:
        for (mid,) in (
            db.query(Property.manager_id)
            .filter(Property.id.in_(prop_ids), Property.manager_id.isnot(None))
            .all()
        ):
            mgr_ids.add(mid)

    since_30d = utc_now() - timedelta(days=30)
    items: List[Dict[str, Any]] = []
    for mid in sorted(mgr_ids):
        mgr = db.get(User, mid)
        if not mgr:
            continue
        profile = db.get(UserPortalProfile, mid)
        active_for_owner = [
            a for a in all_assignments if a.manager_id == mid and a.status == "active"
        ]
        invited_for_owner = [
            a for a in all_assignments if a.manager_id == mid and a.status == "invited"
        ]
        # Count distinct other owners managed (privacy-safe integer only, never names)
        other_owners = {
            row[0]
            for row in db.query(ManagerAssignment.owner_id)
            .filter(
                ManagerAssignment.manager_id == mid,
                ManagerAssignment.status == "active",
                ManagerAssignment.owner_id != user.id,
            )
            .all()
        }
        owner_prop_ids = [a.property_id for a in active_for_owner]
        complaints_30d = (
            db.query(MaintenanceRequest.id)
            .filter(
                MaintenanceRequest.property_id.in_(owner_prop_ids),
                MaintenanceRequest.created_at >= since_30d,
            )
            .count()
            if owner_prop_ids
            else 0
        )
        verifications_30d = (
            db.query(RepairJob.id)
            .filter(
                RepairJob.property_id.in_(owner_prop_ids),
                RepairJob.verified_at.isnot(None),
                RepairJob.verified_at >= since_30d,
            )
            .count()
            if owner_prop_ids
            else 0
        )
        items.append(
            {
                "id": mgr.id,
                "name": mgr.name,
                "email": mgr.email,
                "phone": mgr.phone,
                "company_name": profile.company_name if profile else None,
                "specialization": profile.specialization if profile else None,
                "certifications": profile.certifications if profile else None,
                "managed_years": profile.managed_years if profile else None,
                "status": "active" if active_for_owner else ("invited" if invited_for_owner else "inactive"),
                "active_properties_count": len(active_for_owner),
                "other_owners_count": len(other_owners),
                "activity_metrics": {
                    "complaints_30d": complaints_30d,
                    "verifications_30d": verifications_30d,
                },
            }
        )
    return {"items": items}


@router.post("/properties/{property_id}/manager-assignments", status_code=201)
def assign_manager_to_property(
    property_id: int,
    data: ManagerAssignIn,
    db: Session = Depends(get_db),
    user: User = Depends(require_canonical_roles("property_owner", "super_admin")),
):
    with property_mutex(property_id):
        prop = lock_property_row(db, property_id)
        assert_property_access(db, user, property_id)
        mgr = db.get(User, data.manager_id)
        if not mgr or canonical_role(mgr.role) != "property_manager":
            raise HTTPException(400, "Target user must be a property_manager")
        if not mgr.is_active:
            raise HTTPException(400, "Target property manager user is inactive")

        active_rows = (
            db.query(ManagerAssignment)
            .filter(
                ManagerAssignment.property_id == property_id,
                ManagerAssignment.status == "active",
            )
            .order_by(ManagerAssignment.id.asc())
            .populate_existing()
            .with_for_update()
            .all()
        )
        for existing in active_rows:
            if existing.manager_id == data.manager_id:
                raise HTTPException(409, "This manager is already actively assigned to the property")

        now = utc_now()
        # Preserve immutable history: archive prior active row(s) and flush before inserting a new 'active' row.
        for existing in active_rows:
            existing.status = "ended"
            existing.ended_at = now
            existing.end_reason = (data.reason or "Reassigned to another property manager").strip()
        if active_rows:
            db.flush()

        row = ManagerAssignment(
            owner_id=prop.owner_id or user.id,
            property_id=property_id,
            manager_id=mgr.id,
            status="active",
            assigned_by_user_id=user.id,
            assigned_at=now,
            responded_at=now,
            notes=(data.notes or "").strip() or None,
        )
        db.add(row)
        # Mirror active manager onto legacy `properties.manager_id` for AI & mobile compatibility.
        # Assigning/reassigning a manager never automatically transfers management authority.
        prop.manager_id = mgr.id
        prop.management_authority = ManagementAuthority.owner
        db.flush()

        create_notification(
            db,
            user_id=mgr.id,
            title=f"Assigned to manage {prop.title}",
            message=f"You have been assigned as the active Property Manager for {prop.title}.",
            notif_type="success",
            event_key="manager_assigned",
            entity_type="property",
            entity_id=prop.id,
        )
        db.commit()
        db.refresh(row)
        return serialize_assignment(db, row)


@router.get("/manager-assignments")
def list_manager_assignments(
    property_id: Optional[int] = None,
    manager_id: Optional[int] = None,
    status: Optional[str] = None,
    include_history: bool = True,
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=50, ge=1, le=200),
    db: Session = Depends(get_db),
    user: User = Depends(
        require_canonical_roles("property_owner", "property_manager", "super_admin")
    ),
):
    c_role = canonical_role(user.role)
    q = db.query(ManagerAssignment)
    if c_role == "property_owner":
        owned_ids = get_accessible_property_ids(db, user) or set()
        if not owned_ids:
            return paginate_items([], page, page_size)
        q = q.filter(ManagerAssignment.property_id.in_(owned_ids))
    elif c_role == "property_manager":
        q = q.filter(ManagerAssignment.manager_id == user.id)

    if property_id is not None:
        q = q.filter(ManagerAssignment.property_id == property_id)
    if manager_id is not None and c_role != "property_manager":
        q = q.filter(ManagerAssignment.manager_id == manager_id)
    if status:
        q = q.filter(ManagerAssignment.status == status)
    elif not include_history:
        q = q.filter(ManagerAssignment.status.in_(("active", "invited")))

    rows = q.order_by(ManagerAssignment.assigned_at.desc(), ManagerAssignment.id.desc()).all()
    return paginate_items([serialize_assignment(db, r) for r in rows], page, page_size)


@router.patch("/manager-assignments/{assignment_id}")
def update_manager_assignment(
    assignment_id: int,
    data: ManagerAssignmentPatchIn,
    db: Session = Depends(get_db),
    user: User = Depends(
        require_canonical_roles("property_owner", "property_manager", "super_admin")
    ),
):
    ref = db.get(ManagerAssignment, assignment_id)
    if not ref:
        raise HTTPException(404, "Assignment not found")
    c_role = canonical_role(user.role)

    with property_mutex(ref.property_id):
        prop = lock_property_row(db, ref.property_id)
        row = (
            db.query(ManagerAssignment)
            .filter(ManagerAssignment.id == assignment_id)
            .populate_existing()
            .with_for_update()
            .first()
        )
        if not row:
            raise HTTPException(404, "Assignment not found")

        if c_role == "property_manager":
            if row.manager_id != user.id:
                raise HTTPException(403, "You can only respond to your own invitations")
            if data.status is not None:
                if row.status != "invited":
                    raise HTTPException(409, "Only pending invitations can be accepted or declined")
                now = utc_now()
                if data.status == "active":
                    if not user.is_active:
                        raise HTTPException(400, "Target property manager user is inactive")
                    prior_active = (
                        db.query(ManagerAssignment)
                        .filter(
                            ManagerAssignment.property_id == prop.id,
                            ManagerAssignment.status == "active",
                            ManagerAssignment.id != row.id,
                        )
                        .order_by(ManagerAssignment.id.asc())
                        .populate_existing()
                        .with_for_update()
                        .all()
                    )
                    for p_row in prior_active:
                        p_row.status = "ended"
                        p_row.ended_at = now
                        p_row.end_reason = "Replaced upon accepted manager invitation"
                    if prior_active:
                        db.flush()
                    prop.manager_id = user.id
                    prop.management_authority = ManagementAuthority.owner
                row.status = data.status
                row.responded_at = now
                db.flush()
                if prop.owner_id:
                    create_notification(
                        db,
                        user_id=prop.owner_id,
                        title=f"Manager invitation {data.status}",
                        message=f"{user.name} {data.status} the management invitation for {prop.title}.",
                        notif_type="success" if data.status == "active" else "warning",
                        event_key="manager_assigned",
                        entity_type="assignment",
                        entity_id=row.id,
                    )
        elif c_role == "property_owner":
            assert_property_access(db, user, row.property_id)
            if data.status is not None:
                raise HTTPException(403, "Use /end to archive assignments or POST to assign")
            if data.notes is not None:
                row.notes = data.notes.strip() or None
        elif data.notes is not None:
            row.notes = data.notes.strip() or None

        db.commit()
        db.refresh(row)
        return serialize_assignment(db, row)


@router.post("/manager-assignments/{assignment_id}/end")
def end_manager_assignment(
    assignment_id: int,
    data: ManagerAssignmentEndIn,
    db: Session = Depends(get_db),
    user: User = Depends(require_canonical_roles("property_owner", "super_admin")),
):
    ref = db.get(ManagerAssignment, assignment_id)
    if not ref:
        raise HTTPException(404, "Assignment not found")

    with property_mutex(ref.property_id):
        prop = lock_property_row(db, ref.property_id)
        row = (
            db.query(ManagerAssignment)
            .filter(ManagerAssignment.id == assignment_id)
            .populate_existing()
            .with_for_update()
            .first()
        )
        if not row:
            raise HTTPException(404, "Assignment not found")
        assert_property_access(db, user, row.property_id)
        if row.status not in ("active", "invited"):
            raise HTTPException(409, f"Assignment is already {row.status}")

        was_active = row.status == "active"
        row.status = data.status
        row.ended_at = utc_now()
        row.end_reason = data.end_reason.strip()

        if was_active and prop.manager_id == row.manager_id:
            prop.manager_id = None
            prop.management_authority = ManagementAuthority.owner
        db.flush()

        create_notification(
            db,
            user_id=row.manager_id,
            title=f"Management assignment ended: {prop.title}",
            message=f"Your assignment for {prop.title} ended. Reason: {row.end_reason}",
            notif_type="warning",
            event_key="manager_ended",
            entity_type="assignment",
            entity_id=row.id,
        )
        db.commit()
        db.refresh(row)
        return serialize_assignment(db, row)


@router.get("/properties/{property_id}/manager-assignments/history")
def get_property_assignment_history(
    property_id: int,
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=50, ge=1, le=200),
    db: Session = Depends(get_db),
    user: User = Depends(
        require_canonical_roles("property_owner", "property_manager", "super_admin")
    ),
):
    assert_property_access(db, user, property_id)
    rows = (
        db.query(ManagerAssignment)
        .filter(ManagerAssignment.property_id == property_id)
        .order_by(ManagerAssignment.assigned_at.desc(), ManagerAssignment.id.desc())
        .all()
    )
    return paginate_items([serialize_assignment(db, r) for r in rows], page, page_size)
