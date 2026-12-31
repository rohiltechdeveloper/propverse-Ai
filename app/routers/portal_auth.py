"""`/api/v1/auth` router for Property Owner & Property Manager web portals."""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Optional

from fastapi import APIRouter, Depends, HTTPException
from fastapi.security import HTTPAuthorizationCredentials
from sqlalchemy.orm import Session

from app.database import get_db
from app.models import Role, User
from app.owner_manager_deps import (
    bearer,
    create_portal_token,
    decode_portal_token,
    get_or_create_notification_prefs,
    get_or_create_portal_profile,
    get_portal_user,
    require_canonical_roles,
    revoke_token_payload,
    serialize_portal_user,
    sync_role_table,
)
from app.owner_manager_models import RevokedToken
from app.schemas_portal import (
    OwnerThresholdUpdateIn,
    PortalBrokerRegisterIn,
    PortalLoginIn,
    PortalManagerRegisterIn,
    PortalOwnerRegisterIn,
    PortalPasswordChangeIn,
    PortalProfileUpdateIn,
    PortalUserRegisterIn,
)
from app.security import hash_password, verify_password

router = APIRouter(prefix="/api/v1/auth", tags=["Portal Auth"])


@router.post("/register-owner", status_code=201)
def portal_register_owner(data: PortalOwnerRegisterIn, db: Session = Depends(get_db)):
    """Self-service registration strictly creating `property_owner` accounts only."""
    email = data.email.lower()
    if db.query(User).filter(User.email == email).first():
        raise HTTPException(409, "An account with this email is already registered")

    user = User(
        name=data.name.strip(),
        email=email,
        phone=(data.phone or "").strip() or None,
        password_hash=hash_password(data.password),
        role=Role.owner,
        is_active=True,
    )
    db.add(user)
    db.flush()

    profile = get_or_create_portal_profile(db, user.id)
    profile.company_name = (data.company_name or "").strip() or None
    profile.rera_id = (data.rera_id or "").strip() or None
    profile.city = (data.city or "Dubai, UAE").strip() or "Dubai, UAE"
    get_or_create_notification_prefs(db, user.id)
    sync_role_table(db, user)

    db.commit()
    db.refresh(user)
    token = create_portal_token(user.id, user.role)
    return {
        "access_token": token,
        "token_type": "bearer",
        "user": serialize_portal_user(db, user),
    }


@router.post("/register-manager", status_code=201)
def portal_register_manager(data: PortalManagerRegisterIn, db: Session = Depends(get_db)):
    """Self-service registration strictly creating `property_manager` accounts only."""
    email = data.email.lower()
    if db.query(User).filter(User.email == email).first():
        raise HTTPException(409, "An account with this email is already registered")

    user = User(
        name=data.name.strip(),
        email=email,
        phone=(data.phone or "").strip() or None,
        password_hash=hash_password(data.password),
        role=Role.manager,
        is_active=True,
    )
    db.add(user)
    db.flush()

    profile = get_or_create_portal_profile(db, user.id)
    profile.company_name = (data.company_name or "").strip() or None
    profile.rera_id = (data.rera_id or "").strip() or None
    profile.specialization = (data.specialization or "").strip() or None
    profile.city = (data.city or "Dubai, UAE").strip() or "Dubai, UAE"
    get_or_create_notification_prefs(db, user.id)
    sync_role_table(db, user)

    db.commit()
    db.refresh(user)
    token = create_portal_token(user.id, user.role)
    return {
        "access_token": token,
        "token_type": "bearer",
        "user": serialize_portal_user(db, user),
    }


@router.post("/register-broker", status_code=201)
def portal_register_broker(data: PortalBrokerRegisterIn, db: Session = Depends(get_db)):
    """Self-service registration strictly creating `broker` accounts."""
    email = data.email.lower()
    if db.query(User).filter(User.email == email).first():
        raise HTTPException(409, "An account with this email is already registered")

    user = User(
        name=data.name.strip(),
        email=email,
        phone=(data.phone or "").strip() or None,
        password_hash=hash_password(data.password),
        role=Role.broker,
        is_active=True,
    )
    db.add(user)
    db.flush()

    profile = get_or_create_portal_profile(db, user.id)
    profile.company_name = (data.agency_name or "").strip() or None
    profile.rera_id = (data.license_number or "").strip() or None
    profile.specialization = (data.specialization or "").strip() or None
    profile.city = (data.city or "Dubai, UAE").strip() or "Dubai, UAE"
    get_or_create_notification_prefs(db, user.id)
    sync_role_table(db, user)

    db.commit()
    db.refresh(user)
    token = create_portal_token(user.id, user.role)
    return {
        "access_token": token,
        "token_type": "bearer",
        "user": serialize_portal_user(db, user),
    }


@router.post("/register-user", status_code=201)
def portal_register_user(data: PortalUserRegisterIn, db: Session = Depends(get_db)):
    """Self-service registration for unified Buyer / Tenant `user` (maps to `Role.tenant`)."""
    email = data.email.lower()
    if db.query(User).filter(User.email == email).first():
        raise HTTPException(409, "An account with this email is already registered")

    user = User(
        name=data.name.strip(),
        email=email,
        phone=(data.phone or "").strip() or None,
        password_hash=hash_password(data.password),
        role=Role.tenant,
        is_active=True,
    )
    db.add(user)
    db.flush()

    profile = get_or_create_portal_profile(db, user.id)
    profile.city = (data.city or "Dubai, UAE").strip() or "Dubai, UAE"
    get_or_create_notification_prefs(db, user.id)
    sync_role_table(db, user)

    db.commit()
    db.refresh(user)
    token = create_portal_token(user.id, user.role)
    return {
        "access_token": token,
        "token_type": "bearer",
        "user": serialize_portal_user(db, user),
    }


@router.post("/login")
def portal_login(data: PortalLoginIn, db: Session = Depends(get_db)):
    user = db.query(User).filter(User.email == data.email.lower()).first()
    if not user or not verify_password(data.password, user.password_hash):
        raise HTTPException(401, "Wrong email or password")
    if not user.is_active:
        raise HTTPException(403, "Account disabled. Please contact the administrator")
    token = create_portal_token(user.id, user.role)
    return {
        "access_token": token,
        "token_type": "bearer",
        "user": serialize_portal_user(db, user),
    }


@router.get("/me")
def portal_me(db: Session = Depends(get_db), user: User = Depends(get_portal_user)):
    return serialize_portal_user(db, user)


@router.patch("/me")
def portal_update_me(
    data: PortalProfileUpdateIn,
    db: Session = Depends(get_db),
    user: User = Depends(get_portal_user),
):
    if data.name is not None:
        cleaned = data.name.strip()
        if not cleaned:
            raise HTTPException(400, "Name cannot be empty")
        user.name = cleaned
    if data.phone is not None:
        user.phone = data.phone.strip() or None

    profile = get_or_create_portal_profile(db, user.id)
    for field in (
        "company_name",
        "rera_id",
        "specialization",
        "certifications",
        "bio",
        "city",
        "timezone",
    ):
        value = getattr(data, field)
        if value is not None:
            setattr(profile, field, value.strip() or None if field != "timezone" else value.strip())

    sync_role_table(db, user)
    db.commit()
    db.refresh(user)
    return serialize_portal_user(db, user)


@router.put("/change-password")
def portal_change_password(
    data: PortalPasswordChangeIn,
    db: Session = Depends(get_db),
    user: User = Depends(get_portal_user),
):
    existing_pw = data.current_password or data.old_password
    if not existing_pw:
        raise HTTPException(422, "current_password is required")
    if not verify_password(existing_pw, user.password_hash):
        raise HTTPException(400, "Current password is incorrect")
    user.password_hash = hash_password(data.new_password)
    db.commit()
    return {"message": "Password changed"}


@router.post("/logout")
def portal_logout(
    cred: HTTPAuthorizationCredentials = Depends(bearer),
    db: Session = Depends(get_db),
    user: User = Depends(get_portal_user),
):
    payload = decode_portal_token(cred.credentials)
    revoke_token_payload(db, payload, user.id)
    return {"message": "Signed out"}


@router.patch("/owner/threshold")
def update_owner_approval_threshold(
    data: OwnerThresholdUpdateIn,
    db: Session = Depends(get_db),
    user: User = Depends(require_canonical_roles("property_owner", "super_admin")),
):
    profile = get_or_create_portal_profile(db, user.id)
    profile.approval_threshold_aed = data.approval_threshold_aed
    sync_role_table(db, user)
    db.commit()
    return serialize_portal_user(db, user)
