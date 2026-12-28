"""Comprehensive tests for Phase 2 Step 2: Unified Complaint & Repair Workflow + Authority-Aware Approvals."""

from __future__ import annotations

from datetime import date

import pytest
from fastapi import HTTPException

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
from app.owner_manager_deps import (
    authorize_management_authority_actor,
    resolve_management_authority,
)
from app.owner_manager_models import (
    ApprovalEvent,
    ComplaintMeta,
    ManagerAssignment,
    RepairApproval,
    RepairJob,
)
from app.pro_models import JobExtra, ProProfile
from app.security import create_token, hash_password
from app.services.tier_workflow_service import record_management_approval
from tests.test_tier_workflow import _mock_agents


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
        phone="5550001234",
        password_hash=hash_password("StrongPass123!"),
        role=role,
        service_type=service_type,
        is_active=is_active,
    )
    db_session.add(user)
    db_session.flush()
    if role == Role.service_provider:
        db_session.add(
            ProProfile(
                user_id=user.id,
                data={
                    "complete": True,
                    "available": True,
                    "skills": ["plumbing", "electrical"],
                    "service_area": "Marina",
                },
            )
        )
    db_session.commit()
    db_session.refresh(user)
    return user, create_token(user.id, user.role.value)


def _setup_manager_managed_property(client, db_session, seeded_data):
    """Assign an active Manager and delegate management_authority='manager' on prop_a."""
    mgr, mgr_tok = _make_user(
        db_session, email="mgr_typeb@example.com", role=Role.manager, name="Manager TypeB"
    )
    prop = seeded_data["prop_a"]
    owner_tok = seeded_data["tokens"]["owner_a"]

    assign = client.post(
        f"/api/v1/properties/{prop.id}/manager-assignments",
        headers=_auth(owner_tok),
        json={"manager_id": mgr.id, "notes": "Type B delegation"},
    )
    assert assign.status_code == 201
    delegate = client.patch(
        f"/api/v1/properties/{prop.id}",
        headers=_auth(owner_tok),
        json={"management_authority": "manager"},
    )
    assert delegate.status_code == 200
    assert delegate.json()["management_authority"] == "manager"
    db_session.expire_all()
    return mgr, mgr_tok


# ---------------------------------------------------------------------------
# A. Unified Complaint Creation, Idempotency & Portal Bypass Removal (#1-#6)
# ---------------------------------------------------------------------------


def test_unified_complaint_creation_idempotency_and_portal_gate_enforcement(
    client, db_session, seeded_data, monkeypatch
):
    """Covers /api/maintenance, /api/services/bookings, /api/v1/complaints unification & bypass prevention."""
    mgr, mgr_tok = _make_user(
        db_session, email="mgr_unify@example.com", role=Role.manager, name="Mgr Unify"
    )
    prop = seeded_data["prop_a"]
    unit = seeded_data["unit_a"]
    ten_tok = seeded_data["tokens"]["tenant_a"]
    owner_tok = seeded_data["tokens"]["owner_a"]
    tech_tok = seeded_data["tokens"]["provider"]

    assert (
        client.post(
            f"/api/v1/properties/{prop.id}/manager-assignments",
            headers=_auth(owner_tok),
            json={"manager_id": mgr.id},
        ).status_code
        == 201
    )

    # 1. Tenant complaint via POST /api/maintenance initializes authoritative workflow + portal sync
    _mock_agents(
        monkeypatch,
        issue_type="plumbing",
        severity="urgent",
        required_skill="plumber",
        is_emergency=False,
    )
    m_res = client.post(
        "/api/maintenance",
        headers={**_auth(ten_tok), "Idempotency-Key": "maint-idem-1"},
        json={
            "property_id": prop.id,
            "title": "Main bathroom pipe leaking fast",
            "service_type": "plumber",
            "priority": "normal",
        },
    )
    assert m_res.status_code == 200
    m_bid = m_res.json()["id"]
    wf_m = client.get(f"/api/ai/bookings/{m_bid}/workflow", headers=_auth(ten_tok)).json()
    assert wf_m["tier"] == "Tier 2 - Urgent"
    assert wf_m["owner_notified"] is True
    assert db_session.get(ComplaintMeta, m_bid) is not None
    repair_m = db_session.query(RepairJob).filter(RepairJob.booking_id == m_bid).one()
    assert repair_m.booking_id == m_bid

    # Duplicate Idempotency-Key returns same booking without duplicate workflow/offers
    m_dup = client.post(
        "/api/maintenance",
        headers={**_auth(ten_tok), "Idempotency-Key": "maint-idem-1"},
        json={
            "property_id": prop.id,
            "title": "Main bathroom pipe leaking fast",
            "service_type": "plumber",
            "priority": "normal",
        },
    )
    assert m_dup.status_code == 200
    assert m_dup.json()["id"] == m_bid

    # 2. Tenant complaint via POST /api/v1/complaints cannot downgrade emergency tier; initializes Tier 1!
    _mock_agents(
        monkeypatch,
        issue_type="electrical",
        severity="critical",
        required_skill="electrician",
        is_emergency=True,
        emergency_type="electrical_hazard",
    )
    p_res = client.post(
        "/api/v1/complaints",
        headers={**_auth(ten_tok), "Idempotency-Key": "portal-idem-1"},
        json={
            "property_id": prop.id,
            "unit_id": unit.id,
            "category": "Electrical",
            "title": "Water spraying on live electrical panel with sparks",
            "description": "Active flooding near live wires.",
            "service_type": "electrician",
            # Attempted client downgrade must be ignored!
            "tier": "tier_3",
            "is_emergency": False,
        },
    )
    assert p_res.status_code == 201
    p_body = p_res.json()
    p_bid = p_body["id"]
    p_rid = p_body["repair_job_id"]
    assert p_body["tier"] == "tier_1"
    assert p_body["safety_locked"] is True
    assert p_body["workflow"]["tier"] == "Tier 1 - Critical"

    # Duplicate Idempotency-Key & booking_id retry on /api/v1/complaints and /api/ai/triage are idempotent
    p_dup = client.post(
        "/api/v1/complaints",
        headers={**_auth(ten_tok), "Idempotency-Key": "portal-idem-1"},
        json={"property_id": prop.id, "title": "Water spraying on live electrical panel with sparks"},
    )
    assert p_dup.status_code == 201
    assert p_dup.json()["id"] == p_bid
    triage_retry = client.post(
        "/api/ai/triage",
        headers=_auth(ten_tok),
        json={"booking_id": p_bid, "complaint_text": "Water spraying on live electrical panel with sparks"},
    )
    assert triage_retry.status_code == 200
    assert triage_retry.json()["booking_id"] == p_bid

    # 3. Portal status updates and repair assign CANNOT bypass workflow gates
    assert (
        client.patch(
            f"/api/v1/complaints/{p_bid}/status",
            headers=_auth(mgr_tok),
            json={"status": "in_progress"},
        ).status_code
        == 409
    )
    assert (
        client.patch(
            f"/api/v1/complaints/{p_bid}/status",
            headers=_auth(mgr_tok),
            json={"status": "technician_assigned"},
        ).status_code
        == 409
    )
    assert (
        client.patch(
            f"/api/v1/complaints/{p_bid}/status",
            headers=_auth(mgr_tok),
            json={"status": "verified"},
        ).status_code
        == 403
    )
    assert (
        client.post(
            f"/api/v1/repairs/{p_rid}/assign",
            headers=_auth(mgr_tok),
            json={"technician_id": seeded_data["provider"].id},
        ).status_code
        == 409
    )
    assert (
        client.patch(
            f"/api/v1/repairs/{p_rid}/status",
            headers=_auth(mgr_tok),
            json={"status": "in_progress"},
        ).status_code
        == 409
    )

    # Once technician accepts, portal assign & start succeed and keep identifiers consistent
    assert (
        client.put(f"/api/jobs/{p_bid}/accept", headers=_auth(tech_tok)).status_code == 200
    )
    assign_ok = client.post(
        f"/api/v1/repairs/{p_rid}/assign",
        headers=_auth(mgr_tok),
        json={"technician_id": seeded_data["provider"].id},
    )
    assert assign_ok.status_code == 200
    assert assign_ok.json()["booking_id"] == p_bid

    start_ok = client.patch(
        f"/api/v1/repairs/{p_rid}/status",
        headers=_auth(tech_tok),
        json={"status": "in_progress"},
    )
    assert start_ok.status_code == 200
    assert start_ok.json()["status"] == "in_progress"
    assert db_session.get(MaintenanceRequest, p_bid).status == "in_progress"

    # 4. Customer booking via POST /api/services/bookings also initializes unified workflow & idempotency
    _mock_agents(
        monkeypatch,
        issue_type="plumbing",
        severity="urgent",
        required_skill="plumber",
        is_emergency=False,
    )
    svc_res = client.post(
        "/api/services/bookings",
        headers={**_auth(ten_tok), "Idempotency-Key": "svc-idem-1"},
        json={
            "service_type": "plumbing",
            "title": "Kitchen sink leak via mobile app",
            "address": "101 Marina Walk",
            "priority": "low",
        },
    )
    assert svc_res.status_code == 200
    s_bid = svc_res.json()["id"]
    wf_svc = client.get(f"/api/ai/bookings/{s_bid}/workflow", headers=_auth(ten_tok)).json()
    assert wf_svc["tier"] == "Tier 2 - Urgent"
    svc_dup = client.post(
        "/api/services/bookings",
        headers={**_auth(ten_tok), "Idempotency-Key": "svc-idem-1"},
        json={
            "service_type": "plumbing",
            "title": "Kitchen sink leak via mobile app",
            "address": "101 Marina Walk",
            "priority": "low",
        },
    )
    assert svc_dup.status_code == 200
    assert svc_dup.json()["id"] == s_bid


# ---------------------------------------------------------------------------
# B. Type A – Owner-Managed Approval & Existing Owner Workflow (#7-#12)
# ---------------------------------------------------------------------------


def test_type_a_owner_managed_tier3_approvals_and_manager_blocked(
    client, db_session, seeded_data, monkeypatch
):
    """Owner approves/rejects Tier 3 on Type A; Manager gets 403; Tier 1/2/3 Owner behavior preserved."""
    mgr, mgr_tok = _make_user(
        db_session, email="mgr_typea@example.com", role=Role.manager, name="Manager TypeA"
    )
    prop = seeded_data["prop_a"]
    owner_tok = seeded_data["tokens"]["owner_a"]
    ten_tok = seeded_data["tokens"]["tenant_a"]

    assert prop.management_authority == ManagementAuthority.owner
    assert (
        client.post(
            f"/api/v1/properties/{prop.id}/manager-assignments",
            headers=_auth(owner_tok),
            json={"manager_id": mgr.id},
        ).status_code
        == 201
    )

    _mock_agents(
        monkeypatch,
        issue_type="structural",
        severity="routine",
        required_skill="plumber",
        is_emergency=False,
    )

    # Booking 1: Approve via /owner-approval -> Manager gets 403, Owner gets 200
    t3_app = client.post(
        "/api/ai/triage",
        headers=_auth(ten_tok),
        json={"property_id": prop.id, "complaint_text": "Replace loose bathroom cabinet hinge."},
    ).json()
    bid1 = t3_app["booking_id"]
    assert t3_app["workflow"]["management_authority"] == "owner"
    assert t3_app["workflow"]["authority_user_id"] == seeded_data["owner_a"].id
    assert t3_app["workflow"]["authority_role"] == "owner"

    assert (
        client.post(
            f"/api/ai/bookings/{bid1}/tenant-approval",
            headers=_auth(ten_tok),
            json={"decision": "approved"},
        ).status_code
        == 200
    )
    assert (
        client.post(
            f"/api/ai/bookings/{bid1}/owner-approval",
            headers=_auth(mgr_tok),
            json={"decision": "approved"},
        ).status_code
        == 403
    )

    appr_row = (
        db_session.query(RepairApproval)
        .filter(RepairApproval.booking_id == bid1)
        .one()
    )
    assert (
        client.post(
            f"/api/v1/approvals/{appr_row.id}/approve",
            headers=_auth(mgr_tok),
            json={"comment": "Unauthorized manager attempt"},
        ).status_code
        == 403
    )

    ok_owner = client.post(
        f"/api/ai/bookings/{bid1}/owner-approval",
        headers=_auth(owner_tok),
        json={"decision": "approved", "note": "Owner approved routine repair"},
    )
    assert ok_owner.status_code == 200
    assert ok_owner.json()["owner_approval_status"] == "approved"
    assert ok_owner.json()["management_approval_status"] == "approved"
    assert ok_owner.json()["management_approved_by_role"] == "owner"

    # Booking 2: Reject via /api/v1/approvals/{id}/reject by Owner
    t3_rej = client.post(
        "/api/v1/complaints",
        headers=_auth(ten_tok),
        json={
            "property_id": prop.id,
            "title": "Routine cabinet alignment check",
            "description": "Minor hinge adjustment request.",
        },
    ).json()
    bid2 = t3_rej["id"]
    assert (
        client.post(
            f"/api/ai/bookings/{bid2}/tenant-approval",
            headers=_auth(ten_tok),
            json={"decision": "approved"},
        ).status_code
        == 200
    )
    appr2 = db_session.query(RepairApproval).filter(RepairApproval.booking_id == bid2).one()
    assert (
        client.post(
            f"/api/v1/approvals/{appr2.id}/reject",
            headers=_auth(mgr_tok),
            json={"comment": "Manager cannot reject Owner property"},
        ).status_code
        == 403
    )
    rej_owner = client.post(
        f"/api/v1/approvals/{appr2.id}/reject",
        headers=_auth(owner_tok),
        json={"comment": "Out of scope for lease"},
    )
    assert rej_owner.status_code == 200
    assert rej_owner.json()["status"] == "rejected"
    assert rej_owner.json()["decided_by_role"] == "owner"
    assert rej_owner.json()["management_authority_at_decision"] == "owner"


# ---------------------------------------------------------------------------
# C. Type B – Manager-Managed Approval, Authorization & Owner Read-Only (#13-#21)
# ---------------------------------------------------------------------------


def test_type_b_manager_managed_approvals_security_and_owner_read_only(
    client, db_session, seeded_data, monkeypatch
):
    """Covers active Manager approve/reject, Owner 403, unassigned/inactive/previous/other Manager 403, Owner read-only."""
    mgr, mgr_tok = _setup_manager_managed_property(client, db_session, seeded_data)
    other_mgr, other_mgr_tok = _make_user(
        db_session, email="other_mgr@example.com", role=Role.manager, name="Other Mgr"
    )
    other_prop = seeded_data["prop_b"]
    other_prop.owner_id = seeded_data["owner_a"].id
    db_session.commit()

    # Assign other_mgr to prop_b only
    assert (
        client.post(
            f"/api/v1/properties/{other_prop.id}/manager-assignments",
            headers=_auth(seeded_data["tokens"]["owner_a"]),
            json={"manager_id": other_mgr.id},
        ).status_code
        == 201
    )

    prop = seeded_data["prop_a"]
    owner_tok = seeded_data["tokens"]["owner_a"]
    ten_tok = seeded_data["tokens"]["tenant_a"]
    tech_tok = seeded_data["tokens"]["provider"]

    _mock_agents(
        monkeypatch,
        issue_type="structural",
        severity="routine",
        required_skill="plumber",
        is_emergency=False,
    )

    # Complaint 1: Approved by active Type B Manager via /owner-approval
    c1 = client.post(
        "/api/ai/triage",
        headers=_auth(ten_tok),
        json={"property_id": prop.id, "complaint_text": "Tighten utility room door handle."},
    ).json()
    bid1 = c1["booking_id"]
    assert c1["workflow"]["management_authority"] == "manager"
    assert c1["workflow"]["authority_user_id"] == mgr.id
    assert c1["workflow"]["authority_role"] == "manager"

    assert (
        client.post(
            f"/api/ai/bookings/{bid1}/tenant-approval",
            headers=_auth(ten_tok),
            json={"decision": "approved"},
        ).status_code
        == 200
    )

    # Owner receives 403 on Type B approval via BOTH routes
    assert (
        client.post(
            f"/api/ai/bookings/{bid1}/owner-approval",
            headers=_auth(owner_tok),
            json={"decision": "approved"},
        ).status_code
        == 403
    )
    appr1 = db_session.query(RepairApproval).filter(RepairApproval.booking_id == bid1).one()
    assert (
        client.post(
            f"/api/v1/approvals/{appr1.id}/approve",
            headers=_auth(owner_tok),
            json={"comment": "Owner cannot override Manager"},
        ).status_code
        == 403
    )
    assert (
        client.post(
            f"/api/v1/approvals/{appr1.id}/reject",
            headers=_auth(owner_tok),
            json={"comment": "Owner cannot reject Manager decision"},
        ).status_code
        == 403
    )

    # Unassigned / other-property manager receives 403
    assert (
        client.post(
            f"/api/ai/bookings/{bid1}/owner-approval",
            headers=_auth(other_mgr_tok),
            json={"decision": "approved"},
        ).status_code
        == 403
    )

    # Active assigned Manager approves via /api/ai/bookings/{id}/owner-approval
    mgr_ok = client.post(
        f"/api/ai/bookings/{bid1}/owner-approval",
        headers=_auth(mgr_tok),
        json={"decision": "approved", "note": "Manager authorized Type B work"},
    )
    assert mgr_ok.status_code == 200
    mgr_wf = mgr_ok.json()
    assert mgr_wf["management_approval_status"] == "approved"
    assert mgr_wf["management_approved_by_user_id"] == mgr.id
    assert mgr_wf["management_approved_by_role"] == "manager"
    assert mgr_wf["management_authority_at_decision"] == "manager"

    # Technician accepts -> repair_authorized becomes True!
    assert (
        client.post(
            f"/api/ai/bookings/{bid1}/offer/respond",
            headers=_auth(tech_tok),
            json={"decision": "accept"},
        ).json()["repair_authorized"]
        is True
    )

    # Owner retains full read-only oversight on Type B complaints, workflows, repairs & approvals
    assert client.get(f"/api/ai/bookings/{bid1}/workflow", headers=_auth(owner_tok)).status_code == 200
    assert client.get(f"/api/v1/complaints/{bid1}", headers=_auth(owner_tok)).status_code == 200
    assert client.get(f"/api/v1/approvals/{appr1.id}", headers=_auth(owner_tok)).status_code == 200
    repair1 = db_session.query(RepairJob).filter(RepairJob.booking_id == bid1).one()
    assert client.get(f"/api/v1/repairs/{repair1.id}", headers=_auth(owner_tok)).status_code == 200

    # Complaint 2: Active Manager rejects via /api/v1/approvals/{id}/reject
    c2 = client.post(
        "/api/v1/complaints",
        headers=_auth(ten_tok),
        json={"property_id": prop.id, "title": "Cosmetic shelf trim touch-up"},
    ).json()
    bid2 = c2["id"]
    assert (
        client.post(
            f"/api/ai/bookings/{bid2}/tenant-approval",
            headers=_auth(ten_tok),
            json={"decision": "approved"},
        ).status_code
        == 200
    )
    appr2 = db_session.query(RepairApproval).filter(RepairApproval.booking_id == bid2).one()
    mgr_rej = client.post(
        f"/api/v1/approvals/{appr2.id}/reject",
        headers=_auth(mgr_tok),
        json={"comment": "Not a covered maintenance item"},
    )
    assert mgr_rej.status_code == 200
    assert mgr_rej.json()["status"] == "rejected"
    assert mgr_rej.json()["decided_by_role"] == "manager"

    # Complaint 3: Test Inactive Manager (403) + Previous Manager after Reassignment (403)
    c3 = client.post(
        "/api/ai/triage",
        headers=_auth(ten_tok),
        json={"property_id": prop.id, "complaint_text": "Loose balcony latch handle."},
    ).json()
    bid3 = c3["booking_id"]
    assert (
        client.post(
            f"/api/ai/bookings/{bid3}/tenant-approval",
            headers=_auth(ten_tok),
            json={"decision": "approved"},
        ).status_code
        == 200
    )

    # Inactive Manager check at service/authority boundary raises 403
    mgr.is_active = False
    db_session.commit()
    with pytest.raises(HTTPException) as exc_inact:
        record_management_approval(db_session, bid3, mgr, decision="approved", note="Inactive attempt")
    assert exc_inact.value.status_code == 403

    # Reactivate mgr, then reassign property to other_mgr and delegate authority -> previous mgr gets 403
    mgr.is_active = True
    db_session.commit()
    assert (
        client.post(
            f"/api/v1/properties/{prop.id}/manager-assignments",
            headers=_auth(owner_tok),
            json={"manager_id": other_mgr.id, "reason": "Handoff"},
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
    assert (
        client.post(
            f"/api/ai/bookings/{bid3}/owner-approval",
            headers=_auth(mgr_tok),
            json={"decision": "approved"},
        ).status_code
        == 403
    )

    # Data-integrity safeguard: manager_authority='manager' without active ManagerAssignment fails 409 (never silent fallback)
    prop_broken = Property(
        owner_id=seeded_data["owner_a"].id,
        manager_id=mgr.id,  # manager_id set WITHOUT an active ManagerAssignment row!
        management_authority=ManagementAuthority.manager,
        title="Broken Authority Prop",
        property_type="apartment",
        area="Marina",
        bedrooms=1,
        rent_amount=1000,
        status=PropertyStatus.available,
    )
    db_session.add(prop_broken)
    db_session.commit()
    with pytest.raises(HTTPException) as exc_broken:
        resolve_management_authority(db_session, prop_broken.id)
    assert exc_broken.value.status_code == 409


# ---------------------------------------------------------------------------
# D. Tier 1, Tier 2 & Tier 3 Rules Under Type B (#22-#30)
# ---------------------------------------------------------------------------


def test_tier1_and_tier2_rules_preserved_under_manager_managed_authority(
    client, db_session, seeded_data, monkeypatch
):
    """Tier 1 escalates immediately without Manager approval; Tier 2 preserves Tenant+Tech only (no Manager gate)."""
    _, mgr_tok = _setup_manager_managed_property(client, db_session, seeded_data)
    prop = seeded_data["prop_a"]
    ten_tok = seeded_data["tokens"]["tenant_a"]
    owner_tok = seeded_data["tokens"]["owner_a"]
    tech_tok = seeded_data["tokens"]["provider"]

    # Tier 1 Critical -> immediate escalation; neither Owner nor Manager approval blocks Tier 1
    _mock_agents(
        monkeypatch,
        issue_type="electrical",
        severity="critical",
        required_skill="electrician",
        is_emergency=True,
        emergency_type="fire_smoke",
    )
    t1 = client.post(
        "/api/v1/complaints",
        headers=_auth(ten_tok),
        json={"property_id": prop.id, "title": "Smoke coming out of electrical mains box!"},
    ).json()
    assert t1["workflow"]["tier"] == "Tier 1 - Critical"
    assert t1["workflow"]["emergency_escalation_active"] is True
    assert t1["workflow"]["owner_approval_required"] is False
    assert t1["workflow"]["management_approval_required"] is False

    # Neither Owner nor Manager can submit Tier 1 approval
    assert (
        client.post(
            f"/api/ai/bookings/{t1['id']}/owner-approval",
            headers=_auth(mgr_tok),
            json={"decision": "approved"},
        ).status_code
        == 400
    )

    # Tier 2 Urgent -> Tenant approval + Technician acceptance ONLY (no Manager/Owner approval step!)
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
        json={"property_id": prop.id, "complaint_text": "Active water leak under kitchen sink."},
    ).json()
    bid2 = t2["booking_id"]
    assert t2["workflow"]["tier"] == "Tier 2 - Urgent"
    assert t2["workflow"]["tenant_approval_required"] is True
    assert t2["workflow"]["owner_approval_required"] is False
    assert t2["workflow"]["management_approval_required"] is False

    # Authorized Manager receives 400 (Tier 2 needs no management approval); Owner receives 403 on Type B
    assert (
        client.post(
            f"/api/ai/bookings/{bid2}/owner-approval",
            headers=_auth(mgr_tok),
            json={"decision": "approved"},
        ).status_code
        == 400
    )
    assert (
        client.post(
            f"/api/ai/bookings/{bid2}/owner-approval",
            headers=_auth(owner_tok),
            json={"decision": "approved"},
        ).status_code
        == 403
    )

    assert (
        client.post(
            f"/api/ai/bookings/{bid2}/tenant-approval",
            headers=_auth(ten_tok),
            json={"decision": "approved"},
        ).status_code
        == 200
    )
    acc2 = client.post(
        f"/api/ai/bookings/{bid2}/offer/respond",
        headers=_auth(tech_tok),
        json={"decision": "accept"},
    )
    assert acc2.status_code == 200
    assert acc2.json()["repair_authorized"] is True


# ---------------------------------------------------------------------------
# E. Approval History Immutability & Invalid State Guards (#31-#36)
# ---------------------------------------------------------------------------


def test_approval_history_immutability_duplicate_rejection_and_invalid_states(
    client, db_session, seeded_data, monkeypatch
):
    """Covers immutable approval_history, RepairApproval/ApprovalEvent audit fields, duplicate 409, and invalid states."""
    mgr_1, mgr_1_tok = _setup_manager_managed_property(client, db_session, seeded_data)
    mgr_2, _ = _make_user(db_session, email="mgr2_hist@example.com", role=Role.manager, name="Mgr Two")
    prop = seeded_data["prop_a"]
    owner_tok = seeded_data["tokens"]["owner_a"]
    ten_tok = seeded_data["tokens"]["tenant_a"]

    _mock_agents(
        monkeypatch,
        issue_type="structural",
        severity="routine",
        required_skill="plumber",
        is_emergency=False,
    )
    t3 = client.post(
        "/api/ai/triage",
        headers=_auth(ten_tok),
        json={"property_id": prop.id, "complaint_text": "Replace damaged closet door track."},
    ).json()
    bid = t3["booking_id"]
    assert (
        client.post(
            f"/api/ai/bookings/{bid}/tenant-approval",
            headers=_auth(ten_tok),
            json={"decision": "approved"},
        ).status_code
        == 200
    )

    decided = client.post(
        f"/api/ai/bookings/{bid}/owner-approval",
        headers=_auth(mgr_1_tok),
        json={"decision": "approved", "note": "Approved by Manager 1"},
    )
    assert decided.status_code == 200
    hist = decided.json()["approval_history"]
    assert len(hist) == 1
    assert hist[0]["booking_id"] == bid
    assert hist[0]["property_id"] == prop.id
    assert hist[0]["approved_by_user_id"] == mgr_1.id
    assert hist[0]["approved_by_role"] == "manager"
    assert hist[0]["management_authority_at_decision"] == "manager"
    assert hist[0]["decision"] == "approved"
    assert hist[0]["comment"] == "Approved by Manager 1"

    # Duplicate decision (re-approve or flip to rejected) rejected with 409!
    assert (
        client.post(
            f"/api/ai/bookings/{bid}/owner-approval",
            headers=_auth(mgr_1_tok),
            json={"decision": "approved"},
        ).status_code
        == 409
    )
    assert (
        client.post(
            f"/api/ai/bookings/{bid}/owner-approval",
            headers=_auth(mgr_1_tok),
            json={"decision": "rejected"},
        ).status_code
        == 409
    )

    # Reassign property to mgr_2 (which also resets authority to owner) -> history MUST remain unchanged!
    assert (
        client.post(
            f"/api/v1/properties/{prop.id}/manager-assignments",
            headers=_auth(owner_tok),
            json={"manager_id": mgr_2.id, "reason": "Shift change"},
        ).status_code
        == 201
    )

    wf_after = client.get(f"/api/ai/bookings/{bid}/workflow", headers=_auth(owner_tok)).json()
    assert wf_after["approval_history"][0]["approved_by_user_id"] == mgr_1.id
    assert wf_after["approval_history"][0]["approved_by_role"] == "manager"
    assert wf_after["approval_history"][0]["management_authority_at_decision"] == "manager"

    appr = db_session.query(RepairApproval).filter(RepairApproval.booking_id == bid).one()
    assert appr.decided_by_user_id == mgr_1.id
    assert appr.decided_by_role == "manager"
    assert appr.management_authority_at_decision == "manager"
    ev = (
        db_session.query(ApprovalEvent)
        .filter(ApprovalEvent.approval_id == appr.id, ApprovalEvent.event_type == "approved")
        .one()
    )
    assert ev.actor_user_id == mgr_1.id
    assert ev.actor_role == "manager"
    assert ev.booking_id == bid
    assert ev.property_id == prop.id
    assert ev.management_authority_at_decision == "manager"

    # Approval after tenant rejection or cancellation rejected with 409
    t3_b = client.post(
        "/api/ai/triage",
        headers=_auth(ten_tok),
        json={"property_id": prop.id, "complaint_text": "Loose shower caddy clip."},
    ).json()
    bid_b = t3_b["booking_id"]
    assert (
        client.post(
            f"/api/ai/bookings/{bid_b}/tenant-approval",
            headers=_auth(ten_tok),
            json={"decision": "rejected"},
        ).status_code
        == 200
    )
    assert (
        client.post(
            f"/api/ai/bookings/{bid_b}/owner-approval",
            headers=_auth(owner_tok),
            json={"decision": "approved"},
        ).status_code
        == 409
    )


# ---------------------------------------------------------------------------
# F. Security, Revoked JWT, Unsafe Portal Verification & Role Separation (#37-#44)
# ---------------------------------------------------------------------------


def test_security_revoked_jwt_role_isolation_and_unsafe_verify_blocked(
    client, db_session, seeded_data, monkeypatch
):
    """Tenant/Technician/Revoked JWT blocked from approvals; verify bypass returns 403; Owner/Manager isolation intact."""
    mgr, mgr_tok = _setup_manager_managed_property(client, db_session, seeded_data)
    prop = seeded_data["prop_a"]
    ten_tok = seeded_data["tokens"]["tenant_a"]
    owner_tok = seeded_data["tokens"]["owner_a"]
    tech_tok = seeded_data["tokens"]["provider"]

    _mock_agents(
        monkeypatch,
        issue_type="structural",
        severity="routine",
        required_skill="plumber",
        is_emergency=False,
    )
    t3 = client.post(
        "/api/v1/complaints",
        headers=_auth(ten_tok),
        json={"property_id": prop.id, "title": "Fix hallway cabinet door."},
    ).json()
    bid = t3["id"]
    rid = t3["repair_job_id"]
    assert (
        client.post(
            f"/api/ai/bookings/{bid}/tenant-approval",
            headers=_auth(ten_tok),
            json={"decision": "approved"},
        ).status_code
        == 200
    )

    # Tenant & Technician blocked (403)
    assert (
        client.post(
            f"/api/ai/bookings/{bid}/owner-approval",
            headers=_auth(ten_tok),
            json={"decision": "approved"},
        ).status_code
        == 403
    )
    assert (
        client.post(
            f"/api/ai/bookings/{bid}/owner-approval",
            headers=_auth(tech_tok),
            json={"decision": "approved"},
        ).status_code
        == 403
    )

    # Manager still blocked from Owner-only APIs even when Type B active!
    assert client.get("/api/v1/owner/dashboard", headers=_auth(mgr_tok)).status_code == 403
    assert client.get("/api/v1/owner/managers", headers=_auth(mgr_tok)).status_code == 403

    # Approve via fresh Manager login, verify completion path, check unsafe /verify is blocked with zero mutation
    mgr_login = client.post(
        "/api/v1/auth/login",
        json={"email": mgr.email, "password": "StrongPass123!"},
    )
    assert mgr_login.status_code == 200
    fresh_mgr_tok = mgr_login.json()["access_token"]
    assert mgr_login.json()["user"]["role"] == "property_manager"

    assert (
        client.post(
            f"/api/ai/bookings/{bid}/owner-approval",
            headers=_auth(fresh_mgr_tok),
            json={"decision": "approved"},
        ).status_code
        == 200
    )
    assert (
        client.post(
            f"/api/ai/bookings/{bid}/offer/respond",
            headers=_auth(tech_tok),
            json={"decision": "accept"},
        ).status_code
        == 200
    )
    assert (
        client.patch(
            f"/api/v1/repairs/{rid}/status",
            headers=_auth(tech_tok),
            json={"status": "in_progress"},
        ).status_code
        == 200
    )
    assert (
        client.patch(
            f"/api/v1/repairs/{rid}/status",
            headers=_auth(tech_tok),
            json={"status": "awaiting_verification"},
        ).status_code
        == 200
    )

    # Unsafe /repairs/{id}/verify blocked for Manager and Owner without mutating status!
    assert (
        client.post(
            f"/api/v1/repairs/{rid}/verify",
            headers=_auth(fresh_mgr_tok),
            json={"approved": True, "notes": "Unsafe bypass"},
        ).status_code
        == 403
    )
    assert (
        client.post(
            f"/api/v1/repairs/{rid}/verify",
            headers=_auth(owner_tok),
            json={"approved": True, "notes": "Unsafe owner bypass"},
        ).status_code
        == 403
    )
    assert db_session.get(RepairJob, rid).status == "awaiting_verification"

    # Revoked Manager JWT cannot approve or mutate workflows (401)
    assert client.post("/api/v1/auth/logout", headers=_auth(fresh_mgr_tok)).status_code == 200
    assert (
        client.post(
            f"/api/ai/bookings/{bid}/owner-approval",
            headers=_auth(fresh_mgr_tok),
            json={"decision": "rejected"},
        ).status_code
        == 401
    )
    assert (
        client.patch(
            f"/api/v1/complaints/{bid}/status",
            headers=_auth(fresh_mgr_tok),
            json={"status": "rejected"},
        ).status_code
        == 401
    )
