"""Comprehensive End-to-End Tests for Unified Owner + Broker Marketplace Automation."""

from __future__ import annotations

from datetime import date, datetime, timedelta, timezone
import json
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
    BrokerAutomationRun,
    BrokerFollowupReminder,
    BrokerFollowupTask,
    MarketplaceAIInsight,
    Notification,
    PropertyEnquiry,
    PropertyListing,
    PropertyOffer,
    PropertyVerificationRun,
    PropertyViewing,
    ViewingCalendarEvent,
    utc_now,
)
from app.security import create_token, hash_password
from app.services.ai_discovery_service import _ensure_propverse_ai_on_path
from app.services.ai_document_verification_service import _persist_verification_run_state
from app.services.ai_engine_client import AIEngineClient, AIEngineClientConfig
from app.services.broker_events import BrokerEventDispatcher
from app.services.broker_worker import BrokerAutomationWorker, BrokerWorkerConfig
from app.services.followup_manager import (
    process_due_followup_reminders,
    scan_pending_and_overdue_activities,
)
from app.services.marketplace_actor import (
    BrokerAssignmentConflictError,
    resolve_marketplace_handler,
)
from app.services.marketplace_ai_service import set_marketplace_ai_client_factory

_ensure_propverse_ai_on_path()
from ai_http_server import dispatch_http_agent_request  # noqa: E402


def _make_real_ai_http_client(*, force_status: int | None = None) -> AIEngineClient:
    """Route AIEngineClient HTTP calls directly through Propverse AI's real HTTP dispatcher."""

    def _handler(request: httpx.Request) -> httpx.Response:
        if force_status is not None:
            return httpx.Response(force_status, json={"detail": "Forced upstream AI error"})
        body = json.loads(request.content.decode("utf-8")) if request.content else {}
        body["use_mock"] = True
        code, resp_json = dispatch_http_agent_request(request.url.path, body)
        return httpx.Response(code, json=resp_json)

    transport = httpx.MockTransport(_handler)
    return AIEngineClient(
        config=AIEngineClientConfig(base_url="http://127.0.0.1:8001", api_key="test-key", max_retries=0),
        transport=transport,
    )


@pytest.fixture()
def u_ctx():
    engine = create_engine(
        "sqlite:///:memory:",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    TestingSession = sessionmaker(bind=engine, autoflush=False, autocommit=False)
    Base.metadata.create_all(bind=engine)
    db = TestingSession()

    set_marketplace_ai_client_factory(lambda: _make_real_ai_http_client())

    def _override_db():
        yield db

    app.dependency_overrides[get_db] = _override_db
    with TestClient(app) as client:
        yield {"client": client, "db": db, "session_factory": TestingSession}

    set_marketplace_ai_client_factory(None)
    app.dependency_overrides.clear()
    db.close()
    Base.metadata.drop_all(bind=engine)
    engine.dispose()


def _hdr(user: User) -> dict[str, str]:
    return {"Authorization": f"Bearer {create_token(user.id, user.role.value)}"}


def _seed(db: Session) -> dict[str, Any]:
    owner = User(
        name="Direct Owner",
        email="owner.unified@prop.ae",
        phone="+971500001001",
        password_hash=hash_password("Pass!123"),
        role=Role.owner,
    )
    other_owner = User(
        name="Other Owner",
        email="other.owner@prop.ae",
        phone="+971500001002",
        password_hash=hash_password("Pass!123"),
        role=Role.owner,
    )
    broker_a = User(
        name="Broker Alpha",
        email="broker.a@prop.ae",
        phone="+971500001003",
        password_hash=hash_password("Pass!123"),
        role=Role.broker,
    )
    broker_b = User(
        name="Broker Beta",
        email="broker.b@prop.ae",
        phone="+971500001004",
        password_hash=hash_password("Pass!123"),
        role=Role.broker,
    )
    manager = User(
        name="Prop Manager",
        email="manager.unified@prop.ae",
        phone="+971500001005",
        password_hash=hash_password("Pass!123"),
        role=Role.manager,
    )
    buyer_1 = User(
        name="Buyer One",
        email="buyer1@prop.ae",
        phone="+971500001006",
        password_hash=hash_password("Pass!123"),
        role=Role.tenant,
    )
    buyer_2 = User(
        name="Buyer Two",
        email="buyer2@prop.ae",
        phone="+971500001007",
        password_hash=hash_password("Pass!123"),
        role=Role.tenant,
    )
    db.add_all([owner, other_owner, broker_a, broker_b, manager, buyer_1, buyer_2])
    db.flush()

    db.add_all(
        [
            Broker(user_id=broker_a.id, name=broker_a.name, email=broker_a.email, is_active=True),
            Broker(user_id=broker_b.id, name=broker_b.name, email=broker_b.email, is_active=True),
        ]
    )

    prop_owner = Property(
        title="Owner Direct Marina 2BR",
        property_type="apartment",
        area="Dubai Marina",
        bedrooms=2,
        bathrooms=2,
        area_sqft=1250,
        rent_amount=0,
        sale_price=2200000,
        listing_type="sale",
        currency="AED",
        status=PropertyStatus.available,
        owner_id=owner.id,
        is_published=True,
    )
    prop_broker = Property(
        title="Broker Managed Downtown Villa",
        property_type="villa",
        area="Downtown Dubai",
        bedrooms=4,
        bathrooms=4,
        area_sqft=3500,
        rent_amount=280000,
        listing_type="rent",
        currency="AED",
        status=PropertyStatus.available,
        owner_id=owner.id,
        is_published=True,
    )
    prop_other = Property(
        title="Other Owner Palm Plot",
        property_type="land",
        area="Palm Jumeirah",
        bedrooms=0,
        sale_price=5000000,
        listing_type="sale",
        currency="AED",
        status=PropertyStatus.available,
        owner_id=other_owner.id,
        is_published=True,
    )
    db.add_all([prop_owner, prop_broker, prop_other])
    db.flush()

    listing_owner = PropertyListing(
        property_id=prop_owner.id,
        owner_id=owner.id,
        purpose="sale",
        status="active",
        title="Luxury 2BR in Dubai Marina",
        description="Spacious sea-view apartment near tram.",
        asking_price=2200000,
        currency="AED",
        published_at=utc_now(),
    )
    listing_broker = PropertyListing(
        property_id=prop_broker.id,
        owner_id=owner.id,
        purpose="rent",
        status="active",
        title="Downtown 4BR Villa",
        description="Private garden villa.",
        asking_price=280000,
        currency="AED",
        published_at=utc_now(),
    )
    listing_other = PropertyListing(
        property_id=prop_other.id,
        owner_id=other_owner.id,
        purpose="sale",
        status="active",
        title="Palm Residential Plot",
        asking_price=5000000,
        currency="AED",
        published_at=utc_now(),
    )
    db.add_all([listing_owner, listing_broker, listing_other])
    db.flush()

    # Active BrokerAssignment ONLY on prop_broker; prop_owner has invited-only (still Owner mode!)
    ba_broker = BrokerAssignment(
        property_id=prop_broker.id,
        listing_id=listing_broker.id,
        owner_id=owner.id,
        broker_id=broker_a.id,
        status="active",
    )
    ba_invited = BrokerAssignment(
        property_id=prop_owner.id,
        listing_id=listing_owner.id,
        owner_id=owner.id,
        broker_id=broker_a.id,
        status="invited",
    )
    ba_other_broker = BrokerAssignment(
        property_id=prop_other.id,
        listing_id=listing_other.id,
        owner_id=other_owner.id,
        broker_id=broker_b.id,
        status="active",
    )
    db.add_all([ba_broker, ba_invited, ba_other_broker])
    db.commit()

    return {
        "owner": owner,
        "other_owner": other_owner,
        "broker_a": broker_a,
        "broker_b": broker_b,
        "manager": manager,
        "buyer_1": buyer_1,
        "buyer_2": buyer_2,
        "prop_owner": prop_owner,
        "prop_broker": prop_broker,
        "prop_other": prop_other,
        "listing_owner": listing_owner,
        "listing_broker": listing_broker,
        "listing_other": listing_other,
        "ba_broker": ba_broker,
        "ba_invited": ba_invited,
        "ba_other_broker": ba_other_broker,
    }


def _worker(session_factory) -> BrokerAutomationWorker:
    return BrokerAutomationWorker(
        session_factory=session_factory,
        config=BrokerWorkerConfig(enable_scheduled_automation=False),
    )


# ---------------------------------------------------------------------------
# A. Actor / Handler Resolution Tests
# ---------------------------------------------------------------------------

def test_actor_resolution_owner_vs_active_broker_vs_conflict(u_ctx):
    db = u_ctx["db"]
    d = _seed(db)

    # Invited-only assignment MUST stay Owner-handled
    ctx_owner = resolve_marketplace_handler(db, d["prop_owner"].id)
    assert ctx_owner.handler_role == "owner"
    assert ctx_owner.broker_id is None
    assert ctx_owner.owner_id == d["owner"].id

    # Active assignment MUST resolve to Broker-handled
    ctx_broker = resolve_marketplace_handler(db, d["prop_broker"].id)
    assert ctx_broker.handler_role == "broker"
    assert ctx_broker.broker_id == d["broker_a"].id
    assert ctx_broker.owner_id == d["owner"].id

    # Ending broker assignment returns property to Owner-handled
    d["ba_broker"].status = "ended"
    db.commit()
    ctx_reverted = resolve_marketplace_handler(db, d["prop_broker"].id)
    assert ctx_reverted.handler_role == "owner"
    assert ctx_reverted.broker_id is None

    # Multiple active assignments MUST raise BrokerAssignmentConflictError (409)
    db.add_all(
        [
            BrokerAssignment(
                property_id=d["prop_broker"].id,
                owner_id=d["owner"].id,
                broker_id=d["broker_a"].id,
                status="active",
            ),
            BrokerAssignment(
                property_id=d["prop_broker"].id,
                owner_id=d["owner"].id,
                broker_id=d["broker_b"].id,
                status="active",
            ),
        ]
    )
    db.commit()
    with pytest.raises(BrokerAssignmentConflictError):
        resolve_marketplace_handler(db, d["prop_broker"].id)


# ---------------------------------------------------------------------------
# B. Owner-Handled Viewing Tests (No Broker)
# ---------------------------------------------------------------------------

def test_owner_direct_viewing_enquiry_and_one_step_confirmation(u_ctx):
    client: TestClient = u_ctx["client"]
    db: Session = u_ctx["db"]
    d = _seed(db)

    future_date = (date.today() + timedelta(days=3)).isoformat()
    # Buyer creates a viewing enquiry -> emits enquiry.created + viewing.requested
    resp = client.post(
        f"/api/v1/listings/{d['listing_owner'].id}/enquiries",
        headers=_hdr(d["buyer_1"]),
        json={
            "enquiry_type": "viewing",
            "message": "Hi, can I view Marina 2BR tomorrow? Email buyer1@example.com or 0501234567",
            "preferred_date": future_date,
        },
    )
    assert resp.status_code == 201, resp.text
    enq_data = resp.json()
    assert enq_data["broker_id"] is None

    # Worker processes enquiry.created (Lead AI) + viewing.requested (Viewing Scheduler)
    stats = _worker(u_ctx["session_factory"]).run_once()
    assert stats.completed >= 2

    viewing = db.query(PropertyViewing).filter(PropertyViewing.enquiry_id == enq_data["id"]).first()
    assert viewing is not None
    assert viewing.handler_role == "owner"
    assert viewing.broker_id is None
    assert viewing.owner_id == d["owner"].id
    assert viewing.status == "AWAITING_OWNER_CONFIRMATION"

    # Lead AI insight ran and stripped PII
    insight = db.query(MarketplaceAIInsight).filter(MarketplaceAIInsight.enquiry_id == enq_data["id"]).first()
    assert insight is not None
    assert insight.handler_role == "owner"
    assert insight.status == "completed"
    assert "buyer1@example.com" not in json.dumps(insight.result_json)

    # Broker A cannot touch Owner-handled viewing
    r_broker = client.get(f"/api/v1/broker/viewings/{viewing.id}", headers=_hdr(d["broker_a"]))
    assert r_broker.status_code == 403

    # Owner confirms viewing in ONE direct step -> CONFIRMED + calendar event
    r_conf = client.post(
        f"/api/v1/owner/viewings/{viewing.id}/confirm",
        headers=_hdr(d["owner"]),
        json={"comment": "Owner confirmed directly"},
    )
    assert r_conf.status_code == 200, r_conf.text
    assert r_conf.json()["status"] == "CONFIRMED"
    assert r_conf.json()["handler_role"] == "owner"
    cal = db.query(ViewingCalendarEvent).filter(ViewingCalendarEvent.viewing_id == viewing.id).first()
    assert cal is not None


# ---------------------------------------------------------------------------
# C. Broker-Handled Viewing Tests (Preserved 2-Step Workflow)
# ---------------------------------------------------------------------------

def test_broker_handled_viewing_blocks_direct_owner_create_and_keeps_two_step(u_ctx):
    client: TestClient = u_ctx["client"]
    db: Session = u_ctx["db"]
    d = _seed(db)

    future_date = (date.today() + timedelta(days=4)).isoformat()
    # Owner tries to create a direct viewing while active broker is assigned -> MUST be rejected (403)
    r_block = client.post(
        "/api/v1/owner/viewings",
        headers=_hdr(d["owner"]),
        json={
            "property_id": d["prop_broker"].id,
            "client_reference": "client-user-direct",
            "preferred_date": future_date,
            "preferred_time": "14:00",
        },
    )
    assert r_block.status_code == 403

    # Buyer sends viewing enquiry on broker-managed listing -> Broker first -> Owner second
    r_enq = client.post(
        f"/api/v1/listings/{d['listing_broker'].id}/enquiries",
        headers=_hdr(d["buyer_1"]),
        json={
            "enquiry_type": "viewing",
            "message": "Interested in viewing this downtown villa.",
            "preferred_date": future_date,
        },
    )
    assert r_enq.status_code == 201
    assert r_enq.json()["broker_id"] == d["broker_a"].id

    _worker(u_ctx["session_factory"]).run_once()
    viewing = db.query(PropertyViewing).filter(PropertyViewing.enquiry_id == r_enq.json()["id"]).first()
    assert viewing is not None
    assert viewing.handler_role == "broker"
    assert viewing.broker_id == d["broker_a"].id
    assert viewing.status == "AWAITING_BROKER_CONFIRMATION"

    # Owner cannot bypass Broker while awaiting broker confirmation
    r_early = client.post(f"/api/v1/owner/viewings/{viewing.id}/confirm", headers=_hdr(d["owner"]))
    assert r_early.status_code == 409

    # Broker confirms -> AWAITING_OWNER_CONFIRMATION
    r_b = client.post(f"/api/v1/broker/viewings/{viewing.id}/confirm", headers=_hdr(d["broker_a"]))
    assert r_b.status_code == 200
    assert r_b.json()["status"] == "AWAITING_OWNER_CONFIRMATION"

    # Owner confirms -> CONFIRMED
    r_o = client.post(f"/api/v1/owner/viewings/{viewing.id}/confirm", headers=_hdr(d["owner"]))
    assert r_o.status_code == 200
    assert r_o.json()["status"] == "CONFIRMED"


# ---------------------------------------------------------------------------
# D & E. Unified Follow-Up Tests (Owner Mode + Broker Mode)
# ---------------------------------------------------------------------------

def test_owner_and_broker_followups_shared_engine_and_isolation(u_ctx):
    client: TestClient = u_ctx["client"]
    db: Session = u_ctx["db"]
    d = _seed(db)

    # Create unanswered enquiries on Owner property & Broker property
    r1 = client.post(
        f"/api/v1/listings/{d['listing_owner'].id}/enquiries",
        headers=_hdr(d["buyer_1"]),
        json={"enquiry_type": "info", "message": "Is parking included?"},
    )
    r2 = client.post(
        f"/api/v1/listings/{d['listing_broker'].id}/enquiries",
        headers=_hdr(d["buyer_2"]),
        json={"enquiry_type": "info", "message": "When is the villa available?"},
    )
    assert r1.status_code == 201 and r2.status_code == 201
    # Info enquiry MUST NOT auto-create viewing requests
    assert db.query(PropertyViewing).count() == 0

    # Fast-forward SLA scan
    future_now = utc_now() + timedelta(hours=3)
    scan_stats = scan_pending_and_overdue_activities(db, now_utc=future_now)
    assert scan_stats["created_tasks"] >= 2

    owner_task = (
        db.query(BrokerFollowupTask)
        .filter(BrokerFollowupTask.enquiry_id == r1.json()["id"])
        .first()
    )
    broker_task = (
        db.query(BrokerFollowupTask)
        .filter(BrokerFollowupTask.enquiry_id == r2.json()["id"])
        .first()
    )
    assert owner_task is not None and owner_task.handler_role == "owner" and owner_task.broker_id is None
    assert broker_task is not None and broker_task.handler_role == "broker" and broker_task.broker_id == d["broker_a"].id

    # Cross-actor isolation
    assert client.post(f"/api/v1/broker/followups/{owner_task.id}/complete", headers=_hdr(d["broker_a"])).status_code == 403
    assert client.post(f"/api/v1/owner/followups/{broker_task.id}/complete", headers=_hdr(d["owner"])).status_code == 403

    # Owner dashboard summary counts only Owner-handled property
    r_sum = client.get("/api/v1/owner/followups/summary", headers=_hdr(d["owner"]))
    assert r_sum.status_code == 200
    assert r_sum.json()["pending_tasks"] + r_sum.json()["overdue_tasks"] >= 1

    # Owner completes task
    r_comp = client.post(
        f"/api/v1/owner/followups/{owner_task.id}/complete",
        headers=_hdr(d["owner"]),
        json={"completion_notes": "Sent parking details to buyer", "contact_recorded": True},
    )
    assert r_comp.status_code == 200
    assert r_comp.json()["status"] == "COMPLETED"

    # Due reminder for remaining Broker task is scheduled in future (+delay); make it due and deliver cleanly
    b_rem = db.query(BrokerFollowupReminder).filter(BrokerFollowupReminder.task_id == broker_task.id).first()
    assert b_rem is not None
    b_rem.scheduled_at = utc_now() - timedelta(minutes=1)
    b_rem.next_attempt_at = utc_now() - timedelta(minutes=1)
    db.commit()
    rem_stats = process_due_followup_reminders(db)
    assert rem_stats["delivered"] == 1
    assert db.query(Notification).filter(Notification.user_id == d["broker_a"].id).count() >= 1


# ---------------------------------------------------------------------------
# F. Dynamic Transition Tests (Owner -> Broker & Broker -> Owner)
# ---------------------------------------------------------------------------

def test_dynamic_transitions_owner_to_broker_and_back_with_stale_worker_guard(u_ctx):
    client: TestClient = u_ctx["client"]
    db: Session = u_ctx["db"]
    d = _seed(db)

    # 1. Start in Owner-handled mode on prop_owner: create pending followup + viewing
    future_date = (date.today() + timedelta(days=5)).isoformat()
    r_view = client.post(
        "/api/v1/owner/viewings",
        headers=_hdr(d["owner"]),
        json={
            "property_id": d["prop_owner"].id,
            "client_reference": "client-user-trans",
            "preferred_date": future_date,
            "preferred_time": "10:00",
        },
    )
    assert r_view.status_code == 201
    viewing_id = r_view.json()["id"]

    r_fu = client.post(
        "/api/v1/owner/followups",
        headers=_hdr(d["owner"]),
        json={
            "property_id": d["prop_owner"].id,
            "title": "Follow up Marina buyer",
            "client_reference": "client-user-trans",
        },
    )
    assert r_fu.status_code == 201
    owner_fu_id = r_fu.json()["id"]

    # 2. Owner activates invited Broker (respond_broker_assignment) -> Owner -> Broker transition
    r_acc = client.patch(
        f"/api/v1/broker-assignments/{d['ba_invited'].id}",
        headers=_hdr(d["broker_a"]),
        json={"status": "active"},
    )
    assert r_acc.status_code == 200, r_acc.text

    db.expire_all()
    migrated_fu = db.get(BrokerFollowupTask, owner_fu_id)
    assert migrated_fu.handler_role == "broker"
    assert migrated_fu.broker_id == d["broker_a"].id
    v_mid = db.get(PropertyViewing, viewing_id)
    assert v_mid.handler_role == "broker"
    assert v_mid.broker_id == d["broker_a"].id
    assert v_mid.status == "AWAITING_BROKER_CONFIRMATION"

    # Worker runs broker_assignment.activated onboarding trust insight
    _worker(u_ctx["session_factory"]).run_once()
    trust_onboard = (
        db.query(MarketplaceAIInsight)
        .filter(
            MarketplaceAIInsight.property_id == d["prop_owner"].id,
            MarketplaceAIInsight.insight_type == "property_trust",
        )
        .first()
    )
    assert trust_onboard is not None

    # 3. Broker creates a follow-up + queues a lead.followup.due event, THEN Owner ends assignment!
    r_bfu = client.post(
        "/api/v1/broker/followups",
        headers=_hdr(d["broker_a"]),
        json={
            "property_id": d["prop_owner"].id,
            "title": "Broker call before removal",
            "client_reference": "client-user-trans",
        },
    )
    assert r_bfu.status_code == 201
    broker_fu_id = r_bfu.json()["id"]

    stale_evt = BrokerEventDispatcher.dispatch(
        db,
        {
            "event_type": "lead.followup.due",
            "idempotency_key": f"stale-b-fu-{d['prop_owner'].id}",
            "property_id": d["prop_owner"].id,
            "broker_id": d["broker_a"].id,
            "payload": {"property_id": d["prop_owner"].id, "title": "Stale broker task"},
        },
        actor_user=d["broker_a"],
    ).event

    # Owner ends broker assignment -> Broker -> Owner transition!
    r_end = client.post(
        f"/api/v1/broker-assignments/{d['ba_invited'].id}/end",
        headers=_hdr(d["owner"]),
        json={"status": "ended", "end_reason": "Self-managing"},
    )
    assert r_end.status_code == 200, r_end.text

    db.expire_all()
    reverted_bfu = db.get(BrokerFollowupTask, broker_fu_id)
    assert reverted_bfu.handler_role == "owner"
    assert reverted_bfu.broker_id is None
    assert reverted_bfu.owner_id == d["owner"].id
    v_back = db.get(PropertyViewing, viewing_id)
    assert v_back.handler_role == "owner"
    assert v_back.broker_id is None
    assert v_back.status == "AWAITING_OWNER_CONFIRMATION"

    # Worker MUST reject the stale broker event safely with BROKER_AUTHORIZATION_REVOKED
    _worker(u_ctx["session_factory"]).run_once()
    db.expire_all()
    stale_refreshed = db.get(BrokerAutomationEvent, stale_evt.id)
    assert stale_refreshed.status == "failed"
    guard_run = (
        db.query(BrokerAutomationRun)
        .filter(BrokerAutomationRun.event_id == stale_evt.id)
        .first()
    )
    assert guard_run is not None and guard_run.error_code == "BROKER_AUTHORIZATION_REVOKED"

    # Owner confirms the reverted viewing directly in one step
    r_final_conf = client.post(f"/api/v1/owner/viewings/{viewing_id}/confirm", headers=_hdr(d["owner"]))
    assert r_final_conf.status_code == 200
    assert r_final_conf.json()["status"] == "CONFIRMED"


# ---------------------------------------------------------------------------
# G. Shared AI (Lead, Listing Isolation, Read-Only Trust, Controlled Errors)
# ---------------------------------------------------------------------------

def test_shared_ai_listing_isolation_and_read_only_trust_and_error_handling(u_ctx):
    client: TestClient = u_ctx["client"]
    db: Session = u_ctx["db"]
    d = _seed(db)

    # Create a private enquiry on Other Owner + Broker Beta property
    private_enq = PropertyEnquiry(
        listing_id=d["listing_other"].id,
        property_id=d["prop_other"].id,
        owner_id=d["other_owner"].id,
        broker_id=d["broker_b"].id,
        user_id=d["buyer_2"].id,
        enquiry_type="info",
        message="Looking to buy in Dubai Marina 2BR",
        status="new",
    )
    owner_direct_enq = PropertyEnquiry(
        listing_id=d["listing_owner"].id,
        property_id=d["prop_owner"].id,
        owner_id=d["owner"].id,
        broker_id=None,
        user_id=d["buyer_1"].id,
        enquiry_type="info",
        message="Interested in buying 2 bedroom apartment in Dubai Marina",
        status="new",
    )
    db.add_all([private_enq, owner_direct_enq])
    db.commit()

    # Owner runs Listing Intelligence -> matches buyer_1, MUST NEVER see Broker B's private buyer_2!
    r_opt = client.post(
        f"/api/v1/owner/listings/{d['listing_owner'].id}/ai-optimize",
        headers=_hdr(d["owner"]),
        json={"use_mock": True},
    )
    assert r_opt.status_code == 200, r_opt.text
    opt_res = r_opt.json()["result"]
    matched_refs = [m["client_reference"] for m in opt_res.get("matching_clients", [])]
    assert f"client-user-{d['buyer_2'].id}" not in matched_refs

    # Owner runs Document Verification checkpoint -> emits legal_verification.updated
    verif_run = PropertyVerificationRun(
        property_id=d["prop_broker"].id,
        owner_user_id=d["owner"].id,
        initiated_by_user_id=d["owner"].id,
        verification_id="verif-run-unified-1",
        job_id="job-unified-1",
        thread_id="thread-unified-1",
        workflow_status="awaiting_human_review",
        publication_decision="hold",
        publication_status="unpublished",
        risk_level="medium",
        risk_score=45.0,
        risk_summary_json={"overall_risk_level": "medium", "risk_score": 45.0, "missing_documents": ["oqood"]},
    )
    db.add(verif_run)
    db.flush()

    class _FakeRes:
        workflow_status = "awaiting_human_review"
        selected_action = None
        publication_decision = "hold"
        publication_status = "unpublished"
        risk_summary = {"overall_risk_level": "medium", "risk_score": 45.0, "missing_documents": ["oqood"]}
        publication_evidence = None
        final_report = None

    _persist_verification_run_state(db, verif_run, _FakeRes())
    _worker(u_ctx["session_factory"]).run_once()

    # Owner retains Trust visibility even on Broker-managed property (read-only!)
    r_trust = client.get(
        f"/api/v1/owner/properties/{d['prop_broker'].id}/trust-summary",
        headers=_hdr(d["owner"]),
        params={"refresh": "true", "use_mock": "true"},
    )
    assert r_trust.status_code == 200, r_trust.text
    trust_payload = r_trust.json()["result"]
    assert trust_payload["legal_title_verified"] is False
    assert trust_payload["ownership_legally_established"] is False
    assert db.get(Property, d["prop_broker"].id).is_published is True  # untouched

    # Controlled error state when AI Engine fails (no silent success!)
    set_marketplace_ai_client_factory(lambda: _make_real_ai_http_client(force_status=502))
    r_fail = client.post(
        f"/api/v1/owner/enquiries/{owner_direct_enq.id}/analyze",
        headers=_hdr(d["owner"]),
        json={"use_mock": True},
    )
    assert r_fail.status_code == 502
    failed_insight = (
        db.query(MarketplaceAIInsight)
        .filter(
            MarketplaceAIInsight.enquiry_id == owner_direct_enq.id,
            MarketplaceAIInsight.insight_type == "lead_intelligence",
        )
        .first()
    )
    assert failed_insight is not None and failed_insight.status == "ai_unavailable"


# ---------------------------------------------------------------------------
# H. Offer Acceptance Cancel Follow-ups + RBAC & Payload Spoofing Tests
# ---------------------------------------------------------------------------

def test_offer_acceptance_cancels_followups_and_blocks_spoofing_and_wrong_roles(u_ctx):
    client: TestClient = u_ctx["client"]
    db: Session = u_ctx["db"]
    d = _seed(db)

    # Create open follow-up task + offer on prop_owner for buyer_1
    r_fu = client.post(
        "/api/v1/owner/followups",
        headers=_hdr(d["owner"]),
        json={
            "property_id": d["prop_owner"].id,
            "title": "Follow up offer buyer",
            "client_reference": f"user-{d['buyer_1'].id}",
        },
    )
    assert r_fu.status_code == 201
    fu_id = r_fu.json()["id"]

    offer = PropertyOffer(
        listing_id=d["listing_owner"].id,
        property_id=d["prop_owner"].id,
        owner_id=d["owner"].id,
        broker_id=None,
        buyer_user_id=d["buyer_1"].id,
        offer_amount=2150000,
        status="pending",
    )
    db.add(offer)
    db.commit()

    # Owner accepts offer -> Deal created + open follow-ups cancelled + reminders cancelled + transaction.confirmed dispatched
    r_acc = client.post(
        f"/api/v1/offers/{offer.id}/accept",
        headers=_hdr(d["owner"]),
        json={"comment": "Deal agreed"},
    )
    assert r_acc.status_code == 200, r_acc.text
    db.expire_all()
    assert db.get(BrokerFollowupTask, fu_id).status == "CANCELLED"
    rem = db.query(BrokerFollowupReminder).filter(BrokerFollowupReminder.task_id == fu_id).first()
    assert rem is not None and rem.delivery_status == "cancelled"
    deal_evt = (
        db.query(BrokerAutomationEvent)
        .filter(BrokerAutomationEvent.event_type == "transaction.confirmed", BrokerAutomationEvent.offer_id == offer.id)
        .first()
    )
    assert deal_evt is not None and deal_evt.handler_role == "owner"

    # Payload spoofing guard: broker_id/handler_role="owner" in payload is overridden by DB truth
    spoof_evt = BrokerEventDispatcher.dispatch(
        db,
        {
            "event_type": "lead.followup.due",
            "idempotency_key": "spoof-guard-1",
            "property_id": d["prop_owner"].id,
            "payload": {"property_id": d["prop_owner"].id, "handler_role": "broker"},
        },
        actor_user=None,
    ).event
    assert spoof_evt.handler_role == "owner"
    assert spoof_evt.broker_id is None
    assert spoof_evt.payload_json["handler_role"] == "owner"

    # Non-owner / manager / tenant / broker RBAC denials + cross-owner isolation
    for bad_user in (d["manager"], d["buyer_1"], d["broker_a"]):
        assert client.get("/api/v1/owner/followups", headers=_hdr(bad_user)).status_code == 403
    r_other_list = client.get("/api/v1/owner/followups", headers=_hdr(d["other_owner"]))
    assert r_other_list.status_code == 200
    assert r_other_list.json()["total"] == 0
    assert client.post(
        f"/api/v1/owner/followups/{fu_id}/complete",
        headers=_hdr(d["other_owner"]),
    ).status_code == 403
    assert client.post(
        f"/api/v1/owner/listings/{d['listing_broker'].id}/ai-optimize",
        headers=_hdr(d["owner"]),
    ).status_code == 403
    assert client.post(
        f"/api/v1/owner/listings/{d['listing_other'].id}/ai-optimize",
        headers=_hdr(d["owner"]),
    ).status_code == 403


def test_replacing_active_broker_auto_ends_previous_without_conflict(u_ctx):
    """Assigning a second broker replaces the first cleanly under property lock (no 409 conflict)."""
    client: TestClient = u_ctx["client"]
    db: Session = u_ctx["db"]
    d = _seed(db)

    # prop_broker starts with broker_a active; create open followup + viewing under broker_a
    r_fu = client.post(
        "/api/v1/broker/followups",
        headers=_hdr(d["broker_a"]),
        json={
            "property_id": d["prop_broker"].id,
            "title": "Follow up before replacement",
            "client_reference": "user-99",
        },
    )
    assert r_fu.status_code == 201
    fu_id = r_fu.json()["id"]

    # Owner assigns broker_b directly via POST /api/v1/properties/{id}/broker-assignments
    r_rep = client.post(
        f"/api/v1/properties/{d['prop_broker'].id}/broker-assignments",
        headers=_hdr(d["owner"]),
        json={"broker_id": d["broker_b"].id, "mandate_notes": "Switching broker"},
    )
    assert r_rep.status_code == 201, r_rep.text

    db.expire_all()
    prev_ba = db.get(BrokerAssignment, d["ba_broker"].id)
    assert prev_ba.status == "ended"

    ctx = resolve_marketplace_handler(db, d["prop_broker"].id)
    assert ctx.handler_role == "broker"
    assert ctx.broker_id == d["broker_b"].id

    # Open follow-up transferred cleanly to broker_b; broker_a is now blocked (403)
    fu = db.get(BrokerFollowupTask, fu_id)
    assert fu.handler_role == "broker"
    assert fu.broker_id == d["broker_b"].id
    assert client.post(f"/api/v1/broker/followups/{fu_id}/complete", headers=_hdr(d["broker_a"])).status_code == 403
    assert client.post(f"/api/v1/broker/followups/{fu_id}/complete", headers=_hdr(d["broker_b"])).status_code == 200

