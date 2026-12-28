from datetime import datetime, timedelta, timezone
import uuid
import bcrypt
import jwt
from app.config import settings


def hash_password(p: str) -> str:
    return bcrypt.hashpw(p.encode(), bcrypt.gensalt()).decode()


def verify_password(p: str, hashed: str) -> bool:
    return bcrypt.checkpw(p.encode(), hashed.encode())


def create_token(user_id: int, role: str) -> str:
    exp = datetime.now(timezone.utc) + timedelta(minutes=settings.TOKEN_EXPIRE_MINUTES)
    return jwt.encode(
        {
            "sub": str(user_id),
            "role": role,
            "jti": uuid.uuid4().hex,
            "exp": exp,
        },
        settings.SECRET_KEY,
        algorithm=settings.ALGORITHM,
    )
