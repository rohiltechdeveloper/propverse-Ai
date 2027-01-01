"""Phase 7 & Phase 8 Owner Portal API Router (Deal Intelligence + Transaction Coordination)."""

from __future__ import annotations

import base64
from datetime import date, datetime
from typing import Any, Optional

from fastapi import APIRouter, Depends, HTTPException, Query
from fastapi.responses import Response
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy.orm import Session

from app.database import get_db
from app.models import Role, User
from app.owner_manager_deps import create_notification
from app.owner_manager_models import Deal, PropertyListing, PropertyOffer, utc_now
from app.services.deal_intelligence_service import (
    analyze_property_offer_service,
    compare_property_offers_service,
    generate_negotiation_insights_service,
    list_property_offer_intelligence,
)
from app.services.followup_manager import cancel_followups_for_client_property
from app.services.marketplace_actor import require_owner_marketplace_actor
from app.services.transaction_docs_service import (
    approve_agreement_by_owner,
    close_transaction,
    create_or_prepare_agreement,
    download_transaction_document_bytes,
    initiate_or_accept_pm_handover,
    list_transaction_documents,
    onboard_and_confirm_rental_occupancy,
    record_agreement_signed,
    review_transaction_document,
    serialize_agreement,
    serialize_transaction_doc,
    share_transaction_document,
    update_registration_milestone,
    upload_transaction_document,
)
from app.services.transaction_service import (
    authorize_transaction_actor,
    confirm_transaction_participation,
    create_transaction_from_offer,
    dispatch_tx_event_safe,
    serialize_transaction,
)
from app.services.transaction_upi_service import (
    cancel_transaction_payment,
    confirm_manual_payment,
    create_payment_schedule_obligation,
    generate_payment_upi_instructions,
    render_upi_qr_svg,
    serialize_payment,
    serialize_upi_config,
    upsert_owner_upi_config,
)
from app.transaction_models import (
    OwnerUpiConfiguration,
    PropertyTransaction,
    TransactionAgreement,
    TransactionPayment,
    TransactionPaymentReminder,
    TransactionRegistrationMilestone,
)

router = APIRouter(prefix="/api/v1/owner", tags=["Owner Deal Intelligence & Transactions"])


class OfferCompareIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    offer_ids: Optional[list[int]] = None
    use_mock: bool = False


class OfferAnalyzeIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    refresh: bool = False
    use_mock: bool = False
    security_deposit: Optional[float] = Field(default=None, ge=0)
    down_payment: Optional[float] = Field(default=None, ge=0)
    payment_schedule: Optional[list[str]] = None
    financing_conditions: Optional[str] = Field(default=None, max_length=800)
    contingencies: Optional[list[str]] = None
    proposed_closing_date: Optional[str] = Field(default=None, max_length=32)
    offer_expiration: Optional[str] = Field(default=None, max_length=32)
    financial_readiness_verified: Optional[bool] = None
    verified_readiness_evidence: Optional[str] = Field(default=None, max_length=600)
    supplied_documents: Optional[list[str]] = None
    fees_and_deductions: Optional[list[dict[str, Any]]] = None


class OfferDecisionBody(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True, extra="forbid")
    comment: Optional[str] = Field(default=None, max_length=500)
    create_transaction: bool = True


class TransactionCreateIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    offer_id: int = Field(..., ge=1)
    buyer_confirmed: bool = False


class TransactionDocUploadIn(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True, extra="forbid")
    filename: str = Field(..., min_length=1, max_length=240)
    title: str = Field(..., min_length=1, max_length=200)
    category: str = Field(default="general", max_length=60)
    content_type: Optional[str] = Field(default=None, max_length=80)
    file_base64: str = Field(..., min_length=4)
    expires_at: Optional[date] = None


class DocShareIn(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True, extra="forbid")
    grantee_role: str = Field(..., max_length=32)
    grantee_user_id: Optional[int] = Field(default=None, ge=1)
    can_download: bool = True


class DocReviewIn(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True, extra="forbid")
    status: str = Field(..., max_length=32)
    notes: Optional[str] = Field(default=None, max_length=500)


class AgreementCreateIn(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True, extra="forbid")
    title: str = Field(..., min_length=2, max_length=200)
    agreement_type: str = Field(default="sale_agreement", max_length=40)
    terms_summary: Optional[str] = Field(default=None, max_length=4000)
    document_id: Optional[int] = Field(default=None, ge=1)
    effective_date: Optional[date] = None
    expiration_date: Optional[date] = None
    mark_prepared: bool = True


class AgreementApproveIn(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True, extra="forbid")
    approved: bool = True
    notes: Optional[str] = Field(default=None, max_length=500)


class AgreementSignIn(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True, extra="forbid")
    signature_provider_ref: str = Field(..., min_length=3, max_length=160)


class UpiConfigIn(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True, extra="forbid")
    upi_vpa: str = Field(..., min_length=5, max_length=120)
    payee_display_name: str = Field(..., min_length=2, max_length=120)
    property_id: Optional[int] = Field(default=None, ge=1)
    payment_instructions: Optional[str] = Field(default=None, max_length=1000)


class PaymentScheduleCreateIn(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True, extra="forbid")
    schedule_type: str = Field(..., max_length=40)
    title: str = Field(..., min_length=2, max_length=200)
    expected_amount: float = Field(..., gt=0)
    due_date: date
    currency: Optional[str] = Field(default=None, max_length=10)
    generate_upi_instructions: bool = True


class ManualPaymentConfirmIn(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True, extra="forbid")
    amount_received: float = Field(..., gt=0)
    utr_number: str = Field(..., min_length=4, max_length=80)
    payment_date: Optional[datetime] = None
    notes: Optional[str] = Field(default=None, max_length=500)


class RegistrationUpdateIn(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True, extra="forbid")
    milestone_status: str = Field(..., max_length=60)
    appointment_at: Optional[datetime] = None
    evidence_document_id: Optional[int] = Field(default=None, ge=1)
    notes: Optional[str] = Field(default=None, max_length=2000)


class RentalOnboardIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    unit_id: Optional[int] = Field(default=None, ge=1)
    move_in_date: Optional[date] = None
    confirm_occupancy: bool = False


class RentalHandoverIn(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True, extra="forbid")
    property_manager_id: Optional[int] = Field(default=None, ge=1)
    accept_handover: bool = False
    notes: Optional[str] = Field(default=None, max_length=1000)


# ---------------------------------------------------------------------------
# Phase 7 Owner Offer Intelligence & Decisions
# ---------------------------------------------------------------------------

@router.post("/properties/{property_id}/offers/compare")
def owner_compare_offers(
    property_id: int,
    body: Optional[OfferCompareIn] = None,
    db: Session = Depends(get_db),
    owner_user: User = Depends(require_owner_marketplace_actor),
):
    return compare_property_offers_service(
        db,
        property_id=property_id,
        actor_user=owner_user,
        offer_ids=body.offer_ids if body else None,
        use_mock=bool(body.use_mock) if body else False,
    )


@router.get("/properties/{property_id}/offers/intelligence")
def owner_property_offers_intelligence(
    property_id: int,
    db: Session = Depends(get_db),
    owner_user: User = Depends(require_owner_marketplace_actor),
):
    return list_property_offer_intelligence(db, property_id=property_id, actor_user=owner_user)


@router.get("/offers/{offer_id}/intelligence")
def owner_get_offer_intelligence(
    offer_id: int,
    refresh: bool = Query(default=False),
    use_mock: bool = Query(default=False),
    db: Session = Depends(get_db),
    owner_user: User = Depends(require_owner_marketplace_actor),
):
    return analyze_property_offer_service(
        db,
        offer_id=offer_id,
        actor_user=owner_user,
        refresh=refresh,
        use_mock=use_mock,
    )


@router.post("/offers/{offer_id}/analyze")
def owner_analyze_offer_detailed(
    offer_id: int,
    body: OfferAnalyzeIn,
    db: Session = Depends(get_db),
    owner_user: User = Depends(require_owner_marketplace_actor),
):
    extra = body.model_dump(exclude={"refresh", "use_mock"}, exclude_none=True)
    return analyze_property_offer_service(
        db,
        offer_id=offer_id,
        actor_user=owner_user,
        extra_terms=extra,
        refresh=body.refresh,
        use_mock=body.use_mock,
    )


@router.post("/offers/{offer_id}/negotiation-insights")
def owner_offer_negotiation_insights(
    offer_id: int,
    use_mock: bool = Query(default=False),
    db: Session = Depends(get_db),
    owner_user: User = Depends(require_owner_marketplace_actor),
):
    return generate_negotiation_insights_service(
        db,
        offer_id=offer_id,
        actor_user=owner_user,
        use_mock=use_mock,
    )


@router.post("/offers/{offer_id}/accept")
def owner_accept_offer(
    offer_id: int,
    body: Optional[OfferDecisionBody] = None,
    db: Session = Depends(get_db),
    owner_user: User = Depends(require_owner_marketplace_actor),
):
    offer = db.get(PropertyOffer, offer_id)
    if offer is None:
        raise HTTPException(404, "Offer not found.")
    if owner_user.role != Role.super_admin and offer.owner_id != owner_user.id:
        raise HTTPException(403, "Only the property owner can accept offers.")
    if offer.status not in ("pending", "countered"):
        raise HTTPException(409, "Offer can no longer be accepted.")

    listing = db.get(PropertyListing, offer.listing_id)
    offer.status = "accepted"
    offer.owner_comment = (body.comment if body else None)
    offer.decided_at = utc_now()
    if listing:
        listing.status = "under_offer"

    deal = Deal(
        offer_id=offer.id,
        listing_id=offer.listing_id,
        property_id=offer.property_id,
        owner_id=offer.owner_id,
        buyer_user_id=offer.buyer_user_id,
        broker_id=offer.broker_id,
        deal_type="sale" if (listing and listing.purpose == "sale") else "rent",
        agreed_amount=offer.counter_amount or offer.offer_amount,
        status="initiated",
    )
    db.add(deal)
    db.flush()
    cancel_followups_for_client_property(
        db,
        property_id=offer.property_id,
        buyer_user_id=offer.buyer_user_id,
        reason=f"Offer #{offer.id} accepted.",
        commit=False,
    )
    create_notification(
        db,
        user_id=offer.buyer_user_id,
        title="Your Offer Was Accepted!",
        message=f"Offer #{offer.id} accepted. Transaction workspace is ready.",
        notif_type="success",
        entity_type="offer",
        entity_id=offer.id,
    )
    db.commit()
    db.refresh(offer)
    db.refresh(deal)

    tx_out = None
    if body is None or body.create_transaction:
        tx, _ = create_transaction_from_offer(
            db,
            offer_id=offer.id,
            actor_user=owner_user,
            deal_id=deal.id,
            auto_confirm_owner=True,
        )
        tx_out = serialize_transaction(db, tx)

    return {
        "offer": {
            "id": offer.id,
            "property_id": offer.property_id,
            "status": offer.status,
            "agreed_amount": float(offer.counter_amount or offer.offer_amount),
        },
        "deal_id": deal.id,
        "transaction": tx_out,
    }


@router.post("/offers/{offer_id}/reject")
def owner_reject_offer(
    offer_id: int,
    body: Optional[OfferDecisionBody] = None,
    db: Session = Depends(get_db),
    owner_user: User = Depends(require_owner_marketplace_actor),
):
    offer = db.get(PropertyOffer, offer_id)
    if offer is None:
        raise HTTPException(404, "Offer not found.")
    if owner_user.role != Role.super_admin and offer.owner_id != owner_user.id:
        raise HTTPException(403, "Only the property owner can reject offers.")
    if offer.status in ("accepted", "withdrawn"):
        raise HTTPException(409, f"Cannot reject offer in status '{offer.status}'.")
    offer.status = "rejected"
    offer.owner_comment = body.comment if body else None
    offer.decided_at = utc_now()
    db.commit()
    db.refresh(offer)
    return {"id": offer.id, "status": offer.status, "owner_comment": offer.owner_comment}


# ---------------------------------------------------------------------------
# Phase 8 Owner Transaction Workspace, Docs, Agreements, UPI, Payments, Closure
# ---------------------------------------------------------------------------

@router.post("/transactions", status_code=201)
def owner_create_transaction(
    body: TransactionCreateIn,
    db: Session = Depends(get_db),
    owner_user: User = Depends(require_owner_marketplace_actor),
):
    tx, dup = create_transaction_from_offer(
        db,
        offer_id=body.offer_id,
        actor_user=owner_user,
        buyer_confirmed=body.buyer_confirmed,
    )
    out = serialize_transaction(db, tx)
    out["duplicate"] = dup
    return out


@router.get("/transactions")
def owner_list_transactions(
    status: Optional[str] = Query(default=None, max_length=40),
    page: int = Query(default=1, ge=1),
    limit: int = Query(default=20, ge=1, le=100),
    db: Session = Depends(get_db),
    owner_user: User = Depends(require_owner_marketplace_actor),
):
    q = db.query(PropertyTransaction).filter(PropertyTransaction.owner_id == owner_user.id)
    if status:
        q = q.filter(PropertyTransaction.transaction_status == status.strip().lower())
    total = q.count()
    rows = q.order_by(PropertyTransaction.id.desc()).offset((page - 1) * limit).limit(limit).all()
    return {"items": [serialize_transaction(db, r) for r in rows], "total": total, "page": page, "limit": limit}


@router.get("/transactions/{tx_id}")
def owner_get_transaction(
    tx_id: int,
    db: Session = Depends(get_db),
    owner_user: User = Depends(require_owner_marketplace_actor),
):
    tx, _ = authorize_transaction_actor(db, owner_user, tx_id, allowed_roles=("property_owner",))
    return serialize_transaction(db, tx)


@router.post("/transactions/{tx_id}/confirm")
def owner_confirm_transaction(
    tx_id: int,
    db: Session = Depends(get_db),
    owner_user: User = Depends(require_owner_marketplace_actor),
):
    tx = confirm_transaction_participation(db, transaction_id=tx_id, actor_user=owner_user)
    return serialize_transaction(db, tx)


@router.post("/transactions/{tx_id}/documents", status_code=201)
def owner_upload_tx_document(
    tx_id: int,
    body: TransactionDocUploadIn,
    db: Session = Depends(get_db),
    owner_user: User = Depends(require_owner_marketplace_actor),
):
    try:
        raw = base64.b64decode(body.file_base64, validate=True)
    except Exception as exc:
        raise HTTPException(422, "Invalid base64 file payload.") from exc
    doc = upload_transaction_document(
        db,
        transaction_id=tx_id,
        actor_user=owner_user,
        filename=body.filename,
        file_bytes=raw,
        title=body.title,
        category=body.category,
        content_type=body.content_type,
        expires_at=body.expires_at,
    )
    return serialize_transaction_doc(doc)


@router.get("/transactions/{tx_id}/documents")
def owner_list_tx_documents(
    tx_id: int,
    db: Session = Depends(get_db),
    owner_user: User = Depends(require_owner_marketplace_actor),
):
    docs = list_transaction_documents(db, transaction_id=tx_id, actor_user=owner_user)
    return {"items": [serialize_transaction_doc(d) for d in docs]}


@router.post("/documents/{doc_id}/share")
def owner_share_tx_document(
    doc_id: int,
    body: DocShareIn,
    db: Session = Depends(get_db),
    owner_user: User = Depends(require_owner_marketplace_actor),
):
    perm = share_transaction_document(
        db,
        document_id=doc_id,
        actor_user=owner_user,
        grantee_role=body.grantee_role,
        grantee_user_id=body.grantee_user_id,
        can_download=body.can_download,
    )
    return {"id": perm.id, "document_id": perm.document_id, "grantee_role": perm.grantee_role, "can_download": perm.can_download}


@router.post("/documents/{doc_id}/review")
def owner_review_tx_document(
    doc_id: int,
    body: DocReviewIn,
    db: Session = Depends(get_db),
    owner_user: User = Depends(require_owner_marketplace_actor),
):
    doc = review_transaction_document(
        db,
        document_id=doc_id,
        actor_user=owner_user,
        status=body.status,
        notes=body.notes,
    )
    return serialize_transaction_doc(doc)


@router.get("/documents/{doc_id}/download")
def owner_download_tx_document(
    doc_id: int,
    db: Session = Depends(get_db),
    owner_user: User = Depends(require_owner_marketplace_actor),
):
    doc, raw = download_transaction_document_bytes(db, document_id=doc_id, actor_user=owner_user)
    return Response(
        content=raw,
        media_type=doc.mime_type,
        headers={"Content-Disposition": f'attachment; filename="{doc.original_filename}"'},
    )


@router.post("/transactions/{tx_id}/agreements", status_code=201)
def owner_prepare_agreement(
    tx_id: int,
    body: AgreementCreateIn,
    db: Session = Depends(get_db),
    owner_user: User = Depends(require_owner_marketplace_actor),
):
    agr = create_or_prepare_agreement(
        db,
        transaction_id=tx_id,
        actor_user=owner_user,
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
def owner_list_agreements(
    tx_id: int,
    db: Session = Depends(get_db),
    owner_user: User = Depends(require_owner_marketplace_actor),
):
    tx, _ = authorize_transaction_actor(db, owner_user, tx_id, allowed_roles=("property_owner",))
    rows = db.query(TransactionAgreement).filter_by(transaction_id=tx.id).order_by(TransactionAgreement.id.desc()).all()
    return {"items": [serialize_agreement(r) for r in rows]}


@router.post("/agreements/{agreement_id}/approve")
def owner_approve_agreement(
    agreement_id: int,
    body: Optional[AgreementApproveIn] = None,
    db: Session = Depends(get_db),
    owner_user: User = Depends(require_owner_marketplace_actor),
):
    agr = approve_agreement_by_owner(
        db,
        agreement_id=agreement_id,
        actor_user=owner_user,
        approved=body.approved if body else True,
        notes=body.notes if body else None,
    )
    return serialize_agreement(agr)


@router.post("/agreements/{agreement_id}/sign")
def owner_sign_agreement(
    agreement_id: int,
    body: AgreementSignIn,
    db: Session = Depends(get_db),
    owner_user: User = Depends(require_owner_marketplace_actor),
):
    agr = record_agreement_signed(
        db,
        agreement_id=agreement_id,
        actor_user=owner_user,
        signature_provider_ref=body.signature_provider_ref,
    )
    return serialize_agreement(agr)


@router.put("/upi-config")
def owner_set_upi_config(
    body: UpiConfigIn,
    db: Session = Depends(get_db),
    owner_user: User = Depends(require_owner_marketplace_actor),
):
    cfg = upsert_owner_upi_config(
        db,
        owner_user=owner_user,
        upi_vpa=body.upi_vpa,
        payee_display_name=body.payee_display_name,
        property_id=body.property_id,
        payment_instructions=body.payment_instructions,
    )
    return serialize_upi_config(cfg)


@router.get("/upi-config")
def owner_list_upi_configs(
    db: Session = Depends(get_db),
    owner_user: User = Depends(require_owner_marketplace_actor),
):
    rows = db.query(OwnerUpiConfiguration).filter_by(owner_id=owner_user.id, is_active=True).all()
    return {"items": [serialize_upi_config(r) for r in rows]}


@router.post("/transactions/{tx_id}/payment-schedules", status_code=201)
def owner_create_payment_schedule(
    tx_id: int,
    body: PaymentScheduleCreateIn,
    db: Session = Depends(get_db),
    owner_user: User = Depends(require_owner_marketplace_actor),
):
    sched, pay = create_payment_schedule_obligation(
        db,
        transaction_id=tx_id,
        actor_user=owner_user,
        schedule_type=body.schedule_type,
        title=body.title,
        expected_amount=body.expected_amount,
        due_date=body.due_date,
        currency=body.currency,
        generate_upi_instructions=body.generate_upi_instructions,
    )
    return {"schedule_id": sched.id, "payment": serialize_payment(pay)}


@router.get("/transactions/{tx_id}/payments")
def owner_list_tx_payments(
    tx_id: int,
    db: Session = Depends(get_db),
    owner_user: User = Depends(require_owner_marketplace_actor),
):
    tx, _ = authorize_transaction_actor(db, owner_user, tx_id, allowed_roles=("property_owner",))
    rows = db.query(TransactionPayment).filter_by(transaction_id=tx.id).order_by(TransactionPayment.due_date.asc()).all()
    return {"items": [serialize_payment(r) for r in rows]}


@router.get("/payments/{payment_id}/upi-instructions")
def owner_get_payment_upi_instructions(
    payment_id: int,
    db: Session = Depends(get_db),
    owner_user: User = Depends(require_owner_marketplace_actor),
):
    return generate_payment_upi_instructions(db, payment_id=payment_id, actor_user=owner_user)


@router.get("/payments/{payment_id}/upi-qr.svg")
def owner_get_payment_upi_qr_svg(
    payment_id: int,
    db: Session = Depends(get_db),
    owner_user: User = Depends(require_owner_marketplace_actor),
):
    data = generate_payment_upi_instructions(db, payment_id=payment_id, actor_user=owner_user)
    return Response(content=data["qr_svg"], media_type="image/svg+xml")


@router.post("/payments/{payment_id}/confirm")
def owner_confirm_manual_payment(
    payment_id: int,
    body: ManualPaymentConfirmIn,
    db: Session = Depends(get_db),
    owner_user: User = Depends(require_owner_marketplace_actor),
):
    pay = confirm_manual_payment(
        db,
        payment_id=payment_id,
        actor_user=owner_user,
        amount_received=body.amount_received,
        utr_number=body.utr_number,
        payment_date=body.payment_date,
        notes=body.notes,
    )
    return serialize_payment(pay)


@router.post("/payments/{payment_id}/cancel")
def owner_cancel_payment(
    payment_id: int,
    db: Session = Depends(get_db),
    owner_user: User = Depends(require_owner_marketplace_actor),
):
    pay = cancel_transaction_payment(db, payment_id=payment_id, actor_user=owner_user)
    return serialize_payment(pay)


@router.get("/transactions/{tx_id}/payment-reminders")
def owner_list_payment_reminders(
    tx_id: int,
    db: Session = Depends(get_db),
    owner_user: User = Depends(require_owner_marketplace_actor),
):
    tx, _ = authorize_transaction_actor(db, owner_user, tx_id, allowed_roles=("property_owner",))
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
                "attempt_count": r.attempt_count,
            }
            for r in rems
        ]
    }


@router.patch("/transactions/{tx_id}/registration")
def owner_update_registration(
    tx_id: int,
    body: RegistrationUpdateIn,
    db: Session = Depends(get_db),
    owner_user: User = Depends(require_owner_marketplace_actor),
):
    reg = update_registration_milestone(
        db,
        transaction_id=tx_id,
        actor_user=owner_user,
        milestone_status=body.milestone_status,
        appointment_at=body.appointment_at,
        evidence_document_id=body.evidence_document_id,
        notes=body.notes,
    )
    return {
        "transaction_id": reg.transaction_id,
        "milestone_status": reg.milestone_status,
        "appointment_at": reg.appointment_at.isoformat() if reg.appointment_at else None,
        "confirmed_at": reg.confirmed_at.isoformat() if reg.confirmed_at else None,
    }


@router.post("/transactions/{tx_id}/rental/onboard")
def owner_onboard_rental_tenant(
    tx_id: int,
    body: Optional[RentalOnboardIn] = None,
    db: Session = Depends(get_db),
    owner_user: User = Depends(require_owner_marketplace_actor),
):
    ho = onboard_and_confirm_rental_occupancy(
        db,
        transaction_id=tx_id,
        actor_user=owner_user,
        unit_id=body.unit_id if body else None,
        move_in_date=body.move_in_date if body else None,
        confirm_occupancy=bool(body.confirm_occupancy) if body else False,
    )
    return {
        "transaction_id": ho.transaction_id,
        "occupancy_id": ho.occupancy_id,
        "onboarding_status": ho.onboarding_status,
        "occupancy_confirmed_at": ho.occupancy_confirmed_at.isoformat() if ho.occupancy_confirmed_at else None,
    }


@router.post("/transactions/{tx_id}/rental/handover")
def owner_rental_pm_handover(
    tx_id: int,
    body: Optional[RentalHandoverIn] = None,
    db: Session = Depends(get_db),
    owner_user: User = Depends(require_owner_marketplace_actor),
):
    ho = initiate_or_accept_pm_handover(
        db,
        transaction_id=tx_id,
        actor_user=owner_user,
        property_manager_id=body.property_manager_id if body else None,
        accept_handover=bool(body.accept_handover) if body else False,
        notes=body.notes if body else None,
    )
    return {
        "transaction_id": ho.transaction_id,
        "property_manager_id": ho.property_manager_id,
        "handover_status": ho.handover_status,
        "maintenance_activated": ho.maintenance_activated,
    }


@router.post("/transactions/{tx_id}/close")
def owner_close_transaction(
    tx_id: int,
    body: Optional[OfferDecisionBody] = None,
    db: Session = Depends(get_db),
    owner_user: User = Depends(require_owner_marketplace_actor),
):
    tx = close_transaction(
        db,
        transaction_id=tx_id,
        actor_user=owner_user,
        notes=body.comment if body else None,
    )
    return serialize_transaction(db, tx)
