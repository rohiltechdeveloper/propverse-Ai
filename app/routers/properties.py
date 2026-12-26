from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy import false
from sqlalchemy.orm import Session
from app.database import get_db
from app.models import Property, Unit, Lease, User, Role
from app.schemas import PropertyIn, PropertyOut
from app.deps import get_current_user, require_roles

router = APIRouter(prefix="/api/properties", tags=["Properties"])
STAFF = (Role.super_admin, Role.admin, Role.manager, Role.agent)


def visible_query(db: Session, user: User):
    """Each role only sees the properties that concern them."""
    q = db.query(Property)
    if user.role == Role.owner:
        q = q.filter(Property.owner_id == user.id)
    elif user.role == Role.manager:
        q = q.filter(Property.manager_id == user.id)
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
           _: User = Depends(require_roles(*STAFF))):
    p = Property(**data.model_dump())
    db.add(p); db.commit(); db.refresh(p)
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
def update(pid: int, data: PropertyIn, db: Session = Depends(get_db),
           user: User = Depends(require_roles(*STAFF))):
    p = db.get(Property, pid)
    if not p:
        raise HTTPException(404, "Property not found")
    payload = data.model_dump()
    if user.role == Role.manager:
        if p.manager_id != user.id:
            raise HTTPException(403, "You do not manage this property")
        if payload.get("owner_id") != p.owner_id or payload.get("manager_id") != p.manager_id:
            raise HTTPException(
                403,
                "Managers cannot modify property ownership or manager assignment",
            )
    for k, v in payload.items():
        setattr(p, k, v)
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
