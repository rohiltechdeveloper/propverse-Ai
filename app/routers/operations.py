from datetime import date, timedelta
from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy import or_
from sqlalchemy.orm import Session
from app.constants import SERVICE_TYPES, TIME_SLOTS
from app.database import get_db
from app.models import (User, Role, Property, PropertyStatus, Unit, Lease,
                        Payment, MaintenanceRequest)
from app.schemas import (UserOut, UnitIn, UnitOut, LeaseIn, LeaseOut, PaymentOut,
                         MaintenanceIn, MaintenanceOut, AvailableJobOut, RatingIn)
from app.deps import get_current_user, require_roles

router = APIRouter(prefix="/api", tags=["Operations"])
STAFF = (Role.super_admin, Role.admin, Role.manager, Role.agent)
PROVIDER = Role.service_provider
ALL_STATUSES = ("open", "assigned", "in_progress", "completed", "cancelled")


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
               _: User = Depends(require_roles(*STAFF))):
    q = db.query(User)
    if role:
        q = q.filter(User.role == role)
    return q.order_by(User.id).all()


# ================= UNITS =================
@router.post("/units", response_model=UnitOut)
def create_unit(data: UnitIn, db: Session = Depends(get_db),
                _: User = Depends(require_roles(*STAFF))):
    if not db.get(Property, data.property_id):
        raise HTTPException(404, "Property not found")
    u = Unit(**data.model_dump())
    db.add(u); db.commit(); db.refresh(u)
    return u


@router.get("/properties/{pid}/units", response_model=list[UnitOut])
def property_units(pid: int, db: Session = Depends(get_db),
                   _: User = Depends(require_roles(*STAFF, Role.owner))):
    return db.query(Unit).filter_by(property_id=pid).all()


# ================= LEASES =================
@router.post("/leases", response_model=LeaseOut)
def create_lease(data: LeaseIn, db: Session = Depends(get_db),
                 _: User = Depends(require_roles(*STAFF))):
    unit = db.get(Unit, data.unit_id)
    if not unit:
        raise HTTPException(404, "Unit not found")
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


def _lease_scope(q, user: User):
    """Restrict lease-based queries to what this role may see."""
    if user.role == Role.tenant:
        return q.filter(Lease.tenant_id == user.id)
    if user.role == Role.owner:
        return (q.join(Unit, Lease.unit_id == Unit.id)
                 .join(Property, Unit.property_id == Property.id)
                 .filter(Property.owner_id == user.id))
    return q


@router.get("/leases", response_model=list[LeaseOut])
def list_leases(db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    if user.role == PROVIDER:
        return []
    return _lease_scope(db.query(Lease), user).all()


@router.put("/leases/{lid}/end", response_model=LeaseOut)
def end_lease(lid: int, db: Session = Depends(get_db),
              _: User = Depends(require_roles(*STAFF))):
    lease = db.get(Lease, lid)
    if not lease:
        raise HTTPException(404, "Lease not found")
    lease.is_active = False
    unit = db.get(Unit, lease.unit_id)
    db.get(Property, unit.property_id).status = PropertyStatus.available
    db.commit(); db.refresh(lease)
    return lease


# ================= PAYMENTS =================
@router.get("/payments", response_model=list[PaymentOut])
def list_payments(status: str | None = None, db: Session = Depends(get_db),
                  user: User = Depends(get_current_user)):
    if user.role == PROVIDER:
        return []
    db.query(Payment).filter(Payment.status == "pending",
                             Payment.due_date < date.today()
                             ).update({"status": "overdue"})
    db.commit()
    q = db.query(Payment).join(Lease, Payment.lease_id == Lease.id)
    q = _lease_scope(q, user)
    if status:
        q = q.filter(Payment.status == status)
    return q.order_by(Payment.due_date).all()


@router.put("/payments/{pid}/pay", response_model=PaymentOut)
def mark_paid(pid: int, db: Session = Depends(get_db),
              _: User = Depends(require_roles(*STAFF))):
    p = db.get(Payment, pid)
    if not p:
        raise HTTPException(404, "Payment not found")
    p.status, p.paid_date = "paid", date.today()
    db.commit(); db.refresh(p)
    return p


# ================= BOOKINGS (service requests) =================
@router.post("/maintenance", response_model=MaintenanceOut)
def create_booking(data: MaintenanceIn, db: Session = Depends(get_db),
                   user: User = Depends(get_current_user)):
    if user.role == PROVIDER:
        raise HTTPException(403, "Providers cannot create bookings")
    if data.property_id and not db.get(Property, data.property_id):
        raise HTTPException(404, "Property not found")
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
    db.add(m); db.commit(); db.refresh(m)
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
    if status:
        q = q.filter(MaintenanceRequest.status == status)
    return q.order_by(MaintenanceRequest.id.desc()).all()


@router.put("/maintenance/{mid}/assign", response_model=MaintenanceOut)
def assign_booking(mid: int, provider_id: int, db: Session = Depends(get_db),
                   _: User = Depends(require_roles(*STAFF))):
    prov = db.get(User, provider_id)
    if not prov or prov.role != PROVIDER:
        raise HTTPException(400, "User is not a service provider")
    m = db.get(MaintenanceRequest, mid)
    if not m:
        raise HTTPException(404, "Request not found")
    if m.status in ("completed", "cancelled"):
        raise HTTPException(400, f"Booking already {m.status}")
    m.assigned_to = provider_id
    m.status = "assigned"
    db.commit(); db.refresh(m)
    return m


@router.put("/maintenance/{mid}/status", response_model=MaintenanceOut)
def update_status(mid: int, status: str, db: Session = Depends(get_db),
                  user: User = Depends(get_current_user)):
    m = db.get(MaintenanceRequest, mid)
    if not m:
        raise HTTPException(404, "Request not found")
    if user.role == PROVIDER:
        if m.assigned_to != user.id:
            raise HTTPException(403, "Not your job")
        nxt = {"assigned": "in_progress", "in_progress": "completed"}
        if nxt.get(m.status) != status:
            raise HTTPException(400, f"Cannot change {m.status} to {status}")
    elif user.role in STAFF:
        if status not in ALL_STATUSES:
            raise HTTPException(400, "Invalid status")
    else:
        raise HTTPException(403, "Permission denied")
    m.status = status
    db.commit(); db.refresh(m)
    return m


@router.put("/maintenance/{mid}/cancel", response_model=MaintenanceOut)
def cancel_booking(mid: int, db: Session = Depends(get_db),
                   user: User = Depends(get_current_user)):
    m = db.get(MaintenanceRequest, mid)
    if not m or m.raised_by != user.id:
        raise HTTPException(404, "Booking not found")
    if m.status not in ("open", "assigned"):
        raise HTTPException(400, "You cannot cancel after work has started")
    m.status = "cancelled"
    db.commit(); db.refresh(m)
    return m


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
    """Open, unassigned jobs that match this provider's service type."""
    return (db.query(MaintenanceRequest)
            .filter(MaintenanceRequest.status == "open",
                    MaintenanceRequest.assigned_to.is_(None),
                    MaintenanceRequest.service_type.in_(
                        (user.service_type or "").split(",")))
            .order_by(MaintenanceRequest.id.desc()).all())


@router.put("/jobs/{mid}/accept", response_model=MaintenanceOut)
def accept_job(mid: int, db: Session = Depends(get_db),
               user: User = Depends(require_roles(PROVIDER))):
    updated = (db.query(MaintenanceRequest)
               .filter(MaintenanceRequest.id == mid,
                       MaintenanceRequest.status == "open",
                       MaintenanceRequest.assigned_to.is_(None),
                       MaintenanceRequest.service_type.in_(
                        (user.service_type or "").split(",")))
               .update({"assigned_to": user.id, "status": "assigned"},
                       synchronize_session=False))
    db.commit()
    if not updated:
        raise HTTPException(400, "Job is not available (someone else accepted it)")
    db.expire_all()
    return db.get(MaintenanceRequest, mid)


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
            _: User = Depends(require_roles(*STAFF))):
    total = db.query(Property).count()
    rented = db.query(Property).filter_by(status=PropertyStatus.rented).count()
    available = db.query(Property).filter_by(status=PropertyStatus.available).count()
    paid = sum(float(p.amount) for p in db.query(Payment).filter_by(status="paid"))
    pending = sum(float(p.amount) for p in db.query(Payment)
                  .filter(Payment.status.in_(["pending", "overdue"])))
    return {
        "total_properties": total,
        "rented": rented,
        "available": available,
        "occupancy_percent": round(rented / total * 100, 1) if total else 0,
        "total_owners": db.query(User).filter_by(role=Role.owner).count(),
        "total_tenants": db.query(User).filter_by(role=Role.tenant).count(),
        "total_providers": db.query(User).filter_by(role=PROVIDER).count(),
        "open_bookings": db.query(MaintenanceRequest).filter_by(status="open").count(),
        "completed_bookings": db.query(MaintenanceRequest).filter_by(status="completed").count(),
        "income_received_aed": paid,
        "pending_aed": pending,
    }


@router.get("/ai/context")
def ai_context(db: Session = Depends(get_db),
               _: User = Depends(require_roles(*STAFF))):
    """Read-only snapshot for the AI colleague."""
    today = date.today()
    overdue = db.query(Payment).filter(
        Payment.status.in_(["pending", "overdue"]), Payment.due_date < today).all()
    expiring = db.query(Lease).filter(
        Lease.is_active.is_(True),
        Lease.end_date <= today + timedelta(days=60)).all()
    available = db.query(Property).filter_by(status=PropertyStatus.available).all()
    open_jobs = db.query(MaintenanceRequest).filter(
        MaintenanceRequest.status.in_(["open", "assigned", "in_progress"])).all()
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
