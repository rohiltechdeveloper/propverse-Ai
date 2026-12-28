"""Phase 2 Step 4 service: Repair verification, rework cycles, and safe closure.

Enforces strict role isolation, evidence integrity (reusing `JobExtra.data["repair_images"]`
backed by `ai_visual_service`), immutable completion/verification audit trails, strict lock
ordering (`MaintenanceRequest -> JobExtra -> RepairJob -> Submission -> Verification`),
Property Passport closure logging, and post-commit outbox notifications.
"""

from __future__ import annotations

import copy
from datetime import datetime
from typing import Any, Dict, List, Mapping, Optional, Sequence

from fastapi import HTTPException
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session
from sqlalchemy.orm.attributes import flag_modified

from app.models import MaintenanceRequest, Property, Role, User
from app.owner_manager_deps import (
    assert_property_access,
    canonical_role,
    read_ai_snapshot,
    resolve_management_authority,
)
from app.owner_manager_models import (
    ComplaintMeta,
    MaintenanceRecord,
    RepairCompletionSubmission,
    RepairJob,
    RepairStatusEvent,
    TechnicianAssignment,
    TenantRepairVerification,
    utc_now,
)
from app.pro_models import JobExtra
from app.services.notification_service import (
    dispatch_workflow_notification_events_after_commit,
    enqueue_workflow_outbox_event,
)
from app.services.tier_workflow_service import (
    _booking_mutex,
    _get_or_create_locked_job_extra_row,
    _lock_booking_row,
)

TERMINAL_REPAIR_STATUSES = frozenset({"closed", "cancelled"})
AWAITING_VERIFICATION_STATUSES = frozenset(
    {"pending_tenant_verification", "awaiting_verification", "rework_completed"}
)
ALLOWED_SUBMIT_INITIAL_STATUSES = frozenset({"in_progress", "assigned", "accepted"})


def serialize_submission(sub: RepairCompletionSubmission) -> Dict[str, Any]:
    return {
        "id": sub.id,
        "repair_job_id": sub.repair_job_id,
        "booking_id": sub.booking_id,
        "property_id": sub.property_id,
        "technician_id": sub.technician_id,
        "submission_type": sub.submission_type,
        "round_number": sub.round_number,
        "work_summary": sub.work_summary,
        "technician_notes": sub.technician_notes,
        "actual_cost_aed": float(sub.actual_cost_aed) if sub.actual_cost_aed is not None else None,
        "evidence_image_ids": list(sub.evidence_image_ids_json or []),
        "visual_evidence_snapshot": dict(sub.visual_evidence_snapshot or {}),
        "status": sub.status,
        "submitted_at": sub.submitted_at,
        "reviewed_at": sub.reviewed_at,
    }


def serialize_verification(ver: TenantRepairVerification) -> Dict[str, Any]:
    return {
        "id": ver.id,
        "repair_job_id": ver.repair_job_id,
        "submission_id": ver.submission_id,
        "booking_id": ver.booking_id,
        "property_id": ver.property_id,
        "tenant_id": ver.tenant_id,
        "decision": ver.decision,
        "rating": ver.rating,
        "rejection_category": ver.rejection_category,
        "reason": ver.reason,
        "comments": ver.comments,
        "created_at": ver.created_at,
    }


def _lock_repair_job(db: Session, repair_id: int) -> Optional[RepairJob]:
    return (
        db.query(RepairJob)
        .filter(RepairJob.id == repair_id)
        .populate_existing()
        .with_for_update()
        .first()
    )


def _assert_repair_view_access(db: Session, user: User, booking: MaintenanceRequest, job: RepairJob) -> str:
    c_role = canonical_role(user.role)
    if c_role == "super_admin":
        return c_role
    if c_role == "tenant":
        if booking.raised_by != user.id:
            raise HTTPException(403, "You can only access your own repair verification details")
        return c_role
    if c_role == "technician":
        if job.technician_id != user.id and booking.assigned_to != user.id:
            raise HTTPException(403, "You can only access your assigned repair jobs")
        return c_role
    if c_role in ("property_owner", "property_manager"):
        assert_property_access(db, user, job.property_id)
        return c_role
    raise HTTPException(403, "Permission denied for repair details")


def _extract_active_repair_images(extra_row: Optional[JobExtra], booking_id: int) -> List[Dict[str, Any]]:
    data = extra_row.data if (extra_row is not None and isinstance(extra_row.data, Mapping)) else {}
    raw_images = data.get("repair_images") or []
    active: List[Dict[str, Any]] = []
    for entry in raw_images:
        if not isinstance(entry, Mapping):
            continue
        if int(entry.get("booking_id", -1)) != int(booking_id):
            continue
        if bool(entry.get("is_deleted", False)):
            continue
        active.append(dict(entry))
    return active


def _validate_and_snapshot_evidence(
    db: Session,
    *,
    booking_id: int,
    repair_job_id: int,
    extra_row: Optional[JobExtra],
    requested_image_ids: Sequence[str],
    require_after_evidence: bool,
    is_rework: bool,
) -> tuple[List[str], Dict[str, Any]]:
    """Validate linked evidence image IDs against booking JobExtra without exposing disk paths."""
    active_images = _extract_active_repair_images(extra_row, booking_id)
    active_by_id = {str(img["image_id"]): img for img in active_images if img.get("image_id")}

    cleaned_ids: List[str] = []
    seen: set[str] = set()
    for raw_id in requested_image_ids:
        cid = str(raw_id or "").strip()
        if not cid:
            continue
        if cid in seen:
            continue
        if cid not in active_by_id:
            raise HTTPException(
                400,
                f"Evidence image '{cid}' is missing, soft-deleted, or does not belong to booking #{booking_id}",
            )
        seen.add(cid)
        cleaned_ids.append(cid)

    if not cleaned_ids and active_images:
        cleaned_ids = [str(img["image_id"]) for img in active_images if img.get("image_id")]

    selected_images = [active_by_id[cid] for cid in cleaned_ids if cid in active_by_id]
    before_ids = [str(img["image_id"]) for img in selected_images if img.get("role") == "before"]
    after_ids = [str(img["image_id"]) for img in selected_images if img.get("role") == "after"]

    if require_after_evidence and not after_ids:
        raise HTTPException(
            409,
            "At least one active after-repair image is required before submitting completion for verification",
        )

    if is_rework:
        rejected_subs = (
            db.query(RepairCompletionSubmission)
            .filter(
                RepairCompletionSubmission.repair_job_id == repair_job_id,
                RepairCompletionSubmission.status == "rejected",
            )
            .all()
        )
        prior_after_ids: set[str] = set()
        for prev_sub in rejected_subs:
            snap = prev_sub.visual_evidence_snapshot or {}
            for aid in snap.get("after_image_ids") or []:
                prior_after_ids.add(str(aid))

        if prior_after_ids and not any(aid not in prior_after_ids for aid in after_ids):
            raise HTTPException(
                409,
                "Rework completion requires newly uploaded after-repair evidence since the previous rejection",
            )

    extra_data = extra_row.data if (extra_row is not None and isinstance(extra_row.data, Mapping)) else {}
    vi = extra_data.get("visual_inspection") if isinstance(extra_data.get("visual_inspection"), Mapping) else None
    vi_summary = (
        {
            "visual_inspection_performed": True,
            "repair_status_assessment": vi.get("repair_status_assessment"),
            "confidence": vi.get("confidence"),
            "advisory_only": True,
        }
        if vi is not None
        else {"visual_inspection_performed": False, "advisory_only": True}
    )

    snapshot = {
        "before_image_ids": before_ids,
        "after_image_ids": after_ids,
        "total_evidence_count": len(cleaned_ids),
        "visual_inspection": vi_summary,
    }
    return cleaned_ids, snapshot


def submit_repair_completion(
    db: Session,
    *,
    repair_id: int,
    technician: User,
    work_summary: str,
    technician_notes: Optional[str] = None,
    actual_cost_aed: Optional[float] = None,
    evidence_image_ids: Sequence[str] = (),
    require_after_evidence: bool = True,
    is_rework: bool = False,
) -> Dict[str, Any]:
    """Technician submits initial or rework completion with evidence for mandatory tenant verification."""
    if canonical_role(technician.role) != "technician":
        raise HTTPException(403, "Only the assigned technician can submit repair completion")

    clean_summary = (work_summary or "").strip()
    if len(clean_summary) < 3:
        raise HTTPException(400, "A meaningful work_summary is required")

    job_peek = db.get(RepairJob, repair_id)
    if job_peek is None:
        raise HTTPException(404, "Repair job not found")

    with _booking_mutex(job_peek.booking_id):
        booking = _lock_booking_row(db, job_peek.booking_id)
        extra_row = _get_or_create_locked_job_extra_row(db, job_peek.booking_id, create_if_missing=False)
        job = _lock_repair_job(db, repair_id)
        if booking is None or job is None:
            raise HTTPException(404, "Repair job not found")

        if job.technician_id != technician.id or booking.assigned_to != technician.id:
            raise HTTPException(403, "Only the currently assigned technician can submit completion for this repair")

        if job.status in TERMINAL_REPAIR_STATUSES or booking.status == "cancelled":
            raise HTTPException(409, f"Cannot submit completion for {job.status} repair")

        if job.status in AWAITING_VERIFICATION_STATUSES or job.status == "verified":
            raise HTTPException(
                409,
                f"Repair is already in '{job.status}' state and cannot accept duplicate completion",
            )

        if is_rework:
            if job.status != "rework_in_progress":
                raise HTTPException(
                    409,
                    f"Rework completion requires repair status 'rework_in_progress' (currently '{job.status}')",
                )
        else:
            if job.status in ("rework_required", "rework_in_progress"):
                raise HTTPException(
                    409,
                    "Use the rework completion workflow for repairs requiring rework",
                )
            if job.status != "in_progress":
                raise HTTPException(
                    409,
                    f"Repair must be 'in_progress' before submitting completion (currently '{job.status}')",
                )

        existing_pending = (
            db.query(RepairCompletionSubmission)
            .filter(
                RepairCompletionSubmission.repair_job_id == job.id,
                RepairCompletionSubmission.status == "pending_verification",
            )
            .with_for_update()
            .first()
        )
        if existing_pending is not None:
            raise HTTPException(409, "A completion submission is already pending tenant verification")

        cleaned_ids, snapshot = _validate_and_snapshot_evidence(
            db,
            booking_id=booking.id,
            repair_job_id=job.id,
            extra_row=extra_row,
            requested_image_ids=evidence_image_ids,
            require_after_evidence=require_after_evidence,
            is_rework=is_rework,
        )

        next_round = int(job.rework_count or 0) + 1
        now = utc_now()
        submission = RepairCompletionSubmission(
            repair_job_id=job.id,
            booking_id=booking.id,
            property_id=job.property_id,
            technician_id=technician.id,
            submission_type="rework" if is_rework else "initial",
            round_number=next_round,
            work_summary=clean_summary,
            technician_notes=(technician_notes or "").strip() or None,
            actual_cost_aed=actual_cost_aed if actual_cost_aed is not None else job.actual_cost_aed,
            evidence_image_ids_json=cleaned_ids,
            visual_evidence_snapshot=snapshot,
            status="pending_verification",
            submitted_at=now,
        )
        try:
            with db.begin_nested():
                db.add(submission)
                db.flush()
        except IntegrityError as exc:
            raise HTTPException(409, "Concurrent completion submission conflict") from exc

        prev_status = job.status
        job.status = "pending_tenant_verification"
        job.completed_at = now
        job.last_submission_id = submission.id
        if technician_notes is not None:
            job.technician_notes = technician_notes.strip() or None
        if actual_cost_aed is not None:
            job.actual_cost_aed = actual_cost_aed

        # Keep MaintenanceRequest.status non-final ('in_progress') while pending tenant verification
        # so rework image uploads remain permitted and unverified rate/pay/close gates remain enforced.
        if booking.status != "in_progress":
            booking.status = "in_progress"

        meta = db.get(ComplaintMeta, booking.id)
        if meta is not None:
            meta.workflow_status = "awaiting_verification"

        db.add(
            RepairStatusEvent(
                repair_job_id=job.id,
                from_status=prev_status,
                to_status="pending_tenant_verification",
                actor_user_id=technician.id,
                actor_role="technician",
                note=(
                    f"Rework completion round #{next_round} submitted"
                    if is_rework
                    else "Initial repair completion submitted for tenant verification"
                ),
            )
        )

        outbox_ids: list[int] = []
        primary_event = "repair.rework_completed" if is_rework else "repair.completion_submitted"
        ob1 = enqueue_workflow_outbox_event(
            db,
            event_identifier=f"{primary_event}:{booking.id}:{job.id}:round:{next_round}",
            event_key=primary_event,
            category="verification",
            property_id=job.property_id,
            booking_id=booking.id,
            actor_user_id=technician.id,
            payload={
                "repair_job_id": job.id,
                "repair_status": job.status,
                "technician_id": technician.id,
                "submission_id": submission.id,
                "round_number": next_round,
            },
        )
        if ob1 is not None:
            outbox_ids.append(ob1.id)

        ob2 = enqueue_workflow_outbox_event(
            db,
            event_identifier=f"repair.verification_required:{booking.id}:{job.id}:round:{next_round}",
            event_key="repair.verification_required",
            category="verification",
            property_id=job.property_id,
            booking_id=booking.id,
            actor_user_id=technician.id,
            payload={
                "repair_job_id": job.id,
                "repair_status": job.status,
                "technician_id": technician.id,
                "submission_id": submission.id,
                "round_number": next_round,
            },
        )
        if ob2 is not None:
            outbox_ids.append(ob2.id)

        db.commit()
        db.refresh(submission)
        db.refresh(job)
        dispatch_workflow_notification_events_after_commit(db, event_ids=outbox_ids or None)
        return {
            "repair_job_id": job.id,
            "booking_id": booking.id,
            "repair_status": job.status,
            "submission": serialize_submission(submission),
        }


def start_repair_rework(
    db: Session,
    *,
    repair_id: int,
    technician: User,
    notes: Optional[str] = None,
) -> Dict[str, Any]:
    """Transition a rejected repair from `rework_required` to `rework_in_progress`."""
    if canonical_role(technician.role) != "technician":
        raise HTTPException(403, "Only the assigned technician can start repair rework")

    job_peek = db.get(RepairJob, repair_id)
    if job_peek is None:
        raise HTTPException(404, "Repair job not found")

    with _booking_mutex(job_peek.booking_id):
        booking = _lock_booking_row(db, job_peek.booking_id)
        job = _lock_repair_job(db, repair_id)
        if booking is None or job is None:
            raise HTTPException(404, "Repair job not found")

        if job.technician_id != technician.id or booking.assigned_to != technician.id:
            raise HTTPException(403, "Only the currently assigned technician can start rework for this repair")

        if job.status != "rework_required":
            raise HTTPException(
                409,
                f"Cannot start rework when repair status is '{job.status}'; expected 'rework_required'",
            )

        prev_status = job.status
        job.status = "rework_in_progress"
        booking.status = "in_progress"
        meta = db.get(ComplaintMeta, booking.id)
        if meta is not None:
            meta.workflow_status = "rework_in_progress"

        db.add(
            RepairStatusEvent(
                repair_job_id=job.id,
                from_status=prev_status,
                to_status="rework_in_progress",
                actor_user_id=technician.id,
                actor_role="technician",
                note=(notes or "").strip() or f"Rework round #{int(job.rework_count or 1)} started",
            )
        )

        ob = enqueue_workflow_outbox_event(
            db,
            event_identifier=f"repair.rework_started:{booking.id}:{job.id}:round:{int(job.rework_count or 1)}",
            event_key="repair.rework_started",
            category="repair",
            property_id=job.property_id,
            booking_id=booking.id,
            actor_user_id=technician.id,
            payload={
                "repair_job_id": job.id,
                "repair_status": "rework_in_progress",
                "technician_id": technician.id,
                "round_number": int(job.rework_count or 1),
            },
        )
        db.commit()
        db.refresh(job)
        if ob is not None:
            dispatch_workflow_notification_events_after_commit(db, event_ids=[ob.id])
        return {
            "repair_job_id": job.id,
            "booking_id": booking.id,
            "status": job.status,
            "rework_count": int(job.rework_count or 0),
        }


def submit_tenant_verification(
    db: Session,
    *,
    repair_id: int,
    tenant: User,
    decision: str,
    rating: Optional[int] = None,
    rejection_category: Optional[str] = None,
    reason: Optional[str] = None,
    comments: Optional[str] = None,
) -> Dict[str, Any]:
    """Record mandatory tenant verification (`approved` -> `verified` or `rejected` -> `rework_required`).

    Tenant is the sole repair verification authority; Owner, Manager, Technician, and Admin are
    strictly blocked (`403`). Concurrency-protected by booking mutex, row locks, and
    `uq_trv_one_verification_per_submission`.
    """
    if canonical_role(tenant.role) != "tenant":
        raise HTTPException(
            403,
            "Only the tenant who raised the complaint can verify or reject repair completion",
        )

    clean_decision = (decision or "").strip().lower()
    if clean_decision not in ("approved", "rejected"):
        raise HTTPException(400, "decision must be 'approved' or 'rejected'")

    clean_reason = (reason or "").strip() or None
    clean_comments = (comments or "").strip() or None
    if clean_decision == "rejected":
        effective_reason = clean_reason or clean_comments
        if not effective_reason or len(effective_reason) < 3:
            raise HTTPException(
                400,
                "A meaningful rejection reason (minimum 3 characters) is required when rejecting a repair",
            )
        clean_reason = effective_reason

    job_peek = db.get(RepairJob, repair_id)
    if job_peek is None:
        raise HTTPException(404, "Repair job not found")

    with _booking_mutex(job_peek.booking_id):
        booking = _lock_booking_row(db, job_peek.booking_id)
        job = _lock_repair_job(db, repair_id)
        if booking is None or job is None:
            raise HTTPException(404, "Repair job not found")

        if booking.raised_by != tenant.id:
            raise HTTPException(403, "Only the booking's tenant can submit repair verification")

        if job.status in TERMINAL_REPAIR_STATUSES or booking.status == "cancelled":
            raise HTTPException(409, f"Cannot verify repair in terminal '{job.status}' state")
        if job.status == "verified":
            raise HTTPException(409, "Repair has already been verified by tenant")
        if job.status not in AWAITING_VERIFICATION_STATUSES:
            raise HTTPException(
                409,
                f"Repair is not awaiting tenant verification (current status: '{job.status}')",
            )

        submission = (
            db.query(RepairCompletionSubmission)
            .filter(
                RepairCompletionSubmission.repair_job_id == job.id,
                RepairCompletionSubmission.status == "pending_verification",
            )
            .order_by(RepairCompletionSubmission.id.desc())
            .with_for_update()
            .first()
        )
        if submission is None:
            raise HTTPException(
                409,
                "No pending technician completion submission found for tenant verification",
            )

        now = utc_now()
        verification = TenantRepairVerification(
            repair_job_id=job.id,
            submission_id=submission.id,
            booking_id=booking.id,
            property_id=job.property_id,
            tenant_id=tenant.id,
            decision=clean_decision,
            rating=rating if clean_decision == "approved" else None,
            rejection_category=rejection_category if clean_decision == "rejected" else None,
            reason=clean_reason,
            comments=clean_comments,
            created_at=now,
        )
        try:
            with db.begin_nested():
                db.add(verification)
                db.flush()
        except IntegrityError as exc:
            raise HTTPException(
                409,
                "This completion submission has already received a verification decision",
            ) from exc

        submission.status = "approved" if clean_decision == "approved" else "rejected"
        submission.reviewed_at = now
        prev_status = job.status
        job.last_verification_id = verification.id

        outbox_ids: list[int] = []
        meta = db.get(ComplaintMeta, booking.id)

        if clean_decision == "approved":
            job.status = "verified"
            job.verified_at = now
            job.verified_by_user_id = tenant.id
            if rating is not None and booking.rating is None:
                booking.rating = rating
            if clean_comments and booking.review is None:
                booking.review = clean_comments
            if meta is not None:
                meta.workflow_status = "verified"

            db.add(
                RepairStatusEvent(
                    repair_job_id=job.id,
                    from_status=prev_status,
                    to_status="verified",
                    actor_user_id=tenant.id,
                    actor_role="tenant",
                    note=f"Tenant approved completion submission round #{submission.round_number}",
                )
            )
            ob = enqueue_workflow_outbox_event(
                db,
                event_identifier=f"repair.verified:{booking.id}:{job.id}:ver:{verification.id}",
                event_key="repair.verified",
                category="verification",
                property_id=job.property_id,
                booking_id=booking.id,
                actor_user_id=tenant.id,
                payload={
                    "repair_job_id": job.id,
                    "repair_status": "verified",
                    "technician_id": job.technician_id,
                    "submission_id": submission.id,
                    "decision": "approved",
                },
            )
            if ob is not None:
                outbox_ids.append(ob.id)
        else:
            job.status = "rework_required"
            job.rework_count = int(job.rework_count or 0) + 1
            booking.status = "in_progress"
            if meta is not None:
                meta.workflow_status = "rework_required"

            db.add(
                RepairStatusEvent(
                    repair_job_id=job.id,
                    from_status=prev_status,
                    to_status="rework_required",
                    actor_user_id=tenant.id,
                    actor_role="tenant",
                    note=f"Tenant rejected round #{submission.round_number}: {clean_reason}",
                )
            )

            ob_rej = enqueue_workflow_outbox_event(
                db,
                event_identifier=f"repair.verification_rejected:{booking.id}:{job.id}:ver:{verification.id}",
                event_key="repair.verification_rejected",
                category="verification",
                property_id=job.property_id,
                booking_id=booking.id,
                actor_user_id=tenant.id,
                payload={
                    "repair_job_id": job.id,
                    "repair_status": "rework_required",
                    "technician_id": job.technician_id,
                    "submission_id": submission.id,
                    "decision": "rejected",
                },
            )
            if ob_rej is not None:
                outbox_ids.append(ob_rej.id)

            ob_rew = enqueue_workflow_outbox_event(
                db,
                event_identifier=f"repair.rework_required:{booking.id}:{job.id}:ver:{verification.id}",
                event_key="repair.rework_required",
                category="verification",
                property_id=job.property_id,
                booking_id=booking.id,
                actor_user_id=tenant.id,
                payload={
                    "repair_job_id": job.id,
                    "repair_status": "rework_required",
                    "technician_id": job.technician_id,
                    "submission_id": submission.id,
                    "round_number": job.rework_count,
                },
            )
            if ob_rew is not None:
                outbox_ids.append(ob_rew.id)

        db.commit()
        db.refresh(verification)
        db.refresh(job)
        dispatch_workflow_notification_events_after_commit(db, event_ids=outbox_ids or None)
        return {
            "repair_job_id": job.id,
            "booking_id": booking.id,
            "repair_status": job.status,
            "rework_count": int(job.rework_count or 0),
            "verification": serialize_verification(verification),
        }


def _assert_close_authority(
    db: Session,
    actor: User,
    booking: MaintenanceRequest,
    job: RepairJob,
) -> str:
    """Only booking tenant or authoritative property management (Owner on Type A; active Manager on Type B) can close."""
    c_role = canonical_role(actor.role)
    if c_role == "technician":
        raise HTTPException(403, "Technicians cannot close repair jobs")
    if c_role == "super_admin":
        return c_role
    if c_role == "tenant":
        if booking.raised_by != actor.id:
            raise HTTPException(403, "You can only close repairs for your own booking")
        return c_role

    prop = assert_property_access(db, actor, job.property_id)
    authority_res = resolve_management_authority(db, prop.id)
    if c_role == "property_manager" and authority_res.authority.value == "owner":
        raise HTTPException(
            403,
            "Property is owner-managed (Type A); manager cannot close repair jobs",
        )
    if c_role == "property_owner" and authority_res.authority.value == "manager":
        raise HTTPException(
            403,
            "Property is manager-managed (Type B); owner has read-only oversight and cannot close repair jobs",
        )
    if c_role in ("property_owner", "property_manager"):
        return c_role
    raise HTTPException(403, "Permission denied to close repair job")


def close_verified_repair(
    db: Session,
    *,
    repair_id: int,
    actor: User,
    closure_reason: Optional[str] = None,
) -> Dict[str, Any]:
    """Safely & idempotently close a repair ONLY after mandatory tenant verification."""
    job_peek = db.get(RepairJob, repair_id)
    if job_peek is None:
        raise HTTPException(404, "Repair job not found")

    clean_reason = (closure_reason or "").strip() or None

    with _booking_mutex(job_peek.booking_id):
        booking = _lock_booking_row(db, job_peek.booking_id)
        extra_row = _get_or_create_locked_job_extra_row(db, job_peek.booking_id, create_if_missing=False)
        job = _lock_repair_job(db, repair_id)
        if booking is None or job is None:
            raise HTTPException(404, "Repair job not found")

        c_role = _assert_close_authority(db, actor, booking, job)

        if job.status == "closed":
            return {
                "repair_job_id": job.id,
                "booking_id": booking.id,
                "repair_status": "closed",
                "booking_status": booking.status,
                "closed_at": job.closed_at,
                "closed_by_user_id": job.closed_by_user_id,
                "already_closed": True,
            }

        if job.status != "verified":
            raise HTTPException(
                409,
                f"Repair cannot be closed before mandatory tenant verification (current status: '{job.status}')",
            )

        approved_ver = (
            db.query(TenantRepairVerification)
            .filter(
                TenantRepairVerification.repair_job_id == job.id,
                TenantRepairVerification.decision == "approved",
            )
            .order_by(TenantRepairVerification.id.desc())
            .with_for_update()
            .first()
        )
        if approved_ver is None:
            raise HTTPException(
                409,
                "Repair cannot be closed without an approved tenant verification record",
            )

        pending_sub = (
            db.query(RepairCompletionSubmission.id)
            .filter(
                RepairCompletionSubmission.repair_job_id == job.id,
                RepairCompletionSubmission.status == "pending_verification",
            )
            .first()
        )
        if pending_sub is not None:
            raise HTTPException(
                409,
                "Cannot close repair while a completion submission is still pending verification",
            )

        now = utc_now()
        job.status = "closed"
        job.closed_at = now
        job.closed_by_user_id = actor.id
        job.closure_reason = clean_reason

        booking.status = "completed"

        meta = db.get(ComplaintMeta, booking.id)
        if meta is not None:
            meta.workflow_status = "closed"

        active_assignments = (
            db.query(TechnicianAssignment)
            .filter(
                TechnicianAssignment.repair_job_id == job.id,
                TechnicianAssignment.status == "active",
            )
            .all()
        )
        for assign_row in active_assignments:
            assign_row.status = "completed"
            assign_row.ended_at = now

        if extra_row is not None and isinstance(extra_row.data, dict):
            updated_extra = copy.deepcopy(extra_row.data)
            updated_extra["repair_verification"] = {
                "repair_job_id": job.id,
                "verified_by_user_id": job.verified_by_user_id,
                "verified_at": job.verified_at.isoformat() if job.verified_at else None,
                "closed_at": now.isoformat(),
                "closed_by_user_id": actor.id,
                "rework_count": int(job.rework_count or 0),
                "status": "closed",
            }
            extra_row.data = updated_extra
            flag_modified(extra_row, "data")

        db.add(
            RepairStatusEvent(
                repair_job_id=job.id,
                from_status="verified",
                to_status="closed",
                actor_user_id=actor.id,
                actor_role=c_role,
                note=clean_reason or "Verified repair safely closed",
            )
        )

        # Record verified closure once in Property Passport (idempotent check).
        existing_passport_rec = (
            db.query(MaintenanceRecord.id)
            .filter(
                MaintenanceRecord.repair_job_id == job.id,
                MaintenanceRecord.record_type == "verification",
            )
            .first()
        )
        if existing_passport_rec is None:
            tech_user = db.get(User, job.technician_id) if job.technician_id else None
            db.add(
                MaintenanceRecord(
                    property_id=job.property_id,
                    unit_id=job.unit_id,
                    booking_id=booking.id,
                    repair_job_id=job.id,
                    record_type="verification",
                    category=(meta.category if meta else booking.service_type) or "General",
                    title=f"Verified repair closed: {job.title}"[:200],
                    description=clean_reason or "Tenant verified completion and repair safely closed.",
                    performed_by=tech_user.name if tech_user else None,
                    performed_at=job.verified_at or now,
                    verification_status="verified",
                    created_by_user_id=actor.id,
                )
            )

        ob = enqueue_workflow_outbox_event(
            db,
            event_identifier=f"repair.closed:{booking.id}:{job.id}",
            event_key="repair.closed",
            category="verification",
            property_id=job.property_id,
            booking_id=booking.id,
            actor_user_id=actor.id,
            payload={
                "repair_job_id": job.id,
                "repair_status": "closed",
                "technician_id": job.technician_id,
            },
        )
        db.commit()
        db.refresh(job)
        db.refresh(booking)
        if ob is not None:
            dispatch_workflow_notification_events_after_commit(db, event_ids=[ob.id])

        return {
            "repair_job_id": job.id,
            "booking_id": booking.id,
            "repair_status": job.status,
            "booking_status": booking.status,
            "closed_at": job.closed_at,
            "closed_by_user_id": job.closed_by_user_id,
            "already_closed": False,
        }


def list_repair_submissions(
    db: Session,
    *,
    repair_id: int,
    user: User,
) -> Dict[str, Any]:
    job = db.get(RepairJob, repair_id)
    if job is None:
        raise HTTPException(404, "Repair job not found")
    booking = db.get(MaintenanceRequest, job.booking_id)
    if booking is None:
        raise HTTPException(404, "Booking not found")
    _assert_repair_view_access(db, user, booking, job)

    subs = (
        db.query(RepairCompletionSubmission)
        .filter(RepairCompletionSubmission.repair_job_id == job.id)
        .order_by(RepairCompletionSubmission.round_number.asc(), RepairCompletionSubmission.id.asc())
        .all()
    )
    return {
        "repair_job_id": job.id,
        "booking_id": booking.id,
        "status": job.status,
        "rework_count": int(job.rework_count or 0),
        "submissions": [serialize_submission(s) for s in subs],
    }


def get_repair_verification_history(
    db: Session,
    *,
    repair_id: int,
    user: User,
) -> Dict[str, Any]:
    job = db.get(RepairJob, repair_id)
    if job is None:
        raise HTTPException(404, "Repair job not found")
    booking = db.get(MaintenanceRequest, job.booking_id)
    if booking is None:
        raise HTTPException(404, "Booking not found")
    _assert_repair_view_access(db, user, booking, job)

    subs = (
        db.query(RepairCompletionSubmission)
        .filter(RepairCompletionSubmission.repair_job_id == job.id)
        .order_by(RepairCompletionSubmission.round_number.asc(), RepairCompletionSubmission.id.asc())
        .all()
    )
    vers = (
        db.query(TenantRepairVerification)
        .filter(TenantRepairVerification.repair_job_id == job.id)
        .order_by(TenantRepairVerification.created_at.asc(), TenantRepairVerification.id.asc())
        .all()
    )
    events = (
        db.query(RepairStatusEvent)
        .filter(RepairStatusEvent.repair_job_id == job.id)
        .order_by(RepairStatusEvent.created_at.asc(), RepairStatusEvent.id.asc())
        .all()
    )
    snap = read_ai_snapshot(db, booking.id)
    return {
        "repair_job_id": job.id,
        "booking_id": booking.id,
        "property_id": job.property_id,
        "status": job.status,
        "rework_count": int(job.rework_count or 0),
        "verified_at": job.verified_at,
        "verified_by_user_id": job.verified_by_user_id,
        "closed_at": job.closed_at,
        "closed_by_user_id": job.closed_by_user_id,
        "closure_reason": job.closure_reason,
        "submissions": [serialize_submission(s) for s in subs],
        "verifications": [serialize_verification(v) for v in vers],
        "timeline": [
            {
                "id": e.id,
                "from_status": e.from_status,
                "to_status": e.to_status,
                "actor_user_id": e.actor_user_id,
                "actor_role": e.actor_role,
                "note": e.note,
                "created_at": e.created_at,
            }
            for e in events
        ],
        "evidence_images": snap["repair_images"],
        "visual_inspection": snap["visual_inspection"],
    }


def validate_repair_status_bypass_guard(
    *,
    target_status: str,
    current_repair_status: Optional[str],
    actor_role: str,
) -> None:
    """Prevent non-tenant verification or unverified closure via legacy status update endpoints."""
    if current_repair_status in TERMINAL_REPAIR_STATUSES:
        raise HTTPException(
            409,
            f"Repair is in terminal '{current_repair_status}' state and cannot be modified",
        )
    if target_status in ("verified", "closed"):
        raise HTTPException(
            403 if target_status == "verified" else 409,
            (
                "Repair verification requires the mandatory tenant verification workflow (/tenant-verification)"
                if target_status == "verified"
                else "Repair closure is only allowed via /close after mandatory tenant verification"
            ),
        )
    if target_status == "completed" and current_repair_status != "verified":
        raise HTTPException(
            409,
            "Repair cannot be marked completed without mandatory tenant verification; submit completion for verification instead",
        )
