"""Comprehensive tests for Owner & Manager `/api/v1` backend portals.

Mounts the four Owner/Manager routers onto an isolated FastAPI test app backed
by an in-memory SQLite database so these tests run cleanly even without the
external AI Engine repo (`Propverse AI`).
"""

from __future__ import annotations

from datetime import date

from fastapi import FastAPI
from fastapi.testclient import TestClient
import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.database import Base, get_db
from app.models import Property, PropertyStatus, Role, User
from app import owner_manager_models, pro_models  # noqa: F401
from app.routers import manager_portal, owner_portal, passport_reports, portal_auth
from app.security import hash_password


def _build_portal_app() -> FastAPI:
    app = FastAPI(title="Owner & Manager Portal Test App")
    app.include_router(portal_auth.router)
    app.include_router(owner_portal.router)
    app.include_router(manager_portal.router)
    app.include_router(passport_reports.router)
    return app


@pytest.fixture()
def portal_ctx():
    engine = create_engine(
        "sqlite:///:memory:",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    TestingSession = sessionmaker(bind=engine, autoflush=False, autocommit=False)
    Base.metadata.create_all(bind=engine)
    db = TestingSession()

    app = _build_portal_app()

    def _override_db():
        yield db

    app.dependency_overrides[get_db] = _override_db

    # Seed users across all 4 roles + 2 owners + 2 managers
    pw = "StrongPass!23"
    owner_a = User(name="Tariq", email="tariq@test.ae", password_hash=hash_password(pw), role=Role.owner)
    owner_b = User(name="Huda", email="huda@test.ae", password_hash=hash_password(pw), role=Role.owner)
    mgr_a = User(name="Alex", email="alex@test.ae", password_hash=hash_password(pw), role=Role.manager)
    mgr_b = User(name="Omar", email="omar@test.ae", password_hash=hash_password(pw), role=Role.manager)
    tenant = User(name="Nadia", email="nadia@test.ae", password_hash=hash_password(pw), role=Role.tenant)
    tech = User(name="Imran", email="imran@test.ae", password_hash=hash_password(pw), role=Role.service_provider, service_type="electrician")
    db.add_all([owner_a, owner_b, mgr_a, mgr_b, tenant, tech])
    db.commit()

    def _login(email: str) -> dict:
        with TestClient(app) as c:
            res = c.post("/api/v1/auth/login", json={"email": email, "password": pw})
            assert res.status_code == 200, res.text
            return {"Authorization": f"Bearer {res.json()['access_token']}"}

    with TestClient(app) as client:
        yield {
            "client": client,
            "db": db,
            "pw": pw,
            "users": {
                "owner_a": owner_a,
                "owner_b": owner_b,
                "mgr_a": mgr_a,
                "mgr_b": mgr_b,
                "tenant": tenant,
                "tech": tech,
            },
            "headers": {
                "owner_a": _login("tariq@test.ae"),
                "owner_b": _login("huda@test.ae"),
                "mgr_a": _login("alex@test.ae"),
                "mgr_b": _login("omar@test.ae"),
                "tenant": _login("nadia@test.ae"),
                "tech": _login("imran@test.ae"),
            },
        }

    app.dependency_overrides.clear()
    db.close()
    Base.metadata.drop_all(bind=engine)
    engine.dispose()


def test_auth_login_canonical_role_threshold_and_logout_revocation(portal_ctx):
    c = portal_ctx["client"]
    hdr = portal_ctx["headers"]["owner_a"]

    me = c.get("/api/v1/auth/me", headers=hdr)
    assert me.status_code == 200
    assert me.json()["role"] == "property_owner"
    assert me.json()["legacy_role"] == "owner"

    upd = c.patch("/api/v1/auth/owner/threshold", headers=hdr, json={"approval_threshold_aed": 7500})
    assert upd.status_code == 200
    assert upd.json()["approval_threshold_aed"] == 7500.0

    # Managers cannot change owner approval thresholds
    assert (
        c.patch(
            "/api/v1/auth/owner/threshold",
            headers=portal_ctx["headers"]["mgr_a"],
            json={"approval_threshold_aed": 100},
        ).status_code
        == 403
    )

    out = c.post("/api/v1/auth/logout", headers=hdr)
    assert out.status_code == 200
    assert c.get("/api/v1/auth/me", headers=hdr).status_code == 401


def test_owner_self_registration_syncs_owners_table_and_blocks_duplicates(portal_ctx):
    c = portal_ctx["client"]
    db = portal_ctx["db"]

    payload = {
        "name": "Fatima Al Suwaidi",
        "email": "fatima@dubai-owner.ae",
        "phone": "+971 50 999 1122",
        "password": "OwnerPassword!9",
        "company_name": "Suwaidi Estates LLC",
        "rera_id": "ORN-DXB-99012",
        "city": "Dubai, UAE",
    }
    res = c.post("/api/v1/auth/register-owner", json=payload)
    assert res.status_code == 201, res.text
    body = res.json()
    assert body["user"]["role"] == "property_owner"
    assert body["user"]["company_name"] == "Suwaidi Estates LLC"
    assert body["access_token"]

    owner_row = db.get(owner_manager_models.Owner, body["user"]["id"])
    assert owner_row is not None
    assert owner_row.company_name == "Suwaidi Estates LLC"
    assert owner_row.rera_owner_id == "ORN-DXB-99012"

    # Duplicate email rejected cleanly
    dup = c.post("/api/v1/auth/register-owner", json=payload)
    assert dup.status_code == 409


def test_manager_self_registration_syncs_property_managers_table_and_blocks_duplicates(portal_ctx):
    c = portal_ctx["client"]
    db = portal_ctx["db"]

    payload = {
        "name": "Zaid Al Hashimi",
        "email": "zaid@dubai-ops.ae",
        "phone": "+971 55 888 2233",
        "password": "ManagerPassword!9",
        "company_name": "Emirates FM Ops LLC",
        "rera_id": "BRN-DXB-44210",
        "specialization": "HVAC & Electrical Operations",
        "city": "Dubai, UAE",
    }
    res = c.post("/api/v1/auth/register-manager", json=payload)
    assert res.status_code == 201, res.text
    body = res.json()
    assert body["user"]["role"] == "property_manager"
    assert body["user"]["legacy_role"] == "manager"
    assert body["user"]["company_name"] == "Emirates FM Ops LLC"
    assert body["access_token"]

    mgr_row = db.get(owner_manager_models.PropertyManager, body["user"]["id"])
    assert mgr_row is not None
    assert mgr_row.company_name == "Emirates FM Ops LLC"
    assert mgr_row.certification_id == "BRN-DXB-44210"
    assert mgr_row.specialization == "HVAC & Electrical Operations"

    dup = c.post("/api/v1/auth/register-manager", json=payload)
    assert dup.status_code == 409


def test_multi_owner_isolation_and_immutable_manager_history(portal_ctx):
    c = portal_ctx["client"]
    h = portal_ctx["headers"]
    u = portal_ctx["users"]

    pa = c.post(
        "/api/v1/properties",
        headers=h["owner_a"],
        json={"title": "Marina Tower", "property_type": "Tower", "district": "Marina"},
    ).json()
    pb = c.post(
        "/api/v1/properties",
        headers=h["owner_b"],
        json={"title": "Palm View", "property_type": "Complex", "district": "Al Sufouh"},
    ).json()

    # Cross-owner isolation
    assert c.get(f"/api/v1/properties/{pb['id']}", headers=h["owner_a"]).status_code == 403
    assert c.get(f"/api/v1/properties/{pb['id']}/units", headers=h["owner_a"]).status_code == 403

    # Assign mgr_a to BOTH owners' properties
    a1 = c.post(
        f"/api/v1/properties/{pa['id']}/manager-assignments",
        headers=h["owner_a"],
        json={"manager_id": u["mgr_a"].id, "notes": "Primary"},
    )
    assert a1.status_code == 201
    a2 = c.post(
        f"/api/v1/properties/{pb['id']}/manager-assignments",
        headers=h["owner_b"],
        json={"manager_id": u["mgr_a"].id, "notes": "Coastal"},
    )
    assert a2.status_code == 201

    mgr_props = c.get("/api/v1/properties", headers=h["mgr_a"]).json()["items"]
    assert {p["id"] for p in mgr_props} == {pa["id"], pb["id"]}

    # Manager cannot edit owner-level fields
    assert (
        c.patch(
            f"/api/v1/properties/{pa['id']}",
            headers=h["mgr_a"],
            json={"title": "Hijacked Name"},
        ).status_code
        == 403
    )
    assert (
        c.patch(
            f"/api/v1/properties/{pa['id']}",
            headers=h["mgr_a"],
            json={"maintenance_status": "watchlist"},
        ).status_code
        == 200
    )

    # Reassign pa to mgr_b -> previous row MUST stay archived as 'ended'
    reassigned = c.post(
        f"/api/v1/properties/{pa['id']}/manager-assignments",
        headers=h["owner_a"],
        json={"manager_id": u["mgr_b"].id, "reason": "Rotation"},
    )
    assert reassigned.status_code == 201
    history = c.get(
        f"/api/v1/properties/{pa['id']}/manager-assignments/history",
        headers=h["owner_a"],
    ).json()["items"]
    assert len(history) == 2
    assert {row["status"] for row in history} == {"active", "ended"}

    # Revoked manager loses access immediately
    assert c.get(f"/api/v1/properties/{pa['id']}", headers=h["mgr_a"]).status_code == 403


def test_full_complaint_repair_verify_approval_passport_and_reports_flow(portal_ctx):
    c = portal_ctx["client"]
    h = portal_ctx["headers"]
    u = portal_ctx["users"]

    prop = c.post(
        "/api/v1/properties",
        headers=h["owner_a"],
        json={"title": "Green Residency", "property_type": "Apartment", "district": "JVC"},
    ).json()
    unit = c.post(
        f"/api/v1/properties/{prop['id']}/units",
        headers=h["owner_a"],
        json={"unit_number": "302", "floor": 3, "unit_type": "2BR"},
    ).json()
    c.post(
        f"/api/v1/properties/{prop['id']}/manager-assignments",
        headers=h["owner_a"],
        json={"manager_id": u["mgr_a"].id},
    )
    c.post(
        "/api/v1/manager/occupancies",
        headers=h["mgr_a"],
        json={"unit_id": unit["id"], "tenant_id": u["tenant"].id, "move_in_date": str(date.today())},
    )

    # Tier 1 safety-locked complaint (deterministic Tier 1 + unified workflow initialization)
    cmp_res = c.post(
        "/api/v1/complaints",
        headers=h["tenant"],
        json={
            "property_id": prop["id"],
            "unit_id": unit["id"],
            "category": "Electrical",
            "title": "Water spraying on live electrical panel with sparks",
            "description": "Active flooding and sparks from the electrical breaker panel.",
            "service_type": "electrician",
        },
    )
    assert cmp_res.status_code == 201
    cmp_data = cmp_res.json()
    assert cmp_data["tier"] == "tier_1"
    assert cmp_data["safety_locked"] is True
    repair_id = cmp_data["repair_job_id"]

    # Tier 1 cannot be downgraded manually
    assert (
        c.patch(
            f"/api/v1/complaints/{cmp_data['id']}/status",
            headers=h["mgr_a"],
            json={"status": "in_progress", "requested_tier": "tier_3"},
        ).status_code
        == 403
    )
    # Owner is read-only on daily complaint status processing
    assert (
        c.patch(
            f"/api/v1/complaints/{cmp_data['id']}/status",
            headers=h["owner_a"],
            json={"status": "in_progress"},
        ).status_code
        == 403
    )

    # Portal assign BEFORE technician acceptance is blocked (409); technician accepts first, then workflow-authorized repair starts
    assert (
        c.post(
            f"/api/v1/repairs/{repair_id}/assign",
            headers=h["mgr_a"],
            json={"technician_id": u["tech"].id, "estimated_cost_aed": 8200},
        ).status_code
        == 409
    )
    from app.services.tier_workflow_service import accept_workflow_job_from_pool

    accept_workflow_job_from_pool(portal_ctx["db"], cmp_data["id"], u["tech"])
    assert (
        c.post(
            f"/api/v1/repairs/{repair_id}/assign",
            headers=h["mgr_a"],
            json={"technician_id": u["tech"].id, "estimated_cost_aed": 8200},
        ).status_code
        == 200
    )
    assert (
        c.patch(
            f"/api/v1/repairs/{repair_id}/status",
            headers=h["tech"],
            json={"status": "in_progress"},
        ).status_code
        == 200
    )
    assert (
        c.patch(
            f"/api/v1/repairs/{repair_id}/status",
            headers=h["tech"],
            json={"status": "awaiting_verification", "technician_notes": "Sealed riser"},
        ).status_code
        == 200
    )

    # Technician cannot self-verify, and Manager/Owner cannot bypass mandatory Tenant verification (Step 1D)
    assert (
        c.post(
            f"/api/v1/repairs/{repair_id}/verify",
            headers=h["tech"],
            json={"approved": True},
        ).status_code
        == 403
    )
    assert (
        c.post(
            f"/api/v1/repairs/{repair_id}/verify",
            headers=h["mgr_a"],
            json={"approved": True, "notes": "Verified watertight"},
        ).status_code
        == 403
    )
    assert (
        c.post(
            f"/api/v1/repairs/{repair_id}/verify",
            headers=h["owner_a"],
            json={"approved": True, "notes": "Owner bypass attempt"},
        ).status_code
        == 403
    )
    assert c.get(f"/api/v1/repairs/{repair_id}", headers=h["owner_a"]).json()["status"] == "awaiting_verification"

    passport = c.get(f"/api/v1/properties/{prop['id']}/passport", headers=h["owner_a"]).json()
    assert passport["property"]["id"] == prop["id"]

    # Approval workflow: manager cannot self-approve, reject requires comment, resubmit works
    appr = c.post(
        "/api/v1/approvals",
        headers=h["mgr_a"],
        json={
            "property_id": prop["id"],
            "booking_id": cmp_data["id"],
            "repair_job_id": repair_id,
            "request_type": "emergency_repair_review",
            "priority": "tier_1",
            "title": "Emergency panel drying",
            "description": "Exceeds threshold",
            "estimated_amount_aed": 8200,
            "is_emergency_post_review": True,
        },
    ).json()
    assert c.post(f"/api/v1/approvals/{appr['id']}/approve", headers=h["mgr_a"], json={}).status_code == 403
    assert c.post(f"/api/v1/approvals/{appr['id']}/request-info", headers=h["owner_a"], json={}).status_code == 400
    assert (
        c.post(
            f"/api/v1/approvals/{appr['id']}/request-info",
            headers=h["owner_a"],
            json={"comment": "Attach quote breakdown"},
        ).status_code
        == 200
    )
    assert (
        c.post(
            f"/api/v1/approvals/{appr['id']}/resubmit",
            headers=h["mgr_a"],
            json={"explanation": "Uploaded vendor itemized quote"},
        ).status_code
        == 200
    )
    decided = c.post(
        f"/api/v1/approvals/{appr['id']}/approve",
        headers=h["owner_a"],
        json={"comment": "Approved"},
    )
    assert decided.status_code == 200
    assert len(decided.json()["events"]) == 4

    # Operational reports omit all rental / financial accounting keys
    dash = c.get("/api/v1/owner/dashboard", headers=h["owner_a"]).json()
    rep_health = c.get("/api/v1/reports/property-health", headers=h["owner_a"]).json()
    rep_perf = c.get("/api/v1/reports/repair-performance", headers=h["owner_a"]).json()
    for blob in (str(dash), str(rep_health), str(rep_perf)):
        for forbidden in ("income_received_aed", "pending_aed", "rent_amount", "ejari"):
            assert forbidden not in blob

    # Notifications exist and mark-read works
    notifs = c.get("/api/v1/notifications", headers=h["owner_a"]).json()["items"]
    assert len(notifs) >= 1
    assert c.patch(f"/api/v1/notifications/{notifs[0]['id']}/read", headers=h["owner_a"]).status_code == 200

    # AI Insights cached read returns honest empty predictive list + real property risks
    ai_res = c.get("/api/v1/ai-insights", headers=h["owner_a"])
    assert ai_res.status_code == 200
    assert ai_res.json()["predictive_maintenance"] == []
    assert len(ai_res.json()["property_risks"]) == 1


def test_owner_and_manager_create_tenant_with_login_credentials_and_isolation(portal_ctx):
    c = portal_ctx["client"]
    h = portal_ctx["headers"]
    u = portal_ctx["users"]
    db = portal_ctx["db"]

    prop = c.post(
        "/api/v1/properties",
        headers=h["owner_a"],
        json={"title": "Creek Harbour Residence", "property_type": "Tower", "district": "Creek"},
    ).json()
    unit_a = c.post(
        f"/api/v1/properties/{prop['id']}/units",
        headers=h["owner_a"],
        json={"unit_number": "101", "floor": 1, "unit_type": "1BR"},
    ).json()
    unit_b = c.post(
        f"/api/v1/properties/{prop['id']}/units",
        headers=h["owner_a"],
        json={"unit_number": "102", "floor": 1, "unit_type": "2BR"},
    ).json()
    c.post(
        f"/api/v1/properties/{prop['id']}/manager-assignments",
        headers=h["owner_a"],
        json={"manager_id": u["mgr_a"].id},
    )

    # Owner creates tenant with explicit password
    owner_res = c.post(
        "/api/v1/tenants",
        headers=h["owner_a"],
        json={
            "name": "Sara Al Ali",
            "email": "sara.tenant@test.ae",
            "phone": "+971 50 111 2233",
            "password": "TenantLogin!23",
            "property_id": prop["id"],
            "unit_id": unit_a["id"],
        },
    )
    assert owner_res.status_code == 201, owner_res.text
    owner_body = owner_res.json()
    assert owner_body["tenant"]["role"] == "tenant"
    assert owner_body["credentials"]["login_email"] == "sara.tenant@test.ae"
    assert owner_body["credentials"]["password"] == "TenantLogin!23"
    assert owner_body["credentials"]["generated"] is False
    assert db.get(owner_manager_models.Tenant, owner_body["tenant"]["id"]) is not None

    # Created tenant can log in immediately
    login_res = c.post(
        "/api/v1/auth/login",
        json={"email": "sara.tenant@test.ae", "password": "TenantLogin!23"},
    )
    assert login_res.status_code == 200
    assert login_res.json()["user"]["role"] == "tenant"

    # Manager creates tenant with auto-generated password
    mgr_res = c.post(
        "/api/v1/tenants",
        headers=h["mgr_a"],
        json={
            "name": "Karim Haddad",
            "email": "karim.tenant@test.ae",
            "property_id": prop["id"],
            "unit_id": unit_b["id"],
        },
    )
    assert mgr_res.status_code == 201, mgr_res.text
    mgr_body = mgr_res.json()
    assert mgr_body["credentials"]["generated"] is True
    gen_pw = mgr_body["credentials"]["password"]
    assert (
        c.post("/api/v1/auth/login", json={"email": "karim.tenant@test.ae", "password": gen_pw}).status_code
        == 200
    )

    # Duplicate email blocked with 409
    assert (
        c.post(
            "/api/v1/tenants",
            headers=h["owner_a"],
            json={"name": "Dup", "email": "sara.tenant@test.ae", "property_id": prop["id"]},
        ).status_code
        == 409
    )

    # Cross-owner & unassigned manager blocked with 403
    assert (
        c.post(
            "/api/v1/tenants",
            headers=h["owner_b"],
            json={"name": "Owner B Attempt", "email": "x@test.ae", "property_id": prop["id"]},
        ).status_code
        == 403
    )
    assert (
        c.post(
            "/api/v1/tenants",
            headers=h["mgr_b"],
            json={"name": "Mgr B Attempt", "email": "y@test.ae", "property_id": prop["id"]},
        ).status_code
        == 403
    )

    # Already occupied unit blocked with 409
    assert (
        c.post(
            "/api/v1/tenants",
            headers=h["owner_a"],
            json={
                "name": "Occupied Attempt",
                "email": "z@test.ae",
                "property_id": prop["id"],
                "unit_id": unit_a["id"],
            },
        ).status_code
        == 409
    )
