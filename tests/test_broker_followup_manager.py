"""Comprehensive Phase 6 Follow-up Manager Automation tests (20 scenarios)."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from typing import Any

from fastapi.testclient import TestClient
import httpx
import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import Session, sessionmaker
from sqlalchemy.pool import StaticPool

from app.database import Base, get_db
from app.main import app
from app.models import Property, PropertyStatus, Role, User
from app.owner_manager_models import (
    Broker,
    BrokerAssignment,
    BrokerAutomationEvent,
    BrokerFollowupReminder,
    BrokerFollowupTask,
    PropertyEnquiry,
    PropertyListing,
    PropertyViewing,
    utc_now,
)
from app.security import create_token, hash_password
from app.services.ai_engine_client import AIEngineClient, AIEngineClientConfig
from app.services.broker_events import BrokerEventDispatcher
from app.services.broker_worker import BrokerAutomationWorker, BrokerWorkerConfig
from app.services.followup_manager import (
    adjust_due_to_business_hours,
    generate_suggested_followup_message,
    process_due_followup_reminders,
    scan_pending_and_overdue_activities,
)


@pytest.fixture()
def f_ctx():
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
        name="Owner F",
        email="ownerf@prop.ae",
        phone="0502220001",
        password_hash=hash_password("Pass!123"),
        role=Role.owner,
    )
    broker = User(
        name="Broker F",
        email="brokerf@prop.ae",
        phone="0502220002",
        password_hash=hash_password("Pass!123"),
        role=Role.broker,
    )
    broker2 = User(
        name="Broker F2",
        email="broker2f@prop.ae",
        phone="0502220003",
        password_hash=hash_password("Pass!123"),
        role=Role.broker,
    )
    buyer = User(
        name="Buyer F",
        email="buyerf@prop.ae",
        phone="0502220004",
        password_hash=hash_password("Pass!123"),
        role=Role.tenant,
    )
    db.add_all([owner, broker, broker2, buyer])
    db.flush()

    db.add_all(
        [
            Broker(user_id=broker.id, name="Broker F", email="brokerf@prop.ae", is_active=True),
            Broker(user_id=broker2.id, name="Broker F2", email="broker2f@prop.ae", is_active=True),
        ]
    )

    prop_a = Property(
        title="Palm Marina 701",
        property_type="apartment",
        area="Dubai Marina",
        bedrooms=2,
        rent_amount=160000,
        status=PropertyStatus.available,
        owner_id=owner.id,
    )
    prop_b = Property(
        title="Business Bay 802",
        property_type="apartment",
        area="Business Bay",
        bedrooms=1,
        rent_amount=95000,
        status=PropertyStatus.available,
        owner_id=owner.id,
    )
    db.add_all([prop_a, prop_b])
    db.flush()

    db.add_all(
        [
            BrokerAssignment(
                property_id=prop_a.id,
                broker_id=broker.id,
                owner_id=owner.id,
                status="active",
                responded_at=utc_now(),
            ),
            BrokerAssignment(
                property_id=prop_b.id,
                broker_id=broker2.id,
                owner_id=owner.id,
                status="active",
                responded_at=utc_now(),
            ),
        ]
    )
    db.flush()

    listing_a = PropertyListing(
        property_id=prop_a.id,
        owner_id=owner.id,
        purpose="rent",
        title="Palm Marina 2BR",
        asking_price=160000,
        currency="AED",
        status="active",
    )
    db.add(listing_a)
    db.flush()

    now = utc_now()
    enq_unanswered = PropertyEnquiry(
        listing_id=listing_a.id,
        property_id=prop_a.id,
        owner_id=owner.id,
        broker_id=broker.id,
        user_id=buyer.id,
        enquiry_type="info",
        message="Need details for 2BR Marina",
        status="new",
        created_at=now - timedelta(minutes=45),  # > 30m default delay
        updated_at=now - timedelta(minutes=45),
    )
    enq_answered = PropertyEnquiry(
        listing_id=listing_a.id,
        property_id=prop_a.id,
        owner_id=owner.id,
        broker_id=broker.id,
        user_id=buyer.id,
        enquiry_type="info",
        message="Already replied",
        status="contacted",
        response_note="Called client",
        created_at=now - timedelta(hours=2),
        updated_at=now - timedelta(hours=2),  # < 24h lead followup threshold
    )
    enq_qualified_idle = PropertyEnquiry(
        listing_id=listing_a.id,
        property_id=prop_a.id,
        owner_id=owner.id,
        broker_id=broker.id,
        user_id=buyer.id,
        enquiry_type="info",
        message="Qualified buyer",
        status="qualified",
        created_at=now - timedelta(hours=30),
        updated_at=now - timedelta(hours=30),  # > 24h qualified lead threshold
    )
    db.add_all([enq_unanswered, enq_answered, enq_qualified_idle])
    db.commit()

    return {
        "owner": owner,
        "broker": broker,
        "broker2": broker2,
        "buyer": buyer,
        "prop_a": prop_a,
        "prop_b": prop_b,
        "listing_a": listing_a,
        "enq_unanswered": enq_unanswered,
        "enq_answered": enq_answered,
        "enq_qualified_idle": enq_qualified_idle,
    }


# 1, 2, 3, 4, 5, 6, 7. Pending/overdue detection & zero duplicate tasks & owner-only isolation
def test_pending_detection_dedup_and_owner_viewing_exclusion(f_ctx):
    db = f_ctx["db"]
    d = _seed(db)
    now = utc_now()

    # Pending broker viewing confirmation + owner-only confirmation (owner-only must NOT create broker task)
    v_broker = PropertyViewing(
        property_id=d["prop_a"].id,
        owner_id=d["owner"].id,
        broker_id=d["broker"].id,
        client_reference="user-10",
        status="AWAITING_BROKER_CONFIRMATION",
        created_at=now - timedelta(minutes=45),
        updated_at=now - timedelta(minutes=45),
    )
    v_owner_only = PropertyViewing(
        property_id=d["prop_a"].id,
        owner_id=d["owner"].id,
        broker_id=d["broker"].id,
        client_reference="user-11",
        status="AWAITING_OWNER_CONFIRMATION",
        created_at=now - timedelta(hours=2),
        updated_at=now - timedelta(hours=2),
    )
    db.add_all([v_broker, v_owner_only])
    db.commit()

    scan1 = scan_pending_and_overdue_activities(db, now_utc=now, broker_id=d["broker"].id)
    assert scan1["created_tasks"] == 3  # enq_unanswered, enq_qualified_idle, v_broker

    # Repeat scan produces 0 duplicate tasks
    scan2 = scan_pending_and_overdue_activities(db, now_utc=now, broker_id=d["broker"].id)
    assert scan2["created_tasks"] == 0

    tasks = db.query(BrokerFollowupTask).filter_by(broker_id=d["broker"].id).all()
    enquiry_ids = {t.enquiry_id for t in tasks if t.enquiry_id}
    viewing_ids = {t.viewing_id for t in tasks if t.viewing_id}
    assert d["enq_unanswered"].id in enquiry_ids
    assert d["enq_qualified_idle"].id in enquiry_ids
    assert d["enq_answered"].id not in enquiry_ids
    assert v_broker.id in viewing_ids
    assert v_owner_only.id not in viewing_ids


# 8, 9, 10, 11, 12. Task CRUD, completion/dismissal cancels reminders, reminder delivery & retry
def test_task_lifecycle_reminders_cancellation_and_retry(f_ctx):
    c = f_ctx["client"]
    db = f_ctx["db"]
    d = _seed(db)
    bh = _hdr(d["broker"])
    due_past = (utc_now() - timedelta(minutes=10)).isoformat()

    created = c.post(
        "/api/v1/broker/followups",
        headers=bh,
        json={
            "property_id": d["prop_a"].id,
            "enquiry_id": d["enq_unanswered"].id,
            "client_reference": "user-22",
            "task_type": "NEW_ENQUIRY_RESPONSE",
            "title": "Reply to Marina buyer",
            "priority": "HIGH",
            "due_at": due_past,
            "idempotency_key": "manual-fu-1",
        },
    )
    assert created.status_code == 201
    t_id = created.json()["id"]
    assert created.json()["status"] == "OVERDUE"  # past due_at immediately flagged OVERDUE

    # Duplicate manual creation with identical idempotency key returns duplicate=True without 2nd row
    dup = c.post(
        "/api/v1/broker/followups",
        headers=bh,
        json={
            "property_id": d["prop_a"].id,
            "title": "Reply to Marina buyer",
            "due_at": due_past,
            "idempotency_key": "manual-fu-1",
        },
    )
    assert dup.json()["duplicate"] is True

    # Summary reflects real DB counts
    summary = c.get("/api/v1/broker/followups/summary", headers=bh).json()
    assert summary["overdue_tasks"] >= 1
    assert summary["new_enquiries_awaiting_response"] >= 1

    # Deliver failing SMS reminder -> retries scheduled; then complete task -> pending reminder cancelled
    rem = db.query(BrokerFollowupReminder).filter_by(task_id=t_id).first()
    rem.channel = "sms"
    db.commit()
    r_stats = process_due_followup_reminders(db, external_sender=lambda r, t: False)
    assert r_stats["retry_scheduled"] == 1

    comp = c.post(
        f"/api/v1/broker/followups/{t_id}/complete",
        headers=bh,
        json={"completion_notes": "Spoke with buyer by phone"},
    ).json()
    assert comp["status"] == "COMPLETED"
    assert comp["last_contact_at"] is not None
    assert comp["reminders"][0]["delivery_status"] == "cancelled"

    # Second task dismissal cancels reminder too
    t2_id = c.post(
        "/api/v1/broker/followups",
        headers=bh,
        json={"property_id": d["prop_a"].id, "title": "Dismiss check"},
    ).json()["id"]
    dis = c.post(
        f"/api/v1/broker/followups/{t2_id}/dismiss",
        headers=bh,
        json={"reason": "Client withdrew interest"},
    ).json()
    assert dis["status"] == "DISMISSED"
    assert dis["reminders"][0]["delivery_status"] == "cancelled"


# 13 & 14. Broker RBAC & Cross-broker privacy isolation
def test_followup_rbac_and_cross_broker_isolation(f_ctx):
    c = f_ctx["client"]
    d = _seed(f_ctx["db"])

    # Owner & Tenant rejected from broker-only followup routes
    assert c.get("/api/v1/broker/followups", headers=_hdr(d["owner"])).status_code == 403
    assert c.get("/api/v1/broker/followups", headers=_hdr(d["buyer"])).status_code == 403

    # Broker 1 creates task on prop_a -> Broker 2 cannot view, complete, or create task on prop_a
    t1_id = c.post(
        "/api/v1/broker/followups",
        headers=_hdr(d["broker"]),
        json={"property_id": d["prop_a"].id, "title": "Private lead task"},
    ).json()["id"]
    assert c.get(f"/api/v1/broker/followups/{t1_id}", headers=_hdr(d["broker2"])).status_code == 403
    assert c.post(f"/api/v1/broker/followups/{t1_id}/complete", headers=_hdr(d["broker2"])).status_code == 403
    assert (
        c.post(
            "/api/v1/broker/followups",
            headers=_hdr(d["broker2"]),
            json={"property_id": d["prop_a"].id, "title": "Unauthorized prop"},
        ).status_code
        == 403
    )


# 15, 16, 17, 18. AI Engine suggested message, offline fallback, draft vs send (501), timezone business hours
def test_ai_suggested_message_fallback_send_distinction_and_timezone(f_ctx):
    c = f_ctx["client"]
    db = f_ctx["db"]
    d = _seed(db)
    bh = _hdr(d["broker"])

    t_id = c.post(
        "/api/v1/broker/followups",
        headers=bh,
        json={
            "property_id": d["prop_a"].id,
            "enquiry_id": d["enq_unanswered"].id,
            "title": "AI draft test",
        },
    ).json()["id"]

    # Successful mocked AI Engine HTTP response
    mock_ai = AIEngineClient(
        config=AIEngineClientConfig(base_url="http://ai-engine.local"),
        transport=httpx.MockTransport(
            lambda req: httpx.Response(
                200,
                json={"suggested_reply": "Hi! Thank you for enquiring about Palm Marina 701. What budget suits you?"},
            )
        ),
    )
    res_ai = generate_suggested_followup_message(
        db,
        task_id=t_id,
        broker_user=d["broker"],
        category="first_enquiry_response",
        ai_client=mock_ai,
    )
    assert res_ai["status"] == "ai_generated"
    assert res_ai["sent"] is False
    # Enquiry MUST still remain unanswered (`new`) because only a draft was generated!
    db.expire_all()
    assert db.get(PropertyEnquiry, d["enq_unanswered"].id).status == "new"

    # Unavailable AI Engine falls back cleanly to safe grounded template via endpoint too
    res_fb = c.post(
        f"/api/v1/broker/followups/{t_id}/suggest-message",
        headers=bh,
        json={"category": "followup_after_no_response"},
    )
    assert res_fb.status_code == 200
    assert res_fb.json()["status"] == "fallback_template"
    assert res_fb.json()["sent"] is False
    assert "Palm Marina 701" in res_fb.json()["draft"]

    # Explicit send-message returns 501 (outbound messaging provider unconfigured, never pretends sent)
    send_resp = c.post(f"/api/v1/broker/followups/{t_id}/send-message", headers=bh)
    assert send_resp.status_code == 501
    assert send_resp.json()["sent"] is False

    # Timezone business-hours shift: 22:00 Asia/Dubai (18:00 UTC) shifts to next day 09:00 Asia/Dubai (05:00 UTC)
    late_utc = datetime(2027, 2, 10, 18, 0, 0)
    shifted = adjust_due_to_business_hours(late_utc, "Asia/Dubai")
    assert shifted == datetime(2027, 2, 11, 5, 0, 0)


# 19 & 20. `lead.followup.due` handler idempotency & worker crash/recovery execution
def test_lead_followup_event_handler_and_worker_recovery(f_ctx):
    db = f_ctx["db"]
    d = _seed(db)

    disp1 = BrokerEventDispatcher.dispatch(
        db,
        {
            "event_type": "lead.followup.due",
            "idempotency_key": "fu-evt-unanswered-1",
            "property_id": d["prop_a"].id,
            "enquiry_id": d["enq_unanswered"].id,
            "payload": {"title": "Respond via worker"},
        },
        actor_user=d["broker"],
    )
    # Already answered enquiry gets skipped cleanly by handler
    disp_answered = BrokerEventDispatcher.dispatch(
        db,
        {
            "event_type": "lead.followup.due",
            "idempotency_key": "fu-evt-answered-1",
            "property_id": d["prop_a"].id,
            "enquiry_id": d["enq_answered"].id,
        },
        actor_user=d["broker"],
    )

    # Simulate worker crash lease expiry on disp1
    ev1 = db.get(BrokerAutomationEvent, disp1.event.id)
    ev1.status = "processing"
    ev1.locked_by = "dead-worker"
    ev1.lease_expires_at = utc_now() - timedelta(minutes=2)
    ev1.attempts = 1
    db.commit()

    worker = BrokerAutomationWorker(
        session_factory=f_ctx["session_factory"],
        config=BrokerWorkerConfig(worker_id="fu-recovery-worker", enable_scheduled_automation=False),
    )
    stats = worker.run_once()
    assert stats.expired_reclaimed == 1
    assert stats.completed == 2

    # Unanswered created a task; already answered did not
    assert db.query(BrokerFollowupTask).filter_by(enquiry_id=d["enq_unanswered"].id).count() == 1
    assert db.query(BrokerFollowupTask).filter_by(enquiry_id=d["enq_answered"].id).count() == 0
