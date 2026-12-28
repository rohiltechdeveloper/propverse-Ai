"""Regression tests for Phase 2 Step 1: Management Authority Foundation & Security Hardening."""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from contextlib import nullcontext
from datetime import date, timedelta

import jwt
import pytest
from sqlalchemy import create_engine, inspect as sa_inspect
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import sessionmaker

from app.config import settings
from app.database import Base

from app.models import (
    Lease,
    MaintenanceRequest,
    ManagementAuthority,
    Property,
    PropertyStatus,
    Role,
    Unit,
    User,
)
from app.owner_manager_models import ManagerAssignment, RevokedToken
from app.pro_models import JobExtra
from app.security import create_token, hash_password
from schemas.complaint_schema import ComplaintAnalysis
from schemas.emergency_schema import EmergencyAssessment


def _auth(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}


def _make_user(
    db_session,
    *,
    email: str,
    role: Role,
    name: str = "User",
    service_type: str | None = None,
    is_active: bool = True,
) -> tuple[User, str]:
    user = User(
        name=name,
        email=email,
        phone="5551112222",
        password_hash=hash_password("StrongPass123!"),
        role=role,
        service_type=service_type,
        is_active=is_active,
    )
    db_session.add(user)
    db_session.commit()
    db_session.refresh(user)
    return user, create_token(user.id, user.role.value)


# ---------------------------------------------------------------------------
# A. Management Authority & Assignment Synchronization Tests
# ---------------------------------------------------------------------------


def test_management_authority_defaults_and_owner_delegation_lifecycle(
    client, db_session, seeded_data
):
    """Covers Rules 1-13 across /api/properties and /api/v1/properties + manager-assignments."""
    owner_a = seeded_data["owner_a"]
    owner_tok = seeded_data["tokens"]["owner_a"]
    owner_b, owner_b_tok = _make_user(
        db_session, email="ownerb_auth@example.com", role=Role.owner, name="Owner B"
    )
    mgr_1, mgr_1_tok = _make_user(
        db_session, email="mgr1_auth@example.com", role=Role.manager, name="Manager 1"
    )
    mgr_2, mgr_2_tok = _make_user(
        db_session, email="mgr2_auth@example.com", role=Role.manager, name="Manager 2"
    )
    _, admin_tok = _make_user(
        db_session, email="admin_auth@example.com", role=Role.admin, name="Admin"
    )

    # 1. Existing DB properties default to 'owner'
    db_prop = db_session.get(Property, seeded_data["prop_a"].id)
    assert db_prop.management_authority == ManagementAuthority.owner
    cols = {c["name"]: c for c in sa_inspect(db_session.bind).get_columns("properties")}
    assert "management_authority" in cols

    # 2. New property created via POST /api/properties defaults to 'owner' even when manager assigned
    created_legacy = client.post(
        "/api/properties",
        headers=_auth(owner_tok),
        json={
            "title": "Royal Residency",
            "property_type": "apartment",
            "area": "Marina",
            "manager_id": mgr_1.id,
        },
    )
    assert created_legacy.status_code == 200
    body = created_legacy.json()
    assert body["management_authority"] == "owner"
    assert body["manager_id"] == mgr_1.id
    prop_id = body["id"]

    # New property via POST /api/v1/properties also defaults to 'owner' and blocks premature 'manager'
    bad_portal_create = client.post(
        "/api/v1/properties",
        headers=_auth(owner_tok),
        json={
            "title": "Invalid Authority Tower",
            "property_type": "tower",
            "district": "JVC",
            "management_authority": "manager",
        },
    )
    assert bad_portal_create.status_code == 400

    portal_create = client.post(
        "/api/v1/properties",
        headers=_auth(owner_tok),
        json={
            "title": "Green Valley Apartments",
            "property_type": "apartment",
            "district": "JVC",
        },
    )
    assert portal_create.status_code == 201
    portal_prop_id = portal_create.json()["id"]
    assert portal_create.json()["management_authority"] == "owner"

    # Cannot set 'manager' authority without an active manager assignment
    assert (
        client.put(
            f"/api/properties/{portal_prop_id}",
            headers=_auth(owner_tok),
            json={"management_authority": "manager"},
        ).status_code
        == 400
    )
    assert (
        client.patch(
            f"/api/v1/properties/{portal_prop_id}",
            headers=_auth(owner_tok),
            json={"management_authority": "manager"},
        ).status_code
        == 400
    )

    # An 'invited' (not yet active) manager assignment does NOT permit authority='manager'
    inv = client.post(
        "/api/v1/owner/managers/invite",
        headers=_auth(owner_tok),
        json={
            "name": mgr_2.name,
            "email": mgr_2.email,
            "property_ids": [portal_prop_id],
        },
    )
    assert inv.status_code == 201
    assert (
        client.patch(
            f"/api/v1/properties/{portal_prop_id}",
            headers=_auth(owner_tok),
            json={"management_authority": "manager"},
        ).status_code
        == 400
    )

    # 3. Owner can change 'owner' -> 'manager' once active assignment exists; Manager cannot touch it
    assert (
        client.put(
            f"/api/properties/{prop_id}",
            headers=_auth(mgr_1_tok),
            json={"management_authority": "manager"},
        ).status_code
        == 403
    )
    assert (
        client.patch(
            f"/api/v1/properties/{prop_id}",
            headers=_auth(mgr_1_tok),
            json={"management_authority": "manager"},
        ).status_code
        == 403
    )
    assert (
        client.patch(
            f"/api/v1/properties/{prop_id}",
            headers=_auth(mgr_1_tok),
            json={"management_authority": None},
        ).status_code
        == 403
    )

    delegated = client.put(
        f"/api/properties/{prop_id}",
        headers=_auth(owner_tok),
        json={"management_authority": "manager"},
    )
    assert delegated.status_code == 200
    assert delegated.json()["management_authority"] == "manager"

    # Manager cannot revert authority back to 'owner' or modify another owner's property
    assert (
        client.put(
            f"/api/properties/{prop_id}",
            headers=_auth(mgr_1_tok),
            json={"management_authority": "owner"},
        ).status_code
        == 403
    )
    assert (
        client.put(
            f"/api/properties/{seeded_data['prop_b'].id}",
            headers=_auth(mgr_1_tok),
            json={"area": "Hack"},
        ).status_code
        == 403
    )

    # Partial updates preserve omitted management_authority, owner_id, and manager_id
    partial = client.put(
        f"/api/properties/{prop_id}",
        headers=_auth(admin_tok),
        json={"title": "Royal Residency Updated"},
    )
    assert partial.status_code == 200
    assert partial.json()["management_authority"] == "manager"
    assert partial.json()["owner_id"] == owner_a.id
    assert partial.json()["manager_id"] == mgr_1.id

    # 4. Owner can explicitly switch back 'manager' -> 'owner'
    reverted = client.patch(
        f"/api/v1/properties/{prop_id}",
        headers=_auth(owner_tok),
        json={"management_authority": "owner"},
    )
    assert reverted.status_code == 200
    assert reverted.json()["management_authority"] == "owner"

    # Re-enable 'manager', then reassign to mgr_2 -> previous ended, mgr_1 loses access, authority resets to 'owner'
    assert (
        client.put(
            f"/api/properties/{prop_id}",
            headers=_auth(owner_tok),
            json={"management_authority": "manager"},
        ).status_code
        == 200
    )
    reassigned = client.put(
        f"/api/properties/{prop_id}",
        headers=_auth(owner_tok),
        json={"manager_id": mgr_2.id},
    )
    assert reassigned.status_code == 200
    assert reassigned.json()["manager_id"] == mgr_2.id
    assert reassigned.json()["management_authority"] == "owner"

    # Previous manager loses access immediately across /api/* and /api/v1/*
    assert client.get(f"/api/properties/{prop_id}", headers=_auth(mgr_1_tok)).status_code == 404
    assert client.put(f"/api/properties/{prop_id}", headers=_auth(mgr_1_tok), json={"area": "X"}).status_code == 403
    assert client.get(f"/api/v1/properties/{prop_id}", headers=_auth(mgr_1_tok)).status_code == 403

    # New manager accepts authority again, then ending assignment via /api/v1 resets authority to 'owner'
    assert (
        client.patch(
            f"/api/v1/properties/{prop_id}",
            headers=_auth(owner_tok),
            json={"management_authority": "manager"},
        ).status_code
        == 200
    )
    active_assign = (
        db_session.query(ManagerAssignment)
        .filter(
            ManagerAssignment.property_id == prop_id,
            ManagerAssignment.manager_id == mgr_2.id,
            ManagerAssignment.status == "active",
        )
        .first()
    )
    assert active_assign is not None

    ended = client.post(
        f"/api/v1/manager-assignments/{active_assign.id}/end",
        headers=_auth(owner_tok),
        json={"status": "ended", "end_reason": "Contract completed"},
    )
    assert ended.status_code == 200
    db_session.expire_all()
    prop_after_end = db_session.get(Property, prop_id)
    assert prop_after_end.manager_id is None
    assert prop_after_end.management_authority == ManagementAuthority.owner
    assert client.get(f"/api/v1/properties/{prop_id}", headers=_auth(mgr_2_tok)).status_code == 403

    # Removing manager via PUT manager_id=None also resets authority to 'owner'
    assert (
        client.put(
            f"/api/properties/{prop_id}",
            headers=_auth(owner_tok),
            json={"manager_id": mgr_1.id, "management_authority": "manager"},
        ).status_code
        == 200
    )
    removed = client.put(
        f"/api/properties/{prop_id}",
        headers=_auth(owner_tok),
        json={"manager_id": None},
    )
    assert removed.status_code == 200
    assert removed.json()["manager_id"] is None
    assert removed.json()["management_authority"] == "owner"

    # Assigning via /api/v1/properties/{id}/manager-assignments while another manager held 'manager' authority resets to 'owner'
    assert (
        client.put(
            f"/api/properties/{prop_id}",
            headers=_auth(owner_tok),
            json={"manager_id": mgr_1.id, "management_authority": "manager"},
        ).status_code
        == 200
    )
    portal_reassign = client.post(
        f"/api/v1/properties/{prop_id}/manager-assignments",
        headers=_auth(owner_tok),
        json={"manager_id": mgr_2.id, "reason": "Rotation"},
    )
    assert portal_reassign.status_code == 201
    db_session.expire_all()
    prop_reassigned = db_session.get(Property, prop_id)
    assert prop_reassigned.manager_id == mgr_2.id
    assert prop_reassigned.management_authority == ManagementAuthority.owner
    assert owner_b.id != owner_a.id
    assert client.put(
        f"/api/properties/{prop_id}", headers=_auth(owner_b_tok), json={"area": "Steal"}
    ).status_code == 403


# ---------------------------------------------------------------------------
# B. Unlinked Booking (property_id = NULL) Security Tests
# ---------------------------------------------------------------------------


def test_manager_blocked_from_unlinked_booking_mutations_without_db_changes(
    client, db_session, seeded_data
):
    """Covers Requirements 14-19 for property_id=None bookings."""
    mgr, mgr_tok = _make_user(
        db_session, email="mgr_unlinked@example.com", role=Role.manager, name="Mgr Unlinked"
    )
    _, admin_tok = _make_user(
        db_session, email="admin_unlinked@example.com", role=Role.admin, name="Admin Unlinked"
    )
    seeded_data["prop_a"].manager_id = mgr.id

    unlinked = MaintenanceRequest(
        property_id=None,
        raised_by=seeded_data["tenant_a"].id,
        title="Unlinked AC leak",
        service_type="plumber",
        address="Standalone Villa 9",
        status="open",
    )
    linked = MaintenanceRequest(
        property_id=seeded_data["prop_a"].id,
        raised_by=seeded_data["tenant_a"].id,
        title="Linked sink leak",
        service_type="plumber",
        status="open",
    )
    db_session.add_all([unlinked, linked])
    db_session.commit()

    # Manager rejected (403) on assign, status updates (in_progress/completed/cancelled), and customer cancel (404)
    assert (
        client.put(
            f"/api/maintenance/{unlinked.id}/assign",
            params={"provider_id": seeded_data["provider"].id},
            headers=_auth(mgr_tok),
        ).status_code
        == 403
    )
    for target_status in ("assigned", "in_progress", "completed", "cancelled"):
        assert (
            client.put(
                f"/api/maintenance/{unlinked.id}/status",
                params={"status": target_status},
                headers=_auth(mgr_tok),
            ).status_code
            == 403
        )
    assert (
        client.put(
            f"/api/maintenance/{unlinked.id}/cancel",
            headers=_auth(mgr_tok),
        ).status_code
        == 404
    )

    # Denied requests left unlinked booking untouched
    db_session.expire_all()
    unlinked_after = db_session.get(MaintenanceRequest, unlinked.id)
    assert unlinked_after.status == "open"
    assert unlinked_after.assigned_to is None

    # Assigned Manager can still assign/manage legitimate linked booking on assigned prop_a
    ok_linked = client.put(
        f"/api/maintenance/{linked.id}/assign",
        params={"provider_id": seeded_data["provider"].id},
        headers=_auth(mgr_tok),
    )
    assert ok_linked.status_code == 200
    assert ok_linked.json()["assigned_to"] == seeded_data["provider"].id

    # Admin can still manage unlinked bookings
    ok_admin = client.put(
        f"/api/maintenance/{unlinked.id}/assign",
        params={"provider_id": seeded_data["provider"].id},
        headers=_auth(admin_tok),
    )
    assert ok_admin.status_code == 200
    assert ok_admin.json()["assigned_to"] == seeded_data["provider"].id


# ---------------------------------------------------------------------------
# C. JWT Revocation Consistency Tests Across /api/*, /api/v1/*, /api/ai/*
# ---------------------------------------------------------------------------


def test_jwt_logout_revocation_enforced_across_all_api_families(
    client, db_session, seeded_data
):
    """Covers Requirements 20-26 across /api/*, /api/v1/*, and /api/ai/*."""
    mgr, _ = _make_user(
        db_session, email="mgr_jwt@example.com", role=Role.manager, name="Mgr JWT"
    )
    seeded_data["prop_a"].manager_id = mgr.id
    booking = MaintenanceRequest(
        property_id=seeded_data["prop_a"].id,
        raised_by=seeded_data["tenant_a"].id,
        title="Leak check",
        service_type="plumber",
        status="open",
    )
    db_session.add(booking)
    db_session.commit()

    # 1. Manager logs in via /api/v1/auth/login, then logs out via /api/v1/auth/logout -> blocked on all 3 families
    mgr_login = client.post(
        "/api/v1/auth/login",
        json={"email": mgr.email, "password": "StrongPass123!"},
    )
    assert mgr_login.status_code == 200
    mgr_tok = mgr_login.json()["access_token"]

    assert client.get("/api/properties", headers=_auth(mgr_tok)).status_code == 200
    assert client.get("/api/v1/properties", headers=_auth(mgr_tok)).status_code == 200
    assert (
        client.post(
            f"/api/ai/recommend-technicians/{booking.id}",
            headers=_auth(mgr_tok),
        ).status_code
        == 200
    )

    assert client.post("/api/v1/auth/logout", headers=_auth(mgr_tok)).status_code == 200

    assert client.get("/api/auth/me", headers=_auth(mgr_tok)).status_code == 401
    assert client.get("/api/properties", headers=_auth(mgr_tok)).status_code == 401
    assert client.get("/api/v1/auth/me", headers=_auth(mgr_tok)).status_code == 401
    assert client.get("/api/v1/properties", headers=_auth(mgr_tok)).status_code == 401
    assert (
        client.post(
            f"/api/ai/recommend-technicians/{booking.id}",
            headers=_auth(mgr_tok),
        ).status_code
        == 401
    )

    # 2. Owner logs in via /api/auth/login, then logs out via /api/auth/logout -> blocked on all 3 families
    owner_login = client.post(
        "/api/auth/login",
        json={"email": seeded_data["owner_a"].email, "password": "pass1234"},
    )
    # Seeded fixture uses pass1234
    assert owner_login.status_code == 200
    owner_tok = owner_login.json()["access_token"]
    assert client.post("/api/auth/logout", headers=_auth(owner_tok)).status_code == 200
    assert client.get("/api/properties", headers=_auth(owner_tok)).status_code == 401
    assert client.get("/api/v1/owner/dashboard", headers=_auth(owner_tok)).status_code == 401
    assert (
        client.post(
            f"/api/ai/recommend-technicians/{booking.id}",
            headers=_auth(owner_tok),
        ).status_code
        == 401
    )
    assert db_session.query(RevokedToken).count() == 2

    # 3. Fresh non-revoked tokens for Owner, Manager, Tenant, Technician continue working
    fresh_owner = client.post(
        "/api/v1/auth/login",
        json={"email": seeded_data["owner_a"].email, "password": "pass1234"},
    ).json()["access_token"]
    fresh_mgr = client.post(
        "/api/v1/auth/login",
        json={"email": mgr.email, "password": "StrongPass123!"},
    ).json()["access_token"]
    assert client.get("/api/v1/owner/dashboard", headers=_auth(fresh_owner)).status_code == 200
    assert client.get("/api/v1/manager/dashboard", headers=_auth(fresh_mgr)).status_code == 200
    assert client.get("/api/auth/me", headers=_auth(seeded_data["tokens"]["tenant_a"])).status_code == 200
    assert client.get("/api/services/bookings", headers=_auth(seeded_data["tokens"]["provider"])).status_code == 200


# ---------------------------------------------------------------------------
# D. Owner Workflow Preservation Regression Tests
# ---------------------------------------------------------------------------


def test_existing_owner_login_dashboard_tiers_and_role_separation_preserved(
    client, db_session, seeded_data, monkeypatch
):
    """Verify Owner login, dashboard, Tier 1/2/3 workflow, notifications, and Owner-only isolation remain unchanged."""
    import agents.complaint_agent as ca
    import agents.emergency_agent as ea
    from tests.test_tier_workflow import _mock_agents

    mgr, mgr_tok = _make_user(
        db_session, email="mgr_sep@example.com", role=Role.manager, name="Mgr Separate"
    )
    seeded_data["prop_a"].manager_id = mgr.id
    db_session.commit()

    # 1. Owner and Manager have separate role tokens; Manager cannot access Owner-only APIs
    owner_login = client.post(
        "/api/v1/auth/login",
        json={"email": seeded_data["owner_a"].email, "password": "pass1234"},
    )
    assert owner_login.status_code == 200
    owner_tok = owner_login.json()["access_token"]
    assert owner_login.json()["user"]["role"] == "property_owner"
    assert owner_login.json()["user"]["legacy_role"] == "owner"

    assert client.get("/api/v1/owner/dashboard", headers=_auth(owner_tok)).status_code == 200
    assert client.get("/api/v1/owner/dashboard", headers=_auth(mgr_tok)).status_code == 403
    assert client.get("/api/v1/owner/managers", headers=_auth(mgr_tok)).status_code == 403
    assert (
        client.patch(
            "/api/v1/auth/owner/threshold",
            headers=_auth(mgr_tok),
            json={"approval_threshold_aed": 1000},
        ).status_code
        == 403
    )

    # 2. Tier 3 Owner-managed workflow (triage -> tenant approval -> owner approval -> tech accept -> authorized)
    _mock_agents(
        monkeypatch,
        issue_type="plumbing",
        severity="routine",
        required_skill="plumber",
        is_emergency=False,
    )
    monkeypatch.setattr(ca, "_create_groq_llm", ca._create_groq_llm)  # already mocked by _mock_agents
    monkeypatch.setattr(ea, "_create_groq_llm", ea._create_groq_llm)

    triage = client.post(
        "/api/ai/triage",
        headers=_auth(seeded_data["tokens"]["tenant_a"]),
        json={
            "property_id": seeded_data["prop_a"].id,
            "unit_id": seeded_data["unit_a"].id,
            "complaint_text": "Bathroom tap drips slightly.",
        },
    )
    assert triage.status_code == 200
    bid = triage.json()["booking_id"]
    wf = triage.json()["workflow"]
    assert wf["tier"] == "Tier 3 - Routine"
    assert wf["owner_notified"] is True
    assert wf["owner_approval_required"] is True

    # Manager still blocked from Owner Tier 3 approval; Owner approves cleanly
    assert (
        client.post(
            f"/api/ai/bookings/{bid}/owner-approval",
            headers=_auth(mgr_tok),
            json={"decision": "approved"},
        ).status_code
        == 403
    )
    assert (
        client.post(
            f"/api/ai/bookings/{bid}/tenant-approval",
            headers=_auth(seeded_data["tokens"]["tenant_a"]),
            json={"decision": "approved"},
        ).status_code
        == 200
    )
    o_app = client.post(
        f"/api/ai/bookings/{bid}/owner-approval",
        headers=_auth(owner_tok),
        json={"decision": "approved", "note": "Approved by owner"},
    )
    assert o_app.status_code == 200
    assert o_app.json()["owner_approval_status"] == "approved"
    assert o_app.json()["owner_notified"] is True


# ---------------------------------------------------------------------------
# E. Phase 2 Step 1.1 Regression & Concurrency Hardening Tests
# ---------------------------------------------------------------------------


def test_invitation_acceptance_resets_authority_to_owner(client, db_session, seeded_data):
    """Manager invitation acceptance replaces previous active manager and resets management_authority='owner'."""
    owner_tok = seeded_data["tokens"]["owner_a"]
    prop = seeded_data["prop_a"]
    mgr_1, _ = _make_user(db_session, email="mgr1_inv@example.com", role=Role.manager, name="Mgr 1")
    mgr_2, mgr_2_tok = _make_user(db_session, email="mgr2_inv@example.com", role=Role.manager, name="Mgr 2")

    assert (
        client.post(
            f"/api/v1/properties/{prop.id}/manager-assignments",
            headers=_auth(owner_tok),
            json={"manager_id": mgr_1.id},
        ).status_code
        == 201
    )
    assert (
        client.patch(
            f"/api/v1/properties/{prop.id}",
            headers=_auth(owner_tok),
            json={"management_authority": "manager"},
        ).status_code
        == 200
    )

    invite = client.post(
        "/api/v1/owner/managers/invite",
        headers=_auth(owner_tok),
        json={
            "name": mgr_2.name,
            "email": mgr_2.email,
            "property_ids": [prop.id],
        },
    )
    assert invite.status_code == 201
    assignment_id = invite.json()["assignments"][0]["id"]

    accept = client.patch(
        f"/api/v1/manager-assignments/{assignment_id}",
        headers=_auth(mgr_2_tok),
        json={"status": "active"},
    )
    assert accept.status_code == 200
    assert accept.json()["status"] == "active"

    db_session.expire_all()
    prop_db = db_session.get(Property, prop.id)
    assert prop_db.manager_id == mgr_2.id
    assert prop_db.management_authority == ManagementAuthority.owner

    active_rows = (
        db_session.query(ManagerAssignment)
        .filter(ManagerAssignment.property_id == prop.id, ManagerAssignment.status == "active")
        .all()
    )
    assert len(active_rows) == 1
    assert active_rows[0].manager_id == mgr_2.id

    ended_mgr1 = (
        db_session.query(ManagerAssignment)
        .filter(
            ManagerAssignment.property_id == prop.id,
            ManagerAssignment.manager_id == mgr_1.id,
        )
        .one()
    )
    assert ended_mgr1.status == "ended"


def test_v1_partial_patch_preserves_manager_authority(client, db_session, seeded_data):
    """Partial PATCH /api/v1/properties/{id} without management_authority preserves existing authority."""
    owner_tok = seeded_data["tokens"]["owner_a"]
    prop = seeded_data["prop_a"]
    mgr, mgr_tok = _make_user(db_session, email="mgr_patch_v1@example.com", role=Role.manager)

    assert (
        client.post(
            f"/api/v1/properties/{prop.id}/manager-assignments",
            headers=_auth(owner_tok),
            json={"manager_id": mgr.id},
        ).status_code
        == 201
    )
    assert (
        client.patch(
            f"/api/v1/properties/{prop.id}",
            headers=_auth(owner_tok),
            json={"management_authority": "manager"},
        ).status_code
        == 200
    )

    owner_patch = client.patch(
        f"/api/v1/properties/{prop.id}",
        headers=_auth(owner_tok),
        json={"summary": "Updated summary only"},
    )
    assert owner_patch.status_code == 200
    assert owner_patch.json()["management_authority"] == "manager"

    mgr_patch = client.patch(
        f"/api/v1/properties/{prop.id}",
        headers=_auth(mgr_tok),
        json={"cooling_system": "Chiller District"},
    )
    assert mgr_patch.status_code == 200
    assert mgr_patch.json()["management_authority"] == "manager"


def test_admin_and_super_admin_can_modify_authority_while_agent_is_blocked(
    client, db_session, seeded_data
):
    """super_admin and admin can set management_authority, whereas Role.agent is rejected with 403."""
    prop = seeded_data["prop_a"]
    mgr, _ = _make_user(db_session, email="mgr_adm@example.com", role=Role.manager)
    _, admin_tok = _make_user(db_session, email="admin_auth@example.com", role=Role.admin)
    _, sa_tok = _make_user(db_session, email="sa_auth@example.com", role=Role.super_admin)
    _, agent_tok = _make_user(db_session, email="agent_auth@example.com", role=Role.agent)

    # Agent blocked on POST /api/properties with management_authority="manager"
    agent_create = client.post(
        "/api/properties",
        headers=_auth(agent_tok),
        json={
            "title": "Agent Authority Block",
            "property_type": "apartment",
            "area": "Downtown",
            "bedrooms": 2,
            "rent_amount": 2500.0,
            "owner_id": seeded_data["owner_a"].id,
            "manager_id": mgr.id,
            "management_authority": "manager",
        },
    )
    assert agent_create.status_code == 403

    # Assign manager and test Role.agent blocked on PUT /api/properties/{id}
    assert (
        client.put(
            f"/api/properties/{prop.id}",
            headers=_auth(admin_tok),
            json={"manager_id": mgr.id},
        ).status_code
        == 200
    )
    assert (
        client.put(
            f"/api/properties/{prop.id}",
            headers=_auth(agent_tok),
            json={"management_authority": "manager"},
        ).status_code
        == 403
    )
    # Agent CAN still update non-authority fields on /api/properties/{id}
    assert (
        client.put(
            f"/api/properties/{prop.id}",
            headers=_auth(agent_tok),
            json={"description": "Agent operational note"},
        ).status_code
        == 200
    )

    # Role.admin sets management_authority="manager" via PUT /api/properties/{id}
    admin_res = client.put(
        f"/api/properties/{prop.id}",
        headers=_auth(admin_tok),
        json={"management_authority": "manager"},
    )
    assert admin_res.status_code == 200
    assert admin_res.json()["management_authority"] == "manager"

    # Role.super_admin resets management_authority="owner" via PATCH /api/v1/properties/{id}
    sa_res = client.patch(
        f"/api/v1/properties/{prop.id}",
        headers=_auth(sa_tok),
        json={"management_authority": "owner"},
    )
    assert sa_res.status_code == 200
    assert sa_res.json()["management_authority"] == "owner"


def test_inactive_manager_rejected_for_assignment_invitation_and_authority(
    client, db_session, seeded_data
):
    """Inactive managers cannot be assigned, invited, or granted management_authority='manager'."""
    owner_tok = seeded_data["tokens"]["owner_a"]
    prop = seeded_data["prop_a"]
    inactive_mgr, _ = _make_user(
        db_session, email="inactive_mgr@example.com", role=Role.manager, is_active=False
    )

    assert (
        client.post(
            "/api/properties",
            headers=_auth(owner_tok),
            json={
                "title": "Inactive Mgr Prop",
                "property_type": "villa",
                "area": "Jumeirah",
                "bedrooms": 3,
                "rent_amount": 5000.0,
                "manager_id": inactive_mgr.id,
            },
        ).status_code
        == 400
    )
    assert (
        client.put(
            f"/api/properties/{prop.id}",
            headers=_auth(owner_tok),
            json={"manager_id": inactive_mgr.id},
        ).status_code
        == 400
    )
    assert (
        client.post(
            f"/api/v1/properties/{prop.id}/manager-assignments",
            headers=_auth(owner_tok),
            json={"manager_id": inactive_mgr.id},
        ).status_code
        == 400
    )
    assert (
        client.post(
            "/api/v1/owner/managers/invite",
            headers=_auth(owner_tok),
            json={
                "name": inactive_mgr.name,
                "email": inactive_mgr.email,
                "property_ids": [prop.id],
            },
        ).status_code
        == 400
    )

    # Assign an active manager, grant authority, then deactivate manager and attempt re-grant
    active_mgr, _ = _make_user(
        db_session, email="becomes_inactive@example.com", role=Role.manager, is_active=True
    )
    assert (
        client.post(
            f"/api/v1/properties/{prop.id}/manager-assignments",
            headers=_auth(owner_tok),
            json={"manager_id": active_mgr.id},
        ).status_code
        == 201
    )
    active_mgr.is_active = False
    db_session.commit()

    auth_resp = client.patch(
        f"/api/v1/properties/{prop.id}",
        headers=_auth(owner_tok),
        json={"management_authority": "manager"},
    )
    assert auth_resp.status_code == 400


def test_tenant_and_technician_logout_revokes_tokens_across_auth_families(
    client, db_session, seeded_data
):
    """Tenant and Technician tokens are immediately invalidated on logout across /api and /api/v1 routes."""
    ten_tok = seeded_data["tokens"]["tenant_a"]
    tech_tok = seeded_data["tokens"]["provider"]

    assert client.post("/api/auth/logout", headers=_auth(ten_tok)).status_code == 200
    assert client.post("/api/v1/auth/logout", headers=_auth(tech_tok)).status_code == 200

    assert client.get("/api/auth/me", headers=_auth(ten_tok)).status_code == 401
    assert client.get("/api/maintenance", headers=_auth(ten_tok)).status_code == 401
    assert client.get("/api/auth/me", headers=_auth(tech_tok)).status_code == 401
    assert client.get("/api/services/bookings", headers=_auth(tech_tok)).status_code == 401


def test_legacy_token_without_jti_remains_accepted_and_logout_is_graceful(
    client, seeded_data
):
    """Tokens issued before `jti` support continue authenticating and exit cleanly on /logout."""
    owner = seeded_data["owner_a"]
    legacy_payload = {
        "sub": str(owner.id),
        "role": owner.role.value,
        "exp": 4102444800,  # Year 2100
    }
    legacy_token = jwt.encode(legacy_payload, settings.SECRET_KEY, algorithm="HS256")

    assert client.get("/api/auth/me", headers=_auth(legacy_token)).status_code == 200
    assert client.get("/api/v1/owner/dashboard", headers=_auth(legacy_token)).status_code == 200

    logout_resp = client.post("/api/auth/logout", headers=_auth(legacy_token))
    assert logout_resp.status_code == 200


def test_sequential_reassignment_and_unique_active_constraint(client, db_session, seeded_data):
    """Repeated reassignment keeps strictly one active ManagerAssignment and DB enforces unique active constraint."""
    owner = seeded_data["owner_a"]
    owner_tok = seeded_data["tokens"]["owner_a"]
    prop = seeded_data["prop_a"]
    mgr_1, _ = _make_user(db_session, email="seq1@example.com", role=Role.manager)
    mgr_2, _ = _make_user(db_session, email="seq2@example.com", role=Role.manager)
    mgr_3, _ = _make_user(db_session, email="seq3@example.com", role=Role.manager)

    assert (
        client.post(
            f"/api/v1/properties/{prop.id}/manager-assignments",
            headers=_auth(owner_tok),
            json={"manager_id": mgr_1.id},
        ).status_code
        == 201
    )
    assert (
        client.put(
            f"/api/properties/{prop.id}",
            headers=_auth(owner_tok),
            json={"manager_id": mgr_2.id},
        ).status_code
        == 200
    )
    assert (
        client.post(
            f"/api/v1/properties/{prop.id}/manager-assignments",
            headers=_auth(owner_tok),
            json={"manager_id": mgr_3.id},
        ).status_code
        == 201
    )

    all_rows = (
        db_session.query(ManagerAssignment)
        .filter(ManagerAssignment.property_id == prop.id)
        .order_by(ManagerAssignment.id.asc())
        .all()
    )
    assert len(all_rows) == 3
    assert [r.status for r in all_rows] == ["ended", "ended", "active"]
    assert all_rows[-1].manager_id == mgr_3.id

    # Direct DB uniqueness check: a second 'active' row for the same property must be rejected by DB index.
    db_session.add(
        ManagerAssignment(
            owner_id=owner.id,
            property_id=prop.id,
            manager_id=mgr_1.id,
            status="active",
        )
    )
    with pytest.raises(IntegrityError):
        db_session.flush()
    db_session.rollback()


def test_serialized_removal_and_authority_update_never_orphan_manager_authority(
    tmp_path, seeded_data
):
    """Serialized concurrent manager removal + authority='manager' never leaves manager authority without an active manager."""
    from fastapi.testclient import TestClient
    from app.database import get_db
    from app.main import app

    db_file = tmp_path / "concurrent_prop.db"
    engine = create_engine(
        f"sqlite:///{db_file}",
        connect_args={"check_same_thread": False},
    )
    TestingSessionLocal = sessionmaker(autocommit=False, autoflush=False, bind=engine)
    Base.metadata.create_all(bind=engine)

    with TestingSessionLocal() as db:
        owner = User(
            name="Conc Owner",
            email="conc_owner@example.com",
            phone="5551000",
            password_hash=hash_password("StrongPass123!"),
            role=Role.owner,
            is_active=True,
        )
        mgr = User(
            name="Conc Mgr",
            email="conc_mgr@example.com",
            phone="5552000",
            password_hash=hash_password("StrongPass123!"),
            role=Role.manager,
            is_active=True,
        )
        db.add_all([owner, mgr])
        db.flush()
        prop = Property(
            owner_id=owner.id,
            manager_id=mgr.id,
            management_authority=ManagementAuthority.owner,
            title="Concurrency Villa",
            property_type="villa",
            area="Marina",
            bedrooms=3,
            rent_amount=4000.0,
            status=PropertyStatus.available,
        )
        db.add(prop)
        db.flush()
        assign = ManagerAssignment(
            owner_id=owner.id,
            property_id=prop.id,
            manager_id=mgr.id,
            status="active",
            assigned_by_user_id=owner.id,
        )
        db.add(assign)
        db.commit()
        owner_tok = create_token(owner.id, owner.role.value)
        prop_id = prop.id
        assign_id = assign.id

    def override_get_db():
        s = TestingSessionLocal()
        try:
            yield s
        finally:
            s.close()

    app.dependency_overrides[get_db] = override_get_db
    try:
        def _set_authority():
            with TestClient(app) as c:
                return c.patch(
                    f"/api/v1/properties/{prop_id}",
                    headers=_auth(owner_tok),
                    json={"management_authority": "manager"},
                ).status_code

        def _end_assignment():
            with TestClient(app) as c:
                return c.post(
                    f"/api/v1/manager-assignments/{assign_id}/end",
                    headers=_auth(owner_tok),
                    json={"status": "ended", "end_reason": "Concurrent removal"},
                ).status_code

        with ThreadPoolExecutor(max_workers=2) as pool:
            f1 = pool.submit(_set_authority)
            f2 = pool.submit(_end_assignment)
            s1, s2 = f1.result(timeout=10), f2.result(timeout=10)

        assert s2 == 200
        assert s1 in (200, 400)

        with TestingSessionLocal() as verify_db:
            final_prop = verify_db.get(Property, prop_id)
            active_count = (
                verify_db.query(ManagerAssignment)
                .filter(
                    ManagerAssignment.property_id == prop_id,
                    ManagerAssignment.status == "active",
                )
                .count()
            )
            assert active_count == 0
            assert final_prop.manager_id is None
            assert final_prop.management_authority == ManagementAuthority.owner
    finally:
        app.dependency_overrides.clear()
        engine.dispose()


def test_owner_tier1_and_tier2_workflows_remain_intact_under_owner_authority(
    client, db_session, seeded_data, monkeypatch
):
    """Owner workflow preservation across Tier 1 (critical) and Tier 2 (urgent) under management_authority='owner'."""
    from tests.test_tier_workflow import _mock_agents

    owner_tok = seeded_data["tokens"]["owner_a"]
    prop = seeded_data["prop_a"]
    unit = seeded_data["unit_a"]
    ten_tok = seeded_data["tokens"]["tenant_a"]

    assert prop.management_authority == ManagementAuthority.owner

    # Tier 1: Critical -> auto-dispatches & notifies owner immediately without owner approval gate
    _mock_agents(
        monkeypatch,
        issue_type="electrical",
        severity="critical",
        required_skill="electrician",
        is_emergency=True,
        emergency_type="electrical_hazard",
    )
    t1 = client.post(
        "/api/ai/triage",
        headers=_auth(ten_tok),
        json={
            "property_id": prop.id,
            "unit_id": unit.id,
            "complaint_text": "Sparks and smoke coming out of the main electrical panel!",
        },
    )
    assert t1.status_code == 200
    assert t1.json()["workflow"]["tier"] == "Tier 1 - Critical"
    assert t1.json()["workflow"]["owner_notified"] is True

    # Tier 2: Urgent -> owner notified & tenant approval gates repair without owner-approval blocking
    _mock_agents(
        monkeypatch,
        issue_type="plumbing",
        severity="urgent",
        required_skill="plumber",
        is_emergency=False,
    )
    t2 = client.post(
        "/api/ai/triage",
        headers=_auth(ten_tok),
        json={
            "property_id": prop.id,
            "unit_id": unit.id,
            "complaint_text": "Kitchen sink pipe is actively leaking onto cabinet.",
        },
    )
    assert t2.status_code == 200
    bid2 = t2.json()["booking_id"]
    assert t2.json()["workflow"]["tier"] == "Tier 2 - Urgent"
    assert t2.json()["workflow"]["owner_notified"] is True
    assert t2.json()["workflow"]["tenant_approval_required"] is True
    assert t2.json()["workflow"]["owner_approval_required"] is False

    t2_app = client.post(
        f"/api/ai/bookings/{bid2}/tenant-approval",
        headers=_auth(ten_tok),
        json={"decision": "approved", "note": "Tenant approves urgent visit"},
    )
    assert t2_app.status_code == 200
    assert t2_app.json()["tenant_approval_status"] == "approved"

    # Tier 3: Routine -> owner rejection path still works cleanly under owner authority
    _mock_agents(
        monkeypatch,
        issue_type="plumbing",
        severity="routine",
        required_skill="plumber",
        is_emergency=False,
    )
    t3 = client.post(
        "/api/ai/triage",
        headers=_auth(ten_tok),
        json={
            "property_id": prop.id,
            "unit_id": unit.id,
            "complaint_text": "Minor tap drip in guest bathroom.",
        },
    )
    assert t3.status_code == 200
    bid3 = t3.json()["booking_id"]
    assert t3.json()["workflow"]["tier"] == "Tier 3 - Routine"
    assert t3.json()["workflow"]["owner_approval_required"] is True
    assert (
        client.post(
            f"/api/ai/bookings/{bid3}/tenant-approval",
            headers=_auth(ten_tok),
            json={"decision": "approved"},
        ).status_code
        == 200
    )
    reject = client.post(
        f"/api/ai/bookings/{bid3}/owner-approval",
        headers=_auth(owner_tok),
        json={"decision": "rejected", "note": "Covered by building warranty"},
    )
    assert reject.status_code == 200
    assert reject.json()["owner_approval_status"] == "rejected"
    assert reject.json()["owner_notified"] is True

    dash = client.get("/api/v1/owner/dashboard", headers=_auth(owner_tok))
    assert dash.status_code == 200
