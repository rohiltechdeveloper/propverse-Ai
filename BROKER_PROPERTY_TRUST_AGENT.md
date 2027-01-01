# PROPVERSE AI — Broker Property Trust Intelligence (Phase 4)

This document covers the **Property Trust Intelligence Agent** (`agents/broker/property_trust_agent.py`), implementing Phase 4 of the PROPVERSE Broker AI System in **strict READ-ONLY advisory mode**.

> **Mandatory Disclaimer:** `"AI screening only — not guaranteed legal title verification."`  
> The agent never approves ownership, establishes legal title, verifies authenticity with DLD/government registries, publishes/unpublishes properties, or queries production MySQL directly.

---

## 1. Architecture & LangGraph Workflow

```text
START
  |
  v
validate_input                     (Pydantic PropertyTrustInput, binary/prompt-injection guards)
  |
  v
validate_source_status             (Preserves verbatim status; handles unavailable/missing records)
  |
  v
identify_pending_verifications     (Traceable pending, verified, failed & review items)
  |
  v
summarise_existing_issues          (Separates source risks, missing info & review flags)
  |
  v
categorise_source_reported_risks   (Categorises CRITICAL/HIGH/MEDIUM/LOW/INFORMATIONAL without numeric scores)
  |
  v
evaluate_marketing_readiness       (Deterministic readiness decision + optional guarded Groq summary)
  |
  v
validate_output                    (Enforces disclaimer, legal_title_verified=False, PII redaction)
  |
  v
END
```

---

## 2. Schemas & Public Signatures

- **Schemas ([schemas/property_trust_schema.py](schemas/property_trust_schema.py)):**
  - `PropertyTrustInput` — accepts `property_id`, `verification_run_id`, `verification_status`, `verification_timestamp`, `document_verification_results`, `pending_documents`, `failed_verifications`, `identified_issues`, `existing_risk_indicators`, `human_review_required`, `is_latest`, `superseded_by_run_id`.
  - `PropertyTrustResult` — returns `property_id`, `verification_run_id`, `source_verification_status`, `verification_timestamp`, `pending_verifications`, `verified_items`, `failed_items`, `identified_issues`, `risk_summary`, `marketing_readiness`, `readiness_reason`, `recommended_broker_actions`, `human_review_required`, `disclaimer`, `legal_title_verified=False`, `ownership_legally_established=False`, `processing_status`, `warnings`, `model_metadata`.
- **Public Functions ([agents/broker/property_trust_agent.py](agents/broker/property_trust_agent.py)):**
  - `analyze_property_trust(verification_data, *, use_mock=False, llm=None, max_retries=2) -> PropertyTrustResult`
  - `select_latest_verification_run(verification_data) -> tuple[PropertyTrustInput, list[str]]`

---

## 3. Marketing Readiness Decision Rules

Evaluated deterministically in strict priority order:

1. **`VERIFICATION_UNAVAILABLE`** — No authoritative run/status provided or status is `unavailable`/`missing`/`not_found`.
2. **`NOT_READY`** — Source status is `failed`/`blocked`/`rejected`, any `failed_items` exist, or any `CRITICAL` issue is present.
3. **`REQUIRES_HUMAN_REVIEW`** — Source status is `hold_for_review`/`awaiting_human_review`/`requires_review`, `human_review_required=True`, or unresolved `HIGH`/`MEDIUM` issues/discrepancies exist.
4. **`PENDING_VERIFICATION`** — Source status is `pending`/`running`/`in_progress`/`incomplete` or any `pending_verifications` / `missing_documents` remain.
5. **`READY_FOR_REVIEW`** — Latest run completed cleanly with zero failures, zero pending items, and no human-review blockers. Still carries the mandatory screening disclaimer.

---

## 4. Phase 1 Backend Integration Contract (`broker_assignment.activated`, `legal_verification.updated`)

1. Backend worker validates `Role.broker` + active `BrokerAssignment`.
2. Backend queries `property_verification_runs` in MySQL for the **latest** run by timestamp/ID and builds `PropertyTrustInput` (omitting raw binary document files and personal owner contact PII).
3. Backend invokes `analyze_property_trust(verification_data)` via `AIEngineClient`.
4. AI Engine validates schema, optionally summarizes with Groq, and returns `PropertyTrustResult`.
5. Backend persists the read-only summary cleanly for the Broker Portal.

### Example Input & Output

```json
// Request -> analyze_property_trust(...)
{
  "property_id": 501,
  "verification_run_id": "VER-2026-NEW",
  "verification_status": "hold_for_review",
  "verification_timestamp": "2026-12-31T01:00:00Z",
  "pending_documents": ["developer_noc"],
  "identified_issues": [{"title": "Minor date check", "severity": "MEDIUM"}]
}

// Response -> PropertyTrustResult
{
  "property_id": 501,
  "verification_run_id": "VER-2026-NEW",
  "source_verification_status": "hold_for_review",
  "marketing_readiness": "REQUIRES_HUMAN_REVIEW",
  "human_review_required": true,
  "disclaimer": "AI screening only — not guaranteed legal title verification.",
  "legal_title_verified": false,
  "ownership_legally_established": false
}
```

---

## 5. Test Commands & Known Limitations

```powershell
# Phase 4 unit & compatibility tests
.\.venv\Scripts\python.exe -m pytest tests/test_broker_property_trust.py -v

# All Broker tests + existing Owner document verification regression
.\.venv\Scripts\python.exe -m pytest tests/test_broker_property_trust.py tests/test_broker_lead_intelligence.py tests/test_broker_listing_intelligence.py tests/test_broker_intelligence_integration.py -v
.\.venv\Scripts\python.exe -m pytest -q
```

**Limitations:** Read-only advisory summary only; does not query government/DLD registries, modify MySQL `properties.is_published`, or establish legal ownership.
