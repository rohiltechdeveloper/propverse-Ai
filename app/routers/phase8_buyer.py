"""Phase 8 Buyer / Prospective Tenant Transaction Portal API Router."""

from __future__ import annotations

from typing import Optional

from fastapi import APIRouter, Depends, HTTPException
from fastapi.responses import Response
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy.orm import Session

from app.database import get_db
from app.models import User
from app.owner_manager_deps import require_canonical_roles
from app.owner_manager_models import PropertyOffer
from app.services.transaction_docs_service import (
    acknowledge_agreement_by_buyer,
    acknowledge_transaction_document,
    download_transaction_document_bytes,
    list_transaction_documents,
    serialize_agreement,
    serialize_transaction_doc,
)
from app.services.transaction_service import (
    authorize_transaction_actor,
    confirm_transaction_participation,
    serialize_transaction,
)
from app.services.transaction_upi_service import (
    generate_payment_upi_instructions,
    record_buyer_payment_initiated,
    serialize_payment,
)
from app.transaction_models import (
    PropertyTransaction,
    TransactionAgreement,
    TransactionPayment,
    TransactionPaymentReminder,
    TransactionRegistrationMilestone,
)

router = APIRouter(prefix="/api/v1/buyer", tags=["Buyer / Tenant Transaction Portal"])


class BuyerAckIn(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True, extra="forbid")
    notes: Optional[str] = Field(default=None, max_length=500)


class BuyerAgreementAckIn(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True, extra="forbid")
    signature_provider_ref: Optional[str] = Field(default=None, max_length=160)


class BuyerPaymentInitIn(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True, extra="forbid")
    utr_reference: Optional[str] = Field(default=None, max_length=80)


def _require_buyer_user(user: User = Depends(require_canonical_roles("tenant", "user"))) -> User:
    return user


@router.get("/offers")
def buyer_list_offers(
    db: Session = Depends(get_db),
    buyer_user: User = Depends(_require_buyer_user),
):
    rows = db.query(PropertyOffer).filter(PropertyOffer.buyer_user_id == buyer_user.id).order_by(PropertyOffer.id.desc()).all()
    return {
        "items": [
            {
                "id": o.id,
                "property_id": o.property_id,
                "listing_id": o.listing_id,
                "offer_amount": float(o.offer_amount),
                "counter_amount": float(o.counter_amount) if o.counter_amount is not None else None,
                "status": o.status,
                "created_at": o.created_at.isoformat() if o.created_at else None,
            }
            for o in rows
        ]
    }


@router.get("/transactions")
def buyer_list_transactions(
    db: Session = Depends(get_db),
    buyer_user: User = Depends(_require_buyer_user),
):
    rows = db.query(PropertyTransaction).filter(PropertyTransaction.buyer_user_id == buyer_user.id).order_by(PropertyTransaction.id.desc()).all()
    return {"items": [serialize_transaction(db, r) for r in rows], "total": len(rows)}


@router.get("/transactions/{tx_id}")
def buyer_get_transaction(
    tx_id: int,
    db: Session = Depends(get_db),
    buyer_user: User = Depends(_require_buyer_user),
):
    tx, _ = authorize_transaction_actor(db, buyer_user, tx_id, allowed_roles=("buyer",))
    data = serialize_transaction(db, tx)
    if tx.transaction_type == "SALE":
        reg = db.query(TransactionRegistrationMilestone).filter_by(transaction_id=tx.id).first()
        data["registration_milestone"] = {
            "status": reg.milestone_status if reg else "NOT_STARTED",
            "appointment_at": reg.appointment_at.isoformat() if (reg and reg.appointment_at) else None,
        }
    return data


@router.post("/transactions/{tx_id}/confirm")
def buyer_confirm_transaction(
    tx_id: int,
    db: Session = Depends(get_db),
    buyer_user: User = Depends(_require_buyer_user),
):
    tx = confirm_transaction_participation(db, transaction_id=tx_id, actor_user=buyer_user)
    return serialize_transaction(db, tx)


@router.get("/transactions/{tx_id}/documents")
def buyer_list_shared_documents(
    tx_id: int,
    db: Session = Depends(get_db),
    buyer_user: User = Depends(_require_buyer_user),
):
    docs = list_transaction_documents(db, transaction_id=tx_id, actor_user=buyer_user)
    return {"items": [serialize_transaction_doc(d) for d in docs]}


@router.get("/documents/{doc_id}/download")
def buyer_download_shared_document(
    doc_id: int,
    db: Session = Depends(get_db),
    buyer_user: User = Depends(_require_buyer_user),
):
    doc, raw = download_transaction_document_bytes(db, document_id=doc_id, actor_user=buyer_user)
    return Response(
        content=raw,
        media_type=doc.mime_type,
        headers={"Content-Disposition": f'attachment; filename="{doc.original_filename}"'},
    )


@router.post("/documents/{doc_id}/acknowledge")
def buyer_acknowledge_document(
    doc_id: int,
    body: Optional[BuyerAckIn] = None,
    db: Session = Depends(get_db),
    buyer_user: User = Depends(_require_buyer_user),
):
    ack = acknowledge_transaction_document(
        db,
        document_id=doc_id,
        actor_user=buyer_user,
        notes=body.notes if body else None,
    )
    return {"document_id": ack.document_id, "acknowledged_at": ack.acknowledged_at.isoformat()}


@router.get("/transactions/{tx_id}/agreements")
def buyer_list_agreements(
    tx_id: int,
    db: Session = Depends(get_db),
    buyer_user: User = Depends(_require_buyer_user),
):
    tx, _ = authorize_transaction_actor(db, buyer_user, tx_id, allowed_roles=("buyer",))
    rows = db.query(TransactionAgreement).filter_by(transaction_id=tx.id).order_by(TransactionAgreement.id.desc()).all()
    return {"items": [serialize_agreement(r) for r in rows]}


@router.post("/agreements/{agreement_id}/acknowledge")
def buyer_acknowledge_agreement(
    agreement_id: int,
    body: Optional[BuyerAgreementAckIn] = None,
    db: Session = Depends(get_db),
    buyer_user: User = Depends(_require_buyer_user),
):
    agr = acknowledge_agreement_by_buyer(
        db,
        agreement_id=agreement_id,
        actor_user=buyer_user,
        signature_provider_ref=body.signature_provider_ref if body else None,
    )
    return serialize_agreement(agr)


@router.get("/transactions/{tx_id}/payments")
def buyer_list_payments(
    tx_id: int,
    db: Session = Depends(get_db),
    buyer_user: User = Depends(_require_buyer_user),
):
    tx, _ = authorize_transaction_actor(db, buyer_user, tx_id, allowed_roles=("buyer",))
    rows = db.query(TransactionPayment).filter_by(transaction_id=tx.id).order_by(TransactionPayment.due_date.asc()).all()
    return {"items": [serialize_payment(r) for r in rows]}


@router.get("/payments/{payment_id}/upi-instructions")
def buyer_get_upi_instructions(
    payment_id: int,
    db: Session = Depends(get_db),
    buyer_user: User = Depends(_require_buyer_user),
):
    return generate_payment_upi_instructions(db, payment_id=payment_id, actor_user=buyer_user)


@router.get("/payments/{payment_id}/upi-qr.svg")
def buyer_get_upi_qr_svg(
    payment_id: int,
    db: Session = Depends(get_db),
    buyer_user: User = Depends(_require_buyer_user),
):
    data = generate_payment_upi_instructions(db, payment_id=payment_id, actor_user=buyer_user)
    return Response(content=data["qr_svg"], media_type="image/svg+xml")


@router.post("/payments/{payment_id}/initiate")
def buyer_mark_payment_initiated(
    payment_id: int,
    body: Optional[BuyerPaymentInitIn] = None,
    db: Session = Depends(get_db),
    buyer_user: User = Depends(_require_buyer_user),
):
    pay = record_buyer_payment_initiated(
        db,
        payment_id=payment_id,
        actor_user=buyer_user,
        utr_reference=body.utr_reference if body else None,
    )
    return serialize_payment(pay)


@router.get("/transactions/{tx_id}/payment-reminders")
def buyer_list_payment_reminders(
    tx_id: int,
    db: Session = Depends(get_db),
    buyer_user: User = Depends(_require_buyer_user),
):
    tx, _ = authorize_transaction_actor(db, buyer_user, tx_id, allowed_roles=("buyer",))
    rems = (
        db.query(TransactionPaymentReminder)
        .filter_by(transaction_id=tx.id, recipient_user_id=buyer_user.id)
        .order_by(TransactionPaymentReminder.scheduled_at.asc())
        .all()
    )
    return {
        "items": [
            {
                "id": r.id,
                "payment_id": r.payment_id,
                "channel": r.channel,
                "reminder_kind": r.reminder_kind,
                "scheduled_at": r.scheduled_at.isoformat() if r.scheduled_at else None,
                "delivery_status": r.delivery_status,
            }
            for r in rems
        ]
    }
