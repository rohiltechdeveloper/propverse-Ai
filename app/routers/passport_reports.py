"""`/api/v1` Property Passport, Notifications & Operational Reports routers.

Strictly excludes rental income, rent collection, payment tracking, and accounting.
"""

from __future__ import annotations

from datetime import date
import json
from pathlib import Path
from typing import Any, Dict, List, Optional

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from fastapi.responses import Response
from sqlalchemy.orm import Session

from app.config import settings
from app.database import get_db
from app.models import MaintenanceRequest, Property, User
from app.owner_manager_deps import (
    assert_property_access,
    get_accessible_property_ids,
    get_or_create_notification_prefs,
    get_portal_user,
    normalize_tier,
    paginate_items,
    require_canonical_roles,
)
from app.owner_manager_models import (
    AIInsightSnapshot,
    ComplaintMeta,
    InspectionRecord,
    MaintenanceRecord,
    ManagerAssignment,
    Notification,
    PropertyAsset,
    PropertyDocument,
    RepairJob,
    utc_now,
)
from app.routers.owner_portal import serialize_property_summary
from app.services.notification_service import (
    get_unread_notification_count,
    get_user_notifications,
    mark_all_notifications_read as svc_mark_all_notifications_read,
    mark_notification_read as svc_mark_notification_read,
    serialize_notification as _serialize_notification,
)
from app.schemas_portal import (
    InspectionRecordCreateIn,
    InspectionRecordUpdateIn,
    MaintenanceRecordCreateIn,
    NotificationPreferencesUpdateIn,
    PropertyAssetCreateIn,
    PropertyAssetUpdateIn,
    PropertyDocumentCreateIn,
)

router = APIRouter(prefix="/api/v1", tags=["Property Passport, Notifications & Reports"])

_ALLOWED_DOC_EXTS = {".pdf", ".jpg", ".jpeg", ".png", ".webp", ".docx", ".xlsx"}


def _serialize_asset(a: PropertyAsset) -> Dict[str, Any]:
    return {
        "id": a.id,
        "property_id": a.property_id,
        "unit_id": a.unit_id,
        "name": a.name,
        "category": a.category,
        "manufacturer": a.manufacturer,
        "model": a.model,
        "serial_number": a.serial_number,
        "installation_date": a.installation_date,
        "warranty_expiry": a.warranty_expiry,
        "warranty_provider": a.warranty_provider,
        "last_maintenance_date": a.last_maintenance_date,
        "condition": a.condition,
        "notes": a.notes,
    }


def _serialize_maint_record(r: MaintenanceRecord) -> Dict[str, Any]:
    return {
        "id": r.id,
        "property_id": r.property_id,
        "unit_id": r.unit_id,
        "asset_id": r.asset_id,
        "booking_id": r.booking_id,
        "repair_job_id": r.repair_job_id,
        "record_type": r.record_type,
        "category": r.category,
        "title": r.title,
        "description": r.description,
        "performed_by": r.performed_by,
        "performed_at": r.performed_at,
        "verification_status": r.verification_status,
    }


def _serialize_inspection(i: InspectionRecord) -> Dict[str, Any]:
    return {
        "id": i.id,
        "property_id": i.property_id,
        "asset_id": i.asset_id,
        "title": i.title,
        "inspection_type": i.inspection_type,
        "inspector_name": i.inspector_name,
        "status": i.status,
        "scheduled_date": i.scheduled_date,
        "completed_date": i.completed_date,
        "next_due_date": i.next_due_date,
        "findings": i.findings,
    }


def _serialize_document(d: PropertyDocument) -> Dict[str, Any]:
    return {
        "id": d.id,
        "property_id": d.property_id,
        "asset_id": d.asset_id,
        "approval_id": d.approval_id,
        "title": d.title,
        "doc_type": d.doc_type,
        "filename": d.filename,
        "mime_type": d.mime_type,
        "size_bytes": d.size_bytes,
        "expires_at": d.expires_at,
        "created_at": d.created_at,
    }


def _serialize_notification(n: Notification) -> Dict[str, Any]:
    return {
        "id": n.id,
        "title": n.title,
        "message": n.message,
        "type": n.type,
        "event_key": n.event_key,
        "entity_type": n.entity_type,
        "entity_id": n.entity_id,
        "read": bool(n.is_read),
        "read_at": n.read_at,
        "created_at": n.created_at,
    }


# ---------------------------------------------------------------------------
# Property Passport / Property Memory
# ---------------------------------------------------------------------------

@router.get("/properties/{property_id}/passport")
def get_property_passport(
    property_id: int,
    db: Session = Depends(get_db),
    user: User = Depends(
        require_canonical_roles("property_owner", "property_manager", "super_admin")
    ),
):
    prop = assert_property_access(db, user, property_id)
    assets = (
        db.query(PropertyAsset)
        .filter(PropertyAsset.property_id == property_id)
        .order_by(PropertyAsset.name.asc())
        .all()
    )
    records = (
        db.query(MaintenanceRecord)
        .filter(MaintenanceRecord.property_id == property_id)
        .order_by(MaintenanceRecord.performed_at.desc())
        .all()
    )
    inspections = (
        db.query(InspectionRecord)
        .filter(InspectionRecord.property_id == property_id)
        .order_by(InspectionRecord.scheduled_date.desc(), InspectionRecord.id.desc())
        .all()
    )
    documents = (
        db.query(PropertyDocument)
        .filter(PropertyDocument.property_id == property_id)
        .order_by(PropertyDocument.created_at.desc())
        .all()
    )
    return {
        "property": serialize_property_summary(db, prop),
        "assets": [_serialize_asset(a) for a in assets],
        "maintenance_records": [_serialize_maint_record(r) for r in records],
        "inspections": [_serialize_inspection(i) for i in inspections],
        "documents": [_serialize_document(d) for d in documents],
    }


@router.get("/properties/{property_id}/assets")
def list_property_assets(
    property_id: int,
    category: Optional[str] = None,
    condition: Optional[str] = None,
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=50, ge=1, le=200),
    db: Session = Depends(get_db),
    user: User = Depends(
        require_canonical_roles("property_owner", "property_manager", "super_admin")
    ),
):
    assert_property_access(db, user, property_id)
    q = db.query(PropertyAsset).filter(PropertyAsset.property_id == property_id)
    if category:
        q = q.filter(PropertyAsset.category == category)
    if condition:
        q = q.filter(PropertyAsset.condition == condition)
    rows = q.order_by(PropertyAsset.name.asc()).all()
    return paginate_items([_serialize_asset(a) for a in rows], page, page_size)


@router.post("/properties/{property_id}/assets", status_code=201)
def create_property_asset(
    property_id: int,
    data: PropertyAssetCreateIn,
    db: Session = Depends(get_db),
    user: User = Depends(
        require_canonical_roles("property_owner", "property_manager", "super_admin")
    ),
):
    assert_property_access(db, user, property_id)
    asset = PropertyAsset(
        property_id=property_id,
        unit_id=data.unit_id,
        name=data.name.strip(),
        category=data.category.strip(),
        manufacturer=(data.manufacturer or "").strip() or None,
        model=(data.model or "").strip() or None,
        serial_number=(data.serial_number or "").strip() or None,
        installation_date=data.installation_date,
        warranty_expiry=data.warranty_expiry,
        warranty_provider=(data.warranty_provider or "").strip() or None,
        last_maintenance_date=data.last_maintenance_date,
        condition=data.condition,
        notes=(data.notes or "").strip() or None,
    )
    db.add(asset)
    db.commit()
    db.refresh(asset)
    return _serialize_asset(asset)


@router.patch("/assets/{asset_id}")
def update_property_asset(
    asset_id: int,
    data: PropertyAssetUpdateIn,
    db: Session = Depends(get_db),
    user: User = Depends(
        require_canonical_roles("property_owner", "property_manager", "super_admin")
    ),
):
    asset = db.get(PropertyAsset, asset_id)
    if not asset:
        raise HTTPException(404, "Asset not found")
    assert_property_access(db, user, asset.property_id)
    for field in (
        "name",
        "category",
        "manufacturer",
        "model",
        "serial_number",
        "warranty_expiry",
        "warranty_provider",
        "last_maintenance_date",
        "condition",
        "notes",
    ):
        val = getattr(data, field)
        if val is not None:
            setattr(asset, field, val.strip() if isinstance(val, str) else val)
    db.commit()
    db.refresh(asset)
    return _serialize_asset(asset)


@router.get("/properties/{property_id}/maintenance-history")
def list_maintenance_history(
    property_id: int,
    asset_id: Optional[int] = None,
    record_type: Optional[str] = None,
    category: Optional[str] = None,
    date_from: Optional[date] = None,
    date_to: Optional[date] = None,
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=50, ge=1, le=200),
    db: Session = Depends(get_db),
    user: User = Depends(
        require_canonical_roles("property_owner", "property_manager", "super_admin")
    ),
):
    assert_property_access(db, user, property_id)
    q = db.query(MaintenanceRecord).filter(MaintenanceRecord.property_id == property_id)
    if asset_id is not None:
        q = q.filter(MaintenanceRecord.asset_id == asset_id)
    if record_type:
        q = q.filter(MaintenanceRecord.record_type == record_type)
    if category:
        q = q.filter(MaintenanceRecord.category == category)
    rows = q.order_by(MaintenanceRecord.performed_at.desc()).all()
    if date_from:
        rows = [r for r in rows if r.performed_at.date() >= date_from]
    if date_to:
        rows = [r for r in rows if r.performed_at.date() <= date_to]
    return paginate_items([_serialize_maint_record(r) for r in rows], page, page_size)


@router.post("/properties/{property_id}/maintenance-history", status_code=201)
def create_maintenance_record(
    property_id: int,
    data: MaintenanceRecordCreateIn,
    db: Session = Depends(get_db),
    user: User = Depends(
        require_canonical_roles("property_owner", "property_manager", "super_admin")
    ),
):
    assert_property_access(db, user, property_id)
    rec = MaintenanceRecord(
        property_id=property_id,
        unit_id=data.unit_id,
        asset_id=data.asset_id,
        booking_id=data.booking_id,
        repair_job_id=data.repair_job_id,
        record_type=data.record_type,
        category=data.category.strip(),
        title=data.title.strip(),
        description=(data.description or "").strip() or None,
        performed_by=(data.performed_by or "").strip() or None,
        performed_at=data.performed_at or utc_now(),
        verification_status=data.verification_status,
        created_by_user_id=user.id,
    )
    db.add(rec)
    db.commit()
    db.refresh(rec)
    return _serialize_maint_record(rec)


@router.get("/properties/{property_id}/inspections")
def list_property_inspections(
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
        db.query(InspectionRecord)
        .filter(InspectionRecord.property_id == property_id)
        .order_by(InspectionRecord.scheduled_date.desc(), InspectionRecord.id.desc())
        .all()
    )
    return paginate_items([_serialize_inspection(i) for i in rows], page, page_size)


@router.post("/properties/{property_id}/inspections", status_code=201)
def create_property_inspection(
    property_id: int,
    data: InspectionRecordCreateIn,
    db: Session = Depends(get_db),
    user: User = Depends(
        require_canonical_roles("property_owner", "property_manager", "super_admin")
    ),
):
    assert_property_access(db, user, property_id)
    row = InspectionRecord(
        property_id=property_id,
        asset_id=data.asset_id,
        title=data.title.strip(),
        inspection_type=data.inspection_type,
        inspector_name=(data.inspector_name or "").strip() or None,
        status=data.status,
        scheduled_date=data.scheduled_date,
        completed_date=data.completed_date,
        next_due_date=data.next_due_date,
        findings=(data.findings or "").strip() or None,
    )
    db.add(row)
    db.commit()
    db.refresh(row)
    return _serialize_inspection(row)


@router.patch("/inspections/{inspection_id}")
def update_property_inspection(
    inspection_id: int,
    data: InspectionRecordUpdateIn,
    db: Session = Depends(get_db),
    user: User = Depends(
        require_canonical_roles("property_owner", "property_manager", "super_admin")
    ),
):
    row = db.get(InspectionRecord, inspection_id)
    if not row:
        raise HTTPException(404, "Inspection record not found")
    assert_property_access(db, user, row.property_id)
    for field in ("status", "inspector_name", "completed_date", "next_due_date", "findings"):
        val = getattr(data, field)
        if val is not None:
            setattr(row, field, val.strip() if isinstance(val, str) else val)
    db.commit()
    db.refresh(row)
    return _serialize_inspection(row)


@router.get("/properties/{property_id}/documents")
def list_property_documents(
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
        db.query(PropertyDocument)
        .filter(PropertyDocument.property_id == property_id)
        .order_by(PropertyDocument.created_at.desc())
        .all()
    )
    return paginate_items([_serialize_document(d) for d in rows], page, page_size)


@router.post("/properties/{property_id}/documents", status_code=201)
def create_property_document(
    property_id: int,
    data: PropertyDocumentCreateIn,
    db: Session = Depends(get_db),
    user: User = Depends(
        require_canonical_roles("property_owner", "property_manager", "super_admin")
    ),
):
    assert_property_access(db, user, property_id)
    ext = Path(data.filename).suffix.lower()
    if ext not in _ALLOWED_DOC_EXTS:
        raise HTTPException(400, f"Unsupported document extension: {ext}")
    safe_name = Path(data.filename).name
    doc = PropertyDocument(
        property_id=property_id,
        asset_id=data.asset_id,
        approval_id=data.approval_id,
        title=data.title.strip(),
        doc_type=data.doc_type,
        filename=safe_name,
        mime_type=data.mime_type,
        size_bytes=data.size_bytes,
        uploaded_by_user_id=user.id,
        expires_at=data.expires_at,
    )
    db.add(doc)
    db.commit()
    db.refresh(doc)
    return _serialize_document(doc)


# ---------------------------------------------------------------------------
# Notifications & Preferences
# ---------------------------------------------------------------------------

@router.get("/notifications")
def list_notifications(
    unread_only: bool = False,
    notif_type: Optional[str] = Query(default=None, alias="type"),
    category: Optional[str] = Query(default=None),
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=20, ge=1, le=100),
    db: Session = Depends(get_db),
    user: User = Depends(get_portal_user),
):
    return get_user_notifications(
        db,
        user.id,
        unread_only=unread_only,
        notif_type=notif_type,
        category=category,
        page=page,
        page_size=page_size,
    )


@router.get("/notifications/unread-count")
def get_notifications_unread_count(
    db: Session = Depends(get_db),
    user: User = Depends(get_portal_user),
):
    return {"unread_count": get_unread_notification_count(db, user.id)}


@router.post("/notifications/read-all")
@router.patch("/notifications/read-all")
def mark_all_notifications_read(
    db: Session = Depends(get_db),
    user: User = Depends(get_portal_user),
):
    count = svc_mark_all_notifications_read(db, user.id)
    return {"ok": True, "marked_count": count}


@router.patch("/notifications/{notification_id}/read")
def mark_notification_read(
    notification_id: int,
    db: Session = Depends(get_db),
    user: User = Depends(get_portal_user),
):
    notif = svc_mark_notification_read(db, notification_id, user.id)
    return _serialize_notification(notif)


@router.get("/notifications/preferences")
def get_notification_preferences(
    db: Session = Depends(get_db),
    user: User = Depends(get_portal_user),
):
    prefs = get_or_create_notification_prefs(db, user.id)
    db.commit()
    return {
        "critical_sms_alerts": bool(prefs.critical_sms_alerts),
        "approval_email_alerts": bool(prefs.approval_email_alerts),
        "weekly_digest": bool(prefs.weekly_digest),
        "ai_predictive_alerts": bool(prefs.ai_predictive_alerts),
        "repair_completion_alerts": bool(prefs.repair_completion_alerts),
        "manager_activity_alerts": bool(prefs.manager_activity_alerts),
        "new_complaint_alerts": bool(prefs.new_complaint_alerts),
        "ai_assessment_alerts": bool(prefs.ai_assessment_alerts),
        "technician_updates": bool(prefs.technician_updates),
    }


@router.patch("/notifications/preferences")
def update_notification_preferences(
    data: NotificationPreferencesUpdateIn,
    db: Session = Depends(get_db),
    user: User = Depends(get_portal_user),
):
    prefs = get_or_create_notification_prefs(db, user.id)
    for field in (
        "critical_sms_alerts",
        "approval_email_alerts",
        "weekly_digest",
        "ai_predictive_alerts",
        "repair_completion_alerts",
        "manager_activity_alerts",
        "new_complaint_alerts",
        "ai_assessment_alerts",
        "technician_updates",
    ):
        val = getattr(data, field)
        if val is not None:
            setattr(prefs, field, val)
    db.commit()
    return get_notification_preferences(db=db, user=user)


# ---------------------------------------------------------------------------
# Operational Reports (ZERO rental / income / financial fields)
# ---------------------------------------------------------------------------

def _resolve_report_properties(
    db: Session, user: User, property_id: Optional[int]
) -> List[Property]:
    if property_id is not None:
        return [assert_property_access(db, user, property_id)]
    accessible = get_accessible_property_ids(db, user)
    if accessible is not None:
        if not accessible:
            return []
        return db.query(Property).filter(Property.id.in_(accessible)).all()
    return db.query(Property).all()


@router.get("/reports/property-health")
def report_property_health(
    property_id: Optional[int] = None,
    db: Session = Depends(get_db),
    user: User = Depends(
        require_canonical_roles("property_owner", "property_manager", "super_admin")
    ),
):
    props = _resolve_report_properties(db, user, property_id)
    summaries = [serialize_property_summary(db, p) for p in props]
    avg = (
        round(sum(s["health_score"] for s in summaries) / len(summaries))
        if summaries
        else 0
    )
    return {
        "average_health_score": avg,
        "properties": [
            {
                "property_id": s["id"],
                "property_name": s["title"],
                "health_score": s["health_score"],
                "risk_level": s["risk_level"],
                "maintenance_status": s["maintenance_status"],
                "open_complaints": s["open_complaints_count"],
                "critical_open": s["critical_complaints_count"],
            }
            for s in summaries
        ],
    }


@router.get("/reports/complaints")
def report_complaints(
    property_id: Optional[int] = None,
    date_from: Optional[date] = None,
    date_to: Optional[date] = None,
    db: Session = Depends(get_db),
    user: User = Depends(
        require_canonical_roles("property_owner", "property_manager", "super_admin")
    ),
):
    props = _resolve_report_properties(db, user, property_id)
    p_ids = [p.id for p in props]
    p_names = {p.id: p.title for p in props}
    bookings = (
        db.query(MaintenanceRequest).filter(MaintenanceRequest.property_id.in_(p_ids)).all()
        if p_ids
        else []
    )
    if date_from:
        bookings = [b for b in bookings if b.created_at.date() >= date_from]
    if date_to:
        bookings = [b for b in bookings if b.created_at.date() <= date_to]

    meta_map = (
        {
            m.booking_id: m
            for m in db.query(ComplaintMeta)
            .filter(ComplaintMeta.booking_id.in_([b.id for b in bookings]))
            .all()
        }
        if bookings
        else {}
    )
    by_tier = {"tier_1": 0, "tier_2": 0, "tier_3": 0, "unclassified": 0}
    by_category: Dict[str, int] = {}
    by_property: Dict[int, int] = {}
    cluster_counts: Dict[tuple, int] = {}
    for b in bookings:
        meta = meta_map.get(b.id)
        tier = normalize_tier(meta.tier) if meta else None
        by_tier[tier if tier in ("tier_1", "tier_2", "tier_3") else "unclassified"] += 1
        cat = meta.category if meta else b.service_type
        by_category[cat] = by_category.get(cat, 0) + 1
        if b.property_id is not None:
            by_property[b.property_id] = by_property.get(b.property_id, 0) + 1
            key = (b.property_id, cat)
            cluster_counts[key] = cluster_counts.get(key, 0) + 1

    repeated = [
        {
            "property_id": pid,
            "property_name": p_names.get(pid),
            "category": cat,
            "count": count,
        }
        for (pid, cat), count in cluster_counts.items()
        if count >= 2
    ]
    repeated.sort(key=lambda r: r["count"], reverse=True)

    return {
        "total_complaints": len(bookings),
        "by_tier": by_tier,
        "by_category": [{"category": k, "count": v} for k, v in sorted(by_category.items())],
        "by_property": [
            {"property_id": pid, "property_name": p_names.get(pid), "count": cnt}
            for pid, cnt in by_property.items()
        ],
        "repeated_patterns": repeated,
    }


@router.get("/reports/maintenance-trends")
def report_maintenance_trends(
    property_id: Optional[int] = None,
    date_from: Optional[date] = None,
    date_to: Optional[date] = None,
    db: Session = Depends(get_db),
    user: User = Depends(
        require_canonical_roles("property_owner", "property_manager", "super_admin")
    ),
):
    props = _resolve_report_properties(db, user, property_id)
    p_ids = [p.id for p in props]
    records = (
        db.query(MaintenanceRecord).filter(MaintenanceRecord.property_id.in_(p_ids)).all()
        if p_ids
        else []
    )
    if date_from:
        records = [r for r in records if r.performed_at.date() >= date_from]
    if date_to:
        records = [r for r in records if r.performed_at.date() <= date_to]

    months: Dict[str, Dict[str, Any]] = {}
    for rec in records:
        key = rec.performed_at.strftime("%Y-%m")
        bucket = months.setdefault(
            key, {"month": key, "preventive": 0, "reactive": 0, "completed": 0}
        )
        if rec.record_type == "preventive":
            bucket["preventive"] += 1
        else:
            bucket["reactive"] += 1
        bucket["completed"] += 1

    return {"months": sorted(months.values(), key=lambda m: m["month"])}


@router.get("/reports/repair-performance")
def report_repair_performance(
    property_id: Optional[int] = None,
    date_from: Optional[date] = None,
    date_to: Optional[date] = None,
    db: Session = Depends(get_db),
    user: User = Depends(
        require_canonical_roles("property_owner", "property_manager", "super_admin")
    ),
):
    props = _resolve_report_properties(db, user, property_id)
    p_ids = [p.id for p in props]
    jobs = (
        db.query(RepairJob).filter(RepairJob.property_id.in_(p_ids)).all() if p_ids else []
    )
    if date_from:
        jobs = [j for j in jobs if j.created_at.date() >= date_from]
    if date_to:
        jobs = [j for j in jobs if j.created_at.date() <= date_to]

    total = len(jobs)
    done_jobs = [j for j in jobs if j.status in ("completed", "verified")]
    completion_rate = round((len(done_jobs) / total) * 100, 1) if total else 0.0

    durations = [
        (j.completed_at - j.created_at).total_seconds() / 3600.0
        for j in done_jobs
        if j.completed_at is not None
    ]
    avg_hours = round(sum(durations) / len(durations), 1) if durations else None

    mgr_assigns = (
        db.query(ManagerAssignment)
        .filter(
            ManagerAssignment.property_id.in_(p_ids),
            ManagerAssignment.status == "active",
        )
        .all()
        if p_ids
        else []
    )
    mgr_activity: List[Dict[str, Any]] = []
    seen_mgrs = set()
    for a in mgr_assigns:
        if a.manager_id in seen_mgrs:
            continue
        seen_mgrs.add(a.manager_id)
        mgr = db.get(User, a.manager_id)
        managed_pids = {x.property_id for x in mgr_assigns if x.manager_id == a.manager_id}
        mgr_jobs = [j for j in jobs if j.property_id in managed_pids]
        mgr_activity.append(
            {
                "manager_id": a.manager_id,
                "manager_name": mgr.name if mgr else None,
                "managed_properties_count": len(managed_pids),
                "repairs_total": len(mgr_jobs),
                "repairs_verified": sum(1 for j in mgr_jobs if j.status == "verified"),
            }
        )

    return {
        "total_repairs": total,
        "completed_repairs": len(done_jobs),
        "verified_repairs": sum(1 for j in jobs if j.status == "verified"),
        "completion_rate_percent": completion_rate,
        "avg_resolution_hours": avg_hours,
        "manager_activity": mgr_activity,
    }


# ---------------------------------------------------------------------------
# AI Insights Bridge (Caches Real Predictive Maintenance Agent Outputs)
# ---------------------------------------------------------------------------

def _serialize_ai_snapshot(snap: AIInsightSnapshot, prop_name: Optional[str]) -> Dict[str, Any]:
    try:
        recs = json.loads(snap.recommendations_json) if snap.recommendations_json else []
    except (ValueError, TypeError):
        recs = []
    if not isinstance(recs, list):
        recs = []
    return {
        "id": snap.id,
        "property_id": snap.property_id,
        "property_name": prop_name or f"Property #{snap.property_id}",
        "history_status": snap.history_status,
        "analyzed_record_count": snap.analyzed_record_count,
        "excluded_cancelled_count": snap.excluded_cancelled_count,
        "recommendations": recs,
        "advisory_only": bool(snap.advisory_only),
        "created_at": snap.created_at,
    }


@router.get("/ai-insights")
def get_cached_ai_insights(
    property_id: Optional[int] = None,
    db: Session = Depends(get_db),
    user: User = Depends(
        require_canonical_roles("property_owner", "property_manager", "super_admin")
    ),
):
    props = _resolve_report_properties(db, user, property_id)
    p_names = {p.id: p.title for p in props}
    p_ids = [p.id for p in props]

    snapshots: List[Dict[str, Any]] = []
    predictive_items: List[Dict[str, Any]] = []
    rec_items: List[Dict[str, Any]] = []

    if p_ids:
        all_snaps = (
            db.query(AIInsightSnapshot)
            .filter(AIInsightSnapshot.property_id.in_(p_ids))
            .order_by(AIInsightSnapshot.created_at.desc(), AIInsightSnapshot.id.desc())
            .all()
        )
        seen_props = set()
        for snap in all_snaps:
            if snap.property_id in seen_props:
                continue
            seen_props.add(snap.property_id)
            serialized = _serialize_ai_snapshot(snap, p_names.get(snap.property_id))
            snapshots.append(serialized)
            for idx, rec in enumerate(serialized["recommendations"]):
                if not isinstance(rec, dict):
                    continue
                issue_label = rec.get("issue_type") or "Maintenance"
                risk_raw = str(rec.get("risk_level") or "medium").lower()
                risk = risk_raw if risk_raw in ("high", "medium", "low") else "medium"
                predictive_items.append(
                    {
                        "id": f"ais-{snap.id}-{idx}",
                        "property_id": snap.property_id,
                        "property_name": serialized["property_name"],
                        "asset_name": f"{str(issue_label).title()} System",
                        "predicted_issue": rec.get("maintenance_pattern") or "Recurring pattern detected",
                        "recommended_action": rec.get("suggested_preventive_action") or "Schedule inspection",
                        "risk_level": risk,
                        "cause_status": rec.get("cause_status"),
                        "supporting_evidence": rec.get("supporting_evidence") or [],
                        "supporting_complaint_ids": rec.get("supporting_complaint_ids") or [],
                        "is_cause_confirmed": bool(rec.get("is_cause_confirmed", False)),
                        "generated_at": snap.created_at,
                    }
                )
                rec_items.append(
                    {
                        "id": f"rec-{snap.id}-{idx}",
                        "property_id": snap.property_id,
                        "property_name": serialized["property_name"],
                        "title": rec.get("suggested_preventive_action") or "Schedule preventive inspection",
                        "priority": "tier_1" if risk == "high" else ("tier_2" if risk == "medium" else "tier_3"),
                        "category": str(issue_label).title(),
                        "rationale": rec.get("maintenance_pattern") or "",
                    }
                )

    health_data = report_property_health(property_id=property_id, db=db, user=user)
    cmp_rep = report_complaints(property_id=property_id, db=db, user=user)

    return {
        "ai_engine_enabled": bool(settings.ENABLE_AI_ROUTER),
        "predictive_maintenance": predictive_items,
        "repeated_complaints": cmp_rep.get("repeated_patterns", []),
        "property_risks": health_data.get("properties", []),
        "recommendations": rec_items,
        "snapshots": snapshots,
    }


@router.post("/properties/{property_id}/ai-insights/run", status_code=201)
def run_property_ai_insights(
    property_id: int,
    max_records: int = Query(default=50, ge=1, le=200),
    db: Session = Depends(get_db),
    user: User = Depends(
        require_canonical_roles("property_owner", "property_manager", "super_admin")
    ),
):
    prop = assert_property_access(db, user, property_id)
    if not settings.ENABLE_AI_ROUTER:
        raise HTTPException(
            503,
            "AI Engine is currently disabled. Set ENABLE_AI_ROUTER=true and PROPVERSE_AI_PATH in backend .env.",
        )

    from app.services.ai_predictive_service import (
        PredictiveOverloadError,
        PredictiveRateLimitError,
        PredictiveServiceError,
        enforce_predictive_rate_limit,
        run_predictive_maintenance_for_property,
    )

    try:
        enforce_predictive_rate_limit(user.id, property_id)
        service_result = run_predictive_maintenance_for_property(
            db,
            prop,
            max_records=max_records,
            include_cancelled=False,
        )
    except PredictiveRateLimitError as exc:
        raise HTTPException(429, str(exc))
    except PredictiveOverloadError as exc:
        raise HTTPException(503, str(exc))
    except PredictiveServiceError as exc:
        raise HTTPException(502, str(exc))

    recs_payload = [
        {
            "property_id": item.property_id,
            "issue_type": item.issue_type,
            "maintenance_pattern": item.maintenance_pattern,
            "supporting_evidence": list(item.supporting_evidence),
            "supporting_complaint_ids": list(item.supporting_complaint_ids),
            "risk_level": item.risk_level,
            "suggested_preventive_action": item.suggested_preventive_action,
            "cause_status": item.cause_status,
            "is_cause_confirmed": bool(item.is_cause_confirmed),
            "is_future_failure_certain": bool(item.is_future_failure_certain),
        }
        for item in service_result.report.recommendations
    ]

    snap = AIInsightSnapshot(
        property_id=prop.id,
        triggered_by_user_id=user.id,
        history_status=service_result.history_status,
        analyzed_record_count=service_result.analyzed_record_count,
        excluded_cancelled_count=service_result.excluded_cancelled_count,
        recommendations_json=json.dumps(recs_payload),
        advisory_only=True,
    )
    db.add(snap)
    db.commit()
    db.refresh(snap)
    return _serialize_ai_snapshot(snap, prop.title)


# ---------------------------------------------------------------------------
# Five-Agent Document Verification & Automatic Publication Endpoints
# ---------------------------------------------------------------------------

from app.schemas_ai import (
    PropertyVerificationEvaluateIn,
    PropertyVerificationResumeIn,
)


@router.post(
    "/properties/{property_id}/documents/upload",
    openapi_extra={
        "requestBody": {
            "required": True,
            "content": {
                "application/pdf": {"schema": {"type": "string", "format": "binary"}},
                "image/png": {"schema": {"type": "string", "format": "binary"}},
                "image/jpeg": {"schema": {"type": "string", "format": "binary"}},
                "image/tiff": {"schema": {"type": "string", "format": "binary"}},
            },
        }
    },
)
async def upload_property_document_file(
    property_id: int,
    request: Request,
    filename: str = Query(..., min_length=1, max_length=200),
    title: str = Query(..., min_length=1, max_length=200),
    doc_type: str = Query(default="Title Deed", max_length=60),
    document_type_hint: Optional[str] = Query(default=None, max_length=80),
    expires_at: Optional[date] = Query(default=None),
    run_verification: bool = Query(default=False),
    verification_scenario: str = Query(default="property_ownership_verification", max_length=80),
    evaluation_date: Optional[date] = Query(default=None),
    thread_id: Optional[str] = Query(default=None, max_length=128),
    job_id: Optional[str] = Query(default=None, max_length=128),
    db: Session = Depends(get_db),
    user: User = Depends(
        require_canonical_roles("property_owner", "property_manager", "super_admin")
    ),
):
    from app.services.ai_document_verification_service import (
        upload_and_store_property_document,
    )
    from app.services.property_document_storage import (
        PropertyDocumentStorageError,
        read_limited_request_stream,
    )

    try:
        raw_bytes = await read_limited_request_stream(request)
    except PropertyDocumentStorageError as exc:
        raise HTTPException(exc.status_code, exc.detail) from exc

    declared_mime = (request.headers.get("content-type") or "").split(";", 1)[0].strip().lower() or None
    res = upload_and_store_property_document(
        db,
        property_id=property_id,
        actor_user=user,
        filename=filename,
        declared_mime_type=declared_mime,
        raw_bytes=raw_bytes,
        title=title,
        doc_type=doc_type,
        document_type_hint=document_type_hint,
        expires_at=expires_at,
        run_verification=run_verification,
        verification_scenario=verification_scenario,
        evaluation_date=evaluation_date,
        thread_id=thread_id,
        job_id=job_id,
    )
    return res.model_dump(mode="json")


@router.get("/properties/{property_id}/documents/{document_id}/download")
def download_property_document_file(
    property_id: int,
    document_id: int,
    db: Session = Depends(get_db),
    user: User = Depends(
        require_canonical_roles("property_owner", "property_manager", "super_admin")
    ),
):
    from app.services.ai_document_verification_service import (
        retrieve_stored_property_document,
    )

    doc, raw_bytes = retrieve_stored_property_document(
        db,
        property_id=property_id,
        document_id=document_id,
        actor_user=user,
    )
    return Response(
        content=raw_bytes,
        media_type=doc.mime_type or "application/octet-stream",
        headers={
            "Content-Disposition": f'attachment; filename="{doc.filename}"',
            "X-Content-Type-Options": "nosniff",
        },
    )


@router.get("/properties/{property_id}/verification/runs/{thread_id}")
def get_property_verification_run(
    property_id: int,
    thread_id: str,
    db: Session = Depends(get_db),
    user: User = Depends(
        require_canonical_roles("property_owner", "property_manager", "super_admin")
    ),
):
    from app.services.ai_document_verification_service import (
        get_property_verification_run_status,
    )

    res = get_property_verification_run_status(
        db,
        property_id=property_id,
        thread_id=thread_id,
        actor_user=user,
    )
    return res.model_dump(mode="json")


@router.post("/properties/{property_id}/verification/evaluate")
def evaluate_property_verification_publication(
    property_id: int,
    data: PropertyVerificationEvaluateIn,
    db: Session = Depends(get_db),
    user: User = Depends(
        require_canonical_roles("property_owner", "property_manager", "super_admin")
    ),
):
    from app.services.ai_document_verification_service import (
        evaluate_property_verification_and_publication,
    )

    res = evaluate_property_verification_and_publication(
        db,
        property_id=property_id,
        actor_user=user,
        request_in=data,
    )
    return res.model_dump(mode="json")


@router.post("/properties/{property_id}/verification/resume")
def resume_property_verification_publication(
    property_id: int,
    data: PropertyVerificationResumeIn,
    db: Session = Depends(get_db),
    user: User = Depends(
        require_canonical_roles("property_owner", "property_manager", "super_admin")
    ),
):
    from app.services.ai_document_verification_service import (
        resume_property_verification_and_publication,
    )

    res = resume_property_verification_and_publication(
        db,
        property_id=property_id,
        actor_user=user,
        request_in=data,
    )
    return res.model_dump(mode="json")
