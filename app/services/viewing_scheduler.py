"""Phase 5 Viewing Scheduler Service: Slots, Availability, Broker/Owner Confirmations & Reminders."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta, timezone, tzinfo
import logging
import re
from typing import Any, Callable, Optional, Sequence
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from fastapi import HTTPException
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.config import settings
from app.models import Property, PropertyStatus, Role, User
from app.owner_manager_deps import lock_property_row
from app.owner_manager_models import (
    BrokerAutomationEvent,
    BrokerAssignment,
    NotificationPreference,
    Owner,
    PropertyEnquiry,
    PropertyListing,
    PropertyViewing,
    UserPortalProfile,
    ViewingCalendarEvent,
    ViewingConfirmation,
    ViewingReminder,
    utc_now,
)
from app.services.broker_auth import (
    BrokerAuthorizationError,
    assert_broker_active_assignment,
    is_broker_actively_assigned,
)
from app.services.marketplace_actor import (
    BrokerAssignmentConflictError,
    assert_marketplace_handler_access,
    resolve_marketplace_handler,
)
from app.services.broker_events import broker_handler_registry, sanitize_broker_error_message
from app.services.calendar_service import (
    CalendarProviderAdapter,
    cancel_viewing_calendar_event,
    resolve_calendar_adapter,
    serialize_calendar_event,
    upsert_viewing_calendar_event,
)
from app.services.notification_service import create_notification
from app.services.notification_channels import (
    is_channel_configured,
    send_viewing_external_reminder,
)

logger = logging.getLogger(__name__)

_DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
_TIME_RE = re.compile(r"^\d{2}:\d{2}$")
_BLOCKING_VIEWING_STATUSES = frozenset(
    {
        "CONFIRMED",
        "AWAITING_BROKER_CONFIRMATION",
        "AWAITING_OWNER_CONFIRMATION",
        "RESCHEDULE_REQUESTED",
    }
)


@dataclass(frozen=True)
class ViewingAvailabilityResult:
    availability_status: str  # AVAILABLE | UNAVAILABLE | NEEDS_CONFIRMATION | AVAILABILITY_UNKNOWN
    slot_available: bool
    reasons: tuple[str, ...]
    conflicting_viewing_ids: tuple[int, ...] = ()


_FALLBACK_FIXED_OFFSETS: dict[str, int] = {
    "utc": 0,
    "etc/utc": 0,
    "gmt": 0,
    "europe/london": 0,
    "asia/riyadh": 180,
    "asia/qatar": 180,
    "asia/bahrain": 180,
    "asia/kuwait": 180,
    "asia/dubai": 240,
    "asia/muscat": 240,
    "asia/kolkata": 330,
    "asia/calcutta": 330,
    "asia/singapore": 480,
    "asia/hong_kong": 480,
    "asia/tokyo": 540,
}


def get_tzinfo(timezone_name: str) -> tzinfo:
    """Resolve IANA timezone via `ZoneInfo`, with stdlib fallback when Windows lacks `tzdata`."""
    clean = timezone_name.strip()
    try:
        return ZoneInfo(clean)
    except ZoneInfoNotFoundError as exc:
        offset_mins = _FALLBACK_FIXED_OFFSETS.get(clean.lower())
        if offset_mins is not None:
            return timezone(timedelta(minutes=offset_mins), name=clean)
        raise HTTPException(422, f"Invalid timezone '{clean}'.") from exc


def resolve_user_timezone(
    db: Session,
    *,
    requested_timezone: Optional[str] = None,
    broker_id: Optional[int] = None,
    owner_id: Optional[int] = None,
) -> str:
    """Resolve and validate IANA timezone (explicit -> broker profile -> owner profile -> Asia/Dubai)."""
    candidate = (requested_timezone or "").strip()
    if not candidate and broker_id is not None:
        prof = db.get(UserPortalProfile, broker_id)
        if prof and prof.timezone:
            candidate = prof.timezone.strip()
    if not candidate and owner_id is not None:
        owner_row = db.get(Owner, owner_id)
        if owner_row and owner_row.timezone:
            candidate = owner_row.timezone.strip()
    if not candidate:
        candidate = "Asia/Dubai"
    get_tzinfo(candidate)
    return candidate


def parse_viewing_slot_to_utc(
    *,
    preferred_date: str,
    preferred_time: str,
    timezone_name: str,
    duration_minutes: int,
    now_utc: Optional[datetime] = None,
) -> tuple[datetime, datetime]:
    """Validate YYYY-MM-DD + HH:MM in target timezone, business hours, and return UTC naive datetimes."""
    clean_date = preferred_date.strip()
    clean_time = preferred_time.strip()
    if not _DATE_RE.match(clean_date):
        raise HTTPException(422, "preferred_date must use YYYY-MM-DD format.")
    if not _TIME_RE.match(clean_time):
        raise HTTPException(422, "preferred_time must use 24-hour HH:MM format.")

    tz = get_tzinfo(timezone_name)

    try:
        local_dt = datetime.strptime(f"{clean_date} {clean_time}", "%Y-%m-%d %H:%M").replace(tzinfo=tz)
    except ValueError as exc:
        raise HTTPException(422, f"Invalid viewing date or time: {exc}") from exc

    dur = max(10, min(int(duration_minutes), 240))
    local_end = local_dt + timedelta(minutes=dur)

    start_hour = int(settings.VIEWING_BUSINESS_START_HOUR)
    end_hour = int(settings.VIEWING_BUSINESS_END_HOUR)
    if local_dt.hour < start_hour or (local_end.hour > end_hour or (local_end.hour == end_hour and local_end.minute > 0)):
        raise HTTPException(
            422,
            f"Viewing slot must fall within business hours ({start_hour:02d}:00–{end_hour:02d}:00 {timezone_name}).",
        )

    start_utc = local_dt.astimezone(timezone.utc).replace(tzinfo=None)
    end_utc = local_end.astimezone(timezone.utc).replace(tzinfo=None)
    ref_now = now_utc or utc_now()
    if start_utc <= ref_now:
        raise HTTPException(422, "Viewing slot cannot be in the past.")

    return start_utc, end_utc


def check_viewing_availability(
    db: Session,
    *,
    property_id: int,
    broker_id: Optional[int],
    start_utc: datetime,
    end_utc: datetime,
    buffer_minutes: int = settings.VIEWING_BOOKING_BUFFER_MINUTES,
    requires_owner_confirmation: bool = True,
    exclude_viewing_id: Optional[int] = None,
    calendar_adapter: Optional[CalendarProviderAdapter] = None,
) -> ViewingAvailabilityResult:
    """Check property availability, active broker assignment (when broker-managed), viewing overlap & calendar conflicts."""
    prop = db.get(Property, property_id)
    if prop is None:
        return ViewingAvailabilityResult(
            availability_status="UNAVAILABLE",
            slot_available=False,
            reasons=("Property record was not found.",),
        )
    if prop.status != PropertyStatus.available:
        return ViewingAvailabilityResult(
            availability_status="UNAVAILABLE",
            slot_available=False,
            reasons=(f"Property status is '{prop.status.value}', not available for viewings.",),
        )
    if broker_id is not None and not is_broker_actively_assigned(db, broker_id, property_id):
        return ViewingAvailabilityResult(
            availability_status="UNAVAILABLE",
            slot_available=False,
            reasons=("Broker does not hold an active assignment on this property.",),
        )

    buf = timedelta(minutes=max(0, int(buffer_minutes)))
    window_start = start_utc - buf
    window_end = end_utc + buf

    q = db.query(PropertyViewing).filter(
        PropertyViewing.property_id == property_id,
        PropertyViewing.status.in_(tuple(_BLOCKING_VIEWING_STATUSES)),
        PropertyViewing.scheduled_start_at.is_not(None),
        PropertyViewing.scheduled_end_at.is_not(None),
        PropertyViewing.scheduled_start_at < window_end,
        PropertyViewing.scheduled_end_at > window_start,
    )
    if exclude_viewing_id is not None:
        q = q.filter(PropertyViewing.id != exclude_viewing_id)
    overlapping_prop = q.all()

    overlapping_broker: list[PropertyViewing] = []
    if broker_id is not None:
        broker_q = db.query(PropertyViewing).filter(
            PropertyViewing.broker_id == broker_id,
            PropertyViewing.status.in_(tuple(_BLOCKING_VIEWING_STATUSES)),
            PropertyViewing.scheduled_start_at.is_not(None),
            PropertyViewing.scheduled_end_at.is_not(None),
            PropertyViewing.scheduled_start_at < window_end,
            PropertyViewing.scheduled_end_at > window_start,
        )
        if exclude_viewing_id is not None:
            broker_q = broker_q.filter(PropertyViewing.id != exclude_viewing_id)
        overlapping_broker = broker_q.all()

    conflict_ids = tuple(sorted({v.id for v in overlapping_prop + overlapping_broker}))
    if conflict_ids:
        return ViewingAvailabilityResult(
            availability_status="UNAVAILABLE",
            slot_available=False,
            reasons=("Requested time overlaps an existing viewing or booking buffer.",),
            conflicting_viewing_ids=conflict_ids,
        )

    adapter = resolve_calendar_adapter(calendar_adapter)
    cal_check = adapter.check_conflicts(
        broker_id=broker_id or 0,
        owner_id=prop.owner_id,
        start_utc=start_utc,
        end_utc=end_utc,
    )
    if cal_check.availability_status == "UNAVAILABLE":
        return ViewingAvailabilityResult(
            availability_status="UNAVAILABLE",
            slot_available=False,
            reasons=cal_check.conflicts or ("External calendar conflict detected.",),
        )
    if cal_check.availability_status == "AVAILABILITY_UNKNOWN":
        return ViewingAvailabilityResult(
            availability_status="AVAILABILITY_UNKNOWN",
            slot_available=False,
            reasons=(cal_check.detail or "External calendar availability is unknown.",),
        )

    if requires_owner_confirmation:
        return ViewingAvailabilityResult(
            availability_status="NEEDS_CONFIRMATION",
            slot_available=True,
            reasons=("Slot is free internally and requires broker and owner confirmation.",),
        )
    return ViewingAvailabilityResult(
        availability_status="AVAILABLE",
        slot_available=True,
        reasons=("Slot is available and free of internal viewing conflicts.",),
    )


def _sync_confirmation_rows(
    db: Session,
    viewing: PropertyViewing,
    *,
    reset_pending: bool = False,
) -> None:
    roles: list[tuple[str, Optional[int]]] = []
    if viewing.handler_role == "broker" and viewing.broker_id is not None:
        roles.append(("broker", viewing.broker_id))
    if (viewing.requires_owner_confirmation or viewing.handler_role == "owner") and viewing.owner_id is not None:
        roles.append(("owner", viewing.owner_id))

    for role_name, user_id in roles:
        row = (
            db.query(ViewingConfirmation)
            .filter(
                ViewingConfirmation.viewing_id == viewing.id,
                ViewingConfirmation.participant_role == role_name,
            )
            .first()
        )
        if row is None:
            row = ViewingConfirmation(
                viewing_id=viewing.id,
                participant_role=role_name,
                participant_user_id=user_id,
                decision="pending",
            )
            db.add(row)
        elif reset_pending:
            row.participant_user_id = user_id
            row.decision = "pending"
            row.responded_at = None
            row.comment = None
            row.updated_at = utc_now()
    db.flush()


def _schedule_confirmed_viewing_reminders(
    db: Session,
    viewing: PropertyViewing,
    *,
    now_utc: Optional[datetime] = None,
) -> list[ViewingReminder]:
    """Schedule idempotent 24h & 2h reminders for broker, owner, and linked client."""
    if viewing.scheduled_start_at is None:
        return []
    now = now_utc or utc_now()

    windows: list[tuple[str, timedelta]] = []
    if settings.VIEWING_REMINDER_24H_ENABLED:
        windows.append(("24h_before", timedelta(hours=24)))
    if settings.VIEWING_REMINDER_2H_ENABLED:
        windows.append(("2h_before", timedelta(hours=2)))
    if not windows:
        return []

    recipients: list[tuple[str, Optional[int]]] = []
    if viewing.broker_id is not None:
        recipients.append(("broker", viewing.broker_id))
    if viewing.owner_id is not None and (viewing.requires_owner_confirmation or viewing.handler_role == "owner"):
        recipients.append(("owner", viewing.owner_id))
    if viewing.client_user_id is not None:
        recipients.append(("client", viewing.client_user_id))

    channel = (settings.NOTIFICATION_PROVIDER or "in_app").strip().lower()
    if channel == "disabled":
        return []

    created: list[ViewingReminder] = []
    for rtype, delta in windows:
        fire_at = viewing.scheduled_start_at - delta
        if fire_at <= now:
            continue
        for role_tag, uid in recipients:
            if uid is None:
                continue
            idem_key = f"vr:{viewing.id}:{rtype}:{role_tag}:{uid}:{viewing.scheduled_start_at.isoformat()}"
            existing = (
                db.query(ViewingReminder)
                .filter(ViewingReminder.idempotency_key == idem_key)
                .first()
            )
            if existing is not None:
                continue
            row = ViewingReminder(
                viewing_id=viewing.id,
                recipient_user_id=uid,
                recipient_role=role_tag,
                reminder_type=rtype,
                channel=channel[:24],
                scheduled_at=fire_at,
                delivery_status="pending",
                attempts=0,
                max_attempts=3,
                next_attempt_at=fire_at,
                idempotency_key=idem_key[:180],
            )
            db.add(row)
            created.append(row)
    db.flush()
    return created


def _cancel_pending_reminders(db: Session, viewing_id: int) -> int:
    rows = (
        db.query(ViewingReminder)
        .filter(
            ViewingReminder.viewing_id == viewing_id,
            ViewingReminder.delivery_status.in_(("pending", "retry_scheduled")),
        )
        .all()
    )
    now = utc_now()
    for r in rows:
        r.delivery_status = "cancelled"
        r.updated_at = now
    db.flush()
    return len(rows)


def create_viewing_request(
    db: Session,
    *,
    broker_user: Optional[User] = None,
    actor_user: Optional[User] = None,
    property_id: int,
    client_reference: Optional[str] = None,
    client_user_id: Optional[int] = None,
    enquiry_id: Optional[int] = None,
    listing_id: Optional[int] = None,
    preferred_date: Optional[str] = None,
    preferred_time: Optional[str] = None,
    alternative_date: Optional[str] = None,
    alternative_time: Optional[str] = None,
    viewing_mode: str = "IN_PERSON",
    timezone_name: Optional[str] = None,
    duration_minutes: Optional[int] = None,
    client_notes: Optional[str] = None,
    requires_owner_confirmation: Optional[bool] = None,
    idempotency_key: Optional[str] = None,
    calendar_adapter: Optional[CalendarProviderAdapter] = None,
) -> PropertyViewing:
    """Create a validated viewing request atomically for either Owner-handled or Broker-handled mode."""
    actor = actor_user or broker_user
    if actor is None:
        raise HTTPException(401, "Authenticated actor is required.")

    if idempotency_key:
        existing = (
            db.query(PropertyViewing)
            .filter(PropertyViewing.idempotency_key == idempotency_key)
            .first()
        )
        if existing is not None:
            if actor.role == Role.broker and existing.broker_id != actor.id:
                raise HTTPException(403, "Idempotency key belongs to another broker.")
            if actor.role == Role.owner and existing.owner_id != actor.id:
                raise HTTPException(403, "Idempotency key belongs to another owner.")
            return existing

    prop, handler_ctx = assert_marketplace_handler_access(
        db,
        actor,
        property_id,
        allow_owner_oversight=False,
    )
    lock_property_row(db, prop.id)

    resolved_listing_id = listing_id
    resolved_client_user_id = client_user_id
    resolved_client_ref = (client_reference or "").strip()

    if enquiry_id is not None:
        enq = db.get(PropertyEnquiry, enquiry_id)
        if enq is None or enq.property_id != prop.id:
            raise HTTPException(404, "Linked enquiry not found for this property.")
        if handler_ctx.handler_role == "broker" and enq.broker_id is not None and enq.broker_id != handler_ctx.broker_id:
            raise HTTPException(403, "Linked enquiry belongs to another broker.")
        resolved_listing_id = resolved_listing_id or enq.listing_id
        resolved_client_user_id = resolved_client_user_id or enq.user_id
        if not resolved_client_ref:
            resolved_client_ref = f"user-{enq.user_id}"

    if resolved_listing_id is not None:
        listing = db.get(PropertyListing, resolved_listing_id)
        if listing is None or listing.property_id != prop.id:
            raise HTTPException(404, "Linked listing not found for this property.")

    if not resolved_client_ref:
        resolved_client_ref = (
            f"user-{resolved_client_user_id}" if resolved_client_user_id else "client-unspecified"
        )

    mode = (viewing_mode or "IN_PERSON").strip().upper()
    if mode not in {"IN_PERSON", "VIRTUAL"}:
        raise HTTPException(422, "viewing_mode must be 'IN_PERSON' or 'VIRTUAL'.")

    tz = resolve_user_timezone(
        db,
        requested_timezone=timezone_name,
        broker_id=handler_ctx.broker_id,
        owner_id=prop.owner_id,
    )
    dur = max(10, min(int(duration_minutes or settings.VIEWING_DEFAULT_DURATION_MINUTES), 240))
    buf = max(0, int(settings.VIEWING_BOOKING_BUFFER_MINUTES))

    if handler_ctx.handler_role == "owner":
        owner_req = True
    else:
        owner_req = (
            bool(requires_owner_confirmation)
            if requires_owner_confirmation is not None
            else bool(prop.owner_id is not None)
        )
        if owner_req and prop.owner_id is None:
            owner_req = False

    start_utc: Optional[datetime] = None
    end_utc: Optional[datetime] = None
    avail_status = "NEEDS_CONFIRMATION"
    initial_status = "REQUESTED"

    if preferred_date and preferred_time:
        start_utc, end_utc = parse_viewing_slot_to_utc(
            preferred_date=preferred_date,
            preferred_time=preferred_time,
            timezone_name=tz,
            duration_minutes=dur,
        )
        avail = check_viewing_availability(
            db,
            property_id=prop.id,
            broker_id=handler_ctx.broker_id,
            start_utc=start_utc,
            end_utc=end_utc,
            buffer_minutes=buf,
            requires_owner_confirmation=owner_req,
            calendar_adapter=calendar_adapter,
        )
        avail_status = avail.availability_status
        if not avail.slot_available and avail.availability_status == "UNAVAILABLE":
            raise HTTPException(409, "; ".join(avail.reasons))
        initial_status = (
            "AWAITING_OWNER_CONFIRMATION"
            if handler_ctx.handler_role == "owner"
            else "AWAITING_BROKER_CONFIRMATION"
        )
    elif (preferred_date and not preferred_time) or (preferred_time and not preferred_date):
        raise HTTPException(422, "Both preferred_date and preferred_time are required when proposing a slot.")

    if alternative_date and alternative_time:
        parse_viewing_slot_to_utc(
            preferred_date=alternative_date,
            preferred_time=alternative_time,
            timezone_name=tz,
            duration_minutes=dur,
        )

    viewing = PropertyViewing(
        property_id=prop.id,
        listing_id=resolved_listing_id,
        enquiry_id=enquiry_id,
        owner_id=prop.owner_id,
        broker_id=handler_ctx.broker_id,
        handler_role=handler_ctx.handler_role,
        client_user_id=resolved_client_user_id,
        client_reference=resolved_client_ref[:120],
        viewing_mode=mode,
        timezone_name=tz,
        preferred_date_str=preferred_date,
        preferred_time_str=preferred_time,
        alternative_date_str=alternative_date,
        alternative_time_str=alternative_time,
        scheduled_start_at=start_utc,
        scheduled_end_at=end_utc,
        duration_minutes=dur,
        buffer_minutes=buf,
        client_notes=client_notes.strip()[:1000] if client_notes else None,
        status=initial_status,
        availability_status=avail_status,
        requires_owner_confirmation=owner_req,
        idempotency_key=idempotency_key[:160] if idempotency_key else None,
    )
    db.add(viewing)
    db.flush()

    _sync_confirmation_rows(db, viewing, reset_pending=True)

    notify_uid = handler_ctx.broker_id if handler_ctx.handler_role == "broker" else prop.owner_id
    if notify_uid is not None:
        create_notification(
            db,
            user_id=notify_uid,
            title=f"Viewing request for {prop.title}",
            message=f"Viewing #{viewing.id} ({viewing.status}) requires your confirmation.",
            notif_type="info",
            category="assignment",
            event_key="viewing.requested",
            event_identifier=f"viewing:{viewing.id}:requested:{handler_ctx.handler_role}:{notify_uid}",
            property_id=prop.id,
            entity_type="viewing",
            entity_id=viewing.id,
        )
    db.commit()
    db.refresh(viewing)
    return viewing


def confirm_viewing(
    db: Session,
    *,
    viewing_id: int,
    actor_user: User,
    comment: Optional[str] = None,
    calendar_adapter: Optional[CalendarProviderAdapter] = None,
) -> PropertyViewing:
    """Record Broker or Owner confirmation; transitions to CONFIRMED only once all required approvals pass."""
    viewing = db.get(PropertyViewing, viewing_id)
    if viewing is None:
        raise HTTPException(404, "Viewing request not found.")

    lock_property_row(db, viewing.property_id)
    db.refresh(viewing)

    if viewing.status in {"CANCELLED", "COMPLETED", "FAILED", "NO_SHOW"}:
        raise HTTPException(409, f"Cannot confirm viewing in status '{viewing.status}'.")
    if viewing.scheduled_start_at is None or viewing.scheduled_end_at is None:
        raise HTTPException(422, "Preferred date and time must be set before confirming a viewing.")

    now = utc_now()
    ctx = resolve_marketplace_handler(db, viewing.property_id)

    if actor_user.role == Role.broker:
        assert_broker_active_assignment(db, actor_user.id, viewing.property_id)
        if ctx.handler_role != "broker" or ctx.broker_id != actor_user.id or viewing.broker_id != actor_user.id:
            raise HTTPException(403, "Only the active assigned broker can confirm this viewing.")

        avail = check_viewing_availability(
            db,
            property_id=viewing.property_id,
            broker_id=viewing.broker_id,
            start_utc=viewing.scheduled_start_at,
            end_utc=viewing.scheduled_end_at,
            buffer_minutes=viewing.buffer_minutes,
            requires_owner_confirmation=viewing.requires_owner_confirmation,
            exclude_viewing_id=viewing.id,
            calendar_adapter=calendar_adapter,
        )
        if avail.conflicting_viewing_ids or avail.availability_status == "UNAVAILABLE":
            raise HTTPException(409, "; ".join(avail.reasons))

        b_conf = (
            db.query(ViewingConfirmation)
            .filter_by(viewing_id=viewing.id, participant_role="broker")
            .first()
        )
        if b_conf is None:
            b_conf = ViewingConfirmation(
                viewing_id=viewing.id,
                participant_role="broker",
                participant_user_id=actor_user.id,
            )
            db.add(b_conf)
        b_conf.decision = "confirmed"
        b_conf.comment = comment[:500] if comment else None
        b_conf.responded_at = now
        viewing.broker_confirmed_at = now

        if viewing.requires_owner_confirmation:
            viewing.status = "AWAITING_OWNER_CONFIRMATION"
            viewing.availability_status = "NEEDS_CONFIRMATION"
            if viewing.owner_id is not None:
                prop = db.get(Property, viewing.property_id)
                create_notification(
                    db,
                    user_id=viewing.owner_id,
                    title=f"Owner confirmation needed: {prop.title if prop else 'Property'}",
                    message=f"Broker approved viewing #{viewing.id} on {viewing.preferred_date_str} {viewing.preferred_time_str}. Please confirm.",
                    notif_type="info",
                    category="approval",
                    event_key="viewing.awaiting_owner",
                    event_identifier=f"viewing:{viewing.id}:await_owner:{viewing.scheduled_start_at.isoformat()}",
                    property_id=viewing.property_id,
                    entity_type="viewing",
                    entity_id=viewing.id,
                )
            db.commit()
            db.refresh(viewing)
            return viewing

    elif actor_user.role == Role.owner:
        if viewing.owner_id != actor_user.id:
            raise HTTPException(403, "Only the property owner can perform owner confirmation.")
        is_owner_direct = ctx.handler_role == "owner" and viewing.handler_role == "owner"
        if not is_owner_direct:
            if not viewing.requires_owner_confirmation:
                raise HTTPException(409, "Owner confirmation is not required for this viewing.")
            if viewing.broker_confirmed_at is None and viewing.status == "AWAITING_BROKER_CONFIRMATION":
                raise HTTPException(409, "Broker must confirm availability before owner approval.")

        o_conf = (
            db.query(ViewingConfirmation)
            .filter_by(viewing_id=viewing.id, participant_role="owner")
            .first()
        )
        if o_conf is None:
            o_conf = ViewingConfirmation(
                viewing_id=viewing.id,
                participant_role="owner",
                participant_user_id=actor_user.id,
            )
            db.add(o_conf)
        o_conf.decision = "confirmed"
        o_conf.comment = comment[:500] if comment else None
        o_conf.responded_at = now
        viewing.owner_confirmed_at = now
    else:
        raise HTTPException(403, "Only assigned Broker or Property Owner can confirm viewings.")

    # Re-check overlap strictly against other slots before final CONFIRMED commit
    avail = check_viewing_availability(
        db,
        property_id=viewing.property_id,
        broker_id=viewing.broker_id,
        start_utc=viewing.scheduled_start_at,
        end_utc=viewing.scheduled_end_at,
        buffer_minutes=viewing.buffer_minutes,
        requires_owner_confirmation=False,
        exclude_viewing_id=viewing.id,
        calendar_adapter=calendar_adapter,
    )
    if avail.conflicting_viewing_ids or avail.availability_status == "UNAVAILABLE":
        raise HTTPException(409, "; ".join(avail.reasons))

    viewing.status = "CONFIRMED"
    viewing.availability_status = avail.availability_status if avail.availability_status != "NEEDS_CONFIRMATION" else "AVAILABLE"
    viewing.confirmed_by_user_id = actor_user.id
    viewing.updated_at = now

    if viewing.enquiry_id is not None:
        enq = db.get(PropertyEnquiry, viewing.enquiry_id)
        if enq is not None and enq.status == "new":
            enq.status = "scheduled"

    prop = db.get(Property, viewing.property_id)
    upsert_viewing_calendar_event(
        db,
        viewing,
        event_title=f"Viewing: {prop.title if prop else f'Property #{viewing.property_id}'}",
        calendar_adapter=calendar_adapter,
    )
    _schedule_confirmed_viewing_reminders(db, viewing, now_utc=now)

    # Notify Broker, Owner, and Client (when user account linked)
    for recipient_uid, role_tag in (
        (viewing.broker_id, "broker"),
        (viewing.owner_id, "owner"),
        (viewing.client_user_id, "client"),
    ):
        if recipient_uid is None:
            continue
        create_notification(
            db,
            user_id=recipient_uid,
            title=f"Viewing confirmed: {prop.title if prop else 'Property'}",
            message=f"Viewing #{viewing.id} confirmed for {viewing.preferred_date_str} {viewing.preferred_time_str} ({viewing.timezone_name}).",
            notif_type="success",
            category="assignment",
            event_key="viewing.confirmed",
            event_identifier=f"viewing:{viewing.id}:confirmed:{role_tag}:{recipient_uid}:{viewing.scheduled_start_at.isoformat()}",
            property_id=viewing.property_id,
            entity_type="viewing",
            entity_id=viewing.id,
        )

    db.commit()
    db.refresh(viewing)
    return viewing


def reject_viewing(
    db: Session,
    *,
    viewing_id: int,
    actor_user: User,
    reason: str,
    calendar_adapter: Optional[CalendarProviderAdapter] = None,
) -> PropertyViewing:
    viewing = db.get(PropertyViewing, viewing_id)
    if viewing is None:
        raise HTTPException(404, "Viewing request not found.")

    ctx = resolve_marketplace_handler(db, viewing.property_id)
    if actor_user.role == Role.broker:
        assert_broker_active_assignment(db, actor_user.id, viewing.property_id)
        if ctx.handler_role != "broker" or viewing.broker_id != actor_user.id:
            raise HTTPException(403, "Not authorized for this viewing.")
        role_name = "broker"
    elif actor_user.role == Role.owner:
        if viewing.owner_id != actor_user.id:
            raise HTTPException(403, "Only property owner can reject owner confirmation.")
        role_name = "owner"
    else:
        raise HTTPException(403, "Only assigned Broker or Property Owner can reject a viewing.")

    now = utc_now()
    conf = (
        db.query(ViewingConfirmation)
        .filter_by(viewing_id=viewing.id, participant_role=role_name)
        .first()
    )
    if conf is not None:
        conf.decision = "rejected"
        conf.comment = reason[:500]
        conf.responded_at = now

    viewing.status = "CANCELLED"
    viewing.rejection_reason = reason[:500]
    viewing.updated_at = now
    _cancel_pending_reminders(db, viewing.id)
    cancel_viewing_calendar_event(db, viewing.id, calendar_adapter=calendar_adapter)

    notify_uid = (
        viewing.broker_id
        if (role_name == "owner" and viewing.broker_id is not None)
        else (viewing.owner_id or viewing.broker_id)
    )
    if notify_uid is not None:
        create_notification(
            db,
            user_id=notify_uid,
            title=f"Viewing #{viewing.id} declined",
            message=f"Viewing request #{viewing.id} was declined by {role_name}.",
            notif_type="warning",
            category="assignment",
            event_key="viewing.rejected",
            event_identifier=f"viewing:{viewing.id}:rejected:{role_name}",
            property_id=viewing.property_id,
            entity_type="viewing",
            entity_id=viewing.id,
        )
    db.commit()
    db.refresh(viewing)
    return viewing


def cancel_viewing(
    db: Session,
    *,
    viewing_id: int,
    broker_user: Optional[User] = None,
    actor_user: Optional[User] = None,
    reason: str,
    calendar_adapter: Optional[CalendarProviderAdapter] = None,
) -> PropertyViewing:
    actor = actor_user or broker_user
    if actor is None:
        raise HTTPException(401, "Authenticated actor is required.")
    viewing = db.get(PropertyViewing, viewing_id)
    if viewing is None:
        raise HTTPException(404, "Viewing not found.")
    _, ctx = assert_marketplace_handler_access(
        db, actor, viewing.property_id, allow_owner_oversight=False
    )
    if ctx.handler_role == "broker" and viewing.broker_id != ctx.broker_id:
        raise HTTPException(403, "Not authorized for this viewing.")
    if viewing.status == "CANCELLED":
        return viewing

    now = utc_now()
    viewing.status = "CANCELLED"
    viewing.cancellation_reason = reason[:500]
    viewing.updated_at = now
    _cancel_pending_reminders(db, viewing.id)
    cancel_viewing_calendar_event(db, viewing.id, calendar_adapter=calendar_adapter)

    if viewing.owner_id and ctx.handler_role == "broker":
        create_notification(
            db,
            user_id=viewing.owner_id,
            title=f"Viewing #{viewing.id} cancelled",
            message=f"Viewing #{viewing.id} was cancelled by the assigned broker.",
            notif_type="info",
            category="assignment",
            event_key="viewing.cancelled",
            event_identifier=f"viewing:{viewing.id}:cancelled:owner:{viewing.owner_id}",
            property_id=viewing.property_id,
            entity_type="viewing",
            entity_id=viewing.id,
        )
    db.commit()
    db.refresh(viewing)
    return viewing


def reschedule_viewing(
    db: Session,
    *,
    viewing_id: int,
    broker_user: Optional[User] = None,
    actor_user: Optional[User] = None,
    preferred_date: str,
    preferred_time: str,
    timezone_name: Optional[str] = None,
    reason: Optional[str] = None,
    calendar_adapter: Optional[CalendarProviderAdapter] = None,
) -> PropertyViewing:
    actor = actor_user or broker_user
    if actor is None:
        raise HTTPException(401, "Authenticated actor is required.")
    viewing = db.get(PropertyViewing, viewing_id)
    if viewing is None:
        raise HTTPException(404, "Viewing not found.")
    _, ctx = assert_marketplace_handler_access(
        db, actor, viewing.property_id, allow_owner_oversight=False
    )
    if ctx.handler_role == "broker" and viewing.broker_id != ctx.broker_id:
        raise HTTPException(403, "Not authorized for this viewing.")
    if viewing.status in {"CANCELLED", "COMPLETED"}:
        raise HTTPException(409, f"Cannot reschedule viewing in status '{viewing.status}'.")

    lock_property_row(db, viewing.property_id)
    tz = resolve_user_timezone(
        db,
        requested_timezone=timezone_name or viewing.timezone_name,
        broker_id=ctx.broker_id,
        owner_id=viewing.owner_id,
    )
    start_utc, end_utc = parse_viewing_slot_to_utc(
        preferred_date=preferred_date,
        preferred_time=preferred_time,
        timezone_name=tz,
        duration_minutes=viewing.duration_minutes,
    )
    avail = check_viewing_availability(
        db,
        property_id=viewing.property_id,
        broker_id=ctx.broker_id,
        start_utc=start_utc,
        end_utc=end_utc,
        buffer_minutes=viewing.buffer_minutes,
        requires_owner_confirmation=viewing.requires_owner_confirmation,
        exclude_viewing_id=viewing.id,
        calendar_adapter=calendar_adapter,
    )
    if not avail.slot_available and avail.availability_status == "UNAVAILABLE":
        raise HTTPException(409, "; ".join(avail.reasons))

    now = utc_now()
    viewing.handler_role = ctx.handler_role
    viewing.broker_id = ctx.broker_id
    viewing.timezone_name = tz
    viewing.preferred_date_str = preferred_date
    viewing.preferred_time_str = preferred_time
    viewing.scheduled_start_at = start_utc
    viewing.scheduled_end_at = end_utc
    viewing.broker_confirmed_at = None
    viewing.owner_confirmed_at = None
    viewing.confirmed_by_user_id = None
    viewing.status = (
        "AWAITING_OWNER_CONFIRMATION"
        if ctx.handler_role == "owner"
        else "AWAITING_BROKER_CONFIRMATION"
    )
    viewing.availability_status = avail.availability_status
    if reason:
        viewing.client_notes = f"{viewing.client_notes or ''} | Reschedule: {reason}".strip(" |")
    viewing.updated_at = now

    _cancel_pending_reminders(db, viewing.id)
    _sync_confirmation_rows(db, viewing, reset_pending=True)
    db.commit()
    db.refresh(viewing)
    return viewing


def serialize_viewing(db: Session, viewing: PropertyViewing) -> dict[str, Any]:
    confs = (
        db.query(ViewingConfirmation)
        .filter(ViewingConfirmation.viewing_id == viewing.id)
        .all()
    )
    cal = (
        db.query(ViewingCalendarEvent)
        .filter(ViewingCalendarEvent.viewing_id == viewing.id)
        .first()
    )
    rems = (
        db.query(ViewingReminder)
        .filter(ViewingReminder.viewing_id == viewing.id)
        .order_by(ViewingReminder.scheduled_at.asc())
        .all()
    )
    return {
        "id": viewing.id,
        "property_id": viewing.property_id,
        "listing_id": viewing.listing_id,
        "enquiry_id": viewing.enquiry_id,
        "owner_id": viewing.owner_id,
        "broker_id": viewing.broker_id,
        "handler_role": viewing.handler_role,
        "client_reference": viewing.client_reference,
        "viewing_mode": viewing.viewing_mode,
        "timezone_name": viewing.timezone_name,
        "preferred_date": viewing.preferred_date_str,
        "preferred_time": viewing.preferred_time_str,
        "alternative_date": viewing.alternative_date_str,
        "alternative_time": viewing.alternative_time_str,
        "scheduled_start_at": viewing.scheduled_start_at.isoformat() if viewing.scheduled_start_at else None,
        "scheduled_end_at": viewing.scheduled_end_at.isoformat() if viewing.scheduled_end_at else None,
        "duration_minutes": viewing.duration_minutes,
        "buffer_minutes": viewing.buffer_minutes,
        "status": viewing.status,
        "availability_status": viewing.availability_status,
        "requires_owner_confirmation": viewing.requires_owner_confirmation,
        "rejection_reason": viewing.rejection_reason,
        "cancellation_reason": viewing.cancellation_reason,
        "confirmations": [
            {
                "role": c.participant_role,
                "participant_user_id": c.participant_user_id,
                "decision": c.decision,
                "comment": c.comment,
                "responded_at": c.responded_at.isoformat() if c.responded_at else None,
            }
            for c in confs
        ],
        "calendar": serialize_calendar_event(cal, viewing_id=viewing.id),
        "reminders": [
            {
                "id": r.id,
                "recipient_role": r.recipient_role,
                "reminder_type": r.reminder_type,
                "channel": r.channel,
                "scheduled_at": r.scheduled_at.isoformat() if r.scheduled_at else None,
                "delivery_status": r.delivery_status,
                "attempts": r.attempts,
                "failure_reason": r.failure_reason,
            }
            for r in rems
        ],
        "created_at": viewing.created_at.isoformat() if viewing.created_at else None,
        "updated_at": viewing.updated_at.isoformat() if viewing.updated_at else None,
    }


def process_due_viewing_reminders(
    db: Session,
    *,
    external_sender: Optional[Callable[[ViewingReminder, PropertyViewing], bool]] = None,
    limit: int = 50,
) -> dict[str, int]:
    """Deliver due viewing reminders reliably with bounded exponential retries."""
    now = utc_now()
    due_rows = (
        db.query(ViewingReminder)
        .filter(
            ViewingReminder.delivery_status.in_(("pending", "retry_scheduled")),
            (ViewingReminder.next_attempt_at.is_(None) | (ViewingReminder.next_attempt_at <= now)),
        )
        .order_by(ViewingReminder.scheduled_at.asc())
        .limit(limit)
        .all()
    )
    stats = {"delivered": 0, "retry_scheduled": 0, "failed": 0, "cancelled": 0}
    for rem in due_rows:
        viewing = db.get(PropertyViewing, rem.viewing_id)
        if viewing is None or viewing.status != "CONFIRMED":
            rem.delivery_status = "cancelled"
            rem.updated_at = now
            stats["cancelled"] += 1
            continue

        # Respect user NotificationPreference
        if rem.recipient_user_id is not None:
            prefs = db.get(NotificationPreference, rem.recipient_user_id)
            if prefs is not None and rem.channel == "in_app" and not prefs.in_app_enabled:
                rem.delivery_status = "cancelled"
                rem.failure_reason = "In-app notifications disabled by user preferences."
                rem.updated_at = now
                stats["cancelled"] += 1
                continue

        rem.attempts = int(rem.attempts or 0) + 1
        rem.last_attempted_at = now
        try:
            delivered_ok = False
            fail_reason: Optional[str] = None
            if rem.channel == "in_app":
                prop = db.get(Property, viewing.property_id)
                create_notification(
                    db,
                    user_id=rem.recipient_user_id,  # type: ignore[arg-type]
                    title=f"Upcoming Viewing ({rem.reminder_type.replace('_', ' ')})",
                    message=f"Reminder: viewing #{viewing.id} at {prop.title if prop else 'property'} scheduled for {viewing.preferred_date_str} {viewing.preferred_time_str}.",
                    notif_type="info",
                    category="assignment",
                    event_key="viewing.reminder.due",
                    event_identifier=f"vr_notif:{rem.idempotency_key}",
                    property_id=viewing.property_id,
                    entity_type="viewing",
                    entity_id=viewing.id,
                )
                delivered_ok = True
            elif external_sender is not None:
                delivered_ok = bool(external_sender(rem, viewing))
                if not delivered_ok:
                    fail_reason = "Notification provider rejected or did not confirm delivery."
            elif is_channel_configured(rem.channel):
                res = send_viewing_external_reminder(db, rem, viewing)
                delivered_ok = res.delivered
                if not delivered_ok:
                    fail_reason = res.error or "External notification delivery failed."
            else:
                fail_reason = (
                    f"Notification channel '{rem.channel}' provider is not configured; reminder cannot be marked delivered."
                )

            if delivered_ok:
                rem.delivery_status = "delivered"
                rem.delivered_at = now
                rem.failure_reason = None
                rem.updated_at = now
                stats["delivered"] += 1
            else:
                raise RuntimeError(fail_reason or "Delivery unconfirmed.")
        except Exception as exc:
            err = sanitize_broker_error_message(str(exc))
            rem.failure_reason = err
            if rem.attempts >= rem.max_attempts:
                rem.delivery_status = "failed"
                stats["failed"] += 1
            else:
                rem.delivery_status = "retry_scheduled"
                rem.next_attempt_at = now + timedelta(minutes=5 * (2 ** max(rem.attempts - 1, 0)))
                stats["retry_scheduled"] += 1
            rem.updated_at = now
    db.commit()
    return stats


def handle_viewing_requested_event(
    db: Session,
    event: BrokerAutomationEvent,
) -> dict[str, Any]:
    """Unified Automation Handler registered for `viewing.requested` (Owner-handled or Broker-handled)."""
    if event.property_id is None:
        raise BrokerAuthorizationError("viewing.requested event requires resolved property_id.")

    ctx = resolve_marketplace_handler(db, event.property_id, raise_http_on_missing=False)
    handler_uid = ctx.handler_user_id
    if handler_uid is None:
        raise BrokerAuthorizationError("No authorized Owner or Broker handler resolved for property.")
    handler_user = db.get(User, handler_uid)
    if handler_user is None:
        raise BrokerAuthorizationError("Resolved handler user does not exist.")

    payload = dict(event.payload_json or {})
    viewing_id = payload.get("viewing_id")
    viewing: Optional[PropertyViewing] = (
        db.get(PropertyViewing, int(viewing_id)) if viewing_id is not None else None
    )

    if viewing is None:
        viewing = (
            db.query(PropertyViewing)
            .filter(PropertyViewing.idempotency_key == event.idempotency_key)
            .first()
        )

    if viewing is None:
        p_date = payload.get("preferred_date")
        p_time = payload.get("preferred_time")
        if p_date and not p_time:
            start_h = max(0, min(23, int(settings.VIEWING_BUSINESS_START_HOUR)))
            p_time = f"{start_h:02d}:00"
        viewing = create_viewing_request(
            db,
            actor_user=handler_user,
            property_id=event.property_id,
            client_reference=payload.get("client_reference"),
            client_user_id=payload.get("client_user_id"),
            enquiry_id=event.enquiry_id or payload.get("enquiry_id"),
            listing_id=event.listing_id or payload.get("listing_id"),
            preferred_date=p_date,
            preferred_time=p_time,
            alternative_date=payload.get("alternative_date"),
            alternative_time=payload.get("alternative_time"),
            viewing_mode=payload.get("viewing_mode", "IN_PERSON"),
            timezone_name=payload.get("timezone_name"),
            client_notes=payload.get("client_notes"),
            requires_owner_confirmation=payload.get("requires_owner_confirmation"),
            idempotency_key=event.idempotency_key,
        )
    else:
        if viewing.scheduled_start_at and viewing.scheduled_end_at:
            avail = check_viewing_availability(
                db,
                property_id=viewing.property_id,
                broker_id=ctx.broker_id,
                start_utc=viewing.scheduled_start_at,
                end_utc=viewing.scheduled_end_at,
                buffer_minutes=viewing.buffer_minutes,
                requires_owner_confirmation=viewing.requires_owner_confirmation,
                exclude_viewing_id=viewing.id,
            )
            viewing.availability_status = avail.availability_status
        _sync_confirmation_rows(db, viewing)
        db.flush()

    return {
        "viewing_id": viewing.id,
        "handler_role": viewing.handler_role,
        "viewing_status": viewing.status,
        "availability_status": viewing.availability_status,
        "requires_owner_confirmation": viewing.requires_owner_confirmation,
    }


broker_handler_registry.register(
    "viewing.requested",
    "viewing_scheduler.handle_viewing_requested",
    handle_viewing_requested_event,
    replace=True,
)
