"""End-to-end tests for Unified 5-Panel Backend (Marketplace, Broker & User)."""

from __future__ import annotations

from datetime import date

from fastapi import FastAPI
from fastapi.testclient import TestClient
import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.database import Base, get_db
from app import models, owner_manager_models, pro_models  # noqa: F401
from app.routers import manager_portal, marketplace, owner_portal, passport_reports, portal_auth


def _build_app() -> FastAPI:
    app = FastAPI(title="PROPVERSE AI 5-Panel Test App")
    app.include_router(portal_auth.router)
    app.include_router(owner_portal.router)
    app.include_router(manager_portal.router)
    app.include_router(marketplace.router)
    app.include_router(passport_reports.router)
    return app


@pytest.fixture()
def ctx():
    engine = create_engine(
        "sqlite:///:memory:",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    TestingSession = sessionmaker(bind=engine, autoflush=False, autocommit=False)
    Base.metadata.create_all(bind=engine)
    db = TestingSession()
    app = _build_app()

    def _override_db():
        yield db

    app.dependency_overrides[get_db] = _override_db
    with TestClient(app) as client:
        yield {"client": client, "db": db}

    app.dependency_overrides.clear()
    db.close()
    Base.metadata.drop_all(bind=engine)
    engine.dispose()


def _hdr(token: str) -> dict:
    return {"Authorization": f"Bearer {token}"}


def test_full_marketplace_broker_user_owner_isolation_flow(ctx):
    c = ctx["client"]
    db = ctx["db"]

    # 1. Register Owner, Broker, and unified User (Buyer/Tenant)
    owner = c.post(
        "/api/v1/auth/register-owner",
        json={"name": "Owner A", "email": "owner@prop.ae", "password": "Password!123"},
    ).json()
    broker = c.post(
        "/api/v1/auth/register-broker",
        json={
            "name": "Broker B",
            "email": "broker@prop.ae",
            "password": "Password!123",
            "agency_name": "Prime Realty",
            "license_number": "BRN-123",
        },
    ).json()
    broker_other = c.post(
        "/api/v1/auth/register-broker",
        json={"name": "Broker C", "email": "broker2@prop.ae", "password": "Password!123"},
    ).json()
    user = c.post(
        "/api/v1/auth/register-user",
        json={"name": "Buyer Tenant", "email": "user@prop.ae", "password": "Password!123"},
    ).json()

    assert broker["user"]["role"] == "broker"
    assert db.get(owner_manager_models.Broker, broker["user"]["id"]) is not None
    assert user["user"]["role"] == "tenant"

    oh = _hdr(owner["access_token"])
    bh = _hdr(broker["access_token"])
    bh2 = _hdr(broker_other["access_token"])
    uh = _hdr(user["access_token"])

    # 2. Owner creates property + unit + draft listing -> not visible to user yet
    prop = c.post(
        "/api/v1/properties",
        headers=oh,
        json={"title": "Marina Crown", "property_type": "Tower", "district": "Marina"},
    ).json()
    unit = c.post(
        f"/api/v1/properties/{prop['id']}/units",
        headers=oh,
        json={"unit_number": "901", "floor": 9, "unit_type": "2BR"},
    ).json()

    listing = c.post(
        "/api/v1/listings",
        headers=oh,
        json={
            "property_id": prop["id"],
            "unit_id": unit["id"],
            "purpose": "rent",
            "title": "Luxury 2BR Sea View",
            "asking_price": 120000,
            "publish_now": False,
        },
    ).json()
    assert listing["status"] == "draft"
    assert c.get("/api/v1/listings", headers=uh).json()["items"] == []

    # Owner publishes -> visible to User
    pub = c.post(f"/api/v1/listings/{listing['id']}/publish", headers=oh).json()
    assert pub["status"] == "active"
    assert len(c.get("/api/v1/listings", headers=uh).json()["items"]) == 1

    # 3. Owner invites Broker B -> Broker B accepts -> Broker C cannot accept
    inv = c.post(
        "/api/v1/owner/brokers/invite",
        headers=oh,
        json={
            "name": "Broker B",
            "email": "broker@prop.ae",
            "property_ids": [prop["id"]],
            "mandate_notes": "Exclusive 60 days",
        },
    ).json()
    ba_id = inv["assignments"][0]["id"]
    assert c.patch(f"/api/v1/broker-assignments/{ba_id}", headers=bh2, json={"status": "active"}).status_code == 403
    acc = c.patch(f"/api/v1/broker-assignments/{ba_id}", headers=bh, json={"status": "active"}).json()
    assert acc["status"] == "active"

    # Broker dashboard reflects assigned listing
    bd = c.get("/api/v1/broker/dashboard", headers=bh).json()
    assert bd["kpis"]["assigned_listings"] == 1

    # 4. User saves listing, sends enquiry, and submits offer
    assert c.post(f"/api/v1/listings/{listing['id']}/save", headers=uh).json()["saved"] is True
    assert len(c.get("/api/v1/users/me/saved-listings", headers=uh).json()["items"]) == 1

    enq = c.post(
        f"/api/v1/listings/{listing['id']}/enquiries",
        headers=uh,
        json={"enquiry_type": "viewing", "message": "Can I visit Friday?", "preferred_date": str(date.today())},
    ).json()
    assert enq["broker_id"] == broker["user"]["id"]
    assert c.patch(f"/api/v1/enquiries/{enq['id']}", headers=bh2, json={"status": "scheduled"}).status_code == 403
    assert c.patch(f"/api/v1/enquiries/{enq['id']}", headers=bh, json={"status": "scheduled"}).json()["status"] == "scheduled"

    offer = c.post(
        f"/api/v1/listings/{listing['id']}/offers",
        headers=uh,
        json={"offer_amount": 115000, "message": "1 cheque upfront"},
    ).json()
    assert offer["status"] == "pending"

    # Broker CANNOT accept owner-level offer
    assert c.post(f"/api/v1/offers/{offer['id']}/accept", headers=bh, json={}).status_code == 403

    # Owner accepts offer -> auto-creates Deal & marks listing under_offer
    accepted = c.post(f"/api/v1/offers/{offer['id']}/accept", headers=oh, json={"comment": "Agreed"}).json()
    assert accepted["offer"]["status"] == "accepted"
    assert accepted["deal"]["agreed_amount"] == 115000.0
    assert c.get(f"/api/v1/listings/{listing['id']}", headers=oh).json()["status"] == "under_offer"

    # 5. Seamless Buyer -> Tenant transition in ONE `user` account
    s_before = c.get("/api/v1/users/me/summary", headers=uh).json()
    assert s_before["is_active_tenant"] is False
    assert s_before["saved_listings_count"] == 1
    assert s_before["deals_count"] == 1

    occ = c.post(
        "/api/v1/manager/occupancies",
        headers=oh,
        json={"unit_id": unit["id"], "tenant_id": user["user"]["id"], "move_in_date": str(date.today())},
    ).json()
    s_during = c.get("/api/v1/users/me/summary", headers=uh).json()
    assert s_during["is_active_tenant"] is True

    # Move out keeps user account alive & marketplace intact
    c.post(f"/api/v1/manager/occupancies/{occ['id']}/end", headers=oh, json={"move_out_date": str(date.today())})
    s_after = c.get("/api/v1/users/me/summary", headers=uh).json()
    assert s_after["is_active_tenant"] is False
    assert s_after["past_occupancies_count"] == 1
    assert s_after["deals_count"] == 1
