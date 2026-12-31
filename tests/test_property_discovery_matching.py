"""Unit & integration tests for Property Discovery Agent 1 Phase 2 matching and ranking."""

from __future__ import annotations

from unittest.mock import MagicMock

from agents import discover_and_rank_properties
from schemas import PropertyListingCandidate
from schemas.property_discovery_schema import PropertyRequirementLLMOutput


def _mock_llm(output: PropertyRequirementLLMOutput) -> MagicMock:
    client = MagicMock()
    s = MagicMock()
    s.invoke.return_value = output
    client.with_structured_output.return_value = s
    return client


def _sample_candidates() -> list[PropertyListingCandidate]:
    return [
        PropertyListingCandidate(
            property_id=101,
            title="Marina Heights 2BR Sale",
            listing_type="sale",
            property_category="apartment",
            status="available",
            location="Dubai Marina",
            community="Dubai Marina",
            city="Dubai",
            sale_price=950_000.0,
            currency="AED",
            budget_period="total_price",
            bedrooms=2,
            bathrooms=2,
            area_sqft=1250.0,
            furnishing="semi_furnished",
            parking_spaces=1,
            amenities=["Balcony", "Gym", "Swimming pool"],
            is_published=True,
        ),
        PropertyListingCandidate(
            property_id=102,
            title="Marina Over-Budget 2BR",
            listing_type="sale",
            property_category="apartment",
            status="available",
            location="Dubai Marina",
            community="Dubai Marina",
            city="Dubai",
            sale_price=1_100_000.0,  # +10% above 1M -> near_match
            currency="AED",
            budget_period="total_price",
            bedrooms=2,
            bathrooms=2,
            area_sqft=1300.0,
            is_published=True,
        ),
        PropertyListingCandidate(
            property_id=103,
            title="Marina 2BR Rental Only",
            listing_type="rent",
            property_category="apartment",
            status="available",
            location="Dubai Marina",
            community="Dubai Marina",
            city="Dubai",
            rent_amount=95_000.0,
            currency="AED",
            budget_period="annual",
            bedrooms=2,
            bathrooms=2,
            area_sqft=1200.0,
            is_published=True,
        ),
        PropertyListingCandidate(
            property_id=104,
            title="Unpublished Draft Apartment",
            listing_type="sale",
            property_category="apartment",
            status="available",
            location="Dubai Marina",
            community="Dubai Marina",
            sale_price=900_000.0,
            bedrooms=2,
            is_published=False,
        ),
        PropertyListingCandidate(
            property_id=105,
            title="Al Quoz Logistics Warehouse",
            listing_type="rent",
            property_category="warehouse",
            status="available",
            location="Al Quoz",
            community="Al Quoz",
            city="Dubai",
            rent_amount=220_000.0,
            currency="AED",
            budget_period="annual",
            area_sqft=10_763.91,  # ~1000 sqm
            parking_spaces=4,
            is_published=True,
        ),
        PropertyListingCandidate(
            property_id=106,
            title="Dubai South Commercial Plot",
            listing_type="sale",
            property_category="commercial_plot",
            status="available",
            location="Dubai South",
            community="Dubai South",
            city="Dubai",
            sale_price=8_500_000.0,
            currency="AED",
            plot_area_sqft=15_000.0,
            land_use_category="commercial",
            is_published=True,
        ),
    ]


def test_buy_tab_returns_only_sale_matches_and_ranks_exact_over_near_match() -> None:
    llm = _mock_llm(
        PropertyRequirementLLMOutput(
            property_category="apartment",
            bedrooms=2,
            location="Dubai Marina",
            max_budget=1_000_000.0,
            currency="AED",
            confidence_score=0.95,
        )
    )
    res = discover_and_rank_properties(
        "Find a 2-bedroom apartment in Dubai Marina under 1 million AED with gym",
        active_tab="buy",
        candidates=_sample_candidates(),
        llm=llm,
    )
    assert res.success is True
    assert res.normalized_listing_type == "sale"
    assert [m.property_id for m in res.exact_matches] == [101]
    assert [m.property_id for m in res.near_matches] == [102]
    # Rental #103 and unpublished #104 never appear
    all_ids = {m.property_id for m in res.exact_matches + res.near_matches}
    assert 103 not in all_ids and 104 not in all_ids
    assert "Within +15% of maximum budget" in res.near_matches[0].relaxation_notes


def test_rent_tab_warehouse_with_sqm_area_matches_sqft_candidate() -> None:
    llm = _mock_llm(PropertyRequirementLLMOutput(confidence_score=0.92))
    res = discover_and_rank_properties(
        "Rent warehouse in Al Quoz at least 950 sqm",
        active_tab="rent",
        candidates=_sample_candidates(),
        llm=llm,
    )
    assert res.success is True
    assert [m.property_id for m in res.exact_matches] == [105]


def test_land_search_matches_only_land_and_keeps_bedroom_fields_null() -> None:
    llm = _mock_llm(PropertyRequirementLLMOutput(confidence_score=0.94))
    res = discover_and_rank_properties(
        "Buy commercial land in Dubai South",
        active_tab="buy",
        candidates=_sample_candidates(),
        llm=llm,
    )
    assert res.success is True
    assert [m.property_id for m in res.exact_matches] == [106]
    land_match = res.exact_matches[0]
    assert land_match.bedrooms is None
    assert land_match.bathrooms is None
    assert land_match.furnishing is None


def test_tab_conflict_skips_candidate_ranking_cleanly() -> None:
    llm = _mock_llm(PropertyRequirementLLMOutput(detected_user_intent="rent"))
    res = discover_and_rank_properties(
        "I want to rent a warehouse in Al Quoz",
        active_tab="buy",
        candidates=_sample_candidates(),
        llm=llm,
    )
    assert res.success is False
    assert res.error_code == "TAB_INTENT_CONFLICT"
    assert res.exact_matches == []
    assert res.near_matches == []


def test_dubai_marina_search_ranks_nearby_above_unrelated_dubai_districts() -> None:
    cands = [
        PropertyListingCandidate(
            property_id=201,
            title="Marina Tower 2BR",
            listing_type="sale",
            property_category="apartment",
            status="available",
            location="Dubai Marina",
            community="Dubai Marina",
            city="Dubai",
            sale_price=950_000.0,
            currency="AED",
            bedrooms=2,
            is_published=True,
        ),
        PropertyListingCandidate(
            property_id=202,
            title="JLT Cluster D 2BR",
            listing_type="sale",
            property_category="apartment",
            status="available",
            location="JLT",
            community="Jumeirah Lake Towers",
            city="Dubai",
            sale_price=950_000.0,
            currency="AED",
            bedrooms=2,
            is_published=True,
        ),
        PropertyListingCandidate(
            property_id=203,
            title="Deira Creekside 2BR",
            listing_type="sale",
            property_category="apartment",
            status="available",
            location="Deira",
            community="Deira",
            city="Dubai",
            sale_price=950_000.0,
            currency="AED",
            bedrooms=2,
            is_published=True,
        ),
    ]
    llm = _mock_llm(PropertyRequirementLLMOutput(confidence_score=0.95))
    res = discover_and_rank_properties(
        "Buy 2 bedroom apartment in Dubai Marina under 1M AED",
        active_tab="buy",
        candidates=cands,
        llm=llm,
    )
    assert res.success is True
    assert [m.property_id for m in res.exact_matches] == [201]
    assert [m.property_id for m in res.near_matches] == [202, 203]
    jlt_match, deira_match = res.near_matches
    assert "Nearby community" in jlt_match.relaxation_notes[0]
    assert "Located in Deira" in deira_match.relaxation_notes[0]
    assert jlt_match.match_score > deira_match.match_score


def test_area_near_match_penalizes_score_below_exact_area() -> None:
    cands = [
        PropertyListingCandidate(
            property_id=301,
            title="Exact Area Warehouse",
            listing_type="rent",
            property_category="warehouse",
            status="available",
            location="Al Quoz",
            community="Al Quoz",
            city="Dubai",
            rent_amount=200_000.0,
            currency="AED",
            area_sqft=1000.0,
            is_published=True,
        ),
        PropertyListingCandidate(
            property_id=302,
            title="Slightly Smaller Warehouse",
            listing_type="rent",
            property_category="warehouse",
            status="available",
            location="Al Quoz",
            community="Al Quoz",
            city="Dubai",
            rent_amount=200_000.0,
            currency="AED",
            area_sqft=900.0,  # within -15% of 1000 sqft
            is_published=True,
        ),
    ]
    llm = _mock_llm(PropertyRequirementLLMOutput(confidence_score=0.95))
    res = discover_and_rank_properties(
        "Rent warehouse in Al Quoz at least 1000 sqft",
        active_tab="rent",
        candidates=cands,
        llm=llm,
    )
    assert res.success is True
    assert [m.property_id for m in res.exact_matches] == [301]
    assert [m.property_id for m in res.near_matches] == [302]
    assert res.near_matches[0].match_score < res.exact_matches[0].match_score
    assert "Slightly below requested minimum area" in res.near_matches[0].relaxation_notes
