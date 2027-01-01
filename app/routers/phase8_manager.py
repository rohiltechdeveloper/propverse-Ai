"""Phase 8 Property Manager Rental Handover Portal API Router."""

from __future__ import annotations

from typing import Optional

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy.orm import Session

from app.database import get_db
from app.models import Property, User
from app.owner_manager_deps import require_canonical_roles
from app.owner_manager_models import ManagerAssignment
from app.services.transaction_docs_service import (
    initiate_or_accept_pm_handover,
    list_transaction_documents,
    serialize_transaction_doc,
)
from app.services.transaction_service import authorize_transaction_actor, serialize_transaction
from app.transaction_models import PropertyTransaction, TransactionHandoverRecord

router = APIRouter(prefix="/api/v1/property-manager", tags=["Property Manager Rental Handover"])


class ManagerHandoverAcceptIn(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True, extra="forbid")
    notes: Optional[str] = Field(default=None, max_length=1000)


def _require_manager_user(user: User = Depends(require_canonical_roles("property_manager", "manager"))) -> User:
    return user


@router.get("/handovers")
def manager_list_handovers(
    db: Session = Depends(get_db),
    mgr_user: User = Depends(_require_manager_user),
):
    assigned_prop_ids = [
        int(r[0])
        for r in db.query(ManagerAssignment.property_id)
        .filter(ManagerAssignment.manager_id == mgr_user.id, ManagerAssignment.status == "active")
        .all()
    ]
    q = db.query(TransactionHandoverRecord).filter(
        (TransactionHandoverRecord.property_manager_id == mgr_user.id)
        | (TransactionHandoverRecord.property_id.in_(assigned_prop_ids) if assigned_prop_ids else False)
    )
    rows = q.order_by(TransactionHandoverRecord.id.desc()).all()
    items = []
    for r in rows:
        tx = db.get(PropertyTransaction, r.transaction_id)
        prop = db.get(Property, r.property_id)
        items.append(
            {
                "id": r.id,
                "transaction_id": r.transaction_id,
                "transaction_ref": tx.transaction_ref if tx else None,
                "property_id": r.property_id,
                "property_title": prop.title if prop else None,
                "owner_id": r.owner_id,
                "buyer_tenant_user_id": r.buyer_tenant_user_id,
                "occupancy_id": r.occupancy_id,
                "onboarding_status": r.onboarding_status,
                "occupancy_confirmed_at": r.occupancy_confirmed_at.isoformat() if r.occupancy_confirmed_at else None,
                "handover_status": r.handover_status,
                "handover_accepted_at": r.handover_accepted_at.isoformat() if r.handover_accepted_at else None,
                "maintenance_activated": r.maintenance_activated,
                "notes": r.notes,
            }
        )
    return {"items": items, "total": len(items)}


@router.get("/handovers/{tx_id}")
def manager_get_handover_detail(
    tx_id: int,
    db: Session = Depends(get_db),
    mgr_user: User = Depends(_require_manager_user),
):
    tx, _ = authorize_transaction_actor(db, mgr_user, tx_id, allowed_roles=("property_manager",))
    ho = db.query(TransactionHandoverRecord).filter_by(transaction_id=tx.id).first()
    if ho is None:
        raise HTTPException(404, "Handover record not found.")
    return {
        "transaction": serialize_transaction(db, tx),
        "handover": {
            "id": ho.id,
            "onboarding_status": ho.onboarding_status,
            "occupancy_confirmed_at": ho.occupancy_confirmed_at.isoformat() if ho.occupancy_confirmed_at else None,
            "handover_status": ho.handover_status,
            "handover_accepted_at": ho.handover_accepted_at.isoformat() if ho.handover_accepted_at else None,
            "maintenance_activated": ho.maintenance_activated,
            "notes": ho.notes,
        },
    }


@router.post("/handovers/{tx_id}/accept")
def manager_accept_rental_handover(
    tx_id: int,
    body: Optional[ManagerHandoverAcceptIn] = None,
    db: Session = Depends(get_db),
    mgr_user: User = Depends(_require_manager_user),
):
    ho = initiate_or_accept_pm_handover(
        db,
        transaction_id=tx_id,
        actor_user=mgr_user,
        accept_handover=True,
        notes=body.notes if body else None,
    )
    return {
        "transaction_id": ho.transaction_id,
        "handover_status": ho.handover_status,
        "maintenance_activated": ho.maintenance_activated,
        "handover_accepted_at": ho.handover_accepted_at.isoformat() if ho.handover_accepted_at else None,
    }


@router.get("/transactions/{tx_id}/documents")
def manager_list_shared_tx_documents(
    tx_id: int,
    db: Session = Depends(get_db),
    mgr_user: User = Depends(_require_manager_user),
):
    docs = list_transaction_documents(db, transaction_id=tx_id, actor_user=mgr_user)
    return {"items": [serialize_transaction_doc(d) for d in docs]}
