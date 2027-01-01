"""Strict RBAC, active broker assignment verification, and record resolution for Broker Automation."""

from __future__ import annotations

from typing import Optional

from fastapi import Depends, HTTPException
from sqlalchemy.orm import Session

from app.database import get_db
from app.models import Property, Role, User
from app.owner_manager_deps import canonical_role, get_portal_user
from app.owner_manager_models import (
    Broker,
    BrokerAssignment,
    Deal,
    PropertyEnquiry,
    PropertyListing,
    PropertyOffer,
)


class BrokerAuthorizationError(PermissionError):
    """Controlled domain authorization error when broker identity or mandate check fails."""


def require_broker_user(user: User = Depends(get_portal_user)) -> User:
    """Authenticate strictly as the dedicated `broker` role (never `property_manager`)."""
    if user.role != Role.broker or canonical_role(user.role) != "broker":
        raise HTTPException(
            403,
            "Access restricted strictly to users with the 'broker' role.",
        )
    if not user.is_active:
        raise HTTPException(403, "Broker account is inactive.")
    return user


def is_broker_profile_active(db: Session, broker_user_id: int) -> bool:
    """Verify broker user exists, holds `Role.broker`, and is active (including `brokers` row if present)."""
    user = db.get(User, broker_user_id)
    if user is None or user.role != Role.broker or not user.is_active:
        return False
    broker_profile = db.get(Broker, broker_user_id)
    if broker_profile is not None and not broker_profile.is_active:
        return False
    return True


def is_broker_actively_assigned(db: Session, broker_id: int, property_id: int) -> bool:
    """Return True strictly when an `active` BrokerAssignment exists for `(broker_id, property_id)`."""
    if not is_broker_profile_active(db, broker_id):
        return False
    row = (
        db.query(BrokerAssignment.id)
        .filter(
            BrokerAssignment.broker_id == broker_id,
            BrokerAssignment.property_id == property_id,
            BrokerAssignment.status == "active",
        )
        .first()
    )
    return row is not None


def assert_broker_active_assignment(db: Session, broker_id: int, property_id: int) -> Property:
    """Validate property existence and active broker mandate, raising HTTP 403/404 cleanly."""
    prop = db.get(Property, property_id)
    if prop is None:
        raise HTTPException(404, "Property not found")
    if not is_broker_actively_assigned(db, broker_id, property_id):
        raise HTTPException(
            403,
            "Active broker assignment is required for this property.",
        )
    return prop


def resolve_verified_marketplace_event_target(
    db: Session,
    *,
    event_type: str,
    property_id: Optional[int] = None,
    listing_id: Optional[int] = None,
    enquiry_id: Optional[int] = None,
    offer_id: Optional[int] = None,
    deal_id: Optional[int] = None,
    assignment_id: Optional[int] = None,
    claimed_broker_id: Optional[int] = None,
    authenticated_user: Optional[User] = None,
) -> tuple[Optional[int], str, Optional[int], Optional[int]]:
    """Resolve `(property_id, handler_role, broker_id, owner_id)` strictly from persisted DB records.

    Never trusts payload `handler_role`, `broker_id`, or `owner_id`.
    Supports both active-Broker mode and direct Owner-handled mode.
    """
    resolved_prop_id = property_id

    if deal_id is not None:
        deal = db.get(Deal, deal_id)
        if deal is None:
            raise BrokerAuthorizationError(f"Referenced deal #{deal_id} does not exist.")
        if resolved_prop_id is not None and deal.property_id != resolved_prop_id:
            raise BrokerAuthorizationError("Deal property_id mismatch.")
        resolved_prop_id = deal.property_id

    if offer_id is not None:
        offer = db.get(PropertyOffer, offer_id)
        if offer is None:
            raise BrokerAuthorizationError(f"Referenced offer #{offer_id} does not exist.")
        if resolved_prop_id is not None and offer.property_id != resolved_prop_id:
            raise BrokerAuthorizationError("Offer property_id mismatch.")
        resolved_prop_id = offer.property_id

    if enquiry_id is not None:
        enq = db.get(PropertyEnquiry, enquiry_id)
        if enq is None:
            raise BrokerAuthorizationError(f"Referenced enquiry #{enquiry_id} does not exist.")
        if resolved_prop_id is not None and enq.property_id != resolved_prop_id:
            raise BrokerAuthorizationError("Enquiry property_id mismatch.")
        resolved_prop_id = enq.property_id

    if listing_id is not None:
        listing = db.get(PropertyListing, listing_id)
        if listing is None:
            raise BrokerAuthorizationError(f"Referenced listing #{listing_id} does not exist.")
        if resolved_prop_id is not None and listing.property_id != resolved_prop_id:
            raise BrokerAuthorizationError("Listing property_id mismatch.")
        resolved_prop_id = listing.property_id

    if assignment_id is not None:
        ba = db.get(BrokerAssignment, assignment_id)
        if ba is None or ba.status != "active":
            raise BrokerAuthorizationError("Referenced broker assignment is missing or not active.")
        if resolved_prop_id is not None and ba.property_id != resolved_prop_id:
            raise BrokerAuthorizationError("Assignment property_id mismatch.")
        resolved_prop_id = ba.property_id

    prop: Optional[Property] = None
    if resolved_prop_id is not None:
        prop = db.get(Property, resolved_prop_id)
        if prop is None:
            raise BrokerAuthorizationError(f"Referenced property #{resolved_prop_id} does not exist.")

    resolved_owner_id: Optional[int] = prop.owner_id if prop is not None else None
    persisted_broker_id: Optional[int] = None
    handler_role: str = "broker"

    if assignment_id is not None:
        ba = db.get(BrokerAssignment, assignment_id)
        persisted_broker_id = ba.broker_id if ba and ba.status == "active" else None
        handler_role = "broker"
        if claimed_broker_id is not None and persisted_broker_id is not None and claimed_broker_id != persisted_broker_id:
            raise BrokerAuthorizationError("Payload broker_id does not match verified property assignment.")
        if authenticated_user is not None and authenticated_user.role == Role.broker:
            if authenticated_user.id != persisted_broker_id:
                raise BrokerAuthorizationError("Authenticated broker cannot dispatch events for another broker.")
        elif authenticated_user is not None and authenticated_user.role == Role.owner:
            if prop is None or prop.owner_id != authenticated_user.id:
                raise BrokerAuthorizationError("Authenticated owner does not own this property.")
    elif resolved_prop_id is not None and prop is not None:
        active_assignments = (
            db.query(BrokerAssignment.broker_id)
            .filter(
                BrokerAssignment.property_id == resolved_prop_id,
                BrokerAssignment.status == "active",
            )
            .order_by(BrokerAssignment.assigned_at.desc())
            .all()
        )
        active_broker_ids = {row[0] for row in active_assignments}
        if len(active_broker_ids) > 1:
            raise BrokerAuthorizationError(
                f"Property #{resolved_prop_id} has multiple conflicting active broker assignments."
            )

        if active_assignments:
            handler_role = "broker"
            persisted_broker_id = active_assignments[0][0]
            if authenticated_user is not None and authenticated_user.role == Role.broker:
                if authenticated_user.id not in active_broker_ids:
                    raise BrokerAuthorizationError(
                        "Authenticated broker does not hold an active assignment on this property."
                    )
            elif authenticated_user is not None and authenticated_user.role == Role.owner:
                if prop.owner_id != authenticated_user.id:
                    raise BrokerAuthorizationError("Authenticated owner does not own this property.")
                if event_type not in {
                    "broker_assignment.activated",
                    "legal_verification.updated",
                    "property_listing.updated",
                }:
                    raise BrokerAuthorizationError(
                        "Active broker assignment holds operational authority for this property."
                    )
            if claimed_broker_id is not None and claimed_broker_id not in active_broker_ids:
                raise BrokerAuthorizationError(
                    "Supplied broker_id does not hold an active assignment on this property."
                )
        else:
            # No active BrokerAssignment -> Owner-handled Marketplace mode
            if claimed_broker_id is not None:
                raise BrokerAuthorizationError(
                    "Supplied broker_id does not hold an active assignment on this property."
                )
            if authenticated_user is not None and authenticated_user.role == Role.broker:
                raise BrokerAuthorizationError(
                    "Authenticated broker does not hold an active assignment on this property."
                )
            if authenticated_user is not None and authenticated_user.role == Role.owner:
                if prop.owner_id != authenticated_user.id:
                    raise BrokerAuthorizationError("Authenticated owner does not own this property.")
            handler_role = "owner"
            persisted_broker_id = None
    else:
        if authenticated_user is not None and authenticated_user.role == Role.owner:
            if claimed_broker_id is not None:
                raise BrokerAuthorizationError("Owner cannot impersonate a broker.")
            handler_role = "owner"
            resolved_owner_id = authenticated_user.id
            persisted_broker_id = None
        else:
            if claimed_broker_id is not None:
                if authenticated_user is not None and authenticated_user.role == Role.broker and claimed_broker_id != authenticated_user.id:
                    raise BrokerAuthorizationError("Payload broker_id cannot impersonate another broker.")
                persisted_broker_id = claimed_broker_id
            elif authenticated_user is not None and authenticated_user.role == Role.broker:
                persisted_broker_id = authenticated_user.id

    if persisted_broker_id is not None and not is_broker_profile_active(db, persisted_broker_id):
        raise BrokerAuthorizationError(
            f"Resolved broker #{persisted_broker_id} is inactive or does not hold the broker role."
        )

    return resolved_prop_id, handler_role, persisted_broker_id, resolved_owner_id


def resolve_verified_broker_for_event(
    db: Session,
    *,
    event_type: str,
    property_id: Optional[int] = None,
    listing_id: Optional[int] = None,
    enquiry_id: Optional[int] = None,
    offer_id: Optional[int] = None,
    deal_id: Optional[int] = None,
    assignment_id: Optional[int] = None,
    claimed_broker_id: Optional[int] = None,
    authenticated_user: Optional[User] = None,
) -> tuple[Optional[int], Optional[int]]:
    """Backward-compatible wrapper returning `(resolved_property_id, resolved_broker_id)`."""
    prop_id, _, broker_id, _ = resolve_verified_marketplace_event_target(
        db,
        event_type=event_type,
        property_id=property_id,
        listing_id=listing_id,
        enquiry_id=enquiry_id,
        offer_id=offer_id,
        deal_id=deal_id,
        assignment_id=assignment_id,
        claimed_broker_id=claimed_broker_id,
        authenticated_user=authenticated_user,
    )
    return prop_id, broker_id
