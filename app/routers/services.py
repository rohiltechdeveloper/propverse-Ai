"""/api/services endpoints for the customer app and the professional app."""
from datetime import date, datetime, time, timedelta
from pathlib import Path

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from app.database import get_db
from app.deps import get_current_user
from app.models import MaintenanceRequest, Role, User
from app.pro_models import JobExtra, ProProfile
from app.schemas import RatingIn, RegisterIn
from app.security import hash_password

router = APIRouter(prefix="/api/services", tags=["Apps"])

# customer app key -> backend service key
TO_DB = {"plumbing": "plumber", "electrical": "electrician", "ac_repair": "ac_technician",
         "cleaning": "cleaner", "painting": "painter", "carpentry": "carpenter",
         "handyman": "general"}
TO_APP = {v: k for k, v in TO_DB.items()}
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
    row = db.get(JobExtra, mid)
    if not row:
        row = JobExtra(booking_id=mid, data={})
        db.add(row)
    row.data = {**(row.data or {}), **values}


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
    data = {**profile_data(db, user), **values}
    row = db.get(ProProfile, user.id)
    if not row:
        row = ProProfile(user_id=user.id, data={})
        db.add(row)
    row.data = data
    db.commit()


def db_skills(db: Session, user: User) -> list[str]:
    return [TO_DB.get(k, k) for k in profile_data(db, user).get("skills", [])]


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
    if (m and user.role == Role.service_provider and m.status == "open"
            and m.service_type in db_skills(db, user)):
        return out(m, db, private=False)
    raise HTTPException(404, "Booking not found")


@router.post("/bookings")
def create(data: BookingIn, db: Session = Depends(get_db),
           user: User = Depends(get_current_user)):
    desc = data.description or ""
    if data.issues:
        desc = MARK + " | ".join(data.issues) + "\n" + desc
    day, slot = None, None
    if data.scheduled_at:
        local = data.scheduled_at.astimezone()
        day = local.date()
        slot = "morning" if local.hour < 12 else "afternoon" if local.hour < 17 else "evening"
        if day < date.today():
            raise HTTPException(400, "The date is in the past")
    m = MaintenanceRequest(
        raised_by=user.id, title=data.title, address=data.address,
        description=desc or None, priority=data.priority,
        service_type=TO_DB.get(data.service_type, data.service_type),
        scheduled_date=day, time_slot=slot)
    db.add(m)
    db.commit()
    db.refresh(m)
    return out(m, db)


@router.post("/bookings/{mid}/cancel")
def cancel(mid: int, db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    m = own(mid, db, user)
    if m.status not in ("open", "assigned"):
        raise HTTPException(400, "You cannot cancel after work has started")
    m.status = "cancelled"
    db.commit()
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
    db.add(User(name=data.name.strip(), email=email, phone=data.phone,
                password_hash=hash_password(data.password), role=Role.service_provider))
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
        # no admin approval screen yet: approved once the form is submitted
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
    keys = ""
    for k in (TO_DB.get(s, s) for s in data.skills):  # users.service_type: 255 chars
        joined = f"{keys},{k}".strip(",")
        if len(joined) <= 255:
            keys = joined
    user.service_type = keys
    save_data(db, user, **data.model_dump(), complete=True)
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
    rows = (db.query(MaintenanceRequest)
            .filter(MaintenanceRequest.status == "open",
                    MaintenanceRequest.assigned_to.is_(None),
                    MaintenanceRequest.service_type.in_(db_skills(db, user)),
                    MaintenanceRequest.id.notin_(d.get("declined", [])))
            .order_by(MaintenanceRequest.id.desc()).all())
    return [out(m, db, private=False) for m in rows]


class ActionIn(BaseModel):
    price: float | None = Field(None, ge=0)


@router.post("/bookings/{mid}/{action}")
def act(mid: int, action: str, data: ActionIn, db: Session = Depends(get_db),
        user: User = Depends(pro)):
    m = db.get(MaintenanceRequest, mid)
    if not m:
        raise HTTPException(404, "Booking not found")
    if action == "decline":
        declined = profile_data(db, user).get("declined", [])
        save_data(db, user, declined=declined + [mid])
        return {"ok": True}
    if action == "accept":
        updated = (db.query(MaintenanceRequest)
                   .filter(MaintenanceRequest.id == mid,
                           MaintenanceRequest.status == "open",
                           MaintenanceRequest.assigned_to.is_(None),
                           MaintenanceRequest.service_type.in_(db_skills(db, user)))
                   .update({"assigned_to": user.id, "status": "assigned"},
                           synchronize_session=False))
        db.commit()
        if not updated:
            raise HTTPException(400, "Job is not available any more")
        db.refresh(m)
        return out(m, db)
    if m.assigned_to != user.id:
        raise HTTPException(403, "Not your job")
    now = datetime.now().isoformat()
    if action == "release" and m.status == "assigned":
        m.status, m.assigned_to = "open", None
        set_extra(db, mid, arrived_at=None)
    elif action == "arrived" and m.status == "assigned":
        set_extra(db, mid, arrived_at=now)
    elif action == "start" and m.status == "assigned":
        m.status = "in_progress"
    elif action == "complete" and m.status == "in_progress" and data.price is not None:
        m.status = "completed"
        set_extra(db, mid, price=data.price, completed_at=now, payment_status="unpaid")
    else:
        raise HTTPException(400, f"Cannot {action} this job now")
    db.commit()
    db.expire_all()
    return out(db.get(MaintenanceRequest, mid), db, private=action != "release")