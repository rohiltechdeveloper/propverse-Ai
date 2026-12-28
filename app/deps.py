from datetime import datetime, timezone
import jwt
from fastapi import Depends, HTTPException
from fastapi.security import HTTPBearer, HTTPAuthorizationCredentials
from sqlalchemy.orm import Session
from app.config import settings
from app.constants import SERVICE_TYPES, normalize_skill_to_db
from app.database import get_db
from app.models import User, Role
from app.owner_manager_models import RevokedToken
from app.pro_models import ProProfile

bearer = HTTPBearer()


def decode_access_token(token: str) -> dict:
    try:
        return jwt.decode(token, settings.SECRET_KEY, algorithms=[settings.ALGORITHM])
    except jwt.PyJWTError:
        raise HTTPException(401, "Invalid or expired token")


def is_token_revoked(db: Session, jti: str | None) -> bool:
    return bool(jti and db.get(RevokedToken, str(jti)) is not None)


def revoke_token_payload(db: Session, payload: dict, user_id: int) -> None:
    jti = payload.get("jti")
    if not jti or db.get(RevokedToken, str(jti)) is not None:
        return
    exp_ts = payload.get("exp")
    expires_at = (
        datetime.fromtimestamp(exp_ts, tz=timezone.utc).replace(tzinfo=None)
        if isinstance(exp_ts, (int, float))
        else None
    )
    db.add(RevokedToken(jti=str(jti), user_id=user_id, expires_at=expires_at))
    db.commit()


def get_current_user(cred: HTTPAuthorizationCredentials = Depends(bearer),
                     db: Session = Depends(get_db)) -> User:
    data = decode_access_token(cred.credentials)
    try:
        uid = int(data["sub"])
    except (KeyError, ValueError, TypeError):
        raise HTTPException(401, "Invalid or expired token")
    if is_token_revoked(db, data.get("jti")):
        raise HTTPException(401, "Token has been revoked")
    user = db.get(User, uid)
    if not user or not user.is_active:
        raise HTTPException(401, "User not found")
    return user


def require_roles(*roles: Role):
    def checker(user: User = Depends(get_current_user)) -> User:
        if user.role not in roles:
            raise HTTPException(403, "Permission denied")
        return user
    return checker


def get_provider_db_skills(db: Session, user: User) -> list[str]:
    """Resolve canonical DB skill keys from ProProfile.data['skills'] or User.service_type."""
    row = db.get(ProProfile, user.id)
    raw: list[str] = []
    if row and isinstance(row.data, dict) and isinstance(row.data.get("skills"), list):
        raw.extend(str(s) for s in row.data["skills"] if s)
    if user.service_type:
        raw.extend(part for part in user.service_type.split(",") if part.strip())
    skills: list[str] = []
    seen: set[str] = set()
    for item in raw:
        mapped = normalize_skill_to_db(item)
        if mapped and (mapped == "general" or mapped in SERVICE_TYPES) and mapped not in seen:
            seen.add(mapped)
            skills.append(mapped)
    return skills
