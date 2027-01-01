"""Broker Automation Monitoring, Dispatch, and Safe Retry API Router."""

from __future__ import annotations

from typing import Optional

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy.orm import Session

from app.database import get_db
from app.models import User
from app.owner_manager_models import (
    BrokerAssignment,
    BrokerAutomationEvent,
    BrokerAutomationRun,
    PropertyEnquiry,
    PropertyListing,
    utc_now,
)
from app.services.broker_auth import (
    BrokerAuthorizationError,
    assert_broker_active_assignment,
    require_broker_user,
)
from app.services.broker_events import (
    SUPPORTED_BROKER_EVENT_TYPES,
    BrokerEventCreateIn,
    BrokerEventDispatcher,
    sanitize_broker_error_message,
)
from app.services.marketplace_actor import assert_marketplace_handler_access
from app.services.marketplace_ai_service import (
    evaluate_enquiry_lead_intelligence,
    evaluate_property_trust_readiness,
    optimize_listing_intelligence,
    serialize_ai_insight,
)

router = APIRouter(prefix="/api/v1/broker/automation", tags=["Broker Automation"])


def _serialize_event(ev: BrokerAutomationEvent) -> dict:
    return {
        "id": ev.id,
        "event_type": ev.event_type,
        "idempotency_key": ev.idempotency_key,
        "property_id": ev.property_id,
        "broker_id": ev.broker_id,
        "owner_id": ev.owner_id,
        "handler_role": ev.handler_role,
        "listing_id": ev.listing_id,
        "enquiry_id": ev.enquiry_id,
        "offer_id": ev.offer_id,
        "deal_id": ev.deal_id,
        "source": ev.source,
        "status": ev.status,
        "attempts": ev.attempts,
        "max_attempts": ev.max_attempts,
        "next_attempt_at": ev.next_attempt_at.isoformat() if ev.next_attempt_at else None,
        "locked_by": ev.locked_by,
        "lease_expires_at": ev.lease_expires_at.isoformat() if ev.lease_expires_at else None,
        "last_error": sanitize_broker_error_message(ev.last_error) if ev.last_error else None,
        "processed_at": ev.processed_at.isoformat() if ev.processed_at else None,
        "created_at": ev.created_at.isoformat() if ev.created_at else None,
        "updated_at": ev.updated_at.isoformat() if ev.updated_at else None,
    }


def _serialize_run(run: BrokerAutomationRun) -> dict:
    return {
        "id": run.id,
        "event_id": run.event_id,
        "broker_id": run.broker_id,
        "owner_id": run.owner_id,
        "handler_role": run.handler_role,
        "property_id": run.property_id,
        "handler_name": run.handler_name,
        "attempt_number": run.attempt_number,
        "status": run.status,
        "idempotency_key": run.idempotency_key,
        "worker_id": run.worker_id,
        "started_at": run.started_at.isoformat() if run.started_at else None,
        "completed_at": run.completed_at.isoformat() if run.completed_at else None,
        "error_code": run.error_code,
        "error_message": (
            sanitize_broker_error_message(run.error_message) if run.error_message else None
        ),
        "execution_metadata": run.execution_metadata_json or {},
        "created_at": run.created_at.isoformat() if run.created_at else None,
        "updated_at": run.updated_at.isoformat() if run.updated_at else None,
    }


def _active_assigned_property_ids(db: Session, broker_id: int) -> list[int]:
    rows = (
        db.query(BrokerAssignment.property_id)
        .filter(
            BrokerAssignment.broker_id == broker_id,
            BrokerAssignment.status == "active",
        )
        .all()
    )
    return [int(r[0]) for r in rows]


@router.post("/events")
def dispatch_broker_automation_event(
    body: BrokerEventCreateIn,
    db: Session = Depends(get_db),
    broker_user: User = Depends(require_broker_user),
):
    """Dispatch a validated broker domain event into the durable outbox."""
    try:
        result = BrokerEventDispatcher.dispatch(db, body, actor_user=broker_user, commit=True)
    except BrokerAuthorizationError as exc:
        raise HTTPException(403, str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc
    return {
        "duplicate": result.duplicate,
        "event": _serialize_event(result.event),
    }


@router.get("/events")
def list_broker_automation_events(
    status: Optional[str] = Query(default=None, max_length=32),
    event_type: Optional[str] = Query(default=None, max_length=80),
    property_id: Optional[int] = Query(default=None, ge=1),
    page: int = Query(default=1, ge=1),
    limit: int = Query(default=20, ge=1, le=100),
    db: Session = Depends(get_db),
    broker_user: User = Depends(require_broker_user),
):
    """List broker automation events strictly scoped to the broker's actively assigned properties."""
    if event_type and event_type not in SUPPORTED_BROKER_EVENT_TYPES:
        raise HTTPException(400, f"Unsupported event_type '{event_type}'.")

    active_prop_ids = _active_assigned_property_ids(db, broker_user.id)
    if property_id is not None:
        assert_broker_active_assignment(db, broker_user.id, property_id)
        allowed_prop_ids = [property_id]
    else:
        allowed_prop_ids = active_prop_ids

    if not allowed_prop_ids:
        return {"items": [], "total": 0, "page": page, "limit": limit}

    q = db.query(BrokerAutomationEvent).filter(
        BrokerAutomationEvent.broker_id == broker_user.id,
        BrokerAutomationEvent.property_id.in_(allowed_prop_ids),
    )
    if status:
        q = q.filter(BrokerAutomationEvent.status == status.strip())
    if event_type:
        q = q.filter(BrokerAutomationEvent.event_type == event_type.strip())

    total = q.count()
    rows = (
        q.order_by(BrokerAutomationEvent.id.desc())
        .offset((page - 1) * limit)
        .limit(limit)
        .all()
    )
    return {
        "items": [_serialize_event(r) for r in rows],
        "total": total,
        "page": page,
        "limit": limit,
    }


@router.get("/runs")
def list_broker_automation_runs(
    status: Optional[str] = Query(default=None, max_length=32),
    handler_name: Optional[str] = Query(default=None, max_length=120),
    property_id: Optional[int] = Query(default=None, ge=1),
    event_id: Optional[int] = Query(default=None, ge=1),
    page: int = Query(default=1, ge=1),
    limit: int = Query(default=20, ge=1, le=100),
    db: Session = Depends(get_db),
    broker_user: User = Depends(require_broker_user),
):
    """List broker automation handler runs strictly scoped to active assignments."""
    active_prop_ids = _active_assigned_property_ids(db, broker_user.id)
    if property_id is not None:
        assert_broker_active_assignment(db, broker_user.id, property_id)
        allowed_prop_ids = [property_id]
    else:
        allowed_prop_ids = active_prop_ids

    if not allowed_prop_ids:
        return {"items": [], "total": 0, "page": page, "limit": limit}

    q = db.query(BrokerAutomationRun).filter(
        BrokerAutomationRun.broker_id == broker_user.id,
        BrokerAutomationRun.property_id.in_(allowed_prop_ids),
    )
    if status:
        q = q.filter(BrokerAutomationRun.status == status.strip())
    if handler_name:
        q = q.filter(BrokerAutomationRun.handler_name == handler_name.strip())
    if event_id is not None:
        q = q.filter(BrokerAutomationRun.event_id == event_id)

    total = q.count()
    rows = (
        q.order_by(BrokerAutomationRun.id.desc())
        .offset((page - 1) * limit)
        .limit(limit)
        .all()
    )
    return {
        "items": [_serialize_run(r) for r in rows],
        "total": total,
        "page": page,
        "limit": limit,
    }


@router.get("/runs/{run_id}")
def get_broker_automation_run(
    run_id: int,
    db: Session = Depends(get_db),
    broker_user: User = Depends(require_broker_user),
):
    """Retrieve a single automation run strictly belonging to the active assigned broker."""
    run = db.get(BrokerAutomationRun, run_id)
    if run is None:
        raise HTTPException(404, "Automation run not found")
    if run.broker_id != broker_user.id:
        raise HTTPException(403, "Access denied for another broker's automation run.")
    if run.property_id is None:
        raise HTTPException(403, "Active broker assignment is required for this run.")
    assert_broker_active_assignment(db, broker_user.id, run.property_id)

    event = db.get(BrokerAutomationEvent, run.event_id)
    return {
        "run": _serialize_run(run),
        "event": _serialize_event(event) if event is not None else None,
    }


@router.post("/runs/{run_id}/retry")
def retry_broker_automation_run(
    run_id: int,
    db: Session = Depends(get_db),
    broker_user: User = Depends(require_broker_user),
):
    """Safely reschedule a failed/retry_scheduled/dead_letter automation event for execution."""
    run = db.get(BrokerAutomationRun, run_id)
    if run is None:
        raise HTTPException(404, "Automation run not found")
    if run.broker_id != broker_user.id:
        raise HTTPException(403, "Access denied for another broker's automation run.")
    if run.property_id is None:
        raise HTTPException(403, "Active broker assignment is required to retry this run.")
    assert_broker_active_assignment(db, broker_user.id, run.property_id)

    if run.status == "completed":
        raise HTTPException(409, "Completed automation runs cannot be retried.")

    event = db.get(BrokerAutomationEvent, run.event_id)
    if event is None:
        raise HTTPException(404, "Parent automation event not found")
    if event.status not in ("failed", "retry_scheduled", "dead_letter"):
        raise HTTPException(
            409,
            f"Cannot retry automation run while event status is '{event.status}'.",
        )

    now = utc_now()
    if event.attempts >= event.max_attempts:
        event.max_attempts = int(event.attempts) + 1
    event.status = "retry_scheduled"
    event.next_attempt_at = now
    event.locked_by = None
    event.locked_at = None
    event.lease_expires_at = None
    event.updated_at = now
    db.commit()
    db.refresh(event)

    return {
        "retried": True,
        "run_id": run.id,
        "event_id": event.id,
        "event_status": event.status,
        "attempts": event.attempts,
        "max_attempts": event.max_attempts,
        "next_attempt_at": event.next_attempt_at.isoformat() if event.next_attempt_at else None,
    }


@router.post("/enquiries/{enquiry_id}/analyze")
def broker_analyze_enquiry(
    enquiry_id: int,
    use_mock: bool = Query(default=False),
    db: Session = Depends(get_db),
    broker_user: User = Depends(require_broker_user),
):
    enq = db.get(PropertyEnquiry, enquiry_id)
    if enq is None:
        raise HTTPException(404, "Enquiry not found.")
    assert_marketplace_handler_access(db, broker_user, enq.property_id, allow_owner_oversight=False)
    insight = evaluate_enquiry_lead_intelligence(db, enquiry_id=enquiry_id, use_mock=use_mock)
    return serialize_ai_insight(insight)


@router.post("/listings/{listing_id}/ai-optimize")
def broker_optimize_listing(
    listing_id: int,
    use_mock: bool = Query(default=False),
    db: Session = Depends(get_db),
    broker_user: User = Depends(require_broker_user),
):
    listing = db.get(PropertyListing, listing_id)
    if listing is None:
        raise HTTPException(404, "Property listing not found.")
    assert_marketplace_handler_access(db, broker_user, listing.property_id, allow_owner_oversight=False)
    insight = optimize_listing_intelligence(db, listing_id=listing_id, use_mock=use_mock)
    return serialize_ai_insight(insight)


@router.get("/properties/{property_id}/trust-summary")
def broker_property_trust_summary(
    property_id: int,
    use_mock: bool = Query(default=False),
    db: Session = Depends(get_db),
    broker_user: User = Depends(require_broker_user),
):
    assert_marketplace_handler_access(db, broker_user, property_id, allow_owner_oversight=False)
    insight = evaluate_property_trust_readiness(db, property_id=property_id, use_mock=use_mock)
    return serialize_ai_insight(insight)
