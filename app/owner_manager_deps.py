"""Shared authentication, canonical role normalization, row-level scoping,
notification helpers, and read-only AI snapshot bridges for the Owner & Manager
`/api/v1` API routers.
"""

from __future__ import annotations

from contextlib import contextmanager
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
import math
from threading import RLock
from typing import Any, Dict, Iterator, List, Literal, Optional, Sequence, Set
import uuid

import jwt
from fastapi import Depends, HTTPException
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from sqlalchemy.orm import Session

from app.config import settings
from app.database import get_db
from app.deps import decode_access_token, is_token_revoked, revoke_token_payload
from app.models import (
    Lease,
    MaintenanceRequest,
    ManagementAuthority,
    Property,
    Role,
    Unit,
    User,
)
from app.owner_manager_models import (
    Broker,
    ManagerAssignment,
    Notification,
    NotificationPreference,
    Owner,
    PropertyManager,
    RevokedToken,
    Technician,
    Tenant,
    TenantOccupancy,
    UserPortalProfile,
    utc_now,
)
from app.pro_models import JobExtra

bearer = HTTPBearer()

LEGACY_TO_CANONICAL_ROLE: Dict[str, str] = {
    Role.owner.value: "property_owner",
    Role.manager.value: "property_manager",
    Role.tenant.value: "tenant",
    Role.service_provider.value: "technician",
    Role.super_admin.value: "super_admin",
    Role.admin.value: "super_admin",
    Role.agent.value: "agent",
    Role.broker.value: "broker",
}

CANONICAL_TO_LEGACY_ROLE: Dict[str, Role] = {
    "property_owner": Role.owner,
    "property_manager": Role.manager,
    "tenant": Role.tenant,
    "user": Role.tenant,
    "broker": Role.broker,
    "technician": Role.service_provider,
    "super_admin": Role.super_admin,
}

TIER_BACKEND_TO_CANONICAL: Dict[str, str] = {
    "Tier 1 - Critical": "tier_1",
    "Tier 2 - Urgent": "tier_2",
    "Tier 3 - Routine": "tier_3",
    "tier_1": "tier_1",
    "tier_2": "tier_2",
    "tier_3": "tier_3",
}


def canonical_role(role: Any) -> str:
    raw = role.value if isinstance(role, Role) else str(role)
    return LEGACY_TO_CANONICAL_ROLE.get(raw, raw)


def normalize_tier(raw: Optional[str]) -> Optional[str]:
    if not raw:
        return None
    return TIER_BACKEND_TO_CANONICAL.get(str(raw).strip(), str(raw).strip().lower())


def create_portal_token(user_id: int, role: Any) -> str:
    """Create HS256 JWT with `jti` for server-side logout revocation support."""
    role_value = role.value if isinstance(role, Role) else str(role)
    now = datetime.now(timezone.utc)
    exp = now + timedelta(minutes=settings.TOKEN_EXPIRE_MINUTES)
    payload = {
        "sub": str(user_id),
        "role": role_value,
        "canonical_role": canonical_role(role_value),
        "jti": uuid.uuid4().hex,
        "exp": exp,
    }
    return jwt.encode(payload, settings.SECRET_KEY, algorithm=settings.ALGORITHM)


def decode_portal_token(token: str) -> Dict[str, Any]:
    return decode_access_token(token)


def get_portal_user(
    cred: HTTPAuthorizationCredentials = Depends(bearer),
    db: Session = Depends(get_db),
) -> User:
    payload = decode_portal_token(cred.credentials)
    try:
        uid = int(payload["sub"])
    except (KeyError, ValueError, TypeError):
        raise HTTPException(401, "Invalid or expired token")

    if is_token_revoked(db, payload.get("jti")):
        raise HTTPException(401, "Token has been revoked")

    user = db.get(User, uid)
    if not user or not user.is_active:
        raise HTTPException(401, "User not found or inactive")
    return user


def require_canonical_roles(*allowed_roles: str):
    allowed = set(allowed_roles)

    def _checker(user: User = Depends(get_portal_user)) -> User:
        if canonical_role(user.role) not in allowed:
            raise HTTPException(403, "Permission denied for this role")
        return user

    return _checker


def get_or_create_portal_profile(db: Session, user_id: int) -> UserPortalProfile:
    profile = db.get(UserPortalProfile, user_id)
    if not profile:
        profile = UserPortalProfile(user_id=user_id)
        db.add(profile)
        db.flush()
    return profile


def sync_role_table(db: Session, user: User) -> None:
    """Keep dedicated role table (`owners`/`property_managers`/`tenants`/`technicians`)
    in sync with `users` + `user_portal_profiles` (works on both SQLite and MySQL).
    """
    profile = db.get(UserPortalProfile, user.id)
    role_val = user.role.value if isinstance(user.role, Role) else str(user.role)

    if role_val == "owner":
        row = db.get(Owner, user.id)
        if not row:
            row = Owner(user_id=user.id, name=user.name, email=user.email)
            db.add(row)
        row.name = user.name
        row.email = user.email
        row.phone = user.phone
        row.is_active = bool(user.is_active)
        if profile:
            row.company_name = profile.company_name
            row.rera_owner_id = profile.rera_id
            row.city = profile.city
            row.timezone = profile.timezone
            row.approval_threshold_aed = profile.approval_threshold_aed
    elif role_val == "manager":
        row = db.get(PropertyManager, user.id)
        if not row:
            row = PropertyManager(user_id=user.id, name=user.name, email=user.email)
            db.add(row)
        row.name = user.name
        row.email = user.email
        row.phone = user.phone
        row.is_active = bool(user.is_active)
        if profile:
            row.company_name = profile.company_name
            row.certification_id = profile.rera_id
            row.specialization = profile.specialization
            row.certifications = profile.certifications
    elif role_val == "broker":
        row = db.get(Broker, user.id)
        if not row:
            row = Broker(user_id=user.id, name=user.name, email=user.email)
            db.add(row)
        row.name = user.name
        row.email = user.email
        row.phone = user.phone
        row.is_active = bool(user.is_active)
        if profile:
            row.agency_name = profile.company_name
            row.license_number = profile.rera_id
            row.specialization = profile.specialization
            row.city = profile.city
            row.managed_years = profile.managed_years
            row.bio = profile.bio
            row.city = profile.city
            row.timezone = profile.timezone
    elif role_val == "tenant":
        row = db.get(Tenant, user.id)
        if not row:
            row = Tenant(user_id=user.id, name=user.name, email=user.email)
            db.add(row)
        row.name = user.name
        row.email = user.email
        row.phone = user.phone
        row.is_active = bool(user.is_active)
    elif role_val == "service_provider":
        row = db.get(Technician, user.id)
        if not row:
            row = Technician(user_id=user.id, name=user.name, email=user.email)
            db.add(row)
        row.name = user.name
        row.email = user.email
        row.phone = user.phone
        row.service_type = user.service_type
        row.is_active = bool(user.is_active)


def get_or_create_notification_prefs(db: Session, user_id: int) -> NotificationPreference:
    prefs = db.get(NotificationPreference, user_id)
    if not prefs:
        prefs = NotificationPreference(user_id=user_id)
        db.add(prefs)
        db.flush()
    return prefs


def serialize_portal_user(db: Session, user: User) -> Dict[str, Any]:
    profile = db.get(UserPortalProfile, user.id)
    c_role = canonical_role(user.role)
    return {
        "id": user.id,
        "name": user.name,
        "email": user.email,
        "phone": user.phone,
        "role": c_role,
        "legacy_role": user.role.value,
        "is_active": bool(user.is_active),
        "service_type": user.service_type,
        "company_name": profile.company_name if profile else None,
        "rera_id": profile.rera_id if profile else None,
        "specialization": profile.specialization if profile else None,
        "certifications": profile.certifications if profile else None,
        "bio": profile.bio if profile else None,
        "city": profile.city if profile else "Dubai, UAE",
        "timezone": profile.timezone if profile else "Asia/Dubai",
        "approval_threshold_aed": (
            float(profile.approval_threshold_aed)
            if profile and c_role == "property_owner"
            else (5000.0 if c_role == "property_owner" else None)
        ),
        "managed_years": profile.managed_years if profile else None,
        "created_at": user.created_at,
    }


def is_manager_actively_assigned(db: Session, manager_id: int, property_id: int) -> bool:
    """Strictly verify active delegation to `manager_id` on `property_id`.

    If ANY row exists in `manager_assignments` for `property_id`, access is granted
    ONLY when an `active` row exists for `(property_id, manager_id)`.
    Legacy fallback to `properties.manager_id` applies only when the property has
    zero rows in `manager_assignments` (never resurrecting ended/removed managers).
    """
    active = (
        db.query(ManagerAssignment.id)
        .filter(
            ManagerAssignment.property_id == property_id,
            ManagerAssignment.manager_id == manager_id,
            ManagerAssignment.status == "active",
        )
        .first()
    )
    if active is not None:
        return True

    has_any_assignment = (
        db.query(ManagerAssignment.id)
        .filter(ManagerAssignment.property_id == property_id)
        .first()
    )
    if has_any_assignment is not None:
        return False

    prop = db.get(Property, property_id)
    return bool(prop and prop.manager_id == manager_id)


def get_accessible_property_ids(db: Session, user: User) -> Optional[Set[int]]:
    """Return accessible property IDs for `user`, or `None` for global `super_admin`."""
    c_role = canonical_role(user.role)
    if c_role == "super_admin":
        return None
    if c_role == "property_owner":
        rows = db.query(Property.id).filter(Property.owner_id == user.id).all()
        return {row[0] for row in rows}
    if c_role == "property_manager":
        active_ids = {
            row[0]
            for row in db.query(ManagerAssignment.property_id)
            .filter(
                ManagerAssignment.manager_id == user.id,
                ManagerAssignment.status == "active",
            )
            .all()
        }
        # Legacy properties with zero assignment history rows fall back to `properties.manager_id`
        props_with_history = {
            row[0] for row in db.query(ManagerAssignment.property_id).distinct().all()
        }
        legacy_rows = (
            db.query(Property.id).filter(Property.manager_id == user.id).all()
        )
        for (pid,) in legacy_rows:
            if pid not in props_with_history:
                active_ids.add(pid)
        return active_ids
    if c_role == "tenant":
        occ_ids = {
            row[0]
            for row in db.query(TenantOccupancy.property_id)
            .filter(
                TenantOccupancy.tenant_id == user.id,
                TenantOccupancy.status == "active",
            )
            .all()
        }
        lease_ids = {
            row[0]
            for row in db.query(Unit.property_id)
            .join(Lease, Lease.unit_id == Unit.id)
            .filter(Lease.tenant_id == user.id, Lease.is_active.is_(True))
            .all()
        }
        return occ_ids | lease_ids
    return set()


def assert_property_access(
    db: Session,
    user: User,
    property_id: int,
    *,
    allowed_roles: Optional[Sequence[str]] = None,
) -> Property:
    prop = db.get(Property, property_id)
    if not prop:
        raise HTTPException(404, "Property not found")

    c_role = canonical_role(user.role)
    if allowed_roles is not None and c_role not in allowed_roles:
        raise HTTPException(403, "Permission denied for this property action")

    if c_role == "super_admin":
        return prop
    if c_role == "property_owner":
        if prop.owner_id != user.id:
            raise HTTPException(403, "You do not own this property")
        return prop
    if c_role == "property_manager":
        if not is_manager_actively_assigned(db, user.id, property_id):
            raise HTTPException(403, "You are not actively assigned to this property")
        return prop
    if c_role == "tenant":
        accessible = get_accessible_property_ids(db, user) or set()
        if property_id not in accessible:
            raise HTTPException(403, "You do not occupy a unit in this property")
        return prop

    raise HTTPException(403, "Permission denied for this property")


def get_active_manager_for_property(db: Session, property_id: int) -> Optional[User]:
    assignment = (
        db.query(ManagerAssignment)
        .filter(
            ManagerAssignment.property_id == property_id,
            ManagerAssignment.status == "active",
        )
        .order_by(ManagerAssignment.assigned_at.desc(), ManagerAssignment.id.desc())
        .first()
    )
    if assignment:
        return db.get(User, assignment.manager_id)

    has_any = (
        db.query(ManagerAssignment.id)
        .filter(ManagerAssignment.property_id == property_id)
        .first()
    )
    if has_any is None:
        prop = db.get(Property, property_id)
        if prop and prop.manager_id:
            return db.get(User, prop.manager_id)
    return None


_PROPERTY_LOCK_GUARD = RLock()
_PROPERTY_LOCKS: Dict[int, RLock] = {}
_PROPERTY_LOCK_WAITERS: Dict[int, int] = {}


@contextmanager
def property_mutex(property_id: int) -> Iterator[None]:
    """Serialize property manager assignment and authority transitions in-process across DB sessions."""
    with _PROPERTY_LOCK_GUARD:
        lock = _PROPERTY_LOCKS.get(property_id)
        if lock is None:
            lock = RLock()
            _PROPERTY_LOCKS[property_id] = lock
        _PROPERTY_LOCK_WAITERS[property_id] = _PROPERTY_LOCK_WAITERS.get(property_id, 0) + 1
    lock.acquire()
    try:
        yield
    finally:
        lock.release()
        with _PROPERTY_LOCK_GUARD:
            remaining = _PROPERTY_LOCK_WAITERS.get(property_id, 1) - 1
            if remaining <= 0:
                _PROPERTY_LOCK_WAITERS.pop(property_id, None)
                _PROPERTY_LOCKS.pop(property_id, None)
            else:
                _PROPERTY_LOCK_WAITERS[property_id] = remaining


def lock_property_row(db: Session, property_id: int) -> Property:
    """Acquire an exclusive DB row lock on Property first to keep consistent lock ordering."""
    prop = (
        db.query(Property)
        .filter(Property.id == property_id)
        .populate_existing()
        .with_for_update()
        .first()
    )
    if not prop:
        raise HTTPException(404, "Property not found")
    return prop


def sync_property_manager_assignment(
    db: Session,
    prop: Property,
    *,
    new_manager_id: Optional[int],
    actor_user_id: Optional[int],
    reason: str = "Updated via property assignment",
) -> None:
    """Keep `manager_assignments` history and `management_authority` synchronized with `properties.manager_id`."""
    if prop.id is None:
        db.flush()

    with property_mutex(prop.id):
        # Lock Property before ManagerAssignment without populate_existing so callers' pending edits on `prop` persist.
        db.query(Property).filter(Property.id == prop.id).with_for_update().first()
        now = utc_now()
        active_rows = (
            db.query(ManagerAssignment)
            .filter(
                ManagerAssignment.property_id == prop.id,
                ManagerAssignment.status == "active",
            )
            .order_by(ManagerAssignment.id.asc())
            .populate_existing()
            .with_for_update()
            .all()
        )
        already_active_for_target = False
        replaced_or_ended = False
        for row in active_rows:
            if new_manager_id is not None and row.manager_id == new_manager_id and not already_active_for_target:
                already_active_for_target = True
                continue
            row.status = "ended"
            row.ended_at = now
            row.end_reason = reason
            replaced_or_ended = True

        if replaced_or_ended:
            # Flush ended status before adding a new 'active' row so uq_mgr_assign_one_active_per_property is respected.
            db.flush()

        if new_manager_id is None or replaced_or_ended or not already_active_for_target:
            # Removing or changing manager assignment always resets management authority to 'owner'.
            prop.management_authority = ManagementAuthority.owner

        if new_manager_id is not None and prop.owner_id is not None and not already_active_for_target:
            db.add(
                ManagerAssignment(
                    owner_id=prop.owner_id,
                    property_id=prop.id,
                    manager_id=new_manager_id,
                    status="active",
                    assigned_by_user_id=actor_user_id,
                    assigned_at=now,
                    responded_at=now,
                    notes=reason,
                )
            )
        db.flush()


def validate_manager_authority_target(db: Session, prop: Property) -> None:
    """Ensure a property has an active, valid Manager assignment before setting authority='manager'."""
    if prop.manager_id is None:
        raise HTTPException(
            400,
            "Cannot set management_authority to 'manager' without an active assigned manager",
        )
    mgr = db.get(User, prop.manager_id)
    if not mgr or mgr.role != Role.manager or not mgr.is_active:
        raise HTTPException(
            400,
            "Assigned property manager must be an active manager account",
        )
    if not is_manager_actively_assigned(db, prop.manager_id, prop.id):
        raise HTTPException(
            400,
            "Assigned manager does not have an active property assignment",
        )


@dataclass(frozen=True)
class ManagementAuthorityResolution:
    """Resolved authoritative decision-maker for a property at decision time."""

    property_id: int
    authority: ManagementAuthority
    authority_user_id: int
    authority_role: Literal["owner", "manager"]
    owner_id: Optional[int]
    manager_id: Optional[int]
    active_assignment_id: Optional[int]


def has_strict_active_manager_assignment(
    db: Session,
    manager_id: int,
    property_id: int,
) -> bool:
    """Strictly verify an explicit `active` ManagerAssignment row (never inferred from manager_id)."""
    row = (
        db.query(ManagerAssignment.id)
        .filter(
            ManagerAssignment.property_id == property_id,
            ManagerAssignment.manager_id == manager_id,
            ManagerAssignment.status == "active",
        )
        .first()
    )
    return row is not None


def resolve_management_authority(
    db: Session,
    property_id: Optional[int],
    *,
    prop: Optional[Property] = None,
) -> ManagementAuthorityResolution:
    """Resolve the authoritative management decision-maker (`owner` vs active assigned `manager`)."""
    target_id = property_id if property_id is not None else (prop.id if prop is not None else None)
    if target_id is None:
        raise HTTPException(400, "Property is required to resolve management authority")

    prop_obj = prop if prop is not None else db.get(Property, target_id)
    if prop_obj is None:
        raise HTTPException(404, "Property not found")

    raw_authority = prop_obj.management_authority
    if isinstance(raw_authority, str):
        try:
            raw_authority = ManagementAuthority(raw_authority)
        except ValueError as exc:
            raise HTTPException(409, "Invalid property management_authority configuration") from exc

    if raw_authority == ManagementAuthority.owner:
        if prop_obj.owner_id is None:
            raise HTTPException(
                409,
                "Property is owner-managed but does not have an assigned property owner",
            )
        owner = db.get(User, prop_obj.owner_id)
        if owner is None or owner.role != Role.owner or not owner.is_active:
            raise HTTPException(
                409,
                "Property is owner-managed but the owner account is missing or inactive",
            )
        return ManagementAuthorityResolution(
            property_id=prop_obj.id,
            authority=ManagementAuthority.owner,
            authority_user_id=owner.id,
            authority_role="owner",
            owner_id=owner.id,
            manager_id=prop_obj.manager_id,
            active_assignment_id=None,
        )

    if raw_authority == ManagementAuthority.manager:
        if prop_obj.manager_id is None:
            raise HTTPException(
                409,
                "Property management_authority is 'manager' without an active assigned manager",
            )
        active_assignment = (
            db.query(ManagerAssignment)
            .filter(
                ManagerAssignment.property_id == prop_obj.id,
                ManagerAssignment.manager_id == prop_obj.manager_id,
                ManagerAssignment.status == "active",
            )
            .first()
        )
        if active_assignment is None:
            raise HTTPException(
                409,
                "Property management_authority is 'manager' without an active ManagerAssignment",
            )
        mgr = db.get(User, prop_obj.manager_id)
        if mgr is None or mgr.role != Role.manager or not mgr.is_active:
            raise HTTPException(
                409,
                "Assigned property manager account is missing or inactive",
            )
        return ManagementAuthorityResolution(
            property_id=prop_obj.id,
            authority=ManagementAuthority.manager,
            authority_user_id=mgr.id,
            authority_role="manager",
            owner_id=prop_obj.owner_id,
            manager_id=mgr.id,
            active_assignment_id=active_assignment.id,
        )

    raise HTTPException(409, "Unsupported property management_authority state")


def authorize_management_authority_actor(
    db: Session,
    property_id: Optional[int],
    user: User,
    *,
    prop: Optional[Property] = None,
) -> ManagementAuthorityResolution:
    """Validate that `user` is currently authorized as the property's management authority."""
    if property_id is None and prop is None:
        raise HTTPException(
            403,
            "Property link is required for management authority decisions",
        )
    target_id = property_id if property_id is not None else prop.id
    prop_obj = prop if prop is not None else db.get(Property, target_id)
    if prop_obj is None:
        raise HTTPException(404, "Property not found")

    if user.role not in (Role.owner, Role.manager):
        raise HTTPException(
            403,
            "Only the authorized property owner or assigned active manager can submit management approvals",
        )
    if not user.is_active:
        raise HTTPException(403, "Inactive users cannot submit management approvals")

    raw_authority = prop_obj.management_authority
    if isinstance(raw_authority, str):
        try:
            raw_authority = ManagementAuthority(raw_authority)
        except ValueError as exc:
            raise HTTPException(409, "Invalid property management_authority configuration") from exc

    if raw_authority == ManagementAuthority.owner:
        if user.role == Role.manager:
            raise HTTPException(
                403,
                "Property is owner-managed; property managers cannot approve or reject owner-authority decisions",
            )
        resolution = resolve_management_authority(db, prop_obj.id, prop=prop_obj)
        if user.id != resolution.authority_user_id:
            raise HTTPException(403, "You do not own this property")
        return resolution

    if raw_authority == ManagementAuthority.manager:
        if user.role == Role.owner:
            raise HTTPException(
                403,
                "Property is manager-managed; the property owner has read-only oversight and cannot approve or reject manager-authority decisions",
            )
        if not has_strict_active_manager_assignment(db, user.id, prop_obj.id):
            raise HTTPException(
                403,
                "You do not have an active manager assignment for this property",
            )
        resolution = resolve_management_authority(db, prop_obj.id, prop=prop_obj)
        if user.id != resolution.authority_user_id:
            raise HTTPException(
                403,
                "You are not the currently authorized property manager for this property",
            )
        return resolution

    raise HTTPException(409, "Unsupported property management_authority state")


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
) -> Notification:
    from app.services.notification_service import create_notification as _central_create_notification

    return _central_create_notification(
        db,
        user_id=user_id,
        title=title,
        message=message,
        notif_type=notif_type,
        category=category,
        event_key=event_key,
        event_identifier=event_identifier,
        property_id=property_id,
        booking_id=booking_id,
        entity_type=entity_type,
        entity_id=entity_id,
        metadata=metadata,
    )


def read_ai_snapshot(db: Session, booking_id: int) -> Dict[str, Any]:
    """Read existing AI triage, workflow, and visual metadata from `job_extras` without mutation."""
    row = db.get(JobExtra, booking_id)
    if not row or not isinstance(row.data, dict):
        return {
            "ai_triage": None,
            "visual_inspection": None,
            "repair_images": [],
            "workflow": None,
        }
    data = row.data
    raw_images = data.get("repair_images") or []
    sanitized_images: List[Dict[str, Any]] = []
    for img in raw_images:
        if isinstance(img, dict) and not img.get("is_deleted", False):
            # Never expose raw disk `storage_key`
            sanitized_images.append({k: v for k, v in img.items() if k != "storage_key"})
    return {
        "ai_triage": data.get("ai_triage"),
        "visual_inspection": data.get("visual_inspection"),
        "repair_images": sanitized_images,
        "workflow": data.get("workflow"),
    }


def paginate_items(items: Sequence[Any], page: int, page_size: int) -> Dict[str, Any]:
    safe_page = max(1, int(page))
    safe_size = max(1, min(200, int(page_size)))
    total_items = len(items)
    total_pages = max(1, math.ceil(total_items / safe_size)) if total_items else 1
    start = (safe_page - 1) * safe_size
    end = start + safe_size
    return {
        "items": list(items[start:end]),
        "pagination": {
            "page": safe_page,
            "page_size": safe_size,
            "total_items": total_items,
            "total_pages": total_pages,
        },
    }


def assert_booking_access(db: Session, user: User, booking: MaintenanceRequest) -> None:
    c_role = canonical_role(user.role)
    if c_role == "super_admin":
        return
    if c_role == "tenant":
        if booking.raised_by != user.id:
            raise HTTPException(403, "You can only access your own complaints")
        return
    if c_role == "technician":
        if booking.assigned_to != user.id:
            raise HTTPException(403, "You can only access assigned jobs")
        return
    if booking.property_id is None:
        raise HTTPException(403, "Complaint is not linked to an accessible property")
    assert_property_access(db, user, booking.property_id)
