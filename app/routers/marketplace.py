"""`/api/v1` Unified Marketplace, Broker & User (Buyer/Tenant) router.

Completes backend coverage across all 5 roles (no Super Admin dependency):
- Property Owner: listings CRUD, broker mandates, review/decide offers & deals
- Broker: dashboard, discover open listings, accept/decline mandates, enquiries, offers, deals
- User (Buyer / Tenant): browse active listings, save properties, send enquiries & offers,
  view deals & unified `is_active_tenant` home summary
"""

from __future__ import annotations

from datetime import date
import logging
from pathlib import Path
import secrets
from typing import Any, Dict, List, Literal, Optional
import uuid

from fastapi import APIRouter, Depends, File, HTTPException, Query, UploadFile
from pydantic import BaseModel, EmailStr, Field
from sqlalchemy.orm import Session

from app.database import get_db
from app.models import Property, Role, Unit, User
from app.owner_manager_deps import (
    assert_property_access,
    canonical_role,
    create_notification,
    get_or_create_notification_prefs,
    get_or_create_portal_profile,
    get_portal_user,
    lock_property_row,
    paginate_items,
    require_canonical_roles,
    sync_role_table,
)
from app.owner_manager_models import (
    Broker,
    BrokerAssignment,
    Deal,
    PropertyEnquiry,
    PropertyImage,
    PropertyListing,
    PropertyOffer,
    SavedProperty,
    TenantOccupancy,
    utc_now,
)
from app.security import hash_password
from app.services.broker_events import BrokerEventDispatcher
from app.services.followup_manager import cancel_followups_for_client_property
from app.services.marketplace_actor import (
    handle_assignment_activated,
    handle_assignment_ended,
    resolve_marketplace_handler,
)

logger = logging.getLogger(__name__)
router = APIRouter(prefix="/api/v1", tags=["Marketplace, Broker & User"])


def _dispatch_marketplace_event_safe(db: Session, event_payload: dict[str, Any], *, commit: bool = False) -> None:
    try:
        BrokerEventDispatcher.dispatch(db, event_payload, actor_user=None, commit=commit)
    except Exception as exc:
        logger.warning(
            "Marketplace event dispatch skipped event_type=%s err=%s",
            event_payload.get("event_type"),
            exc,
        )


def _supersede_active_brokers(
    db: Session,
    *,
    property_id: int,
    new_broker_id: int,
    owner_id: Optional[int],
    exclude_assignment_id: Optional[int] = None,
) -> None:
    """Close any prior active BrokerAssignment on `property_id` cleanly before activating another."""
    q = db.query(BrokerAssignment).filter(
        BrokerAssignment.property_id == property_id,
        BrokerAssignment.status == "active",
    )
    if exclude_assignment_id is not None:
        q = q.filter(BrokerAssignment.id != exclude_assignment_id)
    prior_rows = q.all()
    now = utc_now()
    for prev in prior_rows:
        prev_broker_id = prev.broker_id
        prev.status = "ended"
        prev.ended_at = now
        prev.end_reason = f"Superseded by new broker assignment (broker #{new_broker_id})."
        db.flush()
        handle_assignment_ended(
            db,
            property_id=property_id,
            previous_broker_id=prev_broker_id,
            owner_id=owner_id,
        )


# ---------- Schemas ----------

class ListingCreateIn(BaseModel):
    property_id: int
    unit_id: Optional[int] = None
    purpose: Literal["sale", "rent", "both"] = "rent"
    title: str = Field(min_length=2, max_length=200)
    description: Optional[str] = Field(default=None, max_length=3000)
    asking_price: float = Field(ge=0)
    security_terms: Optional[str] = Field(default=None, max_length=2000)
    currency: str = Field(default="AED", max_length=10)
    publish_now: bool = False


class ListingUpdateIn(BaseModel):
    purpose: Optional[Literal["sale", "rent", "both"]] = None
    title: Optional[str] = Field(default=None, min_length=2, max_length=200)
    description: Optional[str] = Field(default=None, max_length=3000)
    asking_price: Optional[float] = Field(default=None, ge=0)
    security_terms: Optional[str] = Field(default=None, max_length=2000)
    currency: Optional[str] = Field(default=None, max_length=10)
    status: Optional[Literal["draft", "active", "paused", "under_offer", "closed"]] = None


class BrokerInviteIn(BaseModel):
    name: str = Field(min_length=2, max_length=100)
    email: EmailStr
    phone: Optional[str] = Field(default=None, max_length=30)
    agency_name: Optional[str] = Field(default=None, max_length=160)
    license_number: Optional[str] = Field(default=None, max_length=80)
    specialization: Optional[str] = Field(default=None, max_length=200)
    property_ids: List[int] = Field(default_factory=list)
    mandate_notes: Optional[str] = Field(default=None, max_length=1000)


class BrokerAssignIn(BaseModel):
    broker_id: int
    listing_id: Optional[int] = None
    mandate_notes: Optional[str] = Field(default=None, max_length=1000)


class BrokerAssignmentRespondIn(BaseModel):
    status: Literal["active", "declined"]


class BrokerAssignmentEndIn(BaseModel):
    status: Literal["ended", "removed"] = "ended"
    end_reason: Optional[str] = Field(default=None, max_length=500)


class EnquiryCreateIn(BaseModel):
    enquiry_type: Literal["info", "viewing", "availability"] = "info"
    message: str = Field(min_length=2, max_length=2000)
    preferred_date: Optional[date] = None


class EnquiryUpdateIn(BaseModel):
    status: Optional[Literal["new", "contacted", "scheduled", "closed"]] = None
    response_note: Optional[str] = Field(default=None, max_length=1500)
    preferred_date: Optional[date] = None


class OfferCreateIn(BaseModel):
    offer_amount: float = Field(gt=0)
    message: Optional[str] = Field(default=None, max_length=1500)
    buyer_user_id: Optional[int] = None  # optional for broker submitting on behalf of a client


class OfferDecisionIn(BaseModel):
    comment: Optional[str] = Field(default=None, max_length=1000)
    counter_amount: Optional[float] = Field(default=None, gt=0)


class DealUpdateIn(BaseModel):
    status: Optional[Literal["initiated", "documents_pending", "completed", "cancelled"]] = None
    notes: Optional[str] = Field(default=None, max_length=1500)


# ---------- Serializers ----------

def _serialize_listing(db: Session, row: PropertyListing) -> Dict[str, Any]:
    prop = db.get(Property, row.property_id)
    unit = db.get(Unit, row.unit_id) if row.unit_id else None
    owner = db.get(User, row.owner_id)
    active_ba = (
        db.query(BrokerAssignment)
        .filter(BrokerAssignment.property_id == row.property_id, BrokerAssignment.status == "active")
        .order_by(BrokerAssignment.assigned_at.desc())
        .first()
    )
    broker = db.get(User, active_ba.broker_id) if active_ba else None
    return {
        "id": row.id,
        "property_id": row.property_id,
        "property_name": prop.title if prop else None,
        "property_type": prop.property_type if prop else None,
        "area": prop.area if prop else None,
        "address": prop.address if prop else None,
        "unit_id": row.unit_id,
        "unit_number": unit.unit_number if unit else None,
        "owner_id": row.owner_id,
        "owner_name": owner.name if owner else None,
        "assigned_broker": (
            {"id": broker.id, "name": broker.name, "email": broker.email} if broker else None
        ),
        "purpose": row.purpose,
        "status": row.status,
        "title": row.title,
        "description": row.description,
        "asking_price": float(row.asking_price or 0),
        "security_terms": row.security_terms,
        "currency": row.currency,
        "published_at": row.published_at,
        "created_at": row.created_at,
    }


def _serialize_ba(db: Session, row: BrokerAssignment) -> Dict[str, Any]:
    prop = db.get(Property, row.property_id)
    owner = db.get(User, row.owner_id)
    broker = db.get(User, row.broker_id)
    return {
        "id": row.id,
        "property_id": row.property_id,
        "property_name": prop.title if prop else None,
        "listing_id": row.listing_id,
        "owner_id": row.owner_id,
        "owner_name": owner.name if owner else None,
        "broker_id": row.broker_id,
        "broker_name": broker.name if broker else None,
        "broker_email": broker.email if broker else None,
        "status": row.status,
        "mandate_notes": row.mandate_notes,
        "assigned_at": row.assigned_at,
        "responded_at": row.responded_at,
        "ended_at": row.ended_at,
        "end_reason": row.end_reason,
    }


def _serialize_enquiry(db: Session, row: PropertyEnquiry) -> Dict[str, Any]:
    listing = db.get(PropertyListing, row.listing_id)
    user = db.get(User, row.user_id)
    return {
        "id": row.id,
        "listing_id": row.listing_id,
        "listing_title": listing.title if listing else None,
        "property_id": row.property_id,
        "owner_id": row.owner_id,
        "broker_id": row.broker_id,
        "user_id": row.user_id,
        "user_name": user.name if user else None,
        "enquiry_type": row.enquiry_type,
        "message": row.message,
        "preferred_date": row.preferred_date,
        "status": row.status,
        "response_note": row.response_note,
        "created_at": row.created_at,
    }


def _serialize_offer(db: Session, row: PropertyOffer) -> Dict[str, Any]:
    listing = db.get(PropertyListing, row.listing_id)
    buyer = db.get(User, row.buyer_user_id)
    return {
        "id": row.id,
        "listing_id": row.listing_id,
        "listing_title": listing.title if listing else None,
        "property_id": row.property_id,
        "owner_id": row.owner_id,
        "broker_id": row.broker_id,
        "buyer_user_id": row.buyer_user_id,
        "buyer_name": buyer.name if buyer else None,
        "offer_amount": float(row.offer_amount),
        "counter_amount": float(row.counter_amount) if row.counter_amount is not None else None,
        "message": row.message,
        "owner_comment": row.owner_comment,
        "status": row.status,
        "created_at": row.created_at,
        "decided_at": row.decided_at,
    }


def _serialize_deal(db: Session, row: Deal) -> Dict[str, Any]:
    prop = db.get(Property, row.property_id)
    buyer = db.get(User, row.buyer_user_id)
    return {
        "id": row.id,
        "offer_id": row.offer_id,
        "listing_id": row.listing_id,
        "property_id": row.property_id,
        "property_name": prop.title if prop else None,
        "owner_id": row.owner_id,
        "buyer_user_id": row.buyer_user_id,
        "buyer_name": buyer.name if buyer else None,
        "broker_id": row.broker_id,
        "deal_type": row.deal_type,
        "agreed_amount": float(row.agreed_amount),
        "status": row.status,
        "notes": row.notes,
        "created_at": row.created_at,
        "closed_at": row.closed_at,
    }


def _broker_property_ids(db: Session, broker_id: int) -> set[int]:
    return {
        r[0]
        for r in db.query(BrokerAssignment.property_id)
        .filter(BrokerAssignment.broker_id == broker_id, BrokerAssignment.status == "active")
        .all()
    }


# ---------- Listings ----------

@router.get("/listings")
def list_listings(
    purpose: Optional[str] = None,
    status: Optional[str] = None,
    mine_only: bool = False,
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=20, ge=1, le=100),
    db: Session = Depends(get_db),
    user: User = Depends(get_portal_user),
):
    c_role = canonical_role(user.role)
    q = db.query(PropertyListing)

    if c_role == "property_owner":
        q = q.filter(PropertyListing.owner_id == user.id)
    elif c_role == "broker":
        if mine_only:
            pids = _broker_property_ids(db, user.id)
            if not pids:
                return paginate_items([], page, page_size)
            q = q.filter(PropertyListing.property_id.in_(pids))
        else:
            q = q.filter(PropertyListing.status == "active")
    else:
        # Buyer / Tenant user & others see only published active listings
        q = q.filter(PropertyListing.status == "active")

    if purpose and purpose in ("sale", "rent", "both"):
        q = q.filter(PropertyListing.purpose.in_((purpose, "both")))
    if status and c_role == "property_owner":
        q = q.filter(PropertyListing.status == status)

    rows = q.order_by(PropertyListing.created_at.desc(), PropertyListing.id.desc()).all()
    return paginate_items([_serialize_listing(db, r) for r in rows], page, page_size)


@router.post("/listings", status_code=201)
def create_listing(
    data: ListingCreateIn,
    db: Session = Depends(get_db),
    user: User = Depends(require_canonical_roles("property_owner", "super_admin")),
):
    prop = assert_property_access(db, user, data.property_id)
    if data.unit_id is not None:
        unit = db.get(Unit, data.unit_id)
        if not unit or unit.property_id != prop.id:
            raise HTTPException(400, "Unit does not belong to this property")

    row = PropertyListing(
        property_id=prop.id,
        unit_id=data.unit_id,
        owner_id=prop.owner_id or user.id,
        purpose=data.purpose,
        status="active" if data.publish_now else "draft",
        title=data.title.strip(),
        description=(data.description or "").strip() or None,
        asking_price=data.asking_price,
        security_terms=(data.security_terms or "").strip() or None,
        currency=data.currency.strip().upper() or "AED",
        published_at=utc_now() if data.publish_now else None,
    )
    db.add(row)
    db.flush()
    if data.publish_now:
        _dispatch_marketplace_event_safe(
            db,
            {
                "event_type": "property_listing.updated",
                "idempotency_key": f"listing-upd:{row.id}:{uuid.uuid4().hex[:10]}",
                "property_id": row.property_id,
                "listing_id": row.id,
                "source": "marketplace_api",
                "payload": {"property_id": row.property_id, "listing_id": row.id, "status": row.status},
            },
            commit=False,
        )
    db.commit()
    db.refresh(row)
    return _serialize_listing(db, row)


@router.get("/listings/{listing_id}")
def get_listing(
    listing_id: int,
    db: Session = Depends(get_db),
    user: User = Depends(get_portal_user),
):
    row = db.get(PropertyListing, listing_id)
    if not row:
        raise HTTPException(404, "Listing not found")
    c_role = canonical_role(user.role)
    if row.status != "active" and c_role not in ("property_owner", "super_admin"):
        if c_role == "broker" and row.property_id in _broker_property_ids(db, user.id):
            return _serialize_listing(db, row)
        raise HTTPException(403, "Listing is not publicly available")
    if row.status != "active" and c_role == "property_owner" and row.owner_id != user.id:
        raise HTTPException(403, "Not your listing")
    return _serialize_listing(db, row)


@router.patch("/listings/{listing_id}")
def update_listing(
    listing_id: int,
    data: ListingUpdateIn,
    db: Session = Depends(get_db),
    user: User = Depends(require_canonical_roles("property_owner", "super_admin")),
):
    row = db.get(PropertyListing, listing_id)
    if not row:
        raise HTTPException(404, "Listing not found")
    if canonical_role(user.role) == "property_owner" and row.owner_id != user.id:
        raise HTTPException(403, "Only the listing owner can update this listing")
    for field in ("purpose", "title", "description", "asking_price", "security_terms", "currency", "status"):
        val = getattr(data, field)
        if val is not None:
            setattr(row, field, val)
    if data.status == "active" and row.published_at is None:
        row.published_at = utc_now()
    db.flush()
    if row.status == "active":
        _dispatch_marketplace_event_safe(
            db,
            {
                "event_type": "property_listing.updated",
                "idempotency_key": f"listing-upd:{row.id}:{uuid.uuid4().hex[:10]}",
                "property_id": row.property_id,
                "listing_id": row.id,
                "source": "marketplace_api",
                "payload": {"property_id": row.property_id, "listing_id": row.id, "status": row.status},
            },
            commit=False,
        )
    db.commit()
    db.refresh(row)
    return _serialize_listing(db, row)


@router.post("/listings/{listing_id}/publish")
def publish_listing(
    listing_id: int,
    db: Session = Depends(get_db),
    user: User = Depends(require_canonical_roles("property_owner", "super_admin")),
):
    row = db.get(PropertyListing, listing_id)
    if not row:
        raise HTTPException(404, "Listing not found")
    if canonical_role(user.role) == "property_owner" and row.owner_id != user.id:
        raise HTTPException(403, "Only the listing owner can publish")
    row.status = "active"
    row.published_at = utc_now()
    db.flush()
    _dispatch_marketplace_event_safe(
        db,
        {
            "event_type": "property_listing.updated",
            "idempotency_key": f"listing-upd:{row.id}:{uuid.uuid4().hex[:10]}",
            "property_id": row.property_id,
            "listing_id": row.id,
            "source": "marketplace_api",
            "payload": {"property_id": row.property_id, "listing_id": row.id, "status": row.status},
        },
        commit=False,
    )
    db.commit()
    db.refresh(row)
    return _serialize_listing(db, row)


@router.post("/listings/{listing_id}/pause")
def pause_listing(
    listing_id: int,
    db: Session = Depends(get_db),
    user: User = Depends(require_canonical_roles("property_owner", "super_admin")),
):
    row = db.get(PropertyListing, listing_id)
    if not row:
        raise HTTPException(404, "Listing not found")
    if canonical_role(user.role) == "property_owner" and row.owner_id != user.id:
        raise HTTPException(403, "Only the listing owner can pause")
    row.status = "paused"
    db.commit()
    db.refresh(row)
    return _serialize_listing(db, row)


# ---------- Broker Management ----------

@router.get("/owner/brokers")
def list_owner_brokers(
    db: Session = Depends(get_db),
    user: User = Depends(require_canonical_roles("property_owner", "super_admin")),
):
    brokers = db.query(User).filter(User.role == Role.broker, User.is_active.is_(True)).all()
    items = []
    for b in brokers:
        br = db.get(Broker, b.id)
        items.append(
            {
                "id": b.id,
                "name": b.name,
                "email": b.email,
                "phone": b.phone,
                "agency_name": br.agency_name if br else None,
                "license_number": br.license_number if br else None,
                "specialization": br.specialization if br else None,
                "city": br.city if br else None,
            }
        )
    return paginate_items(items, 1, 200)


@router.post("/owner/brokers/invite", status_code=201)
def invite_broker(
    data: BrokerInviteIn,
    db: Session = Depends(get_db),
    user: User = Depends(require_canonical_roles("property_owner", "super_admin")),
):
    email = data.email.lower()
    broker_user = db.query(User).filter(User.email == email).first()
    if not broker_user:
        temp_pw = f"Br@{secrets.token_urlsafe(8)}"
        broker_user = User(
            name=data.name.strip(),
            email=email,
            phone=(data.phone or "").strip() or None,
            password_hash=hash_password(temp_pw),
            role=Role.broker,
            is_active=True,
        )
        db.add(broker_user)
        db.flush()
        prof = get_or_create_portal_profile(db, broker_user.id)
        prof.company_name = (data.agency_name or "").strip() or None
        prof.rera_id = (data.license_number or "").strip() or None
        prof.specialization = (data.specialization or "").strip() or None
        get_or_create_notification_prefs(db, broker_user.id)
        sync_role_table(db, broker_user)
    elif canonical_role(broker_user.role) != "broker":
        raise HTTPException(409, "Existing account with this email is not a broker")

    created: List[BrokerAssignment] = []
    for pid in data.property_ids:
        prop = assert_property_access(db, user, pid)
        ba = BrokerAssignment(
            property_id=prop.id,
            owner_id=prop.owner_id or user.id,
            broker_id=broker_user.id,
            status="invited",
            mandate_notes=(data.mandate_notes or "").strip() or None,
        )
        db.add(ba)
        db.flush()
        created.append(ba)
        create_notification(
            db,
            user_id=broker_user.id,
            title=f"Broker Mandate Invitation: {prop.title}",
            message=f"{user.name} invited you to market {prop.title}.",
            notif_type="info",
            entity_type="broker_assignment",
            entity_id=ba.id,
        )

    db.commit()
    return {
        "broker": {"id": broker_user.id, "name": broker_user.name, "email": broker_user.email},
        "assignments": [_serialize_ba(db, a) for a in created],
    }


@router.post("/properties/{property_id}/broker-assignments", status_code=201)
def assign_broker_to_property(
    property_id: int,
    data: BrokerAssignIn,
    db: Session = Depends(get_db),
    user: User = Depends(require_canonical_roles("property_owner", "super_admin")),
):
    prop = assert_property_access(db, user, property_id)
    broker = db.get(User, data.broker_id)
    if not broker or canonical_role(broker.role) != "broker":
        raise HTTPException(400, "Target user must have broker role")

    lock_property_row(db, prop.id)
    eff_owner_id = prop.owner_id or user.id
    _supersede_active_brokers(
        db,
        property_id=prop.id,
        new_broker_id=broker.id,
        owner_id=eff_owner_id,
    )

    ba = BrokerAssignment(
        property_id=prop.id,
        listing_id=data.listing_id,
        owner_id=eff_owner_id,
        broker_id=broker.id,
        status="active",
        mandate_notes=(data.mandate_notes or "").strip() or None,
    )
    db.add(ba)
    db.flush()
    handle_assignment_activated(
        db,
        property_id=prop.id,
        broker_id=broker.id,
        owner_id=ba.owner_id,
    )
    _dispatch_marketplace_event_safe(
        db,
        {
            "event_type": "broker_assignment.activated",
            "idempotency_key": f"ba-act:{ba.id}",
            "property_id": prop.id,
            "assignment_id": ba.id,
            "broker_id": broker.id,
            "listing_id": data.listing_id,
            "source": "marketplace_api",
            "payload": {"property_id": prop.id, "assignment_id": ba.id, "broker_id": broker.id},
        },
        commit=False,
    )
    create_notification(
        db,
        user_id=broker.id,
        title=f"Assigned to Market: {prop.title}",
        message=f"{user.name} assigned you to market {prop.title}.",
        notif_type="success",
        entity_type="broker_assignment",
        entity_id=ba.id,
    )
    db.commit()
    db.refresh(ba)
    return _serialize_ba(db, ba)


@router.get("/broker-assignments")
def list_broker_assignments(
    status: Optional[str] = None,
    include_history: bool = True,
    db: Session = Depends(get_db),
    user: User = Depends(require_canonical_roles("property_owner", "broker", "super_admin")),
):
    c_role = canonical_role(user.role)
    q = db.query(BrokerAssignment)
    if c_role == "property_owner":
        q = q.filter(BrokerAssignment.owner_id == user.id)
    elif c_role == "broker":
        q = q.filter(BrokerAssignment.broker_id == user.id)
    if status:
        q = q.filter(BrokerAssignment.status == status)
    elif not include_history:
        q = q.filter(BrokerAssignment.status.in_(("invited", "active")))
    rows = q.order_by(BrokerAssignment.assigned_at.desc(), BrokerAssignment.id.desc()).all()
    return paginate_items([_serialize_ba(db, r) for r in rows], 1, 200)


@router.patch("/broker-assignments/{assignment_id}")
def respond_broker_assignment(
    assignment_id: int,
    data: BrokerAssignmentRespondIn,
    db: Session = Depends(get_db),
    user: User = Depends(require_canonical_roles("broker", "super_admin")),
):
    row = db.get(BrokerAssignment, assignment_id)
    if not row:
        raise HTTPException(404, "Broker assignment not found")
    if canonical_role(user.role) == "broker" and row.broker_id != user.id:
        raise HTTPException(403, "You can only respond to your own invitations")
    if row.status != "invited":
        raise HTTPException(409, "Only pending invitations can be accepted or declined")
    if data.status == "active":
        lock_property_row(db, row.property_id)
        _supersede_active_brokers(
            db,
            property_id=row.property_id,
            new_broker_id=row.broker_id,
            owner_id=row.owner_id,
            exclude_assignment_id=row.id,
        )
    row.status = data.status
    row.responded_at = utc_now()
    db.flush()
    if data.status == "active":
        handle_assignment_activated(
            db,
            property_id=row.property_id,
            broker_id=row.broker_id,
            owner_id=row.owner_id,
        )
        _dispatch_marketplace_event_safe(
            db,
            {
                "event_type": "broker_assignment.activated",
                "idempotency_key": f"ba-act:{row.id}",
                "property_id": row.property_id,
                "assignment_id": row.id,
                "broker_id": row.broker_id,
                "listing_id": row.listing_id,
                "source": "marketplace_api",
                "payload": {"property_id": row.property_id, "assignment_id": row.id, "broker_id": row.broker_id},
            },
            commit=False,
        )
    create_notification(
        db,
        user_id=row.owner_id,
        title=f"Broker invitation {data.status}",
        message=f"{user.name} {data.status} your broker mandate.",
        notif_type="success" if data.status == "active" else "warning",
        entity_type="broker_assignment",
        entity_id=row.id,
    )
    db.commit()
    db.refresh(row)
    return _serialize_ba(db, row)


@router.post("/broker-assignments/{assignment_id}/end")
def end_broker_assignment(
    assignment_id: int,
    data: BrokerAssignmentEndIn,
    db: Session = Depends(get_db),
    user: User = Depends(require_canonical_roles("property_owner", "super_admin")),
):
    row = db.get(BrokerAssignment, assignment_id)
    if not row:
        raise HTTPException(404, "Broker assignment not found")
    if canonical_role(user.role) == "property_owner" and row.owner_id != user.id:
        raise HTTPException(403, "Only the owner can end this broker assignment")
    was_active = row.status == "active"
    prev_broker_id = row.broker_id
    row.status = data.status
    row.ended_at = utc_now()
    row.end_reason = (data.end_reason or "").strip() or None
    db.flush()
    if was_active:
        handle_assignment_ended(
            db,
            property_id=row.property_id,
            previous_broker_id=prev_broker_id,
            owner_id=row.owner_id,
        )
    db.commit()
    db.refresh(row)
    return _serialize_ba(db, row)


@router.get("/broker/dashboard")
def broker_dashboard(
    db: Session = Depends(get_db),
    user: User = Depends(require_canonical_roles("broker", "super_admin")),
):
    pids = _broker_property_ids(db, user.id)
    assigned_listings = (
        db.query(PropertyListing).filter(PropertyListing.property_id.in_(pids)).count()
        if pids
        else 0
    )
    pending_invites = (
        db.query(BrokerAssignment)
        .filter(BrokerAssignment.broker_id == user.id, BrokerAssignment.status == "invited")
        .count()
    )
    open_enquiries = (
        db.query(PropertyEnquiry)
        .filter(PropertyEnquiry.broker_id == user.id, PropertyEnquiry.status.in_(("new", "contacted", "scheduled")))
        .count()
    )
    active_deals = (
        db.query(Deal)
        .filter(Deal.broker_id == user.id, Deal.status.in_(("initiated", "documents_pending")))
        .count()
    )
    active_clients = (
        db.query(PropertyEnquiry.user_id)
        .filter(PropertyEnquiry.broker_id == user.id)
        .distinct()
        .count()
    )
    return {
        "kpis": {
            "assigned_listings": assigned_listings,
            "pending_invitations": pending_invites,
            "active_clients": active_clients,
            "open_enquiries": open_enquiries,
            "active_deals": active_deals,
        }
    }


# ---------- Saved Properties (User app) ----------

@router.post("/listings/{listing_id}/save", status_code=201)
def save_listing(
    listing_id: int,
    db: Session = Depends(get_db),
    user: User = Depends(get_portal_user),
):
    listing = db.get(PropertyListing, listing_id)
    if not listing or listing.status != "active":
        raise HTTPException(404, "Active listing not found")
    existing = db.query(SavedProperty).filter_by(user_id=user.id, listing_id=listing_id).first()
    if not existing:
        existing = SavedProperty(user_id=user.id, listing_id=listing_id)
        db.add(existing)
        db.commit()
    return {"saved": True, "listing_id": listing_id}


@router.delete("/listings/{listing_id}/save")
def unsave_listing(
    listing_id: int,
    db: Session = Depends(get_db),
    user: User = Depends(get_portal_user),
):
    row = db.query(SavedProperty).filter_by(user_id=user.id, listing_id=listing_id).first()
    if row:
        db.delete(row)
        db.commit()
    return {"saved": False, "listing_id": listing_id}


@router.get("/users/me/saved-listings")
def get_saved_listings(
    db: Session = Depends(get_db),
    user: User = Depends(get_portal_user),
):
    saved_ids = [r[0] for r in db.query(SavedProperty.listing_id).filter_by(user_id=user.id).all()]
    rows = (
        db.query(PropertyListing).filter(PropertyListing.id.in_(saved_ids)).all()
        if saved_ids
        else []
    )
    return paginate_items([_serialize_listing(db, r) for r in rows], 1, 100)


# ---------- Enquiries & Viewings ----------

@router.post("/listings/{listing_id}/enquiries", status_code=201)
def create_enquiry(
    listing_id: int,
    data: EnquiryCreateIn,
    db: Session = Depends(get_db),
    user: User = Depends(get_portal_user),
):
    listing = db.get(PropertyListing, listing_id)
    if not listing or listing.status != "active":
        raise HTTPException(404, "Active listing not found")
    ctx = resolve_marketplace_handler(db, listing.property_id, raise_http_on_missing=False)
    assigned_broker_id = ctx.broker_id if (ctx and ctx.handler_role == "broker") else None
    row = PropertyEnquiry(
        listing_id=listing.id,
        property_id=listing.property_id,
        owner_id=listing.owner_id,
        broker_id=assigned_broker_id,
        user_id=user.id,
        enquiry_type=data.enquiry_type,
        message=data.message.strip(),
        preferred_date=data.preferred_date,
        status="new",
    )
    db.add(row)
    db.flush()
    create_notification(
        db,
        user_id=listing.owner_id,
        title=f"New {data.enquiry_type} enquiry",
        message=f"{user.name} enquired about {listing.title}.",
        notif_type="info",
        entity_type="enquiry",
        entity_id=row.id,
    )
    if assigned_broker_id is not None:
        create_notification(
            db,
            user_id=assigned_broker_id,
            title=f"New lead: {listing.title}",
            message=f"{user.name} sent a {data.enquiry_type} enquiry.",
            notif_type="info",
            entity_type="enquiry",
            entity_id=row.id,
        )
    _dispatch_marketplace_event_safe(
        db,
        {
            "event_type": "enquiry.created",
            "idempotency_key": f"enq-created:{row.id}",
            "property_id": listing.property_id,
            "listing_id": listing.id,
            "enquiry_id": row.id,
            "source": "marketplace_api",
            "payload": {
                "enquiry_id": row.id,
                "listing_id": listing.id,
                "property_id": listing.property_id,
                "enquiry_type": row.enquiry_type,
                "preferred_date": row.preferred_date.isoformat() if row.preferred_date else None,
            },
        },
        commit=False,
    )
    if data.enquiry_type == "viewing":
        _dispatch_marketplace_event_safe(
            db,
            {
                "event_type": "viewing.requested",
                "idempotency_key": f"view-req:enq:{row.id}",
                "property_id": listing.property_id,
                "listing_id": listing.id,
                "enquiry_id": row.id,
                "source": "marketplace_api",
                "payload": {
                    "property_id": listing.property_id,
                    "listing_id": listing.id,
                    "enquiry_id": row.id,
                    "client_user_id": user.id,
                    "client_reference": f"user-{user.id}",
                    "preferred_date": row.preferred_date.isoformat() if row.preferred_date else None,
                    "client_notes": row.message[:500],
                },
            },
            commit=False,
        )
    db.commit()
    db.refresh(row)
    return _serialize_enquiry(db, row)


@router.get("/enquiries")
def list_enquiries(
    status: Optional[str] = None,
    db: Session = Depends(get_db),
    user: User = Depends(get_portal_user),
):
    c_role = canonical_role(user.role)
    q = db.query(PropertyEnquiry)
    if c_role == "property_owner":
        q = q.filter(PropertyEnquiry.owner_id == user.id)
    elif c_role == "broker":
        q = q.filter(PropertyEnquiry.broker_id == user.id)
    else:
        q = q.filter(PropertyEnquiry.user_id == user.id)
    if status:
        q = q.filter(PropertyEnquiry.status == status)
    rows = q.order_by(PropertyEnquiry.created_at.desc(), PropertyEnquiry.id.desc()).all()
    return paginate_items([_serialize_enquiry(db, r) for r in rows], 1, 100)


@router.patch("/enquiries/{enquiry_id}")
def update_enquiry(
    enquiry_id: int,
    data: EnquiryUpdateIn,
    db: Session = Depends(get_db),
    user: User = Depends(require_canonical_roles("property_owner", "broker", "super_admin")),
):
    row = db.get(PropertyEnquiry, enquiry_id)
    if not row:
        raise HTTPException(404, "Enquiry not found")
    c_role = canonical_role(user.role)
    if c_role == "property_owner" and row.owner_id != user.id:
        raise HTTPException(403, "Not authorized for this enquiry")
    if c_role == "broker" and row.broker_id != user.id:
        raise HTTPException(403, "Not authorized for this enquiry")
    for field in ("status", "response_note", "preferred_date"):
        val = getattr(data, field)
        if val is not None:
            setattr(row, field, val)
    db.commit()
    db.refresh(row)
    return _serialize_enquiry(db, row)


# ---------- Offers & Deals ----------

@router.post("/listings/{listing_id}/offers", status_code=201)
def create_offer(
    listing_id: int,
    data: OfferCreateIn,
    db: Session = Depends(get_db),
    user: User = Depends(get_portal_user),
):
    listing = db.get(PropertyListing, listing_id)
    if not listing or listing.status != "active":
        raise HTTPException(404, "Active listing not found")
    c_role = canonical_role(user.role)
    active_ba = (
        db.query(BrokerAssignment)
        .filter(BrokerAssignment.property_id == listing.property_id, BrokerAssignment.status == "active")
        .order_by(BrokerAssignment.assigned_at.desc())
        .first()
    )
    if c_role == "broker":
        if not active_ba or active_ba.broker_id != user.id:
            raise HTTPException(403, "Only the assigned broker can submit a client offer")
        buyer_id = data.buyer_user_id or user.id
        broker_id = user.id
    else:
        buyer_id = user.id
        broker_id = active_ba.broker_id if active_ba else None

    row = PropertyOffer(
        listing_id=listing.id,
        property_id=listing.property_id,
        owner_id=listing.owner_id,
        broker_id=broker_id,
        buyer_user_id=buyer_id,
        offer_amount=data.offer_amount,
        message=(data.message or "").strip() or None,
        status="pending",
    )
    db.add(row)
    db.flush()
    create_notification(
        db,
        user_id=listing.owner_id,
        title=f"New Offer on {listing.title}",
        message=f"Offer of {listing.currency} {data.offer_amount:,.0f} submitted.",
        notif_type="info",
        entity_type="offer",
        entity_id=row.id,
    )
    db.commit()
    db.refresh(row)
    return _serialize_offer(db, row)


@router.get("/offers")
def list_offers(
    status: Optional[str] = None,
    db: Session = Depends(get_db),
    user: User = Depends(get_portal_user),
):
    c_role = canonical_role(user.role)
    q = db.query(PropertyOffer)
    if c_role == "property_owner":
        q = q.filter(PropertyOffer.owner_id == user.id)
    elif c_role == "broker":
        q = q.filter(PropertyOffer.broker_id == user.id)
    else:
        q = q.filter(PropertyOffer.buyer_user_id == user.id)
    if status:
        q = q.filter(PropertyOffer.status == status)
    rows = q.order_by(PropertyOffer.created_at.desc(), PropertyOffer.id.desc()).all()
    return paginate_items([_serialize_offer(db, r) for r in rows], 1, 100)


@router.post("/offers/{offer_id}/accept")
def accept_offer(
    offer_id: int,
    data: OfferDecisionIn,
    db: Session = Depends(get_db),
    user: User = Depends(require_canonical_roles("property_owner", "super_admin")),
):
    row = db.get(PropertyOffer, offer_id)
    if not row:
        raise HTTPException(404, "Offer not found")
    if canonical_role(user.role) == "property_owner" and row.owner_id != user.id:
        raise HTTPException(403, "Only the property owner can accept offers")
    if row.status not in ("pending", "countered"):
        raise HTTPException(409, "Offer can no longer be accepted")

    listing = db.get(PropertyListing, row.listing_id)
    row.status = "accepted"
    row.owner_comment = (data.comment or "").strip() or None
    row.decided_at = utc_now()
    if listing:
        listing.status = "under_offer"

    deal = Deal(
        offer_id=row.id,
        listing_id=row.listing_id,
        property_id=row.property_id,
        owner_id=row.owner_id,
        buyer_user_id=row.buyer_user_id,
        broker_id=row.broker_id,
        deal_type="sale" if (listing and listing.purpose == "sale") else "rent",
        agreed_amount=row.counter_amount or row.offer_amount,
        status="initiated",
    )
    db.add(deal)
    db.flush()
    cancel_followups_for_client_property(
        db,
        property_id=row.property_id,
        buyer_user_id=row.buyer_user_id,
        reason=f"Offer #{row.id} accepted; Deal #{deal.id} initiated.",
        commit=False,
    )
    _dispatch_marketplace_event_safe(
        db,
        {
            "event_type": "transaction.confirmed",
            "idempotency_key": f"deal-conf:{deal.id}",
            "property_id": deal.property_id,
            "listing_id": deal.listing_id,
            "offer_id": row.id,
            "deal_id": deal.id,
            "source": "marketplace_api",
            "payload": {
                "deal_id": deal.id,
                "offer_id": row.id,
                "listing_id": deal.listing_id,
                "property_id": deal.property_id,
            },
        },
        commit=False,
    )
    create_notification(
        db,
        user_id=row.buyer_user_id,
        title="Your Offer Was Accepted!",
        message=f"Deal #{deal.id} initiated for {listing.title if listing else 'property'}.",
        notif_type="success",
        entity_type="deal",
        entity_id=deal.id,
    )
    db.commit()
    db.refresh(row)
    db.refresh(deal)
    from app.services.transaction_service import create_transaction_from_offer, serialize_transaction

    tx, _ = create_transaction_from_offer(
        db,
        offer_id=row.id,
        actor_user=user,
        deal_id=deal.id,
        auto_confirm_owner=True,
    )
    return {
        "offer": _serialize_offer(db, row),
        "deal": _serialize_deal(db, deal),
        "transaction": serialize_transaction(db, tx),
    }


@router.post("/offers/{offer_id}/counter")
def counter_offer(
    offer_id: int,
    data: OfferDecisionIn,
    db: Session = Depends(get_db),
    user: User = Depends(require_canonical_roles("property_owner", "super_admin")),
):
    row = db.get(PropertyOffer, offer_id)
    if not row:
        raise HTTPException(404, "Offer not found")
    if canonical_role(user.role) == "property_owner" and row.owner_id != user.id:
        raise HTTPException(403, "Only the property owner can counter offers")
    if not data.counter_amount:
        raise HTTPException(422, "counter_amount is required")
    row.status = "countered"
    row.counter_amount = data.counter_amount
    row.owner_comment = (data.comment or "").strip() or None
    db.commit()
    db.refresh(row)
    return _serialize_offer(db, row)


@router.post("/offers/{offer_id}/reject")
def reject_offer(
    offer_id: int,
    data: OfferDecisionIn,
    db: Session = Depends(get_db),
    user: User = Depends(require_canonical_roles("property_owner", "super_admin")),
):
    row = db.get(PropertyOffer, offer_id)
    if not row:
        raise HTTPException(404, "Offer not found")
    if canonical_role(user.role) == "property_owner" and row.owner_id != user.id:
        raise HTTPException(403, "Only the property owner can reject offers")
    row.status = "rejected"
    row.owner_comment = (data.comment or "").strip() or None
    row.decided_at = utc_now()
    db.commit()
    db.refresh(row)
    return _serialize_offer(db, row)


@router.post("/offers/{offer_id}/withdraw")
def withdraw_offer(
    offer_id: int,
    db: Session = Depends(get_db),
    user: User = Depends(get_portal_user),
):
    row = db.get(PropertyOffer, offer_id)
    if not row:
        raise HTTPException(404, "Offer not found")
    if row.buyer_user_id != user.id:
        raise HTTPException(403, "Only the buyer/tenant who submitted the offer can withdraw it")
    row.status = "withdrawn"
    row.decided_at = utc_now()
    db.commit()
    db.refresh(row)
    return _serialize_offer(db, row)


@router.get("/deals")
def list_deals(
    db: Session = Depends(get_db),
    user: User = Depends(get_portal_user),
):
    c_role = canonical_role(user.role)
    q = db.query(Deal)
    if c_role == "property_owner":
        q = q.filter(Deal.owner_id == user.id)
    elif c_role == "broker":
        q = q.filter(Deal.broker_id == user.id)
    else:
        q = q.filter(Deal.buyer_user_id == user.id)
    rows = q.order_by(Deal.created_at.desc(), Deal.id.desc()).all()
    return paginate_items([_serialize_deal(db, r) for r in rows], 1, 100)


@router.patch("/deals/{deal_id}")
def update_deal(
    deal_id: int,
    data: DealUpdateIn,
    db: Session = Depends(get_db),
    user: User = Depends(require_canonical_roles("property_owner", "broker", "super_admin")),
):
    row = db.get(Deal, deal_id)
    if not row:
        raise HTTPException(404, "Deal not found")
    c_role = canonical_role(user.role)
    if c_role == "property_owner" and row.owner_id != user.id:
        raise HTTPException(403, "Not authorized for this deal")
    if c_role == "broker" and row.broker_id != user.id:
        raise HTTPException(403, "Not authorized for this deal")
    if data.status:
        row.status = data.status
        if data.status == "completed":
            row.closed_at = utc_now()
            listing = db.get(PropertyListing, row.listing_id)
            if listing:
                listing.status = "closed"
    if data.notes is not None:
        row.notes = data.notes.strip() or None
    db.commit()
    db.refresh(row)
    return _serialize_deal(db, row)


# ---------- Unified User (Buyer / Tenant) Home Summary ----------

@router.get("/users/me/summary")
def user_home_summary(
    db: Session = Depends(get_db),
    user: User = Depends(get_portal_user),
):
    """Single source of truth for the unified `user` app (Buyer + Tenant in one account).

    - `is_active_tenant=True` unlocks **My Home / Maintenance** while keeping marketplace open.
    - Moving out (`status='ended'`) turns `is_active_tenant=False` without logging the user out.
    """
    active_occs = (
        db.query(TenantOccupancy)
        .filter(TenantOccupancy.tenant_id == user.id, TenantOccupancy.status == "active")
        .all()
    )
    past_occs = (
        db.query(TenantOccupancy)
        .filter(TenantOccupancy.tenant_id == user.id, TenantOccupancy.status != "active")
        .all()
    )
    return {
        "user_id": user.id,
        "role": canonical_role(user.role),
        "is_active_tenant": len(active_occs) > 0,
        "active_occupancies": [
            {
                "id": o.id,
                "property_id": o.property_id,
                "unit_id": o.unit_id,
                "move_in_date": o.move_in_date,
                "status": o.status,
            }
            for o in active_occs
        ],
        "past_occupancies_count": len(past_occs),
        "saved_listings_count": db.query(SavedProperty).filter_by(user_id=user.id).count(),
        "enquiries_count": db.query(PropertyEnquiry).filter_by(user_id=user.id).count(),
        "offers_count": db.query(PropertyOffer).filter_by(buyer_user_id=user.id).count(),
        "deals_count": db.query(Deal).filter_by(buyer_user_id=user.id).count(),
    }


# ---------- Property Gallery Images (4-5 images, Owner or Assigned Broker) ----------

_PROPERTY_IMAGES_DIR = Path("uploads") / "property_images"
_ALLOWED_IMAGE_TYPES = {"image/jpeg", "image/png", "image/webp"}
_MAX_IMAGES_PER_PROPERTY = 5
_MAX_IMAGE_BYTES = 8 * 1024 * 1024  # 8 MB


def _assert_owner_or_assigned_broker(db: Session, user: User, property_id: int) -> Property:
    prop = db.get(Property, property_id)
    if not prop:
        raise HTTPException(404, "Property not found")
    c_role = canonical_role(user.role)
    if c_role == "super_admin":
        return prop
    if c_role == "property_owner" and prop.owner_id == user.id:
        return prop
    if c_role == "broker" and prop.id in _broker_property_ids(db, user.id):
        return prop
    raise HTTPException(403, "Only the property owner or assigned broker can manage property images")


@router.get("/properties/{property_id}/images")
def list_property_images(
    property_id: int,
    db: Session = Depends(get_db),
    _: User = Depends(get_portal_user),
):
    prop = db.get(Property, property_id)
    if not prop:
        raise HTTPException(404, "Property not found")
    rows = (
        db.query(PropertyImage)
        .filter(PropertyImage.property_id == property_id)
        .order_by(PropertyImage.sort_order.asc(), PropertyImage.id.asc())
        .all()
    )
    return {
        "items": [
            {
                "id": r.id,
                "property_id": r.property_id,
                "filename": r.filename,
                "mime_type": r.mime_type,
                "size_bytes": r.size_bytes,
                "sort_order": r.sort_order,
                "created_at": r.created_at,
            }
            for r in rows
        ],
        "count": len(rows),
        "max_allowed": _MAX_IMAGES_PER_PROPERTY,
    }


@router.post("/properties/{property_id}/images", status_code=201)
async def upload_property_images(
    property_id: int,
    files: List[UploadFile] = File(...),
    db: Session = Depends(get_db),
    user: User = Depends(get_portal_user),
):
    """Upload up to 5 gallery photos (JPEG/PNG/WebP) for a property."""
    _assert_owner_or_assigned_broker(db, user, property_id)
    existing_count = db.query(PropertyImage).filter_by(property_id=property_id).count()
    if existing_count + len(files) > _MAX_IMAGES_PER_PROPERTY:
        raise HTTPException(
            400,
            f"Maximum {_MAX_IMAGES_PER_PROPERTY} images allowed per property (currently {existing_count}).",
        )

    _PROPERTY_IMAGES_DIR.mkdir(parents=True, exist_ok=True)
    saved: List[PropertyImage] = []
    for idx, f in enumerate(files):
        content_type = (f.content_type or "").lower()
        if content_type not in _ALLOWED_IMAGE_TYPES:
            raise HTTPException(415, f"Unsupported image type: {content_type}. Use JPEG, PNG, or WebP.")
        raw = await f.read()
        if len(raw) > _MAX_IMAGE_BYTES:
            raise HTTPException(413, f"Image '{f.filename}' exceeds 8 MB limit.")
        ext = {"image/jpeg": ".jpg", "image/png": ".png", "image/webp": ".webp"}[content_type]
        key = f"prop_{property_id}_{uuid.uuid4().hex}{ext}"
        dest = _PROPERTY_IMAGES_DIR / key
        dest.write_bytes(raw)
        rec = PropertyImage(
            property_id=property_id,
            uploaded_by_user_id=user.id,
            filename=(f.filename or key)[:255],
            storage_key=str(dest),
            mime_type=content_type,
            size_bytes=len(raw),
            sort_order=existing_count + idx,
        )
        db.add(rec)
        saved.append(rec)

    db.commit()
    for r in saved:
        db.refresh(r)
    return {
        "uploaded": len(saved),
        "total": existing_count + len(saved),
        "items": [
            {
                "id": r.id,
                "property_id": r.property_id,
                "filename": r.filename,
                "mime_type": r.mime_type,
                "size_bytes": r.size_bytes,
                "sort_order": r.sort_order,
            }
            for r in saved
        ],
    }


@router.delete("/properties/{property_id}/images/{image_id}")
def delete_property_image(
    property_id: int,
    image_id: int,
    db: Session = Depends(get_db),
    user: User = Depends(get_portal_user),
):
    _assert_owner_or_assigned_broker(db, user, property_id)
    rec = db.query(PropertyImage).filter_by(id=image_id, property_id=property_id).first()
    if not rec:
        raise HTTPException(404, "Property image not found")
    try:
        p = Path(rec.storage_key)
        if p.exists():
            p.unlink()
    except OSError:
        pass
    db.delete(rec)
    db.commit()
    return {"deleted": True, "id": image_id}

