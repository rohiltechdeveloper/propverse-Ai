"""Comprehensive End-to-End Tests for Phase 7 (Deal Intelligence) & Phase 8 (Transaction Coordination)."""

from __future__ import annotations

import base64
from datetime import date, timedelta
import json
from pathlib import Path

from fastapi.testclient import TestClient
import httpx
import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.database import Base, get_db
from app.main import app
from app.models import Property, PropertyStatus, Role, User
from app.owner_manager_models import (
    Broker,
    BrokerAssignment,
    LangGraphCheckpoint,
    Notification,
    PropertyListing,
    PropertyOffer,
    TenantOccupancy,
    utc_now,
)
from app.security import create_token, hash_password
from app.services.ai_discovery_service import _ensure_propverse_ai_on_path
from app.services.ai_engine_client import AIEngineClient, AIEngineClientConfig
from app.services.marketplace_ai_service import set_marketplace_ai_client_factory
from app.services.transaction_workflows import get_transaction_checkpoint_state
from app.services.transaction_upi_service import process_due_payment_reminders
from app.transaction_models import (
    DealNegotiationInsight,
    DealOfferAnalysis,
    DealOfferComparison,
    PropertyTransaction,
    TransactionPaymentAuditLog,
    TransactionPaymentReminder,
)

_ensure_propverse_ai_on_path()
from ai_http_server import dispatch_http_agent_request  # noqa: E402


def _make_deal_ai_client() -> AIEngineClient:
    def _handler(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content.decode("utf-8")) if request.content else {}
        body["use_mock"] = True
        code, resp_json = dispatch_http_agent_request(request.url.path, body)
        return httpx.Response(code, json=resp_json)

    return AIEngineClient(
        config=AIEngineClientConfig(base_url="http://127.0.0.1:8001", api_key="test-key", max_retries=0),
        transport=httpx.MockTransport(_handler),
    )


@pytest.fixture()
def p78_ctx(tmp_path: Path, monkeypatch):
    monkeypatch.setenv("PROPVERSE_UPLOADS_DIR", str(tmp_path / "tx_uploads"))
    engine = create_engine(
        "sqlite:///:memory:",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    TestingSession = sessionmaker(bind=engine, autoflush=False, autocommit=False)
    Base.metadata.create_all(bind=engine)
    db = TestingSession()
    set_marketplace_ai_client_factory(_make_deal_ai_client)

    def _override_db():
        yield db

    app.dependency_overrides[get_db] = _override_db
    with TestClient(app) as client:
        yield {"client": client, "db": db, "engine": engine}

    set_marketplace_ai_client_factory(None)
    app.dependency_overrides.clear()
    db.close()
    Base.metadata.drop_all(bind=engine)
    engine.dispose()


def _hdr(user: User) -> dict[str, str]:
    return {"Authorization": f"Bearer {create_token(user.id, user.role.value)}"}


def _seed_users_and_properties(db):
    owner = User(name="Owner P78", email="owner78@prop.ae", phone="+919800000001", password_hash=hash_password("Pass!123"), role=Role.owner)
    other_owner = User(name="Other Owner", email="other78@prop.ae", phone="+919800000002", password_hash=hash_password("Pass!123"), role=Role.owner)
    broker = User(name="Broker P78", email="broker78@prop.ae", phone="+919800000003", password_hash=hash_password("Pass!123"), role=Role.broker)
    buyer_1 = User(name="Buyer 1", email="buyer1_78@prop.ae", phone="+919800000004", password_hash=hash_password("Pass!123"), role=Role.tenant)
    buyer_2 = User(name="Buyer 2", email="buyer2_78@prop.ae", phone="+919800000005", password_hash=hash_password("Pass!123"), role=Role.tenant)
    manager = User(name="Manager P78", email="mgr78@prop.ae", phone="+919800000006", password_hash=hash_password("Pass!123"), role=Role.manager)
    db.add_all([owner, other_owner, broker, buyer_1, buyer_2, manager])
    db.flush()
    db.add(Broker(user_id=broker.id, name=broker.name, email=broker.email, is_active=True))

    prop_sale = Property(
        title="Bandra Sky Residence",
        property_type="apartment",
        area="Bandra West",
        bedrooms=3,
        sale_price=25000000,
        listing_type="sale",
        currency="INR",
        status=PropertyStatus.available,
        owner_id=owner.id,
        is_published=True,
    )
    prop_rent = Property(
        title="Indiranagar Villa",
        property_type="villa",
        area="Indiranagar",
        bedrooms=3,
        rent_amount=85000,
        listing_type="rent",
        currency="INR",
        status=PropertyStatus.available,
        owner_id=owner.id,
        is_published=True,
    )
    db.add_all([prop_sale, prop_rent])
    db.flush()

    list_sale = PropertyListing(property_id=prop_sale.id, owner_id=owner.id, purpose="sale", status="active", title="Bandra 3BHK", asking_price=25000000, currency="INR", published_at=utc_now())
    list_rent = PropertyListing(property_id=prop_rent.id, owner_id=owner.id, purpose="rent", status="active", title="Indiranagar 3BHK", asking_price=85000, currency="INR", published_at=utc_now())
    db.add_all([list_sale, list_rent])
    db.flush()

    # Sale is Broker-managed; Rent is Owner-direct (no active BrokerAssignment on prop_rent)
    ba_sale = BrokerAssignment(property_id=prop_sale.id, listing_id=list_sale.id, owner_id=owner.id, broker_id=broker.id, status="active")
    db.add(ba_sale)
    db.flush()

    off_s1 = PropertyOffer(listing_id=list_sale.id, property_id=prop_sale.id, owner_id=owner.id, broker_id=broker.id, buyer_user_id=buyer_1.id, offer_amount=24000000, message="Ready to proceed", status="pending")
    off_s2 = PropertyOffer(listing_id=list_sale.id, property_id=prop_sale.id, owner_id=owner.id, broker_id=broker.id, buyer_user_id=buyer_2.id, offer_amount=24500000, message="Need mortgage loan", status="pending")
    off_r1 = PropertyOffer(listing_id=list_rent.id, property_id=prop_rent.id, owner_id=owner.id, broker_id=None, buyer_user_id=buyer_1.id, offer_amount=82000, message="Family move-in", status="pending")
    db.add_all([off_s1, off_s2, off_r1])
    db.commit()

    return {
        "owner": owner,
        "other_owner": other_owner,
        "broker": broker,
        "buyer_1": buyer_1,
        "buyer_2": buyer_2,
        "manager": manager,
        "prop_sale": prop_sale,
        "prop_rent": prop_rent,
        "off_s1": off_s1,
        "off_s2": off_s2,
        "off_r1": off_r1,
    }


def _minimal_pdf_bytes() -> bytes:
    import pymupdf

    doc = pymupdf.open()
    page = doc.new_page()
    page.insert_text((72, 72), "PROPVERSE AI Phase 8 Sale Agreement Draft")
    return doc.tobytes()


def test_phase7_deal_intelligence_persistence_invalidation_and_rbac(p78_ctx):
    c: TestClient = p78_ctx["client"]
    db = p78_ctx["db"]
    d = _seed_users_and_properties(db)

    # 1. Owner analyzes off_s1
    r_ana = c.get(f"/api/v1/owner/offers/{d['off_s1'].id}/intelligence", headers=_hdr(d["owner"]))
    assert r_ana.status_code == 200, r_ana.text
    ana1 = r_ana.json()
    assert ana1["analysis_version"] == 1
    assert ana1["result"]["can_auto_accept"] is False

    # Same fingerprint returns cached v1 without extra DB row
    r_cached = c.get(f"/api/v1/owner/offers/{d['off_s1'].id}/intelligence", headers=_hdr(d["owner"]))
    assert r_cached.json()["analysis_version"] == 1
    assert db.query(DealOfferAnalysis).filter_by(offer_id=d["off_s1"].id).count() == 1

    # Offer terms change -> invalidates v1 and creates v2
    d["off_s1"].offer_amount = 24800000
    db.commit()
    r_v2 = c.get(f"/api/v1/owner/offers/{d['off_s1'].id}/intelligence", headers=_hdr(d["owner"]))
    assert r_v2.json()["analysis_version"] == 2
    assert db.query(DealOfferAnalysis).filter_by(offer_id=d["off_s1"].id, analysis_version=1).first().is_stale is True

    # 2. Owner compares multiple offers -> persisted
    r_cmp = c.post(f"/api/v1/owner/properties/{d['prop_sale'].id}/offers/compare", headers=_hdr(d["owner"]))
    assert r_cmp.status_code == 200
    assert r_cmp.json()["offer_count"] == 2
    assert db.query(DealOfferComparison).count() == 1

    # 3. Broker gets assigned-property offer intelligence & negotiation insights, but blocked on unassigned prop_rent
    assert c.get(f"/api/v1/broker/properties/{d['prop_sale'].id}/offers/intelligence", headers=_hdr(d["broker"])).status_code == 200
    assert c.get(f"/api/v1/broker/properties/{d['prop_rent'].id}/offers/intelligence", headers=_hdr(d["broker"])).status_code == 403
    r_neg = c.post(f"/api/v1/broker/offers/{d['off_s1'].id}/negotiation-insights", headers=_hdr(d["broker"]))
    assert r_neg.status_code == 200
    assert r_neg.json()["result"]["binding_action_taken"] is False
    assert db.query(DealNegotiationInsight).count() == 1

    # Cross-owner & buyer blocked from Owner deal intelligence
    assert c.post(f"/api/v1/owner/properties/{d['prop_sale'].id}/offers/compare", headers=_hdr(d["other_owner"])).status_code == 403
    assert c.get(f"/api/v1/owner/offers/{d['off_s1'].id}/intelligence", headers=_hdr(d["buyer_1"])).status_code == 403


def test_phase8_sale_transaction_end_to_end_upi_docs_registration_and_langgraph(p78_ctx):
    c: TestClient = p78_ctx["client"]
    db = p78_ctx["db"]
    d = _seed_users_and_properties(db)

    # 1. Broker cannot accept offer on Owner's behalf; Owner accepts -> creates Transaction + LangGraph checkpoint
    assert c.post(f"/api/v1/owner/offers/{d['off_s1'].id}/accept", headers=_hdr(d["broker"])).status_code == 403
    r_acc = c.post(f"/api/v1/owner/offers/{d['off_s1'].id}/accept", headers=_hdr(d["owner"]), json={"comment": "Proceed"})
    assert r_acc.status_code == 200, r_acc.text
    tx = r_acc.json()["transaction"]
    tx_id = tx["id"]
    assert tx["transaction_type"] == "SALE"
    assert tx["handler_role"] == "broker"
    assert tx["broker_id"] == d["broker"].id

    # Duplicate transaction creation returns existing row idempotently
    r_dup = c.post("/api/v1/owner/transactions", headers=_hdr(d["owner"]), json={"offer_id": d["off_s1"].id})
    assert r_dup.status_code == 201
    assert r_dup.json()["id"] == tx_id and r_dup.json()["duplicate"] is True

    # Durable LangGraph checkpoint exists in lg_checkpoints
    assert db.query(LangGraphCheckpoint).filter_by(thread_id=tx["langgraph_thread_id"]).count() >= 1

    # 2. Buyer confirms participation
    r_conf = c.post(f"/api/v1/buyer/transactions/{tx_id}/confirm", headers=_hdr(d["buyer_1"]))
    assert r_conf.status_code == 200
    assert r_conf.json()["transaction_status"] == "active"

    # Other buyer cannot access transaction
    assert c.get(f"/api/v1/buyer/transactions/{tx_id}", headers=_hdr(d["buyer_2"])).status_code == 403

    # 3. Document security: Owner uploads PDF; Buyer CANNOT see/download until explicitly shared
    r_up = c.post(
        f"/api/v1/owner/transactions/{tx_id}/documents",
        headers=_hdr(d["owner"]),
        json={
            "filename": "sale_deed.pdf",
            "title": "Draft Sale Deed",
            "category": "sale_agreement",
            "content_type": "application/pdf",
            "file_base64": base64.b64encode(_minimal_pdf_bytes()).decode("ascii"),
        },
    )
    assert r_up.status_code == 201, r_up.text
    doc_id = r_up.json()["id"]

    assert c.get(f"/api/v1/buyer/transactions/{tx_id}/documents", headers=_hdr(d["buyer_1"])).json()["items"] == []
    assert c.get(f"/api/v1/buyer/documents/{doc_id}/download", headers=_hdr(d["buyer_1"])).status_code == 403
    assert c.get(f"/api/v1/broker/documents/{doc_id}/download", headers=_hdr(d["broker"])).status_code == 403

    # Owner shares explicitly with Buyer -> Buyer downloads & acknowledges
    assert c.post(f"/api/v1/owner/documents/{doc_id}/share", headers=_hdr(d["owner"]), json={"grantee_role": "buyer"}).status_code == 200
    assert c.get(f"/api/v1/buyer/documents/{doc_id}/download", headers=_hdr(d["buyer_1"])).status_code == 200
    assert c.post(f"/api/v1/buyer/documents/{doc_id}/acknowledge", headers=_hdr(d["buyer_1"]), json={"notes": "Reviewed"}).status_code == 200
    assert c.post(f"/api/v1/owner/documents/{doc_id}/review", headers=_hdr(d["owner"]), json={"status": "APPROVED"}).status_code == 200

    # 4. Agreement lifecycle: Broker prepares -> Owner approves -> Buyer acknowledges -> Signed
    r_agr = c.post(
        f"/api/v1/broker/transactions/{tx_id}/agreements",
        headers=_hdr(d["broker"]),
        json={"title": "Sale Agreement", "agreement_type": "sale_agreement", "document_id": doc_id},
    )
    assert r_agr.status_code == 201
    agr_id = r_agr.json()["id"]
    assert c.post(f"/api/v1/owner/agreements/{agr_id}/approve", headers=_hdr(d["owner"])).status_code == 200
    assert c.post(f"/api/v1/buyer/agreements/{agr_id}/acknowledge", headers=_hdr(d["buyer_1"])).status_code == 200
    assert c.post(f"/api/v1/owner/agreements/{agr_id}/sign", headers=_hdr(d["owner"]), json={"signature_provider_ref": "ESIGN-9988"}).json()["status"] == "SIGNED"

    # 5. UPI Config & Payment Schedule & QR & Partial -> Full Manual Confirmation
    assert c.put("/api/v1/owner/upi-config", headers=_hdr(d["owner"]), json={"upi_vpa": "bad_vpa", "payee_display_name": "Owner"}).status_code == 422
    assert c.put(
        "/api/v1/owner/upi-config",
        headers=_hdr(d["owner"]),
        json={"upi_vpa": "owner78@okicici", "payee_display_name": "Owner P78", "property_id": d["prop_sale"].id},
    ).status_code == 200

    due_day = date.today() + timedelta(days=1)
    r_sch = c.post(
        f"/api/v1/owner/transactions/{tx_id}/payment-schedules",
        headers=_hdr(d["owner"]),
        json={"schedule_type": "ADVANCE", "title": "Token Advance", "expected_amount": 100000, "due_date": due_day.isoformat()},
    )
    assert r_sch.status_code == 201
    pay_id = r_sch.json()["payment"]["id"]

    # Buyer views UPI URI & SVG QR & initiates (MUST NOT mark PAID)
    r_upi = c.get(f"/api/v1/buyer/payments/{pay_id}/upi-instructions", headers=_hdr(d["buyer_1"]))
    assert r_upi.status_code == 200
    assert r_upi.json()["upi_uri"].startswith("upi://pay?pa=owner78%40okicici") or r_upi.json()["upi_uri"].startswith("upi://pay?pa=owner78@okicici")
    assert c.get(f"/api/v1/buyer/payments/{pay_id}/upi-qr.svg", headers=_hdr(d["buyer_1"])).status_code == 200
    r_init = c.post(f"/api/v1/buyer/payments/{pay_id}/initiate", headers=_hdr(d["buyer_1"]), json={"utr_reference": "UTR111"})
    assert r_init.json()["status"] == "PENDING_CONFIRMATION"  # NEVER PAID automatically

    # Broker cannot confirm payment manually
    assert c.post(f"/api/v1/owner/payments/{pay_id}/confirm", headers=_hdr(d["broker"]), json={"amount_received": 40000, "utr_number": "UTR4001"}).status_code == 403

    # Owner records PARTIALLY_PAID (40k) -> outstanding = 60k
    r_part = c.post(
        f"/api/v1/owner/payments/{pay_id}/confirm",
        headers=_hdr(d["owner"]),
        json={"amount_received": 40000, "utr_number": "UTR40000"},
    )
    assert r_part.status_code == 200
    assert r_part.json()["status"] == "PARTIALLY_PAID"
    assert r_part.json()["outstanding_amount"] == 60000.0

    # Force overdue reminder processing + confirm remaining 60k -> PAID cancels pending reminders
    rems = db.query(TransactionPaymentReminder).filter_by(payment_id=pay_id, delivery_status="pending").all()
    assert len(rems) >= 1
    rems[0].next_retry_at = utc_now() - timedelta(minutes=1)
    db.commit()
    rem_stats = process_due_payment_reminders(db)
    assert rem_stats["delivered"] >= 1

    r_full = c.post(
        f"/api/v1/owner/payments/{pay_id}/confirm",
        headers=_hdr(d["owner"]),
        json={"amount_received": 60000, "utr_number": "UTR60000"},
    )
    assert r_full.json()["status"] == "PAID"
    assert r_full.json()["outstanding_amount"] == 0.0
    assert db.query(TransactionPaymentAuditLog).filter_by(payment_id=pay_id).count() >= 3

    # Sale transaction rejects rental handover (422)
    assert c.post(f"/api/v1/owner/transactions/{tx_id}/rental/onboard", headers=_hdr(d["owner"])).status_code == 422

    # 6. Registration milestones (Broker updates appointment; only Owner confirms OWNERSHIP_TRANSFER_CONFIRMED)
    assert c.patch(f"/api/v1/broker/transactions/{tx_id}/registration", headers=_hdr(d["broker"]), json={"milestone_status": "REGISTRATION_COMPLETED"}).status_code == 200
    assert c.patch(f"/api/v1/broker/transactions/{tx_id}/registration", headers=_hdr(d["broker"]), json={"milestone_status": "OWNERSHIP_TRANSFER_CONFIRMED"}).status_code == 403
    assert c.patch(f"/api/v1/owner/transactions/{tx_id}/registration", headers=_hdr(d["owner"]), json={"milestone_status": "OWNERSHIP_TRANSFER_CONFIRMED"}).status_code == 200

    # 7. Owner closes transaction -> LangGraph durable state reflects closed=True
    r_cls = c.post(f"/api/v1/owner/transactions/{tx_id}/close", headers=_hdr(d["owner"]))
    assert r_cls.status_code == 200
    assert r_cls.json()["transaction_status"] == "completed"
    cp = get_transaction_checkpoint_state(db, thread_id=tx["langgraph_thread_id"])
    assert cp is not None and cp["closed"] is True


def test_phase8_owner_direct_rental_onboarding_and_pm_handover(p78_ctx):
    c: TestClient = p78_ctx["client"]
    db = p78_ctx["db"]
    d = _seed_users_and_properties(db)

    # Accept rental offer (Owner-direct mode, no broker)
    r_acc = c.post(f"/api/v1/owner/offers/{d['off_r1'].id}/accept", headers=_hdr(d["owner"]))
    assert r_acc.status_code == 200
    tx = r_acc.json()["transaction"]
    tx_id = tx["id"]
    assert tx["transaction_type"] == "RENT"
    assert tx["handler_role"] == "owner" and tx["broker_id"] is None

    # Property Manager CANNOT access rental transaction before handover
    assert c.get(f"/api/v1/property-manager/handovers/{tx_id}", headers=_hdr(d["manager"])).status_code == 403

    # Buyer confirms; Agreement prepared & approved
    c.post(f"/api/v1/buyer/transactions/{tx_id}/confirm", headers=_hdr(d["buyer_1"]))
    agr_id = c.post(
        f"/api/v1/owner/transactions/{tx_id}/agreements",
        headers=_hdr(d["owner"]),
        json={"title": "Leave & License Agreement", "agreement_type": "rental_agreement"},
    ).json()["id"]
    c.post(f"/api/v1/owner/agreements/{agr_id}/approve", headers=_hdr(d["owner"]))
    assert c.post(f"/api/v1/buyer/agreements/{agr_id}/acknowledge", headers=_hdr(d["buyer_1"])).status_code == 200

    # Sale registration rejected on RENT transaction (422)
    assert c.patch(f"/api/v1/owner/transactions/{tx_id}/registration", headers=_hdr(d["owner"]), json={"milestone_status": "APPOINTMENT_REQUESTED"}).status_code == 422

    # Rental payment schedule (SECURITY_DEPOSIT) -> Owner confirms manually
    c.put("/api/v1/owner/upi-config", headers=_hdr(d["owner"]), json={"upi_vpa": "owner.rent@upi", "payee_display_name": "Rent Owner"})
    pay_id = c.post(
        f"/api/v1/owner/transactions/{tx_id}/payment-schedules",
        headers=_hdr(d["owner"]),
        json={"schedule_type": "SECURITY_DEPOSIT", "title": "Security Deposit", "expected_amount": 250000, "due_date": date.today().isoformat()},
    ).json()["payment"]["id"]
    c.post(f"/api/v1/owner/payments/{pay_id}/confirm", headers=_hdr(d["owner"]), json={"amount_received": 250000, "utr_number": "UTR-RENT-1"})

    # Tenant is NOT yet active occupant until authorized onboarding + occupancy confirmation
    assert db.query(TenantOccupancy).filter_by(tenant_id=d["buyer_1"].id, status="active").count() == 0
    r_onb = c.post(
        f"/api/v1/owner/transactions/{tx_id}/rental/onboard",
        headers=_hdr(d["owner"]),
        json={"confirm_occupancy": True},
    )
    assert r_onb.status_code == 200
    assert db.query(TenantOccupancy).filter_by(tenant_id=d["buyer_1"].id, status="active").count() == 1

    # Owner initiates PM handover -> Property Manager sees & accepts handover -> maintenance activated!
    r_ho_init = c.post(
        f"/api/v1/owner/transactions/{tx_id}/rental/handover",
        headers=_hdr(d["owner"]),
        json={"property_manager_id": d["manager"].id, "accept_handover": False},
    )
    assert r_ho_init.status_code == 200
    assert c.get("/api/v1/property-manager/handovers", headers=_hdr(d["manager"])).json()["total"] == 1
    r_mgr_acc = c.post(f"/api/v1/property-manager/handovers/{tx_id}/accept", headers=_hdr(d["manager"]), json={"notes": "Ready"})
    assert r_mgr_acc.status_code == 200
    assert r_mgr_acc.json()["maintenance_activated"] is True

    # Owner closes rental transaction -> User home summary shows is_active_tenant=True
    r_close = c.post(f"/api/v1/owner/transactions/{tx_id}/close", headers=_hdr(d["owner"]))
    assert r_close.status_code == 200
    assert r_close.json()["transaction_status"] == "completed"
    assert c.get("/api/v1/users/me/summary", headers=_hdr(d["buyer_1"])).json()["is_active_tenant"] is True
