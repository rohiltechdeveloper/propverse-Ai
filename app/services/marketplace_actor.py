"""Shared Marketplace Actor Resolution, Dual-Mode Authorization, and Assignment Transitions."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Literal, Optional

from fastapi import Depends, HTTPException
from sqlalchemy.orm import Session

from app.models import Property, Role, User
from app.owner_manager_deps import canonical_role, get_portal_user, lock_property_row
from app.owner_manager_models import (
    BrokerAssignment,
    BrokerFollowupReminder,
    BrokerFollowupTask,
    PropertyViewing,
    ViewingConfirmation,
    ViewingReminder,
    utc_now,
)
from app.services.broker_auth import (
    BrokerAuthorizationError,
    assert_broker_active_assignment,
    is_broker_profile_active,
)
from app.services.notification_service import create_notification

HandlerRole = Literal["owner", "broker"]


class BrokerAssignmentConflictError(BrokerAuthorizationError):
    """Raised when more than one active BrokerAssignment exists on the same property."""


@dataclass(frozen=True)
class MarketplaceHandlerContext:
    property_id: int
    handler_role: HandlerRole
    handler_user_id: Optional[int]
    owner_id: Optional[int]
    broker_id: Optional[int]
    active_assignment_id: Optional[int]
    assignment_status: Literal["active", "none"]


def resolve_marketplace_handler(
    db: Session,
    property_id: int,
    *,
    raise_http_on_missing: bool = True,
) -> MarketplaceHandlerContext:
    """Resolve authoritative marketplace handler (`broker` vs `owner`) strictly from DB records."""
    prop = db.get(Property, property_id)
    if prop is None:
        if raise_http_on_missing:
            raise HTTPException(404, "Property not found")
        raise BrokerAuthorizationError(f"Referenced property #{property_id} does not exist.")

    active_rows = (
        db.query(BrokerAssignment)
        .filter(
            BrokerAssignment.property_id == property_id,
            BrokerAssignment.status == "active",
        )
        .order_by(BrokerAssignment.assigned_at.desc(), BrokerAssignment.id.desc())
        .all()
    )
    if len(active_rows) > 1:
        raise BrokerAssignmentConflictError(
            f"Property #{property_id} has multiple conflicting active broker assignments."
        )

    if len(active_rows) == 1:
        ba = active_rows[0]
        if is_broker_profile_active(db, ba.broker_id):
            return MarketplaceHandlerContext(
                property_id=prop.id,
                handler_role="broker",
                handler_user_id=ba.broker_id,
                owner_id=prop.owner_id,
                broker_id=ba.broker_id,
                active_assignment_id=ba.id,
                assignment_status="active",
            )

    return MarketplaceHandlerContext(
        property_id=prop.id,
        handler_role="owner",
        handler_user_id=prop.owner_id,
        owner_id=prop.owner_id,
        broker_id=None,
        active_assignment_id=None,
        assignment_status="none",
    )


def require_owner_or_broker_actor(user: User = Depends(get_portal_user)) -> User:
    """Authenticate active Property Owner, Broker, or Super Admin actors."""
    c_role = canonical_role(user.role)
    if c_role not in ("property_owner", "broker", "super_admin"):
        raise HTTPException(
            403,
            "Access restricted to Property Owner or assigned Broker accounts.",
        )
    if not user.is_active:
        raise HTTPException(403, "User account is inactive.")
    return user


def require_owner_marketplace_actor(user: User = Depends(get_portal_user)) -> User:
    """Authenticate strictly Property Owner (or Super Admin) — rejects Brokers from Owner routes."""
    c_role = canonical_role(user.role)
    if c_role not in ("property_owner", "super_admin"):
        raise HTTPException(403, "Access restricted to Property Owner.")
    if not user.is_active:
        raise HTTPException(403, "Owner account is inactive.")
    return user


def assert_property_owner_access(db: Session, user: User, property_id: int) -> Property:
    """Verify the authenticated user owns `property_id` (or holds super_admin oversight)."""
    prop = db.get(Property, property_id)
    if prop is None:
        raise HTTPException(404, "Property not found")
    c_role = canonical_role(user.role)
    if c_role == "super_admin":
        return prop
    if c_role != "property_owner" or prop.owner_id != user.id:
        raise HTTPException(403, "Not authorized for this property.")
    return prop


def assert_active_broker_assignment(db: Session, broker_id: int, property_id: int) -> Property:
    """Re-export/enforce active broker assignment cleanly."""
    return assert_broker_active_assignment(db, broker_id, property_id)


def assert_marketplace_handler_access(
    db: Session,
    user: User,
    property_id: int,
    *,
    allow_owner_oversight: bool = False,
) -> tuple[Property, MarketplaceHandlerContext]:
    """Validate actor permissions respecting active Broker vs direct Owner-handled mode."""
    prop = db.get(Property, property_id)
    if prop is None:
        raise HTTPException(404, "Property not found")
    try:
        ctx = resolve_marketplace_handler(db, property_id)
    except BrokerAssignmentConflictError as exc:
        raise HTTPException(409, str(exc)) from exc

    c_role = canonical_role(user.role)
    if c_role == "super_admin":
        return prop, ctx

    if c_role == "broker":
        if ctx.handler_role != "broker" or ctx.broker_id != user.id:
            raise HTTPException(403, "Active broker assignment is required for this property.")
        return prop, ctx

    if c_role == "property_owner":
        if prop.owner_id != user.id:
            raise HTTPException(403, "Not authorized for this property.")
        if ctx.handler_role == "broker" and not allow_owner_oversight:
            raise HTTPException(
                403,
                "This property is actively Broker-managed; operational actions belong to the assigned broker.",
            )
        return prop, ctx

    raise HTTPException(403, "Insufficient role permissions for marketplace property action.")


def handle_assignment_activated(
    db: Session,
    *,
    property_id: int,
    broker_id: int,
    owner_id: int,
) -> dict[str, int]:
    """Transition pending Owner-handled tasks & open viewings to newly activated Broker safely."""
    lock_property_row(db, property_id)
    now = utc_now()
    stats = {"tasks_reassigned": 0, "reminders_updated": 0, "viewings_updated": 0}

    # 1. Reassign eligible open Owner-handled tasks to the active Broker
    open_tasks = (
        db.query(BrokerFollowupTask)
        .filter(
            BrokerFollowupTask.property_id == property_id,
            BrokerFollowupTask.handler_role == "owner",
            BrokerFollowupTask.status.in_(("PENDING", "IN_PROGRESS", "OVERDUE")),
        )
        .all()
    )
    for t in open_tasks:
        t.handler_role = "broker"
        t.broker_id = broker_id
        t.owner_id = owner_id
        t.assigned_to = broker_id
        t.updated_at = now
        stats["tasks_reassigned"] += 1

        pending_rems = (
            db.query(BrokerFollowupReminder)
            .filter(
                BrokerFollowupReminder.task_id == t.id,
                BrokerFollowupReminder.delivery_status.in_(("pending", "retry_scheduled")),
            )
            .all()
        )
        for rem in pending_rems:
            rem.handler_role = "broker"
            rem.broker_id = broker_id
            rem.owner_id = owner_id
            rem.recipient_user_id = broker_id
            rem.updated_at = now
            stats["reminders_updated"] += 1

    # 2. Re-evaluate open Owner-handled viewings without wiping Owner approvals or duplicating reminders
    open_viewings = (
        db.query(PropertyViewing)
        .filter(
            PropertyViewing.property_id == property_id,
            PropertyViewing.handler_role == "owner",
            PropertyViewing.status.in_(
                ("REQUESTED", "CHECKING_AVAILABILITY", "AWAITING_OWNER_CONFIRMATION", "RESCHEDULE_REQUESTED")
            ),
        )
        .all()
    )
    for v in open_viewings:
        v.handler_role = "broker"
        v.broker_id = broker_id
        v.owner_id = owner_id
        if v.status == "AWAITING_OWNER_CONFIRMATION":
            v.status = "AWAITING_BROKER_CONFIRMATION"
        v.updated_at = now
        stats["viewings_updated"] += 1

        has_broker_conf = (
            db.query(ViewingConfirmation)
            .filter_by(viewing_id=v.id, participant_role="broker")
            .first()
        )
        if has_broker_conf is None:
            db.add(
                ViewingConfirmation(
                    viewing_id=v.id,
                    participant_role="broker",
                    participant_user_id=broker_id,
                    decision="pending",
                )
            )

    create_notification(
        db,
        user_id=broker_id,
        title="Marketplace Automation Activated",
        message=f"Assigned operational tasks ({stats['tasks_reassigned']}) and viewings ({stats['viewings_updated']}) synced.",
        notif_type="info",
        category="assignment",
        event_key="broker_assignment.activated",
        event_identifier=f"ba_act:{property_id}:{broker_id}:{now.strftime('%Y%m%d%H%M')}",
        property_id=property_id,
        entity_type="property",
        entity_id=property_id,
    )
    db.flush()
    return stats


def handle_assignment_ended(
    db: Session,
    *,
    property_id: int,
    previous_broker_id: int,
    owner_id: Optional[int],
) -> dict[str, int]:
    """Transfer eligible pending Broker tasks & viewings back to Owner cleanly when assignment ends."""
    lock_property_row(db, property_id)
    now = utc_now()
    stats = {"tasks_transferred": 0, "reminders_replaced": 0, "viewings_updated": 0}

    if owner_id is None:
        return stats

    open_tasks = (
        db.query(BrokerFollowupTask)
        .filter(
            BrokerFollowupTask.property_id == property_id,
            BrokerFollowupTask.broker_id == previous_broker_id,
            BrokerFollowupTask.handler_role == "broker",
            BrokerFollowupTask.status.in_(("PENDING", "IN_PROGRESS", "OVERDUE")),
        )
        .all()
    )
    for t in open_tasks:
        t.handler_role = "owner"
        t.broker_id = None
        t.owner_id = owner_id
        t.assigned_to = owner_id
        t.updated_at = now
        stats["tasks_transferred"] += 1

        old_rems = (
            db.query(BrokerFollowupReminder)
            .filter(
                BrokerFollowupReminder.task_id == t.id,
                BrokerFollowupReminder.delivery_status.in_(("pending", "retry_scheduled")),
            )
            .all()
        )
        had_active_rem = len(old_rems) > 0
        for rem in old_rems:
            rem.delivery_status = "cancelled"
            rem.updated_at = now

        if had_active_rem:
            idem = f"bfr:xfer:{t.id}:owner:{owner_id}:{t.due_at.isoformat()}"
            exists_rem = (
                db.query(BrokerFollowupReminder)
                .filter(BrokerFollowupReminder.idempotency_key == idem)
                .first()
            )
            if exists_rem is None:
                db.add(
                    BrokerFollowupReminder(
                        task_id=t.id,
                        broker_id=None,
                        owner_id=owner_id,
                        handler_role="owner",
                        recipient_user_id=owner_id,
                        channel=old_rems[0].channel,
                        scheduled_at=t.due_at,
                        delivery_status="pending",
                        attempts=0,
                        max_attempts=3,
                        next_attempt_at=t.due_at,
                        idempotency_key=idem[:180],
                    )
                )
                stats["reminders_replaced"] += 1

    open_viewings = (
        db.query(PropertyViewing)
        .filter(
            PropertyViewing.property_id == property_id,
            PropertyViewing.broker_id == previous_broker_id,
            PropertyViewing.status.in_(
                (
                    "REQUESTED",
                    "CHECKING_AVAILABILITY",
                    "AWAITING_BROKER_CONFIRMATION",
                    "AWAITING_OWNER_CONFIRMATION",
                    "RESCHEDULE_REQUESTED",
                )
            ),
        )
        .all()
    )
    for v in open_viewings:
        v.handler_role = "owner"
        v.broker_id = None
        v.owner_id = owner_id
        v.requires_owner_confirmation = True
        if v.status == "AWAITING_BROKER_CONFIRMATION":
            v.status = "AWAITING_OWNER_CONFIRMATION"
        v.updated_at = now
        stats["viewings_updated"] += 1

        # Cancel broker-only scheduled viewing reminders; retain client/owner reminders without duplicating
        broker_rems = (
            db.query(ViewingReminder)
            .filter(
                ViewingReminder.viewing_id == v.id,
                ViewingReminder.recipient_role == "broker",
                ViewingReminder.delivery_status.in_(("pending", "retry_scheduled")),
            )
            .all()
        )
        for vr in broker_rems:
            vr.delivery_status = "cancelled"
            vr.updated_at = now

    create_notification(
        db,
        user_id=owner_id,
        title="Property Switched to Owner-Handled Mode",
        message=(
            f"Broker assignment ended; {stats['tasks_transferred']} open task(s) and "
            f"{stats['viewings_updated']} viewing(s) transferred to you."
        ),
        notif_type="info",
        category="assignment",
        event_key="broker_assignment.ended",
        event_identifier=f"ba_end:{property_id}:{previous_broker_id}:{now.strftime('%Y%m%d%H%M')}",
        property_id=property_id,
        entity_type="property",
        entity_id=property_id,
    )
    db.flush()
    return stats
