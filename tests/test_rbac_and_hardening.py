"""Isolated SQLite tests for Phase 1 Database & RBAC hardening."""

from datetime import date, timedelta

from app.config import settings
from app.models import Lease, MaintenanceRequest, Payment, Property, PropertyStatus, Role, Unit, User
from app.owner_manager_models import ManagerAssignment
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


def test_post_properties_prevents_manager_ownership_and_assignment_injection(
    client, db_session, seeded_data
):
    """Issue A: Managers cannot create properties; Owner/Admin creation validates referenced users."""
    owner_b, owner_b_tok = _make_user(
        db_session, email="owner_b_post@example.com", role=Role.owner, name="Owner B"
    )
    mgr_1, mgr_1_tok = _make_user(
        db_session, email="mgr1_post@example.com", role=Role.manager, name="Manager 1"
    )
    mgr_2, _ = _make_user(
        db_session, email="mgr2_post@example.com", role=Role.manager, name="Manager 2"
    )
    _, admin_tok = _make_user(
        db_session, email="admin_post@example.com", role=Role.admin, name="Admin Post"
    )
    initial_count = db_session.query(Property).count()

    base_payload = {
        "title": "Injected Tower",
        "property_type": "apartment",
        "area": "Downtown",
    }

    # Manager rejected when passing another Owner's ID, another Manager's ID, or omitting owner_id
    for attempt in (
        {**base_payload, "owner_id": owner_b.id, "manager_id": mgr_1.id},
        {**base_payload, "owner_id": seeded_data["owner_a"].id, "manager_id": mgr_2.id},
        {**base_payload},
    ):
        resp = client.post("/api/properties", headers=_auth(mgr_1_tok), json=attempt)
        assert resp.status_code == 403
    assert db_session.query(Property).count() == initial_count

    # Owner cannot spoof another owner_id
    spoof = client.post(
        "/api/properties",
        headers=_auth(seeded_data["tokens"]["owner_a"]),
        json={**base_payload, "owner_id": owner_b.id},
    )
    assert spoof.status_code == 403
    assert db_session.query(Property).count() == initial_count

    # Invalid / nonexistent / wrong-role owner_id or manager_id rejected cleanly
    for bad_payload in (
        {**base_payload, "owner_id": 999999},
        {**base_payload, "owner_id": seeded_data["tenant_a"].id},
        {**base_payload, "owner_id": owner_b.id, "manager_id": 999999},
        {**base_payload, "owner_id": owner_b.id, "manager_id": seeded_data["provider"].id},
    ):
        bad = client.post("/api/properties", headers=_auth(admin_tok), json=bad_payload)
        assert bad.status_code == 400
    assert db_session.query(Property).count() == initial_count

    # Authorized Owner creation forces owner_id=user.id and syncs active ManagerAssignment
    owner_ok = client.post(
        "/api/properties",
        headers=_auth(owner_b_tok),
        json={**base_payload, "title": "Owner Villa", "manager_id": mgr_1.id},
    )
    assert owner_ok.status_code == 200
    owner_prop_id = owner_ok.json()["id"]
    assert owner_ok.json()["owner_id"] == owner_b.id
    assert owner_ok.json()["manager_id"] == mgr_1.id
    ma = (
        db_session.query(ManagerAssignment)
        .filter(ManagerAssignment.property_id == owner_prop_id, ManagerAssignment.status == "active")
        .first()
    )
    assert ma is not None and ma.manager_id == mgr_1.id

    # Authorized Admin creation with validated Owner + Manager succeeds
    admin_ok = client.post(
        "/api/properties",
        headers=_auth(admin_tok),
        json={**base_payload, "title": "Admin Complex", "owner_id": owner_b.id, "manager_id": mgr_2.id},
    )
    assert admin_ok.status_code == 200
    assert admin_ok.json()["owner_id"] == owner_b.id
    assert admin_ok.json()["manager_id"] == mgr_2.id


def test_put_properties_preserves_ownership_on_partial_update_and_blocks_manager_mutation(
    client, db_session, seeded_data
):
    """Issue B: PUT preserves omitted fields, blocks manager ownership/assignment changes, and syncs ManagerAssignment."""
    owner_b, _ = _make_user(
        db_session, email="owner_b_put@example.com", role=Role.owner, name="Owner B"
    )
    mgr_1, mgr_1_tok = _make_user(
        db_session, email="mgr1_put@example.com", role=Role.manager, name="Mgr 1"
    )
    mgr_2, mgr_2_tok = _make_user(
        db_session, email="mgr2_put@example.com", role=Role.manager, name="Mgr 2"
    )
    admin_u, admin_tok = _make_user(
        db_session, email="admin_put@example.com", role=Role.admin, name="Admin Put"
    )

    prop = seeded_data["prop_a"]
    prop.manager_id = mgr_1.id
    db_session.add(
        ManagerAssignment(
            owner_id=prop.owner_id,
            property_id=prop.id,
            manager_id=mgr_1.id,
            status="active",
            assigned_by_user_id=admin_u.id,
        )
    )
    db_session.commit()

    # Admin updates title only -> ownership & assignment & rent preserved
    r1 = client.put(
        f"/api/properties/{prop.id}",
        headers=_auth(admin_tok),
        json={"title": "Palm View Renamed"},
    )
    assert r1.status_code == 200
    assert r1.json()["title"] == "Palm View Renamed"
    assert r1.json()["owner_id"] == seeded_data["owner_a"].id
    assert r1.json()["manager_id"] == mgr_1.id
    assert r1.json()["rent_amount"] == 8000.0

    # Admin updates rent only -> ownership & assignment preserved
    r2 = client.put(
        f"/api/properties/{prop.id}",
        headers=_auth(admin_tok),
        json={"rent_amount": 9200},
    )
    assert r2.status_code == 200
    assert r2.json()["rent_amount"] == 9200.0
    assert r2.json()["owner_id"] == seeded_data["owner_a"].id
    assert r2.json()["manager_id"] == mgr_1.id

    # Manager updates allowed operational field omitting owner_id/manager_id -> succeeds cleanly
    r3 = client.put(
        f"/api/properties/{prop.id}",
        headers=_auth(mgr_1_tok),
        json={"area": "Dubai Marina"},
    )
    assert r3.status_code == 200
    assert r3.json()["area"] == "Dubai Marina"
    assert r3.json()["owner_id"] == seeded_data["owner_a"].id
    assert r3.json()["manager_id"] == mgr_1.id

    # Manager attempting to change owner_id or manager_id (including explicit null) -> 403
    for forbidden_patch in (
        {"owner_id": owner_b.id},
        {"owner_id": None},
        {"manager_id": mgr_2.id},
        {"manager_id": None},
    ):
        denied = client.put(
            f"/api/properties/{prop.id}",
            headers=_auth(mgr_1_tok),
            json=forbidden_patch,
        )
        assert denied.status_code == 403

    db_session.expire_all()
    prop_check = db_session.get(Property, prop.id)
    assert prop_check.owner_id == seeded_data["owner_a"].id
    assert prop_check.manager_id == mgr_1.id

    # Owner cannot clear/transfer ownership via PUT, but can reassign manager_id cleanly
    assert (
        client.put(
            f"/api/properties/{prop.id}",
            headers=_auth(seeded_data["tokens"]["owner_a"]),
            json={"owner_id": owner_b.id},
        ).status_code
        == 403
    )
    assert (
        client.put(
            f"/api/properties/{prop.id}",
            headers=_auth(seeded_data["tokens"]["owner_a"]),
            json={"owner_id": None},
        ).status_code
        == 403
    )

    reassigned = client.put(
        f"/api/properties/{prop.id}",
        headers=_auth(seeded_data["tokens"]["owner_a"]),
        json={"manager_id": mgr_2.id},
    )
    assert reassigned.status_code == 200
    assert reassigned.json()["manager_id"] == mgr_2.id

    # ManagerAssignment history archived mgr_1 ('ended') and activated mgr_2 ('active')
    assignments = (
        db_session.query(ManagerAssignment)
        .filter(ManagerAssignment.property_id == prop.id)
        .all()
    )
    assert {a.manager_id: a.status for a in assignments} == {mgr_1.id: "ended", mgr_2.id: "active"}
    assert client.get(f"/api/properties/{prop.id}", headers=_auth(mgr_1_tok)).status_code == 404
    assert client.put(f"/api/properties/{prop.id}", headers=_auth(mgr_1_tok), json={"area": "JVC"}).status_code == 403
    assert client.get(f"/api/v1/properties/{prop.id}", headers=_auth(mgr_1_tok)).status_code == 403
    assert client.get(f"/api/properties/{prop.id}", headers=_auth(mgr_2_tok)).status_code == 200

    # Explicit null manager_id by Owner unassigns manager and ends active ManagerAssignment
    unassigned = client.put(
        f"/api/properties/{prop.id}",
        headers=_auth(seeded_data["tokens"]["owner_a"]),
        json={"manager_id": None},
    )
    assert unassigned.status_code == 200
    assert unassigned.json()["manager_id"] is None
    assert client.get(f"/api/properties/{prop.id}", headers=_auth(mgr_2_tok)).status_code == 404
    assert client.put(f"/api/properties/{prop.id}", headers=_auth(mgr_2_tok), json={"area": "JVC"}).status_code == 403


def test_get_users_manager_active_lease_scoping_and_role_preservation(
    client, db_session, seeded_data
):
    """Issue C: GET /api/users exposes only active-lease tenants for manager's assigned properties."""
    owner_b, _ = _make_user(
        db_session, email="owner_b_users@example.com", role=Role.owner, name="Owner B"
    )
    mgr_1, mgr_1_tok = _make_user(
        db_session, email="mgr1_users@example.com", role=Role.manager, name="Mgr 1"
    )
    mgr_2, mgr_2_tok = _make_user(
        db_session, email="mgr2_users@example.com", role=Role.manager, name="Mgr 2"
    )
    former_tenant, _ = _make_user(
        db_session, email="former_tenant@example.com", role=Role.tenant, name="Former Tenant"
    )
    admin_u, admin_tok = _make_user(
        db_session, email="admin_users@example.com", role=Role.admin, name="Admin Users"
    )

    seeded_data["prop_a"].manager_id = mgr_1.id
    seeded_data["prop_b"].owner_id = owner_b.id
    seeded_data["prop_b"].manager_id = mgr_2.id

    # Inactive/expired lease for former_tenant on mgr_1's prop_a must NOT be visible to mgr_1
    inactive_lease = Lease(
        unit_id=seeded_data["unit_a"].id,
        tenant_id=former_tenant.id,
        start_date=date.today() - timedelta(days=400),
        end_date=date.today() - timedelta(days=35),
        rent_amount=7500,
        is_active=False,
    )
    db_session.add(inactive_lease)
    db_session.commit()

    # mgr_1 sees active tenant_a, owner_a, self, and active provider; NOT former_tenant, tenant_b, owner_b, mgr_2
    r1 = client.get("/api/users", headers=_auth(mgr_1_tok))
    assert r1.status_code == 200
    ids_1 = {u["id"] for u in r1.json()}
    assert seeded_data["tenant_a"].id in ids_1
    assert seeded_data["owner_a"].id in ids_1
    assert mgr_1.id in ids_1
    assert seeded_data["provider"].id in ids_1
    assert former_tenant.id not in ids_1
    assert seeded_data["tenant_b"].id not in ids_1
    assert owner_b.id not in ids_1
    assert mgr_2.id not in ids_1

    # mgr_2 sees tenant_b and owner_b, never tenant_a or former_tenant
    r2 = client.get("/api/users", headers=_auth(mgr_2_tok))
    assert r2.status_code == 200
    ids_2 = {u["id"] for u in r2.json()}
    assert seeded_data["tenant_b"].id in ids_2
    assert owner_b.id in ids_2
    assert seeded_data["tenant_a"].id not in ids_2
    assert former_tenant.id not in ids_2

    # Ending mgr_1 assignment revokes visibility immediately
    db_session.add(
        ManagerAssignment(
            owner_id=seeded_data["owner_a"].id,
            property_id=seeded_data["prop_a"].id,
            manager_id=mgr_1.id,
            status="ended",
            assigned_by_user_id=admin_u.id,
        )
    )
    seeded_data["prop_a"].manager_id = None
    db_session.commit()
    r1_revoked = client.get("/api/users", headers=_auth(mgr_1_tok))
    assert r1_revoked.status_code == 200
    revoked_ids = {u["id"] for u in r1_revoked.json()}
    assert seeded_data["tenant_a"].id not in revoked_ids
    assert seeded_data["owner_a"].id not in revoked_ids

    # Owner, Tenant, Technician remain forbidden (403); Admin sees all including former_tenant
    for tok in (
        seeded_data["tokens"]["owner_a"],
        seeded_data["tokens"]["tenant_a"],
        seeded_data["tokens"]["provider"],
    ):
        assert client.get("/api/users", headers=_auth(tok)).status_code == 403

    admin_users = client.get("/api/users", headers=_auth(admin_tok))
    assert admin_users.status_code == 200
    admin_ids = {u["id"] for u in admin_users.json()}
    assert {
        seeded_data["tenant_a"].id,
        seeded_data["tenant_b"].id,
        former_tenant.id,
        owner_b.id,
    }.issubset(admin_ids)
