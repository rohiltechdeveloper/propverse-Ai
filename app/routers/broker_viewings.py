"""Phase 5 Viewing Scheduler API Router for Broker Portal & Owner Confirmations."""

from __future__ import annotations

from datetime import datetime
from typing import Optional

from fastapi import APIRouter, Depends, HTTPException, Query
from fastapi.responses import Response
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy.orm import Session

from app.config import settings
from app.database import get_db
from app.models import Property, Role, User
from app.owner_manager_deps import get_portal_user
from app.owner_manager_models import (
    BrokerAssignment,
    PropertyViewing,
    ViewingCalendarEvent,
    utc_now,
)
from app.services.broker_auth import assert_broker_active_assignment, require_broker_user
from app.services.calendar_service import build_viewing_ics_invite, serialize_calendar_event
from app.services.viewing_scheduler import (
    cancel_viewing,
    check_viewing_availability,
    confirm_viewing,
    create_viewing_request,
    parse_viewing_slot_to_utc,
    reject_viewing,
    reschedule_viewing,
    resolve_user_timezone,
    serialize_viewing,
)

router = APIRouter(prefix="/api/v1/broker/viewings", tags=["Broker Viewings"])


class ViewingCreateIn(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True, extra="forbid")

    property_id: int = Field(..., ge=1)
    client_reference: Optional[str] = Field(default=None, max_length=120)
    client_user_id: Optional[int] = Field(default=None, ge=1)
    enquiry_id: Optional[int] = Field(default=None, ge=1)
    listing_id: Optional[int] = Field(default=None, ge=1)
    preferred_date: Optional[str] = Field(default=None, max_length=16)
    preferred_time: Optional[str] = Field(default=None, max_length=16)
    alternative_date: Optional[str] = Field(default=None, max_length=16)
    alternative_time: Optional[str] = Field(default=None, max_length=16)
    viewing_mode: str = Field(default="IN_PERSON", max_length=20)
    timezone_name: Optional[str] = Field(default=None, max_length=64)
    duration_minutes: Optional[int] = Field(default=None, ge=10, le=240)
    client_notes: Optional[str] = Field(default=None, max_length=1000)
    requires_owner_confirmation: Optional[bool] = None
    idempotency_key: Optional[str] = Field(default=None, max_length=160)


class ViewingUpdateIn(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True, extra="forbid")

    viewing_mode: Optional[str] = Field(default=None, max_length=20)
    client_notes: Optional[str] = Field(default=None, max_length=1000)
    alternative_date: Optional[str] = Field(default=None, max_length=16)
    alternative_time: Optional[str] = Field(default=None, max_length=16)


class ViewingAvailabilityIn(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True, extra="forbid")

    property_id: int = Field(..., ge=1)
    preferred_date: str = Field(..., max_length=16)
    preferred_time: str = Field(..., max_length=16)
    timezone_name: Optional[str] = Field(default=None, max_length=64)
    duration_minutes: Optional[int] = Field(default=None, ge=10, le=240)
    requires_owner_confirmation: Optional[bool] = None


class ViewingDecisionIn(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True, extra="forbid")

    comment: Optional[str] = Field(default=None, max_length=500)


class ViewingRejectIn(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True, extra="forbid")

    reason: str = Field(..., min_length=2, max_length=500)


class ViewingRescheduleIn(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True, extra="forbid")

    preferred_date: str = Field(..., max_length=16)
    preferred_time: str = Field(..., max_length=16)
    timezone_name: Optional[str] = Field(default=None, max_length=64)
    reason: Optional[str] = Field(default=None, max_length=500)


@router.post("", status_code=201)
def create_broker_viewing(
    body: ViewingCreateIn,
    db: Session = Depends(get_db),
    broker_user: User = Depends(require_broker_user),
):
    viewing = create_viewing_request(
        db,
        broker_user=broker_user,
        property_id=body.property_id,
        client_reference=body.client_reference,
        client_user_id=body.client_user_id,
        enquiry_id=body.enquiry_id,
        listing_id=body.listing_id,
        preferred_date=body.preferred_date,
        preferred_time=body.preferred_time,
        alternative_date=body.alternative_date,
        alternative_time=body.alternative_time,
        viewing_mode=body.viewing_mode,
        timezone_name=body.timezone_name,
        duration_minutes=body.duration_minutes,
        client_notes=body.client_notes,
        requires_owner_confirmation=body.requires_owner_confirmation,
        idempotency_key=body.idempotency_key,
    )
    return serialize_viewing(db, viewing)


@router.post("/availability")
def check_slot_availability_endpoint(
    body: ViewingAvailabilityIn,
    db: Session = Depends(get_db),
    broker_user: User = Depends(require_broker_user),
):
    prop = assert_broker_active_assignment(db, broker_user.id, body.property_id)
    tz = resolve_user_timezone(
        db,
        requested_timezone=body.timezone_name,
        broker_id=broker_user.id,
        owner_id=prop.owner_id,
    )
    dur = max(10, min(int(body.duration_minutes or settings.VIEWING_DEFAULT_DURATION_MINUTES), 240))
    start_utc, end_utc = parse_viewing_slot_to_utc(
        preferred_date=body.preferred_date,
        preferred_time=body.preferred_time,
        timezone_name=tz,
        duration_minutes=dur,
    )
    owner_req = (
        bool(body.requires_owner_confirmation)
        if body.requires_owner_confirmation is not None
        else bool(prop.owner_id is not None)
    )
    res = check_viewing_availability(
        db,
        property_id=prop.id,
        broker_id=broker_user.id,
        start_utc=start_utc,
        end_utc=end_utc,
        buffer_minutes=settings.VIEWING_BOOKING_BUFFER_MINUTES,
        requires_owner_confirmation=owner_req,
    )
    return {
        "property_id": prop.id,
        "timezone_name": tz,
        "start_at_utc": start_utc.isoformat(),
        "end_at_utc": end_utc.isoformat(),
        "availability_status": res.availability_status,
        "slot_available": res.slot_available,
        "reasons": list(res.reasons),
        "conflicting_viewing_ids": list(res.conflicting_viewing_ids),
    }


@router.get("")
def list_broker_viewings(
    status: Optional[str] = Query(default=None, max_length=36),
    property_id: Optional[int] = Query(default=None, ge=1),
    client_reference: Optional[str] = Query(default=None, max_length=120),
    date_from: Optional[str] = Query(default=None, max_length=16),
    date_to: Optional[str] = Query(default=None, max_length=16),
    upcoming: bool = Query(default=False),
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
    if property_id is not None:
        assert_broker_active_assignment(db, broker_user.id, property_id)
        allowed = [property_id]
    else:
        allowed = active_props

    if not allowed:
        return {"items": [], "total": 0, "page": page, "limit": limit}

    q = db.query(PropertyViewing).filter(
        PropertyViewing.broker_id == broker_user.id,
        PropertyViewing.property_id.in_(allowed),
    )
    if status:
        q = q.filter(PropertyViewing.status == status.strip().upper())
    if client_reference:
        q = q.filter(PropertyViewing.client_reference == client_reference.strip())
    if date_from:
        q = q.filter(PropertyViewing.preferred_date_str >= date_from.strip())
    if date_to:
        q = q.filter(PropertyViewing.preferred_date_str <= date_to.strip())
    if upcoming:
        q = q.filter(
            PropertyViewing.scheduled_start_at >= utc_now(),
            PropertyViewing.status.in_(("CONFIRMED", "AWAITING_BROKER_CONFIRMATION", "AWAITING_OWNER_CONFIRMATION")),
        )

    total = q.count()
    rows = q.order_by(PropertyViewing.id.desc()).offset((page - 1) * limit).limit(limit).all()
    return {
        "items": [serialize_viewing(db, r) for r in rows],
        "total": total,
        "page": page,
        "limit": limit,
    }


@router.get("/{viewing_id}")
def get_broker_viewing(
    viewing_id: int,
    db: Session = Depends(get_db),
    broker_user: User = Depends(require_broker_user),
):
    viewing = db.get(PropertyViewing, viewing_id)
    if viewing is None:
        raise HTTPException(404, "Viewing not found.")
    if viewing.broker_id != broker_user.id:
        raise HTTPException(403, "Access denied for another broker's viewing.")
    assert_broker_active_assignment(db, broker_user.id, viewing.property_id)
    return serialize_viewing(db, viewing)


@router.patch("/{viewing_id}")
def update_broker_viewing(
    viewing_id: int,
    body: ViewingUpdateIn,
    db: Session = Depends(get_db),
    broker_user: User = Depends(require_broker_user),
):
    viewing = db.get(PropertyViewing, viewing_id)
    if viewing is None:
        raise HTTPException(404, "Viewing not found.")
    if viewing.broker_id != broker_user.id:
        raise HTTPException(403, "Access denied for another broker's viewing.")
    assert_broker_active_assignment(db, broker_user.id, viewing.property_id)
    if viewing.status in {"CANCELLED", "COMPLETED"}:
        raise HTTPException(409, f"Cannot update viewing in status '{viewing.status}'.")

    if body.viewing_mode is not None:
        mode = body.viewing_mode.strip().upper()
        if mode not in {"IN_PERSON", "VIRTUAL"}:
            raise HTTPException(422, "viewing_mode must be IN_PERSON or VIRTUAL.")
        viewing.viewing_mode = mode
    if body.client_notes is not None:
        viewing.client_notes = body.client_notes.strip() or None
    if body.alternative_date is not None:
        viewing.alternative_date_str = body.alternative_date
    if body.alternative_time is not None:
        viewing.alternative_time_str = body.alternative_time
    viewing.updated_at = utc_now()
    db.commit()
    db.refresh(viewing)
    return serialize_viewing(db, viewing)


@router.post("/{viewing_id}/confirm")
def confirm_viewing_endpoint(
    viewing_id: int,
    body: Optional[ViewingDecisionIn] = None,
    db: Session = Depends(get_db),
    user: User = Depends(get_portal_user),
):
    if user.role not in (Role.broker, Role.owner) or not user.is_active:
        raise HTTPException(403, "Only active Broker or Property Owner can confirm viewings.")
    viewing = confirm_viewing(
        db,
        viewing_id=viewing_id,
        actor_user=user,
        comment=body.comment if body else None,
    )
    return serialize_viewing(db, viewing)


@router.post("/{viewing_id}/reject")
def reject_viewing_endpoint(
    viewing_id: int,
    body: ViewingRejectIn,
    db: Session = Depends(get_db),
    user: User = Depends(get_portal_user),
):
    if user.role not in (Role.broker, Role.owner) or not user.is_active:
        raise HTTPException(403, "Only active Broker or Property Owner can reject viewings.")
    viewing = reject_viewing(
        db,
        viewing_id=viewing_id,
        actor_user=user,
        reason=body.reason,
    )
    return serialize_viewing(db, viewing)


@router.post("/{viewing_id}/cancel")
def cancel_viewing_endpoint(
    viewing_id: int,
    body: ViewingRejectIn,
    db: Session = Depends(get_db),
    broker_user: User = Depends(require_broker_user),
):
    viewing = cancel_viewing(
        db,
        viewing_id=viewing_id,
        broker_user=broker_user,
        reason=body.reason,
    )
    return serialize_viewing(db, viewing)


@router.post("/{viewing_id}/reschedule")
def reschedule_viewing_endpoint(
    viewing_id: int,
    body: ViewingRescheduleIn,
    db: Session = Depends(get_db),
    broker_user: User = Depends(require_broker_user),
):
    viewing = reschedule_viewing(
        db,
        viewing_id=viewing_id,
        broker_user=broker_user,
        preferred_date=body.preferred_date,
        preferred_time=body.preferred_time,
        timezone_name=body.timezone_name,
        reason=body.reason,
    )
    return serialize_viewing(db, viewing)


@router.get("/{viewing_id}/calendar")
def get_viewing_calendar_status(
    viewing_id: int,
    db: Session = Depends(get_db),
    broker_user: User = Depends(require_broker_user),
):
    viewing = db.get(PropertyViewing, viewing_id)
    if viewing is None:
        raise HTTPException(404, "Viewing not found.")
    if viewing.broker_id != broker_user.id:
        raise HTTPException(403, "Access denied for another broker's viewing.")
    assert_broker_active_assignment(db, broker_user.id, viewing.property_id)
    cal = (
        db.query(ViewingCalendarEvent)
        .filter(ViewingCalendarEvent.viewing_id == viewing.id)
        .first()
    )
    return serialize_calendar_event(cal, viewing_id=viewing.id)


@router.get("/{viewing_id}/calendar.ics")
def export_broker_viewing_ics(
    viewing_id: int,
    db: Session = Depends(get_db),
    broker_user: User = Depends(require_broker_user),
):
    viewing = db.get(PropertyViewing, viewing_id)
    if viewing is None:
        raise HTTPException(404, "Viewing not found.")
    if viewing.broker_id != broker_user.id:
        raise HTTPException(403, "Access denied for another broker's viewing.")
    assert_broker_active_assignment(db, broker_user.id, viewing.property_id)
    if viewing.scheduled_start_at is None or viewing.scheduled_end_at is None:
        raise HTTPException(409, "Viewing does not have confirmed start/end timestamps.")
    prop = db.get(Property, viewing.property_id)
    ics = build_viewing_ics_invite(viewing, property_title=prop.title if prop else None)
    return Response(
        content=ics,
        media_type="text/calendar",
        headers={"Content-Disposition": f'attachment; filename="viewing_{viewing.id}.ics"'},
    )
