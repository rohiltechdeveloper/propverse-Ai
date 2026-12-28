from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy import false
from sqlalchemy.orm import Session
from app.database import get_db
from app.models import Lease, ManagementAuthority, Property, Role, Unit, User
from app.owner_manager_deps import (
    get_accessible_property_ids,
    is_manager_actively_assigned,
    lock_property_row,
    property_mutex,
    sync_property_manager_assignment,
    validate_manager_authority_target,
)
from app.schemas import PropertyIn, PropertyOut, PropertyUpdateIn
from app.deps import get_current_user, require_roles

router = APIRouter(prefix="/api/properties", tags=["Properties"])
STAFF = (Role.super_admin, Role.admin, Role.manager, Role.agent)
STAFF_ANY_PROPERTY = (Role.super_admin, Role.admin, Role.agent)
ADMIN_AUTHORITY_ROLES = (Role.super_admin, Role.admin)


def _validate_target_user(
    db: Session,
    user_id: int,
    *,
    expected_role: Role,
    label: str,
) -> User:
    target = db.get(User, user_id)
    if not target:
        raise HTTPException(400, f"Referenced {label} user does not exist")
    if target.role != expected_role:
        raise HTTPException(400, f"Referenced user must have {expected_role.value} role")
    if not target.is_active:
        raise HTTPException(400, f"Referenced {label} user is inactive")
    return target


def visible_query(db: Session, user: User):
    """Each role only sees the properties that concern them."""
    q = db.query(Property)
    if user.role == Role.owner:
        q = q.filter(Property.owner_id == user.id)
    elif user.role == Role.manager:
        accessible_ids = get_accessible_property_ids(db, user) or set()
        if not accessible_ids:
            return q.filter(false())
        q = q.filter(Property.id.in_(accessible_ids))
    elif user.role == Role.tenant:
        q = (q.join(Unit, Unit.property_id == Property.id)
              .join(Lease, Lease.unit_id == Unit.id)
              .filter(Lease.tenant_id == user.id, Lease.is_active.is_(True))
              .distinct())
    elif user.role == Role.service_provider:
        q = q.filter(false())
    return q


@router.post("", response_model=PropertyOut)
def create(data: PropertyIn, db: Session = Depends(get_db),
           user: User = Depends(require_roles(*STAFF_ANY_PROPERTY, Role.owner))):
    payload = data.model_dump()
    if user.role == Role.owner:
        if "owner_id" in data.model_fields_set and data.owner_id != user.id:
            raise HTTPException(403, "Owners can only create properties for their own ownership")
        payload["owner_id"] = user.id
    elif payload.get("owner_id") is not None:
        _validate_target_user(db, int(payload["owner_id"]), expected_role=Role.owner, label="owner")

    if payload.get("manager_id") is not None:
        _validate_target_user(db, int(payload["manager_id"]), expected_role=Role.manager, label="manager")

    requested_authority = payload.get("management_authority", ManagementAuthority.owner)
    if requested_authority != ManagementAuthority.owner and user.role not in (Role.owner, *ADMIN_AUTHORITY_ROLES):
        raise HTTPException(
            403,
            "Only property owners or platform administrators can set property management authority",
        )
    if requested_authority == ManagementAuthority.manager and payload.get("manager_id") is None:
        raise HTTPException(
            400,
            "Cannot set management_authority to 'manager' without an active assigned manager",
        )

    p = Property(**payload)
    db.add(p)
    db.flush()
    if p.manager_id is not None:
        sync_property_manager_assignment(
            db,
            p,
            new_manager_id=p.manager_id,
            actor_user_id=user.id,
            reason="Assigned on property creation",
        )
    if requested_authority == ManagementAuthority.manager:
        validate_manager_authority_target(db, p)
        p.management_authority = ManagementAuthority.manager
    db.commit(); db.refresh(p)
    return p


@router.get("", response_model=list[PropertyOut])
def list_all(area: str | None = None, status: str | None = None,
             db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    q = visible_query(db, user)
    if area:
        q = q.filter(Property.area.ilike(f"%{area}%"))
    if status:
        q = q.filter(Property.status == status)
    return q.all()


@router.get("/{pid}", response_model=PropertyOut)
def get_one(pid: int, db: Session = Depends(get_db),
            user: User = Depends(get_current_user)):
    p = visible_query(db, user).filter(Property.id == pid).first()
    if not p:
        raise HTTPException(404, "Property not found")
    return p


@router.put("/{pid}", response_model=PropertyOut)
def update(pid: int, data: PropertyUpdateIn, db: Session = Depends(get_db),
           user: User = Depends(require_roles(*STAFF_ANY_PROPERTY, Role.owner, Role.manager))):
    with property_mutex(pid):
        p = lock_property_row(db, pid)

        if user.role == Role.owner and p.owner_id != user.id:
            raise HTTPException(403, "You do not own this property")
        if user.role == Role.manager and not is_manager_actively_assigned(db, user.id, p.id):
            raise HTTPException(403, "You do not manage this property")

        updates = data.model_dump(exclude_unset=True)
        if "management_authority" in updates:
            requested_authority = updates["management_authority"]
            if user.role not in (Role.owner, *ADMIN_AUTHORITY_ROLES):
                if requested_authority != p.management_authority:
                    raise HTTPException(
                        403,
                        "Only property owners or platform administrators can modify property management authority",
                    )
                updates.pop("management_authority", None)
            elif requested_authority is None:
                raise HTTPException(422, "management_authority cannot be null")

        for req_field in ("title", "property_type", "area", "bedrooms", "rent_amount", "status"):
            if req_field in updates and updates[req_field] is None:
                raise HTTPException(422, f"{req_field} cannot be null")

        if "owner_id" in updates:
            requested_owner_id = updates["owner_id"]
            if user.role in (Role.manager, Role.owner):
                if requested_owner_id != p.owner_id:
                    raise HTTPException(
                        403,
                        "Only platform administrators can modify property ownership",
                    )
                updates.pop("owner_id", None)
            elif requested_owner_id is not None:
                _validate_target_user(
                    db, int(requested_owner_id), expected_role=Role.owner, label="owner"
                )

        if "manager_id" in updates:
            requested_manager_id = updates["manager_id"]
            if user.role == Role.manager:
                if requested_manager_id != p.manager_id:
                    raise HTTPException(
                        403,
                        "Managers cannot modify manager assignment",
                    )
                updates.pop("manager_id", None)
            elif requested_manager_id is not None:
                _validate_target_user(
                    db, int(requested_manager_id), expected_role=Role.manager, label="manager"
                )

        explicit_authority = updates.pop("management_authority", None)
        old_owner_id = p.owner_id
        old_manager_id = p.manager_id
        for k, v in updates.items():
            setattr(p, k, v)

        if p.manager_id != old_manager_id or (p.owner_id != old_owner_id and p.manager_id is not None):
            sync_property_manager_assignment(
                db,
                p,
                new_manager_id=p.manager_id,
                actor_user_id=user.id,
                reason="Updated via property update",
            )

        if explicit_authority is not None:
            if explicit_authority == ManagementAuthority.manager:
                validate_manager_authority_target(db, p)
            p.management_authority = explicit_authority
        elif p.manager_id is None:
            p.management_authority = ManagementAuthority.owner

        db.commit(); db.refresh(p)
        return p


@router.delete("/{pid}")
def delete(pid: int, db: Session = Depends(get_db),
           _: User = Depends(require_roles(Role.super_admin, Role.admin))):
    p = db.get(Property, pid)
    if not p:
        raise HTTPException(404, "Property not found")
    db.delete(p); db.commit()
    return {"message": "Deleted"}
