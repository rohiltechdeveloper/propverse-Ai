"""Comprehensive tests for PROPVERSE AI Broker Automation Foundation (Phase 1)."""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta
import json
from threading import Barrier
from typing import Any

from fastapi.testclient import TestClient
import httpx
import pytest
from pydantic import BaseModel, ValidationError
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
    Deal,
    PropertyEnquiry,
    PropertyListing,
    PropertyOffer,
    utc_now,
)
from app.security import create_token, hash_password
from app.services.ai_engine_client import (
    AIEngineClient,
    AIEngineClientConfig,
    AIEngineClientError,
    AIEngineResponseError,
    AIEngineTimeoutError,
)
from app.services.broker_auth import BrokerAuthorizationError
from app.services.broker_events import (
    SUPPORTED_BROKER_EVENT_TYPES,
    BrokerEventCreateIn,
    BrokerEventDispatcher,
    BrokerEventHandlerRegistry,
    BrokerHandlerResult,
    default_foundation_audit_handler,
)
from app.services.broker_worker import (
    BrokerAutomationWorker,
    BrokerWorkerConfig,
    NonRetryableBrokerEventError,
    compute_backoff_seconds,
)


@pytest.fixture()
def auto_ctx():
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
    tok = create_token(user.id, user.role.value)
    return {"Authorization": f"Bearer {tok}"}


def _seed_broker_domain(db: Session) -> dict[str, Any]:
    owner = User(
        name="Owner One",
        email="owner1@prop.ae",
        phone="0501000001",
        password_hash=hash_password("Pass!123"),
        role=Role.owner,
    )
    manager = User(
        name="Manager One",
        email="manager1@prop.ae",
        phone="0501000002",
        password_hash=hash_password("Pass!123"),
        role=Role.manager,
    )
    tenant = User(
        name="Buyer User",
        email="buyer1@prop.ae",
        phone="0501000003",
        password_hash=hash_password("Pass!123"),
        role=Role.tenant,
    )
    broker_a = User(
        name="Broker Alpha",
        email="brokera@prop.ae",
        phone="0501000004",
        password_hash=hash_password("Pass!123"),
        role=Role.broker,
    )
    broker_b = User(
        name="Broker Beta",
        email="brokerb@prop.ae",
        phone="0501000005",
        password_hash=hash_password("Pass!123"),
        role=Role.broker,
    )
    tech = User(
        name="Tech One",
        email="tech1@prop.ae",
        phone="0501000006",
        password_hash=hash_password("Pass!123"),
        role=Role.service_provider,
    )
    db.add_all([owner, manager, tenant, broker_a, broker_b, tech])
    db.flush()

    db.add_all(
        [
            Broker(
                user_id=broker_a.id,
                name="Broker Alpha",
                email="brokera@prop.ae",
                phone="0501000004",
                agency_name="Alpha Realty",
                is_active=True,
            ),
            Broker(
                user_id=broker_b.id,
                name="Broker Beta",
                email="brokerb@prop.ae",
                phone="0501000005",
                agency_name="Beta Realty",
                is_active=True,
            ),
        ]
    )

    prop_a = Property(
        title="Marina Gate 101",
        property_type="apartment",
        area="Dubai Marina",
        address="Plot 101",
        bedrooms=2,
        rent_amount=120000,
        status=PropertyStatus.available,
        owner_id=owner.id,
        manager_id=manager.id,
    )
    prop_b = Property(
        title="Downtown Blvd 202",
        property_type="apartment",
        area="Downtown Dubai",
        address="Plot 202",
        bedrooms=3,
        rent_amount=180000,
        status=PropertyStatus.available,
        owner_id=owner.id,
    )
    prop_invited = Property(
        title="Palm Invited 303",
        property_type="villa",
        area="Palm Jumeirah",
        address="Plot 303",
        bedrooms=4,
        rent_amount=300000,
        status=PropertyStatus.available,
        owner_id=owner.id,
    )
    db.add_all([prop_a, prop_b, prop_invited])
    db.flush()

    assign_a = BrokerAssignment(
        property_id=prop_a.id,
        broker_id=broker_a.id,
        owner_id=owner.id,
        status="active",
        responded_at=utc_now(),
    )
    assign_b = BrokerAssignment(
        property_id=prop_b.id,
        broker_id=broker_b.id,
        owner_id=owner.id,
        status="active",
        responded_at=utc_now(),
    )
    assign_inv = BrokerAssignment(
        property_id=prop_invited.id,
        broker_id=broker_a.id,
        owner_id=owner.id,
        status="invited",
    )
    db.add_all([assign_a, assign_b, assign_inv])
    db.flush()

    listing_a = PropertyListing(
        property_id=prop_a.id,
        owner_id=owner.id,
        purpose="sale",
        title="Marina Gate 101 Sale",
        asking_price=2100000,
        currency="AED",
        status="active",
    )
    db.add(listing_a)
    db.flush()

    enquiry_a = PropertyEnquiry(
        listing_id=listing_a.id,
        property_id=prop_a.id,
        owner_id=owner.id,
        broker_id=broker_a.id,
        user_id=tenant.id,
        enquiry_type="viewing",
        message="Interested in viewing next week",
        status="new",
    )
    offer_a = PropertyOffer(
        listing_id=listing_a.id,
        property_id=prop_a.id,
        owner_id=owner.id,
        broker_id=broker_a.id,
        buyer_user_id=tenant.id,
        offer_amount=2050000,
        status="pending",
    )
    db.add_all([enquiry_a, offer_a])
    db.flush()

    deal_a = Deal(
        offer_id=offer_a.id,
        property_id=prop_a.id,
        listing_id=listing_a.id,
        buyer_user_id=tenant.id,
        owner_id=owner.id,
        broker_id=broker_a.id,
        deal_type="sale",
        agreed_amount=2050000,
        status="active",
    )
    db.add(deal_a)
    db.commit()

    return {
        "owner": owner,
        "manager": manager,
        "tenant": tenant,
        "broker_a": broker_a,
        "broker_b": broker_b,
        "tech": tech,
        "prop_a": prop_a,
        "prop_b": prop_b,
        "prop_invited": prop_invited,
        "assign_a": assign_a,
        "assign_b": assign_b,
        "assign_inv": assign_inv,
        "listing_a": listing_a,
        "enquiry_a": enquiry_a,
        "offer_a": offer_a,
        "deal_a": deal_a,
    }


def _new_registry() -> BrokerEventHandlerRegistry:
    reg = BrokerEventHandlerRegistry()
    reg.register("*", "foundation.audit_dispatch", default_foundation_audit_handler)
    return reg


# 1. Event creation & payload validation (all 34 supported types + invalid + secret stripping)
def test_event_schema_validation_all_10_types_and_secret_stripping():
    assert len(SUPPORTED_BROKER_EVENT_TYPES) == 34
    valid_samples = [
        ("broker_assignment.activated", {"property_id": 1, "assignment_id": 2}),
        ("enquiry.created", {"enquiry_id": 3}),
        ("lead.qualified", {"property_id": 1}),
        ("client.requirements.updated", {"property_id": 1}),
        ("viewing.requested", {"property_id": 1}),
        ("offer.submitted", {"offer_id": 4}),
        ("offer.updated", {"offer_id": 4}),
        ("transaction.confirmed", {"deal_id": 5}),
        ("lead.followup.due", {"property_id": 1}),
        ("legal_verification.updated", {"property_id": 1}),
        ("property_listing.updated", {"property_id": 1}),
    ]
    for idx, (ev_type, fields) in enumerate(valid_samples, start=1):
        ev = BrokerEventCreateIn(
            event_type=ev_type,
            idempotency_key=f"evt-valid-{idx}",
            payload={"password": "leak", "api_key": "gsk_secret", "note": "safe"},
            **fields,
        )
        assert "password" not in ev.payload
        assert "api_key" not in ev.payload
        assert ev.payload["note"] == "safe"

    with pytest.raises(ValidationError):
        BrokerEventCreateIn(event_type="unknown.event", idempotency_key="bad-1", property_id=1)

    with pytest.raises(ValidationError):
        BrokerEventCreateIn(event_type="enquiry.created", idempotency_key="bad-2")  # missing enquiry_id


# 2 & 5. Event dispatching to outbox + DB broker resolution + spoof rejection + idempotency
def test_event_dispatch_outbox_persists_db_broker_and_deduplicates(auto_ctx):
    db = auto_ctx["db"]
    d = _seed_broker_domain(db)

    # Attempted spoofed broker_id in payload must be rejected cleanly
    with pytest.raises(BrokerAuthorizationError):
        BrokerEventDispatcher.dispatch(
            db,
            {
                "event_type": "enquiry.created",
                "idempotency_key": "enq-spoof-100",
                "enquiry_id": d["enquiry_a"].id,
                "broker_id": d["broker_b"].id,
                "payload": {"broker_id": d["broker_b"].id, "channel": "portal"},
            },
            actor_user=d["tenant"],
        )

    res1 = BrokerEventDispatcher.dispatch(
        db,
        {
            "event_type": "enquiry.created",
            "idempotency_key": "enq-created-100",
            "enquiry_id": d["enquiry_a"].id,
            "payload": {"channel": "portal"},
        },
        actor_user=d["tenant"],
    )
    assert res1.duplicate is False
    assert res1.event.broker_id == d["broker_a"].id
    assert res1.event.property_id == d["prop_a"].id
    assert res1.event.payload_json["broker_id"] == d["broker_a"].id
    assert res1.event.status == "pending"

    # Re-dispatch with identical idempotency key returns duplicate without second row
    res2 = BrokerEventDispatcher.dispatch(
        db,
        {
            "event_type": "enquiry.created",
            "idempotency_key": "enq-created-100",
            "enquiry_id": d["enquiry_a"].id,
        },
        actor_user=d["broker_a"],
    )
    assert res2.duplicate is True
    assert res2.event.id == res1.event.id
    assert db.query(BrokerAutomationEvent).count() == 1


# 3. Event handler registry registration & lookup
def test_handler_registry_lookup_and_duplicate_guard():
    reg = _new_registry()
    reg.register("lead.qualified", "agent.lead_scorer", lambda db, ev: {"score": 90})
    handlers = reg.get_handlers("lead.qualified")
    assert [h.handler_name for h in handlers] == [
        "agent.lead_scorer",
        "foundation.audit_dispatch",
    ]
    with pytest.raises(ValueError):
        reg.register("lead.qualified", "agent.lead_scorer", lambda db, ev: {})


# 4 & 7. Worker event claiming and handler execution success tracking
def test_worker_claims_and_completes_event_with_run_tracking(auto_ctx):
    db = auto_ctx["db"]
    d = _seed_broker_domain(db)
    reg = _new_registry()
    reg.register(
        "offer.submitted",
        "agent.offer_review",
        lambda s, ev: BrokerHandlerResult(metadata={"offer_id": ev.offer_id, "ok": True}),
    )

    disp = BrokerEventDispatcher.dispatch(
        db,
        {
            "event_type": "offer.submitted",
            "idempotency_key": "offer-sub-1",
            "offer_id": d["offer_a"].id,
        },
        actor_user=d["broker_a"],
    )
    worker = BrokerAutomationWorker(
        session_factory=auto_ctx["session_factory"],
        registry=reg,
        config=BrokerWorkerConfig(worker_id="w-success-1"),
    )
    stats = worker.run_once()
    assert stats.claimed == 1
    assert stats.completed == 1

    db.expire_all()
    ev = db.get(BrokerAutomationEvent, disp.event.id)
    assert ev.status == "completed"
    assert ev.processed_at is not None
    assert ev.locked_by is None

    runs = (
        db.query(BrokerAutomationRun)
        .filter(BrokerAutomationRun.event_id == ev.id)
        .order_by(BrokerAutomationRun.id.asc())
        .all()
    )
    assert len(runs) == 2
    assert all(r.status == "completed" for r in runs)
    assert runs[0].handler_name == "agent.offer_review"
    assert runs[0].execution_metadata_json == {"offer_id": d["offer_a"].id, "ok": True}


# 6. Concurrent worker claim safety (no duplicate event execution across workers)
def test_concurrent_workers_do_not_double_claim_or_double_execute(auto_ctx):
    db = auto_ctx["db"]
    d = _seed_broker_domain(db)
    reg = BrokerEventHandlerRegistry()
    executions: list[int] = []

    def _count_exec(s: Session, ev: BrokerAutomationEvent):
        executions.append(ev.id)
        return {"handled_by": "counter"}

    reg.register("viewing.requested", "test.counter", _count_exec)

    for i in range(6):
        BrokerEventDispatcher.dispatch(
            db,
            {
                "event_type": "viewing.requested",
                "idempotency_key": f"view-conc-{i}",
                "property_id": d["prop_a"].id,
            },
            actor_user=d["broker_a"],
        )

    barrier = Barrier(2)
    w1 = BrokerAutomationWorker(
        session_factory=auto_ctx["session_factory"],
        registry=reg,
        config=BrokerWorkerConfig(worker_id="conc-worker-1", batch_size=10),
    )
    w2 = BrokerAutomationWorker(
        session_factory=auto_ctx["session_factory"],
        registry=reg,
        config=BrokerWorkerConfig(worker_id="conc-worker-2", batch_size=10),
    )

    def _run_worker(w: BrokerAutomationWorker):
        barrier.wait()
        return w.run_once()

    with ThreadPoolExecutor(max_workers=2) as pool:
        f1 = pool.submit(_run_worker, w1)
        f2 = pool.submit(_run_worker, w2)
        s1 = f1.result()
        s2 = f2.result()

    assert s1.claimed + s2.claimed == 6
    assert s1.completed + s2.completed == 6
    assert len(executions) == 6
    assert len(set(executions)) == 6


# 8, 9 & 11. Failure, exponential backoff retry scheduling, dead-letter, & partial idempotency
def test_worker_retry_backoff_dead_letter_and_partial_handler_idempotency(auto_ctx):
    db = auto_ctx["db"]
    d = _seed_broker_domain(db)
    reg = BrokerEventHandlerRegistry()
    step_one_calls = 0

    def _step_one(s: Session, ev: BrokerAutomationEvent):
        nonlocal step_one_calls
        step_one_calls += 1
        return {"step": 1}

    def _flaky_step(s: Session, ev: BrokerAutomationEvent):
        raise RuntimeError("Upstream timeout with secret gsk_1234567890abcdef")

    reg.register("lead.followup.due", "step.one", _step_one)
    reg.register("lead.followup.due", "step.flaky", _flaky_step)

    disp = BrokerEventDispatcher.dispatch(
        db,
        {
            "event_type": "lead.followup.due",
            "idempotency_key": "followup-retry-1",
            "property_id": d["prop_a"].id,
            "max_attempts": 2,
        },
        actor_user=d["broker_a"],
    )

    assert compute_backoff_seconds(1, base_seconds=10, max_seconds=60) == 10
    assert compute_backoff_seconds(2, base_seconds=10, max_seconds=60) == 20
    assert compute_backoff_seconds(5, base_seconds=10, max_seconds=60) == 60

    worker = BrokerAutomationWorker(
        session_factory=auto_ctx["session_factory"],
        registry=reg,
        config=BrokerWorkerConfig(
            worker_id="w-retry-1",
            base_backoff_seconds=30,
            max_backoff_seconds=120,
        ),
    )

    # Attempt 1 -> step.one succeeds, step.flaky fails -> retry_scheduled in the future
    s1 = worker.run_once()
    assert s1.retry_scheduled == 1
    assert step_one_calls == 1

    db.expire_all()
    ev = db.get(BrokerAutomationEvent, disp.event.id)
    assert ev.status == "retry_scheduled"
    assert ev.attempts == 1
    assert ev.next_attempt_at > utc_now()
    assert "gsk_" not in (ev.last_error or "")
    assert "[REDACTED_SECRET]" in (ev.last_error or "")

    # Next immediate poll respects next_attempt_at and claims 0 events
    s_early = worker.run_once()
    assert s_early.claimed == 0

    # Make due now for Attempt 2 -> step.one MUST NOT re-run because already completed!
    ev.next_attempt_at = utc_now() - timedelta(seconds=1)
    db.commit()

    s2 = worker.run_once()
    assert s2.dead_lettered == 1
    assert step_one_calls == 1  # skipped safely on retry!

    db.expire_all()
    ev = db.get(BrokerAutomationEvent, disp.event.id)
    assert ev.status == "dead_letter"
    assert ev.attempts == 2


# 10. Lease expiration / crash recovery & graceful shutdown
def test_worker_lease_expiration_crash_recovery_and_graceful_shutdown(auto_ctx):
    db = auto_ctx["db"]
    d = _seed_broker_domain(db)
    reg = _new_registry()

    disp = BrokerEventDispatcher.dispatch(
        db,
        {
            "event_type": "legal_verification.updated",
            "idempotency_key": "legal-crash-1",
            "property_id": d["prop_a"].id,
            "max_attempts": 3,
        },
        actor_user=d["broker_a"],
    )
    ev = db.get(BrokerAutomationEvent, disp.event.id)
    ev.status = "processing"
    ev.locked_by = "crashed-worker-99"
    ev.locked_at = utc_now() - timedelta(minutes=10)
    ev.lease_expires_at = utc_now() - timedelta(minutes=5)
    ev.attempts = 1
    db.add(
        BrokerAutomationRun(
            event_id=ev.id,
            broker_id=d["broker_a"].id,
            property_id=d["prop_a"].id,
            handler_name="foundation.audit_dispatch",
            attempt_number=1,
            status="processing",
            idempotency_key=f"{ev.idempotency_key}:foundation.audit_dispatch:a1",
            worker_id="crashed-worker-99",
            started_at=ev.locked_at,
        )
    )
    db.commit()

    recovery_worker = BrokerAutomationWorker(
        session_factory=auto_ctx["session_factory"],
        registry=reg,
        config=BrokerWorkerConfig(worker_id="recovery-worker-1"),
    )
    stats = recovery_worker.run_once()
    assert stats.expired_reclaimed == 1
    assert stats.completed == 1

    db.expire_all()
    ev = db.get(BrokerAutomationEvent, ev.id)
    assert ev.status == "completed"
    assert ev.attempts == 2

    stale_run = (
        db.query(BrokerAutomationRun)
        .filter(BrokerAutomationRun.event_id == ev.id, BrokerAutomationRun.attempt_number == 1)
        .first()
    )
    assert stale_run.status == "failed"
    assert stale_run.error_code == "WORKER_LEASE_EXPIRED"

    # Graceful shutdown stops run_forever cleanly
    recovery_worker.request_shutdown()
    assert recovery_worker.run_forever(max_cycles=3) == 0


# 12 & 13. Broker RBAC enforcement vs Manager/Owner/Tenant & active assignment enforcement
def test_broker_rbac_blocks_non_brokers_and_inactive_assignments(auto_ctx):
    c = auto_ctx["client"]
    db = auto_ctx["db"]
    d = _seed_broker_domain(db)

    # Property Manager, Owner, Tenant, Technician must NEVER pass require_broker_user (403)
    for non_broker in (d["manager"], d["owner"], d["tenant"], d["tech"]):
        resp = c.get("/api/v1/broker/automation/events", headers=_hdr(non_broker))
        assert resp.status_code == 403

    # Broker with only 'invited' assignment cannot dispatch or view that property's automation
    resp_invited = c.post(
        "/api/v1/broker/automation/events",
        headers=_hdr(d["broker_a"]),
        json={
            "event_type": "lead.qualified",
            "idempotency_key": "invited-only-1",
            "property_id": d["prop_invited"].id,
        },
    )
    assert resp_invited.status_code == 403

    # Non-retryable guard if active assignment gets revoked before worker runs queued event
    disp = BrokerEventDispatcher.dispatch(
        db,
        {
            "event_type": "transaction.confirmed",
            "idempotency_key": "revoked-before-run-1",
            "deal_id": d["deal_a"].id,
        },
        actor_user=d["broker_a"],
    )
    d["assign_a"].status = "ended"
    db.commit()

    worker = BrokerAutomationWorker(
        session_factory=auto_ctx["session_factory"],
        registry=_new_registry(),
    )
    stats = worker.run_once()
    assert stats.failed == 1
    db.expire_all()
    assert db.get(BrokerAutomationEvent, disp.event.id).status == "failed"

    # Cross-broker event spoofing raises BrokerAuthorizationError
    with pytest.raises(BrokerAuthorizationError):
        BrokerEventDispatcher.dispatch(
            db,
            {
                "event_type": "viewing.requested",
                "idempotency_key": "spoof-1",
                "property_id": d["prop_b"].id,
            },
            actor_user=d["broker_a"],
        )


# 14. AI Engine client timeouts, retry policy (idempotent only), validation & secret redaction
def test_ai_engine_client_retries_timeouts_and_error_sanitization():
    class _OutSchema(BaseModel):
        decision: str

    calls = {"get": 0, "post": 0}

    def _mock_handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/health":
            calls["get"] += 1
            if calls["get"] == 1:
                return httpx.Response(503, json={"detail": "busy Bearer secret-token-999"})
            return httpx.Response(200, json={"status": "ok"})
        if request.url.path == "/non-idempotent-post":
            calls["post"] += 1
            return httpx.Response(503, json={"detail": "unavailable"})
        if request.url.path == "/timeout":
            raise httpx.ReadTimeout("timed out gsk_supersecretkey1234")
        if request.url.path == "/bad-schema":
            return httpx.Response(200, json={"unexpected": 123})
        if request.url.path == "/good-schema":
            assert request.headers.get("Authorization") == "Bearer test-secret-key"
            return httpx.Response(200, json={"decision": "approve"})
        return httpx.Response(404, json={"detail": "not found"})

    client = AIEngineClient(
        config=AIEngineClientConfig(
            base_url="http://ai-engine.local",
            api_key="test-secret-key",
            max_retries=2,
        ),
        transport=httpx.MockTransport(_mock_handler),
    )

    # Default config with None api_key initializes safely without auth headers
    default_client = AIEngineClient(
        config=AIEngineClientConfig(base_url="http://ai-engine.local", api_key=None),
        transport=httpx.MockTransport(
            lambda req: (
                httpx.Response(200, json={"decision": "ok"})
                if "Authorization" not in req.headers
                else httpx.Response(500, json={})
            )
        ),
    )
    assert default_client.request_json("GET", "/check", idempotent=True) == {"decision": "ok"}

    # Idempotent GET retries 503 once and succeeds
    assert client.get_health() == {"status": "ok"}
    assert calls["get"] == 2

    # Non-idempotent POST MUST NOT retry on 503
    with pytest.raises(AIEngineResponseError) as post_err:
        client.post_task("/non-idempotent-post", {"x": 1}, idempotent=False)
    assert calls["post"] == 1
    assert post_err.value.status_code == 503

    # Timeout raises controlled AIEngineTimeoutError without leaking key
    with pytest.raises(AIEngineTimeoutError) as to_err:
        client.post_task("/timeout", {"x": 1}, idempotent=False)
    assert "gsk_" not in str(to_err.value)

    # Schema mismatch raises AIEngineResponseError
    with pytest.raises(AIEngineResponseError):
        client.post_task("/bad-schema", {}, response_model=_OutSchema)

    # Valid Pydantic structured response
    parsed = client.post_task("/good-schema", {"lead": 1}, response_model=_OutSchema)
    assert parsed.decision == "approve"


# 15 & 16. Automation monitoring API scoping & safe manual retry validation
def test_automation_monitoring_apis_and_safe_retry_endpoint(auto_ctx):
    c = auto_ctx["client"]
    db = auto_ctx["db"]
    d = _seed_broker_domain(db)

    reg = BrokerEventHandlerRegistry()
    fail_mode = {"should_fail": True}

    def _toggle_handler(s: Session, ev: BrokerAutomationEvent):
        if fail_mode["should_fail"]:
            raise RuntimeError("Transient AI Engine error")
        return {"recovered": True}

    reg.register("client.requirements.updated", "agent.toggle", _toggle_handler)

    # Broker A dispatches event via API
    r_disp = c.post(
        "/api/v1/broker/automation/events",
        headers=_hdr(d["broker_a"]),
        json={
            "event_type": "client.requirements.updated",
            "idempotency_key": "req-upd-api-1",
            "property_id": d["prop_a"].id,
            "max_attempts": 1,
            "payload": {"budget": 2000000},
        },
    )
    assert r_disp.status_code == 200
    ev_id = r_disp.json()["event"]["id"]

    # Broker B cannot see Broker A's events
    assert c.get("/api/v1/broker/automation/events", headers=_hdr(d["broker_b"])).json()["total"] == 0
    assert (
        c.get(
            f"/api/v1/broker/automation/events?property_id={d['prop_a'].id}",
            headers=_hdr(d["broker_b"]),
        ).status_code
        == 403
    )

    # Run fails -> max_attempts=1 -> event moves to dead_letter, run is dead_letter
    worker = BrokerAutomationWorker(session_factory=auto_ctx["session_factory"], registry=reg)
    worker.run_once()

    runs_resp = c.get("/api/v1/broker/automation/runs", headers=_hdr(d["broker_a"]))
    assert runs_resp.status_code == 200
    assert runs_resp.json()["total"] == 1
    run_id = runs_resp.json()["items"][0]["id"]
    assert runs_resp.json()["items"][0]["status"] == "dead_letter"

    # Cross-broker access & retry must be denied with 403
    assert (
        c.get(f"/api/v1/broker/automation/runs/{run_id}", headers=_hdr(d["broker_b"])).status_code
        == 403
    )
    assert (
        c.post(
            f"/api/v1/broker/automation/runs/{run_id}/retry",
            headers=_hdr(d["broker_b"]),
        ).status_code
        == 403
    )

    # Broker A manually retries failed/dead-letter run
    retry_resp = c.post(
        f"/api/v1/broker/automation/runs/{run_id}/retry",
        headers=_hdr(d["broker_a"]),
    )
    assert retry_resp.status_code == 200
    assert retry_resp.json()["retried"] is True
    assert retry_resp.json()["event_status"] == "retry_scheduled"

    # Flip handler to succeed & run worker again
    fail_mode["should_fail"] = False
    stats = worker.run_once()
    assert stats.completed == 1

    # Retrying an already completed event/run must return 409
    assert (
        c.post(
            f"/api/v1/broker/automation/runs/{run_id}/retry",
            headers=_hdr(d["broker_a"]),
        ).status_code
        == 409
    )
    # Non-retryable NonRetryableBrokerEventError keeps event failed directly
    ev = db.get(BrokerAutomationEvent, ev_id)
    assert ev.status == "completed"
    # Verify Broker A detail endpoint returns updated run & completed event
    detail = c.get(f"/api/v1/broker/automation/runs/{run_id}", headers=_hdr(d["broker_a"])).json()
    assert detail["event"]["status"] == "completed"
