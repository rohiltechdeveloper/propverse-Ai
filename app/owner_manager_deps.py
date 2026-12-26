"""Shared authentication, canonical role normalization, row-level scoping,
notification helpers, and read-only AI snapshot bridges for the Owner & Manager
`/api/v1` API routers.
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
import math
from typing import Any, Dict, List, Optional, Sequence, Set
import uuid

import jwt
from fastapi import Depends, HTTPException
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from sqlalchemy.orm import Session

from app.config import settings
from app.database import get_db
from app.models import Lease, MaintenanceRequest, Property, Role, Unit, User
from app.owner_manager_models import (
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
}

CANONICAL_TO_LEGACY_ROLE: Dict[str, Role] = {
    "property_owner": Role.owner,
    "property_manager": Role.manager,
    "tenant": Role.tenant,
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
    try:
        return jwt.decode(token, settings.SECRET_KEY, algorithms=[settings.ALGORITHM])
    except jwt.PyJWTError:
        raise HTTPException(401, "Invalid or expired token")


def get_portal_user(
    cred: HTTPAuthorizationCredentials = Depends(bearer),
    db: Session = Depends(get_db),
) -> User:
    payload = decode_portal_token(cred.credentials)
    try:
        uid = int(payload["sub"])
    except (KeyError, ValueError, TypeError):
        raise HTTPException(401, "Invalid or expired token")

    jti = payload.get("jti")
    if jti and db.get(RevokedToken, str(jti)):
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


def create_notification(
    db: Session,
    *,
    user_id: int,
    title: str,
    message: str,
    notif_type: str = "info",
    event_key: Optional[str] = None,
    entity_type: Optional[str] = None,
    entity_id: Optional[Any] = None,
) -> Notification:
    notif = Notification(
        user_id=user_id,
        title=title[:200],
        message=message,
        type=notif_type,
        event_key=event_key,
        entity_type=entity_type,
        entity_id=str(entity_id) if entity_id is not None else None,
        is_read=False,
        created_at=utc_now(),
    )
    db.add(notif)
    return notif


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
