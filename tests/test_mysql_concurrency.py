"""Isolated MySQL / InnoDB concurrency tests for Step 2 (runs ONLY when TEST_MYSQL_DB_URL points to a non-production test DB)."""

from concurrent.futures import ThreadPoolExecutor
from contextlib import nullcontext
from datetime import datetime, timedelta, timezone
import hashlib
import io
import multiprocessing
import os
import threading
from urllib.parse import urlparse

from PIL import Image
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.orm.attributes import flag_modified

from app.database import Base, get_db
from app.main import app
from app.models import MaintenanceRequest, Property, PropertyStatus, Role, Unit, User
from app.pro_models import JobExtra, ProProfile
from app.security import create_token, hash_password
from app.services import tier_workflow_service
from app.services.ai_technician_service import persist_technician_recommendations
from app.services.ai_triage_service import ComplaintTriageResult
from schemas.complaint_schema import ComplaintAnalysis
from schemas.emergency_schema import EmergencyAssessment

TEST_MYSQL_DB_URL = os.getenv("TEST_MYSQL_DB_URL", "").strip()

pytestmark = pytest.mark.skipif(
    not TEST_MYSQL_DB_URL,
    reason="TEST_MYSQL_DB_URL not set; skipping isolated MySQL concurrency suite.",
)


def _assert_safe_non_production_mysql_url(url: str) -> None:
    parsed = urlparse(url)
    db_name = parsed.path.lstrip("/").lower()
    if not parsed.scheme.startswith("mysql"):
        raise RuntimeError(f"Expected MySQL URL for TEST_MYSQL_DB_URL, got {parsed.scheme}")
    if db_name in ("", "propverse_ai", "mysql", "information_schema", "performance_schema", "sys"):
        raise RuntimeError(f"REFUSING destructive MySQL test execution on protected database '{db_name}'!")


@pytest.fixture()
def mysql_session_factory():
    _assert_safe_non_production_mysql_url(TEST_MYSQL_DB_URL)
    engine = create_engine(TEST_MYSQL_DB_URL, pool_pre_ping=True, pool_size=10, max_overflow=10)
    SessionLocal = sessionmaker(bind=engine, autoflush=False, autocommit=False)
    Base.metadata.drop_all(bind=engine)
    Base.metadata.create_all(bind=engine)
    try:
        yield SessionLocal
    finally:
        Base.metadata.drop_all(bind=engine)
        engine.dispose()


def _seed_mysql_fixture(SessionLocal):
    with SessionLocal() as db:
        owner = User(name="Owner", email="own_mysql@example.com", password_hash=hash_password("pass1234"), role=Role.owner)
        tenant = User(name="Tenant", email="ten_mysql@example.com", password_hash=hash_password("pass1234"), role=Role.tenant)
        tech1 = User(
            name="Tech1",
            email="tech1_mysql@example.com",
            password_hash=hash_password("pass1234"),
            role=Role.service_provider,
            service_type="electrician",
            is_active=True,
        )
        tech2 = User(
            name="Tech2",
            email="tech2_mysql@example.com",
            password_hash=hash_password("pass1234"),
            role=Role.service_provider,
            service_type="electrician",
            is_active=True,
        )
        db.add_all([owner, tenant, tech1, tech2])
        db.commit()
        for u in (owner, tenant, tech1, tech2):
            db.refresh(u)

        db.add_all([
            ProProfile(user_id=tech1.id, data={"complete": True, "available": True, "skills": ["electrical"]}),
            ProProfile(user_id=tech2.id, data={"complete": True, "available": True, "skills": ["electrical"]}),
        ])
        prop = Property(
            owner_id=owner.id,
            title="MySQL Villa",
            address="100 InnoDB Way",
            area="Marina",
            property_type="apartment",
            status=PropertyStatus.available,
            rent_amount=2500.0,
        )
        db.add(prop)
        db.commit()
        db.refresh(prop)
        unit = Unit(property_id=prop.id, unit_number="101", floor=1)
        db.add(unit)
        db.commit()
        db.refresh(unit)
        return {
            "owner_id": owner.id,
            "tenant_id": tenant.id,
            "tech1_id": tech1.id,
            "tech2_id": tech2.id,
            "prop_id": prop.id,
            "unit_id": unit.id,
        }


def _sample_tier1_triage() -> ComplaintTriageResult:
    return ComplaintTriageResult(
        processing_status="completed",
        tier=tier_workflow_service.TIER_1,
        emergency_escalation_required=True,
        owner_manager_notification_required=True,
        technician_response_required="immediate",
        immediate_safety_guidance="Evacuate water area.",
        recommended_next_step="Dispatch emergency electrician.",
        safety_floor_applied=True,
        complaint_analysis=ComplaintAnalysis(
            issue_type="electrical",
            severity="critical",
            required_skill="electrician",
            safety_risk=True,
            confidence=0.98,
            recommended_action="Shut main power.",
        ),
        emergency_assessment=EmergencyAssessment(
            is_emergency=True,
            emergency_type="electrical_hazard",
            severity="critical",
            immediate_safety_guidance="Evacuate water area.",
            escalation_required=True,
            confidence=0.99,
        ),
    )


def test_mysql_innodb_concurrent_tier1_accept_for_update_allows_strictly_one_winner(
    mysql_session_factory, monkeypatch
):
    """Real MySQL InnoDB FOR UPDATE locks serialize simultaneous pool accepts even across independent workers (no process mutex)."""
    from contextlib import nullcontext

    monkeypatch.setattr(tier_workflow_service, "_booking_mutex", lambda _bid: nullcontext())
    seed = _seed_mysql_fixture(mysql_session_factory)
    with mysql_session_factory() as db:
        booking = MaintenanceRequest(
            raised_by=seed["tenant_id"],
            property_id=seed["prop_id"],
            service_type="electrician",
            title="Live wire hazard",
            description="Water near main breaker!",
            address="100 InnoDB Way",
            status="open",
            priority="high",
        )
        db.add(booking)
        db.flush()
        extra = JobExtra(booking_id=booking.id, data={})
        db.add(extra)
        prop = db.get(Property, seed["prop_id"])
        triage = _sample_tier1_triage()
        tier_workflow_service.initialize_tier_workflow_for_booking(
            db, booking, extra, property_obj=prop, triage=triage
        )
        db.commit()
        bid = booking.id

    def _try_accept(tech_id: int):
        with mysql_session_factory() as thread_db:
            tech = thread_db.get(User, tech_id)
            try:
                tier_workflow_service.accept_workflow_job_from_pool(thread_db, bid, tech)
                return "ok"
            except Exception as exc:
                thread_db.rollback()
                return f"err:{getattr(exc, 'status_code', type(exc).__name__)}"

    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(_try_accept, [seed["tech1_id"], seed["tech2_id"]]))

    assert sorted(results) == ["err:409", "ok"]
    with mysql_session_factory() as db:
        final_b = db.get(MaintenanceRequest, bid)
        assert final_b.status == "assigned"
        assert final_b.assigned_to in (seed["tech1_id"], seed["tech2_id"])


def test_mysql_innodb_concurrent_json_updates_and_rollback_integrity(mysql_session_factory):
    """Concurrent JobExtra first-insert/merge & ProProfile decline updates preserve all keys on InnoDB; rollback leaves DB clean."""
    seed = _seed_mysql_fixture(mysql_session_factory)
    with mysql_session_factory() as db:
        booking = MaintenanceRequest(
            raised_by=seed["tenant_id"],
            property_id=seed["prop_id"],
            service_type="electrician",
            title="JSON concurrency check",
            address="100 InnoDB Way",
            status="open",
            priority="normal",
        )
        db.add(booking)
        db.commit()
        db.refresh(booking)
        bid = booking.id

    def _write_key(idx: int):
        with mysql_session_factory() as thread_db:
            if idx == 0:
                persist_technician_recommendations(
                    thread_db, bid, {"recommendations": [], "tier": "Tier 2 - Urgent"}
                )
            else:
                tier_workflow_service.merge_job_extra_locked(thread_db, bid, **{f"k_{idx}": idx})
                thread_db.commit()
            return "ok"

    with ThreadPoolExecutor(max_workers=4) as pool:
        statuses = list(pool.map(_write_key, [0, 1, 2, 3]))
    assert statuses == ["ok", "ok", "ok", "ok"]

    with mysql_session_factory() as db:
        row = db.get(JobExtra, bid)
        assert row is not None
        assert row.data["technician_recommendations"]["tier"] == "Tier 2 - Urgent"
        assert row.data["k_1"] == 1
        assert row.data["k_2"] == 2
        assert row.data["k_3"] == 3

        # Simulate mid-transaction exception & rollback on InnoDB
        try:
            tier_workflow_service.merge_job_extra_locked(db, bid, partial_dirty=True)
            raise RuntimeError("Simulated crash before commit")
        except RuntimeError:
            db.rollback()

        clean = db.get(JobExtra, bid)
        assert "partial_dirty" not in (clean.data or {})


def test_mysql_innodb_concurrent_release_cancel_and_pro_profile_declines(
    mysql_session_factory, monkeypatch
):
    """Concurrent cancel vs accept & concurrent ProProfile declines remain mutually consistent on InnoDB across workers."""
    from contextlib import nullcontext

    monkeypatch.setattr(tier_workflow_service, "_booking_mutex", lambda _bid: nullcontext())
    seed = _seed_mysql_fixture(mysql_session_factory)
    with mysql_session_factory() as db:
        bookings = []
        for idx in range(3):
            b = MaintenanceRequest(
                raised_by=seed["tenant_id"],
                property_id=seed["prop_id"],
                service_type="electrician",
                title=f"Concurrent race #{idx}",
                description="Electrical issue",
                address="100 InnoDB Way",
                status="open",
                priority="normal",
            )
            db.add(b)
            bookings.append(b)
        db.flush()
        prop = db.get(Property, seed["prop_id"])
        triage = _sample_tier1_triage()
        for b in bookings:
            ex = JobExtra(booking_id=b.id, data={})
            db.add(ex)
            tier_workflow_service.initialize_tier_workflow_for_booking(
                db, b, ex, property_obj=prop, triage=triage
            )
        db.commit()
        bids = [b.id for b in bookings]

    # Race 1: Concurrent ProProfile declines across multiple bookings for the SAME technician
    def _decline(bid: int):
        with mysql_session_factory() as thread_db:
            tier_workflow_service.record_locked_pro_decline(
                thread_db, seed["tech1_id"], bid, commit=True
            )
            return bid

    with ThreadPoolExecutor(max_workers=3) as pool:
        list(pool.map(_decline, bids))

    with mysql_session_factory() as db:
        pro = db.get(ProProfile, seed["tech1_id"])
        assert sorted(pro.data.get("declined") or []) == sorted(bids)

    # Race 2: Tech2 accept vs Tenant cancel on booking bids[0]
    race_bid = bids[0]

    def _accept_or_cancel(mode: str):
        with mysql_session_factory() as thread_db:
            try:
                if mode == "accept":
                    tech = thread_db.get(User, seed["tech2_id"])
                    tier_workflow_service.accept_workflow_job_from_pool(thread_db, race_bid, tech)
                    return "accepted"
                tenant = thread_db.get(User, seed["tenant_id"])
                tier_workflow_service.cancel_workflow_booking(
                    thread_db, race_bid, tenant, allow_in_progress=False, commit=True
                )
                return "cancelled"
            except Exception as exc:
                thread_db.rollback()
                return f"err:{getattr(exc, 'status_code', type(exc).__name__)}"

    with ThreadPoolExecutor(max_workers=2) as pool:
        outcome = list(pool.map(_accept_or_cancel, ["accept", "cancel"]))

    with mysql_session_factory() as db:
        final_b = db.get(MaintenanceRequest, race_bid)
        final_ex = db.get(JobExtra, race_bid)
        wf = final_ex.data["workflow"]
        if final_b.status == "cancelled":
            assert wf["workflow_status"] == "cancelled"
            assert wf["repair_authorized"] is False
        else:
            assert final_b.status == "assigned"
            assert "cancelled" in outcome or "err:409" in outcome


def test_mysql_innodb_concurrent_expiry_sweep_no_duplicate_offers_and_release_race(
    mysql_session_factory, monkeypatch
):
    """Real InnoDB FOR UPDATE prevents duplicate offers during concurrent expiry sweeps and serializes release vs repair start."""
    from contextlib import nullcontext
    from datetime import datetime, timedelta, timezone
    from sqlalchemy.orm.attributes import flag_modified

    monkeypatch.setattr(tier_workflow_service, "_booking_mutex", lambda _bid: nullcontext())
    seed = _seed_mysql_fixture(mysql_session_factory)
    tier2_triage = ComplaintTriageResult(
        processing_status="completed",
        tier=tier_workflow_service.TIER_2,
        emergency_escalation_required=False,
        owner_manager_notification_required=True,
        technician_response_required="urgent",
        immediate_safety_guidance="Isolate switch if wet.",
        recommended_next_step="Urgent electrical check.",
        safety_floor_applied=False,
        complaint_analysis=ComplaintAnalysis(
            issue_type="electrical",
            severity="urgent",
            required_skill="electrician",
            safety_risk=False,
            confidence=0.92,
            recommended_action="Repair breaker.",
        ),
        emergency_assessment=EmergencyAssessment(
            is_emergency=False,
            emergency_type=None,
            severity="urgent",
            immediate_safety_guidance="Isolate switch if wet.",
            escalation_required=False,
            confidence=0.91,
        ),
    )

    with mysql_session_factory() as db:
        booking = MaintenanceRequest(
            raised_by=seed["tenant_id"],
            property_id=seed["prop_id"],
            service_type="electrician",
            title="Concurrent Tier 2 sweep & release",
            description="Breaker tripping",
            address="100 InnoDB Way",
            status="open",
            priority="urgent",
        )
        db.add(booking)
        db.flush()
        extra = JobExtra(booking_id=booking.id, data={})
        db.add(extra)
        prop = db.get(Property, seed["prop_id"])
        tier_workflow_service.initialize_tier_workflow_for_booking(
            db, booking, extra, property_obj=prop, triage=tier2_triage
        )
        # Force first offer expired in DB
        d = dict(extra.data)
        wf = dict(d["workflow"])
        offers = [dict(o) for o in wf["offers"]]
        offers[0]["expires_at"] = (datetime.now(timezone.utc) - timedelta(minutes=5)).isoformat()
        wf["offers"] = offers
        d["workflow"] = wf
        extra.data = d
        flag_modified(extra, "data")
        db.commit()
        bid = booking.id

    # Two concurrent InnoDB sessions sweep the expired offer simultaneously
    def _run_sweep(_idx: int):
        with mysql_session_factory() as thread_db:
            tier_workflow_service.sweep_expired_workflow_offers_for_open_bookings(thread_db, [bid])
            return "ok"

    with ThreadPoolExecutor(max_workers=2) as pool:
        assert list(pool.map(_run_sweep, [1, 2])) == ["ok", "ok"]

    with mysql_session_factory() as db:
        ex = db.get(JobExtra, bid)
        wf_after = ex.data["workflow"]
        # Strictly one expired + one new replacement offer (never duplicated!)
        assert len(wf_after["offers"]) == 2
        assert wf_after["offers"][0]["status"] == "expired"
        assert wf_after["offers"][1]["status"] == "offered"

        # Approve tenant & accept second offer -> assigned & repair_authorized=True
        second_id = int(wf_after["active_offer_technician_id"])
        tenant = db.get(User, seed["tenant_id"])
        tech = db.get(User, second_id)
        tier_workflow_service.record_tenant_approval(db, bid, tenant, decision="approved")
        tier_workflow_service.respond_to_job_offer(db, bid, tech, decision="accept")

    # Concurrent release vs start in_progress under InnoDB FOR UPDATE
    def _race_release_vs_start(mode: str):
        with mysql_session_factory() as thread_db:
            try:
                if mode == "release":
                    tech = thread_db.get(User, second_id)
                    tier_workflow_service.release_workflow_booking(thread_db, bid, tech, commit=True)
                    return "released"
                b = tier_workflow_service._lock_booking_row(thread_db, bid)
                tier_workflow_service.assert_repair_start_authorized(thread_db, b)
                b.status = "in_progress"
                thread_db.commit()
                return "started"
            except Exception as exc:
                thread_db.rollback()
                return f"err:{getattr(exc, 'status_code', type(exc).__name__)}"

    with ThreadPoolExecutor(max_workers=2) as pool:
        race_results = list(pool.map(_race_release_vs_start, ["release", "start"]))

    assert len([r for r in race_results if not r.startswith("err:")]) >= 1
    with mysql_session_factory() as db:
        final_b = db.get(MaintenanceRequest, bid)
        final_wf = db.get(JobExtra, bid).data["workflow"]
        if final_b.status == "open":
            assert final_wf["repair_authorized"] is False
            assert final_wf["accepted_technician_id"] is None
        else:
            assert final_b.status == "in_progress"
            assert final_wf["repair_authorized"] is True


def _sample_tier2_triage() -> ComplaintTriageResult:
    return ComplaintTriageResult(
        processing_status="completed",
        tier=tier_workflow_service.TIER_2,
        emergency_escalation_required=False,
        owner_manager_notification_required=True,
        technician_response_required="urgent",
        immediate_safety_guidance="Isolate power switch if wet.",
        recommended_next_step="Dispatch urgent electrician.",
        safety_floor_applied=False,
        complaint_analysis=ComplaintAnalysis(
            issue_type="electrical",
            severity="urgent",
            required_skill="electrician",
            safety_risk=False,
            confidence=0.92,
            recommended_action="Repair tripping breaker.",
        ),
        emergency_assessment=EmergencyAssessment(
            is_emergency=False,
            emergency_type=None,
            severity="urgent",
            immediate_safety_guidance="Isolate power switch if wet.",
            escalation_required=False,
            confidence=0.91,
        ),
    )


def _sample_tier3_triage() -> ComplaintTriageResult:
    return ComplaintTriageResult(
        processing_status="completed",
        tier=tier_workflow_service.TIER_3,
        emergency_escalation_required=False,
        owner_manager_notification_required=True,
        technician_response_required="routine",
        immediate_safety_guidance="No immediate hazard.",
        recommended_next_step="Schedule routine electrician visit.",
        safety_floor_applied=False,
        complaint_analysis=ComplaintAnalysis(
            issue_type="electrical",
            severity="routine",
            required_skill="electrician",
            safety_risk=False,
            confidence=0.90,
            recommended_action="Replace loose socket faceplate.",
        ),
        emergency_assessment=EmergencyAssessment(
            is_emergency=False,
            emergency_type=None,
            severity="routine",
            immediate_safety_guidance="No immediate hazard.",
            escalation_required=False,
            confidence=0.90,
        ),
    )


def _mp_accept_worker(
    mysql_url: str,
    booking_id: int,
    tech_id: int,
    barrier,
    out_queue,
    mode: str = "pool",
) -> None:
    """Top-level picklable Windows spawn worker verifying cross-process InnoDB FOR UPDATE serialization."""
    # Disable process-local mutex to prove real cross-process MySQL row locking protects consistency.
    tier_workflow_service._booking_mutex = lambda _bid: nullcontext()
    engine = create_engine(mysql_url, pool_pre_ping=True, pool_size=2, max_overflow=0)
    LocalSession = sessionmaker(bind=engine, autoflush=False, autocommit=False)
    try:
        barrier.wait(timeout=15)
        with LocalSession() as db:
            tech = db.get(User, tech_id)
            try:
                if mode == "claim":
                    tier_workflow_service.claim_open_job_locked(db, booking_id, tech)
                else:
                    tier_workflow_service.accept_workflow_job_from_pool(db, booking_id, tech)
                out_queue.put(("ok", os.getpid(), tech_id))
            except Exception as exc:
                db.rollback()
                out_queue.put(("err", os.getpid(), tech_id, getattr(exc, "status_code", type(exc).__name__)))
    except Exception as exc:
        out_queue.put(("fatal", os.getpid(), tech_id, f"{type(exc).__name__}: {exc}"))
    finally:
        engine.dispose()


def test_mysql_multiprocess_concurrent_technician_accept_one_winner(mysql_session_factory):
    """Separate OS processes racing to accept the same booking yield strictly one winner and zero stale authorization."""
    seed = _seed_mysql_fixture(mysql_session_factory)
    with mysql_session_factory() as db:
        t1_booking = MaintenanceRequest(
            raised_by=seed["tenant_id"],
            property_id=seed["prop_id"],
            service_type="electrician",
            title="Live wire hazard MP",
            description="Water near main breaker!",
            address="100 InnoDB Way",
            status="open",
            priority="high",
        )
        legacy_booking = MaintenanceRequest(
            raised_by=seed["tenant_id"],
            property_id=seed["prop_id"],
            service_type="electrician",
            title="Legacy un-triaged open job MP",
            description="Loose hall outlet",
            address="100 InnoDB Way",
            status="open",
            priority="normal",
        )
        db.add_all([t1_booking, legacy_booking])
        db.flush()
        extra = JobExtra(booking_id=t1_booking.id, data={})
        db.add(extra)
        prop = db.get(Property, seed["prop_id"])
        tier_workflow_service.initialize_tier_workflow_for_booking(
            db, t1_booking, extra, property_obj=prop, triage=_sample_tier1_triage()
        )
        db.commit()
        t1_bid = t1_booking.id
        legacy_bid = legacy_booking.id

    ctx = multiprocessing.get_context("spawn")

    # 1) Multi-process race on Tier 1 workflow booking
    barrier1 = ctx.Barrier(2)
    queue1 = ctx.Queue()
    p1 = ctx.Process(
        target=_mp_accept_worker,
        args=(TEST_MYSQL_DB_URL, t1_bid, seed["tech1_id"], barrier1, queue1, "pool"),
    )
    p2 = ctx.Process(
        target=_mp_accept_worker,
        args=(TEST_MYSQL_DB_URL, t1_bid, seed["tech2_id"], barrier1, queue1, "pool"),
    )
    p1.start()
    p2.start()
    p1.join(timeout=30)
    p2.join(timeout=30)
    assert p1.exitcode == 0
    assert p2.exitcode == 0

    results1 = [queue1.get(timeout=5), queue1.get(timeout=5)]
    pids1 = {r[1] for r in results1}
    assert len(pids1) == 2
    winners1 = [r for r in results1 if r[0] == "ok"]
    losers1 = [r for r in results1 if r[0] == "err"]
    assert len(winners1) == 1
    assert len(losers1) == 1
    assert losers1[0][3] == 409
    winner1_id = winners1[0][2]
    loser1_id = losers1[0][2]

    with mysql_session_factory() as db:
        final_b = db.get(MaintenanceRequest, t1_bid)
        final_wf = db.get(JobExtra, t1_bid).data["workflow"]
        assert final_b.status == "assigned"
        assert final_b.assigned_to == winner1_id
        assert final_b.assigned_to != loser1_id
        assert final_wf["accepted_technician_id"] == winner1_id
        assert final_wf["accepted_technician_id"] != loser1_id
        assert final_wf["repair_authorized"] is True
        tier_workflow_service.assert_repair_start_authorized(db, final_b)
        loser_user = db.get(User, loser1_id)
        with pytest.raises(Exception) as exc_info:
            tier_workflow_service.accept_workflow_job_from_pool(db, t1_bid, loser_user)
        assert getattr(exc_info.value, "status_code", None) == 409

    # 2) Multi-process race on legacy un-triaged open booking via claim_open_job_locked
    barrier2 = ctx.Barrier(2)
    queue2 = ctx.Queue()
    p3 = ctx.Process(
        target=_mp_accept_worker,
        args=(TEST_MYSQL_DB_URL, legacy_bid, seed["tech1_id"], barrier2, queue2, "claim"),
    )
    p4 = ctx.Process(
        target=_mp_accept_worker,
        args=(TEST_MYSQL_DB_URL, legacy_bid, seed["tech2_id"], barrier2, queue2, "claim"),
    )
    p3.start()
    p4.start()
    p3.join(timeout=30)
    p4.join(timeout=30)
    assert p3.exitcode == 0
    assert p4.exitcode == 0

    results2 = [queue2.get(timeout=5), queue2.get(timeout=5)]
    assert len({r[1] for r in results2}) == 2
    winners2 = [r for r in results2 if r[0] == "ok"]
    losers2 = [r for r in results2 if r[0] == "err"]
    assert len(winners2) == 1
    assert len(losers2) == 1
    assert losers2[0][3] in (400, 409)
    with mysql_session_factory() as db:
        final_leg = db.get(MaintenanceRequest, legacy_bid)
        assert final_leg.status == "assigned"
        assert final_leg.assigned_to == winners2[0][2]


def test_mysql_innodb_concurrent_offer_expiry_vs_accept_race(
    mysql_session_factory, monkeypatch
):
    """Offer expiry and active-offer acceptance race cleanly on InnoDB without duplicates or accepting expired offers."""
    monkeypatch.setattr(tier_workflow_service, "_booking_mutex", lambda _bid: nullcontext())
    seed = _seed_mysql_fixture(mysql_session_factory)

    # Case A: Simultaneous explicit expire_active_offer vs respond_to_job_offer(decision='accept')
    with mysql_session_factory() as db:
        b1 = MaintenanceRequest(
            raised_by=seed["tenant_id"],
            property_id=seed["prop_id"],
            service_type="electrician",
            title="Tier 2 offer expiry vs accept race",
            description="Circuit breaker trips repeatedly",
            address="100 InnoDB Way",
            status="open",
            priority="urgent",
        )
        db.add(b1)
        db.flush()
        ex1 = JobExtra(booking_id=b1.id, data={})
        db.add(ex1)
        prop = db.get(Property, seed["prop_id"])
        tier_workflow_service.initialize_tier_workflow_for_booking(
            db, b1, ex1, property_obj=prop, triage=_sample_tier2_triage()
        )
        db.commit()
        bid1 = b1.id
        tenant = db.get(User, seed["tenant_id"])
        tier_workflow_service.record_tenant_approval(db, bid1, tenant, decision="approved")
        wf_init = db.get(JobExtra, bid1).data["workflow"]
        first_tech_id = int(wf_init["active_offer_technician_id"])

    barrier_a = threading.Barrier(2)

    def _race_expire_vs_accept(action: str):
        barrier_a.wait(timeout=10)
        with mysql_session_factory() as thread_db:
            try:
                if action == "expire":
                    owner = thread_db.get(User, seed["owner_id"])
                    tier_workflow_service.expire_active_offer(
                        thread_db, bid1, owner, reason="SLA timeout race"
                    )
                    return "expired"
                tech = thread_db.get(User, first_tech_id)
                tier_workflow_service.respond_to_job_offer(
                    thread_db, bid1, tech, decision="accept"
                )
                return "accepted"
            except Exception as exc:
                thread_db.rollback()
                return f"err:{getattr(exc, 'status_code', type(exc).__name__)}"

    with ThreadPoolExecutor(max_workers=2) as pool:
        outcomes_a = list(pool.map(_race_expire_vs_accept, ["expire", "accept"]))

    assert len([r for r in outcomes_a if not r.startswith("err:")]) == 1
    with mysql_session_factory() as db:
        fb1 = db.get(MaintenanceRequest, bid1)
        wf1 = db.get(JobExtra, bid1).data["workflow"]
        offers1 = wf1["offers"]
        if "accepted" in outcomes_a:
            assert fb1.status == "assigned"
            assert fb1.assigned_to == first_tech_id
            assert wf1["accepted_technician_id"] == first_tech_id
            assert wf1["repair_authorized"] is True
            assert len(offers1) == 1
            assert offers1[0]["status"] == "accepted"
        else:
            assert fb1.status == "open"
            assert fb1.assigned_to is None
            assert wf1["accepted_technician_id"] is None
            assert wf1["repair_authorized"] is False
            assert len(offers1) == 2
            assert offers1[0]["status"] == "expired"
            assert offers1[1]["status"] == "offered"
            # Expired offer must never be accepted afterwards by first_tech_id
            stale_tech = db.get(User, first_tech_id)
            with pytest.raises(Exception) as exc_info:
                tier_workflow_service.respond_to_job_offer(db, bid1, stale_tech, decision="accept")
            assert getattr(exc_info.value, "status_code", None) in (403, 409)

    # Case B: TTL-expired offer raced between background sweep and late accept
    with mysql_session_factory() as db:
        b2 = MaintenanceRequest(
            raised_by=seed["tenant_id"],
            property_id=seed["prop_id"],
            service_type="electrician",
            title="Tier 2 TTL sweep vs accept race",
            description="Flickering breaker panel",
            address="100 InnoDB Way",
            status="open",
            priority="urgent",
        )
        db.add(b2)
        db.flush()
        ex2 = JobExtra(booking_id=b2.id, data={})
        db.add(ex2)
        prop = db.get(Property, seed["prop_id"])
        tier_workflow_service.initialize_tier_workflow_for_booking(
            db, b2, ex2, property_obj=prop, triage=_sample_tier2_triage()
        )
        d2 = dict(ex2.data)
        wf2 = dict(d2["workflow"])
        offers2 = [dict(o) for o in wf2["offers"]]
        expired_first_id = int(offers2[0]["technician_id"])
        offers2[0]["expires_at"] = (datetime.now(timezone.utc) - timedelta(minutes=5)).isoformat()
        wf2["offers"] = offers2
        d2["workflow"] = wf2
        ex2.data = d2
        flag_modified(ex2, "data")
        db.commit()
        bid2 = b2.id

    barrier_b = threading.Barrier(2)

    def _race_sweep_vs_accept(action: str):
        barrier_b.wait(timeout=10)
        with mysql_session_factory() as thread_db:
            try:
                if action == "sweep":
                    tier_workflow_service.sweep_expired_workflow_offers_for_open_bookings(
                        thread_db, [bid2]
                    )
                    return "swept"
                tech = thread_db.get(User, expired_first_id)
                tier_workflow_service.respond_to_job_offer(
                    thread_db, bid2, tech, decision="accept"
                )
                return "accepted"
            except Exception as exc:
                thread_db.rollback()
                return f"err:{getattr(exc, 'status_code', type(exc).__name__)}"

    with ThreadPoolExecutor(max_workers=2) as pool:
        outcomes_b = list(pool.map(_race_sweep_vs_accept, ["sweep", "accept"]))

    assert "accepted" not in outcomes_b
    with mysql_session_factory() as db:
        fb2 = db.get(MaintenanceRequest, bid2)
        wf_final2 = db.get(JobExtra, bid2).data["workflow"]
        assert fb2.status == "open"
        assert fb2.assigned_to is None
        assert wf_final2["repair_authorized"] is False
        assert len(wf_final2["offers"]) == 2
        assert wf_final2["offers"][0]["status"] == "expired"
        assert wf_final2["offers"][1]["status"] == "offered"


def test_mysql_innodb_concurrent_cancel_vs_approvals_race(
    mysql_session_factory, monkeypatch
):
    """Concurrent cancel_workflow_booking vs tenant/owner approvals serializes cleanly without leaving stale approvals."""
    monkeypatch.setattr(tier_workflow_service, "_booking_mutex", lambda _bid: nullcontext())
    seed = _seed_mysql_fixture(mysql_session_factory)

    # Case A: Tier 2 cancel vs record_tenant_approval
    with mysql_session_factory() as db:
        b_t2 = MaintenanceRequest(
            raised_by=seed["tenant_id"],
            property_id=seed["prop_id"],
            service_type="electrician",
            title="Tier 2 cancel vs tenant approval",
            description="Water near outlet",
            address="100 InnoDB Way",
            status="open",
            priority="urgent",
        )
        db.add(b_t2)
        db.flush()
        ex_t2 = JobExtra(booking_id=b_t2.id, data={})
        db.add(ex_t2)
        prop = db.get(Property, seed["prop_id"])
        tier_workflow_service.initialize_tier_workflow_for_booking(
            db, b_t2, ex_t2, property_obj=prop, triage=_sample_tier2_triage()
        )
        db.commit()
        bid_t2 = b_t2.id

    barrier_t2 = threading.Barrier(2)

    def _race_cancel_vs_tenant_approval(mode: str):
        barrier_t2.wait(timeout=10)
        with mysql_session_factory() as thread_db:
            tenant = thread_db.get(User, seed["tenant_id"])
            try:
                if mode == "cancel":
                    tier_workflow_service.cancel_workflow_booking(
                        thread_db, bid_t2, tenant, reason="Cancelled by tenant", commit=True
                    )
                    return "cancelled"
                tier_workflow_service.record_tenant_approval(
                    thread_db, bid_t2, tenant, decision="approved"
                )
                return "approved"
            except Exception as exc:
                thread_db.rollback()
                return f"err:{getattr(exc, 'status_code', type(exc).__name__)}"

    with ThreadPoolExecutor(max_workers=2) as pool:
        res_t2 = list(pool.map(_race_cancel_vs_tenant_approval, ["cancel", "approve"]))

    assert "cancelled" in res_t2
    with mysql_session_factory() as db:
        fb_t2 = db.get(MaintenanceRequest, bid_t2)
        wf_t2 = db.get(JobExtra, bid_t2).data["workflow"]
        assert fb_t2.status == "cancelled"
        assert fb_t2.assigned_to is None
        assert wf_t2["workflow_status"] == "cancelled"
        assert wf_t2["repair_authorized"] is False
        if "err:409" in res_t2:
            assert wf_t2["tenant_approval_status"] != "approved"
        tenant = db.get(User, seed["tenant_id"])
        with pytest.raises(Exception) as exc_info:
            tier_workflow_service.record_tenant_approval(db, bid_t2, tenant, decision="approved")
        assert getattr(exc_info.value, "status_code", None) == 409

    # Case B: Tier 3 cancel vs record_owner_approval
    with mysql_session_factory() as db:
        b_t3 = MaintenanceRequest(
            raised_by=seed["tenant_id"],
            property_id=seed["prop_id"],
            service_type="electrician",
            title="Tier 3 cancel vs owner approval",
            description="Loose wall switch",
            address="100 InnoDB Way",
            status="open",
            priority="normal",
        )
        db.add(b_t3)
        db.flush()
        ex_t3 = JobExtra(booking_id=b_t3.id, data={})
        db.add(ex_t3)
        prop = db.get(Property, seed["prop_id"])
        tier_workflow_service.initialize_tier_workflow_for_booking(
            db, b_t3, ex_t3, property_obj=prop, triage=_sample_tier3_triage()
        )
        db.commit()
        bid_t3 = b_t3.id

    barrier_t3 = threading.Barrier(2)

    def _race_cancel_vs_owner_approval(mode: str):
        barrier_t3.wait(timeout=10)
        with mysql_session_factory() as thread_db:
            try:
                if mode == "cancel":
                    tenant = thread_db.get(User, seed["tenant_id"])
                    tier_workflow_service.cancel_workflow_booking(
                        thread_db, bid_t3, tenant, reason="Cancelled before owner approval", commit=True
                    )
                    return "cancelled"
                owner = thread_db.get(User, seed["owner_id"])
                tier_workflow_service.record_owner_approval(
                    thread_db, bid_t3, owner, decision="approved"
                )
                return "approved"
            except Exception as exc:
                thread_db.rollback()
                return f"err:{getattr(exc, 'status_code', type(exc).__name__)}"

    with ThreadPoolExecutor(max_workers=2) as pool:
        res_t3 = list(pool.map(_race_cancel_vs_owner_approval, ["cancel", "approve"]))

    assert "cancelled" in res_t3
    with mysql_session_factory() as db:
        fb_t3 = db.get(MaintenanceRequest, bid_t3)
        wf_t3 = db.get(JobExtra, bid_t3).data["workflow"]
        assert fb_t3.status == "cancelled"
        assert fb_t3.assigned_to is None
        assert wf_t3["workflow_status"] == "cancelled"
        assert wf_t3["repair_authorized"] is False
        if "err:409" in res_t3:
            assert wf_t3["owner_approval_status"] != "approved"
        owner = db.get(User, seed["owner_id"])
        with pytest.raises(Exception) as exc_info:
            tier_workflow_service.record_owner_approval(db, bid_t3, owner, decision="approved")
        assert getattr(exc_info.value, "status_code", None) == 409


def test_mysql_innodb_concurrent_triage_retry_no_duplicates_and_preserves_extra(
    mysql_session_factory, monkeypatch
):
    """Concurrent POST /api/ai/bookings/{id}/triage/retry produces zero duplicates, consistent state, and preserves extra JSON keys."""
    from app.routers import ai as ai_router

    monkeypatch.setattr(tier_workflow_service, "_booking_mutex", lambda _bid: nullcontext())
    monkeypatch.setattr(ai_router, "_booking_mutex", lambda _bid: nullcontext())

    def _override_get_db():
        with mysql_session_factory() as db:
            yield db

    app.dependency_overrides[get_db] = _override_get_db

    llm_barrier = threading.Barrier(2)

    def _mock_triage(_text: str) -> ComplaintTriageResult:
        try:
            llm_barrier.wait(timeout=2)
        except threading.BrokenBarrierError:
            pass
        return _sample_tier1_triage()

    monkeypatch.setattr(ai_router, "run_complaint_triage", _mock_triage)

    try:
        seed = _seed_mysql_fixture(mysql_session_factory)
        with mysql_session_factory() as db:
            booking = MaintenanceRequest(
                raised_by=seed["tenant_id"],
                property_id=seed["prop_id"],
                service_type="general",
                title="Exposed sparking breaker",
                description="Live sparks coming out of the main kitchen switchboard.",
                address="100 InnoDB Way",
                status="open",
                priority="normal",
            )
            db.add(booking)
            db.flush()
            extra = JobExtra(
                booking_id=booking.id,
                data={
                    "custom_note": "preserve-me",
                    "audit_flag": 42,
                    "ai_triage": {
                        "processing_status": "failed",
                        "retryable": True,
                        "unit_id": seed["unit_id"],
                        "property_id": seed["prop_id"],
                    },
                    "workflow": {
                        "initialized": True,
                        "tier": None,
                        "processing_status": "failed",
                        "retryable": True,
                        "retry_count": 0,
                        "workflow_status": "failed",
                    },
                },
            )
            db.add(extra)
            db.commit()
            bid = booking.id

        tenant_token = create_token(seed["tenant_id"], Role.tenant.value)
        http_barrier = threading.Barrier(2)

        def _post_retry(_idx: int):
            with TestClient(app) as client:
                http_barrier.wait(timeout=10)
                return client.post(
                    f"/api/ai/bookings/{bid}/triage/retry",
                    headers={"Authorization": f"Bearer {tenant_token}"},
                )

        with ThreadPoolExecutor(max_workers=2) as pool:
            responses = list(pool.map(_post_retry, [1, 2]))

        assert [r.status_code for r in responses] == [200, 200]
        body0 = responses[0].json()
        body1 = responses[1].json()
        assert body0["booking_id"] == bid
        assert body1["booking_id"] == bid
        assert body0["tier"] == tier_workflow_service.TIER_1
        assert body1["tier"] == tier_workflow_service.TIER_1
        assert body0["processing_status"] == "completed"
        assert body1["processing_status"] == "completed"
        assert body0["workflow"]["workflow_status"] == body1["workflow"]["workflow_status"]
        assert body0["workflow"]["retryable"] is False and body1["workflow"]["retryable"] is False
        assert body0["workflow"]["emergency_escalation_active"] is True
        assert body1["workflow"]["emergency_escalation_active"] is True
        assert body0["service_type"] == body1["service_type"] == "electrician"
        assert body0["priority"] == body1["priority"] == "urgent"

        with mysql_session_factory() as db:
            assert db.query(MaintenanceRequest).count() == 1
            assert db.query(JobExtra).count() == 1
            saved_ex = db.get(JobExtra, bid)
            assert saved_ex.data["custom_note"] == "preserve-me"
            assert saved_ex.data["audit_flag"] == 42
            assert saved_ex.data["ai_triage"]["processing_status"] == "completed"
            assert saved_ex.data["workflow"]["processing_status"] == "completed"
            assert saved_ex.data["workflow"]["retry_count"] == 1
    finally:
        app.dependency_overrides.clear()


def test_mysql_innodb_concurrent_triage_init_vs_claim_open_job_locked(
    mysql_session_factory, monkeypatch
):
    """Locked claim_open_job_locked prevents bypassing a concurrently initialized Tier 3 workflow while supporting un-triaged legacy claims."""
    monkeypatch.setattr(tier_workflow_service, "_booking_mutex", lambda _bid: nullcontext())
    seed = _seed_mysql_fixture(mysql_session_factory)

    # First verify un-triaged legacy open booking with no workflow CAN be claimed
    with mysql_session_factory() as db:
        legacy_b = MaintenanceRequest(
            raised_by=seed["tenant_id"],
            property_id=seed["prop_id"],
            service_type="electrician",
            title="Legacy un-triaged job",
            description="Standard switch check",
            address="100 InnoDB Way",
            status="open",
            priority="normal",
        )
        db.add(legacy_b)
        db.commit()
        legacy_id = legacy_b.id
        tech1 = db.get(User, seed["tech1_id"])
        claimed = tier_workflow_service.claim_open_job_locked(db, legacy_id, tech1)
        assert claimed.status == "assigned"
        assert claimed.assigned_to == seed["tech1_id"]

    # Now race Tier 3 workflow initialization (using tech2 only? No, tech2 is free since tech1 claimed legacy_b!)
    # against claim_open_job_locked by tech2 on a fresh open booking.
    with mysql_session_factory() as db:
        race_b = MaintenanceRequest(
            raised_by=seed["tenant_id"],
            property_id=seed["prop_id"],
            service_type="electrician",
            title="Concurrent Tier 3 init vs claim race",
            description="Minor outlet issue",
            address="100 InnoDB Way",
            status="open",
            priority="normal",
        )
        db.add(race_b)
        db.commit()
        race_bid = race_b.id

    barrier = threading.Barrier(2)

    def _race_init_or_claim(mode: str):
        barrier.wait(timeout=10)
        with mysql_session_factory() as thread_db:
            try:
                if mode == "init_t3":
                    b_locked = tier_workflow_service._lock_booking_row(thread_db, race_bid)
                    if b_locked.status != "open":
                        thread_db.rollback()
                        return "skipped_already_claimed"
                    ex = tier_workflow_service._get_or_create_locked_job_extra_row(
                        thread_db, race_bid, create_if_missing=True
                    )
                    prop = thread_db.get(Property, seed["prop_id"])
                    tier_workflow_service.initialize_tier_workflow_for_booking(
                        thread_db,
                        b_locked,
                        ex,
                        property_obj=prop,
                        triage=_sample_tier3_triage(),
                    )
                    thread_db.commit()
                    return "t3_initialized"
                tech2 = thread_db.get(User, seed["tech2_id"])
                tier_workflow_service.claim_open_job_locked(thread_db, race_bid, tech2)
                return "claimed"
            except Exception as exc:
                thread_db.rollback()
                return f"err:{getattr(exc, 'status_code', type(exc).__name__)}"

    with ThreadPoolExecutor(max_workers=2) as pool:
        outcomes = list(pool.map(_race_init_or_claim, ["init_t3", "claim"]))

    with mysql_session_factory() as db:
        fb = db.get(MaintenanceRequest, race_bid)
        ex = db.get(JobExtra, race_bid)
        if "t3_initialized" in outcomes:
            # Tier 3 won lock first -> claim_open_job_locked MUST NOT bypass Tier 3 approvals!
            assert fb.status == "open"
            assert fb.assigned_to is None
            assert ex.data["workflow"]["repair_authorized"] is False
            assert any(r in ("err:403", "err:409") for r in outcomes)
            # Subsequent claim attempt must also be rejected cleanly
            tech2 = db.get(User, seed["tech2_id"])
            with pytest.raises(Exception) as exc_info:
                tier_workflow_service.claim_open_job_locked(db, race_bid, tech2)
            assert getattr(exc_info.value, "status_code", None) in (403, 409)
        else:
            assert fb.status == "assigned"
            assert fb.assigned_to == seed["tech2_id"]


def test_mysql_innodb_concurrent_predictive_maintenance_non_blocking_and_read_only(
    mysql_session_factory, monkeypatch
):
    """Concurrent predictive maintenance requests neither deadlock nor mutate concurrent Tier 2 workflow state."""
    from agents.predictive_agent import (
        PredictiveMaintenanceRecommendation,
        PredictiveMaintenanceReport,
    )
    from app.routers import ai as ai_router
    from app.services import ai_predictive_service

    ai_predictive_service.reset_predictive_rate_limiter()
    monkeypatch.setattr(tier_workflow_service, "_booking_mutex", lambda _bid: nullcontext())
    monkeypatch.setenv("PREDICTIVE_RATE_LIMIT_MAX_REQUESTS", "20")

    def _override_get_db():
        with mysql_session_factory() as db:
            yield db

    app.dependency_overrides[get_db] = _override_get_db

    llm_barrier = threading.Barrier(2)

    def _mock_predictive(property_id, history_records, *, llm=None):
        try:
            llm_barrier.wait(timeout=3)
        except threading.BrokenBarrierError:
            pass
        cids = [r.complaint_id for r in history_records]
        return PredictiveMaintenanceReport(
            property_id=property_id,
            analyzed_record_count=len(history_records),
            recommendations=[
                PredictiveMaintenanceRecommendation(
                    property_id=property_id,
                    issue_type="electrical",
                    maintenance_pattern="recurring_electrical_fault",
                    supporting_evidence=[f"Complaint {cid}: electrical" for cid in cids],
                    supporting_complaint_ids=cids,
                    risk_level="medium",
                    suggested_preventive_action="Schedule preventive panel check; cause unconfirmed.",
                )
            ]
            if len(cids) >= 2
            else [],
        )

    monkeypatch.setattr(ai_predictive_service, "analyze_predictive_history", _mock_predictive)

    try:
        seed = _seed_mysql_fixture(mysql_session_factory)
        with mysql_session_factory() as db:
            prop = db.get(Property, seed["prop_id"])
            b1 = MaintenanceRequest(
                raised_by=seed["tenant_id"],
                property_id=prop.id,
                service_type="electrician",
                title="Breaker trip 1",
                description="Breaker keeps tripping.",
                address="100 InnoDB Way",
                status="completed",
                priority="urgent",
            )
            b2 = MaintenanceRequest(
                raised_by=seed["tenant_id"],
                property_id=prop.id,
                service_type="electrician",
                title="Breaker trip 2",
                description="Kitchen breaker tripped again.",
                address="100 InnoDB Way",
                status="open",
                priority="urgent",
            )
            db.add_all([b1, b2])
            db.flush()
            ex1 = JobExtra(booking_id=b1.id, data={})
            ex2 = JobExtra(booking_id=b2.id, data={})
            db.add_all([ex1, ex2])
            db.flush()
            tier2 = _sample_tier2_triage()
            tier_workflow_service.initialize_tier_workflow_for_booking(
                db, b1, ex1, property_obj=prop, triage=tier2
            )
            tier_workflow_service.initialize_tier_workflow_for_booking(
                db, b2, ex2, property_obj=prop, triage=tier2
            )
            # Mark b1 completed historically while keeping b2 active for concurrent workflow race
            b1.status = "completed"
            b1.assigned_to = seed["tech1_id"]
            db.commit()
            wf2 = db.get(JobExtra, b2.id).data["workflow"]
            offered_tech_id = int(wf2["active_offer_technician_id"])
            db.commit()
            prop_id = prop.id
            b2_id = b2.id

        owner_tok = create_token(seed["owner_id"], Role.owner.value)
        race_barrier = threading.Barrier(3)

        def _worker(kind: str):
            if kind in ("pred1", "pred2"):
                with TestClient(app) as client:
                    race_barrier.wait(timeout=10)
                    r = client.post(
                        f"/api/ai/properties/{prop_id}/predictive-maintenance",
                        headers={"Authorization": f"Bearer {owner_tok}"},
                    )
                    return kind, r.status_code, r.json()
            race_barrier.wait(timeout=10)
            with mysql_session_factory() as thread_db:
                tenant = thread_db.get(User, seed["tenant_id"])
                tech = thread_db.get(User, offered_tech_id)
                tier_workflow_service.record_tenant_approval(
                    thread_db, b2_id, tenant, decision="approved"
                )
                tier_workflow_service.respond_to_job_offer(
                    thread_db, b2_id, tech, decision="accept"
                )
                return kind, 200, None

        with ThreadPoolExecutor(max_workers=3) as pool:
            results = list(pool.map(_worker, ["pred1", "pred2", "workflow"]))

        for kind, status_code, payload in results:
            assert status_code == 200, f"{kind} failed with {status_code}"
            if kind.startswith("pred"):
                assert payload["history_status"] == "analyzed"
                assert payload["analyzed_record_count"] == 2
                assert payload["repair_job_created"] is False
                assert payload["technician_dispatched"] is False
                assert payload["approval_granted"] is False
                assert payload["passport_mutated"] is False
                assert payload["active_emergencies_unaffected"] is True

        with mysql_session_factory() as db:
            final_b2 = db.get(MaintenanceRequest, b2_id)
            final_wf2 = db.get(JobExtra, b2_id).data["workflow"]
            assert final_b2.status == "assigned"
            assert final_b2.assigned_to == offered_tech_id
            assert final_wf2["repair_authorized"] is True
            assert final_wf2["tenant_approval_status"] == "approved"
    finally:
        app.dependency_overrides.clear()
        ai_predictive_service.reset_predictive_rate_limiter()


def test_mysql_innodb_concurrent_predictive_maintenance_alongside_tier1_emergency(
    mysql_session_factory, monkeypatch
):
    """Concurrent predictive maintenance requests neither block nor mutate active Tier 1 emergency workflow & notifications."""
    from agents.predictive_agent import (
        PredictiveMaintenanceRecommendation,
        PredictiveMaintenanceReport,
    )
    from app.services import ai_predictive_service

    ai_predictive_service.reset_predictive_rate_limiter()
    monkeypatch.setattr(tier_workflow_service, "_booking_mutex", lambda _bid: nullcontext())
    monkeypatch.setenv("PREDICTIVE_RATE_LIMIT_MAX_REQUESTS", "20")

    def _override_get_db():
        with mysql_session_factory() as db:
            yield db

    app.dependency_overrides[get_db] = _override_get_db

    llm_barrier = threading.Barrier(2)

    def _mock_predictive(property_id, history_records, *, llm=None):
        try:
            llm_barrier.wait(timeout=3)
        except threading.BrokenBarrierError:
            pass
        cids = [r.complaint_id for r in history_records]
        return PredictiveMaintenanceReport(
            property_id=property_id,
            analyzed_record_count=len(history_records),
            recommendations=[
                PredictiveMaintenanceRecommendation(
                    property_id=property_id,
                    issue_type="electrical",
                    maintenance_pattern="recurring_electrical_hazard",
                    supporting_evidence=[f"Complaint {cid}: electrical" for cid in cids],
                    supporting_complaint_ids=cids,
                    risk_level="high",
                    suggested_preventive_action="Schedule electrical riser inspection; cause unconfirmed.",
                )
            ]
            if len(cids) >= 2
            else [],
        )

    monkeypatch.setattr(ai_predictive_service, "analyze_predictive_history", _mock_predictive)

    try:
        seed = _seed_mysql_fixture(mysql_session_factory)
        with mysql_session_factory() as db:
            prop = db.get(Property, seed["prop_id"])
            b1 = MaintenanceRequest(
                raised_by=seed["tenant_id"],
                property_id=prop.id,
                service_type="electrician",
                title="Prior switch fault",
                description="Main switch warmed up.",
                address="100 InnoDB Way",
                status="completed",
                priority="urgent",
            )
            b2 = MaintenanceRequest(
                raised_by=seed["tenant_id"],
                property_id=prop.id,
                service_type="electrician",
                title="Live sparking panel emergency",
                description="Water pouring over live breaker panel with sparks!",
                address="100 InnoDB Way",
                status="open",
                priority="urgent",
            )
            db.add_all([b1, b2])
            db.flush()
            ex1 = JobExtra(booking_id=b1.id, data={})
            ex2 = JobExtra(booking_id=b2.id, data={})
            db.add_all([ex1, ex2])
            db.flush()
            tier_workflow_service.initialize_tier_workflow_for_booking(
                db, b1, ex1, property_obj=prop, triage=_sample_tier2_triage()
            )
            tier_workflow_service.initialize_tier_workflow_for_booking(
                db, b2, ex2, property_obj=prop, triage=_sample_tier1_triage()
            )
            b1.status = "completed"
            b1.assigned_to = seed["tech2_id"]
            db.commit()
            initial_notifications = list(db.get(JobExtra, b2.id).data["notifications"])
            prop_id = prop.id
            b2_id = b2.id

        owner_tok = create_token(seed["owner_id"], Role.owner.value)
        race_barrier = threading.Barrier(3)

        def _worker(kind: str):
            if kind in ("pred1", "pred2"):
                with TestClient(app) as client:
                    race_barrier.wait(timeout=10)
                    r = client.post(
                        f"/api/ai/properties/{prop_id}/predictive-maintenance",
                        headers={"Authorization": f"Bearer {owner_tok}"},
                    )
                    return kind, r.status_code, r.json()
            race_barrier.wait(timeout=10)
            with mysql_session_factory() as thread_db:
                tech1 = thread_db.get(User, seed["tech1_id"])
                out_wf = tier_workflow_service.accept_workflow_job_from_pool(
                    thread_db, b2_id, tech1
                )
                return kind, 200, out_wf

        with ThreadPoolExecutor(max_workers=3) as pool:
            results = list(pool.map(_worker, ["pred1", "pred2", "tier1_accept"]))

        for kind, status_code, payload in results:
            assert status_code == 200, f"{kind} failed with {status_code}"
            if kind.startswith("pred"):
                assert payload["history_status"] == "analyzed"
                assert payload["analyzed_record_count"] == 2
                assert payload["repair_job_created"] is False
                assert payload["technician_dispatched"] is False
                assert payload["approval_granted"] is False
                assert payload["passport_mutated"] is False
                assert payload["active_emergencies_unaffected"] is True

        with mysql_session_factory() as db:
            final_b2 = db.get(MaintenanceRequest, b2_id)
            final_ex2 = db.get(JobExtra, b2_id)
            final_wf2 = final_ex2.data["workflow"]
            assert final_b2.status == "assigned"
            assert final_b2.assigned_to == seed["tech1_id"]
            assert final_wf2["tier"] == tier_workflow_service.TIER_1
            assert final_wf2["emergency_escalation_active"] is True
            assert final_wf2["platform_emergency_alert_required"] is True
            assert final_wf2["owner_notified"] is True
            assert final_wf2["repair_authorized"] is True
            assert len(final_ex2.data["notifications"]) >= len(initial_notifications)
            assert (
                final_ex2.data["notifications"][: len(initial_notifications)]
                == initial_notifications
            )
            tier_workflow_service.assert_repair_start_authorized(db, final_b2)
    finally:
        app.dependency_overrides.clear()
        ai_predictive_service.reset_predictive_rate_limiter()



def test_mysql_innodb_concurrent_predictive_maintenance_alongside_tier3_workflow(
    mysql_session_factory, monkeypatch
):
    """Concurrent predictive maintenance requests neither block nor corrupt Tier 3 approvals, offers, or repair authorization."""
    from agents.predictive_agent import (
        PredictiveMaintenanceRecommendation,
        PredictiveMaintenanceReport,
    )
    from app.services import ai_predictive_service

    ai_predictive_service.reset_predictive_rate_limiter()
    monkeypatch.setattr(tier_workflow_service, "_booking_mutex", lambda _bid: nullcontext())
    monkeypatch.setenv("PREDICTIVE_RATE_LIMIT_MAX_REQUESTS", "20")

    def _override_get_db():
        with mysql_session_factory() as db:
            yield db

    app.dependency_overrides[get_db] = _override_get_db

    llm_barrier = threading.Barrier(2)

    def _mock_predictive(property_id, history_records, *, llm=None):
        try:
            llm_barrier.wait(timeout=3)
        except threading.BrokenBarrierError:
            pass
        cids = [r.complaint_id for r in history_records]
        return PredictiveMaintenanceReport(
            property_id=property_id,
            analyzed_record_count=len(history_records),
            recommendations=[
                PredictiveMaintenanceRecommendation(
                    property_id=property_id,
                    issue_type="electrical",
                    maintenance_pattern="recurring_routine_switch_wear",
                    supporting_evidence=[f"Complaint {cid}: routine electrical" for cid in cids],
                    supporting_complaint_ids=cids,
                    risk_level="low",
                    suggested_preventive_action="Schedule routine outlet check; cause unconfirmed.",
                )
            ]
            if len(cids) >= 2
            else [],
        )

    monkeypatch.setattr(ai_predictive_service, "analyze_predictive_history", _mock_predictive)

    try:
        seed = _seed_mysql_fixture(mysql_session_factory)
        with mysql_session_factory() as db:
            prop = db.get(Property, seed["prop_id"])
            b1 = MaintenanceRequest(
                raised_by=seed["tenant_id"],
                property_id=prop.id,
                service_type="electrician",
                title="Loose hallway switch 1",
                description="Wall switch faceplate loose.",
                address="100 InnoDB Way",
                status="completed",
                priority="normal",
            )
            b2 = MaintenanceRequest(
                raised_by=seed["tenant_id"],
                property_id=prop.id,
                service_type="electrician",
                title="Loose bedroom switch 2",
                description="Wall switch faceplate cracked slightly.",
                address="100 InnoDB Way",
                status="open",
                priority="normal",
            )
            db.add_all([b1, b2])
            db.flush()
            ex1 = JobExtra(booking_id=b1.id, data={})
            ex2 = JobExtra(booking_id=b2.id, data={})
            db.add_all([ex1, ex2])
            db.flush()
            tier_workflow_service.initialize_tier_workflow_for_booking(
                db, b1, ex1, property_obj=prop, triage=_sample_tier3_triage()
            )
            tier_workflow_service.initialize_tier_workflow_for_booking(
                db, b2, ex2, property_obj=prop, triage=_sample_tier3_triage()
            )
            b1.status = "completed"
            b1.assigned_to = seed["tech2_id"]
            db.commit()
            wf2_init = db.get(JobExtra, b2.id).data["workflow"]
            offered_tech_id = int(wf2_init["active_offer_technician_id"])
            prop_id = prop.id
            b2_id = b2.id

        owner_tok = create_token(seed["owner_id"], Role.owner.value)

        # Phase A: Race two predictive calls concurrently with Tier 3 tenant & owner approvals
        phase_a_barrier = threading.Barrier(4)

        def _worker_a(kind: str):
            if kind in ("pred1", "pred2"):
                with TestClient(app) as client:
                    phase_a_barrier.wait(timeout=10)
                    r = client.post(
                        f"/api/ai/properties/{prop_id}/predictive-maintenance",
                        headers={"Authorization": f"Bearer {owner_tok}"},
                    )
                    return kind, r.status_code, r.json()
            phase_a_barrier.wait(timeout=10)
            with mysql_session_factory() as thread_db:
                if kind == "tenant_approve":
                    tenant = thread_db.get(User, seed["tenant_id"])
                    tier_workflow_service.record_tenant_approval(
                        thread_db, b2_id, tenant, decision="approved"
                    )
                else:
                    owner = thread_db.get(User, seed["owner_id"])
                    tier_workflow_service.record_owner_approval(
                        thread_db, b2_id, owner, decision="approved"
                    )
                return kind, 200, None

        with ThreadPoolExecutor(max_workers=4) as pool:
            res_a = list(
                pool.map(_worker_a, ["pred1", "pred2", "tenant_approve", "owner_approve"])
            )

        for kind, status_code, payload in res_a:
            assert status_code == 200, f"{kind} failed with {status_code}"
            if kind.startswith("pred"):
                assert payload["repair_job_created"] is False
                assert payload["approval_granted"] is False

        # Before technician offer acceptance, repair_authorized MUST still be False!
        with mysql_session_factory() as db:
            mid_b2 = db.get(MaintenanceRequest, b2_id)
            mid_wf2 = db.get(JobExtra, b2_id).data["workflow"]
            assert mid_b2.status == "open"
            assert mid_b2.assigned_to is None
            assert mid_wf2["tenant_approval_status"] == "approved"
            assert mid_wf2["owner_approval_status"] == "approved"
            assert mid_wf2["repair_authorized"] is False
            with pytest.raises(Exception) as exc_info:
                tier_workflow_service.assert_repair_start_authorized(db, mid_b2)
            assert getattr(exc_info.value, "status_code", None) == 409

        # Phase B: Race concurrent predictive request with Tier 3 technician acceptance
        phase_b_barrier = threading.Barrier(2)

        def _worker_b(kind: str):
            if kind == "pred3":
                with TestClient(app) as client:
                    phase_b_barrier.wait(timeout=10)
                    r = client.post(
                        f"/api/ai/properties/{prop_id}/predictive-maintenance",
                        headers={"Authorization": f"Bearer {owner_tok}"},
                    )
                    return kind, r.status_code, r.json()
            phase_b_barrier.wait(timeout=10)
            with mysql_session_factory() as thread_db:
                tech = thread_db.get(User, offered_tech_id)
                tier_workflow_service.respond_to_job_offer(
                    thread_db, b2_id, tech, decision="accept"
                )
                return kind, 200, None

        with ThreadPoolExecutor(max_workers=2) as pool:
            res_b = list(pool.map(_worker_b, ["pred3", "tech_accept"]))

        for kind, status_code, payload in res_b:
            assert status_code == 200, f"{kind} failed with {status_code}"
            if kind == "pred3":
                assert payload["repair_job_created"] is False
                assert payload["technician_dispatched"] is False

        with mysql_session_factory() as db:
            final_b2 = db.get(MaintenanceRequest, b2_id)
            final_wf2 = db.get(JobExtra, b2_id).data["workflow"]
            assert final_b2.status == "assigned"
            assert final_b2.assigned_to == offered_tech_id
            assert final_wf2["tier"] == tier_workflow_service.TIER_3
            assert final_wf2["tenant_approval_status"] == "approved"
            assert final_wf2["owner_approval_status"] == "approved"
            assert final_wf2["technician_acceptance_status"] == "accepted"
            assert final_wf2["repair_authorized"] is True
            tier_workflow_service.assert_repair_start_authorized(db, final_b2)
    finally:
        app.dependency_overrides.clear()
        ai_predictive_service.reset_predictive_rate_limiter()


def _make_mysql_test_image(fmt: str = "JPEG", size: tuple[int, int] = (32, 24), color: tuple[int, int, int] = (180, 60, 40)) -> bytes:
    img = Image.new("RGB", size, color)
    buf = io.BytesIO()
    img.save(buf, format=fmt)
    return buf.getvalue()


class _MpStubVisionProvider:
    """Top-level picklable stub VisionProvider for cross-process MySQL concurrency tests."""

    def inspect(
        self,
        images,
        *,
        job_id: str,
        issue_type: str,
        complaint_description=None,
        repair_description=None,
    ):
        from services.visual_inspection_service import (
            DEFAULT_GROQ_VISION_MODEL,
            VisualInspectionResult,
        )

        assert all(
            img.image_format == "webp"
            and img.content_type == "image/webp"
            and img.data_bytes[:4] == b"RIFF"
            for img in images
        )

        return VisualInspectionResult(
            job_id=job_id,
            issue_type=issue_type,
            visual_observations=["Observed visible maintenance condition."],
            before_image_quality="good",
            after_image_quality="good",
            visible_damage=[],
            apparent_repair_improvement="significant",
            evidence_sufficiency="sufficient",
            confidence_score=0.88,
            limitations=["Cannot verify internal condition from photograph."],
            recommended_action="Proceed per maintenance workflow.",
            safety_cleared_by_image=False,
            inspected_image_ids=[img.image_id for img in images],
            model_used=DEFAULT_GROQ_VISION_MODEL,
        )


def _mp_visual_upload_worker(
    mysql_url: str,
    booking_id: int,
    user_id: int,
    user_role: str,
    img_role: str,
    data: bytes,
    uploads_dir_str: str,
    barrier,
    out_queue,
) -> None:
    from app.services import ai_visual_service

    tier_workflow_service._booking_mutex = lambda _bid: nullcontext()
    ai_visual_service._booking_mutex = lambda _bid: nullcontext()
    engine = create_engine(mysql_url, pool_pre_ping=True, pool_size=2, max_overflow=0)
    LocalSession = sessionmaker(bind=engine, autoflush=False, autocommit=False)
    try:
        barrier.wait(timeout=15)
        with LocalSession() as db:
            try:
                meta = ai_visual_service.store_booking_repair_image(
                    db,
                    booking_id=booking_id,
                    role=img_role,
                    data=data,
                    uploaded_by_user_id=user_id,
                    uploaded_by_role=user_role,
                    uploads_dir=uploads_dir_str,
                )
                out_queue.put(("ok", os.getpid(), meta.image_id, meta.deduplicated))
            except Exception as exc:
                db.rollback()
                out_queue.put(("err", os.getpid(), type(exc).__name__, str(exc)))
    except Exception as exc:
        out_queue.put(("fatal", os.getpid(), type(exc).__name__, str(exc)))
    finally:
        engine.dispose()


def _mp_visual_inspect_worker(
    mysql_url: str,
    booking_id: int,
    user_id: int,
    user_role: str,
    uploads_dir_str: str,
    barrier,
    out_queue,
) -> None:
    from app.services import ai_visual_service
    from services.visual_inspection_service import VisualInspectionService

    tier_workflow_service._booking_mutex = lambda _bid: nullcontext()
    ai_visual_service._booking_mutex = lambda _bid: nullcontext()
    engine = create_engine(mysql_url, pool_pre_ping=True, pool_size=2, max_overflow=0)
    LocalSession = sessionmaker(bind=engine, autoflush=False, autocommit=False)
    try:
        barrier.wait(timeout=15)
        with LocalSession() as db:
            try:
                out = ai_visual_service.run_booking_visual_inspection(
                    db,
                    booking_id=booking_id,
                    triggered_by_user_id=user_id,
                    triggered_by_role=user_role,
                    uploads_dir=uploads_dir_str,
                    vision_service=VisualInspectionService(provider=_MpStubVisionProvider()),
                )
                out_queue.put(("ok", os.getpid(), out.inspection_id))
            except Exception as exc:
                db.rollback()
                out_queue.put(("err", os.getpid(), getattr(exc, "status_code", type(exc).__name__), str(exc)))
    except Exception as exc:
        out_queue.put(("fatal", os.getpid(), type(exc).__name__, str(exc)))
    finally:
        engine.dispose()


def test_mysql_multiprocess_concurrent_identical_image_uploads_and_inspection_history(
    mysql_session_factory, tmp_path
):
    """Cross-process InnoDB row locks prevent duplicate metadata on concurrent identical uploads and preserve concurrent inspection history."""
    from app.services import ai_visual_service

    jpeg_bytes = _make_mysql_test_image("JPEG", (48, 36), (190, 50, 40))
    seed = _seed_mysql_fixture(mysql_session_factory)
    with mysql_session_factory() as db:
        booking = MaintenanceRequest(
            raised_by=seed["tenant_id"],
            property_id=seed["prop_id"],
            assigned_to=seed["tech1_id"],
            service_type="electrician",
            title="Wall outlet sparking",
            description="Outlet burnt mark.",
            address="100 InnoDB Way",
            status="in_progress",
            priority="urgent",
        )
        db.add(booking)
        db.flush()
        extra = JobExtra(
            booking_id=booking.id,
            data={"preserved_custom_key": "still_here"},
        )
        db.add(extra)
        db.commit()
        bid = booking.id

    ctx = multiprocessing.get_context("spawn")
    uploads_str = str(tmp_path)

    # 1) Two separate OS processes upload IDENTICAL bytes simultaneously
    b_up = ctx.Barrier(2)
    q_up = ctx.Queue()
    p1 = ctx.Process(
        target=_mp_visual_upload_worker,
        args=(
            TEST_MYSQL_DB_URL, bid, seed["tenant_id"], "tenant", "before",
            jpeg_bytes, uploads_str, b_up, q_up,
        ),
    )
    p2 = ctx.Process(
        target=_mp_visual_upload_worker,
        args=(
            TEST_MYSQL_DB_URL, bid, seed["tech1_id"], "service_provider", "before",
            jpeg_bytes, uploads_str, b_up, q_up,
        ),
    )
    p1.start()
    p2.start()
    p1.join(timeout=30)
    p2.join(timeout=30)
    assert p1.exitcode == 0
    assert p2.exitcode == 0

    up_results = [q_up.get(timeout=5), q_up.get(timeout=5)]
    assert len({r[1] for r in up_results}) == 2
    assert all(r[0] == "ok" for r in up_results)
    assert sorted(bool(r[3]) for r in up_results) == [False, True]
    assert len({r[2] for r in up_results}) == 1

    with mysql_session_factory() as db:
        ex = db.get(JobExtra, bid)
        assert ex.data["preserved_custom_key"] == "still_here"
        assert len(ex.data["repair_images"]) == 1
        img_meta = ex.data["repair_images"][0]
        assert img_meta["image_format"] == "webp"
        assert img_meta["content_type"] == "image/webp"
        assert img_meta["storage_key"].endswith(".webp")
        before_files = list((tmp_path / f"bookings/{bid}/before").iterdir())
        assert len(before_files) == 1 and before_files[0].suffix == ".webp"
        stored_bytes = before_files[0].read_bytes()
        assert img_meta["size_bytes"] == len(stored_bytes)
        assert img_meta["sha256_checksum"] == hashlib.sha256(stored_bytes).hexdigest()

    # 2) Two separate OS processes run visual inspection concurrently
    b_vis = ctx.Barrier(2)
    q_vis = ctx.Queue()
    p3 = ctx.Process(
        target=_mp_visual_inspect_worker,
        args=(TEST_MYSQL_DB_URL, bid, seed["tenant_id"], "tenant", uploads_str, b_vis, q_vis),
    )
    p4 = ctx.Process(
        target=_mp_visual_inspect_worker,
        args=(TEST_MYSQL_DB_URL, bid, seed["tech1_id"], "service_provider", uploads_str, b_vis, q_vis),
    )
    p3.start()
    p4.start()
    p3.join(timeout=30)
    p4.join(timeout=30)
    assert p3.exitcode == 0
    assert p4.exitcode == 0

    vis_results = [q_vis.get(timeout=5), q_vis.get(timeout=5)]
    assert len({r[1] for r in vis_results}) == 2
    assert all(r[0] == "ok" for r in vis_results)
    assert len({r[2] for r in vis_results}) == 2

    with mysql_session_factory() as db:
        ex = db.get(JobExtra, bid)
        assert ex.data["preserved_custom_key"] == "still_here"
        assert len(ex.data["repair_images"]) == 1
        assert len(ex.data["visual_inspection_history"]) == 2
        assert ex.data["visual_inspection_total_count"] == 2
        hist = ai_visual_service.get_booking_visual_inspection_history(db, bid, uploads_dir=tmp_path)
        assert hist.total_inspections_count == 2
        assert len(hist.history) == 2


def test_mysql_innodb_concurrent_image_deletion_and_cancellation_during_inspection(
    mysql_session_factory, tmp_path, monkeypatch
):
    """Deleting an image or cancelling the booking while AI Vision executes aborts persistence cleanly with 409."""
    from app.services import ai_visual_service
    from services.visual_inspection_service import VisualInspectionService

    monkeypatch.setattr(tier_workflow_service, "_booking_mutex", lambda _bid: nullcontext())
    monkeypatch.setattr(ai_visual_service, "_booking_mutex", lambda _bid: nullcontext())

    jpeg_bytes = _make_mysql_test_image("JPEG", (48, 36), (170, 80, 50))
    seed = _seed_mysql_fixture(mysql_session_factory)

    # Case 1: Image deleted while AI Vision is executing -> 409, zero stale inspection persisted
    with mysql_session_factory() as db:
        b1 = MaintenanceRequest(
            raised_by=seed["tenant_id"],
            property_id=seed["prop_id"],
            assigned_to=seed["tech1_id"],
            service_type="electrician",
            title="Deletion during inspection",
            address="100 InnoDB Way",
            status="assigned",
            priority="urgent",
        )
        db.add(b1)
        db.commit()
        db.refresh(b1)
        img1 = ai_visual_service.store_booking_repair_image(
            db, booking_id=b1.id, role="before", data=jpeg_bytes,
            uploaded_by_user_id=seed["tenant_id"], uploaded_by_role="tenant", uploads_dir=tmp_path
        )
        bid1 = b1.id
        iid1 = img1.image_id

    entered_del = threading.Event()
    proceed_del = threading.Event()

    class _PausingProvider(_MpStubVisionProvider):
        def __init__(self, enter_ev, go_ev):
            self._enter = enter_ev
            self._go = go_ev

        def inspect(self, images, *, job_id, issue_type, complaint_description=None, repair_description=None):
            self._enter.set()
            assert self._go.wait(timeout=5)
            return super().inspect(images, job_id=job_id, issue_type=issue_type)

    def _run_paused_inspect(bid, uid, role, enter_ev, go_ev):
        with mysql_session_factory() as thread_db:
            try:
                ai_visual_service.run_booking_visual_inspection(
                    thread_db,
                    booking_id=bid,
                    triggered_by_user_id=uid,
                    triggered_by_role=role,
                    uploads_dir=tmp_path,
                    vision_service=VisualInspectionService(provider=_PausingProvider(enter_ev, go_ev)),
                )
                return "ok"
            except Exception as exc:
                thread_db.rollback()
                return f"err:{getattr(exc, 'status_code', type(exc).__name__)}"

    with ThreadPoolExecutor(max_workers=1) as pool:
        fut1 = pool.submit(_run_paused_inspect, bid1, seed["tech1_id"], "service_provider", entered_del, proceed_del)
        assert entered_del.wait(timeout=5)
        with mysql_session_factory() as del_db:
            del_res = ai_visual_service.delete_booking_repair_image(
                del_db, booking_id=bid1, image_id=iid1, uploads_dir=tmp_path
            )
            assert del_res.deletion_mode == "physical"
        proceed_del.set()
        assert fut1.result(timeout=5) == "err:409"

    with mysql_session_factory() as db:
        ex1 = db.get(JobExtra, bid1)
        assert "visual_inspection" not in (ex1.data or {})

    # Case 2: Booking cancelled during AI Vision -> 409, zero inspection persisted & workflow remains cancelled
    with mysql_session_factory() as db:
        b2 = MaintenanceRequest(
            raised_by=seed["tenant_id"],
            property_id=seed["prop_id"],
            service_type="electrician",
            title="Cancel during inspection",
            address="100 InnoDB Way",
            status="open",
            priority="urgent",
        )
        db.add(b2)
        db.flush()
        ex2 = JobExtra(booking_id=b2.id, data={})
        db.add(ex2)
        db.flush()
        prop = db.get(Property, seed["prop_id"])
        tier_workflow_service.initialize_tier_workflow_for_booking(
            db, b2, ex2, property_obj=prop, triage=_sample_tier2_triage()
        )
        db.commit()
        ai_visual_service.store_booking_repair_image(
            db, booking_id=b2.id, role="before", data=jpeg_bytes,
            uploaded_by_user_id=seed["tenant_id"], uploaded_by_role="tenant", uploads_dir=tmp_path
        )
        bid2 = b2.id

    entered_can = threading.Event()
    proceed_can = threading.Event()

    with ThreadPoolExecutor(max_workers=1) as pool:
        fut2 = pool.submit(_run_paused_inspect, bid2, seed["tenant_id"], "tenant", entered_can, proceed_can)
        assert entered_can.wait(timeout=5)
        with mysql_session_factory() as can_db:
            tenant = can_db.get(User, seed["tenant_id"])
            tier_workflow_service.cancel_workflow_booking(can_db, bid2, tenant, reason="Cancelled mid-vision", commit=True)
        proceed_can.set()
        assert fut2.result(timeout=5) == "err:409"

    with mysql_session_factory() as db:
        fb2 = db.get(MaintenanceRequest, bid2)
        ex2_after = db.get(JobExtra, bid2)
        assert fb2.status == "cancelled"
        assert ex2_after.data["workflow"]["workflow_status"] == "cancelled"
        assert "visual_inspection" not in ex2_after.data


def test_mysql_innodb_interleaved_visual_and_tier1_tier2_tier3_workflows(
    mysql_session_factory, tmp_path, monkeypatch
):
    """Interleaved visual uploads/inspections with Tier 1, Tier 2, and Tier 3 operations never lose JSON keys or corrupt workflow authorization."""
    from app.services import ai_visual_service
    from services.visual_inspection_service import VisualInspectionService

    monkeypatch.setattr(tier_workflow_service, "_booking_mutex", lambda _bid: nullcontext())
    monkeypatch.setattr(ai_visual_service, "_booking_mutex", lambda _bid: nullcontext())

    jpeg_bytes = _make_mysql_test_image("JPEG", (48, 36), (180, 60, 40))
    png_bytes = _make_mysql_test_image("PNG", (48, 36), (30, 140, 210))
    seed = _seed_mysql_fixture(mysql_session_factory)
    with mysql_session_factory() as db:
        prop = db.get(Property, seed["prop_id"])
        b_t1 = MaintenanceRequest(
            raised_by=seed["tenant_id"], property_id=prop.id, service_type="electrician",
            title="Tier 1 interleaved", address="100 InnoDB Way", status="open", priority="urgent",
        )
        b_t2 = MaintenanceRequest(
            raised_by=seed["tenant_id"], property_id=prop.id, service_type="electrician",
            title="Tier 2 interleaved", address="100 InnoDB Way", status="open", priority="urgent",
        )
        b_t3 = MaintenanceRequest(
            raised_by=seed["tenant_id"], property_id=prop.id, service_type="electrician",
            title="Tier 3 interleaved", address="100 InnoDB Way", status="open", priority="normal",
        )
        db.add_all([b_t1, b_t2, b_t3])
        db.flush()
        ex1 = JobExtra(booking_id=b_t1.id, data={})
        ex2 = JobExtra(booking_id=b_t2.id, data={})
        ex3 = JobExtra(booking_id=b_t3.id, data={})
        db.add_all([ex1, ex2, ex3])
        db.flush()
        tier_workflow_service.initialize_tier_workflow_for_booking(db, b_t1, ex1, property_obj=prop, triage=_sample_tier1_triage())
        tier_workflow_service.initialize_tier_workflow_for_booking(db, b_t2, ex2, property_obj=prop, triage=_sample_tier2_triage())
        tier_workflow_service.initialize_tier_workflow_for_booking(db, b_t3, ex3, property_obj=prop, triage=_sample_tier3_triage())
        db.commit()
        # Seed initial 'before' photos on all three bookings so upload + inspection race with workflow updates
        ai_visual_service.store_booking_repair_image(
            db, booking_id=b_t1.id, role="before", data=jpeg_bytes,
            uploaded_by_user_id=seed["tenant_id"], uploaded_by_role="tenant", uploads_dir=tmp_path
        )
        ai_visual_service.store_booking_repair_image(
            db, booking_id=b_t2.id, role="before", data=jpeg_bytes,
            uploaded_by_user_id=seed["tenant_id"], uploaded_by_role="tenant", uploads_dir=tmp_path
        )
        ai_visual_service.store_booking_repair_image(
            db, booking_id=b_t3.id, role="before", data=jpeg_bytes,
            uploaded_by_user_id=seed["tenant_id"], uploaded_by_role="tenant", uploads_dir=tmp_path
        )
        t1_id, t2_id, t3_id = b_t1.id, b_t2.id, b_t3.id
        t2_tech_id = int(db.get(JobExtra, t2_id).data["workflow"]["active_offer_technician_id"])
        t3_tech_id = int(db.get(JobExtra, t3_id).data["workflow"]["active_offer_technician_id"])

    barrier_all = threading.Barrier(6)

    def _op(kind: str):
        barrier_all.wait(timeout=10)
        with mysql_session_factory() as thread_db:
            if kind == "t1_accept":
                tech1 = thread_db.get(User, seed["tech1_id"])
                tier_workflow_service.accept_workflow_job_from_pool(thread_db, t1_id, tech1)
            elif kind == "t1_visual":
                ai_visual_service.store_booking_repair_image(
                    thread_db, booking_id=t1_id, role="before", data=png_bytes,
                    uploaded_by_user_id=seed["tenant_id"], uploaded_by_role="tenant", uploads_dir=tmp_path
                )
                ai_visual_service.run_booking_visual_inspection(
                    thread_db, booking_id=t1_id, triggered_by_user_id=seed["tenant_id"],
                    triggered_by_role="tenant", uploads_dir=tmp_path,
                    vision_service=VisualInspectionService(provider=_MpStubVisionProvider()),
                )
            elif kind == "t2_workflow":
                tenant = thread_db.get(User, seed["tenant_id"])
                tech = thread_db.get(User, t2_tech_id)
                tier_workflow_service.record_tenant_approval(thread_db, t2_id, tenant, decision="approved")
                tier_workflow_service.respond_to_job_offer(thread_db, t2_id, tech, decision="accept")
            elif kind == "t2_visual":
                ai_visual_service.run_booking_visual_inspection(
                    thread_db, booking_id=t2_id, triggered_by_user_id=seed["tenant_id"],
                    triggered_by_role="tenant", uploads_dir=tmp_path,
                    vision_service=VisualInspectionService(provider=_MpStubVisionProvider()),
                )
            elif kind == "t3_workflow":
                tenant = thread_db.get(User, seed["tenant_id"])
                owner = thread_db.get(User, seed["owner_id"])
                tier_workflow_service.record_tenant_approval(thread_db, t3_id, tenant, decision="approved")
                tier_workflow_service.record_owner_approval(thread_db, t3_id, owner, decision="approved")
            elif kind == "t3_visual":
                ai_visual_service.run_booking_visual_inspection(
                    thread_db, booking_id=t3_id, triggered_by_user_id=seed["owner_id"],
                    triggered_by_role="owner", uploads_dir=tmp_path,
                    vision_service=VisualInspectionService(provider=_MpStubVisionProvider()),
                )
            return kind

    with ThreadPoolExecutor(max_workers=6) as pool:
        done = list(
            pool.map(
                _op,
                ["t1_accept", "t1_visual", "t2_workflow", "t2_visual", "t3_workflow", "t3_visual"],
            )
        )
    assert len(done) == 6

    with mysql_session_factory() as db:
        # Tier 1 verified
        fb1 = db.get(MaintenanceRequest, t1_id)
        ex1 = db.get(JobExtra, t1_id)
        assert fb1.status == "assigned" and fb1.assigned_to == seed["tech1_id"]
        assert ex1.data["workflow"]["emergency_escalation_active"] is True
        assert ex1.data["workflow"]["repair_authorized"] is True
        assert ex1.data["visual_inspection"]["safety_cleared_by_image"] is False

        # Tier 2 verified
        fb2 = db.get(MaintenanceRequest, t2_id)
        ex2 = db.get(JobExtra, t2_id)
        assert fb2.status == "assigned" and fb2.assigned_to == t2_tech_id
        assert ex2.data["workflow"]["tenant_approval_status"] == "approved"
        assert ex2.data["workflow"]["repair_authorized"] is True
        assert ex2.data["visual_inspection"]["safety_cleared_by_image"] is False

        # Tier 3 verified: tenant+owner approved concurrently, repair_authorized stays False until tech accepts!
        fb3 = db.get(MaintenanceRequest, t3_id)
        ex3 = db.get(JobExtra, t3_id)
        assert fb3.status == "open" and fb3.assigned_to is None
        assert ex3.data["workflow"]["tenant_approval_status"] == "approved"
        assert ex3.data["workflow"]["owner_approval_status"] == "approved"
        assert ex3.data["workflow"]["repair_authorized"] is False
        assert ex3.data["visual_inspection"]["safety_cleared_by_image"] is False
        tier_workflow_service.respond_to_job_offer(
            db, t3_id, db.get(User, t3_tech_id), decision="accept"
        )
        assert db.get(JobExtra, t3_id).data["workflow"]["repair_authorized"] is True


def test_mysql_innodb_step1c_http_concurrent_uploads_inspect_and_cancellation_race(
    mysql_session_factory, tmp_path, monkeypatch
):
    """Step 1C FastAPI routes handle concurrent uploads, parallel inspection history, and cancellation 409 races on MySQL 8.0 InnoDB."""
    from app.services import ai_visual_service
    from services.visual_inspection_service import VisualInspectionResult, DEFAULT_GROQ_VISION_MODEL

    monkeypatch.setenv("PROPVERSE_UPLOADS_DIR", str(tmp_path))
    monkeypatch.setattr(tier_workflow_service, "_booking_mutex", lambda _bid: nullcontext())
    monkeypatch.setattr(ai_visual_service, "_booking_mutex", lambda _bid: nullcontext())
    ai_visual_service.reset_visual_guards()

    jpeg_bytes = _make_mysql_test_image("JPEG", (64, 48), (185, 70, 50))
    seed = _seed_mysql_fixture(mysql_session_factory)
    with mysql_session_factory() as db:
        prop = db.get(Property, seed["prop_id"])
        booking = MaintenanceRequest(
            raised_by=seed["tenant_id"],
            property_id=prop.id,
            assigned_to=seed["tech1_id"],
            service_type="electrician",
            title="HTTP MySQL concurrency booking",
            description="Panel buzz",
            address="100 InnoDB Way",
            status="assigned",
            priority="urgent",
        )
        db.add(booking)
        db.flush()
        ex = JobExtra(booking_id=booking.id, data={"preserved_http_key": "intact"})
        db.add(ex)
        db.commit()
        bid = booking.id

    tok_tech = create_token(seed["tech1_id"], Role.service_provider.value)
    tok_ten = create_token(seed["tenant_id"], Role.tenant.value)
    tok_own = create_token(seed["owner_id"], Role.owner.value)

    def _override_get_db():
        db = mysql_session_factory()
        try:
            yield db
        finally:
            db.close()

    app.dependency_overrides[get_db] = _override_get_db
    try:
        # 1) Concurrent HTTP uploads of identical JPEG bytes -> 1 WebP file + [False, True] deduplication
        b_up = threading.Barrier(2)

        def _http_upload(_idx: int):
            b_up.wait(timeout=10)
            with TestClient(app) as c:
                return c.post(
                    f"/api/ai/bookings/{bid}/repair-images?role=before&filename=concurrent.jpg",
                    content=jpeg_bytes,
                    headers={"Authorization": f"Bearer {tok_tech}", "Content-Type": "image/jpeg"},
                )

        with ThreadPoolExecutor(max_workers=2) as pool:
            resps = list(pool.map(_http_upload, [0, 1]))
        assert all(r.status_code == 200 for r in resps)
        assert sorted(r.json()["deduplicated"] for r in resps) == [False, True]
        assert len(list((tmp_path / f"bookings/{bid}/before").iterdir())) == 1

        # 2) Concurrent HTTP POST /visual-inspection across tenant, owner, and assigned tech -> 3 history records
        monkeypatch.setattr(
            ai_visual_service,
            "_invoke_vision_service_bounded",
            lambda selected, **kw: VisualInspectionResult(
                job_id=str(kw["booking_id"]),
                issue_type=kw["issue_type"],
                visual_observations=["Concurrent WebP inspection observation."],
                before_image_quality="good",
                after_image_quality="not_provided",
                visible_damage=[],
                apparent_repair_improvement="significant",
                evidence_sufficiency="sufficient",
                confidence_score=0.84,
                limitations=[],
                recommended_action="Proceed.",
                safety_cleared_by_image=False,
                inspected_image_ids=[i.image_id for i in selected],
                model_used=DEFAULT_GROQ_VISION_MODEL,
            ),
        )
        b_ins = threading.Barrier(3)

        def _http_inspect(tok: str):
            b_ins.wait(timeout=10)
            with TestClient(app) as c:
                return c.post(
                    f"/api/ai/bookings/{bid}/visual-inspection",
                    json={},
                    headers={"Authorization": f"Bearer {tok}"},
                )

        with ThreadPoolExecutor(max_workers=3) as pool:
            ins_resps = list(pool.map(_http_inspect, [tok_ten, tok_own, tok_tech]))
        assert all(r.status_code == 200 for r in ins_resps)
        assert all(r.json()["safety_cleared_by_image"] is False for r in ins_resps)
        assert len({r.json()["inspection_id"] for r in ins_resps}) == 3

        with TestClient(app) as c:
            hist = c.get(
                f"/api/ai/bookings/{bid}/visual-inspection",
                headers={"Authorization": f"Bearer {tok_ten}"},
            )
            assert hist.status_code == 200
            assert hist.json()["total_inspections_count"] == 3
            assert len(hist.json()["history"]) == 3

        # 3) HTTP cancellation during Groq Vision execution -> 409 conflict, stale 4th inspection rejected
        entered = threading.Event()
        proceed = threading.Event()

        def _pausing_invoke(selected, **kw):
            entered.set()
            assert proceed.wait(timeout=5)
            return VisualInspectionResult(
                job_id=str(kw["booking_id"]),
                issue_type=kw["issue_type"],
                visual_observations=["Stale observation."],
                before_image_quality="good",
                after_image_quality="not_provided",
                visible_damage=[],
                apparent_repair_improvement="none",
                evidence_sufficiency="partial",
                confidence_score=0.5,
                limitations=[],
                recommended_action="Stop.",
                safety_cleared_by_image=False,
                inspected_image_ids=[i.image_id for i in selected],
                model_used=DEFAULT_GROQ_VISION_MODEL,
            )

        monkeypatch.setattr(ai_visual_service, "_invoke_vision_service_bounded", _pausing_invoke)

        def _single_inspect(tok: str):
            with TestClient(app) as c:
                return c.post(
                    f"/api/ai/bookings/{bid}/visual-inspection",
                    json={},
                    headers={"Authorization": f"Bearer {tok}"},
                )

        with ThreadPoolExecutor(max_workers=1) as pool:
            fut = pool.submit(_single_inspect, tok_ten)
            assert entered.wait(timeout=5)
            with mysql_session_factory() as can_db:
                tenant = can_db.get(User, seed["tenant_id"])
                tier_workflow_service.cancel_workflow_booking(
                    can_db, bid, tenant, reason="Cancelled via HTTP race test", commit=True
                )
            proceed.set()
            race_resp = fut.result(timeout=5)
        assert race_resp.status_code == 409

        with mysql_session_factory() as db:
            final_ex = db.get(JobExtra, bid)
            assert final_ex.data["preserved_http_key"] == "intact"
            assert final_ex.data["visual_inspection_total_count"] == 3
            assert db.get(MaintenanceRequest, bid).status == "cancelled"
    finally:
        app.dependency_overrides.clear()
        ai_visual_service.reset_visual_guards()


# ---------------------------------------------------------------------------
# Phase 2 Step 1.1: MySQL 8.0 Management Authority & Manager Assignment Concurrency
# ---------------------------------------------------------------------------


def _seed_mysql_authority_fixture(mysql_session_factory):
    import uuid
    from app.models import ManagementAuthority, Property, PropertyStatus, Role, User
    from app.security import create_token, hash_password

    suffix = uuid.uuid4().hex[:8]
    with mysql_session_factory() as db:
        owner = User(
            name="MySQL Authority Owner",
            email=f"mysql_auth_owner_{suffix}@example.com",
            phone="5553001",
            password_hash=hash_password("StrongPass123!"),
            role=Role.owner,
            is_active=True,
        )
        mgr1 = User(
            name="MySQL Manager 1",
            email=f"mysql_mgr1_{suffix}@example.com",
            phone="5553002",
            password_hash=hash_password("StrongPass123!"),
            role=Role.manager,
            is_active=True,
        )
        mgr2 = User(
            name="MySQL Manager 2",
            email=f"mysql_mgr2_{suffix}@example.com",
            phone="5553003",
            password_hash=hash_password("StrongPass123!"),
            role=Role.manager,
            is_active=True,
        )
        db.add_all([owner, mgr1, mgr2])
        db.flush()

        prop = Property(
            owner_id=owner.id,
            management_authority=ManagementAuthority.owner,
            title=f"MySQL Authority Prop {suffix}",
            property_type="apartment",
            area="Downtown",
            bedrooms=2,
            rent_amount=3200.0,
            status=PropertyStatus.available,
        )
        db.add(prop)
        db.commit()
        db.refresh(prop)
        return {
            "owner_id": owner.id,
            "mgr1_id": mgr1.id,
            "mgr2_id": mgr2.id,
            "prop_id": prop.id,
            "owner_token": create_token(owner.id, owner.role.value),
            "mgr1_token": create_token(mgr1.id, mgr1.role.value),
            "mgr2_token": create_token(mgr2.id, mgr2.role.value),
        }


def test_mysql_concurrent_manager_assignments_enforce_single_active_record(
    mysql_session_factory, monkeypatch
):
    """Real MySQL InnoDB locks + uq_mgr_assign_one_active_per_property allow strictly one active manager across workers."""
    from contextlib import nullcontext
    from fastapi.testclient import TestClient
    from app import owner_manager_deps
    from app.database import get_db
    from app.main import app
    from app.models import ManagementAuthority, Property
    from app.owner_manager_models import ManagerAssignment

    # Disable process-local mutex to exercise real InnoDB SELECT ... FOR UPDATE serialization.
    monkeypatch.setattr(owner_manager_deps, "property_mutex", lambda _pid: nullcontext())
    seed = _seed_mysql_authority_fixture(mysql_session_factory)
    barrier = threading.Barrier(2)

    def _override_get_db():
        db = mysql_session_factory()
        try:
            yield db
        finally:
            db.close()

    app.dependency_overrides[get_db] = _override_get_db
    try:
        def _assign(mgr_id: int):
            barrier.wait(timeout=10)
            with TestClient(app) as c:
                return c.post(
                    f"/api/v1/properties/{seed['prop_id']}/manager-assignments",
                    headers={"Authorization": f"Bearer {seed['owner_token']}"},
                    json={"manager_id": mgr_id},
                )

        with ThreadPoolExecutor(max_workers=2) as pool:
            resps = list(pool.map(_assign, [seed["mgr1_id"], seed["mgr2_id"]]))
        assert all(r.status_code == 201 for r in resps)

        with mysql_session_factory() as verify_db:
            active_rows = (
                verify_db.query(ManagerAssignment)
                .filter(
                    ManagerAssignment.property_id == seed["prop_id"],
                    ManagerAssignment.status == "active",
                )
                .all()
            )
            prop = verify_db.get(Property, seed["prop_id"])
            assert len(active_rows) == 1
            assert prop.manager_id == active_rows[0].manager_id
            assert prop.management_authority == ManagementAuthority.owner
    finally:
        app.dependency_overrides.clear()



def test_mysql_concurrent_assignment_and_removal_stay_consistent(
    mysql_session_factory, monkeypatch
):
    """Concurrent assign and PUT manager_id=None serialize cleanly without orphaned active rows."""
    from contextlib import nullcontext
    from fastapi.testclient import TestClient
    from app import owner_manager_deps
    from app.database import get_db
    from app.main import app
    from app.models import ManagementAuthority, Property
    from app.owner_manager_models import ManagerAssignment

    monkeypatch.setattr(owner_manager_deps, "property_mutex", lambda _pid: nullcontext())
    seed = _seed_mysql_authority_fixture(mysql_session_factory)
    barrier = threading.Barrier(2)

    def _override_get_db():
        db = mysql_session_factory()
        try:
            yield db
        finally:
            db.close()

    app.dependency_overrides[get_db] = _override_get_db
    try:
        with TestClient(app) as c:
            assert (
                c.post(
                    f"/api/v1/properties/{seed['prop_id']}/manager-assignments",
                    headers={"Authorization": f"Bearer {seed['owner_token']}"},
                    json={"manager_id": seed["mgr1_id"]},
                ).status_code
                == 201
            )

        def _reassign():
            barrier.wait(timeout=10)
            with TestClient(app) as c:
                return c.post(
                    f"/api/v1/properties/{seed['prop_id']}/manager-assignments",
                    headers={"Authorization": f"Bearer {seed['owner_token']}"},
                    json={"manager_id": seed["mgr2_id"]},
                ).status_code

        def _remove():
            barrier.wait(timeout=10)
            with TestClient(app) as c:
                return c.put(
                    f"/api/properties/{seed['prop_id']}",
                    headers={"Authorization": f"Bearer {seed['owner_token']}"},
                    json={"manager_id": None},
                ).status_code

        with ThreadPoolExecutor(max_workers=2) as pool:
            f1 = pool.submit(_reassign)
            f2 = pool.submit(_remove)
            assert f1.result(timeout=10) == 201
            assert f2.result(timeout=10) == 200

        with mysql_session_factory() as verify_db:
            active_rows = (
                verify_db.query(ManagerAssignment)
                .filter(
                    ManagerAssignment.property_id == seed["prop_id"],
                    ManagerAssignment.status == "active",
                )
                .all()
            )
            prop = verify_db.get(Property, seed["prop_id"])
            assert len(active_rows) <= 1
            if active_rows:
                assert prop.manager_id == active_rows[0].manager_id
            else:
                assert prop.manager_id is None
            assert prop.management_authority == ManagementAuthority.owner
    finally:
        app.dependency_overrides.clear()


def test_mysql_concurrent_authority_change_and_manager_removal_never_orphan_authority(
    mysql_session_factory, monkeypatch
):
    """Concurrent authority='manager' and /end removal never leave management_authority='manager' without active manager."""
    from contextlib import nullcontext
    from fastapi.testclient import TestClient
    from app import owner_manager_deps
    from app.database import get_db
    from app.main import app
    from app.models import ManagementAuthority, Property
    from app.owner_manager_models import ManagerAssignment

    monkeypatch.setattr(owner_manager_deps, "property_mutex", lambda _pid: nullcontext())
    seed = _seed_mysql_authority_fixture(mysql_session_factory)
    barrier = threading.Barrier(2)

    def _override_get_db():
        db = mysql_session_factory()
        try:
            yield db
        finally:
            db.close()

    app.dependency_overrides[get_db] = _override_get_db
    try:
        with TestClient(app) as c:
            created = c.post(
                f"/api/v1/properties/{seed['prop_id']}/manager-assignments",
                headers={"Authorization": f"Bearer {seed['owner_token']}"},
                json={"manager_id": seed["mgr1_id"]},
            )
            assert created.status_code == 201
            assign_id = created.json()["id"]

        def _grant_authority():
            barrier.wait(timeout=10)
            with TestClient(app) as c:
                return c.patch(
                    f"/api/v1/properties/{seed['prop_id']}",
                    headers={"Authorization": f"Bearer {seed['owner_token']}"},
                    json={"management_authority": "manager"},
                ).status_code

        def _end_manager():
            barrier.wait(timeout=10)
            with TestClient(app) as c:
                return c.post(
                    f"/api/v1/manager-assignments/{assign_id}/end",
                    headers={"Authorization": f"Bearer {seed['owner_token']}"},
                    json={"status": "ended", "end_reason": "MySQL concurrency removal"},
                ).status_code

        with ThreadPoolExecutor(max_workers=2) as pool:
            f1 = pool.submit(_grant_authority)
            f2 = pool.submit(_end_manager)
            s_auth, s_end = f1.result(timeout=10), f2.result(timeout=10)

        assert s_end == 200
        assert s_auth in (200, 400)

        with mysql_session_factory() as verify_db:
            active_count = (
                verify_db.query(ManagerAssignment)
                .filter(
                    ManagerAssignment.property_id == seed["prop_id"],
                    ManagerAssignment.status == "active",
                )
                .count()
            )
            prop = verify_db.get(Property, seed["prop_id"])
            assert active_count == 0
            assert prop.manager_id is None
            assert prop.management_authority == ManagementAuthority.owner
    finally:
        app.dependency_overrides.clear()


def test_mysql_concurrent_invitation_acceptance_and_reassignment_stay_consistent(
    mysql_session_factory, monkeypatch
):
    """Concurrent manager invitation acceptance and owner reassignment maintain strictly one active manager."""
    from contextlib import nullcontext
    from fastapi.testclient import TestClient
    from app import owner_manager_deps
    from app.database import get_db
    from app.main import app
    from app.models import ManagementAuthority, Property, User
    from app.owner_manager_models import ManagerAssignment

    monkeypatch.setattr(owner_manager_deps, "property_mutex", lambda _pid: nullcontext())
    seed = _seed_mysql_authority_fixture(mysql_session_factory)
    barrier = threading.Barrier(2)

    def _override_get_db():
        db = mysql_session_factory()
        try:
            yield db
        finally:
            db.close()

    app.dependency_overrides[get_db] = _override_get_db
    try:
        with mysql_session_factory() as db:
            mgr1 = db.get(User, seed["mgr1_id"])
            mgr1_email, mgr1_name = mgr1.email, mgr1.name

        with TestClient(app) as c:
            inv = c.post(
                "/api/v1/owner/managers/invite",
                headers={"Authorization": f"Bearer {seed['owner_token']}"},
                json={"name": mgr1_name, "email": mgr1_email, "property_ids": [seed["prop_id"]]},
            )
            assert inv.status_code == 201
            invite_id = inv.json()["assignments"][0]["id"]

        def _accept_invite():
            barrier.wait(timeout=10)
            with TestClient(app) as c:
                return c.patch(
                    f"/api/v1/manager-assignments/{invite_id}",
                    headers={"Authorization": f"Bearer {seed['mgr1_token']}"},
                    json={"status": "active"},
                ).status_code

        def _direct_assign_mgr2():
            barrier.wait(timeout=10)
            with TestClient(app) as c:
                return c.post(
                    f"/api/v1/properties/{seed['prop_id']}/manager-assignments",
                    headers={"Authorization": f"Bearer {seed['owner_token']}"},
                    json={"manager_id": seed["mgr2_id"]},
                ).status_code

        with ThreadPoolExecutor(max_workers=2) as pool:
            f1 = pool.submit(_accept_invite)
            f2 = pool.submit(_direct_assign_mgr2)
            assert f1.result(timeout=10) == 200
            assert f2.result(timeout=10) == 201

        with mysql_session_factory() as verify_db:
            active_rows = (
                verify_db.query(ManagerAssignment)
                .filter(
                    ManagerAssignment.property_id == seed["prop_id"],
                    ManagerAssignment.status == "active",
                )
                .all()
            )
            prop = verify_db.get(Property, seed["prop_id"])
            assert len(active_rows) == 1
            assert prop.manager_id == active_rows[0].manager_id
            assert prop.management_authority == ManagementAuthority.owner
    finally:
        app.dependency_overrides.clear()


# ---------------------------------------------------------------------------
# Phase 2 Step 2: MySQL 8.0 Unified Workflow & Authority Approval Concurrency
# ---------------------------------------------------------------------------


def test_mysql_concurrent_duplicate_tier3_manager_approval_allows_strictly_one_decision(
    mysql_session_factory, monkeypatch
):
    """Real MySQL InnoDB locks reject concurrent duplicate Tier 3 management approval decisions cleanly (200 vs 409)."""
    from contextlib import nullcontext
    from fastapi.testclient import TestClient
    from app import owner_manager_deps
    from app.database import get_db
    from app.main import app
    from app.models import Lease, MaintenanceRequest, PropertyStatus, Role, Unit, User
    from app.owner_manager_models import ApprovalEvent, ManagerAssignment, RepairApproval
    from app.pro_models import JobExtra, ProProfile
    from app.security import create_token, hash_password
    from tests.test_tier_workflow import _mock_agents
    import uuid

    monkeypatch.setattr(owner_manager_deps, "property_mutex", lambda _pid: nullcontext())
    monkeypatch.setattr(tier_workflow_service, "_booking_mutex", lambda _bid: nullcontext())

    seed = _seed_mysql_authority_fixture(mysql_session_factory)
    suffix = uuid.uuid4().hex[:8]
    with mysql_session_factory() as db:
        tenant = User(
            name="MySQL Step2 Tenant",
            email=f"mysql_s2_ten_{suffix}@example.com",
            phone="5554001",
            password_hash=hash_password("StrongPass123!"),
            role=Role.tenant,
            is_active=True,
        )
        tech = User(
            name="MySQL Step2 Tech",
            email=f"mysql_s2_tech_{suffix}@example.com",
            phone="5554002",
            password_hash=hash_password("StrongPass123!"),
            role=Role.service_provider,
            service_type="plumber",
            is_active=True,
        )
        db.add_all([tenant, tech])
        db.flush()
        db.add(
            ProProfile(
                user_id=tech.id,
                data={"complete": True, "available": True, "skills": ["plumbing"], "service_area": "Downtown"},
            )
        )
        unit = Unit(property_id=seed["prop_id"], unit_number="S2-101", floor=1)
        db.add(unit)
        db.flush()
        db.add(
            Lease(
                unit_id=unit.id,
                tenant_id=tenant.id,
                start_date=date.today() - timedelta(days=5),
                end_date=date.today() + timedelta(days=300),
                rent_amount=3200.0,
                is_active=True,
            )
        )
        db.commit()
        ten_tok = create_token(tenant.id, tenant.role.value)
        unit_id = unit.id

    def _override_get_db():
        db = mysql_session_factory()
        try:
            yield db
        finally:
            db.close()

    app.dependency_overrides[get_db] = _override_get_db
    try:
        _mock_agents(
            monkeypatch,
            issue_type="structural",
            severity="routine",
            required_skill="plumber",
            is_emergency=False,
        )
        with TestClient(app) as c:
            assert (
                c.post(
                    f"/api/v1/properties/{seed['prop_id']}/manager-assignments",
                    headers={"Authorization": f"Bearer {seed['owner_token']}"},
                    json={"manager_id": seed["mgr1_id"]},
                ).status_code
                == 201
            )
            assert (
                c.patch(
                    f"/api/v1/properties/{seed['prop_id']}",
                    headers={"Authorization": f"Bearer {seed['owner_token']}"},
                    json={"management_authority": "manager"},
                ).status_code
                == 200
            )
            triage = c.post(
                "/api/ai/triage",
                headers={"Authorization": f"Bearer {ten_tok}"},
                json={"property_id": seed["prop_id"], "unit_id": unit_id, "complaint_text": "Cabinet hinge check."},
            ).json()
            bid = triage["booking_id"]
            assert (
                c.post(
                    f"/api/ai/bookings/{bid}/tenant-approval",
                    headers={"Authorization": f"Bearer {ten_tok}"},
                    json={"decision": "approved"},
                ).status_code
                == 200
            )

        barrier = threading.Barrier(2)

        def _approve_concurrent(idx: int):
            barrier.wait(timeout=10)
            with TestClient(app) as c:
                return c.post(
                    f"/api/ai/bookings/{bid}/owner-approval",
                    headers={"Authorization": f"Bearer {seed['mgr1_token']}"},
                    json={"decision": "approved", "note": f"Attempt {idx}"},
                ).status_code

        with ThreadPoolExecutor(max_workers=2) as pool:
            codes = list(pool.map(_approve_concurrent, [1, 2]))

        assert sorted(codes) == [200, 409]
        with mysql_session_factory() as verify_db:
            extra = verify_db.get(JobExtra, bid)
            assert len(extra.data["workflow"]["approval_history"]) == 1
            appr = verify_db.query(RepairApproval).filter(RepairApproval.booking_id == bid).one()
            assert appr.decided_by_role == "manager"
            assert (
                verify_db.query(ApprovalEvent)
                .filter(ApprovalEvent.approval_id == appr.id, ApprovalEvent.event_type == "approved")
                .count()
                == 1
            )
    finally:
        app.dependency_overrides.clear()


def test_mysql_concurrent_tier3_manager_approval_vs_reassignment_preserves_authority_invariant(
    mysql_session_factory, monkeypatch
):
    """Concurrent Type B Manager approval vs Manager reassignment never leaves inconsistent decision authority."""
    from contextlib import nullcontext
    from fastapi.testclient import TestClient
    from app import owner_manager_deps
    from app.database import get_db
    from app.main import app
    from app.models import Lease, ManagementAuthority, Property, Role, Unit, User
    from app.owner_manager_models import RepairApproval
    from app.pro_models import JobExtra, ProProfile
    from app.security import create_token, hash_password
    from tests.test_tier_workflow import _mock_agents
    import uuid

    monkeypatch.setattr(owner_manager_deps, "property_mutex", lambda _pid: nullcontext())
    monkeypatch.setattr(tier_workflow_service, "_booking_mutex", lambda _bid: nullcontext())

    seed = _seed_mysql_authority_fixture(mysql_session_factory)
    suffix = uuid.uuid4().hex[:8]
    with mysql_session_factory() as db:
        tenant = User(
            name="MySQL Race Tenant",
            email=f"mysql_race_ten_{suffix}@example.com",
            phone="5555001",
            password_hash=hash_password("StrongPass123!"),
            role=Role.tenant,
            is_active=True,
        )
        tech = User(
            name="MySQL Race Tech",
            email=f"mysql_race_tech_{suffix}@example.com",
            phone="5555002",
            password_hash=hash_password("StrongPass123!"),
            role=Role.service_provider,
            service_type="plumber",
            is_active=True,
        )
        db.add_all([tenant, tech])
        db.flush()
        db.add(
            ProProfile(
                user_id=tech.id,
                data={"complete": True, "available": True, "skills": ["plumbing"], "service_area": "Downtown"},
            )
        )
        unit = Unit(property_id=seed["prop_id"], unit_number="S2-202", floor=2)
        db.add(unit)
        db.flush()
        db.add(
            Lease(
                unit_id=unit.id,
                tenant_id=tenant.id,
                start_date=date.today() - timedelta(days=5),
                end_date=date.today() + timedelta(days=300),
                rent_amount=3200.0,
                is_active=True,
            )
        )
        db.commit()
        ten_tok = create_token(tenant.id, tenant.role.value)
        unit_id = unit.id

    def _override_get_db():
        db = mysql_session_factory()
        try:
            yield db
        finally:
            db.close()

    app.dependency_overrides[get_db] = _override_get_db
    try:
        _mock_agents(
            monkeypatch,
            issue_type="structural",
            severity="routine",
            required_skill="plumber",
            is_emergency=False,
        )
        with TestClient(app) as c:
            assert (
                c.post(
                    f"/api/v1/properties/{seed['prop_id']}/manager-assignments",
                    headers={"Authorization": f"Bearer {seed['owner_token']}"},
                    json={"manager_id": seed["mgr1_id"]},
                ).status_code
                == 201
            )
            assert (
                c.patch(
                    f"/api/v1/properties/{seed['prop_id']}",
                    headers={"Authorization": f"Bearer {seed['owner_token']}"},
                    json={"management_authority": "manager"},
                ).status_code
                == 200
            )
            triage = c.post(
                "/api/ai/triage",
                headers={"Authorization": f"Bearer {ten_tok}"},
                json={"property_id": seed["prop_id"], "unit_id": unit_id, "complaint_text": "Loose mirror bracket."},
            ).json()
            bid = triage["booking_id"]
            assert (
                c.post(
                    f"/api/ai/bookings/{bid}/tenant-approval",
                    headers={"Authorization": f"Bearer {ten_tok}"},
                    json={"decision": "approved"},
                ).status_code
                == 200
            )

        barrier = threading.Barrier(2)

        def _mgr1_approve():
            barrier.wait(timeout=10)
            with TestClient(app) as c:
                return c.post(
                    f"/api/ai/bookings/{bid}/owner-approval",
                    headers={"Authorization": f"Bearer {seed['mgr1_token']}"},
                    json={"decision": "approved"},
                ).status_code

        def _owner_reassign():
            barrier.wait(timeout=10)
            with TestClient(app) as c:
                return c.post(
                    f"/api/v1/properties/{seed['prop_id']}/manager-assignments",
                    headers={"Authorization": f"Bearer {seed['owner_token']}"},
                    json={"manager_id": seed["mgr2_id"], "reason": "Race reassignment"},
                ).status_code

        with ThreadPoolExecutor(max_workers=2) as pool:
            f_app = pool.submit(_mgr1_approve)
            f_reas = pool.submit(_owner_reassign)
            s_app, s_reas = f_app.result(timeout=10), f_reas.result(timeout=10)

        assert s_reas == 201
        assert s_app in (200, 403)

        with mysql_session_factory() as verify_db:
            prop = verify_db.get(Property, seed["prop_id"])
            assert prop.manager_id == seed["mgr2_id"]
            assert prop.management_authority == ManagementAuthority.owner
            appr = verify_db.query(RepairApproval).filter(RepairApproval.booking_id == bid).one()
            if s_app == 200:
                assert appr.decided_by_user_id == seed["mgr1_id"]
                assert appr.decided_by_role == "manager"
                assert appr.management_authority_at_decision == "manager"
            else:
                assert appr.status == "pending"
    finally:
        app.dependency_overrides.clear()


def test_mysql_step4_concurrent_verification_and_idempotent_closure(
    mysql_session_factory, tmp_path, monkeypatch
):
    """InnoDB row locks + unique verification constraint allow exactly one decision and one passport record."""
    from unittest.mock import patch
    from app.owner_manager_models import MaintenanceRecord, RepairJob, TenantRepairVerification

    seed = _seed_owner_manager_mysql_fixture(mysql_session_factory)
    monkeypatch.setenv("PROPVERSE_UPLOADS_DIR", str(tmp_path))

    def _override_get_db():
        db = mysql_session_factory()
        try:
            yield db
        finally:
            db.close()

    app.dependency_overrides[get_db] = _override_get_db
    try:
        with mysql_session_factory() as db:
            ten = User(
                name="Tenant V MySQL",
                email="ten_ver_mysql@example.com",
                password_hash=hash_password("pass1234"),
                role=Role.tenant,
            )
            tech = User(
                name="Tech V MySQL",
                email="tech_ver_mysql@example.com",
                password_hash=hash_password("pass1234"),
                role=Role.service_provider,
            )
            db.add_all([ten, tech])
            db.flush()
            db.add(ProProfile(user_id=tech.id, data={"complete": True, "available": True, "skills": ["plumber"]}))
            unit = db.query(Unit).filter(Unit.property_id == seed["prop_id"]).first()
            from datetime import date, timedelta
            db.add(
                Lease(
                    unit_id=unit.id,
                    tenant_id=ten.id,
                    start_date=date.today() - timedelta(days=5),
                    end_date=date.today() + timedelta(days=300),
                    rent_amount=3000,
                    is_active=True,
                )
            )
            db.commit()
            ten_tok = create_token(ten.id, Role.tenant.value)
            tech_tok = create_token(tech.id, Role.service_provider.value)

        with TestClient(app) as c, patch(
            "app.routers.ai.run_complaint_triage",
            side_effect=lambda *a, **kw: ComplaintTriageResult(
                processing_status="completed",
                analysis=ComplaintAnalysis(
                    issue_type="plumbing",
                    severity="urgent",
                    summary="Sink drain leak",
                    location_in_property="Kitchen",
                    likely_cause="Trap seal",
                    recommended_action="Replace trap",
                    safety_risk=False,
                    safety_note=None,
                    recommended_skills=["plumber"],
                ),
                assessment=EmergencyAssessment(
                    is_emergency=False,
                    severity="urgent",
                    tier="Tier 2 - Urgent",
                    reason="Urgent plumbing leak",
                    immediate_actions=[],
                    safety_warnings=[],
                    dispatch_sla_hours=24,
                    owner_manager_notification_required=True,
                    escalation_required=False,
                    emergency_services_needed=False,
                ),
                emergency_tier="Tier 2 - Urgent",
                fallback_used=False,
            ),
        ):
            triage = c.post(
                "/api/ai/triage",
                headers={"Authorization": f"Bearer {ten_tok}"},
                json={"property_id": seed["prop_id"], "complaint_text": "Sink drain leaking steadily"},
            ).json()
            bid = triage["booking_id"]
            assert c.post(
                f"/api/ai/bookings/{bid}/tenant-approval",
                headers={"Authorization": f"Bearer {ten_tok}"},
                json={"decision": "approved"},
            ).status_code == 200
            assert c.post(
                f"/api/ai/bookings/{bid}/offer/respond",
                headers={"Authorization": f"Bearer {tech_tok}"},
                json={"decision": "accept"},
            ).status_code == 200

            with mysql_session_factory() as db_q:
                rid = db_q.query(RepairJob).filter(RepairJob.booking_id == bid).one().id

            assert c.patch(
                f"/api/v1/repairs/{rid}/status",
                headers={"Authorization": f"Bearer {tech_tok}"},
                json={"status": "in_progress"},
            ).status_code == 200

            img_buf = io.BytesIO()
            Image.new("RGB", (32, 32), color=(40, 180, 90)).save(img_buf, format="PNG")
            img_id = c.post(
                f"/api/ai/bookings/{bid}/repair-images?role=after&filename=after.png",
                headers={"Authorization": f"Bearer {tech_tok}", "Content-Type": "image/png"},
                content=img_buf.getvalue(),
            ).json()["image_id"]

            assert c.post(
                f"/api/v1/repairs/{rid}/completion",
                headers={"Authorization": f"Bearer {tech_tok}"},
                json={"work_summary": "Replaced trap", "evidence_image_ids": [img_id]},
            ).status_code == 200

        barrier = threading.Barrier(2)

        def _verify(decision: str) -> int:
            barrier.wait(timeout=10)
            payload = {"decision": decision}
            if decision == "rejected":
                payload["reason"] = "Race reject"
            with TestClient(app) as c:
                return c.post(
                    f"/api/v1/repairs/{rid}/tenant-verification",
                    headers={"Authorization": f"Bearer {ten_tok}"},
                    json=payload,
                ).status_code

        with ThreadPoolExecutor(max_workers=2) as pool:
            f1 = pool.submit(_verify, "approved")
            f2 = pool.submit(_verify, "approved")
            codes = sorted([f1.result(timeout=10), f2.result(timeout=10)])
        assert codes == [200, 409]

        close_barrier = threading.Barrier(2)

        def _close() -> int:
            close_barrier.wait(timeout=10)
            with TestClient(app) as c:
                return c.post(
                    f"/api/v1/repairs/{rid}/close",
                    headers={"Authorization": f"Bearer {seed['owner_token']}"},
                    json={"closure_reason": "Concurrent close"},
                ).status_code

        with ThreadPoolExecutor(max_workers=2) as pool:
            c1 = pool.submit(_close)
            c2 = pool.submit(_close)
            assert [c1.result(timeout=10), c2.result(timeout=10)] == [200, 200]

        with mysql_session_factory() as verify_db:
            assert verify_db.query(TenantRepairVerification).filter(TenantRepairVerification.repair_job_id == rid).count() == 1
            assert verify_db.query(MaintenanceRecord).filter(MaintenanceRecord.repair_job_id == rid, MaintenanceRecord.record_type == "verification").count() == 1
    finally:
        app.dependency_overrides.clear()






