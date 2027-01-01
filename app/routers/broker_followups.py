"""Phase 6 Follow-up Manager API Router for Broker Portal."""

from __future__ import annotations

from datetime import datetime
from typing import Optional

from fastapi import APIRouter, Depends, HTTPException, Query
from fastapi.responses import JSONResponse
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy.orm import Session

from app.database import get_db
from app.models import User
from app.owner_manager_models import BrokerAssignment, BrokerFollowupTask, utc_now
from app.services.broker_auth import assert_broker_active_assignment, require_broker_user
from app.services.followup_manager import (
    VALID_MESSAGE_CATEGORIES,
    complete_followup_task,
    create_followup_task,
    dismiss_followup_task,
    generate_suggested_followup_message,
    get_followup_dashboard_summary,
    send_followup_task_message,
    serialize_followup_task,
    update_followup_task,
)

router = APIRouter(prefix="/api/v1/broker/followups", tags=["Broker Follow-ups"])


class FollowupCreateIn(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True, extra="forbid")

    property_id: Optional[int] = Field(default=None, ge=1)
    enquiry_id: Optional[int] = Field(default=None, ge=1)
    viewing_id: Optional[int] = Field(default=None, ge=1)
    client_reference: str = Field(default="client-unspecified", max_length=120)
    task_type: str = Field(default="GENERAL_BROKER_FOLLOWUP", max_length=40)
    title: str = Field(..., min_length=2, max_length=240)
    description: Optional[str] = Field(default=None, max_length=2000)
    priority: str = Field(default="MEDIUM", max_length=24)
    due_at: Optional[datetime] = None
    timezone_name: Optional[str] = Field(default=None, max_length=64)
    respect_business_hours: bool = False
    idempotency_key: Optional[str] = Field(default=None, max_length=180)


class FollowupUpdateIn(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True, extra="forbid")

    title: Optional[str] = Field(default=None, min_length=2, max_length=240)
    description: Optional[str] = Field(default=None, max_length=2000)
    priority: Optional[str] = Field(default=None, max_length=24)
    status: Optional[str] = Field(default=None, max_length=24)
    due_at: Optional[datetime] = None


class FollowupCompleteIn(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True, extra="forbid")

    completion_notes: Optional[str] = Field(default=None, max_length=1000)
    contact_recorded: bool = True


class FollowupDismissIn(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True, extra="forbid")

    reason: str = Field(..., min_length=2, max_length=500)


class SuggestMessageIn(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True, extra="forbid")

    category: str = Field(default="followup_after_no_response", max_length=64)


class SendFollowupMessageIn(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True, extra="forbid")

    channel: str = Field(default="email", max_length=24)
    category: Optional[str] = Field(default=None, max_length=64)
    subject: Optional[str] = Field(default=None, max_length=200)
    message: Optional[str] = Field(default=None, max_length=2000)


@router.get("/summary")
def followup_dashboard_summary(
    db: Session = Depends(get_db),
    broker_user: User = Depends(require_broker_user),
):
    return get_followup_dashboard_summary(db, broker_id=broker_user.id)


@router.get("")
def list_broker_followups(
    status: Optional[str] = Query(default=None, max_length=24),
    priority: Optional[str] = Query(default=None, max_length=24),
    task_type: Optional[str] = Query(default=None, max_length=40),
    client_reference: Optional[str] = Query(default=None, max_length=120),
    enquiry_id: Optional[int] = Query(default=None, ge=1),
    viewing_id: Optional[int] = Query(default=None, ge=1),
    due_from: Optional[datetime] = None,
    due_to: Optional[datetime] = None,
    overdue: bool = Query(default=False),
    page: int = Query(default=1, ge=1),
    limit: int = Query(default=20, ge=1, le=100),
    db: Session = Depends(get_db),
    broker_user: User = Depends(require_broker_user),
):
    active_props = [
        r[0]
        for r in db.query(BrokerAssignment.property_id)
        .filter(BrokerAssignment.broker_id == broker_user.id, BrokerAssignment.status == "active")
        .all()
    ]
    q = db.query(BrokerFollowupTask).filter(
        BrokerFollowupTask.broker_id == broker_user.id,
        (
            BrokerFollowupTask.property_id.is_(None)
            | (BrokerFollowupTask.property_id.in_(active_props) if active_props else False)
        ),
    )
    if status:
        q = q.filter(BrokerFollowupTask.status == status.strip().upper())
    if priority:
        q = q.filter(BrokerFollowupTask.priority == priority.strip().upper())
    if task_type:
        q = q.filter(BrokerFollowupTask.task_type == task_type.strip().upper())
    if client_reference:
        q = q.filter(BrokerFollowupTask.client_reference == client_reference.strip())
    if enquiry_id is not None:
        q = q.filter(BrokerFollowupTask.enquiry_id == enquiry_id)
    if viewing_id is not None:
        q = q.filter(BrokerFollowupTask.viewing_id == viewing_id)
    if due_from is not None:
        q = q.filter(BrokerFollowupTask.due_at >= due_from)
    if due_to is not None:
        q = q.filter(BrokerFollowupTask.due_at <= due_to)
    if overdue:
        q = q.filter(
            BrokerFollowupTask.status.in_(("PENDING", "IN_PROGRESS", "OVERDUE")),
            BrokerFollowupTask.due_at < utc_now(),
        )

    total = q.count()
    rows = q.order_by(BrokerFollowupTask.due_at.asc(), BrokerFollowupTask.id.desc()).offset((page - 1) * limit).limit(limit).all()
    return {
        "items": [serialize_followup_task(db, r) for r in rows],
        "total": total,
        "page": page,
        "limit": limit,
    }


@router.post("", status_code=201)
def create_broker_followup(
    body: FollowupCreateIn,
    db: Session = Depends(get_db),
    broker_user: User = Depends(require_broker_user),
):
    task, duplicate = create_followup_task(
        db,
        broker_id=broker_user.id,
        assigned_to=broker_user.id,
        property_id=body.property_id,
        enquiry_id=body.enquiry_id,
        viewing_id=body.viewing_id,
        client_reference=body.client_reference,
        task_type=body.task_type,
        title=body.title,
        description=body.description,
        priority=body.priority,
        due_at=body.due_at,
        timezone_name=body.timezone_name,
        respect_business_hours=body.respect_business_hours,
        idempotency_key=body.idempotency_key,
    )
    data = serialize_followup_task(db, task)
    data["duplicate"] = duplicate
    return data


@router.get("/{task_id}")
def get_broker_followup(
    task_id: int,
    db: Session = Depends(get_db),
    broker_user: User = Depends(require_broker_user),
):
    task = db.get(BrokerFollowupTask, task_id)
    if task is None:
        raise HTTPException(404, "Follow-up task not found.")
    if task.broker_id != broker_user.id:
        raise HTTPException(403, "Access denied for another broker's follow-up task.")
    if task.property_id is not None:
        assert_broker_active_assignment(db, broker_user.id, task.property_id)
    return serialize_followup_task(db, task)


@router.patch("/{task_id}")
def patch_broker_followup(
    task_id: int,
    body: FollowupUpdateIn,
    db: Session = Depends(get_db),
    broker_user: User = Depends(require_broker_user),
):
    task = update_followup_task(
        db,
        task_id=task_id,
        broker_user=broker_user,
        title=body.title,
        description=body.description,
        priority=body.priority,
        status=body.status,
        due_at=body.due_at,
    )
    return serialize_followup_task(db, task)


@router.post("/{task_id}/complete")
def complete_broker_followup(
    task_id: int,
    body: Optional[FollowupCompleteIn] = None,
    db: Session = Depends(get_db),
    broker_user: User = Depends(require_broker_user),
):
    task = complete_followup_task(
        db,
        task_id=task_id,
        broker_user=broker_user,
        completion_notes=body.completion_notes if body else None,
        contact_recorded=body.contact_recorded if body else True,
    )
    return serialize_followup_task(db, task)


@router.post("/{task_id}/dismiss")
def dismiss_broker_followup(
    task_id: int,
    body: FollowupDismissIn,
    db: Session = Depends(get_db),
    broker_user: User = Depends(require_broker_user),
):
    task = dismiss_followup_task(
        db,
        task_id=task_id,
        broker_user=broker_user,
        reason=body.reason,
    )
    return serialize_followup_task(db, task)


@router.post("/{task_id}/suggest-message")
def suggest_followup_message_endpoint(
    task_id: int,
    body: Optional[SuggestMessageIn] = None,
    db: Session = Depends(get_db),
    broker_user: User = Depends(require_broker_user),
):
    cat = body.category if body else "followup_after_no_response"
    if cat not in VALID_MESSAGE_CATEGORIES:
        raise HTTPException(422, f"Unsupported message category '{cat}'.")
    return generate_suggested_followup_message(
        db,
        task_id=task_id,
        broker_user=broker_user,
        category=cat,
    )


@router.post("/{task_id}/send-message")
def send_followup_message_endpoint(
    task_id: int,
    body: Optional[SendFollowupMessageIn] = None,
    db: Session = Depends(get_db),
    broker_user: User = Depends(require_broker_user),
):
    """Deliver a follow-up message via configured Email/SMS/WhatsApp providers (501 if unconfigured)."""
    code, content = send_followup_task_message(
        db,
        task_id=task_id,
        actor_user=broker_user,
        channel=body.channel if body else "email",
        category=body.category if body else None,
        subject_override=body.subject if body else None,
        message_override=body.message if body else None,
    )
    return JSONResponse(status_code=code, content=content)
