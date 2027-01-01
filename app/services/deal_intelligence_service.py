"""Phase 7 Deal Intelligence Backend Service (Offer Analysis, Comparison, Negotiation).

Bridges FastAPI -> Propverse AI HTTP endpoints (`/api/deal-agents/*`), enforces Owner/Broker
authorization, invalidates stale cached analyses when offer terms change, and persists results
in `deal_offer_analyses`, `deal_offer_comparisons`, and `deal_negotiation_insights`.
"""

from __future__ import annotations

import hashlib
import json
import logging
from typing import Any, Mapping, Optional
import uuid

from fastapi import HTTPException
from sqlalchemy.orm import Session

from app.models import Property, User
from app.owner_manager_models import PropertyListing, PropertyOffer, utc_now
from app.services.ai_engine_client import AIEngineClient
from app.services.broker_events import BrokerEventDispatcher, sanitize_broker_error_message
from app.services.marketplace_actor import assert_marketplace_handler_access
from app.services.marketplace_ai_service import (
    _get_ai_client,
    _raise_http_for_ai_error,
    _redact_pii_text,
)
from app.transaction_models import (
    DealNegotiationInsight,
    DealOfferAnalysis,
    DealOfferComparison,
)

logger = logging.getLogger(__name__)


def _build_offer_payload(
    db: Session,
    offer: PropertyOffer,
    *,
    extra: Optional[Mapping[str, Any]] = None,
) -> tuple[dict[str, Any], str]:
    prop = db.get(Property, offer.property_id)
    listing = db.get(PropertyListing, offer.listing_id) if offer.listing_id else None

    tx_type = "SALE" if (listing and (listing.purpose or "").lower() == "sale") or (prop and (prop.listing_type or "").lower() == "sale") else "RENT"
    currency = ((listing.currency if listing else None) or (prop.currency if prop else None) or "INR").upper()
    offered_price = float(offer.counter_amount or offer.offer_amount or 0)
    asking_price = float(listing.asking_price) if (listing and listing.asking_price and float(listing.asking_price) > 0) else None
    clean_info = _redact_pii_text(offer.message) if offer.message else None

    payload: dict[str, Any] = {
        "offer_id": offer.id,
        "property_id": offer.property_id,
        "transaction_type": tx_type,
        "offered_price": offered_price,
        "currency": currency,
        "asking_price": asking_price,
        "buyer_supporting_info": clean_info,
    }
    if extra:
        for k in (
            "security_deposit",
            "down_payment",
            "payment_schedule",
            "financing_conditions",
            "contingencies",
            "proposed_closing_date",
            "agreement_conditions",
            "offer_expiration",
            "financial_readiness_verified",
            "verified_readiness_evidence",
            "supplied_documents",
            "fees_and_deductions",
        ):
            if k in extra and extra[k] is not None:
                payload[k] = extra[k]
    payload = {k: v for k, v in payload.items() if v is not None}

    fp_raw = json.dumps(
        {
            "offer_id": offer.id,
            "offer_amount": float(offer.offer_amount or 0),
            "counter_amount": float(offer.counter_amount) if offer.counter_amount is not None else None,
            "status": offer.status,
            "payload": payload,
        },
        sort_keys=True,
        default=str,
    )
    fingerprint = hashlib.sha256(fp_raw.encode("utf-8")).hexdigest()[:64]
    return payload, fingerprint


def analyze_property_offer_service(
    db: Session,
    *,
    offer_id: int,
    actor_user: User,
    extra_terms: Optional[Mapping[str, Any]] = None,
    refresh: bool = False,
    use_mock: bool = False,
    ai_client: Optional[AIEngineClient] = None,
) -> dict[str, Any]:
    offer = db.get(PropertyOffer, offer_id)
    if offer is None:
        raise HTTPException(404, "Offer not found.")

    _, ctx = assert_marketplace_handler_access(
        db,
        actor_user,
        offer.property_id,
        allow_owner_oversight=True,
    )
    offer_payload, fp = _build_offer_payload(db, offer, extra=extra_terms)
    offer_payload["handler_role"] = ctx.handler_role

    if not refresh:
        cached = (
            db.query(DealOfferAnalysis)
            .filter(
                DealOfferAnalysis.offer_id == offer.id,
                DealOfferAnalysis.source_fingerprint == fp,
                DealOfferAnalysis.is_stale.is_(False),
            )
            .order_by(DealOfferAnalysis.analysis_version.desc())
            .first()
        )
        if cached is not None:
            return serialize_offer_analysis(cached)

    # Mark older versions stale when source changes or refreshed
    prior_rows = db.query(DealOfferAnalysis).filter(DealOfferAnalysis.offer_id == offer.id).all()
    next_ver = max((r.analysis_version for r in prior_rows), default=0) + 1
    for r in prior_rows:
        if r.source_fingerprint != fp:
            r.is_stale = True

    client = _get_ai_client(ai_client)
    try:
        ai_res = client.post_task(
            "/api/deal-agents/analyze-offer",
            {**offer_payload, "use_mock": use_mock},
            idempotent=True,
        )
        assert isinstance(ai_res, dict)
    except Exception as exc:
        _raise_http_for_ai_error(exc)

    row = DealOfferAnalysis(
        property_id=offer.property_id,
        offer_id=offer.id,
        analysis_version=next_ver,
        source_fingerprint=fp,
        transaction_type=str(ai_res.get("transaction_type") or offer_payload["transaction_type"]),
        handler_role=ctx.handler_role,
        actor_user_id=actor_user.id,
        completeness_score=float(ai_res.get("completeness_score") or 0.0),
        confidence=str(ai_res.get("confidence") or "MEDIUM"),
        human_review_required=bool(ai_res.get("human_review_required", True)),
        result_json=ai_res,
        model_metadata_json=ai_res.get("model_metadata"),
        is_stale=False,
        generated_at=utc_now(),
    )
    db.add(row)
    db.flush()

    try:
        BrokerEventDispatcher.dispatch(
            db,
            {
                "event_type": "offer.analysis.completed",
                "idempotency_key": f"offer-ana:{offer.id}:{next_ver}:{uuid.uuid4().hex[:6]}",
                "property_id": offer.property_id,
                "offer_id": offer.id,
                "source": "deal_intelligence",
                "payload": {"offer_id": offer.id, "property_id": offer.property_id, "analysis_version": next_ver},
            },
            actor_user=None,
            commit=False,
        )
    except Exception as exc:
        logger.warning("Failed emitting offer.analysis.completed err=%s", sanitize_broker_error_message(exc))

    db.commit()
    db.refresh(row)
    return serialize_offer_analysis(row)


def compare_property_offers_service(
    db: Session,
    *,
    property_id: int,
    actor_user: User,
    offer_ids: Optional[list[int]] = None,
    use_mock: bool = False,
    ai_client: Optional[AIEngineClient] = None,
) -> dict[str, Any]:
    _, ctx = assert_marketplace_handler_access(
        db,
        actor_user,
        property_id,
        allow_owner_oversight=True,
    )
    q = db.query(PropertyOffer).filter(
        PropertyOffer.property_id == property_id,
        PropertyOffer.status.in_(("pending", "countered", "accepted")),
    )
    if offer_ids:
        q = q.filter(PropertyOffer.id.in_(offer_ids))
    offers = q.order_by(PropertyOffer.id.asc()).all()
    if not offers:
        raise HTTPException(404, "No eligible offers found for comparison on this property.")

    built = [_build_offer_payload(db, o) for o in offers]
    offer_payloads = [p for p, _ in built]
    fp = hashlib.sha256(
        json.dumps([f"{o.id}:{f}" for o, (_, f) in zip(offers, built)], sort_keys=True).encode("utf-8")
    ).hexdigest()[:64]

    client = _get_ai_client(ai_client)
    try:
        ai_res = client.post_task(
            "/api/deal-agents/compare-offers",
            {
                "property_id": property_id,
                "handler_role": ctx.handler_role,
                "offers": offer_payloads,
                "use_mock": use_mock,
            },
            idempotent=True,
        )
        assert isinstance(ai_res, dict)
    except Exception as exc:
        _raise_http_for_ai_error(exc)

    prev_ver = (
        db.query(DealOfferComparison)
        .filter(DealOfferComparison.property_id == property_id)
        .count()
    )
    row = DealOfferComparison(
        property_id=property_id,
        comparison_version=prev_ver + 1,
        source_fingerprint=fp,
        offer_ids_json=[o.id for o in offers],
        offer_count=len(offers),
        handler_role=ctx.handler_role,
        actor_user_id=actor_user.id,
        result_json=ai_res,
        model_metadata_json=ai_res.get("model_metadata"),
        generated_at=utc_now(),
    )
    db.add(row)
    db.commit()
    db.refresh(row)
    return serialize_offer_comparison(row)


def generate_negotiation_insights_service(
    db: Session,
    *,
    offer_id: int,
    actor_user: User,
    extra_terms: Optional[Mapping[str, Any]] = None,
    use_mock: bool = False,
    ai_client: Optional[AIEngineClient] = None,
) -> dict[str, Any]:
    offer = db.get(PropertyOffer, offer_id)
    if offer is None:
        raise HTTPException(404, "Offer not found.")

    _, ctx = assert_marketplace_handler_access(
        db,
        actor_user,
        offer.property_id,
        allow_owner_oversight=True,
    )
    offer_payload, fp = _build_offer_payload(db, offer, extra=extra_terms)
    offer_payload["handler_role"] = ctx.handler_role

    client = _get_ai_client(ai_client)
    try:
        ai_res = client.post_task(
            "/api/deal-agents/negotiation-insights",
            {**offer_payload, "use_mock": use_mock},
            idempotent=True,
        )
        assert isinstance(ai_res, dict)
    except Exception as exc:
        _raise_http_for_ai_error(exc)

    prev_ver = (
        db.query(DealNegotiationInsight)
        .filter(DealNegotiationInsight.offer_id == offer.id)
        .count()
    )
    row = DealNegotiationInsight(
        property_id=offer.property_id,
        offer_id=offer.id,
        insight_version=prev_ver + 1,
        source_fingerprint=fp,
        handler_role=ctx.handler_role,
        actor_user_id=actor_user.id,
        result_json=ai_res,
        model_metadata_json=ai_res.get("model_metadata"),
        generated_at=utc_now(),
    )
    db.add(row)
    db.commit()
    db.refresh(row)
    return serialize_negotiation_insight(row)


def list_property_offer_intelligence(
    db: Session,
    *,
    property_id: int,
    actor_user: User,
) -> dict[str, Any]:
    assert_marketplace_handler_access(db, actor_user, property_id, allow_owner_oversight=True)
    offers = (
        db.query(PropertyOffer)
        .filter(PropertyOffer.property_id == property_id)
        .order_by(PropertyOffer.created_at.desc(), PropertyOffer.id.desc())
        .all()
    )
    analyses = (
        db.query(DealOfferAnalysis)
        .filter(DealOfferAnalysis.property_id == property_id, DealOfferAnalysis.is_stale.is_(False))
        .order_by(DealOfferAnalysis.analysis_version.desc())
        .all()
    )
    latest_comp = (
        db.query(DealOfferComparison)
        .filter(DealOfferComparison.property_id == property_id)
        .order_by(DealOfferComparison.id.desc())
        .first()
    )
    return {
        "property_id": property_id,
        "offer_count": len(offers),
        "offers": [
            {
                "id": o.id,
                "listing_id": o.listing_id,
                "buyer_user_id": o.buyer_user_id,
                "offer_amount": float(o.offer_amount),
                "counter_amount": float(o.counter_amount) if o.counter_amount is not None else None,
                "status": o.status,
                "created_at": o.created_at.isoformat() if o.created_at else None,
            }
            for o in offers
        ],
        "analyses": [serialize_offer_analysis(a) for a in analyses],
        "latest_comparison": serialize_offer_comparison(latest_comp) if latest_comp else None,
    }


def serialize_offer_analysis(row: DealOfferAnalysis) -> dict[str, Any]:
    return {
        "id": row.id,
        "property_id": row.property_id,
        "offer_id": row.offer_id,
        "analysis_version": row.analysis_version,
        "source_fingerprint": row.source_fingerprint,
        "transaction_type": row.transaction_type,
        "handler_role": row.handler_role,
        "completeness_score": float(row.completeness_score),
        "confidence": row.confidence,
        "human_review_required": row.human_review_required,
        "is_stale": row.is_stale,
        "result": row.result_json or {},
        "generated_at": row.generated_at.isoformat() if row.generated_at else None,
    }


def serialize_offer_comparison(row: DealOfferComparison) -> dict[str, Any]:
    return {
        "id": row.id,
        "property_id": row.property_id,
        "comparison_version": row.comparison_version,
        "offer_ids": row.offer_ids_json or [],
        "offer_count": row.offer_count,
        "handler_role": row.handler_role,
        "result": row.result_json or {},
        "generated_at": row.generated_at.isoformat() if row.generated_at else None,
    }


def serialize_negotiation_insight(row: DealNegotiationInsight) -> dict[str, Any]:
    return {
        "id": row.id,
        "property_id": row.property_id,
        "offer_id": row.offer_id,
        "insight_version": row.insight_version,
        "handler_role": row.handler_role,
        "result": row.result_json or {},
        "generated_at": row.generated_at.isoformat() if row.generated_at else None,
    }
