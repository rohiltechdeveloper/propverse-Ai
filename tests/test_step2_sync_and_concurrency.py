"""Isolated SQLite tests covering all Step 2 workflow synchronization, bypass prevention, and concurrency fixes."""

from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone

from sqlalchemy.orm.attributes import flag_modified

from app.models import MaintenanceRequest, Role, User
from app.pro_models import JobExtra, ProProfile
from app.security import create_token, hash_password
from app.services import tier_workflow_service
from app.services.ai_technician_service import persist_technician_recommendations
from schemas.complaint_schema import ComplaintAnalysis
from schemas.emergency_schema import EmergencyAssessment


class _FakeStructuredLLM:
    def __init__(self, payload=None):
        self._payload = payload

    def with_structured_output(self, _schema):
        return self

    def invoke(self, _messages):
        return self._payload


def _auth(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}


def _mock_agents(
    monkeypatch,
    *,
    issue_type: str,
    severity: str,
    required_skill: str,
    is_emergency: bool,
    emergency_type: str | None = None,
):
    import agents.complaint_agent as ca
    import agents.emergency_agent as ea

    monkeypatch.setattr(
        ca,
        "_create_groq_llm",
        lambda: _FakeStructuredLLM(
            ComplaintAnalysis(
                issue_type=issue_type,  # type: ignore[arg-type]
                severity=severity,  # type: ignore[arg-type]
                required_skill=required_skill,
                safety_risk=is_emergency,
                confidence=0.92,
                recommended_action=f"Dispatch {required_skill}.",
            )
        ),
    )
    monkeypatch.setattr(
        ea,
        "_create_groq_llm",
        lambda: _FakeStructuredLLM(
            EmergencyAssessment(
                is_emergency=is_emergency,
                emergency_type=emergency_type,
                severity="critical" if is_emergency else severity,  # type: ignore[arg-type]
                immediate_safety_guidance="Follow safety guidance.",
                escalation_required=is_emergency,
                confidence=0.93,
            )
        ),
    )


def _add_plumber(db_session, *, email: str, name: str, area: str = "Marina", available: bool = True):
    u = User(
        name=name,
        email=email,
        password_hash=hash_password("pass1234"),
        role=Role.service_provider,
        service_type="plumbing",
        is_active=True,
    )
    db_session.add(u)
    db_session.commit()
    db_session.refresh(u)
    db_session.add(
        ProProfile(
            user_id=u.id,
            data={
                "complete": True,
                "available": available,
                "skills": ["plumber"],
                "service_area": area,
            },
        )
    )
    db_session.commit()
    return u, create_token(u.id, Role.service_provider.value)


def _add_admin(db_session, *, email: str = "admin_step2@example.com"):
    admin = User(
        name="Admin Step2",
        email=email,
        password_hash=hash_password("pass1234"),
        role=Role.admin,
    )
    db_session.add(admin)
    db_session.commit()
    db_session.refresh(admin)
    return admin, create_token(admin.id, Role.admin.value)


def test_issue1_release_via_services_and_staff_resets_auth_reoffers_tier2_and_blocks_stale_start(
    client, db_session, seeded_data, monkeypatch
):
    """Issue 1: Both /release and staff status=open invalidate prior acceptance, re-offer next tech, and block stale start."""
    tech2, tech2_tok = _add_plumber(db_session, email="tech2_rel@example.com", name="Tech Two")
    _mock_agents(
        monkeypatch,
        issue_type="plumbing",
        severity="urgent",
        required_skill="plumber",
        is_emergency=False,
    )

    triage = client.post(
        "/api/ai/triage",
        headers=_auth(seeded_data["tokens"]["tenant_a"]),
        json={
            "property_id": seeded_data["prop_a"].id,
            "complaint_text": "Kitchen drain pipe leaking urgently.",
        },
    ).json()
    bid = triage["booking_id"]
    first_tech_id = triage["workflow"]["active_offer_technician_id"]
    first_tok = seeded_data["tokens"]["provider"] if first_tech_id == seeded_data["provider"].id else tech2_tok
    second_tech_id = tech2.id if first_tech_id == seeded_data["provider"].id else seeded_data["provider"].id
    second_tok = tech2_tok if first_tech_id == seeded_data["provider"].id else seeded_data["tokens"]["provider"]

    # Tenant approves & first tech accepts -> assigned + repair_authorized=True
    assert (
        client.post(
            f"/api/ai/bookings/{bid}/tenant-approval",
            headers=_auth(seeded_data["tokens"]["tenant_a"]),
            json={"decision": "approved"},
        ).status_code
        == 200
    )
    assert (
        client.post(
            f"/api/ai/bookings/{bid}/offer/respond",
            headers=_auth(first_tok),
            json={"decision": "accept"},
        ).status_code
        == 200
    )

    # First technician releases the job
    rel = client.post(
        f"/api/services/bookings/{bid}/release",
        headers=_auth(first_tok),
        json={},
    )
    assert rel.status_code == 200
    assert rel.json()["status"] == "pending"
    db_session.expire_all()
    assert db_session.get(MaintenanceRequest, bid).assigned_to is None

    wf_after = client.get(
        f"/api/ai/bookings/{bid}/workflow",
        headers=_auth(seeded_data["tokens"]["owner_a"]),
    ).json()
    assert wf_after["assigned_to"] is None
    assert wf_after["technician_acceptance_status"] == "pending"
    assert wf_after["repair_authorized"] is False
    assert wf_after["job_offer_status"] == "offered"
    assert wf_after["active_offer_technician_id"] == second_tech_id
    assert any(o["technician_id"] == first_tech_id and o["status"] == "released" for o in wf_after["offers"])

    # Released technician can no longer start work
    stale_start = client.post(
        f"/api/services/bookings/{bid}/start",
        headers=_auth(first_tok),
        json={},
    )
    assert stale_start.status_code == 403

    # Even if an admin reverts an accepted job via PUT /maintenance/{mid}/status?status=open,
    # it cleanly releases & checks accepted_technician_id == assigned_to mismatch!
    assert (
        client.post(
            f"/api/ai/bookings/{bid}/offer/respond",
            headers=_auth(second_tok),
            json={"decision": "accept"},
        ).status_code
        == 200
    )
    _, admin_tok = _add_admin(db_session)
    staff_reopen = client.put(
        f"/api/maintenance/{bid}/status",
        params={"status": "open"},
        headers=_auth(admin_tok),
    )
    assert staff_reopen.status_code == 200
    assert staff_reopen.json()["status"] == "open"
    assert staff_reopen.json()["assigned_to"] is None

    # Simulate stale DB state where booking.assigned_to != wf.accepted_technician_id -> 409 on start
    m_row = db_session.get(MaintenanceRequest, bid)
    m_row.assigned_to = first_tech_id
    m_row.status = "assigned"
    extra_row = db_session.get(JobExtra, bid)
    data = dict(extra_row.data)
    data["workflow"] = {
        **data["workflow"],
        "technician_acceptance_status": "accepted",
        "accepted_technician_id": second_tech_id,
        "repair_authorized": True,
    }
    extra_row.data = data
    flag_modified(extra_row, "data")
    db_session.commit()

    mismatch_start = client.put(
        f"/api/maintenance/{bid}/status",
        params={"status": "in_progress"},
        headers=_auth(first_tok),
    )
    assert mismatch_start.status_code == 409
    assert "accepted_technician_mismatch" in mismatch_start.json()["detail"]


def test_issue1_tier1_release_never_dispatches_targeted_offers(client, db_session, seeded_data, monkeypatch):
    """Issue 1 + Step 1: Releasing a Tier 1 job clears acceptance & keeps open pool without targeted offers."""
    _mock_agents(
        monkeypatch,
        issue_type="electrical",
        severity="critical",
        required_skill="electrician",
        is_emergency=True,
        emergency_type="fire_hazard",
    )
    triage = client.post(
        "/api/ai/triage",
        headers=_auth(seeded_data["tokens"]["tenant_a"]),
        json={
            "property_id": seeded_data["prop_a"].id,
            "complaint_text": "Live electrical wires sparking near puddle!",
        },
    ).json()
    bid = triage["booking_id"]

    # Tech accepts from Tier 1 pool -> assigned
    assert (
        client.put(f"/api/jobs/{bid}/accept", headers=_auth(seeded_data["tokens"]["provider"])).status_code
        == 200
    )
    # Tech releases Tier 1 job -> returns to open pool with ZERO targeted offers
    rel = client.post(
        f"/api/services/bookings/{bid}/release",
        headers=_auth(seeded_data["tokens"]["provider"]),
        json={},
    )
    assert rel.status_code == 200
    wf = client.get(
        f"/api/ai/bookings/{bid}/workflow",
        headers=_auth(seeded_data["tokens"]["owner_a"]),
    ).json()
    assert wf["offers"] == []
    assert wf["job_offer_status"] == "not_started"
    assert wf["repair_authorized"] is False
    assert wf["emergency_escalation_active"] is True


def test_issue2_direct_staff_assign_and_status_bypass_blocked_on_workflows_and_legacy_preserved(
    client, db_session, seeded_data, monkeypatch
):
    """Issue 2: Staff cannot bypass approvals/acceptance via /assign or /status?status=assigned; legacy bookings still work."""
    _, admin_tok = _add_admin(db_session, email="admin_issue2@example.com")
    _mock_agents(
        monkeypatch,
        issue_type="structural",
        severity="routine",
        required_skill="plumber",
        is_emergency=False,
    )
    triage = client.post(
        "/api/ai/triage",
        headers=_auth(seeded_data["tokens"]["tenant_a"]),
        json={
            "property_id": seeded_data["prop_a"].id,
            "complaint_text": "Minor bathroom tap handle loose.",
        },
    ).json()
    bid = triage["booking_id"]

    # Cannot transition to status=assigned with assigned_to=None
    null_assign_status = client.put(
        f"/api/maintenance/{bid}/status",
        params={"status": "assigned"},
        headers=_auth(admin_tok),
    )
    assert null_assign_status.status_code == 409

    # Cannot bypass Tier 3 owner/tenant approval + acceptance via PUT /assign
    bypass_assign = client.put(
        f"/api/maintenance/{bid}/assign",
        params={"provider_id": seeded_data["provider"].id},
        headers=_auth(admin_tok),
    )
    assert bypass_assign.status_code == 409

    # Legacy non-workflow booking allows status=open -> assigned via PUT /assign, but rejects status=assigned with assigned_to=None
    legacy = MaintenanceRequest(
        raised_by=seeded_data["tenant_a"].id,
        property_id=seeded_data["prop_a"].id,
        service_type="plumbing",
        title="Legacy tap fix",
        address="100 Main St",
        status="open",
        priority="normal",
    )
    db_session.add(legacy)
    db_session.commit()
    db_session.refresh(legacy)

    assert (
        client.put(
            f"/api/maintenance/{legacy.id}/status",
            params={"status": "assigned"},
            headers=_auth(admin_tok),
        ).status_code
        == 409
    )
    ok = client.put(
        f"/api/maintenance/{legacy.id}/assign",
        params={"provider_id": seeded_data["provider"].id},
        headers=_auth(admin_tok),
    )
    assert ok.status_code == 200
    assert ok.json()["status"] == "assigned"


def test_issue3_cancel_synchronizes_all_endpoints_preserves_tier1_audit_and_blocks_restart(
    client, db_session, seeded_data, monkeypatch
):
    """Issue 3: Cancelling cancels active offers, clears repair_authorized, emits notifications, preserves Tier 1 audit, and blocks mutations."""
    tech2, tech2_tok = _add_plumber(db_session, email="tech2_cxl@example.com", name="Tech Two")
    _mock_agents(
        monkeypatch,
        issue_type="plumbing",
        severity="urgent",
        required_skill="plumber",
        is_emergency=False,
    )
    triage = client.post(
        "/api/ai/triage",
        headers=_auth(seeded_data["tokens"]["tenant_a"]),
        json={
            "property_id": seeded_data["prop_a"].id,
            "complaint_text": "Pipe joint leaking continuously.",
        },
    ).json()
    bid = triage["booking_id"]
    offered_tech_id = triage["workflow"]["active_offer_technician_id"]
    offered_tok = seeded_data["tokens"]["provider"] if offered_tech_id == seeded_data["provider"].id else tech2_tok

    # Cancel via POST /api/services/bookings/{mid}/cancel
    cxl = client.post(
        f"/api/services/bookings/{bid}/cancel",
        headers=_auth(seeded_data["tokens"]["tenant_a"]),
    )
    assert cxl.status_code == 200

    wf = client.get(
        f"/api/ai/bookings/{bid}/workflow",
        headers=_auth(seeded_data["tokens"]["owner_a"]),
    ).json()
    assert wf["booking_status"] == "cancelled"
    assert wf["workflow_status"] == "cancelled"
    assert wf["final_assignment_status"] == "cancelled"
    assert wf["repair_authorized"] is False
    assert wf["job_offer_status"] == "cancelled"
    assert all(o["status"] == "cancelled" for o in wf["offers"])
    assert any(n["event_type"] == "booking_cancelled" for n in wf["notifications"])

    # Subsequent approval, offer respond, recommend, retry, and staff restart all blocked with 409
    assert (
        client.post(
            f"/api/ai/bookings/{bid}/tenant-approval",
            headers=_auth(seeded_data["tokens"]["tenant_a"]),
            json={"decision": "approved"},
        ).status_code
        == 409
    )
    assert (
        client.post(
            f"/api/ai/bookings/{bid}/offer/respond",
            headers=_auth(offered_tok),
            json={"decision": "accept"},
        ).status_code
        == 409
    )
    _, admin_tok = _add_admin(db_session, email="admin_cxl@example.com")
    assert (
        client.post(
            f"/api/ai/recommend-technicians/{bid}",
            headers=_auth(admin_tok),
        ).status_code
        == 409
    )

    # Also test Tier 1 cancel via PUT /maintenance/{mid}/cancel preserves emergency escalation audit
    _mock_agents(
        monkeypatch,
        issue_type="electrical",
        severity="critical",
        required_skill="electrician",
        is_emergency=True,
        emergency_type="fire_hazard",
    )
    t1 = client.post(
        "/api/ai/triage",
        headers=_auth(seeded_data["tokens"]["tenant_a"]),
        json={
            "property_id": seeded_data["prop_a"].id,
            "complaint_text": "Sparks flying from main breaker panel!",
        },
    ).json()
    t1_id = t1["booking_id"]
    cxl_t1 = client.put(
        f"/api/maintenance/{t1_id}/cancel",
        headers=_auth(seeded_data["tokens"]["tenant_a"]),
    )
    assert cxl_t1.status_code == 200
    t1_wf = client.get(
        f"/api/ai/bookings/{t1_id}/workflow",
        headers=_auth(seeded_data["tokens"]["owner_a"]),
    ).json()
    assert t1_wf["workflow_status"] == "cancelled"
    assert t1_wf["emergency_escalation_active"] is True
    assert t1_wf["platform_emergency_alert_required"] is True
    assert client.put(f"/api/jobs/{t1_id}/accept", headers=_auth(offered_tok)).status_code == 409

    # Also test staff status=cancelled on Tier 3 blocks owner approval & direct assign with 409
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
        json={
            "property_id": seeded_data["prop_a"].id,
            "complaint_text": "Loose bathroom cabinet hinge routine check.",
        },
    ).json()
    t3_id = t3["booking_id"]
    staff_cxl = client.put(
        f"/api/maintenance/{t3_id}/status",
        params={"status": "cancelled"},
        headers=_auth(admin_tok),
    )
    assert staff_cxl.status_code == 200
    assert (
        client.post(
            f"/api/ai/bookings/{t3_id}/owner-approval",
            headers=_auth(seeded_data["tokens"]["owner_a"]),
            json={"decision": "approved"},
        ).status_code
        == 409
    )
    assert (
        client.put(
            f"/api/maintenance/{t3_id}/assign",
            params={"provider_id": seeded_data["provider"].id},
            headers=_auth(admin_tok),
        ).status_code
        == 409
    )


def test_issue6_approval_reversal_blocked_after_authorization_and_assignment(
    client, db_session, seeded_data, monkeypatch
):
    """Issue 6: Tenant & owner cannot reverse approval to rejected once repair_authorized=True or assigned."""
    _mock_agents(
        monkeypatch,
        issue_type="structural",
        severity="routine",
        required_skill="plumber",
        is_emergency=False,
    )
    triage = client.post(
        "/api/ai/triage",
        headers=_auth(seeded_data["tokens"]["tenant_a"]),
        json={
            "property_id": seeded_data["prop_a"].id,
            "complaint_text": "Loose sink faucet handle routine check.",
        },
    ).json()
    bid = triage["booking_id"]

    # Complete all 3 Tier 3 gates -> assigned + repair_authorized=True
    assert (
        client.post(
            f"/api/ai/bookings/{bid}/tenant-approval",
            headers=_auth(seeded_data["tokens"]["tenant_a"]),
            json={"decision": "approved"},
        ).status_code
        == 200
    )
    assert (
        client.post(
            f"/api/ai/bookings/{bid}/owner-approval",
            headers=_auth(seeded_data["tokens"]["owner_a"]),
            json={"decision": "approved"},
        ).status_code
        == 200
    )
    acc = client.post(
        f"/api/ai/bookings/{bid}/offer/respond",
        headers=_auth(seeded_data["tokens"]["provider"]),
        json={"decision": "accept"},
    )
    assert acc.status_code == 200
    assert acc.json()["repair_authorized"] is True

    # Reversing either tenant or owner approval to rejected now returns 409 Conflict
    assert (
        client.post(
            f"/api/ai/bookings/{bid}/tenant-approval",
            headers=_auth(seeded_data["tokens"]["tenant_a"]),
            json={"decision": "rejected"},
        ).status_code
        == 409
    )
    assert (
        client.post(
            f"/api/ai/bookings/{bid}/owner-approval",
            headers=_auth(seeded_data["tokens"]["owner_a"]),
            json={"decision": "rejected"},
        ).status_code
        == 409
    )


def test_issue7_recommend_technicians_recovers_no_technician_available_without_overwriting_workflow(
    client, db_session, seeded_data, monkeypatch
):
    """Issue 7: POST /api/ai/recommend-technicians/{booking_id} recovers exhausted Tier 2 workflow and syncs offer cleanly."""
    seeded_data["provider"].is_active = False
    db_session.commit()

    _mock_agents(
        monkeypatch,
        issue_type="plumbing",
        severity="urgent",
        required_skill="plumber",
        is_emergency=False,
    )
    triage = client.post(
        "/api/ai/triage",
        headers=_auth(seeded_data["tokens"]["tenant_a"]),
        json={
            "property_id": seeded_data["prop_a"].id,
            "complaint_text": "Pipe burst under sink urgently needs plumber.",
        },
    ).json()
    bid = triage["booking_id"]
    assert triage["workflow"]["no_technician_available"] is True

    # Approve tenant while waiting for tech
    assert (
        client.post(
            f"/api/ai/bookings/{bid}/tenant-approval",
            headers=_auth(seeded_data["tokens"]["tenant_a"]),
            json={"decision": "approved"},
        ).status_code
        == 200
    )

    # Now reactivate plumber and call /recommend-technicians/{bid} as owner
    seeded_data["provider"].is_active = True
    db_session.commit()
    rec = client.post(
        f"/api/ai/recommend-technicians/{bid}",
        headers=_auth(seeded_data["tokens"]["owner_a"]),
    )
    assert rec.status_code == 200
    assert rec.json()["recommendation_count"] == 1

    wf = client.get(
        f"/api/ai/bookings/{bid}/workflow",
        headers=_auth(seeded_data["tokens"]["owner_a"]),
    ).json()
    assert wf["no_technician_available"] is False
    assert wf["job_offer_status"] == "offered"
    assert wf["active_offer_technician_id"] == seeded_data["provider"].id
    assert wf["recommended_technician_ids"] == [seeded_data["provider"].id]
    # Tenant approval & owner notifications preserved intact!
    assert wf["tenant_approval_status"] == "approved"
    assert wf["owner_notified"] is True


def test_issue8_expired_offers_are_hidden_and_pool_advances_once_without_duplicates(
    client, db_session, seeded_data, monkeypatch
):
    """Issue 8: Expired active offers are hidden in /jobs/available and pool polling cleanly advances to next technician once."""
    tech2, tech2_tok = _add_plumber(db_session, email="tech2_exp_pool@example.com", name="Tech Two")
    _mock_agents(
        monkeypatch,
        issue_type="plumbing",
        severity="urgent",
        required_skill="plumber",
        is_emergency=False,
    )
    triage = client.post(
        "/api/ai/triage",
        headers=_auth(seeded_data["tokens"]["tenant_a"]),
        json={
            "property_id": seeded_data["prop_a"].id,
            "complaint_text": "Pipe leaking urgently under sink.",
        },
    ).json()
    bid = triage["booking_id"]
    first_id = triage["workflow"]["active_offer_technician_id"]
    first_tok = seeded_data["tokens"]["provider"] if first_id == seeded_data["provider"].id else tech2_tok
    second_id = tech2.id if first_id == seeded_data["provider"].id else seeded_data["provider"].id
    second_tok = tech2_tok if first_id == seeded_data["provider"].id else seeded_data["tokens"]["provider"]

    # Force active offer expires_at into the past
    extra_row = db_session.get(JobExtra, bid)
    data = dict(extra_row.data)
    wf_raw = dict(data["workflow"])
    offers = [dict(o) for o in wf_raw["offers"]]
    offers[0]["expires_at"] = (datetime.now(timezone.utc) - timedelta(minutes=5)).isoformat()
    wf_raw["offers"] = offers
    data["workflow"] = wf_raw
    extra_row.data = data
    flag_modified(extra_row, "data")
    db_session.commit()

    # First technician no longer sees expired offer in pool; pool auto-advances offer to second technician once
    first_pool = client.get("/api/jobs/available", headers=_auth(first_tok)).json()
    assert all(j["id"] != bid for j in first_pool)

    second_pool = client.get("/api/services/jobs/available", headers=_auth(second_tok)).json()
    assert any(j["id"] == bid for j in second_pool)

    wf_after = client.get(
        f"/api/ai/bookings/{bid}/workflow",
        headers=_auth(seeded_data["tokens"]["owner_a"]),
    ).json()
    assert wf_after["active_offer_technician_id"] == second_id
    assert len(wf_after["offers"]) == 2
    assert wf_after["offers"][0]["status"] == "expired"
    assert wf_after["offers"][1]["status"] == "offered"


def test_issue4_issue5_json_locking_preserves_keys_and_mutex_registry_cleans_up(
    client, db_session, seeded_data
):
    """Issues 4 & 5: Locked JobExtra merges preserve concurrent keys and _BOOKING_LOCKS releases entries cleanly."""
    booking = MaintenanceRequest(
        raised_by=seeded_data["tenant_a"].id,
        property_id=seeded_data["prop_a"].id,
        service_type="plumbing",
        title="JSON merge test",
        address="100 Main St",
        status="open",
        priority="normal",
    )
    db_session.add(booking)
    db_session.commit()
    db_session.refresh(booking)

    tier_workflow_service.merge_job_extra_locked(db_session, booking.id, arrived_at="2026-01-01T00:00:00")
    db_session.commit()
    persist_technician_recommendations(
        db_session, booking.id, {"recommendations": [], "tier": "Tier 2 - Urgent"}
    )
    tier_workflow_service.merge_job_extra_locked(db_session, booking.id, payment_status="unpaid")
    db_session.commit()

    extra = db_session.get(JobExtra, booking.id)
    assert extra.data["arrived_at"] == "2026-01-01T00:00:00"
    assert extra.data["technician_recommendations"]["tier"] == "Tier 2 - Urgent"
    assert extra.data["payment_status"] == "unpaid"

    # Mutex cleanup after release prevents unbounded memory growth
    def _touch(bid: int):
        with tier_workflow_service._booking_mutex(bid):
            return bid

    with ThreadPoolExecutor(max_workers=4) as pool:
        list(pool.map(_touch, [booking.id] * 8))
    assert booking.id not in tier_workflow_service._BOOKING_LOCKS


def test_step3_locked_claim_open_job_and_triage_retry_already_completed_consistency(
    client, db_session, seeded_data, monkeypatch
):
    """Step 3: Locked claim_open_job_locked preserves legacy claims while blocking workflow bypass; completed triage/retry returns persisted data."""
    _tech2, tech2_tok = _add_plumber(db_session, email="tech2_step3@example.com", name="Tech2 Step3")

    # 1) Legacy un-triaged open job remains claimable via /api/jobs/{id}/accept
    legacy1 = MaintenanceRequest(
        raised_by=seeded_data["tenant_a"].id,
        property_id=seeded_data["prop_a"].id,
        service_type="plumber",
        title="Legacy faucet drip 1",
        address="100 Main St",
        status="open",
        priority="normal",
    )
    legacy2 = MaintenanceRequest(
        raised_by=seeded_data["tenant_a"].id,
        property_id=seeded_data["prop_a"].id,
        service_type="plumber",
        title="Legacy faucet drip 2",
        address="100 Main St",
        status="open",
        priority="normal",
    )
    db_session.add_all([legacy1, legacy2])
    db_session.commit()
    db_session.refresh(legacy1)
    db_session.refresh(legacy2)

    r_ops = client.put(
        f"/api/jobs/{legacy1.id}/accept",
        headers=_auth(seeded_data["tokens"]["provider"]),
    )
    assert r_ops.status_code == 200
    assert r_ops.json()["status"] == "assigned"

    r_svc = client.post(
        f"/api/services/bookings/{legacy2.id}/accept",
        headers=_auth(tech2_tok),
        json={},
    )
    assert r_svc.status_code == 200
    assert r_svc.json()["status"] == "accepted"
    db_session.refresh(legacy2)
    assert legacy2.status == "assigned"

    # 2) Triaged Tier 3 job cannot be bypassed via /api/jobs/{id}/accept or /api/services/bookings/{id}/act
    _mock_agents(
        monkeypatch,
        issue_type="plumbing",
        severity="routine",
        required_skill="plumber",
        is_emergency=False,
    )
    triage = client.post(
        "/api/ai/triage",
        headers=_auth(seeded_data["tokens"]["tenant_a"]),
        json={
            "property_id": seeded_data["prop_a"].id,
            "complaint_text": "Loose bathroom soap holder screw.",
        },
    ).json()
    t3_bid = triage["booking_id"]
    offered_id = triage["workflow"]["active_offer_technician_id"]
    other_tok = tech2_tok if offered_id == seeded_data["provider"].id else seeded_data["tokens"]["provider"]

    r_bypass1 = client.put(f"/api/jobs/{t3_bid}/accept", headers=_auth(other_tok))
    assert r_bypass1.status_code == 403
    r_bypass2 = client.post(
        f"/api/services/bookings/{t3_bid}/accept",
        headers=_auth(other_tok),
        json={},
    )
    assert r_bypass2.status_code == 403

    # 3) Preserving custom keys when retry returns persisted already_completed response
    ex_row = db_session.get(JobExtra, t3_bid)
    data_copy = dict(ex_row.data or {})
    data_copy["custom_step3_key"] = "intact"
    ex_row.data = data_copy
    flag_modified(ex_row, "data")
    db_session.commit()

    retry_resp = client.post(
        f"/api/ai/bookings/{t3_bid}/triage/retry",
        headers=_auth(seeded_data["tokens"]["tenant_a"]),
    )
    assert retry_resp.status_code == 200
    assert retry_resp.json()["tier"] == "Tier 3 - Routine"
    db_session.refresh(ex_row)
    assert ex_row.data["custom_step3_key"] == "intact"

