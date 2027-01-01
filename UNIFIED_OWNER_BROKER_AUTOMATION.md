# PROPVERSE AI — Unified Owner + Broker Marketplace Automation

## 1. Overview
This architecture unifies Marketplace Automation across **Property Owners** and **Brokers** on a single shared codebase (`app/services/`) without duplicating AI agents, viewing schedulers, follow-up engines, or outbox workers.

Operational handling for any property is determined **strictly from persisted database state** via `resolve_marketplace_handler(db, property_id)` in [`app/services/marketplace_actor.py`](app/services/marketplace_actor.py):

- **Owner-Handled Mode** (`handler_role = "owner"`): Zero active `BrokerAssignment` rows exist (`invited`, `declined`, `ended`, `removed` do **not** delegate operational control). The Property Owner directly handles enquiries, Lead Intelligence, Listing Optimization & buyer matching, Property Trust review, single-step Viewing confirmation, and Follow-up tasks/reminders.
- **Broker-Handled Mode** (`handler_role = "broker"`): One `active` `BrokerAssignment` exists. The assigned Broker owns operational follow-ups, initial viewing confirmation (`AWAITING_BROKER_CONFIRMATION -> AWAITING_OWNER_CONFIRMATION -> CONFIRMED`), Lead AI, and Listing AI. The Property Owner retains oversight, Offer accept/reject authority, Deal closure authority, Owner viewing confirmation, and read-only Property Trust visibility.

---

## 2. Unified Architecture Diagram

```mermaid
flowchart TD
    UI[Owner / Broker / Buyer Web & Mobile APIs] --> Router[FastAPI Routers]
    Router --> Actor["marketplace_actor.py<br/>resolve_marketplace_handler(property_id)"]
    Actor -->|No active BrokerAssignment| OwnerMode["Owner-Handled Mode<br/>(handler_role='owner', broker_id=NULL)"]
    Actor -->|Active BrokerAssignment| BrokerMode["Broker-Handled Mode<br/>(handler_role='broker', broker_id=active_broker)"]

    OwnerMode --> SharedServices["Shared Services Layer<br/>viewing_scheduler.py | followup_manager.py<br/>marketplace_ai_service.py | broker_events.py"]
    BrokerMode --> SharedServices

    SharedServices --> Outbox[("broker_automation_events<br/>+ broker_automation_runs<br/>+ marketplace_ai_insights")]
    Worker["BrokerAutomationWorker<br/>Re-validates active authority on execution"] --> Outbox
    SharedServices -->|"Authenticated HTTP (AI_ENGINE_API_KEY)"| AIServer["Propverse AI/ai_http_server.py (port 8001)<br/>Lead | Listing + Matching | Property Trust"]
```

---

## 3. Lifecycle & Transition Flows

### 3.1 Viewing Confirmation Modes

```mermaid
stateDiagram-v2
    [*] --> AWAITING_OWNER_CONFIRMATION: Enquiry / Request in Owner-Handled Mode
    [*] --> AWAITING_BROKER_CONFIRMATION: Enquiry / Request in Broker-Handled Mode
    AWAITING_BROKER_CONFIRMATION --> AWAITING_OWNER_CONFIRMATION: Assigned Broker confirms
    AWAITING_OWNER_CONFIRMATION --> CONFIRMED: Property Owner confirms (single step in Owner mode)
    CONFIRMED --> [*]
```

### 3.2 Dynamic Transitions (`Owner <-> Broker`)
Handled transactionally under `lock_property_row(db, property_id)`:
1. **`handle_assignment_activated`** (Owner invites/assigns Broker or Broker accepts invitation):
   - Transfers eligible open `owner` follow-up tasks (`PENDING`, `IN_PROGRESS`, `OVERDUE`) and pending reminders to the active Broker (`handler_role="broker"`).
   - Moves open `AWAITING_OWNER_CONFIRMATION` / unconfirmed viewings to `AWAITING_BROKER_CONFIRMATION` and attaches pending Broker confirmation record.
   - Emits `broker_assignment.activated` to run Property Trust onboarding insights.
2. **`handle_assignment_ended`** (Owner ends/removes active Broker assignment):
   - Transfers eligible open `broker` follow-up tasks and replaces Broker reminders with Owner reminders (`handler_role="owner"`, `broker_id=None`).
   - Reverts open `AWAITING_BROKER_CONFIRMATION` viewings to `AWAITING_OWNER_CONFIRMATION` (`handler_role="owner"`, `broker_id=None`) and cancels Broker viewing reminders.
   - Preserves historical completed logs while blocking queued stale Broker events via `BROKER_AUTHORIZATION_REVOKED` inside `BrokerAutomationWorker._process_single_event`.

---

## 4. Database Changes — Migration 016
File: `migrations/016_owner_broker_unified_automation_mysql.sql` (**additive only; not executed automatically**)

- `property_viewings`: `broker_id` altered to `NULL`, added `handler_role VARCHAR(20) NOT NULL DEFAULT 'broker'`.
- `broker_followup_tasks`: `broker_id` altered to `NULL`, added `owner_id INT NULL` (FK -> `users.id`) and `handler_role VARCHAR(20) NOT NULL DEFAULT 'broker'`.
- `broker_followup_reminders`: `broker_id` altered to `NULL`, added `owner_id INT NULL` (FK -> `users.id`) and `handler_role VARCHAR(20) NOT NULL DEFAULT 'broker'`.
- `broker_automation_events` & `broker_automation_runs`: added `owner_id INT NULL` and `handler_role VARCHAR(20) NOT NULL DEFAULT 'broker'`.
- `marketplace_ai_insights`: stores persisted Lead Intelligence, Listing Intelligence, and Read-Only Property Trust insights (`uq_mai_idempotency_key`, `ix_mai_prop_type`).

---

## 5. Event & Worker Integration
- Supported outbox event types (`app/services/broker_events.py`):
  `broker_assignment.activated`, `enquiry.created`, `lead.qualified`, `client.requirements.updated`, `viewing.requested`, `offer.submitted`, `offer.updated`, `transaction.confirmed`, `lead.followup.due`, `legal_verification.updated`, `property_listing.updated`.
- Registered unified handlers:
  - `enquiry.created` -> `marketplace_ai.lead_intelligence` (`handle_enquiry_created_ai_event`)
  - `property_listing.updated` -> `marketplace_ai.listing_intelligence` (`handle_listing_updated_ai_event`)
  - `legal_verification.updated` -> `marketplace_ai.property_trust` (`handle_legal_verification_updated_ai_event`)
  - `broker_assignment.activated` -> `marketplace_ai.broker_onboarding_trust` (`handle_broker_assignment_activated_ai_event`)
  - `viewing.requested` -> `viewing_scheduler.handle_viewing_requested`
  - `lead.followup.due` -> `followup_manager.handle_lead_followup_due`

---

## 6. Owner & Broker API Endpoints
### Owner Unified Marketplace Automation (`app/routers/owner_marketplace_automation.py`, prefix `/api/v1/owner`)
- `POST /api/v1/owner/enquiries/{enquiry_id}/analyze` — Lead Intelligence (Owner-handled only)
- `POST /api/v1/owner/listings/{listing_id}/ai-optimize` — Listing Optimization + Isolated Matching (Owner-handled only)
- `GET /api/v1/owner/properties/{property_id}/trust-summary` — Read-Only Property Trust Summary (Owner & Broker modes)
- `POST /api/v1/owner/viewings`, `POST /api/v1/owner/viewings/availability`, `GET /api/v1/owner/viewings`, `GET /api/v1/owner/viewings/{viewing_id}`
- `POST /api/v1/owner/viewings/{viewing_id}/confirm`, `/reject`, `/reschedule`, `/cancel`
- `GET /api/v1/owner/followups/summary`, `GET /api/v1/owner/followups`, `POST /api/v1/owner/followups`
- `PATCH /api/v1/owner/followups/{task_id}`, `POST .../complete`, `POST .../dismiss`, `POST .../suggest-message`

### Broker Automation AI Endpoints (`app/routers/broker_automation.py`, prefix `/api/v1/broker/automation`)
- `POST /api/v1/broker/automation/enquiries/{enquiry_id}/analyze`
- `POST /api/v1/broker/automation/listings/{listing_id}/ai-optimize`
- `GET /api/v1/broker/automation/properties/{property_id}/trust-summary`

---

## 7. Security & Isolation Guarantees
- Client-supplied `handler_role`, `broker_id`, and `owner_id` in event/request payloads are never trusted and are overwritten from DB authority.
- PII (email addresses, phone numbers, Emirates IDs, credential keys) is redacted prior to calling the external AI HTTP service.
- Active broker client pools never leak to unrelated owners or competing brokers during Listing Intelligence matching.
- Property Trust endpoints are strictly read-only (`legal_title_verified=False`, `ownership_legally_established=False`) and never auto-publish properties.

---

## 8. Running Local Services & Tests
- **AI Engine HTTP Service (Port 8001):**
  ```powershell
  cd "C:\Users\Vishvapriya\Downloads\PROPVERSE AI\Propverse AI"
  .\.venv\Scripts\python.exe ai_http_server.py
  ```
- **AI Engine Tests:**
  ```powershell
  .\.venv\Scripts\python.exe -m pytest -q
  ```
- **FastAPI Backend SQLite Regression Tests:**
  ```powershell
  cd "C:\Users\Vishvapriya\Downloads\PROPVERSE AI\propverse-ai-backend\propverse-ai-backend"
  $env:DB_URL="sqlite:///:memory:"
  .\venv\Scripts\python.exe -m pytest --ignore=tests/test_mysql_concurrency.py -q
  ```
