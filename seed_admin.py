"""Safe, idempotent Super Admin bootstrap script (never drops or resets the database).

Usage (PowerShell):
    $env:PROPVERSE_SUPER_ADMIN_EMAIL = "superadmin@propverse.local"
    $env:PROPVERSE_SUPER_ADMIN_NAME = "PropVerse Super Admin"
    # Leave PROPVERSE_SUPER_ADMIN_PASSWORD unset to be prompted securely (hidden input),
    # or set it temporarily in the current session.
    .\\venv\\Scripts\\python.exe seed_admin.py
"""

from dataclasses import dataclass
import getpass
import os
import sys
from typing import Optional

from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session
from pydantic import EmailStr, TypeAdapter, ValidationError

if str(os.getcwd()) not in sys.path:
    sys.path.insert(0, os.getcwd())

from app.database import SessionLocal  # noqa: E402
from app.models import Role, User  # noqa: E402
from app.security import hash_password  # noqa: E402

ENV_EMAIL = "PROPVERSE_SUPER_ADMIN_EMAIL"
ENV_PASSWORD = "PROPVERSE_SUPER_ADMIN_PASSWORD"
ENV_NAME = "PROPVERSE_SUPER_ADMIN_NAME"
ENV_PHONE = "PROPVERSE_SUPER_ADMIN_PHONE"


@dataclass(frozen=True)
class BootstrapResult:
    """Outcome of an idempotent Super Admin bootstrap attempt (never contains credentials)."""

    created: bool
    status: str  # "created" | "already_exists"
    user_id: int
    role: str
    email: str


_EMAIL_ADAPTER = TypeAdapter(EmailStr)


def _validate_email(email: Optional[str]) -> str:
    if not isinstance(email, str) or not email.strip():
        raise ValueError("Super Admin email is required.")
    normalized = email.strip().lower()
    try:
        return str(_EMAIL_ADAPTER.validate_python(normalized)).lower()
    except ValidationError as exc:
        raise ValueError("Super Admin email must be a valid email address.") from exc


def _validate_password(password: Optional[str]) -> str:
    if not isinstance(password, str) or len(password) < 6:
        raise ValueError("Super Admin password must be at least 6 characters long.")
    return password


def bootstrap_super_admin(
    db: Session,
    *,
    email: Optional[str] = None,
    password: Optional[str] = None,
    name: Optional[str] = None,
    phone: Optional[str] = None,
) -> BootstrapResult:
    """Idempotently provision the initial Super Admin user without touching existing records.

    - Never drops, truncates, or alters database tables.
    - Never promotes an existing non-super_admin user to super_admin.
    - Never creates duplicate super_admin accounts if one already exists.
    - Stores only a bcrypt hash via app.security.hash_password().
    """
    resolved_email = _validate_email(
        email if email is not None else os.getenv(ENV_EMAIL)
    )
    resolved_name = (
        name if isinstance(name, str) and name.strip()
        else (os.getenv(ENV_NAME) or "PropVerse Super Admin")
    ).strip()
    raw_phone = phone if phone is not None else os.getenv(ENV_PHONE)
    resolved_phone = raw_phone.strip() if isinstance(raw_phone, str) and raw_phone.strip() else None

    existing_by_email = db.query(User).filter(User.email == resolved_email).first()
    if existing_by_email is not None:
        if existing_by_email.role != Role.super_admin:
            raise ValueError(
                f"Account with email '{resolved_email}' already exists with role "
                f"'{existing_by_email.role.value}'. Existing users will not be modified or promoted."
            )
        return BootstrapResult(
            created=False,
            status="already_exists",
            user_id=existing_by_email.id,
            role=existing_by_email.role.value,
            email=existing_by_email.email,
        )

    existing_super = db.query(User).filter(User.role == Role.super_admin).first()
    if existing_super is not None:
        return BootstrapResult(
            created=False,
            status="already_exists",
            user_id=existing_super.id,
            role=existing_super.role.value,
            email=existing_super.email,
        )

    resolved_password = _validate_password(
        password if password is not None else os.getenv(ENV_PASSWORD)
    )

    user = User(
        name=resolved_name,
        email=resolved_email,
        phone=resolved_phone,
        password_hash=hash_password(resolved_password),
        role=Role.super_admin,
        service_type=None,
        is_active=True,
    )
    db.add(user)
    try:
        db.commit()
    except IntegrityError as exc:
        db.rollback()
        existing_retry = db.query(User).filter(User.email == resolved_email).first()
        if existing_retry is not None and existing_retry.role == Role.super_admin:
            return BootstrapResult(
                created=False,
                status="already_exists",
                user_id=existing_retry.id,
                role=existing_retry.role.value,
                email=existing_retry.email,
            )
        raise ValueError("Super Admin account could not be created due to an email conflict.") from exc

    db.refresh(user)
    return BootstrapResult(
        created=True,
        status="created",
        user_id=user.id,
        role=user.role.value,
        email=user.email,
    )


def _prompt_if_missing() -> tuple[Optional[str], Optional[str], Optional[str], Optional[str]]:
    """Read bootstrap inputs from env vars, falling back to interactive terminal prompts."""
    email = os.getenv(ENV_EMAIL)
    name = os.getenv(ENV_NAME)
    phone = os.getenv(ENV_PHONE)
    password = os.getenv(ENV_PASSWORD)

    if not email:
        email = input("Super Admin Email: ").strip()
    if not name:
        entered_name = input("Super Admin Name [PropVerse Super Admin]: ").strip()
        name = entered_name or "PropVerse Super Admin"
    if password is None or not password:
        password = getpass.getpass("Super Admin Password (min 6 chars, hidden): ")
    return email, password, name, phone


def main() -> int:
    email, password, name, phone = _prompt_if_missing()
    db = SessionLocal()
    try:
        result = bootstrap_super_admin(
            db,
            email=email,
            password=password,
            name=name,
            phone=phone,
        )
        print(
            f"Super Admin bootstrap status={result.status} "
            f"user_id={result.user_id} role={result.role} email={result.email}"
        )
        return 0
    except ValueError as exc:
        print(f"Bootstrap aborted: {exc}", file=sys.stderr)
        return 1
    finally:
        db.close()


if __name__ == "__main__":
    raise SystemExit(main())
