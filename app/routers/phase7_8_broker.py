"""Phase 7 & Phase 8 Broker Portal API Router (Advisory Intelligence & Transaction Coordination)."""

from __future__ import annotations

import base64
from datetime import date, datetime
from typing import Optional

from fastapi import APIRouter, Depends, HTTPException, Query
from fastapi.responses import Response
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy.orm import Session

from app.database import get_db
from app.models import User
from app.services.broker_auth import require_broker_user
from app.services.deal_intelligence_service import (
    analyze_property_offer_service,
    generate_negotiation_insights_service,
    list_property_offer_intelligence,
)
from app.services.transaction_docs_service import (
    create_or_prepare_agreement,
    download_transaction_document_bytes,
    list_transaction_documents,
    serialize_agreement,
    serialize_transaction_doc,
    update_registration_milestone,
    upload_transaction_document,
)
from app.services.transaction_service import authorize_transaction_actor, serialize_transaction
from app.services.transaction_upi_service import generate_payment_upi_instructions, serialize_payment
from app.transaction_models import (
    PropertyTransaction,
    TransactionAgreement,
    TransactionPayment,
    TransactionPaymentReminder,
)

router = APIRouter(prefix="/api/v1/broker", tags=["Broker Deal Intelligence & Transactions"])


class BrokerAgreementCreateIn(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True, extra="forbid")
    title: str = Field(..., min_length=2, max_length=200)
    agreement_type: str = Field(default="sale_agreement", max_length=40)
    terms_summary: Optional[str] = Field(default=None, max_length=4000)
    document_id: Optional[int] = Field(default=None, ge=1)
    effective_date: Optional[date] = None
    expiration_date: Optional[date] = None
    mark_prepared: bool = True


class BrokerDocUploadIn(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True, extra="forbid")
    filename: str = Field(..., min_length=1, max_length=240)
    title: str = Field(..., min_length=1, max_length=200)
    category: str = Field(default="general", max_length=60)
    content_type: Optional[str] = Field(default=None, max_length=80)
    file_base64: str = Field(..., min_length=4)
    expires_at: Optional[date] = None


class BrokerRegistrationUpdateIn(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True, extra="forbid")
    milestone_status: str = Field(..., max_length=60)
    appointment_at: Optional[datetime] = None
    evidence_document_id: Optional[int] = Field(default=None, ge=1)
    notes: Optional[str] = Field(default=None, max_length=2000)


@router.get("/properties/{property_id}/offers/intelligence")
def broker_property_offers_intelligence(
    property_id: int,
    db: Session = Depends(get_db),
    broker_user: User = Depends(require_broker_user),
):
    return list_property_offer_intelligence(db, property_id=property_id, actor_user=broker_user)


@router.post("/offers/{offer_id}/negotiation-insights")
def broker_offer_negotiation_insights(
    offer_id: int,
    use_mock: bool = Query(default=False),
    db: Session = Depends(get_db),
    broker_user: User = Depends(require_broker_user),
):
    return generate_negotiation_insights_service(
        db,
        offer_id=offer_id,
        actor_user=broker_user,
        use_mock=use_mock,
    )


@router.post("/offers/{offer_id}/analyze")
def broker_analyze_offer(
    offer_id: int,
    use_mock: bool = Query(default=False),
    db: Session = Depends(get_db),
    broker_user: User = Depends(require_broker_user),
):
    return analyze_property_offer_service(db, offer_id=offer_id, actor_user=broker_user, use_mock=use_mock)


@router.get("/transactions")
def broker_list_transactions(
    db: Session = Depends(get_db),
    broker_user: User = Depends(require_broker_user),
):
    rows = db.query(PropertyTransaction).filter(PropertyTransaction.broker_id == broker_user.id).order_by(PropertyTransaction.id.desc()).all()
    items = []
    for r in rows:
        try:
            authorize_transaction_actor(db, broker_user, r.id, allowed_roles=("broker",))
            items.append(serialize_transaction(db, r))
        except HTTPException:
            continue
    return {"items": items, "total": len(items)}


@router.get("/transactions/{tx_id}")
def broker_get_transaction(
    tx_id: int,
    db: Session = Depends(get_db),
    broker_user: User = Depends(require_broker_user),
):
    tx, _ = authorize_transaction_actor(db, broker_user, tx_id, allowed_roles=("broker",))
    return serialize_transaction(db, tx)


@router.post("/transactions/{tx_id}/documents", status_code=201)
def broker_upload_tx_document(
    tx_id: int,
    body: BrokerDocUploadIn,
    db: Session = Depends(get_db),
    broker_user: User = Depends(require_broker_user),
):
    try:
        raw = base64.b64decode(body.file_base64, validate=True)
    except Exception as exc:
        raise HTTPException(422, "Invalid base64 file payload.") from exc
    doc = upload_transaction_document(
        db,
        transaction_id=tx_id,
        actor_user=broker_user,
        filename=body.filename,
        file_bytes=raw,
        title=body.title,
        category=body.category,
        content_type=body.content_type,
        expires_at=body.expires_at,
    )
    return serialize_transaction_doc(doc)


@router.get("/transactions/{tx_id}/documents")
def broker_list_tx_documents(
    tx_id: int,
    db: Session = Depends(get_db),
    broker_user: User = Depends(require_broker_user),
):
    docs = list_transaction_documents(db, transaction_id=tx_id, actor_user=broker_user)
    return {"items": [serialize_transaction_doc(d) for d in docs]}


@router.get("/documents/{doc_id}/download")
def broker_download_tx_document(
    doc_id: int,
    db: Session = Depends(get_db),
    broker_user: User = Depends(require_broker_user),
):
    doc, raw = download_transaction_document_bytes(db, document_id=doc_id, actor_user=broker_user)
    return Response(
        content=raw,
        media_type=doc.mime_type,
        headers={"Content-Disposition": f'attachment; filename="{doc.original_filename}"'},
    )


@router.post("/transactions/{tx_id}/agreements", status_code=201)
def broker_prepare_agreement(
    tx_id: int,
    body: BrokerAgreementCreateIn,
    db: Session = Depends(get_db),
    broker_user: User = Depends(require_broker_user),
):
    agr = create_or_prepare_agreement(
        db,
        transaction_id=tx_id,
        actor_user=broker_user,
        title=body.title,
        agreement_type=body.agreement_type,
        terms_summary=body.terms_summary,
        document_id=body.document_id,
        effective_date=body.effective_date,
        expiration_date=body.expiration_date,
        mark_prepared=body.mark_prepared,
    )
    return serialize_agreement(agr)


@router.get("/transactions/{tx_id}/agreements")
def broker_list_agreements(
    tx_id: int,
    db: Session = Depends(get_db),
    broker_user: User = Depends(require_broker_user),
):
    tx, _ = authorize_transaction_actor(db, broker_user, tx_id, allowed_roles=("broker",))
    rows = db.query(TransactionAgreement).filter_by(transaction_id=tx.id).order_by(TransactionAgreement.id.desc()).all()
    return {"items": [serialize_agreement(r) for r in rows]}


@router.get("/transactions/{tx_id}/payments")
def broker_list_tx_payments(
    tx_id: int,
    db: Session = Depends(get_db),
    broker_user: User = Depends(require_broker_user),
):
    tx, _ = authorize_transaction_actor(db, broker_user, tx_id, allowed_roles=("broker",))
    rows = db.query(TransactionPayment).filter_by(transaction_id=tx.id).order_by(TransactionPayment.due_date.asc()).all()
    return {"items": [serialize_payment(r) for r in rows]}


@router.get("/payments/{payment_id}/upi-instructions")
def broker_get_payment_upi_instructions(
    payment_id: int,
    db: Session = Depends(get_db),
    broker_user: User = Depends(require_broker_user),
):
    return generate_payment_upi_instructions(db, payment_id=payment_id, actor_user=broker_user)


@router.get("/transactions/{tx_id}/payment-reminders")
def broker_list_payment_reminders(
    tx_id: int,
    db: Session = Depends(get_db),
    broker_user: User = Depends(require_broker_user),
):
    tx, _ = authorize_transaction_actor(db, broker_user, tx_id, allowed_roles=("broker",))
    rems = db.query(TransactionPaymentReminder).filter_by(transaction_id=tx.id).order_by(TransactionPaymentReminder.scheduled_at.asc()).all()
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


@router.patch("/transactions/{tx_id}/registration")
def broker_coordinate_registration(
    tx_id: int,
    body: BrokerRegistrationUpdateIn,
    db: Session = Depends(get_db),
    broker_user: User = Depends(require_broker_user),
):
    reg = update_registration_milestone(
        db,
        transaction_id=tx_id,
        actor_user=broker_user,
        milestone_status=body.milestone_status,
        appointment_at=body.appointment_at,
        evidence_document_id=body.evidence_document_id,
        notes=body.notes,
    )
    return {
        "transaction_id": reg.transaction_id,
        "milestone_status": reg.milestone_status,
        "appointment_at": reg.appointment_at.isoformat() if reg.appointment_at else None,
    }
