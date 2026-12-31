"""FastAPI integration tests for Property Discovery Agent 1 (Buy/Rent, Villa, Apartment, Commercial, Land, Metadata & Privacy)."""

from __future__ import annotations

import pytest

from app.models import Property, PropertyStatus, Role, Unit, User
from app.owner_manager_models import PropertyDetailMeta, UnitDetailMeta
from app.security import create_token, hash_password
from app.services import ai_discovery_service


def _auth_header(user: User) -> dict[str, str]:
    token = create_token(user.id, user.role.value)
    return {"Authorization": f"Bearer {token}"}


def _seed_discovery_catalog(db_session):
    owner = User(
        name="Private Owner",
        email="secret.owner@example.com",
        phone="+971509998888",
        password_hash=hash_password("pass1234"),
        role=Role.owner,
    )
    seeker = User(
        name="Seeker User",
        email="seeker@example.com",
        password_hash=hash_password("pass1234"),
        role=Role.tenant,
    )
    db_session.add_all([owner, seeker])
    db_session.flush()

    sale_apt = Property(
        title="Dubai Marina 2BR Residence",
        property_type="apartment",
        area="Dubai Marina",
        bedrooms=2,
        bathrooms=2,
        rent_amount=0,
        sale_price=950_000,
        currency="AED",
        listing_type="sale",
        budget_period="total_price",
        area_sqft=1280,
        furnishing="semi_furnished",
        parking_spaces=1,
        amenities_json=["Gym", "Swimming pool", "Balcony"],
        status=PropertyStatus.available,
        is_published=True,
        owner_id=owner.id,
    )
    rent_apt = Property(
        title="Dubai Marina 2BR Annual Lease",
        property_type="apartment",
        area="Dubai Marina",
        bedrooms=2,
        bathrooms=2,
        rent_amount=95_000,
        sale_price=None,
        currency="AED",
        listing_type="rent",
        budget_period="annual",
        area_sqft=1200,
        status=PropertyStatus.available,
        is_published=True,
        owner_id=owner.id,
    )
    sale_villa = Property(
        title="Dubai Hills Luxury Villa",
        property_type="Luxury Villa",
        area="Dubai Hills",
        bedrooms=5,
        bathrooms=6,
        rent_amount=0,
        sale_price=6_200_000,
        currency="AED",
        listing_type="sale",
        budget_period="total_price",
        area_sqft=None,
        status=PropertyStatus.available,
        is_published=True,
        owner_id=owner.id,
    )
    rent_office = Property(
        title="Business Bay Commercial Tower",
        property_type="Commercial",
        area="Business Bay",
        bedrooms=0,
        rent_amount=160_000,
        currency="AED",
        listing_type="rent",
        budget_period="annual",
        area_sqft=1400,
        status=PropertyStatus.available,
        is_published=True,
        owner_id=owner.id,
    )
    sale_land = Property(
        title="Dubai South Commercial Plot",
        property_type="commercial_plot",
        area="Dubai South",
        bedrooms=0,
        rent_amount=0,
        sale_price=7_500_000,
        currency="AED",
        listing_type="sale",
        budget_period="total_price",
        area_sqft=18_000,
        land_use_category="commercial",
        status=PropertyStatus.available,
        is_published=True,
        owner_id=owner.id,
    )
    unpublished_sale = Property(
        title="Hidden Internal Sale Listing",
        property_type="apartment",
        area="Dubai Marina",
        bedrooms=2,
        rent_amount=0,
        sale_price=800_000,
        listing_type="sale",
        status=PropertyStatus.available,
        is_published=False,
        owner_id=owner.id,
    )
    rented_warehouse = Property(
        title="Occupied Al Quoz Warehouse",
        property_type="warehouse",
        area="Al Quoz",
        rent_amount=200_000,
        listing_type="rent",
        status=PropertyStatus.rented,
        is_published=True,
        owner_id=owner.id,
    )
    db_session.add_all(
        [
            sale_apt,
            rent_apt,
            sale_villa,
            rent_office,
            sale_land,
            unpublished_sale,
            rented_warehouse,
        ]
    )
    db_session.flush()

    # Real `property_details` metadata (including sensitive fields that must never leak)
    db_session.add_all(
        [
            PropertyDetailMeta(
                property_id=sale_apt.id,
                district="Dubai Marina",
                master_community="Emaar",
                ownership_scope="single_unit",
                total_area_sqft=99999,
                title_deed_number="DLD-SECRET-DEED-001",
                security_desk_phone="+971500001111",
            ),
            PropertyDetailMeta(
                property_id=sale_villa.id,
                district="Dubai Hills Estate",
                master_community="Emaar",
                ownership_scope="full_building",
                total_area_sqft=5400,  # Fallback when properties.area_sqft is None
                title_deed_number="DLD-SECRET-DEED-VILLA",
                security_desk_phone="+971500002222",
            ),
        ]
    )

    # Real `units` + `unit_details` metadata refining Commercial -> Office
    u1 = Unit(property_id=rent_office.id, unit_number="1204", floor=12)
    db_session.add(u1)
    db_session.flush()
    db_session.add(UnitDetailMeta(unit_id=u1.id, unit_type="Office", condition="good"))

    db_session.commit()
    return owner, seeker


@pytest.fixture(autouse=True)
def _reset_rate_limit():
    ai_discovery_service.reset_discovery_rate_limiter()
    yield
    ai_discovery_service.reset_discovery_rate_limiter()


def test_buy_tab_apartment_returns_only_sale_matches_and_omits_owner_pii(
    client, db_session, monkeypatch
) -> None:
    owner, seeker = _seed_discovery_catalog(db_session)
    monkeypatch.setenv("GROQ_API_KEY", "")

    resp = client.post(
        "/api/v1/discovery/search",
        json={
            "user_query": "2 bedroom apartment in Dubai Marina under 1 million AED with gym",
            "active_tab": "buy",
        },
        headers=_auth_header(seeker),
    )
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["success"] is True
    assert body["active_tab"] == "buy"
    assert body["normalized_listing_type"] == "sale"
    assert len(body["exact_matches"]) == 1
    m = body["exact_matches"][0]
    assert m["title"] == "Dubai Marina 2BR Residence"
    assert m["listing_type"] == "sale"
    assert m["community"] == "Dubai Marina"
    # Single unit uses properties.area_sqft (1280) rather than full building total (99999)
    assert m["area_sqft"] == 1280.0

    raw_txt = resp.text
    assert "Hidden Internal Sale Listing" not in raw_txt
    assert "Dubai Marina 2BR Annual Lease" not in raw_txt
    assert owner.email not in raw_txt
    assert owner.phone not in raw_txt
    assert "DLD-SECRET-DEED-001" not in raw_txt
    assert "+971500001111" not in raw_txt


def test_buy_tab_villa_uses_property_details_total_area_sqft_fallback(
    client, db_session, monkeypatch
) -> None:
    _, seeker = _seed_discovery_catalog(db_session)
    monkeypatch.setenv("GROQ_API_KEY", "")

    resp = client.post(
        "/api/v1/discovery/search",
        json={
            "user_query": "5 bedroom villa in Dubai Hills under 7M AED",
            "active_tab": "buy",
        },
        headers=_auth_header(seeker),
    )
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["success"] is True
    assert len(body["exact_matches"]) == 1
    villa = body["exact_matches"][0]
    assert villa["title"] == "Dubai Hills Luxury Villa"
    assert villa["property_category"] == "villa"
    assert villa["area_sqft"] == 5400.0
    assert "DLD-SECRET-DEED-VILLA" not in resp.text


def test_rent_tab_commercial_office_uses_unit_details_refinement(
    client, db_session, monkeypatch
) -> None:
    _, seeker = _seed_discovery_catalog(db_session)
    monkeypatch.setenv("GROQ_API_KEY", "")

    resp = client.post(
        "/api/ai/property-search",
        json={
            "user_query": "Rent office in Business Bay under 200k AED per year",
            "active_tab": "rent",
        },
        headers=_auth_header(seeker),
    )
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["success"] is True
    assert body["normalized_listing_type"] == "rent"
    assert len(body["exact_matches"]) == 1
    office = body["exact_matches"][0]
    assert office["title"] == "Business Bay Commercial Tower"
    assert office["property_category"] == "office"


def test_rent_tab_apartment_returns_only_rent_matches(
    client, db_session, monkeypatch
) -> None:
    _, seeker = _seed_discovery_catalog(db_session)
    monkeypatch.setenv("GROQ_API_KEY", "")

    resp = client.post(
        "/api/ai/property-search",
        json={
            "user_query": "2-bedroom apartment in Dubai Marina below 110k AED per year",
            "active_tab": "rent",
        },
        headers=_auth_header(seeker),
    )
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["success"] is True
    assert body["normalized_listing_type"] == "rent"
    assert len(body["exact_matches"]) == 1
    assert body["exact_matches"][0]["title"] == "Dubai Marina 2BR Annual Lease"


def test_tab_conflict_returns_clarification_without_db_leak(
    client, db_session, monkeypatch
) -> None:
    _, seeker = _seed_discovery_catalog(db_session)
    monkeypatch.setenv("GROQ_API_KEY", "")

    resp = client.post(
        "/api/v1/discovery/search",
        json={
            "user_query": "I want to rent an apartment in Dubai Marina",
            "active_tab": "buy",
        },
        headers=_auth_header(seeker),
    )
    assert resp.status_code == 200
    body = resp.json()
    assert body["success"] is False
    assert body["error_code"] == "TAB_INTENT_CONFLICT"
    assert body["exact_matches"] == []
    assert "switch to the Rent tab" in body["intent_conflict"]["message"]


def test_empty_land_buy_search_matches_commercial_plot_and_null_bedrooms(
    client, db_session, monkeypatch
) -> None:
    _, seeker = _seed_discovery_catalog(db_session)
    monkeypatch.setenv("GROQ_API_KEY", "")

    resp = client.post(
        "/api/v1/discovery/search",
        json={
            "user_query": "Buy commercial land in Dubai South",
            "active_tab": "buy",
        },
        headers=_auth_header(seeker),
    )
    assert resp.status_code == 200
    body = resp.json()
    assert body["success"] is True
    assert len(body["exact_matches"]) == 1
    m = body["exact_matches"][0]
    assert m["title"] == "Dubai South Commercial Plot"
    assert m["bedrooms"] is None
    assert m["bathrooms"] is None
    assert m["furnishing"] is None


def test_invalid_active_tab_returns_422_and_unauthenticated_401(client, db_session) -> None:
    _, seeker = _seed_discovery_catalog(db_session)
    unauth = client.post(
        "/api/v1/discovery/search",
        json={"user_query": "villa in Dubai Hills", "active_tab": "buy"},
    )
    assert unauth.status_code in (401, 403)

    bad = client.post(
        "/api/v1/discovery/search",
        json={"user_query": "villa in Dubai Hills", "active_tab": "lease"},
        headers=_auth_header(seeker),
    )
    assert bad.status_code == 422


def test_incomplete_property_without_valid_price_or_category_excluded(
    client, db_session, monkeypatch
) -> None:
    owner, seeker = _seed_discovery_catalog(db_session)
    unpriced_rent = Property(
        title="Zero-Price Marina Loft",
        property_type="Apartment",
        area="Dubai Marina",
        bedrooms=1,
        rent_amount=0,
        sale_price=None,
        listing_type="rent",
        area_sqft=None,
        amenities_json=None,
        status=PropertyStatus.available,
        is_published=True,
        owner_id=owner.id,
    )
    unpriced_sale = Property(
        title="Unpriced Sale Villa",
        property_type="Luxury Villa",
        area="Dubai Hills",
        bedrooms=4,
        rent_amount=0,
        sale_price=None,
        listing_type="sale",
        status=PropertyStatus.available,
        is_published=True,
        owner_id=owner.id,
    )
    unknown_category = Property(
        title="Mystery Category Place",
        property_type="OtherSpacePlaceholder",
        area="Dubai Marina",
        bedrooms=1,
        rent_amount=90_000,
        listing_type="rent",
        status=PropertyStatus.available,
        is_published=True,
        owner_id=owner.id,
    )
    empty_location = Property(
        title="Nameless Location Loft",
        property_type="Apartment",
        area="",
        bedrooms=1,
        rent_amount=90_000,
        listing_type="rent",
        status=PropertyStatus.available,
        is_published=True,
        owner_id=owner.id,
    )
    db_session.add_all([unpriced_rent, unpriced_sale, unknown_category, empty_location])
    db_session.commit()
    monkeypatch.setenv("GROQ_API_KEY", "")

    rent_resp = client.post(
        "/api/v1/discovery/search",
        json={
            "user_query": "1 bedroom apartment in Dubai Marina under 120k AED",
            "active_tab": "rent",
        },
        headers=_auth_header(seeker),
    )
    assert rent_resp.status_code == 200, rent_resp.text
    for bad_title in ("Zero-Price Marina Loft", "Mystery Category Place", "Nameless Location Loft"):
        assert bad_title not in rent_resp.text

    sale_resp = client.post(
        "/api/v1/discovery/search",
        json={
            "user_query": "4 bedroom villa in Dubai Hills",
            "active_tab": "buy",
        },
        headers=_auth_header(seeker),
    )
    assert sale_resp.status_code == 200, sale_resp.text
    assert "Unpriced Sale Villa" not in sale_resp.text
