"""FastAPI service bridging Property Discovery Agent 1 (Phases 1 & 2) with MySQL listings."""

from __future__ import annotations

from collections import deque
import logging
import os
from pathlib import Path
import re
import sys
from threading import Lock
import time
from typing import Any, Mapping, Optional, Sequence

from sqlalchemy.orm import Session

from app.config import settings
from app.models import Property, PropertyStatus, Unit
from app.owner_manager_models import PropertyDetailMeta, UnitDetailMeta
from app.schemas_ai import (
    PropertyDiscoverySearchIn,
    PropertyDiscoverySearchOut,
    RankedPropertyOut,
)

logger = logging.getLogger(__name__)


def _ensure_propverse_ai_on_path() -> Path:
    env_override = (os.getenv("PROPVERSE_AI_PATH") or settings.PROPVERSE_AI_PATH or "").strip()
    ai_root = (
        Path(env_override).resolve()
        if env_override
        else Path(__file__).resolve().parents[4] / "Propverse AI"
    )
    if str(ai_root) not in sys.path:
        sys.path.insert(0, str(ai_root))
    return ai_root


_ensure_propverse_ai_on_path()

from agents.property_discovery import (  # noqa: E402
    PropertyDiscoveryError,
    PropertyDiscoveryValidationError,
    PropertyListingCandidate,
    discover_and_rank_properties,
    normalize_property_category,
)

_RATE_LIMIT_LOCK = Lock()
_RATE_BUCKETS: dict[int, deque[float]] = {}
_DEFAULT_RATE_LIMIT_PER_MIN = 30
_DEFAULT_CANDIDATE_CAP = 500

# Backend portal property_type aliases mapped conservatively (never guesses unknown types)
_BACKEND_PROPERTY_TYPE_MAP: dict[str, str] = {
    "luxury villa": "villa",
    "independent villa": "villa",
    "residential villa": "villa",
    "residential tower": "residential_building",
    "apartment complex": "residential_building",
    "residential complex": "residential_building",
    "commercial": "commercial_unit",
    "commercial tower": "commercial_building",
    "office tower": "commercial_building",
}


class DiscoveryServiceError(Exception):
    """Base controlled error for property discovery service."""


class DiscoveryValidationError(DiscoveryServiceError):
    """Raised on invalid discovery search parameters."""


class DiscoveryRateLimitError(DiscoveryServiceError):
    """Raised when user exceeds discovery rate limits."""


def reset_discovery_rate_limiter() -> None:
    """Clear process-local sliding-window rate-limit buckets (used in tests)."""
    with _RATE_LIMIT_LOCK:
        _RATE_BUCKETS.clear()


def enforce_discovery_rate_limit(user_id: int) -> None:
    """Enforce bounded per-user sliding-window rate limit."""
    raw = os.getenv("DISCOVERY_RATE_LIMIT_PER_MIN", "").strip()
    try:
        limit = max(1, int(raw)) if raw else _DEFAULT_RATE_LIMIT_PER_MIN
    except ValueError:
        limit = _DEFAULT_RATE_LIMIT_PER_MIN

    now = time.monotonic()
    cutoff = now - 60.0
    with _RATE_LIMIT_LOCK:
        if len(_RATE_BUCKETS) > 1000:
            stale = [k for k, dq in _RATE_BUCKETS.items() if not dq or dq[-1] < cutoff]
            for k in stale:
                _RATE_BUCKETS.pop(k, None)
        bucket = _RATE_BUCKETS.setdefault(user_id, deque())
        while bucket and bucket[0] < cutoff:
            bucket.popleft()
        if len(bucket) >= limit:
            raise DiscoveryRateLimitError(
                "Property discovery rate limit exceeded. Please wait before searching again."
            )
        bucket.append(now)


def _positive_float(val: Any) -> Optional[float]:
    if val is None:
        return None
    try:
        num = float(val)
    except (TypeError, ValueError):
        return None
    return num if num > 0.0 else None


def _resolve_candidate_category(raw_type: Optional[str], unit_types: Sequence[str]) -> str:
    """Normalize backend property_type safely using canonical and portal aliases + unit_details."""
    cleaned = re.sub(r"\s+", " ", (raw_type or "").strip().lower())
    direct = normalize_property_category(raw_type)
    if direct and direct != "unknown":
        return direct

    mapped = _BACKEND_PROPERTY_TYPE_MAP.get(cleaned)
    if mapped == "commercial_unit" and unit_types:
        norm_unit_cats = {normalize_property_category(ut) for ut in unit_types if ut}
        norm_unit_cats.discard(None)
        if norm_unit_cats == {"office"}:
            return "office"
        if norm_unit_cats == {"retail_shop"}:
            return "retail_shop"
    if mapped:
        return mapped
    return "unknown"


def _resolve_area_sqft(
    prop_area_sqft: Any,
    detail_total_area_sqft: Any,
    ownership_scope: Optional[str],
) -> Optional[float]:
    """Use `property_details.total_area_sqft` when appropriate with safe fallback to `properties.area_sqft`."""
    prop_area = _positive_float(prop_area_sqft)
    detail_area = _positive_float(detail_total_area_sqft)

    if ownership_scope == "single_unit" and prop_area is not None:
        return prop_area
    if detail_area is not None:
        return detail_area
    return prop_area


def _row_to_candidate(
    row: Mapping[str, Any],
    unit_types: Sequence[str] = (),
) -> Optional[PropertyListingCandidate]:
    """Convert explicitly projected public columns into a validated candidate, or None if unverified."""
    raw_type = str(row.get("property_type") or "")
    norm_cat = _resolve_candidate_category(raw_type, unit_types)
    if norm_cat == "unknown":
        return None

    district = (row.get("district") or "").strip() or None
    area_name = (row.get("area") or "").strip() or None
    master_comm = (row.get("master_community") or "").strip() or None
    community = district or area_name or master_comm
    location = area_name or district
    if not (location or community):
        return None

    listing_type = "sale" if str(row.get("listing_type") or "").strip().lower() == "sale" else "rent"
    sale_price = _positive_float(row.get("sale_price"))
    rent_amount = _positive_float(row.get("rent_amount"))
    required_price = sale_price if listing_type == "sale" else rent_amount
    if required_price is None:
        return None

    currency = str(row.get("currency") or "").strip().upper()
    if len(currency) != 3 or not currency.isalpha():
        return None

    area_val = _resolve_area_sqft(
        row.get("area_sqft"),
        row.get("total_area_sqft"),
        row.get("ownership_scope"),
    )
    neighbourhood = master_comm if (master_comm and master_comm != community) else district

    amenities_raw = row.get("amenities_json")
    amenities = (
        [str(a).strip() for a in amenities_raw if str(a).strip()]
        if isinstance(amenities_raw, list)
        else []
    )
    budget_period = row.get("budget_period")
    if not budget_period:
        budget_period = "total_price" if listing_type == "sale" else "annual"

    status_raw = row.get("status")
    status_str = status_raw.value if hasattr(status_raw, "value") else str(status_raw or "")
    if status_str.strip().lower() != "available" or not bool(row.get("is_published")):
        return None

    is_land = norm_cat.endswith(("_land", "_plot")) or norm_cat == "empty_land"
    return PropertyListingCandidate(
        property_id=int(row["id"]),
        title=str(row["title"]),
        listing_type=listing_type,  # type: ignore[arg-type]
        property_category=norm_cat,
        raw_property_type=raw_type,
        status=status_str,
        location=location,
        city="Dubai",
        community=community,
        neighbourhood=neighbourhood,
        sale_price=sale_price,
        rent_amount=rent_amount,
        currency=currency,
        budget_period=budget_period,  # type: ignore[arg-type]
        bedrooms=None if is_land else row.get("bedrooms"),
        bathrooms=None if is_land else row.get("bathrooms"),
        area_sqft=area_val,
        plot_area_sqft=area_val if is_land else None,
        furnishing=None if is_land else row.get("furnishing"),  # type: ignore[arg-type]
        parking_spaces=row.get("parking_spaces"),
        amenities=amenities,
        land_use_category=row.get("land_use_category"),  # type: ignore[arg-type]
        is_published=True,
    )


def search_properties_with_ai(
    db: Session,
    request_in: PropertyDiscoverySearchIn,
    *,
    llm: Optional[Any] = None,
) -> PropertyDiscoverySearchOut:
    """Query strictly public columns of `properties`, `property_details`, `units`, and `unit_details`."""
    expected_listing_type = "sale" if request_in.active_tab == "buy" else "rent"

    # Explicit public projection only: excludes owner_id, manager_id, management_authority,
    # address, title_deed_number, makani_number, dewa_premise_number, security_desk_phone, etc.
    # Enforce strict public publication rules in SQL and exclude private columns.
    price_filter = (
        (Property.sale_price.isnot(None) & (Property.sale_price > 0))
        if expected_listing_type == "sale"
        else (Property.rent_amount.isnot(None) & (Property.rent_amount > 0))
    )
    rows = (
        db.query(
            Property.id.label("id"),
            Property.title.label("title"),
            Property.property_type.label("property_type"),
            Property.area.label("area"),
            Property.bedrooms.label("bedrooms"),
            Property.rent_amount.label("rent_amount"),
            Property.status.label("status"),
            Property.listing_type.label("listing_type"),
            Property.sale_price.label("sale_price"),
            Property.currency.label("currency"),
            Property.budget_period.label("budget_period"),
            Property.bathrooms.label("bathrooms"),
            Property.area_sqft.label("area_sqft"),
            Property.furnishing.label("furnishing"),
            Property.parking_spaces.label("parking_spaces"),
            Property.amenities_json.label("amenities_json"),
            Property.land_use_category.label("land_use_category"),
            Property.is_published.label("is_published"),
            PropertyDetailMeta.district.label("district"),
            PropertyDetailMeta.master_community.label("master_community"),
            PropertyDetailMeta.total_area_sqft.label("total_area_sqft"),
            PropertyDetailMeta.ownership_scope.label("ownership_scope"),
        )
        .outerjoin(PropertyDetailMeta, PropertyDetailMeta.property_id == Property.id)
        .filter(
            Property.status == PropertyStatus.available,
            Property.is_published.is_(True),
            Property.listing_type == expected_listing_type,
            price_filter,
        )
        .order_by(Property.id.asc())
        .limit(_DEFAULT_CANDIDATE_CAP)
        .all()
    )

    unit_types_by_prop: dict[int, list[str]] = {}
    prop_ids = [int(r.id) for r in rows]
    if prop_ids:
        unit_rows = (
            db.query(Unit.property_id, UnitDetailMeta.unit_type)
            .outerjoin(UnitDetailMeta, UnitDetailMeta.unit_id == Unit.id)
            .filter(Unit.property_id.in_(prop_ids), UnitDetailMeta.unit_type.isnot(None))
            .all()
        )
        for pid, ut in unit_rows:
            if ut and str(ut).strip():
                unit_types_by_prop.setdefault(int(pid), []).append(str(ut).strip())

    candidates: list[PropertyListingCandidate] = []
    for r in rows:
        cand = _row_to_candidate(r._mapping, unit_types_by_prop.get(int(r.id), ()))
        if cand is not None:
            candidates.append(cand)

    try:
        res = discover_and_rank_properties(
            request_in.user_query,
            active_tab=request_in.active_tab,
            candidates=candidates,
            conversation_context=request_in.conversation_context,
            llm=llm,
            max_exact=request_in.max_exact,
            max_near=request_in.max_near,
        )
    except PropertyDiscoveryValidationError as exc:
        raise DiscoveryValidationError(str(exc)) from exc
    except PropertyDiscoveryError as exc:
        raise DiscoveryServiceError("Property discovery service failed safely.") from exc

    return PropertyDiscoverySearchOut(
        success=res.success,
        active_tab=res.active_tab,
        normalized_listing_type=res.normalized_listing_type,
        requirements=res.requirements.model_dump(mode="json") if res.requirements else None,
        intent_conflict=res.intent_conflict.model_dump(mode="json"),
        exact_matches=[RankedPropertyOut.model_validate(m.model_dump(mode="json")) for m in res.exact_matches],
        near_matches=[RankedPropertyOut.model_validate(m.model_dump(mode="json")) for m in res.near_matches],
        total_candidates_evaluated=res.total_candidates_evaluated,
        clarification_questions=res.clarification_questions,
        warnings=res.warnings,
        error_code=res.error_code,
        error_message=res.error_message,
    )
