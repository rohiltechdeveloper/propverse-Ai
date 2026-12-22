"""Backend integration tests for Hybrid AI Classification consumption and workflow orchestration."""

from app.models import MaintenanceRequest
from app.pro_models import JobExtra, ProProfile
from app.services import ai_triage_service
from app.services.ai_triage_service import map_ai_severity_to_priority
from schemas.complaint_schema import ComplaintAnalysis
from schemas.emergency_schema import EmergencyAssessment


class _FakeStructuredLLM:
    """Minimal fake LangChain LLM supporting `.with_structured_output().invoke()`."""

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


def _ensure_provider_profile(db_session, provider) -> ProProfile:
    prof = db_session.query(ProProfile).filter(ProProfile.user_id == provider.id).first()
    if prof is None:
        prof = ProProfile(
            user_id=provider.id,
            data={
                "complete": True,
                "available": True,
                "skills": ["plumbing", "electrician"],
                "service_area": "Marina",
            },
        )
        db_session.add(prof)
        db_session.commit()
        db_session.refresh(prof)
    return prof


def test_a_tier2_major_tap_dripping_workflow_and_fields(
    client, db_session, seeded_data, monkeypatch
):
    """Test A: Tier 2 major tap dripping exposes new hybrid fields and runs Tier 2 gates."""
    _ensure_provider_profile(db_session, seeded_data["provider"])

    import agents.complaint_agent as ca
    import agents.emergency_agent as ea

    monkeypatch.setattr(
        ca,
        "_create_groq_llm",
        lambda: _FakeStructuredLLM(
            ComplaintAnalysis(
                issue_type="plumbing",
                severity="urgent",
                required_skill="plumber",
                safety_risk=False,
                confidence=0.95,
                recommended_action="Dispatch plumber within 24 hours to fix washbasin tap valve.",
                affected_component="bathroom washbasin tap",
                current_status="active",
                hazard_status="active",
                severity_degree="moderate",
                active_maintenance_condition=True,
                damage_progression=True,
                essential_service_impact=False,
                immediate_safety_risk=False,
                emergency_detected=False,
                maintenance_urgency="urgent",
                recommended_response_window="within_24_hours",
                electrical_exposure="unrelated",
                fluid_condition="significant_dripping",
                recommended_tier="Tier 2 - Urgent",
                reasoning="Continuous major tap dripping causes water wastage without flooding.",
            )
        ),
    )
    monkeypatch.setattr(
        ea,
        "_create_groq_llm",
        lambda: _FakeStructuredLLM(
            EmergencyAssessment(
                is_emergency=False,
                emergency_type=None,
                severity="urgent",
                immediate_safety_guidance="Place a bucket under the tap and schedule urgent plumbing repair.",
                escalation_required=False,
                confidence=0.90,
                recommended_response_window="within_24_hours",
                reasoning="Urgent plumbing maintenance without life-safety emergency.",
            )
        ),
    )

    resp = client.post(
        "/api/ai/triage",
        headers=_auth(seeded_data["tokens"]["tenant_a"]),
        json={
            "property_id": seeded_data["prop_a"].id,
            "unit_id": seeded_data["unit_a"].id,
            "complaint_text": (
                "The bathroom washbasin tap is dripping highly. "
                "There is a major water drip, no heavy leakage, no flooding."
            ),
        },
    )
    assert resp.status_code == 200
    body = resp.json()
    assert body["processing_status"] == "completed"
    assert body["tier"] == "Tier 2 - Urgent"
    assert body["priority"] == "urgent"
    assert body["is_emergency"] is False
    assert body["maintenance_urgency"] == "urgent"
    assert body["recommended_response_window"] == "within_24_hours"
    assert body["emergency_escalation_required"] is False
    assert body["safety_floor_applied"] is False
    assert body["contradiction_detected"] is False
    assert body["uncertainty_detected"] is False
    assert body["requires_human_review"] is False
    assert body["ai_validation_status"] == "validated"

    # Rich ComplaintAnalysisOut & EmergencyAssessmentOut fields exposed
    assert body["complaint_analysis"]["fluid_condition"] == "significant_dripping"
    assert body["complaint_analysis"]["maintenance_urgency"] == "urgent"
    assert body["complaint_analysis"]["recommended_response_window"] == "within_24_hours"
    assert body["emergency_assessment"]["recommended_response_window"] == "within_24_hours"

    wf = body["workflow"]
    assert wf["tier"] == "Tier 2 - Urgent"
    assert wf["is_emergency"] is False
    assert wf["maintenance_urgency"] == "urgent"
    assert wf["recommended_response_window"] == "within_24_hours"
    assert wf["tenant_approval_required"] is True
    assert wf["tenant_approval_status"] == "pending"
    assert wf["owner_approval_required"] is False
    assert wf["owner_approval_status"] == "not_required"
    assert wf["owner_notified"] is True
    assert wf["job_offer_status"] == "offered"
    assert wf["repair_authorized"] is False

    # Persisted metadata in JobExtra without altering original complaint text
    booking = db_session.get(MaintenanceRequest, body["booking_id"])
    assert booking is not None
    assert "bathroom washbasin tap is dripping highly" in booking.description
    extra = db_session.get(JobExtra, body["booking_id"])
    assert extra is not None
    assert extra.data["ai_triage"]["recommended_response_window"] == "within_24_hours"
    assert extra.data["ai_triage"]["maintenance_urgency"] == "urgent"
    assert extra.data["workflow"]["recommended_response_window"] == "within_24_hours"

    # Technician accepts offer -> repair_authorized remains False until tenant approves (Tier 2 gate)
    accept_resp = client.post(
        f"/api/ai/bookings/{body['booking_id']}/offer/respond",
        headers=_auth(seeded_data["tokens"]["provider"]),
        json={"decision": "accept"},
    )
    assert accept_resp.status_code == 200
    assert accept_resp.json()["technician_acceptance_status"] == "accepted"
    assert accept_resp.json()["repair_authorized"] is False

    approve_resp = client.post(
        f"/api/ai/bookings/{body['booking_id']}/tenant-approval",
        headers=_auth(seeded_data["tokens"]["tenant_a"]),
        json={"decision": "approved"},
    )
    assert approve_resp.status_code == 200
    assert approve_resp.json()["repair_authorized"] is True
    assert approve_resp.json()["final_assignment_status"] == "assigned"


def test_b_tier3_minor_dripping_workflow_and_fields(
    client, db_session, seeded_data, monkeypatch
):
    """Test B: Tier 3 minor dripping maps to priority='low', routine_schedule, and both approvals."""
    _ensure_provider_profile(db_session, seeded_data["provider"])

    import agents.complaint_agent as ca
    import agents.emergency_agent as ea

    monkeypatch.setattr(
        ca,
        "_create_groq_llm",
        lambda: _FakeStructuredLLM(
            ComplaintAnalysis(
                issue_type="plumbing",
                severity="routine",
                required_skill="plumber",
                safety_risk=False,
                confidence=0.95,
                recommended_action="Schedule routine tap washer check.",
                fluid_condition="minor_dripping",
                maintenance_urgency="routine",
                recommended_response_window="routine_schedule",
                recommended_tier="Tier 3 - Routine",
            )
        ),
    )
    monkeypatch.setattr(
        ea,
        "_create_groq_llm",
        lambda: _FakeStructuredLLM(
            EmergencyAssessment(
                is_emergency=False,
                emergency_type=None,
                severity="routine",
                immediate_safety_guidance="No immediate hazard; schedule routine plumbing maintenance.",
                escalation_required=False,
                confidence=0.95,
                recommended_response_window="routine_schedule",
            )
        ),
    )

    resp = client.post(
        "/api/ai/triage",
        headers=_auth(seeded_data["tokens"]["tenant_a"]),
        json={
            "property_id": seeded_data["prop_a"].id,
            "unit_id": seeded_data["unit_a"].id,
            "complaint_text": "Minor occasional washbasin tap drip in the guest bathroom.",
        },
    )
    assert resp.status_code == 200
    body = resp.json()
    assert body["tier"] == "Tier 3 - Routine"
    assert body["priority"] == "low"
    assert body["is_emergency"] is False
    assert body["maintenance_urgency"] == "routine"
    assert body["recommended_response_window"] == "routine_schedule"
    assert body["emergency_escalation_required"] is False

    wf = body["workflow"]
    assert wf["tenant_approval_required"] is True
    assert wf["owner_approval_required"] is True
    assert wf["tenant_approval_status"] == "pending"
    assert wf["owner_approval_status"] == "pending"
    assert wf["recommended_response_window"] == "routine_schedule"


def test_c_tier1_electrical_emergency_workflow_and_fields(
    client, db_session, seeded_data, monkeypatch
):
    """Test C: Tier 1 electrical panel emergency sets immediate window, escalation, no normal dispatch."""
    _ensure_provider_profile(db_session, seeded_data["provider"])

    import agents.complaint_agent as ca
    import agents.emergency_agent as ea

    monkeypatch.setattr(
        ca,
        "_create_groq_llm",
        lambda: _FakeStructuredLLM(
            ComplaintAnalysis(
                issue_type="electrical",
                severity="critical",
                required_skill="electrician",
                safety_risk=True,
                confidence=0.97,
                recommended_action="Evacuate area and isolate power immediately.",
                electrical_exposure="direct_contact",
                immediate_safety_risk=True,
                emergency_detected=True,
                maintenance_urgency="critical",
                recommended_response_window="immediate",
                recommended_tier="Tier 1 - Critical",
            )
        ),
    )
    monkeypatch.setattr(
        ea,
        "_create_groq_llm",
        lambda: _FakeStructuredLLM(
            EmergencyAssessment(
                is_emergency=True,
                emergency_type="water_near_electrical_hazard",
                severity="critical",
                immediate_safety_guidance=(
                    "Stay clear of standing water and the electrical panel immediately, "
                    "and contact local emergency services right away."
                ),
                escalation_required=True,
                confidence=0.98,
                recommended_response_window="immediate",
            )
        ),
    )

    resp = client.post(
        "/api/ai/triage",
        headers=_auth(seeded_data["tokens"]["tenant_a"]),
        json={
            "property_id": seeded_data["prop_a"].id,
            "unit_id": seeded_data["unit_a"].id,
            "complaint_text": "Water is entering the live electrical panel and visible sparks are coming from it.",
        },
    )
    assert resp.status_code == 200
    body = resp.json()
    assert body["tier"] == "Tier 1 - Critical"
    assert body["priority"] == "urgent"
    assert body["is_emergency"] is True
    assert body["maintenance_urgency"] == "critical"
    assert body["recommended_response_window"] == "immediate"
    assert body["emergency_escalation_required"] is True
    assert body["safety_floor_applied"] is True
    assert bool(body["immediate_safety_guidance"])

    wf = body["workflow"]
    assert wf["emergency_escalation_active"] is True
    assert wf["platform_emergency_alert_required"] is True
    assert wf["tenant_approval_required"] is False
    assert wf["owner_approval_required"] is False
    assert wf["recommendation_status"] == "not_started_tier1_emergency"
    assert wf["offers"] == []
    assert wf["repair_authorized"] is False


def test_d_tier3_routine_ac_filter_cleaning(client, db_session, seeded_data, monkeypatch):
    """Test D: Dusty AC filter working normally returns Tier 3 Routine & low priority."""
    import agents.complaint_agent as ca
    import agents.emergency_agent as ea

    monkeypatch.setattr(
        ca,
        "_create_groq_llm",
        lambda: _FakeStructuredLLM(
            ComplaintAnalysis(
                issue_type="hvac",
                severity="routine",
                required_skill="hvac_technician",
                safety_risk=False,
                confidence=0.93,
                recommended_action="Schedule routine AC filter cleaning.",
                maintenance_urgency="routine",
                recommended_response_window="routine_schedule",
            )
        ),
    )
    monkeypatch.setattr(
        ea,
        "_create_groq_llm",
        lambda: _FakeStructuredLLM(
            EmergencyAssessment(
                is_emergency=False,
                emergency_type=None,
                severity="routine",
                immediate_safety_guidance="Routine AC filter cleaning only; no hazard.",
                escalation_required=False,
                confidence=0.94,
                recommended_response_window="routine_schedule",
            )
        ),
    )

    resp = client.post(
        "/api/ai/triage",
        headers=_auth(seeded_data["tokens"]["tenant_a"]),
        json={
            "property_id": seeded_data["prop_a"].id,
            "unit_id": seeded_data["unit_a"].id,
            "complaint_text": "The AC filter is dusty and needs cleaning. The AC is working normally.",
        },
    )
    assert resp.status_code == 200
    body = resp.json()
    assert body["tier"] == "Tier 3 - Routine"
    assert body["priority"] == "low"
    assert body["service_type"] == "ac_technician"
    assert body["is_emergency"] is False
    assert body["maintenance_urgency"] == "routine"
    assert body["recommended_response_window"] == "routine_schedule"


def test_e_uncertainty_and_contradiction_preserved_without_inventing_tier1(
    client, db_session, seeded_data, monkeypatch
):
    """Test E: Contradiction and uncertainty flags are preserved, never invent Tier 1, and mark needs_review."""
    import agents.complaint_agent as ca
    import agents.emergency_agent as ea

    monkeypatch.setattr(
        ca,
        "_create_groq_llm",
        lambda: _FakeStructuredLLM(
            ComplaintAnalysis(
                issue_type="other",
                severity="routine",
                required_skill="general_maintenance",
                safety_risk=False,
                confidence=0.38,
                recommended_action="Request tenant clarification or routine site check.",
            )
        ),
    )
    monkeypatch.setattr(
        ea,
        "_create_groq_llm",
        lambda: _FakeStructuredLLM(
            EmergencyAssessment(
                is_emergency=False,
                emergency_type=None,
                severity="routine",
                immediate_safety_guidance="Clarify details and inspect during routine schedule.",
                escalation_required=False,
                confidence=0.40,
            )
        ),
    )
    monkeypatch.setattr(
        ai_triage_service,
        "_derive_tier_outcome",
        lambda *_args, **_kwargs: {
            "tier": "Tier 3 - Routine",
            "is_emergency": False,
            "maintenance_urgency": "routine",
            "recommended_response_window": "routine_schedule",
            "contradiction_detected": True,
            "uncertainty_detected": True,
            "emergency_escalation_required": False,
            "owner_manager_notification_required": True,
            "technician_response_required": "routine",
            "recommended_next_step": "Notify owner/manager and request human review.",
        },
    )

    resp = client.post(
        "/api/ai/triage",
        headers=_auth(seeded_data["tokens"]["tenant_a"]),
        json={
            "property_id": seeded_data["prop_a"].id,
            "unit_id": seeded_data["unit_a"].id,
            "complaint_text": "Something makes a strange humming noise near the paint trim.",
        },
    )
    assert resp.status_code == 200
    body = resp.json()
    assert body["tier"] == "Tier 3 - Routine"
    assert body["priority"] == "low"
    assert body["is_emergency"] is False
    assert body["contradiction_detected"] is True
    assert body["uncertainty_detected"] is True
    assert body["requires_human_review"] is True
    assert body["ai_validation_status"] == "needs_review"

    wf_resp = client.get(
        f"/api/ai/bookings/{body['booking_id']}/workflow",
        headers=_auth(seeded_data["tokens"]["tenant_a"]),
    )
    assert wf_resp.status_code == 200
    wf = wf_resp.json()
    assert wf["tier"] == "Tier 3 - Routine"
    assert wf["contradiction_detected"] is True
    assert wf["uncertainty_detected"] is True
    assert wf["requires_human_review"] is True
    assert wf["ai_validation_status"] == "needs_review"


def test_invalid_or_missing_ai_tier_is_not_invented_and_priority_mapping_respects_tier(
    client, db_session, seeded_data, monkeypatch
):
    """Invalid/missing AI Engine tier triggers ai_failed without inventing a tier; priority maps tier authoritatively."""
    assert map_ai_severity_to_priority(tier="Tier 1 - Critical") == "urgent"
    assert map_ai_severity_to_priority(tier="Tier 2 - Urgent") == "urgent"
    assert map_ai_severity_to_priority(tier="Tier 3 - Routine") == "low"

    # Even if EmergencyAssessment says is_emergency=False, Tier 2 maps to urgent, not low.
    tier2_assessment = EmergencyAssessment(
        is_emergency=False,
        emergency_type=None,
        severity="routine",
        immediate_safety_guidance="Urgent plumbing maintenance.",
        escalation_required=False,
        confidence=0.90,
    )
    assert (
        map_ai_severity_to_priority(
            tier2_assessment,
            tier="Tier 2 - Urgent",
            maintenance_urgency="urgent",
        )
        == "urgent"
    )

    import agents.complaint_agent as ca
    import agents.emergency_agent as ea

    monkeypatch.setattr(
        ca,
        "_create_groq_llm",
        lambda: _FakeStructuredLLM(
            ComplaintAnalysis(
                issue_type="plumbing",
                severity="routine",
                required_skill="plumber",
                safety_risk=False,
                confidence=0.80,
                recommended_action="Check pipe.",
            )
        ),
    )
    monkeypatch.setattr(
        ea,
        "_create_groq_llm",
        lambda: _FakeStructuredLLM(
            EmergencyAssessment(
                is_emergency=False,
                emergency_type=None,
                severity="routine",
                immediate_safety_guidance="Check pipe.",
                escalation_required=False,
                confidence=0.80,
            )
        ),
    )
    monkeypatch.setattr(
        ai_triage_service,
        "_derive_tier_outcome",
        lambda *_args, **_kwargs: {"tier": "Tier X - Invalid"},
    )

    resp = client.post(
        "/api/ai/triage",
        headers=_auth(seeded_data["tokens"]["tenant_a"]),
        json={
            "property_id": seeded_data["prop_a"].id,
            "unit_id": seeded_data["unit_a"].id,
            "complaint_text": "Tap check needed.",
        },
    )
    assert resp.status_code == 502
    body = resp.json()
    assert body["processing_status"] == "ai_failed"
    assert body["tier"] is None
    assert body["ai_validation_status"] == "failed"
    assert body["requires_human_review"] is True
    assert body["retryable"] is True
    assert "Invalid or missing AI Engine classification tier" in body["error"]


def test_backward_compatibility_with_legacy_job_extra_payload(
    client, db_session, seeded_data
):
    """Legacy JobExtra rows lacking new hybrid keys reconstruct cleanly on workflow/idempotent reads."""
    booking = MaintenanceRequest(
        property_id=seeded_data["prop_a"].id,
        raised_by=seeded_data["tenant_a"].id,
        title="Legacy AC issue",
        description="Bedroom AC not cooling",
        priority="urgent",
        service_type="ac_technician",
        address="101 Marina Walk",
        status="open",
    )
    db_session.add(booking)
    db_session.commit()
    db_session.refresh(booking)

    extra = JobExtra(
        booking_id=booking.id,
        data={
            "ai_triage": {
                "processing_status": "completed",
                "unit_id": seeded_data["unit_a"].id,
                "complaint_analysis": {
                    "issue_type": "hvac",
                    "severity": "urgent",
                    "required_skill": "ac_technician",
                    "safety_risk": False,
                    "confidence": 0.90,
                    "recommended_action": "Repair AC.",
                },
                "emergency_assessment": {
                    "is_emergency": False,
                    "emergency_type": None,
                    "severity": "urgent",
                    "immediate_safety_guidance": "Schedule urgent repair.",
                    "escalation_required": False,
                    "confidence": 0.90,
                },
                "tier": "Tier 2 - Urgent",
                "emergency_escalation_required": False,
                "owner_manager_notification_required": True,
                "technician_response_required": "urgent",
                "immediate_safety_guidance": "Schedule urgent repair.",
                "recommended_next_step": "Schedule urgent technician response.",
                "safety_floor_applied": False,
            },
            "workflow": {
                "initialized": True,
                "tier": "Tier 2 - Urgent",
                "processing_status": "completed",
                "retryable": False,
                "owner_notification_required": True,
                "owner_notified": True,
                "platform_emergency_alert_required": False,
                "emergency_escalation_active": False,
                "platform_alert_status": "not_required",
                "tenant_approval_required": True,
                "tenant_approval_status": "pending",
                "owner_approval_required": False,
                "owner_approval_status": "not_required",
                "recommendation_status": "no_eligible_technician",
                "recommended_technician_ids": [],
                "no_technician_available": True,
                "job_offer_status": "no_technician_available",
                "offers": [],
                "technician_acceptance_status": "no_technician_available",
                "final_assignment_status": "blocked_no_technician",
                "repair_authorized": False,
                "emergency_handling_active": False,
                "workflow_status": "awaiting_technician_and_tenant_approval",
            },
        },
    )
    db_session.add(extra)
    db_session.commit()

    resp = client.post(
        "/api/ai/triage",
        headers=_auth(seeded_data["tokens"]["tenant_a"]),
        json={
            "booking_id": booking.id,
            "complaint_text": "Bedroom AC not cooling",
        },
    )
    assert resp.status_code == 200
    body = resp.json()
    assert body["tier"] == "Tier 2 - Urgent"
    assert body["is_emergency"] is False
    assert body["maintenance_urgency"] == "urgent"
    assert body["recommended_response_window"] == "within_24_hours"
    assert body["contradiction_detected"] is False
    assert body["uncertainty_detected"] is False
    assert body["ai_validation_status"] == "validated"


def test_short_and_detailed_gas_leak_via_triage_including_json_validate_recovery(
    client, db_session, seeded_data, monkeypatch
):
    """Case A short gas leak recovers from Groq 400 json_validate_failed and Case B detailed gas leak succeeds."""
    import agents.complaint_agent as ca
    import agents.emergency_agent as ea

    class _JsonValidate400(Exception):
        def __init__(self) -> None:
            super().__init__(
                "Error code: 400 - Failed to validate JSON. Please adjust your prompt."
            )
            self.status_code = 400
            self.body = {"code": "json_validate_failed", "failed_generation": ""}

    class _RecoveringComplaintLLM:
        def with_structured_output(self, schema_cls, **kwargs):
            class _Runner:
                def invoke(self, _messages):
                    if kwargs.get("method") == "json_mode":
                        return ComplaintAnalysis(
                            issue_type="other",
                            severity="critical",
                            required_skill="gas_safety_technician",
                            safety_risk=True,
                            confidence=0.95,
                            recommended_action="Evacuate unit and escalate active gas leak.",
                            affected_component=None,
                            reported_hazards=[],
                            maintenance_urgency="critical",
                            recommended_response_window="immediate",
                            emergency_detected=True,
                        )
                    raise _JsonValidate400()

            return _Runner()

    monkeypatch.setattr(ca, "_create_groq_llm", lambda: _RecoveringComplaintLLM())
    monkeypatch.setattr(
        ea,
        "_create_groq_llm",
        lambda: _FakeStructuredLLM(
            EmergencyAssessment(
                is_emergency=True,
                emergency_type="gas_leak",
                severity="critical",
                immediate_safety_guidance=(
                    "Evacuate immediately without operating electrical switches and call emergency services."
                ),
                escalation_required=True,
                confidence=0.97,
                recommended_response_window="immediate",
            )
        ),
    )

    resp_a = client.post(
        "/api/ai/triage",
        headers=_auth(seeded_data["tokens"]["tenant_a"]),
        json={
            "address": "Flat 102, ABC Apartments, Virudhunagar",
            "complaint_text": "major gas leak is in the kitchen.",
        },
    )
    assert resp_a.status_code == 200
    body_a = resp_a.json()
    assert body_a["processing_status"] == "completed"
    assert body_a["tier"] == "Tier 1 - Critical"
    assert body_a["is_emergency"] is True
    assert body_a["ai_validation_status"] == "validated"
    assert body_a["workflow"]["recommendation_status"] == "not_started_tier1_emergency"
    assert body_a["workflow"]["offers"] == []
    assert body_a["workflow"]["repair_authorized"] is False

    # Case B: detailed LPG regulator complaint
    monkeypatch.setattr(
        ca,
        "_create_groq_llm",
        lambda: _FakeStructuredLLM(
            ComplaintAnalysis(
                issue_type="other",
                severity="critical",
                required_skill="gas_safety_technician",
                safety_risk=True,
                confidence=0.96,
                recommended_action="Evacuate immediately and inspect LPG cylinder regulator.",
                affected_component="LPG cylinder regulator",
                maintenance_urgency="critical",
                recommended_response_window="immediate",
                emergency_detected=True,
            )
        ),
    )
    resp_b = client.post(
        "/api/ai/triage",
        headers=_auth(seeded_data["tokens"]["tenant_a"]),
        json={
            "address": "Flat 102, ABC Apartments, Virudhunagar",
            "complaint_text": (
                "I can smell a strong gas odour throughout my kitchen. Gas is continuously leaking from "
                "the LPG cylinder regulator, and I can hear a hissing sound. I am afraid this could cause "
                "an explosion. This is an immediate emergency."
            ),
        },
    )
    assert resp_b.status_code == 200
    body_b = resp_b.json()
    assert body_b["processing_status"] == "completed"
    assert body_b["tier"] == "Tier 1 - Critical"
    assert body_b["is_emergency"] is True


def test_tier1_degraded_when_both_llms_fail_returns_200_degraded_and_supports_safe_retry(
    client, db_session, seeded_data, monkeypatch
):
    """When both LLMs fail on a Tier 1 complaint, deterministic Tier 1 escalates safely with 200 degraded_tier1."""
    _ensure_provider_profile(db_session, seeded_data["provider"])

    import agents.complaint_agent as ca
    import agents.emergency_agent as ea

    monkeypatch.setattr(
        ca,
        "_create_groq_llm",
        lambda: _FakeStructuredLLM(exc=RuntimeError("Error code: 400 - json_validate_failed")),
    )
    monkeypatch.setattr(
        ea,
        "_create_groq_llm",
        lambda: _FakeStructuredLLM(exc=RuntimeError("Error code: 503 - upstream unavailable")),
    )

    resp = client.post(
        "/api/ai/triage",
        headers=_auth(seeded_data["tokens"]["tenant_a"]),
        json={
            "property_id": seeded_data["prop_a"].id,
            "unit_id": seeded_data["unit_a"].id,
            "complaint_text": "major gas leak is in the kitchen.",
        },
    )
    assert resp.status_code == 200
    body = resp.json()
    bid = body["booking_id"]
    assert body["processing_status"] == "degraded_tier1"
    assert body["tier"] == "Tier 1 - Critical"
    assert body["priority"] == "urgent"
    assert body["is_emergency"] is True
    assert body["maintenance_urgency"] == "critical"
    assert body["recommended_response_window"] == "immediate"
    assert body["emergency_escalation_required"] is True
    assert body["safety_floor_applied"] is True
    assert body["ai_validation_status"] == "needs_review"
    assert body["requires_human_review"] is True
    assert body["retryable"] is True
    assert body["error"]

    wf = body["workflow"]
    assert wf["processing_status"] == "degraded_tier1"
    assert wf["emergency_escalation_active"] is True
    assert wf["owner_notified"] is True
    assert wf["recommendation_status"] == "not_started_tier1_emergency"
    assert wf["offers"] == []
    assert wf["repair_authorized"] is False

    # Retry succeeds and upgrades processing_status to completed WITHOUT duplicate booking!
    booking_count_before = db_session.query(MaintenanceRequest).count()
    monkeypatch.setattr(
        ca,
        "_create_groq_llm",
        lambda: _FakeStructuredLLM(
            ComplaintAnalysis(
                issue_type="other",
                severity="critical",
                required_skill="gas_safety_technician",
                safety_risk=True,
                confidence=0.96,
                recommended_action="Evacuate and inspect gas leak immediately.",
                maintenance_urgency="critical",
                recommended_response_window="immediate",
            )
        ),
    )
    monkeypatch.setattr(
        ea,
        "_create_groq_llm",
        lambda: _FakeStructuredLLM(
            EmergencyAssessment(
                is_emergency=True,
                emergency_type="gas_leak",
                severity="critical",
                immediate_safety_guidance="Evacuate immediately and contact local emergency services.",
                escalation_required=True,
                confidence=0.97,
            )
        ),
    )
    retry_resp = client.post(
        f"/api/ai/bookings/{bid}/triage/retry",
        headers=_auth(seeded_data["tokens"]["tenant_a"]),
    )
    assert retry_resp.status_code == 200
    assert retry_resp.json()["booking_id"] == bid
    assert retry_resp.json()["processing_status"] == "completed"
    assert retry_resp.json()["ai_validation_status"] == "validated"
    assert db_session.query(MaintenanceRequest).count() == booking_count_before


def test_both_llms_failing_non_tier1_and_workflow_persistence_failure_never_return_200(
    client, db_session, seeded_data, monkeypatch
):
    """Non-Tier-1 failures stay 502 ai_failed; Tier 1 DB persistence failure never returns HTTP 200."""
    import agents.complaint_agent as ca
    import agents.emergency_agent as ea
    from sqlalchemy.exc import SQLAlchemyError

    monkeypatch.setattr(
        ca,
        "_create_groq_llm",
        lambda: _FakeStructuredLLM(exc=RuntimeError("Groq down")),
    )
    monkeypatch.setattr(
        ea,
        "_create_groq_llm",
        lambda: _FakeStructuredLLM(exc=RuntimeError("Groq down")),
    )

    non_tier1 = client.post(
        "/api/ai/triage",
        headers=_auth(seeded_data["tokens"]["tenant_a"]),
        json={
            "property_id": seeded_data["prop_a"].id,
            "complaint_text": "Bedroom door hinge is slightly loose.",
        },
    )
    assert non_tier1.status_code == 502
    assert non_tier1.json()["processing_status"] == "ai_failed"
    assert non_tier1.json()["tier"] is None

    # Simulate DB commit failure ONLY on the second commit (during _execute_triage_and_workflow)
    real_commit = db_session.commit
    call_counter = {"n": 0}

    def _fail_second_commit():
        call_counter["n"] += 1
        if call_counter["n"] >= 2:
            raise SQLAlchemyError("Simulated persistence failure during Tier 1 workflow write")
        return real_commit()

    monkeypatch.setattr(db_session, "commit", _fail_second_commit)
    tier1_db_fail = client.post(
        "/api/ai/triage",
        headers=_auth(seeded_data["tokens"]["tenant_a"]),
        json={
            "property_id": seeded_data["prop_a"].id,
            "complaint_text": "major gas leak is in the kitchen.",
        },
    )
    assert tier1_db_fail.status_code == 500
    assert "failed to persist AI triage results" in tier1_db_fail.json()["detail"]


def test_short_emergencies_and_historical_negated_gas_cases_end_to_end(
    client, db_session, seeded_data, monkeypatch
):
    """Verify short exposed live wire, short burst-pipe flooding, repaired historical gas, and negated gas."""
    import agents.complaint_agent as ca
    import agents.emergency_agent as ea

    cases = [
        (
            "Exposed live wire sparking in bedroom.",
            ComplaintAnalysis(
                issue_type="electrical",
                severity="critical",
                required_skill="electrician",
                safety_risk=True,
                confidence=0.96,
                recommended_action="Shut off breaker and evacuate.",
                maintenance_urgency="critical",
                recommended_response_window="immediate",
            ),
            EmergencyAssessment(
                is_emergency=True,
                emergency_type="exposed_electrical_wiring",
                severity="critical",
                immediate_safety_guidance="Stay away from exposed wires and call emergency services immediately.",
                escalation_required=True,
                confidence=0.96,
            ),
            "Tier 1 - Critical",
            True,
        ),
        (
            "Burst pipe flooding living room.",
            ComplaintAnalysis(
                issue_type="plumbing",
                severity="critical",
                required_skill="plumber",
                safety_risk=True,
                confidence=0.95,
                recommended_action="Shut main water valve immediately.",
                maintenance_urgency="critical",
                recommended_response_window="immediate",
            ),
            EmergencyAssessment(
                is_emergency=True,
                emergency_type="flooding",
                severity="critical",
                immediate_safety_guidance="Move to a dry safe area and call emergency services immediately.",
                escalation_required=True,
                confidence=0.95,
            ),
            "Tier 1 - Critical",
            True,
        ),
        (
            "Gas leak happened last month and was repaired, works normally now.",
            ComplaintAnalysis(
                issue_type="other",
                severity="routine",
                required_skill="gas_safety_technician",
                safety_risk=False,
                confidence=0.92,
                recommended_action="Log repaired historical gas note.",
                maintenance_urgency="routine",
                recommended_response_window="routine_schedule",
            ),
            EmergencyAssessment(
                is_emergency=False,
                emergency_type=None,
                severity="routine",
                immediate_safety_guidance="Historical repaired issue; no active emergency.",
                escalation_required=False,
                confidence=0.92,
            ),
            "Tier 3 - Routine",
            False,
        ),
        (
            "Checked kitchen stove, there is no gas leak or gas smell.",
            ComplaintAnalysis(
                issue_type="other",
                severity="routine",
                required_skill="general_maintenance",
                safety_risk=False,
                confidence=0.94,
                recommended_action="No repair required.",
                maintenance_urgency="routine",
                recommended_response_window="routine_schedule",
            ),
            EmergencyAssessment(
                is_emergency=False,
                emergency_type=None,
                severity="routine",
                immediate_safety_guidance="No gas hazard confirmed; routine follow-up only.",
                escalation_required=False,
                confidence=0.94,
            ),
            "Tier 3 - Routine",
            False,
        ),
    ]

    for text, analysis, assessment, expected_tier, expected_emergency in cases:
        monkeypatch.setattr(ca, "_create_groq_llm", lambda a=analysis: _FakeStructuredLLM(a))
        monkeypatch.setattr(ea, "_create_groq_llm", lambda e=assessment: _FakeStructuredLLM(e))
        resp = client.post(
            "/api/ai/triage",
            headers=_auth(seeded_data["tokens"]["tenant_a"]),
            json={
                "property_id": seeded_data["prop_a"].id,
                "complaint_text": text,
            },
        )
        assert resp.status_code == 200
        body = resp.json()
        assert body["tier"] == expected_tier
        assert body["is_emergency"] is expected_emergency
        if expected_emergency:
            assert body["workflow"]["offers"] == []
            assert body["workflow"]["repair_authorized"] is False
