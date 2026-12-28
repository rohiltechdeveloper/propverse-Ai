"""Phase 2 Step 4 tests: Repair completion submissions, tenant verification, rework, and safe closure."""

from concurrent.futures import ThreadPoolExecutor
import io
import os
from pathlib import Path
from unittest.mock import patch

from PIL import Image
import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from app.database import Base
from app.models import (
    Lease,
    MaintenanceRequest,
    ManagementAuthority,
    Property,
    PropertyStatus,
    Role,
    Unit,
    User,
)
from app.owner_manager_models import (
    ComplaintMeta,
    MaintenanceRecord,
    ManagerAssignment,
    Notification,
    NotificationOutbox,
    RepairCompletionSubmission,
    RepairJob,
    RepairStatusEvent,
    TenantOccupancy,
    TenantRepairVerification,
)
from app.pro_models import JobExtra, ProProfile
from app.security import create_token, hash_password
from tests.test_tier_workflow import _mock_agents


def _auth(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}


def _png_bytes(color: tuple[int, int, int]) -> bytes:
    buf = io.BytesIO()
    Image.new("RGB", (64, 64), color=color).save(buf, format="PNG")
    return buf.getvalue()


def _seed_step4_env(db_session, *, management_authority: str = "manager"):
    owner = User(
        name="Owner S4",
        email="owner_s4@example.com",
        password_hash=hash_password("pass1234"),
        role=Role.owner,
    )
    other_owner = User(
        name="Other Owner S4",
        email="other_owner_s4@example.com",
        password_hash=hash_password("pass1234"),
        role=Role.owner,
    )
    mgr = User(
        name="Manager S4",
        email="mgr_s4@example.com",
        password_hash=hash_password("pass1234"),
        role=Role.manager,
    )
    ten = User(
        name="Tenant S4",
        email="ten_s4@example.com",
        password_hash=hash_password("pass1234"),
        role=Role.tenant,
    )
    other_ten = User(
        name="Other Tenant S4",
        email="other_ten_s4@example.com",
        password_hash=hash_password("pass1234"),
        role=Role.tenant,
    )
    tech = User(
        name="Tech S4",
        email="tech_s4@example.com",
        password_hash=hash_password("pass1234"),
        role=Role.service_provider,
    )
    other_tech = User(
        name="Other Tech S4",
        email="other_tech_s4@example.com",
        password_hash=hash_password("pass1234"),
        role=Role.service_provider,
    )
    db_session.add_all([owner, other_owner, mgr, ten, other_ten, tech, other_tech])
    db_session.flush()

    db_session.add_all(
        [
            ProProfile(
                user_id=tech.id,
                data={"complete": True, "available": True, "skills": ["plumber"], "service_area": "Marina"},
            ),
            ProProfile(
                user_id=other_tech.id,
                data={"complete": True, "available": True, "skills": ["plumber"], "service_area": "Marina"},
            ),
        ]
    )

    prop = Property(
        title="Marina Tower S4",
        property_type="apartment",
        area="Marina",
        address="100 Marina Walk",
        rent_amount=4200,
        status=PropertyStatus.rented,
        owner_id=owner.id,
        manager_id=mgr.id,
        management_authority=ManagementAuthority(management_authority),
    )
    db_session.add(prop)
    db_session.flush()

    unit = Unit(property_id=prop.id, unit_number="404", floor=4)
    db_session.add(unit)
    db_session.flush()

    from datetime import date, timedelta

    db_session.add(
        TenantOccupancy(
            property_id=prop.id,
            unit_id=unit.id,
            tenant_id=ten.id,
            status="active",
            move_in_date=date.today() - timedelta(days=30),
        )
    )
    db_session.add(
        Lease(
            unit_id=unit.id,
            tenant_id=ten.id,
            start_date=date.today() - timedelta(days=30),
            end_date=date.today() + timedelta(days=330),
            rent_amount=4200,
            is_active=True,
        )
    )
    db_session.add(
        ManagerAssignment(
            owner_id=owner.id,
            property_id=prop.id,
            manager_id=mgr.id,
            status="active",
        )
    )
    db_session.commit()

    tokens = {
        "owner": create_token(owner.id, Role.owner.value),
        "other_owner": create_token(other_owner.id, Role.owner.value),
        "mgr": create_token(mgr.id, Role.manager.value),
        "ten": create_token(ten.id, Role.tenant.value),
        "other_ten": create_token(other_ten.id, Role.tenant.value),
        "tech": create_token(tech.id, Role.service_provider.value),
        "other_tech": create_token(other_tech.id, Role.service_provider.value),
    }
    return prop, unit, owner, mgr, ten, tech, other_tech, tokens


def _move_tier2_repair_to_in_progress(client, db_session, monkeypatch, prop, ten_tok, tech_tok):
    _mock_agents(
        monkeypatch,
        issue_type="plumbing",
        severity="urgent",
        required_skill="plumber",
        is_emergency=False,
    )
    resp = client.post(
        "/api/ai/triage",
        headers=_auth(ten_tok),
        json={"property_id": prop.id, "complaint_text": "Pipe leaking behind sink cabinet"},
    )
    assert resp.status_code == 200
    bid = resp.json()["booking_id"]
    rid = db_session.query(RepairJob).filter(RepairJob.booking_id == bid).one().id

    assert (
        client.post(
            f"/api/ai/bookings/{bid}/tenant-approval",
            headers=_auth(ten_tok),
            json={"decision": "approved"},
        ).status_code
        == 200
    )
    assert (
        client.post(
            f"/api/ai/bookings/{bid}/offer/respond",
            headers=_auth(tech_tok),
            json={"decision": "accept"},
        ).status_code
        == 200
    )
    assert (
        client.patch(
            f"/api/v1/repairs/{rid}/status",
            headers=_auth(tech_tok),
            json={"status": "in_progress"},
        ).status_code
        == 200
    )
    return bid, rid


def _upload_image(client, booking_id: int, tech_tok: str, role: str, color: tuple[int, int, int]) -> str:
    resp = client.post(
        f"/api/ai/bookings/{booking_id}/repair-images?role={role}&filename={role}.png",
        headers={**_auth(tech_tok), "Content-Type": "image/png"},
        content=_png_bytes(color),
    )
    assert resp.status_code == 200, resp.text
    return resp.json()["image_id"]


def test_step4_full_happy_path_submit_verify_close_and_passport(client, db_session, tmp_path, monkeypatch):
    monkeypatch.setenv("PROPVERSE_UPLOADS_DIR", str(tmp_path))
    prop, _, owner, mgr, ten, tech, other_tech, tok = _seed_step4_env(
        db_session, management_authority="manager"
    )
    bid, rid = _move_tier2_repair_to_in_progress(client, db_session, monkeypatch, prop, tok["ten"], tok["tech"])

    # Missing after-image blocked
    no_img = client.post(
        f"/api/v1/repairs/{rid}/completion",
        headers=_auth(tok["tech"]),
        json={"work_summary": "Replaced leaking tee joint"},
    )
    assert no_img.status_code == 409

    before_id = _upload_image(client, bid, tok["tech"], "before", (200, 30, 30))
    after_id = _upload_image(client, bid, tok["tech"], "after", (30, 200, 30))

    # Non-assigned technician & manager & tenant cannot submit completion
    for denied_tok in (tok["other_tech"], tok["mgr"], tok["owner"], tok["ten"]):
        r = client.post(
            f"/api/v1/repairs/{rid}/completion",
            headers=_auth(denied_tok),
            json={"work_summary": "Unauthorized completion", "evidence_image_ids": [after_id]},
        )
        assert r.status_code == 403

    # Cross-booking / invalid image id rejected
    bad_img = client.post(
        f"/api/v1/repairs/{rid}/completion",
        headers=_auth(tok["tech"]),
        json={"work_summary": "Bad evidence", "evidence_image_ids": ["IMG-999999-missing"]},
    )
    assert bad_img.status_code == 400

    # Valid submission succeeds
    comp = client.post(
        f"/api/v1/repairs/{rid}/completion",
        headers=_auth(tok["tech"]),
        json={
            "work_summary": "Replaced copper tee fitting and pressure tested for 20 minutes",
            "technician_notes": "Dry under cabinet",
            "actual_cost_aed": 325.5,
            "evidence_image_ids": [before_id, after_id],
        },
    )
    assert comp.status_code == 200, comp.text
    c_body = comp.json()
    assert c_body["repair_status"] == "pending_tenant_verification"
    sub = c_body["submission"]
    assert sub["round_number"] == 1
    assert sub["submission_type"] == "initial"
    assert sub["evidence_image_ids"] == [before_id, after_id]
    assert sub["visual_evidence_snapshot"]["after_image_ids"] == [after_id]
    assert "uploads" not in str(sub) and "\\" not in str(sub)

    # Duplicate completion blocked
    dup = client.post(
        f"/api/v1/repairs/{rid}/completion",
        headers=_auth(tok["tech"]),
        json={"work_summary": "Second attempt", "evidence_image_ids": [after_id]},
    )
    assert dup.status_code == 409

    # Owner, Manager, Technician cannot verify OR close before Tenant verification
    for actor in (tok["owner"], tok["mgr"]):
        assert (
            client.post(
                f"/api/v1/repairs/{rid}/verify",
                headers=_auth(actor),
                json={"approved": True},
            ).status_code
            == 403
        )
        assert (
            client.post(
                f"/api/v1/repairs/{rid}/tenant-verification",
                headers=_auth(actor),
                json={"decision": "approved"},
            ).status_code
            == 403
        )
        expected_close_code = 403 if actor == tok["owner"] else 409
        assert (
            client.post(
                f"/api/v1/repairs/{rid}/close",
                headers=_auth(actor),
                json={"closure_reason": "Try bypass"},
            ).status_code
            == expected_close_code
        )
        expected_status_patch_code = 403 if actor == tok["owner"] else 409
        assert (
            client.patch(
                f"/api/v1/repairs/{rid}/status",
                headers=_auth(actor),
                json={"status": "closed"},
            ).status_code
            == expected_status_patch_code
        )

    assert (
        client.put(
            f"/api/maintenance/{bid}/status",
            params={"status": "completed"},
            headers=_auth(tok["mgr"]),
        ).status_code
        == 409
    )

    # Tenant approves completion
    ver = client.post(
        f"/api/v1/repairs/{rid}/tenant-verification",
        headers=_auth(tok["ten"]),
        json={"decision": "approved", "rating": 5, "comments": "Clean fix and dry floor"},
    )
    assert ver.status_code == 200, ver.text
    v_body = ver.json()
    assert v_body["repair_status"] == "verified"
    assert v_body["verification"]["decision"] == "approved"
    assert v_body["verification"]["rating"] == 5

    # Duplicate verification rejected
    dup_ver = client.post(
        f"/api/v1/repairs/{rid}/tenant-verification",
        headers=_auth(tok["ten"]),
        json={"decision": "rejected", "reason": "Late mind change"},
    )
    assert dup_ver.status_code == 409

    # Technician cannot close even after verified
    assert (
        client.post(
            f"/api/v1/repairs/{rid}/close",
            headers=_auth(tok["tech"]),
            json={"closure_reason": "Tech close attempt"},
        ).status_code
        == 403
    )

    # Type B Owner has read-only oversight and MUST NOT close even after Tenant verifies (`403`)
    assert (
        client.post(
            f"/api/v1/repairs/{rid}/close",
            headers=_auth(tok["owner"]),
            json={"closure_reason": "Type B owner override attempt"},
        ).status_code
        == 403
    )

    # Type B Manager closes safely -> Property Passport MaintenanceRecord created + booking completed
    cls1 = client.post(
        f"/api/v1/repairs/{rid}/close",
        headers=_auth(tok["mgr"]),
        json={"closure_reason": "Tenant verified leak repair; closing job"},
    )
    assert cls1.status_code == 200, cls1.text
    assert cls1.json()["repair_status"] == "closed"
    assert cls1.json()["booking_status"] == "completed"
    assert cls1.json()["already_closed"] is False

    # Type B Owner remains blocked (`403`) on close endpoint even when already closed
    assert (
        client.post(
            f"/api/v1/repairs/{rid}/close",
            headers=_auth(tok["owner"]),
            json={"closure_reason": "Type B owner post-close attempt"},
        ).status_code
        == 403
    )

    # Idempotent second close by Type B Manager creates no duplicate passport records or notifications
    cls2 = client.post(
        f"/api/v1/repairs/{rid}/close",
        headers=_auth(tok["mgr"]),
        json={"closure_reason": "Repeat close"},
    )
    assert cls2.status_code == 200
    assert cls2.json()["already_closed"] is True

    passport_recs = (
        db_session.query(MaintenanceRecord)
        .filter(
            MaintenanceRecord.repair_job_id == rid,
            MaintenanceRecord.record_type == "verification",
        )
        .all()
    )
    assert len(passport_recs) == 1
    assert passport_recs[0].verification_status == "verified"
    assert passport_recs[0].performed_by == tech.name

    # Post-closure notifications delivered safely: Type B Owner gets FYI only
    own_notifs = db_session.query(Notification).filter(Notification.user_id == owner.id, Notification.booking_id == bid).all()
    mgr_notifs = db_session.query(Notification).filter(Notification.user_id == mgr.id, Notification.booking_id == bid).all()
    ten_notifs = db_session.query(Notification).filter(Notification.user_id == ten.id, Notification.booking_id == bid).all()
    assert {"repair.verified", "repair.closed"}.issubset({n.event_key for n in own_notifs})
    assert all((n.metadata_json or {}).get("action_required") is False for n in own_notifs)
    assert {"repair.verified", "repair.closed"}.issubset({n.event_key for n in mgr_notifs})
    assert any(n.event_key == "repair.verification_required" and (n.metadata_json or {}).get("action_required") is True for n in ten_notifs)


def test_step4_multi_round_rejection_rework_fresh_evidence_and_history(
    client, db_session, tmp_path, monkeypatch
):
    monkeypatch.setenv("PROPVERSE_UPLOADS_DIR", str(tmp_path))
    prop, _, owner, mgr, ten, tech, _, tok = _seed_step4_env(
        db_session, management_authority="owner"
    )
    bid, rid = _move_tier2_repair_to_in_progress(client, db_session, monkeypatch, prop, tok["ten"], tok["tech"])

    img_after_1 = _upload_image(client, bid, tok["tech"], "after", (10, 10, 200))
    assert (
        client.post(
            f"/api/v1/repairs/{rid}/completion",
            headers=_auth(tok["tech"]),
            json={"work_summary": "Round 1 seal", "evidence_image_ids": [img_after_1]},
        ).status_code
        == 200
    )

    # Blank rejection reason blocked
    blank_rej = client.post(
        f"/api/v1/repairs/{rid}/tenant-verification",
        headers=_auth(tok["ten"]),
        json={"decision": "rejected", "reason": "   "},
    )
    assert blank_rej.status_code == 400

    # Round 1 rejection
    rej1 = client.post(
        f"/api/v1/repairs/{rid}/tenant-verification",
        headers=_auth(tok["ten"]),
        json={
            "decision": "rejected",
            "rejection_category": "recurring_issue",
            "reason": "Water still weeping when hot tap runs",
            "comments": "Sensitive tenant phone 555-1234 should not leak into owner notif",
        },
    )
    assert rej1.status_code == 200
    assert rej1.json()["repair_status"] == "rework_required"
    assert rej1.json()["rework_count"] == 1

    # Cannot submit rework completion before starting rework
    premature_rework = client.post(
        f"/api/v1/repairs/{rid}/rework/completion",
        headers=_auth(tok["tech"]),
        json={"work_summary": "Rework done", "evidence_image_ids": [img_after_1]},
    )
    assert premature_rework.status_code == 409

    # Start rework
    start_rw = client.post(
        f"/api/v1/repairs/{rid}/rework/start",
        headers=_auth(tok["tech"]),
        json={"notes": "Replacing compression nut"},
    )
    assert start_rw.status_code == 200
    assert start_rw.json()["status"] == "rework_in_progress"

    # Reusing rejected after image without uploading fresh evidence blocked
    stale_rw = client.post(
        f"/api/v1/repairs/{rid}/rework/completion",
        headers=_auth(tok["tech"]),
        json={"work_summary": "Reused old photo", "evidence_image_ids": [img_after_1]},
    )
    assert stale_rw.status_code == 409

    # Fresh rework evidence uploaded -> round 2 completion succeeds
    img_after_2 = _upload_image(client, bid, tok["tech"], "after", (20, 220, 200))
    rw2 = client.post(
        f"/api/v1/repairs/{rid}/rework/completion",
        headers=_auth(tok["tech"]),
        json={
            "work_summary": "Installed new brass ferrule and retested at hot max",
            "evidence_image_ids": [img_after_2],
        },
    )
    assert rw2.status_code == 200
    assert rw2.json()["submission"]["round_number"] == 2
    assert rw2.json()["submission"]["submission_type"] == "rework"

    # Round 2 rejected too -> round 3 succeeds and Tenant approves
    rej2 = client.post(
        f"/api/v1/repairs/{rid}/tenant-verification",
        headers=_auth(tok["ten"]),
        json={"decision": "rejected", "reason": "Slow drip from drain trap"},
    )
    assert rej2.status_code == 200
    assert rej2.json()["rework_count"] == 2

    assert (
        client.post(
            f"/api/v1/repairs/{rid}/rework/start",
            headers=_auth(tok["tech"]),
            json={},
        ).status_code
        == 200
    )
    img_after_3 = _upload_image(client, bid, tok["tech"], "after", (220, 220, 40))
    assert (
        client.post(
            f"/api/v1/repairs/{rid}/rework/completion",
            headers=_auth(tok["tech"]),
            json={"work_summary": "Replaced P-trap gasket", "evidence_image_ids": [img_after_3]},
        ).status_code
        == 200
    )
    assert (
        client.post(
            f"/api/v1/repairs/{rid}/tenant-verification",
            headers=_auth(tok["ten"]),
            json={"decision": "approved", "rating": 5},
        ).status_code
        == 200
    )

    # On Type A (owner-managed), Manager is blocked from closing (`403`)! Owner can close.
    assert (
        client.post(
            f"/api/v1/repairs/{rid}/close",
            headers=_auth(tok["mgr"]),
            json={},
        ).status_code
        == 403
    )
    assert (
        client.post(
            f"/api/v1/repairs/{rid}/close",
            headers=_auth(tok["owner"]),
            json={"closure_reason": "Owner confirmed closure"},
        ).status_code
        == 200
    )

    # Full immutable audit history retained
    hist = client.get(
        f"/api/v1/repairs/{rid}/verification-history",
        headers=_auth(tok["owner"]),
    )
    assert hist.status_code == 200
    h_data = hist.json()
    assert len(h_data["submissions"]) == 3
    assert [s["round_number"] for s in h_data["submissions"]] == [1, 2, 3]
    assert [s["status"] for s in h_data["submissions"]] == ["rejected", "rejected", "approved"]
    assert len(h_data["verifications"]) == 3
    assert [v["decision"] for v in h_data["verifications"]] == ["rejected", "rejected", "approved"]
    assert h_data["status"] == "closed"
    assert h_data["rework_count"] == 2

    # Unrelated tenant/owner forbidden
    assert (
        client.get(f"/api/v1/repairs/{rid}/submissions", headers=_auth(tok["other_ten"])).status_code
        == 403
    )
    assert (
        client.get(f"/api/v1/repairs/{rid}/verification-history", headers=_auth(tok["other_owner"])).status_code
        == 403
    )

    # Sensitive tenant comments did NOT leak into Owner notification messages
    own_notifs = db_session.query(Notification).filter(Notification.user_id == owner.id, Notification.booking_id == bid).all()
    assert all("555-1234" not in n.message for n in own_notifs)
    # Technician received rework action_required alert
    tech_notifs = db_session.query(Notification).filter(Notification.user_id == tech.id, Notification.booking_id == bid).all()
    assert any(
        n.event_key == "repair.rework_required"
        and (n.metadata_json or {}).get("action_required") is True
        for n in tech_notifs
    )
    # Type A Manager received ZERO owner-only operational alerts
    mgr_notifs = db_session.query(Notification).filter(Notification.user_id == mgr.id, Notification.booking_id == bid).all()
    assert mgr_notifs == []


def test_step4_concurrent_verification_race_single_winner(tmp_path, monkeypatch):
    """Under concurrent approve vs reject verification attempts, exactly one succeeds and the loser gets 409."""
    from fastapi.testclient import TestClient
    from app.database import get_db
    from app.main import app

    db_file = tmp_path / "step4_race.db"
    engine = create_engine(
        f"sqlite:///{db_file}",
        connect_args={"check_same_thread": False},
    )
    SessionLocal = sessionmaker(bind=engine, autoflush=False, autocommit=False)
    Base.metadata.create_all(bind=engine)
    monkeypatch.setenv("PROPVERSE_UPLOADS_DIR", str(tmp_path))

    def _override_db():
        db = SessionLocal()
        try:
            yield db
        finally:
            db.close()

    app.dependency_overrides[get_db] = _override_db
    try:
        with SessionLocal() as db:
            prop, _, _, _, ten, tech, _, tok = _seed_step4_env(db)
            client = TestClient(app)
            bid, rid = _move_tier2_repair_to_in_progress(client, db, monkeypatch, prop, tok["ten"], tok["tech"])
            img_id = _upload_image(client, bid, tok["tech"], "after", (90, 120, 200))
            assert (
                client.post(
                    f"/api/v1/repairs/{rid}/completion",
                    headers=_auth(tok["tech"]),
                    json={"work_summary": "Replaced valve", "evidence_image_ids": [img_id]},
                ).status_code
                == 200
            )

        def _decide(decision: str) -> int:
            c = TestClient(app)
            payload = {"decision": decision}
            if decision == "rejected":
                payload["reason"] = "Concurrent reject check"
            r = c.post(
                f"/api/v1/repairs/{rid}/tenant-verification",
                headers=_auth(tok["ten"]),
                json=payload,
            )
            return r.status_code

        with ThreadPoolExecutor(max_workers=2) as pool:
            f1 = pool.submit(_decide, "approved")
            f2 = pool.submit(_decide, "rejected")
            codes = sorted([f1.result(), f2.result()])

        assert codes == [200, 409]
        with SessionLocal() as check_db:
            assert (
                check_db.query(TenantRepairVerification)
                .filter(TenantRepairVerification.repair_job_id == rid)
                .count()
                == 1
            )
    finally:
        app.dependency_overrides.clear()
        engine.dispose()


def test_step4_services_complete_and_complaints_status_cannot_bypass_verification(
    client, db_session, tmp_path, monkeypatch
):
    """Workflow bookings using `/api/services/bookings/{mid}/complete` enter verification, never premature completion."""
    monkeypatch.setenv("PROPVERSE_UPLOADS_DIR", str(tmp_path))
    prop, _, _, _, _, tech, _, tok = _seed_step4_env(db_session, management_authority="owner")
    bid, rid = _move_tier2_repair_to_in_progress(client, db_session, monkeypatch, prop, tok["ten"], tok["tech"])

    # Owner/Manager cannot bypass via /api/v1/complaints/{bid}/status = completed or /api/v1/repairs/{rid}/status = completed
    assert (
        client.patch(
            f"/api/v1/complaints/{bid}/status",
            headers=_auth(tok["owner"]),
            json={"status": "completed"},
        ).status_code
        == 403
    )
    assert (
        client.patch(
            f"/api/v1/complaints/{bid}/status",
            headers=_auth(tok["mgr"]),
            json={"status": "completed"},
        ).status_code
        == 409
    )

    # Without after-repair evidence, /services/bookings/{bid}/complete blocks
    assert (
        client.post(
            f"/api/services/bookings/{bid}/complete",
            headers=_auth(tok["tech"]),
            json={"price": 250},
        ).status_code
        == 409
    )

    _upload_image(client, bid, tok["tech"], "after", (80, 180, 120))
    svc_comp = client.post(
        f"/api/services/bookings/{bid}/complete",
        headers=_auth(tok["tech"]),
        json={"price": 250},
    )
    assert svc_comp.status_code == 200
    assert svc_comp.json()["status"] == "in_progress"
    assert db_session.get(RepairJob, rid).status == "pending_tenant_verification"

    # Rate / pay still blocked before verification + closure
    assert (
        client.post(
            f"/api/services/bookings/{bid}/rate",
            headers=_auth(tok["ten"]),
            json={"rating": 5, "review": "Good"},
        ).status_code
        == 400
    )

    # Tenant verifies + closes -> booking becomes completed and rating/payment succeed cleanly
    assert (
        client.post(
            f"/api/v1/repairs/{rid}/tenant-verification",
            headers=_auth(tok["ten"]),
            json={"decision": "approved"},
        ).status_code
        == 200
    )
    assert (
        client.post(
            f"/api/v1/repairs/{rid}/close",
            headers=_auth(tok["owner"]),
            json={"closure_reason": "Verified and closed"},
        ).status_code
        == 200
    )
    assert db_session.get(MaintenanceRequest, bid).status == "completed"
    assert (
        client.post(
            f"/api/services/bookings/{bid}/rate",
            headers=_auth(tok["ten"]),
            json={"rating": 5, "review": "Great work"},
        ).status_code
        == 200
    )
    assert (
        client.post(
            f"/api/services/bookings/{bid}/pay",
            headers=_auth(tok["ten"]),
            json={"method": "card"},
        ).status_code
        == 200
    )

    # Once closed, verification/rework/status edits cannot reopen
    assert (
        client.post(
            f"/api/v1/repairs/{rid}/rework/start",
            headers=_auth(tok["tech"]),
            json={},
        ).status_code
        == 409
    )
    assert (
        client.patch(
            f"/api/v1/repairs/{rid}/status",
            headers=_auth(tok["owner"]),
            json={"status": "in_progress"},
        ).status_code
        == 403
    )
    assert (
        client.patch(
            f"/api/v1/repairs/{rid}/status",
            headers=_auth(tok["mgr"]),
            json={"status": "in_progress"},
        ).status_code
        == 409
    )


def test_step5_tier1_and_tier3_e2e_type_b_notification_matrix_and_jwt_revocation(
    client, db_session, tmp_path, monkeypatch
):
    """Verify full Tier 1 & Tier 3 E2E + Type B read-only enforcement + notification matrix + JWT revocation."""
    monkeypatch.setenv("PROPVERSE_UPLOADS_DIR", str(tmp_path))
    prop, _, owner, mgr, ten, tech, _, tok = _seed_step4_env(
        db_session, management_authority="manager"
    )

    # 1. Tier 1 Critical Emergency E2E (immediate escalation, technician accept -> evidence -> verify -> Type B Mgr close)
    _mock_agents(
        monkeypatch,
        issue_type="plumbing",
        severity="critical",
        required_skill="plumber",
        is_emergency=True,
    )
    t1_resp = client.post(
        "/api/ai/triage",
        headers=_auth(tok["ten"]),
        json={"property_id": prop.id, "complaint_text": "Major pipe burst flooding electrical distribution panel!"},
    )
    assert t1_resp.status_code == 200
    t1_bid = t1_resp.json()["booking_id"]
    t1_rid = db_session.query(RepairJob).filter(RepairJob.booking_id == t1_bid).one().id

    # Claim from Tier 1 open pool, start, upload after evidence, complete, verify, and close by Type B Manager
    assert client.post(f"/api/services/bookings/{t1_bid}/accept", headers=_auth(tok["tech"]), json={}).status_code == 200
    assert client.patch(f"/api/v1/repairs/{t1_rid}/status", headers=_auth(tok["tech"]), json={"status": "in_progress"}).status_code == 200
    t1_img = _upload_image(client, t1_bid, tok["tech"], "after", (255, 0, 0))
    assert client.post(
        f"/api/v1/repairs/{t1_rid}/completion",
        headers=_auth(tok["tech"]),
        json={"work_summary": "Isolated emergency leak and repaired main flange", "evidence_image_ids": [t1_img]},
    ).status_code == 200
    assert client.post(
        f"/api/v1/repairs/{t1_rid}/tenant-verification",
        headers=_auth(tok["ten"]),
        json={"decision": "approved", "rating": 5},
    ).status_code == 200
    # Type B Owner cannot close Tier 1 repair
    assert client.post(f"/api/v1/repairs/{t1_rid}/close", headers=_auth(tok["owner"]), json={}).status_code == 403
    assert client.post(f"/api/v1/repairs/{t1_rid}/close", headers=_auth(tok["mgr"]), json={}).status_code == 200

    # Verify Tier 1 Notification Matrix for Type B Owner (FYI only) & Type B Manager
    t1_own = [n for n in db_session.query(Notification).filter(Notification.user_id == owner.id, Notification.booking_id == t1_bid).all()]
    t1_mgr = [n for n in db_session.query(Notification).filter(Notification.user_id == mgr.id, Notification.booking_id == t1_bid).all()]
    assert any(n.event_key == "emergency.escalated" and (n.metadata_json or {}).get("is_fyi") is True for n in t1_own)
    assert any(n.event_key == "emergency.escalated" and (n.metadata_json or {}).get("action_required") is False for n in t1_mgr)

    # 2. Tier 3 Routine E2E (Offer -> Type B Manager Approval (Owner blocked) -> In Progress -> Rework -> Verified -> Closed)
    _mock_agents(
        monkeypatch,
        issue_type="plumbing",
        severity="routine",
        required_skill="plumber",
        is_emergency=False,
    )
    t3_resp = client.post(
        "/api/ai/triage",
        headers=_auth(tok["ten"]),
        json={"property_id": prop.id, "complaint_text": "Loose bathroom faucet handle"},
    )
    assert t3_resp.status_code == 200
    t3_bid = t3_resp.json()["booking_id"]
    t3_rid = db_session.query(RepairJob).filter(RepairJob.booking_id == t3_bid).one().id

    # Type B Owner cannot expire offer on Type B property (`403`)
    assert client.post(
        f"/api/ai/bookings/{t3_bid}/offer/expire",
        headers=_auth(tok["owner"]),
        json={"decision": "expire", "reason": "Owner attempt"},
    ).status_code == 403

    assert client.post(f"/api/ai/bookings/{t3_bid}/offer/respond", headers=_auth(tok["tech"]), json={"decision": "accept"}).status_code == 200
    assert client.post(f"/api/ai/bookings/{t3_bid}/tenant-approval", headers=_auth(tok["ten"]), json={"decision": "approved"}).status_code == 200

    # Type B Owner cannot approve Tier 3 (`403`); Type B Manager approves (`200`)
    assert client.post(f"/api/ai/bookings/{t3_bid}/owner-approval", headers=_auth(tok["owner"]), json={"decision": "approved"}).status_code == 403
    assert client.post(f"/api/ai/bookings/{t3_bid}/owner-approval", headers=_auth(tok["mgr"]), json={"decision": "approved"}).status_code == 200

    assert client.patch(f"/api/v1/repairs/{t3_rid}/status", headers=_auth(tok["tech"]), json={"status": "in_progress"}).status_code == 200
    t3_img1 = _upload_image(client, t3_bid, tok["tech"], "after", (0, 0, 255))
    assert client.post(
        f"/api/v1/repairs/{t3_rid}/completion",
        headers=_auth(tok["tech"]),
        json={"work_summary": "Tightened faucet screw", "evidence_image_ids": [t3_img1]},
    ).status_code == 200

    # Tenant rejects -> rework -> fresh evidence -> Tenant approves -> Type B Manager closes
    assert client.post(
        f"/api/v1/repairs/{t3_rid}/tenant-verification",
        headers=_auth(tok["ten"]),
        json={"decision": "rejected", "reason": "Handle still wobbles"},
    ).status_code == 200
    assert client.post(f"/api/v1/repairs/{t3_rid}/rework/start", headers=_auth(tok["tech"]), json={}).status_code == 200
    t3_img2 = _upload_image(client, t3_bid, tok["tech"], "after", (0, 255, 0))
    assert client.post(
        f"/api/v1/repairs/{t3_rid}/rework/completion",
        headers=_auth(tok["tech"]),
        json={"work_summary": "Replaced worn cartridge and tightened collar", "evidence_image_ids": [t3_img2]},
    ).status_code == 200
    assert client.post(
        f"/api/v1/repairs/{t3_rid}/tenant-verification",
        headers=_auth(tok["ten"]),
        json={"decision": "approved", "rating": 5},
    ).status_code == 200
    assert client.post(f"/api/v1/repairs/{t3_rid}/close", headers=_auth(tok["owner"]), json={}).status_code == 403
    assert client.post(f"/api/v1/repairs/{t3_rid}/close", headers=_auth(tok["mgr"]), json={}).status_code == 200

    # Check Tier 3 & Repair Notification Matrix on Type B Owner vs Type B Manager
    t3_own = db_session.query(Notification).filter(Notification.user_id == owner.id, Notification.booking_id == t3_bid).all()
    t3_mgr = db_session.query(Notification).filter(Notification.user_id == mgr.id, Notification.booking_id == t3_bid).all()
    t3_own_keys = {n.event_key for n in t3_own}
    t3_mgr_keys = {n.event_key for n in t3_mgr}
    for expected_key in ("management.approval_required", "repair.rework_required", "repair.verified", "repair.closed"):
        assert expected_key in t3_own_keys
        assert expected_key in t3_mgr_keys
    # Type B Owner must NEVER receive action_required=True on ANY notification!
    assert all(
        (n.metadata_json or {}).get("action_required") is False
        and (n.metadata_json or {}).get("is_fyi") is True
        for n in t3_own
    )
    assert any(
        n.event_key == "management.approval_required"
        and (n.metadata_json or {}).get("action_required") is True
        for n in t3_mgr
    )

    # Check manager dashboard KPI counts include 'closed' repairs accurately
    dash = client.get("/api/v1/manager/dashboard", headers=_auth(tok["mgr"])).json()
    assert dash["kpis"]["completed_repairs"] >= 2

    # 3. Verify JWT Logout revocation immediately blocks reused token
    assert client.get("/api/v1/auth/me", headers=_auth(tok["owner"])).status_code == 200
    assert client.post("/api/v1/auth/logout", headers=_auth(tok["owner"])).status_code == 200
    assert client.get("/api/v1/auth/me", headers=_auth(tok["owner"])).status_code == 401
