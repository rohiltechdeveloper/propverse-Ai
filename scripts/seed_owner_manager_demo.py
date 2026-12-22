"""Idempotent demo seed script for Property Owner & Property Manager portals.

Run manually ONLY against your development/MySQL Workbench database:
    DEMO_SEED_PASSWORD=<your-dev-password> python scripts/seed_owner_manager_demo.py

If DEMO_SEED_PASSWORD is not provided, a random password is generated per run
and printed once to stdout so no hardcoded credentials are stored in source.
Does NOT create rental payments or accounting records.
"""

from __future__ import annotations

from datetime import date, timedelta
import os
from pathlib import Path
import secrets
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app import models, owner_manager_models, pro_models  # noqa: F401
from app.database import Base, SessionLocal, engine
from app.models import MaintenanceRequest, Property, PropertyStatus, Role, Unit, User
from app.owner_manager_models import (
    ApprovalEvent,
    ComplaintMeta,
    ComplaintNote,
    InspectionRecord,
    MaintenanceRecord,
    ManagerAssignment,
    Notification,
    NotificationPreference,
    PropertyAsset,
    PropertyDetailMeta,
    PropertyDocument,
    RepairApproval,
    RepairJob,
    RepairStatusEvent,
    TechnicianAssignment,
    TenantOccupancy,
    UnitDetailMeta,
    UserPortalProfile,
    utc_now,
)
from app.pro_models import ProProfile
from app.security import hash_password


def get_or_create_user(db, *, email: str, name: str, phone: str, role: Role, password: str, service_type=None):
    user = db.query(User).filter(User.email == email).first()
    if user:
        return user, False
    user = User(
        name=name,
        email=email,
        phone=phone,
        password_hash=hash_password(password),
        role=role,
        service_type=service_type,
        is_active=True,
    )
    db.add(user)
    db.flush()
    return user, True


def run_seed() -> None:
    Base.metadata.create_all(bind=engine)
    seed_password = os.getenv("DEMO_SEED_PASSWORD") or secrets.token_urlsafe(12)
    generated = not os.getenv("DEMO_SEED_PASSWORD")

    db = SessionLocal()
    try:
        owner_tariq, created_any = get_or_create_user(
            db,
            email="tariq.almansoori@propverse-demo.ae",
            name="Tariq Al Mansoori",
            phone="+971 50 482 1930",
            role=Role.owner,
            password=seed_password,
        )
        owner_huda, _ = get_or_create_user(
            db,
            email="huda.alrostamani@propverse-demo.ae",
            name="Huda Al Rostamani",
            phone="+971 50 318 4421",
            role=Role.owner,
            password=seed_password,
        )
        mgr_alex, _ = get_or_create_user(
            db,
            email="alex.morgan@propverse-demo.ae",
            name="Alex Morgan",
            phone="+971 4 550 8821",
            role=Role.manager,
            password=seed_password,
        )
        mgr_omar, _ = get_or_create_user(
            db,
            email="omar.nassar@propverse-demo.ae",
            name="Omar Nassar",
            phone="+971 4 550 9140",
            role=Role.manager,
            password=seed_password,
        )
        tenant_nadia, _ = get_or_create_user(
            db,
            email="nadia.ahmed@propverse-demo.ae",
            name="Nadia Ahmed",
            phone="+971 52 110 3901",
            role=Role.tenant,
            password=seed_password,
        )
        tenant_faisal, _ = get_or_create_user(
            db,
            email="faisal.k@propverse-demo.ae",
            name="Faisal Khalid",
            phone="+971 55 883 2012",
            role=Role.tenant,
            password=seed_password,
        )
        tech_imran, _ = get_or_create_user(
            db,
            email="imran.elec@propverse-demo.ae",
            name="Imran Qureshi",
            phone="+971 56 200 1190",
            role=Role.service_provider,
            password=seed_password,
            service_type="electrician,ac_technician",
        )
        tech_ravi, _ = get_or_create_user(
            db,
            email="ravi.plumb@propverse-demo.ae",
            name="Ravi Menon",
            phone="+971 56 200 8844",
            role=Role.service_provider,
            password=seed_password,
            service_type="plumber,appliance_repair",
        )

        # Portal profiles & technician profiles
        for uid, data in (
            (
                owner_tariq.id,
                {"company_name": "Al Mansoori Real Estate Holdings LLC", "rera_id": "ORN-DXB-44918", "approval_threshold_aed": 5000.0},
            ),
            (
                owner_huda.id,
                {"company_name": "Rostamani Family Assets", "rera_id": "ORN-DXB-31092", "approval_threshold_aed": 4000.0},
            ),
            (
                mgr_alex.id,
                {"company_name": "GulfOps Property Management LLC", "rera_id": "RERA-MGR-78412", "specialization": "High-Rise Towers & HVAC", "managed_years": 8},
            ),
            (
                mgr_omar.id,
                {"company_name": "UrbanCrest Asset Ops", "rera_id": "RERA-MGR-55210", "specialization": "Commercial Suites & Fire Safety", "managed_years": 6},
            ),
        ):
            if not db.get(UserPortalProfile, uid):
                db.add(UserPortalProfile(user_id=uid, **data))
            if not db.get(NotificationPreference, uid):
                db.add(NotificationPreference(user_id=uid))

        for tech, skills in (
            (tech_imran, ["electrical", "ac_repair"]),
            (tech_ravi, ["plumbing", "appliance_repair"]),
        ):
            if not db.get(ProProfile, tech.id):
                db.add(
                    ProProfile(
                        user_id=tech.id,
                        data={"complete": True, "available": True, "skills": skills, "service_area": "Dubai Marina / JVC", "experience_years": 7},
                    )
                )

        # Skip duplicating properties if already seeded
        if db.query(Property).filter(Property.title == "Marina Heights").first():
            db.commit()
            print("Demo records already exist; nothing duplicated.")
            return

        now = utc_now()
        prop_marina = Property(
            title="Marina Heights",
            property_type="Residential Tower",
            area="Dubai Marina",
            address="Al Marsa Street, Dubai Marina, Dubai",
            status=PropertyStatus.rented,
            owner_id=owner_tariq.id,
            manager_id=mgr_alex.id,
        )
        prop_green = Property(
            title="Green Residency",
            property_type="Apartment Complex",
            area="JVC",
            address="District 11, Jumeirah Village Circle, Dubai",
            status=PropertyStatus.rented,
            owner_id=owner_tariq.id,
            manager_id=mgr_alex.id,
        )
        prop_palm = Property(
            title="Palm View Apartments",
            property_type="Apartment Complex",
            area="Al Sufouh",
            address="Al Sufouh Crescent Road, Dubai",
            status=PropertyStatus.rented,
            owner_id=owner_huda.id,
            manager_id=mgr_alex.id,  # Multi-owner manager!
        )
        prop_bbay = Property(
            title="Business Bay Executive Suites",
            property_type="Commercial",
            area="Business Bay",
            address="Marasi Drive, Business Bay, Dubai",
            status=PropertyStatus.rented,
            owner_id=owner_tariq.id,
            manager_id=mgr_omar.id,
        )
        db.add_all([prop_marina, prop_green, prop_palm, prop_bbay])
        db.flush()

        db.add_all([
            PropertyDetailMeta(property_id=prop_marina.id, district="Dubai Marina", floors=22, year_built=2018, cooling_system="Empower District Cooling", amc_status="Active (Jun 2027)", maintenance_status="attention_required", health_score=72, risk_level="high", summary="High-rise waterfront tower with dual elevators and chilled water booster plant."),
            PropertyDetailMeta(property_id=prop_green.id, district="JVC", floors=6, year_built=2021, cooling_system="Central VRF", amc_status="Active (Oct 2027)", maintenance_status="healthy", health_score=88, risk_level="low", summary="Mid-rise residential complex with rooftop condenser bank."),
            PropertyDetailMeta(property_id=prop_palm.id, district="Al Sufouh", floors=14, year_built=2019, cooling_system="Emicool Chilled Water", amc_status="Active (Aug 2027)", maintenance_status="watchlist", health_score=81, risk_level="medium", summary="Coastal building requiring periodic anti-corrosion checks."),
            PropertyDetailMeta(property_id=prop_bbay.id, district="Business Bay", floors=18, year_built=2020, cooling_system="Central Chilled Water", amc_status="Active (Dec 2027)", maintenance_status="healthy", health_score=90, risk_level="low", summary="Commercial executive suites tower."),
        ])

        u_m1 = Unit(property_id=prop_marina.id, unit_number="1204", floor=12)
        u_m2 = Unit(property_id=prop_marina.id, unit_number="1508", floor=15)
        u_g1 = Unit(property_id=prop_green.id, unit_number="302", floor=3)
        u_p1 = Unit(property_id=prop_palm.id, unit_number="701", floor=7)
        u_b1 = Unit(property_id=prop_bbay.id, unit_number="905", floor=9)
        db.add_all([u_m1, u_m2, u_g1, u_p1, u_b1])
        db.flush()

        db.add_all([
            UnitDetailMeta(unit_id=u_m1.id, unit_type="2BR", condition="attention"),
            UnitDetailMeta(unit_id=u_m2.id, unit_type="1BR", condition="good"),
            UnitDetailMeta(unit_id=u_g1.id, unit_type="2BR", condition="good"),
            UnitDetailMeta(unit_id=u_p1.id, unit_type="3BR", condition="good"),
            UnitDetailMeta(unit_id=u_b1.id, unit_type="Office", condition="good"),
        ])

        db.add_all([
            TenantOccupancy(property_id=prop_marina.id, unit_id=u_m1.id, tenant_id=tenant_nadia.id, status="active", move_in_date=date.today() - timedelta(days=180)),
            TenantOccupancy(property_id=prop_palm.id, unit_id=u_p1.id, tenant_id=tenant_faisal.id, status="active", move_in_date=date.today() - timedelta(days=120)),
        ])

        # Historical + active assignments (demonstrates immutable history & multi-owner manager)
        db.add_all([
            ManagerAssignment(
                owner_id=owner_tariq.id, property_id=prop_marina.id, manager_id=mgr_omar.id,
                status="ended", assigned_by_user_id=owner_tariq.id,
                assigned_at=now - timedelta(days=365), ended_at=now - timedelta(days=180),
                notes="Initial tower onboarding", end_reason="Portfolio rebalanced to GulfOps",
            ),
            ManagerAssignment(
                owner_id=owner_tariq.id, property_id=prop_marina.id, manager_id=mgr_alex.id,
                status="active", assigned_by_user_id=owner_tariq.id,
                assigned_at=now - timedelta(days=180), notes="Primary active tower manager",
            ),
            ManagerAssignment(
                owner_id=owner_tariq.id, property_id=prop_green.id, manager_id=mgr_alex.id,
                status="active", assigned_by_user_id=owner_tariq.id,
                assigned_at=now - timedelta(days=150), notes="Daily operations & preventive HVAC",
            ),
            ManagerAssignment(
                owner_id=owner_huda.id, property_id=prop_palm.id, manager_id=mgr_alex.id,
                status="active", assigned_by_user_id=owner_huda.id,
                assigned_at=now - timedelta(days=120), notes="Coastal maintenance oversight",
            ),
            ManagerAssignment(
                owner_id=owner_tariq.id, property_id=prop_bbay.id, manager_id=mgr_omar.id,
                status="active", assigned_by_user_id=owner_tariq.id,
                assigned_at=now - timedelta(days=200), notes="Commercial tenant & DEWA coordination",
            ),
        ])

        # Complaints + Repairs
        b1 = MaintenanceRequest(
            property_id=prop_marina.id, raised_by=tenant_nadia.id,
            title="Water leak near main electrical panel",
            description="Continuous dripping from ceiling riser close to DB board.",
            priority="urgent", service_type="electrician", status="in_progress",
            assigned_to=tech_imran.id, address=prop_marina.address,
        )
        b2 = MaintenanceRequest(
            property_id=prop_palm.id, raised_by=tenant_faisal.id,
            title="Living room AC cooling dropped below setpoint",
            description="Supply vent air is warm despite thermostat at 21C.",
            priority="normal", service_type="ac_technician", status="in_progress",
            assigned_to=tech_imran.id, address=prop_palm.address,
        )
        db.add_all([b1, b2])
        db.flush()

        db.add_all([
            ComplaintMeta(booking_id=b1.id, unit_id=u_m1.id, category="Electrical & Safety", tier="tier_1", severity="critical", is_emergency=True, safety_locked=True, workflow_status="in_progress"),
            ComplaintMeta(booking_id=b2.id, unit_id=u_p1.id, category="HVAC & Cooling", tier="tier_2", severity="urgent", is_emergency=False, safety_locked=False, workflow_status="awaiting_verification"),
        ])
        db.add(ComplaintNote(booking_id=b1.id, author_user_id=mgr_alex.id, author_role="property_manager", note="Breaker isolated immediately; emergency technician dispatched.", visibility="internal"))

        r1 = RepairJob(booking_id=b1.id, property_id=prop_marina.id, unit_id=u_m1.id, technician_id=tech_imran.id, title=b1.title, priority="tier_1", status="in_progress", estimated_cost_aed=9200.0, started_at=now - timedelta(hours=3))
        r2 = RepairJob(booking_id=b2.id, property_id=prop_palm.id, unit_id=u_p1.id, technician_id=tech_imran.id, title=b2.title, priority="tier_2", status="awaiting_verification", estimated_cost_aed=1400.0, started_at=now - timedelta(days=1), completed_at=now - timedelta(hours=2), technician_notes="Cleaned condenser coil and replaced actuator valve.")
        db.add_all([r1, r2])
        db.flush()

        db.add_all([
            TechnicianAssignment(repair_job_id=r1.id, technician_id=tech_imran.id, assigned_by_user_id=mgr_alex.id, status="active", notes="Emergency stabilization"),
            TechnicianAssignment(repair_job_id=r2.id, technician_id=tech_imran.id, assigned_by_user_id=mgr_alex.id, status="active", notes="HVAC diagnostic"),
            RepairStatusEvent(repair_job_id=r1.id, from_status="awaiting_assignment", to_status="in_progress", actor_user_id=mgr_alex.id, actor_role="property_manager", note="Emergency dispatch bypasses ordinary approval wait"),
            RepairStatusEvent(repair_job_id=r2.id, from_status="in_progress", to_status="awaiting_verification", actor_user_id=tech_imran.id, actor_role="technician", note="Completed repair; ready for verification"),
        ])

        appr = RepairApproval(
            owner_id=owner_tariq.id, property_id=prop_marina.id, booking_id=b1.id, repair_job_id=r1.id,
            requested_by_user_id=mgr_alex.id, request_type="emergency_repair_review", priority="tier_1",
            title="Chilled water riser flange & DB panel remediation",
            description="Post-stabilization scope exceeding owner 5,000 AED threshold.",
            estimated_amount_aed=9200.0, is_emergency_post_review=True,
            technician_notes="Isolation complete. Full riser gasket and breaker tray drying required.",
            status="pending",
        )
        db.add(appr)
        db.flush()
        db.add(ApprovalEvent(approval_id=appr.id, event_type="created", actor_user_id=mgr_alex.id, actor_role="property_manager", comment="Submitted as emergency post-dispatch review"))

        # Property Passport
        asset_chiller = PropertyAsset(property_id=prop_marina.id, name="Booster Pump P-01", category="HVAC", manufacturer="Grundfos", model="CR 32-4", serial_number="GF-2018-9941", installation_date=date(2018, 6, 1), warranty_expiry=date(2027, 6, 1), condition="attention", notes="Monitor seal vibration")
        asset_elv = PropertyAsset(property_id=prop_marina.id, name="Passenger Elevator A", category="Elevator", manufacturer="KONE", model="MonoSpace 500", serial_number="KN-4410-A", installation_date=date(2018, 8, 15), condition="good")
        db.add_all([asset_chiller, asset_elv])
        db.flush()

        db.add_all([
            MaintenanceRecord(property_id=prop_marina.id, asset_id=asset_chiller.id, record_type="preventive", category="HVAC", title="Quarterly booster pump alignment", performed_by="GulfCool MEP", performed_at=now - timedelta(days=45), verification_status="verified", created_by_user_id=mgr_alex.id),
            MaintenanceRecord(property_id=prop_green.id, record_type="preventive", category="Electrical", title="Annual DB thermography scan", performed_by="DEWA Approved Contractor", performed_at=now - timedelta(days=20), verification_status="verified", created_by_user_id=mgr_alex.id),
            InspectionRecord(property_id=prop_marina.id, asset_id=asset_elv.id, title="EN-81 Annual Elevator Safety Inspection", inspection_type="statutory", inspector_name="Bureau Veritas", status="passed", scheduled_date=date.today() - timedelta(days=30), completed_date=date.today() - timedelta(days=30), next_due_date=date.today() + timedelta(days=335)),
            PropertyDocument(property_id=prop_marina.id, title="Civil Defense Safety Certificate", doc_type="Compliance", filename="marina_heights_cd_2026.pdf", mime_type="application/pdf", size_bytes=1840000, uploaded_by_user_id=mgr_alex.id, expires_at=date.today() + timedelta(days=180)),
        ])

        db.add_all([
            Notification(user_id=owner_tariq.id, title="CRITICAL: Approval review for Marina Heights", message="Water leak near electrical panel escalated; emergency post-review requested.", type="critical", event_key="approval_requested", entity_type="approval", entity_id=str(appr.id)),
            Notification(user_id=mgr_alex.id, title="Repair awaiting verification: Palm View Apartments", message="Imran Qureshi submitted AC valve replacement for verification.", type="warning", event_key="repair_submitted", entity_type="repair", entity_id=str(r2.id)),
        ])

        db.commit()
        print("Owner & Manager demo seed completed successfully.")
        if created_any and generated:
            print(f"Generated dev seed password (save it now, shown once): {seed_password}")
    finally:
        db.close()


if __name__ == "__main__":
    run_seed()
