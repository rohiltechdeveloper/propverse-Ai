"""Phase 8 Shared Transaction Workspace, RBAC, Stage Progression & Audit Service."""

from __future__ import annotations

import logging
from typing import Any, Optional
import uuid

from fastapi import HTTPException
from sqlalchemy.orm import Session

from app.models import Property, User
from app.owner_manager_deps import canonical_role, lock_property_row
from app.owner_manager_models import (
    BrokerAssignment,
    Deal,
    ManagerAssignment,
    PropertyListing,
    PropertyOffer,
    utc_now,
)
from app.services.broker_events import BrokerEventDispatcher, sanitize_broker_error_message
from app.services.marketplace_actor import resolve_marketplace_handler
from app.services.notification_channels import dispatch_external_channel_message, is_channel_configured
from app.services.notification_service import create_notification
from app.services.transaction_workflows import (
    RENTAL_STAGES,
    SALE_STAGES,
    TransactionWorkflowGraphState,
    get_transaction_checkpoint_state,
    sync_transaction_checkpoint,
)
from app.transaction_models import (
    PropertyTransaction,
    TransactionActivityLog,
    TransactionAgreement,
    TransactionHandoverRecord,
    TransactionNotification,
    TransactionParticipant,
    TransactionPayment,
    TransactionRegistrationMilestone,
    TransactionWorkflowState,
)

logger = logging.getLogger(__name__)


def record_transaction_activity(
    db: Session,
    *,
    transaction_id: int,
    actor_user: Optional[User],
    action: str,
    stage: Optional[str],
    summary: str,
    metadata: Optional[dict[str, Any]] = None,
) -> TransactionActivityLog:
    role_str = canonical_role(actor_user.role) if actor_user else "system"
    row = TransactionActivityLog(
        transaction_id=transaction_id,
        actor_user_id=actor_user.id if actor_user else None,
        actor_role=role_str,
        action=action[:80],
        stage=stage[:60] if stage else None,
        summary=summary[:500],
        metadata_json=metadata,
    )
    db.add(row)
    db.flush()
    return row


def emit_transaction_notification(
    db: Session,
    *,
    tx: PropertyTransaction,
    recipient_user_id: int,
    event_key: str,
    title: str,
    message: str,
    notif_type: str = "info",
    identifier_suffix: Optional[str] = None,
    external_channels: tuple[str, ...] = (),
) -> None:
    ident = f"tx:{tx.id}:{event_key}:{recipient_user_id}:{identifier_suffix or uuid.uuid4().hex[:8]}"
    n = create_notification(
        db,
        user_id=recipient_user_id,
        title=title[:200],
        message=message,
        notif_type=notif_type,
        category="system",
        event_key=event_key[:60],
        event_identifier=ident[:128],
        property_id=tx.property_id,
        entity_type="transaction",
        entity_id=tx.id,
    )
    db.add(
        TransactionNotification(
            transaction_id=tx.id,
            recipient_user_id=recipient_user_id,
            event_key=event_key[:80],
            channel="in_app",
            title=title[:200],
            delivery_status="delivered",
            notification_id=n.id if n else None,
        )
    )
    rec_user = db.get(User, recipient_user_id)
    if rec_user:
        for ch in external_channels:
            if ch in {"email", "sms", "whatsapp"} and is_channel_configured(ch):
                res = dispatch_external_channel_message(
                    channel=ch,
                    to_email=rec_user.email,
                    to_phone=rec_user.phone,
                    subject=title,
                    body=message,
                )
                db.add(
                    TransactionNotification(
                        transaction_id=tx.id,
                        recipient_user_id=recipient_user_id,
                        event_key=event_key[:80],
                        channel=ch,
                        title=title[:200],
                        delivery_status="delivered" if res.delivered else "failed",
                        error_message=res.error,
                    )
                )
    db.flush()


def dispatch_tx_event_safe(
    db: Session,
    *,
    event_type: str,
    tx: PropertyTransaction,
    idempotency_key: str,
    payload: Optional[dict[str, Any]] = None,
) -> None:
    try:
        BrokerEventDispatcher.dispatch(
            db,
            {
                "event_type": event_type,
                "idempotency_key": idempotency_key[:160],
                "property_id": tx.property_id,
                "listing_id": tx.listing_id,
                "offer_id": tx.offer_id,
                "deal_id": tx.deal_id,
                "source": "transaction_coordination",
                "payload": {
                    "property_id": tx.property_id,
                    "transaction_id": tx.id,
                    "transaction_ref": tx.transaction_ref,
                    **(payload or {}),
                },
            },
            actor_user=None,
            commit=False,
        )
    except Exception as exc:
        logger.warning("Failed dispatching tx event=%s err=%s", event_type, sanitize_broker_error_message(exc))


def authorize_transaction_actor(
    db: Session,
    user: User,
    transaction_id: int,
    *,
    allowed_roles: tuple[str, ...] = ("property_owner", "broker", "buyer", "property_manager"),
) -> tuple[PropertyTransaction, str]:
    """Re-resolve real DB authority for `user` on `transaction_id`."""
    tx = db.get(PropertyTransaction, transaction_id)
    if tx is None:
        raise HTTPException(404, "Transaction not found.")

    c_role = canonical_role(user.role)
    if c_role == "super_admin":
        return tx, "super_admin"

    if c_role == "property_owner" and tx.owner_id == user.id:
        if "property_owner" not in allowed_roles:
            raise HTTPException(403, "Owner role is not permitted for this action.")
        return tx, "property_owner"

    if c_role == "broker":
        if "broker" not in allowed_roles:
            raise HTTPException(403, "Broker role is not permitted for this action.")
        ctx = resolve_marketplace_handler(db, tx.property_id, raise_http_on_missing=False)
        if ctx is None or ctx.handler_role != "broker" or ctx.broker_id != user.id:
            raise HTTPException(403, "Active broker assignment is required for this transaction property.")
        return tx, "broker"

    if c_role == "tenant" and tx.buyer_user_id == user.id:
        if "buyer" not in allowed_roles:
            raise HTTPException(403, "Buyer role is not permitted for this action.")
        return tx, "buyer"

    if c_role == "property_manager":
        if "property_manager" not in allowed_roles or tx.transaction_type != "RENT":
            raise HTTPException(403, "Property Manager access is restricted to handed-over rental transactions.")
        handover = (
            db.query(TransactionHandoverRecord)
            .filter(TransactionHandoverRecord.transaction_id == tx.id)
            .first()
        )
        has_mgr = (
            db.query(ManagerAssignment.id)
            .filter(
                ManagerAssignment.property_id == tx.property_id,
                ManagerAssignment.manager_id == user.id,
                ManagerAssignment.status == "active",
            )
            .first()
        )
        if (handover and handover.property_manager_id == user.id) or has_mgr:
            return tx, "property_manager"
        raise HTTPException(403, "Property Manager is not assigned to this rental transaction.")

    raise HTTPException(403, "Access denied for this transaction.")


def sync_tx_workflow_and_checkpoint(
    db: Session,
    tx: PropertyTransaction,
    *,
    last_actor_role: str = "system",
    updates: Optional[dict[str, Any]] = None,
) -> PropertyTransaction:
    """Compute stage booleans from DB records and advance LangGraph durable checkpoint."""
    tx_id = tx.id
    thread_id = tx.langgraph_thread_id
    # Commit pending ORM mutations before opening SQLAlchemyCheckpointSaver's independent
    # session on the same engine (prevents StaticPool rollback collisions in SQLite and
    # ensures MySQL MVCC visibility across checkpoint reads/writes).
    db.commit()
    tx = db.get(PropertyTransaction, tx_id) or tx

    existing_cp = get_transaction_checkpoint_state(db, thread_id=thread_id) or {}
    agreements = db.query(TransactionAgreement).filter(TransactionAgreement.transaction_id == tx.id).all()
    payments = db.query(TransactionPayment).filter(TransactionPayment.transaction_id == tx.id).all()
    reg = db.query(TransactionRegistrationMilestone).filter(TransactionRegistrationMilestone.transaction_id == tx.id).first()
    handover = db.query(TransactionHandoverRecord).filter(TransactionHandoverRecord.transaction_id == tx.id).first()

    ag_prepared = any(a.status in {"PREPARED", "PENDING_OWNER_APPROVAL", "PENDING_BUYER_ACKNOWLEDGEMENT", "READY_FOR_SIGNATURE", "SIGNED"} for a in agreements)
    ag_approved = any(a.status in {"READY_FOR_SIGNATURE", "SIGNED"} or a.owner_approved_at is not None for a in agreements)
    docs_reviewed = bool(existing_cp.get("documents_reviewed")) or ag_approved
    upi_issued = any(p.upi_uri is not None or p.upi_vpa is not None for p in payments)
    pay_confirmed = bool(payments) and all(p.status in {"PAID", "CANCELLED"} for p in payments) and any(p.status == "PAID" for p in payments)

    state: TransactionWorkflowGraphState = {
        "transaction_id": tx.id,
        "transaction_ref": tx.transaction_ref,
        "property_id": tx.property_id,
        "transaction_type": tx.transaction_type,  # type: ignore[typeddict-item]
        "handler_role": tx.handler_role,
        "current_stage": tx.current_stage,
        "buyer_confirmed": tx.buyer_confirmed_at is not None,
        "owner_confirmed": tx.owner_confirmed_at is not None,
        "agreement_prepared": bool(existing_cp.get("agreement_prepared")) or ag_prepared,
        "documents_reviewed": docs_reviewed,
        "agreement_approved": bool(existing_cp.get("agreement_approved")) or ag_approved,
        "upi_instructions_issued": bool(existing_cp.get("upi_instructions_issued")) or upi_issued,
        "payment_confirmed": bool(existing_cp.get("payment_confirmed")) or pay_confirmed,
        "registration_completed": bool(reg and reg.milestone_status in {"REGISTRATION_COMPLETED", "OWNERSHIP_TRANSFER_CONFIRMED"}),
        "ownership_transfer_confirmed": bool(reg and reg.milestone_status == "OWNERSHIP_TRANSFER_CONFIRMED"),
        "tenant_onboarded": bool(handover and handover.onboarding_status in {"ONBOARDED", "OCCUPIED", "COMPLETED"}),
        "occupancy_confirmed": bool(handover and handover.occupancy_confirmed_at is not None),
        "manager_handover_completed": bool(handover and handover.handover_status == "COMPLETED"),
        "closed": tx.closed_at is not None,
        "last_actor_role": last_actor_role,
        "audit_trail": list(existing_cp.get("audit_trail") or []),
    }
    if updates:
        state.update(updates)  # type: ignore[arg-type]

    final_cp = sync_transaction_checkpoint(db, thread_id=thread_id, state_payload=state)
    tx = db.get(PropertyTransaction, tx_id) or tx
    tx.current_stage = str(final_cp.get("current_stage") or tx.current_stage)
    tx.updated_at = utc_now()

    stages = SALE_STAGES if tx.transaction_type == "SALE" else RENTAL_STAGES
    if tx.current_stage in stages:
        cur_idx = stages.index(tx.current_stage)
        stage_rows = (
            db.query(TransactionWorkflowState)
            .filter(TransactionWorkflowState.transaction_id == tx.id)
            .all()
        )
        by_key = {s.stage_key: s for s in stage_rows}
        now = utc_now()
        for idx, sk in enumerate(stages):
            sr = by_key.get(sk)
            if sr is None:
                continue
            if idx < cur_idx or tx.closed_at is not None:
                sr.stage_status = "completed"
                sr.completed_at = sr.completed_at or now
            elif idx == cur_idx:
                sr.stage_status = "in_progress"
                sr.started_at = sr.started_at or now
    db.commit()
    db.refresh(tx)
    return tx


def create_transaction_from_offer(
    db: Session,
    *,
    offer_id: int,
    actor_user: User,
    deal_id: Optional[int] = None,
    auto_confirm_owner: bool = True,
    buyer_confirmed: bool = False,
) -> tuple[PropertyTransaction, bool]:
    """Create shared transaction workspace for an accepted offer safely & idempotently."""
    offer = db.get(PropertyOffer, offer_id)
    if offer is None:
        raise HTTPException(404, "Offer not found.")
    if offer.status != "accepted":
        raise HTTPException(409, "Only an accepted offer can initiate a transaction workspace.")
    if canonical_role(actor_user.role) != "super_admin" and offer.owner_id != actor_user.id:
        raise HTTPException(403, "Only the property owner can initiate the transaction workspace.")

    lock_property_row(db, offer.property_id)

    existing = (
        db.query(PropertyTransaction)
        .filter(PropertyTransaction.offer_id == offer.id)
        .first()
    )
    if existing is not None:
        return existing, True

    prop = db.get(Property, offer.property_id)
    listing = db.get(PropertyListing, offer.listing_id) if offer.listing_id else None
    if prop is None:
        raise HTTPException(404, "Property not found.")

    ctx = resolve_marketplace_handler(db, prop.id)
    tx_type = (
        "SALE"
        if (listing and (listing.purpose or "").lower() == "sale") or (prop.listing_type or "").lower() == "sale"
        else "RENT"
    )
    currency = ((listing.currency if listing else None) or prop.currency or "INR").upper()
    agreed_amount = float(offer.counter_amount or offer.offer_amount)
    tx_ref = f"TXN-{tx_type}-{offer.id}-{uuid.uuid4().hex[:6].upper()}"
    thread_id = f"tx:{tx_ref}"
    now = utc_now()

    owner_conf = now if auto_confirm_owner else None
    buyer_conf = now if buyer_confirmed else None
    init_status = "active" if (owner_conf and buyer_conf) else "awaiting_confirmation"
    stages = SALE_STAGES if tx_type == "SALE" else RENTAL_STAGES

    tx = PropertyTransaction(
        transaction_ref=tx_ref,
        property_id=prop.id,
        listing_id=offer.listing_id,
        offer_id=offer.id,
        deal_id=deal_id,
        buyer_user_id=offer.buyer_user_id,
        owner_id=offer.owner_id,
        broker_id=ctx.broker_id,
        handler_role=ctx.handler_role,
        transaction_type=tx_type,
        transaction_status=init_status,
        current_stage=stages[1] if init_status == "active" else stages[0],
        agreed_amount=agreed_amount,
        currency=currency,
        buyer_confirmed_at=buyer_conf,
        owner_confirmed_at=owner_conf,
        langgraph_thread_id=thread_id,
        outstanding_approvals_json=([] if init_status == "active" else ["buyer_confirmation"]),
    )
    db.add(tx)
    db.flush()

    db.add(
        TransactionParticipant(
            transaction_id=tx.id,
            user_id=tx.owner_id,
            participant_role="owner",
            responsibilities_json=["offer_decision", "document_sharing", "agreement_approval", "manual_payment_confirmation", "closure"],
        )
    )
    db.add(
        TransactionParticipant(
            transaction_id=tx.id,
            user_id=tx.buyer_user_id,
            participant_role="buyer",
            responsibilities_json=["confirmation", "document_acknowledgement", "upi_payment", "onboarding_or_registration"],
        )
    )
    if ctx.handler_role == "broker" and ctx.broker_id is not None:
        db.add(
            TransactionParticipant(
                transaction_id=tx.id,
                user_id=ctx.broker_id,
                participant_role="broker",
                responsibilities_json=["coordination", "followup", "registration_support"],
            )
        )

    for idx, sk in enumerate(stages):
        resp_role = "owner"
        req_human = sk in {
            "buyer_owner_confirmation",
            "agreement_approval",
            "manual_payment_confirmation",
            "manual_deposit_rent_confirmation",
            "ownership_transfer_confirmation",
            "occupancy_confirmation",
            "property_manager_handover",
            "transaction_closure",
        }
        if sk in {"upi_payment_instructions", "document_review"} and ctx.handler_role == "broker":
            resp_role = "broker"
        if sk == "property_manager_handover":
            resp_role = "property_manager"
        db.add(
            TransactionWorkflowState(
                transaction_id=tx.id,
                stage_key=sk,
                stage_status="in_progress" if idx == 0 else "pending",
                responsible_role=resp_role,
                responsible_user_id=ctx.broker_id if resp_role == "broker" else tx.owner_id,
                requires_human_approval=req_human,
                started_at=now if idx == 0 else None,
            )
        )

    if tx_type == "SALE":
        db.add(
            TransactionRegistrationMilestone(
                transaction_id=tx.id,
                property_id=prop.id,
                milestone_status="NOT_STARTED",
            )
        )
    else:
        db.add(
            TransactionHandoverRecord(
                transaction_id=tx.id,
                property_id=prop.id,
                owner_id=tx.owner_id,
                buyer_tenant_user_id=tx.buyer_user_id,
                onboarding_status="PENDING",
                handover_status="PENDING",
            )
        )

    db.flush()
    sync_tx_workflow_and_checkpoint(db, tx, last_actor_role=canonical_role(actor_user.role))
    record_transaction_activity(
        db,
        transaction_id=tx.id,
        actor_user=actor_user,
        action="transaction_created",
        stage=tx.current_stage,
        summary=f"{tx_type} transaction {tx.transaction_ref} created ({ctx.handler_role}-handled).",
    )
    emit_transaction_notification(
        db,
        tx=tx,
        recipient_user_id=tx.buyer_user_id,
        event_key="transaction.created",
        title=f"Transaction Created ({tx.transaction_ref})",
        message=f"Offer #{offer.id} accepted. Please confirm your {tx_type.lower()} transaction workspace.",
        notif_type="success",
        identifier_suffix="created",
    )
    dispatch_tx_event_safe(
        db,
        event_type="transaction.created",
        tx=tx,
        idempotency_key=f"tx-created:{tx.id}",
    )
    db.commit()
    db.refresh(tx)
    return tx, False


def confirm_transaction_participation(
    db: Session,
    *,
    transaction_id: int,
    actor_user: User,
) -> PropertyTransaction:
    tx, role_label = authorize_transaction_actor(
        db,
        actor_user,
        transaction_id,
        allowed_roles=("property_owner", "buyer"),
    )
    now = utc_now()
    if role_label == "buyer":
        tx.buyer_confirmed_at = tx.buyer_confirmed_at or now
    elif role_label == "property_owner":
        tx.owner_confirmed_at = tx.owner_confirmed_at or now

    pending_approvals: list[str] = []
    if tx.buyer_confirmed_at is None:
        pending_approvals.append("buyer_confirmation")
    if tx.owner_confirmed_at is None:
        pending_approvals.append("owner_confirmation")
    tx.outstanding_approvals_json = pending_approvals

    if tx.buyer_confirmed_at is not None and tx.owner_confirmed_at is not None and tx.transaction_status == "awaiting_confirmation":
        tx.transaction_status = "active"
        dispatch_tx_event_safe(
            db,
            event_type="transaction.confirmed",
            tx=tx,
            idempotency_key=f"tx-confirmed:{tx.id}",
        )

    sync_tx_workflow_and_checkpoint(db, tx, last_actor_role=role_label)
    record_transaction_activity(
        db,
        transaction_id=tx.id,
        actor_user=actor_user,
        action="participant_confirmed",
        stage=tx.current_stage,
        summary=f"{role_label} confirmed participation.",
    )
    db.commit()
    db.refresh(tx)
    return tx


def serialize_transaction(db: Session, tx: PropertyTransaction) -> dict[str, Any]:
    stages = (
        db.query(TransactionWorkflowState)
        .filter(TransactionWorkflowState.transaction_id == tx.id)
        .order_by(TransactionWorkflowState.id.asc())
        .all()
    )
    participants = (
        db.query(TransactionParticipant)
        .filter(TransactionParticipant.transaction_id == tx.id)
        .all()
    )
    activities = (
        db.query(TransactionActivityLog)
        .filter(TransactionActivityLog.transaction_id == tx.id)
        .order_by(TransactionActivityLog.id.desc())
        .limit(20)
        .all()
    )
    return {
        "id": tx.id,
        "transaction_ref": tx.transaction_ref,
        "property_id": tx.property_id,
        "listing_id": tx.listing_id,
        "offer_id": tx.offer_id,
        "deal_id": tx.deal_id,
        "buyer_user_id": tx.buyer_user_id,
        "owner_id": tx.owner_id,
        "broker_id": tx.broker_id,
        "handler_role": tx.handler_role,
        "transaction_type": tx.transaction_type,
        "transaction_status": tx.transaction_status,
        "current_stage": tx.current_stage,
        "agreement_status": tx.agreement_status,
        "payment_status": tx.payment_status,
        "registration_status": tx.registration_status,
        "agreed_amount": float(tx.agreed_amount),
        "currency": tx.currency,
        "buyer_confirmed_at": tx.buyer_confirmed_at.isoformat() if tx.buyer_confirmed_at else None,
        "owner_confirmed_at": tx.owner_confirmed_at.isoformat() if tx.owner_confirmed_at else None,
        "langgraph_thread_id": tx.langgraph_thread_id,
        "outstanding_approvals": tx.outstanding_approvals_json or [],
        "closed_at": tx.closed_at.isoformat() if tx.closed_at else None,
        "created_at": tx.created_at.isoformat() if tx.created_at else None,
        "updated_at": tx.updated_at.isoformat() if tx.updated_at else None,
        "participants": [
            {
                "user_id": p.user_id,
                "participant_role": p.participant_role,
                "responsibilities": p.responsibilities_json or [],
                "is_active": p.is_active,
            }
            for p in participants
        ],
        "stages": [
            {
                "stage_key": s.stage_key,
                "stage_status": s.stage_status,
                "responsible_role": s.responsible_role,
                "requires_human_approval": s.requires_human_approval,
                "completed_at": s.completed_at.isoformat() if s.completed_at else None,
            }
            for s in stages
        ],
        "recent_activity": [
            {
                "id": a.id,
                "actor_role": a.actor_role,
                "action": a.action,
                "stage": a.stage,
                "summary": a.summary,
                "created_at": a.created_at.isoformat() if a.created_at else None,
            }
            for a in activities
        ],
    }
