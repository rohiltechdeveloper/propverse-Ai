"""Phase 8 Document Security, Agreement Lifecycle, Registration Milestones & Rental Handover."""

from __future__ import annotations

from datetime import date, datetime
import hashlib
from pathlib import Path
from typing import Any, Optional

from fastapi import HTTPException
from sqlalchemy.orm import Session

from app.models import Lease, Property, PropertyStatus, Role, Unit, User
from app.owner_manager_deps import lock_property_row, sync_role_table
from app.owner_manager_models import (
    BrokerAssignment,
    Deal,
    ManagerAssignment,
    PropertyListing,
    TenantOccupancy,
    utc_now,
)
from app.services.property_document_storage import (
    PropertyDocumentStorageError,
    read_stored_property_document_bytes,
    store_property_document_bytes,
    validate_property_document_bytes,
)
from app.services.transaction_service import (
    authorize_transaction_actor,
    dispatch_tx_event_safe,
    emit_transaction_notification,
    record_transaction_activity,
    sync_tx_workflow_and_checkpoint,
)
from app.transaction_models import (
    PropertyTransaction,
    TransactionActivityLog,
    TransactionAgreement,
    TransactionApproval,
    TransactionDocument,
    TransactionDocumentAcknowledgement,
    TransactionDocumentPermission,
    TransactionHandoverRecord,
    TransactionPayment,
    TransactionRegistrationMilestone,
)

VALID_DOC_STATUSES = frozenset(
    {"UPLOADED", "UNDER_REVIEW", "APPROVED", "REJECTED", "SHARED", "ACKNOWLEDGED", "EXPIRED"}
)
VALID_AGREEMENT_STATUSES = frozenset(
    {
        "DRAFT",
        "PREPARED",
        "PENDING_OWNER_APPROVAL",
        "PENDING_BUYER_ACKNOWLEDGEMENT",
        "READY_FOR_SIGNATURE",
        "SIGNED",
        "REJECTED",
        "EXPIRED",
        "CANCELLED",
    }
)
VALID_REGISTRATION_MILESTONES = (
    "NOT_STARTED",
    "APPOINTMENT_REQUESTED",
    "APPOINTMENT_CONFIRMED",
    "DOCUMENTS_PREPARED",
    "REGISTRATION_IN_PROGRESS",
    "REGISTRATION_COMPLETED",
    "OWNERSHIP_TRANSFER_PENDING",
    "OWNERSHIP_TRANSFER_CONFIRMED",
)


# ---------------------------------------------------------------------------
# 1. Transaction Document Management (Section 8)
# ---------------------------------------------------------------------------

def upload_transaction_document(
    db: Session,
    *,
    transaction_id: int,
    actor_user: User,
    filename: str,
    file_bytes: bytes,
    title: str,
    category: str = "general",
    content_type: Optional[str] = None,
    expires_at: Optional[date] = None,
    uploads_dir: Optional[Path | str] = None,
) -> TransactionDocument:
    tx, role_label = authorize_transaction_actor(
        db,
        actor_user,
        transaction_id,
        allowed_roles=("property_owner", "broker", "buyer"),
    )
    try:
        safe_name, ext, canonical_mime, _page_count = validate_property_document_bytes(
            filename=filename,
            declared_mime_type=content_type,
            raw_bytes=file_bytes,
        )
        storage_key = store_property_document_bytes(
            property_id=tx.property_id,
            raw_bytes=file_bytes,
            extension=ext,
            uploads_dir=uploads_dir,
        )
    except PropertyDocumentStorageError as exc:
        raise HTTPException(exc.status_code, exc.detail) from exc

    sha256_hex = hashlib.sha256(file_bytes).hexdigest()
    clean_cat = category.strip().lower()[:60] or "general"
    max_ver = (
        db.query(TransactionDocument)
        .filter(
            TransactionDocument.transaction_id == tx.id,
            TransactionDocument.category == clean_cat,
        )
        .count()
    )
    doc = TransactionDocument(
        transaction_id=tx.id,
        property_id=tx.property_id,
        uploaded_by_user_id=actor_user.id,
        uploaded_by_role=role_label,
        category=clean_cat,
        title=title.strip()[:200],
        original_filename=safe_name[:240],
        mime_type=canonical_mime[:80],
        file_size_bytes=len(file_bytes),
        sha256_hex=sha256_hex,
        storage_key=storage_key,
        version_number=max_ver + 1,
        review_status="UPLOADED",
        expires_at=expires_at,
    )
    db.add(doc)
    db.flush()

    # Uploader and Owner always have view/download access on the uploaded document;
    # Brokers & Buyers do NOT get automatic access to other users' documents without Owner sharing.
    db.add(
        TransactionDocumentPermission(
            document_id=doc.id,
            transaction_id=tx.id,
            grantee_user_id=actor_user.id,
            grantee_role=role_label,
            can_view=True,
            can_download=True,
            granted_by_user_id=actor_user.id,
        )
    )
    record_transaction_activity(
        db,
        transaction_id=tx.id,
        actor_user=actor_user,
        action="document_uploaded",
        stage=tx.current_stage,
        summary=f"Uploaded document '{doc.title}' (v{doc.version_number}).",
    )
    db.commit()
    db.refresh(doc)
    return doc


def _can_access_transaction_document(
    db: Session,
    *,
    tx: PropertyTransaction,
    doc: TransactionDocument,
    user: User,
    role_label: str,
    require_download: bool = False,
) -> bool:
    if role_label in {"super_admin", "property_owner"} and (role_label == "super_admin" or tx.owner_id == user.id):
        return True
    if doc.uploaded_by_user_id == user.id:
        return True
    perm = (
        db.query(TransactionDocumentPermission)
        .filter(
            TransactionDocumentPermission.document_id == doc.id,
            TransactionDocumentPermission.revoked_at.is_(None),
            (
                (TransactionDocumentPermission.grantee_user_id == user.id)
                | (
                    TransactionDocumentPermission.grantee_user_id.is_(None)
                    & (TransactionDocumentPermission.grantee_role == role_label)
                )
            ),
        )
        .first()
    )
    if perm is None:
        return False
    return bool(perm.can_download if require_download else perm.can_view)


def list_transaction_documents(
    db: Session,
    *,
    transaction_id: int,
    actor_user: User,
) -> list[TransactionDocument]:
    tx, role_label = authorize_transaction_actor(db, actor_user, transaction_id)
    docs = (
        db.query(TransactionDocument)
        .filter(TransactionDocument.transaction_id == tx.id)
        .order_by(TransactionDocument.id.desc())
        .all()
    )
    return [
        d
        for d in docs
        if _can_access_transaction_document(db, tx=tx, doc=d, user=actor_user, role_label=role_label)
    ]


def share_transaction_document(
    db: Session,
    *,
    document_id: int,
    actor_user: User,
    grantee_role: str,
    grantee_user_id: Optional[int] = None,
    can_download: bool = True,
) -> TransactionDocumentPermission:
    """Only Property Owner can authorize sharing a transaction document."""
    doc = db.get(TransactionDocument, document_id)
    if doc is None:
        raise HTTPException(404, "Document not found.")
    tx, _ = authorize_transaction_actor(
        db,
        actor_user,
        doc.transaction_id,
        allowed_roles=("property_owner",),
    )
    clean_role = grantee_role.strip().lower()
    if clean_role not in {"buyer", "broker", "property_manager"}:
        raise HTTPException(422, "grantee_role must be 'buyer', 'broker', or 'property_manager'.")

    existing = (
        db.query(TransactionDocumentPermission)
        .filter(
            TransactionDocumentPermission.document_id == doc.id,
            TransactionDocumentPermission.grantee_role == clean_role,
            TransactionDocumentPermission.grantee_user_id == grantee_user_id,
            TransactionDocumentPermission.revoked_at.is_(None),
        )
        .first()
    )
    if existing is None:
        existing = TransactionDocumentPermission(
            document_id=doc.id,
            transaction_id=tx.id,
            grantee_user_id=grantee_user_id,
            grantee_role=clean_role,
            can_view=True,
            can_download=can_download,
            granted_by_user_id=actor_user.id,
        )
        db.add(existing)
    else:
        existing.can_download = can_download

    if doc.review_status == "UPLOADED":
        doc.review_status = "SHARED"

    target_uid = grantee_user_id or (tx.buyer_user_id if clean_role == "buyer" else tx.broker_id)
    if target_uid:
        emit_transaction_notification(
            db,
            tx=tx,
            recipient_user_id=target_uid,
            event_key="transaction.document.shared",
            title=f"Document Shared: {doc.title}",
            message=f"Owner shared '{doc.title}' on transaction {tx.transaction_ref}.",
            identifier_suffix=f"docshare:{doc.id}",
        )
    dispatch_tx_event_safe(
        db,
        event_type="transaction.document.shared",
        tx=tx,
        idempotency_key=f"tx-doc-share:{doc.id}:{clean_role}:{grantee_user_id or 'role'}",
        payload={"document_id": doc.id, "grantee_role": clean_role},
    )
    record_transaction_activity(
        db,
        transaction_id=tx.id,
        actor_user=actor_user,
        action="document_shared",
        stage=tx.current_stage,
        summary=f"Shared '{doc.title}' with {clean_role}.",
    )
    db.commit()
    db.refresh(existing)
    return existing


def review_transaction_document(
    db: Session,
    *,
    document_id: int,
    actor_user: User,
    status: str,
    notes: Optional[str] = None,
) -> TransactionDocument:
    doc = db.get(TransactionDocument, document_id)
    if doc is None:
        raise HTTPException(404, "Document not found.")
    tx, role_label = authorize_transaction_actor(
        db,
        actor_user,
        doc.transaction_id,
        allowed_roles=("property_owner", "broker"),
    )
    up_s = status.strip().upper()
    if up_s not in VALID_DOC_STATUSES:
        raise HTTPException(422, f"Unsupported document status '{status}'.")
    if up_s == "APPROVED" and role_label != "property_owner":
        raise HTTPException(403, "Only Property Owner can formally approve transaction documents.")
    doc.review_status = up_s
    doc.review_notes = notes.strip()[:500] if notes else None
    doc.reviewed_by_user_id = actor_user.id
    doc.updated_at = utc_now()
    if up_s == "APPROVED":
        sync_tx_workflow_and_checkpoint(db, tx, last_actor_role=role_label, updates={"documents_reviewed": True})
    record_transaction_activity(
        db,
        transaction_id=tx.id,
        actor_user=actor_user,
        action="document_reviewed",
        stage=tx.current_stage,
        summary=f"Document '{doc.title}' status updated to {up_s}.",
    )
    db.commit()
    db.refresh(doc)
    return doc


def acknowledge_transaction_document(
    db: Session,
    *,
    document_id: int,
    actor_user: User,
    notes: Optional[str] = None,
) -> TransactionDocumentAcknowledgement:
    doc = db.get(TransactionDocument, document_id)
    if doc is None:
        raise HTTPException(404, "Document not found.")
    tx, role_label = authorize_transaction_actor(
        db,
        actor_user,
        doc.transaction_id,
        allowed_roles=("buyer", "property_owner"),
    )
    if not _can_access_transaction_document(db, tx=tx, doc=doc, user=actor_user, role_label=role_label):
        raise HTTPException(403, "Document has not been shared with you.")
    existing = (
        db.query(TransactionDocumentAcknowledgement)
        .filter_by(document_id=doc.id, user_id=actor_user.id)
        .first()
    )
    if existing is None:
        existing = TransactionDocumentAcknowledgement(
            document_id=doc.id,
            transaction_id=tx.id,
            user_id=actor_user.id,
            notes=notes.strip()[:500] if notes else None,
        )
        db.add(existing)
    doc.review_status = "ACKNOWLEDGED"
    record_transaction_activity(
        db,
        transaction_id=tx.id,
        actor_user=actor_user,
        action="document_acknowledged",
        stage=tx.current_stage,
        summary=f"Buyer/User acknowledged '{doc.title}'.",
    )
    dispatch_tx_event_safe(
        db,
        event_type="transaction.document.acknowledged",
        tx=tx,
        idempotency_key=f"tx-doc-ack:{doc.id}:{actor_user.id}",
        payload={"document_id": doc.id},
    )
    db.commit()
    db.refresh(existing)
    return existing


def download_transaction_document_bytes(
    db: Session,
    *,
    document_id: int,
    actor_user: User,
    uploads_dir: Optional[Path | str] = None,
) -> tuple[TransactionDocument, bytes]:
    doc = db.get(TransactionDocument, document_id)
    if doc is None:
        raise HTTPException(404, "Document not found.")
    tx, role_label = authorize_transaction_actor(db, actor_user, doc.transaction_id)
    if not _can_access_transaction_document(
        db, tx=tx, doc=doc, user=actor_user, role_label=role_label, require_download=True
    ):
        raise HTTPException(403, "Not authorized to download this document.")
    try:
        raw = read_stored_property_document_bytes(storage_key=doc.storage_key, uploads_dir=uploads_dir)
    except PropertyDocumentStorageError as exc:
        raise HTTPException(exc.status_code, exc.detail) from exc
    record_transaction_activity(
        db,
        transaction_id=tx.id,
        actor_user=actor_user,
        action="document_downloaded",
        stage=tx.current_stage,
        summary=f"Downloaded '{doc.original_filename}'.",
    )
    db.commit()
    return doc, raw


# ---------------------------------------------------------------------------
# 2. Agreement Lifecycle Management (Section 9)
# ---------------------------------------------------------------------------

def create_or_prepare_agreement(
    db: Session,
    *,
    transaction_id: int,
    actor_user: User,
    title: str,
    agreement_type: str,
    terms_summary: Optional[str] = None,
    document_id: Optional[int] = None,
    effective_date: Optional[date] = None,
    expiration_date: Optional[date] = None,
    mark_prepared: bool = True,
) -> TransactionAgreement:
    tx, role_label = authorize_transaction_actor(
        db,
        actor_user,
        transaction_id,
        allowed_roles=("property_owner", "broker"),
    )
    ver = (
        db.query(TransactionAgreement)
        .filter(TransactionAgreement.transaction_id == tx.id)
        .count()
        + 1
    )
    status = "PENDING_OWNER_APPROVAL" if mark_prepared else "DRAFT"
    agr = TransactionAgreement(
        transaction_id=tx.id,
        agreement_type=agreement_type.strip()[:40],
        version_number=ver,
        status=status,
        title=title.strip()[:200],
        terms_summary=terms_summary.strip() if terms_summary else None,
        document_id=document_id,
        effective_date=effective_date,
        expiration_date=expiration_date,
        created_by_user_id=actor_user.id,
    )
    db.add(agr)
    tx.agreement_status = status
    db.flush()
    if mark_prepared:
        sync_tx_workflow_and_checkpoint(
            db,
            tx,
            last_actor_role=role_label,
            updates={"agreement_prepared": True},
        )
        emit_transaction_notification(
            db,
            tx=tx,
            recipient_user_id=tx.owner_id,
            event_key="transaction.agreement.prepared",
            title=f"Agreement Approval Required ({tx.transaction_ref})",
            message=f"Agreement '{agr.title}' v{agr.version_number} awaits Owner approval.",
            identifier_suffix=f"agrprep:{agr.id}",
        )
    record_transaction_activity(
        db,
        transaction_id=tx.id,
        actor_user=actor_user,
        action="agreement_prepared",
        stage=tx.current_stage,
        summary=f"Agreement '{agr.title}' v{agr.version_number} ({status}).",
    )
    db.commit()
    db.refresh(agr)
    return agr


def approve_agreement_by_owner(
    db: Session,
    *,
    agreement_id: int,
    actor_user: User,
    approved: bool = True,
    notes: Optional[str] = None,
) -> TransactionAgreement:
    agr = db.get(TransactionAgreement, agreement_id)
    if agr is None:
        raise HTTPException(404, "Agreement not found.")
    tx, _ = authorize_transaction_actor(
        db,
        actor_user,
        agr.transaction_id,
        allowed_roles=("property_owner",),
    )
    now = utc_now()
    if approved:
        agr.owner_approved_at = now
        agr.status = "READY_FOR_SIGNATURE" if agr.buyer_acknowledged_at else "PENDING_BUYER_ACKNOWLEDGEMENT"
        db.add(
            TransactionApproval(
                transaction_id=tx.id,
                approval_type="agreement_approval",
                entity_type="agreement",
                entity_id=agr.id,
                required_role="owner",
                status="approved",
                decided_by_user_id=actor_user.id,
                decision_notes=notes,
                decided_at=now,
            )
        )
        sync_tx_workflow_and_checkpoint(
            db,
            tx,
            last_actor_role="property_owner",
            updates={"agreement_prepared": True, "documents_reviewed": True, "agreement_approved": True},
        )
        emit_transaction_notification(
            db,
            tx=tx,
            recipient_user_id=tx.buyer_user_id,
            event_key="transaction.agreement.approved",
            title=f"Agreement Approved ({tx.transaction_ref})",
            message=f"Owner approved agreement '{agr.title}'. Please review and acknowledge.",
            identifier_suffix=f"agrapp:{agr.id}",
        )
    else:
        agr.status = "REJECTED"
    tx.agreement_status = agr.status
    db.commit()
    db.refresh(agr)
    return agr


def acknowledge_agreement_by_buyer(
    db: Session,
    *,
    agreement_id: int,
    actor_user: User,
    signature_provider_ref: Optional[str] = None,
) -> TransactionAgreement:
    agr = db.get(TransactionAgreement, agreement_id)
    if agr is None:
        raise HTTPException(404, "Agreement not found.")
    tx, _ = authorize_transaction_actor(
        db,
        actor_user,
        agr.transaction_id,
        allowed_roles=("buyer",),
    )
    now = utc_now()
    agr.buyer_acknowledged_at = now
    if signature_provider_ref and agr.owner_approved_at is not None:
        agr.signature_provider_ref = signature_provider_ref.strip()[:160]
        agr.signed_at = now
        agr.status = "SIGNED"
    elif agr.owner_approved_at is not None:
        agr.status = "READY_FOR_SIGNATURE"
    tx.agreement_status = agr.status
    record_transaction_activity(
        db,
        transaction_id=tx.id,
        actor_user=actor_user,
        action="agreement_acknowledged",
        stage=tx.current_stage,
        summary=f"Buyer acknowledged agreement '{agr.title}' -> {agr.status}.",
    )
    db.commit()
    db.refresh(agr)
    return agr


def record_agreement_signed(
    db: Session,
    *,
    agreement_id: int,
    actor_user: User,
    signature_provider_ref: str,
) -> TransactionAgreement:
    """Explicit human/trusted signature confirmation (never fabricated)."""
    agr = db.get(TransactionAgreement, agreement_id)
    if agr is None:
        raise HTTPException(404, "Agreement not found.")
    tx, _ = authorize_transaction_actor(
        db,
        actor_user,
        agr.transaction_id,
        allowed_roles=("property_owner",),
    )
    if agr.owner_approved_at is None or agr.buyer_acknowledged_at is None:
        raise HTTPException(409, "Agreement requires both Owner approval and Buyer acknowledgement before signing.")
    if not signature_provider_ref or len(signature_provider_ref.strip()) < 3:
        raise HTTPException(422, "Verified signature_provider_ref evidence is required.")
    agr.signature_provider_ref = signature_provider_ref.strip()[:160]
    agr.signed_at = utc_now()
    agr.status = "SIGNED"
    tx.agreement_status = "SIGNED"
    db.commit()
    db.refresh(agr)
    return agr


# ---------------------------------------------------------------------------
# 3. Sale Registration Milestones (Section 13)
# ---------------------------------------------------------------------------

def update_registration_milestone(
    db: Session,
    *,
    transaction_id: int,
    actor_user: User,
    milestone_status: str,
    appointment_at: Optional[datetime] = None,
    evidence_document_id: Optional[int] = None,
    notes: Optional[str] = None,
) -> TransactionRegistrationMilestone:
    tx, role_label = authorize_transaction_actor(
        db,
        actor_user,
        transaction_id,
        allowed_roles=("property_owner", "broker"),
    )
    if tx.transaction_type != "SALE":
        raise HTTPException(422, "Registration milestones apply strictly to SALE transactions.")
    up_m = milestone_status.strip().upper()
    if up_m not in VALID_REGISTRATION_MILESTONES:
        raise HTTPException(422, f"Unsupported registration milestone '{milestone_status}'.")
    if up_m == "OWNERSHIP_TRANSFER_CONFIRMED":
        if role_label != "property_owner":
            raise HTTPException(403, "Only Property Owner can confirm final ownership transfer.")
        if tx.payment_status != "PAID":
            raise HTTPException(409, "All scheduled payments must be manually confirmed PAID before ownership transfer.")

    reg = (
        db.query(TransactionRegistrationMilestone)
        .filter(TransactionRegistrationMilestone.transaction_id == tx.id)
        .first()
    )
    if reg is None:
        reg = TransactionRegistrationMilestone(transaction_id=tx.id, property_id=tx.property_id)
        db.add(reg)
    reg.milestone_status = up_m
    if appointment_at is not None:
        reg.appointment_at = appointment_at
    if evidence_document_id is not None:
        reg.evidence_document_id = evidence_document_id
    if notes is not None:
        reg.notes = notes.strip() or None
    reg.confirmed_by_user_id = actor_user.id
    reg.confirmed_at = utc_now()
    tx.registration_status = up_m

    sync_tx_workflow_and_checkpoint(db, tx, last_actor_role=role_label)
    record_transaction_activity(
        db,
        transaction_id=tx.id,
        actor_user=actor_user,
        action="registration_milestone_updated",
        stage=tx.current_stage,
        summary=f"Registration milestone -> {up_m}.",
    )
    dispatch_tx_event_safe(
        db,
        event_type="transaction.registration.updated",
        tx=tx,
        idempotency_key=f"tx-reg:{tx.id}:{up_m}",
        payload={"milestone_status": up_m},
    )
    emit_transaction_notification(
        db,
        tx=tx,
        recipient_user_id=tx.buyer_user_id,
        event_key="transaction.registration.updated",
        title=f"Registration Update ({tx.transaction_ref})",
        message=f"Registration status updated to {up_m.replace('_', ' ').title()}.",
        identifier_suffix=f"reg:{up_m}",
    )
    db.commit()
    db.refresh(reg)
    return reg


# ---------------------------------------------------------------------------
# 4. Rental Onboarding, Occupancy & Property Manager Handover (Section 19) + Closure
# ---------------------------------------------------------------------------

def onboard_and_confirm_rental_occupancy(
    db: Session,
    *,
    transaction_id: int,
    actor_user: User,
    unit_id: Optional[int] = None,
    move_in_date: Optional[date] = None,
    confirm_occupancy: bool = False,
) -> TransactionHandoverRecord:
    """Owner-authorized rental tenant onboarding and occupancy confirmation (never for SALE)."""
    tx, role_label = authorize_transaction_actor(
        db,
        actor_user,
        transaction_id,
        allowed_roles=("property_owner",),
    )
    if tx.transaction_type != "RENT":
        raise HTTPException(422, "Tenant onboarding applies strictly to RENT transactions.")

    lock_property_row(db, tx.property_id)
    handover = (
        db.query(TransactionHandoverRecord)
        .filter(TransactionHandoverRecord.transaction_id == tx.id)
        .first()
    )
    if handover is None:
        handover = TransactionHandoverRecord(
            transaction_id=tx.id,
            property_id=tx.property_id,
            owner_id=tx.owner_id,
            buyer_tenant_user_id=tx.buyer_user_id,
        )
        db.add(handover)

    tenant_user = db.get(User, tx.buyer_user_id)
    if tenant_user is not None:
        sync_role_table(db, tenant_user)

    target_unit_id = unit_id
    if target_unit_id is None:
        u = db.query(Unit).filter(Unit.property_id == tx.property_id).order_by(Unit.id.asc()).first()
        if u is None:
            u = Unit(property_id=tx.property_id, unit_number="MAIN-1", floor=1)
            db.add(u)
            db.flush()
        target_unit_id = u.id

    occ_date = move_in_date or utc_now().date()
    if handover.occupancy_id is None:
        occ = TenantOccupancy(
            property_id=tx.property_id,
            unit_id=target_unit_id,
            tenant_id=tx.buyer_user_id,
            status="active" if confirm_occupancy else "upcoming",
            move_in_date=occ_date,
        )
        db.add(occ)
        db.flush()
        handover.occupancy_id = occ.id
    elif confirm_occupancy:
        occ = db.get(TenantOccupancy, handover.occupancy_id)
        if occ is not None:
            occ.status = "active"

    handover.onboarding_status = "OCCUPIED" if confirm_occupancy else "ONBOARDED"
    if confirm_occupancy:
        handover.occupancy_confirmed_at = utc_now()
        prop = db.get(Property, tx.property_id)
        if prop is not None:
            prop.status = PropertyStatus.rented

    db.flush()
    sync_tx_workflow_and_checkpoint(db, tx, last_actor_role=role_label)
    emit_transaction_notification(
        db,
        tx=tx,
        recipient_user_id=tx.buyer_user_id,
        event_key="transaction.tenant.onboarded",
        title=f"Rental Onboarding Updated ({tx.transaction_ref})",
        message=f"Rental onboarding status: {handover.onboarding_status}.",
        identifier_suffix=f"onb:{handover.onboarding_status}",
    )
    db.commit()
    db.refresh(handover)
    return handover


def initiate_or_accept_pm_handover(
    db: Session,
    *,
    transaction_id: int,
    actor_user: User,
    property_manager_id: Optional[int] = None,
    accept_handover: bool = False,
    notes: Optional[str] = None,
) -> TransactionHandoverRecord:
    """Transfer post-occupancy maintenance to Property Manager and end Broker transaction scope."""
    tx, role_label = authorize_transaction_actor(
        db,
        actor_user,
        transaction_id,
        allowed_roles=("property_owner", "property_manager"),
    )
    if tx.transaction_type != "RENT":
        raise HTTPException(422, "Property Manager maintenance handover is strictly for RENT transactions.")

    handover = (
        db.query(TransactionHandoverRecord)
        .filter(TransactionHandoverRecord.transaction_id == tx.id)
        .first()
    )
    if handover is None or handover.occupancy_confirmed_at is None:
        raise HTTPException(409, "Rental occupancy must be confirmed before Property Manager handover.")

    now = utc_now()
    if role_label == "property_owner":
        mgr_id = property_manager_id or handover.property_manager_id
        if not mgr_id:
            mgr_asg = (
                db.query(ManagerAssignment)
                .filter(ManagerAssignment.property_id == tx.property_id, ManagerAssignment.status == "active")
                .first()
            )
            mgr_id = mgr_asg.manager_id if mgr_asg else None
        if not mgr_id:
            raise HTTPException(422, "property_manager_id is required when no active Property Manager is assigned.")
        mgr_user = db.get(User, mgr_id)
        if mgr_user is None or mgr_user.role != Role.manager:
            raise HTTPException(400, "Target user must hold the manager role.")

        handover.property_manager_id = mgr_id
        handover.handover_status = "PENDING_ACCEPTANCE" if not accept_handover else "COMPLETED"
        handover.notes = notes.strip() if notes else handover.notes

        # Ensure ManagerAssignment is active if none exists
        existing_mgr = (
            db.query(ManagerAssignment)
            .filter(
                ManagerAssignment.property_id == tx.property_id,
                ManagerAssignment.manager_id == mgr_id,
                ManagerAssignment.status == "active",
            )
            .first()
        )
        if existing_mgr is None:
            db.add(
                ManagerAssignment(
                    owner_id=tx.owner_id,
                    property_id=tx.property_id,
                    manager_id=mgr_id,
                    status="active",
                    assigned_by_user_id=actor_user.id,
                    notes="Activated via rental transaction handover.",
                )
            )
        emit_transaction_notification(
            db,
            tx=tx,
            recipient_user_id=mgr_id,
            event_key="transaction.handover.required",
            title=f"Rental Handover Assigned ({tx.transaction_ref})",
            message="Please review tenancy occupancy and accept maintenance handover.",
            identifier_suffix=f"mgrreq:{mgr_id}",
        )
        dispatch_tx_event_safe(
            db,
            event_type="transaction.handover.required",
            tx=tx,
            idempotency_key=f"tx-ho-req:{tx.id}:{mgr_id}",
        )

    if role_label == "property_manager" or accept_handover:
        if handover.property_manager_id is None:
            raise HTTPException(409, "No Property Manager is assigned for handover.")
        handover.handover_status = "COMPLETED"
        handover.handover_accepted_at = now
        handover.maintenance_activated = True
        if notes:
            handover.notes = notes.strip()

        # Broker responsibility ends at authorized rental closure/handover
        if tx.broker_id is not None:
            active_ba = (
                db.query(BrokerAssignment)
                .filter(
                    BrokerAssignment.property_id == tx.property_id,
                    BrokerAssignment.broker_id == tx.broker_id,
                    BrokerAssignment.status == "active",
                )
                .first()
            )
            if active_ba is not None:
                active_ba.status = "ended"
                active_ba.ended_at = now
                active_ba.end_reason = f"Rental transaction {tx.transaction_ref} handed over to Property Manager."

        dispatch_tx_event_safe(
            db,
            event_type="transaction.handover.completed",
            tx=tx,
            idempotency_key=f"tx-ho-done:{tx.id}",
        )

    db.flush()
    sync_tx_workflow_and_checkpoint(db, tx, last_actor_role=role_label)
    record_transaction_activity(
        db,
        transaction_id=tx.id,
        actor_user=actor_user,
        action="pm_handover_updated",
        stage=tx.current_stage,
        summary=f"Property Manager handover status: {handover.handover_status}.",
    )
    db.commit()
    db.refresh(handover)
    return handover


def close_transaction(
    db: Session,
    *,
    transaction_id: int,
    actor_user: User,
    notes: Optional[str] = None,
) -> PropertyTransaction:
    """Owner-only safe transaction closure verifying required human gates & payment completion."""
    tx, _ = authorize_transaction_actor(
        db,
        actor_user,
        transaction_id,
        allowed_roles=("property_owner",),
    )
    if tx.closed_at is not None:
        return tx

    if tx.agreement_status not in {"READY_FOR_SIGNATURE", "SIGNED"}:
        raise HTTPException(409, "Agreement must be approved/signed before closing transaction.")
    if tx.payment_status != "PAID":
        raise HTTPException(409, "All transaction payments must be confirmed PAID before closing.")

    if tx.transaction_type == "SALE":
        reg = db.query(TransactionRegistrationMilestone).filter_by(transaction_id=tx.id).first()
        if reg is None or reg.milestone_status != "OWNERSHIP_TRANSFER_CONFIRMED":
            raise HTTPException(409, "Ownership transfer must be confirmed before closing SALE transaction.")
    else:
        ho = db.query(TransactionHandoverRecord).filter_by(transaction_id=tx.id).first()
        if ho is None or ho.handover_status != "COMPLETED":
            raise HTTPException(409, "Property Manager handover must be completed before closing RENT transaction.")

    now = utc_now()
    tx.transaction_status = "completed"
    tx.closed_at = now
    if tx.deal_id:
        deal = db.get(Deal, tx.deal_id)
        if deal:
            deal.status = "completed"
            deal.closed_at = now
    if tx.listing_id:
        listing = db.get(PropertyListing, tx.listing_id)
        if listing:
            listing.status = "closed"

    sync_tx_workflow_and_checkpoint(db, tx, last_actor_role="property_owner", updates={"closed": True})
    record_transaction_activity(
        db,
        transaction_id=tx.id,
        actor_user=actor_user,
        action="transaction_closed",
        stage=tx.current_stage,
        summary=notes or f"Transaction {tx.transaction_ref} closed cleanly by Owner.",
    )
    emit_transaction_notification(
        db,
        tx=tx,
        recipient_user_id=tx.buyer_user_id,
        event_key="transaction.closed",
        title=f"Transaction Completed ({tx.transaction_ref})",
        message=f"Your {tx.transaction_type.lower()} transaction has been officially closed.",
        notif_type="success",
        identifier_suffix="closed",
    )
    dispatch_tx_event_safe(
        db,
        event_type="transaction.closed",
        tx=tx,
        idempotency_key=f"tx-closed:{tx.id}",
    )
    db.commit()
    db.refresh(tx)
    return tx


def serialize_transaction_doc(d: TransactionDocument) -> dict[str, Any]:
    return {
        "id": d.id,
        "transaction_id": d.transaction_id,
        "property_id": d.property_id,
        "uploaded_by_user_id": d.uploaded_by_user_id,
        "uploaded_by_role": d.uploaded_by_role,
        "category": d.category,
        "title": d.title,
        "original_filename": d.original_filename,
        "mime_type": d.mime_type,
        "file_size_bytes": d.file_size_bytes,
        "version_number": d.version_number,
        "review_status": d.review_status,
        "review_notes": d.review_notes,
        "expires_at": d.expires_at.isoformat() if d.expires_at else None,
        "created_at": d.created_at.isoformat() if d.created_at else None,
    }


def serialize_agreement(a: TransactionAgreement) -> dict[str, Any]:
    return {
        "id": a.id,
        "transaction_id": a.transaction_id,
        "agreement_type": a.agreement_type,
        "version_number": a.version_number,
        "status": a.status,
        "title": a.title,
        "terms_summary": a.terms_summary,
        "document_id": a.document_id,
        "effective_date": a.effective_date.isoformat() if a.effective_date else None,
        "expiration_date": a.expiration_date.isoformat() if a.expiration_date else None,
        "owner_approved_at": a.owner_approved_at.isoformat() if a.owner_approved_at else None,
        "buyer_acknowledged_at": a.buyer_acknowledged_at.isoformat() if a.buyer_acknowledged_at else None,
        "signed_at": a.signed_at.isoformat() if a.signed_at else None,
        "signature_provider_ref": a.signature_provider_ref,
        "created_at": a.created_at.isoformat() if a.created_at else None,
    }
