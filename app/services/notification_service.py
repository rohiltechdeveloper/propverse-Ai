"""Centralized, event-driven, role-based notification service and durable outbox processor.

Enforces:
- Property management authority (Type A: Owner | Type B: active assigned Manager).
- Tier-based recipient and actionability rules (Tier 1 immediate, Tier 2 informational-only
  management updates, Tier 3 authority-aware approval requests).
- Per-recipient event_identifier deduplication backed by database unique constraint.
- Durable outbox persistence + bounded retry processing outside workflow row locks.
- Privacy-safe titles, messages, and metadata without leaking PII, tokens, or private notes.
"""

from __future__ import annotations

import copy
from dataclasses import dataclass
from datetime import timedelta
import logging
import math
from typing import Any, Dict, Iterable, List, Optional, Sequence

from fastapi import HTTPException
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.models import (
    MaintenanceRequest,
    ManagementAuthority,
    Property,
    Role,
    User,
)
from app.owner_manager_models import (
    ManagerAssignment,
    Notification,
    NotificationOutbox,
    utc_now,
)

logger = logging.getLogger(__name__)

VALID_NOTIFICATION_CATEGORIES = frozenset(
    {"complaint", "emergency", "approval", "assignment", "repair", "verification", "system"}
)
VALID_NOTIFICATION_TYPES = frozenset({"critical", "warning", "info", "success"})

_FORBIDDEN_METADATA_KEYS = frozenset(
    {
        "password",
        "password_hash",
        "token",
        "access_token",
        "jwt",
        "secret",
        "otp",
        "email",
        "phone",
        "prompt",
        "internal_prompt",
        "private_comment",
        "decision_comment",
        "note",
        "approval_note",
    }
)


def normalize_category(category: Optional[str]) -> str:
    cleaned = (category or "system").strip().lower()
    if cleaned in VALID_NOTIFICATION_CATEGORIES:
        return cleaned
    return "system"


def normalize_notif_type(notif_type: Optional[str]) -> str:
    cleaned = (notif_type or "info").strip().lower()
    if cleaned in VALID_NOTIFICATION_TYPES:
        return cleaned
    return "info"


def sanitize_notification_metadata(raw: Optional[Dict[str, Any]]) -> Dict[str, Any]:
    """Strip sensitive keys and retain only safe scalar/ID workflow references."""
    if not isinstance(raw, dict):
        return {}
    clean: Dict[str, Any] = {}
    for k, v in raw.items():
        key = str(k).strip()
        if not key or key.lower() in _FORBIDDEN_METADATA_KEYS:
            continue
        if isinstance(v, (str, int, float, bool)) or v is None:
            clean[key] = v
        elif isinstance(v, list):
            clean[key] = [x for x in v if isinstance(x, (str, int, float, bool))][:20]
    return clean


def serialize_notification(n: Notification) -> Dict[str, Any]:
    """Serialize SQL Notification row preserving legacy portal keys and additive Step 3 fields."""
    return {
        "id": n.id,
        "title": n.title,
        "message": n.message,
        "type": n.type,
        "category": n.category or "system",
        "event_key": n.event_key,
        "event_identifier": n.event_identifier,
        "property_id": n.property_id,
        "booking_id": n.booking_id,
        "entity_type": n.entity_type,
        "entity_id": n.entity_id,
        "metadata": copy.deepcopy(n.metadata_json) if isinstance(n.metadata_json, dict) else {},
        "read": bool(n.is_read),
        "read_at": n.read_at,
        "created_at": n.created_at,
    }


def create_notification(
    db: Session,
    *,
    user_id: int,
    title: str,
    message: str,
    notif_type: str = "info",
    category: str = "system",
    event_key: Optional[str] = None,
    event_identifier: Optional[str] = None,
    property_id: Optional[int] = None,
    booking_id: Optional[int] = None,
    entity_type: Optional[str] = None,
    entity_id: Optional[Any] = None,
    metadata: Optional[Dict[str, Any]] = None,
    outbox_event_id: Optional[int] = None,
) -> Notification:
    """Create a notification record idempotently using `(user_id, event_identifier)` when set."""
    clean_event_id = (event_identifier or "").strip()[:128] or None
    safe_meta = sanitize_notification_metadata(metadata) if metadata is not None else None
    notif = Notification(
        user_id=user_id,
        property_id=property_id,
        booking_id=booking_id,
        title=title[:200],
        message=message,
        type=normalize_notif_type(notif_type),
        category=normalize_category(category),
        event_key=event_key[:60] if event_key else None,
        event_identifier=clean_event_id,
        entity_type=entity_type[:40] if entity_type else None,
        entity_id=str(entity_id)[:64] if entity_id is not None else None,
        metadata_json=safe_meta,
        outbox_event_id=outbox_event_id,
        is_read=False,
        created_at=utc_now(),
    )

    if clean_event_id is None:
        db.add(notif)
        return notif

    existing = (
        db.query(Notification)
        .filter(
            Notification.user_id == user_id,
            Notification.event_identifier == clean_event_id,
        )
        .first()
    )
    if existing is not None:
        return existing

    try:
        with db.begin_nested():
            db.add(notif)
            db.flush()
        return notif
    except IntegrityError:
        existing_after_race = (
            db.query(Notification)
            .filter(
                Notification.user_id == user_id,
                Notification.event_identifier == clean_event_id,
            )
            .first()
        )
        if existing_after_race is not None:
            return existing_after_race
        raise


def create_notifications(
    db: Session,
    items: Sequence[Dict[str, Any]],
) -> List[Notification]:
    """Create multiple notification records through centralized deduplicated persistence."""
    created: List[Notification] = []
    for item in items:
        created.append(create_notification(db, **item))
    return created


def get_user_notifications(
    db: Session,
    user_id: int,
    *,
    unread_only: bool = False,
    notif_type: Optional[str] = None,
    category: Optional[str] = None,
    page: int = 1,
    page_size: int = 20,
) -> Dict[str, Any]:
    """Retrieve paginated notifications strictly scoped to `user_id`."""
    safe_page = max(1, int(page))
    safe_size = max(1, min(100, int(page_size)))

    q = db.query(Notification).filter(Notification.user_id == user_id)
    if unread_only:
        q = q.filter(Notification.is_read.is_(False))
    if notif_type:
        q = q.filter(Notification.type == notif_type.strip())
    if category:
        q = q.filter(Notification.category == normalize_category(category))

    total_items = q.count()
    total_pages = max(1, math.ceil(total_items / safe_size)) if total_items else 1
    rows = (
        q.order_by(Notification.created_at.desc(), Notification.id.desc())
        .offset((safe_page - 1) * safe_size)
        .limit(safe_size)
        .all()
    )
    return {
        "items": [serialize_notification(n) for n in rows],
        "pagination": {
            "page": safe_page,
            "page_size": safe_size,
            "total_items": total_items,
            "total_pages": total_pages,
        },
    }


def get_unread_notification_count(db: Session, user_id: int) -> int:
    """Return unread notification count strictly scoped to `user_id`."""
    return (
        db.query(Notification.id)
        .filter(Notification.user_id == user_id, Notification.is_read.is_(False))
        .count()
    )


def mark_notification_read(
    db: Session,
    notification_id: int,
    user_id: int,
) -> Notification:
    """Mark one notification read after verifying strict ownership (`user_id`)."""
    notif = db.get(Notification, notification_id)
    if notif is None or notif.user_id != user_id:
        raise HTTPException(404, "Notification not found")
    if not notif.is_read:
        notif.is_read = True
        notif.read_at = utc_now()
        db.commit()
        db.refresh(notif)
    return notif


def mark_all_notifications_read(db: Session, user_id: int) -> int:
    """Mark all unread notifications belonging to `user_id` as read."""
    now = utc_now()
    rows = (
        db.query(Notification)
        .filter(Notification.user_id == user_id, Notification.is_read.is_(False))
        .all()
    )
    for row in rows:
        row.is_read = True
        row.read_at = now
    db.commit()
    return len(rows)


@dataclass(frozen=True)
class NotificationRecipients:
    """Authoritative recipients resolved from current DB state."""

    property_id: Optional[int]
    management_authority: str  # "owner" | "manager"
    tenant_id: Optional[int]
    owner_id: Optional[int]
    active_type_b_manager_id: Optional[int]
    technician_ids: tuple[int, ...]


def resolve_notification_recipients(
    db: Session,
    *,
    property_id: Optional[int],
    booking_id: Optional[int],
    technician_ids: Iterable[int] = (),
) -> NotificationRecipients:
    """Resolve authoritative role recipients for a property and booking.

    Manager validation enforces ALL requirements:
    1. Manager account exists and is active.
    2. Manager role is `Role.manager`.
    3. Explicit `active` ManagerAssignment exists for the property & manager.
    4. Property authority is Type B (`management_authority == 'manager'`).
    """
    tenant_id: Optional[int] = None
    if booking_id is not None:
        booking = db.get(MaintenanceRequest, booking_id)
        if booking is not None:
            raiser = db.get(User, booking.raised_by)
            if raiser is not None and raiser.is_active and raiser.role == Role.tenant:
                tenant_id = raiser.id
            if property_id is None:
                property_id = booking.property_id

    management_authority = "owner"
    owner_id: Optional[int] = None
    active_type_b_manager_id: Optional[int] = None

    if property_id is not None:
        prop = db.get(Property, property_id)
        if prop is not None:
            raw_auth = prop.management_authority
            management_authority = (
                raw_auth.value
                if isinstance(raw_auth, ManagementAuthority)
                else str(raw_auth or "owner")
            )
            if management_authority not in ("owner", "manager"):
                management_authority = "owner"

            if prop.owner_id is not None:
                owner = db.get(User, prop.owner_id)
                if owner is not None and owner.role == Role.owner and owner.is_active:
                    owner_id = owner.id

            if management_authority == "manager" and prop.manager_id is not None:
                active_assign = (
                    db.query(ManagerAssignment)
                    .filter(
                        ManagerAssignment.property_id == prop.id,
                        ManagerAssignment.manager_id == prop.manager_id,
                        ManagerAssignment.status == "active",
                    )
                    .first()
                )
                if active_assign is not None:
                    mgr = db.get(User, prop.manager_id)
                    if mgr is not None and mgr.role == Role.manager and mgr.is_active:
                        active_type_b_manager_id = mgr.id

    resolved_techs: List[int] = []
    seen_techs: set[int] = set()
    for raw_tid in technician_ids:
        try:
            tid = int(raw_tid)
        except (TypeError, ValueError):
            continue
        if tid in seen_techs:
            continue
        tech = db.get(User, tid)
        if tech is not None and tech.role == Role.service_provider and tech.is_active:
            seen_techs.add(tid)
            resolved_techs.append(tid)

    return NotificationRecipients(
        property_id=property_id,
        management_authority=management_authority,
        tenant_id=tenant_id,
        owner_id=owner_id,
        active_type_b_manager_id=active_type_b_manager_id,
        technician_ids=tuple(resolved_techs),
    )


def enqueue_workflow_outbox_event(
    db: Session,
    *,
    event_identifier: str,
    event_key: str,
    category: str,
    property_id: Optional[int],
    booking_id: Optional[int],
    actor_user_id: Optional[int] = None,
    payload: Optional[Dict[str, Any]] = None,
) -> Optional[NotificationOutbox]:
    """Durably enqueue a workflow notification event inside the active transaction."""
    clean_id = event_identifier.strip()[:128]
    if not clean_id:
        raise ValueError("event_identifier is required")

    existing = (
        db.query(NotificationOutbox)
        .filter(NotificationOutbox.event_identifier == clean_id)
        .first()
    )
    if existing is not None:
        return existing

    row = NotificationOutbox(
        event_identifier=clean_id,
        event_key=event_key[:60],
        category=normalize_category(category),
        property_id=property_id,
        booking_id=booking_id,
        actor_user_id=actor_user_id,
        payload=sanitize_notification_metadata(payload),
        status="pending",
        attempts=0,
        max_attempts=3,
    )
    try:
        with db.begin_nested():
            db.add(row)
            db.flush()
        return row
    except IntegrityError:
        return (
            db.query(NotificationOutbox)
            .filter(NotificationOutbox.event_identifier == clean_id)
            .first()
        )


def _short_tier_label(tier: Optional[str]) -> str:
    t = (tier or "").strip()
    if "Tier 1" in t or t == "tier_1":
        return "Tier 1 Critical"
    if "Tier 2" in t or t == "tier_2":
        return "Tier 2 Urgent"
    if "Tier 3" in t or t == "tier_3":
        return "Tier 3 Routine"
    return "maintenance"


def _build_notifications_for_outbox_event(
    db: Session,
    outbox: NotificationOutbox,
) -> List[Dict[str, Any]]:
    """Expand one authoritative workflow outbox event into role-safe notification specs."""
    payload = outbox.payload if isinstance(outbox.payload, dict) else {}
    tier = payload.get("tier")
    tier_text = _short_tier_label(tier)
    tech_ids: List[int] = []
    if payload.get("technician_id") is not None:
        tech_ids.append(int(payload["technician_id"]))
    for extra_tid in payload.get("technician_ids") or []:
        tech_ids.append(int(extra_tid))

    recipients = resolve_notification_recipients(
        db,
        property_id=outbox.property_id,
        booking_id=outbox.booking_id,
        technician_ids=tech_ids,
    )
    mgmt_auth = recipients.management_authority
    event_key = outbox.event_key
    ev_id = outbox.event_identifier
    booking_id = outbox.booking_id
    prop_id = recipients.property_id
    repair_job_id = payload.get("repair_job_id")
    entity_type = payload.get("entity_type") or ("repair" if repair_job_id and outbox.category in ("repair", "verification") else "complaint")
    entity_id = payload.get("entity_id") or (repair_job_id if entity_type == "repair" else booking_id)

    base_meta = {
        "property_id": prop_id,
        "booking_id": booking_id,
        "repair_job_id": repair_job_id,
        "tier": tier,
        "management_authority": mgmt_auth,
        "event_key": event_key,
        "event_identifier": ev_id,
        "offer_id": payload.get("offer_id"),
        "decision": payload.get("decision"),
        "repair_status": payload.get("repair_status"),
    }

    specs: List[Dict[str, Any]] = []

    def _add(
        user_id: Optional[int],
        *,
        role_tag: str,
        title: str,
        message: str,
        notif_type: str = "info",
        category: Optional[str] = None,
        action_required: bool = False,
        action_type: Optional[str] = None,
        is_fyi: bool = False,
    ) -> None:
        if user_id is None:
            return
        specs.append(
            {
                "user_id": user_id,
                "property_id": prop_id,
                "booking_id": booking_id,
                "title": title,
                "message": message,
                "notif_type": notif_type,
                "category": category or outbox.category,
                "event_key": event_key,
                "event_identifier": f"{ev_id}:{role_tag}:{user_id}",
                "entity_type": entity_type,
                "entity_id": entity_id,
                "outbox_event_id": outbox.id,
                "metadata": {
                    **base_meta,
                    "recipient_role": role_tag,
                    "action_required": bool(action_required),
                    "action_type": action_type if action_required else None,
                    "is_fyi": bool(is_fyi),
                },
            }
        )

    def _notify_management_update(
        *,
        owner_title: str,
        owner_msg: str,
        fyi_owner_title: str,
        fyi_owner_msg: str,
        mgr_title: str,
        mgr_msg: str,
        notif_type: str = "info",
        owner_category: Optional[str] = None,
        mgr_category: Optional[str] = None,
        actionable_for_authority: bool = False,
        action_type: Optional[str] = None,
    ) -> None:
        if mgmt_auth == "owner":
            _add(
                recipients.owner_id,
                role_tag="owner",
                title=owner_title,
                message=owner_msg,
                notif_type=notif_type,
                category=owner_category,
                action_required=actionable_for_authority,
                action_type=action_type if actionable_for_authority else None,
                is_fyi=not actionable_for_authority,
            )
            # Type A: Manager must NEVER receive Owner-authority or operational alerts.
        else:
            # Type B: Owner receives FYI ONLY (deduplicated against manager).
            if recipients.owner_id is not None and recipients.owner_id != recipients.active_type_b_manager_id:
                _add(
                    recipients.owner_id,
                    role_tag="owner_fyi",
                    title=fyi_owner_title,
                    message=fyi_owner_msg,
                    notif_type=notif_type,
                    category=owner_category,
                    action_required=False,
                    action_type=None,
                    is_fyi=True,
                )
            _add(
                recipients.active_type_b_manager_id,
                role_tag="manager",
                title=mgr_title,
                message=mgr_msg,
                notif_type=notif_type,
                category=mgr_category,
                action_required=actionable_for_authority,
                action_type=action_type if actionable_for_authority else None,
                is_fyi=False,
            )

    if event_key == "complaint.registered":
        _add(
            recipients.tenant_id,
            role_tag="tenant",
            title="Maintenance complaint registered",
            message=f"Your {tier_text} maintenance complaint has been registered.",
            notif_type="info",
            category="complaint",
        )
        _notify_management_update(
            owner_title="New maintenance complaint registered",
            owner_msg=f"A new {tier_text} maintenance complaint has been registered for your property.",
            fyi_owner_title="FYI: New maintenance complaint registered",
            fyi_owner_msg=f"An update is available: a new {tier_text} complaint was registered on your property.",
            mgr_title="New maintenance complaint",
            mgr_msg=f"A new {tier_text} maintenance complaint requires operational attention.",
            notif_type="info",
            owner_category="complaint",
            mgr_category="complaint",
        )

    elif event_key == "complaint.classified":
        _add(
            recipients.tenant_id,
            role_tag="tenant",
            title=f"Complaint classified: {tier_text}",
            message=f"Your maintenance complaint has been classified as {tier_text}.",
            notif_type="warning" if "Tier 2" in tier_text else "info",
            category="complaint",
        )
        _notify_management_update(
            owner_title=f"Complaint classified: {tier_text}",
            owner_msg=f"A maintenance complaint on your property was classified as {tier_text}.",
            fyi_owner_title=f"FYI: Complaint classified ({tier_text})",
            fyi_owner_msg=f"A maintenance complaint on your managed property was classified as {tier_text}.",
            mgr_title=f"Complaint classified: {tier_text}",
            mgr_msg=f"A maintenance complaint was classified as {tier_text} for operational tracking.",
            notif_type="warning" if "Tier 2" in tier_text else "info",
            owner_category="complaint",
            mgr_category="complaint",
        )

    elif event_key == "emergency.escalated":
        _add(
            recipients.tenant_id,
            role_tag="tenant",
            title="Critical emergency escalated",
            message="Your critical emergency complaint has been escalated immediately for urgent safety response.",
            notif_type="critical",
            category="emergency",
        )
        _notify_management_update(
            owner_title="CRITICAL: Emergency escalation triggered",
            owner_msg="Immediate emergency escalation has been triggered for a Tier 1 complaint at your property.",
            fyi_owner_title="FYI CRITICAL: Emergency escalation triggered",
            fyi_owner_msg="Immediate emergency escalation has been triggered for your managed property.",
            mgr_title="CRITICAL: Emergency escalation triggered",
            mgr_msg="A Tier 1 critical emergency complaint has escalated immediately.",
            notif_type="critical",
            owner_category="emergency",
            mgr_category="emergency",
            actionable_for_authority=False,
        )

    elif event_key == "tenant.approval_required":
        _add(
            recipients.tenant_id,
            role_tag="tenant",
            title="Your approval is required",
            message=f"Your approval is required to proceed with this {tier_text} repair.",
            notif_type="warning",
            category="approval",
            action_required=True,
            action_type="tenant_approval",
        )

    elif event_key == "tenant.approval_completed":
        decision = str(payload.get("decision") or "updated")
        _add(
            recipients.tenant_id,
            role_tag="tenant",
            title=f"Approval recorded ({decision})",
            message=f"Your {decision} decision for this maintenance request has been recorded.",
            notif_type="success" if decision == "approved" else "warning",
            category="approval",
        )
        is_tier2 = "Tier 2" in tier_text
        # Tier 2 owner/manager updates remain strictly informational (never actionable approval).
        info_cat = "complaint" if is_tier2 else "approval"
        _notify_management_update(
            owner_title=f"Tenant {decision} {tier_text} repair",
            owner_msg=f"The tenant has {decision} the {tier_text} maintenance request for your property.",
            fyi_owner_title=f"FYI: Tenant {decision} {tier_text} repair",
            fyi_owner_msg=f"Tenant has {decision} the {tier_text} maintenance request on your managed property.",
            mgr_title=f"Tenant {decision} {tier_text} repair",
            mgr_msg=f"The tenant has {decision} the {tier_text} maintenance request.",
            notif_type="info" if decision == "approved" else "warning",
            owner_category=info_cat,
            mgr_category=info_cat,
            actionable_for_authority=False,
        )

    elif event_key == "management.approval_required":
        # Strictly Tier 3 ONLY! Type B Owner gets FYI-only; Manager on Type A gets nothing.
        if "Tier 3" in tier_text:
            _notify_management_update(
                owner_title="Routine repair approval required",
                owner_msg="A Tier 3 routine repair approval requires your attention.",
                fyi_owner_title="FYI: Routine repair awaiting manager decision",
                fyi_owner_msg="A Tier 3 routine repair request is pending your Property Manager's decision.",
                mgr_title="Routine repair approval required",
                mgr_msg="A Tier 3 routine repair approval requires your decision.",
                notif_type="warning",
                owner_category="approval" if mgmt_auth == "owner" else "complaint",
                mgr_category="approval",
                actionable_for_authority=True,
                action_type="management_approval",
            )

    elif event_key in ("management.approval_completed", "management.approval_rejected"):
        decision = str(payload.get("decision") or ("rejected" if "rejected" in event_key else "approved"))
        notif_t = "success" if decision == "approved" else "warning"
        _add(
            recipients.tenant_id,
            role_tag="tenant",
            title=f"Management approval {decision}",
            message=f"Property management has {decision} the routine repair request.",
            notif_type=notif_t,
            category="approval",
        )
        for tid in recipients.technician_ids:
            _add(
                tid,
                role_tag="technician",
                title=f"Repair approval {decision}",
                message=f"Management has {decision} the repair booking.",
                notif_type=notif_t,
                category="approval",
            )
        _notify_management_update(
            owner_title=f"Tier 3 repair {decision}",
            owner_msg=f"Your {decision} decision for the Tier 3 repair request has been recorded.",
            fyi_owner_title=f"FYI: Manager {decision} Tier 3 repair",
            fyi_owner_msg=f"Your Property Manager has {decision} the Tier 3 maintenance request.",
            mgr_title=f"Tier 3 repair {decision}",
            mgr_msg=f"Management {decision} decision for the Tier 3 repair request has been recorded.",
            notif_type=notif_t,
            owner_category="approval",
            mgr_category="approval",
            actionable_for_authority=False,
        )

    elif event_key == "technician.offer_created":
        for tid in recipients.technician_ids:
            _add(
                tid,
                role_tag="technician",
                title="New repair job offered",
                message=f"A new {tier_text} repair job has been offered to you.",
                notif_type="info",
                category="assignment",
                action_required=True,
                action_type="offer_response",
            )
        _add(
            recipients.tenant_id,
            role_tag="tenant",
            title="Technician offer sent",
            message="A repair job offer has been sent to an eligible technician.",
            notif_type="info",
            category="assignment",
        )
        _notify_management_update(
            owner_title="Technician job offer dispatched",
            owner_msg=f"A technician job offer has been dispatched for the {tier_text} complaint.",
            fyi_owner_title="FYI: Technician job offer dispatched",
            fyi_owner_msg=f"A technician job offer was dispatched on your managed property ({tier_text}).",
            mgr_title="Technician job offer dispatched",
            mgr_msg=f"A targeted technician job offer has been sent ({tier_text}).",
            notif_type="info",
            owner_category="assignment",
            mgr_category="assignment",
        )

    elif event_key in ("technician.offer_accepted", "technician.assigned"):
        is_assign = event_key == "technician.assigned"
        for tid in recipients.technician_ids:
            _add(
                tid,
                role_tag="technician",
                title="Repair assignment confirmed" if is_assign else "Job offer accepted",
                message=(
                    "You are assigned to this repair job."
                    if is_assign
                    else "Your job offer acceptance has been recorded."
                ),
                notif_type="success",
                category="assignment",
            )
        _add(
            recipients.tenant_id,
            role_tag="tenant",
            title="Technician assigned" if is_assign else "Technician accepted repair job",
            message="A qualified technician is confirmed for your repair request.",
            notif_type="success",
            category="assignment",
        )
        _notify_management_update(
            owner_title="Technician assignment update",
            owner_msg="A technician has accepted or been assigned to the maintenance request.",
            fyi_owner_title="FYI: Technician assignment update",
            fyi_owner_msg="A technician has accepted or been assigned on your managed property.",
            mgr_title="Technician assignment update",
            mgr_msg="A technician has accepted or been assigned to the repair job.",
            notif_type="success",
            owner_category="assignment",
            mgr_category="assignment",
        )

    elif event_key in (
        "technician.offer_declined",
        "technician.offer_expired",
        "technician.assignment_released",
        "technician.no_technician_available",
    ):
        status_label = {
            "technician.offer_declined": "offer declined",
            "technician.offer_expired": "offer expired",
            "technician.assignment_released": "assignment released",
            "technician.no_technician_available": "no technician currently available",
        }[event_key]
        for tid in recipients.technician_ids:
            _add(
                tid,
                role_tag="technician",
                title=f"Repair {status_label}",
                message=f"Update regarding your repair job offer: {status_label}.",
                notif_type="warning",
                category="assignment",
            )
        _add(
            recipients.tenant_id,
            role_tag="tenant",
            title="Technician dispatch update",
            message=(
                "No technician is currently available; property management has been alerted."
                if event_key == "technician.no_technician_available"
                else "Technician availability changed; the system is updating technician assignment."
            ),
            notif_type="warning",
            category="assignment",
        )
        _notify_management_update(
            owner_title=f"Technician dispatch update: {status_label}",
            owner_msg=f"Repair dispatch status update for your property: {status_label}.",
            fyi_owner_title=f"FYI: Technician update ({status_label})",
            fyi_owner_msg=f"Repair dispatch update on your managed property: {status_label}.",
            mgr_title=f"Technician dispatch update: {status_label}",
            mgr_msg=f"Operational dispatch update: {status_label}.",
            notif_type="warning",
            owner_category="assignment",
            mgr_category="assignment",
        )

    elif event_key == "booking.cancelled":
        _add(
            recipients.tenant_id,
            role_tag="tenant",
            title="Maintenance request cancelled",
            message="Your maintenance request has been cancelled.",
            notif_type="warning",
            category="repair",
        )
        for tid in recipients.technician_ids:
            _add(
                tid,
                role_tag="technician",
                title="Repair job cancelled",
                message="A repair booking you were offered or assigned to has been cancelled.",
                notif_type="warning",
                category="assignment",
            )
        _notify_management_update(
            owner_title="Maintenance request cancelled",
            owner_msg="A maintenance booking for your property was cancelled.",
            fyi_owner_title="FYI: Maintenance request cancelled",
            fyi_owner_msg="A maintenance booking on your managed property was cancelled.",
            mgr_title="Maintenance request cancelled",
            mgr_msg="A maintenance booking on your managed property was cancelled.",
            notif_type="warning",
            owner_category="repair",
            mgr_category="repair",
        )

    elif event_key == "repair.status_changed":
        r_status = str(payload.get("repair_status") or "updated")
        is_rework = r_status == "rework_required"
        notif_t = "warning" if is_rework else "info"
        cat = "verification" if is_rework else "repair"
        _add(
            recipients.tenant_id,
            role_tag="tenant",
            title=f"Repair status: {r_status.replace('_', ' ')}",
            message=f"Your repair job status is now {r_status.replace('_', ' ')}.",
            notif_type=notif_t,
            category=cat,
        )
        if is_rework or r_status in ("assigned", "cancelled"):
            for tid in recipients.technician_ids:
                _add(
                    tid,
                    role_tag="technician",
                    title=f"Repair status: {r_status.replace('_', ' ')}",
                    message=f"Repair job status updated to {r_status.replace('_', ' ')}.",
                    notif_type=notif_t,
                    category=cat,
                )
        _notify_management_update(
            owner_title=f"Repair status: {r_status.replace('_', ' ')}",
            owner_msg=f"A repair job on your property moved to {r_status.replace('_', ' ')}.",
            fyi_owner_title=f"FYI: Repair status ({r_status.replace('_', ' ')})",
            fyi_owner_msg=f"A repair job on your managed property moved to {r_status.replace('_', ' ')}.",
            mgr_title=f"Repair status: {r_status.replace('_', ' ')}",
            mgr_msg=f"Repair job status updated to {r_status.replace('_', ' ')}.",
            notif_type=notif_t,
            owner_category=cat,
            mgr_category=cat,
        )

    elif event_key in ("repair.completion_submitted", "repair.verification_required"):
        _add(
            recipients.tenant_id,
            role_tag="tenant",
            title="Repair completed — verification required",
            message="The technician completed the repair. Your verification is required to close this request.",
            notif_type="success",
            category="verification",
            action_required=True,
            action_type="tenant_verification",
        )
        for tid in recipients.technician_ids:
            _add(
                tid,
                role_tag="technician",
                title="Repair completion submitted",
                message="Repair completion has been recorded and is awaiting tenant verification.",
                notif_type="info",
                category="verification",
            )
        _notify_management_update(
            owner_title="Repair completion submitted",
            owner_msg="Technician completed the repair; awaiting tenant verification.",
            fyi_owner_title="FYI: Repair completion submitted",
            fyi_owner_msg="Technician completed the repair on your property; awaiting tenant verification.",
            mgr_title="Repair completion submitted",
            mgr_msg="Technician completed the repair; awaiting tenant verification.",
            notif_type="info",
            owner_category="verification",
            mgr_category="verification",
        )

    elif event_key == "repair.verified":
        _add(
            recipients.tenant_id,
            role_tag="tenant",
            title="Repair verified",
            message="Your repair verification approval has been recorded.",
            notif_type="success",
            category="verification",
        )
        for tid in recipients.technician_ids:
            _add(
                tid,
                role_tag="technician",
                title="Repair verified by tenant",
                message="The tenant approved your completed repair.",
                notif_type="success",
                category="verification",
            )
        _notify_management_update(
            owner_title="Repair verified by tenant",
            owner_msg="The tenant verified and approved the completed repair.",
            fyi_owner_title="FYI: Repair verified by tenant",
            fyi_owner_msg="The tenant verified the completed repair on your managed property.",
            mgr_title="Repair verified by tenant",
            mgr_msg="Tenant verified repair completion; repair is ready for safe closure.",
            notif_type="success",
            owner_category="verification",
            mgr_category="verification",
        )

    elif event_key in ("repair.verification_rejected", "repair.rework_required"):
        is_rework = event_key == "repair.rework_required"
        _add(
            recipients.tenant_id,
            role_tag="tenant",
            title="Repair rework requested" if is_rework else "Repair verification rejected",
            message=(
                "Your repair rework request has been recorded and sent to the assigned technician."
                if is_rework
                else "Your repair verification rejection has been recorded."
            ),
            notif_type="warning",
            category="verification",
        )
        for tid in recipients.technician_ids:
            _add(
                tid,
                role_tag="technician",
                title="Rework required on repair job",
                message="The tenant rejected the repair completion and requested rework.",
                notif_type="warning",
                category="verification",
                action_required=is_rework,
                action_type="rework_required" if is_rework else None,
            )
        _notify_management_update(
            owner_title="Repair rework required" if is_rework else "Repair verification rejected",
            owner_msg="The tenant rejected the completed repair and requested rework.",
            fyi_owner_title="FYI: Repair rework required" if is_rework else "FYI: Repair verification rejected",
            fyi_owner_msg="A repair on your managed property was rejected during tenant verification.",
            mgr_title="Repair rework required" if is_rework else "Repair verification rejected",
            mgr_msg="Tenant verification rejected completion; technician rework is required.",
            notif_type="warning",
            owner_category="verification",
            mgr_category="verification",
        )

    elif event_key == "repair.rework_started":
        _add(
            recipients.tenant_id,
            role_tag="tenant",
            title="Repair rework started",
            message="The assigned technician has started rework on your repair.",
            notif_type="info",
            category="repair",
        )
        _notify_management_update(
            owner_title="Repair rework started",
            owner_msg="The technician started rework on the maintenance repair.",
            fyi_owner_title="FYI: Repair rework started",
            fyi_owner_msg="Technician started rework on your managed property.",
            mgr_title="Repair rework started",
            mgr_msg="Assigned technician has resumed work for requested rework.",
            notif_type="info",
            owner_category="repair",
            mgr_category="repair",
        )

    elif event_key == "repair.rework_completed":
        _add(
            recipients.tenant_id,
            role_tag="tenant",
            title="Repair rework completed",
            message="Technician submitted updated rework evidence; please review and verify.",
            notif_type="info",
            category="verification",
        )
        for tid in recipients.technician_ids:
            _add(
                tid,
                role_tag="technician",
                title="Rework completion submitted",
                message="Your rework submission has been sent for tenant verification.",
                notif_type="info",
                category="verification",
            )
        _notify_management_update(
            owner_title="Repair rework completed",
            owner_msg="Technician submitted updated rework evidence for tenant verification.",
            fyi_owner_title="FYI: Repair rework completed",
            fyi_owner_msg="Rework completion was submitted on your managed property.",
            mgr_title="Repair rework completed",
            mgr_msg="Technician submitted rework completion; awaiting tenant verification.",
            notif_type="info",
            owner_category="verification",
            mgr_category="verification",
        )

    elif event_key == "repair.closed":
        _add(
            recipients.tenant_id,
            role_tag="tenant",
            title="Repair request closed",
            message="Your verified repair has been safely closed.",
            notif_type="success",
            category="verification",
        )
        for tid in recipients.technician_ids:
            _add(
                tid,
                role_tag="technician",
                title="Repair job closed",
                message="Your verified repair job has been safely closed.",
                notif_type="success",
                category="repair",
            )
        _notify_management_update(
            owner_title="Verified repair closed",
            owner_msg="The tenant-verified repair was safely closed and logged to Property Passport.",
            fyi_owner_title="FYI: Verified repair closed",
            fyi_owner_msg="A tenant-verified repair on your managed property was safely closed.",
            mgr_title="Verified repair closed",
            mgr_msg="The tenant-verified repair was closed and recorded in Property Passport.",
            notif_type="success",
            owner_category="verification",
            mgr_category="verification",
        )

    return specs


def process_pending_notification_events(
    db: Session,
    *,
    event_ids: Optional[Sequence[int]] = None,
    limit: int = 50,
) -> Dict[str, int]:
    """Claim and idempotently process durable `notification_outbox` rows with bounded retries."""
    now = utc_now()
    q = db.query(NotificationOutbox.id).filter(
        NotificationOutbox.status.in_(("pending", "failed")),
        NotificationOutbox.attempts < NotificationOutbox.max_attempts,
    )
    if event_ids is not None:
        ids_list = [int(i) for i in event_ids]
        if not ids_list:
            return {"processed": 0, "failed": 0, "dead_letter": 0}
        q = q.filter(NotificationOutbox.id.in_(ids_list))
    else:
        q = q.filter(
            (NotificationOutbox.next_retry_at.is_(None))
            | (NotificationOutbox.next_retry_at <= now)
        )

    candidate_ids = [row[0] for row in q.order_by(NotificationOutbox.id.asc()).limit(limit).all()]
    stats = {"processed": 0, "failed": 0, "dead_letter": 0}

    is_sqlite = db.bind is not None and db.bind.dialect.name == "sqlite"
    for ev_id in candidate_ids:
        lock_q = db.query(NotificationOutbox).filter(NotificationOutbox.id == ev_id)
        if is_sqlite:
            outbox = lock_q.with_for_update().first()
        else:
            outbox = lock_q.with_for_update(skip_locked=True).first()
        if outbox is None:
            continue
        if outbox.status == "processed" or outbox.attempts >= outbox.max_attempts:
            continue

        try:
            outbox.status = "processing"
            outbox.attempts = int(outbox.attempts or 0) + 1
            specs = _build_notifications_for_outbox_event(db, outbox)
            create_notifications(db, specs)
            outbox.status = "processed"
            outbox.processed_at = utc_now()
            outbox.last_error = None
            outbox.next_retry_at = None
            db.commit()
            stats["processed"] += 1
        except Exception as exc:
            db.rollback()
            safe_err = f"{type(exc).__name__}: {str(exc)[:300]}"
            logger.warning(
                "Outbox notification processing failed for event_id=%s (%s): %s",
                ev_id,
                outbox.event_key if outbox else "unknown",
                safe_err,
            )
            failed_row = db.get(NotificationOutbox, ev_id)
            if failed_row is not None:
                failed_row.attempts = int(failed_row.attempts or 0) + 1
                failed_row.last_error = safe_err
                if failed_row.attempts >= int(failed_row.max_attempts or 3):
                    failed_row.status = "dead_letter"
                    failed_row.next_retry_at = None
                    stats["dead_letter"] += 1
                else:
                    failed_row.status = "failed"
                    failed_row.next_retry_at = utc_now() + timedelta(seconds=30 * failed_row.attempts)
                    stats["failed"] += 1
                db.commit()

    return stats


def dispatch_workflow_notification_events_after_commit(
    db: Session,
    *,
    event_ids: Optional[Sequence[int]] = None,
) -> None:
    """Safely process queued outbox events after commit; never fails caller workflow."""
    try:
        process_pending_notification_events(db, event_ids=event_ids)
    except Exception as exc:
        logger.warning(
            "Deferred outbox processing encountered non-fatal error: %s",
            type(exc).__name__,
        )
        try:
            db.rollback()
        except Exception:
            pass
