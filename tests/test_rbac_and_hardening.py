"""Isolated SQLite tests for Phase 1 Database & RBAC hardening."""

from datetime import date, timedelta

from app.config import settings
from app.models import Lease, MaintenanceRequest, Payment, PropertyStatus, Role, Unit, User
from app.pro_models import ProProfile
from app.security import create_token, hash_password


def _auth(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}


def _make_user(
    db_session,
    *,
    email: str,
    role: Role,
    name: str = "User",
    service_type: str | None = None,
) -> tuple[User, str]:
    user = User(
        name=name,
        email=email,
        phone="1234567890",
        password_hash=hash_password("pass1234"),
        role=role,
        service_type=service_type,
        is_active=True,
    )
    db_session.add(user)
    db_session.commit()
    db_session.refresh(user)
    return user, create_token(user.id, user.role.value)


def test_tenant_property_access_in_maintenance_creation(client, seeded_data):
    """Tenant can book on leased property_a but is rejected (403) on property_b."""
    ok_resp = client.post(
        "/api/maintenance",
        headers=_auth(seeded_data["tokens"]["tenant_a"]),
        json={
            "property_id": seeded_data["prop_a"].id,
            "title": "Sink leak",
            "service_type": "plumber",
            "priority": "normal",
        },
    )
    assert ok_resp.status_code == 200
    assert ok_resp.json()["property_id"] == seeded_data["prop_a"].id

    denied_resp = client.post(
        "/api/maintenance",
        headers=_auth(seeded_data["tokens"]["tenant_a"]),
        json={
            "property_id": seeded_data["prop_b"].id,
            "title": "Foreign property leak",
            "service_type": "plumber",
            "priority": "normal",
        },
    )
    assert denied_resp.status_code == 403

    # Providers cannot create customer bookings on /api/services/bookings
    prov_booking = client.post(
        "/api/services/bookings",
        headers=_auth(seeded_data["tokens"]["provider"]),
        json={
            "service_type": "plumbing",
            "title": "Fake booking",
            "address": "123 Street",
        },
    )
    assert prov_booking.status_code == 403


def test_owner_unit_and_manager_property_booking_scoping(client, db_session, seeded_data):
    """Owner is scoped to owned properties; manager is scoped to assigned properties across routes."""
    owner_b, owner_b_tok = _make_user(db_session, email="ownerb@example.com", role=Role.owner, name="Owner B")
    mgr, mgr_tok = _make_user(db_session, email="mgr@example.com", role=Role.manager, name="Mgr 1")
    seeded_data["prop_b"].owner_id = owner_b.id
    seeded_data["prop_a"].manager_id = mgr.id

    m_a = MaintenanceRequest(
        property_id=seeded_data["prop_a"].id,
        raised_by=seeded_data["tenant_a"].id,
        title="Managed booking",
        service_type="plumber",
        status="open",
    )
    m_b = MaintenanceRequest(
        property_id=seeded_data["prop_b"].id,
        raised_by=seeded_data["tenant_b"].id,
        title="Unmanaged booking",
        service_type="plumber",
        status="open",
    )
    db_session.add_all([m_a, m_b])
    db_session.commit()

    # Owner A: allowed on prop_a units, forbidden on prop_b units
    assert (
        client.get(
            f"/api/properties/{seeded_data['prop_a'].id}/units",
            headers=_auth(seeded_data["tokens"]["owner_a"]),
        ).status_code
        == 200
    )
    assert (
        client.get(
            f"/api/properties/{seeded_data['prop_b'].id}/units",
            headers=_auth(seeded_data["tokens"]["owner_a"]),
        ).status_code
        == 403
    )

    # Manager: scoped on units, PUT property, GET/POST/assign/status maintenance, leases
    assert (
        client.get(
            f"/api/properties/{seeded_data['prop_a'].id}/units",
            headers=_auth(mgr_tok),
        ).status_code
        == 200
    )
    assert (
        client.get(
            f"/api/properties/{seeded_data['prop_b'].id}/units",
            headers=_auth(mgr_tok),
        ).status_code
        == 403
    )

    prop_payload = {
        "title": "Updated Prop",
        "property_type": "apartment",
        "area": "Marina",
        "bedrooms": 2,
        "rent_amount": 8500,
    }
    assert (
        client.put(
            f"/api/properties/{seeded_data['prop_a'].id}",
            headers=_auth(mgr_tok),
            json={**prop_payload, "manager_id": mgr.id, "owner_id": seeded_data["owner_a"].id},
        ).status_code
        == 200
    )
    assert (
        client.put(
            f"/api/properties/{seeded_data['prop_b'].id}",
            headers=_auth(mgr_tok),
            json=prop_payload,
        ).status_code
        == 403
    )

    # GET /api/maintenance returns only m_a for mgr
    mgr_bookings = client.get("/api/maintenance", headers=_auth(mgr_tok))
    assert mgr_bookings.status_code == 200
    assert [b["id"] for b in mgr_bookings.json()] == [m_a.id]

    # Manager cannot assign or update status on unmanaged prop_b booking
    assert (
        client.put(
            f"/api/maintenance/{m_b.id}/assign",
            params={"provider_id": seeded_data["provider"].id},
            headers=_auth(mgr_tok),
        ).status_code
        == 403
    )
    assert (
        client.put(
            f"/api/maintenance/{m_b.id}/status",
            params={"status": "cancelled"},
            headers=_auth(mgr_tok),
        ).status_code
        == 403
    )

    # Manager cannot list leases outside prop_a
    mgr_leases = client.get("/api/leases", headers=_auth(mgr_tok))
    assert mgr_leases.status_code == 200
    assert len(mgr_leases.json()) == 1
    assert mgr_leases.json()[0]["unit_id"] == seeded_data["unit_a"].id


def test_technician_self_registration_immediate_access_without_admin_kyc(client, db_session, seeded_data):
    """Newly registered technicians can access available jobs and accept/decline without Admin KYC approval."""
    # Register provider via /api/auth/register-provider with mixed app/db skill names (no Admin user needed)
    reg_resp = client.post(
        "/api/auth/register-provider",
        json={
            "name": "New Tech",
            "email": "newtech@example.com",
            "password": "TechPass123",
            "service_type": "plumbing,ac_repair",
        },
    )
    assert reg_resp.status_code == 200
    tech_tok = reg_resp.json()["access_token"]
    assert reg_resp.json()["user"]["service_type"] == "plumber,ac_technician"

    me_before = client.get("/api/services/technician/me", headers=_auth(tech_tok)).json()
    assert me_before["available"] is True
    assert me_before["complete"] is False

    # Create open matching booking before profile completion
    open_job = MaintenanceRequest(
        property_id=seeded_data["prop_a"].id,
        raised_by=seeded_data["tenant_a"].id,
        title="Sink clogged",
        service_type="plumber",
        status="open",
    )
    open_job2 = MaintenanceRequest(
        property_id=seeded_data["prop_a"].id,
        raised_by=seeded_data["tenant_a"].id,
        title="AC check",
        service_type="ac_technician",
        status="open",
    )
    db_session.add_all([open_job, open_job2])
    db_session.commit()

    # Immediately accessible via both /api/services/jobs/available and /api/jobs/available (no Admin needed)
    svc_avail = client.get("/api/services/jobs/available", headers=_auth(tech_tok)).json()
    ops_avail = client.get("/api/jobs/available", headers=_auth(tech_tok)).json()
    assert {j["id"] for j in svc_avail} == {open_job.id, open_job2.id}
    assert {j["id"] for j in ops_avail} == {open_job.id, open_job2.id}

    # Completing profile normalizes skills cleanly and preserves immediate job acceptance
    save_resp = client.put(
        "/api/services/technician/me",
        headers=_auth(tech_tok),
        json={"skills": ["plumbing", "ac_repair", "appliance"], "service_area": "Marina", "available": True},
    )
    assert save_resp.status_code == 200
    assert save_resp.json()["complete"] is True
    assert save_resp.json()["verification_status"] == "approved"
    assert save_resp.json()["skills"] == ["plumbing", "ac_repair", "appliance_repair"]

    accept_resp = client.post(
        f"/api/services/bookings/{open_job.id}/accept",
        headers=_auth(tech_tok),
        json={},
    )
    assert accept_resp.status_code == 200
    assert accept_resp.json()["status"] == "accepted"

    # Also test /api/services/technician/register -> login -> profile -> /api/jobs/{mid}/accept without Admin
    reg2 = client.post(
        "/api/services/technician/register",
        json={"name": "Tech Two", "email": "techtwo@example.com", "password": "Password123"},
    )
    assert reg2.status_code == 200
    login2 = client.post(
        "/api/auth/login",
        json={"email": "techtwo@example.com", "password": "Password123"},
    )
    assert login2.status_code == 200
    tok2 = login2.json()["access_token"]
    assert (
        client.put(
            "/api/services/technician/me",
            headers=_auth(tok2),
            json={"skills": ["ac_repair"], "available": True},
        ).status_code
        == 200
    )
    accept2 = client.put(f"/api/jobs/{open_job2.id}/accept", headers=_auth(tok2))
    assert accept2.status_code == 200
    assert accept2.json()["status"] == "assigned"


def test_decline_deduplication_and_job_state_transitions(client, db_session, seeded_data):
    """Duplicate declines deduplicate cleanly; invalid state reversals are rejected."""
    _, admin_tok = _make_user(db_session, email="admin_state@example.com", role=Role.admin)
    tech, tech_tok = _make_user(
        db_session,
        email="approvedtech@example.com",
        role=Role.service_provider,
        service_type="plumber",
    )
    db_session.add(
        ProProfile(
            user_id=tech.id,
            data={"complete": True, "available": True, "skills": ["plumbing"]},
        )
    )
    job = MaintenanceRequest(
        property_id=seeded_data["prop_a"].id,
        raised_by=seeded_data["tenant_a"].id,
        title="Tap fix",
        service_type="plumber",
        status="open",
    )
    db_session.add(job)
    db_session.commit()

    # Decline twice -> stored once
    assert client.post(f"/api/services/bookings/{job.id}/decline", headers=_auth(tech_tok), json={}).status_code == 200
    assert client.post(f"/api/services/bookings/{job.id}/decline", headers=_auth(tech_tok), json={}).status_code == 200
    prof = db_session.get(ProProfile, tech.id)
    assert prof.data["declined"] == [job.id]

    # Clear decline on a fresh job, accept, arrive, start, complete
    job2 = MaintenanceRequest(
        property_id=seeded_data["prop_a"].id,
        raised_by=seeded_data["tenant_a"].id,
        title="Pipe fix 2",
        service_type="plumber",
        status="open",
    )
    db_session.add(job2)
    db_session.commit()

    assert client.post(f"/api/services/bookings/{job2.id}/accept", headers=_auth(tech_tok), json={}).status_code == 200
    # Declining already-assigned job rejected
    assert client.post(f"/api/services/bookings/{job2.id}/decline", headers=_auth(tech_tok), json={}).status_code == 400
    assert client.post(f"/api/services/bookings/{job2.id}/arrived", headers=_auth(tech_tok), json={}).status_code == 200
    # Duplicate arrived rejected
    assert client.post(f"/api/services/bookings/{job2.id}/arrived", headers=_auth(tech_tok), json={}).status_code == 400
    assert client.post(f"/api/services/bookings/{job2.id}/start", headers=_auth(tech_tok), json={}).status_code == 200
    assert client.post(f"/api/services/bookings/{job2.id}/complete", headers=_auth(tech_tok), json={"price": 120}).status_code == 200

    # Completed job cannot revert to 'open' even by admin
    revert = client.put(
        f"/api/maintenance/{job2.id}/status",
        params={"status": "open"},
        headers=_auth(admin_tok),
    )
    assert revert.status_code == 400


def test_payments_get_is_strictly_read_only_and_reports_overdue(client, db_session, seeded_data):
    """GET /api/payments computes overdue dynamically without mutating database status."""
    lease = (
        db_session.query(Lease)
        .filter(Lease.tenant_id == seeded_data["tenant_a"].id)
        .first()
    )
    past_due = Payment(
        lease_id=lease.id,
        amount=8000,
        due_date=date.today() - timedelta(days=5),
        status="pending",
    )
    db_session.add(past_due)
    db_session.commit()
    pid = past_due.id

    resp = client.get(
        "/api/payments",
        params={"status": "overdue"},
        headers=_auth(seeded_data["tokens"]["tenant_a"]),
    )
    assert resp.status_code == 200
    assert len(resp.json()) == 1
    assert resp.json()[0]["id"] == pid
    assert resp.json()[0]["status"] == "overdue"

    # Database row MUST still be 'pending' (GET did not write to DB)
    db_session.expire_all()
    refreshed = db_session.get(Payment, pid)
    assert refreshed.status == "pending"


def test_cors_default_origins_are_explicit_not_wildcard():
    """Verify default CORS origins list excludes wildcard '*'."""
    assert "*" not in settings.cors_origins_list
    assert len(settings.cors_origins_list) >= 1
