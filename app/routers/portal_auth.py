"""`/api/v1/auth` router for Property Owner & Property Manager web portals."""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Optional

from fastapi import APIRouter, Depends, HTTPException
from fastapi.security import HTTPAuthorizationCredentials
from sqlalchemy.orm import Session

from app.database import get_db
from app.models import User
from app.owner_manager_deps import (
    bearer,
    create_portal_token,
    decode_portal_token,
    get_or_create_portal_profile,
    get_portal_user,
    require_canonical_roles,
    serialize_portal_user,
)
from app.owner_manager_models import RevokedToken
from app.schemas_portal import (
    OwnerThresholdUpdateIn,
    PortalLoginIn,
    PortalPasswordChangeIn,
    PortalProfileUpdateIn,
)
from app.security import hash_password, verify_password

router = APIRouter(prefix="/api/v1/auth", tags=["Portal Auth"])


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
    jti = payload.get("jti")
    if jti and not db.get(RevokedToken, str(jti)):
        exp_ts: Optional[int] = payload.get("exp")
        expires_at = (
            datetime.fromtimestamp(exp_ts, tz=timezone.utc).replace(tzinfo=None)
            if isinstance(exp_ts, (int, float))
            else None
        )
        db.add(RevokedToken(jti=str(jti), user_id=user.id, expires_at=expires_at))
        db.commit()
    return {"message": "Signed out"}


@router.patch("/owner/threshold")
def update_owner_approval_threshold(
    data: OwnerThresholdUpdateIn,
    db: Session = Depends(get_db),
    user: User = Depends(require_canonical_roles("property_owner", "super_admin")),
):
    profile = get_or_create_portal_profile(db, user.id)
    profile.approval_threshold_aed = data.approval_threshold_aed
    db.commit()
    return serialize_portal_user(db, user)
