"""Phase 6 Follow-up Manager Service: Detection, Tasks, Durable Reminders & Safe Draft Suggestions."""

from __future__ import annotations

from datetime import datetime, time as dt_time, timedelta, timezone
import logging
from typing import Any, Callable, Optional
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from fastapi import HTTPException
from sqlalchemy.orm import Session

from app.config import settings
from app.models import Property, Role, User
from app.owner_manager_models import (
    BrokerAssignment,
    BrokerAutomationEvent,
    BrokerFollowupReminder,
    BrokerFollowupTask,
    NotificationPreference,
    PropertyEnquiry,
    PropertyViewing,
    utc_now,
)
from app.services.ai_engine_client import AIEngineClient, AIEngineClientError
from app.services.broker_auth import (
    BrokerAuthorizationError,
    assert_broker_active_assignment,
    is_broker_actively_assigned,
)
from app.services.broker_events import broker_handler_registry, sanitize_broker_error_message
from app.services.marketplace_actor import (
    assert_marketplace_handler_access,
    resolve_marketplace_handler,
)
from app.services.notification_service import create_notification
from app.services.notification_channels import (
    dispatch_external_channel_message,
    is_channel_configured,
    send_followup_external_reminder,
)
from app.services.viewing_scheduler import get_tzinfo, resolve_user_timezone

logger = logging.getLogger(__name__)

VALID_TASK_TYPES = frozenset(
    {
        "NEW_ENQUIRY_RESPONSE",
        "LEAD_FOLLOWUP",
        "CLIENT_INFORMATION_REQUIRED",
        "VIEWING_CONFIRMATION",
        "VIEWING_RESCHEDULE",
        "VIEWING_REMINDER",
        "CLIENT_REENGAGEMENT",
        "GENERAL_BROKER_FOLLOWUP",
    }
)
VALID_TASK_PRIORITIES = frozenset({"HIGH", "MEDIUM", "LOW"})
VALID_TASK_STATUSES = frozenset(
    {"PENDING", "IN_PROGRESS", "COMPLETED", "DISMISSED", "OVERDUE", "CANCELLED"}
)
VALID_MESSAGE_CATEGORIES = frozenset(
    {
        "first_enquiry_response",
        "followup_after_no_response",
        "missing_requirements_request",
        "viewing_confirmation",
        "viewing_reschedule",
        "post_viewing_followup",
    }
)


def adjust_due_to_business_hours(due_utc: datetime, timezone_name: str) -> datetime:
    """Shift scheduled reminder time into configured business hours in the broker's timezone."""
    try:
        tz = get_tzinfo(timezone_name)
    except HTTPException:
        tz = get_tzinfo("Asia/Dubai")

    local_dt = due_utc.replace(tzinfo=timezone.utc).astimezone(tz)
    start_h = int(settings.VIEWING_BUSINESS_START_HOUR)
    end_h = int(settings.VIEWING_BUSINESS_END_HOUR)

    if local_dt.hour < start_h:
        local_dt = datetime.combine(local_dt.date(), dt_time(start_h, 0), tzinfo=tz)
    elif local_dt.hour >= end_h:
        next_day = local_dt.date() + timedelta(days=1)
        local_dt = datetime.combine(next_day, dt_time(start_h, 0), tzinfo=tz)

    return local_dt.astimezone(timezone.utc).replace(tzinfo=None)


def is_enquiry_actually_answered(db: Session, enq: PropertyEnquiry) -> bool:
    """Return True strictly when real broker communication/progress exists (never AI draft alone)."""
    if str(enq.status).strip().lower() not in {"new"}:
        return True
    if enq.response_note and enq.response_note.strip():
        return True
    completed_resp = (
        db.query(BrokerFollowupTask.id)
        .filter(
            BrokerFollowupTask.enquiry_id == enq.id,
            BrokerFollowupTask.task_type == "NEW_ENQUIRY_RESPONSE",
            BrokerFollowupTask.status == "COMPLETED",
            BrokerFollowupTask.last_contact_at.is_not(None),
        )
        .first()
    )
    return completed_resp is not None


def _schedule_task_reminder(
    db: Session,
    task: BrokerFollowupTask,
    *,
    scheduled_at: Optional[datetime] = None,
) -> Optional[BrokerFollowupReminder]:
    if not settings.FOLLOWUP_REMINDER_ENABLED:
        return None
    if task.status in {"COMPLETED", "DISMISSED", "CANCELLED"}:
        return None

    channel = (settings.NOTIFICATION_PROVIDER or "in_app").strip().lower()
    if channel == "disabled":
        return None

    fire_at = scheduled_at or task.due_at
    idem_key = f"bfr:{task.id}:{fire_at.isoformat()}"
    existing = (
        db.query(BrokerFollowupReminder)
        .filter(BrokerFollowupReminder.idempotency_key == idem_key)
        .first()
    )
    if existing is not None:
        return existing

    rem = BrokerFollowupReminder(
        task_id=task.id,
        broker_id=task.broker_id,
        owner_id=task.owner_id,
        handler_role=task.handler_role or ("broker" if task.broker_id is not None else "owner"),
        recipient_user_id=task.assigned_to,
        channel=channel[:24],
        scheduled_at=fire_at,
        delivery_status="pending",
        attempts=0,
        max_attempts=3,
        next_attempt_at=fire_at,
        idempotency_key=idem_key[:180],
    )
    db.add(rem)
    db.flush()
    return rem


def _cancel_task_reminders(db: Session, task_id: int) -> int:
    rows = (
        db.query(BrokerFollowupReminder)
        .filter(
            BrokerFollowupReminder.task_id == task_id,
            BrokerFollowupReminder.delivery_status.in_(("pending", "retry_scheduled")),
        )
        .all()
    )
    now = utc_now()
    for r in rows:
        r.delivery_status = "cancelled"
        r.updated_at = now
    db.flush()
    return len(rows)


def create_followup_task(
    db: Session,
    *,
    broker_id: Optional[int] = None,
    owner_id: Optional[int] = None,
    handler_role: Optional[str] = None,
    assigned_to: Optional[int] = None,
    property_id: Optional[int] = None,
    enquiry_id: Optional[int] = None,
    viewing_id: Optional[int] = None,
    client_reference: str = "client-unspecified",
    task_type: str = "GENERAL_BROKER_FOLLOWUP",
    title: str,
    description: Optional[str] = None,
    priority: str = "MEDIUM",
    due_at: Optional[datetime] = None,
    timezone_name: Optional[str] = None,
    respect_business_hours: bool = False,
    source_event_id: Optional[int] = None,
    idempotency_key: Optional[str] = None,
    commit: bool = True,
) -> tuple[BrokerFollowupTask, bool]:
    """Create a persistent follow-up task idempotently for Owner- or Broker-handled property."""
    clean_type = task_type.strip().upper()
    if clean_type not in VALID_TASK_TYPES:
        raise HTTPException(422, f"Unsupported task_type '{task_type}'.")
    clean_priority = priority.strip().upper()
    if clean_priority not in VALID_TASK_PRIORITIES:
        raise HTTPException(422, "priority must be HIGH, MEDIUM, or LOW.")

    req_role = handler_role.strip().lower() if handler_role else None
    if req_role is not None and req_role not in {"broker", "owner"}:
        raise HTTPException(422, "handler_role must be 'broker' or 'owner'.")

    eff_broker_id: Optional[int] = None
    eff_owner_id: Optional[int] = None
    eff_role: str

    if property_id is not None:
        ctx = resolve_marketplace_handler(db, property_id)
        if ctx.handler_role == "broker":
            if req_role == "owner":
                raise HTTPException(
                    403,
                    "Active broker holds follow-up operational authority for this property.",
                )
            if broker_id is not None and broker_id != ctx.broker_id:
                raise HTTPException(403, "Active broker assignment is required for this property.")
            eff_role = "broker"
            eff_broker_id = ctx.broker_id
            eff_owner_id = ctx.owner_id
        else:
            if req_role == "broker" or broker_id is not None:
                raise HTTPException(403, "Active broker assignment is required for this property.")
            if owner_id is not None and ctx.owner_id is not None and owner_id != ctx.owner_id:
                raise HTTPException(403, "Only the property owner can manage tasks for this property.")
            if ctx.owner_id is None and owner_id is None:
                raise HTTPException(422, "Property has no owner assigned.")
            eff_role = "owner"
            eff_broker_id = None
            eff_owner_id = ctx.owner_id or owner_id
    else:
        if req_role == "owner" or (broker_id is None and owner_id is not None):
            if owner_id is None:
                raise HTTPException(422, "owner_id is required for owner follow-up tasks.")
            eff_role = "owner"
            eff_broker_id = None
            eff_owner_id = owner_id
        elif broker_id is not None:
            eff_role = "broker"
            eff_broker_id = broker_id
            eff_owner_id = owner_id
        else:
            raise HTTPException(422, "Either broker_id, owner_id, or property_id is required.")

    eff_assigned = assigned_to or (eff_broker_id if eff_role == "broker" else eff_owner_id)
    if eff_assigned is None:
        raise HTTPException(422, "Unable to resolve follow-up task assignee.")

    tz = resolve_user_timezone(
        db,
        requested_timezone=timezone_name,
        broker_id=eff_broker_id,
        owner_id=eff_owner_id,
    )
    now = utc_now()
    raw_due = due_at or (now + timedelta(hours=int(settings.FOLLOWUP_QUALIFIED_LEAD_DELAY_HOURS)))
    final_due = adjust_due_to_business_hours(raw_due, tz) if respect_business_hours else raw_due

    actor_tag = f"b:{eff_broker_id}" if eff_role == "broker" else f"o:{eff_owner_id}"
    idem = (idempotency_key or f"bft:manual:{actor_tag}:{clean_type}:{final_due.isoformat()}:{client_reference}")[:180]
    existing = (
        db.query(BrokerFollowupTask)
        .filter(BrokerFollowupTask.idempotency_key == idem)
        .first()
    )
    if existing is not None:
        if eff_role == "broker" and existing.broker_id != eff_broker_id:
            raise HTTPException(403, "Follow-up task belongs to another broker.")
        if eff_role == "owner" and (existing.handler_role != "owner" or existing.owner_id != eff_owner_id):
            raise HTTPException(403, "Follow-up task belongs to another handler.")
        return existing, True

    initial_status = "OVERDUE" if final_due < now else "PENDING"
    task = BrokerFollowupTask(
        broker_id=eff_broker_id,
        owner_id=eff_owner_id,
        handler_role=eff_role,
        property_id=property_id,
        enquiry_id=enquiry_id,
        viewing_id=viewing_id,
        client_reference=(client_reference or "client-unspecified")[:120],
        task_type=clean_type,
        title=title.strip()[:240],
        description=description.strip() if description else None,
        priority=clean_priority,
        status=initial_status,
        due_at=final_due,
        timezone_name=tz,
        assigned_to=eff_assigned,
        source_event_id=source_event_id,
        idempotency_key=idem,
    )
    db.add(task)
    db.flush()
    _schedule_task_reminder(db, task, scheduled_at=final_due)

    if commit:
        db.commit()
        db.refresh(task)
    return task, False


def _authorize_task_actor(db: Session, task_id: int, actor_user: User) -> BrokerFollowupTask:
    task = db.get(BrokerFollowupTask, task_id)
    if task is None:
        raise HTTPException(404, "Follow-up task not found.")

    if task.property_id is not None:
        _, ctx = assert_marketplace_handler_access(
            db,
            actor_user,
            task.property_id,
            allow_owner_oversight=False,
        )
        if ctx.handler_role == "broker":
            if task.handler_role != "broker" or task.broker_id != actor_user.id:
                raise HTTPException(403, "Access denied for this follow-up task.")
        else:
            if task.handler_role != "owner" or (
                task.owner_id is not None and task.owner_id != actor_user.id
            ):
                raise HTTPException(403, "Access denied for this follow-up task.")
        return task

    if actor_user.role == Role.broker:
        if task.handler_role != "broker" or task.broker_id != actor_user.id:
            raise HTTPException(403, "Access denied for another broker's follow-up task.")
        return task
    if actor_user.role == Role.owner:
        if task.handler_role != "owner" or task.owner_id != actor_user.id:
            raise HTTPException(403, "Access denied for another handler's follow-up task.")
        return task
    raise HTTPException(403, "Only active Property Owner or assigned Broker can manage follow-up tasks.")


def _authorize_broker_task(db: Session, task_id: int, broker_user: User) -> BrokerFollowupTask:
    return _authorize_task_actor(db, task_id, broker_user)


def update_followup_task(
    db: Session,
    *,
    task_id: int,
    broker_user: Optional[User] = None,
    actor_user: Optional[User] = None,
    title: Optional[str] = None,
    description: Optional[str] = None,
    priority: Optional[str] = None,
    status: Optional[str] = None,
    due_at: Optional[datetime] = None,
) -> BrokerFollowupTask:
    actor = actor_user or broker_user
    if actor is None:
        raise HTTPException(401, "Authenticated actor is required.")
    task = _authorize_task_actor(db, task_id, actor)
    if task.status in {"COMPLETED", "DISMISSED", "CANCELLED"}:
        raise HTTPException(409, f"Cannot update task in terminal status '{task.status}'.")

    if title is not None:
        task.title = title.strip()[:240]
    if description is not None:
        task.description = description.strip() or None
    if priority is not None:
        up_p = priority.strip().upper()
        if up_p not in VALID_TASK_PRIORITIES:
            raise HTTPException(422, "Invalid priority.")
        task.priority = up_p
    if status is not None:
        up_s = status.strip().upper()
        if up_s not in {"PENDING", "IN_PROGRESS", "OVERDUE"}:
            raise HTTPException(422, "Use dedicated endpoints for complete or dismiss actions.")
        task.status = up_s
    if due_at is not None:
        task.due_at = due_at
        _cancel_task_reminders(db, task.id)
        _schedule_task_reminder(db, task, scheduled_at=due_at)

    task.updated_at = utc_now()
    db.commit()
    db.refresh(task)
    return task


def complete_followup_task(
    db: Session,
    *,
    task_id: int,
    broker_user: Optional[User] = None,
    actor_user: Optional[User] = None,
    completion_notes: Optional[str] = None,
    contact_recorded: bool = True,
) -> BrokerFollowupTask:
    actor = actor_user or broker_user
    if actor is None:
        raise HTTPException(401, "Authenticated actor is required.")
    task = _authorize_task_actor(db, task_id, actor)
    if task.status == "COMPLETED":
        return task
    now = utc_now()
    task.status = "COMPLETED"
    task.completed_at = now
    task.completion_notes = completion_notes.strip() if completion_notes else None
    if contact_recorded:
        task.last_contact_at = now
    task.updated_at = now
    _cancel_task_reminders(db, task.id)

    if task.enquiry_id is not None and contact_recorded:
        enq = db.get(PropertyEnquiry, task.enquiry_id)
        if enq is not None and enq.status == "new":
            enq.status = "contacted"
            if completion_notes and not enq.response_note:
                enq.response_note = completion_notes.strip()[:500]
            enq.updated_at = now

    db.commit()
    db.refresh(task)
    return task


def dismiss_followup_task(
    db: Session,
    *,
    task_id: int,
    reason: str,
    broker_user: Optional[User] = None,
    actor_user: Optional[User] = None,
) -> BrokerFollowupTask:
    actor = actor_user or broker_user
    if actor is None:
        raise HTTPException(401, "Authenticated actor is required.")
    task = _authorize_task_actor(db, task_id, actor)
    if task.status == "DISMISSED":
        return task
    now = utc_now()
    task.status = "DISMISSED"
    task.dismissal_reason = reason.strip()[:500]
    task.updated_at = now
    _cancel_task_reminders(db, task.id)
    db.commit()
    db.refresh(task)
    return task


def _build_template_followup_draft(
    *,
    category: str,
    prop_title: Optional[str],
    client_reference: str,
) -> str:
    prop_label = prop_title or "the property"
    if category == "first_enquiry_response":
        return (
            f"Thank you for your enquiry regarding {prop_label}. "
            "Could you confirm your preferred budget range and target timeline so I can share suitable details?"
        )
    if category == "missing_requirements_request":
        return (
            f"Following up on your interest in {prop_label}: please share your preferred bedroom count, "
            "location preferences, and target move-in/purchase timeline."
        )
    if category == "viewing_confirmation":
        return (
            f"We have received your viewing request for {prop_label}. "
            "Please confirm whether the proposed viewing slot works for you."
        )
    if category == "viewing_reschedule":
        return (
            f"Could we arrange an alternative date/time for your viewing of {prop_label}? "
            "Please let me know two slots that suit your schedule."
        )
    if category == "post_viewing_followup":
        return (
            f"Thank you for viewing {prop_label}. Please let me know your feedback or if you have questions before next steps."
        )
    return (
        f"Checking back regarding your interest in {prop_label}. Let me know if you would like an update or a call."
    )


def generate_suggested_followup_message(
    db: Session,
    *,
    task_id: int,
    broker_user: Optional[User] = None,
    actor_user: Optional[User] = None,
    category: str = "followup_after_no_response",
    ai_client: Optional[AIEngineClient] = None,
) -> dict[str, Any]:
    """Generate a draft follow-up message via AI Engine HTTP client with safe template fallback.

    Never sends outbound messages automatically and never marks an enquiry as answered.
    """
    actor = actor_user or broker_user
    if actor is None:
        raise HTTPException(401, "Authenticated actor is required.")
    task = _authorize_task_actor(db, task_id, actor)
    clean_cat = category.strip().lower()
    if clean_cat not in VALID_MESSAGE_CATEGORIES:
        raise HTTPException(422, f"Unsupported follow-up message category '{category}'.")

    prop = db.get(Property, task.property_id) if task.property_id else None
    enq = db.get(PropertyEnquiry, task.enquiry_id) if task.enquiry_id else None
    prop_title = prop.title if prop else None

    client = ai_client or AIEngineClient()
    payload = {
        "enquiry_id": task.enquiry_id or f"task-{task.id}",
        "property_id": task.property_id,
        "enquiry_message": (enq.message if enq else task.description or task.title),
        "source_channel": clean_cat,
    }

    ai_status = "ai_generated"
    error_detail: Optional[str] = None
    draft_text: str = ""

    try:
        resp = client.post_task(
            "/api/broker-agents/lead-intelligence",
            payload,
            idempotent=False,
        )
        candidate = resp.get("suggested_reply") if isinstance(resp, dict) else None
        if isinstance(candidate, str) and candidate.strip():
            draft_text = candidate.strip()
        else:
            raise AIEngineClientError("AI Engine response omitted suggested_reply.")
    except Exception as exc:
        ai_status = "fallback_template"
        error_detail = sanitize_broker_error_message(str(exc))
        draft_text = _build_template_followup_draft(
            category=clean_cat,
            prop_title=prop_title,
            client_reference=task.client_reference,
        )

    task.suggested_message_draft = draft_text
    task.suggested_message_category = clean_cat
    task.suggested_message_status = ai_status
    task.updated_at = utc_now()
    db.commit()
    db.refresh(task)

    return {
        "task_id": task.id,
        "category": clean_cat,
        "status": ai_status,
        "draft": draft_text,
        "sent": False,
        "error": error_detail,
    }


def scan_pending_and_overdue_activities(
    db: Session,
    *,
    now_utc: Optional[datetime] = None,
    broker_id: Optional[int] = None,
    owner_id: Optional[int] = None,
) -> dict[str, int]:
    """Scan unanswered enquiries, pending viewings, and past-due tasks idempotently for Owner & Broker modes."""
    now = now_utc or utc_now()
    new_delay = timedelta(minutes=max(1, int(settings.FOLLOWUP_NEW_ENQUIRY_DELAY_MINUTES)))
    qual_delay = timedelta(hours=max(1, int(settings.FOLLOWUP_QUALIFIED_LEAD_DELAY_HOURS)))
    wait_delay = timedelta(hours=max(1, int(settings.FOLLOWUP_CLIENT_RESPONSE_DELAY_HOURS)))

    stats = {"created_tasks": 0, "marked_overdue": 0}

    # 1. Mark past-due PENDING tasks OVERDUE
    overdue_q = db.query(BrokerFollowupTask).filter(
        BrokerFollowupTask.status == "PENDING",
        BrokerFollowupTask.due_at < now,
    )
    if broker_id is not None:
        overdue_q = overdue_q.filter(BrokerFollowupTask.broker_id == broker_id)
    if owner_id is not None:
        overdue_q = overdue_q.filter(
            BrokerFollowupTask.owner_id == owner_id,
            BrokerFollowupTask.handler_role == "owner",
        )
    for t in overdue_q.all():
        t.status = "OVERDUE"
        t.updated_at = now
        stats["marked_overdue"] += 1

    # 2. Scan PropertyEnquiry records via authoritative handler resolution (Broker-managed or Owner-managed)
    enq_q = db.query(PropertyEnquiry)
    if broker_id is not None:
        enq_q = enq_q.filter(PropertyEnquiry.broker_id == broker_id)

    for enq in enq_q.all():
        ctx = resolve_marketplace_handler(db, enq.property_id, raise_http_on_missing=False)
        if ctx is None:
            continue
        if broker_id is not None and (ctx.handler_role != "broker" or ctx.broker_id != broker_id):
            continue
        if owner_id is not None and (ctx.handler_role != "owner" or ctx.owner_id != owner_id):
            continue
        status_low = str(enq.status).strip().lower()
        if status_low == "closed":
            continue

        handler_key = f"{ctx.handler_role}:{ctx.handler_user_id}"
        if status_low == "new" and not is_enquiry_actually_answered(db, enq):
            due_at = (enq.created_at or now) + new_delay
            if now >= due_at:
                _, dup = create_followup_task(
                    db,
                    broker_id=ctx.broker_id,
                    owner_id=ctx.owner_id,
                    handler_role=ctx.handler_role,
                    property_id=enq.property_id,
                    enquiry_id=enq.id,
                    client_reference=f"user-{enq.user_id}",
                    task_type="NEW_ENQUIRY_RESPONSE",
                    title=f"Respond to new enquiry #{enq.id}",
                    description="Unanswered buyer/tenant enquiry exceeded initial response window.",
                    priority="HIGH",
                    due_at=due_at,
                    idempotency_key=f"fu:enq:{enq.id}:{handler_key}:NEW_ENQUIRY_RESPONSE",
                    commit=False,
                )
                if not dup:
                    stats["created_tasks"] += 1
        elif status_low in {"contacted", "qualified"}:
            due_at = (enq.updated_at or enq.created_at or now) + qual_delay
            if now >= due_at:
                _, dup = create_followup_task(
                    db,
                    broker_id=ctx.broker_id,
                    owner_id=ctx.owner_id,
                    handler_role=ctx.handler_role,
                    property_id=enq.property_id,
                    enquiry_id=enq.id,
                    client_reference=f"user-{enq.user_id}",
                    task_type="LEAD_FOLLOWUP",
                    title=f"Follow up on lead enquiry #{enq.id}",
                    description="No recorded follow-up activity within configured SLA.",
                    priority="MEDIUM",
                    due_at=due_at,
                    idempotency_key=f"fu:enq:{enq.id}:{handler_key}:LEAD_FOLLOWUP",
                    commit=False,
                )
                if not dup:
                    stats["created_tasks"] += 1
        elif status_low in {"waiting_client", "scheduled"}:
            due_at = (enq.updated_at or enq.created_at or now) + wait_delay
            if now >= due_at:
                _, dup = create_followup_task(
                    db,
                    broker_id=ctx.broker_id,
                    owner_id=ctx.owner_id,
                    handler_role=ctx.handler_role,
                    property_id=enq.property_id,
                    enquiry_id=enq.id,
                    client_reference=f"user-{enq.user_id}",
                    task_type="CLIENT_REENGAGEMENT",
                    title=f"Re-engage client for enquiry #{enq.id}",
                    description="Awaiting client response beyond configured interval.",
                    priority="MEDIUM",
                    due_at=due_at,
                    idempotency_key=f"fu:enq:{enq.id}:{handler_key}:CLIENT_REENGAGEMENT",
                    commit=False,
                )
                if not dup:
                    stats["created_tasks"] += 1

    # 3. Scan pending PropertyViewing confirmations respecting Owner vs Broker operational ownership
    # NOTE: Never create broker tasks for AWAITING_OWNER_CONFIRMATION (owner-only action).
    view_q = db.query(PropertyViewing).filter(
        PropertyViewing.status.in_(
            ("AWAITING_BROKER_CONFIRMATION", "AWAITING_OWNER_CONFIRMATION", "RESCHEDULE_REQUESTED")
        )
    )
    if broker_id is not None:
        view_q = view_q.filter(PropertyViewing.broker_id == broker_id)

    for v in view_q.all():
        ctx = resolve_marketplace_handler(db, v.property_id, raise_http_on_missing=False)
        if ctx is None:
            continue
        if ctx.handler_role == "broker":
            if v.status == "AWAITING_OWNER_CONFIRMATION":
                continue
            if broker_id is not None and ctx.broker_id != broker_id:
                continue
            if owner_id is not None:
                continue
        else:
            if v.status == "AWAITING_BROKER_CONFIRMATION":
                continue
            if broker_id is not None:
                continue
            if owner_id is not None and ctx.owner_id != owner_id:
                continue

        ttype = "VIEWING_RESCHEDULE" if v.status == "RESCHEDULE_REQUESTED" else "VIEWING_CONFIRMATION"
        due_at = (v.updated_at or v.created_at or now) + new_delay
        if now >= due_at:
            _, dup = create_followup_task(
                db,
                broker_id=ctx.broker_id,
                owner_id=ctx.owner_id,
                handler_role=ctx.handler_role,
                property_id=v.property_id,
                enquiry_id=v.enquiry_id,
                viewing_id=v.id,
                client_reference=v.client_reference,
                task_type=ttype,
                title=f"Confirm viewing #{v.id}",
                description=f"Viewing request #{v.id} requires {ctx.handler_role} confirmation.",
                priority="HIGH",
                due_at=due_at,
                idempotency_key=f"fu:view:{v.id}:{ctx.handler_role}:{ctx.handler_user_id}:{ttype}",
                commit=False,
            )
            if not dup:
                stats["created_tasks"] += 1

    db.commit()
    return stats


def process_due_followup_reminders(
    db: Session,
    *,
    external_sender: Optional[Callable[[BrokerFollowupReminder, BrokerFollowupTask], bool]] = None,
    limit: int = 50,
) -> dict[str, int]:
    """Deliver due follow-up reminders reliably and cancel reminders for completed/dismissed tasks."""
    now = utc_now()
    due = (
        db.query(BrokerFollowupReminder)
        .filter(
            BrokerFollowupReminder.delivery_status.in_(("pending", "retry_scheduled")),
            (
                BrokerFollowupReminder.next_attempt_at.is_(None)
                | (BrokerFollowupReminder.next_attempt_at <= now)
            ),
        )
        .order_by(BrokerFollowupReminder.scheduled_at.asc())
        .limit(limit)
        .all()
    )
    stats = {"delivered": 0, "retry_scheduled": 0, "failed": 0, "cancelled": 0}
    for rem in due:
        task = db.get(BrokerFollowupTask, rem.task_id)
        if task is None or task.status in {"COMPLETED", "DISMISSED", "CANCELLED"}:
            rem.delivery_status = "cancelled"
            rem.updated_at = now
            stats["cancelled"] += 1
            continue

        prefs = db.get(NotificationPreference, rem.recipient_user_id)
        if prefs is not None and rem.channel == "in_app" and not prefs.in_app_enabled:
            rem.delivery_status = "cancelled"
            rem.failure_reason = "In-app notifications disabled by user preference."
            rem.updated_at = now
            stats["cancelled"] += 1
            continue

        rem.attempts = int(rem.attempts or 0) + 1
        rem.last_attempted_at = now
        try:
            ok = False
            fail_msg: Optional[str] = None
            if rem.channel == "in_app":
                create_notification(
                    db,
                    user_id=rem.recipient_user_id,
                    title=f"Follow-up Due: {task.title}",
                    message=f"Task #{task.id} ({task.priority}) is due for {task.client_reference}.",
                    notif_type="warning" if task.priority == "HIGH" else "info",
                    category="assignment",
                    event_key="lead.followup.due",
                    event_identifier=f"bfr_notif:{rem.idempotency_key}",
                    property_id=task.property_id,
                    entity_type="followup_task",
                    entity_id=task.id,
                )
                ok = True
            elif external_sender is not None:
                ok = bool(external_sender(rem, task))
                if not ok:
                    fail_msg = "External notification provider did not confirm delivery."
            elif is_channel_configured(rem.channel):
                res = send_followup_external_reminder(db, rem, task)
                ok = res.delivered
                if not ok:
                    fail_msg = res.error or "External notification delivery failed."
            else:
                fail_msg = (
                    f"Notification channel '{rem.channel}' provider is not configured; reminder cannot be marked delivered."
                )

            if ok:
                rem.delivery_status = "delivered"
                rem.delivered_at = now
                rem.failure_reason = None
                rem.updated_at = now
                stats["delivered"] += 1
            else:
                raise RuntimeError(fail_msg or "Delivery failed")
        except Exception as exc:
            err = sanitize_broker_error_message(str(exc))
            rem.failure_reason = err
            if rem.attempts >= rem.max_attempts:
                rem.delivery_status = "failed"
                stats["failed"] += 1
            else:
                rem.delivery_status = "retry_scheduled"
                rem.next_attempt_at = now + timedelta(minutes=5 * (2 ** max(rem.attempts - 1, 0)))
                stats["retry_scheduled"] += 1
            rem.updated_at = now
    db.commit()
    return stats


def get_followup_dashboard_summary(
    db: Session,
    *,
    broker_id: Optional[int] = None,
    owner_id: Optional[int] = None,
) -> dict[str, Any]:
    """Compute real DB metrics strictly scoped to Owner-handled or active Broker-handled properties."""
    now = utc_now()
    tz = resolve_user_timezone(db, broker_id=broker_id, owner_id=owner_id)
    tz_obj = get_tzinfo(tz)
    local_now = now.replace(tzinfo=timezone.utc).astimezone(tz_obj)
    today_start_utc = datetime.combine(local_now.date(), dt_time(0, 0), tzinfo=tz_obj).astimezone(timezone.utc).replace(tzinfo=None)
    today_end_utc = today_start_utc + timedelta(days=1)

    if owner_id is not None and broker_id is None:
        owner_prop_ids = [
            int(r[0]) for r in db.query(Property.id).filter(Property.owner_id == owner_id).all()
        ]
        active_broker_props = {
            int(r[0])
            for r in db.query(BrokerAssignment.property_id)
            .filter(
                BrokerAssignment.property_id.in_(owner_prop_ids or [-1]),
                BrokerAssignment.status == "active",
            )
            .all()
        }
        direct_prop_ids = [pid for pid in owner_prop_ids if pid not in active_broker_props]
        if not direct_prop_ids:
            return {
                "pending_tasks": 0,
                "overdue_tasks": 0,
                "due_today": 0,
                "new_enquiries_awaiting_response": 0,
                "pending_viewing_confirmations": 0,
                "completed_followups": 0,
            }

        base_q = db.query(BrokerFollowupTask).filter(
            BrokerFollowupTask.handler_role == "owner",
            BrokerFollowupTask.owner_id == owner_id,
            (BrokerFollowupTask.property_id.is_(None) | BrokerFollowupTask.property_id.in_(direct_prop_ids)),
        )
        pending_tasks = base_q.filter(BrokerFollowupTask.status.in_(("PENDING", "IN_PROGRESS"))).count()
        overdue_tasks = base_q.filter(
            BrokerFollowupTask.status.in_(("OVERDUE", "PENDING")),
            BrokerFollowupTask.due_at < now,
        ).count()
        due_today = base_q.filter(
            BrokerFollowupTask.status.in_(("PENDING", "IN_PROGRESS", "OVERDUE")),
            BrokerFollowupTask.due_at >= today_start_utc,
            BrokerFollowupTask.due_at < today_end_utc,
        ).count()
        completed_followups = base_q.filter(BrokerFollowupTask.status == "COMPLETED").count()

        new_enq_count = (
            db.query(PropertyEnquiry)
            .filter(
                PropertyEnquiry.property_id.in_(direct_prop_ids),
                PropertyEnquiry.status == "new",
            )
            .count()
        )
        pending_viewings = (
            db.query(PropertyViewing)
            .filter(
                PropertyViewing.property_id.in_(owner_prop_ids),
                PropertyViewing.status.in_(("AWAITING_OWNER_CONFIRMATION", "RESCHEDULE_REQUESTED")),
            )
            .count()
        )
        return {
            "pending_tasks": pending_tasks,
            "overdue_tasks": overdue_tasks,
            "due_today": due_today,
            "new_enquiries_awaiting_response": new_enq_count,
            "pending_viewing_confirmations": pending_viewings,
            "completed_followups": completed_followups,
        }

    if broker_id is None:
        raise HTTPException(422, "broker_id or owner_id is required.")

    active_prop_ids = [
        r[0]
        for r in db.query(BrokerAssignment.property_id)
        .filter(
            BrokerAssignment.broker_id == broker_id,
            BrokerAssignment.status == "active",
        )
        .all()
    ]
    if not active_prop_ids:
        return {
            "pending_tasks": 0,
            "overdue_tasks": 0,
            "due_today": 0,
            "new_enquiries_awaiting_response": 0,
            "pending_viewing_confirmations": 0,
            "completed_followups": 0,
        }

    base_q = db.query(BrokerFollowupTask).filter(
        BrokerFollowupTask.broker_id == broker_id,
        BrokerFollowupTask.handler_role == "broker",
        (BrokerFollowupTask.property_id.is_(None) | BrokerFollowupTask.property_id.in_(active_prop_ids)),
    )
    pending_tasks = base_q.filter(BrokerFollowupTask.status.in_(("PENDING", "IN_PROGRESS"))).count()
    overdue_tasks = base_q.filter(
        BrokerFollowupTask.status.in_(("OVERDUE", "PENDING")),
        BrokerFollowupTask.due_at < now,
    ).count()
    due_today = base_q.filter(
        BrokerFollowupTask.status.in_(("PENDING", "IN_PROGRESS", "OVERDUE")),
        BrokerFollowupTask.due_at >= today_start_utc,
        BrokerFollowupTask.due_at < today_end_utc,
    ).count()
    completed_followups = base_q.filter(BrokerFollowupTask.status == "COMPLETED").count()

    new_enq_count = (
        db.query(PropertyEnquiry)
        .filter(
            PropertyEnquiry.broker_id == broker_id,
            PropertyEnquiry.property_id.in_(active_prop_ids),
            PropertyEnquiry.status == "new",
        )
        .count()
    )
    pending_viewings = (
        db.query(PropertyViewing)
        .filter(
            PropertyViewing.broker_id == broker_id,
            PropertyViewing.property_id.in_(active_prop_ids),
            PropertyViewing.status.in_(("AWAITING_BROKER_CONFIRMATION", "RESCHEDULE_REQUESTED")),
        )
        .count()
    )

    return {
        "pending_tasks": pending_tasks,
        "overdue_tasks": overdue_tasks,
        "due_today": due_today,
        "new_enquiries_awaiting_response": new_enq_count,
        "pending_viewing_confirmations": pending_viewings,
        "completed_followups": completed_followups,
    }


def serialize_followup_task(db: Session, task: BrokerFollowupTask) -> dict[str, Any]:
    rems = (
        db.query(BrokerFollowupReminder)
        .filter(BrokerFollowupReminder.task_id == task.id)
        .order_by(BrokerFollowupReminder.scheduled_at.asc())
        .all()
    )
    return {
        "id": task.id,
        "broker_id": task.broker_id,
        "owner_id": task.owner_id,
        "handler_role": task.handler_role or ("broker" if task.broker_id is not None else "owner"),
        "property_id": task.property_id,
        "enquiry_id": task.enquiry_id,
        "viewing_id": task.viewing_id,
        "client_reference": task.client_reference,
        "task_type": task.task_type,
        "title": task.title,
        "description": task.description,
        "priority": task.priority,
        "status": task.status,
        "due_at": task.due_at.isoformat() if task.due_at else None,
        "timezone_name": task.timezone_name,
        "assigned_to": task.assigned_to,
        "last_contact_at": task.last_contact_at.isoformat() if task.last_contact_at else None,
        "completion_notes": task.completion_notes,
        "dismissal_reason": task.dismissal_reason,
        "suggested_message_draft": task.suggested_message_draft,
        "suggested_message_category": task.suggested_message_category,
        "suggested_message_status": task.suggested_message_status,
        "completed_at": task.completed_at.isoformat() if task.completed_at else None,
        "created_at": task.created_at.isoformat() if task.created_at else None,
        "updated_at": task.updated_at.isoformat() if task.updated_at else None,
        "reminders": [
            {
                "id": r.id,
                "channel": r.channel,
                "scheduled_at": r.scheduled_at.isoformat() if r.scheduled_at else None,
                "delivery_status": r.delivery_status,
                "attempts": r.attempts,
                "failure_reason": r.failure_reason,
            }
            for r in rems
        ],
    }


def cancel_followups_for_client_property(
    db: Session,
    *,
    property_id: int,
    buyer_user_id: int,
    reason: str = "Offer accepted and deal initiated.",
    commit: bool = False,
) -> int:
    """Cancel open follow-up tasks and pending reminders for a property+client on offer acceptance."""
    client_ref = f"user-{buyer_user_id}"
    open_tasks = (
        db.query(BrokerFollowupTask)
        .filter(
            BrokerFollowupTask.property_id == property_id,
            BrokerFollowupTask.client_reference == client_ref,
            BrokerFollowupTask.status.in_(("PENDING", "IN_PROGRESS", "OVERDUE")),
        )
        .all()
    )
    now = utc_now()
    for task in open_tasks:
        task.status = "CANCELLED"
        task.dismissal_reason = reason[:500]
        task.updated_at = now
        _cancel_task_reminders(db, task.id)

    if commit:
        db.commit()
    else:
        db.flush()
    return len(open_tasks)


def send_followup_task_message(
    db: Session,
    *,
    task_id: int,
    actor_user: User,
    channel: str = "email",
    category: Optional[str] = None,
    subject_override: Optional[str] = None,
    message_override: Optional[str] = None,
    ai_client: Optional[AIEngineClient] = None,
    transport: Optional[Any] = None,
    smtp_factory: Optional[Callable[..., Any]] = None,
) -> tuple[int, dict[str, Any]]:
    """Send a follow-up message through configured external Email/SMS/WhatsApp providers.

    Fails closed with status 501 when credentials for the requested channel are not configured.
    """
    task = _authorize_task_actor(db, task_id, actor_user)
    clean_channel = (channel or "email").strip().lower()
    if clean_channel not in {"email", "sms", "whatsapp"}:
        raise HTTPException(422, "channel must be 'email', 'sms', or 'whatsapp'.")

    if not is_channel_configured(clean_channel) and transport is None and smtp_factory is None:
        return (
            501,
            {
                "sent": False,
                "channel": clean_channel,
                "task_id": task.id,
                "draft": task.suggested_message_draft,
                "draft_status": task.suggested_message_status,
                "detail": (
                    f"External outbound messaging provider for '{clean_channel}' is not configured; "
                    "review the stored draft and send manually."
                ),
            },
        )

    enq = db.get(PropertyEnquiry, task.enquiry_id) if task.enquiry_id else None
    prop = db.get(Property, task.property_id) if task.property_id else None
    recipient_user: Optional[User] = None
    if enq is not None:
        recipient_user = db.get(User, enq.user_id)
    elif task.client_reference and task.client_reference.startswith("user-"):
        tail = task.client_reference.split("user-", 1)[1]
        if tail.isdigit():
            recipient_user = db.get(User, int(tail))

    if recipient_user is None:
        raise HTTPException(422, "No recipient user profile is linked to this follow-up task.")

    prop_title = prop.title if prop else None
    clean_cat = (category or task.suggested_message_category or "followup_after_no_response").strip().lower()
    subject_text = (subject_override or f"Propverse Update: {prop_title or task.title}").strip()[:200]
    body_text = (message_override or task.suggested_message_draft or "").strip()

    if not body_text:
        client = ai_client or AIEngineClient()
        try:
            ai_res = client.post_task(
                "/api/broker-agents/communication-draft",
                {
                    "channel": clean_channel,
                    "category": clean_cat,
                    "handler_role": task.handler_role or "broker",
                    "property_id": task.property_id,
                    "property_title": prop_title,
                    "location": prop.area if prop else None,
                    "enquiry_context": (enq.message if enq else task.description or task.title),
                },
                idempotent=True,
            )
            if isinstance(ai_res, dict) and ai_res.get("message_body"):
                body_text = str(ai_res["message_body"]).strip()
                if not subject_override and ai_res.get("subject"):
                    subject_text = str(ai_res["subject"]).strip()[:200]
        except Exception:
            body_text = _build_template_followup_draft(
                category=clean_cat,
                prop_title=prop_title,
                client_reference=task.client_reference,
            )

    res = dispatch_external_channel_message(
        channel=clean_channel,
        to_email=recipient_user.email,
        to_phone=recipient_user.phone,
        subject=subject_text,
        body=body_text,
        transport=transport,
        smtp_factory=smtp_factory,
    )
    now = utc_now()
    task.suggested_message_draft = body_text
    task.suggested_message_category = clean_cat

    if res.delivered:
        task.suggested_message_status = "sent"
        task.last_contact_at = now
        task.updated_at = now
        if enq is not None and enq.status == "new":
            enq.status = "contacted"
            enq.updated_at = now
        db.commit()
        db.refresh(task)
        return (
            200,
            {
                "sent": True,
                "channel": clean_channel,
                "provider": res.provider,
                "external_message_id": res.external_message_id,
                "task_id": task.id,
                "draft": body_text,
                "draft_status": task.suggested_message_status,
            },
        )

    task.suggested_message_status = "send_failed"
    task.updated_at = now
    db.commit()
    return (
        502,
        {
            "sent": False,
            "channel": clean_channel,
            "provider": res.provider,
            "task_id": task.id,
            "draft": body_text,
            "draft_status": task.suggested_message_status,
            "detail": res.error or "External message delivery failed.",
        },
    )


def handle_lead_followup_due_event(
    db: Session,
    event: BrokerAutomationEvent,
) -> dict[str, Any]:
    """Unified Automation Handler registered for `lead.followup.due` (Owner- & Broker-handled)."""
    eff_role = event.handler_role or ("broker" if event.broker_id is not None else "owner")
    eff_broker_id = event.broker_id
    eff_owner_id = event.owner_id

    if event.property_id is not None:
        ctx = resolve_marketplace_handler(db, event.property_id, raise_http_on_missing=False)
        if ctx is None:
            raise BrokerAuthorizationError("Referenced property does not exist.")
        eff_role = ctx.handler_role
        eff_broker_id = ctx.broker_id
        eff_owner_id = ctx.owner_id
    elif eff_role == "broker" and eff_broker_id is None:
        raise BrokerAuthorizationError("lead.followup.due event requires resolved broker_id.")
    elif eff_role == "owner" and eff_owner_id is None:
        raise BrokerAuthorizationError("lead.followup.due event requires resolved owner_id.")

    payload = dict(event.payload_json or {})
    enquiry_id = event.enquiry_id or payload.get("enquiry_id")
    viewing_id = payload.get("viewing_id")

    if enquiry_id is not None:
        enq = db.get(PropertyEnquiry, int(enquiry_id))
        if enq is not None:
            if eff_role == "broker" and enq.broker_id is not None and enq.broker_id != eff_broker_id:
                raise BrokerAuthorizationError("Enquiry belongs to another broker.")
            if is_enquiry_actually_answered(db, enq) and payload.get("force") is not True:
                return {
                    "skipped": True,
                    "reason": "enquiry_already_answered",
                    "enquiry_id": enq.id,
                }

    if viewing_id is not None:
        v = db.get(PropertyViewing, int(viewing_id))
        if v is not None and v.status in {"CONFIRMED", "CANCELLED", "COMPLETED"}:
            return {
                "skipped": True,
                "reason": f"viewing_already_{v.status.lower()}",
                "viewing_id": v.id,
            }

    task_type = str(payload.get("task_type") or ("NEW_ENQUIRY_RESPONSE" if enquiry_id else "LEAD_FOLLOWUP"))
    assignee_id = eff_broker_id if eff_role == "broker" else eff_owner_id
    task, duplicate = create_followup_task(
        db,
        broker_id=eff_broker_id,
        owner_id=eff_owner_id,
        handler_role=eff_role,
        assigned_to=assignee_id,
        property_id=event.property_id,
        enquiry_id=int(enquiry_id) if enquiry_id is not None else None,
        viewing_id=int(viewing_id) if viewing_id is not None else None,
        client_reference=str(payload.get("client_reference") or "client-unspecified"),
        task_type=task_type,
        title=str(payload.get("title") or f"Follow-up for {task_type.replace('_', ' ').lower()}"),
        description=payload.get("description"),
        priority=str(payload.get("priority") or "MEDIUM"),
        respect_business_hours=bool(payload.get("respect_business_hours", False)),
        source_event_id=event.id,
        idempotency_key=f"fu:evt:{event.idempotency_key}",
        commit=False,
    )
    return {
        "task_id": task.id,
        "duplicate": duplicate,
        "task_type": task.task_type,
        "status": task.status,
        "handler_role": task.handler_role,
    }


broker_handler_registry.register(
    "lead.followup.due",
    "followup_manager.handle_lead_followup_due",
    handle_lead_followup_due_event,
    replace=True,
)
