"""Phase 2 deterministic filtering, ranking, and near-match engine (Agent 1)."""

from __future__ import annotations

from typing import Any, Mapping, Optional, Sequence

from agents.property_discovery.discovery_agent import extract_property_search_requirements
from schemas.property_discovery_schema import (
    PropertyDiscoveryMatchResult,
    PropertyListingCandidate,
    PropertySearchRequirements,
    RankedPropertyRecommendation,
    is_land_category,
    normalize_property_category,
)

_SQM_TO_SQFT = 10.76391
_NEAR_MATCH_BUDGET_TOLERANCE = 0.15

# Compatible category families for near-match only (land NEVER mixes with built properties)
_CATEGORY_FAMILIES: dict[str, str] = {
    "apartment": "residential_unit",
    "studio": "residential_unit",
    "duplex": "residential_unit",
    "penthouse": "residential_unit",
    "hotel_apartment": "residential_unit",
    "villa": "residential_house",
    "townhouse": "residential_house",
    "office": "commercial_space",
    "business_centre": "commercial_space",
    "coworking_space": "commercial_space",
    "commercial_unit": "commercial_space",
    "retail_shop": "retail_space",
    "showroom": "retail_space",
    "warehouse": "industrial_facility",
    "storage_facility": "industrial_facility",
    "logistics_facility": "industrial_facility",
    "industrial_unit": "industrial_facility",
    "factory": "industrial_facility",
    "workshop": "industrial_facility",
    "empty_land": "land_plot",
    "residential_plot": "land_plot",
    "residential_land": "land_plot",
    "commercial_plot": "land_plot",
    "commercial_land": "land_plot",
    "industrial_plot": "land_plot",
    "industrial_land": "land_plot",
    "development_land": "land_plot",
    "mixed_use_land": "land_plot",
    "investment_land": "land_plot",
    "agricultural_land": "land_plot",
    "residential_building": "whole_building",
    "commercial_building": "whole_building",
    "industrial_building": "whole_building",
    "whole_building": "whole_building",
    "mixed_use_property": "whole_building",
}


def _to_sqft(value: Optional[float], unit: Optional[str]) -> Optional[float]:
    if value is None:
        return None
    if unit == "sqm":
        return value * _SQM_TO_SQFT
    return value


def _candidate_price(candidate: PropertyListingCandidate) -> Optional[float]:
    if candidate.listing_type == "sale":
        return candidate.sale_price
    return candidate.rent_amount


def _specific_location_tokens(candidate: PropertyListingCandidate) -> list[str]:
    vals = [candidate.location, candidate.community, candidate.neighbourhood]
    return [
        v.strip().lower()
        for v in vals
        if isinstance(v, str) and v.strip() and v.strip().lower() != "dubai"
    ]


def _location_tokens(candidate: PropertyListingCandidate) -> list[str]:
    vals = [candidate.location, candidate.community, candidate.neighbourhood, candidate.city]
    return [v.strip().lower() for v in vals if isinstance(v, str) and v.strip()]


_COMMUNITY_CANONICAL_ALIASES: dict[str, str] = {
    "dubai marina": "dubai marina",
    "marina": "dubai marina",
    "jumeirah beach residence": "jbr",
    "jbr": "jbr",
    "jumeirah lake towers": "jlt",
    "jlt": "jlt",
    "palm jumeirah": "palm jumeirah",
    "the palm jumeirah": "palm jumeirah",
    "discovery gardens": "discovery gardens",
    "downtown dubai": "downtown dubai",
    "downtown": "downtown dubai",
    "business bay": "business bay",
    "difc": "difc",
    "dubai international financial centre": "difc",
    "dubai international financial center": "difc",
    "dubai hills estate": "dubai hills",
    "dubai hills": "dubai hills",
    "al barsha": "al barsha",
    "barsha": "al barsha",
    "jumeirah village circle": "jvc",
    "jvc": "jvc",
    "jumeirah village triangle": "jvt",
    "jvt": "jvt",
    "dubai sports city": "sports city",
    "sports city": "sports city",
    "motor city": "motor city",
    "arabian ranches": "arabian ranches",
    "al quoz": "al quoz",
    "dubai south": "dubai south",
    "dubai investment park": "dip",
    "dip": "dip",
    "deira": "deira",
    "bur dubai": "bur dubai",
    "mirdif": "mirdif",
    "dubai silicon oasis": "dso",
    "dso": "dso",
    "dubai creek harbour": "creek harbour",
    "dubai creek harbor": "creek harbour",
    "creek harbour": "creek harbour",
    "international city": "international city",
    "ras al khor": "ras al khor",
    "meydan": "meydan",
    "meydan city": "meydan",
    "dubai industrial city": "dubai industrial city",
    "jumeirah": "jumeirah",
}

_KNOWN_CANONICAL_COMMUNITIES: frozenset[str] = frozenset(_COMMUNITY_CANONICAL_ALIASES.values())

_NEARBY_COMMUNITIES: dict[str, frozenset[str]] = {
    "dubai marina": frozenset({"jbr", "jlt", "palm jumeirah", "discovery gardens"}),
    "jbr": frozenset({"dubai marina", "jlt", "palm jumeirah"}),
    "jlt": frozenset({"dubai marina", "jbr", "discovery gardens", "jvt"}),
    "palm jumeirah": frozenset({"dubai marina", "jbr", "al barsha", "jumeirah"}),
    "discovery gardens": frozenset({"jlt", "dubai marina", "jvt", "dip"}),
    "downtown dubai": frozenset({"business bay", "difc", "meydan", "al quoz", "jumeirah"}),
    "business bay": frozenset({"downtown dubai", "difc", "al quoz", "meydan"}),
    "difc": frozenset({"downtown dubai", "business bay", "bur dubai"}),
    "meydan": frozenset({"downtown dubai", "business bay", "creek harbour", "ras al khor"}),
    "dubai hills": frozenset({"al barsha", "arabian ranches", "jvc", "motor city", "al quoz"}),
    "al barsha": frozenset({"dubai hills", "jvc", "al quoz", "palm jumeirah"}),
    "jvc": frozenset({"jvt", "sports city", "motor city", "dubai hills", "al barsha"}),
    "jvt": frozenset({"jvc", "sports city", "jlt", "discovery gardens"}),
    "sports city": frozenset({"jvc", "jvt", "motor city", "arabian ranches"}),
    "motor city": frozenset({"sports city", "arabian ranches", "jvc", "dubai hills"}),
    "arabian ranches": frozenset({"motor city", "sports city", "dubai hills"}),
    "al quoz": frozenset({"business bay", "al barsha", "dubai hills", "downtown dubai"}),
    "dubai south": frozenset({"dip", "dubai industrial city"}),
    "dip": frozenset({"dubai south", "jvc", "discovery gardens", "dubai industrial city"}),
    "dubai industrial city": frozenset({"dubai south", "dip"}),
    "deira": frozenset({"bur dubai", "mirdif"}),
    "bur dubai": frozenset({"deira", "difc"}),
    "mirdif": frozenset({"deira", "dso", "creek harbour"}),
    "dso": frozenset({"mirdif", "international city", "ras al khor"}),
    "international city": frozenset({"dso", "ras al khor", "mirdif"}),
    "ras al khor": frozenset({"dso", "international city", "creek harbour", "meydan"}),
    "creek harbour": frozenset({"mirdif", "ras al khor", "meydan", "downtown dubai"}),
    "jumeirah": frozenset({"downtown dubai", "palm jumeirah", "al barsha"}),
}


def _canonical_community_key(token: str) -> str:
    cleaned = token.strip().lower()
    if cleaned in _COMMUNITY_CANONICAL_ALIASES:
        return _COMMUNITY_CANONICAL_ALIASES[cleaned]
    # Check longest aliases first so "jumeirah village circle" resolves before "jumeirah"
    for alias in sorted(_COMMUNITY_CANONICAL_ALIASES, key=len, reverse=True):
        if alias in cleaned:
            return _COMMUNITY_CANONICAL_ALIASES[alias]
    return cleaned


def _classify_location_match(req: PropertySearchRequirements, cand: PropertyListingCandidate) -> str:
    """Return 'exact_specific', 'nearby_community', 'city_only', or 'mismatch'."""
    desired_specific = [
        p.strip().lower()
        for p in ([req.community, req.neighbourhood, req.location] + list(req.preferred_locations))
        if isinstance(p, str) and p.strip() and p.strip().lower() != "dubai"
    ]
    cand_specific = _specific_location_tokens(cand)

    if desired_specific:
        want_keys = [_canonical_community_key(w) for w in desired_specific]
        have_keys = [_canonical_community_key(h) for h in cand_specific]

        for want, want_key in zip(desired_specific, want_keys):
            for have, have_key in zip(cand_specific, have_keys):
                if want == have or want_key == have_key:
                    return "exact_specific"
                if (
                    want_key not in _KNOWN_CANONICAL_COMMUNITIES
                    or have_key not in _KNOWN_CANONICAL_COMMUNITIES
                ) and (want in have or have in want):
                    return "exact_specific"

        for want_key in want_keys:
            neighbors = _NEARBY_COMMUNITIES.get(want_key, frozenset())
            if any(have_key in neighbors for have_key in have_keys):
                return "nearby_community"

        return "mismatch"

    if req.city:
        want_city = req.city.strip().lower()
        cand_all = _location_tokens(cand)
        if any(want_city == have or want_city in have for have in cand_all):
            return "city_only"
        return "mismatch"
    return "city_only"


def _location_matches(req: PropertySearchRequirements, cand: PropertyListingCandidate) -> tuple[bool, bool]:
    """Return (specific_or_city_match, city_only_match)."""
    loc_state = _classify_location_match(req, cand)
    if loc_state == "exact_specific":
        return True, False
    if loc_state == "city_only":
        return True, True
    return False, False


_EQUIVALENT_LAND_GROUPS: tuple[frozenset[str], ...] = (
    frozenset({"residential_land", "residential_plot"}),
    frozenset({"commercial_land", "commercial_plot"}),
    frozenset({"industrial_land", "industrial_plot"}),
)


def _category_matches(req_cat: Optional[str], cand_cat: str) -> tuple[str, Optional[str]]:
    """Return ('exact' | 'near' | 'incompatible', optional note)."""
    if not req_cat or req_cat == "unknown":
        return "exact", None
    if cand_cat == req_cat:
        return "exact", None
    if any(req_cat in grp and cand_cat in grp for grp in _EQUIVALENT_LAND_GROUPS):
        return "exact", None

    # Generic empty_land matches specific land plots as exact unless user specifically asked residential/commercial/industrial
    if req_cat == "empty_land" and is_land_category(cand_cat):
        return "exact", None
    if is_land_category(req_cat) and cand_cat == "empty_land":
        return "near", f"General land listing compared against {req_cat.replace('_', ' ')}."

    # Land must NEVER match built property categories
    if is_land_category(req_cat) != is_land_category(cand_cat):
        return "incompatible", None

    if _CATEGORY_FAMILIES.get(req_cat) and _CATEGORY_FAMILIES.get(req_cat) == _CATEGORY_FAMILIES.get(cand_cat):
        return "near", f"Related category ({cand_cat.replace('_', ' ')})."

    return "incompatible", None


def _evaluate_candidate(
    req: PropertySearchRequirements,
    cand: PropertyListingCandidate,
) -> Optional[RankedPropertyRecommendation]:
    # Hard security & availability gates: unpublished/unavailable or opposite listing_type NEVER match!
    if not cand.is_published or str(cand.status).strip().lower() != "available":
        return None
    if cand.listing_type != req.listing_type:
        return None

    reasons: list[str] = [f"Matches {req.listing_type} listing context"]
    unmatched: list[str] = []
    relaxations: list[str] = []
    score = 40.0
    is_near = False

    # 1. Category check
    cand_cat = normalize_property_category(cand.property_category) or cand.property_category
    cat_status, cat_note = _category_matches(req.property_category, cand_cat)
    if cat_status == "incompatible":
        return None
    if cat_status == "near":
        is_near = True
        score -= 8.0
        if cat_note:
            relaxations.append(cat_note)
    elif req.property_category:
        score += 18.0
        reasons.append(f"Category matches ({cand_cat.replace('_', ' ')})")

    # 2. Location check (separates candidate city from district/community tokens)
    loc_state = _classify_location_match(req, cand)
    loc_label = cand.community or cand.location or cand.city or "another area"
    if loc_state == "exact_specific":
        score += 16.0
        reasons.append(f"Located in {cand.community or cand.location}")
    elif loc_state == "nearby_community":
        is_near = True
        score -= 4.0
        relaxations.append(f"Nearby community ({loc_label})")
    elif loc_state == "city_only":
        if req.city:
            score += 6.0
            reasons.append("In Dubai")
    else:
        is_near = True
        score -= 10.0
        relaxations.append(f"Located in {loc_label}")

    # 3. Budget check
    price = _candidate_price(cand)
    if req.min_budget is not None or req.max_budget is not None:
        if req.currency and cand.currency and req.currency.upper() != cand.currency.upper():
            return None
        if price is None:
            is_near = True
            score -= 6.0
            relaxations.append("Listing price unspecified")
        else:
            over_budget = req.max_budget is not None and price > req.max_budget
            under_budget = req.min_budget is not None and price < req.min_budget
            if over_budget:
                tol_max = req.max_budget * (1.0 + _NEAR_MATCH_BUDGET_TOLERANCE)  # type: ignore[operator]
                if price <= tol_max:
                    is_near = True
                    score -= 10.0
                    relaxations.append("Within +15% of maximum budget")
                else:
                    return None
            elif under_budget:
                tol_min = req.min_budget * (1.0 - _NEAR_MATCH_BUDGET_TOLERANCE)  # type: ignore[operator]
                if price >= tol_min:
                    is_near = True
                    score -= 8.0
                    relaxations.append("Within -15% of minimum budget")
                else:
                    return None
            else:
                score += 16.0
                reasons.append("Within target budget")

    # 4. Bedrooms / Bathrooms (non-land only)
    if not is_land_category(cand_cat) and req.bedrooms is not None:
        if cand.bedrooms == req.bedrooms:
            score += 8.0
            reasons.append(f"{cand.bedrooms} bedrooms")
        elif cand.bedrooms is not None and abs(cand.bedrooms - req.bedrooms) == 1:
            is_near = True
            score -= 6.0
            relaxations.append(f"{cand.bedrooms} bedroom(s) instead of {req.bedrooms}")
        else:
            return None

    if not is_land_category(cand_cat) and req.bathrooms is not None and cand.bathrooms is not None:
        if cand.bathrooms >= req.bathrooms:
            score += 3.0
            reasons.append(f"{cand.bathrooms} bathroom(s)")
        else:
            unmatched.append(f"Has {cand.bathrooms} bath(s) vs requested {req.bathrooms}")

    # 5. Area check (with sqm <-> sqft support)
    cand_area = cand.plot_area_sqft if is_land_category(cand_cat) and cand.plot_area_sqft else cand.area_sqft
    req_min_sqft = _to_sqft(req.minimum_area, req.area_unit)
    req_max_sqft = _to_sqft(req.maximum_area, req.area_unit)
    if req_min_sqft is not None or req_max_sqft is not None:
        if cand_area is None:
            unmatched.append("Area not specified")
        else:
            area_ok = True
            if req_min_sqft is not None and cand_area < req_min_sqft * 0.85:
                return None
            if req_min_sqft is not None and cand_area < req_min_sqft:
                is_near = True
                area_ok = False
                relaxations.append("Slightly below requested minimum area")
            if req_max_sqft is not None and cand_area > req_max_sqft * 1.15:
                return None
            if req_max_sqft is not None and cand_area > req_max_sqft:
                is_near = True
                area_ok = False
                relaxations.append("Slightly above requested maximum area")
            if area_ok:
                score += 4.0
                reasons.append(f"Area {int(round(cand_area))} sqft matches")
            else:
                score -= 4.0

    # 6. Soft preferences: furnishing, parking, amenities, land use
    if not is_land_category(cand_cat) and req.furnishing and req.furnishing != "unknown":
        if cand.furnishing == req.furnishing:
            score += 3.0
            reasons.append(f"Furnishing: {cand.furnishing.replace('_', '-')}")
        elif cand.furnishing is not None:
            unmatched.append(f"Furnishing is {cand.furnishing.replace('_', '-')}")

    if req.parking_required:
        if cand.parking_spaces and cand.parking_spaces >= (req.minimum_parking_spaces or 1):
            score += 2.0
            reasons.append(f"{cand.parking_spaces} parking space(s)")
        else:
            unmatched.append("Requested parking details not matched")

    if req.amenities:
        cand_amen_low = {a.strip().lower() for a in cand.amenities if a.strip()}
        matched_amens = [a for a in req.amenities if a.lower() in cand_amen_low]
        missed_amens = [a for a in req.amenities if a.lower() not in cand_amen_low]
        if matched_amens:
            score += min(6.0, float(len(matched_amens)) * 2.0)
            reasons.append(f"Amenities: {', '.join(matched_amens)}")
        for ma in missed_amens:
            unmatched.append(f"Missing amenity: {ma}")

    if is_land_category(cand_cat) and req.land_use_category and req.land_use_category != "unspecified":
        if cand.land_use_category == req.land_use_category:
            score += 6.0
            reasons.append(f"Land use: {cand.land_use_category}")
        elif cand.land_use_category is not None:
            return None

    final_score = round(min(100.0, max(0.0, score)), 2)
    return RankedPropertyRecommendation(
        property_id=cand.property_id,
        title=cand.title,
        listing_type=cand.listing_type,
        property_category=cand_cat,
        location=cand.location,
        community=cand.community,
        price=price,
        currency=cand.currency,
        budget_period=cand.budget_period,
        bedrooms=None if is_land_category(cand_cat) else cand.bedrooms,
        bathrooms=None if is_land_category(cand_cat) else cand.bathrooms,
        area_sqft=cand_area,
        furnishing=None if is_land_category(cand_cat) else cand.furnishing,
        parking_spaces=cand.parking_spaces,
        amenities=list(cand.amenities),
        land_use_category=cand.land_use_category,
        match_tier="near_match" if is_near else "exact_match",
        match_score=final_score,
        match_reasons=reasons,
        unmatched_preferences=unmatched,
        relaxation_notes=relaxations,
    )


def rank_property_candidates(
    requirements: PropertySearchRequirements,
    candidates: Sequence[PropertyListingCandidate | Mapping[str, Any]],
    *,
    max_exact: int = 20,
    max_near: int = 10,
) -> tuple[list[RankedPropertyRecommendation], list[RankedPropertyRecommendation]]:
    """Filter and rank sanitized candidate listings into exact matches and near matches."""
    exact: list[RankedPropertyRecommendation] = []
    near: list[RankedPropertyRecommendation] = []

    for raw in candidates:
        cand = (
            raw
            if isinstance(raw, PropertyListingCandidate)
            else PropertyListingCandidate.model_validate(raw)
        )
        ranked = _evaluate_candidate(requirements, cand)
        if ranked is None:
            continue
        if ranked.match_tier == "exact_match":
            exact.append(ranked)
        else:
            near.append(ranked)

    exact.sort(key=lambda r: (-r.match_score, r.property_id))
    near.sort(key=lambda r: (-r.match_score, r.property_id))
    return exact[:max_exact], near[:max_near]


def discover_and_rank_properties(
    user_query: str,
    *,
    active_tab: str,
    candidates: Sequence[PropertyListingCandidate | Mapping[str, Any]],
    conversation_context: Optional[str] = None,
    llm: Optional[Any] = None,
    max_exact: int = 20,
    max_near: int = 10,
) -> PropertyDiscoveryMatchResult:
    """Run Agent 1 Phase 1 extraction + Phase 2 grounded ranking across DB candidates."""
    ext = extract_property_search_requirements(
        user_query,
        active_tab=active_tab,
        conversation_context=conversation_context,
        llm=llm,
    )
    if not ext.success or ext.requirements is None or ext.intent_conflict.has_conflict:
        return PropertyDiscoveryMatchResult(
            success=ext.success,
            active_tab=ext.active_tab,
            normalized_listing_type=ext.normalized_listing_type,
            requirements=ext.requirements,
            intent_conflict=ext.intent_conflict,
            exact_matches=[],
            near_matches=[],
            total_candidates_evaluated=0,
            clarification_questions=ext.clarification_questions,
            warnings=ext.warnings,
            error_code=ext.error_code,
            error_message=ext.error_message,
        )

    exact, near = rank_property_candidates(
        ext.requirements,
        candidates,
        max_exact=max_exact,
        max_near=max_near,
    )
    return PropertyDiscoveryMatchResult(
        success=True,
        active_tab=ext.active_tab,
        normalized_listing_type=ext.normalized_listing_type,
        requirements=ext.requirements,
        intent_conflict=ext.intent_conflict,
        exact_matches=exact,
        near_matches=near,
        total_candidates_evaluated=len(candidates),
        clarification_questions=ext.clarification_questions,
        warnings=ext.warnings,
        error_code=ext.error_code,
        error_message=ext.error_message,
    )
