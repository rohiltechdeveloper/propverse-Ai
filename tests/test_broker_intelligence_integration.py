"""End-to-end integration tests connecting Lead Agent, Listing Agent, Discovery Agent, and contracts."""

from __future__ import annotations

from unittest.mock import patch

from agents.broker import (
    analyze_broker_enquiry,
    analyze_broker_listing,
    match_client_to_properties,
)
from agents.property_discovery.matching_service import rank_property_candidates
from schemas.broker_schema import LeadIntelligenceResult, ListingIntelligenceResult


def test_broker_lead_listing_and_discovery_end_to_end_integration():
    # 1. Lead Agent produces validated output from natural-language buyer enquiry
    lead_res = analyze_broker_enquiry(
        {
            "enquiry_id": 9001,
            "enquiry_message": "Want to buy a 2BHK apartment in Dubai Marina budget up to AED 2.2M within 30 days.",
            "budget_currency": "AED",
            "source_channel": "portal",
        },
        use_mock=True,
    )
    assert isinstance(lead_res, LeadIntelligenceResult)
    assert lead_res.intent == "BUY"
    assert lead_res.priority == "HIGH"

    # Convert validated lead intelligence output into authorized client requirement record (backend role)
    authorized_client = {
        "client_reference": "client-from-lead-9001",
        "enquiry_id": lead_res.enquiry_id,
        "assigned_broker_id": 25,
        "broker_assignment_active": True,
        "intent": lead_res.intent,
        "min_budget": lead_res.extracted_requirements.budget_min,
        "max_budget": lead_res.extracted_requirements.budget_max,
        "currency": lead_res.extracted_requirements.currency,
        "preferred_location": lead_res.extracted_requirements.preferred_location,
        "property_type": lead_res.extracted_requirements.normalized_category,
        "bedrooms": lead_res.extracted_requirements.bedrooms,
    }

    sale_listing = {
        "property_id": 801,
        "purpose": "SALE",
        "property_type": "apartment",
        "bedrooms": 2,
        "bathrooms": 2,
        "built_up_area": 1300,
        "area_unit": "sqft",
        "locality": "Dubai Marina",
        "asking_price": 2150000,
        "currency": "AED",
        "is_available": True,
        "is_published": True,
        "broker_id": 25,
        "active_assigned_broker_ids": [25],
    }

    # 2 & 3. Listing Agent produces validated output AND calls existing Property Discovery Agent
    with patch(
        "agents.broker.discovery_adapter.rank_property_candidates",
        wraps=rank_property_candidates,
    ) as spy_discovery:
        listing_res = analyze_broker_listing(
            sale_listing,
            clients=[authorized_client],
            use_mock=True,
        )
        assert spy_discovery.call_count == 1

    assert isinstance(listing_res, ListingIntelligenceResult)
    assert listing_res.processing_status == "completed"
    assert len(listing_res.matching_clients) == 1
    assert listing_res.matching_clients[0].client_reference == "client-from-lead-9001"
    assert listing_res.matching_clients[0].match_tier == "exact_match"

    # 4 & 5. Repeated invocations remain stateless and consistent; reverse adapter works cleanly
    lead_res_2 = analyze_broker_enquiry(
        {"enquiry_id": 9001, "enquiry_message": "Rent 1BHK in Business Bay AED 90000.", "budget_currency": "AED"},
        use_mock=True,
    )
    assert lead_res_2.intent == "RENT"

    exact, near, warnings = match_client_to_properties(
        authorized_client,
        [sale_listing],
        broker_id=25,
    )
    assert len(exact) == 1
    assert exact[0].property_id == 801
    assert near == []
