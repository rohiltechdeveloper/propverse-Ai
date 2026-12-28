"""Comprehensive tests for Phase 2 Step 3: Centralized, Event-Driven Notification Integration."""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor

from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from app.database import Base
from app.models import (
    MaintenanceRequest,
    ManagementAuthority,
    Property,
    PropertyStatus,
    Role,
    Unit,
    User,
)
from app.owner_manager_models import (
    ManagerAssignment,
    Notification,
    NotificationOutbox,
    RepairApproval,
    RepairJob,
)
from app.pro_models import ProProfile
from app.security import create_token, hash_password
from app.services import notification_service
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
        phone="5559990000",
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


def _get_notifs(client, token: str, **params) -> list[dict]:
    res = client.get("/api/v1/notifications", headers=_auth(token), params={"page_size": 100, **params})
    assert res.status_code == 200
    return res.json()["items"]


def _assign_manager(client, owner_tok: str, prop_id: int, mgr_id: int, *, delegate: bool) -> None:
    assert (
        client.post(
            f"/api/v1/properties/{prop_id}/manager-assignments",
            headers=_auth(owner_tok),
            json={"manager_id": mgr_id},
        ).status_code
        == 201
    )
    if delegate:
        assert (
            client.patch(
                f"/api/v1/properties/{prop_id}",
                headers=_auth(owner_tok),
                json={"management_authority": "manager"},
            ).status_code
            == 200
        )


# ---------------------------------------------------------------------------
# A & B. Tier 1 Critical Emergency Notifications (Type A & Type B)
# ---------------------------------------------------------------------------


def test_tier1_notifications_across_type_a_and_type_b_and_failure_isolation(
    client, db_session, seeded_data, monkeypatch
):
    """Tier 1 notifies Tenant, Owner, and active Type B Manager (never Type A Manager), never blocks on failures."""
    mgr_a, mgr_a_tok = _make_user(db_session, email="t1_mgra@example.com", role=Role.manager)
    mgr_b, mgr_b_tok = _make_user(db_session, email="t1_mgrb@example.com", role=Role.manager)
    prop = seeded_data["prop_a"]
    owner_tok = seeded_data["tokens"]["owner_a"]
    ten_tok = seeded_data["tokens"]["tenant_a"]

    # Type A (authority='owner'): assign mgr_a (must NOT receive operational emergency notifications)
    _assign_manager(client, owner_tok, prop.id, mgr_a.id, delegate=False)
    _mock_agents(
        monkeypatch,
        issue_type="electrical",
        severity="critical",
        required_skill="electrician",
        is_emergency=True,
        emergency_type="electrical_hazard",
    )
    t1_a = client.post(
        "/api/v1/complaints",
        headers=_auth(ten_tok),
        json={"property_id": prop.id, "title": "Sparks bursting from breaker panel!"},
    )
    assert t1_a.status_code == 201
    bid_a = t1_a.json()["id"]
    assert t1_a.json()["workflow"]["emergency_escalation_active"] is True
    assert t1_a.json()["workflow"]["owner_approval_required"] is False
    assert t1_a.json()["workflow"]["management_approval_required"] is False

    ten_notifs = _get_notifs(client, ten_tok)
    owner_notifs = _get_notifs(client, owner_tok)
    mgra_notifs = _get_notifs(client, mgr_a_tok)
    assert any(n["event_key"] == "emergency.escalated" and n["booking_id"] == bid_a and n["category"] == "emergency" for n in ten_notifs)
    assert any(n["event_key"] == "emergency.escalated" and n["booking_id"] == bid_a and not n["metadata"]["action_required"] for n in owner_notifs)
    assert not any(n["booking_id"] == bid_a for n in mgra_notifs)

    # Type B (authority='manager'): assign mgr_b and delegate authority
    _assign_manager(client, owner_tok, prop.id, mgr_b.id, delegate=True)
    t1_b = client.post(
        "/api/ai/triage",
        headers=_auth(ten_tok),
        json={"property_id": prop.id, "complaint_text": "Strong gas leak smell in kitchen!"},
    )
    assert t1_b.status_code == 200
    bid_b = t1_b.json()["booking_id"]

    owner_notifs_b = _get_notifs(client, owner_tok)
    mgrb_notifs_b = _get_notifs(client, mgr_b_tok)
    assert any(n["event_key"] == "emergency.escalated" and n["booking_id"] == bid_b and n["metadata"]["is_fyi"] is True for n in owner_notifs_b)
    assert any(n["event_key"] == "emergency.escalated" and n["booking_id"] == bid_b and n["metadata"]["action_required"] is False for n in mgrb_notifs_b)

    # Notification processor failure MUST NOT block Tier 1 emergency escalation or complaint save
    monkeypatch.setattr(
        notification_service,
        "process_pending_notification_events",
        lambda *_a, **_kw: (_ for _ in ()).throw(RuntimeError("Simulated outbox worker outage")),
    )
    t1_fail_safe = client.post(
        "/api/ai/triage",
        headers=_auth(ten_tok),
        json={"property_id": prop.id, "complaint_text": "Active fire and smoke in utility room!"},
    )
    assert t1_fail_safe.status_code == 200
    assert t1_fail_safe.json()["workflow"]["tier"] == "Tier 1 - Critical"
    assert t1_fail_safe.json()["workflow"]["emergency_escalation_active"] is True


# ---------------------------------------------------------------------------
# C. Tier 2 Urgent Notifications — Strictly Informational Management (#15-#28)
# ---------------------------------------------------------------------------


def test_tier2_notifications_tenant_actionable_owner_and_manager_fyi_only(
    client, db_session, seeded_data, monkeypatch
):
    """Tier 2 notifies Tenant (actionable), Owner (info/FYI), and Type B Manager (info ONLY, zero Type A Mgr alerts)."""
    mgr, mgr_tok = _make_user(db_session, email="t2_mgr@example.com", role=Role.manager)
    prop = seeded_data["prop_a"]
    owner_tok = seeded_data["tokens"]["owner_a"]
    ten_tok = seeded_data["tokens"]["tenant_a"]
    tech_tok = seeded_data["tokens"]["provider"]

    _mock_agents(
        monkeypatch,
        issue_type="plumbing",
        severity="urgent",
        required_skill="plumber",
        is_emergency=False,
    )

    # Part 1: Type A property -> assign mgr, verify Type A Manager receives ZERO operational alerts
    _assign_manager(client, owner_tok, prop.id, mgr.id, delegate=False)
    t2_a = client.post(
        "/api/v1/complaints",
        headers=_auth(ten_tok),
        json={"property_id": prop.id, "title": "Hot water pipe leaking under sink"},
    ).json()
    bid_a = t2_a["id"]
    assert t2_a["workflow"]["tenant_approval_required"] is True
    assert t2_a["workflow"]["owner_approval_required"] is False
    assert t2_a["workflow"]["management_approval_required"] is False
    assert db_session.query(RepairApproval).filter(RepairApproval.booking_id == bid_a).count() == 0

    ten_items_a = [n for n in _get_notifs(client, ten_tok) if n["booking_id"] == bid_a]
    own_items_a = [n for n in _get_notifs(client, owner_tok) if n["booking_id"] == bid_a]
    mgr_items_a = [n for n in _get_notifs(client, mgr_tok) if n["booking_id"] == bid_a]
    tech_items_a = [n for n in _get_notifs(client, tech_tok) if n["booking_id"] == bid_a]

    assert any(
        n["event_key"] == "tenant.approval_required"
        and n["metadata"]["action_required"] is True
        and n["metadata"]["action_type"] == "tenant_approval"
        for n in ten_items_a
    )
    assert any(n["event_key"] == "complaint.registered" for n in own_items_a)
    assert all(n["metadata"]["action_required"] is False and n["metadata"]["action_type"] is None for n in own_items_a)
    assert mgr_items_a == []
    assert any(n["event_key"] == "technician.offer_created" and n["metadata"]["action_required"] is True for n in tech_items_a)

    # Part 2: Type B property -> delegate authority to already-assigned mgr, run full Tier 2 lifecycle
    assert (
        client.patch(
            f"/api/v1/properties/{prop.id}",
            headers=_auth(owner_tok),
            json={"management_authority": "manager"},
        ).status_code
        == 200
    )
    t2_b = client.post(
        "/api/ai/triage",
        headers=_auth(ten_tok),
        json={"property_id": prop.id, "complaint_text": "Pipe joint actively dripping in kitchen"},
    ).json()
    bid_b = t2_b["booking_id"]
    rid_b = db_session.query(RepairJob).filter(RepairJob.booking_id == bid_b).one().id
    assert db_session.query(RepairApproval).filter(RepairApproval.booking_id == bid_b).count() == 0

    own_b_init = [n for n in _get_notifs(client, owner_tok) if n["booking_id"] == bid_b]
    mgr_b_init = [n for n in _get_notifs(client, mgr_tok) if n["booking_id"] == bid_b]
    assert any(n["event_key"] == "complaint.registered" and n["metadata"]["is_fyi"] is True for n in own_b_init)
    assert any(n["event_key"] == "complaint.registered" for n in mgr_b_init)
    assert all(n["metadata"]["action_required"] is False and n["metadata"]["action_type"] is None for n in own_b_init + mgr_b_init)

    # Tenant approves -> informational notifications to Owner & Type B Manager (never approval request!)
    assert (
        client.post(
            f"/api/ai/bookings/{bid_b}/tenant-approval",
            headers=_auth(ten_tok),
            json={"decision": "approved", "note": "Private tenant gate note"},
        ).status_code
        == 200
    )
    # Technician accepts -> repair authorized & progress notifications sent
    assert (
        client.post(
            f"/api/ai/bookings/{bid_b}/offer/respond",
            headers=_auth(tech_tok),
            json={"decision": "accept"},
        ).status_code
        == 200
    )
    # Progress -> completion -> verification_required
    assert (
        client.patch(
            f"/api/v1/repairs/{rid_b}/status",
            headers=_auth(tech_tok),
            json={"status": "in_progress"},
        ).status_code
        == 200
    )
    assert (
        client.patch(
            f"/api/v1/repairs/{rid_b}/status",
            headers=_auth(tech_tok),
            json={"status": "awaiting_verification", "technician_notes": "Replaced pipe elbow"},
        ).status_code
        == 200
    )

    own_b_all = [n for n in _get_notifs(client, owner_tok) if n["booking_id"] == bid_b]
    mgr_b_all = [n for n in _get_notifs(client, mgr_tok) if n["booking_id"] == bid_b]
    ten_b_all = [n for n in _get_notifs(client, ten_tok) if n["booking_id"] == bid_b]
    tech_b_all = [n for n in _get_notifs(client, tech_tok) if n["booking_id"] == bid_b]

    for collection in (own_b_all, mgr_b_all):
        keys = {n["event_key"] for n in collection}
        assert "tenant.approval_completed" in keys
        assert "technician.assigned" in keys
        assert "repair.status_changed" in keys
        assert "repair.completion_submitted" in keys
        assert "management.approval_required" not in keys
        assert all(n["metadata"]["action_required"] is False and n["metadata"]["action_type"] is None for n in collection)
        # Privacy check: private notes are never leaked into notification messages
        assert all("Private tenant gate note" not in n["message"] for n in collection)

    assert any(
        n["event_key"] == "repair.verification_required"
        and n["category"] == "verification"
        and n["metadata"]["action_required"] is True
        for n in ten_b_all
    )
    assert any(n["event_key"] == "repair.completion_submitted" for n in tech_b_all)


# ---------------------------------------------------------------------------
# D & E. Tier 3 Authority Notifications, Privacy & Assignment Lifecycle (#29-#41)
# ---------------------------------------------------------------------------


def test_tier3_authority_routing_and_manager_reassignment_boundaries(
    client, db_session, seeded_data, monkeypatch
):
    """Tier 3 sends management approval requests strictly to active authority; previous/inactive managers stop receiving new alerts."""
    mgr_1, mgr_1_tok = _make_user(db_session, email="t3_mgr1@example.com", role=Role.manager)
    mgr_2, mgr_2_tok = _make_user(db_session, email="t3_mgr2@example.com", role=Role.manager)
    other_tech, other_tech_tok = _make_user(
        db_session, email="t3_other_tech@example.com", role=Role.service_provider, service_type="plumber"
    )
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

    # 1. Type A Tier 3 -> actionable management approval goes ONLY to Owner, NOT Manager
    _assign_manager(client, owner_tok, prop.id, mgr_1.id, delegate=False)
    t3_a = client.post(
        "/api/ai/triage",
        headers=_auth(ten_tok),
        json={"property_id": prop.id, "complaint_text": "Loose bathroom cupboard door hinge."},
    ).json()
    bid_a = t3_a["booking_id"]
    own_a = [n for n in _get_notifs(client, owner_tok) if n["booking_id"] == bid_a]
    mgr1_a = [n for n in _get_notifs(client, mgr_1_tok) if n["booking_id"] == bid_a]
    assert any(
        n["event_key"] == "management.approval_required"
        and n["metadata"]["action_required"] is True
        and n["metadata"]["action_type"] == "management_approval"
        for n in own_a
    )
    assert mgr1_a == []

    # Strictly the targeted offered technician receives the offer; other eligible technicians receive ZERO alerts
    offered_id = t3_a["workflow"]["active_offer_technician_id"]
    offered_tok = (
        other_tech_tok if offered_id == other_tech.id else seeded_data["tokens"]["provider"]
    )
    unoffered_tok = (
        seeded_data["tokens"]["provider"] if offered_id == other_tech.id else other_tech_tok
    )
    assert any(
        n["booking_id"] == bid_a and n["event_key"] == "technician.offer_created"
        for n in _get_notifs(client, offered_tok)
    )
    assert all(n["booking_id"] != bid_a for n in _get_notifs(client, unoffered_tok))

    # 2. Type B Tier 3 -> actionable management approval goes ONLY to active mgr_1; Owner gets FYI only
    assert (
        client.patch(
            f"/api/v1/properties/{prop.id}",
            headers=_auth(owner_tok),
            json={"management_authority": "manager"},
        ).status_code
        == 200
    )
    t3_b = client.post(
        "/api/v1/complaints",
        headers=_auth(ten_tok),
        json={"property_id": prop.id, "title": "Routine cabinet knob alignment"},
    ).json()
    bid_b = t3_b["id"]

    own_b = [n for n in _get_notifs(client, owner_tok) if n["booking_id"] == bid_b]
    mgr1_b = [n for n in _get_notifs(client, mgr_1_tok) if n["booking_id"] == bid_b]
    # Type B Owner receives deduplicated FYI (no actionable management approval!)
    fyi_mgmt_req = [n for n in own_b if n["event_key"] == "management.approval_required"]
    assert len(fyi_mgmt_req) == 1
    assert fyi_mgmt_req[0]["metadata"]["is_fyi"] is True
    assert fyi_mgmt_req[0]["metadata"]["action_required"] is False
    assert fyi_mgmt_req[0]["metadata"]["action_type"] is None

    assert any(
        n["event_key"] == "management.approval_required"
        and n["metadata"]["action_required"] is True
        and n["metadata"]["action_type"] == "management_approval"
        for n in mgr1_b
    )

    # Tenant approves & Manager 1 approves -> Tenant + Owner FYI + Technician receive completion notices
    assert (
        client.post(
            f"/api/ai/bookings/{bid_b}/tenant-approval",
            headers=_auth(ten_tok),
            json={"decision": "approved"},
        ).status_code
        == 200
    )
    assert (
        client.post(
            f"/api/ai/bookings/{bid_b}/owner-approval",
            headers=_auth(mgr_1_tok),
            json={"decision": "approved", "note": "Private internal approval note"},
        ).status_code
        == 200
    )
    own_b_after = [n for n in _get_notifs(client, owner_tok) if n["booking_id"] == bid_b]
    assert any(n["event_key"] == "management.approval_completed" and n["metadata"]["is_fyi"] is True for n in own_b_after)
    assert all("Private internal approval note" not in n["message"] for n in own_b_after)

    # 3. Reassign prop to mgr_2 and delegate -> previous mgr_1 keeps historical notifications, receives ZERO future ones
    _assign_manager(client, owner_tok, prop.id, mgr_2.id, delegate=True)
    hist_mgr1 = [n for n in _get_notifs(client, mgr_1_tok) if n["booking_id"] == bid_b]
    assert len(hist_mgr1) >= 1  # historical preserved

    t3_c = client.post(
        "/api/v1/complaints",
        headers=_auth(ten_tok),
        json={"property_id": prop.id, "title": "Routine closet rail check after handoff"},
    ).json()
    bid_c = t3_c["id"]
    assert all(n["booking_id"] != bid_c for n in _get_notifs(client, mgr_1_tok))
    assert any(n["booking_id"] == bid_c and n["event_key"] == "management.approval_required" for n in _get_notifs(client, mgr_2_tok))

    # 4. Deactivate mgr_2 -> inactive manager receives ZERO new operational alerts
    mgr_2.is_active = False
    db_session.commit()
    t3_d = client.post(
        "/api/v1/complaints",
        headers=_auth(ten_tok),
        json={"property_id": prop.id, "title": "Routine shelf bracket check while mgr inactive"},
    ).json()
    bid_d = t3_d["id"]
    assert (
        db_session.query(Notification)
        .filter(Notification.user_id == mgr_2.id, Notification.booking_id == bid_d)
        .count()
        == 0
    )


# ---------------------------------------------------------------------------
# F. Notification API Security, Pagination, IDOR & Revoked JWT (#42-#49)
# ---------------------------------------------------------------------------


def test_notification_api_ownership_unread_count_read_all_pagination_and_revoked_jwt(
    client, db_session, seeded_data, monkeypatch
):
    """Covers /notifications, /unread-count, /read, PATCH/POST /read-all, IDOR blocking, pagination, 401 on revoked JWT."""
    mgr, mgr_tok = _make_user(db_session, email="api_sec_mgr@example.com", role=Role.manager)
    prop = seeded_data["prop_a"]
    owner_tok = seeded_data["tokens"]["owner_a"]
    ten_tok = seeded_data["tokens"]["tenant_a"]
    tech_tok = seeded_data["tokens"]["provider"]

    _assign_manager(client, owner_tok, prop.id, mgr.id, delegate=True)
    _mock_agents(
        monkeypatch,
        issue_type="plumbing",
        severity="urgent",
        required_skill="plumber",
        is_emergency=False,
    )
    res = client.post(
        "/api/ai/triage",
        headers=_auth(ten_tok),
        json={"property_id": prop.id, "complaint_text": "Shower pipe leaking urgently."},
    )
    assert res.status_code == 200
    bid = res.json()["booking_id"]

    # Each role retrieves strictly its own notifications
    ten_n = _get_notifs(client, ten_tok)
    own_n = _get_notifs(client, owner_tok)
    mgr_n = _get_notifs(client, mgr_tok)
    tech_n = _get_notifs(client, tech_tok)
    assert ten_n and own_n and mgr_n and tech_n

    # Pagination check
    page1 = client.get("/api/v1/notifications", headers=_auth(ten_tok), params={"page": 1, "page_size": 2}).json()
    assert len(page1["items"]) <= 2
    assert page1["pagination"]["total_items"] == len(ten_n)

    # Cross-user IDOR blocked (404) on read
    ten_notif_id = ten_n[0]["id"]
    assert client.patch(f"/api/v1/notifications/{ten_notif_id}/read", headers=_auth(owner_tok)).status_code == 404
    assert client.patch(f"/api/v1/notifications/{ten_notif_id}/read", headers=_auth(mgr_tok)).status_code == 404
    assert client.patch(f"/api/v1/notifications/{ten_notif_id}/read", headers=_auth(tech_tok)).status_code == 404

    # Owner's unread count & single mark-read
    c0 = client.get("/api/v1/notifications/unread-count", headers=_auth(ten_tok)).json()["unread_count"]
    assert c0 == len(ten_n)
    assert client.patch(f"/api/v1/notifications/{ten_notif_id}/read", headers=_auth(ten_tok)).status_code == 200
    c1 = client.get("/api/v1/notifications/unread-count", headers=_auth(ten_tok)).json()["unread_count"]
    assert c1 == c0 - 1

    # PATCH /api/v1/notifications/read-all marks only authenticated user's notifications
    owner_before = client.get("/api/v1/notifications/unread-count", headers=_auth(owner_tok)).json()["unread_count"]
    ra = client.patch("/api/v1/notifications/read-all", headers=_auth(ten_tok))
    assert ra.status_code == 200
    assert ra.json()["marked_count"] == c1
    assert client.get("/api/v1/notifications/unread-count", headers=_auth(ten_tok)).json()["unread_count"] == 0
    assert client.get("/api/v1/notifications/unread-count", headers=_auth(owner_tok)).json()["unread_count"] == owner_before

    # POST /api/v1/notifications/read-all legacy route preserved cleanly
    assert client.post("/api/v1/notifications/read-all", headers=_auth(owner_tok)).status_code == 200
    assert client.get("/api/v1/notifications/unread-count", headers=_auth(owner_tok)).json()["unread_count"] == 0

    # Revoked JWT rejected with 401 across all notification endpoints
    assert client.post("/api/v1/auth/logout", headers=_auth(mgr_tok)).status_code == 200
    assert client.get("/api/v1/notifications", headers=_auth(mgr_tok)).status_code == 401
    assert client.get("/api/v1/notifications/unread-count", headers=_auth(mgr_tok)).status_code == 401
    assert client.patch(f"/api/v1/notifications/{mgr_n[0]['id']}/read", headers=_auth(mgr_tok)).status_code == 401
    assert client.patch("/api/v1/notifications/read-all", headers=_auth(mgr_tok)).status_code == 401


# ---------------------------------------------------------------------------
# G. Reliability, Outbox Retry, Concurrency & Legacy Compatibility (#50-#56)
# ---------------------------------------------------------------------------


def test_outbox_idempotency_retry_dead_letter_concurrent_workers_and_legacy_read(
    tmp_path, seeded_data, db_session, client, monkeypatch
):
    """Outbox prevents duplicates under retries & concurrent workers, handles failures safely, preserves legacy rows."""
    prop = seeded_data["prop_a"]
    owner = seeded_data["owner_a"]
    owner_tok = seeded_data["tokens"]["owner_a"]

    # 1. Legacy Notification without event_identifier/metadata remains readable
    legacy_row = Notification(
        user_id=owner.id,
        title="Legacy Alert",
        message="Pre-Step-3 historical notice",
        type="info",
    )
    db_session.add(legacy_row)
    db_session.commit()
    items = _get_notifs(client, owner_tok)
    legacy_item = next(i for i in items if i["id"] == legacy_row.id)
    assert legacy_item["title"] == "Legacy Alert"
    assert legacy_item["category"] == "system"
    assert legacy_item["metadata"] == {}

    # 2. Failure during approval outbox dispatch NEVER rolls back approval decision
    _mock_agents(
        monkeypatch,
        issue_type="structural",
        severity="routine",
        required_skill="plumber",
        is_emergency=False,
    )
    t3 = client.post(
        "/api/ai/triage",
        headers=_auth(seeded_data["tokens"]["tenant_a"]),
        json={"property_id": prop.id, "complaint_text": "Tighten pantry door hinge."},
    ).json()
    bid = t3["booking_id"]
    assert (
        client.post(
            f"/api/ai/bookings/{bid}/tenant-approval",
            headers=_auth(seeded_data["tokens"]["tenant_a"]),
            json={"decision": "approved"},
        ).status_code
        == 200
    )

    monkeypatch.setattr(
        notification_service,
        "process_pending_notification_events",
        lambda *_a, **_kw: (_ for _ in ()).throw(RuntimeError("Outbox processor down")),
    )
    app_res = client.post(
        f"/api/ai/bookings/{bid}/owner-approval",
        headers=_auth(owner_tok),
        json={"decision": "approved"},
    )
    assert app_res.status_code == 200
    assert app_res.json()["owner_approval_status"] == "approved"

    # Durable pending outbox row exists in DB and can be processed once recovered!
    monkeypatch.undo()
    pending_before = (
        db_session.query(NotificationOutbox)
        .filter(
            NotificationOutbox.booking_id == bid,
            NotificationOutbox.event_key == "management.approval_completed",
            NotificationOutbox.status == "pending",
        )
        .one()
    )
    stats = notification_service.process_pending_notification_events(
        db_session, event_ids=[pending_before.id]
    )
    assert stats["processed"] == 1
    assert (
        notification_service.process_pending_notification_events(
            db_session, event_ids=[pending_before.id]
        )["processed"]
        == 0
    )

    # 3. Bounded retry transitions failed -> dead_letter cleanly on permanent failure
    bad_ev = notification_service.enqueue_workflow_outbox_event(
        db_session,
        event_identifier="test.retry.deadletter:1",
        event_key="complaint.registered",
        category="complaint",
        property_id=prop.id,
        booking_id=bid,
        payload={"tier": "Tier 3 - Routine"},
    )
    bad_ev.max_attempts = 2
    db_session.commit()

    monkeypatch.setattr(
        notification_service,
        "_build_notifications_for_outbox_event",
        lambda *_a, **_kw: (_ for _ in ()).throw(RuntimeError("Malformed payload")),
    )
    s1 = notification_service.process_pending_notification_events(db_session, event_ids=[bad_ev.id])
    assert s1["failed"] == 1
    db_session.refresh(bad_ev)
    bad_ev.next_retry_at = None  # make immediately eligible for 2nd attempt
    db_session.commit()
    s2 = notification_service.process_pending_notification_events(db_session, event_ids=[bad_ev.id])
    assert s2["dead_letter"] == 1
    db_session.refresh(bad_ev)
    assert bad_ev.status == "dead_letter"
    assert bad_ev.attempts == 2
    monkeypatch.undo()

    # 4. Concurrent outbox processing on shared DB never creates duplicate Notification rows
    db_file = tmp_path / "notif_conc.db"
    eng = create_engine(f"sqlite:///{db_file}", connect_args={"check_same_thread": False})
    SessionLocalConc = sessionmaker(bind=eng, autoflush=False, autocommit=False)
    Base.metadata.create_all(bind=eng)
    try:
        with SessionLocalConc() as s:
            conc_owner = User(
                name="Conc Owner",
                email="conc_own_n@example.com",
                password_hash=hash_password("pass1234"),
                role=Role.owner,
            )
            conc_ten = User(
                name="Conc Ten",
                email="conc_ten_n@example.com",
                password_hash=hash_password("pass1234"),
                role=Role.tenant,
            )
            s.add_all([conc_owner, conc_ten])
            s.flush()
            conc_prop = Property(
                owner_id=conc_owner.id,
                management_authority=ManagementAuthority.owner,
                title="Conc Prop",
                property_type="apartment",
                area="Marina",
                bedrooms=2,
                rent_amount=3000.0,
                status=PropertyStatus.available,
            )
            s.add(conc_prop)
            s.flush()
            conc_mr = MaintenanceRequest(
                property_id=conc_prop.id,
                raised_by=conc_ten.id,
                title="Sink drip",
                service_type="plumber",
                status="open",
            )
            s.add(conc_mr)
            s.flush()
            ob = notification_service.enqueue_workflow_outbox_event(
                s,
                event_identifier=f"conc.complaint:{conc_mr.id}",
                event_key="complaint.registered",
                category="complaint",
                property_id=conc_prop.id,
                booking_id=conc_mr.id,
                payload={"tier": "Tier 3 - Routine"},
            )
            s.commit()
            ob_id = ob.id
            conc_own_id = conc_owner.id
            conc_mr_id = conc_mr.id

        def _worker():
            with SessionLocalConc() as ws:
                return notification_service.process_pending_notification_events(
                    ws, event_ids=[ob_id]
                )

        with ThreadPoolExecutor(max_workers=2) as pool:
            list(pool.map(lambda _: _worker(), range(2)))

        with SessionLocalConc() as verify_s:
            assert (
                verify_s.query(Notification)
                .filter(
                    Notification.user_id == conc_own_id,
                    Notification.event_identifier == f"conc.complaint:{conc_mr_id}:owner:{conc_own_id}",
                )
                .count()
                == 1
            )
    finally:
        eng.dispose()
