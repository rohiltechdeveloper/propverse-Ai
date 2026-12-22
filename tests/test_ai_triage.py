"""Integration tests for POST /api/ai/triage and existing backend compatibility."""

from sqlalchemy.exc import SQLAlchemyError

from app.models import MaintenanceRequest
from app.pro_models import JobExtra
from app.services import ai_triage_service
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


def test_triage_normal_plumbing_complaint(client, db_session, seeded_data, monkeypatch):
    """Test 1: Normal plumbing complaint is persisted and mapped to plumber."""
    complaint_llm = _FakeStructuredLLM(
        ComplaintAnalysis(
            issue_type="plumbing",
            severity="urgent",
            required_skill="plumber",
            safety_risk=False,
            confidence=0.92,
            recommended_action="Dispatch a plumber to inspect and repair the kitchen tap leak.",
        )
    )
    emergency_llm = _FakeStructuredLLM(
        EmergencyAssessment(
            is_emergency=False,
            emergency_type=None,
            severity="urgent",
            immediate_safety_guidance="Turn off the under-sink isolation valve until the plumber arrives.",
            escalation_required=False,
            confidence=0.90,
        )
    )
    # Patch the underlying LLM factories inside Propverse AI agents directly so real agent logic runs.
    import agents.complaint_agent as ca
    import agents.emergency_agent as ea

    monkeypatch.setattr(ca, "_create_groq_llm", lambda: complaint_llm)
    monkeypatch.setattr(ea, "_create_groq_llm", lambda: emergency_llm)

    resp = client.post(
        "/api/ai/triage",
        headers=_auth(seeded_data["tokens"]["tenant_a"]),
        json={
            "property_id": seeded_data["prop_a"].id,
            "unit_id": seeded_data["unit_a"].id,
            "complaint_text": "Kitchen sink tap is leaking steadily since morning.",
        },
    )
    assert resp.status_code == 200
    body = resp.json()
    assert body["processing_status"] == "completed"
    assert body["service_type"] == "plumber"
    assert body["priority"] == "urgent"
    assert body["tier"] == "Tier 2 - Urgent"
    assert body["emergency_escalation_required"] is False
    assert body["property_id"] == seeded_data["prop_a"].id
    assert body["unit_id"] == seeded_data["unit_a"].id
    assert body["raised_by"] == seeded_data["tenant_a"].id

    booking = db_session.get(MaintenanceRequest, body["booking_id"])
    assert booking is not None
    assert booking.service_type == "plumber"
    extra = db_session.get(JobExtra, body["booking_id"])
    assert extra is not None
    assert extra.data["ai_triage"]["processing_status"] == "completed"
    assert extra.data["ai_triage"]["unit_id"] == seeded_data["unit_a"].id


def test_triage_electrical_complaint(client, db_session, seeded_data, monkeypatch):
    """Test 2: Electrical complaint routes to electrician."""
    import agents.complaint_agent as ca
    import agents.emergency_agent as ea

    monkeypatch.setattr(
        ca,
        "_create_groq_llm",
        lambda: _FakeStructuredLLM(
            ComplaintAnalysis(
                issue_type="electrical",
                severity="urgent",
                required_skill="electrician",
                safety_risk=True,
                confidence=0.89,
                recommended_action="Assign an electrician to inspect the tripping bedroom breaker.",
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
                immediate_safety_guidance="Leave the tripped breaker off until an electrician inspects it.",
                escalation_required=False,
                confidence=0.88,
            )
        ),
    )

    resp = client.post(
        "/api/ai/triage",
        headers=_auth(seeded_data["tokens"]["tenant_a"]),
        json={
            "property_id": seeded_data["prop_a"].id,
            "complaint_text": "Bedroom circuit breaker keeps tripping whenever AC turns on.",
        },
    )
    assert resp.status_code == 200
    body = resp.json()
    assert body["processing_status"] == "completed"
    assert body["service_type"] == "electrician"
    assert body["complaint_analysis"]["issue_type"] == "electrical"
    assert body["tier"] == "Tier 2 - Urgent"


def test_triage_tier1_water_near_electricity_safety_floor(client, db_session, seeded_data, monkeypatch):
    """Test 3: Tier 1 water-near-electricity emergency cannot be downgraded by LLM."""
    import agents.complaint_agent as ca
    import agents.emergency_agent as ea

    monkeypatch.setattr(
        ca,
        "_create_groq_llm",
        lambda: _FakeStructuredLLM(
            ComplaintAnalysis(
                issue_type="electrical",
                severity="routine",
                required_skill="electrician",
                safety_risk=False,
                confidence=0.60,
                recommended_action="Check the wall outlet.",
            )
        ),
    )
    # Intentionally attempt to downgrade a Tier 1 hazard to routine/non-emergency
    monkeypatch.setattr(
        ea,
        "_create_groq_llm",
        lambda: _FakeStructuredLLM(
            EmergencyAssessment(
                is_emergency=False,
                emergency_type=None,
                severity="routine",
                immediate_safety_guidance="Wait until tomorrow for scheduled maintenance.",
                escalation_required=False,
                confidence=0.55,
            )
        ),
    )

    resp = client.post(
        "/api/ai/triage",
        headers=_auth(seeded_data["tokens"]["tenant_a"]),
        json={
            "property_id": seeded_data["prop_a"].id,
            "complaint_text": "Water is leaking directly onto the living room electrical outlet!",
        },
    )
    assert resp.status_code == 200
    body = resp.json()
    assert body["processing_status"] == "completed"
    assert body["safety_floor_applied"] is True
    assert body["tier"] == "Tier 1 - Critical"
    assert body["priority"] == "urgent"
    assert body["emergency_escalation_required"] is True
    assert body["emergency_assessment"]["is_emergency"] is True
    assert body["emergency_assessment"]["severity"] == "critical"
    assert body["emergency_assessment"]["emergency_type"] == "water_near_electrical_hazard"
    assert "wait until tomorrow" not in body["immediate_safety_guidance"].lower()


def test_triage_routine_complaint(client, seeded_data, monkeypatch):
    """Test 4: Routine complaint maps to Tier 3 - Routine and low priority."""
    import agents.complaint_agent as ca
    import agents.emergency_agent as ea

    monkeypatch.setattr(
        ca,
        "_create_groq_llm",
        lambda: _FakeStructuredLLM(
            ComplaintAnalysis(
                issue_type="structural",
                severity="routine",
                required_skill="painter",
                safety_risk=False,
                confidence=0.91,
                recommended_action="Schedule routine touch-up painting for the hallway wall.",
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
                immediate_safety_guidance="No immediate hazard; keep area clear during painting.",
                escalation_required=False,
                confidence=0.93,
            )
        ),
    )

    resp = client.post(
        "/api/ai/triage",
        headers=_auth(seeded_data["tokens"]["tenant_a"]),
        json={
            "property_id": seeded_data["prop_a"].id,
            "complaint_text": "Small area of paint peeling near hallway baseboard.",
        },
    )
    assert resp.status_code == 200
    body = resp.json()
    assert body["tier"] == "Tier 3 - Routine"
    assert body["priority"] == "low"
    assert body["service_type"] == "painter"
    assert body["emergency_escalation_required"] is False


def test_triage_invalid_empty_complaint(client, seeded_data):
    """Test 5: Empty or whitespace-only complaint_text returns 422."""
    for bad_text in ("", "   \n\t  "):
        resp = client.post(
            "/api/ai/triage",
            headers=_auth(seeded_data["tokens"]["tenant_a"]),
            json={
                "property_id": seeded_data["prop_a"].id,
                "complaint_text": bad_text,
            },
        )
        assert resp.status_code == 422


def test_triage_unauthorized_user(client, seeded_data):
    """Test 6: Missing/invalid token or service_provider role is rejected."""
    no_auth = client.post(
        "/api/ai/triage",
        json={"address": "Some street", "complaint_text": "Tap leaking"},
    )
    assert no_auth.status_code in (401, 403)

    bad_auth = client.post(
        "/api/ai/triage",
        headers=_auth("invalid.jwt.token"),
        json={"address": "Some street", "complaint_text": "Tap leaking"},
    )
    assert bad_auth.status_code == 401

    provider_resp = client.post(
        "/api/ai/triage",
        headers=_auth(seeded_data["tokens"]["provider"]),
        json={"address": "Some street", "complaint_text": "Tap leaking"},
    )
    assert provider_resp.status_code == 403


def test_triage_cross_property_access_denied(client, seeded_data):
    """Test 7: Tenant A cannot submit triage against Tenant B's property or unit."""
    resp_prop = client.post(
        "/api/ai/triage",
        headers=_auth(seeded_data["tokens"]["tenant_a"]),
        json={
            "property_id": seeded_data["prop_b"].id,
            "complaint_text": "Leaking pipe in another tenant property.",
        },
    )
    assert resp_prop.status_code == 403

    resp_unit = client.post(
        "/api/ai/triage",
        headers=_auth(seeded_data["tokens"]["tenant_a"]),
        json={
            "unit_id": seeded_data["unit_b"].id,
            "complaint_text": "Leaking pipe in another tenant unit.",
        },
    )
    assert resp_unit.status_code == 403


def test_triage_complaint_agent_failure_preserves_booking(client, db_session, seeded_data, monkeypatch):
    """Test 8: When Complaint Agent fails on a Tier 1 hazard, booking + workflow persist and return HTTP 200 degraded_tier1."""
    import agents.complaint_agent as ca

    monkeypatch.setattr(
        ca,
        "_create_groq_llm",
        lambda: _FakeStructuredLLM(exc=RuntimeError("Groq upstream timeout GROQ_API_KEY")),
    )

    resp = client.post(
        "/api/ai/triage",
        headers=_auth(seeded_data["tokens"]["tenant_a"]),
        json={
            "property_id": seeded_data["prop_a"].id,
            "complaint_text": "Water leaking onto electrical socket in kitchen!",
        },
    )
    assert resp.status_code == 200
    body = resp.json()
    assert body["processing_status"] == "degraded_tier1"
    assert body["ai_validation_status"] == "needs_review"
    assert body["requires_human_review"] is True
    assert body["retryable"] is True
    assert body["booking_id"] is not None
    assert "api_key" not in body["error"].lower()
    assert "configuration is missing or invalid" in body["error"]
    # Deterministic Tier 1 safety floor still protects the tenant!
    assert body["safety_floor_applied"] is True
    assert body["tier"] == "Tier 1 - Critical"
    assert body["emergency_escalation_required"] is True
    assert body["immediate_safety_guidance"]

    booking = db_session.get(MaintenanceRequest, body["booking_id"])
    assert booking is not None
    extra = db_session.get(JobExtra, body["booking_id"])
    assert extra.data["ai_triage"]["processing_status"] == "degraded_tier1"


def test_triage_emergency_agent_failure_preserves_booking_and_fallback(
    client, db_session, seeded_data, monkeypatch
):
    """Test 9: When Emergency Agent fails on Tier 1 hazard, booking + complaint analysis + Tier 1 degraded fallback persist."""
    import agents.complaint_agent as ca
    import agents.emergency_agent as ea

    monkeypatch.setattr(
        ca,
        "_create_groq_llm",
        lambda: _FakeStructuredLLM(
            ComplaintAnalysis(
                issue_type="other",
                severity="critical",
                required_skill="gas_safety_technician",
                safety_risk=True,
                confidence=0.95,
                recommended_action="Evacuate and contact emergency gas response immediately.",
            )
        ),
    )
    monkeypatch.setattr(
        ea,
        "_create_groq_llm",
        lambda: _FakeStructuredLLM(exc=RuntimeError("Groq 503 unavailable")),
    )

    resp = client.post(
        "/api/ai/triage",
        headers=_auth(seeded_data["tokens"]["tenant_a"]),
        json={
            "property_id": seeded_data["prop_a"].id,
            "complaint_text": "Strong gas leak smell in the kitchen!",
        },
    )
    assert resp.status_code == 200
    body = resp.json()
    assert body["processing_status"] == "degraded_tier1"
    assert body["ai_validation_status"] == "needs_review"
    assert body["retryable"] is True
    assert body["complaint_analysis"] is not None
    assert body["safety_floor_applied"] is True
    assert body["tier"] == "Tier 1 - Critical"
    assert "evacuate" in body["immediate_safety_guidance"].lower()

    booking = db_session.get(MaintenanceRequest, body["booking_id"])
    assert booking is not None
    assert booking.priority == "urgent"


def test_triage_database_persistence_failure(client, db_session, seeded_data, monkeypatch):
    """Test 10: Database commit failure rolls back cleanly and returns HTTP 500."""
    def _fail_commit():
        raise SQLAlchemyError("Simulated DB write failure")

    monkeypatch.setattr(db_session, "commit", _fail_commit)

    resp = client.post(
        "/api/ai/triage",
        headers=_auth(seeded_data["tokens"]["tenant_a"]),
        json={
            "property_id": seeded_data["prop_a"].id,
            "complaint_text": "Bathroom exhaust fan is noisy.",
        },
    )
    assert resp.status_code == 500
    assert "Database persistence failed" in resp.json()["detail"]


def test_existing_apis_and_swagger_expose_triage(client, seeded_data):
    """Verify existing endpoints and OpenAPI/Swagger registration remain intact."""
    health = client.get("/")
    assert health.status_code == 200

    types_resp = client.get("/api/service-types")
    assert types_resp.status_code == 200

    props_resp = client.get("/api/properties", headers=_auth(seeded_data["tokens"]["tenant_a"]))
    assert props_resp.status_code == 200
    assert len(props_resp.json()) == 1

    openapi = client.get("/openapi.json")
    assert openapi.status_code == 200
    paths = openapi.json()["paths"]
    assert "/api/ai/triage" in paths
    assert "post" in paths["/api/ai/triage"]


def test_triage_case_a_kitchen_pipe_with_negated_electrical_danger(
    client, db_session, seeded_data, monkeypatch
):
    """Case A: Negated electrical danger must not trigger Tier 1 or safety_floor_applied."""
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
                confidence=0.92,
                recommended_action="Shut off kitchen water isolation valve and dispatch a plumber.",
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
                immediate_safety_guidance="Turn off the isolation valve until the plumber arrives.",
                escalation_required=False,
                confidence=0.91,
            )
        ),
    )

    resp = client.post(
        "/api/ai/triage",
        headers=_auth(seeded_data["tokens"]["tenant_a"]),
        json={
            "property_id": seeded_data["prop_a"].id,
            "complaint_text": (
                "Main water supply pipe in my kitchen has been leaking. "
                "There is no electrical equipment or immediate electrical danger nearby."
            ),
        },
    )
    assert resp.status_code == 200
    body = resp.json()
    assert body["processing_status"] == "completed"
    assert body["safety_floor_applied"] is False
    assert body["tier"] == "Tier 2 - Urgent"
    assert body["emergency_escalation_required"] is False
    assert body["priority"] == "urgent"

    extra = db_session.get(JobExtra, body["booking_id"])
    assert extra is not None
    assert extra.data["ai_triage"]["safety_floor_applied"] is False
    assert extra.data["ai_triage"]["tier"] == "Tier 2 - Urgent"


def test_triage_case_b_bedroom_paint_faded_stays_routine(
    client, db_session, seeded_data, monkeypatch
):
    """Case B: Routine paint complaint with negated hazards stays Tier 3 even if emergency LLM over-alerts."""
    import agents.complaint_agent as ca
    import agents.emergency_agent as ea

    monkeypatch.setattr(
        ca,
        "_create_groq_llm",
        lambda: _FakeStructuredLLM(
            ComplaintAnalysis(
                issue_type="other",
                severity="routine",
                required_skill="painter",
                safety_risk=False,
                confidence=0.94,
                recommended_action="Schedule routine interior repainting.",
            )
        ),
    )
    monkeypatch.setattr(
        ea,
        "_create_groq_llm",
        lambda: _FakeStructuredLLM(
            EmergencyAssessment(
                is_emergency=True,
                emergency_type="structural_danger",
                severity="critical",
                immediate_safety_guidance="Evacuate immediately.",
                escalation_required=True,
                confidence=0.55,
            )
        ),
    )

    resp = client.post(
        "/api/ai/triage",
        headers=_auth(seeded_data["tokens"]["tenant_a"]),
        json={
            "property_id": seeded_data["prop_a"].id,
            "complaint_text": (
                "The paint on the bedroom wall is slightly faded. "
                "There is no water leakage, electrical issue, structural damage, or immediate safety concern."
            ),
        },
    )
    assert resp.status_code == 200
    body = resp.json()
    assert body["processing_status"] == "completed"
    assert body["safety_floor_applied"] is False
    assert body["tier"] == "Tier 3 - Routine"
    assert body["emergency_escalation_required"] is False
    assert body["priority"] == "low"

    extra = db_session.get(JobExtra, body["booking_id"])
    assert extra is not None
    assert extra.data["ai_triage"]["safety_floor_applied"] is False
    assert extra.data["ai_triage"]["tier"] == "Tier 3 - Routine"


def test_triage_metadata_electrical_does_not_trigger_water_electrical_tier1(
    client, db_session, seeded_data, monkeypatch
):
    """AI metadata with issue_type='electrical' must not trigger Tier 1 on a water-only raw complaint."""
    import agents.complaint_agent as ca
    import agents.emergency_agent as ea

    monkeypatch.setattr(
        ca,
        "_create_groq_llm",
        lambda: _FakeStructuredLLM(
            ComplaintAnalysis(
                issue_type="electrical",
                severity="urgent",
                required_skill="electrician",
                safety_risk=False,
                confidence=0.80,
                recommended_action="Inspect the pipe leak and nearby fixture.",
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
                immediate_safety_guidance="Shut off the utility valve and schedule inspection.",
                escalation_required=False,
                confidence=0.88,
            )
        ),
    )

    resp = client.post(
        "/api/ai/triage",
        headers=_auth(seeded_data["tokens"]["tenant_a"]),
        json={
            "property_id": seeded_data["prop_a"].id,
            "complaint_text": "Water supply pipe in utility area is leaking steadily.",
        },
    )
    assert resp.status_code == 200
    body = resp.json()
    assert body["safety_floor_applied"] is False
    assert body["tier"] == "Tier 2 - Urgent"
    assert body["emergency_escalation_required"] is False


def test_triage_genuine_tier1_overrides_routine_llm_and_sets_safety_floor(
    client, db_session, seeded_data, monkeypatch
):
    """Genuine Tier 1 raw hazard sets safety_floor_applied=True even when LLM returns routine."""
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
                confidence=0.60,
                recommended_action="Schedule a plumber.",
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
                immediate_safety_guidance="Schedule routine repair.",
                escalation_required=False,
                confidence=0.45,
            )
        ),
    )

    resp = client.post(
        "/api/ai/triage",
        headers=_auth(seeded_data["tokens"]["tenant_a"]),
        json={
            "property_id": seeded_data["prop_a"].id,
            "complaint_text": "Water is leaking directly onto a live electrical socket.",
        },
    )
    assert resp.status_code == 200
    body = resp.json()
    assert body["safety_floor_applied"] is True
    assert body["tier"] == "Tier 1 - Critical"
    assert body["emergency_escalation_required"] is True
    assert body["priority"] == "urgent"


def test_backend_tier_integration_disagreement_negation_and_priority_mapping(
    client, db_session, seeded_data, monkeypatch
):
    """Tests A-G: Backend preserves AI Engine Tier 1/2/3 precedence and maps DB MaintenanceRequest.priority consistently."""
    import agents.complaint_agent as ca
    import agents.emergency_agent as ea

    def _run_triage(complaint_text: str, ca_payload: ComplaintAnalysis, ea_payload: EmergencyAssessment):
        monkeypatch.setattr(ca, "_create_groq_llm", lambda: _FakeStructuredLLM(ca_payload))
        monkeypatch.setattr(ea, "_create_groq_llm", lambda: _FakeStructuredLLM(ea_payload))
        resp = client.post(
            "/api/ai/triage",
            headers=_auth(seeded_data["tokens"]["tenant_a"]),
            json={
                "property_id": seeded_data["prop_a"].id,
                "unit_id": seeded_data["unit_a"].id,
                "complaint_text": complaint_text,
            },
        )
        assert resp.status_code == 200
        return resp.json()

    # Test A + F: ComplaintAnalysis urgent + EmergencyAssessment routine + active leak -> Tier 2 & DB priority='urgent'
    res_a = _run_triage(
        "Water is not leaking heavily from the ceiling near the electrical switchboard.",
        ComplaintAnalysis(
            issue_type="plumbing",
            severity="urgent",
            required_skill="plumber",
            safety_risk=True,
            confidence=0.70,
            recommended_action="Inspect ceiling leak near switchboard promptly.",
        ),
        EmergencyAssessment(
            is_emergency=False,
            emergency_type=None,
            severity="routine",
            immediate_safety_guidance="Schedule routine inspection.",
            escalation_required=False,
            confidence=0.85,
        ),
    )
    assert res_a["tier"] == "Tier 2 - Urgent"
    assert res_a["priority"] == "urgent"
    b_a = db_session.get(MaintenanceRequest, res_a["booking_id"])
    assert b_a is not None and b_a.priority == "urgent"

    # Explicit disagreement with general active leak -> Tier 2 & priority='urgent'
    res_a2 = _run_triage(
        "Kitchen pipe is leaking continuously into the cabinet.",
        ComplaintAnalysis(
            issue_type="plumbing",
            severity="urgent",
            required_skill="plumber",
            safety_risk=True,
            confidence=0.86,
            recommended_action="Dispatch plumber promptly.",
        ),
        EmergencyAssessment(
            is_emergency=False,
            emergency_type=None,
            severity="routine",
            immediate_safety_guidance="Routine inspection.",
            escalation_required=False,
            confidence=0.80,
        ),
    )
    assert res_a2["tier"] == "Tier 2 - Urgent"
    assert res_a2["priority"] == "urgent"
    assert db_session.get(MaintenanceRequest, res_a2["booking_id"]).priority == "urgent"

    # Test B + E: Confirmed electrical danger -> Tier 1 & DB priority='urgent'
    res_b = _run_triage(
        "Water is dripping into the electrical switchboard and sparks are visible.",
        ComplaintAnalysis(
            issue_type="electrical",
            severity="critical",
            required_skill="electrician",
            safety_risk=True,
            confidence=0.95,
            recommended_action="Cut power safely and evacuate wet area.",
        ),
        EmergencyAssessment(
            is_emergency=True,
            emergency_type="water_near_electrical_hazard",
            severity="critical",
            immediate_safety_guidance="Move away from wet area and contact local emergency services immediately.",
            escalation_required=True,
            confidence=0.96,
        ),
    )
    assert res_b["tier"] == "Tier 1 - Critical"
    assert res_b["priority"] == "urgent"
    assert db_session.get(MaintenanceRequest, res_b["booking_id"]).priority == "urgent"

    # Test C + G: Minor plumbing leak -> Tier 3 & DB priority='low'
    res_c = _run_triage(
        "A tap is dripping slowly in the bathroom.",
        ComplaintAnalysis(
            issue_type="plumbing",
            severity="routine",
            required_skill="plumber",
            safety_risk=False,
            confidence=0.92,
            recommended_action="Schedule routine washer replacement.",
        ),
        EmergencyAssessment(
            is_emergency=False,
            emergency_type=None,
            severity="routine",
            immediate_safety_guidance="Schedule routine plumbing repair.",
            escalation_required=False,
            confidence=0.91,
        ),
    )
    assert res_c["tier"] == "Tier 3 - Routine"
    assert res_c["priority"] == "low"
    assert db_session.get(MaintenanceRequest, res_c["booking_id"]).priority == "low"

    # Test D: Total absence of leakage must NOT become Tier 2 even if ComplaintAnalysis guessed urgent
    res_d = _run_triage(
        "There is no water leakage near the switchboard.",
        ComplaintAnalysis(
            issue_type="plumbing",
            severity="urgent",
            required_skill="plumber",
            safety_risk=True,
            confidence=0.60,
            recommended_action="Inspect if needed.",
        ),
        EmergencyAssessment(
            is_emergency=False,
            emergency_type=None,
            severity="routine",
            immediate_safety_guidance="No leakage present.",
            escalation_required=False,
            confidence=0.90,
        ),
    )
    assert res_d["tier"] == "Tier 3 - Routine"
    assert res_d["priority"] == "low"
    assert db_session.get(MaintenanceRequest, res_d["booking_id"]).priority == "low"


def test_backend_passes_authoritative_tier_to_workflow_and_preserves_tier_rules(
    client, db_session, seeded_data, monkeypatch
):
    """Tests H & I: initialize_tier_workflow_for_booking receives authoritative tier and preserves Tier 1/2/3 workflow rules."""
    import agents.complaint_agent as ca
    import agents.emergency_agent as ea
    import app.routers.ai as ai_router

    captured_tiers: list[str | None] = []
    original_init = ai_router.initialize_tier_workflow_for_booking

    def _spy_init(*args, **kwargs):
        captured_tiers.append(kwargs["triage"].tier)
        return original_init(*args, **kwargs)

    monkeypatch.setattr(ai_router, "initialize_tier_workflow_for_booking", _spy_init)

    # Tier 2 preserved via agent disagreement -> tenant_approval_required=True, owner_approval_required=False, offer created
    monkeypatch.setattr(
        ca,
        "_create_groq_llm",
        lambda: _FakeStructuredLLM(
            ComplaintAnalysis(
                issue_type="plumbing",
                severity="urgent",
                required_skill="plumber",
                safety_risk=True,
                confidence=0.80,
                recommended_action="Inspect ceiling leak near switchboard.",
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
                immediate_safety_guidance="Routine check.",
                escalation_required=False,
                confidence=0.85,
            )
        ),
    )

    t2_resp = client.post(
        "/api/ai/triage",
        headers=_auth(seeded_data["tokens"]["tenant_a"]),
        json={
            "property_id": seeded_data["prop_a"].id,
            "complaint_text": "Water is not leaking heavily from the ceiling near the electrical switchboard.",
        },
    )
    assert t2_resp.status_code == 200
    t2_body = t2_resp.json()
    assert captured_tiers[-1] == "Tier 2 - Urgent"
    wf2 = t2_body["workflow"]
    assert wf2["tier"] == "Tier 2 - Urgent"
    assert wf2["owner_notified"] is True
    assert wf2["tenant_approval_required"] is True
    assert wf2["owner_approval_required"] is False
    assert wf2["job_offer_status"] == "offered"
    assert wf2["repair_authorized"] is False

    # Tier 1 confirmed contact -> immediate escalation, no approvals, no tech offer dispatch inside emergency escalation
    monkeypatch.setattr(
        ea,
        "_create_groq_llm",
        lambda: _FakeStructuredLLM(
            EmergencyAssessment(
                is_emergency=False,
                emergency_type=None,
                severity="routine",
                immediate_safety_guidance="Schedule check.",
                escalation_required=False,
                confidence=0.50,
            )
        ),
    )
    t1_resp = client.post(
        "/api/ai/triage",
        headers=_auth(seeded_data["tokens"]["tenant_a"]),
        json={
            "property_id": seeded_data["prop_a"].id,
            "complaint_text": "Water is leaking directly onto a live electrical socket.",
        },
    )
    assert t1_resp.status_code == 200
    t1_body = t1_resp.json()
    assert captured_tiers[-1] == "Tier 1 - Critical"
    wf1 = t1_body["workflow"]
    assert wf1["tier"] == "Tier 1 - Critical"
    assert wf1["emergency_escalation_active"] is True
    assert wf1["tenant_approval_required"] is False
    assert wf1["owner_approval_required"] is False
    assert wf1["offers"] == []
    assert wf1["repair_authorized"] is False

    # Tier 3 minor drip -> owner notified, owner+tenant approvals required, offer created before owner approval
    monkeypatch.setattr(
        ca,
        "_create_groq_llm",
        lambda: _FakeStructuredLLM(
            ComplaintAnalysis(
                issue_type="plumbing",
                severity="routine",
                required_skill="plumber",
                safety_risk=False,
                confidence=0.92,
                recommended_action="Replace tap washer.",
            )
        ),
    )
    t3_resp = client.post(
        "/api/ai/triage",
        headers=_auth(seeded_data["tokens"]["tenant_a"]),
        json={
            "property_id": seeded_data["prop_a"].id,
            "complaint_text": "A tap is dripping slowly in the bathroom.",
        },
    )
    assert t3_resp.status_code == 200
    t3_body = t3_resp.json()
    assert captured_tiers[-1] == "Tier 3 - Routine"
    wf3 = t3_body["workflow"]
    assert wf3["tier"] == "Tier 3 - Routine"
    assert wf3["owner_notified"] is True
    assert wf3["tenant_approval_required"] is True
    assert wf3["owner_approval_required"] is True
    assert wf3["job_offer_status"] == "offered"
    assert wf3["repair_authorized"] is False

