import jwt
from fastapi import Depends, HTTPException
from fastapi.security import HTTPBearer, HTTPAuthorizationCredentials
from sqlalchemy.orm import Session
from app.config import settings
from app.constants import SERVICE_TYPES, normalize_skill_to_db
from app.database import get_db
from app.models import User, Role
from app.pro_models import ProProfile

bearer = HTTPBearer()


def get_current_user(cred: HTTPAuthorizationCredentials = Depends(bearer),
                     db: Session = Depends(get_db)) -> User:
    try:
        data = jwt.decode(cred.credentials, settings.SECRET_KEY,
                          algorithms=[settings.ALGORITHM])
        uid = int(data["sub"])
    except (jwt.PyJWTError, KeyError, ValueError):
        raise HTTPException(401, "Invalid or expired token")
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
