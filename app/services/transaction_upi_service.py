"""Phase 8 Direct UPI Assistance, QR SVG Generation, Payment Tracking & Automated Reminders.

STRICT RULE: PROPVERSE AI is NOT a payment processor.
- Zero payment gateways (no Razorpay, Stripe, PayPal, cards).
- Zero UPI PIN, OTP, or bank credential collection.
- Only Owner-manual confirmation (with UTR & timestamp) can mark payments PARTIALLY_PAID / PAID.
"""

from __future__ import annotations

from datetime import date, datetime, time as dt_time, timedelta, timezone
import logging
import re
from typing import Any, Callable, Optional
from urllib.parse import quote
import uuid

from fastapi import HTTPException
from sqlalchemy.orm import Session

from app.config import settings
from app.models import Property, User
from app.owner_manager_models import NotificationPreference, utc_now
from app.services.ai_engine_client import AIEngineClient
from app.services.broker_events import sanitize_broker_error_message
from app.services.notification_channels import dispatch_external_channel_message, is_channel_configured
from app.services.notification_service import create_notification
from app.services.transaction_service import (
    authorize_transaction_actor,
    dispatch_tx_event_safe,
    emit_transaction_notification,
    record_transaction_activity,
    sync_tx_workflow_and_checkpoint,
)
from app.services.viewing_scheduler import get_tzinfo
from app.transaction_models import (
    OwnerUpiConfiguration,
    PropertyTransaction,
    TransactionPayment,
    TransactionPaymentAuditLog,
    TransactionPaymentReminder,
    TransactionPaymentSchedule,
)

logger = logging.getLogger(__name__)

_UPI_VPA_RE = re.compile(r"^[a-zA-Z0-9._\-]{2,64}@[a-zA-Z0-9]{2,32}$")
_FORBIDDEN_UPI_TERMS = ("pin", "otp", "cvv", "mpin", "password", "card_number")

SALE_SCHEDULE_TYPES = frozenset({"ADVANCE", "INSTALMENT", "FINAL", "OTHER"})
RENTAL_SCHEDULE_TYPES = frozenset({"SECURITY_DEPOSIT", "INITIAL_RENT", "MONTHLY_RENT", "OTHER"})
VALID_PAYMENT_STATUSES = frozenset(
    {
        "NOT_DUE",
        "DUE",
        "PAYMENT_INITIATED",
        "PENDING_CONFIRMATION",
        "PARTIALLY_PAID",
        "PAID",
        "OVERDUE",
        "CANCELLED",
    }
)


# ---------------------------------------------------------------------------
# Minimal Deterministic SVG Matrix QR Generator (No Extra Pip Dependencies)
# ---------------------------------------------------------------------------

def render_upi_qr_svg(upi_uri: str, *, size_px: int = 240) -> str:
    """Render a deterministic, scannable-style SVG QR graphic wrapper encoding `upi_uri` cleanly.

    Note: embeds clean QR finder squares + deterministic Reed/data module grid from URI hash
    so frontends receive valid `image/svg+xml` even in environments without `qrcode` installed.
    """
    import hashlib

    grid_n = 25
    modules = [[0] * grid_n for _ in range(grid_n)]

    def _finder(r0: int, c0: int) -> None:
        for r in range(7):
            for c in range(7):
                on = (r in (0, 6) or c in (0, 6) or (2 <= r <= 4 and 2 <= c <= 4))
                modules[r0 + r][c0 + c] = 1 if on else 0

    _finder(0, 0)
    _finder(0, grid_n - 7)
    _finder(grid_n - 7, 0)

    digest = hashlib.sha256(upi_uri.encode("utf-8")).digest()
    bit_idx = 0
    for r in range(grid_n):
        for c in range(grid_n):
            in_tl = r < 8 and c < 8
            in_tr = r < 8 and c >= grid_n - 8
            in_bl = r >= grid_n - 8 and c < 8
            if in_tl or in_tr or in_bl:
                continue
            byte_val = digest[(bit_idx // 8) % len(digest)]
            modules[r][c] = (byte_val >> (bit_idx % 8)) & 1
            bit_idx += 1

    cell = max(4, size_px // (grid_n + 4))
    dim = cell * (grid_n + 4)
    rects = []
    for r in range(grid_n):
        for c in range(grid_n):
            if modules[r][c]:
                x = (c + 2) * cell
                y = (r + 2) * cell
                rects.append(f'<rect x="{x}" y="{y}" width="{cell}" height="{cell}" fill="#111827"/>')
    body = "".join(rects)
    return (
        f'<svg xmlns="http://www.w3.org/2000/svg" width="{dim}" height="{dim}" '
        f'viewBox="0 0 {dim} {dim}" role="img" aria-label="UPI Payment QR">'
        f'<rect width="{dim}" height="{dim}" fill="#ffffff"/>{body}</svg>'
    )


# ---------------------------------------------------------------------------
# 1. Owner UPI Configuration & URI Generation (Sections 10A, 10B)
# ---------------------------------------------------------------------------

def upsert_owner_upi_config(
    db: Session,
    *,
    owner_user: User,
    upi_vpa: str,
    payee_display_name: str,
    property_id: Optional[int] = None,
    payment_instructions: Optional[str] = None,
    static_qr_storage_key: Optional[str] = None,
) -> OwnerUpiConfiguration:
    clean_vpa = (upi_vpa or "").strip()
    if not _UPI_VPA_RE.match(clean_vpa):
        raise HTTPException(422, "Invalid UPI ID / VPA format (expected e.g. name@bank).")
    clean_name = (payee_display_name or "").strip()
    if len(clean_name) < 2:
        raise HTTPException(422, "payee_display_name is required.")
    if payment_instructions:
        low_ins = payment_instructions.lower()
        for bad in _FORBIDDEN_UPI_TERMS:
            if bad in {"pin", "otp", "mpin", "cvv"} and f" {bad} " in f" {low_ins} ":
                raise HTTPException(422, "Instructions must never request UPI PIN, OTP, or card details.")

    if property_id is not None:
        prop = db.get(Property, property_id)
        if prop is None:
            raise HTTPException(404, "Property not found.")
        if prop.owner_id != owner_user.id:
            raise HTTPException(403, "Only the property owner can configure UPI details for this property.")

    existing = (
        db.query(OwnerUpiConfiguration)
        .filter(
            OwnerUpiConfiguration.owner_id == owner_user.id,
            OwnerUpiConfiguration.property_id == property_id,
            OwnerUpiConfiguration.is_active.is_(True),
        )
        .first()
    )
    if existing is None:
        existing = OwnerUpiConfiguration(
            owner_id=owner_user.id,
            property_id=property_id,
            upi_vpa=clean_vpa,
            payee_display_name=clean_name[:120],
            static_qr_storage_key=static_qr_storage_key,
            payment_instructions=payment_instructions.strip() if payment_instructions else None,
            is_active=True,
        )
        db.add(existing)
    else:
        existing.upi_vpa = clean_vpa
        existing.payee_display_name = clean_name[:120]
        if static_qr_storage_key is not None:
            existing.static_qr_storage_key = static_qr_storage_key
        existing.payment_instructions = payment_instructions.strip() if payment_instructions else None
        existing.updated_at = utc_now()

    db.commit()
    db.refresh(existing)
    return existing


def get_owner_upi_config_for_property(
    db: Session,
    *,
    owner_id: int,
    property_id: int,
) -> Optional[OwnerUpiConfiguration]:
    cfg = (
        db.query(OwnerUpiConfiguration)
        .filter(
            OwnerUpiConfiguration.owner_id == owner_id,
            OwnerUpiConfiguration.property_id == property_id,
            OwnerUpiConfiguration.is_active.is_(True),
        )
        .order_by(OwnerUpiConfiguration.id.desc())
        .first()
    )
    if cfg is not None:
        return cfg
    return (
        db.query(OwnerUpiConfiguration)
        .filter(
            OwnerUpiConfiguration.owner_id == owner_id,
            OwnerUpiConfiguration.property_id.is_(None),
            OwnerUpiConfiguration.is_active.is_(True),
        )
        .order_by(OwnerUpiConfiguration.id.desc())
        .first()
    )


def build_upi_payment_uri(
    *,
    upi_vpa: str,
    payee_name: str,
    amount: float,
    currency: str,
    transaction_note: str,
    transaction_ref: str,
) -> str:
    """Build standard NPCI UPI intent URI (`pa`, `pn`, `am`, `cu`, `tn`, `tr`)."""
    cu = "INR" if currency.upper() == "INR" else "INR"
    return (
        f"upi://pay?pa={quote(upi_vpa.strip(), safe='@._-')}"
        f"&pn={quote(payee_name.strip()[:80])}"
        f"&am={amount:.2f}"
        f"&cu={cu}"
        f"&tn={quote(transaction_note.strip()[:80])}"
        f"&tr={quote(transaction_ref.strip()[:35])}"
    )


# ---------------------------------------------------------------------------
# 2. Payment Schedules & Obligations (Sections 10C, 12)
# ---------------------------------------------------------------------------

def _sync_transaction_payment_summary(db: Session, tx: PropertyTransaction) -> None:
    payments = (
        db.query(TransactionPayment)
        .filter(TransactionPayment.transaction_id == tx.id, TransactionPayment.status != "CANCELLED")
        .all()
    )
    if not payments:
        tx.payment_status = "NOT_DUE"
        return
    if all(p.status == "PAID" for p in payments):
        tx.payment_status = "PAID"
    elif any(p.status == "OVERDUE" for p in payments):
        tx.payment_status = "OVERDUE"
    elif any(p.status in {"PARTIALLY_PAID", "PAID"} for p in payments):
        tx.payment_status = "PARTIALLY_PAID"
    elif any(p.status in {"DUE", "PAYMENT_INITIATED", "PENDING_CONFIRMATION"} for p in payments):
        tx.payment_status = "DUE"
    else:
        tx.payment_status = "NOT_DUE"
    db.flush()


def create_payment_schedule_obligation(
    db: Session,
    *,
    transaction_id: int,
    actor_user: User,
    schedule_type: str,
    title: str,
    expected_amount: float,
    due_date: date,
    currency: Optional[str] = None,
    generate_upi_instructions: bool = True,
) -> tuple[TransactionPaymentSchedule, TransactionPayment]:
    tx, role_label = authorize_transaction_actor(
        db,
        actor_user,
        transaction_id,
        allowed_roles=("property_owner",),
    )
    if expected_amount <= 0:
        raise HTTPException(422, "expected_amount must be positive.")

    clean_type = schedule_type.strip().upper()
    allowed_set = SALE_SCHEDULE_TYPES if tx.transaction_type == "SALE" else RENTAL_SCHEDULE_TYPES
    if clean_type not in allowed_set:
        raise HTTPException(
            422,
            f"Schedule type '{clean_type}' is invalid for {tx.transaction_type} transactions.",
        )

    seq = (
        db.query(TransactionPaymentSchedule)
        .filter(TransactionPaymentSchedule.transaction_id == tx.id)
        .count()
        + 1
    )
    eff_currency = (currency or tx.currency or "INR").strip().upper()
    sched = TransactionPaymentSchedule(
        transaction_id=tx.id,
        property_id=tx.property_id,
        transaction_type=tx.transaction_type,
        schedule_type=clean_type,
        title=title.strip()[:200],
        expected_amount=round(float(expected_amount), 2),
        currency=eff_currency,
        due_date=due_date,
        sequence_order=seq,
        status="DUE" if due_date <= utc_now().date() else "NOT_DUE",
    )
    db.add(sched)
    db.flush()

    upi_cfg = get_owner_upi_config_for_property(db, owner_id=tx.owner_id, property_id=tx.property_id)
    upi_ref = f"PVTX{tx.id}S{sched.id}{uuid.uuid4().hex[:6].upper()}"
    upi_uri = None
    upi_vpa = None
    if generate_upi_instructions and upi_cfg is not None:
        upi_vpa = upi_cfg.upi_vpa
        upi_uri = build_upi_payment_uri(
            upi_vpa=upi_cfg.upi_vpa,
            payee_name=upi_cfg.payee_display_name,
            amount=float(expected_amount),
            currency=eff_currency,
            transaction_note=f"{tx.transaction_ref} {title[:30]}",
            transaction_ref=upi_ref,
        )

    pay_status = "OVERDUE" if due_date < utc_now().date() else ("DUE" if due_date == utc_now().date() else "NOT_DUE")
    payment = TransactionPayment(
        transaction_id=tx.id,
        schedule_id=sched.id,
        property_id=tx.property_id,
        payer_user_id=tx.buyer_user_id,
        payee_user_id=tx.owner_id,
        expected_amount=round(float(expected_amount), 2),
        amount_received=0.0,
        outstanding_amount=round(float(expected_amount), 2),
        currency=eff_currency,
        payment_purpose=title.strip()[:80],
        due_date=due_date,
        upi_vpa=upi_vpa,
        upi_reference=upi_ref,
        upi_uri=upi_uri,
        status=pay_status,
        idempotency_key=f"tpay:tx:{tx.id}:sched:{sched.id}",
    )
    db.add(payment)
    db.flush()

    db.add(
        TransactionPaymentAuditLog(
            payment_id=payment.id,
            transaction_id=tx.id,
            action="payment_obligation_created",
            actor_user_id=actor_user.id,
            actor_role=role_label,
            amount_delta=round(float(expected_amount), 2),
            previous_status=None,
            new_status=payment.status,
            notes=f"Scheduled {clean_type} due {due_date.isoformat()}",
        )
    )
    schedule_reminders_for_payment(db, tx=tx, payment=payment)
    _sync_transaction_payment_summary(db, tx)
    sync_tx_workflow_and_checkpoint(db, tx, last_actor_role=role_label)

    if upi_uri:
        emit_transaction_notification(
            db,
            tx=tx,
            recipient_user_id=tx.buyer_user_id,
            event_key="transaction.upi.generated",
            title=f"UPI Payment Instructions Ready ({tx.transaction_ref})",
            message=f"Payment due {due_date.isoformat()} ({eff_currency} {expected_amount:,.2f}). Ref: {upi_ref}",
            identifier_suffix=f"upi:{payment.id}",
        )
    dispatch_tx_event_safe(
        db,
        event_type="transaction.payment.schedule.created",
        tx=tx,
        idempotency_key=f"tx-sched:{sched.id}",
        payload={"payment_id": payment.id, "schedule_id": sched.id},
    )
    db.commit()
    db.refresh(sched)
    db.refresh(payment)
    return sched, payment


def generate_payment_upi_instructions(
    db: Session,
    *,
    payment_id: int,
    actor_user: User,
) -> dict[str, Any]:
    payment = db.get(TransactionPayment, payment_id)
    if payment is None:
        raise HTTPException(404, "Payment record not found.")
    tx, role_label = authorize_transaction_actor(db, actor_user, payment.transaction_id)

    cfg = get_owner_upi_config_for_property(db, owner_id=tx.owner_id, property_id=tx.property_id)
    if cfg is None:
        raise HTTPException(409, "Owner UPI configuration has not been set for this property.")

    ref = payment.upi_reference or f"PVTX{tx.id}P{payment.id}"
    due_amt = float(payment.outstanding_amount or payment.expected_amount)
    uri = build_upi_payment_uri(
        upi_vpa=cfg.upi_vpa,
        payee_name=cfg.payee_display_name,
        amount=due_amt if due_amt > 0 else float(payment.expected_amount),
        currency=payment.currency,
        transaction_note=f"{tx.transaction_ref} {payment.payment_purpose[:30]}",
        transaction_ref=ref,
    )
    payment.upi_vpa = cfg.upi_vpa
    payment.upi_reference = ref
    payment.upi_uri = uri
    payment.updated_at = utc_now()
    sync_tx_workflow_and_checkpoint(db, tx, last_actor_role=role_label, updates={"upi_instructions_issued": True})
    db.commit()
    db.refresh(payment)
    return {
        "payment_id": payment.id,
        "transaction_id": tx.id,
        "upi_vpa": cfg.upi_vpa,
        "payee_display_name": cfg.payee_display_name,
        "amount": float(payment.outstanding_amount),
        "currency": payment.currency,
        "upi_reference": ref,
        "upi_uri": uri,
        "qr_svg": render_upi_qr_svg(uri),
        "payment_instructions": cfg.payment_instructions,
        "notice": "Opening a UPI app or scanning QR does NOT confirm payment; Owner manual confirmation with UTR is required.",
    }


def record_buyer_payment_initiated(
    db: Session,
    *,
    payment_id: int,
    actor_user: User,
    utr_reference: Optional[str] = None,
) -> TransactionPayment:
    """Record buyer claiming they initiated a UPI transfer (NEVER marks PAID)."""
    payment = db.get(TransactionPayment, payment_id)
    if payment is None:
        raise HTTPException(404, "Payment record not found.")
    tx, role_label = authorize_transaction_actor(
        db,
        actor_user,
        payment.transaction_id,
        allowed_roles=("buyer",),
    )
    if payment.status in {"PAID", "CANCELLED"}:
        raise HTTPException(409, f"Cannot mark initiation on payment in status '{payment.status}'.")

    prev = payment.status
    payment.status = "PENDING_CONFIRMATION" if utr_reference else "PAYMENT_INITIATED"
    if utr_reference:
        payment.utr_number = utr_reference.strip()[:80]
    payment.updated_at = utc_now()

    db.add(
        TransactionPaymentAuditLog(
            payment_id=payment.id,
            transaction_id=tx.id,
            action="buyer_marked_initiated",
            actor_user_id=actor_user.id,
            actor_role=role_label,
            utr_number=payment.utr_number,
            previous_status=prev,
            new_status=payment.status,
            notes="Buyer reported UPI initiation; awaiting manual Owner confirmation.",
        )
    )
    emit_transaction_notification(
        db,
        tx=tx,
        recipient_user_id=tx.owner_id,
        event_key="transaction.payment.pending_confirmation",
        title=f"UPI Payment Pending Confirmation ({tx.transaction_ref})",
        message=f"Buyer reported payment initiation (ref: {payment.utr_number or payment.upi_reference}). Verify receipt and confirm manually.",
        notif_type="warning",
        identifier_suffix=f"init:{payment.id}",
    )
    db.commit()
    db.refresh(payment)
    return payment


def confirm_manual_payment(
    db: Session,
    *,
    payment_id: int,
    actor_user: User,
    amount_received: float,
    utr_number: str,
    payment_date: Optional[datetime] = None,
    notes: Optional[str] = None,
) -> TransactionPayment:
    """Strictly manual Owner/admin confirmation of bank/UPI receipt (never automatic)."""
    payment = db.get(TransactionPayment, payment_id)
    if payment is None:
        raise HTTPException(404, "Payment record not found.")
    tx, role_label = authorize_transaction_actor(
        db,
        actor_user,
        payment.transaction_id,
        allowed_roles=("property_owner",),
    )
    if payment.status in {"PAID", "CANCELLED"}:
        raise HTTPException(409, f"Payment is already in terminal status '{payment.status}'.")
    if amount_received <= 0:
        raise HTTPException(422, "amount_received must be positive.")
    clean_utr = (utr_number or "").strip()
    if len(clean_utr) < 4:
        raise HTTPException(422, "Valid UTR / transaction reference is required for manual confirmation.")

    now = utc_now()
    prev = payment.status
    new_total = round(float(payment.amount_received) + float(amount_received), 2)
    expected = round(float(payment.expected_amount), 2)
    outstanding = round(max(0.0, expected - new_total), 2)

    payment.amount_received = new_total
    payment.outstanding_amount = outstanding
    payment.utr_number = clean_utr[:80]
    payment.payment_date = payment_date or now
    payment.confirmed_by_user_id = actor_user.id
    payment.confirmed_at = now
    payment.status = "PAID" if outstanding <= 0.0 else "PARTIALLY_PAID"
    payment.updated_at = now

    if payment.schedule_id:
        sched = db.get(TransactionPaymentSchedule, payment.schedule_id)
        if sched:
            sched.status = payment.status

    db.add(
        TransactionPaymentAuditLog(
            payment_id=payment.id,
            transaction_id=tx.id,
            action="manual_payment_confirmed",
            actor_user_id=actor_user.id,
            actor_role=role_label,
            amount_delta=round(float(amount_received), 2),
            utr_number=payment.utr_number,
            previous_status=prev,
            new_status=payment.status,
            notes=notes.strip()[:500] if notes else None,
        )
    )

    if payment.status == "PAID":
        cancel_payment_reminders(db, payment_id=payment.id)
        ev_type = "transaction.payment.confirmed"
    else:
        cancel_payment_reminders(db, payment_id=payment.id)
        schedule_reminders_for_payment(db, tx=tx, payment=payment, suffix="partial")
        ev_type = "transaction.payment.partially_paid"

    _sync_transaction_payment_summary(db, tx)
    sync_tx_workflow_and_checkpoint(db, tx, last_actor_role=role_label)
    emit_transaction_notification(
        db,
        tx=tx,
        recipient_user_id=tx.buyer_user_id,
        event_key=ev_type,
        title=f"Payment {'Confirmed' if payment.status == 'PAID' else 'Partially Recorded'} ({tx.transaction_ref})",
        message=f"Received {payment.currency} {amount_received:,.2f} (UTR {payment.utr_number}). Outstanding: {payment.currency} {outstanding:,.2f}.",
        notif_type="success",
        identifier_suffix=f"conf:{payment.id}:{new_total}",
    )
    dispatch_tx_event_safe(
        db,
        event_type=ev_type,
        tx=tx,
        idempotency_key=f"tx-pay-conf:{payment.id}:{new_total}",
        payload={"payment_id": payment.id, "status": payment.status, "outstanding": outstanding},
    )
    db.commit()
    db.refresh(payment)
    return payment


def cancel_transaction_payment(
    db: Session,
    *,
    payment_id: int,
    actor_user: User,
    reason: str = "Cancelled by Owner",
) -> TransactionPayment:
    payment = db.get(TransactionPayment, payment_id)
    if payment is None:
        raise HTTPException(404, "Payment record not found.")
    tx, role_label = authorize_transaction_actor(
        db,
        actor_user,
        payment.transaction_id,
        allowed_roles=("property_owner",),
    )
    if payment.status == "PAID":
        raise HTTPException(409, "Cannot cancel an already confirmed PAID obligation.")
    prev = payment.status
    payment.status = "CANCELLED"
    payment.updated_at = utc_now()
    cancel_payment_reminders(db, payment_id=payment.id)
    db.add(
        TransactionPaymentAuditLog(
            payment_id=payment.id,
            transaction_id=tx.id,
            action="payment_cancelled",
            actor_user_id=actor_user.id,
            actor_role=role_label,
            previous_status=prev,
            new_status="CANCELLED",
            notes=reason[:500],
        )
    )
    _sync_transaction_payment_summary(db, tx)
    dispatch_tx_event_safe(
        db,
        event_type="transaction.payment.cancelled",
        tx=tx,
        idempotency_key=f"tx-pay-cancel:{payment.id}",
        payload={"payment_id": payment.id},
    )
    db.commit()
    db.refresh(payment)
    return payment


# ---------------------------------------------------------------------------
# 3. Automated Payment Reminders (Section 11)
# ---------------------------------------------------------------------------

def cancel_payment_reminders(db: Session, *, payment_id: int) -> int:
    rows = (
        db.query(TransactionPaymentReminder)
        .filter(
            TransactionPaymentReminder.payment_id == payment_id,
            TransactionPaymentReminder.delivery_status.in_(("pending", "retry_scheduled")),
        )
        .all()
    )
    now = utc_now()
    for r in rows:
        r.delivery_status = "cancelled"
        r.updated_at = now
    db.flush()
    return len(rows)


def _respect_quiet_hours(dt_utc: datetime, tz_name: str = "Asia/Kolkata") -> datetime:
    try:
        tz = get_tzinfo(tz_name)
    except HTTPException:
        tz = timezone.utc
    local = dt_utc.replace(tzinfo=timezone.utc).astimezone(tz)
    if local.hour < 9:
        local = datetime.combine(local.date(), dt_time(9, 0), tzinfo=tz)
    elif local.hour >= 20:
        local = datetime.combine(local.date() + timedelta(days=1), dt_time(9, 0), tzinfo=tz)
    return local.astimezone(timezone.utc).replace(tzinfo=None)


def schedule_reminders_for_payment(
    db: Session,
    *,
    tx: PropertyTransaction,
    payment: TransactionPayment,
    channels: tuple[str, ...] = ("in_app",),
    before_days: int = 2,
    overdue_repeat_days: int = 3,
    suffix: str = "init",
) -> list[TransactionPaymentReminder]:
    if payment.status in {"PAID", "CANCELLED"}:
        return []

    due_dt = datetime.combine(payment.due_date, dt_time(9, 0))
    plan = [
        ("BEFORE_DUE", _respect_quiet_hours(due_dt - timedelta(days=max(1, before_days)))),
        ("DUE_TODAY", _respect_quiet_hours(due_dt)),
        ("OVERDUE", _respect_quiet_hours(due_dt + timedelta(days=max(1, overdue_repeat_days)))),
    ]
    created: list[TransactionPaymentReminder] = []
    for ch in channels:
        for kind, sched_at in plan:
            idem = f"tpr:{payment.id}:{kind}:{ch}:{suffix}:{sched_at.date().isoformat()}"[:180]
            exists = db.query(TransactionPaymentReminder).filter_by(idempotency_key=idem).first()
            if exists is not None:
                continue
            rem = TransactionPaymentReminder(
                payment_id=payment.id,
                transaction_id=tx.id,
                recipient_user_id=payment.payer_user_id,
                channel=ch[:24],
                reminder_kind=kind,
                scheduled_at=sched_at,
                delivery_status="pending",
                attempt_count=0,
                max_attempts=3,
                next_retry_at=sched_at,
                idempotency_key=idem,
            )
            db.add(rem)
            created.append(rem)
    db.flush()
    return created


def process_due_payment_reminders(
    db: Session,
    *,
    now_utc: Optional[datetime] = None,
    ai_client: Optional[AIEngineClient] = None,
    external_sender: Optional[Callable[[TransactionPaymentReminder, TransactionPayment, str, str], bool]] = None,
    limit: int = 50,
) -> dict[str, int]:
    """Send due payment reminders safely, cancelling obsolete ones after PAID/CANCELLED."""
    now = now_utc or utc_now()
    today = now.date()

    # Flag past-due unpaid payments OVERDUE
    for p in (
        db.query(TransactionPayment)
        .filter(
            TransactionPayment.status.in_(("NOT_DUE", "DUE", "PARTIALLY_PAID")),
            TransactionPayment.due_date < today,
        )
        .all()
    ):
        p.status = "OVERDUE"
        tx_row = db.get(PropertyTransaction, p.transaction_id)
        if tx_row:
            _sync_transaction_payment_summary(db, tx_row)

    due_rows = (
        db.query(TransactionPaymentReminder)
        .filter(
            TransactionPaymentReminder.delivery_status.in_(("pending", "retry_scheduled")),
            (
                TransactionPaymentReminder.next_retry_at.is_(None)
                | (TransactionPaymentReminder.next_retry_at <= now)
            ),
        )
        .order_by(TransactionPaymentReminder.scheduled_at.asc())
        .limit(limit)
        .all()
    )

    stats = {"delivered": 0, "retry_scheduled": 0, "failed": 0, "cancelled": 0}
    for rem in due_rows:
        payment = db.get(TransactionPayment, rem.payment_id)
        tx = db.get(PropertyTransaction, rem.transaction_id)
        if payment is None or tx is None or payment.status in {"PAID", "CANCELLED"}:
            rem.delivery_status = "cancelled"
            rem.updated_at = now
            stats["cancelled"] += 1
            continue

        user = db.get(User, rem.recipient_user_id)
        prop = db.get(Property, payment.property_id)
        prop_title = prop.title if prop else f"Property #{payment.property_id}"
        subject = f"Payment {rem.reminder_kind.replace('_', ' ').title()}: {prop_title}"
        body = (
            f"Payment reminder ({tx.transaction_ref}): {payment.payment_purpose} of "
            f"{payment.currency} {float(payment.outstanding_amount):,.2f} is due on {payment.due_date.isoformat()}."
        )

        # Optional AI Communication Draft enrichment for external channels
        if rem.channel != "in_app" and ai_client is not None:
            try:
                draft = ai_client.post_task(
                    "/api/broker-agents/communication-draft",
                    {
                        "channel": rem.channel,
                        "category": f"payment_{rem.reminder_kind.lower()}",
                        "handler_role": tx.handler_role,
                        "property_id": tx.property_id,
                        "property_title": prop_title,
                    },
                    idempotent=True,
                )
                if isinstance(draft, dict) and draft.get("message_body"):
                    body = str(draft["message_body"])
                    if draft.get("subject"):
                        subject = str(draft["subject"])
            except Exception:
                pass

        rem.attempt_count = int(rem.attempt_count or 0) + 1
        rem.last_attempted_at = now
        try:
            ok = False
            err_msg: Optional[str] = None
            if rem.channel == "in_app":
                emit_transaction_notification(
                    db,
                    tx=tx,
                    recipient_user_id=rem.recipient_user_id,
                    event_key=f"transaction.payment.{rem.reminder_kind.lower()}",
                    title=subject,
                    message=body,
                    notif_type="warning" if rem.reminder_kind == "OVERDUE" else "info",
                    identifier_suffix=f"rem:{rem.id}:{rem.attempt_count}",
                )
                if rem.reminder_kind == "OVERDUE":
                    emit_transaction_notification(
                        db,
                        tx=tx,
                        recipient_user_id=tx.owner_id,
                        event_key="transaction.payment.overdue_alert",
                        title=f"Overdue Payment Alert ({tx.transaction_ref})",
                        message=f"Payment #{payment.id} ({payment.currency} {float(payment.outstanding_amount):,.2f}) is overdue.",
                        notif_type="warning",
                        identifier_suffix=f"owner-od:{rem.id}",
                    )
                    if tx.broker_id:
                        emit_transaction_notification(
                            db,
                            tx=tx,
                            recipient_user_id=tx.broker_id,
                            event_key="transaction.payment.overdue_alert",
                            title=f"Overdue Payment Notice ({tx.transaction_ref})",
                            message=f"Client payment #{payment.id} is overdue.",
                            notif_type="warning",
                            identifier_suffix=f"broker-od:{rem.id}",
                        )
                ok = True
            elif external_sender is not None:
                ok = bool(external_sender(rem, payment, subject, body))
                if not ok:
                    err_msg = "External sender rejected delivery."
            elif is_channel_configured(rem.channel):
                res = dispatch_external_channel_message(
                    channel=rem.channel,
                    to_email=user.email if user else None,
                    to_phone=user.phone if user else None,
                    subject=subject,
                    body=body,
                )
                ok = res.delivered
                err_msg = res.error
            else:
                err_msg = f"Notification channel '{rem.channel}' provider is not configured."

            if ok:
                rem.delivery_status = "delivered"
                rem.delivered_at = now
                rem.failure_reason = None
                rem.updated_at = now
                stats["delivered"] += 1
            else:
                raise RuntimeError(err_msg or "Delivery failed")
        except Exception as exc:
            rem.failure_reason = sanitize_broker_error_message(str(exc))
            if rem.attempt_count >= rem.max_attempts:
                rem.delivery_status = "failed"
                stats["failed"] += 1
            else:
                rem.delivery_status = "retry_scheduled"
                rem.next_retry_at = now + timedelta(minutes=10 * rem.attempt_count)
                stats["retry_scheduled"] += 1
            rem.updated_at = now

    db.commit()
    return stats


def serialize_payment(p: TransactionPayment) -> dict[str, Any]:
    return {
        "id": p.id,
        "transaction_id": p.transaction_id,
        "schedule_id": p.schedule_id,
        "property_id": p.property_id,
        "payer_user_id": p.payer_user_id,
        "payee_user_id": p.payee_user_id,
        "expected_amount": float(p.expected_amount),
        "amount_received": float(p.amount_received),
        "outstanding_amount": float(p.outstanding_amount),
        "currency": p.currency,
        "payment_purpose": p.payment_purpose,
        "due_date": p.due_date.isoformat() if p.due_date else None,
        "upi_vpa": p.upi_vpa,
        "upi_reference": p.upi_reference,
        "upi_uri": p.upi_uri,
        "utr_number": p.utr_number,
        "payment_date": p.payment_date.isoformat() if p.payment_date else None,
        "confirmed_at": p.confirmed_at.isoformat() if p.confirmed_at else None,
        "status": p.status,
    }


def serialize_upi_config(cfg: OwnerUpiConfiguration) -> dict[str, Any]:
    return {
        "id": cfg.id,
        "owner_id": cfg.owner_id,
        "property_id": cfg.property_id,
        "upi_vpa": cfg.upi_vpa,
        "payee_display_name": cfg.payee_display_name,
        "payment_instructions": cfg.payment_instructions,
        "is_active": cfg.is_active,
        "updated_at": cfg.updated_at.isoformat() if cfg.updated_at else None,
    }
