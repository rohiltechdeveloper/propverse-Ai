"""Broker Event Definitions, Registry, Sanitization, and Transactional Outbox Dispatcher."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
import logging
import re
from threading import RLock
from typing import Any, Callable, Dict, List, Literal, Mapping, Optional, Tuple

from pydantic import BaseModel, ConfigDict, Field, model_validator
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.models import User
from app.owner_manager_models import BrokerAutomationEvent, utc_now
from app.services.broker_auth import (
    BrokerAuthorizationError,
    resolve_verified_broker_for_event,
    resolve_verified_marketplace_event_target,
)

logger = logging.getLogger(__name__)

BrokerEventType = Literal[
    "broker_assignment.activated",
    "enquiry.created",
    "lead.qualified",
    "client.requirements.updated",
    "viewing.requested",
    "offer.submitted",
    "offer.updated",
    "offer.analysis.requested",
    "offer.analysis.completed",
    "offer.comparison.requested",
    "offer.comparison.completed",
    "offer.decision.accepted",
    "offer.decision.rejected",
    "transaction.created",
    "transaction.confirmation.requested",
    "transaction.confirmed",
    "transaction.document.shared",
    "transaction.document.acknowledged",
    "transaction.agreement.updated",
    "transaction.approval.required",
    "transaction.approval.completed",
    "transaction.payment.schedule.created",
    "transaction.payment.due",
    "transaction.payment.overdue",
    "transaction.payment.partially_paid",
    "transaction.payment.confirmed",
    "transaction.payment.cancelled",
    "transaction.registration.updated",
    "transaction.handover.required",
    "transaction.handover.completed",
    "transaction.closed",
    "lead.followup.due",
    "legal_verification.updated",
    "property_listing.updated",
]

SUPPORTED_BROKER_EVENT_TYPES: frozenset[str] = frozenset(
    {
        "broker_assignment.activated",
        "enquiry.created",
        "lead.qualified",
        "client.requirements.updated",
        "viewing.requested",
        "offer.submitted",
        "offer.updated",
        "offer.analysis.requested",
        "offer.analysis.completed",
        "offer.comparison.requested",
        "offer.comparison.completed",
        "offer.decision.accepted",
        "offer.decision.rejected",
        "transaction.created",
        "transaction.confirmation.requested",
        "transaction.confirmed",
        "transaction.document.shared",
        "transaction.document.acknowledged",
        "transaction.agreement.updated",
        "transaction.approval.required",
        "transaction.approval.completed",
        "transaction.payment.schedule.created",
        "transaction.payment.due",
        "transaction.payment.overdue",
        "transaction.payment.partially_paid",
        "transaction.payment.confirmed",
        "transaction.payment.cancelled",
        "transaction.registration.updated",
        "transaction.handover.required",
        "transaction.handover.completed",
        "transaction.closed",
        "lead.followup.due",
        "legal_verification.updated",
        "property_listing.updated",
    }
)

_REQUIRED_ENTITY_BY_EVENT: dict[str, tuple[str, ...]] = {
    "broker_assignment.activated": ("property_id", "assignment_id"),
    "enquiry.created": ("enquiry_id",),
    "lead.qualified": ("property_id",),
    "client.requirements.updated": ("property_id",),
    "viewing.requested": ("property_id",),
    "offer.submitted": ("offer_id",),
    "offer.updated": ("offer_id",),
    "offer.analysis.requested": ("offer_id",),
    "offer.analysis.completed": ("offer_id",),
    "offer.comparison.requested": ("property_id",),
    "offer.comparison.completed": ("property_id",),
    "offer.decision.accepted": ("offer_id",),
    "offer.decision.rejected": ("offer_id",),
    "transaction.created": ("property_id",),
    "transaction.confirmation.requested": ("property_id",),
    "transaction.confirmed": (),
    "transaction.document.shared": ("property_id",),
    "transaction.document.acknowledged": ("property_id",),
    "transaction.agreement.updated": ("property_id",),
    "transaction.approval.required": ("property_id",),
    "transaction.approval.completed": ("property_id",),
    "transaction.payment.schedule.created": ("property_id",),
    "transaction.payment.due": ("property_id",),
    "transaction.payment.overdue": ("property_id",),
    "transaction.payment.partially_paid": ("property_id",),
    "transaction.payment.confirmed": ("property_id",),
    "transaction.payment.cancelled": ("property_id",),
    "transaction.registration.updated": ("property_id",),
    "transaction.handover.required": ("property_id",),
    "transaction.handover.completed": ("property_id",),
    "transaction.closed": ("property_id",),
    "lead.followup.due": ("property_id",),
    "legal_verification.updated": ("property_id",),
    "property_listing.updated": ("property_id",),
}

_FORBIDDEN_PAYLOAD_KEYS = frozenset(
    {
        "password",
        "password_hash",
        "jwt",
        "token",
        "access_token",
        "refresh_token",
        "secret",
        "api_key",
        "groq_api_key",
    }
)

_SENSITIVE_TEXT_RE = re.compile(r"(?i)(gsk_[A-Za-z0-9]{10,}|bearer\s+[A-Za-z0-9\-_.]{10,})")


def sanitize_broker_error_message(raw: Any, *, max_len: int = 400) -> str:
    """Strip secrets/tokens/newlines from stored or returned automation error strings."""
    msg = _SENSITIVE_TEXT_RE.sub("[REDACTED_SECRET]", str(raw or ""))
    msg = " ".join(msg.split()).strip()
    return msg[:max_len]


def sanitize_event_payload(raw: Mapping[str, Any]) -> dict[str, Any]:
    """Strip sensitive credential keys while validating JSON-safe payload values."""
    clean: dict[str, Any] = {}
    for k, v in raw.items():
        key = str(k).strip()
        if not key or key.lower() in _FORBIDDEN_PAYLOAD_KEYS:
            continue
        if isinstance(v, Mapping):
            clean[key] = sanitize_event_payload(v)
        elif isinstance(v, (bytes, bytearray)):
            raise ValueError(f"Binary payload is not allowed in event payload key '{key}'.")
        elif isinstance(v, datetime):
            clean[key] = v.isoformat()
        elif isinstance(v, list):
            clean[key] = [
                sanitize_event_payload(x) if isinstance(x, Mapping) else x
                for x in v
                if not isinstance(x, (bytes, bytearray))
            ]
        else:
            clean[key] = v
    return clean


class BrokerEventCreateIn(BaseModel):
    """Strict schema validating incoming broker automation event payloads."""

    model_config = ConfigDict(str_strip_whitespace=True, extra="forbid")

    event_type: BrokerEventType
    idempotency_key: str = Field(..., min_length=3, max_length=160)
    property_id: Optional[int] = Field(default=None, ge=1)
    broker_id: Optional[int] = Field(default=None, ge=1)
    assignment_id: Optional[int] = Field(default=None, ge=1)
    listing_id: Optional[int] = Field(default=None, ge=1)
    enquiry_id: Optional[int] = Field(default=None, ge=1)
    offer_id: Optional[int] = Field(default=None, ge=1)
    deal_id: Optional[int] = Field(default=None, ge=1)
    source: str = Field(default="api", min_length=1, max_length=80)
    max_attempts: int = Field(default=5, ge=1, le=20)
    next_attempt_at: Optional[datetime] = None
    payload: dict[str, Any] = Field(default_factory=dict)

    @model_validator(mode="after")
    def _validate_event_requirements(self) -> "BrokerEventCreateIn":
        req_fields = _REQUIRED_ENTITY_BY_EVENT.get(self.event_type, ())
        for fname in req_fields:
            if getattr(self, fname, None) is None and self.payload.get(fname) is None:
                raise ValueError(
                    f"Event '{self.event_type}' requires '{fname}' on the event or payload."
                )
        if self.event_type == "transaction.confirmed":
            has_deal = self.deal_id is not None or self.payload.get("deal_id") is not None
            has_prop = self.property_id is not None or self.payload.get("property_id") is not None
            if not (has_deal or has_prop):
                raise ValueError(
                    "Event 'transaction.confirmed' requires 'deal_id' or 'property_id' on the event or payload."
                )
        self.payload = sanitize_event_payload(self.payload)
        return self


@dataclass(frozen=True)
class BrokerHandlerResult:
    """Optional structured return value from registered event handlers."""

    status: str = "completed"
    metadata: dict[str, Any] = None  # type: ignore[assignment]


BrokerEventHandlerFn = Callable[[Session, BrokerAutomationEvent], Any]


@dataclass(frozen=True)
class RegisteredBrokerHandler:
    event_type: str  # canonical BrokerEventType or "*"
    handler_name: str
    handler_fn: BrokerEventHandlerFn


class BrokerEventHandlerRegistry:
    """Thread-safe registry mapping Broker event types to automation handlers."""

    def __init__(self) -> None:
        self._lock = RLock()
        self._handlers: dict[str, list[RegisteredBrokerHandler]] = {}

    def register(
        self,
        event_type: str,
        handler_name: str,
        handler_fn: BrokerEventHandlerFn,
        *,
        replace: bool = False,
    ) -> None:
        if event_type != "*" and event_type not in SUPPORTED_BROKER_EVENT_TYPES:
            raise ValueError(f"Unsupported broker event_type '{event_type}'.")
        clean_name = handler_name.strip()
        if not clean_name or len(clean_name) > 120:
            raise ValueError("Invalid handler_name.")
        if not callable(handler_fn):
            raise ValueError("handler_fn must be callable.")

        with self._lock:
            bucket = self._handlers.setdefault(event_type, [])
            existing_idx = next(
                (i for i, h in enumerate(bucket) if h.handler_name == clean_name),
                None,
            )
            spec = RegisteredBrokerHandler(
                event_type=event_type,
                handler_name=clean_name,
                handler_fn=handler_fn,
            )
            if existing_idx is not None:
                if not replace:
                    raise ValueError(
                        f"Handler '{clean_name}' already registered for '{event_type}'."
                    )
                bucket[existing_idx] = spec
            else:
                bucket.append(spec)

    def get_handlers(self, event_type: str) -> list[RegisteredBrokerHandler]:
        with self._lock:
            specific = list(self._handlers.get(event_type, ()))
            wildcard = list(self._handlers.get("*", ()))
        seen: set[str] = set()
        ordered: list[RegisteredBrokerHandler] = []
        for h in specific + wildcard:
            if h.handler_name not in seen:
                seen.add(h.handler_name)
                ordered.append(h)
        return ordered

    def list_registered_names(self) -> dict[str, list[str]]:
        with self._lock:
            return {k: [h.handler_name for h in v] for k, v in self._handlers.items()}

    def clear(self) -> None:
        with self._lock:
            self._handlers.clear()


def default_foundation_audit_handler(
    db: Session,
    event: BrokerAutomationEvent,
) -> dict[str, Any]:
    """Phase 1 baseline handler recording validated event dispatch until agent handlers attach."""
    return {
        "mode": "foundation_noop_audit",
        "event_type": event.event_type,
        "property_id": event.property_id,
        "broker_id": event.broker_id,
        "owner_id": event.owner_id,
        "handler_role": event.handler_role,
    }


broker_handler_registry = BrokerEventHandlerRegistry()
broker_handler_registry.register(
    "*",
    "foundation.audit_dispatch",
    default_foundation_audit_handler,
)


@dataclass(frozen=True)
class BrokerEventDispatchResult:
    event: BrokerAutomationEvent
    duplicate: bool


class BrokerEventDispatcher:
    """Validates, authorizes, and durably persists broker events in `broker_automation_events`."""

    @staticmethod
    def dispatch(
        db: Session,
        event_in: BrokerEventCreateIn | Mapping[str, Any],
        *,
        actor_user: Optional[User] = None,
        commit: bool = True,
    ) -> BrokerEventDispatchResult:
        validated = (
            event_in
            if isinstance(event_in, BrokerEventCreateIn)
            else BrokerEventCreateIn.model_validate(event_in)
        )

        # Idempotent fast path before lock/insert
        existing = (
            db.query(BrokerAutomationEvent)
            .filter(BrokerAutomationEvent.idempotency_key == validated.idempotency_key)
            .first()
        )
        if existing is not None:
            if (
                actor_user is not None
                and actor_user.role.value == "broker"
                and existing.broker_id is not None
                and existing.broker_id != actor_user.id
            ):
                raise BrokerAuthorizationError("Idempotency key belongs to another broker.")
            if (
                actor_user is not None
                and actor_user.role.value == "owner"
                and existing.owner_id is not None
                and existing.owner_id != actor_user.id
            ):
                raise BrokerAuthorizationError("Idempotency key belongs to another owner.")
            return BrokerEventDispatchResult(event=existing, duplicate=True)

        p = validated.payload
        assignment_id = validated.assignment_id or p.get("assignment_id")
        listing_id = validated.listing_id or p.get("listing_id")
        enquiry_id = validated.enquiry_id or p.get("enquiry_id")
        offer_id = validated.offer_id or p.get("offer_id")
        deal_id = validated.deal_id or p.get("deal_id")
        prop_id = validated.property_id or p.get("property_id")
        claimed_broker_id = validated.broker_id or p.get("broker_id")

        resolved_prop_id, resolved_handler_role, resolved_broker_id, resolved_owner_id = (
            resolve_verified_marketplace_event_target(
                db,
                event_type=validated.event_type,
                property_id=int(prop_id) if prop_id is not None else None,
                listing_id=int(listing_id) if listing_id is not None else None,
                enquiry_id=int(enquiry_id) if enquiry_id is not None else None,
                offer_id=int(offer_id) if offer_id is not None else None,
                deal_id=int(deal_id) if deal_id is not None else None,
                assignment_id=int(assignment_id) if assignment_id is not None else None,
                claimed_broker_id=int(claimed_broker_id) if claimed_broker_id is not None else None,
                authenticated_user=actor_user,
            )
        )

        # Overwrite any untrusted role / broker_id / owner_id / property_id inside stored payload
        stored_payload = dict(validated.payload)
        stored_payload["handler_role"] = resolved_handler_role
        if resolved_prop_id is not None:
            stored_payload["property_id"] = resolved_prop_id
        if resolved_owner_id is not None:
            stored_payload["owner_id"] = resolved_owner_id
        if resolved_broker_id is not None:
            stored_payload["broker_id"] = resolved_broker_id
        else:
            stored_payload.pop("broker_id", None)

        row = BrokerAutomationEvent(
            event_type=validated.event_type,
            idempotency_key=validated.idempotency_key,
            property_id=resolved_prop_id,
            broker_id=resolved_broker_id,
            owner_id=resolved_owner_id,
            handler_role=resolved_handler_role,
            listing_id=int(listing_id) if listing_id is not None else None,
            enquiry_id=int(enquiry_id) if enquiry_id is not None else None,
            offer_id=int(offer_id) if offer_id is not None else None,
            deal_id=int(deal_id) if deal_id is not None else None,
            actor_user_id=actor_user.id if actor_user is not None else None,
            source=validated.source,
            payload_json=stored_payload,
            status="pending",
            attempts=0,
            max_attempts=validated.max_attempts,
            next_attempt_at=validated.next_attempt_at or utc_now(),
        )
        db.add(row)
        try:
            if commit:
                db.commit()
                db.refresh(row)
            else:
                db.flush()
            return BrokerEventDispatchResult(event=row, duplicate=False)
        except IntegrityError:
            db.rollback()
            concurrent = (
                db.query(BrokerAutomationEvent)
                .filter(BrokerAutomationEvent.idempotency_key == validated.idempotency_key)
                .first()
            )
            if concurrent is not None:
                return BrokerEventDispatchResult(event=concurrent, duplicate=True)
            raise
