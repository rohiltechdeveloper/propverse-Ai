# PROPVERSE AI — Broker AI Intelligence System (Phase 2 & Phase 3)

This guide documents **Phase 2 (Lead Intelligence Agent)** and **Phase 3 (Listing Intelligence & Property Matching Agent)** implemented inside the **PROPVERSE AI Python AI Engine** (`Propverse AI/`).

> **Scope & Safety:** Both agents are database-independent, preserve all existing Owner, Property Discovery, Tenant, Technician, and Document Verification agents, never connect directly to MySQL, never fabricate property/client records or AI confidence percentages, and strip personal contact fields (`client_name`, `client_contact_reference`) before any LLM invocation.

---

## 1. Architecture Overview

### Phase 2 — Lead Intelligence (`agents/broker/lead_intelligence_agent.py`)

```text
START
  |
  v
validate_input               (Pydantic validation, PII redaction, prompt-injection check)
  |
  v
classify_enquiry             (Single Groq call or mock fallback -> BUY/RENT/UNKNOWN + classification)
  |
  v
extract_requirements         (Distinguish explicit vs inferred vs missing, INR/AED/area parsers)
  |
  v
categorise_priority          (HIGH / MEDIUM / LOW / NEEDS_CLARIFICATION + grounded reason)
  |
  v
detect_missing_information   (Actionable missing info + broker clarification questions)
  |
  v
generate_suggested_reply     (Draft reply referencing ONLY known verified info)
  |
  v
validate_output              (LeadIntelligenceResult Pydantic validation)
  |
  v
END
```

### Phase 3 — Listing Intelligence & Discovery Adapter (`agents/broker/listing_intelligence_agent.py` & `agents/broker/discovery_adapter.py`)

```text
START
  |
  v
validate_property                 (Pydantic validation, PII redaction, prompt-injection check)
  |
  v
generate_description              (Groq or deterministic grounded description; blocks false availability/valuation)
  |
  v
extract_highlights                (Traceable highlights preserving zero bedrooms/bathrooms cleanly)
  |
  v
detect_missing_information        (Missing field, why it matters, collection prompt)
  |
  v
prepare_matching_requirements     (Grounded target buyer/tenant criteria without fake clients)
  |
  v
invoke_existing_discovery_agent   (Enforces active broker assignment & delegates strictly to rank_property_candidates)
  |
  v
validate_matches                  (Privacy & match validation)
  |
  v
assemble_listing_result           (ListingIntelligenceResult assembly)
  |
  v
END
```

---

## 2. Public Functions & Modules

| Module | Public Entrypoint | Purpose |
|---|---|---|
| `agents/broker/lead_intelligence_agent.py` | `analyze_broker_enquiry(enquiry, *, use_mock=False, llm=None, max_retries=2)` | Analyses unstructured buyer/tenant enquiries into `LeadIntelligenceResult`. |
| `agents/broker/listing_intelligence_agent.py` | `analyze_broker_listing(property_details, *, clients=None, use_mock=False, llm=None, discovery_agent=None, max_retries=2)` | Generates grounded listing copy + highlights + matches authorized clients via Property Discovery Agent. |
| `agents/broker/discovery_adapter.py` | `find_matching_clients_for_property(...)` & `match_client_to_properties(...)` | Thin adapter translating between Broker schemas and existing `agents/property_discovery/matching_service.py` (`rank_property_candidates`). |
| `schemas/broker_schema.py` | `EnquiryInput`, `LeadIntelligenceResult`, `PropertyListingInput`, `AuthorizedClientRequirementInput`, `ListingIntelligenceResult` | Strict Pydantic v2 contracts and controlled exceptions. |
| `prompts/broker_lead_prompt.py` | `build_lead_intelligence_messages(...)` | Delimited prompt (`BROKER_LEAD_PROMPT_VERSION = "1.0.0"`). |
| `prompts/broker_listing_prompt.py` | `build_listing_intelligence_messages(...)` | Delimited prompt (`BROKER_LISTING_PROMPT_VERSION = "1.0.0"`). |

---

## 3. Existing Discovery Agent Reuse

`agents/broker/discovery_adapter.py` does **not** duplicate filtering or ranking algorithms:
1. Maps `PropertyListingInput` (`purpose="SALE"|"RENT"`, `built_up_area`, `area_unit`, `asking_price`/`rental_amount`, `is_available`, `is_published`) -> `PropertyListingCandidate`.
2. Enforces `BrokerAssignment` rules (`prop.broker_id`, `prop.active_assigned_broker_ids`, `client.broker_assignment_active`, `client.assigned_broker_id`) and skips inactive / cross-broker clients before calling Discovery.
3. Maps `AuthorizedClientRequirementInput` -> `PropertySearchRequirements` (skipping `UNKNOWN` intent so BUY vs RENT is never guessed).
4. Invokes existing `rank_property_candidates(req, [candidate])` from `agents/property_discovery/matching_service.py` (preserving Sale/Rent isolation, Land vs Built isolation, budget tolerance, category compatibility, and near-match explanations) and maps `RankedPropertyRecommendation` -> `MatchedClientRecommendation` without fabricated confidence percentages.

---

## 4. Environment, Mock Execution, and Live Groq Execution

### Environment Requirements
Reuse the existing `Propverse AI/.env` Groq configuration (`agents/llm_config.py`):
- `GROQ_API_KEY` (valid Groq key; never hardcoded)
- `GROQ_MODEL` (e.g., `openai/gpt-oss-20b`)
- `GROQ_MAX_COMPLETION_TOKENS` (optional, default `4096`)

### Mock Execution Example

```python
from agents.broker import analyze_broker_enquiry, analyze_broker_listing

lead_res = analyze_broker_enquiry(
    {
        "enquiry_id": 101,
        "enquiry_message": "Looking to buy a 2BHK apartment in Dubai Marina under AED 2.2M within 30 days.",
        "budget_currency": "AED",
    },
    use_mock=True,
)
print(lead_res.model_dump())

listing_res = analyze_broker_listing(
    {
        "property_id": 501,
        "purpose": "SALE",
        "property_type": "apartment",
        "bedrooms": 2,
        "bathrooms": 2,
        "built_up_area": 1250,
        "area_unit": "sqft",
        "locality": "Dubai Marina",
        "asking_price": 2100000,
        "currency": "AED",
        "is_available": True,
        "broker_id": 12,
        "active_assigned_broker_ids": [12],
    },
    clients=[
        {
            "client_reference": "client-ref-88",
            "assigned_broker_id": 12,
            "broker_assignment_active": True,
            "intent": "BUY",
            "max_budget": 2200000,
            "currency": "AED",
            "preferred_location": "Dubai Marina",
            "property_type": "apartment",
            "bedrooms": 2,
        }
    ],
    use_mock=True,
)
print(listing_res.model_dump())
```

### Live LLM Execution

Simply pass `use_mock=False` (the default) with valid `.env` settings, or inject a custom `ChatOpenAI`-compatible client via `llm=...`:

```python
lead_res = analyze_broker_enquiry(enquiry_payload)
listing_res = analyze_broker_listing(property_payload, clients=authorized_clients)
```

---

## 5. FastAPI Automation Backend Integration Contracts

All contracts assume the FastAPI **Broker Automation Outbox Worker** (`propverse-ai-backend`) fetches DB records, enforces RBAC/active `BrokerAssignment`, strips unnecessary raw PII, calls the AI Engine, and persists results cleanly.

### Event 1: `enquiry.created` -> `analyze_broker_enquiry()`

- **Required inputs:** `enquiry_id`, `enquiry_message`
- **Optional inputs:** `property_id`, `stated_intent`, `stated_budget`, `budget_currency` (default `"INR"`), `preferred_location`, `property_type`, `bedrooms`, `area_requirement`, `preferred_move_in_date`, `purchase_timeline`, `additional_requirements`, `source_channel`, `property_availability_verified`
- **Output (`LeadIntelligenceResult`):**
  ```json
  {
    "enquiry_id": 101,
    "classification": "property_purchase_enquiry",
    "intent": "BUY",
    "extracted_requirements": {
      "budget_min": null,
      "budget_max": 2200000.0,
      "currency": "AED",
      "preferred_location": "Dubai Marina",
      "property_type": "apartment",
      "normalized_category": "apartment",
      "bedrooms": 2
    },
    "priority": "HIGH",
    "priority_reason": "High priority due to stated timeline (within 30 days).",
    "missing_information": [],
    "suggested_questions": [],
    "suggested_reply": "...",
    "processing_status": "completed",
    "warnings": []
  }
  ```
- **Error behavior:** Raises `BrokerAIValidationError` (422), `BrokerAIConfigurationError` (500/config), or `BrokerAIExecutionError` (transient retry in `BrokerAutomationWorker` using exponential backoff).
- **Idempotency:** Pure function per `(enquiry_id, payload)` without DB side effects; safe to retry using outbox idempotency keys.

### Event 2 & 3: `broker_assignment.activated` / `property_listing.updated` -> `analyze_broker_listing()`

- **Required inputs:** `property_id`, `purpose` (`SALE` | `RENT`)
- **Optional inputs:** `category`, `property_type`, `bedrooms`, `bathrooms`, `built_up_area`, `area_unit`, `location`, `locality`, `amenities`, `furnishing_status`, `property_condition`, `description`, `available_from`, `is_available`, `is_published`, `asking_price`, `rental_amount`, `currency`, `additional_features`, `broker_id`, `active_assigned_broker_ids`, `clients`
- **Output (`ListingIntelligenceResult`):** Returns grounded descriptions, traceable `highlights`, actionable `missing_information`, `suggested_profile_criteria`, `matching_clients`, and `processing_status` (`"completed"`, `"insufficient_data"`, or `"partial_failure"` if Discovery matching failed).

### Event 4: `client.requirements.updated` -> `match_client_to_properties()`

- **Inputs:** `AuthorizedClientRequirementInput` + broker-authorized `PropertyListingInput` sequence + `broker_id`
- **Output:** `(exact_matches, near_matches, warnings)` produced directly by `rank_property_candidates`.

---

## 6. Test Execution Commands

```powershell
# Run Phase 2 & Phase 3 Broker AI tests
.\.venv\Scripts\python.exe -m pytest tests/test_broker_lead_intelligence.py tests/test_broker_listing_intelligence.py tests/test_broker_intelligence_integration.py -v

# Run full AI Engine regression suite
.\.venv\Scripts\python.exe -m pytest -q
```

---

## 7. Known Limitations

1. Replies returned in `LeadIntelligenceResult.suggested_reply` are **drafts only** — automated messaging/sending is intentionally out of scope for Phase 2.
2. Client privacy rules ensure `client_name` and `client_contact_reference` are never forwarded to Groq, and raw email/phone strings inside `client_reference` are redacted in outputs.
3. Reverse matching delegates strictly to `rank_property_candidates`; only client records with `intent in {"BUY", "RENT"}` and active broker assignment participate in matching.
