"""SQLAlchemy ORM models for Phase 7 (Deal Intelligence) & Phase 8 (Transaction Coordination)."""

from __future__ import annotations

from datetime import date, datetime
from typing import Any, Optional

from sqlalchemy import (
    Boolean,
    Date,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    JSON,
    Numeric,
    String,
    Text,
    UniqueConstraint,
)
from sqlalchemy.orm import Mapped, mapped_column

from app.database import Base
from app.owner_manager_models import utc_now


# ---------------------------------------------------------------------------
# Phase 7: Deal Intelligence Persistence
# ---------------------------------------------------------------------------

class DealOfferAnalysis(Base):
    __tablename__ = "deal_offer_analyses"
    __table_args__ = (
        UniqueConstraint("offer_id", "source_fingerprint", "analysis_version", name="uq_doa_offer_fp_ver"),
        Index("ix_doa_prop_offer", "property_id", "offer_id"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    property_id: Mapped[int] = mapped_column(Integer, ForeignKey("properties.id", ondelete="CASCADE"))
    offer_id: Mapped[int] = mapped_column(Integer, ForeignKey("property_offers.id", ondelete="CASCADE"))
    analysis_version: Mapped[int] = mapped_column(Integer, default=1)
    source_fingerprint: Mapped[str] = mapped_column(String(64))
    transaction_type: Mapped[str] = mapped_column(String(16))
    handler_role: Mapped[str] = mapped_column(String(20), default="owner")
    actor_user_id: Mapped[Optional[int]] = mapped_column(Integer, ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    completeness_score: Mapped[float] = mapped_column(Numeric(5, 2), default=0.0)
    confidence: Mapped[str] = mapped_column(String(16), default="MEDIUM")
    human_review_required: Mapped[bool] = mapped_column(Boolean, default=True)
    result_json: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)
    model_metadata_json: Mapped[Optional[dict[str, Any]]] = mapped_column(JSON, nullable=True)
    is_stale: Mapped[bool] = mapped_column(Boolean, default=False)
    generated_at: Mapped[datetime] = mapped_column(DateTime, default=utc_now)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utc_now)
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=utc_now, onupdate=utc_now)


class DealOfferComparison(Base):
    __tablename__ = "deal_offer_comparisons"
    __table_args__ = (Index("ix_doc_prop_fp", "property_id", "source_fingerprint"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    property_id: Mapped[int] = mapped_column(Integer, ForeignKey("properties.id", ondelete="CASCADE"))
    comparison_version: Mapped[int] = mapped_column(Integer, default=1)
    source_fingerprint: Mapped[str] = mapped_column(String(64))
    offer_ids_json: Mapped[list[int]] = mapped_column(JSON, default=list)
    offer_count: Mapped[int] = mapped_column(Integer, default=0)
    handler_role: Mapped[str] = mapped_column(String(20), default="owner")
    actor_user_id: Mapped[Optional[int]] = mapped_column(Integer, ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    result_json: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)
    model_metadata_json: Mapped[Optional[dict[str, Any]]] = mapped_column(JSON, nullable=True)
    generated_at: Mapped[datetime] = mapped_column(DateTime, default=utc_now)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utc_now)


class DealNegotiationInsight(Base):
    __tablename__ = "deal_negotiation_insights"
    __table_args__ = (Index("ix_dni_prop_offer", "property_id", "offer_id"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    property_id: Mapped[int] = mapped_column(Integer, ForeignKey("properties.id", ondelete="CASCADE"))
    offer_id: Mapped[int] = mapped_column(Integer, ForeignKey("property_offers.id", ondelete="CASCADE"))
    insight_version: Mapped[int] = mapped_column(Integer, default=1)
    source_fingerprint: Mapped[str] = mapped_column(String(64))
    handler_role: Mapped[str] = mapped_column(String(20), default="owner")
    actor_user_id: Mapped[Optional[int]] = mapped_column(Integer, ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    result_json: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)
    model_metadata_json: Mapped[Optional[dict[str, Any]]] = mapped_column(JSON, nullable=True)
    generated_at: Mapped[datetime] = mapped_column(DateTime, default=utc_now)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utc_now)


# ---------------------------------------------------------------------------
# Phase 8: Transaction Coordination Models
# ---------------------------------------------------------------------------

class PropertyTransaction(Base):
    __tablename__ = "property_transactions"
    __table_args__ = (
        Index("ix_ptx_owner_status", "owner_id", "transaction_status"),
        Index("ix_ptx_broker_status", "broker_id", "transaction_status"),
        Index("ix_ptx_buyer_status", "buyer_user_id", "transaction_status"),
        Index("ix_ptx_prop_type", "property_id", "transaction_type"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    transaction_ref: Mapped[str] = mapped_column(String(64), unique=True)
    property_id: Mapped[int] = mapped_column(Integer, ForeignKey("properties.id", ondelete="CASCADE"))
    listing_id: Mapped[Optional[int]] = mapped_column(Integer, ForeignKey("property_listings.id", ondelete="SET NULL"), nullable=True)
    offer_id: Mapped[int] = mapped_column(Integer, ForeignKey("property_offers.id", ondelete="CASCADE"), unique=True)
    deal_id: Mapped[Optional[int]] = mapped_column(Integer, ForeignKey("deals.id", ondelete="SET NULL"), nullable=True)
    buyer_user_id: Mapped[int] = mapped_column(Integer, ForeignKey("users.id", ondelete="CASCADE"))
    owner_id: Mapped[int] = mapped_column(Integer, ForeignKey("users.id", ondelete="CASCADE"))
    broker_id: Mapped[Optional[int]] = mapped_column(Integer, ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    handler_role: Mapped[str] = mapped_column(String(20), default="owner")
    transaction_type: Mapped[str] = mapped_column(String(16))  # SALE | RENT
    transaction_status: Mapped[str] = mapped_column(String(40), default="awaiting_confirmation")
    current_stage: Mapped[str] = mapped_column(String(60), default="buyer_owner_confirmation")
    agreement_status: Mapped[str] = mapped_column(String(40), default="DRAFT")
    payment_status: Mapped[str] = mapped_column(String(40), default="NOT_DUE")
    registration_status: Mapped[str] = mapped_column(String(40), default="NOT_STARTED")
    agreed_amount: Mapped[float] = mapped_column(Numeric(14, 2))
    currency: Mapped[str] = mapped_column(String(10), default="INR")
    buyer_confirmed_at: Mapped[Optional[datetime]] = mapped_column(DateTime, nullable=True)
    owner_confirmed_at: Mapped[Optional[datetime]] = mapped_column(DateTime, nullable=True)
    langgraph_thread_id: Mapped[str] = mapped_column(String(160), unique=True)
    outstanding_approvals_json: Mapped[Optional[list[str]]] = mapped_column(JSON, nullable=True)
    closed_at: Mapped[Optional[datetime]] = mapped_column(DateTime, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utc_now)
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=utc_now, onupdate=utc_now)


class TransactionParticipant(Base):
    __tablename__ = "transaction_participants"
    __table_args__ = (
        UniqueConstraint("transaction_id", "user_id", "participant_role", name="uq_txp_tx_user_role"),
        Index("ix_txp_user", "user_id", "is_active"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    transaction_id: Mapped[int] = mapped_column(Integer, ForeignKey("property_transactions.id", ondelete="CASCADE"))
    user_id: Mapped[int] = mapped_column(Integer, ForeignKey("users.id", ondelete="CASCADE"))
    participant_role: Mapped[str] = mapped_column(String(32))
    responsibilities_json: Mapped[Optional[list[str]]] = mapped_column(JSON, nullable=True)
    is_active: Mapped[bool] = mapped_column(Boolean, default=True)
    assigned_at: Mapped[datetime] = mapped_column(DateTime, default=utc_now)
    ended_at: Mapped[Optional[datetime]] = mapped_column(DateTime, nullable=True)


class TransactionWorkflowState(Base):
    __tablename__ = "transaction_workflow_states"
    __table_args__ = (UniqueConstraint("transaction_id", "stage_key", name="uq_tws_tx_stage"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    transaction_id: Mapped[int] = mapped_column(Integer, ForeignKey("property_transactions.id", ondelete="CASCADE"))
    stage_key: Mapped[str] = mapped_column(String(60))
    stage_status: Mapped[str] = mapped_column(String(32), default="pending")
    responsible_role: Mapped[str] = mapped_column(String(32))
    responsible_user_id: Mapped[Optional[int]] = mapped_column(Integer, ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    requires_human_approval: Mapped[bool] = mapped_column(Boolean, default=False)
    approved_by_user_id: Mapped[Optional[int]] = mapped_column(Integer, ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    retry_count: Mapped[int] = mapped_column(Integer, default=0)
    state_payload_json: Mapped[Optional[dict[str, Any]]] = mapped_column(JSON, nullable=True)
    started_at: Mapped[Optional[datetime]] = mapped_column(DateTime, nullable=True)
    completed_at: Mapped[Optional[datetime]] = mapped_column(DateTime, nullable=True)
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=utc_now, onupdate=utc_now)


class TransactionDocument(Base):
    __tablename__ = "transaction_documents"
    __table_args__ = (Index("ix_tdoc_tx_cat", "transaction_id", "category", "review_status"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    transaction_id: Mapped[int] = mapped_column(Integer, ForeignKey("property_transactions.id", ondelete="CASCADE"))
    property_id: Mapped[int] = mapped_column(Integer, ForeignKey("properties.id", ondelete="CASCADE"))
    uploaded_by_user_id: Mapped[int] = mapped_column(Integer, ForeignKey("users.id", ondelete="CASCADE"))
    uploaded_by_role: Mapped[str] = mapped_column(String(32))
    category: Mapped[str] = mapped_column(String(60), default="general")
    title: Mapped[str] = mapped_column(String(200))
    original_filename: Mapped[str] = mapped_column(String(240))
    mime_type: Mapped[str] = mapped_column(String(80))
    file_size_bytes: Mapped[int] = mapped_column(Integer)
    sha256_hex: Mapped[str] = mapped_column(String(64))
    storage_key: Mapped[str] = mapped_column(String(300))
    version_number: Mapped[int] = mapped_column(Integer, default=1)
    review_status: Mapped[str] = mapped_column(String(32), default="UPLOADED")
    review_notes: Mapped[Optional[str]] = mapped_column(String(500), nullable=True)
    reviewed_by_user_id: Mapped[Optional[int]] = mapped_column(Integer, ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    expires_at: Mapped[Optional[date]] = mapped_column(Date, nullable=True)
    ai_category_suggestion: Mapped[Optional[str]] = mapped_column(String(80), nullable=True)
    ai_summary: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utc_now)
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=utc_now, onupdate=utc_now)


class TransactionDocumentPermission(Base):
    __tablename__ = "transaction_document_permissions"
    __table_args__ = (Index("ix_tdp_doc_role", "document_id", "grantee_role", "grantee_user_id"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    document_id: Mapped[int] = mapped_column(Integer, ForeignKey("transaction_documents.id", ondelete="CASCADE"))
    transaction_id: Mapped[int] = mapped_column(Integer, ForeignKey("property_transactions.id", ondelete="CASCADE"))
    grantee_user_id: Mapped[Optional[int]] = mapped_column(Integer, ForeignKey("users.id", ondelete="CASCADE"), nullable=True)
    grantee_role: Mapped[str] = mapped_column(String(32))
    can_view: Mapped[bool] = mapped_column(Boolean, default=True)
    can_download: Mapped[bool] = mapped_column(Boolean, default=True)
    granted_by_user_id: Mapped[int] = mapped_column(Integer, ForeignKey("users.id", ondelete="CASCADE"))
    revoked_at: Mapped[Optional[datetime]] = mapped_column(DateTime, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utc_now)


class TransactionDocumentAcknowledgement(Base):
    __tablename__ = "transaction_document_acknowledgements"
    __table_args__ = (UniqueConstraint("document_id", "user_id", name="uq_tda_doc_user"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    document_id: Mapped[int] = mapped_column(Integer, ForeignKey("transaction_documents.id", ondelete="CASCADE"))
    transaction_id: Mapped[int] = mapped_column(Integer, ForeignKey("property_transactions.id", ondelete="CASCADE"))
    user_id: Mapped[int] = mapped_column(Integer, ForeignKey("users.id", ondelete="CASCADE"))
    acknowledged_at: Mapped[datetime] = mapped_column(DateTime, default=utc_now)
    notes: Mapped[Optional[str]] = mapped_column(String(500), nullable=True)


class TransactionAgreement(Base):
    __tablename__ = "transaction_agreements"
    __table_args__ = (Index("ix_tagr_tx_status", "transaction_id", "status"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    transaction_id: Mapped[int] = mapped_column(Integer, ForeignKey("property_transactions.id", ondelete="CASCADE"))
    agreement_type: Mapped[str] = mapped_column(String(40))
    version_number: Mapped[int] = mapped_column(Integer, default=1)
    status: Mapped[str] = mapped_column(String(40), default="DRAFT")
    title: Mapped[str] = mapped_column(String(200))
    terms_summary: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    document_id: Mapped[Optional[int]] = mapped_column(Integer, ForeignKey("transaction_documents.id", ondelete="SET NULL"), nullable=True)
    effective_date: Mapped[Optional[date]] = mapped_column(Date, nullable=True)
    expiration_date: Mapped[Optional[date]] = mapped_column(Date, nullable=True)
    owner_approved_at: Mapped[Optional[datetime]] = mapped_column(DateTime, nullable=True)
    buyer_acknowledged_at: Mapped[Optional[datetime]] = mapped_column(DateTime, nullable=True)
    signed_at: Mapped[Optional[datetime]] = mapped_column(DateTime, nullable=True)
    signature_provider_ref: Mapped[Optional[str]] = mapped_column(String(160), nullable=True)
    created_by_user_id: Mapped[int] = mapped_column(Integer, ForeignKey("users.id", ondelete="CASCADE"))
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utc_now)
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=utc_now, onupdate=utc_now)


class TransactionApproval(Base):
    __tablename__ = "transaction_approvals"
    __table_args__ = (Index("ix_tapp_tx_status", "transaction_id", "status"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    transaction_id: Mapped[int] = mapped_column(Integer, ForeignKey("property_transactions.id", ondelete="CASCADE"))
    approval_type: Mapped[str] = mapped_column(String(60))
    entity_type: Mapped[Optional[str]] = mapped_column(String(40), nullable=True)
    entity_id: Mapped[Optional[int]] = mapped_column(Integer, nullable=True)
    required_role: Mapped[str] = mapped_column(String(32))
    status: Mapped[str] = mapped_column(String(32), default="pending")
    decided_by_user_id: Mapped[Optional[int]] = mapped_column(Integer, ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    decision_notes: Mapped[Optional[str]] = mapped_column(String(500), nullable=True)
    decided_at: Mapped[Optional[datetime]] = mapped_column(DateTime, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utc_now)


class OwnerUpiConfiguration(Base):
    __tablename__ = "owner_upi_configurations"
    __table_args__ = (Index("ix_upi_owner_prop", "owner_id", "property_id", "is_active"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    owner_id: Mapped[int] = mapped_column(Integer, ForeignKey("users.id", ondelete="CASCADE"))
    property_id: Mapped[Optional[int]] = mapped_column(Integer, ForeignKey("properties.id", ondelete="CASCADE"), nullable=True)
    upi_vpa: Mapped[str] = mapped_column(String(120))
    payee_display_name: Mapped[str] = mapped_column(String(120))
    static_qr_storage_key: Mapped[Optional[str]] = mapped_column(String(300), nullable=True)
    payment_instructions: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    is_active: Mapped[bool] = mapped_column(Boolean, default=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utc_now)
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=utc_now, onupdate=utc_now)


class TransactionPaymentSchedule(Base):
    __tablename__ = "transaction_payment_schedules"
    __table_args__ = (Index("ix_tps_tx_due", "transaction_id", "due_date", "status"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    transaction_id: Mapped[int] = mapped_column(Integer, ForeignKey("property_transactions.id", ondelete="CASCADE"))
    property_id: Mapped[int] = mapped_column(Integer, ForeignKey("properties.id", ondelete="CASCADE"))
    transaction_type: Mapped[str] = mapped_column(String(16))
    schedule_type: Mapped[str] = mapped_column(String(40))
    title: Mapped[str] = mapped_column(String(200))
    expected_amount: Mapped[float] = mapped_column(Numeric(14, 2))
    currency: Mapped[str] = mapped_column(String(10), default="INR")
    due_date: Mapped[date] = mapped_column(Date)
    sequence_order: Mapped[int] = mapped_column(Integer, default=1)
    status: Mapped[str] = mapped_column(String(32), default="NOT_DUE")
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utc_now)
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=utc_now, onupdate=utc_now)


class TransactionPayment(Base):
    __tablename__ = "transaction_payments"
    __table_args__ = (Index("ix_tpay_tx_status_due", "transaction_id", "status", "due_date"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    transaction_id: Mapped[int] = mapped_column(Integer, ForeignKey("property_transactions.id", ondelete="CASCADE"))
    schedule_id: Mapped[Optional[int]] = mapped_column(Integer, ForeignKey("transaction_payment_schedules.id", ondelete="SET NULL"), nullable=True)
    property_id: Mapped[int] = mapped_column(Integer, ForeignKey("properties.id", ondelete="CASCADE"))
    payer_user_id: Mapped[int] = mapped_column(Integer, ForeignKey("users.id", ondelete="CASCADE"))
    payee_user_id: Mapped[int] = mapped_column(Integer, ForeignKey("users.id", ondelete="CASCADE"))
    expected_amount: Mapped[float] = mapped_column(Numeric(14, 2))
    amount_received: Mapped[float] = mapped_column(Numeric(14, 2), default=0.0)
    outstanding_amount: Mapped[float] = mapped_column(Numeric(14, 2))
    currency: Mapped[str] = mapped_column(String(10), default="INR")
    payment_purpose: Mapped[str] = mapped_column(String(80))
    due_date: Mapped[date] = mapped_column(Date)
    upi_vpa: Mapped[Optional[str]] = mapped_column(String(120), nullable=True)
    upi_reference: Mapped[Optional[str]] = mapped_column(String(80), unique=True, nullable=True)
    upi_uri: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    utr_number: Mapped[Optional[str]] = mapped_column(String(80), nullable=True)
    payment_date: Mapped[Optional[datetime]] = mapped_column(DateTime, nullable=True)
    confirmed_by_user_id: Mapped[Optional[int]] = mapped_column(Integer, ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    confirmed_at: Mapped[Optional[datetime]] = mapped_column(DateTime, nullable=True)
    status: Mapped[str] = mapped_column(String(32), default="NOT_DUE")
    idempotency_key: Mapped[str] = mapped_column(String(160), unique=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utc_now)
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=utc_now, onupdate=utc_now)


class TransactionPaymentReminder(Base):
    __tablename__ = "transaction_payment_reminders"
    __table_args__ = (Index("ix_tpr_due_status", "delivery_status", "scheduled_at"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    payment_id: Mapped[int] = mapped_column(Integer, ForeignKey("transaction_payments.id", ondelete="CASCADE"))
    transaction_id: Mapped[int] = mapped_column(Integer, ForeignKey("property_transactions.id", ondelete="CASCADE"))
    recipient_user_id: Mapped[int] = mapped_column(Integer, ForeignKey("users.id", ondelete="CASCADE"))
    channel: Mapped[str] = mapped_column(String(24), default="in_app")
    reminder_kind: Mapped[str] = mapped_column(String(32), default="BEFORE_DUE")
    scheduled_at: Mapped[datetime] = mapped_column(DateTime)
    delivery_status: Mapped[str] = mapped_column(String(24), default="pending")
    attempt_count: Mapped[int] = mapped_column(Integer, default=0)
    max_attempts: Mapped[int] = mapped_column(Integer, default=3)
    last_attempted_at: Mapped[Optional[datetime]] = mapped_column(DateTime, nullable=True)
    next_retry_at: Mapped[Optional[datetime]] = mapped_column(DateTime, nullable=True)
    delivered_at: Mapped[Optional[datetime]] = mapped_column(DateTime, nullable=True)
    failure_reason: Mapped[Optional[str]] = mapped_column(String(500), nullable=True)
    idempotency_key: Mapped[str] = mapped_column(String(180), unique=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utc_now)
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=utc_now, onupdate=utc_now)


class TransactionPaymentAuditLog(Base):
    __tablename__ = "transaction_payment_audit_logs"
    __table_args__ = (Index("ix_tpal_pay", "payment_id", "created_at"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    payment_id: Mapped[int] = mapped_column(Integer, ForeignKey("transaction_payments.id", ondelete="CASCADE"))
    transaction_id: Mapped[int] = mapped_column(Integer, ForeignKey("property_transactions.id", ondelete="CASCADE"))
    action: Mapped[str] = mapped_column(String(60))
    actor_user_id: Mapped[int] = mapped_column(Integer, ForeignKey("users.id", ondelete="CASCADE"))
    actor_role: Mapped[str] = mapped_column(String(32))
    amount_delta: Mapped[Optional[float]] = mapped_column(Numeric(14, 2), nullable=True)
    utr_number: Mapped[Optional[str]] = mapped_column(String(80), nullable=True)
    previous_status: Mapped[Optional[str]] = mapped_column(String(32), nullable=True)
    new_status: Mapped[str] = mapped_column(String(32))
    notes: Mapped[Optional[str]] = mapped_column(String(500), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utc_now)


class TransactionRegistrationMilestone(Base):
    __tablename__ = "transaction_registration_milestones"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    transaction_id: Mapped[int] = mapped_column(Integer, ForeignKey("property_transactions.id", ondelete="CASCADE"), unique=True)
    property_id: Mapped[int] = mapped_column(Integer, ForeignKey("properties.id", ondelete="CASCADE"))
    milestone_status: Mapped[str] = mapped_column(String(60), default="NOT_STARTED")
    appointment_at: Mapped[Optional[datetime]] = mapped_column(DateTime, nullable=True)
    evidence_document_id: Mapped[Optional[int]] = mapped_column(Integer, ForeignKey("transaction_documents.id", ondelete="SET NULL"), nullable=True)
    notes: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    confirmed_by_user_id: Mapped[Optional[int]] = mapped_column(Integer, ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    confirmed_at: Mapped[Optional[datetime]] = mapped_column(DateTime, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utc_now)
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=utc_now, onupdate=utc_now)


class TransactionActivityLog(Base):
    __tablename__ = "transaction_activity_logs"
    __table_args__ = (Index("ix_tal_tx_created", "transaction_id", "created_at"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    transaction_id: Mapped[int] = mapped_column(Integer, ForeignKey("property_transactions.id", ondelete="CASCADE"))
    actor_user_id: Mapped[Optional[int]] = mapped_column(Integer, ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    actor_role: Mapped[str] = mapped_column(String(32), default="system")
    action: Mapped[str] = mapped_column(String(80))
    stage: Mapped[Optional[str]] = mapped_column(String(60), nullable=True)
    summary: Mapped[str] = mapped_column(String(500))
    metadata_json: Mapped[Optional[dict[str, Any]]] = mapped_column(JSON, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utc_now)


class TransactionNotification(Base):
    __tablename__ = "transaction_notifications"
    __table_args__ = (Index("ix_tnotif_tx", "transaction_id", "event_key"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    transaction_id: Mapped[int] = mapped_column(Integer, ForeignKey("property_transactions.id", ondelete="CASCADE"))
    recipient_user_id: Mapped[int] = mapped_column(Integer, ForeignKey("users.id", ondelete="CASCADE"))
    event_key: Mapped[str] = mapped_column(String(80))
    channel: Mapped[str] = mapped_column(String(24), default="in_app")
    title: Mapped[str] = mapped_column(String(200))
    delivery_status: Mapped[str] = mapped_column(String(24), default="delivered")
    notification_id: Mapped[Optional[int]] = mapped_column(Integer, ForeignKey("notifications.id", ondelete="SET NULL"), nullable=True)
    error_message: Mapped[Optional[str]] = mapped_column(String(500), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utc_now)


class TransactionHandoverRecord(Base):
    __tablename__ = "transaction_handover_records"
    __table_args__ = (Index("ix_thr_mgr", "property_manager_id", "handover_status"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    transaction_id: Mapped[int] = mapped_column(Integer, ForeignKey("property_transactions.id", ondelete="CASCADE"), unique=True)
    property_id: Mapped[int] = mapped_column(Integer, ForeignKey("properties.id", ondelete="CASCADE"))
    owner_id: Mapped[int] = mapped_column(Integer, ForeignKey("users.id", ondelete="CASCADE"))
    buyer_tenant_user_id: Mapped[int] = mapped_column(Integer, ForeignKey("users.id", ondelete="CASCADE"))
    property_manager_id: Mapped[Optional[int]] = mapped_column(Integer, ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    occupancy_id: Mapped[Optional[int]] = mapped_column(Integer, ForeignKey("tenant_occupancies.id", ondelete="SET NULL"), nullable=True)
    onboarding_status: Mapped[str] = mapped_column(String(40), default="PENDING")
    occupancy_confirmed_at: Mapped[Optional[datetime]] = mapped_column(DateTime, nullable=True)
    handover_status: Mapped[str] = mapped_column(String(40), default="PENDING")
    handover_accepted_at: Mapped[Optional[datetime]] = mapped_column(DateTime, nullable=True)
    maintenance_activated: Mapped[bool] = mapped_column(Boolean, default=False)
    notes: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utc_now)
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=utc_now, onupdate=utc_now)
