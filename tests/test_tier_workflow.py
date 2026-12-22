"""Comprehensive isolated SQLite tests for Phase 2 FastAPI + AI Engine tier workflow."""

from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone

from fastapi.testclient import TestClient
import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from app.config import settings
from app.database import Base, get_db
from app.main import app
from app.models import MaintenanceRequest, Role, User
from app.pro_models import JobExtra, ProProfile
from app.security import create_token, hash_password
from app.services import tier_workflow_service
from app.services.ai_triage_service import ComplaintTriageResult
from schemas.complaint_schema import ComplaintAnalysis
from schemas.emergency_schema import EmergencyAssessment


class _FakeStructuredLLM:
    def __init__(self, payload=None, exc: Exception | None = None):
        self._payload = payload
        self._exc = exc

    def with_structured_output(self, _schema):
        return self

    def invoke(self, _messages):
        if self._exc is not None:
            raise self._exc
        return self._payload


def _auth(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}


def _mock_agents(monkeypatch, *, issue_type: str, severity: str, required_skill: str, is_emergency: bool, emergency_type: str | None = None):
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
                confidence=0.93,
                recommended_action=f"Dispatch {required_skill} for {issue_type}.",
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
                severity=severity,  # type: ignore[arg-type]
                immediate_safety_guidance=(
                    "Evacuate immediately and contact local emergency services."
                    if is_emergency
                    else f"Standard safety guidance for {severity} issue."
                ),
                escalation_required=is_emergency,
                confidence=0.92,
            )
        ),
    )


def _add_plumber(db_session, *, email: str, name: str, available: bool = True, area: str = "Marina") -> tuple[User, str]:
    tech = User(
        name=name,
        email=email,
        phone="555000111",
        password_hash=hash_password("pass1234"),
        role=Role.service_provider,
        service_type="plumber",
        is_active=True,
    )
    db_session.add(tech)
    db_session.flush()
    db_session.add(
        ProProfile(
            user_id=tech.id,
            data={"complete": True, "available": available, "skills": ["plumbing"], "service_area": area},
        )
    )
    db_session.commit()
    db_session.refresh(tech)
    return tech, create_token(tech.id, tech.role.value)


@pytest.fixture(autouse=True)
def _reset_notification_provider():
    tier_workflow_service.set_external_notification_provider(None)
    yield
    tier_workflow_service.set_external_notification_provider(None)


def test_tier1_emergency_alerts_no_super_admin_user_and_immediate_handling(
    client, db_session, seeded_data, monkeypatch
):
    """Step 1 Tier 1: independent Email + SMS platform alerts & owner alert without tech dispatch or super_admin user."""
    assert db_session.query(User).filter(User.role == Role.super_admin).count() == 0
    monkeypatch.setattr(settings, "EMERGENCY_ALERT_ENABLED", True)
    monkeypatch.setattr(settings, "EMERGENCY_ALERT_EMAIL", "ops-emergency@propverse.test")
    monkeypatch.setattr(settings, "EMERGENCY_ALERT_PHONE", "+971501234567")

    _mock_agents(
        monkeypatch,
        issue_type="plumbing",
        severity="critical",
        required_skill="plumber",
        is_emergency=True,
        emergency_type="water_near_electrical_hazard",
    )

    resp = client.post(
        "/api/ai/triage",
        headers=_auth(seeded_data["tokens"]["tenant_a"]),
        json={
            "property_id": seeded_data["prop_a"].id,
            "unit_id": seeded_data["unit_a"].id,
            "complaint_text": "Burst pipe spraying water onto electrical outlet in kitchen!",
        },
    )
    assert resp.status_code == 200
    body = resp.json()
    bid = body["booking_id"]
    assert body["tier"] == "Tier 1 - Critical"
    wf = body["workflow"]
    assert wf["owner_notification_required"] is True
    assert wf["owner_notified"] is True
    assert wf["platform_emergency_alert_required"] is True
    assert wf["emergency_escalation_active"] is True
    assert wf["emergency_handling_active"] is True
    assert "ops-emergency@propverse.test" in wf["platform_alert_recipient"]
    assert "+971501234567" in wf["platform_alert_recipient"]
    assert wf["platform_alert_status"] == "pending"
    assert wf["tenant_approval_required"] is False
    assert wf["owner_approval_required"] is False

    # Step 1: Tier 1 does NOT initiate technician recommendation or offers, and repair_authorized starts False
    assert wf["recommendation_status"] == "not_started_tier1_emergency"
    assert wf["recommended_technician_ids"] == []
    assert wf["offers"] == []
    assert wf["job_offer_status"] == "not_started"
    assert wf["repair_authorized"] is False
    assert wf["final_assignment_status"] == "unassigned"

    # Verify independent Email, SMS, and Owner notification payloads without super_admin role
    email_ntf = next(
        n for n in wf["notifications"]
        if n["event_type"] == "platform_emergency_alert" and n["channel"] == "email"
    )
    sms_ntf = next(
        n for n in wf["notifications"]
        if n["event_type"] == "platform_emergency_alert" and n["channel"] == "sms"
    )
    owner_ntf = next(
        n for n in wf["notifications"]
        if n["event_type"] == "owner_complaint_submitted"
    )
    assert email_ntf["recipient_role"] == "platform_emergency_contact"
    assert email_ntf["external_delivery_sent"] is False
    assert f"EMG-{bid}" in email_ntf["subject"]
    assert "Emergency ID:" in email_ntf["message"]
    assert "Complaint ID:" in email_ntf["message"]
    assert "Property Address:" in email_ntf["message"]
    assert "Emergency Type: water_near_electrical_hazard" in email_ntf["message"]
    assert "Emergency Severity: critical" in email_ntf["message"]
    assert "AI Emergency Assessment Summary:" in email_ntf["message"]
    assert "Complaint Description:" in email_ntf["message"]
    assert "Reported Timestamp:" in email_ntf["message"]
    assert "Current Emergency Status: emergency_escalation_active" in email_ntf["message"]

    assert sms_ntf["recipient_role"] == "platform_emergency_contact"
    assert sms_ntf["external_delivery_sent"] is False
    assert f"EMG-{bid}" in sms_ntf["message"]
    assert "water_near_electrical_hazard" in sms_ntf["message"]

    assert owner_ntf["recipient_role"] == "owner"
    assert owner_ntf["recipient_user_id"] == seeded_data["owner_a"].id

    # Duplicate trigger must NOT create duplicate emergency events
    dup_resp = client.post(
        "/api/ai/triage",
        headers=_auth(seeded_data["tokens"]["tenant_a"]),
        json={
            "booking_id": bid,
            "property_id": seeded_data["prop_a"].id,
            "complaint_text": "Burst pipe spraying water onto electrical outlet in kitchen!",
        },
    )
    assert dup_resp.status_code == 200
    assert len(dup_resp.json()["workflow"]["notifications"]) == len(wf["notifications"])


def test_tier1_repair_authorization_blocks_unaccepted_and_allows_accepted_assigned(
    client, db_session, seeded_data, monkeypatch
):
    """Step 1 repair gate: staff cannot bypass via /status or /assign; accepted+assigned technician unlocks repair."""
    monkeypatch.setattr(settings, "EMERGENCY_ALERT_ENABLED", True)
    monkeypatch.setattr(settings, "EMERGENCY_ALERT_EMAIL", "ops-emergency@propverse.test")

    admin = User(name="Staff T1", email="staff_t1@example.com", password_hash=hash_password("pass1234"), role=Role.admin)
    db_session.add(admin)
    db_session.commit()
    admin_tok = create_token(admin.id, Role.admin.value)

    _mock_agents(
        monkeypatch,
        issue_type="plumbing",
        severity="critical",
        required_skill="plumber",
        is_emergency=True,
        emergency_type="flooding",
    )

    triage = client.post(
        "/api/ai/triage",
        headers=_auth(seeded_data["tokens"]["tenant_a"]),
        json={
            "property_id": seeded_data["prop_a"].id,
            "complaint_text": "Burst pipe flooding kitchen floor!",
        },
    ).json()
    bid = triage["booking_id"]
    assert triage["workflow"]["repair_authorized"] is False
    assert triage["workflow"]["emergency_handling_active"] is True

    # Staff cannot bypass authorization with direct "open -> in_progress"
    staff_bypass = client.put(
        f"/api/maintenance/{bid}/status",
        params={"status": "in_progress"},
        headers=_auth(admin_tok),
    )
    assert staff_bypass.status_code == 409

    # Staff cannot bypass authorization via direct PUT /assign without technician acceptance (409)
    staff_assign_bypass = client.put(
        f"/api/maintenance/{bid}/assign",
        params={"provider_id": seeded_data["provider"].id},
        headers=_auth(admin_tok),
    )
    assert staff_assign_bypass.status_code == 409

    # Staff cannot bypass repair start either (409), and emergency handling stays active!
    unaccepted_start = client.put(
        f"/api/maintenance/{bid}/status",
        params={"status": "in_progress"},
        headers=_auth(admin_tok),
    )
    assert unaccepted_start.status_code == 409

    wf_after_block = client.get(
        f"/api/ai/bookings/{bid}/workflow",
        headers=_auth(seeded_data["tokens"]["owner_a"]),
    ).json()
    assert wf_after_block["emergency_escalation_active"] is True
    assert wf_after_block["emergency_handling_active"] is True
    assert wf_after_block["repair_authorized"] is False

    # Technician accepts through the standard pool accept endpoint
    acc = client.put(f"/api/jobs/{bid}/accept", headers=_auth(seeded_data["tokens"]["provider"]))
    assert acc.status_code == 200
    assert acc.json()["assigned_to"] == seeded_data["provider"].id
    assert acc.json()["status"] == "assigned"

    wf_accepted = client.get(
        f"/api/ai/bookings/{bid}/workflow",
        headers=_auth(seeded_data["tokens"]["owner_a"]),
    ).json()
    assert wf_accepted["technician_acceptance_status"] == "accepted"
    assert wf_accepted["repair_authorized"] is True
    assert wf_accepted["final_assignment_status"] == "assigned"

    started = client.put(
        f"/api/maintenance/{bid}/status",
        params={"status": "in_progress"},
        headers=_auth(seeded_data["tokens"]["provider"]),
    )
    assert started.status_code == 200
    assert started.json()["status"] == "in_progress"


def test_tier1_unconfigured_disabled_and_independent_provider_failure_isolation(
    client, db_session, seeded_data, monkeypatch
):
    """Missing/invalid recipient, disabled alerts, platform failure, and owner failure never block each other or escalation."""
    _mock_agents(
        monkeypatch,
        issue_type="plumbing",
        severity="critical",
        required_skill="plumber",
        is_emergency=True,
        emergency_type="flooding",
    )

    # Case 1: Disabled emergency alerts still activate escalation + handling + owner notification
    monkeypatch.setattr(settings, "EMERGENCY_ALERT_ENABLED", False)
    monkeypatch.setattr(settings, "EMERGENCY_ALERT_EMAIL", "ops@propverse.test")
    r_disabled = client.post(
        "/api/ai/triage",
        headers=_auth(seeded_data["tokens"]["tenant_a"]),
        json={"property_id": seeded_data["prop_a"].id, "complaint_text": "Flooding bedroom floor!"},
    ).json()["workflow"]
    assert r_disabled["emergency_escalation_active"] is True
    assert r_disabled["emergency_handling_active"] is True
    assert r_disabled["platform_alert_status"] == "disabled"
    assert r_disabled["owner_notified"] is True

    # Case 2: Invalid / missing recipient records recorded_unconfigured_recipient without halting
    monkeypatch.setattr(settings, "EMERGENCY_ALERT_ENABLED", True)
    monkeypatch.setattr(settings, "EMERGENCY_ALERT_EMAIL", "not-an-email")
    monkeypatch.setattr(settings, "EMERGENCY_ALERT_PHONE", "123")
    monkeypatch.setattr(settings, "EMERGENCY_ALERT_RECIPIENT", None)
    r_invalid = client.post(
        "/api/ai/triage",
        headers=_auth(seeded_data["tokens"]["tenant_a"]),
        json={"property_id": seeded_data["prop_a"].id, "complaint_text": "Water pouring near breaker!"},
    ).json()["workflow"]
    assert r_invalid["emergency_escalation_active"] is True
    assert r_invalid["emergency_handling_active"] is True
    assert r_invalid["platform_alert_status"] == "recorded_unconfigured_recipient"
    assert r_invalid["owner_notified"] is True

    # Case 3: Platform failure does NOT block owner delivery; owner failure does NOT block platform delivery
    class _SelectiveFailingProvider:
        def __init__(self, fail_role: str):
            self.fail_role = fail_role

        def send(self, *, recipient_role: str, **_kwargs):
            if recipient_role == self.fail_role:
                raise RuntimeError(f"Simulated failure for {recipient_role}")
            return True

    monkeypatch.setattr(settings, "EMERGENCY_ALERT_EMAIL", "ops@propverse.test")
    monkeypatch.setattr(settings, "EMERGENCY_ALERT_PHONE", "+971509998888")

    # 3a: Platform fails -> Owner still succeeds ("sent")
    tier_workflow_service.set_external_notification_provider(_SelectiveFailingProvider("platform_emergency_contact"))
    r_plat_fail = client.post(
        "/api/ai/triage",
        headers=_auth(seeded_data["tokens"]["tenant_a"]),
        json={"property_id": seeded_data["prop_a"].id, "complaint_text": "Gas leak smell in kitchen!"},
    ).json()["workflow"]
    assert r_plat_fail["emergency_escalation_active"] is True
    assert r_plat_fail["platform_alert_status"] == "failed"
    owner_ok = next(n for n in r_plat_fail["notifications"] if n["event_type"] == "owner_complaint_submitted")
    assert owner_ok["delivery_status"] == "sent"
    assert owner_ok["external_delivery_sent"] is True

    # 3b: Owner fails -> Platform Email & SMS still succeed ("sent")
    tier_workflow_service.set_external_notification_provider(_SelectiveFailingProvider("owner"))
    r_owner_fail = client.post(
        "/api/ai/triage",
        headers=_auth(seeded_data["tokens"]["tenant_a"]),
        json={"property_id": seeded_data["prop_a"].id, "complaint_text": "Live wires sparking near sink!"},
    ).json()["workflow"]
    assert r_owner_fail["emergency_escalation_active"] is True
    assert r_owner_fail["platform_alert_status"] == "sent"
    owner_fail = next(n for n in r_owner_fail["notifications"] if n["event_type"] == "owner_complaint_submitted")
    assert owner_fail["delivery_status"] == "failed"
    assert owner_fail["external_delivery_sent"] is False
    plat_sms = next(
        n for n in r_owner_fail["notifications"]
        if n["event_type"] == "platform_emergency_alert" and n["channel"] == "sms"
    )
    assert plat_sms["delivery_status"] == "sent"
    assert plat_sms["external_delivery_sent"] is True


def test_backend_does_not_reclassify_ai_tier(client, db_session, seeded_data, monkeypatch):
    """Backend preserves AI Engine's exact returned tier without reclassifying or invoking another LLM."""
    monkeypatch.setattr(
        "app.routers.ai.run_complaint_triage",
        lambda _text: ComplaintTriageResult(
            processing_status="completed",
            complaint_analysis=ComplaintAnalysis(
                issue_type="other",
                severity="routine",
                required_skill="plumber",
                safety_risk=False,
                confidence=0.88,
                recommended_action="Check pipe.",
            ),
            emergency_assessment=EmergencyAssessment(
                is_emergency=False,
                emergency_type=None,
                severity="routine",
                immediate_safety_guidance="Standard precaution.",
                escalation_required=False,
                confidence=0.88,
            ),
            # Deliberately return Tier 2 - Urgent from AI boundary; backend must trust AI tier verbatim
            tier="Tier 2 - Urgent",
            emergency_escalation_required=False,
            owner_manager_notification_required=True,
            technician_response_required="urgent",
            immediate_safety_guidance="Standard precaution.",
            recommended_next_step="Require owner notification.",
            safety_floor_applied=False,
        ),
    )

    resp = client.post(
        "/api/ai/triage",
        headers=_auth(seeded_data["tokens"]["tenant_a"]),
        json={"property_id": seeded_data["prop_a"].id, "complaint_text": "Tap check."},
    )
    assert resp.status_code == 200
    wf = resp.json()["workflow"]
    assert wf["tier"] == "Tier 2 - Urgent"
    assert wf["tenant_approval_required"] is True
    assert wf["owner_approval_required"] is False


def test_tier2_tenant_approval_and_technician_acceptance_gate_work_start(
    client, db_session, seeded_data, monkeypatch
):
    """Tier 2: owner notified, no platform alert, tenant approval + tech acceptance required before in_progress."""
    monkeypatch.setattr(settings, "EMERGENCY_ALERT_RECIPIENT", "ops-emergency@propverse.test")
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
            "complaint_text": "Kitchen sink pipe leaking constantly.",
        },
    ).json()
    bid = triage["booking_id"]
    wf = triage["workflow"]
    assert wf["tier"] == "Tier 2 - Urgent"
    assert wf["owner_notified"] is True
    assert wf["platform_emergency_alert_required"] is False
    assert wf["platform_alert_status"] == "not_required"
    assert all(n["event_type"] != "super_admin_emergency_alert" for n in wf["notifications"])
    assert wf["tenant_approval_required"] is True
    assert wf["owner_approval_required"] is False
    assert wf["repair_authorized"] is False

    # Owner approval rejected with 400 on Tier 2
    assert (
        client.post(
            f"/api/ai/bookings/{bid}/owner-approval",
            headers=_auth(seeded_data["tokens"]["owner_a"]),
            json={"decision": "approved"},
        ).status_code
        == 400
    )

    # Technician accepts first -> booking stays open / unassigned and repair_authorized=False until tenant approves!
    acc = client.put(f"/api/jobs/{bid}/accept", headers=_auth(seeded_data["tokens"]["provider"]))
    assert acc.status_code == 200
    assert acc.json()["status"] == "open"
    assert acc.json()["assigned_to"] is None

    wf_mid = client.get(
        f"/api/ai/bookings/{bid}/workflow",
        headers=_auth(seeded_data["tokens"]["tenant_a"]),
    ).json()
    assert wf_mid["technician_acceptance_status"] == "accepted"
    assert wf_mid["repair_authorized"] is False

    # Unauthorized tenant_b or owner_a cannot submit tenant approval
    assert (
        client.post(
            f"/api/ai/bookings/{bid}/tenant-approval",
            headers=_auth(seeded_data["tokens"]["tenant_b"]),
            json={"decision": "approved"},
        ).status_code
        == 403
    )
    assert (
        client.post(
            f"/api/ai/bookings/{bid}/tenant-approval",
            headers=_auth(seeded_data["tokens"]["owner_a"]),
            json={"decision": "approved"},
        ).status_code
        == 403
    )

    # Tenant A approves -> repair_authorized becomes True, booking becomes assigned
    app_resp = client.post(
        f"/api/ai/bookings/{bid}/tenant-approval",
        headers=_auth(seeded_data["tokens"]["tenant_a"]),
        json={"decision": "approved", "note": "Access tomorrow morning"},
    )
    assert app_resp.status_code == 200
    wf_done = app_resp.json()
    assert wf_done["tenant_approval_status"] == "approved"
    assert wf_done["repair_authorized"] is True
    assert wf_done["assigned_to"] == seeded_data["provider"].id
    assert wf_done["booking_status"] == "assigned"

    # Now provider can start work
    start = client.put(
        f"/api/maintenance/{bid}/status",
        params={"status": "in_progress"},
        headers=_auth(seeded_data["tokens"]["provider"]),
    )
    assert start.status_code == 200
    assert start.json()["status"] == "in_progress"


def test_tier3_offer_before_owner_approval_and_three_way_authorization_gate(
    client, db_session, seeded_data, monkeypatch
):
    """Tier 3: owner notified, offer created first (409 if missing), owner + tenant + tech required to start work."""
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
            "complaint_text": "Loose bathroom faucet trim needs routine tightening.",
        },
    ).json()
    bid = triage["booking_id"]
    wf = triage["workflow"]
    assert wf["tier"] == "Tier 3 - Routine"
    assert wf["owner_notified"] is True
    assert wf["platform_emergency_alert_required"] is False
    assert wf["owner_approval_required"] is True
    assert wf["tenant_approval_required"] is True
    assert wf["repair_authorized"] is False
    assert len(wf["offers"]) == 1

    # Verify notification log records technician offer BEFORE owner_approval_requested
    event_order = [n["event_type"] for n in wf["notifications"]]
    assert event_order.index("technician_job_offer") < event_order.index("owner_approval_requested")

    # Wrong owner or manager cannot submit owner approval
    owner_b = User(
        name="Owner B",
        email="ownerb_wf@example.com",
        password_hash=hash_password("pass1234"),
        role=Role.owner,
    )
    db_session.add(owner_b)
    db_session.commit()
    assert (
        client.post(
            f"/api/ai/bookings/{bid}/owner-approval",
            headers=_auth(create_token(owner_b.id, Role.owner.value)),
            json={"decision": "approved"},
        ).status_code
        == 403
    )

    # Tenant approves + Owner approves, BEFORE technician accepts -> still unauthorized & unassigned
    assert (
        client.post(
            f"/api/ai/bookings/{bid}/tenant-approval",
            headers=_auth(seeded_data["tokens"]["tenant_a"]),
            json={"decision": "approved"},
        ).json()["repair_authorized"]
        is False
    )
    owner_app = client.post(
        f"/api/ai/bookings/{bid}/owner-approval",
        headers=_auth(seeded_data["tokens"]["owner_a"]),
        json={"decision": "approved"},
    ).json()
    assert owner_app["owner_approval_status"] == "approved"
    assert owner_app["repair_authorized"] is False
    assert owner_app["assigned_to"] is None

    # Technician accepts via Flutter services route -> all 3 conditions met -> assigned + repair_authorized=True!
    acc = client.post(
        f"/api/services/bookings/{bid}/accept",
        headers=_auth(seeded_data["tokens"]["provider"]),
        json={},
    )
    assert acc.status_code == 200
    assert acc.json()["status"] == "accepted"  # services.py STATUS maps assigned -> accepted

    wf_ready = client.get(
        f"/api/ai/bookings/{bid}/workflow",
        headers=_auth(seeded_data["tokens"]["owner_a"]),
    ).json()
    assert wf_ready["repair_authorized"] is True
    assert wf_ready["assigned_to"] == seeded_data["provider"].id

    # Repair start succeeds once repair_authorized=True
    started = client.post(
        f"/api/services/bookings/{bid}/start",
        headers=_auth(seeded_data["tokens"]["provider"]),
        json={},
    )
    assert started.status_code == 200
    assert started.json()["status"] == "in_progress"


def test_tier3_blocks_owner_approval_if_no_offer_exists_and_blocks_premature_start(
    client, db_session, seeded_data, monkeypatch
):
    """If no technician offer exists on Tier 3, owner approval returns 409; staff/tech start before auth returns 409."""
    # Deactivate existing provider so no offers can be created
    seeded_data["provider"].is_active = False
    db_session.commit()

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
            "complaint_text": "Minor pipe drip with zero available technicians.",
        },
    ).json()
    bid = triage["booking_id"]
    wf = triage["workflow"]
    assert wf["no_technician_available"] is True
    assert wf["final_assignment_status"] == "blocked_no_technician"
    assert any(n["event_type"] == "owner_no_technician_alert" for n in wf["notifications"])

    # Owner cannot approve Tier 3 when zero offers exist
    owner_resp = client.post(
        f"/api/ai/bookings/{bid}/owner-approval",
        headers=_auth(seeded_data["tokens"]["owner_a"]),
        json={"decision": "approved"},
    )
    assert owner_resp.status_code == 409

    # Staff override prematurely via PUT /assign is blocked (409), and repair start is also blocked (409)
    seeded_data["provider"].is_active = True
    admin = User(name="Staff", email="staff_guard@example.com", password_hash=hash_password("pass1234"), role=Role.admin)
    db_session.add(admin)
    db_session.commit()
    admin_tok = create_token(admin.id, Role.admin.value)

    assign_block = client.put(
        f"/api/maintenance/{bid}/assign",
        params={"provider_id": seeded_data["provider"].id},
        headers=_auth(admin_tok),
    )
    assert assign_block.status_code == 409
    blocked_start = client.put(
        f"/api/maintenance/{bid}/status",
        params={"status": "in_progress"},
        headers=_auth(admin_tok),
    )
    assert blocked_start.status_code == 409
    assert "not authorized" in blocked_start.json()["detail"].lower()


def test_decline_expiry_sequential_reoffer_exhaustion_and_duplicate_offer_prevention(
    client, db_session, seeded_data, monkeypatch
):
    """Declining or expiring an offer re-offers to next eligible technician without duplicates, then alerts owner on exhaustion."""
    tech2, tech2_tok = _add_plumber(db_session, email="tech2_seq@example.com", name="Tech Two", area="Marina")
    tech3, tech3_tok = _add_plumber(db_session, email="tech3_seq@example.com", name="Tech Three", area="Marina")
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
        json={"property_id": seeded_data["prop_a"].id, "complaint_text": "Pipe leak under sink."},
    ).json()
    bid = triage["booking_id"]
    first_tech = triage["workflow"]["active_offer_technician_id"]
    tok_map = {
        seeded_data["provider"].id: seeded_data["tokens"]["provider"],
        tech2.id: tech2_tok,
        tech3.id: tech3_tok,
    }

    # 1st technician declines -> re-offers to 2nd distinct technician
    dec1 = client.post(
        f"/api/ai/bookings/{bid}/offer/respond",
        headers=_auth(tok_map[first_tech]),
        json={"decision": "decline", "reason": "Too far"},
    )
    assert dec1.status_code == 200
    wf1 = dec1.json()
    second_tech = wf1["active_offer_technician_id"]
    assert second_tech is not None and second_tech != first_tech
    assert len(wf1["offers"]) == 2
    assert wf1["offers"][0]["status"] == "declined"
    assert wf1["offers"][1]["status"] == "offered"

    # 2nd technician offer expires (simulate TTL expiration + attempted accept -> 409 + auto-advances to 3rd!)
    extra_row = db_session.get(JobExtra, bid)
    data_copy = dict(extra_row.data)
    wf_copy = dict(data_copy["workflow"])
    offers_copy = [dict(o) for o in wf_copy["offers"]]
    offers_copy[1]["expires_at"] = (datetime.now(timezone.utc) - timedelta(minutes=5)).isoformat()
    wf_copy["offers"] = offers_copy
    data_copy["workflow"] = wf_copy
    extra_row.data = data_copy
    db_session.commit()

    exp_accept = client.post(
        f"/api/ai/bookings/{bid}/offer/respond",
        headers=_auth(tok_map[second_tech]),
        json={"decision": "accept"},
    )
    assert exp_accept.status_code == 409

    wf2 = client.get(f"/api/ai/bookings/{bid}/workflow", headers=_auth(seeded_data["tokens"]["tenant_a"])).json()
    third_tech = wf2["active_offer_technician_id"]
    assert third_tech is not None and third_tech not in (first_tech, second_tech)
    assert wf2["offers"][1]["status"] == "expired"
    assert wf2["offers"][2]["status"] == "offered"

    # 3rd technician declines via Flutter /api/services/bookings/{id}/decline -> pool exhausted!
    dec3 = client.post(
        f"/api/services/bookings/{bid}/decline",
        headers=_auth(tok_map[third_tech]),
        json={},
    )
    assert dec3.status_code == 200

    wf_exhausted = client.get(
        f"/api/ai/bookings/{bid}/workflow",
        headers=_auth(seeded_data["tokens"]["owner_a"]),
    ).json()
    assert wf_exhausted["no_technician_available"] is True
    assert wf_exhausted["job_offer_status"] == "no_technician_available"
    assert wf_exhausted["final_assignment_status"] == "blocked_no_technician"
    assert len({o["technician_id"] for o in wf_exhausted["offers"]}) == 3  # no duplicate tech offers!
    assert any(n["event_type"] == "owner_no_technician_alert" for n in wf_exhausted["notifications"])


def test_ai_failure_recovery_and_duplicate_trigger_idempotency(
    client, db_session, seeded_data, monkeypatch
):
    """AI failure keeps booking retryable; retry completes workflow; duplicate triage call does not duplicate offers/notifications."""
    import agents.complaint_agent as ca

    monkeypatch.setattr(
        ca,
        "_create_groq_llm",
        lambda: _FakeStructuredLLM(exc=RuntimeError("Temporary Groq outage")),
    )

    fail_resp = client.post(
        "/api/ai/triage",
        headers=_auth(seeded_data["tokens"]["tenant_a"]),
        json={"property_id": seeded_data["prop_a"].id, "complaint_text": "Bedroom AC not cooling at all."},
    )
    assert fail_resp.status_code == 502
    fail_body = fail_resp.json()
    bid = fail_body["booking_id"]
    assert fail_body["retryable"] is True
    assert fail_body["workflow"]["workflow_status"] == "ai_failed_retryable"
    assert db_session.get(MaintenanceRequest, bid) is not None

    # Now restore LLM and retry via /bookings/{id}/triage/retry
    _mock_agents(
        monkeypatch,
        issue_type="hvac",
        severity="urgent",
        required_skill="plumber",  # match seeded provider cleanly
        is_emergency=False,
    )
    retry_resp = client.post(
        f"/api/ai/bookings/{bid}/triage/retry",
        headers=_auth(seeded_data["tokens"]["tenant_a"]),
    )
    assert retry_resp.status_code == 200
    retry_body = retry_resp.json()
    assert retry_body["processing_status"] == "completed"
    assert retry_body["retryable"] is False
    assert len(retry_body["workflow"]["offers"]) == 1
    notif_count = len(retry_body["workflow"]["notifications"])

    # Duplicate trigger using booking_id must not re-run AI or duplicate notifications/offers!
    def _must_not_call():
        raise AssertionError("Duplicate trigger should not invoke LLM again")

    monkeypatch.setattr(ca, "_create_groq_llm", _must_not_call)
    dup_resp = client.post(
        "/api/ai/triage",
        headers=_auth(seeded_data["tokens"]["tenant_a"]),
        json={
            "booking_id": bid,
            "property_id": seeded_data["prop_a"].id,
            "complaint_text": "Bedroom AC not cooling at all.",
        },
    )
    assert dup_resp.status_code == 200
    assert len(dup_resp.json()["workflow"]["offers"]) == 1
    assert len(dup_resp.json()["workflow"]["notifications"]) == notif_count


def test_concurrent_technician_acceptance_protection(tmp_path, monkeypatch):
    """Concurrent acceptance attempts on a booking permit only one acceptance and reject the other with 409."""
    db_file = tmp_path / "concurrent.db"
    eng = create_engine(
        f"sqlite:///{db_file}",
        connect_args={"check_same_thread": False},
    )
    SessionLocalTest = sessionmaker(bind=eng, autoflush=False, autocommit=False)
    Base.metadata.create_all(bind=eng)

    def _override_db():
        s = SessionLocalTest()
        try:
            yield s
        finally:
            s.close()

    app.dependency_overrides[get_db] = _override_db
    try:
        with SessionLocalTest() as db:
            tenant = User(name="T", email="t_conc@example.com", password_hash=hash_password("pass1234"), role=Role.tenant)
            tech = User(
                name="P",
                email="p_conc@example.com",
                password_hash=hash_password("pass1234"),
                role=Role.service_provider,
                service_type="plumber",
            )
            db.add_all([tenant, tech])
            db.flush()
            db.add(ProProfile(user_id=tech.id, data={"complete": True, "available": True, "skills": ["plumbing"]}))
            db.commit()
            t_tok = create_token(tenant.id, tenant.role.value)
            p_tok = create_token(tech.id, tech.role.value)

        _mock_agents(
            monkeypatch,
            issue_type="plumbing",
            severity="urgent",
            required_skill="plumber",
            is_emergency=False,
        )

        with TestClient(app) as tc:
            triage = tc.post(
                "/api/ai/triage",
                headers=_auth(t_tok),
                json={"address": "Conc Apt 1", "complaint_text": "Pipe leaking urgently."},
            ).json()
            bid = triage["booking_id"]

            def _accept():
                with TestClient(app) as local_tc:
                    return local_tc.post(
                        f"/api/ai/bookings/{bid}/offer/respond",
                        headers=_auth(p_tok),
                        json={"decision": "accept"},
                    ).status_code

            with ThreadPoolExecutor(max_workers=2) as pool:
                codes = list(pool.map(lambda _: _accept(), range(2)))

        assert sorted(codes) == [200, 409]
    finally:
        app.dependency_overrides.clear()
        Base.metadata.drop_all(bind=eng)
        eng.dispose()
