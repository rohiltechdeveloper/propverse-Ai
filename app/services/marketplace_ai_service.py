"""Unified Owner + Broker Marketplace AI Service (Lead, Listing + Matching, Property Trust).

Bridges the FastAPI backend cleanly to the existing Python AI Engine over authenticated HTTP
(`AIEngineClient` -> `Propverse AI/ai_http_server.py`), persists grounded outputs to
`marketplace_ai_insights`, enforces strict Owner vs active-Broker authority and client isolation,
and guarantees PII redaction before sending any prompt/context outside the backend.
"""

from __future__ import annotations

import logging
import re
from typing import Any, Callable, Optional

from fastapi import HTTPException
from sqlalchemy.orm import Session

from app.models import Property
from app.owner_manager_models import (
    BrokerAssignment,
    BrokerAutomationEvent,
    MarketplaceAIInsight,
    PropertyDetailMeta,
    PropertyEnquiry,
    PropertyListing,
    PropertyVerificationRun,
    utc_now,
)
from app.services.ai_engine_client import (
    AIEngineClient,
    AIEngineClientError,
    AIEngineResponseError,
    AIEngineTimeoutError,
)
from app.services.broker_events import broker_handler_registry, sanitize_broker_error_message
from app.services.marketplace_actor import MarketplaceHandlerContext, resolve_marketplace_handler

logger = logging.getLogger(__name__)

_EMAIL_RE = re.compile(r"[A-Za-z0-9._%+\-]+@[A-Za-z0-9.\-]+\.[A-Za-z]{2,}")
_PHONE_RE = re.compile(r"(?<!\d)(?:\+?\d[\d\s\-().]{7,18}\d)(?!\d)")
_EMIRATES_ID_RE = re.compile(r"\b784[-\s]?\d{4}[-\s]?\d{7}[-\s]?\d\b")

_ai_client_factory: Optional[Callable[[], AIEngineClient]] = None


def set_marketplace_ai_client_factory(
    factory: Optional[Callable[[], AIEngineClient]],
) -> None:
    """Allow tests or startup hooks to inject a custom `AIEngineClient` factory."""
    global _ai_client_factory
    _ai_client_factory = factory


def _get_ai_client(ai_client: Optional[AIEngineClient]) -> AIEngineClient:
    if ai_client is not None:
        return ai_client
    if _ai_client_factory is not None:
        return _ai_client_factory()
    return AIEngineClient()


def _redact_pii_text(value: Optional[str], *, max_len: int = 3800) -> Optional[str]:
    if not value:
        return value
    cleaned = _EMIRATES_ID_RE.sub("[REDACTED_ID]", value)
    cleaned = _EMAIL_RE.sub("[REDACTED_EMAIL]", cleaned)
    cleaned = _PHONE_RE.sub("[REDACTED_PHONE]", cleaned)
    return cleaned.strip()[:max_len]


def _normalize_listing_purpose(raw: Optional[str], prop: Optional[Property]) -> str:
    low = (raw or "").strip().lower()
    if low in {"sale", "buy", "sell"}:
        return "SALE"
    if low in {"rent", "rental", "lease"}:
        return "RENT"
    if low == "both":
        if prop is not None and prop.sale_price and float(prop.sale_price) > 0:
            return "SALE"
        return "RENT"
    if prop is not None and (prop.listing_type or "").strip().lower() in {"sale", "buy"}:
        return "SALE"
    return "RENT"


def _upsert_insight(
    db: Session,
    *,
    idempotency_key: str,
    property_id: int,
    insight_type: str,
    ctx: MarketplaceHandlerContext,
    status: str,
    summary_text: Optional[str],
    result_json: dict[str, Any],
    listing_id: Optional[int] = None,
    enquiry_id: Optional[int] = None,
    verification_run_id: Optional[str] = None,
    commit: bool = True,
) -> MarketplaceAIInsight:
    clean_key = idempotency_key[:180]
    row = (
        db.query(MarketplaceAIInsight)
        .filter(MarketplaceAIInsight.idempotency_key == clean_key)
        .first()
    )
    now = utc_now()
    if row is None:
        row = MarketplaceAIInsight(
            property_id=property_id,
            listing_id=listing_id,
            enquiry_id=enquiry_id,
            verification_run_id=verification_run_id,
            owner_id=ctx.owner_id,
            broker_id=ctx.broker_id,
            handler_role=ctx.handler_role,
            insight_type=insight_type,
            status=status,
            summary_text=summary_text,
            result_json=result_json,
            idempotency_key=clean_key,
        )
        db.add(row)
    else:
        row.listing_id = listing_id
        row.enquiry_id = enquiry_id
        row.verification_run_id = verification_run_id
        row.owner_id = ctx.owner_id
        row.broker_id = ctx.broker_id
        row.handler_role = ctx.handler_role
        row.status = status
        row.summary_text = summary_text
        row.result_json = result_json
        row.updated_at = now

    if commit:
        db.commit()
        db.refresh(row)
    else:
        db.flush()
    return row


def serialize_ai_insight(row: MarketplaceAIInsight) -> dict[str, Any]:
    return {
        "id": row.id,
        "property_id": row.property_id,
        "listing_id": row.listing_id,
        "enquiry_id": row.enquiry_id,
        "verification_run_id": row.verification_run_id,
        "owner_id": row.owner_id,
        "broker_id": row.broker_id,
        "handler_role": row.handler_role,
        "insight_type": row.insight_type,
        "status": row.status,
        "summary_text": row.summary_text,
        "result": row.result_json or {},
        "created_at": row.created_at.isoformat() if row.created_at else None,
        "updated_at": row.updated_at.isoformat() if row.updated_at else None,
    }


def _raise_http_for_ai_error(exc: Exception) -> None:
    msg = sanitize_broker_error_message(str(exc))
    if isinstance(exc, AIEngineTimeoutError):
        raise HTTPException(504, f"AI Engine timed out: {msg}") from exc
    if isinstance(exc, AIEngineResponseError):
        code = 422 if exc.status_code == 422 else 502
        raise HTTPException(code, f"AI Engine returned an error: {msg}") from exc
    raise HTTPException(503, f"AI Engine unavailable: {msg}") from exc


# ---------------------------------------------------------------------------
# 1. Lead Intelligence Integration (Shared Broker & Direct-Owner Mode)
# ---------------------------------------------------------------------------

def evaluate_enquiry_lead_intelligence(
    db: Session,
    *,
    enquiry_id: int,
    ai_client: Optional[AIEngineClient] = None,
    use_mock: bool = False,
    raise_on_ai_error: bool = True,
    commit: bool = True,
) -> MarketplaceAIInsight:
    """Invoke AI Engine Lead Intelligence on an enquiry using authoritative DB handler context."""
    enq = db.get(PropertyEnquiry, enquiry_id)
    if enq is None:
        raise HTTPException(404, "Enquiry not found.")

    ctx = resolve_marketplace_handler(db, enq.property_id)
    prop = db.get(Property, enq.property_id)
    listing = db.get(PropertyListing, enq.listing_id) if enq.listing_id else None

    clean_msg = _redact_pii_text(enq.message) or "Property enquiry"
    stated_intent: Optional[str] = None
    if listing is not None:
        lp = (listing.purpose or "").strip().lower()
        if lp in {"sale", "buy"}:
            stated_intent = "BUY"
        elif lp in {"rent", "rental", "lease"}:
            stated_intent = "RENT"

    payload: dict[str, Any] = {
        "enquiry_id": enq.id,
        "property_id": enq.property_id,
        "enquiry_message": clean_msg,
        "client_contact_reference": f"client-user-{enq.user_id}",
        "stated_intent": stated_intent,
        "budget_currency": (listing.currency if listing else (prop.currency if prop else "AED")) or "AED",
        "preferred_location": prop.area if prop else None,
        "property_type": prop.property_type if prop else None,
        "bedrooms": int(prop.bedrooms) if prop and prop.bedrooms is not None else None,
        "source_channel": enq.enquiry_type or "marketplace",
        "property_availability_verified": bool(listing is not None and listing.status == "active"),
        "use_mock": use_mock,
    }
    payload = {k: v for k, v in payload.items() if v is not None}

    idem_key = f"mai:lead:{enq.id}:{ctx.handler_role}:{ctx.handler_user_id}"
    client = _get_ai_client(ai_client)

    try:
        ai_res = client.post_task("/api/broker-agents/lead-intelligence", payload, idempotent=True)
        assert isinstance(ai_res, dict)
        summary = (
            f"Priority={ai_res.get('priority', 'UNKNOWN')} | "
            f"Intent={ai_res.get('intent', 'UNKNOWN')} | "
            f"Classification={ai_res.get('classification', 'general_property_enquiry')}"
        )
        return _upsert_insight(
            db,
            idempotency_key=idem_key,
            property_id=enq.property_id,
            listing_id=enq.listing_id,
            enquiry_id=enq.id,
            insight_type="lead_intelligence",
            ctx=ctx,
            status=str(ai_res.get("processing_status") or "completed"),
            summary_text=summary,
            result_json={
                **ai_res,
                "handler_role": ctx.handler_role,
                "handled_by_user_id": ctx.handler_user_id,
            },
            commit=commit,
        )
    except Exception as exc:
        err = sanitize_broker_error_message(str(exc))
        insight = _upsert_insight(
            db,
            idempotency_key=idem_key,
            property_id=enq.property_id,
            listing_id=enq.listing_id,
            enquiry_id=enq.id,
            insight_type="lead_intelligence",
            ctx=ctx,
            status="ai_unavailable",
            summary_text=f"Lead AI unavailable: {err}",
            result_json={
                "enquiry_id": enq.id,
                "property_id": enq.property_id,
                "handler_role": ctx.handler_role,
                "processing_status": "failed",
                "error": err,
            },
            commit=commit,
        )
        if raise_on_ai_error:
            _raise_http_for_ai_error(exc)
        return insight


# ---------------------------------------------------------------------------
# 2. Listing Intelligence + Buyer Matching (Owner vs Broker Client Isolation)
# ---------------------------------------------------------------------------

def _collect_isolated_matching_clients(
    db: Session,
    *,
    ctx: MarketplaceHandlerContext,
    listing: PropertyListing,
    purpose: str,
) -> list[dict[str, Any]]:
    """Collect active buyer/tenant enquiry profiles without cross-actor PII/client leakage."""
    q = db.query(PropertyEnquiry).filter(PropertyEnquiry.status != "closed")
    if ctx.handler_role == "broker":
        q = q.filter(PropertyEnquiry.broker_id == ctx.broker_id)
    else:
        # Owner-handled listings match only direct owner enquiries (never another broker's private pool)
        q = q.filter(
            PropertyEnquiry.owner_id == ctx.owner_id,
            PropertyEnquiry.broker_id.is_(None),
        )

    rows = q.order_by(PropertyEnquiry.created_at.desc()).limit(25).all()
    clients: list[dict[str, Any]] = []
    seen_users: set[int] = set()
    intent = "BUY" if purpose == "SALE" else "RENT"

    for enq in rows:
        if enq.user_id in seen_users:
            continue
        seen_users.add(enq.user_id)
        enq_prop = db.get(Property, enq.property_id)
        clients.append(
            {
                "client_reference": f"client-user-{enq.user_id}",
                "enquiry_id": enq.id,
                "assigned_broker_id": enq.broker_id if ctx.handler_role == "broker" else None,
                "broker_assignment_active": True,
                "intent": intent,
                "currency": (listing.currency or "AED").upper(),
                "preferred_location": enq_prop.area if enq_prop else None,
                "property_type": enq_prop.property_type if enq_prop else None,
                "bedrooms": int(enq_prop.bedrooms) if enq_prop and enq_prop.bedrooms is not None else None,
                "client_status": "active",
            }
        )
    return clients


def optimize_listing_intelligence(
    db: Session,
    *,
    listing_id: Optional[int] = None,
    property_id: Optional[int] = None,
    ai_client: Optional[AIEngineClient] = None,
    use_mock: bool = False,
    raise_on_ai_error: bool = True,
    commit: bool = True,
) -> MarketplaceAIInsight:
    """Run Listing Intelligence & Matching AI for an Owner- or Broker-handled listing."""
    listing: Optional[PropertyListing] = None
    if listing_id is not None:
        listing = db.get(PropertyListing, listing_id)
        if listing is None:
            raise HTTPException(404, "Property listing not found.")
        target_prop_id = listing.property_id
    elif property_id is not None:
        target_prop_id = property_id
        listing = (
            db.query(PropertyListing)
            .filter(PropertyListing.property_id == target_prop_id)
            .order_by(PropertyListing.id.desc())
            .first()
        )
        if listing is None:
            raise HTTPException(404, "No marketplace listing found for property.")
    else:
        raise HTTPException(422, "listing_id or property_id is required.")

    ctx = resolve_marketplace_handler(db, target_prop_id)
    prop = db.get(Property, target_prop_id)
    if prop is None:
        raise HTTPException(404, "Property not found.")
    detail = (
        db.query(PropertyDetailMeta)
        .filter(PropertyDetailMeta.property_id == target_prop_id)
        .first()
    )

    purpose = _normalize_listing_purpose(listing.purpose, prop)
    area_val = None
    if detail is not None and detail.total_area_sqft is not None and float(detail.total_area_sqft) > 0:
        area_val = float(detail.total_area_sqft)
    elif prop.area_sqft is not None and float(prop.area_sqft) > 0:
        area_val = float(prop.area_sqft)

    price_val = float(listing.asking_price or 0)
    amenities = list(prop.amenities_json or []) if isinstance(prop.amenities_json, list) else []

    prop_payload: dict[str, Any] = {
        "property_id": prop.id,
        "title": listing.title or prop.title,
        "purpose": purpose,
        "property_type": prop.property_type,
        "bedrooms": int(prop.bedrooms) if prop.bedrooms is not None else None,
        "bathrooms": int(prop.bathrooms) if prop.bathrooms is not None else None,
        "built_up_area": area_val,
        "area_unit": "sqft" if area_val is not None else None,
        "location": prop.area,
        "locality": (detail.master_community or detail.district) if detail else None,
        "amenities": [str(a) for a in amenities if str(a).strip()],
        "furnishing_status": prop.furnishing,
        "description": _redact_pii_text(listing.description),
        "is_available": prop.status.value == "available" if prop.status else True,
        "is_published": bool(prop.is_published) and listing.status == "active",
        "asking_price": price_val if purpose == "SALE" else None,
        "rental_amount": price_val if purpose == "RENT" else None,
        "currency": (listing.currency or prop.currency or "AED").upper(),
        "broker_id": ctx.broker_id if ctx.handler_role == "broker" else None,
        "active_assigned_broker_ids": [ctx.broker_id] if ctx.handler_role == "broker" and ctx.broker_id else None,
    }
    prop_payload = {k: v for k, v in prop_payload.items() if v is not None}

    clients = _collect_isolated_matching_clients(db, ctx=ctx, listing=listing, purpose=purpose)
    idem_key = f"mai:listing:{listing.id}:{ctx.handler_role}:{ctx.handler_user_id}"
    client = _get_ai_client(ai_client)

    try:
        ai_res = client.post_task(
            "/api/broker-agents/listing-intelligence",
            {"property_details": prop_payload, "clients": clients, "use_mock": use_mock},
            idempotent=True,
        )
        assert isinstance(ai_res, dict)
        summary = ai_res.get("concise_description") or f"Listing #{listing.id} analyzed."
        return _upsert_insight(
            db,
            idempotency_key=idem_key,
            property_id=prop.id,
            listing_id=listing.id,
            insight_type="listing_intelligence",
            ctx=ctx,
            status=str(ai_res.get("processing_status") or "completed"),
            summary_text=str(summary)[:1000],
            result_json={
                **ai_res,
                "handler_role": ctx.handler_role,
                "handled_by_user_id": ctx.handler_user_id,
                "candidate_client_count": len(clients),
            },
            commit=commit,
        )
    except Exception as exc:
        err = sanitize_broker_error_message(str(exc))
        insight = _upsert_insight(
            db,
            idempotency_key=idem_key,
            property_id=prop.id,
            listing_id=listing.id,
            insight_type="listing_intelligence",
            ctx=ctx,
            status="ai_unavailable",
            summary_text=f"Listing AI unavailable: {err}",
            result_json={
                "property_id": prop.id,
                "listing_id": listing.id,
                "handler_role": ctx.handler_role,
                "processing_status": "failed",
                "error": err,
            },
            commit=commit,
        )
        if raise_on_ai_error:
            _raise_http_for_ai_error(exc)
        return insight


# ---------------------------------------------------------------------------
# 3. Property Trust Intelligence Integration (Strictly Read-Only Readiness)
# ---------------------------------------------------------------------------

def _build_trust_payload_from_verification_run(
    property_id: int,
    run: Optional[PropertyVerificationRun],
    *,
    use_mock: bool,
) -> tuple[dict[str, Any], Optional[str]]:
    if run is None:
        return (
            {
                "property_id": property_id,
                "verification_status": "not_started",
                "document_verification_results": [],
                "pending_documents": ["title_deed_or_oqood", "owner_identity_document"],
                "failed_verifications": [],
                "identified_issues": [],
                "existing_risk_indicators": {},
                "human_review_required": True,
                "is_latest": True,
                "use_mock": use_mock,
            },
            None,
        )

    final_rep = run.final_report_json or {}
    risk_sum = run.risk_summary_json or {}
    doc_results: list[dict[str, Any]] = []
    raw_docs = final_rep.get("document_results") or final_rep.get("documents") or []
    if isinstance(raw_docs, list):
        for item in raw_docs:
            if isinstance(item, dict):
                doc_results.append(item)

    pending_docs = list(risk_sum.get("missing_documents") or final_rep.get("missing_documents") or [])
    failed_verifs = list(risk_sum.get("critical_discrepancies") or [])
    issues = list(risk_sum.get("issues") or risk_sum.get("risk_factors") or [])
    ts = run.updated_at or run.created_at

    payload: dict[str, Any] = {
        "property_id": property_id,
        "verification_run_id": run.verification_id,
        "verification_status": run.workflow_status or run.publication_decision or "pending",
        "verification_timestamp": ts.isoformat() if ts else None,
        "document_verification_results": doc_results,
        "pending_documents": pending_docs,
        "failed_verifications": failed_verifs,
        "identified_issues": issues,
        "existing_risk_indicators": {
            "risk_level": run.risk_level,
            "risk_score": float(run.risk_score) if run.risk_score is not None else None,
            "publication_decision": run.publication_decision,
            "publication_status": run.publication_status,
        },
        "human_review_required": bool(
            run.workflow_status == "awaiting_human_review"
            or (run.risk_level or "").lower() in {"high", "critical", "medium"}
        ),
        "is_latest": True,
        "use_mock": use_mock,
    }
    payload = {k: v for k, v in payload.items() if v is not None}
    return payload, run.verification_id


def evaluate_property_trust_readiness(
    db: Session,
    *,
    property_id: int,
    ai_client: Optional[AIEngineClient] = None,
    use_mock: bool = False,
    raise_on_ai_error: bool = True,
    commit: bool = True,
) -> MarketplaceAIInsight:
    """Evaluate read-only Trust readiness from latest Owner `PropertyVerificationRun`."""
    ctx = resolve_marketplace_handler(db, property_id)
    latest_run = (
        db.query(PropertyVerificationRun)
        .filter(PropertyVerificationRun.property_id == property_id)
        .order_by(PropertyVerificationRun.created_at.desc(), PropertyVerificationRun.id.desc())
        .first()
    )
    payload, run_id = _build_trust_payload_from_verification_run(
        property_id,
        latest_run,
        use_mock=use_mock,
    )
    idem_key = f"mai:trust:{property_id}:{run_id or 'none'}"
    client = _get_ai_client(ai_client)

    try:
        ai_res = client.post_task("/api/broker-agents/property-trust", payload, idempotent=True)
        assert isinstance(ai_res, dict)
        summary = (
            f"Readiness={ai_res.get('marketing_readiness', 'VERIFICATION_UNAVAILABLE')} | "
            f"{ai_res.get('readiness_reason', '')}"
        )[:1000]
        return _upsert_insight(
            db,
            idempotency_key=idem_key,
            property_id=property_id,
            verification_run_id=run_id,
            insight_type="property_trust",
            ctx=ctx,
            status=str(ai_res.get("processing_status") or "completed"),
            summary_text=summary,
            result_json={
                **ai_res,
                "handler_role": ctx.handler_role,
                "source_publication_status": latest_run.publication_status if latest_run else "unpublished",
            },
            commit=commit,
        )
    except Exception as exc:
        err = sanitize_broker_error_message(str(exc))
        insight = _upsert_insight(
            db,
            idempotency_key=idem_key,
            property_id=property_id,
            verification_run_id=run_id,
            insight_type="property_trust",
            ctx=ctx,
            status="ai_unavailable",
            summary_text=f"Property Trust AI unavailable: {err}",
            result_json={
                "property_id": property_id,
                "verification_run_id": run_id,
                "handler_role": ctx.handler_role,
                "processing_status": "failed",
                "legal_title_verified": False,
                "ownership_legally_established": False,
                "error": err,
            },
            commit=commit,
        )
        if raise_on_ai_error:
            _raise_http_for_ai_error(exc)
        return insight


# ---------------------------------------------------------------------------
# 4. Automation Worker Event Handlers
# ---------------------------------------------------------------------------

def handle_enquiry_created_ai_event(
    db: Session,
    event: BrokerAutomationEvent,
) -> dict[str, Any]:
    enq_id = event.enquiry_id or (event.payload_json or {}).get("enquiry_id")
    if not enq_id:
        return {"skipped": True, "reason": "missing_enquiry_id"}
    insight = evaluate_enquiry_lead_intelligence(
        db,
        enquiry_id=int(enq_id),
        raise_on_ai_error=False,
        commit=False,
    )
    return {
        "insight_id": insight.id,
        "insight_type": insight.insight_type,
        "status": insight.status,
        "handler_role": insight.handler_role,
    }


def handle_listing_updated_ai_event(
    db: Session,
    event: BrokerAutomationEvent,
) -> dict[str, Any]:
    listing_id = event.listing_id or (event.payload_json or {}).get("listing_id")
    if not listing_id and event.property_id is None:
        return {"skipped": True, "reason": "missing_listing_or_property_id"}
    insight = optimize_listing_intelligence(
        db,
        listing_id=int(listing_id) if listing_id else None,
        property_id=event.property_id,
        raise_on_ai_error=False,
        commit=False,
    )
    return {
        "insight_id": insight.id,
        "insight_type": insight.insight_type,
        "status": insight.status,
        "handler_role": insight.handler_role,
    }


def handle_legal_verification_updated_ai_event(
    db: Session,
    event: BrokerAutomationEvent,
) -> dict[str, Any]:
    if event.property_id is None:
        return {"skipped": True, "reason": "missing_property_id"}
    insight = evaluate_property_trust_readiness(
        db,
        property_id=int(event.property_id),
        raise_on_ai_error=False,
        commit=False,
    )
    return {
        "insight_id": insight.id,
        "insight_type": insight.insight_type,
        "status": insight.status,
        "handler_role": insight.handler_role,
    }


def handle_broker_assignment_activated_ai_event(
    db: Session,
    event: BrokerAutomationEvent,
) -> dict[str, Any]:
    """Generate Property Trust readiness insight cleanly upon broker assignment activation."""
    if event.property_id is None:
        return {"skipped": True, "reason": "missing_property_id"}
    insight = evaluate_property_trust_readiness(
        db,
        property_id=int(event.property_id),
        raise_on_ai_error=False,
        commit=False,
    )
    return {
        "insight_id": insight.id,
        "insight_type": insight.insight_type,
        "status": insight.status,
        "handler_role": insight.handler_role,
        "broker_id": event.broker_id,
    }


broker_handler_registry.register(
    "enquiry.created",
    "marketplace_ai.lead_intelligence",
    handle_enquiry_created_ai_event,
    replace=True,
)
broker_handler_registry.register(
    "property_listing.updated",
    "marketplace_ai.listing_intelligence",
    handle_listing_updated_ai_event,
    replace=True,
)
broker_handler_registry.register(
    "legal_verification.updated",
    "marketplace_ai.property_trust",
    handle_legal_verification_updated_ai_event,
    replace=True,
)
broker_handler_registry.register(
    "broker_assignment.activated",
    "marketplace_ai.broker_onboarding_trust",
    handle_broker_assignment_activated_ai_event,
    replace=True,
)
