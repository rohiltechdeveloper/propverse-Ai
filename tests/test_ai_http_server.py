"""Tests for the internal authenticated Broker/Owner AI HTTP dispatcher (`ai_http_server.py`)."""

from __future__ import annotations

from ai_http_server import _check_auth, dispatch_http_agent_request


def test_http_server_auth_validation(monkeypatch):
    monkeypatch.setenv("AI_ENGINE_API_KEY", "test-internal-secret-key")
    assert _check_auth({"Authorization": "Bearer test-internal-secret-key"}) is True
    assert _check_auth({"X-AI-Engine-Key": "test-internal-secret-key"}) is True
    assert _check_auth({"Authorization": "Bearer wrong-key"}) is False
    assert _check_auth({}) is False


def test_dispatch_lead_intelligence_mock():
    code, body = dispatch_http_agent_request(
        "/api/broker-agents/lead-intelligence",
        {
            "enquiry_id": 101,
            "property_id": 10,
            "enquiry_message": "Looking to buy a 2 bedroom apartment in Dubai Marina budget 2M AED",
            "budget_currency": "AED",
            "use_mock": True,
        },
    )
    assert code == 200
    assert body["enquiry_id"] == 101
    assert body["intent"] == "BUY"
    assert "suggested_reply" in body


def test_dispatch_listing_intelligence_mock_owner_mode():
    code, body = dispatch_http_agent_request(
        "/api/broker-agents/listing-intelligence",
        {
            "property_details": {
                "property_id": 10,
                "title": "Marina Gate 2BR",
                "purpose": "SALE",
                "property_type": "apartment",
                "bedrooms": 2,
                "location": "Dubai Marina",
                "asking_price": 2100000,
                "currency": "AED",
            },
            "clients": [
                {
                    "client_reference": "client-user-77",
                    "intent": "BUY",
                    "currency": "AED",
                    "preferred_location": "Dubai Marina",
                    "property_type": "apartment",
                    "bedrooms": 2,
                    "client_status": "active",
                }
            ],
            "use_mock": True,
        },
    )
    assert code == 200
    assert body["property_id"] == 10
    assert body["processing_status"] == "completed"
    assert isinstance(body["matching_clients"], list)


def test_dispatch_property_trust_mock_read_only():
    code, body = dispatch_http_agent_request(
        "/api/broker-agents/property-trust",
        {
            "property_id": 10,
            "verification_run_id": "verif-99",
            "verification_status": "awaiting_human_review",
            "pending_documents": ["owner_identity_document"],
            "use_mock": True,
        },
    )
    assert code == 200
    assert body["property_id"] == 10
    assert body["legal_title_verified"] is False
    assert body["ownership_legally_established"] is False
    assert "AI screening only" in body["disclaimer"]


def test_dispatch_unknown_path_returns_404():
    code, body = dispatch_http_agent_request("/api/broker-agents/unknown", {})
    assert code == 404
    assert "detail" in body
