"""Comprehensive Phase 3 tests for Broker Listing Intelligence & Property Discovery Integration."""

from __future__ import annotations

from typing import Any
from unittest.mock import MagicMock

import pytest

from agents.broker.listing_intelligence_agent import analyze_broker_listing
from schemas.broker_schema import (
    BrokerAIExecutionError,
    ListingIntelligenceResult,
    ListingLLMOutput,
)


def _mock_listing_llm(output: ListingLLMOutput | Exception):
    llm = MagicMock()

    def _with_structured(schema_cls, **kwargs):
        runner = MagicMock()

        def _invoke(messages):
            if isinstance(output, Exception):
                raise output
            return output

        runner.invoke.side_effect = _invoke
        return runner

    llm.with_structured_output.side_effect = _with_structured
    return llm


def _complete_sale_property(**overrides: Any) -> dict[str, Any]:
    base: dict[str, Any] = {
        "property_id": 501,
        "title": "Marina Gate 2BR",
        "category": "residential",
        "purpose": "SALE",
        "property_type": "apartment",
        "bedrooms": 2,
        "bathrooms": 2,
        "built_up_area": 1350,
        "area_unit": "sqft",
        "location": "Dubai",
        "locality": "Dubai Marina",
        "amenities": ["Parking", "Gym", "Balcony"],
        "furnishing_status": "semi_furnished",
        "property_condition": "well-maintained",
        "description": "Corner unit with balcony",
        "available_from": "2027-02-01",
        "is_available": True,
        "is_published": True,
        "asking_price": 2100000,
        "currency": "AED",
        "broker_id": 10,
        "active_assigned_broker_ids": [10],
    }
    base.update(overrides)
    return base


# 1, 4, 6, 7. Complete sale property listing, description & grounded highlights
def test_complete_sale_property_listing_description_and_highlights():
    res = analyze_broker_listing(_complete_sale_property(), use_mock=True)
    assert isinstance(res, ListingIntelligenceResult)
    assert res.processing_status == "completed"
    assert "2-bedroom apartment" in res.generated_description
    assert "2,100,000" in res.generated_description
    assert any("Bedrooms: 2" in h for h in res.highlights)
    assert any("Dubai Marina" in h for h in res.highlights)
    assert res.suggested_profile_criteria["target_intent"] == "BUY"


# 2, 3. Missing optional vs insufficient data & explicit zero bedroom preservation
def test_missing_optional_fields_insufficient_data_and_zero_preservation():
    # Studio with explicit 0 bedrooms MUST keep 0 (never confuse with missing)
    studio = analyze_broker_listing(
        {
            "property_id": 502,
            "purpose": "RENT",
            "property_type": "studio",
            "bedrooms": 0,
            "bathrooms": 1,
            "locality": "JVC",
            "rental_amount": 55000,
            "currency": "AED",
        },
        use_mock=True,
    )
    assert any("Bedrooms: 0" in h for h in studio.highlights)
    assert not any(m.field == "bedrooms" for m in studio.missing_information)
    assert any(m.field == "built_up_area" for m in studio.missing_information)

    # Severely incomplete listing marks insufficient_data without inventing attributes
    sparse = analyze_broker_listing(
        {
            "property_id": 503,
            "purpose": "SALE",
        },
        use_mock=True,
    )
    assert sparse.processing_status == "insufficient_data"
    missing_fields = {m.field for m in sparse.missing_information}
    assert {"category_and_property_type", "built_up_area", "locality", "asking_price"}.issubset(
        missing_fields
    )


# 5. Rental property
def test_rental_property_listing():
    res = analyze_broker_listing(
        _complete_sale_property(
            property_id=504,
            purpose="RENT",
            asking_price=None,
            rental_amount=135000,
        ),
        use_mock=True,
    )
    assert "for rent" in res.generated_description.lower()
    assert "135,000" in res.generated_description
    assert res.suggested_profile_criteria["target_intent"] == "RENT"


# 8. Unsupported claim prevention (LLM hallucinating unverified availability or valuation)
def test_unsupported_claim_prevention_replaces_hallucinated_llm_copy():
    llm = _mock_listing_llm(
        ListingLLMOutput(
            generated_description=(
                "This luxury home is available immediately and DLD approved with estimated market value AED 5M!"
            ),
            concise_description="Available immediately.",
            highlights=["Luxury finish"],
        )
    )
    res = analyze_broker_listing(
        _complete_sale_property(is_available=None, available_from=None),
        llm=llm,
    )
    assert any("replaced with grounded description" in w.lower() for w in res.warnings)
    assert "estimated market value" not in res.generated_description.lower()
    assert "available immediately" not in res.generated_description.lower()


# 9, 10, 11, 12, 13, 19. Discovery integration, sale/rent mismatch, budget, location, RBAC, privacy
def test_discovery_integration_constraints_rbac_and_privacy():
    clients = [
        # Valid exact BUY match (Broker 10)
        {
            "client_reference": "client-101",
            "enquiry_id": 1,
            "assigned_broker_id": 10,
            "broker_assignment_active": True,
            "intent": "BUY",
            "max_budget": 2200000,
            "currency": "AED",
            "preferred_location": "Dubai Marina",
            "property_type": "apartment",
            "bedrooms": 2,
        },
        # Rental client MUST NEVER match a SALE listing
        {
            "client_reference": "client-rent-102",
            "enquiry_id": 2,
            "assigned_broker_id": 10,
            "broker_assignment_active": True,
            "intent": "RENT",
            "max_budget": 150000,
            "currency": "AED",
            "preferred_location": "Dubai Marina",
            "property_type": "apartment",
            "bedrooms": 2,
        },
        # Severe budget mismatch MUST NOT match (1.0M vs 2.1M asking price)
        {
            "client_reference": "client-lowbudget-103",
            "enquiry_id": 3,
            "assigned_broker_id": 10,
            "broker_assignment_active": True,
            "intent": "BUY",
            "max_budget": 1000000,
            "currency": "AED",
            "preferred_location": "Dubai Marina",
            "property_type": "apartment",
            "bedrooms": 2,
        },
        # Cross-broker private client (Broker 99) MUST NOT be exposed
        {
            "client_reference": "other.broker.client@example.com",
            "enquiry_id": 4,
            "assigned_broker_id": 99,
            "broker_assignment_active": True,
            "intent": "BUY",
            "max_budget": 2500000,
            "currency": "AED",
            "preferred_location": "Dubai Marina",
            "property_type": "apartment",
            "bedrooms": 2,
        },
        # Inactive assignment MUST NOT match
        {
            "client_reference": "client-inactive-assign-105",
            "enquiry_id": 5,
            "assigned_broker_id": 10,
            "broker_assignment_active": False,
            "intent": "BUY",
            "max_budget": 2500000,
            "currency": "AED",
        },
    ]

    res = analyze_broker_listing(_complete_sale_property(), clients=clients, use_mock=True)
    matched_refs = [m.client_reference for m in res.matching_clients]
    assert matched_refs == ["client-101"]
    assert res.matching_clients[0].match_tier == "exact_match"
    assert "other.broker.client@example.com" not in str(res.model_dump())

    # Active broker assignment gate on property itself: unassigned broker gets zero matches
    blocked = analyze_broker_listing(
        _complete_sale_property(broker_id=77, active_assigned_broker_ids=[10]),
        clients=clients,
        use_mock=True,
    )
    assert blocked.matching_clients == []
    assert any("active assignment" in w.lower() for w in blocked.warnings)


# 14 & 15. No suitable matching clients & empty client list
def test_no_matches_and_empty_clients():
    empty_res = analyze_broker_listing(_complete_sale_property(), clients=[], use_mock=True)
    assert empty_res.matching_clients == []

    no_fit_res = analyze_broker_listing(
        _complete_sale_property(asking_price=9_000_000),
        clients=[
            {
                "client_reference": "client-200",
                "assigned_broker_id": 10,
                "broker_assignment_active": True,
                "intent": "BUY",
                "max_budget": 1_000_000,
                "currency": "AED",
            }
        ],
        use_mock=True,
    )
    assert no_fit_res.matching_clients == []
    assert any("no suitable matching clients" in w.lower() for w in no_fit_res.warnings)


# 16, 17, 18, 20. Discovery Agent failure, invalid LLM output, mock execution, no fake clients
def test_discovery_failure_and_invalid_llm_output():
    def _broken_discovery(req, cands):
        raise RuntimeError("Discovery index unreachable gsk_secret_token_999")

    partial = analyze_broker_listing(
        _complete_sale_property(),
        clients=[
            {
                "client_reference": "client-300",
                "assigned_broker_id": 10,
                "broker_assignment_active": True,
                "intent": "BUY",
                "max_budget": 2500000,
                "currency": "AED",
            }
        ],
        use_mock=True,
        discovery_agent=_broken_discovery,
    )
    assert partial.processing_status == "partial_failure"
    assert partial.matching_clients == []
    assert not any("gsk_" in w for w in partial.warnings)
    assert any("discovery matching failed" in w.lower() for w in partial.warnings)

    bad_llm = _mock_listing_llm(ValueError("Malformed JSON"))
    with pytest.raises(BrokerAIExecutionError):
        analyze_broker_listing(_complete_sale_property(), llm=bad_llm, max_retries=1)
