"""Phone push notifications (Firebase). Copy to app/routers/push.py.

Does nothing until push_data/firebase-key.json exists, so colleagues are not affected.
No database changes: phone tokens are kept in push_data/tokens.json on this PC.
"""
import json
import logging
import os
import threading
import time
from pathlib import Path

from fastapi import APIRouter, Depends
from pydantic import BaseModel
from sqlalchemy import func, select

from app.database import SessionLocal
from app.deps import get_current_user, get_provider_db_skills
from app.models import MaintenanceRequest, Role, User
from app.owner_manager_models import Notification

log = logging.getLogger("uvicorn.error")
router = APIRouter(prefix="/api/push", tags=["push"])

DATA = Path(__file__).resolve().parents[2] / "push_data"
DATA.mkdir(exist_ok=True)
(DATA / ".gitignore").write_text("*\n")          # the key and tokens never reach git
KEY = DATA / "firebase-key.json"
TOKENS = DATA / "tokens.json"                    # {phone token: user id}
EVERY = int(os.getenv("PUSH_POLL_SECONDS", "10"))
_lock = threading.Lock()
_started = False


# service key (as saved in the database) -> name shown in the notification
WORKERS = {
    "plumber": "Plumber", "electrician": "Electrician", "ac_technician": "AC Technician",
    "appliance_repair": "Appliance Technician", "cleaner": "Cleaner", "painter": "Painter",
    "carpenter": "Carpenter", "pest_control": "Pest Control", "acting_driver": "Driver",
}


def worker(service_type: str | None) -> str:
    """'Electrician', 'Plumber' ... or '' when the type is still general / unknown."""
    key = service_type or ""
    return WORKERS.get(key, "" if key in ("", "general") else key.replace("_", " ").title())


class TokenIn(BaseModel):
    token: str


def _tokens() -> dict:
    try:
        return json.loads(TOKENS.read_text())
    except (OSError, ValueError):
        return {}


def _change(token: str, user_id: int | None):
    with _lock:
        data = _tokens()
        if user_id is None:
            data.pop(token, None)
        else:
            data[token] = user_id
        TOKENS.write_text(json.dumps(data))


@router.post("/token")
def save_token(body: TokenIn, user: User = Depends(get_current_user)):
    _change(body.token, user.id)
    return {"ok": True}


@router.post("/job/{mid}")
def job_created(mid: int, user: User = Depends(get_current_user)):
    return {"ok": True}  # the watcher below notices new jobs by itself


def send(user_id: int, title: str, body: str, booking_id: int | None = None):
    from firebase_admin import messaging

    # booking_id lets the app open that booking when the notification is tapped
    data = {"booking_id": str(booking_id)} if booking_id else None
    for token, uid in _tokens().items():
        if uid != user_id:
            continue
        try:
            messaging.send(messaging.Message(
                notification=messaging.Notification(title=title, body=body),
                data=data,
                android=messaging.AndroidConfig(priority="high"),
                token=token))
            log.info("Push sent to user %s: %s", user_id, title)
        except messaging.UnregisteredError:
            _change(token, None)                 # app was removed from that phone
        except Exception as e:
            log.warning("Push failed for user %s: %s", user_id, e)


def check(db, seen: dict):
    """Compare the database with what was seen last time and return pushes to send."""
    first = not seen
    out = []
    jobs = db.execute(select(
        MaintenanceRequest.id, MaintenanceRequest.status, MaintenanceRequest.assigned_to,
        MaintenanceRequest.raised_by, MaintenanceRequest.title,
        MaintenanceRequest.service_type, MaintenanceRequest.priority)).all()
    old_jobs = seen.get("jobs", {})
    providers = None
    for j in jobs:
        old = old_jobs.get(j.id)
        if first:
            continue
        # A new booking starts as "general"; notify again when AI sets the real service type.
        if (j.assigned_to is None and j.status == "open"
                and (old is None or old[2] != j.service_type)):
            if providers is None:
                providers = db.scalars(select(User).where(
                    User.role == Role.service_provider, User.is_active.is_(True))).all()
            for p in providers:
                skills = get_provider_db_skills(db, p)
                if not skills or j.service_type in skills:
                    out.append((p.id, f"New {worker(j.service_type)} job".replace("New  job", "New job")
                                + (" (Urgent)" if j.priority == "urgent" else ""),
                                j.title, j.id))
            continue
        old_status, old_tech = old[:2] if old else ("open", None)
        if j.assigned_to and j.assigned_to != old_tech:
            who = worker(j.service_type) or "Technician"
            out.append((j.assigned_to, f"{who} job assigned to you", j.title, j.id))
            out.append((j.raised_by, f"{who} assigned",
                        f"A {who.lower()} accepted: {j.title}", j.id))
        if j.status != old_status and j.status in ("in_progress", "completed", "cancelled"):
            words = {"in_progress": ("Work started", f"Work has started: {j.title}"),
                     "completed": ("Job completed",
                                   f"{j.title} is done. Tap to pay and rate the service"),
                     "cancelled": ("Job cancelled", f"Cancelled: {j.title}")}
            title, text = words[j.status]
            out.append((j.raised_by, title, text, j.id))
    seen["jobs"] = {j.id: (j.status, j.assigned_to, j.service_type) for j in jobs}

    # In-app notifications (owner, manager ...) also go to the phone.
    if first:
        seen["last"] = db.scalar(select(func.max(Notification.id))) or 0
    else:
        for n in db.scalars(select(Notification).where(
                Notification.id > seen["last"]).order_by(Notification.id)).all():
            out.append((n.user_id, n.title, n.message))
            seen["last"] = n.id
    return out


def _watch():
    seen: dict = {}
    while True:
        try:
            with SessionLocal() as db:
                pending = check(db, seen)
            for item in pending:
                send(*item)
        except Exception as e:
            log.warning("Push watcher: %s", e)
        time.sleep(EVERY)


def start():
    global _started
    if _started:
        return
    if not KEY.exists():
        log.info("Push is off: %s not found", KEY)
        return
    try:
        import firebase_admin
        from firebase_admin import credentials
        firebase_admin.initialize_app(credentials.Certificate(str(KEY)))
    except Exception as e:
        log.warning("Push is off: %s", e)
        return
    _started = True
    threading.Thread(target=_watch, daemon=True).start()
    log.info("Push is on")