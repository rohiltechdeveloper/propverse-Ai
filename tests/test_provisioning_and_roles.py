"""Isolated tests for Super Admin bootstrap, 5-role verification, controlled test data, and DB integrity."""

import jwt
import pytest

from app.config import settings
from app.models import (
    Lease,
    MaintenanceRequest,
    Payment,
    Property,
    Role,
    Unit,
    User,
)
from app.pro_models import JobExtra
from app.security import verify_password
from schemas.complaint_schema import ComplaintAnalysis
from schemas.emergency_schema import EmergencyAssessment
from scripts.seed_controlled_test_data import (
    ENV_TEST_PASSWORD,
    seed_controlled_test_data,
)
from scripts.verify_db_integrity import verify_database_integrity
import seed_admin


def _auth(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}


class TestSuperAdminBootstrap:
    """Tests for safe, idempotent seed_admin.bootstrap_super_admin()."""

    def test_bootstrap_creates_super_admin_from_env_and_is_idempotent(
        self, db_session, monkeypatch
    ) -> None:
        monkeypatch.setenv(seed_admin.ENV_EMAIL, "super.boot@example.com")
        monkeypatch.setenv(seed_admin.ENV_PASSWORD, "SuperPass123!")
        monkeypatch.setenv(seed_admin.ENV_NAME, "Bootstrap Super")

        first = seed_admin.bootstrap_super_admin(db_session)
        assert first.created is True
        assert first.status == "created"
        assert first.role == "super_admin"
        assert first.email == "super.boot@example.com"

        user = db_session.get(User, first.user_id)
        assert user is not None
        assert user.role == Role.super_admin
        assert user.is_active is True
        # Plaintext password must never be stored directly
        assert user.password_hash != "SuperPass123!"
        assert verify_password("SuperPass123!", user.password_hash)

        # Second run with same credentials must NOT create a duplicate
        second = seed_admin.bootstrap_super_admin(db_session)
        assert second.created is False
        assert second.status == "already_exists"
        assert second.user_id == first.user_id
        assert (
            db_session.query(User).filter(User.role == Role.super_admin).count() == 1
        )

        # Even if invoked again with another email once super_admin exists, no second super_admin is added
        third = seed_admin.bootstrap_super_admin(
            db_session,
            email="other.super@example.com",
            password="AnotherPass123!",
        )
        assert third.created is False
        assert third.status == "already_exists"
        assert (
            db_session.query(User).filter(User.role == Role.super_admin).count() == 1
        )

    def test_bootstrap_never_promotes_existing_tenant_or_provider(
        self, db_session, seeded_data
    ) -> None:
        existing_tenant = seeded_data["tenant_a"]
        with pytest.raises(ValueError, match="already exists with role 'tenant'"):
            seed_admin.bootstrap_super_admin(
                db_session,
                email=existing_tenant.email,
                password="NewPassword123!",
            )

        db_session.refresh(existing_tenant)
        assert existing_tenant.role == Role.tenant

    def test_bootstrap_validates_email_and_password_length(self, db_session) -> None:
        with pytest.raises(ValueError, match="valid email"):
            seed_admin.bootstrap_super_admin(
                db_session, email="invalid-email", password="ValidPassword123"
            )
        with pytest.raises(ValueError, match="at least 6"):
            seed_admin.bootstrap_super_admin(
                db_session, email="valid.super@example.com", password="123"
            )


class TestRoleMappingsAndSuperAdminAuth:
    """Tests verifying active 5 application roles, legacy enum compatibility, JWT claims, and RBAC."""

    def test_role_enum_contains_five_application_roles_plus_admin_and_agent(self) -> None:
        from app.owner_manager_deps import CANONICAL_TO_LEGACY_ROLE

        active_app_roles = {
            "tenant",  # buyer / tenant (`user`)
            "service_provider",
            "owner",
            "manager",
            "broker",
        }
        legacy_compat_roles = {"super_admin", "admin", "agent"}
        assert CANONICAL_TO_LEGACY_ROLE["user"] == Role.tenant
        assert active_app_roles.issubset({r.value for r in Role})
        assert {r.value for r in Role} == active_app_roles | legacy_compat_roles

    def test_super_admin_login_jwt_me_staff_access_and_rbac_boundaries(
        self, client, db_session, seeded_data
    ) -> None:
        seed_admin.bootstrap_super_admin(
            db_session,
            email="super.auth@example.com",
            password="AuthPass123!",
            name="Super Admin Auth",
        )

        # 1. Login contract unchanged
        login_resp = client.post(
            "/api/auth/login",
            json={"email": "super.auth@example.com", "password": "AuthPass123!"},
        )
        assert login_resp.status_code == 200
        login_body = login_resp.json()
        assert login_body["token_type"] == "bearer"
        assert login_body["user"]["role"] == "super_admin"
        assert "password_hash" not in login_body["user"]

        token = login_body["access_token"]
        decoded = jwt.decode(
            token, settings.SECRET_KEY, algorithms=[settings.ALGORITHM]
        )
        assert decoded["role"] == "super_admin"
        assert int(decoded["sub"]) == login_body["user"]["id"]

        # 2. /api/auth/me returns super_admin
        me_resp = client.get("/api/auth/me", headers=_auth(token))
        assert me_resp.status_code == 200
        assert me_resp.json()["role"] == "super_admin"

        # 3. Super Admin can access staff endpoints & create owner/manager users
        users_resp = client.get("/api/users", headers=_auth(token))
        assert users_resp.status_code == 200
        assert len(users_resp.json()) == 5

        mgr_resp = client.post(
            "/api/auth/create-user/manager",
            headers=_auth(token),
            json={
                "name": "Created Manager",
                "email": "created.mgr@example.com",
                "password": "MgrPass123!",
            },
        )
        assert mgr_resp.status_code == 200
        assert mgr_resp.json()["role"] == "manager"

        # 4. Tenant & service_provider restrictions remain strictly enforced
        assert (
            client.post(
                "/api/auth/create-user/owner",
                headers=_auth(seeded_data["tokens"]["tenant_a"]),
                json={
                    "name": "Blocked Owner",
                    "email": "blocked1@example.com",
                    "password": "Pass1234!",
                },
            ).status_code
            == 403
        )
        assert (
            client.post(
                "/api/auth/create-user/owner",
                headers=_auth(seeded_data["tokens"]["provider"]),
                json={
                    "name": "Blocked Owner 2",
                    "email": "blocked2@example.com",
                    "password": "Pass1234!",
                },
            ).status_code
            == 403
        )


class TestControlledTestDataAndIntegrity:
    """Tests for controlled test-data provisioning, FK integrity, and live test readiness."""

    def test_controlled_test_data_seeding_valid_fks_and_idempotency(
        self, db_session, seeded_data, monkeypatch
    ) -> None:
        monkeypatch.setenv(ENV_TEST_PASSWORD, "ControlledTest123!")

        res1 = seed_controlled_test_data(db_session)
        assert res1.created_counts == {
            "users": 3,
            "properties": 1,
            "units": 2,
            "leases": 1,
            "payments": 1,
        }

        # Verify Foreign Key chain integrity across Owner -> Manager -> Property -> Unit -> Lease -> Payment
        prop = db_session.get(Property, res1.property_id)
        owner = db_session.get(User, res1.owner_id)
        manager = db_session.get(User, res1.manager_id)
        tenant = db_session.get(User, res1.tenant_id)
        lease = db_session.get(Lease, res1.lease_id)
        payment = db_session.get(Payment, res1.payment_id)

        assert prop is not None and owner is not None and manager is not None and tenant is not None
        assert owner.role == Role.owner and prop.owner_id == owner.id
        assert manager.role == Role.manager and prop.manager_id == manager.id
        assert lease is not None and lease.tenant_id == tenant.id and lease.is_active is True
        unit = db_session.get(Unit, lease.unit_id)
        assert unit is not None and unit.property_id == prop.id
        assert payment is not None and payment.lease_id == lease.id

        # Existing seeded users must remain completely untouched
        db_session.refresh(seeded_data["tenant_a"])
        db_session.refresh(seeded_data["provider"])
        assert seeded_data["tenant_a"].role == Role.tenant
        assert seeded_data["provider"].role == Role.service_provider

        # Second run must be idempotent (0 created)
        res2 = seed_controlled_test_data(db_session)
        assert res2.created_counts == {
            "users": 0,
            "properties": 0,
            "units": 0,
            "leases": 0,
            "payments": 0,
        }
        assert res2.property_id == res1.property_id

        # Verify integrity checker sees zero FK errors and accurately reports fixture prop_b's missing owner
        report = verify_database_integrity(db_session)
        assert report["strict_fk_integrity_ok"] is True
        assert report["findings"]["properties_missing_owner"] == [seeded_data["prop_b"].id]

    def test_verify_db_integrity_reports_unlinked_booking_without_mutating(
        self, db_session, seeded_data
    ) -> None:
        unlinked = MaintenanceRequest(
            property_id=None,
            raised_by=seeded_data["tenant_a"].id,
            title="Unlinked sink drip",
            priority="normal",
            service_type="plumber",
            address="No property address",
            status="open",
        )
        db_session.add(unlinked)
        db_session.commit()

        report = verify_database_integrity(db_session)
        assert unlinked.id in report["findings"]["bookings_null_property_id"]
        assert unlinked.id in report["findings"]["bookings_without_job_extra"]
        assert seeded_data["provider"].id in report["findings"]["providers_without_pro_profile"]

        # Read-only guarantee: verify_database_integrity did not alter unlinked booking
        db_session.refresh(unlinked)
        assert unlinked.property_id is None
        assert db_session.get(JobExtra, unlinked.id) is None

    def test_super_admin_recommend_technicians_preserves_booking_and_job_extra(
        self, client, db_session, seeded_data
    ) -> None:
        seed_admin.bootstrap_super_admin(
            db_session,
            email="super.rec@example.com",
            password="RecPass123!",
        )
        login_resp = client.post(
            "/api/auth/login",
            json={"email": "super.rec@example.com", "password": "RecPass123!"},
        )
        super_token = login_resp.json()["access_token"]

        booking = MaintenanceRequest(
            property_id=seeded_data["prop_a"].id,
            raised_by=seeded_data["tenant_a"].id,
            title="Pipe drip",
            priority="urgent",
            service_type="plumber",
            status="open",
        )
        db_session.add(booking)
        db_session.flush()

        existing_extra = {
            "ai_triage": {
                "processing_status": "completed",
                "tier": "Tier 2 - Urgent",
                "complaint_analysis": ComplaintAnalysis(
                    issue_type="plumbing",
                    severity="urgent",
                    required_skill="plumber",
                    safety_risk=False,
                    confidence=0.90,
                    recommended_action="Send plumber.",
                ).model_dump(),
                "emergency_assessment": EmergencyAssessment(
                    is_emergency=False,
                    emergency_type=None,
                    severity="urgent",
                    immediate_safety_guidance="Shut off valve.",
                    escalation_required=False,
                    confidence=0.90,
                ).model_dump(),
            },
            "payment_status": "pending",
            "custom_tag": "preserve_me",
        }
        db_session.add(JobExtra(booking_id=booking.id, data=existing_extra))
        db_session.commit()

        # Tenant and service_provider remain blocked
        assert (
            client.post(
                f"/api/ai/recommend-technicians/{booking.id}",
                headers=_auth(seeded_data["tokens"]["tenant_a"]),
            ).status_code
            == 403
        )
        assert (
            client.post(
                f"/api/ai/recommend-technicians/{booking.id}",
                headers=_auth(seeded_data["tokens"]["provider"]),
            ).status_code
            == 403
        )

        # Super Admin succeeds without auto-assigning and preserves existing JobExtra data
        rec_resp = client.post(
            f"/api/ai/recommend-technicians/{booking.id}",
            headers=_auth(super_token),
        )
        assert rec_resp.status_code == 200
        body = rec_resp.json()
        assert body["recommendation_count"] == 1
        assert body["recommendations"][0]["technician_id"] == seeded_data["provider"].id

        db_session.refresh(booking)
        assert booking.assigned_to is None
        assert booking.status == "open"

        extra_after = db_session.get(JobExtra, booking.id)
        assert extra_after.data["ai_triage"] == existing_extra["ai_triage"]
        assert extra_after.data["payment_status"] == "pending"
        assert extra_after.data["custom_tag"] == "preserve_me"
        assert "technician_recommendations" in extra_after.data
