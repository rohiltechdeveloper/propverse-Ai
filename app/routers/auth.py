from fastapi import APIRouter, Depends, HTTPException
from fastapi.security import HTTPAuthorizationCredentials
from sqlalchemy.orm import Session
from app.constants import SERVICE_TYPES, normalize_skill_to_app, normalize_skill_to_db
from app.database import get_db
from app.models import User, Role
from app.pro_models import ProProfile
from app.schemas import (RegisterIn, RegisterProviderIn, LoginIn, TokenOut,
                         UserOut, ProfileUpdateIn, PasswordChangeIn)
from app.security import hash_password, verify_password, create_token
from app.deps import (
    bearer,
    decode_access_token,
    get_current_user,
    require_roles,
    revoke_token_payload,
)

router = APIRouter(prefix="/api/auth", tags=["Auth"])


def _email_taken(db: Session, email: str) -> bool:
    return db.query(User).filter(User.email == email.lower()).first() is not None


@router.post("/register", response_model=UserOut)
def register(data: RegisterIn, db: Session = Depends(get_db)):
    """Public signup for CUSTOMERS (role = tenant)."""
    if _email_taken(db, data.email):
        raise HTTPException(400, "Email already registered")
    user = User(name=data.name.strip(), email=data.email.lower(),
                phone=(data.phone or "").strip() or None,
                password_hash=hash_password(data.password), role=Role.tenant)
    db.add(user); db.commit(); db.refresh(user)
    return user


@router.post("/register-provider", response_model=TokenOut)
def register_provider(data: RegisterProviderIn, db: Session = Depends(get_db)):
    """Public signup for SERVICE PROVIDERS with normalized skills and an initial ProProfile."""
    services = list(
        dict.fromkeys(normalize_skill_to_db(s) for s in data.service_type.split(",") if s.strip())
    )
    if not services or len(services) > 3 or any(s not in SERVICE_TYPES for s in services):
        raise HTTPException(400, "Invalid service type")
    if _email_taken(db, data.email):
        raise HTTPException(400, "Email already registered")
    user = User(name=data.name.strip(), email=data.email.lower(),
                phone=(data.phone or "").strip() or None,
                password_hash=hash_password(data.password),
                role=Role.service_provider, service_type=",".join(services))
    db.add(user)
    db.flush()
    db.add(
        ProProfile(
            user_id=user.id,
            data={
                "complete": False,
                "available": True,
                "skills": [normalize_skill_to_app(s) for s in services],
            },
        )
    )
    db.commit(); db.refresh(user)
    return TokenOut(access_token=create_token(user.id, user.role.value), user=user)


@router.post("/login", response_model=TokenOut)
def login(data: LoginIn, db: Session = Depends(get_db)):
    user = db.query(User).filter(User.email == data.email.lower()).first()
    if not user or not verify_password(data.password, user.password_hash):
        raise HTTPException(401, "Wrong email or password")
    if not user.is_active:
        raise HTTPException(403, "Account disabled. Please contact the admin")
    return TokenOut(access_token=create_token(user.id, user.role.value), user=user)


@router.get("/me", response_model=UserOut)
def me(user: User = Depends(get_current_user)):
    return user


@router.put("/me", response_model=UserOut)
def update_me(data: ProfileUpdateIn, db: Session = Depends(get_db),
              user: User = Depends(get_current_user)):
    if data.name is not None and data.name.strip():
        user.name = data.name.strip()
    if data.phone is not None:
        user.phone = data.phone.strip() or None
    db.commit(); db.refresh(user)
    return user


@router.put("/change-password")
def change_password(data: PasswordChangeIn, db: Session = Depends(get_db),
                    user: User = Depends(get_current_user)):
    if not verify_password(data.old_password, user.password_hash):
        raise HTTPException(400, "Old password is incorrect")
    user.password_hash = hash_password(data.new_password)
    db.commit()
    return {"message": "Password changed"}


@router.post("/logout")
def logout(
    cred: HTTPAuthorizationCredentials = Depends(bearer),
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    payload = decode_access_token(cred.credentials)
    revoke_token_payload(db, payload, user.id)
    return {"message": "Signed out"}


@router.post("/create-user/{role}", response_model=UserOut)
def create_user(role: Role, data: RegisterIn, db: Session = Depends(get_db),
                _: User = Depends(require_roles(Role.super_admin, Role.admin))):
    """Admin creates owner / manager / agent / admin users (providers can self-register)."""
    if _email_taken(db, data.email):
        raise HTTPException(400, "Email already registered")
    user = User(name=data.name.strip(), email=data.email.lower(),
                phone=(data.phone or "").strip() or None,
                password_hash=hash_password(data.password), role=role)
    db.add(user); db.commit(); db.refresh(user)
    return user
