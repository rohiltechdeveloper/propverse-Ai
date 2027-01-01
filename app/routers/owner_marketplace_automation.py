"""Unified Owner Marketplace Automation Router (Lead AI, Listing AI, Trust, Viewings, Follow-ups).

Delegates strictly to the single shared engines (`marketplace_actor`, `viewing_scheduler`,
`followup_manager`, `marketplace_ai_service`) without duplicating any workflow or agent code.
"""

from __future__ import annotations

from datetime import datetime
from typing import Optional

from fastapi import APIRouter, Depends, HTTPException, Query
from fastapi.responses import JSONResponse, Response
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy.orm import Session

from app.config import settings
from app.database import get_db
from app.models import Property, User
from app.owner_manager_models import (
    BrokerAssignment,
    BrokerFollowupTask,
    MarketplaceAIInsight,
    PropertyEnquiry,
    PropertyListing,
    PropertyViewing,
    utc_now,
)
from app.services.calendar_service import build_viewing_ics_invite, serialize_calendar_event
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
from app.services.marketplace_actor import (
    assert_marketplace_handler_access,
    require_owner_marketplace_actor,
)
from app.services.marketplace_ai_service import (
    evaluate_enquiry_lead_intelligence,
    evaluate_property_trust_readiness,
    optimize_listing_intelligence,
    serialize_ai_insight,
)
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

router = APIRouter(prefix="/api/v1/owner", tags=["Owner Marketplace Automation"])


class AIAnalyzeRequestIn(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True, extra="forbid")

    use_mock: bool = False


class OwnerViewingCreateIn(BaseModel):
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
    idempotency_key: Optional[str] = Field(default=None, max_length=160)


class OwnerViewingAvailabilityIn(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True, extra="forbid")

    property_id: int = Field(..., ge=1)
    preferred_date: str = Field(..., max_length=16)
    preferred_time: str = Field(..., max_length=16)
    timezone_name: Optional[str] = Field(default=None, max_length=64)
    duration_minutes: Optional[int] = Field(default=None, ge=10, le=240)


class OwnerViewingDecisionIn(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True, extra="forbid")

    comment: Optional[str] = Field(default=None, max_length=500)


class OwnerViewingRejectIn(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True, extra="forbid")

    reason: str = Field(..., min_length=2, max_length=500)


class OwnerViewingRescheduleIn(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True, extra="forbid")

    preferred_date: str = Field(..., max_length=16)
    preferred_time: str = Field(..., max_length=16)
    timezone_name: Optional[str] = Field(default=None, max_length=64)
    reason: Optional[str] = Field(default=None, max_length=500)


class OwnerFollowupCreateIn(BaseModel):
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


class OwnerFollowupUpdateIn(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True, extra="forbid")

    title: Optional[str] = Field(default=None, min_length=2, max_length=240)
    description: Optional[str] = Field(default=None, max_length=2000)
    priority: Optional[str] = Field(default=None, max_length=24)
    status: Optional[str] = Field(default=None, max_length=24)
    due_at: Optional[datetime] = None


class OwnerFollowupCompleteIn(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True, extra="forbid")

    completion_notes: Optional[str] = Field(default=None, max_length=1000)
    contact_recorded: bool = True


class OwnerFollowupDismissIn(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True, extra="forbid")

    reason: str = Field(..., min_length=2, max_length=500)


class OwnerSuggestMessageIn(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True, extra="forbid")

    category: str = Field(default="followup_after_no_response", max_length=64)


class OwnerSendMessageIn(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True, extra="forbid")

    channel: str = Field(default="email", max_length=24)
    category: Optional[str] = Field(default=None, max_length=64)
    subject: Optional[str] = Field(default=None, max_length=200)
    message: Optional[str] = Field(default=None, max_length=2000)


# ---------------------------------------------------------------------------
# AI Endpoints (Lead Intelligence, Listing AI + Matching, Property Trust)
# ---------------------------------------------------------------------------

@router.post("/enquiries/{enquiry_id}/analyze")
def owner_analyze_enquiry(
    enquiry_id: int,
    body: Optional[AIAnalyzeRequestIn] = None,
    db: Session = Depends(get_db),
    owner_user: User = Depends(require_owner_marketplace_actor),
):
    enq = db.get(PropertyEnquiry, enquiry_id)
    if enq is None:
        raise HTTPException(404, "Enquiry not found.")
    assert_marketplace_handler_access(db, owner_user, enq.property_id, allow_owner_oversight=False)
    insight = evaluate_enquiry_lead_intelligence(
        db,
        enquiry_id=enquiry_id,
        use_mock=bool(body.use_mock) if body else False,
    )
    return serialize_ai_insight(insight)


@router.post("/listings/{listing_id}/ai-optimize")
def owner_optimize_listing(
    listing_id: int,
    body: Optional[AIAnalyzeRequestIn] = None,
    db: Session = Depends(get_db),
    owner_user: User = Depends(require_owner_marketplace_actor),
):
    listing = db.get(PropertyListing, listing_id)
    if listing is None:
        raise HTTPException(404, "Property listing not found.")
    assert_marketplace_handler_access(db, owner_user, listing.property_id, allow_owner_oversight=False)
    insight = optimize_listing_intelligence(
        db,
        listing_id=listing_id,
        use_mock=bool(body.use_mock) if body else False,
    )
    return serialize_ai_insight(insight)


@router.get("/properties/{property_id}/trust-summary")
def owner_property_trust_summary(
    property_id: int,
    refresh: bool = Query(default=True),
    use_mock: bool = Query(default=False),
    db: Session = Depends(get_db),
    owner_user: User = Depends(require_owner_marketplace_actor),
):
    """Owner read-only Property Trust & Marketing Readiness (available in Owner & Broker modes)."""
    assert_marketplace_handler_access(db, owner_user, property_id, allow_owner_oversight=True)
    if not refresh:
        existing = (
            db.query(MarketplaceAIInsight)
            .filter(
                MarketplaceAIInsight.property_id == property_id,
                MarketplaceAIInsight.insight_type == "property_trust",
            )
            .order_by(MarketplaceAIInsight.updated_at.desc(), MarketplaceAIInsight.id.desc())
            .first()
        )
        if existing is not None:
            return serialize_ai_insight(existing)
    insight = evaluate_property_trust_readiness(
        db,
        property_id=property_id,
        use_mock=use_mock,
    )
    return serialize_ai_insight(insight)


# ---------------------------------------------------------------------------
# Owner Direct Viewing Scheduler Endpoints
# ---------------------------------------------------------------------------

@router.post("/viewings", status_code=201)
def create_owner_viewing(
    body: OwnerViewingCreateIn,
    db: Session = Depends(get_db),
    owner_user: User = Depends(require_owner_marketplace_actor),
):
    viewing = create_viewing_request(
        db,
        actor_user=owner_user,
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
        idempotency_key=body.idempotency_key,
    )
    return serialize_viewing(db, viewing)


@router.post("/viewings/availability")
def check_owner_viewing_availability(
    body: OwnerViewingAvailabilityIn,
    db: Session = Depends(get_db),
    owner_user: User = Depends(require_owner_marketplace_actor),
):
    _, ctx = assert_marketplace_handler_access(
        db,
        owner_user,
        body.property_id,
        allow_owner_oversight=False,
    )
    tz = resolve_user_timezone(db, requested_timezone=body.timezone_name, owner_id=ctx.owner_id)
    dur = max(10, min(int(body.duration_minutes or settings.VIEWING_DEFAULT_DURATION_MINUTES), 240))
    start_utc, end_utc = parse_viewing_slot_to_utc(
        preferred_date=body.preferred_date,
        preferred_time=body.preferred_time,
        timezone_name=tz,
        duration_minutes=dur,
    )
    res = check_viewing_availability(
        db,
        property_id=body.property_id,
        owner_id=ctx.owner_id,
        handler_role="owner",
        start_utc=start_utc,
        end_utc=end_utc,
        buffer_minutes=settings.VIEWING_BOOKING_BUFFER_MINUTES,
        requires_owner_confirmation=True,
    )
    return {
        "property_id": body.property_id,
        "handler_role": "owner",
        "timezone_name": tz,
        "start_at_utc": start_utc.isoformat(),
        "end_at_utc": end_utc.isoformat(),
        "availability_status": res.availability_status,
        "slot_available": res.slot_available,
        "reasons": list(res.reasons),
        "conflicting_viewing_ids": list(res.conflicting_viewing_ids),
    }


@router.get("/viewings")
def list_owner_viewings(
    status: Optional[str] = Query(default=None, max_length=36),
    property_id: Optional[int] = Query(default=None, ge=1),
    page: int = Query(default=1, ge=1),
    limit: int = Query(default=20, ge=1, le=100),
    db: Session = Depends(get_db),
    owner_user: User = Depends(require_owner_marketplace_actor),
):
    q = db.query(PropertyViewing).filter(PropertyViewing.owner_id == owner_user.id)
    if property_id is not None:
        assert_marketplace_handler_access(db, owner_user, property_id, allow_owner_oversight=True)
        q = q.filter(PropertyViewing.property_id == property_id)
    if status:
        q = q.filter(PropertyViewing.status == status.strip().upper())
    total = q.count()
    rows = q.order_by(PropertyViewing.id.desc()).offset((page - 1) * limit).limit(limit).all()
    return {
        "items": [serialize_viewing(db, r) for r in rows],
        "total": total,
        "page": page,
        "limit": limit,
    }


@router.get("/viewings/{viewing_id}")
def get_owner_viewing(
    viewing_id: int,
    db: Session = Depends(get_db),
    owner_user: User = Depends(require_owner_marketplace_actor),
):
    viewing = db.get(PropertyViewing, viewing_id)
    if viewing is None:
        raise HTTPException(404, "Viewing not found.")
    assert_marketplace_handler_access(db, owner_user, viewing.property_id, allow_owner_oversight=True)
    return serialize_viewing(db, viewing)


@router.post("/viewings/{viewing_id}/confirm")
def confirm_owner_viewing(
    viewing_id: int,
    body: Optional[OwnerViewingDecisionIn] = None,
    db: Session = Depends(get_db),
    owner_user: User = Depends(require_owner_marketplace_actor),
):
    viewing = confirm_viewing(
        db,
        viewing_id=viewing_id,
        actor_user=owner_user,
        comment=body.comment if body else None,
    )
    return serialize_viewing(db, viewing)


@router.post("/viewings/{viewing_id}/reject")
def reject_owner_viewing(
    viewing_id: int,
    body: OwnerViewingRejectIn,
    db: Session = Depends(get_db),
    owner_user: User = Depends(require_owner_marketplace_actor),
):
    viewing = reject_viewing(
        db,
        viewing_id=viewing_id,
        actor_user=owner_user,
        reason=body.reason,
    )
    return serialize_viewing(db, viewing)


@router.post("/viewings/{viewing_id}/reschedule")
def reschedule_owner_viewing(
    viewing_id: int,
    body: OwnerViewingRescheduleIn,
    db: Session = Depends(get_db),
    owner_user: User = Depends(require_owner_marketplace_actor),
):
    viewing = reschedule_viewing(
        db,
        viewing_id=viewing_id,
        actor_user=owner_user,
        preferred_date=body.preferred_date,
        preferred_time=body.preferred_time,
        timezone_name=body.timezone_name,
        reason=body.reason,
    )
    return serialize_viewing(db, viewing)


@router.post("/viewings/{viewing_id}/cancel")
def cancel_owner_viewing(
    viewing_id: int,
    body: Optional[OwnerViewingDecisionIn] = None,
    db: Session = Depends(get_db),
    owner_user: User = Depends(require_owner_marketplace_actor),
):
    viewing = cancel_viewing(
        db,
        viewing_id=viewing_id,
        actor_user=owner_user,
        reason=body.comment if body else None,
    )
    return serialize_viewing(db, viewing)


@router.get("/viewings/{viewing_id}/calendar.ics")
def export_owner_viewing_ics(
    viewing_id: int,
    db: Session = Depends(get_db),
    owner_user: User = Depends(require_owner_marketplace_actor),
):
    viewing = db.get(PropertyViewing, viewing_id)
    if viewing is None:
        raise HTTPException(404, "Viewing not found.")
    assert_marketplace_handler_access(db, owner_user, viewing.property_id, allow_owner_oversight=True)
    if viewing.scheduled_start_at is None or viewing.scheduled_end_at is None:
        raise HTTPException(409, "Viewing does not have confirmed start/end timestamps.")
    prop = db.get(Property, viewing.property_id)
    ics = build_viewing_ics_invite(viewing, property_title=prop.title if prop else None)
    return Response(
        content=ics,
        media_type="text/calendar",
        headers={"Content-Disposition": f'attachment; filename="viewing_{viewing.id}.ics"'},
    )


# ---------------------------------------------------------------------------
# Owner Direct Follow-up Manager Endpoints
# ---------------------------------------------------------------------------

def _direct_owner_property_ids(db: Session, owner_id: int) -> list[int]:
    prop_ids = [int(r[0]) for r in db.query(Property.id).filter(Property.owner_id == owner_id).all()]
    if not prop_ids:
        return []
    broker_props = {
        int(r[0])
        for r in db.query(BrokerAssignment.property_id)
        .filter(
            BrokerAssignment.property_id.in_(prop_ids),
            BrokerAssignment.status == "active",
        )
        .all()
    }
    return [pid for pid in prop_ids if pid not in broker_props]


@router.get("/followups/summary")
def owner_followup_summary(
    db: Session = Depends(get_db),
    owner_user: User = Depends(require_owner_marketplace_actor),
):
    return get_followup_dashboard_summary(db, owner_id=owner_user.id)


@router.get("/followups")
def list_owner_followups(
    status: Optional[str] = Query(default=None, max_length=24),
    priority: Optional[str] = Query(default=None, max_length=24),
    property_id: Optional[int] = Query(default=None, ge=1),
    page: int = Query(default=1, ge=1),
    limit: int = Query(default=20, ge=1, le=100),
    db: Session = Depends(get_db),
    owner_user: User = Depends(require_owner_marketplace_actor),
):
    direct_props = _direct_owner_property_ids(db, owner_user.id)
    if property_id is not None:
        assert_marketplace_handler_access(db, owner_user, property_id, allow_owner_oversight=False)
        prop_filter = BrokerFollowupTask.property_id == property_id
    else:
        prop_filter = (
            BrokerFollowupTask.property_id.is_(None)
            | (BrokerFollowupTask.property_id.in_(direct_props) if direct_props else False)
        )

    q = db.query(BrokerFollowupTask).filter(
        BrokerFollowupTask.handler_role == "owner",
        BrokerFollowupTask.owner_id == owner_user.id,
        prop_filter,
    )
    if status:
        q = q.filter(BrokerFollowupTask.status == status.strip().upper())
    if priority:
        q = q.filter(BrokerFollowupTask.priority == priority.strip().upper())

    total = q.count()
    rows = q.order_by(BrokerFollowupTask.due_at.asc(), BrokerFollowupTask.id.desc()).offset((page - 1) * limit).limit(limit).all()
    return {
        "items": [serialize_followup_task(db, r) for r in rows],
        "total": total,
        "page": page,
        "limit": limit,
    }


@router.post("/followups", status_code=201)
def create_owner_followup(
    body: OwnerFollowupCreateIn,
    db: Session = Depends(get_db),
    owner_user: User = Depends(require_owner_marketplace_actor),
):
    task, duplicate = create_followup_task(
        db,
        owner_id=owner_user.id,
        handler_role="owner",
        assigned_to=owner_user.id,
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
    out = serialize_followup_task(db, task)
    out["duplicate"] = duplicate
    return out


@router.patch("/followups/{task_id}")
def patch_owner_followup(
    task_id: int,
    body: OwnerFollowupUpdateIn,
    db: Session = Depends(get_db),
    owner_user: User = Depends(require_owner_marketplace_actor),
):
    task = update_followup_task(
        db,
        task_id=task_id,
        actor_user=owner_user,
        title=body.title,
        description=body.description,
        priority=body.priority,
        status=body.status,
        due_at=body.due_at,
    )
    return serialize_followup_task(db, task)


@router.post("/followups/{task_id}/complete")
def complete_owner_followup(
    task_id: int,
    body: Optional[OwnerFollowupCompleteIn] = None,
    db: Session = Depends(get_db),
    owner_user: User = Depends(require_owner_marketplace_actor),
):
    task = complete_followup_task(
        db,
        task_id=task_id,
        actor_user=owner_user,
        completion_notes=body.completion_notes if body else None,
        contact_recorded=body.contact_recorded if body else True,
    )
    return serialize_followup_task(db, task)


@router.post("/followups/{task_id}/dismiss")
def dismiss_owner_followup(
    task_id: int,
    body: OwnerFollowupDismissIn,
    db: Session = Depends(get_db),
    owner_user: User = Depends(require_owner_marketplace_actor),
):
    task = dismiss_followup_task(
        db,
        task_id=task_id,
        actor_user=owner_user,
        reason=body.reason,
    )
    return serialize_followup_task(db, task)


@router.post("/followups/{task_id}/suggest-message")
def suggest_owner_followup_message(
    task_id: int,
    body: Optional[OwnerSuggestMessageIn] = None,
    db: Session = Depends(get_db),
    owner_user: User = Depends(require_owner_marketplace_actor),
):
    cat = body.category if body else "followup_after_no_response"
    if cat not in VALID_MESSAGE_CATEGORIES:
        raise HTTPException(422, f"Unsupported message category '{cat}'.")
    return generate_suggested_followup_message(
        db,
        task_id=task_id,
        actor_user=owner_user,
        category=cat,
    )


@router.post("/followups/{task_id}/send-message")
def send_owner_followup_message(
    task_id: int,
    body: Optional[OwnerSendMessageIn] = None,
    db: Session = Depends(get_db),
    owner_user: User = Depends(require_owner_marketplace_actor),
):
    """Send an Owner follow-up message via configured Email/SMS/WhatsApp providers (501 if unconfigured)."""
    code, content = send_followup_task_message(
        db,
        task_id=task_id,
        actor_user=owner_user,
        channel=body.channel if body else "email",
        category=body.category if body else None,
        subject_override=body.subject if body else None,
        message_override=body.message if body else None,
    )
    return JSONResponse(status_code=code, content=content)
