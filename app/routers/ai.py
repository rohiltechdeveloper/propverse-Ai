"""AI triage router connecting FastAPI with Propverse AI Complaint & Emergency agents."""

from datetime import date, datetime, timezone
import copy
import logging
from typing import Literal, Optional

from fastapi import APIRouter, Body, Depends, Header, HTTPException, Query, Request
from fastapi.responses import JSONResponse
from sqlalchemy.exc import IntegrityError, SQLAlchemyError
from sqlalchemy.orm import Session
from sqlalchemy.orm.attributes import flag_modified

from app.service_guess import guess_service_type
from app.database import get_db
from app.deps import get_current_user
from app.models import Lease, MaintenanceRequest, Property, Role, Unit, User
from app.owner_manager_deps import is_manager_actively_assigned
from app.pro_models import JobExtra
from app.schemas_ai import (
    ComplaintAnalysisOut,
    ComplaintTriageIn,
    ComplaintTriageOut,
    EmergencyAssessmentOut,
    OfferRespondIn,
    PredictiveMaintenanceIn,
    PredictiveMaintenanceOut,
    PredictiveRecommendationOut,
    RepairImageDeleteOut,
    RepairImageListOut,
    RepairImageMetaOut,
    TechnicianMatchIn,
    TechnicianMatchOut,
    TechnicianRecommendationOut,
    VisualInspectionHistoryOut,
    VisualInspectionIn,
    VisualInspectionOut,
    WorkflowApprovalIn,
    WorkflowStateOut,
)
from app.services.ai_predictive_service import (
    PredictiveOverloadError,
    PredictiveRateLimitError,
    PredictiveServiceError,
    enforce_predictive_rate_limit,
    run_predictive_maintenance_for_property,
)
from app.services.ai_technician_service import (
    TechnicianAgentError,
    build_recommendation_storage_payload,
    persist_technician_recommendations,
    recommend_technicians_for_booking,
)
from app.services.ai_triage_service import (
    ComplaintTriageResult,
    _sanitize_error_message,
    compute_ai_validation_flags,
    map_ai_severity_to_priority,
    map_ai_to_backend_service_type,
    run_complaint_triage,
)
from app.services.ai_visual_service import (
    VisualServiceError,
    delete_booking_repair_image,
    enforce_visual_rate_limit,
    get_booking_visual_inspection_history,
    list_booking_repair_images,
    read_validated_image_stream,
    run_booking_visual_inspection,
    store_booking_repair_image,
)
from app.services.tier_workflow_service import (
    _booking_mutex,
    _get_or_create_locked_job_extra_row,
    _lock_booking_row,
    build_triage_storage_payload,
    execute_unified_triage_and_workflow,
    expire_active_offer,
    find_booking_by_idempotency_key,
    get_workflow_state_for_user,
    initialize_tier_workflow_for_booking,
    record_management_approval,
    record_owner_approval,
    record_tenant_approval,
    respond_to_job_offer,
    sync_recommendations_with_workflow,
)

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api/ai", tags=["AI"])
STAFF_ANY_PROPERTY = (Role.super_admin, Role.admin, Role.agent)


def _derive_booking_title(complaint_text: str, max_len: int = 120) -> str:
    """Create a concise booking title from the first line of the complaint."""
    first_line = " ".join(complaint_text.splitlines()[0].split()).strip()
    if len(first_line) <= max_len:
        return first_line
    return first_line[: max_len - 3].rstrip() + "..."


def _resolve_and_authorize_target(
    db: Session,
    user: User,
    *,
    property_id: Optional[int],
    unit_id: Optional[int],
    supplied_address: Optional[str],
) -> tuple[Optional[int], Optional[int], str]:
    """Validate property/unit existence, relationship, and caller access permissions."""
    unit: Optional[Unit] = None
    prop: Optional[Property] = None

    if unit_id is not None:
        unit = db.get(Unit, unit_id)
        if not unit:
            raise HTTPException(status_code=404, detail="Unit not found")
        if property_id is not None and unit.property_id != property_id:
            raise HTTPException(
                status_code=400,
                detail="Unit does not belong to the specified property",
            )
        resolved_property_id: Optional[int] = unit.property_id
    else:
        resolved_property_id = property_id

    if resolved_property_id is not None:
        prop = db.get(Property, resolved_property_id)
        if not prop:
            raise HTTPException(status_code=404, detail="Property not found")

        if user.role == Role.tenant:
            lease_query = (
                db.query(Lease)
                .join(Unit, Lease.unit_id == Unit.id)
                .filter(
                    Lease.tenant_id == user.id,
                    Lease.is_active.is_(True),
                    Unit.property_id == resolved_property_id,
                )
            )
            if unit is not None:
                lease_query = lease_query.filter(Lease.unit_id == unit.id)
            if not lease_query.first():
                raise HTTPException(
                    status_code=403,
                    detail="You do not have access to this property or unit",
                )
        elif user.role == Role.owner and prop.owner_id != user.id:
            raise HTTPException(
                status_code=403,
                detail="You do not own this property",
            )
        elif user.role == Role.manager and not is_manager_actively_assigned(db, user.id, prop.id):
            raise HTTPException(
                status_code=403,
                detail="You do not manage this property",
            )
        elif user.role not in (*STAFF_ANY_PROPERTY, Role.tenant, Role.owner, Role.manager):
            raise HTTPException(status_code=403, detail="Permission denied")

    if resolved_property_id is None and not supplied_address:
        raise HTTPException(
            status_code=400,
            detail="Address is required when property_id and unit_id are not provided",
        )

    if supplied_address:
        resolved_address = supplied_address[:300]
    else:
        base_addr = (prop.address or f"{prop.title}, {prop.area}").strip() if prop else ""
        if unit is not None:
            base_addr = f"{base_addr} (Unit {unit.unit_number})".strip()
        resolved_address = base_addr[:300]

    return resolved_property_id, (unit.id if unit else None), resolved_address


def _compute_validation_flags(
    processing_status: str,
    contradiction_detected: bool,
    uncertainty_detected: bool,
) -> tuple[bool, str]:
    """Derive explicit human-review and validation state without inventing tiers."""
    return compute_ai_validation_flags(
        processing_status,
        contradiction_detected,
        uncertainty_detected,
    )


def _build_triage_storage_payload(
    triage: ComplaintTriageResult,
    *,
    unit_id: Optional[int],
    property_id: Optional[int],
) -> dict:
    """Serialize AI triage result for persistence inside JobExtra.data['ai_triage']."""
    return build_triage_storage_payload(
        triage,
        unit_id=unit_id,
        property_id=property_id,
    )


def _to_response_model(
    booking: MaintenanceRequest,
    triage: ComplaintTriageResult,
    *,
    unit_id: Optional[int],
    workflow: Optional[WorkflowStateOut] = None,
) -> ComplaintTriageOut:
    """Construct the structured API response from persisted booking and AI result."""
    requires_human_review, ai_validation_status = _compute_validation_flags(
        triage.processing_status,
        triage.contradiction_detected,
        triage.uncertainty_detected,
    )
    return ComplaintTriageOut(
        processing_status=triage.processing_status,  # type: ignore[arg-type]
        booking_id=booking.id,
        property_id=booking.property_id,
        unit_id=unit_id,
        raised_by=booking.raised_by,
        service_type=booking.service_type,
        priority=booking.priority,
        booking_status=booking.status,
        complaint_analysis=(
            ComplaintAnalysisOut(**triage.complaint_analysis.model_dump())
            if triage.complaint_analysis is not None
            else None
        ),
        emergency_assessment=(
            EmergencyAssessmentOut(**triage.emergency_assessment.model_dump())
            if triage.emergency_assessment is not None
            else None
        ),
        tier=triage.tier,
        is_emergency=triage.is_emergency,
        maintenance_urgency=triage.maintenance_urgency,
        recommended_response_window=triage.recommended_response_window,
        emergency_escalation_required=triage.emergency_escalation_required,
        owner_manager_notification_required=triage.owner_manager_notification_required,
        technician_response_required=triage.technician_response_required,
        immediate_safety_guidance=triage.immediate_safety_guidance,
        recommended_next_step=triage.recommended_next_step,
        safety_floor_applied=triage.safety_floor_applied,
        contradiction_detected=triage.contradiction_detected,
        uncertainty_detected=triage.uncertainty_detected,
        requires_human_review=requires_human_review,
        ai_validation_status=ai_validation_status,  # type: ignore[arg-type]
        persisted_in="job_extras",
        error=triage.error,
        retryable=bool(workflow.retryable) if workflow is not None else (triage.processing_status != "completed"),
        workflow=workflow,
    )


def _response_from_existing_extra(
    db: Session,
    booking: MaintenanceRequest,
    extra_row: JobExtra,
    user: Optional[User] = None,
    *,
    workflow_override: Optional[WorkflowStateOut] = None,
) -> ComplaintTriageOut:
    """Reconstruct idempotent ComplaintTriageOut from previously completed JobExtra data."""
    ai_triage = extra_row.data.get("ai_triage") or {}
    analysis_data = ai_triage.get("complaint_analysis")
    assessment_data = ai_triage.get("emergency_assessment")
    processing_status = ai_triage.get("processing_status", "completed")
    tier = ai_triage.get("tier")
    wf_out = workflow_override
    if wf_out is None and user is not None and isinstance(extra_row.data.get("workflow"), dict):
        wf_out = get_workflow_state_for_user(db, booking.id, user)
    fallback_is_emergency = bool(
        (assessment_data or {}).get("is_emergency", False) or tier == "Tier 1 - Critical"
    )
    is_emergency = bool(ai_triage.get("is_emergency", fallback_is_emergency))
    maintenance_urgency = ai_triage.get("maintenance_urgency") or (
        (assessment_data or {}).get("severity")
        or (analysis_data or {}).get("maintenance_urgency")
        or (analysis_data or {}).get("severity")
    )
    default_window = (
        "immediate"
        if tier == "Tier 1 - Critical"
        else ("within_24_hours" if tier == "Tier 2 - Urgent" else ("routine_schedule" if tier == "Tier 3 - Routine" else None))
    )
    recommended_response_window = ai_triage.get("recommended_response_window") or (
        (assessment_data or {}).get("recommended_response_window") or default_window
    )
    contradiction_detected = bool(ai_triage.get("contradiction_detected", False))
    uncertainty_detected = bool(ai_triage.get("uncertainty_detected", False))
    requires_human_review, ai_validation_status = _compute_validation_flags(
        processing_status,
        contradiction_detected,
        uncertainty_detected,
    )
    if "ai_validation_status" in ai_triage and ai_triage["ai_validation_status"] in ("validated", "needs_review", "failed"):
        ai_validation_status = ai_triage["ai_validation_status"]
    if "requires_human_review" in ai_triage:
        requires_human_review = bool(ai_triage["requires_human_review"])

    return ComplaintTriageOut(
        processing_status=processing_status,
        booking_id=booking.id,
        property_id=booking.property_id,
        unit_id=ai_triage.get("unit_id"),
        raised_by=booking.raised_by,
        service_type=booking.service_type,
        priority=booking.priority,
        booking_status=booking.status,
        complaint_analysis=ComplaintAnalysisOut(**analysis_data) if isinstance(analysis_data, dict) else None,
        emergency_assessment=EmergencyAssessmentOut(**assessment_data) if isinstance(assessment_data, dict) else None,
        tier=tier,
        is_emergency=is_emergency,
        maintenance_urgency=maintenance_urgency,
        recommended_response_window=recommended_response_window,
        emergency_escalation_required=bool(ai_triage.get("emergency_escalation_required", False)),
        owner_manager_notification_required=bool(ai_triage.get("owner_manager_notification_required", False)),
        technician_response_required=ai_triage.get("technician_response_required"),
        immediate_safety_guidance=ai_triage.get("immediate_safety_guidance"),
        recommended_next_step=ai_triage.get("recommended_next_step"),
        safety_floor_applied=bool(ai_triage.get("safety_floor_applied", False)),
        contradiction_detected=contradiction_detected,
        uncertainty_detected=uncertainty_detected,
        requires_human_review=requires_human_review,
        ai_validation_status=ai_validation_status,  # type: ignore[arg-type]
        persisted_in="job_extras",
        error=ai_triage.get("error"),
        retryable=bool(wf_out.retryable) if wf_out is not None else False,
        workflow=wf_out,
    )


def _authorize_booking_triage_retry(db: Session, user: User, booking: MaintenanceRequest) -> None:
    if user.role in STAFF_ANY_PROPERTY:
        return
    if user.role == Role.tenant and booking.raised_by == user.id:
        return
    if booking.property_id is not None:
        prop = db.get(Property, booking.property_id)
        if user.role == Role.owner and prop is not None and prop.owner_id == user.id:
            return
        if user.role == Role.manager and prop is not None and is_manager_actively_assigned(db, user.id, prop.id):
            return
    raise HTTPException(status_code=403, detail="Permission denied for this booking")


def _execute_triage_and_workflow(
    db: Session,
    *,
    booking: MaintenanceRequest,
    complaint_text: str,
    resolved_property_id: Optional[int],
    resolved_unit_id: Optional[int],
    is_retry: bool,
    idempotency_key: Optional[str] = None,
) -> ComplaintTriageOut | JSONResponse:
    locked_booking, extra_row, triage, workflow_out, already_completed = (
        execute_unified_triage_and_workflow(
            db,
            booking_id=booking.id,
            complaint_text=complaint_text,
            resolved_property_id=resolved_property_id,
            resolved_unit_id=resolved_unit_id,
            is_retry=is_retry,
            idempotency_key=idempotency_key,
            triage_runner=run_complaint_triage,
            workflow_initializer=initialize_tier_workflow_for_booking,
        )
    )
    workflow_out = _to_workflow_refreshed(locked_booking, extra_row, workflow_out)
    if already_completed and isinstance(extra_row.data, dict) and isinstance(extra_row.data.get("ai_triage"), dict):
        return _response_from_existing_extra(
            db,
            locked_booking,
            extra_row,
            workflow_override=workflow_out,
        )
    response_model = _to_response_model(
        locked_booking,
        triage,
        unit_id=resolved_unit_id,
        workflow=workflow_out,
    )
    is_tier1_degraded_success = (
        triage.processing_status == "degraded_tier1"
        and workflow_out.tier == "Tier 1 - Critical"
        and workflow_out.emergency_escalation_active is True
        and workflow_out.processing_status == "degraded_tier1"
    )
    if triage.processing_status == "completed" or is_tier1_degraded_success:
        return response_model
    return JSONResponse(status_code=502, content=response_model.model_dump())


def _to_workflow_refreshed(
    booking: MaintenanceRequest,
    extra_row: JobExtra,
    fallback_out: WorkflowStateOut,
) -> WorkflowStateOut:
    if isinstance(extra_row.data, dict) and isinstance(extra_row.data.get("workflow"), dict):
        return fallback_out.model_copy(
            update={
                "assigned_to": booking.assigned_to,
                "booking_status": booking.status,
            }
        )
    return fallback_out


@router.post(
    "/triage",
    response_model=ComplaintTriageOut,
    responses={
        502: {
            "model": ComplaintTriageOut,
            "description": "Original complaint saved, but AI agent processing failed.",
        }
    },
)
def triage_complaint(
    data: ComplaintTriageIn,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
    idempotency_key: Optional[str] = Header(default=None, alias="Idempotency-Key"),
):
    """Persist a maintenance complaint and execute AI triage + recommendation + tier workflow."""
    if user.role == Role.service_provider:
        raise HTTPException(
            status_code=403,
            detail="Providers cannot create maintenance triage requests",
        )

    clean_idem_key = idempotency_key.strip() if isinstance(idempotency_key, str) and idempotency_key.strip() else None
    if data.booking_id is None and clean_idem_key:
        idem_booking = find_booking_by_idempotency_key(
            db, user_id=user.id, idempotency_key=clean_idem_key
        )
        if idem_booking is not None:
            existing_extra = db.get(JobExtra, idem_booking.id)
            if existing_extra is not None and isinstance(existing_extra.data, dict):
                return _response_from_existing_extra(db, idem_booking, existing_extra, user)

    if data.booking_id is not None:
        existing_booking = db.get(MaintenanceRequest, data.booking_id)
        if existing_booking is None:
            raise HTTPException(status_code=404, detail="Booking not found")
        _authorize_booking_triage_retry(db, user, existing_booking)
        existing_extra = db.get(JobExtra, existing_booking.id)
        if (
            existing_extra is not None
            and isinstance(existing_extra.data, dict)
            and isinstance(existing_extra.data.get("ai_triage"), dict)
            and existing_extra.data["ai_triage"].get("processing_status") == "completed"
        ):
            return _response_from_existing_extra(db, existing_booking, existing_extra, user)
        unit_id = (
            existing_extra.data.get("ai_triage", {}).get("unit_id")
            if existing_extra and isinstance(existing_extra.data, dict)
            else None
        )
        return _execute_triage_and_workflow(
            db,
            booking=existing_booking,
            complaint_text=data.complaint_text,
            resolved_property_id=existing_booking.property_id,
            resolved_unit_id=unit_id,
            is_retry=True,
        )

    if data.scheduled_date and data.scheduled_date < date.today():
        raise HTTPException(status_code=400, detail="The date is in the past")

    resolved_property_id, resolved_unit_id, resolved_address = _resolve_and_authorize_target(
        db,
        user,
        property_id=data.property_id,
        unit_id=data.unit_id,
        supplied_address=data.address,
    )

    booking = MaintenanceRequest(
        property_id=resolved_property_id,
        raised_by=user.id,
        title=data.title or _derive_booking_title(data.complaint_text),
        description=data.complaint_text,
        priority="normal",
        service_type=guess_service_type(data.complaint_text),
        address=resolved_address,
        scheduled_date=data.scheduled_date,
        time_slot=data.time_slot,
        status="open",
    )
    try:
        db.add(booking)
        db.commit()
        db.refresh(booking)
    except SQLAlchemyError as exc:
        db.rollback()
        logger.error("Failed to persist maintenance complaint: %s", type(exc).__name__)
        raise HTTPException(
            status_code=500,
            detail="Database persistence failed while saving maintenance complaint",
        )

    return _execute_triage_and_workflow(
        db,
        booking=booking,
        complaint_text=data.complaint_text,
        resolved_property_id=resolved_property_id,
        resolved_unit_id=resolved_unit_id,
        is_retry=False,
        idempotency_key=clean_idem_key,
    )


@router.post(
    "/bookings/{booking_id}/triage/retry",
    response_model=ComplaintTriageOut,
    responses={
        502: {
            "model": ComplaintTriageOut,
            "description": "Original complaint preserved; retry AI agent processing failed.",
        }
    },
)
def retry_booking_triage(
    booking_id: int,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    """Idempotently retry AI triage on an existing complaint if AI failed, without duplicating records."""
    booking = db.get(MaintenanceRequest, booking_id)
    if booking is None:
        raise HTTPException(status_code=404, detail="Booking not found")
    _authorize_booking_triage_retry(db, user, booking)
    if booking.status in ("completed", "cancelled"):
        raise HTTPException(status_code=409, detail=f"Booking is already {booking.status}")

    extra_row = db.get(JobExtra, booking.id)
    if (
        extra_row is not None
        and isinstance(extra_row.data, dict)
        and isinstance(extra_row.data.get("ai_triage"), dict)
        and extra_row.data["ai_triage"].get("processing_status") == "completed"
    ):
        return _response_from_existing_extra(db, booking, extra_row, user)

    complaint_text = (booking.description or booking.title or "").strip()
    if not complaint_text:
        raise HTTPException(status_code=400, detail="Booking has no complaint text to analyze")
    unit_id = (
        extra_row.data.get("ai_triage", {}).get("unit_id")
        if extra_row and isinstance(extra_row.data, dict)
        else None
    )
    return _execute_triage_and_workflow(
        db,
        booking=booking,
        complaint_text=complaint_text,
        resolved_property_id=booking.property_id,
        resolved_unit_id=unit_id,
        is_retry=True,
    )


def _authorize_recommendation_access(
    db: Session,
    user: User,
    booking: MaintenanceRequest,
) -> Optional[Property]:
    """Enforce RBAC for technician recommendations on linked or unlinked bookings."""
    if user.role in (Role.tenant, Role.service_provider):
        raise HTTPException(
            status_code=403,
            detail="Permission denied for technician recommendations",
        )

    if booking.property_id is None:
        if user.role not in STAFF_ANY_PROPERTY:
            raise HTTPException(
                status_code=403,
                detail="Owners and managers cannot access bookings not linked to an assigned property",
            )
        return None

    prop = db.get(Property, booking.property_id)
    if user.role == Role.owner:
        if not prop or prop.owner_id != user.id:
            raise HTTPException(status_code=403, detail="You do not own this property")
    elif user.role == Role.manager:
        if not prop or not is_manager_actively_assigned(db, user.id, prop.id):
            raise HTTPException(status_code=403, detail="You do not manage this property")
    elif user.role not in STAFF_ANY_PROPERTY:
        raise HTTPException(status_code=403, detail="Permission denied")
    return prop


@router.post(
    "/recommend-technicians/{booking_id}",
    response_model=TechnicianMatchOut,
)
def recommend_technicians(
    booking_id: int,
    data: TechnicianMatchIn = Body(default_factory=TechnicianMatchIn),
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    """Recommend ranked technicians for a booking without automatically assigning them."""
    booking = db.get(MaintenanceRequest, booking_id)
    if not booking:
        raise HTTPException(status_code=404, detail="Booking not found")

    prop = _authorize_recommendation_access(db, user, booking)
    if booking.status in ("completed", "cancelled"):
        raise HTTPException(
            status_code=409,
            detail=f"Cannot run technician recommendation for {booking.status} booking",
        )
    extra_row = db.get(JobExtra, booking.id)

    try:
        match_result = recommend_technicians_for_booking(
            db,
            booking,
            extra_row=extra_row,
            property_obj=prop,
            max_results=data.max_results,
            service_area_override=data.service_area,
            required_qualifications=data.required_qualifications,
            use_llm_reranking=data.use_llm_reranking,
        )
    except TechnicianAgentError as exc:
        logger.warning("Technician recommendation failed for booking %s: %s", booking.id, _sanitize_error_message(exc))
        raise HTTPException(
            status_code=502,
            detail=_sanitize_error_message(exc),
        )

    storage_payload = build_recommendation_storage_payload(match_result)
    try:
        sync_recommendations_with_workflow(
            db,
            booking.id,
            storage_payload,
            recommended_items=match_result.recommendations,
        )
    except HTTPException:
        raise
    except IntegrityError as exc:
        logger.error(
            "Integrity conflict persisting technician recommendations for booking %s: %s",
            booking.id,
            type(exc).__name__,
        )
        raise HTTPException(
            status_code=500,
            detail="Database conflict while saving technician recommendations",
        )
    except SQLAlchemyError as exc:
        logger.error(
            "Failed to persist technician recommendations for booking %s: %s",
            booking.id,
            type(exc).__name__,
        )
        raise HTTPException(
            status_code=500,
            detail="Database persistence failed while saving technician recommendations",
        )

    return TechnicianMatchOut(
        booking_id=match_result.booking_id,
        property_id=match_result.property_id,
        required_skill=match_result.required_skill,
        tier=match_result.tier,
        triage_source=match_result.triage_source,  # type: ignore[arg-type]
        eta_available=match_result.eta_available,
        recommendation_count=len(match_result.recommendations),
        no_eligible_technician=len(match_result.recommendations) == 0,
        recommendations=[
            TechnicianRecommendationOut(
                technician_id=item.technician_id,
                name=item.name,
                skills=item.skills,
                availability=item.availability,
                rating=item.rating,
                review_count=item.review_count,
                is_rated=item.is_rated,
                service_area=item.service_area,
                qualifications=item.qualifications,
                estimated_arrival_minutes=item.estimated_arrival_minutes,
                recommendation_reason=item.recommendation_reason,
            )
            for item in match_result.recommendations
        ],
        persisted_in="job_extras",
    )


@router.get("/bookings/{booking_id}/workflow", response_model=WorkflowStateOut)
def get_booking_workflow(
    booking_id: int,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    """Return persisted Tier 1/2/3 workflow, notifications, approvals, offers, and authorization state."""
    return get_workflow_state_for_user(db, booking_id, user)


@router.post("/bookings/{booking_id}/tenant-approval", response_model=WorkflowStateOut)
def submit_tenant_approval(
    booking_id: int,
    data: WorkflowApprovalIn,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    """Record explicit tenant approval or rejection (required for Tier 2 and Tier 3)."""
    return record_tenant_approval(db, booking_id, user, decision=data.decision, note=data.note)


@router.post("/bookings/{booking_id}/owner-approval", response_model=WorkflowStateOut)
def submit_owner_approval(
    booking_id: int,
    data: WorkflowApprovalIn,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    """Record authority-aware management approval/rejection (Owner for Type A; active Manager for Type B)."""
    return record_management_approval(db, booking_id, user, decision=data.decision, note=data.note)


@router.post("/bookings/{booking_id}/offer/respond", response_model=WorkflowStateOut)
def submit_offer_response(
    booking_id: int,
    data: OfferRespondIn,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    """Allow the offered technician to accept, decline (triggering re-offer), or mark offer expired."""
    return respond_to_job_offer(
        db, booking_id, user, decision=data.decision, reason=data.reason
    )


@router.post("/bookings/{booking_id}/offer/expire", response_model=WorkflowStateOut)
def expire_booking_offer(
    booking_id: int,
    data: Optional[OfferRespondIn] = Body(default=None),
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    """Expire an active offer and sequentially offer the job to the next eligible technician."""
    reason = data.reason if data is not None else None
    return expire_active_offer(db, booking_id, user, reason=reason)


def _authorize_property_predictive_access(
    db: Session,
    user: User,
    property_id: int,
) -> Property:
    """Validate role, property existence, and property access before retrieving history."""
    if user.role in (Role.tenant, Role.service_provider):
        raise HTTPException(
            status_code=403,
            detail="Permission denied for predictive maintenance reports",
        )

    prop = db.get(Property, property_id)
    if prop is None:
        raise HTTPException(status_code=404, detail="Property not found")

    if user.role == Role.owner:
        if prop.owner_id != user.id:
            raise HTTPException(status_code=403, detail="You do not own this property")
    elif user.role == Role.manager:
        if not is_manager_actively_assigned(db, user.id, prop.id):
            raise HTTPException(status_code=403, detail="You do not manage this property")
    elif user.role not in STAFF_ANY_PROPERTY:
        raise HTTPException(status_code=403, detail="Permission denied")
    return prop


@router.post(
    "/properties/{property_id}/predictive-maintenance",
    response_model=PredictiveMaintenanceOut,
)
def run_property_predictive_maintenance(
    property_id: int,
    data: PredictiveMaintenanceIn = Body(default_factory=PredictiveMaintenanceIn),
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    """Analyze isolated property maintenance history via Predictive Maintenance Agent (advisory-only)."""
    prop = _authorize_property_predictive_access(db, user, property_id)

    try:
        enforce_predictive_rate_limit(user.id, property_id)
        service_result = run_predictive_maintenance_for_property(
            db,
            prop,
            max_records=data.max_records,
            include_cancelled=data.include_cancelled,
        )
    except PredictiveRateLimitError as exc:
        raise HTTPException(status_code=429, detail=str(exc))
    except PredictiveOverloadError as exc:
        raise HTTPException(status_code=503, detail=str(exc))
    except PredictiveServiceError as exc:
        raise HTTPException(status_code=502, detail=str(exc))

    report = service_result.report
    return PredictiveMaintenanceOut(
        property_id=service_result.property_id,
        history_status=service_result.history_status,  # type: ignore[arg-type]
        analyzed_record_count=service_result.analyzed_record_count,
        excluded_cancelled_count=service_result.excluded_cancelled_count,
        fallback_record_count=service_result.fallback_record_count,
        max_records_applied=service_result.max_records_applied,
        truncated_by_limit=service_result.truncated_by_limit,
        recommendations=[
            PredictiveRecommendationOut(
                property_id=item.property_id,
                issue_type=item.issue_type,
                maintenance_pattern=item.maintenance_pattern,
                supporting_evidence=list(item.supporting_evidence),
                supporting_complaint_ids=list(item.supporting_complaint_ids),
                risk_level=item.risk_level,
                suggested_preventive_action=item.suggested_preventive_action,
                cause_status=item.cause_status,
                is_cause_confirmed=item.is_cause_confirmed,
                is_future_failure_certain=item.is_future_failure_certain,
            )
            for item in report.recommendations
        ],
        active_emergencies_unaffected=report.active_emergencies_unaffected,
        repair_job_created=report.repair_job_created,
        technician_dispatched=report.technician_dispatched,
        approval_granted=report.approval_granted,
        passport_mutated=report.passport_mutated,
    )


def _authorize_visual_booking_access(
    db: Session,
    user: User,
    booking: MaintenanceRequest,
    *,
    action: Literal["view", "inspect", "upload", "delete"],
) -> None:
    """Enforce strict four-role authorization (tenant, service_provider, owner, manager) on visual endpoints."""
    if action in ("upload", "delete"):
        if user.role != Role.service_provider:
            raise HTTPException(
                status_code=403,
                detail="Only the assigned technician can upload or delete repair evidence",
            )
        if booking.assigned_to != user.id:
            raise HTTPException(
                status_code=403,
                detail="You are not the assigned technician for this booking",
            )
        return

    if user.role == Role.tenant:
        if booking.raised_by != user.id:
            raise HTTPException(
                status_code=403,
                detail="You do not have access to this booking",
            )
        return

    if user.role == Role.service_provider:
        if booking.assigned_to != user.id:
            raise HTTPException(
                status_code=403,
                detail="Only the assigned technician can access repair visual evidence for this booking",
            )
        return

    if user.role in (Role.owner, Role.manager):
        if booking.property_id is None:
            raise HTTPException(
                status_code=403,
                detail="Bookings without a linked property cannot be accessed by owners or managers",
            )
        prop = db.get(Property, booking.property_id)
        if prop is None:
            raise HTTPException(
                status_code=403,
                detail="Permission denied for this booking property",
            )
        if user.role == Role.owner and prop.owner_id != user.id:
            raise HTTPException(status_code=403, detail="You do not own this property")
        if user.role == Role.manager and not is_manager_actively_assigned(db, user.id, prop.id):
            raise HTTPException(status_code=403, detail="You do not manage this property")
        return

    raise HTTPException(status_code=403, detail="Permission denied")


def _raise_visual_http_error(exc: VisualServiceError) -> None:
    """Map sanitized VisualServiceError subclasses cleanly to FastAPI HTTPException."""
    raise HTTPException(status_code=exc.status_code, detail=exc.detail)


@router.post(
    "/bookings/{booking_id}/repair-images",
    response_model=RepairImageMetaOut,
    summary="Upload optimized repair before/after image",
    openapi_extra={
        "requestBody": {
            "required": True,
            "content": {
                "application/octet-stream": {"schema": {"type": "string", "format": "binary"}},
                "image/jpeg": {"schema": {"type": "string", "format": "binary"}},
                "image/png": {"schema": {"type": "string", "format": "binary"}},
                "image/webp": {"schema": {"type": "string", "format": "binary"}},
            },
        }
    },
    responses={
        400: {"description": "Corrupt image payload, MIME mismatch, or invalid filename."},
        401: {"description": "Authentication required."},
        403: {"description": "Only the assigned technician may upload repair images."},
        404: {"description": "Booking not found."},
        409: {"description": "Booking status, after-image prerequisite, or max active image cap conflict."},
        413: {"description": "Raw image exceeds 5 MB or optimized WebP output exceeds 2 MB."},
        415: {"description": "Unsupported image media type (JPEG, PNG, and WebP only)."},
    },
)
async def upload_booking_repair_image(
    booking_id: int,
    request: Request,
    role: Literal["before", "after"] = Query(
        ...,
        description="Photographic evidence role: 'before' or 'after'.",
    ),
    filename: Optional[str] = Query(
        default=None,
        max_length=200,
        description="Optional original filename (sanitized server-side).",
    ),
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    """Stream, validate (<=5 MB), optimize to WebP (<=2 MB), deduplicate, and store repair images."""
    booking = db.get(MaintenanceRequest, booking_id)
    if booking is None:
        raise HTTPException(status_code=404, detail=f"Booking #{booking_id} not found")

    _authorize_visual_booking_access(db, user, booking, action="upload")

    if booking.status in ("completed", "cancelled"):
        raise HTTPException(
            status_code=409,
            detail=f"Cannot upload repair images for {booking.status} booking #{booking_id}",
        )
    if role == "after" and booking.status == "open":
        raise HTTPException(
            status_code=409,
            detail="After-repair images require an active assigned/in-progress booking",
        )

    # Clear read snapshot prior to async stream reading & Pillow WebP compression
    if not db.new and not db.dirty and not db.deleted:
        db.rollback()

    try:
        raw_bytes, _, declared_or_detected_mime = await read_validated_image_stream(request)
        return store_booking_repair_image(
            db,
            booking_id=booking_id,
            role=role,
            data=raw_bytes,
            uploaded_by_user_id=user.id,
            uploaded_by_role=user.role.value,
            declared_content_type=declared_or_detected_mime,
            filename=filename,
        )
    except VisualServiceError as exc:
        _raise_visual_http_error(exc)


@router.get(
    "/bookings/{booking_id}/repair-images",
    response_model=RepairImageListOut,
    summary="List booking repair image metadata",
    responses={
        401: {"description": "Authentication required."},
        403: {"description": "Permission denied for this booking."},
        404: {"description": "Booking not found."},
    },
)
def get_booking_repair_images(
    booking_id: int,
    role: Optional[Literal["before", "after"]] = Query(
        default=None,
        description="Optional filter for 'before' or 'after' images.",
    ),
    include_deleted: bool = Query(
        default=False,
        description="Include soft-deleted inspection-referenced entries.",
    ),
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    """Retrieve sanitized repair image metadata for an authorized booking without exposing disk paths."""
    booking = db.get(MaintenanceRequest, booking_id)
    if booking is None:
        raise HTTPException(status_code=404, detail=f"Booking #{booking_id} not found")

    _authorize_visual_booking_access(db, user, booking, action="view")

    try:
        return list_booking_repair_images(
            db,
            booking_id,
            role=role,
            include_deleted=include_deleted,
        )
    except VisualServiceError as exc:
        _raise_visual_http_error(exc)


@router.delete(
    "/bookings/{booking_id}/repair-images/{image_id}",
    response_model=RepairImageDeleteOut,
    summary="Delete or soft-delete repair image",
    responses={
        401: {"description": "Authentication required."},
        403: {"description": "Only the assigned uploading technician may delete evidence."},
        404: {"description": "Booking or image not found."},
        409: {"description": "Cannot delete images for completed or cancelled bookings."},
    },
)
def remove_booking_repair_image(
    booking_id: int,
    image_id: str,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    """Physically delete unreferenced images or soft-delete inspection-referenced evidence."""
    booking = db.get(MaintenanceRequest, booking_id)
    if booking is None:
        raise HTTPException(status_code=404, detail=f"Booking #{booking_id} not found")

    _authorize_visual_booking_access(db, user, booking, action="delete")

    if booking.status in ("completed", "cancelled"):
        raise HTTPException(
            status_code=409,
            detail=f"Cannot delete repair images for {booking.status} booking #{booking_id}",
        )

    try:
        return delete_booking_repair_image(
            db,
            booking_id=booking_id,
            image_id=image_id,
            expected_uploader_user_id=user.id,
        )
    except VisualServiceError as exc:
        _raise_visual_http_error(exc)


@router.post(
    "/bookings/{booking_id}/visual-inspection",
    response_model=VisualInspectionOut,
    summary="Trigger advisory AI visual inspection",
    responses={
        400: {"description": "Invalid inspection input parameters."},
        401: {"description": "Authentication required."},
        403: {"description": "Permission denied for this booking."},
        404: {"description": "Booking or requested image not found."},
        409: {"description": "Cancelled booking, missing active images, or concurrent deletion/cancellation conflict."},
        429: {"description": "Rate limit exceeded for visual inspection requests."},
        502: {"description": "Upstream Groq Vision provider failure or timeout."},
        503: {"description": "Visual inspection concurrency capacity exhausted."},
    },
)
def trigger_booking_visual_inspection(
    booking_id: int,
    data: VisualInspectionIn = Body(default_factory=VisualInspectionIn),
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    """Run lock-free, normalized advisory AI Visual Inspection over stored WebP images."""
    booking = db.get(MaintenanceRequest, booking_id)
    if booking is None:
        raise HTTPException(status_code=404, detail=f"Booking #{booking_id} not found")

    _authorize_visual_booking_access(db, user, booking, action="inspect")

    if booking.status == "cancelled":
        raise HTTPException(
            status_code=409,
            detail=f"Cannot run visual inspection for cancelled booking #{booking_id}",
        )

    try:
        enforce_visual_rate_limit(user.id, booking_id)
        return run_booking_visual_inspection(
            db,
            booking_id=booking_id,
            triggered_by_user_id=user.id,
            triggered_by_role=user.role.value,
            inspection_in=data,
        )
    except VisualServiceError as exc:
        _raise_visual_http_error(exc)


@router.get(
    "/bookings/{booking_id}/visual-inspection",
    response_model=VisualInspectionHistoryOut,
    summary="Retrieve visual inspection results and history",
    responses={
        401: {"description": "Authentication required."},
        403: {"description": "Permission denied for this booking."},
        404: {"description": "Booking not found."},
    },
)
def get_booking_visual_inspection(
    booking_id: int,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    """Return latest advisory visual inspection, bounded history (max 20), and image availability."""
    booking = db.get(MaintenanceRequest, booking_id)
    if booking is None:
        raise HTTPException(status_code=404, detail=f"Booking #{booking_id} not found")

    _authorize_visual_booking_access(db, user, booking, action="view")

    try:
        return get_booking_visual_inspection_history(db, booking_id)
    except VisualServiceError as exc:
        _raise_visual_http_error(exc)




@router.get("/bookings/{booking_id}/recommended-technicians")
def get_recommended_technicians(
    booking_id: int,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    """Read-only technician suggestions for anyone allowed to view this booking's workflow."""
    get_workflow_state_for_user(db, booking_id, user)  # 404 / 403 checks
    booking = db.get(MaintenanceRequest, booking_id)
    if booking.status in ("completed", "cancelled"):
        return []
    prop = db.get(Property, booking.property_id) if booking.property_id else None
    try:
        result = recommend_technicians_for_booking(
            db,
            booking,
            extra_row=db.get(JobExtra, booking.id),
            property_obj=prop,
        )
    except TechnicianAgentError as exc:
        raise HTTPException(status_code=502, detail=_sanitize_error_message(exc))
    return [
        {
            "technician_id": t.technician_id,
            "name": t.name,
            "availability": t.availability,
            "rating": t.rating,
            "is_rated": t.is_rated,
            "reason": t.recommendation_reason,
        }
        for t in result.recommendations
    ]


@router.post("/bookings/{booking_id}/choose-technician", response_model=WorkflowStateOut)
def choose_technician(
    booking_id: int,
    technician_id: int = Body(..., embed=True),
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    """Tenant picks a recommended technician; the job offer moves to that technician."""
    from app.services import tier_workflow_service as tw

    if user.role != Role.tenant:
        raise HTTPException(status_code=403, detail="Only the tenant can choose")

    with _booking_mutex(booking_id):
        booking, extra_row, extra_data, wf, notifications = tw._load_locked_workflow(db, booking_id)
        if booking.raised_by != user.id:
            raise HTTPException(status_code=403, detail="This is not your booking")
        if booking.status != "open" or booking.assigned_to is not None:
            raise HTTPException(status_code=409, detail="A technician is already assigned")
        if wf.get("tenant_approval_required") and wf.get("tenant_approval_status") != "approved":
            raise HTTPException(status_code=409, detail="Please approve the booking first")

        prop = db.get(Property, booking.property_id) if booking.property_id else None
        result = recommend_technicians_for_booking(
            db, booking, extra_row=extra_row, property_obj=prop, max_results=5
        )
        chosen = next((t for t in result.recommendations if t.technician_id == technician_id), None)
        if chosen is None:
            raise HTTPException(status_code=409, detail="This technician is not available")

        offers = wf.setdefault("offers", [])
        old = next((o for o in offers if int(o["technician_id"]) == technician_id), None)
        if old is not None and old["status"] not in ("offered", "cancelled"):
            raise HTTPException(status_code=409, detail="This technician already declined or did not respond")

        for o in offers:
            if o["status"] == "offered" and int(o["technician_id"]) != technician_id:
                o["status"] = "cancelled"
                o["response_reason"] = "Tenant chose another technician"

        if old is None:
            tw._create_targeted_offer(
                db, wf, notifications, booking=booking,
                technician_id=technician_id, technician_name=chosen.name,
            )
        else:
            now = tw._utc_now()
            old["status"] = "offered"
            old["expires_at"] = (now + timedelta(minutes=max(1, int(settings.OFFER_TTL_MINUTES)))).isoformat()
            wf["active_offer_id"] = old["offer_id"]
            wf["active_offer_technician_id"] = technician_id
            wf["job_offer_status"] = "offered"

        wf["technician_acceptance_status"] = "pending"
        wf["no_technician_available"] = False
        tw.evaluate_repair_authorization_and_finalize(db, booking, wf, notifications, property_obj=prop)
        extra_data["workflow"] = wf
        extra_data["notifications"] = notifications
        extra_row.data = extra_data
        flag_modified(extra_row, "data")
        tw._portal_sync_for_booking(db, booking, extra_data, wf, property_obj=prop, actor_user=user)
        db.commit()
    return get_workflow_state_for_user(db, booking_id, user)