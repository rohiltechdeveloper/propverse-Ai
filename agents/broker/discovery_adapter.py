"""Thin integration adapter reusing Agent 1 (Property Discovery & Recommendation) matching logic."""

from __future__ import annotations

from typing import Any, Callable, Mapping, Optional, Sequence

from agents.broker.security import redact_contact_reference, sanitize_broker_error
from agents.property_discovery.matching_service import rank_property_candidates
from schemas.broker_schema import (
    AuthorizedClientRequirementInput,
    MatchedClientRecommendation,
    PropertyListingInput,
)
from schemas.property_discovery_schema import (
    PropertyListingCandidate,
    PropertySearchRequirements,
    RankedPropertyRecommendation,
    is_land_category,
    normalize_property_category,
)

DiscoveryRankCallable = Callable[
    [PropertySearchRequirements, Sequence[PropertyListingCandidate]],
    tuple[list[RankedPropertyRecommendation], list[RankedPropertyRecommendation]],
]


def _resolve_discovery_callable(discovery_agent: Optional[Any]) -> DiscoveryRankCallable:
    """Resolve existing Property Discovery ranking function or injected adapter."""
    if discovery_agent is None:
        return rank_property_candidates
    if callable(discovery_agent):
        return discovery_agent
    rank_attr = getattr(discovery_agent, "rank_property_candidates", None)
    if callable(rank_attr):
        return rank_attr
    raise TypeError(
        "discovery_agent must be callable or expose a callable `rank_property_candidates` method."
    )


def convert_property_input_to_candidate(
    prop: PropertyListingInput,
) -> tuple[PropertyListingCandidate, list[str]]:
    """Map validated `PropertyListingInput` to Agent 1 `PropertyListingCandidate` without fabrication."""
    warnings: list[str] = []

    raw_type = prop.property_type or prop.category
    norm_cat = normalize_property_category(raw_type) or "unknown"
    is_land = is_land_category(norm_cat)

    area_sqft: Optional[float] = None
    if prop.built_up_area is not None:
        area_sqft = (
            prop.built_up_area * 10.76391
            if prop.area_unit == "sqm"
            else float(prop.built_up_area)
        )

    listing_type = "sale" if prop.purpose == "SALE" else "rent"
    if prop.is_available is False:
        cand_status = "unavailable"
        warnings.append("Property source record is marked unavailable; client matches disabled.")
    elif prop.is_available is True or prop.available_from:
        cand_status = "available"
    else:
        cand_status = "available"
        warnings.append(
            "Property availability is not explicitly confirmed on source record; verify before confirming."
        )

    amenities = list(dict.fromkeys([*prop.amenities, *prop.additional_features]))
    title = (
        prop.title
        or f"{norm_cat.replace('_', ' ').title()} in {prop.locality or prop.location or 'Listing #' + str(prop.property_id)}"
    )

    candidate = PropertyListingCandidate(
        property_id=prop.property_id,
        title=title[:255],
        listing_type=listing_type,
        property_category=norm_cat,
        raw_property_type=raw_type,
        status=cand_status,
        location=prop.location or prop.locality,
        city="Dubai" if prop.location and "dubai" in prop.location.lower() else None,
        community=prop.locality or prop.location,
        neighbourhood=prop.locality,
        sale_price=prop.asking_price if listing_type == "sale" else None,
        rent_amount=prop.rental_amount if listing_type == "rent" else None,
        currency=prop.currency,
        bedrooms=None if is_land else prop.bedrooms,
        bathrooms=None if is_land else prop.bathrooms,
        area_sqft=None if is_land else area_sqft,
        plot_area_sqft=area_sqft if is_land else None,
        furnishing=None if is_land else prop.furnishing_status,
        amenities=amenities,
        is_published=prop.is_published,
    )
    return candidate, warnings


def convert_client_to_search_requirements(
    client: AuthorizedClientRequirementInput,
) -> Optional[PropertySearchRequirements]:
    """Convert an authorized client requirement into Agent 1 `PropertySearchRequirements`.

    Returns None when intent is UNKNOWN so BUY/RENT boundaries are never guessed.
    """
    if client.intent == "UNKNOWN":
        return None
    listing_type = "sale" if client.intent == "BUY" else "rent"

    norm_cat = normalize_property_category(client.property_type) if client.property_type else None
    pref_locs = list(client.preferred_locations)
    if client.preferred_location and client.preferred_location not in pref_locs:
        pref_locs.insert(0, client.preferred_location)

    return PropertySearchRequirements(
        listing_type=listing_type,
        property_category=norm_cat,  # type: ignore[arg-type]
        location=client.preferred_location,
        community=client.preferred_location,
        preferred_locations=pref_locs,
        min_budget=client.min_budget,
        max_budget=client.max_budget,
        currency=client.currency,
        bedrooms=client.bedrooms,
        bathrooms=client.bathrooms,
        minimum_area=client.minimum_area_sqft,
        maximum_area=client.maximum_area_sqft,
        area_unit="sqft" if (client.minimum_area_sqft or client.maximum_area_sqft) else None,
        furnishing=client.furnishing,
        amenities=list(client.amenities),
    )


def _derive_matching_fields(ranked: RankedPropertyRecommendation) -> list[str]:
    fields: list[str] = ["listing_purpose"]
    joined = " ".join(ranked.match_reasons).lower()
    if "category" in joined:
        fields.append("property_type")
    if "located in" in joined or "in dubai" in joined:
        fields.append("location")
    if "budget" in joined:
        fields.append("budget")
    if "bedroom" in joined:
        fields.append("bedrooms")
    if "bathroom" in joined:
        fields.append("bathrooms")
    if "area " in joined:
        fields.append("area")
    if "furnishing" in joined:
        fields.append("furnishing")
    if "amenities" in joined:
        fields.append("amenities")
    return fields


def find_matching_clients_for_property(
    prop: PropertyListingInput,
    clients: Sequence[AuthorizedClientRequirementInput | Mapping[str, Any]],
    *,
    discovery_agent: Optional[Any] = None,
) -> tuple[list[MatchedClientRecommendation], list[str]]:
    """Find grounded matching clients for a property using the existing Property Discovery Agent."""
    if prop.active_assigned_broker_ids is not None:
        if prop.broker_id is None or prop.broker_id not in prop.active_assigned_broker_ids:
            return [], [
                "Broker does not hold an active assignment on this property; matching skipped."
            ]

    candidate, warnings = convert_property_input_to_candidate(prop)
    if candidate.status != "available":
        return [], warnings
    if not candidate.is_published:
        warnings.append("Property listing is unpublished; no public client matches returned.")
        return [], warnings

    rank_fn = _resolve_discovery_callable(discovery_agent)
    scored_matches: list[tuple[float, MatchedClientRecommendation]] = []
    skipped_privacy_or_inactive = 0

    for raw_client in clients:
        client = (
            raw_client
            if isinstance(raw_client, AuthorizedClientRequirementInput)
            else AuthorizedClientRequirementInput.model_validate(raw_client)
        )
        if str(client.client_status).strip().lower() != "active":
            skipped_privacy_or_inactive += 1
            continue
        if not client.broker_assignment_active:
            skipped_privacy_or_inactive += 1
            continue
        if (
            prop.broker_id is not None
            and client.assigned_broker_id is not None
            and client.assigned_broker_id != prop.broker_id
        ):
            skipped_privacy_or_inactive += 1
            continue

        req = convert_client_to_search_requirements(client)
        if req is None:
            continue

        # Strictly reuse existing Property Discovery matching & ranking function
        exact, near = rank_fn(req, [candidate])
        top = exact[0] if exact else (near[0] if near else None)
        if top is None:
            continue

        safe_ref = redact_contact_reference(client.client_reference) or "[REDACTED_CLIENT]"
        matched = MatchedClientRecommendation(
            client_reference=safe_ref,
            enquiry_id=client.enquiry_id,
            match_tier=top.match_tier,
            matching_fields=_derive_matching_fields(top),
            match_reasons=list(top.match_reasons),
            unmatched_preferences=list(top.unmatched_preferences),
            relaxation_notes=list(top.relaxation_notes),
        )
        # Sort internally using existing Discovery score; do not expose invented confidence %
        priority_bonus = 1000.0 if top.match_tier == "exact_match" else 0.0
        scored_matches.append((priority_bonus + top.match_score, matched))

    if skipped_privacy_or_inactive > 0:
        warnings.append(
            f"Excluded {skipped_privacy_or_inactive} inactive or cross-broker client record(s)."
        )

    scored_matches.sort(key=lambda pair: (-pair[0], pair[1].client_reference))
    return [pair[1] for pair in scored_matches], warnings


def match_client_to_properties(
    client: AuthorizedClientRequirementInput | Mapping[str, Any],
    properties: Sequence[PropertyListingInput | PropertyListingCandidate | Mapping[str, Any]],
    *,
    broker_id: Optional[int] = None,
    discovery_agent: Optional[Any] = None,
) -> tuple[list[RankedPropertyRecommendation], list[RankedPropertyRecommendation], list[str]]:
    """Reverse adapter for `client.requirements.updated`: match an authorized client to properties."""
    validated_client = (
        client
        if isinstance(client, AuthorizedClientRequirementInput)
        else AuthorizedClientRequirementInput.model_validate(client)
    )
    if not validated_client.broker_assignment_active or str(validated_client.client_status).lower() != "active":
        return [], [], ["Client requirement record is inactive or lacks active broker assignment."]

    req = convert_client_to_search_requirements(validated_client)
    if req is None:
        return [], [], ["Client intent is UNKNOWN; cannot match properties without BUY/RENT intent."]

    candidates: list[PropertyListingCandidate] = []
    warnings: list[str] = []
    for item in properties:
        if isinstance(item, PropertyListingCandidate):
            candidates.append(item)
        else:
            prop = (
                item
                if isinstance(item, PropertyListingInput)
                else PropertyListingInput.model_validate(item)
            )
            if broker_id is not None and prop.active_assigned_broker_ids is not None:
                if broker_id not in prop.active_assigned_broker_ids:
                    continue
            if broker_id is not None and prop.broker_id is not None and prop.broker_id != broker_id:
                continue
            cand, cand_warnings = convert_property_input_to_candidate(prop)
            candidates.append(cand)
            for w in cand_warnings:
                if w not in warnings:
                    warnings.append(w)

    rank_fn = _resolve_discovery_callable(discovery_agent)
    try:
        exact, near = rank_fn(req, candidates)
        return exact, near, warnings
    except Exception as exc:
        return [], [], [f"Discovery matching error: {sanitize_broker_error(str(exc))}"]
