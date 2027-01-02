"""Centralized Tier 1 / Tier 2 / Tier 3 workflow orchestration, notifications, offers, approvals & authorization."""

from contextlib import contextmanager
import copy
from datetime import datetime, timedelta, timezone
import inspect
import logging
import re
from threading import RLock
from typing import Any, Callable, Iterator, Mapping, Optional, Protocol, Sequence

from fastapi import HTTPException
from sqlalchemy.exc import IntegrityError, SQLAlchemyError
from sqlalchemy.orm import Session
from sqlalchemy.orm.attributes import flag_modified

from app.config import settings
from app.deps import get_provider_db_skills
from app.models import MaintenanceRequest, ManagementAuthority, Property, Role, User
from app.owner_manager_deps import (
    authorize_management_authority_actor,
    canonical_role,
    is_manager_actively_assigned,
    lock_property_row,
    normalize_tier,
    property_mutex,
    resolve_management_authority,
)
from app.owner_manager_models import (
    ApprovalEvent,
    ComplaintMeta,
    RepairApproval,
    RepairJob,
    RepairStatusEvent,
    TechnicianAssignment,
    utc_now,
)
from app.pro_models import JobExtra, ProProfile
from app.schemas_ai import (
    JobOfferOut,
    ManagementApprovalRecordOut,
    NotificationEventOut,
    WorkflowStateOut,
)
from app.services.ai_technician_service import (
    TechnicianAgentError,
    TechnicianMatchServiceResult,
    build_recommendation_storage_payload,
    recommend_technicians_for_booking,
)
from app.services.ai_triage_service import (
    ComplaintTriageResult,
    compute_ai_validation_flags,
    map_ai_severity_to_priority,
    map_ai_to_backend_service_type,
    run_complaint_triage,
)
from app.services.notification_service import (
    dispatch_workflow_notification_events_after_commit,
    enqueue_workflow_outbox_event,
)

logger = logging.getLogger(__name__)

TIER_1 = "Tier 1 - Critical"
TIER_2 = "Tier 2 - Urgent"
TIER_3 = "Tier 3 - Routine"
VALID_TIERS = frozenset({TIER_1, TIER_2, TIER_3})

_EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")
_PHONE_ALLOWED_RE = re.compile(r"^\+?[\d\s\-()]{7,25}$")
_RETRYABLE_DELIVERY_STATUSES = frozenset({"pending", "failed", "provider_unconfirmed"})

_LOCK_REGISTRY_GUARD = RLock()
_BOOKING_LOCKS: dict[int, RLock] = {}
_BOOKING_LOCK_WAITERS: dict[int, int] = {}


class ExternalNotificationProvider(Protocol):
    """Protocol for an optional external notification transport (email/SMS/push/webhook)."""

    def send(
        self,
        *,
        event_type: str,
        recipient_role: str,
        recipient_destination: Optional[str],
        message: str,
        booking_id: int,
    ) -> bool:
        """Deliver notification and return True only on confirmed delivery."""


_EXTERNAL_NOTIFICATION_PROVIDER: Optional[ExternalNotificationProvider] = None


def set_external_notification_provider(
    provider: Optional[ExternalNotificationProvider],
) -> None:
    """Configure or clear the optional external notification provider (useful for providers & tests)."""
    global _EXTERNAL_NOTIFICATION_PROVIDER
    _EXTERNAL_NOTIFICATION_PROVIDER = provider


@contextmanager
def _booking_mutex(booking_id: int) -> Iterator[None]:
    """Process-local coordination lock with automatic cleanup; DB FOR UPDATE locks enforce cross-worker safety."""
    with _LOCK_REGISTRY_GUARD:
        lock = _BOOKING_LOCKS.setdefault(booking_id, RLock())
        _BOOKING_LOCK_WAITERS[booking_id] = _BOOKING_LOCK_WAITERS.get(booking_id, 0) + 1
    lock.acquire()
    try:
        yield
    finally:
        lock.release()
        with _LOCK_REGISTRY_GUARD:
            remaining = _BOOKING_LOCK_WAITERS.get(booking_id, 1) - 1
            if remaining <= 0:
                _BOOKING_LOCK_WAITERS.pop(booking_id, None)
                _BOOKING_LOCKS.pop(booking_id, None)
            else:
                _BOOKING_LOCK_WAITERS[booking_id] = remaining


def _lock_booking_row(db: Session, booking_id: int) -> Optional[MaintenanceRequest]:
    """Acquire row lock on MaintenanceRequest first to preserve global lock order: MaintenanceRequest -> JobExtra -> ProProfile."""
    return (
        db.query(MaintenanceRequest)
        .filter(MaintenanceRequest.id == booking_id)
        .populate_existing()
        .with_for_update()
        .first()
    )


def _get_or_create_locked_job_extra_row(
    db: Session,
    booking_id: int,
    *,
    create_if_missing: bool = True,
) -> Optional[JobExtra]:
    """Fetch JobExtra under FOR UPDATE lock, handling concurrent first-insert races via savepoint."""
    row = (
        db.query(JobExtra)
        .filter(JobExtra.booking_id == booking_id)
        .populate_existing()
        .with_for_update()
        .first()
    )
    if row is not None or not create_if_missing:
        return row

    try:
        with db.begin_nested():
            row = JobExtra(booking_id=booking_id, data={})
            db.add(row)
            db.flush()
    except IntegrityError:
        row = (
            db.query(JobExtra)
            .filter(JobExtra.booking_id == booking_id)
            .populate_existing()
            .with_for_update()
            .first()
        )
        return row

    # Ensure row is locked consistently on dialects/drivers supporting FOR UPDATE.
    locked = (
        db.query(JobExtra)
        .filter(JobExtra.booking_id == booking_id)
        .populate_existing()
        .with_for_update()
        .first()
    )
    return locked or row


def merge_job_extra_locked(
    db: Session,
    booking_id: int,
    **values: Any,
) -> dict[str, Any]:
    """Atomically merge keys into JobExtra.data under MaintenanceRequest -> JobExtra FOR UPDATE locks (caller commits)."""
    _lock_booking_row(db, booking_id)
    row = _get_or_create_locked_job_extra_row(db, booking_id, create_if_missing=True)
    assert row is not None
    merged = copy.deepcopy(row.data) if isinstance(row.data, dict) else {}
    merged.update(values)
    row.data = merged
    flag_modified(row, "data")
    return merged


def _get_or_create_locked_pro_profile(
    db: Session,
    user_id: int,
    *,
    default_data: Optional[dict[str, Any]] = None,
) -> ProProfile:
    """Lock ProProfile row under FOR UPDATE (safe against concurrent first-insert IntegrityError)."""
    row = (
        db.query(ProProfile)
        .filter(ProProfile.user_id == user_id)
        .with_for_update()
        .first()
    )
    if row is not None:
        return row

    try:
        with db.begin_nested():
            row = ProProfile(user_id=user_id, data=copy.deepcopy(default_data or {}))
            db.add(row)
            db.flush()
    except IntegrityError:
        row = (
            db.query(ProProfile)
            .filter(ProProfile.user_id == user_id)
            .with_for_update()
            .first()
        )
        assert row is not None
        return row

    locked = (
        db.query(ProProfile)
        .filter(ProProfile.user_id == user_id)
        .with_for_update()
        .first()
    )
    return locked or row


def record_locked_pro_decline(
    db: Session,
    technician_id: int,
    booking_id: int,
    *,
    base_data: Optional[dict[str, Any]] = None,
    commit: bool = False,
) -> list[int]:
    """Append booking_id to ProProfile.data['declined'] under FOR UPDATE lock without duplicates."""
    pro_row = _get_or_create_locked_pro_profile(
        db,
        technician_id,
        default_data=base_data,
    )
    pdata = copy.deepcopy(pro_row.data) if isinstance(pro_row.data, dict) else copy.deepcopy(base_data or {})
    declined_list = list(pdata.get("declined") or [])
    if booking_id not in declined_list:
        declined_list.append(booking_id)
    pdata["declined"] = declined_list
    pro_row.data = pdata
    flag_modified(pro_row, "data")
    if commit:
        db.commit()
    return declined_list


def _utc_now() -> datetime:
    return datetime.now(timezone.utc)


def _utc_now_iso() -> str:
    return _utc_now().isoformat()


def _parse_iso(ts: Optional[str]) -> Optional[datetime]:
    if not ts or not isinstance(ts, str):
        return None
    try:
        parsed = datetime.fromisoformat(ts)
        if parsed.tzinfo is None:
            parsed = parsed.replace(tzinfo=timezone.utc)
        return parsed
    except ValueError:
        return None


def _is_offer_expired(offer: Mapping[str, Any], *, now: Optional[datetime] = None) -> bool:
    exp = _parse_iso(offer.get("expires_at"))
    if exp is None:
        return False
    ref = now or _utc_now()
    return ref >= exp


def _validate_ai_tier(triage: ComplaintTriageResult) -> Optional[str]:
    """Accept ONLY the tier returned by the AI Engine; never reclassify tiers in FastAPI."""
    if triage.tier is None:
        return None
    if triage.tier not in VALID_TIERS:
        raise ValueError(f"Unsupported tier returned by AI Engine: '{triage.tier}'")
    return triage.tier


def _resolve_owner_contact(
    db: Session, property_obj: Optional[Property]
) -> tuple[Optional[int], Optional[str]]:
    if property_obj is None or property_obj.owner_id is None:
        return None, None
    owner = db.get(User, property_obj.owner_id)
    if owner is None:
        return None, None
    return owner.id, owner.email


def _resolve_user_contact(db: Session, user_id: Optional[int]) -> tuple[Optional[str], Optional[str]]:
    if user_id is None:
        return None, None
    user = db.get(User, user_id)
    if user is None:
        return None, None
    return user.name, user.email


def _invoke_provider_send(
    provider: ExternalNotificationProvider,
    *,
    event_type: str,
    channel: Optional[str],
    recipient_role: str,
    recipient_destination: Optional[str],
    subject: Optional[str],
    message: str,
    metadata: Optional[Mapping[str, Any]],
    booking_id: int,
) -> bool:
    """Invoke external provider supporting both minimal and channel-aware send() signatures."""
    kwargs: dict[str, Any] = {
        "event_type": event_type,
        "recipient_role": recipient_role,
        "recipient_destination": recipient_destination,
        "message": message,
        "booking_id": booking_id,
    }
    try:
        sig = inspect.signature(provider.send)
        accepts_var_kw = any(
            p.kind == inspect.Parameter.VAR_KEYWORD for p in sig.parameters.values()
        )
        if accepts_var_kw or "channel" in sig.parameters:
            kwargs["channel"] = channel
        if accepts_var_kw or "subject" in sig.parameters:
            kwargs["subject"] = subject
        if accepts_var_kw or "metadata" in sig.parameters:
            kwargs["metadata"] = metadata
    except (TypeError, ValueError):
        pass
    return bool(provider.send(**kwargs))


def _append_notification(
    notifications: list[dict[str, Any]],
    *,
    booking_id: int,
    dedup_key: str,
    event_type: str,
    recipient_role: str,
    recipient_user_id: Optional[int],
    recipient_destination: Optional[str],
    message: str,
    channel: Optional[str] = None,
    subject: Optional[str] = None,
    metadata: Optional[Mapping[str, Any]] = None,
    base_delivery_status: str = "pending",
    retry_if_undelivered: bool = False,
) -> dict[str, Any]:
    """Append a deduplicated notification event; attempt external transport without failing escalation."""
    existing_match: Optional[dict[str, Any]] = None
    for existing in notifications:
        if existing.get("dedup_key") == dedup_key:
            existing_match = existing
            break

    if existing_match is not None:
        if (
            not retry_if_undelivered
            or existing_match.get("delivery_status") not in _RETRYABLE_DELIVERY_STATUSES
        ):
            return existing_match

    external_sent = False
    delivery_status = base_delivery_status
    error_text: Optional[str] = None

    provider = _EXTERNAL_NOTIFICATION_PROVIDER
    if provider is not None and recipient_destination and base_delivery_status == "pending":
        try:
            confirmed = _invoke_provider_send(
                provider,
                event_type=event_type,
                channel=channel,
                recipient_role=recipient_role,
                recipient_destination=recipient_destination,
                subject=subject,
                message=message,
                metadata=metadata,
                booking_id=booking_id,
            )
            if confirmed:
                external_sent = True
                delivery_status = "sent"
            else:
                delivery_status = "provider_unconfirmed"
        except Exception as exc:
            error_text = f"{type(exc).__name__}: {str(exc)[:250]}"
            delivery_status = "failed"
            logger.warning(
                "External notification delivery failed for booking %s (%s): %s",
                booking_id,
                event_type,
                error_text,
            )
    elif provider is None and recipient_destination and base_delivery_status == "pending":
        error_text = "External notification provider is not configured; delivery unavailable."

    if existing_match is not None:
        existing_match["recipient_destination"] = recipient_destination
        existing_match["subject"] = subject
        existing_match["message"] = message
        existing_match["metadata"] = dict(metadata) if metadata is not None else None
        existing_match["external_delivery_sent"] = external_sent
        existing_match["delivery_status"] = delivery_status
        existing_match["error"] = error_text
        return existing_match

    event = {
        "event_id": f"NTF-{booking_id}-{len(notifications) + 1}",
        "dedup_key": dedup_key,
        "event_type": event_type,
        "channel": channel,
        "recipient_role": recipient_role,
        "recipient_user_id": recipient_user_id,
        "recipient_destination": recipient_destination,
        "subject": subject,
        "message": message,
        "metadata": dict(metadata) if metadata is not None else None,
        "created_at": _utc_now_iso(),
        "external_delivery_sent": external_sent,
        "delivery_status": delivery_status,
        "error": error_text,
    }
    notifications.append(event)
    return event


def _append_owner_notification(
    db: Session,
    notifications: list[dict[str, Any]],
    *,
    booking: MaintenanceRequest,
    property_obj: Optional[Property],
    dedup_key: str,
    event_type: str,
    message: str,
    retry_if_undelivered: bool = False,
) -> dict[str, Any]:
    owner_id, owner_email = _resolve_owner_contact(db, property_obj)
    return _append_notification(
        notifications,
        booking_id=booking.id,
        dedup_key=dedup_key,
        event_type=event_type,
        channel="email" if owner_email else "in_app",
        recipient_role="owner",
        recipient_user_id=owner_id,
        recipient_destination=owner_email,
        message=message,
        base_delivery_status=("pending" if owner_id is not None else "missing_property_owner"),
        retry_if_undelivered=retry_if_undelivered,
    )


def _is_valid_email(value: str) -> bool:
    return bool(_EMAIL_RE.match(value.strip()))


def _is_valid_phone(value: str) -> bool:
    cleaned = value.strip()
    if not _PHONE_ALLOWED_RE.match(cleaned):
        return False
    digits = [ch for ch in cleaned if ch.isdigit()]
    return len(digits) >= 7


def _resolve_platform_emergency_contacts() -> tuple[Optional[str], Optional[str], list[str]]:
    """Resolve & validate platform emergency email and SMS contacts from env configuration."""
    raw_email = (settings.EMERGENCY_ALERT_EMAIL or "").strip() or None
    raw_phone = (settings.EMERGENCY_ALERT_PHONE or "").strip() or None
    raw_legacy = (settings.EMERGENCY_ALERT_RECIPIENT or "").strip() or None

    invalid_fields: list[str] = []
    valid_email: Optional[str] = None
    valid_phone: Optional[str] = None

    if raw_email is not None:
        if _is_valid_email(raw_email):
            valid_email = raw_email
        else:
            invalid_fields.append("EMERGENCY_ALERT_EMAIL")
            logger.warning("Invalid EMERGENCY_ALERT_EMAIL configuration ignored.")

    if raw_phone is not None:
        if _is_valid_phone(raw_phone):
            valid_phone = raw_phone
        else:
            invalid_fields.append("EMERGENCY_ALERT_PHONE")
            logger.warning("Invalid EMERGENCY_ALERT_PHONE configuration ignored.")

    if valid_email is None and valid_phone is None and raw_legacy is not None:
        if "@" in raw_legacy:
            if _is_valid_email(raw_legacy):
                valid_email = raw_legacy
            else:
                invalid_fields.append("EMERGENCY_ALERT_RECIPIENT")
                logger.warning("Invalid EMERGENCY_ALERT_RECIPIENT email configuration ignored.")
        else:
            if _is_valid_phone(raw_legacy):
                valid_phone = raw_legacy
            else:
                invalid_fields.append("EMERGENCY_ALERT_RECIPIENT")
                logger.warning("Invalid EMERGENCY_ALERT_RECIPIENT phone configuration ignored.")

    return valid_email, valid_phone, invalid_fields


def _build_platform_emergency_payloads(
    booking: MaintenanceRequest,
    extra_data: Mapping[str, Any],
    *,
    tier: str,
) -> tuple[str, str, str, dict[str, Any]]:
    """Build Email subject/body, SMS body, and structured emergency metadata from persisted booking & AI triage."""
    emergency_id = f"EMG-{booking.id}"
    ai_triage = extra_data.get("ai_triage") if isinstance(extra_data.get("ai_triage"), Mapping) else {}
    assessment = (
        ai_triage.get("emergency_assessment")
        if isinstance(ai_triage.get("emergency_assessment"), Mapping)
        else {}
    )
    emergency_type = str(assessment.get("emergency_type") or "critical_emergency")
    severity = str(assessment.get("severity") or "critical")
    safety_summary = str(
        assessment.get("immediate_safety_guidance")
        or ai_triage.get("immediate_safety_guidance")
        or "Immediate safety escalation required."
    )
    property_address = (booking.address or f"Property ID {booking.property_id}").strip()
    description = (booking.description or booking.title or "").strip()
    reported_at = (
        booking.created_at.isoformat() if booking.created_at is not None else _utc_now_iso()
    )
    current_status = "emergency_escalation_active"

    metadata = {
        "emergency_id": emergency_id,
        "complaint_id": booking.id,
        "property_id": booking.property_id,
        "property_address": property_address,
        "emergency_type": emergency_type,
        "emergency_severity": severity,
        "ai_emergency_summary": safety_summary,
        "complaint_description": description,
        "reported_timestamp": reported_at,
        "current_emergency_status": current_status,
    }
    email_subject = f"[{tier}] Emergency Alert {emergency_id} - {emergency_type} (Complaint #{booking.id})"
    email_body = (
        f"Emergency ID: {emergency_id}\n"
        f"Complaint ID: {booking.id}\n"
        f"Property Address: {property_address}\n"
        f"Emergency Type: {emergency_type}\n"
        f"Emergency Severity: {severity}\n"
        f"AI Emergency Assessment Summary: {safety_summary}\n"
        f"Complaint Description: {description}\n"
        f"Reported Timestamp: {reported_at}\n"
        f"Current Emergency Status: {current_status}"
    )
    sms_body = (
        f"CRITICAL EMERGENCY {emergency_id} (Complaint #{booking.id}): {emergency_type} at "
        f"{property_address}. Escalate immediately."
    )
    return email_subject, email_body, sms_body, metadata


def _execute_platform_emergency_alert(
    notifications: list[dict[str, Any]],
    *,
    booking: MaintenanceRequest,
    extra_data: Mapping[str, Any],
    tier: str,
    retry_if_undelivered: bool = False,
) -> tuple[str, Optional[str]]:
    """Action A: Trigger independent Email & SMS platform emergency alerts without Super Admin DB lookup."""
    email_subject, email_body, sms_body, metadata = _build_platform_emergency_payloads(
        booking, extra_data, tier=tier
    )

    if not settings.EMERGENCY_ALERT_ENABLED:
        _append_notification(
            notifications,
            booking_id=booking.id,
            dedup_key=f"platform_emergency_alert:{booking.id}:disabled",
            event_type="platform_emergency_alert",
            channel="none",
            recipient_role="platform_emergency_contact",
            recipient_user_id=None,
            recipient_destination=None,
            subject=email_subject,
            message=sms_body,
            metadata={**metadata, "alerts_enabled": False},
            base_delivery_status="disabled",
            retry_if_undelivered=False,
        )
        return "disabled", None

    valid_email, valid_phone, invalid_fields = _resolve_platform_emergency_contacts()
    if valid_email is None and valid_phone is None:
        logger.warning(
            "Tier 1 complaint #%s triggered platform emergency escalation, "
            "but no valid EMERGENCY_ALERT_EMAIL or EMERGENCY_ALERT_PHONE is configured%s.",
            booking.id,
            f" (invalid: {', '.join(invalid_fields)})" if invalid_fields else "",
        )
        _append_notification(
            notifications,
            booking_id=booking.id,
            dedup_key=f"platform_emergency_alert:{booking.id}:unconfigured",
            event_type="platform_emergency_alert",
            channel="none",
            recipient_role="platform_emergency_contact",
            recipient_user_id=None,
            recipient_destination=None,
            subject=email_subject,
            message=sms_body,
            metadata={**metadata, "invalid_config_fields": invalid_fields},
            base_delivery_status="recorded_unconfigured_recipient",
            retry_if_undelivered=False,
        )
        return "recorded_unconfigured_recipient", None

    channel_events: list[dict[str, Any]] = []
    if valid_email is not None:
        channel_events.append(
            _append_notification(
                notifications,
                booking_id=booking.id,
                dedup_key=f"platform_emergency_alert_email:{booking.id}",
                event_type="platform_emergency_alert",
                channel="email",
                recipient_role="platform_emergency_contact",
                recipient_user_id=None,
                recipient_destination=valid_email,
                subject=email_subject,
                message=email_body,
                metadata=metadata,
                base_delivery_status="pending",
                retry_if_undelivered=retry_if_undelivered,
            )
        )
    if valid_phone is not None:
        channel_events.append(
            _append_notification(
                notifications,
                booking_id=booking.id,
                dedup_key=f"platform_emergency_alert_sms:{booking.id}",
                event_type="platform_emergency_alert",
                channel="sms",
                recipient_role="platform_emergency_contact",
                recipient_user_id=None,
                recipient_destination=valid_phone,
                subject=None,
                message=sms_body,
                metadata=metadata,
                base_delivery_status="pending",
                retry_if_undelivered=retry_if_undelivered,
            )
        )

    statuses = [str(ev.get("delivery_status")) for ev in channel_events]
    if any(s == "sent" for s in statuses):
        overall = "sent"
    elif any(s == "failed" for s in statuses):
        overall = "failed"
    elif any(s == "provider_unconfirmed" for s in statuses):
        overall = "provider_unconfirmed"
    else:
        overall = "pending"

    destinations = [ev["recipient_destination"] for ev in channel_events if ev.get("recipient_destination")]
    recipient_summary = ", ".join(destinations) if destinations else None
    return overall, recipient_summary


def _create_targeted_offer(
    db: Session,
    wf: dict[str, Any],
    notifications: list[dict[str, Any]],
    *,
    booking: MaintenanceRequest,
    technician_id: int,
    technician_name: Optional[str] = None,
) -> Optional[dict[str, Any]]:
    """Create a targeted offer safely, preventing duplicate active or repeated offers."""
    offers: list[dict[str, Any]] = wf.setdefault("offers", [])
    for existing in offers:
        if existing.get("status") == "offered":
            return existing
        if int(existing["technician_id"]) == int(technician_id):
            return None

    resolved_name = technician_name
    if resolved_name is None:
        tech_name, tech_email = _resolve_user_contact(db, technician_id)
        resolved_name = tech_name
    else:
        _, tech_email = _resolve_user_contact(db, technician_id)

    now_dt = _utc_now()
    ttl_minutes = max(1, int(settings.OFFER_TTL_MINUTES))
    offer_id = f"OFR-{booking.id}-{len(offers) + 1}"
    offer = {
        "offer_id": offer_id,
        "booking_id": booking.id,
        "technician_id": int(technician_id),
        "technician_name": resolved_name,
        "status": "offered",
        "tier": wf["tier"],
        "offered_at": now_dt.isoformat(),
        "expires_at": (now_dt + timedelta(minutes=ttl_minutes)).isoformat(),
        "responded_at": None,
        "response_reason": None,
    }
    offers.append(offer)
    wf["active_offer_id"] = offer_id
    wf["active_offer_technician_id"] = int(technician_id)
    wf["job_offer_status"] = "offered"

    _append_notification(
        notifications,
        booking_id=booking.id,
        dedup_key=f"technician_job_offer:{booking.id}:{offer_id}",
        event_type="technician_job_offer",
        recipient_role="service_provider",
        recipient_user_id=int(technician_id),
        recipient_destination=tech_email,
        message=(
            f"[{wf['tier']}] Job offer {offer_id} for booking #{booking.id} "
            f"(property_id={booking.property_id}): {booking.title}."
        ),
        base_delivery_status="persisted_no_external_provider",
    )
    return offer


def _compute_workflow_status(wf: dict[str, Any]) -> str:
    if wf.get("workflow_status") == "cancelled" or wf.get("final_assignment_status") == "cancelled":
        return "cancelled"
    if wf.get("processing_status") == "ai_failed" and wf.get("tier") is None:
        return "ai_failed_retryable"
    if wf.get("repair_authorized") and wf.get("final_assignment_status") == "assigned":
        return "repair_authorized_assigned"
    if wf.get("final_assignment_status") == "rejected":
        return "approval_rejected"
    if wf.get("tier") == TIER_1:
        if wf.get("no_technician_available"):
            return "emergency_escalated_no_technician"
        if wf.get("technician_acceptance_status") == "accepted":
            return "emergency_assigned"
        return "emergency_escalated_awaiting_acceptance"
    if wf.get("no_technician_available"):
        return "awaiting_technician_pool"
    return "awaiting_approvals_and_acceptance"


def evaluate_repair_authorization_and_finalize(
    db: Session,
    booking: MaintenanceRequest,
    wf: dict[str, Any],
    notifications: list[dict[str, Any]],
    *,
    property_obj: Optional[Property],
) -> None:
    """Centralized repair authorization gate and atomic booking assignment evaluator."""
    if wf.get("workflow_status") == "cancelled" or booking.status == "cancelled":
        wf["repair_authorized"] = False
        wf["final_assignment_status"] = "cancelled"
        wf["workflow_status"] = "cancelled"
        return

    tier = wf.get("tier")
    if tier is None:
        wf["repair_authorized"] = False
        wf["emergency_handling_active"] = False
        wf["workflow_status"] = _compute_workflow_status(wf)
        return

    accepted_tech_id = wf.get("accepted_technician_id")
    tech_accepted = wf.get("technician_acceptance_status") == "accepted" and accepted_tech_id is not None

    if tier == TIER_1:
        wf["emergency_escalation_active"] = True
        wf["emergency_handling_active"] = True
        # Emergency escalation is active immediately, while normal repair authorization
        # remains False until an eligible technician has accepted and been assigned.
        if tech_accepted and booking.assigned_to is None and booking.status != "completed":
            booking.assigned_to = int(accepted_tech_id)
            if booking.status == "open":
                booking.status = "assigned"
        repair_ready = bool(
            tech_accepted
            and booking.assigned_to is not None
            and int(accepted_tech_id) == int(booking.assigned_to)
            and booking.status not in ("cancelled", "open")
        )
        wf["repair_authorized"] = repair_ready
        if repair_ready:
            wf["final_assignment_status"] = "assigned"
            _append_owner_notification(
                db,
                notifications,
                booking=booking,
                property_obj=property_obj,
                dedup_key=f"owner_assignment_confirmed:{booking.id}:{booking.assigned_to}",
                event_type="owner_assignment_confirmed",
                message=(
                    f"[{TIER_1}] Technician #{booking.assigned_to} accepted repair work for booking #{booking.id}."
                ),
            )
        else:
            wf["final_assignment_status"] = "unassigned"
        wf["workflow_status"] = _compute_workflow_status(wf)
        return

    # Tier 2 / Tier 3 rejection check
    tenant_rejected = wf.get("tenant_approval_required") and wf.get("tenant_approval_status") == "rejected"
    owner_rejected = wf.get("owner_approval_required") and wf.get("owner_approval_status") == "rejected"
    if tenant_rejected or owner_rejected:
        wf["repair_authorized"] = False
        wf["emergency_handling_active"] = False
        wf["final_assignment_status"] = "rejected"
        if wf.get("job_offer_status") == "offered":
            for offer in wf.get("offers", []):
                if offer.get("status") == "offered":
                    offer["status"] = "cancelled"
                    offer["responded_at"] = _utc_now_iso()
                    offer["response_reason"] = "Approval rejected."
            wf["job_offer_status"] = "cancelled"
            wf["active_offer_id"] = None
            wf["active_offer_technician_id"] = None
        wf["workflow_status"] = _compute_workflow_status(wf)
        return

    if tier == TIER_2:
        authorized = (
            wf.get("tenant_approval_status") == "approved"
            and tech_accepted
            and booking.status != "cancelled"
        )
    elif tier == TIER_3:
        authorized = (
            bool(wf.get("offers"))
            and wf.get("owner_approval_status") == "approved"
            and wf.get("tenant_approval_status") == "approved"
            and tech_accepted
            and booking.status != "cancelled"
        )
    else:
        authorized = False

    wf["emergency_handling_active"] = False
    if authorized and accepted_tech_id is not None:
        if booking.assigned_to is None:
            booking.assigned_to = int(accepted_tech_id)
            if booking.status == "open":
                booking.status = "assigned"
        assigned_matches = (
            booking.assigned_to is not None
            and int(booking.assigned_to) == int(accepted_tech_id)
            and booking.status != "open"
        )
        wf["repair_authorized"] = assigned_matches
        if assigned_matches:
            wf["final_assignment_status"] = "assigned"
            _append_owner_notification(
                db,
                notifications,
                booking=booking,
                property_obj=property_obj,
                dedup_key=f"owner_repair_authorized:{booking.id}:{accepted_tech_id}",
                event_type="owner_repair_authorized",
                message=(
                    f"[{tier}] All required approvals and technician #{accepted_tech_id} acceptance "
                    f"complete for booking #{booking.id}; repair is authorized."
                ),
            )
        else:
            wf["final_assignment_status"] = "unassigned"
    elif wf.get("no_technician_available"):
        wf["repair_authorized"] = False
        wf["final_assignment_status"] = "blocked_no_technician"
    else:
        wf["repair_authorized"] = False
        wf["final_assignment_status"] = "unassigned"

    wf["workflow_status"] = _compute_workflow_status(wf)


def _resolve_property_authority_snapshot(
    db: Session,
    property_obj: Optional[Property],
) -> tuple[Optional[str], Optional[int], Optional[str]]:
    """Non-throwing read-only snapshot of property management authority for workflow state display."""
    if property_obj is None:
        return None, None, None
    raw = property_obj.management_authority
    authority_val = raw.value if isinstance(raw, ManagementAuthority) else str(raw or "owner")
    if authority_val not in ("owner", "manager"):
        authority_val = "owner"
    try:
        resolved = resolve_management_authority(db, property_obj.id, prop=property_obj)
        return resolved.authority.value, resolved.authority_user_id, resolved.authority_role
    except HTTPException:
        if authority_val == "manager":
            return "manager", None, "manager"
        return "owner", property_obj.owner_id, "owner"


def _portal_sync_for_booking(
    db: Session,
    booking: MaintenanceRequest,
    extra_data: Mapping[str, Any],
    wf: Mapping[str, Any],
    *,
    property_obj: Optional[Property] = None,
    unit_id: Optional[int] = None,
    category: Optional[str] = None,
    actor_user: Optional[User] = None,
) -> None:
    """Synchronize ComplaintMeta, RepairJob, and Tier 3 RepairApproval from the authoritative workflow."""
    tier_label = wf.get("tier")
    tier_key = normalize_tier(tier_label) if tier_label else None
    ai_triage = extra_data.get("ai_triage") if isinstance(extra_data.get("ai_triage"), Mapping) else {}
    assessment = (
        ai_triage.get("emergency_assessment")
        if isinstance(ai_triage.get("emergency_assessment"), Mapping)
        else {}
    )
    analysis = (
        ai_triage.get("complaint_analysis")
        if isinstance(ai_triage.get("complaint_analysis"), Mapping)
        else {}
    )
    resolved_unit_id = unit_id if unit_id is not None else ai_triage.get("unit_id")
    severity = assessment.get("severity") or analysis.get("severity")
    is_emergency = bool(wf.get("is_emergency") or tier_key == "tier_1")

    mgmt_status = wf.get("management_approval_status") or wf.get("owner_approval_status")
    rejected = wf.get("final_assignment_status") == "rejected"
    if rejected:
        meta_status = "rejected"
        repair_status = "cancelled"
    elif booking.status == "cancelled" or wf.get("workflow_status") == "cancelled":
        meta_status = "rejected"
        repair_status = "cancelled"
    elif booking.status == "completed":
        meta_status = "completed"
        repair_status = "completed"
    elif booking.status == "in_progress":
        meta_status = "in_progress"
        repair_status = "in_progress"
    elif booking.status == "assigned" or wf.get("final_assignment_status") == "assigned":
        meta_status = "technician_assigned"
        repair_status = "assigned"
    elif wf.get("owner_approval_required") and mgmt_status == "pending":
        meta_status = "awaiting_approval"
        repair_status = "waiting_for_approval"
    elif wf.get("processing_status") in ("completed", "degraded_tier1") and wf.get("initialized"):
        meta_status = "ai_analyzed"
        repair_status = "awaiting_assignment"
    else:
        meta_status = "submitted"
        repair_status = "awaiting_assignment"

    meta = db.get(ComplaintMeta, booking.id)
    if meta is not None or booking.property_id is not None or resolved_unit_id is not None or category is not None:
        if meta is None:
            meta = ComplaintMeta(
                booking_id=booking.id,
                unit_id=resolved_unit_id,
                category=(category or booking.service_type or "General")[:60],
            )
            db.add(meta)
        elif resolved_unit_id is not None and meta.unit_id is None:
            meta.unit_id = resolved_unit_id
        if category:
            meta.category = category[:60]
        if tier_key is not None:
            meta.tier = tier_key
        if severity:
            meta.severity = str(severity)[:20]
        meta.is_emergency = is_emergency
        meta.safety_locked = bool(tier_key == "tier_1")
        if meta.workflow_status not in ("awaiting_verification", "verified", "rework_required", "rework_in_progress", "closed"):
            meta.workflow_status = meta_status

    repair = db.query(RepairJob).filter(RepairJob.booking_id == booking.id).first()
    if repair is None and booking.property_id is not None:
        repair = RepairJob(
            booking_id=booking.id,
            property_id=booking.property_id,
            unit_id=resolved_unit_id,
            technician_id=booking.assigned_to,
            title=booking.title,
            description=booking.description,
            priority=tier_key or ("tier_1" if booking.priority == "urgent" else "tier_3"),
            status=repair_status,
        )
        db.add(repair)
        db.flush()
        db.add(
            RepairStatusEvent(
                repair_job_id=repair.id,
                from_status=None,
                to_status=repair_status,
                actor_user_id=actor_user.id if actor_user else booking.raised_by,
                actor_role=canonical_role(actor_user.role) if actor_user else "tenant",
                note="Repair job synchronized with authoritative workflow",
            )
        )
    elif repair is not None:
        if tier_key is not None:
            repair.priority = tier_key
        prev_status = repair.status
        prev_tech = repair.technician_id
        repair.technician_id = booking.assigned_to
        if booking.assigned_to != prev_tech:
            prior_tech_rows = (
                db.query(TechnicianAssignment)
                .filter(
                    TechnicianAssignment.repair_job_id == repair.id,
                    TechnicianAssignment.status == "active",
                )
                .all()
            )
            now_dt = utc_now()
            for row in prior_tech_rows:
                row.status = "released" if booking.assigned_to is None else "reassigned"
                row.ended_at = now_dt
            if booking.assigned_to is not None:
                db.add(
                    TechnicianAssignment(
                        repair_job_id=repair.id,
                        technician_id=booking.assigned_to,
                        assigned_by_user_id=actor_user.id if actor_user else booking.raised_by,
                        status="active",
                        notes="Assigned via authoritative workflow",
                        assigned_at=now_dt,
                    )
                )
        if (
            repair.status
            not in (
                "awaiting_verification",
                "pending_tenant_verification",
                "verified",
                "rework_required",
                "rework_in_progress",
                "rework_completed",
                "closed",
            )
            or repair_status == "cancelled"
        ):
            repair.status = repair_status
        if prev_status != repair.status:
            db.add(
                RepairStatusEvent(
                    repair_job_id=repair.id,
                    from_status=prev_status,
                    to_status=repair.status,
                    actor_user_id=actor_user.id if actor_user else booking.raised_by,
                    actor_role=canonical_role(actor_user.role) if actor_user else "system",
                    note=f"Workflow synchronized repair status to {repair.status}",
                )
            )

    if (
        wf.get("initialized") is True
        and tier_label == TIER_3
        and property_obj is not None
        and property_obj.owner_id is not None
    ):
        existing_appr = (
            db.query(RepairApproval)
            .filter(
                RepairApproval.booking_id == booking.id,
                RepairApproval.request_type == "tier_3_management_approval",
            )
            .first()
        )
        if existing_appr is None:
            auth_val = wf.get("management_authority") or (
                property_obj.management_authority.value
                if isinstance(property_obj.management_authority, ManagementAuthority)
                else str(property_obj.management_authority or "owner")
            )
            appr = RepairApproval(
                owner_id=property_obj.owner_id,
                property_id=property_obj.id,
                booking_id=booking.id,
                repair_job_id=repair.id if repair is not None else None,
                requested_by_user_id=booking.raised_by,
                request_type="tier_3_management_approval",
                priority="tier_3",
                title=f"Tier 3 Management Approval: {booking.title[:155]}",
                description=(booking.description or booking.title or "Tier 3 maintenance approval"),
                status="pending",
            )
            db.add(appr)
            db.flush()
            db.add(
                ApprovalEvent(
                    approval_id=appr.id,
                    booking_id=booking.id,
                    property_id=property_obj.id,
                    event_type="created",
                    actor_user_id=booking.raised_by,
                    actor_role="tenant",
                    management_authority_at_decision=auth_val,
                    comment="Tier 3 management approval initialized",
                )
            )
        elif repair is not None and existing_appr.repair_job_id is None:
            existing_appr.repair_job_id = repair.id


def _to_workflow_out(
    booking: MaintenanceRequest,
    wf: Mapping[str, Any],
    notifications: list[Mapping[str, Any]],
) -> WorkflowStateOut:
    mgmt_approval_required = bool(wf.get("management_approval_required", wf.get("owner_approval_required", False)))
    mgmt_approval_status = wf.get("management_approval_status") or wf.get("owner_approval_status", "not_required")
    return WorkflowStateOut(
        booking_id=booking.id,
        property_id=booking.property_id,
        tier=wf.get("tier"),
        processing_status=wf.get("processing_status", "completed"),
        retryable=bool(wf.get("retryable", False)),
        owner_notification_required=bool(wf.get("owner_notification_required", False)),
        owner_notified=bool(wf.get("owner_notified", False)),
        platform_emergency_alert_required=bool(wf.get("platform_emergency_alert_required", False)),
        emergency_escalation_active=bool(wf.get("emergency_escalation_active", False)),
        platform_alert_status=str(wf.get("platform_alert_status", "not_required")),
        platform_alert_recipient=wf.get("platform_alert_recipient"),
        tenant_approval_required=bool(wf.get("tenant_approval_required", False)),
        tenant_approval_status=wf.get("tenant_approval_status", "not_required"),
        tenant_approved_at=wf.get("tenant_approved_at"),
        tenant_approval_note=wf.get("tenant_approval_note"),
        owner_approval_required=bool(wf.get("owner_approval_required", False)),
        owner_approval_status=wf.get("owner_approval_status", "not_required"),
        owner_approved_at=wf.get("owner_approved_at"),
        owner_approval_note=wf.get("owner_approval_note"),
        management_authority=wf.get("management_authority"),
        authority_user_id=wf.get("authority_user_id"),
        authority_role=wf.get("authority_role"),
        management_approval_required=mgmt_approval_required,
        management_approval_status=mgmt_approval_status,
        management_approved_by_user_id=wf.get("management_approved_by_user_id"),
        management_approved_by_role=wf.get("management_approved_by_role"),
        management_authority_at_decision=wf.get("management_authority_at_decision"),
        management_approved_at=wf.get("management_approved_at") or wf.get("owner_approved_at"),
        management_approval_note=wf.get("management_approval_note") or wf.get("owner_approval_note"),
        approval_history=[
            ManagementApprovalRecordOut(**item)
            for item in wf.get("approval_history", [])
            if isinstance(item, Mapping)
        ],
        recommendation_status=str(wf.get("recommendation_status", "pending")),
        recommended_technician_ids=[int(i) for i in wf.get("recommended_technician_ids", [])],
        no_technician_available=bool(wf.get("no_technician_available", False)),
        job_offer_status=str(wf.get("job_offer_status", "not_started")),
        active_offer_id=wf.get("active_offer_id"),
        active_offer_technician_id=wf.get("active_offer_technician_id"),
        offers=[JobOfferOut(**o) for o in wf.get("offers", [])],
        technician_acceptance_status=wf.get("technician_acceptance_status", "pending"),
        final_assignment_status=wf.get("final_assignment_status", "unassigned"),
        repair_authorized=bool(wf.get("repair_authorized", False)),
        emergency_handling_active=bool(wf.get("emergency_handling_active", False)),
        is_emergency=bool(wf.get("is_emergency", wf.get("tier") == TIER_1)),
        maintenance_urgency=wf.get("maintenance_urgency"),
        recommended_response_window=wf.get("recommended_response_window"),
        contradiction_detected=bool(wf.get("contradiction_detected", False)),
        uncertainty_detected=bool(wf.get("uncertainty_detected", False)),
        requires_human_review=bool(wf.get("requires_human_review", False)),
        ai_validation_status=wf.get(
            "ai_validation_status",
            compute_ai_validation_flags(
                wf.get("processing_status", "completed"),
                bool(wf.get("contradiction_detected", False)),
                bool(wf.get("uncertainty_detected", False)),
            )[1],
        ),
        assigned_to=booking.assigned_to,
        booking_status=booking.status,
        workflow_status=str(wf.get("workflow_status", "initialized")),
        notifications=[NotificationEventOut(**n) for n in notifications],
    )


def _queue_workflow_outbox_event(
    db: Session,
    outbox_ids: Optional[list[int]],
    *,
    event_identifier: str,
    event_key: str,
    category: str,
    property_id: Optional[int],
    booking_id: Optional[int],
    actor_user_id: Optional[int] = None,
    payload: Optional[dict[str, Any]] = None,
) -> None:
    """Persist an idempotent durable notification outbox record during workflow commit."""
    row = enqueue_workflow_outbox_event(
        db,
        event_identifier=event_identifier,
        event_key=event_key,
        category=category,
        property_id=property_id,
        booking_id=booking_id,
        actor_user_id=actor_user_id,
        payload=payload,
    )
    if row is not None and outbox_ids is not None:
        outbox_ids.append(row.id)


def _advance_to_next_technician(
    db: Session,
    *,
    booking: MaintenanceRequest,
    extra_row: JobExtra,
    extra_data: dict[str, Any],
    wf: dict[str, Any],
    notifications: list[dict[str, Any]],
    property_obj: Optional[Property],
    outbox_ids: Optional[list[int]] = None,
) -> None:
    """Re-run AI recommendation against latest DB state and offer to next un-attempted candidate."""
    offers: list[dict[str, Any]] = wf.setdefault("offers", [])
    attempted_ids = {int(o["technician_id"]) for o in offers}
    attempt_round = len(offers)

    try:
        rec_result = recommend_technicians_for_booking(
            db,
            booking,
            extra_row=extra_row,
            property_obj=property_obj,
            max_results=5,
            use_llm_reranking=False,
        )
        extra_data["technician_recommendations"] = build_recommendation_storage_payload(rec_result)
        wf["recommended_technician_ids"] = [item.technician_id for item in rec_result.recommendations]
        candidates = rec_result.recommendations
    except TechnicianAgentError as exc:
        logger.warning(
            "Technician agent failed during re-offer for booking %s: %s",
            booking.id,
            type(exc).__name__,
        )
        candidates = []

    next_item = next(
        (item for item in candidates if item.technician_id not in attempted_ids),
        None,
    )
    if next_item is not None:
        offer = _create_targeted_offer(
            db,
            wf,
            notifications,
            booking=booking,
            technician_id=next_item.technician_id,
            technician_name=next_item.name,
        )
        wf["recommendation_status"] = "generated"
        wf["no_technician_available"] = False
        wf["technician_acceptance_status"] = "pending"
        if offer is not None:
            _queue_workflow_outbox_event(
                db,
                outbox_ids,
                event_identifier=f"technician.offer_created:{booking.id}:{offer['offer_id']}",
                event_key="technician.offer_created",
                category="assignment",
                property_id=booking.property_id,
                booking_id=booking.id,
                payload={
                    "tier": wf.get("tier"),
                    "technician_id": next_item.technician_id,
                    "offer_id": offer["offer_id"],
                },
            )
    else:
        wf["active_offer_id"] = None
        wf["active_offer_technician_id"] = None
        wf["job_offer_status"] = "no_technician_available"
        wf["technician_acceptance_status"] = "no_technician_available"
        wf["recommendation_status"] = "no_eligible_technician"
        wf["no_technician_available"] = True
        _append_owner_notification(
            db,
            notifications,
            booking=booking,
            property_obj=property_obj,
            dedup_key=f"owner_no_technician_alert:{booking.id}:r{attempt_round}",
            event_type="owner_no_technician_alert",
            message=(
                f"[{wf['tier']}] All recommended technicians declined, expired, or are unavailable "
                f"for booking #{booking.id}."
                + (" Emergency escalation remains active." if wf["tier"] == TIER_1 else "")
            ),
        )
        _queue_workflow_outbox_event(
            db,
            outbox_ids,
            event_identifier=f"technician.no_technician_available:{booking.id}:r{attempt_round}",
            event_key="technician.no_technician_available",
            category="assignment",
            property_id=booking.property_id,
            booking_id=booking.id,
            payload={"tier": wf.get("tier")},
        )

    evaluate_repair_authorization_and_finalize(
        db, booking, wf, notifications, property_obj=property_obj
    )


def initialize_tier_workflow_for_booking(
    db: Session,
    booking: MaintenanceRequest,
    extra_row: JobExtra,
    *,
    property_obj: Optional[Property],
    triage: ComplaintTriageResult,
    is_retry: bool = False,
    unit_id: Optional[int] = None,
    category: Optional[str] = None,
    outbox_ids: Optional[list[int]] = None,
) -> WorkflowStateOut:
    """Initialize Tier 1/2/3 workflow, notifications, recommendations, offers, and alerts idempotently."""
    with _booking_mutex(booking.id):
        extra_data = copy.deepcopy(extra_row.data) if isinstance(extra_row.data, dict) else {}
        notifications: list[dict[str, Any]] = list(extra_data.get("notifications") or [])
        existing_wf = extra_data.get("workflow") if isinstance(extra_data.get("workflow"), dict) else None

        tier = _validate_ai_tier(triage)
        mgmt_authority, auth_user_id, auth_role = _resolve_property_authority_snapshot(
            db, property_obj
        )

        # Duplicate-trigger guard: if already completed and initialized, return existing state untouched.
        if (
            existing_wf is not None
            and existing_wf.get("initialized") is True
            and existing_wf.get("processing_status") == "completed"
        ):
            return _to_workflow_out(booking, existing_wf, notifications)

        # Non-Tier-1 AI failure: preserve booking + mark retryable without guessing any tier.
        if tier is None:
            retry_count = (
                int(existing_wf.get("retry_count", 0)) + (1 if is_retry else 0)
                if existing_wf is not None
                else 0
            )
            failed_wf: dict[str, Any] = {
                "initialized": False,
                "tier": None,
                "processing_status": "ai_failed",
                "retryable": True,
                "retry_count": retry_count,
                "owner_notification_required": False,
                "owner_notified": False,
                "platform_emergency_alert_required": False,
                "emergency_escalation_active": False,
                "platform_alert_status": "not_required",
                "platform_alert_recipient": None,
                "tenant_approval_required": False,
                "tenant_approval_status": "not_required",
                "owner_approval_required": False,
                "owner_approval_status": "not_required",
                "management_authority": mgmt_authority,
                "authority_user_id": auth_user_id,
                "authority_role": auth_role,
                "management_approval_required": False,
                "management_approval_status": "not_required",
                "management_approved_by_user_id": None,
                "management_approved_by_role": None,
                "management_authority_at_decision": None,
                "management_approved_at": None,
                "management_approval_note": None,
                "approval_history": [],
                "recommendation_status": "pending",
                "recommended_technician_ids": [],
                "no_technician_available": False,
                "job_offer_status": "not_started",
                "active_offer_id": None,
                "active_offer_technician_id": None,
                "offers": [],
                "technician_acceptance_status": "pending",
                "accepted_technician_id": None,
                "final_assignment_status": "unassigned",
                "repair_authorized": False,
                "emergency_handling_active": False,
                "is_emergency": False,
                "maintenance_urgency": None,
                "recommended_response_window": None,
                "contradiction_detected": bool(triage.contradiction_detected),
                "uncertainty_detected": True,
                "requires_human_review": True,
                "ai_validation_status": "failed",
                "workflow_status": "ai_failed_retryable",
            }
            extra_data["workflow"] = failed_wf
            extra_data["notifications"] = notifications
            extra_row.data = extra_data
            flag_modified(extra_row, "data")
            _portal_sync_for_booking(
                db,
                booking,
                extra_data,
                failed_wf,
                property_obj=property_obj,
                unit_id=unit_id,
                category=category,
            )
            _queue_workflow_outbox_event(
                db,
                outbox_ids,
                event_identifier=f"complaint.registered:{booking.id}",
                event_key="complaint.registered",
                category="complaint",
                property_id=booking.property_id,
                booking_id=booking.id,
                actor_user_id=booking.raised_by,
                payload={"tier": None, "management_authority": mgmt_authority},
            )
            return _to_workflow_out(booking, failed_wf, notifications)

        # If Tier 1 already initialized on a previous ai_failed safety-floor pass and now retried
        # with completed LLM output, retry notifications independently and preserve emergency state.
        if (
            existing_wf is not None
            and existing_wf.get("initialized") is True
            and existing_wf.get("tier") == tier
        ):
            existing_wf["processing_status"] = triage.processing_status
            existing_wf["retryable"] = triage.processing_status != "completed"
            requires_review, ai_val_status = compute_ai_validation_flags(
                triage.processing_status,
                bool(triage.contradiction_detected),
                bool(triage.uncertainty_detected),
            )
            existing_wf["is_emergency"] = bool(triage.is_emergency or tier == TIER_1)
            existing_wf["maintenance_urgency"] = triage.maintenance_urgency
            existing_wf["recommended_response_window"] = triage.recommended_response_window
            existing_wf["contradiction_detected"] = bool(triage.contradiction_detected)
            existing_wf["uncertainty_detected"] = bool(triage.uncertainty_detected)
            existing_wf["requires_human_review"] = requires_review
            existing_wf["ai_validation_status"] = ai_val_status
            if is_retry:
                existing_wf["retry_count"] = int(existing_wf.get("retry_count", 0)) + 1
                if tier == TIER_1:
                    platform_status, platform_recipient = _execute_platform_emergency_alert(
                        notifications,
                        booking=booking,
                        extra_data=extra_data,
                        tier=tier,
                        retry_if_undelivered=True,
                    )
                    existing_wf["platform_alert_status"] = platform_status
                    existing_wf["platform_alert_recipient"] = platform_recipient
                    owner_event = _append_owner_notification(
                        db,
                        notifications,
                        booking=booking,
                        property_obj=property_obj,
                        dedup_key=f"owner_complaint_submitted:{booking.id}",
                        event_type="owner_complaint_submitted",
                        message=(
                            f"[{tier}] Maintenance complaint #{booking.id} submitted for "
                            f"property_id={booking.property_id} (status={booking.status}): {booking.title}"
                        ),
                        retry_if_undelivered=True,
                    )
                    existing_wf["owner_notified"] = owner_event["delivery_status"] != "missing_property_owner"
            evaluate_repair_authorization_and_finalize(
                db, booking, existing_wf, notifications, property_obj=property_obj
            )
            extra_data["workflow"] = existing_wf
            extra_data["notifications"] = notifications
            extra_row.data = extra_data
            flag_modified(extra_row, "data")
            _portal_sync_for_booking(
                db,
                booking,
                extra_data,
                existing_wf,
                property_obj=property_obj,
                unit_id=unit_id,
                category=category,
            )
            return _to_workflow_out(booking, existing_wf, notifications)

        is_tier1 = tier == TIER_1
        is_tier2 = tier == TIER_2
        is_tier3 = tier == TIER_3
        requires_review, ai_validation_status = compute_ai_validation_flags(
            triage.processing_status,
            bool(triage.contradiction_detected),
            bool(triage.uncertainty_detected),
        )

        wf: dict[str, Any] = {
            "initialized": True,
            "tier": tier,
            "processing_status": triage.processing_status,
            "retryable": triage.processing_status != "completed",
            "retry_count": (
                int(existing_wf.get("retry_count", 0)) + (1 if is_retry else 0)
                if existing_wf is not None
                else 0
            ),
            "owner_notification_required": True,
            "owner_notified": False,
            "platform_emergency_alert_required": is_tier1,
            "emergency_escalation_active": is_tier1,
            "platform_alert_status": "not_required",
            "platform_alert_recipient": None,
            "tenant_approval_required": (is_tier2 or is_tier3),
            "tenant_approval_status": "pending" if (is_tier2 or is_tier3) else "not_required",
            "tenant_approved_at": None,
            "tenant_approval_note": None,
            "owner_approval_required": is_tier3,
            "owner_approval_status": "pending" if is_tier3 else "not_required",
            "owner_approved_at": None,
            "owner_approval_note": None,
            "management_authority": mgmt_authority,
            "authority_user_id": auth_user_id,
            "authority_role": auth_role,
            "management_approval_required": is_tier3,
            "management_approval_status": "pending" if is_tier3 else "not_required",
            "management_approved_by_user_id": None,
            "management_approved_by_role": None,
            "management_authority_at_decision": None,
            "management_approved_at": None,
            "management_approval_note": None,
            "approval_history": [],
            "recommendation_status": "not_started_tier1_emergency" if is_tier1 else "pending",
            "recommended_technician_ids": [],
            "no_technician_available": False,
            "job_offer_status": "not_started",
            "active_offer_id": None,
            "active_offer_technician_id": None,
            "offers": [],
            "technician_acceptance_status": "pending",
            "accepted_technician_id": None,
            "final_assignment_status": "unassigned",
            # Tier 1 separates emergency handling from normal repair authorization:
            # repair_authorized starts False until technician acceptance + assignment.
            "repair_authorized": False,
            "emergency_handling_active": is_tier1,
            "is_emergency": bool(triage.is_emergency or is_tier1),
            "maintenance_urgency": triage.maintenance_urgency,
            "recommended_response_window": triage.recommended_response_window,
            "contradiction_detected": bool(triage.contradiction_detected),
            "uncertainty_detected": bool(triage.uncertainty_detected),
            "requires_human_review": requires_review,
            "ai_validation_status": ai_validation_status,
            "workflow_status": "initialized",
        }

        # Action A (Tier 1 only): Independent platform emergency email/SMS alerts
        if is_tier1:
            platform_status, platform_recipient = _execute_platform_emergency_alert(
                notifications,
                booking=booking,
                extra_data=extra_data,
                tier=tier,
                retry_if_undelivered=is_retry,
            )
            wf["platform_alert_status"] = platform_status
            wf["platform_alert_recipient"] = platform_recipient

        # Action B (All 3 tiers): Independent property owner notification
        owner_event = _append_owner_notification(
            db,
            notifications,
            booking=booking,
            property_obj=property_obj,
            dedup_key=f"owner_complaint_submitted:{booking.id}",
            event_type="owner_complaint_submitted",
            message=(
                f"[{tier}] Maintenance complaint #{booking.id} submitted for "
                f"property_id={booking.property_id} (status={booking.status}): {booking.title}"
            ),
            retry_if_undelivered=is_retry,
        )
        wf["owner_notified"] = owner_event["delivery_status"] != "missing_property_owner"

        # Tier 1 stops after independent emergency escalation + owner notification
        # (no technician recommendation or targeted offer dispatch inside emergency escalation).
        if is_tier1:
            evaluate_repair_authorization_and_finalize(
                db, booking, wf, notifications, property_obj=property_obj
            )
            extra_data["workflow"] = wf
            extra_data["notifications"] = notifications
            extra_row.data = extra_data
            flag_modified(extra_row, "data")
            _portal_sync_for_booking(
                db,
                booking,
                extra_data,
                wf,
                property_obj=property_obj,
                unit_id=unit_id,
                category=category,
            )
            _queue_workflow_outbox_event(
                db,
                outbox_ids,
                event_identifier=f"complaint.registered:{booking.id}",
                event_key="complaint.registered",
                category="complaint",
                property_id=booking.property_id,
                booking_id=booking.id,
                actor_user_id=booking.raised_by,
                payload={"tier": tier, "management_authority": mgmt_authority},
            )
            _queue_workflow_outbox_event(
                db,
                outbox_ids,
                event_identifier=f"emergency.escalated:{booking.id}",
                event_key="emergency.escalated",
                category="emergency",
                property_id=booking.property_id,
                booking_id=booking.id,
                actor_user_id=booking.raised_by,
                payload={"tier": tier, "management_authority": mgmt_authority},
            )
            return _to_workflow_out(booking, wf, notifications)

        # Tier 2 & Tier 3: Automatic AI Technician Recommendation + targeted offer + approvals
        extra_row.data = {**extra_data, "workflow": wf, "notifications": notifications}
        try:
            rec_result = recommend_technicians_for_booking(
                db,
                booking,
                extra_row=extra_row,
                property_obj=property_obj,
                max_results=5,
                use_llm_reranking=False,
            )
            extra_data["technician_recommendations"] = build_recommendation_storage_payload(rec_result)
            rec_items = rec_result.recommendations
            wf["recommended_technician_ids"] = [item.technician_id for item in rec_items]
        except TechnicianAgentError as exc:
            logger.warning(
                "Automatic technician recommendation failed for booking %s: %s",
                booking.id,
                type(exc).__name__,
            )
            rec_items = []
            wf["recommendation_status"] = "failed"

        if rec_items:
            top = rec_items[0]
            _create_targeted_offer(
                db,
                wf,
                notifications,
                booking=booking,
                technician_id=top.technician_id,
                technician_name=top.name,
            )
            wf["recommendation_status"] = "generated"
            wf["no_technician_available"] = False
        else:
            wf["recommendation_status"] = (
                "failed" if wf["recommendation_status"] == "failed" else "no_eligible_technician"
            )
            wf["no_technician_available"] = True
            wf["job_offer_status"] = "no_technician_available"
            wf["technician_acceptance_status"] = "no_technician_available"
            _append_owner_notification(
                db,
                notifications,
                booking=booking,
                property_obj=property_obj,
                dedup_key=f"owner_no_technician_alert:{booking.id}:r0",
                event_type="owner_no_technician_alert",
                message=(
                    f"[{tier}] No eligible technician available right now for booking #{booking.id}."
                ),
            )

        if is_tier2:
            _, tenant_email = _resolve_user_contact(db, booking.raised_by)
            _append_notification(
                notifications,
                booking_id=booking.id,
                dedup_key=f"tenant_approval_requested:{booking.id}",
                event_type="tenant_approval_requested",
                recipient_role="tenant",
                recipient_user_id=booking.raised_by,
                recipient_destination=tenant_email,
                message=f"[{TIER_2}] Please approve urgent repair dispatch for booking #{booking.id}.",
            )
        elif is_tier3:
            if wf["offers"]:
                _append_owner_notification(
                    db,
                    notifications,
                    booking=booking,
                    property_obj=property_obj,
                    dedup_key=f"owner_approval_requested:{booking.id}",
                    event_type="owner_approval_requested",
                    message=(
                        f"[{TIER_3}] Technician offer {wf['active_offer_id']} created; "
                        f"owner approval requested for booking #{booking.id}."
                    ),
                )
            _, tenant_email = _resolve_user_contact(db, booking.raised_by)
            _append_notification(
                notifications,
                booking_id=booking.id,
                dedup_key=f"tenant_approval_requested:{booking.id}",
                event_type="tenant_approval_requested",
                recipient_role="tenant",
                recipient_user_id=booking.raised_by,
                recipient_destination=tenant_email,
                message=f"[{TIER_3}] Please approve routine repair request #{booking.id}.",
            )

        evaluate_repair_authorization_and_finalize(
            db, booking, wf, notifications, property_obj=property_obj
        )

        extra_data["workflow"] = wf
        extra_data["notifications"] = notifications
        extra_row.data = extra_data
        flag_modified(extra_row, "data")
        _portal_sync_for_booking(
            db,
            booking,
            extra_data,
            wf,
            property_obj=property_obj,
            unit_id=unit_id,
            category=category,
        )
        _queue_workflow_outbox_event(
            db,
            outbox_ids,
            event_identifier=f"complaint.registered:{booking.id}",
            event_key="complaint.registered",
            category="complaint",
            property_id=booking.property_id,
            booking_id=booking.id,
            actor_user_id=booking.raised_by,
            payload={"tier": tier, "management_authority": mgmt_authority},
        )
        _queue_workflow_outbox_event(
            db,
            outbox_ids,
            event_identifier=f"complaint.classified:{booking.id}:{tier}",
            event_key="complaint.classified",
            category="complaint",
            property_id=booking.property_id,
            booking_id=booking.id,
            actor_user_id=booking.raised_by,
            payload={"tier": tier, "management_authority": mgmt_authority},
        )
        _queue_workflow_outbox_event(
            db,
            outbox_ids,
            event_identifier=f"tenant.approval_required:{booking.id}",
            event_key="tenant.approval_required",
            category="approval",
            property_id=booking.property_id,
            booking_id=booking.id,
            actor_user_id=booking.raised_by,
            payload={"tier": tier, "management_authority": mgmt_authority},
        )
        if wf.get("offers"):
            _queue_workflow_outbox_event(
                db,
                outbox_ids,
                event_identifier=f"technician.offer_created:{booking.id}:{wf['active_offer_id']}",
                event_key="technician.offer_created",
                category="assignment",
                property_id=booking.property_id,
                booking_id=booking.id,
                actor_user_id=booking.raised_by,
                payload={
                    "tier": tier,
                    "management_authority": mgmt_authority,
                    "technician_id": wf.get("active_offer_technician_id"),
                    "offer_id": wf.get("active_offer_id"),
                },
            )
            if is_tier3:
                _queue_workflow_outbox_event(
                    db,
                    outbox_ids,
                    event_identifier=f"management.approval_required:{booking.id}",
                    event_key="management.approval_required",
                    category="approval",
                    property_id=booking.property_id,
                    booking_id=booking.id,
                    actor_user_id=booking.raised_by,
                    payload={"tier": tier, "management_authority": mgmt_authority},
                )
        elif wf.get("no_technician_available"):
            _queue_workflow_outbox_event(
                db,
                outbox_ids,
                event_identifier=f"technician.no_technician_available:{booking.id}:r0",
                event_key="technician.no_technician_available",
                category="assignment",
                property_id=booking.property_id,
                booking_id=booking.id,
                actor_user_id=booking.raised_by,
                payload={"tier": tier, "management_authority": mgmt_authority},
            )
        return _to_workflow_out(booking, wf, notifications)


def _load_locked_workflow(
    db: Session, booking_id: int
) -> tuple[MaintenanceRequest, JobExtra, dict[str, Any], dict[str, Any], list[dict[str, Any]]]:
    booking = (
        db.query(MaintenanceRequest)
        .filter(MaintenanceRequest.id == booking_id)
        .populate_existing()
        .with_for_update()
        .first()
    )
    if booking is None:
        raise HTTPException(status_code=404, detail="Booking not found")

    extra_row = (
        db.query(JobExtra)
        .filter(JobExtra.booking_id == booking_id)
        .populate_existing()
        .with_for_update()
        .first()
    )
    if (
        extra_row is None
        or not isinstance(extra_row.data, dict)
        or not isinstance(extra_row.data.get("workflow"), dict)
    ):
        raise HTTPException(
            status_code=400, detail="Booking does not have an AI tier workflow"
        )

    extra_data = copy.deepcopy(extra_row.data)
    wf = extra_data["workflow"]
    notifications = list(extra_data.get("notifications") or [])
    return booking, extra_row, extra_data, wf, notifications


def _authorize_workflow_viewer(
    db: Session,
    user: User,
    booking: MaintenanceRequest,
    wf: Mapping[str, Any],
) -> None:
    if user.role in (Role.super_admin, Role.admin, Role.agent):
        return
    if user.role == Role.tenant:
        if booking.raised_by != user.id:
            raise HTTPException(status_code=403, detail="You do not have access to this booking")
        return
    if user.role == Role.owner:
        prop = db.get(Property, booking.property_id) if booking.property_id is not None else None
        if prop is None or prop.owner_id != user.id:
            raise HTTPException(status_code=403, detail="You do not own this property")
        return
    if user.role == Role.manager:
        prop = db.get(Property, booking.property_id) if booking.property_id is not None else None
        if prop is None or not is_manager_actively_assigned(db, user.id, prop.id):
            raise HTTPException(status_code=403, detail="You do not manage this property")
        return
    if user.role == Role.service_provider:
        offer_tech_ids = {int(o["technician_id"]) for o in wf.get("offers", [])}
        if booking.assigned_to == user.id or user.id in offer_tech_ids:
            return
        raise HTTPException(status_code=403, detail="You are not offered or assigned to this booking")
    raise HTTPException(status_code=403, detail="Permission denied")


def get_workflow_state_for_user(db: Session, booking_id: int, user: User) -> WorkflowStateOut:
    booking = db.get(MaintenanceRequest, booking_id)
    if booking is None:
        raise HTTPException(status_code=404, detail="Booking not found")
    extra_row = db.get(JobExtra, booking_id)
    if (
        extra_row is None
        or not isinstance(extra_row.data, dict)
        or not isinstance(extra_row.data.get("workflow"), dict)
    ):
        raise HTTPException(status_code=404, detail="Workflow state not initialized for booking")
    wf = extra_row.data["workflow"]
    _authorize_workflow_viewer(db, user, booking, wf)
    return _to_workflow_out(booking, wf, list(extra_row.data.get("notifications") or []))


def record_tenant_approval(
    db: Session,
    booking_id: int,
    user: User,
    *,
    decision: str,
    note: Optional[str] = None,
) -> WorkflowStateOut:
    if user.role != Role.tenant:
        raise HTTPException(status_code=403, detail="Only the booking tenant can submit tenant approval")

    with _booking_mutex(booking_id):
        booking, extra_row, extra_data, wf, notifications = _load_locked_workflow(db, booking_id)
        if booking.raised_by != user.id:
            raise HTTPException(status_code=403, detail="You can only approve your own complaint")
        if booking.status in ("completed", "cancelled") or wf.get("workflow_status") == "cancelled":
            raise HTTPException(status_code=409, detail=f"Booking is already {booking.status}")
        if bool(wf.get("repair_authorized")) or booking.status in ("assigned", "in_progress"):
            raise HTTPException(
                status_code=409,
                detail="Cannot modify tenant approval after repair authorization or booking assignment",
            )
        if wf.get("tier") is None:
            raise HTTPException(status_code=409, detail="AI triage must complete before approval")
        if not wf.get("tenant_approval_required"):
            raise HTTPException(
                status_code=400,
                detail=f"Tenant approval is not required for {wf.get('tier')}",
            )
        if wf.get("tenant_approval_status") == "rejected" and decision == "approved":
            raise HTTPException(status_code=409, detail="Rejected tenant approval cannot be approved")

        prop = db.get(Property, booking.property_id) if booking.property_id is not None else None
        wf["tenant_approval_status"] = decision
        wf["tenant_approved_at"] = _utc_now_iso()
        wf["tenant_approval_note"] = note

        _append_notification(
            notifications,
            booking_id=booking.id,
            dedup_key=f"tenant_approval_decision:{booking.id}:{decision}",
            event_type=f"tenant_approval_{decision}",
            recipient_role="owner" if prop is not None else "tenant",
            recipient_user_id=(prop.owner_id if prop is not None else booking.raised_by),
            recipient_destination=_resolve_owner_contact(db, prop)[1] if prop is not None else None,
            message=f"[{wf['tier']}] Tenant {decision} booking #{booking.id}.",
        )

        evaluate_repair_authorization_and_finalize(
            db, booking, wf, notifications, property_obj=prop
        )
        extra_data["workflow"] = wf
        extra_data["notifications"] = notifications
        extra_row.data = extra_data
        flag_modified(extra_row, "data")
        _portal_sync_for_booking(
            db,
            booking,
            extra_data,
            wf,
            property_obj=prop,
            actor_user=user,
        )
        ten_outbox_ids: list[int] = []
        _queue_workflow_outbox_event(
            db,
            ten_outbox_ids,
            event_identifier=f"tenant.approval_completed:{booking.id}:{decision}",
            event_key="tenant.approval_completed",
            category="complaint" if wf.get("tier") == TIER_2 else "approval",
            property_id=booking.property_id,
            booking_id=booking.id,
            actor_user_id=user.id,
            payload={"tier": wf.get("tier"), "decision": decision},
        )
        if wf.get("repair_authorized") and booking.assigned_to is not None:
            _queue_workflow_outbox_event(
                db,
                ten_outbox_ids,
                event_identifier=f"technician.assigned:{booking.id}:{booking.assigned_to}",
                event_key="technician.assigned",
                category="assignment",
                property_id=booking.property_id,
                booking_id=booking.id,
                actor_user_id=user.id,
                payload={"tier": wf.get("tier"), "technician_id": booking.assigned_to},
            )
        db.commit()
        db.refresh(booking)
        dispatch_workflow_notification_events_after_commit(db, event_ids=ten_outbox_ids)
        return _to_workflow_out(booking, wf, notifications)


def record_management_approval(
    db: Session,
    booking_id: int,
    user: User,
    *,
    decision: str,
    note: Optional[str] = None,
    expected_approval_id: Optional[int] = None,
) -> WorkflowStateOut:
    """Authority-aware management approval/rejection (Owner for Type A; active Manager for Type B)."""
    booking_peek = db.get(MaintenanceRequest, booking_id)
    if booking_peek is None:
        raise HTTPException(status_code=404, detail="Booking not found")

    if user.role not in (Role.owner, Role.manager):
        raise HTTPException(
            status_code=403,
            detail="Only the authorized property owner or assigned active manager can submit management approvals",
        )

    @contextmanager
    def _noop_ctx():
        yield

    prop_ctx = (
        property_mutex(booking_peek.property_id)
        if booking_peek.property_id is not None
        else _noop_ctx()
    )

    with prop_ctx:
        locked_prop = (
            lock_property_row(db, booking_peek.property_id)
            if booking_peek.property_id is not None
            else None
        )
        with _booking_mutex(booking_id):
            booking, extra_row, extra_data, wf, notifications = _load_locked_workflow(
                db, booking_id
            )
            prop = (
                locked_prop
                if locked_prop is not None
                else (db.get(Property, booking.property_id) if booking.property_id is not None else None)
            )
            # Revalidate Management Authority inside the locked transaction (Property -> ManagerAssignment -> Booking).
            auth_res = authorize_management_authority_actor(
                db, booking.property_id, user, prop=prop
            )

            if booking.status in ("completed", "cancelled") or wf.get("workflow_status") == "cancelled":
                raise HTTPException(status_code=409, detail=f"Booking is already {booking.status}")
            if bool(wf.get("repair_authorized")) or booking.status in ("assigned", "in_progress"):
                raise HTTPException(
                    status_code=409,
                    detail="Cannot modify management approval after repair authorization or booking assignment",
                )
            if wf.get("tier") is None:
                raise HTTPException(status_code=409, detail="AI triage must complete before approval")
            if not wf.get("owner_approval_required"):
                raise HTTPException(
                    status_code=400,
                    detail=f"Management approval is not required for {wf.get('tier')}",
                )
            if not wf.get("offers"):
                raise HTTPException(
                    status_code=409,
                    detail="Tier 3 requires creating a technician job offer before management approval",
                )
            if wf.get("tenant_approval_required") and wf.get("tenant_approval_status") == "rejected":
                raise HTTPException(
                    status_code=409,
                    detail="Booking was already rejected by the tenant",
                )

            existing_decision = wf.get("management_approval_status")
            if (
                existing_decision in ("approved", "rejected")
                or wf.get("owner_approval_status") in ("approved", "rejected")
            ):
                current_final = (
                    existing_decision
                    if existing_decision in ("approved", "rejected")
                    else wf.get("owner_approval_status")
                )
                raise HTTPException(
                    status_code=409,
                    detail=f"Management approval decision is already finalized as {current_final}",
                )

            decided_dt = utc_now()
            decided_iso = decided_dt.isoformat()
            cleaned_note = (note or "").strip() or None

            wf["owner_approval_status"] = decision
            wf["owner_approved_at"] = decided_iso
            wf["owner_approval_note"] = cleaned_note
            wf["management_authority"] = auth_res.authority.value
            wf["authority_user_id"] = auth_res.authority_user_id
            wf["authority_role"] = auth_res.authority_role
            wf["management_approval_required"] = True
            wf["management_approval_status"] = decision
            wf["management_approved_by_user_id"] = user.id
            wf["management_approved_by_role"] = auth_res.authority_role
            wf["management_authority_at_decision"] = auth_res.authority.value
            wf["management_approved_at"] = decided_iso
            wf["management_approval_note"] = cleaned_note

            approval_row: Optional[RepairApproval] = None
            if expected_approval_id is not None:
                approval_row = (
                    db.query(RepairApproval)
                    .filter(
                        RepairApproval.id == expected_approval_id,
                        RepairApproval.booking_id == booking.id,
                    )
                    .with_for_update()
                    .first()
                )
            if approval_row is None:
                approval_row = (
                    db.query(RepairApproval)
                    .filter(
                        RepairApproval.booking_id == booking.id,
                        RepairApproval.request_type == "tier_3_management_approval",
                    )
                    .with_for_update()
                    .first()
                )
            if approval_row is None and prop is not None and prop.owner_id is not None:
                repair_row = db.query(RepairJob).filter(RepairJob.booking_id == booking.id).first()
                approval_row = RepairApproval(
                    owner_id=prop.owner_id,
                    property_id=prop.id,
                    booking_id=booking.id,
                    repair_job_id=repair_row.id if repair_row is not None else None,
                    requested_by_user_id=booking.raised_by,
                    request_type="tier_3_management_approval",
                    priority="tier_3",
                    title=f"Tier 3 Management Approval: {booking.title[:155]}",
                    description=(booking.description or booking.title or "Tier 3 maintenance approval"),
                    status="pending",
                )
                db.add(approval_row)
                db.flush()

            if approval_row is not None:
                if approval_row.status in ("approved", "rejected"):
                    raise HTTPException(
                        status_code=409,
                        detail=f"Approval is already finalized as {approval_row.status}",
                    )
                approval_row.status = decision
                approval_row.decided_by_user_id = user.id
                approval_row.decided_by_role = auth_res.authority_role
                approval_row.management_authority_at_decision = auth_res.authority.value
                approval_row.decision_comment = cleaned_note
                approval_row.decided_at = decided_dt
                db.add(
                    ApprovalEvent(
                        approval_id=approval_row.id,
                        booking_id=booking.id,
                        property_id=auth_res.property_id,
                        event_type=decision,
                        actor_user_id=user.id,
                        actor_role=auth_res.authority_role,
                        management_authority_at_decision=auth_res.authority.value,
                        comment=cleaned_note,
                    )
                )

            history_entry = {
                "booking_id": booking.id,
                "property_id": auth_res.property_id,
                "approval_id": approval_row.id if approval_row is not None else None,
                "approved_by_user_id": user.id,
                "approved_by_role": auth_res.authority_role,
                "management_authority_at_decision": auth_res.authority.value,
                "decision": decision,
                "decided_at": decided_iso,
                "comment": cleaned_note,
            }
            wf.setdefault("approval_history", []).append(history_entry)

            _, tenant_email = _resolve_user_contact(db, booking.raised_by)
            _append_notification(
                notifications,
                booking_id=booking.id,
                dedup_key=f"management_approval_decision:{booking.id}:{decision}",
                event_type=f"owner_approval_{decision}",
                recipient_role="tenant",
                recipient_user_id=booking.raised_by,
                recipient_destination=tenant_email,
                message=(
                    f"[{wf['tier']}] Management authority ({auth_res.authority_role}) "
                    f"{decision} booking #{booking.id}."
                ),
            )

            evaluate_repair_authorization_and_finalize(
                db, booking, wf, notifications, property_obj=prop
            )
            extra_data["workflow"] = wf
            extra_data["notifications"] = notifications
            extra_row.data = extra_data
            flag_modified(extra_row, "data")
            _portal_sync_for_booking(
                db,
                booking,
                extra_data,
                wf,
                property_obj=prop,
                actor_user=user,
            )
            mgmt_outbox_ids: list[int] = []
            mgmt_ev_key = (
                "management.approval_completed"
                if decision == "approved"
                else "management.approval_rejected"
            )
            relevant_tech_id = (
                booking.assigned_to
                or wf.get("accepted_technician_id")
                or wf.get("active_offer_technician_id")
            )
            _queue_workflow_outbox_event(
                db,
                mgmt_outbox_ids,
                event_identifier=f"{mgmt_ev_key}:{booking.id}:{decision}",
                event_key=mgmt_ev_key,
                category="approval",
                property_id=booking.property_id,
                booking_id=booking.id,
                actor_user_id=user.id,
                payload={
                    "tier": wf.get("tier"),
                    "decision": decision,
                    "technician_id": relevant_tech_id,
                    "management_authority": auth_res.authority.value,
                },
            )
            if wf.get("repair_authorized") and booking.assigned_to is not None:
                _queue_workflow_outbox_event(
                    db,
                    mgmt_outbox_ids,
                    event_identifier=f"technician.assigned:{booking.id}:{booking.assigned_to}",
                    event_key="technician.assigned",
                    category="assignment",
                    property_id=booking.property_id,
                    booking_id=booking.id,
                    actor_user_id=user.id,
                    payload={"tier": wf.get("tier"), "technician_id": booking.assigned_to},
                )
            db.commit()
            db.refresh(booking)
            dispatch_workflow_notification_events_after_commit(db, event_ids=mgmt_outbox_ids)
            return _to_workflow_out(booking, wf, notifications)


def record_owner_approval(
    db: Session,
    booking_id: int,
    user: User,
    *,
    decision: str,
    note: Optional[str] = None,
) -> WorkflowStateOut:
    """Backward-compatible wrapper delegating to authority-aware `record_management_approval`."""
    return record_management_approval(
        db, booking_id, user, decision=decision, note=note
    )


def respond_to_job_offer(
    db: Session,
    booking_id: int,
    technician: User,
    *,
    decision: str,
    reason: Optional[str] = None,
) -> WorkflowStateOut:
    """Handle targeted offer acceptance, decline, or expiry with mutex + FOR UPDATE protection."""
    if technician.role != Role.service_provider:
        raise HTTPException(status_code=403, detail="Only service providers can respond to offers")

    with _booking_mutex(booking_id):
        booking, extra_row, extra_data, wf, notifications = _load_locked_workflow(db, booking_id)
        if wf.get("tier") is None:
            raise HTTPException(status_code=409, detail="Booking triage is not completed yet")
        if booking.status in ("completed", "cancelled") or wf.get("workflow_status") == "cancelled":
            raise HTTPException(status_code=409, detail=f"Booking is already {booking.status}")

        offers: list[dict[str, Any]] = wf.get("offers", [])
        active_offer = next((o for o in offers if o.get("status") == "offered"), None)

        if active_offer is None:
            if wf.get("technician_acceptance_status") == "accepted" or booking.assigned_to is not None:
                raise HTTPException(
                    status_code=409,
                    detail="An active technician has already accepted this job",
                )
            raise HTTPException(
                status_code=409,
                detail="No active job offer is available for this booking",
            )

        if int(active_offer["technician_id"]) != technician.id:
            raise HTTPException(
                status_code=403,
                detail="This targeted job offer is assigned to another technician",
            )

        prop = db.get(Property, booking.property_id) if booking.property_id is not None else None
        now_dt = _utc_now()
        now_iso = now_dt.isoformat()

        # Automatic expiry enforcement if TTL passed before technician responded.
        if decision == "expire" or (decision == "accept" and _is_offer_expired(active_offer, now=now_dt)):
            active_offer["status"] = "expired"
            active_offer["responded_at"] = now_iso
            active_offer["response_reason"] = reason or "Offer expired before acceptance."
            wf["job_offer_status"] = "expired"
            wf["technician_acceptance_status"] = "expired"
            exp_outbox_ids: list[int] = []
            _queue_workflow_outbox_event(
                db,
                exp_outbox_ids,
                event_identifier=f"technician.offer_expired:{booking.id}:{active_offer['offer_id']}",
                event_key="technician.offer_expired",
                category="assignment",
                property_id=booking.property_id,
                booking_id=booking.id,
                actor_user_id=technician.id,
                payload={
                    "tier": wf.get("tier"),
                    "technician_id": technician.id,
                    "offer_id": active_offer["offer_id"],
                },
            )
            _advance_to_next_technician(
                db,
                booking=booking,
                extra_row=extra_row,
                extra_data=extra_data,
                wf=wf,
                notifications=notifications,
                property_obj=prop,
                outbox_ids=exp_outbox_ids,
            )
            extra_data["workflow"] = wf
            extra_data["notifications"] = notifications
            extra_row.data = extra_data
            flag_modified(extra_row, "data")
            _portal_sync_for_booking(
                db, booking, extra_data, wf, property_obj=prop, actor_user=technician
            )
            db.commit()
            db.refresh(booking)
            dispatch_workflow_notification_events_after_commit(db, event_ids=exp_outbox_ids)
            if decision == "accept":
                raise HTTPException(status_code=409, detail="Job offer has expired and moved to next technician")
            return _to_workflow_out(booking, wf, notifications)

        if decision == "accept":
            if wf.get("technician_acceptance_status") == "accepted" or booking.assigned_to is not None:
                raise HTTPException(status_code=409, detail="Booking already accepted by a technician")
            if booking.status != "open":
                raise HTTPException(status_code=409, detail="Booking is no longer open for acceptance")

            pro_row = (
                db.query(ProProfile)
                .filter(ProProfile.user_id == technician.id)
                .with_for_update()
                .first()
            )
            pro_data = pro_row.data if pro_row and isinstance(pro_row.data, dict) else {}
            if not technician.is_active or pro_data.get("available", True) is False:
                raise HTTPException(status_code=409, detail="Technician is currently marked unavailable")

            if wf.get("tier") == TIER_1:
                busy_job = (
                    db.query(MaintenanceRequest.id)
                    .filter(
                        MaintenanceRequest.assigned_to == technician.id,
                        MaintenanceRequest.status.in_(("assigned", "in_progress")),
                        MaintenanceRequest.id != booking.id,
                    )
                    .first()
                )
                if busy_job is not None:
                    raise HTTPException(
                        status_code=409,
                        detail="Technician is busy on another active job and cannot accept a Tier 1 emergency",
                    )

            active_offer["status"] = "accepted"
            active_offer["responded_at"] = now_iso
            active_offer["response_reason"] = reason
            wf["job_offer_status"] = "accepted"
            wf["technician_acceptance_status"] = "accepted"
            wf["accepted_technician_id"] = technician.id
            wf["active_offer_technician_id"] = technician.id

            evaluate_repair_authorization_and_finalize(
                db, booking, wf, notifications, property_obj=prop
            )
            offer_outbox_ids: list[int] = []
            _queue_workflow_outbox_event(
                db,
                offer_outbox_ids,
                event_identifier=f"technician.offer_accepted:{booking.id}:{active_offer['offer_id']}",
                event_key="technician.offer_accepted",
                category="assignment",
                property_id=booking.property_id,
                booking_id=booking.id,
                actor_user_id=technician.id,
                payload={
                    "tier": wf.get("tier"),
                    "technician_id": technician.id,
                    "offer_id": active_offer["offer_id"],
                },
            )
            if wf.get("repair_authorized") and booking.assigned_to == technician.id:
                _queue_workflow_outbox_event(
                    db,
                    offer_outbox_ids,
                    event_identifier=f"technician.assigned:{booking.id}:{technician.id}",
                    event_key="technician.assigned",
                    category="assignment",
                    property_id=booking.property_id,
                    booking_id=booking.id,
                    actor_user_id=technician.id,
                    payload={"tier": wf.get("tier"), "technician_id": technician.id},
                )

        elif decision == "decline":
            active_offer["status"] = "declined"
            active_offer["responded_at"] = now_iso
            active_offer["response_reason"] = reason or "Declined by technician."
            wf["job_offer_status"] = "declined"
            wf["technician_acceptance_status"] = "declined"

            # Record decline on ProProfile under FOR UPDATE lock AFTER MaintenanceRequest -> JobExtra
            record_locked_pro_decline(db, technician.id, booking.id, commit=False)

            offer_outbox_ids = []
            _queue_workflow_outbox_event(
                db,
                offer_outbox_ids,
                event_identifier=f"technician.offer_declined:{booking.id}:{active_offer['offer_id']}",
                event_key="technician.offer_declined",
                category="assignment",
                property_id=booking.property_id,
                booking_id=booking.id,
                actor_user_id=technician.id,
                payload={
                    "tier": wf.get("tier"),
                    "technician_id": technician.id,
                    "offer_id": active_offer["offer_id"],
                },
            )
            _advance_to_next_technician(
                db,
                booking=booking,
                extra_row=extra_row,
                extra_data=extra_data,
                wf=wf,
                notifications=notifications,
                property_obj=prop,
                outbox_ids=offer_outbox_ids,
            )
        else:
            raise HTTPException(status_code=400, detail="Unsupported offer decision")

        extra_data["workflow"] = wf
        extra_data["notifications"] = notifications
        extra_row.data = extra_data
        flag_modified(extra_row, "data")
        _portal_sync_for_booking(
            db, booking, extra_data, wf, property_obj=prop, actor_user=technician
        )
        db.commit()
        db.refresh(booking)
        dispatch_workflow_notification_events_after_commit(db, event_ids=offer_outbox_ids)
        return _to_workflow_out(booking, wf, notifications)


def expire_active_offer(
    db: Session,
    booking_id: int,
    user: User,
    *,
    reason: Optional[str] = None,
) -> WorkflowStateOut:
    """Expire an active offer (for staff/owner/offered technician) and advance to the next candidate."""
    with _booking_mutex(booking_id):
        booking, extra_row, extra_data, wf, notifications = _load_locked_workflow(db, booking_id)
        if booking.status in ("completed", "cancelled") or wf.get("workflow_status") == "cancelled":
            raise HTTPException(status_code=409, detail=f"Booking is already {booking.status}")
        prop = db.get(Property, booking.property_id) if booking.property_id is not None else None
        offers: list[dict[str, Any]] = wf.get("offers", [])
        active_offer = next((o for o in offers if o.get("status") == "offered"), None)
        if active_offer is None:
            raise HTTPException(status_code=409, detail="No active offer to expire for this booking")

        if user.role in (Role.super_admin, Role.admin, Role.agent):
            pass
        elif user.role == Role.owner and prop is not None and prop.owner_id == user.id:
            if prop.management_authority == ManagementAuthority.manager:
                raise HTTPException(
                    status_code=403,
                    detail="Property is manager-managed (Type B); owner has read-only oversight and cannot expire offers",
                )
        elif user.role == Role.manager and prop is not None and is_manager_actively_assigned(db, user.id, prop.id):
            pass
        elif user.role == Role.service_provider and int(active_offer["technician_id"]) == user.id:
            pass
        else:
            raise HTTPException(status_code=403, detail="Permission denied to expire this offer")

        active_offer["status"] = "expired"
        active_offer["responded_at"] = _utc_now_iso()
        active_offer["response_reason"] = reason or "Offer expired before technician acceptance."
        wf["job_offer_status"] = "expired"
        wf["technician_acceptance_status"] = "expired"

        exp_active_outbox_ids: list[int] = []
        _queue_workflow_outbox_event(
            db,
            exp_active_outbox_ids,
            event_identifier=f"technician.offer_expired:{booking.id}:{active_offer['offer_id']}",
            event_key="technician.offer_expired",
            category="assignment",
            property_id=booking.property_id,
            booking_id=booking.id,
            actor_user_id=user.id,
            payload={
                "tier": wf.get("tier"),
                "technician_id": int(active_offer["technician_id"]),
                "offer_id": active_offer["offer_id"],
            },
        )
        _advance_to_next_technician(
            db,
            booking=booking,
            extra_row=extra_row,
            extra_data=extra_data,
            wf=wf,
            notifications=notifications,
            property_obj=prop,
            outbox_ids=exp_active_outbox_ids,
        )
        extra_data["workflow"] = wf
        extra_data["notifications"] = notifications
        extra_row.data = extra_data
        flag_modified(extra_row, "data")
        _portal_sync_for_booking(
            db, booking, extra_data, wf, property_obj=prop, actor_user=user
        )
        db.commit()
        db.refresh(booking)
        dispatch_workflow_notification_events_after_commit(db, event_ids=exp_active_outbox_ids)
        return _to_workflow_out(booking, wf, notifications)


def has_active_workflow(db: Session, booking_id: int) -> bool:
    """Return True if this booking has an initialized AI tier workflow."""
    extra_row = db.get(JobExtra, booking_id)
    if not extra_row or not isinstance(extra_row.data, dict):
        return False
    wf = extra_row.data.get("workflow")
    return isinstance(wf, dict) and bool(wf.get("initialized"))


def sweep_expired_workflow_offers_for_open_bookings(
    db: Session, booking_ids: list[int]
) -> None:
    """Advance any expired active offers on open workflow bookings atomically without creating duplicates."""
    if not booking_ids:
        return
    rows = db.query(JobExtra).filter(JobExtra.booking_id.in_(booking_ids)).all()
    now_dt = _utc_now()
    expired_booking_ids: list[int] = []
    for extra_row in rows:
        if not isinstance(extra_row.data, dict):
            continue
        wf = extra_row.data.get("workflow")
        if not isinstance(wf, dict) or not wf.get("initialized"):
            continue
        if wf.get("workflow_status") == "cancelled" or wf.get("job_offer_status") != "offered":
            continue
        active_offer = next(
            (o for o in wf.get("offers", []) if o.get("status") == "offered"),
            None,
        )
        if active_offer is not None and _is_offer_expired(active_offer, now=now_dt):
            expired_booking_ids.append(extra_row.booking_id)

    for booking_id in sorted(set(expired_booking_ids)):
        with _booking_mutex(booking_id):
            booking = _lock_booking_row(db, booking_id)
            if booking is None or booking.status != "open":
                continue
            extra_row = _get_or_create_locked_job_extra_row(db, booking_id, create_if_missing=False)
            if extra_row is None or not isinstance(extra_row.data, dict):
                continue
            extra_data = copy.deepcopy(extra_row.data)
            wf = extra_data.get("workflow")
            if not isinstance(wf, dict) or not wf.get("initialized"):
                continue
            if wf.get("workflow_status") == "cancelled" or wf.get("job_offer_status") != "offered":
                continue
            offers: list[dict[str, Any]] = wf.get("offers", [])
            active_offer = next((o for o in offers if o.get("status") == "offered"), None)
            ref_now = _utc_now()
            if active_offer is None or not _is_offer_expired(active_offer, now=ref_now):
                continue
            active_offer["status"] = "expired"
            active_offer["responded_at"] = ref_now.isoformat()
            active_offer["response_reason"] = "Offer expired in job pool before technician acceptance."
            wf["job_offer_status"] = "expired"
            wf["technician_acceptance_status"] = "expired"
            notifications = list(extra_data.get("notifications") or [])
            prop = db.get(Property, booking.property_id) if booking.property_id is not None else None
            sweep_outbox_ids: list[int] = []
            _queue_workflow_outbox_event(
                db,
                sweep_outbox_ids,
                event_identifier=f"technician.offer_expired:{booking.id}:{active_offer['offer_id']}",
                event_key="technician.offer_expired",
                category="assignment",
                property_id=booking.property_id,
                booking_id=booking.id,
                payload={
                    "tier": wf.get("tier"),
                    "technician_id": int(active_offer["technician_id"]),
                    "offer_id": active_offer["offer_id"],
                },
            )
            _advance_to_next_technician(
                db,
                booking=booking,
                extra_row=extra_row,
                extra_data=extra_data,
                wf=wf,
                notifications=notifications,
                property_obj=prop,
                outbox_ids=sweep_outbox_ids,
            )
            extra_data["workflow"] = wf
            extra_data["notifications"] = notifications
            extra_row.data = extra_data
            flag_modified(extra_row, "data")
            _portal_sync_for_booking(db, booking, extra_data, wf, property_obj=prop)
            db.commit()
            dispatch_workflow_notification_events_after_commit(db, event_ids=sweep_outbox_ids)


def is_open_booking_visible_in_pool(db: Session, booking_id: int, technician_id: int) -> bool:
    """Restrict targeted workflow open jobs to active unexpired offer recipient; allow unoffered/released Tier 1 pool."""
    extra_row = db.get(JobExtra, booking_id)
    if not extra_row or not isinstance(extra_row.data, dict):
        return True
    wf = extra_row.data.get("workflow")
    if not isinstance(wf, dict) or not wf.get("initialized"):
        return True
    if wf.get("workflow_status") == "cancelled":
        return False
    offers: list[dict[str, Any]] = wf.get("offers", [])
    has_live_offered = any(o.get("status") == "offered" for o in offers)
    if wf.get("tier") == TIER_1 and not has_live_offered and wf.get("job_offer_status") in ("not_started", "released"):
        return True
    if wf.get("job_offer_status") != "offered" or wf.get("active_offer_technician_id") != technician_id:
        return False
    active_offer = next((o for o in offers if o.get("status") == "offered"), None)
    if active_offer is None or int(active_offer["technician_id"]) != int(technician_id):
        return False
    return not _is_offer_expired(active_offer)


def accept_workflow_job_from_pool(
    db: Session,
    booking_id: int,
    technician: User,
) -> WorkflowStateOut:
    """Handle technician acceptance via pool endpoints (/jobs/{id}/accept or /services/bookings/{id}/accept)."""
    if technician.role != Role.service_provider:
        raise HTTPException(status_code=403, detail="Only service providers can accept jobs")

    with _booking_mutex(booking_id):
        booking, extra_row, extra_data, wf, notifications = _load_locked_workflow(db, booking_id)
        if booking.status in ("completed", "cancelled") or wf.get("workflow_status") == "cancelled":
            raise HTTPException(status_code=409, detail=f"Booking is already {booking.status}")
        offers: list[dict[str, Any]] = wf.get("offers", [])
        has_live_offered = any(o.get("status") == "offered" for o in offers)
        if wf.get("tier") == TIER_1 and not has_live_offered and wf.get("job_offer_status") in ("not_started", "released"):
            if booking.status != "open" or booking.assigned_to is not None:
                raise HTTPException(status_code=409, detail="Job is no longer open for acceptance")
            pro_row = (
                db.query(ProProfile)
                .filter(ProProfile.user_id == technician.id)
                .with_for_update()
                .first()
            )
            pro_data = pro_row.data if pro_row and isinstance(pro_row.data, dict) else {}
            if not technician.is_active or pro_data.get("available", True) is False:
                raise HTTPException(status_code=409, detail="Technician is currently marked unavailable")
            if booking.id in (pro_data.get("declined") or []):
                raise HTTPException(status_code=400, detail="You already declined this job")
            skills = get_provider_db_skills(db, technician)
            if not skills or booking.service_type not in skills:
                raise HTTPException(status_code=403, detail="Technician lacks required skill for this job")
            busy_job = (
                db.query(MaintenanceRequest.id)
                .filter(
                    MaintenanceRequest.assigned_to == technician.id,
                    MaintenanceRequest.status.in_(("assigned", "in_progress")),
                    MaintenanceRequest.id != booking.id,
                )
                .first()
            )
            if busy_job is not None:
                raise HTTPException(
                    status_code=409,
                    detail="Technician is busy on another active job and cannot accept a Tier 1 emergency",
                )
            prop = db.get(Property, booking.property_id) if booking.property_id is not None else None
            booking.assigned_to = technician.id
            booking.status = "assigned"
            wf["technician_acceptance_status"] = "accepted"
            wf["accepted_technician_id"] = technician.id
            evaluate_repair_authorization_and_finalize(
                db, booking, wf, notifications, property_obj=prop
            )
            extra_data["workflow"] = wf
            extra_data["notifications"] = notifications
            extra_row.data = extra_data
            flag_modified(extra_row, "data")
            _portal_sync_for_booking(
                db, booking, extra_data, wf, property_obj=prop, actor_user=technician
            )
            pool_outbox_ids: list[int] = []
            _queue_workflow_outbox_event(
                db,
                pool_outbox_ids,
                event_identifier=f"technician.offer_accepted:{booking.id}:pool:{technician.id}",
                event_key="technician.offer_accepted",
                category="assignment",
                property_id=booking.property_id,
                booking_id=booking.id,
                actor_user_id=technician.id,
                payload={"tier": wf.get("tier"), "technician_id": technician.id},
            )
            if wf.get("repair_authorized") and booking.assigned_to == technician.id:
                _queue_workflow_outbox_event(
                    db,
                    pool_outbox_ids,
                    event_identifier=f"technician.assigned:{booking.id}:{technician.id}",
                    event_key="technician.assigned",
                    category="assignment",
                    property_id=booking.property_id,
                    booking_id=booking.id,
                    actor_user_id=technician.id,
                    payload={"tier": wf.get("tier"), "technician_id": technician.id},
                )
            db.commit()
            db.refresh(booking)
            dispatch_workflow_notification_events_after_commit(db, event_ids=pool_outbox_ids)
            return _to_workflow_out(booking, wf, notifications)

    return respond_to_job_offer(db, booking_id, technician, decision="accept")


def claim_open_job_locked(
    db: Session,
    booking_id: int,
    technician: User,
) -> MaintenanceRequest:
    """Safely claim an open job by locking MaintenanceRequest -> JobExtra -> ProProfile before workflow/legacy branching."""
    if technician.role != Role.service_provider:
        raise HTTPException(status_code=403, detail="Only service providers can accept jobs")

    with _booking_mutex(booking_id):
        booking = _lock_booking_row(db, booking_id)
        if booking is None:
            raise HTTPException(status_code=404, detail="Booking not found")
        extra_row = _get_or_create_locked_job_extra_row(db, booking_id, create_if_missing=False)
        wf = (
            extra_row.data.get("workflow")
            if extra_row is not None and isinstance(extra_row.data, dict)
            else None
        )
        if isinstance(wf, dict) and wf.get("initialized"):
            accept_workflow_job_from_pool(db, booking_id, technician)
            db.refresh(booking)
            return booking

        pro_row = (
            db.query(ProProfile)
            .filter(ProProfile.user_id == technician.id)
            .populate_existing()
            .with_for_update()
            .first()
        )
        pro_data = pro_row.data if pro_row and isinstance(pro_row.data, dict) else {}
        if not technician.is_active or pro_data.get("available", True) is False:
            raise HTTPException(status_code=400, detail="Technician is currently marked unavailable")
        if booking_id in (pro_data.get("declined") or []):
            raise HTTPException(status_code=400, detail="You already declined this booking")
        skills = get_provider_db_skills(db, technician)
        if not skills:
            raise HTTPException(status_code=400, detail="No valid provider skills configured")
        if booking.status != "open" or booking.assigned_to is not None or booking.service_type not in skills:
            raise HTTPException(status_code=400, detail="Job is not available (someone else accepted it)")

        booking.assigned_to = technician.id
        booking.status = "assigned"
        db.commit()
        db.refresh(booking)
        return booking


def release_workflow_booking(
    db: Session,
    booking_id: int,
    actor: Optional[User] = None,
    *,
    reason: Optional[str] = None,
    commit: bool = True,
) -> Optional[WorkflowStateOut]:
    """Centralized workflow-synchronized booking release (used by technician release & staff revert-to-open)."""
    with _booking_mutex(booking_id):
        booking = _lock_booking_row(db, booking_id)
        if booking is None:
            raise HTTPException(status_code=404, detail="Booking not found")
        if booking.status in ("completed", "cancelled"):
            raise HTTPException(status_code=409, detail=f"Booking is already {booking.status}")
        if booking.status != "assigned":
            raise HTTPException(status_code=400, detail="Only assigned bookings can be released")

        extra_row = _get_or_create_locked_job_extra_row(db, booking_id, create_if_missing=False)
        previous_tech_id = booking.assigned_to
        booking.status = "open"
        booking.assigned_to = None

        if extra_row is None or not isinstance(extra_row.data, dict):
            if commit:
                db.commit()
                db.refresh(booking)
            return None

        extra_data = copy.deepcopy(extra_row.data)
        extra_data["arrived_at"] = None
        wf = extra_data.get("workflow")
        if not isinstance(wf, dict) or not wf.get("initialized"):
            extra_row.data = extra_data
            flag_modified(extra_row, "data")
            if commit:
                db.commit()
                db.refresh(booking)
            return None

        now_iso = _utc_now_iso()
        notifications = list(extra_data.get("notifications") or [])
        offers: list[dict[str, Any]] = wf.get("offers", [])
        release_reason = reason or "Released after prior technician assignment."
        for offer in offers:
            if offer.get("status") in ("accepted", "offered"):
                offer["status"] = "released"
                offer["responded_at"] = now_iso
                offer["response_reason"] = release_reason

        wf["technician_acceptance_status"] = "pending"
        wf["accepted_technician_id"] = None
        wf["repair_authorized"] = False
        wf["final_assignment_status"] = "unassigned"
        wf["active_offer_id"] = None
        wf["active_offer_technician_id"] = None

        prop = db.get(Property, booking.property_id) if booking.property_id is not None else None
        _append_owner_notification(
            db,
            notifications,
            booking=booking,
            property_obj=prop,
            dedup_key=f"booking_released:{booking.id}:{len(offers)}:{previous_tech_id}",
            event_type="booking_released",
            message=(
                f"[{wf.get('tier')}] Assignment released for booking #{booking.id} "
                f"(previous technician #{previous_tech_id}); repair authorization reset."
            ),
        )

        rel_outbox_ids: list[int] = []
        _queue_workflow_outbox_event(
            db,
            rel_outbox_ids,
            event_identifier=f"technician.assignment_released:{booking.id}:{len(offers)}:{previous_tech_id}",
            event_key="technician.assignment_released",
            category="assignment",
            property_id=booking.property_id,
            booking_id=booking.id,
            actor_user_id=actor.id if actor is not None else None,
            payload={"tier": wf.get("tier"), "technician_id": previous_tech_id},
        )

        if wf.get("tier") == TIER_1:
            # Step 1 invariant: Tier 1 never dispatches technicians automatically.
            wf["job_offer_status"] = "not_started" if not offers else "released"
            evaluate_repair_authorization_and_finalize(
                db, booking, wf, notifications, property_obj=prop
            )
        else:
            wf["job_offer_status"] = "released"
            tenant_rejected = wf.get("tenant_approval_required") and wf.get("tenant_approval_status") == "rejected"
            owner_rejected = wf.get("owner_approval_required") and wf.get("owner_approval_status") == "rejected"
            if not (tenant_rejected or owner_rejected):
                _advance_to_next_technician(
                    db,
                    booking=booking,
                    extra_row=extra_row,
                    extra_data=extra_data,
                    wf=wf,
                    notifications=notifications,
                    property_obj=prop,
                    outbox_ids=rel_outbox_ids,
                )
            else:
                evaluate_repair_authorization_and_finalize(
                    db, booking, wf, notifications, property_obj=prop
                )

        extra_data["workflow"] = wf
        extra_data["notifications"] = notifications
        extra_row.data = extra_data
        flag_modified(extra_row, "data")
        _portal_sync_for_booking(
            db, booking, extra_data, wf, property_obj=prop, actor_user=actor
        )
        if commit:
            db.commit()
            db.refresh(booking)
            dispatch_workflow_notification_events_after_commit(db, event_ids=rel_outbox_ids)
        return _to_workflow_out(booking, wf, notifications)


def cancel_workflow_booking(
    db: Session,
    booking_id: int,
    actor: Optional[User] = None,
    *,
    reason: Optional[str] = None,
    allow_in_progress: bool = False,
    commit: bool = True,
) -> Optional[WorkflowStateOut]:
    """Atomically cancel a booking and synchronize workflow, offers, authorization, and notifications."""
    with _booking_mutex(booking_id):
        booking = _lock_booking_row(db, booking_id)
        if booking is None:
            raise HTTPException(status_code=404, detail="Booking not found")
        if booking.status in ("completed", "cancelled"):
            raise HTTPException(status_code=409, detail=f"Booking is already {booking.status}")
        if booking.status == "in_progress" and not allow_in_progress:
            raise HTTPException(status_code=400, detail="You cannot cancel after work has started")

        extra_row = _get_or_create_locked_job_extra_row(db, booking_id, create_if_missing=False)
        previous_tech_id = booking.assigned_to
        booking.status = "cancelled"

        if extra_row is None or not isinstance(extra_row.data, dict):
            if commit:
                db.commit()
                db.refresh(booking)
            return None

        extra_data = copy.deepcopy(extra_row.data)
        wf = extra_data.get("workflow")
        if not isinstance(wf, dict) or not wf.get("initialized"):
            if commit:
                db.commit()
                db.refresh(booking)
            return None

        now_iso = _utc_now_iso()
        notifications = list(extra_data.get("notifications") or [])
        offers: list[dict[str, Any]] = wf.get("offers", [])
        cancel_reason = reason or "Booking cancelled."

        offered_tech_ids: set[int] = set()
        for offer in offers:
            if offer.get("status") == "offered":
                offer["status"] = "cancelled"
                offer["responded_at"] = now_iso
                offer["response_reason"] = cancel_reason
                offered_tech_ids.add(int(offer["technician_id"]))

        if offers or wf.get("job_offer_status") not in (None, "not_started"):
            wf["job_offer_status"] = "cancelled"
        wf["active_offer_id"] = None
        wf["active_offer_technician_id"] = None
        wf["repair_authorized"] = False
        wf["final_assignment_status"] = "cancelled"
        wf["workflow_status"] = "cancelled"

        prop = db.get(Property, booking.property_id) if booking.property_id is not None else None
        _append_owner_notification(
            db,
            notifications,
            booking=booking,
            property_obj=prop,
            dedup_key=f"booking_cancelled_owner:{booking.id}",
            event_type="booking_cancelled",
            message=f"[{wf.get('tier')}] Booking #{booking.id} was cancelled.",
        )

        notify_tech_ids = set(offered_tech_ids)
        if previous_tech_id is not None:
            notify_tech_ids.add(int(previous_tech_id))
        for tech_id in sorted(notify_tech_ids):
            _, tech_email = _resolve_user_contact(db, tech_id)
            _append_notification(
                notifications,
                booking_id=booking.id,
                dedup_key=f"booking_cancelled_tech:{booking.id}:{tech_id}",
                event_type="booking_cancelled",
                recipient_role="service_provider",
                recipient_user_id=tech_id,
                recipient_destination=tech_email,
                message=f"[{wf.get('tier')}] Booking #{booking.id} was cancelled; offer/assignment closed.",
            )

        extra_data["workflow"] = wf
        extra_data["notifications"] = notifications
        extra_row.data = extra_data
        flag_modified(extra_row, "data")
        _portal_sync_for_booking(
            db, booking, extra_data, wf, property_obj=prop, actor_user=actor
        )
        cxl_outbox_ids: list[int] = []
        _queue_workflow_outbox_event(
            db,
            cxl_outbox_ids,
            event_identifier=f"booking.cancelled:{booking.id}",
            event_key="booking.cancelled",
            category="repair",
            property_id=booking.property_id,
            booking_id=booking.id,
            actor_user_id=actor.id if actor is not None else None,
            payload={
                "tier": wf.get("tier"),
                "technician_ids": sorted(notify_tech_ids),
                "repair_status": "cancelled",
            },
        )
        if commit:
            db.commit()
            db.refresh(booking)
            dispatch_workflow_notification_events_after_commit(db, event_ids=cxl_outbox_ids)
        return _to_workflow_out(booking, wf, notifications)


def _assert_workflow_staff_assignment_preconditions(
    db: Session,
    booking: MaintenanceRequest,
    wf: dict[str, Any],
    provider: User,
) -> None:
    """Reject staff manual assignment if workflow approvals, acceptance, or technician eligibility are incomplete."""
    if booking.status in ("completed", "cancelled") or wf.get("workflow_status") == "cancelled":
        raise HTTPException(
            status_code=409,
            detail=f"Cannot assign booking #{booking.id}: booking is {booking.status}",
        )
    if wf.get("tier") is None:
        raise HTTPException(
            status_code=409,
            detail="AI triage must complete before assigning a workflow booking",
        )

    pro_row = (
        db.query(ProProfile)
        .filter(ProProfile.user_id == provider.id)
        .with_for_update()
        .first()
    )
    pro_data = pro_row.data if pro_row and isinstance(pro_row.data, dict) else {}
    if not provider.is_active or pro_data.get("available", True) is False:
        raise HTTPException(status_code=409, detail="Technician is currently marked unavailable")
    if booking.id in (pro_data.get("declined") or []):
        raise HTTPException(status_code=409, detail="Technician declined this booking")
    skills = get_provider_db_skills(db, provider)
    if not skills or booking.service_type not in skills:
        raise HTTPException(status_code=409, detail="Technician lacks required skill for this booking")

    missing: list[str] = []
    if wf.get("owner_approval_required") and wf.get("owner_approval_status") != "approved":
        missing.append(f"owner_approval={wf.get('owner_approval_status')}")
    if wf.get("tenant_approval_required") and wf.get("tenant_approval_status") != "approved":
        missing.append(f"tenant_approval={wf.get('tenant_approval_status')}")
    if wf.get("technician_acceptance_status") != "accepted":
        missing.append(f"technician_acceptance={wf.get('technician_acceptance_status')}")
    accepted_id = wf.get("accepted_technician_id")
    if accepted_id is None or int(accepted_id) != provider.id:
        missing.append(f"accepted_technician_id={accepted_id}!={provider.id}")

    if missing:
        raise HTTPException(
            status_code=409,
            detail=(
                f"Direct assignment is not authorized for {wf.get('tier')} booking #{booking.id} "
                f"({', '.join(missing)})."
            ),
        )


def assign_workflow_booking_by_staff(
    db: Session,
    booking_id: int,
    provider: User,
) -> MaintenanceRequest:
    """Safely assign a booking under lock, enforcing tier workflow gates when a workflow is active."""
    with _booking_mutex(booking_id):
        booking = _lock_booking_row(db, booking_id)
        if booking is None:
            raise HTTPException(status_code=404, detail="Request not found")

        extra_row = _get_or_create_locked_job_extra_row(db, booking_id, create_if_missing=False)
        extra_data = (
            copy.deepcopy(extra_row.data)
            if extra_row is not None and isinstance(extra_row.data, dict)
            else None
        )
        wf = extra_data.get("workflow") if isinstance(extra_data, dict) else None

        assign_outbox_ids: list[int] = []
        if isinstance(wf, dict) and wf.get("initialized"):
            _assert_workflow_staff_assignment_preconditions(db, booking, wf, provider)
            booking.assigned_to = provider.id
            booking.status = "assigned"
            now_iso = _utc_now_iso()
            for offer in wf.get("offers", []):
                if offer.get("status") == "offered" and int(offer["technician_id"]) != provider.id:
                    offer["status"] = "cancelled"
                    offer["responded_at"] = now_iso
                    offer["response_reason"] = "Superseded by authorized assignment."
            notifications = list(extra_data.get("notifications") or [])
            prop = db.get(Property, booking.property_id) if booking.property_id is not None else None
            evaluate_repair_authorization_and_finalize(
                db, booking, wf, notifications, property_obj=prop
            )
            extra_data["workflow"] = wf
            extra_data["notifications"] = notifications
            extra_row.data = extra_data
            flag_modified(extra_row, "data")
            _portal_sync_for_booking(
                db, booking, extra_data, wf, property_obj=prop, actor_user=provider
            )
            _queue_workflow_outbox_event(
                db,
                assign_outbox_ids,
                event_identifier=f"technician.assigned:{booking.id}:{provider.id}",
                event_key="technician.assigned",
                category="assignment",
                property_id=booking.property_id,
                booking_id=booking.id,
                actor_user_id=provider.id,
                payload={"tier": wf.get("tier"), "technician_id": provider.id},
            )
        else:
            if booking.status in ("completed", "cancelled"):
                raise HTTPException(status_code=400, detail=f"Booking already {booking.status}")
            booking.assigned_to = provider.id
            booking.status = "assigned"

        db.commit()
        db.refresh(booking)
        dispatch_workflow_notification_events_after_commit(db, event_ids=assign_outbox_ids)
        return booking


def validate_staff_status_assigned_transition(
    db: Session,
    booking: MaintenanceRequest,
) -> None:
    """Prevent staff from transitioning a booking to 'assigned' without an assigned/authorized technician."""
    if booking.assigned_to is None:
        raise HTTPException(
            status_code=409,
            detail="Cannot set booking status to 'assigned' when assigned_to is None",
        )
    extra_row = _get_or_create_locked_job_extra_row(db, booking.id, create_if_missing=False)
    if extra_row is None or not isinstance(extra_row.data, dict):
        return
    wf = extra_row.data.get("workflow")
    if not isinstance(wf, dict) or not wf.get("initialized"):
        return
    provider = db.get(User, booking.assigned_to)
    if provider is None or provider.role != Role.service_provider:
        raise HTTPException(status_code=409, detail="Assigned user is not a valid service provider")
    _assert_workflow_staff_assignment_preconditions(db, booking, wf, provider)


def sync_recommendations_with_workflow(
    db: Session,
    booking_id: int,
    storage_payload: dict[str, Any],
    *,
    recommended_items: Sequence[Any] = (),
) -> None:
    """Atomically persist technician_recommendations and synchronize active Tier 2/3 workflow recovery."""
    with _booking_mutex(booking_id):
        booking = _lock_booking_row(db, booking_id)
        if booking is None:
            raise HTTPException(status_code=404, detail="Booking not found")
        if booking.status in ("completed", "cancelled"):
            raise HTTPException(status_code=409, detail=f"Booking is already {booking.status}")

        extra_row = _get_or_create_locked_job_extra_row(db, booking_id, create_if_missing=True)
        assert extra_row is not None
        extra_data = copy.deepcopy(extra_row.data) if isinstance(extra_row.data, dict) else {}
        extra_data["technician_recommendations"] = storage_payload

        rec_outbox_ids: list[int] = []
        wf = extra_data.get("workflow")
        if isinstance(wf, dict) and wf.get("initialized"):
            if wf.get("workflow_status") == "cancelled":
                raise HTTPException(status_code=409, detail="Booking workflow is cancelled")

            wf["recommended_technician_ids"] = [int(item.technician_id) for item in recommended_items]
            # Leave Tier 1 escalation and notification semantics untouched.
            if wf.get("tier") in (TIER_2, TIER_3):
                offers: list[dict[str, Any]] = wf.get("offers", [])
                attempted_ids = {int(o["technician_id"]) for o in offers}
                has_active_offer = any(o.get("status") == "offered" for o in offers)
                tenant_rejected = (
                    wf.get("tenant_approval_required")
                    and wf.get("tenant_approval_status") == "rejected"
                )
                owner_rejected = (
                    wf.get("owner_approval_required")
                    and wf.get("owner_approval_status") == "rejected"
                )

                needs_recovery_offer = (
                    booking.status == "open"
                    and not bool(wf.get("repair_authorized"))
                    and wf.get("technician_acceptance_status") != "accepted"
                    and not has_active_offer
                    and not (tenant_rejected or owner_rejected)
                    and (
                        bool(wf.get("no_technician_available"))
                        or wf.get("job_offer_status") == "no_technician_available"
                    )
                )
                if needs_recovery_offer:
                    notifications = list(extra_data.get("notifications") or [])
                    prop = db.get(Property, booking.property_id) if booking.property_id is not None else None
                    next_item = next(
                        (item for item in recommended_items if int(item.technician_id) not in attempted_ids),
                        None,
                    )
                    if next_item is not None:
                        offer = _create_targeted_offer(
                            db,
                            wf,
                            notifications,
                            booking=booking,
                            technician_id=next_item.technician_id,
                            technician_name=next_item.name,
                        )
                        wf["recommendation_status"] = "generated"
                        wf["no_technician_available"] = False
                        wf["technician_acceptance_status"] = "pending"
                        if offer is not None:
                            _queue_workflow_outbox_event(
                                db,
                                rec_outbox_ids,
                                event_identifier=f"technician.offer_created:{booking.id}:{offer['offer_id']}",
                                event_key="technician.offer_created",
                                category="assignment",
                                property_id=booking.property_id,
                                booking_id=booking.id,
                                payload={
                                    "tier": wf.get("tier"),
                                    "technician_id": next_item.technician_id,
                                    "offer_id": offer["offer_id"],
                                },
                            )
                        if wf.get("tier") == TIER_3:
                            _append_owner_notification(
                                db,
                                notifications,
                                booking=booking,
                                property_obj=prop,
                                dedup_key=f"owner_approval_requested:{booking.id}",
                                event_type="owner_approval_requested",
                                message=(
                                    f"[{TIER_3}] Technician offer {wf['active_offer_id']} created; "
                                    f"owner approval requested for booking #{booking.id}."
                                ),
                            )
                            _queue_workflow_outbox_event(
                                db,
                                rec_outbox_ids,
                                event_identifier=f"management.approval_required:{booking.id}",
                                event_key="management.approval_required",
                                category="approval",
                                property_id=booking.property_id,
                                booking_id=booking.id,
                                payload={"tier": wf.get("tier")},
                            )
                        evaluate_repair_authorization_and_finalize(
                            db, booking, wf, notifications, property_obj=prop
                        )
                        extra_data["notifications"] = notifications

            extra_data["workflow"] = wf
            _portal_sync_for_booking(
                db,
                booking,
                extra_data,
                wf,
                property_obj=(db.get(Property, booking.property_id) if booking.property_id is not None else None),
            )

        extra_row.data = extra_data
        flag_modified(extra_row, "data")
        db.commit()
        dispatch_workflow_notification_events_after_commit(db, event_ids=rec_outbox_ids)


def build_triage_storage_payload(
    triage: ComplaintTriageResult,
    *,
    unit_id: Optional[int],
    property_id: Optional[int],
) -> dict[str, Any]:
    """Serialize AI triage result for persistence inside JobExtra.data['ai_triage']."""
    requires_human_review, ai_validation_status = compute_ai_validation_flags(
        triage.processing_status,
        triage.contradiction_detected,
        triage.uncertainty_detected,
    )
    return {
        "processing_status": triage.processing_status,
        "property_id": property_id,
        "unit_id": unit_id,
        "complaint_analysis": (
            triage.complaint_analysis.model_dump()
            if triage.complaint_analysis is not None
            else None
        ),
        "emergency_assessment": (
            triage.emergency_assessment.model_dump()
            if triage.emergency_assessment is not None
            else None
        ),
        "tier": triage.tier,
        "is_emergency": triage.is_emergency,
        "maintenance_urgency": triage.maintenance_urgency,
        "recommended_response_window": triage.recommended_response_window,
        "emergency_escalation_required": triage.emergency_escalation_required,
        "owner_manager_notification_required": triage.owner_manager_notification_required,
        "technician_response_required": triage.technician_response_required,
        "immediate_safety_guidance": triage.immediate_safety_guidance,
        "recommended_next_step": triage.recommended_next_step,
        "safety_floor_applied": triage.safety_floor_applied,
        "contradiction_detected": triage.contradiction_detected,
        "uncertainty_detected": triage.uncertainty_detected,
        "requires_human_review": requires_human_review,
        "ai_validation_status": ai_validation_status,
        "error": triage.error,
        "triaged_at": _utc_now_iso(),
    }


def find_booking_by_idempotency_key(
    db: Session,
    *,
    user_id: int,
    idempotency_key: Optional[str],
) -> Optional[MaintenanceRequest]:
    """Find an existing booking raised by `user_id` carrying matching `idempotency_key`."""
    cleaned = (idempotency_key or "").strip()
    if not cleaned:
        return None
    recent_bookings = (
        db.query(MaintenanceRequest)
        .filter(MaintenanceRequest.raised_by == user_id)
        .order_by(MaintenanceRequest.id.desc())
        .limit(50)
        .all()
    )
    if not recent_bookings:
        return None
    extras = (
        db.query(JobExtra)
        .filter(JobExtra.booking_id.in_([b.id for b in recent_bookings]))
        .all()
    )
    by_id = {b.id: b for b in recent_bookings}
    for ex in extras:
        if isinstance(ex.data, dict) and ex.data.get("idempotency_key") == cleaned:
            return by_id.get(ex.booking_id)
    return None


def execute_unified_triage_and_workflow(
    db: Session,
    *,
    booking_id: int,
    complaint_text: str,
    resolved_property_id: Optional[int],
    resolved_unit_id: Optional[int],
    category: Optional[str] = None,
    is_retry: bool = False,
    idempotency_key: Optional[str] = None,
    triage_runner: Optional[Callable[[str], ComplaintTriageResult]] = None,
    workflow_initializer: Optional[Callable[..., WorkflowStateOut]] = None,
) -> tuple[MaintenanceRequest, JobExtra, ComplaintTriageResult, WorkflowStateOut, bool]:
    """Shared complaint triage and workflow initialization entrypoint for all complaint routes."""
    if not db.new and not db.dirty and not db.deleted:
        db.rollback()

    # Run AI triage outside DB locks so external LLM latency never holds row locks.
    active_triage_runner = triage_runner or run_complaint_triage
    active_workflow_initializer = workflow_initializer or initialize_tier_workflow_for_booking
    triage = active_triage_runner(complaint_text)

    with _booking_mutex(booking_id):
        locked_booking = _lock_booking_row(db, booking_id)
        if locked_booking is None:
            raise HTTPException(status_code=404, detail="Booking not found")
        if is_retry and locked_booking.status in ("completed", "cancelled"):
            raise HTTPException(status_code=409, detail=f"Booking is already {locked_booking.status}")

        extra_row = _get_or_create_locked_job_extra_row(db, locked_booking.id, create_if_missing=True)
        assert extra_row is not None
        merged_data = copy.deepcopy(extra_row.data) if isinstance(extra_row.data, dict) else {}
        if idempotency_key:
            merged_data["idempotency_key"] = idempotency_key.strip()
        existing_wf = (
            merged_data.get("workflow") if isinstance(merged_data.get("workflow"), dict) else None
        )
        already_completed = (
            isinstance(existing_wf, dict)
            and existing_wf.get("initialized") is True
            and existing_wf.get("processing_status") == "completed"
        )

        if not already_completed:
            if triage.complaint_analysis is not None:
                ai_type = map_ai_to_backend_service_type(triage.complaint_analysis)
                if ai_type != "general":
                    locked_booking.service_type = ai_type
            if (
                triage.tier is not None
                or triage.emergency_assessment is not None
                or triage.complaint_analysis is not None
            ):
                locked_booking.priority = map_ai_severity_to_priority(
                    triage.emergency_assessment,
                    triage.complaint_analysis,
                    tier=triage.tier,
                    maintenance_urgency=triage.maintenance_urgency,
                )
            merged_data["ai_triage"] = build_triage_storage_payload(
                triage,
                unit_id=resolved_unit_id,
                property_id=resolved_property_id,
            )
            extra_row.data = merged_data
            flag_modified(extra_row, "data")

        prop_obj = (
            db.get(Property, resolved_property_id) if resolved_property_id is not None else None
        )
        workflow_out = active_workflow_initializer(
            db,
            locked_booking,
            extra_row,
            property_obj=prop_obj,
            triage=triage,
            is_retry=is_retry,
            unit_id=resolved_unit_id,
            category=category,
        )

        try:
            db.commit()
            db.refresh(locked_booking)
            db.refresh(extra_row)
        except SQLAlchemyError as exc:
            db.rollback()
            logger.error(
                "Failed to persist AI triage results for booking %s: %s",
                locked_booking.id,
                type(exc).__name__,
            )
            raise HTTPException(
                status_code=500,
                detail="Original complaint saved, but failed to persist AI triage results",
            )
        dispatch_workflow_notification_events_after_commit(db)
        return locked_booking, extra_row, triage, workflow_out, already_completed


def assert_repair_start_authorized(db: Session, booking: MaintenanceRequest) -> None:
    """Enforce centralized Tier 1/2/3 normal repair authorization under row lock before in_progress."""
    extra_row = _get_or_create_locked_job_extra_row(db, booking.id, create_if_missing=False)
    if not extra_row or not isinstance(extra_row.data, dict):
        return
    wf = extra_row.data.get("workflow")
    if not isinstance(wf, dict) or not wf.get("initialized"):
        return

    if booking.status in ("cancelled", "completed") or wf.get("workflow_status") == "cancelled":
        raise HTTPException(
            status_code=409,
            detail=f"Repair work is not authorized for {booking.status} booking #{booking.id}.",
        )

    missing: list[str] = []
    if wf.get("owner_approval_required") and wf.get("owner_approval_status") != "approved":
        missing.append(f"owner_approval={wf.get('owner_approval_status')}")
    if wf.get("tenant_approval_required") and wf.get("tenant_approval_status") != "approved":
        missing.append(f"tenant_approval={wf.get('tenant_approval_status')}")
    if wf.get("technician_acceptance_status") != "accepted":
        missing.append(f"technician_acceptance={wf.get('technician_acceptance_status')}")
    if booking.assigned_to is None:
        missing.append("assigned_to=None")
    elif wf.get("accepted_technician_id") != booking.assigned_to:
        missing.append(
            f"accepted_technician_mismatch({wf.get('accepted_technician_id')}!={booking.assigned_to})"
        )
    if not wf.get("repair_authorized"):
        missing.append("repair_authorized=False")

    if not missing:
        return

    tier = wf.get("tier") or "AI workflow"
    detail = (
        f"Repair work is not authorized for {tier} booking #{booking.id} "
        f"({', '.join(missing)})."
    )
    raise HTTPException(status_code=409, detail=detail)
