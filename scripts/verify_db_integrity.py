"""Strictly read-only (SELECT-only) database integrity verification utility.

Reports role distributions, foreign-key validity, and missing relationships
without modifying or repairing any database records.

Usage (PowerShell):
    .\\venv\\Scripts\\python.exe scripts\\verify_db_integrity.py
"""

from collections import Counter
import os
import sys
from typing import Any

from sqlalchemy.orm import Session

if str(os.getcwd()) not in sys.path:
    sys.path.insert(0, os.getcwd())

from app.database import SessionLocal  # noqa: E402
from app.models import (  # noqa: E402
    Lease,
    MaintenanceRequest,
    Payment,
    Property,
    Role,
    Unit,
    User,
)
from app.pro_models import JobExtra, ProProfile  # noqa: E402


def verify_database_integrity(db: Session) -> dict[str, Any]:
    """Run read-only SELECT checks across users, properties, units, leases, payments, bookings, and extras."""
    users = db.query(User).order_by(User.id).all()
    user_by_id = {u.id: u for u in users}

    role_distribution: dict[str, int] = dict(Counter(u.role.value for u in users))
    active_counts = {
        "active": sum(1 for u in users if u.is_active),
        "inactive": sum(1 for u in users if not u.is_active),
    }

    properties = db.query(Property).order_by(Property.id).all()
    prop_by_id = {p.id: p for p in properties}

    units = db.query(Unit).order_by(Unit.id).all()
    unit_by_id = {u.id: u for u in units}

    leases = db.query(Lease).order_by(Lease.id).all()
    lease_by_id = {l.id: l for l in leases}

    payments = db.query(Payment).order_by(Payment.id).all()
    bookings = db.query(MaintenanceRequest).order_by(MaintenanceRequest.id).all()
    booking_ids = {b.id for b in bookings}

    job_extras = db.query(JobExtra).order_by(JobExtra.booking_id).all()
    extra_booking_ids = {e.booking_id for e in job_extras}

    pro_profiles = db.query(ProProfile).order_by(ProProfile.user_id).all()
    pro_user_ids = {p.user_id for p in pro_profiles}

    findings: dict[str, list[Any]] = {
        "properties_missing_owner": [p.id for p in properties if p.owner_id is None],
        "properties_invalid_owner_fk": [
            p.id for p in properties if p.owner_id is not None and p.owner_id not in user_by_id
        ],
        "properties_owner_wrong_role": [
            p.id
            for p in properties
            if p.owner_id in user_by_id and user_by_id[p.owner_id].role != Role.owner
        ],
        "properties_missing_manager": [p.id for p in properties if p.manager_id is None],
        "properties_invalid_manager_fk": [
            p.id for p in properties if p.manager_id is not None and p.manager_id not in user_by_id
        ],
        "properties_manager_wrong_role": [
            p.id
            for p in properties
            if p.manager_id in user_by_id and user_by_id[p.manager_id].role != Role.manager
        ],
        "units_invalid_property_fk": [u.id for u in units if u.property_id not in prop_by_id],
        "leases_invalid_unit_fk": [l.id for l in leases if l.unit_id not in unit_by_id],
        "leases_invalid_tenant_fk": [l.id for l in leases if l.tenant_id not in user_by_id],
        "leases_tenant_wrong_role": [
            l.id
            for l in leases
            if l.tenant_id in user_by_id and user_by_id[l.tenant_id].role != Role.tenant
        ],
        "payments_invalid_lease_fk": [p.id for p in payments if p.lease_id not in lease_by_id],
        "bookings_null_property_id": [b.id for b in bookings if b.property_id is None],
        "bookings_invalid_property_fk": [
            b.id for b in bookings if b.property_id is not None and b.property_id not in prop_by_id
        ],
        "bookings_invalid_raised_by_fk": [b.id for b in bookings if b.raised_by not in user_by_id],
        "bookings_invalid_assigned_to_fk": [
            b.id for b in bookings if b.assigned_to is not None and b.assigned_to not in user_by_id
        ],
        "bookings_assigned_non_provider": [
            b.id
            for b in bookings
            if b.assigned_to in user_by_id and user_by_id[b.assigned_to].role != Role.service_provider
        ],
        "bookings_without_job_extra": [b.id for b in bookings if b.id not in extra_booking_ids],
        "orphan_job_extras": [e.booking_id for e in job_extras if e.booking_id not in booking_ids],
        "providers_without_pro_profile": [
            u.id for u in users if u.role == Role.service_provider and u.id not in pro_user_ids
        ],
        "orphan_pro_profiles": [
            p.user_id
            for p in pro_profiles
            if p.user_id not in user_by_id or user_by_id[p.user_id].role != Role.service_provider
        ],
    }

    integrity_ok = all(
        len(findings[k]) == 0
        for k in findings
        if k not in (
            "properties_missing_owner",
            "properties_missing_manager",
            "bookings_null_property_id",
            "bookings_without_job_extra",
            "providers_without_pro_profile",
        )
    )

    return {
        "counts": {
            "users": len(users),
            "properties": len(properties),
            "units": len(units),
            "leases": len(leases),
            "payments": len(payments),
            "maintenance_requests": len(bookings),
            "job_extras": len(job_extras),
            "pro_profiles": len(pro_profiles),
        },
        "role_distribution": role_distribution,
        "active_counts": active_counts,
        "findings": findings,
        "strict_fk_integrity_ok": integrity_ok,
    }


def main() -> int:
    db = SessionLocal()
    try:
        report = verify_database_integrity(db)
        print("Counts:", report["counts"])
        print("Role distribution:", report["role_distribution"])
        print("Active counts:", report["active_counts"])
        print("Strict FK integrity OK:", report["strict_fk_integrity_ok"])
        for key, items in report["findings"].items():
            if items:
                print(f"  {key}: {items}")
        return 0
    finally:
        db.close()


if __name__ == "__main__":
    raise SystemExit(main())
