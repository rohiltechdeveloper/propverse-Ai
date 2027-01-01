# PROPVERSE AI — Phase 7 (Deal Intelligence) & Phase 8 (Transaction Coordination) Documentation

> **Important Database Safety Notice:**
> - Migrations `017_phase7_deal_intelligence_mysql.sql` and `018_phase8_transaction_coordination_mysql.sql` are authored and schema-verified against `app/transaction_models.py`, and have **NOT** been executed against live MySQL (`propverse_ai`) yet. Apply them manually after explicit approval.
> - Only `property-owner` and `property-manager` React SPAs exist in the local workspace. Broker and Buyer portals are delivered as complete FastAPI REST APIs with OpenAPI schemas (`GET /docs`).

---

## 1. Architecture Overview

| Layer | Workspace | Responsibility |
|---|---|---|
| **AI Engine (Phase 7)** | `Propverse AI/` | Advisory offer analysis, multi-offer comparison, negotiation suggestions, Owner/Broker comparison reports (`Groq` LLM + deterministic financial/completeness logic). Served internally on `http://127.0.0.1:8001/api/deal-agents/*`. |
| **FastAPI Backend (Phase 7 & 8)** | `propverse-ai-backend/propverse-ai-backend/` | Offer intelligence caching & fingerprint invalidation, Shared Transaction Workspaces (`SALE` & `RENT`), Durable LangGraph checkpoints (`SQLAlchemyCheckpointSaver`), Secure Document Vault, Agreement Lifecycle, Direct UPI Config + URI + SVG QR + Manual UTR Confirmation, Automated Payment Reminders (`BrokerAutomationWorker`), Sale Registration Milestones, Rental Onboarding & PM Handover, Safe Closure. |
| **Owner Frontend** | `property-owner/` | `/owner/deals` (`DealsAndTransactionsPage.jsx`) — Offer intelligence summary & comparison, transaction confirmation, UPI configuration, payment schedules, manual UTR confirmation, and closure controls. |
| **Manager Frontend** | `property-manager/` | `/manager/handovers` (`RentalHandovers.jsx`) — View assigned rental handovers, accept maintenance activation responsibility. |

---

## 2. Phase 7: Deal Intelligence AI Engine (`Propverse AI`)

### Schemas & Agent Module
- Schemas: [`schemas/deal_intelligence_schema.py`](Propverse%20AI/schemas/deal_intelligence_schema.py)
  - Inputs: `DealOfferInput`, `DealComparisonInput`, `OwnerOfferReportInput` (`extra="forbid"` strict Pydantic v2 models)
  - Outputs: `DealOfferAnalysisResult`, `OfferComparisonResult`, `NegotiationInsightsResult`, `OwnerOfferReportResult`
- Prompts: [`prompts/deal_intelligence_prompt.py`](Propverse%20AI/prompts/deal_intelligence_prompt.py)
- Agent Functions (`agents/broker/deal_intelligence_agent.py`):
  - `analyze_property_offer(...)`
  - `compare_property_offers(...)`
  - `generate_negotiation_insights(...)`
  - `generate_owner_offer_report(...)`
- Exported via [`agents/broker/__init__.py`](Propverse%20AI/agents/broker/__init__.py)

### AI Engine Internal HTTP Endpoints (`ai_http_server.py`, Port `8001`)
Authenticated via `X-AI-Engine-Key` when `AI_ENGINE_API_KEY` is configured:
- `POST /api/deal-agents/analyze-offer`
- `POST /api/deal-agents/compare-offers`
- `POST /api/deal-agents/negotiation-insights`
- `POST /api/deal-agents/owner-report`

### Advisory Guardrails
- `advisory_only=True`, `can_auto_accept=False`, `human_review_required=True` always enforced.
- Never fabricates net proceeds if deductions/fees are absent (`net_proceeds_basis` states missing data).
- Never treats unverified buyer statements as verified capacity (`financial_readiness_verified` checked explicitly).
- PII redaction + prompt injection filtering reused from `agents/broker/security.py`.

---

## 3. Database Schema & Migrations (MySQL 8.0)

### Migration `017_phase7_deal_intelligence_mysql.sql` (3 tables)
1. `deal_offer_analyses` — Versioned offer analysis cache (`source_fingerprint` SHA-256 invalidation + `is_stale` tracking).
2. `deal_offer_comparisons` — Versioned multi-offer comparison matrix & side-by-side tradeoffs.
3. `deal_negotiation_insights` — Persisted counter-offer & clarification options.

### Migration `018_phase8_transaction_coordination_mysql.sql` (17 tables)
1. `property_transactions` — Master Sale/Rent transaction record (`transaction_ref`, `handler_role`, `broker_id`, `langgraph_thread_id`, stage/payment/agreement/registration statuses).
2. `transaction_participants` — Explicit role & responsibility mapping per transaction.
3. `transaction_workflow_states` — Stage checklist tracking (`SALE_STAGES` / `RENTAL_STAGES`).
4. `transaction_documents` — Metadata & SHA-256 checksum for securely stored files (bytes never saved in DB/checkpoints).
5. `transaction_document_permissions` — Explicit share-based view/download ACLs (Buyer & Broker cannot download Owner files until Owner grants permission).
6. `transaction_document_acknowledgements` — Buyer/participant review & acknowledgement log.
7. `transaction_agreements` — Versioned Sale/Rental agreement preparation, Owner approval, Buyer acknowledgement, signature metadata.
8. `transaction_approvals` — Audit trail of human approvals.
9. `owner_upi_configurations` — Property-level or Owner-default UPI VPA & payee display configuration (strictly no PIN/OTP/card data).
10. `transaction_payment_schedules` — Sale (`ADVANCE`, `INSTALMENT`, `FINAL`, `OTHER`) or Rental (`SECURITY_DEPOSIT`, `INITIAL_RENT`, `MONTHLY_RENT`, `OTHER`) milestones.
11. `transaction_payments` — Tracks `NOT_DUE`, `DUE`, `PAYMENT_INITIATED`, `PENDING_CONFIRMATION`, `PARTIALLY_PAID`, `PAID`, `OVERDUE`, `CANCELLED` plus UPI URI & manual UTR confirmation fields.
12. `transaction_payment_reminders` — Automated scheduled reminders (`due_soon`, `due_today`, `overdue`, `confirmation_pending`) with idempotency keys and retry backoff.
13. `transaction_payment_audit_logs` — Immutable payment status transition & UTR audit log.
14. `transaction_registration_milestones` — Sale-only registration & ownership transfer checkpoints.
15. `transaction_activity_logs` — Transaction-wide timeline events.
16. `transaction_notifications` — Per-channel notification delivery ledger (`in_app`, optional `email`/`sms`/`whatsapp`).
17. `transaction_handover_records` — Rental-only onboarding, occupancy confirmation, and Property Manager maintenance handover record.

All 20 tables map 1:1 to ORM classes in `app/transaction_models.py` (registered in `app/main.py`).

---

## 4. Durable LangGraph Workflows & Automation

- **Transaction Workflows (`app/services/transaction_workflows.py`):**
  - Compiled via `build_transaction_workflow_graph(db)` using `SQLAlchemyCheckpointSaver` (`lg_checkpoints`, `lg_checkpoint_blobs`, `lg_checkpoint_writes`). Zero `InMemorySaver`.
  - Branches cleanly on `SALE` (`SALE_STAGES`) vs `RENT` (`RENTAL_STAGES`) and pauses at human gates (`buyer_owner_confirmation`, `agreement_approval`, `manual_payment_confirmation`, `ownership_transfer_confirmation`, `occupancy_confirmation`, `property_manager_handover`, `transaction_closure`).
- **Event Outbox & Worker (`app/services/broker_events.py`, `app/services/broker_worker.py`):**
  - `SUPPORTED_BROKER_EVENT_TYPES` expanded from `11` to `34` validated event contracts.
  - `BrokerAutomationWorker.run_scheduled_housekeeping()` runs `process_due_payment_reminders(db)` alongside SLA follow-up reminders.

---

## 5. Direct UPI Assistance (Strictly No Payment Gateway)

- Implemented in `app/services/transaction_upi_service.py`:
  - `upsert_owner_upi_config`: validates VPA regex (`name@bank`) and blocks PIN/OTP/MPIN/CVV fields.
  - `build_upi_payment_uri`: generates standard `upi://pay?pa=...&pn=...&am=...&cu=INR&tn=...&tr=...`.
  - `render_upi_qr_svg`: generates `image/svg+xml` QR matrix with zero extra native pip dependencies (`qrcode` optional).
  - `record_buyer_payment_initiated`: sets status to `PAYMENT_INITIATED` or `PENDING_CONFIRMATION` only — **never** marks `PAID`.
  - `confirm_manual_payment`: restricted strictly to Property Owner/Super Admin, requires positive `amount_received` and valid `utr_number`, supports `PARTIALLY_PAID` -> `PAID`, recalculates `outstanding_amount`, cancels pending reminders on `PAID`, and records `TransactionPaymentAuditLog`.

---

## 6. Role-Based Backend REST APIs

- **Owner (`prefix="/api/v1/owner"`, `app/routers/phase7_8_owner.py`):**
  - Offers & AI: `POST /properties/{property_id}/offers/compare`, `GET /properties/{property_id}/offers/intelligence`, `GET /offers/{offer_id}/intelligence`, `POST /offers/{offer_id}/analyze`, `POST /offers/{offer_id}/negotiation-insights`, `POST /offers/{offer_id}/accept`, `POST /offers/{offer_id}/reject`
  - Transactions & Docs: `POST /transactions`, `GET /transactions`, `GET /transactions/{tx_id}`, `POST /transactions/{tx_id}/confirm`, `POST /transactions/{tx_id}/documents`, `GET /transactions/{tx_id}/documents`, `POST /documents/{doc_id}/share`, `POST /documents/{doc_id}/review`, `GET /documents/{doc_id}/download`
  - Agreements: `POST /transactions/{tx_id}/agreements`, `GET /transactions/{tx_id}/agreements`, `POST /agreements/{agreement_id}/approve`, `POST /agreements/{agreement_id}/sign`
  - UPI & Payments: `PUT /upi-config`, `GET /upi-config`, `POST /transactions/{tx_id}/payment-schedules`, `GET /transactions/{tx_id}/payments`, `GET /payments/{payment_id}/upi-instructions`, `GET /payments/{payment_id}/upi-qr.svg`, `POST /payments/{payment_id}/confirm`, `POST /payments/{payment_id}/cancel`, `GET /transactions/{tx_id}/payment-reminders`
  - Milestones & Closure: `PATCH /transactions/{tx_id}/registration`, `POST /transactions/{tx_id}/rental/onboard`, `POST /transactions/{tx_id}/rental/handover`, `POST /transactions/{tx_id}/close`
- **Broker (`prefix="/api/v1/broker"`, `app/routers/phase7_8_broker.py`):**
  - Read/coordination scoped exclusively to active `BrokerAssignment`: `GET /properties/{property_id}/offers/intelligence`, `POST /offers/{offer_id}/negotiation-insights`, `POST /offers/{offer_id}/analyze`, `GET /transactions`, `GET /transactions/{tx_id}`, `POST /transactions/{tx_id}/documents`, `GET /transactions/{tx_id}/documents`, `GET /documents/{doc_id}/download`, `POST /transactions/{tx_id}/agreements`, `GET /transactions/{tx_id}/agreements`, `GET /transactions/{tx_id}/payments`, `GET /payments/{payment_id}/upi-instructions`, `GET /transactions/{tx_id}/payment-reminders`, `PATCH /transactions/{tx_id}/registration` (blocked from `OWNERSHIP_TRANSFER_CONFIRMED`, blocked from approving agreements or confirming UPI payments).
- **Buyer / Tenant (`prefix="/api/v1/buyer"`, `app/routers/phase8_buyer.py`):**
  - `GET /offers`, `GET /transactions`, `GET /transactions/{tx_id}`, `POST /transactions/{tx_id}/confirm`, `GET /transactions/{tx_id}/documents`, `GET /documents/{doc_id}/download` (explicitly requires Owner permission share), `POST /documents/{doc_id}/acknowledge`, `GET /transactions/{tx_id}/agreements`, `POST /agreements/{agreement_id}/acknowledge`, `GET /transactions/{tx_id}/payments`, `GET /payments/{payment_id}/upi-instructions`, `GET /payments/{payment_id}/upi-qr.svg`, `POST /payments/{payment_id}/initiate`, `GET /transactions/{tx_id}/payment-reminders`
- **Property Manager (`prefix="/api/v1/property-manager"`, `app/routers/phase8_manager.py`):**
  - `GET /handovers`, `GET /handovers/{tx_id}`, `POST /handovers/{tx_id}/accept`, `GET /transactions/{tx_id}/documents` (blocked 403 prior to rental handover assignment).

---

## 7. Startup & Verification Commands

1. **Apply Migrations (only after explicit approval):**
   - Execute `migrations/017_phase7_deal_intelligence_mysql.sql`
   - Execute `migrations/018_phase8_transaction_coordination_mysql.sql`
2. **Start Runtime Processes:**
   - AI HTTP Server (`Propverse AI`): `.\.venv\Scripts\python.exe ai_http_server.py` (port `8001`)
   - FastAPI Backend: `.\venv\Scripts\uvicorn.exe app.main:app --host 127.0.0.1 --port 8000`
   - Automation Worker (processes payment reminders & broker/owner events): `.\venv\Scripts\python.exe -m app.workers.broker_automation_worker`
3. **Environment Variables:**
   - `NOTIFICATION_PROVIDER=in_app` (default; `smtp` / `twilio` / `whatsapp` supported in `app/services/notification_channels.py` when credentials are configured)
   - `AI_ENGINE_BASE_URL=http://127.0.0.1:8001`, `AI_ENGINE_API_KEY`, `GROQ_API_KEY`
   - `PROPVERSE_UPLOADS_DIR` (private directory outside web root for uploaded transaction documents)
