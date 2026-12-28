from datetime import date, timedelta
from fastapi import APIRouter, Depends, Header, HTTPException
from sqlalchemy import false, or_
from sqlalchemy.orm import Session
from app.constants import SERVICE_TYPES, TIME_SLOTS
from app.database import get_db
from app.models import (User, Role, Property, PropertyStatus, Unit, Lease,
                        Payment, MaintenanceRequest)
from app.owner_manager_deps import (
    get_accessible_property_ids,
    is_manager_actively_assigned,
)
from app.owner_manager_models import RepairJob, TenantOccupancy
from app.schemas import (UserOut, UnitIn, UnitOut, LeaseIn, LeaseOut, PaymentOut,
                         MaintenanceIn, MaintenanceOut, AvailableJobOut, RatingIn)
from app.deps import (
    get_current_user,
    get_provider_db_skills,
    require_roles,
)
from app.pro_models import ProProfile
from app.services.notification_service import (
    dispatch_workflow_notification_events_after_commit,
    enqueue_workflow_outbox_event,
)
from app.services.repair_verification_service import validate_repair_status_bypass_guard
from app.services.tier_workflow_service import (
    _booking_mutex,
    _lock_booking_row,
    accept_workflow_job_from_pool,
    assert_repair_start_authorized,
    assign_workflow_booking_by_staff,
    cancel_workflow_booking,
    claim_open_job_locked,
    execute_unified_triage_and_workflow,
    find_booking_by_idempotency_key,
    has_active_workflow,
    is_open_booking_visible_in_pool,
    release_workflow_booking,
    sweep_expired_workflow_offers_for_open_bookings,
    validate_staff_status_assigned_transition,
)

router = APIRouter(prefix="/api", tags=["Operations"])
STAFF = (Role.super_admin, Role.admin, Role.manager, Role.agent)
STAFF_ANY_PROPERTY = (Role.super_admin, Role.admin, Role.agent)
PROVIDER = Role.service_provider
ALL_STATUSES = ("open", "assigned", "in_progress", "completed", "cancelled")
_STAFF_TRANSITIONS: dict[str, set[str]] = {
    "open": {"assigned", "in_progress", "cancelled"},
    "assigned": {"open", "in_progress", "cancelled"},
    "in_progress": {"completed", "cancelled"},
    "completed": set(),
    "cancelled": set(),
}


def _assert_manager_property_access(db: Session, user: User, property_id: int | None) -> None:
    if user.role != Role.manager:
        return
    if property_id is None:
        raise HTTPException(403, "Managers cannot access bookings without an assigned property")
    if not is_manager_actively_assigned(db, user.id, property_id):
        raise HTTPException(403, "You do not manage this property")


def add_months(d: date, n: int) -> date:
    m = d.month - 1 + n
    return date(d.year + m // 12, m % 12 + 1, min(d.day, 28))


# ================= PUBLIC =================
@router.get("/service-types")
def service_types():
    return [{"key": k, "label": v} for k, v in SERVICE_TYPES.items()]


# ================= USERS =================
@router.get("/users", response_model=list[UserOut])
def list_users(role: Role | None = None, db: Session = Depends(get_db),
               user: User = Depends(require_roles(*STAFF))):
    q = db.query(User)
    if user.role == Role.manager:
        prop_ids = list(get_accessible_property_ids(db, user) or ())
        allowed_ids = {user.id}
        if prop_ids:
            owner_ids = [
                r[0]
                for r in db.query(Property.owner_id)
                .filter(Property.id.in_(prop_ids), Property.owner_id.isnot(None))
                .all()
            ]
            lease_tenant_ids = [
                r[0]
                for r in db.query(Lease.tenant_id)
                .join(Unit, Lease.unit_id == Unit.id)
                .filter(Unit.property_id.in_(prop_ids), Lease.is_active.is_(True))
                .all()
            ]
            occ_tenant_ids = [
                r[0]
                for r in db.query(TenantOccupancy.tenant_id)
                .filter(
                    TenantOccupancy.property_id.in_(prop_ids),
                    TenantOccupancy.status == "active",
                )
                .all()
            ]
            allowed_ids.update(owner_ids)
            allowed_ids.update(lease_tenant_ids)
            allowed_ids.update(occ_tenant_ids)
        provider_ids = [
            r[0]
            for r in db.query(User.id).filter(User.role == PROVIDER, User.is_active.is_(True)).all()
        ]
        allowed_ids.update(provider_ids)
        q = q.filter(User.id.in_(allowed_ids))
    if role:
        q = q.filter(User.role == role)
    return q.order_by(User.id).all()


# ================= UNITS =================
@router.post("/units", response_model=UnitOut)
def create_unit(data: UnitIn, db: Session = Depends(get_db),
                user: User = Depends(require_roles(*STAFF))):
    prop = db.get(Property, data.property_id)
    if not prop:
        raise HTTPException(404, "Property not found")
    if user.role == Role.manager and not is_manager_actively_assigned(db, user.id, prop.id):
        raise HTTPException(403, "You do not manage this property")
    u = Unit(**data.model_dump())
    db.add(u); db.commit(); db.refresh(u)
    return u


@router.get("/properties/{pid}/units", response_model=list[UnitOut])
def property_units(pid: int, db: Session = Depends(get_db),
                   user: User = Depends(require_roles(*STAFF, Role.owner))):
    prop = db.get(Property, pid)
    if not prop:
        raise HTTPException(404, "Property not found")
    if user.role == Role.owner and prop.owner_id != user.id:
        raise HTTPException(403, "You do not own this property")
    if user.role == Role.manager and not is_manager_actively_assigned(db, user.id, pid):
        raise HTTPException(403, "You do not manage this property")
    return db.query(Unit).filter_by(property_id=pid).all()


# ================= LEASES =================
@router.post("/leases", response_model=LeaseOut)
def create_lease(data: LeaseIn, db: Session = Depends(get_db),
                 user: User = Depends(require_roles(*STAFF))):
    unit = db.get(Unit, data.unit_id)
    if not unit:
        raise HTTPException(404, "Unit not found")
    _assert_manager_property_access(db, user, unit.property_id)
    if not db.get(User, data.tenant_id):
        raise HTTPException(404, "Tenant not found")
    if data.end_date <= data.start_date:
        raise HTTPException(400, "end_date must be after start_date")
    if db.query(Lease).filter(Lease.unit_id == data.unit_id,
                              Lease.is_active.is_(True)).first():
        raise HTTPException(400, "Unit already has an active lease")

    lease = Lease(**data.model_dump())
    db.add(lease)
    db.flush()

    i = 0                                   # auto-generate monthly rent payments
    while add_months(data.start_date, i) <= data.end_date:
        db.add(Payment(lease_id=lease.id, amount=data.rent_amount,
                       due_date=add_months(data.start_date, i)))
        i += 1

    db.get(Property, unit.property_id).status = PropertyStatus.rented
    db.commit(); db.refresh(lease)
    return lease


def _lease_scope(q, user: User, db: Session | None = None):
    """Restrict lease-based queries to what this role may see."""
    if user.role == Role.tenant:
        return q.filter(Lease.tenant_id == user.id)
    if user.role == Role.owner:
        return (q.join(Unit, Lease.unit_id == Unit.id)
                 .join(Property, Unit.property_id == Property.id)
                 .filter(Property.owner_id == user.id))
    if user.role == Role.manager:
        session = db or q.session
        prop_ids = list(get_accessible_property_ids(session, user) or ())
        if not prop_ids:
            return q.filter(false())
        return (q.join(Unit, Lease.unit_id == Unit.id)
                 .filter(Unit.property_id.in_(prop_ids)))
    return q


@router.get("/leases", response_model=list[LeaseOut])
def list_leases(db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    if user.role == PROVIDER:
        return []
    return _lease_scope(db.query(Lease), user, db).all()


@router.put("/leases/{lid}/end", response_model=LeaseOut)
def end_lease(lid: int, db: Session = Depends(get_db),
              user: User = Depends(require_roles(*STAFF))):
    lease = db.get(Lease, lid)
    if not lease:
        raise HTTPException(404, "Lease not found")
    unit = db.get(Unit, lease.unit_id)
    _assert_manager_property_access(db, user, unit.property_id if unit else None)
    lease.is_active = False
    db.get(Property, unit.property_id).status = PropertyStatus.available
    db.commit(); db.refresh(lease)
    return lease


# ================= PAYMENTS =================
@router.get("/payments", response_model=list[PaymentOut])
def list_payments(status: str | None = None, db: Session = Depends(get_db),
                  user: User = Depends(get_current_user)):
    """Read-only payment listing computing effective overdue status without mutating DB."""
    if user.role == PROVIDER:
        return []
    q = db.query(Payment).join(Lease, Payment.lease_id == Lease.id)
    q = _lease_scope(q, user, db)
    rows = q.order_by(Payment.due_date).all()
    today = date.today()
    results: list[PaymentOut] = []
    for p in rows:
        effective_status = "overdue" if (p.status == "pending" and p.due_date < today) else p.status
        if status and effective_status != status:
            continue
        results.append(
            PaymentOut(
                id=p.id,
                lease_id=p.lease_id,
                amount=float(p.amount),
                due_date=p.due_date,
                paid_date=p.paid_date,
                status=effective_status,
            )
        )
    return results


@router.put("/payments/{pid}/pay", response_model=PaymentOut)
def mark_paid(pid: int, db: Session = Depends(get_db),
              user: User = Depends(require_roles(*STAFF))):
    p = db.get(Payment, pid)
    if not p:
        raise HTTPException(404, "Payment not found")
    lease = db.get(Lease, p.lease_id)
    unit = db.get(Unit, lease.unit_id) if lease else None
    _assert_manager_property_access(db, user, unit.property_id if unit else None)
    p.status, p.paid_date = "paid", date.today()
    db.commit(); db.refresh(p)
    return p


# ================= BOOKINGS (service requests) =================
@router.post("/maintenance", response_model=MaintenanceOut)
def create_booking(
    data: MaintenanceIn,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
    idempotency_key: str | None = Header(default=None, alias="Idempotency-Key"),
):
    if user.role == PROVIDER:
        raise HTTPException(403, "Providers cannot create bookings")
    clean_idem_key = idempotency_key.strip() if isinstance(idempotency_key, str) and idempotency_key.strip() else None
    if clean_idem_key:
        existing = find_booking_by_idempotency_key(
            db, user_id=user.id, idempotency_key=clean_idem_key
        )
        if existing is not None:
            return existing
    if data.property_id:
        prop = db.get(Property, data.property_id)
        if not prop:
            raise HTTPException(404, "Property not found")
        if user.role == Role.tenant:
            has_lease = (
                db.query(Lease)
                .join(Unit, Lease.unit_id == Unit.id)
                .filter(
                    Lease.tenant_id == user.id,
                    Lease.is_active.is_(True),
                    Unit.property_id == data.property_id,
                )
                .first()
            )
            if not has_lease:
                raise HTTPException(403, "You do not have access to this property")
        elif user.role == Role.owner and prop.owner_id != user.id:
            raise HTTPException(403, "You do not own this property")
        elif user.role == Role.manager and not is_manager_actively_assigned(db, user.id, prop.id):
            raise HTTPException(403, "You do not manage this property")
    if not data.property_id and not (data.address or "").strip():
        raise HTTPException(400, "Address is required")
    if data.service_type != "general" and data.service_type not in SERVICE_TYPES:
        raise HTTPException(400, "Invalid service type")
    if data.priority not in ("low", "normal", "urgent"):
        raise HTTPException(400, "Invalid priority")
    if data.time_slot and data.time_slot not in TIME_SLOTS:
        raise HTTPException(400, "Invalid time slot")
    if data.scheduled_date and data.scheduled_date < date.today():
        raise HTTPException(400, "The date is in the past")

    m = MaintenanceRequest(**data.model_dump(), raised_by=user.id)
    db.add(m)
    db.commit()
    db.refresh(m)

    complaint_text = f"{m.title}\n{m.description}".strip() if m.description else m.title
    m, _, _, _, _ = execute_unified_triage_and_workflow(
        db,
        booking_id=m.id,
        complaint_text=complaint_text,
        resolved_property_id=m.property_id,
        resolved_unit_id=None,
        is_retry=False,
        idempotency_key=clean_idem_key,
    )
    return m


@router.get("/maintenance", response_model=list[MaintenanceOut])
def list_bookings(status: str | None = None, db: Session = Depends(get_db),
                  user: User = Depends(get_current_user)):
    q = db.query(MaintenanceRequest)
    if user.role == Role.tenant:
        q = q.filter(MaintenanceRequest.raised_by == user.id)
    elif user.role == PROVIDER:
        q = q.filter(MaintenanceRequest.assigned_to == user.id)
    elif user.role == Role.owner:
        q = (q.outerjoin(Property, MaintenanceRequest.property_id == Property.id)
              .filter(or_(MaintenanceRequest.raised_by == user.id,
                          Property.owner_id == user.id)))
    elif user.role == Role.manager:
        prop_ids = list(get_accessible_property_ids(db, user) or ())
        if prop_ids:
            q = q.filter(
                or_(
                    MaintenanceRequest.raised_by == user.id,
                    MaintenanceRequest.property_id.in_(prop_ids),
                )
            )
        else:
            q = q.filter(MaintenanceRequest.raised_by == user.id)
    if status:
        q = q.filter(MaintenanceRequest.status == status)
    return q.order_by(MaintenanceRequest.id.desc()).all()


@router.put("/maintenance/{mid}/assign", response_model=MaintenanceOut)
def assign_booking(mid: int, provider_id: int, db: Session = Depends(get_db),
                   user: User = Depends(require_roles(*STAFF))):
    prov = db.get(User, provider_id)
    if not prov or prov.role != PROVIDER:
        raise HTTPException(400, "User is not a service provider")
    m = db.get(MaintenanceRequest, mid)
    if not m:
        raise HTTPException(404, "Request not found")
    _assert_manager_property_access(db, user, m.property_id)
    return assign_workflow_booking_by_staff(db, mid, prov)


@router.put("/maintenance/{mid}/status", response_model=MaintenanceOut)
def update_status(mid: int, status: str, db: Session = Depends(get_db),
                  user: User = Depends(get_current_user)):
    with _booking_mutex(mid):
        m = _lock_booking_row(db, mid)
        if not m:
            raise HTTPException(404, "Request not found")
        if user.role == PROVIDER:
            if m.assigned_to != user.id:
                raise HTTPException(403, "Not your job")
            nxt = {"assigned": "in_progress", "in_progress": "completed"}
            if nxt.get(m.status) != status:
                raise HTTPException(400, f"Cannot change {m.status} to {status}")
        elif user.role in STAFF:
            _assert_manager_property_access(db, user, m.property_id)
            if status not in ALL_STATUSES:
                raise HTTPException(400, "Invalid status")
            if status != m.status and status not in _STAFF_TRANSITIONS.get(m.status, set()):
                raise HTTPException(400, f"Invalid transition from {m.status} to {status}")
        else:
            raise HTTPException(403, "Permission denied")

        if status == "open":
            if m.status == "assigned":
                release_workflow_booking(db, mid, user, commit=True)
                return db.get(MaintenanceRequest, mid)
        elif status == "cancelled":
            cancel_workflow_booking(db, mid, user, allow_in_progress=True, commit=True)
            return db.get(MaintenanceRequest, mid)
        elif status == "assigned":
            validate_staff_status_assigned_transition(db, m)
        elif status == "in_progress":
            assert_repair_start_authorized(db, m)

        repair_job = db.query(RepairJob).filter(RepairJob.booking_id == m.id).first()
        if repair_job is not None or has_active_workflow(db, m.id):
            validate_repair_status_bypass_guard(
                target_status=status,
                current_repair_status=repair_job.status if repair_job is not None else None,
                actor_role=user.role.value,
            )

        prev_status = m.status
        m.status = status
        status_outbox_ids: list[int] = []
        if status != prev_status and status in ("in_progress", "completed"):
            ev_key = "repair.completion_submitted" if status == "completed" else "repair.status_changed"
            cat = "verification" if status == "completed" else "repair"
            row_ob = enqueue_workflow_outbox_event(
                db,
                event_identifier=f"{ev_key}:{m.id}:{status}",
                event_key=ev_key,
                category=cat,
                property_id=m.property_id,
                booking_id=m.id,
                actor_user_id=user.id,
                payload={"repair_status": status, "technician_id": m.assigned_to},
            )
            if row_ob is not None:
                status_outbox_ids.append(row_ob.id)
        db.commit()
        db.refresh(m)
        if status_outbox_ids:
            dispatch_workflow_notification_events_after_commit(db, event_ids=status_outbox_ids)
        return m


@router.put("/maintenance/{mid}/cancel", response_model=MaintenanceOut)
def cancel_booking(mid: int, db: Session = Depends(get_db),
                   user: User = Depends(get_current_user)):
    m = db.get(MaintenanceRequest, mid)
    if not m or m.raised_by != user.id:
        raise HTTPException(404, "Booking not found")
    cancel_workflow_booking(db, mid, user, allow_in_progress=False, commit=True)
    return db.get(MaintenanceRequest, mid)


@router.put("/maintenance/{mid}/rate", response_model=MaintenanceOut)
def rate_booking(mid: int, data: RatingIn, db: Session = Depends(get_db),
                 user: User = Depends(get_current_user)):
    m = db.get(MaintenanceRequest, mid)
    if not m or m.raised_by != user.id:
        raise HTTPException(404, "Booking not found")
    if m.status != "completed":
        raise HTTPException(400, "Only completed bookings can be rated")
    if m.rating is not None:
        raise HTTPException(400, "Already rated")
    m.rating = data.rating
    m.review = (data.review or "").strip() or None
    db.commit(); db.refresh(m)
    return m


# ================= PROVIDER JOB POOL =================
@router.get("/jobs/available", response_model=list[AvailableJobOut])
def available_jobs(db: Session = Depends(get_db),
                   user: User = Depends(require_roles(PROVIDER))):
    """Open, unassigned jobs that match an available provider's service types."""
    skills = get_provider_db_skills(db, user)
    if not skills:
        return []
    pro_row = db.get(ProProfile, user.id)
    pro_data = pro_row.data if pro_row and isinstance(pro_row.data, dict) else {}
    if not pro_data.get("available", True):
        return []
    declined = pro_data.get("declined") or []
    q = (db.query(MaintenanceRequest)
         .filter(MaintenanceRequest.status == "open",
                 MaintenanceRequest.assigned_to.is_(None),
                 MaintenanceRequest.service_type.in_(skills)))
    if declined:
        q = q.filter(MaintenanceRequest.id.notin_(declined))
    rows = q.order_by(MaintenanceRequest.id.desc()).all()
    sweep_expired_workflow_offers_for_open_bookings(db, [row.id for row in rows])
    return [row for row in rows if is_open_booking_visible_in_pool(db, row.id, user.id)]


@router.put("/jobs/{mid}/accept", response_model=MaintenanceOut)
def accept_job(mid: int, db: Session = Depends(get_db),
               user: User = Depends(require_roles(PROVIDER))):
    return claim_open_job_locked(db, mid, user)


@router.get("/providers/me/stats")
def provider_stats(db: Session = Depends(get_db),
                   user: User = Depends(require_roles(PROVIDER))):
    jobs = db.query(MaintenanceRequest).filter(
        MaintenanceRequest.assigned_to == user.id).all()
    completed = [j for j in jobs if j.status == "completed"]
    ratings = [j.rating for j in completed if j.rating]
    return {
        "total_jobs": len(jobs),
        "completed": len(completed),
        "active": len([j for j in jobs if j.status in ("assigned", "in_progress")]),
        "avg_rating": round(sum(ratings) / len(ratings), 1) if ratings else None,
        "reviews": len(ratings),
    }


# ================= REPORTS + AI CONTEXT =================
@router.get("/reports/summary")
def summary(db: Session = Depends(get_db),
            user: User = Depends(require_roles(*STAFF))):
    prop_q = db.query(Property)
    pay_q = db.query(Payment)
    mr_q = db.query(MaintenanceRequest)

    if user.role == Role.manager:
        prop_ids = list(get_accessible_property_ids(db, user) or ())
        if not prop_ids:
            return {
                "total_properties": 0,
                "rented": 0,
                "available": 0,
                "occupancy_percent": 0,
                "total_owners": 0,
                "total_tenants": 0,
                "total_providers": db.query(User).filter_by(role=PROVIDER).count(),
                "open_bookings": 0,
                "completed_bookings": 0,
                "income_received_aed": 0.0,
                "pending_aed": 0.0,
            }
        prop_q = prop_q.filter(Property.id.in_(prop_ids))
        pay_q = (
            pay_q.join(Lease, Payment.lease_id == Lease.id)
            .join(Unit, Lease.unit_id == Unit.id)
            .filter(Unit.property_id.in_(prop_ids))
        )
        mr_q = mr_q.filter(MaintenanceRequest.property_id.in_(prop_ids))
        total_owners = (
            db.query(Property.owner_id)
            .filter(Property.id.in_(prop_ids), Property.owner_id.isnot(None))
            .distinct()
            .count()
        )
        total_tenants = (
            db.query(Lease.tenant_id)
            .join(Unit, Lease.unit_id == Unit.id)
            .filter(Unit.property_id.in_(prop_ids), Lease.is_active.is_(True))
            .distinct()
            .count()
        )
    else:
        total_owners = db.query(User).filter_by(role=Role.owner).count()
        total_tenants = db.query(User).filter_by(role=Role.tenant).count()

    total = prop_q.count()
    rented = prop_q.filter(Property.status == PropertyStatus.rented).count()
    available = prop_q.filter(Property.status == PropertyStatus.available).count()
    paid = sum(float(p.amount) for p in pay_q.filter(Payment.status == "paid"))
    pending = sum(
        float(p.amount) for p in pay_q.filter(Payment.status.in_(["pending", "overdue"]))
    )
    return {
        "total_properties": total,
        "rented": rented,
        "available": available,
        "occupancy_percent": round(rented / total * 100, 1) if total else 0,
        "total_owners": total_owners,
        "total_tenants": total_tenants,
        "total_providers": db.query(User).filter_by(role=PROVIDER).count(),
        "open_bookings": mr_q.filter(MaintenanceRequest.status == "open").count(),
        "completed_bookings": mr_q.filter(MaintenanceRequest.status == "completed").count(),
        "income_received_aed": paid,
        "pending_aed": pending,
    }


@router.get("/ai/context")
def ai_context(db: Session = Depends(get_db),
               user: User = Depends(require_roles(*STAFF))):
    """Read-only snapshot for the AI colleague (scoped for managers)."""
    today = date.today()
    pay_q = db.query(Payment).filter(
        Payment.status.in_(["pending", "overdue"]), Payment.due_date < today
    )
    lease_q = db.query(Lease).filter(
        Lease.is_active.is_(True), Lease.end_date <= today + timedelta(days=60)
    )
    prop_q = db.query(Property).filter(Property.status == PropertyStatus.available)
    mr_q = db.query(MaintenanceRequest).filter(
        MaintenanceRequest.status.in_(["open", "assigned", "in_progress"])
    )

    if user.role == Role.manager:
        prop_ids = list(get_accessible_property_ids(db, user) or ())
        if not prop_ids:
            return {
                "overdue_payments": [],
                "leases_expiring_60_days": [],
                "available_properties": [],
                "open_maintenance": [],
            }
        pay_q = (
            pay_q.join(Lease, Payment.lease_id == Lease.id)
            .join(Unit, Lease.unit_id == Unit.id)
            .filter(Unit.property_id.in_(prop_ids))
        )
        lease_q = lease_q.join(Unit, Lease.unit_id == Unit.id).filter(
            Unit.property_id.in_(prop_ids)
        )
        prop_q = prop_q.filter(Property.id.in_(prop_ids))
        mr_q = mr_q.filter(MaintenanceRequest.property_id.in_(prop_ids))

    overdue = pay_q.all()
    expiring = lease_q.all()
    available = prop_q.all()
    open_jobs = mr_q.all()
    return {
        "overdue_payments": [
            {"payment_id": p.id, "lease_id": p.lease_id,
             "amount": float(p.amount), "due_date": str(p.due_date)}
            for p in overdue],
        "leases_expiring_60_days": [
            {"lease_id": l.id, "unit_id": l.unit_id,
             "tenant_id": l.tenant_id, "end_date": str(l.end_date)}
            for l in expiring],
        "available_properties": [
            {"id": p.id, "title": p.title, "area": p.area,
             "bedrooms": p.bedrooms, "rent_aed": float(p.rent_amount)}
            for p in available],
        "open_maintenance": [
            {"id": m.id, "service_type": m.service_type, "title": m.title,
             "priority": m.priority, "status": m.status}
            for m in open_jobs],
    }
