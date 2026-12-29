"""/api/services endpoints for the customer app and the professional app."""
import copy
from datetime import date, datetime, time, timedelta
from pathlib import Path

from fastapi import APIRouter, Depends, Header, HTTPException, Request
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session
from sqlalchemy.orm.attributes import flag_modified

from app.constants import (
    APP_TO_DB_SKILL,
    DB_TO_APP_SKILL,
    SERVICE_TYPES,
    TIME_SLOTS,
    normalize_skill_to_app,
    normalize_skill_to_db,
)
from app.database import get_db
from app.deps import get_current_user
from app.models import MaintenanceRequest, Role, User
from app.owner_manager_models import RepairJob
from app.pro_models import JobExtra, ProProfile
from app.schemas import RatingIn, RegisterIn
from app.security import hash_password
from app.services.notification_service import (
    dispatch_workflow_notification_events_after_commit,
    enqueue_workflow_outbox_event,
)
from app.services.repair_verification_service import submit_repair_completion
from app.services.tier_workflow_service import (
    _booking_mutex,
    _get_or_create_locked_pro_profile,
    _lock_booking_row,
    accept_workflow_job_from_pool,
    assert_repair_start_authorized,
    cancel_workflow_booking,
    claim_open_job_locked,
    execute_unified_triage_and_workflow,
    find_booking_by_idempotency_key,
    has_active_workflow,
    is_open_booking_visible_in_pool,
    merge_job_extra_locked,
    record_locked_pro_decline,
    release_workflow_booking,
    respond_to_job_offer,
    sweep_expired_workflow_offers_for_open_bookings,
)

router = APIRouter(prefix="/api/services", tags=["Apps"])

# customer app key -> backend service key
TO_DB = APP_TO_DB_SKILL
TO_APP = DB_TO_APP_SKILL
STATUS = {"open": "pending", "assigned": "accepted"}
SLOT_HOUR = {"morning": 9, "afternoon": 14, "evening": 18}
MARK = "Problems: "
UPLOADS = Path("uploads")  # private: not served by the API


class BookingIn(BaseModel):
    service_type: str
    title: str = Field(min_length=1)
    address: str = Field(min_length=1)
    description: str | None = None
    issues: list[str] = []
    priority: str = "normal"
    scheduled_at: datetime | None = None


def out(m: MaintenanceRequest, db: Session, private: bool = True) -> dict:
    extra = extra_of(db, m.id)
    issues, desc = [], m.description or ""
    if desc.startswith(MARK):
        first, _, desc = desc.partition("\n")
        issues = first[len(MARK):].split(" | ")
    when = None
    if m.scheduled_date:
        when = datetime.combine(m.scheduled_date, time(SLOT_HOUR.get(m.time_slot, 9)))
    return {
        "id": m.id, "title": m.title, "priority": m.priority,
        "address": m.address if private else None,
        "area": m.address.split(",")[-1].strip() if m.address and "," in m.address else None,
        "service_type": TO_APP.get(m.service_type, m.service_type),
        "status": STATUS.get(m.status, m.status),
        "description": desc or None, "issues": issues,
        "scheduled_at": when, "created_at": m.created_at,
        # no price yet: "paid" keeps the Pay button hidden
        "payment_status": extra.get("payment_status", "paid"),
        "payment_method": extra.get("payment_method"), "price": extra.get("price"),
        "arrived_at": extra.get("arrived_at"), "completed_at": extra.get("completed_at"),
        "customer": {"name": m.customer.name, "phone": m.customer.phone}
        if private and m.customer else None,
        "rating": m.rating, "review": m.review,
        "technician": {"name": m.provider.name, "phone": m.provider.phone}
        if m.provider else None,
    }


def extra_of(db: Session, mid: int) -> dict:
    row = db.get(JobExtra, mid)
    return dict(row.data) if row else {}


def set_extra(db: Session, mid: int, **values):
    merge_job_extra_locked(db, mid, **values)


def own(mid: int, db: Session, user: User) -> MaintenanceRequest:
    m = db.get(MaintenanceRequest, mid)
    if not m or m.raised_by != user.id:
        raise HTTPException(404, "Booking not found")
    return m


def pro(user: User = Depends(get_current_user)) -> User:
    if user.role != Role.service_provider:
        raise HTTPException(403, "Service professionals only")
    return user


def profile_data(db: Session, user: User) -> dict:
    row = db.get(ProProfile, user.id)
    if row:
        return dict(row.data)
    old = [TO_APP.get(k, k) for k in (user.service_type or "").split(",") if k]
    return {"skills": old}


def save_data(db: Session, user: User, **values):
    base = profile_data(db, user)
    row = _get_or_create_locked_pro_profile(db, user.id, default_data=base)
    merged = copy.deepcopy(row.data) if isinstance(row.data, dict) else copy.deepcopy(base)
    merged.update(values)
    row.data = merged
    flag_modified(row, "data")
    db.commit()


def db_skills(db: Session, user: User) -> list[str]:
    skills = []
    seen = set()
    for raw in profile_data(db, user).get("skills", []):
        mapped = normalize_skill_to_db(str(raw))
        if mapped and mapped not in seen:
            seen.add(mapped)
            skills.append(mapped)
    return skills


def mine(db: Session, user: User):
    return (db.query(MaintenanceRequest).filter_by(raised_by=user.id)
            .order_by(MaintenanceRequest.id.desc()).all())


@router.get("/bookings")
def bookings(db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    if user.role == Role.service_provider:
        rows = (db.query(MaintenanceRequest).filter_by(assigned_to=user.id)
                .order_by(MaintenanceRequest.id.desc()).all())
    else:
        rows = mine(db, user)
    return [out(m, db) for m in rows]


@router.get("/me/stats")
def stats(db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    rows = mine(db, user)
    return {"total": len(rows),
            "active": sum(m.status in ("open", "assigned", "in_progress") for m in rows),
            "completed": sum(m.status == "completed" for m in rows)}


@router.get("/bookings/{mid}")
def booking(mid: int, db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    m = db.get(MaintenanceRequest, mid)
    if m and user.id in (m.raised_by, m.assigned_to):
        return out(m, db)
    if (
        m
        and user.role == Role.service_provider
        and m.status == "open"
        and m.service_type in db_skills(db, user)
        and is_open_booking_visible_in_pool(db, m.id, user.id)
    ):
        return out(m, db, private=False)
    raise HTTPException(404, "Booking not found")


@router.post("/bookings")
def create(
    data: BookingIn,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
    idempotency_key: str | None = Header(default=None, alias="Idempotency-Key"),
):
    if user.role == Role.service_provider:
        raise HTTPException(403, "Providers cannot create bookings")
    clean_idem_key = idempotency_key.strip() if isinstance(idempotency_key, str) and idempotency_key.strip() else None
    if clean_idem_key:
        existing = find_booking_by_idempotency_key(
            db, user_id=user.id, idempotency_key=clean_idem_key
        )
        if existing is not None:
            return out(existing, db)
    mapped_service = normalize_skill_to_db(data.service_type)
    if mapped_service != "general" and mapped_service not in SERVICE_TYPES:
        raise HTTPException(400, "Invalid service type")
    if data.priority not in ("low", "normal", "urgent"):
        raise HTTPException(400, "Invalid priority")
    desc = data.description or ""
    if data.issues:
        desc = MARK + " | ".join(data.issues) + "\n" + desc
    day, slot = None, None
    if data.scheduled_at:
        local = data.scheduled_at.astimezone()
        day = local.date()
        slot = "morning" if local.hour < 12 else "afternoon" if local.hour < 17 else "evening"
        if slot not in TIME_SLOTS or day < date.today():
            raise HTTPException(400, "The date is in the past")
    m = MaintenanceRequest(
        raised_by=user.id, title=data.title, address=data.address,
        description=desc or None, priority=data.priority,
        service_type=mapped_service,
        scheduled_date=day, time_slot=slot)
    db.add(m)
    db.commit()
    db.refresh(m)
    complaint_text = f"{m.title}\n{desc}".strip() if desc else m.title
    m, _, _, _, _ = execute_unified_triage_and_workflow(
        db,
        booking_id=m.id,
        complaint_text=complaint_text,
        resolved_property_id=m.property_id,
        resolved_unit_id=None,
        is_retry=False,
        idempotency_key=clean_idem_key,
    )
    return out(m, db)


@router.post("/bookings/{mid}/cancel")
def cancel(mid: int, db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    own(mid, db, user)
    cancel_workflow_booking(db, mid, user, allow_in_progress=False, commit=True)
    m = db.get(MaintenanceRequest, mid)
    return out(m, db)


@router.post("/bookings/{mid}/rate")
def rate(mid: int, data: RatingIn, db: Session = Depends(get_db),
         user: User = Depends(get_current_user)):
    m = own(mid, db, user)
    if m.status != "completed":
        raise HTTPException(400, "Only completed bookings can be rated")
    if m.rating is not None:
        raise HTTPException(400, "Already rated")
    m.rating = data.rating
    m.review = (data.review or "").strip() or None
    db.commit()
    return out(m, db)


@router.post("/bookings/{mid}/pay")
def pay(mid: int, data: dict, db: Session = Depends(get_db),
        user: User = Depends(get_current_user)):
    m = own(mid, db, user)
    if m.status != "completed":
        raise HTTPException(400, "Pay after the work is completed")
    method = data.get("method")
    if method not in ("cash", "upi", "card"):
        raise HTTPException(400, "Invalid payment method")
    set_extra(db, mid, payment_status="paid", payment_method=method)  # records only
    db.commit()
    return out(m, db)


# ---------------------------------------------------------------- professional
@router.post("/technician/register")
def register(data: RegisterIn, db: Session = Depends(get_db)):
    email = data.email.lower()
    if db.query(User).filter(User.email == email).first():
        raise HTTPException(400, "Email already registered")
    user = User(name=data.name.strip(), email=email, phone=data.phone,
                password_hash=hash_password(data.password), role=Role.service_provider)
    db.add(user)
    db.flush()
    db.add(ProProfile(
        user_id=user.id,
        data={"complete": False, "available": True, "skills": []},
    ))
    db.commit()
    return {"ok": True}


@router.get("/technician/me")
def me(db: Session = Depends(get_db), user: User = Depends(pro)):
    d = profile_data(db, user)
    return {
        "complete": d.get("complete", False), "available": d.get("available", True),
        "require_documents": False, "skills": d.get("skills", []),
        "documents": list(d.get("documents", {})),
        "skill_details": d.get("skill_details", {}),
        "experience_years": d.get("experience_years", 0),
        "service_area": d.get("service_area", ""),
        "verification_status": "approved" if d.get("complete") else "pending",
        "name": user.name, "phone": user.phone, "email": user.email,
        "bio": d.get("bio"), "visit_fee": d.get("visit_fee"), "upi_id": d.get("upi_id"),
    }


class ProfileIn(BaseModel):
    skills: list[str] = Field(min_length=1)
    skill_details: dict = {}
    experience_years: int = Field(0, ge=0, le=60)
    service_area: str = ""
    bio: str | None = None
    visit_fee: float | None = Field(None, ge=0)
    upi_id: str | None = None
    available: bool = True


@router.put("/technician/me")
def save_me(data: ProfileIn, db: Session = Depends(get_db), user: User = Depends(pro)):
    db_keys: list[str] = []
    app_skills: list[str] = []
    for raw_skill in data.skills:
        db_key = normalize_skill_to_db(raw_skill)
        if db_key != "general" and db_key not in SERVICE_TYPES:
            raise HTTPException(400, f"Invalid service skill: {raw_skill}")
        if db_key not in db_keys:
            db_keys.append(db_key)
        app_key = normalize_skill_to_app(db_key)
        if app_key not in app_skills:
            app_skills.append(app_key)

    keys = ""
    for k in db_keys:  # users.service_type: 255 chars
        joined = f"{keys},{k}".strip(",")
        if len(joined) <= 255:
            keys = joined
    user.service_type = keys

    payload = data.model_dump()
    payload["skills"] = app_skills
    save_data(db, user, **payload, complete=True)
    return me(db, user)


@router.post("/technician/availability")
def availability(data: dict, db: Session = Depends(get_db), user: User = Depends(pro)):
    save_data(db, user, available=bool(data.get("available")))
    return me(db, user)


@router.post("/technician/documents/{kind}")
async def upload(kind: str, filename: str, request: Request,
                 db: Session = Depends(get_db), user: User = Depends(pro)):
    ext = Path(filename).suffix.lower()
    if kind not in ("photo", "id_proof", "certificate") or ext not in (
            ".jpg", ".jpeg", ".jfif", ".png", ".webp", ".pdf"):
        raise HTTPException(400, "Unsupported file")
    body = bytearray()
    async for chunk in request.stream():
        body += chunk
        if len(body) > 5 * 1024 * 1024:
            raise HTTPException(400, "File must be under 5 MB")
    folder = UPLOADS / str(user.id)
    folder.mkdir(parents=True, exist_ok=True)
    (folder / f"{kind}{ext}").write_bytes(body)
    docs = profile_data(db, user).get("documents", {})
    save_data(db, user, documents={**docs, kind: f"{kind}{ext}"})
    return {"ok": True}


@router.get("/technician/earnings")
def earnings(db: Session = Depends(get_db), user: User = Depends(pro)):
    rows = db.query(MaintenanceRequest).filter_by(
        assigned_to=user.id, status="completed").all()
    jobs = [(m, extra_of(db, m.id)) for m in rows]
    today = date.today()

    def total(since: date):
        picked = [e for _, e in jobs if e.get("completed_at", "")[:10] >= since.isoformat()]
        return {"amount": sum(e.get("price") or 0 for e in picked), "jobs": len(picked)}

    ratings = [m.rating for m in rows if m.rating]
    return {
        "today": total(today), "week": total(today - timedelta(days=6)),
        "month": total(today.replace(day=1)), "completed_total": len(rows),
        "rating_count": len(ratings),
        "avg_rating": sum(ratings) / len(ratings) if ratings else None,
        "unpaid": sum(e.get("price") or 0 for _, e in jobs
                      if e.get("payment_status") == "unpaid"),
        "acceptance_rate": None, "upi_id": profile_data(db, user).get("upi_id"),
        "history": [out(m, db) for m in rows],
    }


@router.get("/jobs/available")
def available(db: Session = Depends(get_db), user: User = Depends(pro)):
    d = profile_data(db, user)
    if not d.get("available", True):
        return []
    skills = db_skills(db, user)
    if not skills:
        return []
    declined = d.get("declined", [])
    q = (db.query(MaintenanceRequest)
         .filter(MaintenanceRequest.status == "open",
                 MaintenanceRequest.assigned_to.is_(None),
                 MaintenanceRequest.service_type.in_(skills)))
    if declined:
        q = q.filter(MaintenanceRequest.id.notin_(declined))
    rows = q.order_by(MaintenanceRequest.id.desc()).all()
    sweep_expired_workflow_offers_for_open_bookings(db, [m.id for m in rows])
    rows = [m for m in rows if is_open_booking_visible_in_pool(db, m.id, user.id)]
    return [out(m, db, private=False) for m in rows]


class ActionIn(BaseModel):
    price: float | None = Field(None, ge=0)


@router.post("/bookings/{mid}/{action}")
def act(mid: int, action: str, data: ActionIn, db: Session = Depends(get_db),
        user: User = Depends(pro)):
    if action not in ("decline", "accept", "release", "arrived", "start", "complete"):
        raise HTTPException(400, f"Unsupported action '{action}'")
    m = db.get(MaintenanceRequest, mid)
    if not m:
        raise HTTPException(404, "Booking not found")
    if action == "decline":
        if has_active_workflow(db, mid):
            respond_to_job_offer(db, mid, user, decision="decline")
            return {"ok": True}
        with _booking_mutex(mid):
            locked_m = _lock_booking_row(db, mid)
            if not locked_m:
                raise HTTPException(404, "Booking not found")
            if locked_m.status != "open" or locked_m.assigned_to is not None:
                raise HTTPException(400, "Only open unassigned bookings can be declined")
            record_locked_pro_decline(
                db, user.id, mid, base_data=profile_data(db, user), commit=True
            )
            return {"ok": True}
    if action == "accept":
        m = claim_open_job_locked(db, mid, user)
        return out(m, db)

    with _booking_mutex(mid):
        m = _lock_booking_row(db, mid)
        if not m:
            raise HTTPException(404, "Booking not found")
        if m.assigned_to != user.id:
            raise HTTPException(403, "Not your job")
        now = datetime.now().isoformat()
        svc_outbox_ids: list[int] = []
        if action == "release" and m.status == "assigned":
            release_workflow_booking(db, mid, user, commit=True)
            m = db.get(MaintenanceRequest, mid)
            return out(m, db, private=False)
        elif action == "arrived" and m.status == "assigned":
            if extra_of(db, mid).get("arrived_at"):
                raise HTTPException(400, "Already marked arrived for this job")
            set_extra(db, mid, arrived_at=now)
        elif action == "start" and m.status == "assigned":
            assert_repair_start_authorized(db, m)
            m.status = "in_progress"
            row_ob = enqueue_workflow_outbox_event(
                db,
                event_identifier=f"repair.status_changed:{m.id}:in_progress",
                event_key="repair.status_changed",
                category="repair",
                property_id=m.property_id,
                booking_id=m.id,
                actor_user_id=user.id,
                payload={"repair_status": "in_progress", "technician_id": user.id},
            )
            if row_ob is not None:
                svc_outbox_ids.append(row_ob.id)
        elif action == "complete" and m.status == "in_progress" and data.price is not None:
            repair_job = db.query(RepairJob).filter(RepairJob.booking_id == m.id).first()
            if repair_job is not None:
                set_extra(db, mid, price=data.price, payment_status="unpaid")
                db.commit()
                submit_repair_completion(
                    db,
                    repair_id=repair_job.id,
                    technician=user,
                    work_summary=f"Technician submitted repair completion for booking #{mid}",
                    actual_cost_aed=float(data.price),
                    require_after_evidence=True,
                    is_rework=repair_job.status == "rework_in_progress",
                )
                return out(db.get(MaintenanceRequest, mid), db, private=True)
            if has_active_workflow(db, mid):
                raise HTTPException(
                    409,
                    "Workflow-governed bookings require mandatory completion submission and tenant verification before closing",
                )
            m.status = "completed"
            db.flush()
            set_extra(db, mid, price=data.price, completed_at=now, payment_status="unpaid")
            row_ob = enqueue_workflow_outbox_event(
                db,
                event_identifier=f"repair.completion_submitted:{m.id}:completed",
                event_key="repair.completion_submitted",
                category="verification",
                property_id=m.property_id,
                booking_id=m.id,
                actor_user_id=user.id,
                payload={"repair_status": "completed", "technician_id": user.id},
            )
            if row_ob is not None:
                svc_outbox_ids.append(row_ob.id)
        else:
            raise HTTPException(400, f"Cannot {action} this job now")
        db.commit()
        if svc_outbox_ids:
            dispatch_workflow_notification_events_after_commit(db, event_ids=svc_outbox_ids)
        db.expire_all()
        return out(db.get(MaintenanceRequest, mid), db, private=True)