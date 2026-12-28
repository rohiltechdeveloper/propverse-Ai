"""Isolated integration tests for POST /api/ai/recommend-technicians/{booking_id}."""

from app.models import MaintenanceRequest, Role, User
from app.pro_models import JobExtra, ProProfile
from app.security import create_token, hash_password
from schemas.complaint_schema import ComplaintAnalysis
from schemas.emergency_schema import EmergencyAssessment


def _auth(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}


def _create_staff_user(db_session, *, email: str, role: Role, name: str = "Staff User") -> tuple[User, str]:
    user = User(
        name=name,
        email=email,
        phone="5550001111",
        password_hash=hash_password("pass1234"),
        role=role,
        is_active=True,
    )
    db_session.add(user)
    db_session.commit()
    db_session.refresh(user)
    return user, create_token(user.id, user.role.value)


def _create_provider(
    db_session,
    *,
    email: str,
    name: str,
    service_type: str,
    is_active: bool = True,
    pro_data: dict | None = None,
) -> User:
    user = User(
        name=name,
        email=email,
        phone="6660001111",
        password_hash=hash_password("pass1234"),
        role=Role.service_provider,
        service_type=service_type,
        is_active=is_active,
    )
    db_session.add(user)
    db_session.flush()
    if pro_data is not None:
        db_session.add(ProProfile(user_id=user.id, data=pro_data))
    db_session.commit()
    db_session.refresh(user)
    return user


def test_recommend_for_property_linked_triaged_booking_preserves_job_extra(
    client, db_session, seeded_data
):
    """Test 1, 3, 6, 7: Property-linked booking with ai_triage ranks providers, keeps ai_triage, and does not auto-assign."""
    admin, admin_token = _create_staff_user(db_session, email="admin1@example.com", role=Role.admin)

    # Seeded provider has skills plumber,electrician (no ProProfile yet) and no ratings.
    # Add a higher-rated plumber in matching area "Marina" with ProProfile.
    top_plumber = _create_provider(
        db_session,
        email="top_plumber@example.com",
        name="Top Plumber",
        service_type="plumber",
        pro_data={
            "skills": ["plumbing"],
            "available": True,
            "service_area": "Marina",
            "complete": True,
        },
    )
    # Completed rated booking for top_plumber -> rating 5.0, review_count=1
    past_job = MaintenanceRequest(
        property_id=seeded_data["prop_a"].id,
        raised_by=seeded_data["tenant_a"].id,
        title="Past sink fix",
        priority="normal",
        service_type="plumber",
        status="completed",
        assigned_to=top_plumber.id,
        rating=5,
        review="Great work",
    )
    db_session.add(past_job)

    booking = MaintenanceRequest(
        property_id=seeded_data["prop_a"].id,
        raised_by=seeded_data["tenant_a"].id,
        title="Kitchen pipe leaking",
        description="Pipe under sink is dripping steadily.",
        priority="urgent",
        service_type="plumber",
        address="101 Marina Walk",
        status="open",
    )
    db_session.add(booking)
    db_session.flush()

    original_triage = {
        "processing_status": "completed",
        "tier": "Tier 2 - Urgent",
        "complaint_analysis": ComplaintAnalysis(
            issue_type="plumbing",
            severity="urgent",
            required_skill="plumber",
            safety_risk=False,
            confidence=0.92,
            recommended_action="Dispatch plumber.",
        ).model_dump(),
        "emergency_assessment": EmergencyAssessment(
            is_emergency=False,
            emergency_type=None,
            severity="urgent",
            immediate_safety_guidance="Turn off the isolation valve.",
            escalation_required=False,
            confidence=0.90,
        ).model_dump(),
        "safety_floor_applied": False,
    }
    db_session.add(JobExtra(booking_id=booking.id, data={"ai_triage": original_triage, "custom_flag": "keep_me"}))
    db_session.commit()

    resp = client.post(
        f"/api/ai/recommend-technicians/{booking.id}",
        headers=_auth(admin_token),
        json={"max_results": 3},
    )
    assert resp.status_code == 200
    body = resp.json()
    assert body["booking_id"] == booking.id
    assert body["property_id"] == seeded_data["prop_a"].id
    assert body["required_skill"] == "plumber"
    assert body["tier"] == "Tier 2 - Urgent"
    assert body["triage_source"] == "ai_triage"
    assert body["eta_available"] is False
    assert body["no_eligible_technician"] is False
    assert body["recommendation_count"] == 2
    assert body["persisted_in"] == "job_extras"

    # Top rated plumber in Marina must rank first; seeded unrated provider (no ProProfile) second
    assert body["recommendations"][0]["technician_id"] == top_plumber.id
    assert body["recommendations"][0]["rating"] == 5.0
    assert body["recommendations"][0]["review_count"] == 1
    assert body["recommendations"][0]["is_rated"] is True
    assert body["recommendations"][0]["estimated_arrival_minutes"] is None
    assert "ETA: 0 min" not in body["recommendations"][0]["recommendation_reason"]
    assert body["recommendations"][1]["technician_id"] == seeded_data["provider"].id
    assert body["recommendations"][1]["rating"] == 0.0
    assert body["recommendations"][1]["is_rated"] is False

    # Must NOT auto-assign
    db_session.refresh(booking)
    assert booking.assigned_to is None
    assert booking.status == "open"

    # Existing JobExtra keys (ai_triage, custom_flag) must remain intact alongside technician_recommendations
    extra = db_session.get(JobExtra, booking.id)
    assert extra is not None
    assert extra.data["ai_triage"] == original_triage
    assert extra.data["custom_flag"] == "keep_me"
    assert extra.data["technician_recommendations"]["recommendation_count"] == 2


def test_recommend_without_property_id_and_without_job_extra(client, db_session, seeded_data):
    """Test 2, 5, 6, 9, 13: Unlinked booking (property_id=None) without JobExtra uses fallback & creates JobExtra."""
    _, staff_token = _create_staff_user(db_session, email="agent1@example.com", role=Role.agent)

    booking = MaintenanceRequest(
        property_id=None,
        raised_by=seeded_data["tenant_a"].id,
        title="Socket spark check",
        description="Wall switch is loose.",
        priority="normal",
        service_type="electrician",
        address="Standalone Villa 7",
        status="open",
    )
    db_session.add(booking)
    db_session.commit()
    assert db_session.get(JobExtra, booking.id) is None

    # Seeded provider has NO ProProfile row and service_type="plumber,electrician"
    resp = client.post(
        f"/api/ai/recommend-technicians/{booking.id}",
        headers=_auth(staff_token),
    )
    assert resp.status_code == 200
    body = resp.json()
    assert body["property_id"] is None
    assert body["triage_source"] == "booking_fallback"
    assert body["required_skill"] == "electrician"
    assert body["recommendation_count"] == 1
    assert body["recommendations"][0]["technician_id"] == seeded_data["provider"].id

    # Exactly one JobExtra record created
    extra = db_session.get(JobExtra, booking.id)
    assert extra is not None
    assert "technician_recommendations" in extra.data
    assert extra.data["technician_recommendations"]["triage_source"] == "booking_fallback"


def test_recommend_with_existing_job_extra_without_ai_triage_preserves_fields(
    client, db_session, seeded_data
):
    """Test 4, 7: Booking with JobExtra payment/lifecycle keys but no ai_triage preserves those keys."""
    mgr, manager_token = _create_staff_user(db_session, email="mgr1@example.com", role=Role.manager)
    seeded_data["prop_a"].manager_id = mgr.id

    booking = MaintenanceRequest(
        property_id=seeded_data["prop_a"].id,
        raised_by=seeded_data["tenant_a"].id,
        title="Tap dripping",
        priority="urgent",
        service_type="plumber",
        address="Block C",
        status="open",
    )
    db_session.add(booking)
    db_session.flush()
    db_session.add(JobExtra(booking_id=booking.id, data={"payment_status": "paid", "price": 150.0}))
    db_session.commit()

    resp = client.post(
        f"/api/ai/recommend-technicians/{booking.id}",
        headers=_auth(manager_token),
        json={},
    )
    assert resp.status_code == 200
    extra = db_session.get(JobExtra, booking.id)
    assert extra.data["payment_status"] == "paid"
    assert extra.data["price"] == 150.0
    assert extra.data["technician_recommendations"]["recommendation_count"] >= 1


def test_skill_alias_mapping_across_backend_and_ai_terms(client, db_session, seeded_data):
    """Test 8: Backend skills like ac_repair / ac_technician, painting, general match AI required_skills."""
    _, admin_token = _create_staff_user(db_session, email="admin_alias@example.com", role=Role.admin)

    ac_pro = _create_provider(
        db_session,
        email="acpro@example.com",
        name="AC Specialist",
        service_type="ac_technician",
        pro_data={"skills": ["ac_repair"], "available": True},
    )
    painter_pro = _create_provider(
        db_session,
        email="painterpro@example.com",
        name="Wall Painter",
        service_type="painter",
        pro_data={"skills": ["painting"], "available": True},
    )

    hvac_booking = MaintenanceRequest(
        property_id=seeded_data["prop_a"].id,
        raised_by=seeded_data["tenant_a"].id,
        title="AC not cooling",
        priority="urgent",
        service_type="ac_technician",
        status="open",
    )
    paint_booking = MaintenanceRequest(
        property_id=seeded_data["prop_a"].id,
        raised_by=seeded_data["tenant_a"].id,
        title="Wall faded",
        priority="low",
        service_type="painter",
        status="open",
    )
    db_session.add_all([hvac_booking, paint_booking])
    db_session.flush()
    db_session.add(
        JobExtra(
            booking_id=hvac_booking.id,
            data={
                "ai_triage": {
                    "tier": "Tier 2 - Urgent",
                    "complaint_analysis": ComplaintAnalysis(
                        issue_type="hvac",
                        severity="urgent",
                        required_skill="hvac_technician",
                        safety_risk=False,
                        confidence=0.91,
                        recommended_action="Service AC unit.",
                    ).model_dump(),
                }
            },
        )
    )
    db_session.commit()

    resp_ac = client.post(
        f"/api/ai/recommend-technicians/{hvac_booking.id}",
        headers=_auth(admin_token),
    )
    assert resp_ac.status_code == 200
    assert [r["technician_id"] for r in resp_ac.json()["recommendations"]] == [ac_pro.id]

    resp_paint = client.post(
        f"/api/ai/recommend-technicians/{paint_booking.id}",
        headers=_auth(admin_token),
    )
    assert resp_paint.status_code == 200
    assert [r["technician_id"] for r in resp_paint.json()["recommendations"]] == [painter_pro.id]


def test_busy_unavailable_declined_and_tier1_emergency_rules(client, db_session, seeded_data):
    """Test 10, 11: Unavailable/declined excluded always; busy excluded on Tier 1 emergencies."""
    _, admin_token = _create_staff_user(db_session, email="admin_rules@example.com", role=Role.admin)

    # Seeded provider will be marked unavailable via ProProfile
    db_session.add(
        ProProfile(
            user_id=seeded_data["provider"].id,
            data={"skills": ["electrical", "plumbing"], "available": False},
        )
    )
    # Active/busy electrician currently in_progress on another job
    busy_elec = _create_provider(
        db_session,
        email="busyelec@example.com",
        name="Busy Electrician",
        service_type="electrician",
        pro_data={"skills": ["electrical"], "available": True},
    )
    active_job = MaintenanceRequest(
        property_id=seeded_data["prop_a"].id,
        raised_by=seeded_data["tenant_a"].id,
        title="Existing electrical job",
        priority="normal",
        service_type="electrician",
        status="in_progress",
        assigned_to=busy_elec.id,
    )
    # Declined electrician
    declined_elec = _create_provider(
        db_session,
        email="declinedelec@example.com",
        name="Declined Electrician",
        service_type="electrician",
        pro_data={"skills": ["electrical"], "available": True},
    )

    urgent_booking = MaintenanceRequest(
        property_id=seeded_data["prop_a"].id,
        raised_by=seeded_data["tenant_a"].id,
        title="Switch faulty",
        priority="urgent",
        service_type="electrician",
        status="open",
    )
    critical_booking = MaintenanceRequest(
        property_id=seeded_data["prop_a"].id,
        raised_by=seeded_data["tenant_a"].id,
        title="Water leaking onto live socket",
        priority="urgent",
        service_type="electrician",
        status="open",
    )
    db_session.add_all([active_job, urgent_booking, critical_booking])
    db_session.flush()

    # Record declined_elec as having declined urgent_booking and critical_booking
    declined_profile = db_session.get(ProProfile, declined_elec.id)
    declined_profile.data = {
        "skills": ["electrical"],
        "available": True,
        "declined": [urgent_booking.id, critical_booking.id],
    }

    db_session.add(
        JobExtra(
            booking_id=critical_booking.id,
            data={
                "ai_triage": {
                    "tier": "Tier 1 - Critical",
                    "complaint_analysis": ComplaintAnalysis(
                        issue_type="electrical",
                        severity="critical",
                        required_skill="electrician",
                        safety_risk=True,
                        confidence=0.96,
                        recommended_action="Shut off main breaker immediately.",
                    ).model_dump(),
                    "emergency_assessment": EmergencyAssessment(
                        is_emergency=True,
                        emergency_type="water_near_electrical_hazard",
                        severity="critical",
                        immediate_safety_guidance="Move away and call emergency services.",
                        escalation_required=True,
                        confidence=0.96,
                    ).model_dump(),
                }
            },
        )
    )
    db_session.commit()

    # Urgent (non-Tier 1): busy_elec IS eligible (declined & unavailable are excluded)
    resp_urgent = client.post(
        f"/api/ai/recommend-technicians/{urgent_booking.id}",
        headers=_auth(admin_token),
    )
    assert resp_urgent.status_code == 200
    assert [r["technician_id"] for r in resp_urgent.json()["recommendations"]] == [busy_elec.id]
    assert resp_urgent.json()["recommendations"][0]["availability"] == "busy"

    # Tier 1 Critical: busy_elec MUST be excluded by match_technicians -> empty list, no_eligible_technician=True
    resp_critical = client.post(
        f"/api/ai/recommend-technicians/{critical_booking.id}",
        headers=_auth(admin_token),
    )
    assert resp_critical.status_code == 200
    body_critical = resp_critical.json()
    assert body_critical["tier"] == "Tier 1 - Critical"
    assert body_critical["recommendation_count"] == 0
    assert body_critical["no_eligible_technician"] is True
    assert body_critical["recommendations"] == []


def test_rbac_owner_staff_tenant_provider_and_404(client, db_session, seeded_data):
    """Test 12, 13, 14: RBAC isolation across owned property, unowned property, NULL property, tenant/provider, 404."""
    _, super_token = _create_staff_user(db_session, email="super@example.com", role=Role.super_admin)
    mgr, mgr_token = _create_staff_user(db_session, email="mgr_rbac@example.com", role=Role.manager)
    seeded_data["prop_a"].manager_id = mgr.id

    booking_prop_a = MaintenanceRequest(
        property_id=seeded_data["prop_a"].id,
        raised_by=seeded_data["tenant_a"].id,
        title="Prop A plumbing",
        service_type="plumber",
        status="open",
    )
    booking_prop_b = MaintenanceRequest(
        property_id=seeded_data["prop_b"].id,
        raised_by=seeded_data["tenant_b"].id,
        title="Prop B plumbing",
        service_type="plumber",
        status="open",
    )
    booking_unlinked = MaintenanceRequest(
        property_id=None,
        raised_by=seeded_data["tenant_a"].id,
        title="Unlinked plumbing",
        service_type="plumber",
        address="No prop address",
        status="open",
    )
    db_session.add_all([booking_prop_a, booking_prop_b, booking_unlinked])
    db_session.commit()

    # Unknown booking -> 404
    assert (
        client.post("/api/ai/recommend-technicians/99999", headers=_auth(super_token)).status_code
        == 404
    )

    # Tenant & Provider -> 403
    assert (
        client.post(
            f"/api/ai/recommend-technicians/{booking_prop_a.id}",
            headers=_auth(seeded_data["tokens"]["tenant_a"]),
        ).status_code
        == 403
    )
    assert (
        client.post(
            f"/api/ai/recommend-technicians/{booking_prop_a.id}",
            headers=_auth(seeded_data["tokens"]["provider"]),
        ).status_code
        == 403
    )

    # Owner A allowed on prop_a, denied on prop_b, denied on unlinked (property_id=None)
    assert (
        client.post(
            f"/api/ai/recommend-technicians/{booking_prop_a.id}",
            headers=_auth(seeded_data["tokens"]["owner_a"]),
        ).status_code
        == 200
    )
    assert (
        client.post(
            f"/api/ai/recommend-technicians/{booking_prop_b.id}",
            headers=_auth(seeded_data["tokens"]["owner_a"]),
        ).status_code
        == 403
    )
    assert (
        client.post(
            f"/api/ai/recommend-technicians/{booking_unlinked.id}",
            headers=_auth(seeded_data["tokens"]["owner_a"]),
        ).status_code
        == 403
    )

    # Manager allowed on assigned prop_a, denied on unlinked (property_id=None) and unmanaged prop_b
    assert (
        client.post(
            f"/api/ai/recommend-technicians/{booking_prop_a.id}",
            headers=_auth(mgr_token),
        ).status_code
        == 200
    )
    assert (
        client.post(
            f"/api/ai/recommend-technicians/{booking_unlinked.id}",
            headers=_auth(mgr_token),
        ).status_code
        == 403
    )
    assert (
        client.post(
            f"/api/ai/recommend-technicians/{booking_prop_b.id}",
            headers=_auth(mgr_token),
        ).status_code
        == 403
    )

    # Super admin allowed everywhere
    assert (
        client.post(
            f"/api/ai/recommend-technicians/{booking_prop_b.id}",
            headers=_auth(super_token),
        ).status_code
        == 200
    )


def test_unlinked_booking_idor_rejected_before_ai_recommendation(
    client, db_session, seeded_data, monkeypatch
):
    """Manager & Owner receive 403 on property_id=None bookings before AI recommendation or JobExtra mutation."""
    import app.services.ai_technician_service as tech_svc

    mgr, mgr_token = _create_staff_user(db_session, email="mgr_idor@example.com", role=Role.manager)
    seeded_data["prop_a"].manager_id = mgr.id

    unlinked = MaintenanceRequest(
        property_id=None,
        raised_by=seeded_data["tenant_a"].id,
        title="Unlinked leak",
        service_type="plumber",
        address="No property",
        status="open",
    )
    linked = MaintenanceRequest(
        property_id=seeded_data["prop_a"].id,
        raised_by=seeded_data["tenant_a"].id,
        title="Linked leak",
        service_type="plumber",
        status="open",
    )
    db_session.add_all([unlinked, linked])
    db_session.flush()
    db_session.add(JobExtra(booking_id=unlinked.id, data={"custom_marker": "untouched"}))
    db_session.commit()

    calls = {"count": 0}
    real_match = tech_svc.match_technicians

    def _tracked_match(*args, **kwargs):
        calls["count"] += 1
        return real_match(*args, **kwargs)

    monkeypatch.setattr(tech_svc, "match_technicians", _tracked_match)

    # Manager and Owner denied BEFORE AI matching runs
    for tok in (mgr_token, seeded_data["tokens"]["owner_a"]):
        resp = client.post(
            f"/api/ai/recommend-technicians/{unlinked.id}",
            headers=_auth(tok),
            json={},
        )
        assert resp.status_code == 403
    assert calls["count"] == 0

    extra_after = db_session.get(JobExtra, unlinked.id)
    assert extra_after is not None
    assert extra_after.data == {"custom_marker": "untouched"}

    # Legitimate linked booking succeeds and invokes match_technicians
    ok_resp = client.post(
        f"/api/ai/recommend-technicians/{linked.id}",
        headers=_auth(mgr_token),
        json={},
    )
    assert ok_resp.status_code == 200
    assert calls["count"] == 1


def test_triage_then_recommend_then_manual_assign_and_swagger_regression(
    client, db_session, seeded_data, monkeypatch
):
    """Test 15: End-to-end mocked triage -> technician recommendation -> manual PUT /assign remains intact."""
    import agents.complaint_agent as ca
    import agents.emergency_agent as ea

    class _FakeLLM:
        def __init__(self, payload):
            self._payload = payload

        def with_structured_output(self, _schema):
            return self

        def invoke(self, _messages):
            return self._payload

    monkeypatch.setattr(
        ca,
        "_create_groq_llm",
        lambda: _FakeLLM(
            ComplaintAnalysis(
                issue_type="plumbing",
                severity="urgent",
                required_skill="plumber",
                safety_risk=False,
                confidence=0.92,
                recommended_action="Dispatch a plumber.",
            )
        ),
    )
    monkeypatch.setattr(
        ea,
        "_create_groq_llm",
        lambda: _FakeLLM(
            EmergencyAssessment(
                is_emergency=False,
                emergency_type=None,
                severity="urgent",
                immediate_safety_guidance="Shut off the isolation valve.",
                escalation_required=False,
                confidence=0.90,
            )
        ),
    )

    _, admin_token = _create_staff_user(db_session, email="admin_e2e@example.com", role=Role.admin)

    # 1. Tenant creates triaged booking via existing POST /api/ai/triage
    triage_resp = client.post(
        "/api/ai/triage",
        headers=_auth(seeded_data["tokens"]["tenant_a"]),
        json={
            "property_id": seeded_data["prop_a"].id,
            "unit_id": seeded_data["unit_a"].id,
            "complaint_text": "Kitchen sink pipe is leaking continuously.",
        },
    )
    assert triage_resp.status_code == 200
    booking_id = triage_resp.json()["booking_id"]

    # 2. Staff requests AI technician recommendation (does not assign)
    rec_resp = client.post(
        f"/api/ai/recommend-technicians/{booking_id}",
        headers=_auth(admin_token),
    )
    assert rec_resp.status_code == 200
    rec_body = rec_resp.json()
    assert rec_body["triage_source"] == "ai_triage"
    assert rec_body["recommendation_count"] == 1
    recommended_tech_id = rec_body["recommendations"][0]["technician_id"]
    assert recommended_tech_id == seeded_data["provider"].id

    # 3. Direct staff PUT /assign BEFORE tenant approval & tech acceptance is blocked (409)
    bypass_resp = client.put(
        f"/api/maintenance/{booking_id}/assign",
        params={"provider_id": recommended_tech_id},
        headers=_auth(admin_token),
    )
    assert bypass_resp.status_code == 409

    # Complete Tier 2 workflow (tenant approval + offered technician accept) -> legitimate assignment
    t_app = client.post(
        f"/api/ai/bookings/{booking_id}/tenant-approval",
        headers=_auth(seeded_data["tokens"]["tenant_a"]),
        json={"decision": "approved"},
    )
    assert t_app.status_code == 200
    offer_acc = client.post(
        f"/api/ai/bookings/{booking_id}/offer/respond",
        headers=_auth(seeded_data["tokens"]["provider"]),
        json={"decision": "accept"},
    )
    assert offer_acc.status_code == 200
    assert offer_acc.json()["assigned_to"] == recommended_tech_id
    assert offer_acc.json()["booking_status"] == "assigned"

    # Manual PUT /assign remains intact for legacy non-workflow bookings
    legacy_booking = MaintenanceRequest(
        raised_by=seeded_data["tenant_a"].id,
        property_id=seeded_data["prop_a"].id,
        service_type="plumbing",
        title="Legacy manual booking",
        address="100 Main St",
        status="open",
        priority="normal",
    )
    db_session.add(legacy_booking)
    db_session.commit()
    db_session.refresh(legacy_booking)
    assign_resp = client.put(
        f"/api/maintenance/{legacy_booking.id}/assign",
        params={"provider_id": recommended_tech_id},
        headers=_auth(admin_token),
    )
    assert assign_resp.status_code == 200
    assert assign_resp.json()["assigned_to"] == recommended_tech_id
    assert assign_resp.json()["status"] == "assigned"

    # 4. Swagger exposes new endpoint alongside existing triage
    openapi = client.get("/openapi.json")
    assert openapi.status_code == 200
    paths = openapi.json()["paths"]
    assert "/api/ai/triage" in paths
    assert "/api/ai/recommend-technicians/{booking_id}" in paths
    assert "post" in paths["/api/ai/recommend-technicians/{booking_id}"]
