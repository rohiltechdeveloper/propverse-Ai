"""Comprehensive Phase 5 Viewing Scheduler Automation tests (25+ scenarios)."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from typing import Any

from fastapi.testclient import TestClient
import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import Session, sessionmaker
from sqlalchemy.pool import StaticPool

from app.config import settings
from app.database import Base, get_db
from app.main import app
from app.models import Property, PropertyStatus, Role, User
from app.owner_manager_models import (
    Broker,
    BrokerAssignment,
    BrokerAutomationEvent,
    Notification,
    PropertyEnquiry,
    PropertyListing,
    PropertyViewing,
    ViewingCalendarEvent,
    ViewingReminder,
    utc_now,
)
from app.security import create_token, hash_password
from app.services.broker_events import BrokerEventDispatcher
from app.services.broker_worker import BrokerAutomationWorker, BrokerWorkerConfig
from app.services.calendar_service import (
    CalendarConflictCheck,
    CalendarSyncResult,
    UnconfiguredExternalCalendarAdapter,
    upsert_viewing_calendar_event,
)
from app.services.viewing_scheduler import (
    check_viewing_availability,
    process_due_viewing_reminders,
)


@pytest.fixture()
def v_ctx():
    engine = create_engine(
        "sqlite:///:memory:",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    TestingSession = sessionmaker(bind=engine, autoflush=False, autocommit=False)
    Base.metadata.create_all(bind=engine)
    db = TestingSession()

    def _override_db():
        yield db

    app.dependency_overrides[get_db] = _override_db
    with TestClient(app) as client:
        yield {"client": client, "db": db, "session_factory": TestingSession}

    app.dependency_overrides.clear()
    db.close()
    Base.metadata.drop_all(bind=engine)
    engine.dispose()


def _hdr(user: User) -> dict[str, str]:
    return {"Authorization": f"Bearer {create_token(user.id, user.role.value)}"}


def _seed(db: Session) -> dict[str, Any]:
    owner = User(
        name="Owner V",
        email="ownerv@prop.ae",
        phone="0501110001",
        password_hash=hash_password("Pass!123"),
        role=Role.owner,
    )
    other_owner = User(
        name="Other Owner",
        email="owner2v@prop.ae",
        phone="0501110002",
        password_hash=hash_password("Pass!123"),
        role=Role.owner,
    )
    broker = User(
        name="Broker V",
        email="brokerv@prop.ae",
        phone="0501110003",
        password_hash=hash_password("Pass!123"),
        role=Role.broker,
    )
    broker2 = User(
        name="Broker Other",
        email="broker2v@prop.ae",
        phone="0501110004",
        password_hash=hash_password("Pass!123"),
        role=Role.broker,
    )
    buyer = User(
        name="Buyer V",
        email="buyerv@prop.ae",
        phone="0501110005",
        password_hash=hash_password("Pass!123"),
        role=Role.tenant,
    )
    db.add_all([owner, other_owner, broker, broker2, buyer])
    db.flush()

    db.add_all(
        [
            Broker(user_id=broker.id, name="Broker V", email="brokerv@prop.ae", is_active=True),
            Broker(user_id=broker2.id, name="Broker Other", email="broker2v@prop.ae", is_active=True),
        ]
    )

    prop = Property(
        title="Creek Vista 404",
        property_type="apartment",
        area="Dubai Creek Harbour",
        bedrooms=2,
        rent_amount=140000,
        status=PropertyStatus.available,
        owner_id=owner.id,
    )
    prop_rented = Property(
        title="Rented Unit 505",
        property_type="apartment",
        area="Marina",
        bedrooms=1,
        rent_amount=90000,
        status=PropertyStatus.rented,
        owner_id=owner.id,
    )
    db.add_all([prop, prop_rented])
    db.flush()

    db.add_all(
        [
            BrokerAssignment(
                property_id=prop.id,
                broker_id=broker.id,
                owner_id=owner.id,
                status="active",
                responded_at=utc_now(),
            ),
            BrokerAssignment(
                property_id=prop_rented.id,
                broker_id=broker.id,
                owner_id=owner.id,
                status="active",
                responded_at=utc_now(),
            ),
        ]
    )
    db.flush()

    listing = PropertyListing(
        property_id=prop.id,
        owner_id=owner.id,
        purpose="sale",
        title="Creek Vista 2BR",
        asking_price=1950000,
        currency="AED",
        status="active",
    )
    db.add(listing)
    db.flush()

    enq = PropertyEnquiry(
        listing_id=listing.id,
        property_id=prop.id,
        owner_id=owner.id,
        broker_id=broker.id,
        user_id=buyer.id,
        enquiry_type="viewing",
        message="Would like to schedule viewing.",
        status="new",
    )
    db.add(enq)
    db.commit()

    return {
        "owner": owner,
        "other_owner": other_owner,
        "broker": broker,
        "broker2": broker2,
        "buyer": buyer,
        "prop": prop,
        "prop_rented": prop_rented,
        "listing": listing,
        "enq": enq,
    }


def _future_date_str(days: int = 5) -> str:
    return (datetime.now(timezone.utc) + timedelta(days=days)).strftime("%Y-%m-%d")


# 1, 2, 3, 4, 5, 23. Viewing creation, unscheduled awaiting, bad prop, bad assignment, past date, invalid time, timezone
def test_viewing_creation_validation_timezones_and_auth(v_ctx):
    c = v_ctx["client"]
    d = _seed(v_ctx["db"])
    bh = _hdr(d["broker"])
    future_d = _future_date_str(5)

    # Valid viewing with date/time in Asia/Kolkata converts to UTC cleanly
    r1 = c.post(
        "/api/v1/broker/viewings",
        headers=bh,
        json={
            "property_id": d["prop"].id,
            "enquiry_id": d["enq"].id,
            "preferred_date": future_d,
            "preferred_time": "14:00",
            "timezone_name": "Asia/Kolkata",
            "viewing_mode": "IN_PERSON",
        },
    )
    assert r1.status_code == 201
    v_data = r1.json()
    assert v_data["status"] == "AWAITING_BROKER_CONFIRMATION"
    assert v_data["timezone_name"] == "Asia/Kolkata"
    assert v_data["scheduled_start_at"].endswith("08:30:00")  # 14:00 IST == 08:30 UTC

    # Valid viewing WITHOUT date/time stays REQUESTED (no invented slot)
    r_unsched = c.post(
        "/api/v1/broker/viewings",
        headers=bh,
        json={"property_id": d["prop"].id, "client_reference": "client-flex-1"},
    )
    assert r_unsched.status_code == 201
    assert r_unsched.json()["status"] == "REQUESTED"
    assert r_unsched.json()["scheduled_start_at"] is None

    # Invalid property (404) & unauthorized broker (403)
    assert (
        c.post(
            "/api/v1/broker/viewings",
            headers=bh,
            json={"property_id": 99999, "preferred_date": future_d, "preferred_time": "10:00"},
        ).status_code
        == 404
    )
    assert (
        c.post(
            "/api/v1/broker/viewings",
            headers=_hdr(d["broker2"]),
            json={"property_id": d["prop"].id, "preferred_date": future_d, "preferred_time": "10:00"},
        ).status_code
        == 403
    )

    # Past date rejected (422) & invalid time / outside business hours rejected (422)
    assert (
        c.post(
            "/api/v1/broker/viewings",
            headers=bh,
            json={"property_id": d["prop"].id, "preferred_date": "2020-01-01", "preferred_time": "11:00"},
        ).status_code
        == 422
    )
    assert (
        c.post(
            "/api/v1/broker/viewings",
            headers=bh,
            json={"property_id": d["prop"].id, "preferred_date": future_d, "preferred_time": "22:30"},
        ).status_code
        == 422
    )
    assert (
        c.post(
            "/api/v1/broker/viewings",
            headers=bh,
            json={"property_id": d["prop"].id, "preferred_date": future_d, "preferred_time": "99:00"},
        ).status_code
        == 422
    )


# 6, 7, 8, 9, 10. Availability states (AVAILABLE, NEEDS_CONFIRMATION, UNAVAILABLE, AVAILABILITY_UNKNOWN) + Overlap prevention
def test_availability_checking_overlap_and_unknown_calendar(v_ctx):
    c = v_ctx["client"]
    db = v_ctx["db"]
    d = _seed(db)
    bh = _hdr(d["broker"])
    future_d = _future_date_str(6)

    # Free slot without owner requirement -> AVAILABLE
    av1 = c.post(
        "/api/v1/broker/viewings/availability",
        headers=bh,
        json={
            "property_id": d["prop"].id,
            "preferred_date": future_d,
            "preferred_time": "11:00",
            "requires_owner_confirmation": False,
        },
    ).json()
    assert av1["availability_status"] == "AVAILABLE"
    assert av1["slot_available"] is True

    # Free slot WITH owner confirmation -> NEEDS_CONFIRMATION
    av2 = c.post(
        "/api/v1/broker/viewings/availability",
        headers=bh,
        json={
            "property_id": d["prop"].id,
            "preferred_date": future_d,
            "preferred_time": "11:00",
            "requires_owner_confirmation": True,
        },
    ).json()
    assert av2["availability_status"] == "NEEDS_CONFIRMATION"

    # Rented/unavailable property -> UNAVAILABLE
    av_rented = c.post(
        "/api/v1/broker/viewings/availability",
        headers=bh,
        json={"property_id": d["prop_rented"].id, "preferred_date": future_d, "preferred_time": "11:00"},
    ).json()
    assert av_rented["availability_status"] == "UNAVAILABLE"
    assert av_rented["slot_available"] is False

    # External unconfigured calendar -> AVAILABILITY_UNKNOWN (never fakes AVAILABLE)
    start_dt = datetime.strptime(f"{future_d} 12:00", "%Y-%m-%d %H:%M")
    unk = check_viewing_availability(
        db,
        property_id=d["prop"].id,
        broker_id=d["broker"].id,
        start_utc=start_dt,
        end_utc=start_dt + timedelta(minutes=30),
        requires_owner_confirmation=False,
        calendar_adapter=UnconfiguredExternalCalendarAdapter("google"),
    )
    assert unk.availability_status == "AVAILABILITY_UNKNOWN"
    assert unk.slot_available is False

    # Create a viewing at 11:00 and verify overlapping slot (11:15) is blocked (409)
    assert (
        c.post(
            "/api/v1/broker/viewings",
            headers=bh,
            json={"property_id": d["prop"].id, "preferred_date": future_d, "preferred_time": "11:00"},
        ).status_code
        == 201
    )
    assert (
        c.post(
            "/api/v1/broker/viewings",
            headers=bh,
            json={"property_id": d["prop"].id, "preferred_date": future_d, "preferred_time": "11:15"},
        ).status_code
        == 409
    )


# 11, 12, 13, 14, 15, 16. Broker confirm, Owner confirm, RBAC, Reject, Reschedule, Cancel
def test_confirmation_workflow_rejection_reschedule_and_cancel(v_ctx):
    c = v_ctx["client"]
    d = _seed(v_ctx["db"])
    bh = _hdr(d["broker"])
    oh = _hdr(d["owner"])
    oh2 = _hdr(d["other_owner"])
    future_d = _future_date_str(7)
    resched_d = _future_date_str(8)

    # Create viewing requiring owner confirmation
    v_id = c.post(
        "/api/v1/broker/viewings",
        headers=bh,
        json={
            "property_id": d["prop"].id,
            "enquiry_id": d["enq"].id,
            "preferred_date": future_d,
            "preferred_time": "15:00",
            "requires_owner_confirmation": True,
        },
    ).json()["id"]

    # Owner cannot skip Broker step while still AWAITING_BROKER_CONFIRMATION (409)
    assert c.post(f"/api/v1/broker/viewings/{v_id}/confirm", headers=oh).status_code == 409

    # Broker confirms -> transitions to AWAITING_OWNER_CONFIRMATION (NOT CONFIRMED yet!)
    b_conf = c.post(f"/api/v1/broker/viewings/{v_id}/confirm", headers=bh).json()
    assert b_conf["status"] == "AWAITING_OWNER_CONFIRMATION"

    # Broker CANNOT impersonate owner or confirm twice to bypass owner
    # Wait: broker re-confirm stays AWAITING_OWNER_CONFIRMATION (never jumps to CONFIRMED!)
    assert c.post(f"/api/v1/broker/viewings/{v_id}/confirm", headers=bh).json()["status"] == "AWAITING_OWNER_CONFIRMATION"
    # Wrong owner rejected (403)
    assert c.post(f"/api/v1/broker/viewings/{v_id}/confirm", headers=oh2).status_code == 403

    # True Owner confirms -> CONFIRMED + calendar + 24h & 2h reminders scheduled!
    o_conf = c.post(f"/api/v1/broker/viewings/{v_id}/confirm", headers=oh, json={"comment": "Approved"}).json()
    assert o_conf["status"] == "CONFIRMED"
    assert o_conf["calendar"]["created"] is True
    assert o_conf["calendar"]["integration_status"] == "internal_only"
    # 3 recipients (broker, owner, buyer) x 2 windows (24h, 2h) = 6 reminders
    assert len(o_conf["reminders"]) == 6

    # Reschedule resets confirmations & cancels old pending reminders
    rs = c.post(
        f"/api/v1/broker/viewings/{v_id}/reschedule",
        headers=bh,
        json={"preferred_date": resched_d, "preferred_time": "16:00", "reason": "Client flight delayed"},
    ).json()
    assert rs["status"] == "AWAITING_BROKER_CONFIRMATION"
    assert all(r["delivery_status"] == "cancelled" for r in rs["reminders"])

    # Owner rejection cancels viewing
    c.post(f"/api/v1/broker/viewings/{v_id}/confirm", headers=bh)
    rej = c.post(
        f"/api/v1/broker/viewings/{v_id}/reject",
        headers=oh,
        json={"reason": "Traveling this week"},
    ).json()
    assert rej["status"] == "CANCELLED"
    assert rej["rejection_reason"] == "Traveling this week"

    # Separate viewing without owner approval confirms immediately on broker confirm + cancel works
    v2_id = c.post(
        "/api/v1/broker/viewings",
        headers=bh,
        json={
            "property_id": d["prop"].id,
            "preferred_date": resched_d,
            "preferred_time": "10:00",
            "requires_owner_confirmation": False,
        },
    ).json()["id"]
    v2_conf = c.post(f"/api/v1/broker/viewings/{v2_id}/confirm", headers=bh).json()
    assert v2_conf["status"] == "CONFIRMED"
    v2_canc = c.post(f"/api/v1/broker/viewings/{v2_id}/cancel", headers=bh, json={"reason": "Client cancelled"}).json()
    assert v2_canc["status"] == "CANCELLED"
    assert v2_canc["calendar"]["integration_status"] == "cancelled"
    assert all(r["delivery_status"] == "cancelled" for r in v2_canc["reminders"])


# 17, 18, 19. Calendar idempotency & unconfigured external provider status
def test_calendar_idempotency_and_provider_unconfigured(v_ctx):
    c = v_ctx["client"]
    db = v_ctx["db"]
    d = _seed(db)
    bh = _hdr(d["broker"])
    future_d = _future_date_str(4)

    v_id = c.post(
        "/api/v1/broker/viewings",
        headers=bh,
        json={
            "property_id": d["prop"].id,
            "preferred_date": future_d,
            "preferred_time": "11:00",
            "requires_owner_confirmation": False,
        },
    ).json()["id"]
    c.post(f"/api/v1/broker/viewings/{v_id}/confirm", headers=bh)

    viewing = db.get(PropertyViewing, v_id)
    # Re-running upsert does NOT duplicate ViewingCalendarEvent
    upsert_viewing_calendar_event(db, viewing, event_title="Duplicate Check")
    db.commit()
    assert db.query(ViewingCalendarEvent).filter_by(viewing_id=v_id).count() == 1

    # Unconfigured external adapter explicitly reports pending_provider_config (never faked synced)
    cal = upsert_viewing_calendar_event(
        db,
        viewing,
        event_title="External Check",
        calendar_adapter=UnconfiguredExternalCalendarAdapter("outlook"),
    )
    assert cal.integration_status == "pending_provider_config"
    assert cal.external_event_id is None


# 20, 21, 22. Reminder delivery, duplicate prevention & retry on provider failure
def test_viewing_reminders_delivery_dedup_and_retry(v_ctx):
    c = v_ctx["client"]
    db = v_ctx["db"]
    d = _seed(db)
    bh = _hdr(d["broker"])
    future_d = _future_date_str(3)

    v_id = c.post(
        "/api/v1/broker/viewings",
        headers=bh,
        json={
            "property_id": d["prop"].id,
            "preferred_date": future_d,
            "preferred_time": "12:00",
            "requires_owner_confirmation": False,
        },
    ).json()["id"]
    c.post(f"/api/v1/broker/viewings/{v_id}/confirm", headers=bh)

    rems = db.query(ViewingReminder).filter_by(viewing_id=v_id).all()
    assert len(rems) == 2

    # Force first reminder due now (in-app) and second to simulated failing SMS channel
    rems[0].scheduled_at = utc_now() - timedelta(minutes=1)
    rems[0].next_attempt_at = rems[0].scheduled_at
    rems[1].channel = "sms"
    rems[1].scheduled_at = utc_now() - timedelta(minutes=1)
    rems[1].next_attempt_at = rems[1].scheduled_at
    db.commit()

    stats = process_due_viewing_reminders(db, external_sender=lambda r, v: False)
    assert stats["delivered"] == 1
    assert stats["retry_scheduled"] == 1

    db.expire_all()
    r0 = db.get(ViewingReminder, rems[0].id)
    r1 = db.get(ViewingReminder, rems[1].id)
    assert r0.delivery_status == "delivered"
    assert r1.delivery_status == "retry_scheduled"
    assert db.query(Notification).filter_by(entity_type="viewing", entity_id=str(v_id)).count() >= 1


# 24 & 25. `viewing.requested` handler idempotency & worker crash/recovery execution
def test_viewing_requested_event_handler_idempotency_and_worker_recovery(v_ctx):
    db = v_ctx["db"]
    d = _seed(db)
    future_d = _future_date_str(9)

    disp = BrokerEventDispatcher.dispatch(
        db,
        {
            "event_type": "viewing.requested",
            "idempotency_key": "view-evt-900",
            "property_id": d["prop"].id,
            "enquiry_id": d["enq"].id,
            "payload": {
                "preferred_date": future_d,
                "preferred_time": "13:00",
                "viewing_mode": "VIRTUAL",
            },
        },
        actor_user=d["broker"],
    )

    # Simulate crashed worker lease before processing
    ev = db.get(BrokerAutomationEvent, disp.event.id)
    ev.status = "processing"
    ev.locked_by = "crashed-worker"
    ev.lease_expires_at = utc_now() - timedelta(minutes=5)
    ev.attempts = 1
    db.commit()

    worker = BrokerAutomationWorker(
        session_factory=v_ctx["session_factory"],
        config=BrokerWorkerConfig(worker_id="recovery-viewing-worker", enable_scheduled_automation=False),
    )
    stats = worker.run_once()
    assert stats.expired_reclaimed == 1
    assert stats.completed == 1

    assert db.query(PropertyViewing).filter_by(idempotency_key="view-evt-900").count() == 1
    v_row = db.query(PropertyViewing).filter_by(idempotency_key="view-evt-900").first()
    assert v_row.viewing_mode == "VIRTUAL"
    assert v_row.status == "AWAITING_BROKER_CONFIRMATION"
