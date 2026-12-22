"""Isolated SQLite tests for Predictive Maintenance Agent MySQL integration."""

from concurrent.futures import ThreadPoolExecutor
from copy import deepcopy
from datetime import datetime, timedelta
import socket
import threading
import time

import pytest
from sqlalchemy.orm.attributes import flag_modified

from agents.predictive_agent import (
    PredictiveConfigurationError,
    PredictiveMaintenanceRecommendation,
    PredictiveMaintenanceReport,
)
from app.models import MaintenanceRequest, Property, PropertyStatus, Role, User
from app.pro_models import JobExtra, ProProfile
from app.security import create_token, hash_password
from app.services import ai_predictive_service, tier_workflow_service
from app.services.ai_triage_service import ComplaintTriageResult
from schemas.complaint_schema import ComplaintAnalysis
from schemas.emergency_schema import EmergencyAssessment


def _auth(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}


@pytest.fixture(autouse=True)
def _reset_rate_limiter():
    ai_predictive_service.reset_predictive_rate_limiter()
    yield
    ai_predictive_service.reset_predictive_rate_limiter()


class _FakePredictiveLLM:
    def __init__(self, handler):
        self._handler = handler
        self.calls = 0

    def with_structured_output(self, _schema):
        return self

    def invoke(self, messages):
        self.calls += 1
        return self._handler(messages)


def _create_user(db_session, *, email: str, name: str, role: Role, service_type: str | None = None):
    u = User(
        name=name,
        email=email,
        password_hash=hash_password("pass1234"),
        role=role,
        service_type=service_type,
        is_active=True,
    )
    db_session.add(u)
    db_session.commit()
    db_session.refresh(u)
    return u, create_token(u.id, u.role.value)


def _seed_triaged_booking(
    db_session,
    *,
    raised_by: int,
    property_id: int | None,
    title: str,
    issue_type: str = "plumbing",
    severity: str = "urgent",
    required_skill: str = "plumber",
    tier: str = "Tier 2 - Urgent",
    status: str = "open",
    service_type: str = "plumber",
    priority: str = "urgent",
    created_at: datetime | None = None,
    with_workflow: bool = False,
    property_obj: Property | None = None,
    rating: int | None = None,
):
    booking = MaintenanceRequest(
        raised_by=raised_by,
        property_id=property_id,
        title=title,
        description=title,
        service_type=service_type,
        priority=priority,
        address="101 Marina Walk",
        status=status,
        rating=rating,
        created_at=created_at or datetime.now(),
    )
    db_session.add(booking)
    db_session.flush()
    extra = JobExtra(
        booking_id=booking.id,
        data={
            "ai_triage": {
                "processing_status": "completed",
                "property_id": property_id,
                "tier": tier,
                "is_emergency": tier == "Tier 1 - Critical",
                "maintenance_urgency": severity,
                "complaint_analysis": {
                    "issue_type": issue_type,
                    "severity": severity,
                    "required_skill": required_skill,
                    "safety_risk": tier == "Tier 1 - Critical",
                    "confidence": 0.92,
                    "recommended_action": f"Inspect {issue_type} issue.",
                },
                "emergency_assessment": {
                    "is_emergency": tier == "Tier 1 - Critical",
                    "emergency_type": "electrical_hazard" if tier == "Tier 1 - Critical" else None,
                    "severity": severity,
                    "immediate_safety_guidance": "Safety guidance.",
                    "escalation_required": tier == "Tier 1 - Critical",
                    "confidence": 0.91,
                },
            }
        },
    )
    db_session.add(extra)
    if with_workflow:
        triage = ComplaintTriageResult(
            processing_status="completed",
            tier=tier,
            emergency_escalation_required=(tier == "Tier 1 - Critical"),
            owner_manager_notification_required=True,
            technician_response_required="immediate" if tier == "Tier 1 - Critical" else "urgent",
            immediate_safety_guidance="Safety guidance.",
            recommended_next_step="Follow tier workflow.",
            safety_floor_applied=(tier == "Tier 1 - Critical"),
            complaint_analysis=ComplaintAnalysis(
                issue_type=issue_type,  # type: ignore[arg-type]
                severity=severity,  # type: ignore[arg-type]
                required_skill=required_skill,
                safety_risk=(tier == "Tier 1 - Critical"),
                confidence=0.92,
                recommended_action=f"Inspect {issue_type} issue.",
            ),
            emergency_assessment=EmergencyAssessment(
                is_emergency=(tier == "Tier 1 - Critical"),
                emergency_type="electrical_hazard" if tier == "Tier 1 - Critical" else None,
                severity=severity,  # type: ignore[arg-type]
                immediate_safety_guidance="Safety guidance.",
                escalation_required=(tier == "Tier 1 - Critical"),
                confidence=0.91,
            ),
        )
        tier_workflow_service.initialize_tier_workflow_for_booking(
            db_session, booking, extra, property_obj=property_obj, triage=triage
        )
    db_session.commit()
    db_session.refresh(booking)
    return booking


def _mock_predictive_llm_for_tests(monkeypatch, handler):
    fake_llm = _FakePredictiveLLM(handler)
    monkeypatch.setattr("agents.predictive_agent._create_groq_llm", lambda: fake_llm)
    return fake_llm


def test_empty_history_skips_llm_and_preserves_advisory_invariants(client, db_session, seeded_data, monkeypatch):
    fake_llm = _mock_predictive_llm_for_tests(
        monkeypatch, lambda _msgs: pytest.fail("LLM must not be invoked on empty history")
    )
    resp = client.post(
        f"/api/ai/properties/{seeded_data['prop_a'].id}/predictive-maintenance",
        headers=_auth(seeded_data["tokens"]["owner_a"]),
    )
    assert resp.status_code == 200
    body = resp.json()
    assert body["property_id"] == seeded_data["prop_a"].id
    assert body["history_status"] == "empty_history"
    assert body["analyzed_record_count"] == 0
    assert body["excluded_cancelled_count"] == 0
    assert body["fallback_record_count"] == 0
    assert body["recommendations"] == []
    assert body["active_emergencies_unaffected"] is True
    assert body["repair_job_created"] is False
    assert body["technician_dispatched"] is False
    assert body["approval_granted"] is False
    assert body["passport_mutated"] is False
    assert fake_llm.calls == 0


def test_single_complaint_and_recurring_complaints_with_invariants(client, db_session, seeded_data, monkeypatch):
    prop_a = seeded_data["prop_a"]
    b1 = _seed_triaged_booking(
        db_session,
        raised_by=seeded_data["tenant_a"].id,
        property_id=prop_a.id,
        title="AC cooling weak in master bedroom",
        issue_type="hvac",
        severity="urgent",
        required_skill="hvac_technician",
        tier="Tier 2 - Urgent",
    )

    def _single_handler(_msgs):
        return PredictiveMaintenanceReport(
            property_id=str(prop_a.id),
            analyzed_record_count=1,
            recommendations=[],
        )

    _mock_predictive_llm_for_tests(monkeypatch, _single_handler)
    r1 = client.post(
        f"/api/ai/properties/{prop_a.id}/predictive-maintenance",
        headers=_auth(seeded_data["tokens"]["owner_a"]),
    )
    assert r1.status_code == 200
    d1 = r1.json()
    assert d1["history_status"] == "analyzed"
    assert d1["analyzed_record_count"] == 1
    assert d1["recommendations"] == []

    # Add second HVAC complaint -> recurring pattern recommendation
    b2 = _seed_triaged_booking(
        db_session,
        raised_by=seeded_data["tenant_a"].id,
        property_id=prop_a.id,
        title="Living room AC leaking water",
        issue_type="hvac",
        severity="urgent",
        required_skill="hvac_technician",
        tier="Tier 2 - Urgent",
    )

    def _recurring_handler(_msgs):
        return PredictiveMaintenanceReport(
            property_id=str(prop_a.id),
            analyzed_record_count=2,
            recommendations=[
                PredictiveMaintenanceRecommendation(
                    property_id=str(prop_a.id),
                    issue_type="hvac",
                    maintenance_pattern="recurring_hvac_cooling_and_drainage",
                    supporting_evidence=[
                        f"Complaint {b1.id}: hvac urgent",
                        f"Complaint {b2.id}: hvac urgent",
                    ],
                    supporting_complaint_ids=[str(b1.id), str(b2.id)],
                    risk_level="medium",
                    suggested_preventive_action="Schedule preventive HVAC servicing; underlying cause unconfirmed.",
                )
            ],
        )

    _mock_predictive_llm_for_tests(monkeypatch, _recurring_handler)
    r2 = client.post(
        f"/api/ai/properties/{prop_a.id}/predictive-maintenance",
        headers=_auth(seeded_data["tokens"]["owner_a"]),
    )
    assert r2.status_code == 200
    d2 = r2.json()
    assert d2["history_status"] == "analyzed"
    assert d2["analyzed_record_count"] == 2
    assert len(d2["recommendations"]) == 1
    rec = d2["recommendations"][0]
    assert rec["cause_status"] == "suspected"
    assert rec["is_cause_confirmed"] is False
    assert rec["is_future_failure_certain"] is False
    assert rec["supporting_complaint_ids"] == [str(b1.id), str(b2.id)]
    assert d2["repair_job_created"] is False
    assert d2["technician_dispatched"] is False
    assert d2["approval_granted"] is False
    assert d2["passport_mutated"] is False
    assert d2["active_emergencies_unaffected"] is True


def test_property_isolation_and_null_property_id_exclusion(client, db_session, seeded_data, monkeypatch):
    prop_a = seeded_data["prop_a"]
    prop_b = seeded_data["prop_b"]

    b_a = _seed_triaged_booking(
        db_session,
        raised_by=seeded_data["tenant_a"].id,
        property_id=prop_a.id,
        title="Prop A kitchen sink leak",
    )
    _seed_triaged_booking(
        db_session,
        raised_by=seeded_data["tenant_b"].id,
        property_id=prop_b.id,
        title="Prop B balcony railing loose",
        issue_type="structural",
        required_skill="carpenter",
        tier="Tier 3 - Routine",
        severity="routine",
    )
    # Unlinked global bookings with property_id=None must NEVER enter Prop A
    _seed_triaged_booking(
        db_session,
        raised_by=seeded_data["tenant_a"].id,
        property_id=None,
        title="Unlinked global complaint",
    )

    captured = {}

    def _spy_analyze(property_id, history_records, *, llm=None):
        captured["property_id"] = property_id
        captured["complaint_ids"] = [r.complaint_id for r in history_records]
        captured["property_ids"] = {r.property_id for r in history_records}
        return PredictiveMaintenanceReport(
            property_id=property_id,
            analyzed_record_count=len(history_records),
            recommendations=[],
        )

    monkeypatch.setattr(ai_predictive_service, "analyze_predictive_history", _spy_analyze)
    resp = client.post(
        f"/api/ai/properties/{prop_a.id}/predictive-maintenance",
        headers=_auth(seeded_data["tokens"]["owner_a"]),
    )
    assert resp.status_code == 200
    assert captured["property_id"] == str(prop_a.id)
    assert captured["complaint_ids"] == [str(b_a.id)]
    assert captured["property_ids"] == {str(prop_a.id)}


def test_rbac_authorization_matrix_and_missing_property(client, db_session, seeded_data, monkeypatch):
    prop_a = seeded_data["prop_a"]
    prop_b = seeded_data["prop_b"]

    other_owner, other_owner_tok = _create_user(
        db_session, email="other_owner_pred@example.com", name="Other Owner", role=Role.owner
    )
    mgr_b, mgr_b_tok = _create_user(
        db_session, email="mgr_b_pred@example.com", name="Mgr B", role=Role.manager
    )
    other_mgr, other_mgr_tok = _create_user(
        db_session, email="other_mgr_pred@example.com", name="Other Mgr", role=Role.manager
    )
    _admin, admin_tok = _create_user(
        db_session, email="admin_pred@example.com", name="Admin", role=Role.admin
    )
    _super_admin, super_tok = _create_user(
        db_session, email="super_pred@example.com", name="Super Admin", role=Role.super_admin
    )
    _agent, agent_tok = _create_user(
        db_session, email="agent_pred@example.com", name="Agent", role=Role.agent
    )

    prop_b.owner_id = other_owner.id
    prop_b.manager_id = mgr_b.id
    db_session.commit()

    _mock_predictive_llm_for_tests(
        monkeypatch, lambda _m: pytest.fail("Should not call LLM on empty history")
    )

    # Unauthenticated -> 401/403
    assert client.post(f"/api/ai/properties/{prop_a.id}/predictive-maintenance").status_code in (401, 403)
    # Tenant & Technician -> 403 (even on missing property ID)
    assert (
        client.post(
            f"/api/ai/properties/{prop_a.id}/predictive-maintenance",
            headers=_auth(seeded_data["tokens"]["tenant_a"]),
        ).status_code
        == 403
    )
    assert (
        client.post(
            f"/api/ai/properties/{prop_a.id}/predictive-maintenance",
            headers=_auth(seeded_data["tokens"]["provider"]),
        ).status_code
        == 403
    )
    assert (
        client.post(
            "/api/ai/properties/999999/predictive-maintenance",
            headers=_auth(seeded_data["tokens"]["tenant_a"]),
        ).status_code
        == 403
    )
    # Non-owning owner & non-managing manager -> 403
    assert (
        client.post(
            f"/api/ai/properties/{prop_a.id}/predictive-maintenance",
            headers=_auth(other_owner_tok),
        ).status_code
        == 403
    )
    assert (
        client.post(
            f"/api/ai/properties/{prop_a.id}/predictive-maintenance",
            headers=_auth(other_mgr_tok),
        ).status_code
        == 403
    )
    assert (
        client.post(
            f"/api/ai/properties/{prop_b.id}/predictive-maintenance",
            headers=_auth(other_mgr_tok),
        ).status_code
        == 403
    )
    # Missing property for authorized role -> 404
    assert (
        client.post(
            "/api/ai/properties/999999/predictive-maintenance",
            headers=_auth(seeded_data["tokens"]["owner_a"]),
        ).status_code
        == 404
    )
    # Authorized owner, manager, admin, super_admin, agent -> 200
    assert (
        client.post(
            f"/api/ai/properties/{prop_a.id}/predictive-maintenance",
            headers=_auth(seeded_data["tokens"]["owner_a"]),
        ).status_code
        == 200
    )
    assert (
        client.post(
            f"/api/ai/properties/{prop_b.id}/predictive-maintenance",
            headers=_auth(mgr_b_tok),
        ).status_code
        == 200
    )
    for staff_tok in (admin_tok, super_tok, agent_tok):
        assert (
            client.post(
                f"/api/ai/properties/{prop_a.id}/predictive-maintenance",
                headers=_auth(staff_tok),
            ).status_code
            == 200
        )


def test_malformed_job_extra_untriaged_fallback_and_null_verification_status(
    client, db_session, seeded_data, monkeypatch
):
    prop_a = seeded_data["prop_a"]
    # 1) Untriaged booking with no JobExtra row and custom non-AI service_type='painter', rated & completed
    untriaged = MaintenanceRequest(
        raised_by=seeded_data["tenant_a"].id,
        property_id=prop_a.id,
        title="Wall paint peeling",
        service_type="painter",
        priority="normal",
        status="completed",
        rating=5,
        address="101 Marina Walk",
    )
    # 2) Booking with malformed JobExtra JSON (corrupt string / non-dict ai_triage)
    malformed = MaintenanceRequest(
        raised_by=seeded_data["tenant_a"].id,
        property_id=prop_a.id,
        title="Kitchen switchboard fault",
        service_type="electrician",
        priority="urgent",
        status="open",
        address="101 Marina Walk",
    )
    db_session.add_all([untriaged, malformed])
    db_session.flush()
    db_session.add(
        JobExtra(
            booking_id=malformed.id,
            data={"ai_triage": "corrupted-non-dict", "workflow": ["invalid"]},
        )
    )
    db_session.commit()

    captured_records = []

    def _spy_analyze(property_id, history_records, *, llm=None):
        captured_records.extend(history_records)
        return PredictiveMaintenanceReport(
            property_id=property_id,
            analyzed_record_count=len(history_records),
            recommendations=[],
        )

    monkeypatch.setattr(ai_predictive_service, "analyze_predictive_history", _spy_analyze)
    resp = client.post(
        f"/api/ai/properties/{prop_a.id}/predictive-maintenance",
        headers=_auth(seeded_data["tokens"]["owner_a"]),
    )
    assert resp.status_code == 200
    body = resp.json()
    assert body["analyzed_record_count"] == 2
    assert body["fallback_record_count"] == 2
    assert len(captured_records) == 2

    rec_u, rec_m = captured_records[0], captured_records[1]
    assert rec_u.issue_type == "other"  # conservative fallback for 'painter'
    assert rec_u.required_skill == "painter"
    assert rec_u.repair_job_status == "completed"
    # Never fabricate verification_status from status=='completed' or rating=5
    assert rec_u.verification_status is None
    assert rec_m.issue_type == "electrical"
    assert rec_m.severity == "urgent"
    assert rec_m.tier == "Tier 2 - Urgent"
    assert rec_m.verification_status is None


def test_cancelled_exclusion_and_history_limit_chronological_order(
    client, db_session, seeded_data, monkeypatch
):
    prop_a = seeded_data["prop_a"]
    base_time = datetime(2026, 1, 1, 9, 0, 0)
    b1 = _seed_triaged_booking(
        db_session,
        raised_by=seeded_data["tenant_a"].id,
        property_id=prop_a.id,
        title="B1 oldest",
        created_at=base_time + timedelta(days=1),
    )
    b2 = _seed_triaged_booking(
        db_session,
        raised_by=seeded_data["tenant_a"].id,
        property_id=prop_a.id,
        title="B2 middle",
        created_at=base_time + timedelta(days=2),
    )
    _b_cancel = _seed_triaged_booking(
        db_session,
        raised_by=seeded_data["tenant_a"].id,
        property_id=prop_a.id,
        title="B cancelled",
        status="cancelled",
        created_at=base_time + timedelta(days=3),
    )
    b3 = _seed_triaged_booking(
        db_session,
        raised_by=seeded_data["tenant_a"].id,
        property_id=prop_a.id,
        title="B3 newer",
        created_at=base_time + timedelta(days=4),
    )
    b4 = _seed_triaged_booking(
        db_session,
        raised_by=seeded_data["tenant_a"].id,
        property_id=prop_a.id,
        title="B4 newest",
        created_at=base_time + timedelta(days=5),
    )

    seen_ids = []

    def _spy_analyze(property_id, history_records, *, llm=None):
        seen_ids.clear()
        seen_ids.extend(r.complaint_id for r in history_records)
        return PredictiveMaintenanceReport(
            property_id=property_id,
            analyzed_record_count=len(history_records),
            recommendations=[],
        )

    monkeypatch.setattr(ai_predictive_service, "analyze_predictive_history", _spy_analyze)

    # max_records=2 -> selects 2 most recent eligible [b3, b4] in chronological order, excluding cancelled
    resp = client.post(
        f"/api/ai/properties/{prop_a.id}/predictive-maintenance",
        headers=_auth(seeded_data["tokens"]["owner_a"]),
        json={"max_records": 2, "include_cancelled": False},
    )
    assert resp.status_code == 200
    body = resp.json()
    assert body["analyzed_record_count"] == 2
    assert body["excluded_cancelled_count"] == 1
    assert body["truncated_by_limit"] is True
    assert body["max_records_applied"] == 2
    assert seen_ids == [str(b3.id), str(b4.id)]

    # include_cancelled=True -> includes all 5 chronologically when max_records=10
    resp_all = client.post(
        f"/api/ai/properties/{prop_a.id}/predictive-maintenance",
        headers=_auth(seeded_data["tokens"]["owner_a"]),
        json={"max_records": 10, "include_cancelled": True},
    )
    assert resp_all.status_code == 200
    assert resp_all.json()["excluded_cancelled_count"] == 0
    assert len(seen_ids) == 5
    assert seen_ids[0] == str(b1.id) and seen_ids[1] == str(b2.id) and seen_ids[-1] == str(b4.id)

    # Invalid limits rejected with 422
    assert (
        client.post(
            f"/api/ai/properties/{prop_a.id}/predictive-maintenance",
            headers=_auth(seeded_data["tokens"]["owner_a"]),
            json={"max_records": 0},
        ).status_code
        == 422
    )
    assert (
        client.post(
            f"/api/ai/properties/{prop_a.id}/predictive-maintenance",
            headers=_auth(seeded_data["tokens"]["owner_a"]),
            json={"max_records": 201},
        ).status_code
        == 422
    )


def test_groq_failures_timeout_invalid_output_and_ungrounded_complaint_id(
    client, db_session, seeded_data, monkeypatch
):
    prop_a = seeded_data["prop_a"]
    _seed_triaged_booking(
        db_session,
        raised_by=seeded_data["tenant_a"].id,
        property_id=prop_a.id,
        title="Dripping pipe",
    )

    # 1) Missing/invalid GROQ_API_KEY configuration error -> sanitized 502
    def _cfg_fail(_msgs):
        raise PredictiveConfigurationError("Missing GROQ_API_KEY=secret-test-val")

    _mock_predictive_llm_for_tests(monkeypatch, _cfg_fail)
    r_cfg = client.post(
        f"/api/ai/properties/{prop_a.id}/predictive-maintenance",
        headers=_auth(seeded_data["tokens"]["owner_a"]),
    )
    assert r_cfg.status_code == 502
    assert "secret-test-val" not in r_cfg.text

    # 2) LLM returns mismatched property_id -> 502
    _mock_predictive_llm_for_tests(
        monkeypatch,
        lambda _m: PredictiveMaintenanceReport(
            property_id="999999",
            analyzed_record_count=1,
            recommendations=[],
        ),
    )
    assert (
        client.post(
            f"/api/ai/properties/{prop_a.id}/predictive-maintenance",
            headers=_auth(seeded_data["tokens"]["owner_a"]),
        ).status_code
        == 502
    )

    # 3) LLM injects unknown/cross-property supporting complaint_id -> 502
    _mock_predictive_llm_for_tests(
        monkeypatch,
        lambda _m: PredictiveMaintenanceReport(
            property_id=str(prop_a.id),
            analyzed_record_count=1,
            recommendations=[
                PredictiveMaintenanceRecommendation(
                    property_id=str(prop_a.id),
                    issue_type="plumbing",
                    maintenance_pattern="cross_property_leak",
                    supporting_evidence=["Complaint 88888: hallucinated"],
                    supporting_complaint_ids=["88888"],
                    risk_level="high",
                    suggested_preventive_action="Check pipe.",
                )
            ],
        ),
    )
    r_ungrounded = client.post(
        f"/api/ai/properties/{prop_a.id}/predictive-maintenance",
        headers=_auth(seeded_data["tokens"]["owner_a"]),
    )
    assert r_ungrounded.status_code == 502

    # 4) Request timeout -> 502 without hanging
    monkeypatch.setenv("PREDICTIVE_GROQ_TIMEOUT_SECONDS", "0.1")

    def _slow_llm(_msgs):
        time.sleep(0.5)
        return PredictiveMaintenanceReport(
            property_id=str(prop_a.id),
            analyzed_record_count=1,
            recommendations=[],
        )

    _mock_predictive_llm_for_tests(monkeypatch, _slow_llm)
    r_timeout = client.post(
        f"/api/ai/properties/{prop_a.id}/predictive-maintenance",
        headers=_auth(seeded_data["tokens"]["owner_a"]),
    )
    assert r_timeout.status_code == 502
    assert "timeout" in r_timeout.json()["detail"].lower()


def test_zero_database_mutation_and_tier1_tier2_tier3_workflow_preservation(
    client, db_session, seeded_data, monkeypatch
):
    prop_a = seeded_data["prop_a"]
    provider = seeded_data["provider"]
    db_session.add(
        ProProfile(
            user_id=provider.id,
            data={"complete": True, "available": True, "skills": ["plumbing", "electrical"]},
        )
    )
    db_session.commit()

    b_t1 = _seed_triaged_booking(
        db_session,
        raised_by=seeded_data["tenant_a"].id,
        property_id=prop_a.id,
        title="Tier 1 emergency wire",
        issue_type="electrical",
        severity="critical",
        required_skill="electrician",
        service_type="electrician",
        priority="urgent",
        tier="Tier 1 - Critical",
        with_workflow=True,
        property_obj=prop_a,
    )
    b_t2 = _seed_triaged_booking(
        db_session,
        raised_by=seeded_data["tenant_a"].id,
        property_id=prop_a.id,
        title="Tier 2 urgent leak",
        issue_type="plumbing",
        severity="urgent",
        required_skill="plumber",
        service_type="plumber",
        priority="urgent",
        tier="Tier 2 - Urgent",
        with_workflow=True,
        property_obj=prop_a,
    )
    b_t3 = _seed_triaged_booking(
        db_session,
        raised_by=seeded_data["tenant_a"].id,
        property_id=prop_a.id,
        title="Tier 3 routine tap",
        issue_type="plumbing",
        severity="routine",
        required_skill="plumber",
        service_type="plumber",
        priority="normal",
        tier="Tier 3 - Routine",
        with_workflow=True,
        property_obj=prop_a,
    )

    before_snapshots = {}
    for bid in (b_t1.id, b_t2.id, b_t3.id):
        b = db_session.get(MaintenanceRequest, bid)
        ex = db_session.get(JobExtra, bid)
        before_snapshots[bid] = (
            b.status,
            b.priority,
            b.service_type,
            b.assigned_to,
            deepcopy(ex.data),
        )
    before_pro = deepcopy(db_session.get(ProProfile, provider.id).data)

    commit_calls = []
    orig_commit = db_session.commit
    monkeypatch.setattr(db_session, "commit", lambda: commit_calls.append(1) or orig_commit())

    _mock_predictive_llm_for_tests(
        monkeypatch,
        lambda _m: PredictiveMaintenanceReport(
            property_id=str(prop_a.id),
            analyzed_record_count=3,
            recommendations=[
                PredictiveMaintenanceRecommendation(
                    property_id=str(prop_a.id),
                    issue_type="plumbing",
                    maintenance_pattern="repeated_plumbing_calls",
                    supporting_evidence=[
                        f"Complaint {b_t2.id}: urgent",
                        f"Complaint {b_t3.id}: routine",
                    ],
                    supporting_complaint_ids=[str(b_t2.id), str(b_t3.id)],
                    risk_level="medium",
                    suggested_preventive_action="Inspect main riser plumbing; cause unconfirmed.",
                )
            ],
        ),
    )

    resp = client.post(
        f"/api/ai/properties/{prop_a.id}/predictive-maintenance",
        headers=_auth(seeded_data["tokens"]["owner_a"]),
    )
    assert resp.status_code == 200
    assert commit_calls == []
    assert db_session.query(MaintenanceRequest).count() == 3
    assert db_session.query(JobExtra).count() == 3

    for bid in (b_t1.id, b_t2.id, b_t3.id):
        db_session.expire_all()
        b = db_session.get(MaintenanceRequest, bid)
        ex = db_session.get(JobExtra, bid)
        assert (b.status, b.priority, b.service_type, b.assigned_to, ex.data) == before_snapshots[bid]
    assert db_session.get(ProProfile, provider.id).data == before_pro


def test_rate_limit_and_openapi_registration(client, db_session, seeded_data, monkeypatch):
    monkeypatch.setenv("PREDICTIVE_RATE_LIMIT_MAX_REQUESTS", "2")
    monkeypatch.setenv("PREDICTIVE_RATE_LIMIT_WINDOW_SECONDS", "60")
    prop_a = seeded_data["prop_a"]
    _mock_predictive_llm_for_tests(monkeypatch, lambda _m: pytest.fail("Empty history skips LLM"))

    assert (
        client.post(
            f"/api/ai/properties/{prop_a.id}/predictive-maintenance",
            headers=_auth(seeded_data["tokens"]["owner_a"]),
        ).status_code
        == 200
    )
    assert (
        client.post(
            f"/api/ai/properties/{prop_a.id}/predictive-maintenance",
            headers=_auth(seeded_data["tokens"]["owner_a"]),
        ).status_code
        == 200
    )
    r_limited = client.post(
        f"/api/ai/properties/{prop_a.id}/predictive-maintenance",
        headers=_auth(seeded_data["tokens"]["owner_a"]),
    )
    assert r_limited.status_code == 429

    openapi = client.get("/openapi.json").json()
    assert "/api/ai/properties/{property_id}/predictive-maintenance" in openapi["paths"]
    assert "post" in openapi["paths"]["/api/ai/properties/{property_id}/predictive-maintenance"]


def test_native_chat_openai_http_timeout_aborts_without_retries_or_thread_accumulation(
    client, db_session, seeded_data, monkeypatch
):
    """Default ChatOpenAI client uses native request_timeout + max_retries=0 and aborts HTTP socket cleanly."""
    from langchain_openai import ChatOpenAI

    prop_a = seeded_data["prop_a"]
    _seed_triaged_booking(
        db_session,
        raised_by=seeded_data["tenant_a"].id,
        property_id=prop_a.id,
        title="AC compressor noisy",
        issue_type="hvac",
        required_skill="hvac_technician",
    )

    # Local blackhole HTTP socket that accepts TCP connections and stalls silently
    srv = socket.socket()
    srv.bind(("127.0.0.1", 0))
    srv.listen(4)
    port = srv.getsockname()[1]
    accept_count = 0
    stop_event = threading.Event()
    conns: list[socket.socket] = []

    def _blackhole():
        nonlocal accept_count
        srv.settimeout(0.1)
        while not stop_event.is_set():
            try:
                conn, _ = srv.accept()
                accept_count += 1
                conns.append(conn)
            except socket.timeout:
                continue
            except OSError:
                break

    srv_thread = threading.Thread(target=_blackhole, daemon=True)
    srv_thread.start()

    monkeypatch.setenv("GROQ_API_KEY", "dummy-timeout-test-key")
    monkeypatch.setenv("GROQ_MODEL", "openai/gpt-oss-20b")
    monkeypatch.setenv("PREDICTIVE_GROQ_TIMEOUT_SECONDS", "0.2")

    real_chat_openai = ChatOpenAI
    observed_clients: list[dict] = []

    def _local_chat_openai(**kwargs):
        kwargs = {**kwargs, "base_url": f"http://127.0.0.1:{port}/v1"}
        observed_clients.append(dict(kwargs))
        return real_chat_openai(**kwargs)

    monkeypatch.setattr(ai_predictive_service, "ChatOpenAI", _local_chat_openai)

    try:
        t0 = time.monotonic()
        resp = client.post(
            f"/api/ai/properties/{prop_a.id}/predictive-maintenance",
            headers=_auth(seeded_data["tokens"]["owner_a"]),
        )
        elapsed = time.monotonic() - t0
    finally:
        stop_event.set()
        for c in conns:
            try:
                c.close()
            except Exception:
                pass
        srv.close()
        srv_thread.join(timeout=2)

    assert resp.status_code == 502
    assert "timeout" in resp.json()["detail"].lower()
    assert elapsed < 2.0
    assert len(observed_clients) == 1
    assert observed_clients[0]["request_timeout"] == 0.2
    assert observed_clients[0]["max_retries"] == 0
    # max_retries=0 means strictly 1 HTTP connection attempt hit the blackhole server
    assert accept_count == 1
    assert ai_predictive_service._IN_FLIGHT_CALLS == 0


def test_predictive_concurrency_cap_returns_503_when_overloaded(
    client, db_session, seeded_data, monkeypatch
):
    """Overload beyond PREDICTIVE_MAX_CONCURRENT_CALLS returns controlled HTTP 503."""
    prop_a = seeded_data["prop_a"]
    _seed_triaged_booking(
        db_session,
        raised_by=seeded_data["tenant_a"].id,
        property_id=prop_a.id,
        title="Pipe drip",
    )

    monkeypatch.setenv("PREDICTIVE_MAX_CONCURRENT_CALLS", "1")
    monkeypatch.setenv("PREDICTIVE_RATE_LIMIT_MAX_REQUESTS", "10")

    entered = threading.Event()
    release = threading.Event()

    def _blocking_llm(_msgs):
        entered.set()
        release.wait(timeout=5)
        return PredictiveMaintenanceReport(
            property_id=str(prop_a.id),
            analyzed_record_count=1,
            recommendations=[],
        )

    _mock_predictive_llm_for_tests(monkeypatch, _blocking_llm)

    with ThreadPoolExecutor(max_workers=1) as pool:
        fut1 = pool.submit(
            client.post,
            f"/api/ai/properties/{prop_a.id}/predictive-maintenance",
            headers=_auth(seeded_data["tokens"]["owner_a"]),
        )
        assert entered.wait(timeout=3)
        # 2nd concurrent request while slot is full must fail cleanly with 503
        r_overload = client.post(
            f"/api/ai/properties/{prop_a.id}/predictive-maintenance",
            headers=_auth(seeded_data["tokens"]["owner_a"]),
        )
        assert r_overload.status_code == 503
        release.set()
        r1 = fut1.result(timeout=5)
        assert r1.status_code == 200

    assert ai_predictive_service._IN_FLIGHT_CALLS == 0


def test_rate_limiter_prunes_empty_buckets_evicts_stale_keys_and_is_thread_safe(monkeypatch):
    """Rate limiter cleans up expired buckets, caps retained keys, and serializes concurrent threads atomically."""
    # 1) Expired buckets are removed cleanly once expired
    ai_predictive_service.enforce_predictive_rate_limit(1, 10, max_requests=2, window_seconds=0.05)
    assert (1, 10) in ai_predictive_service._RATE_BUCKETS
    time.sleep(0.08)
    # Trigger access on (1, 10) after expiry -> expired timestamps popped before recording fresh one
    ai_predictive_service.enforce_predictive_rate_limit(1, 10, max_requests=2, window_seconds=0.05)
    assert len(ai_predictive_service._RATE_BUCKETS[(1, 10)]) == 1
    time.sleep(0.08)
    # Periodic sweep cleans up unrelated expired (1, 10) key
    ai_predictive_service._RATE_CALL_COUNT = ai_predictive_service._RATE_SWEEP_INTERVAL - 1
    ai_predictive_service.enforce_predictive_rate_limit(2, 20, max_requests=2, window_seconds=0.05)
    assert (1, 10) not in ai_predictive_service._RATE_BUCKETS

    # 2) Retained keys are strictly bounded by PREDICTIVE_RATE_LIMIT_MAX_KEYS
    ai_predictive_service.reset_predictive_rate_limiter()
    monkeypatch.setenv("PREDICTIVE_RATE_LIMIT_MAX_KEYS", "5")
    for uid in range(1, 21):
        ai_predictive_service.enforce_predictive_rate_limit(
            uid, 100 + uid, max_requests=5, window_seconds=60.0
        )
    assert len(ai_predictive_service._RATE_BUCKETS) <= 5

    # 3) Concurrent threads serialize atomically under _RATE_LOCK
    ai_predictive_service.reset_predictive_rate_limiter()
    barrier = threading.Barrier(8)

    def _hit(_i: int):
        barrier.wait(timeout=5)
        try:
            ai_predictive_service.enforce_predictive_rate_limit(
                99, 999, max_requests=5, window_seconds=60.0
            )
            return "ok"
        except ai_predictive_service.PredictiveRateLimitError:
            return "429"

    with ThreadPoolExecutor(max_workers=8) as pool:
        outcomes = list(pool.map(_hit, range(8)))

    assert outcomes.count("ok") == 5
    assert outcomes.count("429") == 3

