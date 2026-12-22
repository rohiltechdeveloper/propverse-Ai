"""Explicitly invoked, idempotent controlled test-data provisioning script.

This script NEVER runs during application startup and NEVER deletes, resets,
or modifies existing users, properties, or bookings.

Usage (PowerShell, run only after explicit approval):
    $env:PROPVERSE_TEST_PASSWORD = "<your-test-password-min-6-chars>"
    .\\venv\\Scripts\\python.exe scripts\\seed_controlled_test_data.py
"""

from dataclasses import dataclass
from datetime import date, timedelta
import getpass
import os
import sys
from typing import Optional

from sqlalchemy.orm import Session

if str(os.getcwd()) not in sys.path:
    sys.path.insert(0, os.getcwd())

from app.database import SessionLocal  # noqa: E402
from app.models import (  # noqa: E402
    Lease,
    Payment,
    Property,
    PropertyStatus,
    Role,
    Unit,
    User,
)
from app.security import hash_password  # noqa: E402

ENV_TEST_PASSWORD = "PROPVERSE_TEST_PASSWORD"
ENV_OWNER_EMAIL = "PROPVERSE_TEST_OWNER_EMAIL"
ENV_MANAGER_EMAIL = "PROPVERSE_TEST_MANAGER_EMAIL"
ENV_TENANT_EMAIL = "PROPVERSE_TEST_TENANT_EMAIL"

DEFAULT_OWNER_EMAIL = "test.owner@example.com"
DEFAULT_MANAGER_EMAIL = "test.manager@example.com"
DEFAULT_TENANT_EMAIL = "test.tenant@example.com"
DEFAULT_PROPERTY_TITLE = "PropVerse Controlled Test Residence"


@dataclass(frozen=True)
class ControlledTestSeedResult:
    """Summary of created or reused controlled test entities (contains no secrets)."""

    owner_id: int
    manager_id: int
    tenant_id: int
    property_id: int
    unit_ids: list[int]
    lease_id: int
    payment_id: int
    created_counts: dict[str, int]


def _get_or_create_test_user(
    db: Session,
    *,
    email: str,
    name: str,
    role: Role,
    password: str,
) -> tuple[User, bool]:
    normalized = email.strip().lower()
    existing = db.query(User).filter(User.email == normalized).first()
    if existing is not None:
        if existing.role != role:
            raise ValueError(
                f"Test email '{normalized}' already exists with role '{existing.role.value}' "
                f"(expected '{role.value}'). Refusing to alter existing user."
            )
        return existing, False

    user = User(
        name=name,
        email=normalized,
        phone=None,
        password_hash=hash_password(password),
        role=role,
        service_type=None,
        is_active=True,
    )
    db.add(user)
    db.flush()
    return user, True


def seed_controlled_test_data(
    db: Session,
    *,
    test_password: Optional[str] = None,
    owner_email: Optional[str] = None,
    manager_email: Optional[str] = None,
    tenant_email: Optional[str] = None,
) -> ControlledTestSeedResult:
    """Idempotently provision an isolated set of Property/Unit/Lease/Payment test records."""
    resolved_pwd = test_password if test_password is not None else os.getenv(ENV_TEST_PASSWORD)
    if not isinstance(resolved_pwd, str) or len(resolved_pwd) < 6:
        raise ValueError(
            f"{ENV_TEST_PASSWORD} must be set with at least 6 characters (never hardcoded)."
        )

    owner_addr = (owner_email or os.getenv(ENV_OWNER_EMAIL) or DEFAULT_OWNER_EMAIL).strip().lower()
    mgr_addr = (manager_email or os.getenv(ENV_MANAGER_EMAIL) or DEFAULT_MANAGER_EMAIL).strip().lower()
    tenant_addr = (tenant_email or os.getenv(ENV_TENANT_EMAIL) or DEFAULT_TENANT_EMAIL).strip().lower()

    if len({owner_addr, mgr_addr, tenant_addr}) != 3:
        raise ValueError("Test owner, manager, and tenant email addresses must be distinct.")

    created = {
        "users": 0,
        "properties": 0,
        "units": 0,
        "leases": 0,
        "payments": 0,
    }

    owner, c_owner = _get_or_create_test_user(
        db,
        email=owner_addr,
        name="Test Property Owner",
        role=Role.owner,
        password=resolved_pwd,
    )
    manager, c_mgr = _get_or_create_test_user(
        db,
        email=mgr_addr,
        name="Test Property Manager",
        role=Role.manager,
        password=resolved_pwd,
    )
    tenant, c_tenant = _get_or_create_test_user(
        db,
        email=tenant_addr,
        name="Test Resident Tenant",
        role=Role.tenant,
        password=resolved_pwd,
    )
    created["users"] += int(c_owner) + int(c_mgr) + int(c_tenant)

    prop = (
        db.query(Property)
        .filter(
            Property.title == DEFAULT_PROPERTY_TITLE,
            Property.owner_id == owner.id,
        )
        .first()
    )
    if prop is None:
        prop = Property(
            title=DEFAULT_PROPERTY_TITLE,
            property_type="apartment",
            area="Virudhunagar",
            address="100 Test Heritage Way, Virudhunagar",
            bedrooms=2,
            rent_amount=15000.00,
            status=PropertyStatus.rented,
            owner_id=owner.id,
            manager_id=manager.id,
        )
        db.add(prop)
        db.flush()
        created["properties"] += 1

    unit_numbers = ("T-101", "T-102")
    units: list[Unit] = []
    for idx, unit_no in enumerate(unit_numbers, start=1):
        unit = (
            db.query(Unit)
            .filter(Unit.property_id == prop.id, Unit.unit_number == unit_no)
            .first()
        )
        if unit is None:
            unit = Unit(property_id=prop.id, unit_number=unit_no, floor=idx)
            db.add(unit)
            db.flush()
            created["units"] += 1
        units.append(unit)

    primary_unit = units[0]
    lease = (
        db.query(Lease)
        .filter(
            Lease.unit_id == primary_unit.id,
            Lease.tenant_id == tenant.id,
            Lease.is_active.is_(True),
        )
        .first()
    )
    if lease is None:
        today = date.today()
        lease = Lease(
            unit_id=primary_unit.id,
            tenant_id=tenant.id,
            start_date=today,
            end_date=today + timedelta(days=365),
            rent_amount=15000.00,
            ejari_number="TEST-EJARI-001",
            is_active=True,
        )
        db.add(lease)
        db.flush()
        created["leases"] += 1

    payment = db.query(Payment).filter(Payment.lease_id == lease.id).first()
    if payment is None:
        payment = Payment(
            lease_id=lease.id,
            amount=lease.rent_amount,
            due_date=lease.start_date,
            paid_date=None,
            status="pending",
        )
        db.add(payment)
        db.flush()
        created["payments"] += 1

    db.commit()
    return ControlledTestSeedResult(
        owner_id=owner.id,
        manager_id=manager.id,
        tenant_id=tenant.id,
        property_id=prop.id,
        unit_ids=[u.id for u in units],
        lease_id=lease.id,
        payment_id=payment.id,
        created_counts=created,
    )


def main() -> int:
    password = os.getenv(ENV_TEST_PASSWORD)
    if not password:
        password = getpass.getpass("Controlled test account password (min 6 chars, hidden): ")

    db = SessionLocal()
    try:
        res = seed_controlled_test_data(db, test_password=password)
        print(
            "Controlled test data ready: "
            f"owner_id={res.owner_id}, manager_id={res.manager_id}, tenant_id={res.tenant_id}, "
            f"property_id={res.property_id}, unit_ids={res.unit_ids}, "
            f"lease_id={res.lease_id}, payment_id={res.payment_id}, "
            f"created={res.created_counts}"
        )
        return 0
    except ValueError as exc:
        db.rollback()
        print(f"Controlled seed aborted: {exc}", file=sys.stderr)
        return 1
    finally:
        db.close()


if __name__ == "__main__":
    raise SystemExit(main())
