# PROPVERSE AI — Broker Automation Foundation (Phase 1)

This document covers the **Broker Automation Foundation** implemented in the PROPVERSE AI FastAPI backend. It provides reliable, database-backed domain event dispatching, durable outbox worker execution, strict `Role.broker` authorization, an AI Engine HTTP client, and monitoring/retry APIs for the upcoming Broker AI Agents.

> **Scope note:** Phase 1 is infrastructure only. Existing Owner, Buyer/Tenant, Technician, Property Manager, Marketplace, and Maintenance AI workflows remain unchanged.

---

## 1. Architecture Overview

```text
Backend / Broker Event Sources
   │
   ▼  BrokerEventDispatcher.dispatch(db, BrokerEventCreateIn)
[broker_automation_events]  (MySQL / SQLite Transactional Outbox)
   │  status: pending -> processing -> completed | retry_scheduled | failed | dead_letter
   │
   ▼  BrokerAutomationWorker (python -m app.workers.broker_automation_worker)
      - MySQL 8: SELECT ... FOR UPDATE SKIP LOCKED
      - SQLite: atomic conditional claim
      - Lease tracking + crash recovery
      - Active BrokerAssignment re-verification
   │
   ├──▶ BrokerEventHandlerRegistry.get_handlers(event_type)
   │       ├── "foundation.audit_dispatch" (default Phase 1 baseline)
   │       └── Future Broker AI Agent handlers (Lead, Listing, Deal, Trust, etc.)
   │              │
   │              ▼  AIEngineClient (httpx, bounded timeouts, safe retries)
   │           [Propverse Python AI Engine]
   │
   ▼  [broker_automation_runs] (Per-handler execution & error telemetry)
   │
   ▼  Broker Monitoring & Retry APIs (/api/v1/broker/automation/*)
```

### Supported Event Types

1. `broker_assignment.activated`
2. `enquiry.created`
3. `lead.qualified`
4. `client.requirements.updated`
5. `viewing.requested`
6. `offer.submitted`
7. `offer.updated`
8. `transaction.confirmed`
9. `lead.followup.due`
10. `legal_verification.updated`

---

## 2. Database Migration (`014_broker_automation_foundation_mysql.sql`)

Migration file:
`migrations/014_broker_automation_foundation_mysql.sql`

Creates two additive tables without altering any existing tables:

- `broker_automation_events`
- `broker_automation_runs`

### Apply in MySQL 8.0 (Manual Execution Only)

Take a backup first, verify you are targeting `propverse_ai`, and execute **only** Migration 014:

```sql
SOURCE migrations/014_broker_automation_foundation_mysql.sql;
```

Do not enable `AUTO_CREATE_TABLES` in production.

---

## 3. Environment Configuration

Configured in `app/config.py` (`Settings`):

| Variable | Default | Purpose |
|---|---|---|
| `AI_ENGINE_BASE_URL` | `http://127.0.0.1:8001` | Base URL for the Python AI Engine |
| `AI_ENGINE_API_KEY` | `None` | Optional bearer / `X-AI-Engine-Key` secret loaded from env |
| `AI_ENGINE_CONNECT_TIMEOUT_SECONDS` | `5.0` | TCP/TLS connect timeout |
| `AI_ENGINE_REQUEST_TIMEOUT_SECONDS` | `30.0` | Total request read/write timeout |
| `AI_ENGINE_MAX_RETRIES` | `2` | Retries allowed strictly for `idempotent=True` calls |
| `BROKER_WORKER_POLL_SECONDS` | `2.0` | Sleep interval when no events are due |
| `BROKER_WORKER_LEASE_SECONDS` | `120` | Worker lease timeout before another worker can reclaim |
| `BROKER_WORKER_MAX_ATTEMPTS` | `5` | Default attempts before transitioning to `dead_letter` |
| `BROKER_WORKER_BASE_BACKOFF_SECONDS` | `15` | Initial exponential retry delay |
| `BROKER_WORKER_MAX_BACKOFF_SECONDS` | `900` | Maximum retry backoff cap (seconds) |

---

## 4. Starting the Background Worker

Run from the backend root (`propverse-ai-backend/propverse-ai-backend`) inside the virtual environment:

```powershell
# Continuous durable polling (handles SIGINT / SIGTERM gracefully)
python -m app.workers.broker_automation_worker

# Single batch run (useful for cron / smoke checks)
python -m app.workers.broker_automation_worker --once --batch-size 10
```

---

## 5. Registering New Event Handlers (For Future Agents)

Handlers accept `(db: Session, event: BrokerAutomationEvent)` and register on `broker_handler_registry` in `app/services/broker_events.py`:

```python
from sqlalchemy.orm import Session
from app.owner_manager_models import BrokerAutomationEvent
from app.services.broker_events import BrokerHandlerResult, broker_handler_registry
from app.services.ai_engine_client import AIEngineClient


def handle_enquiry_created(db: Session, event: BrokerAutomationEvent) -> BrokerHandlerResult:
    client = AIEngineClient()
    result = client.post_task(
        "/api/broker-agents/lead-qualification",
        {
            "event_id": event.id,
            "property_id": event.property_id,
            "enquiry_id": event.enquiry_id,
            "payload": event.payload_json or {},
        },
        idempotent=False,
    )
    return BrokerHandlerResult(metadata={"ai_result": result})


broker_handler_registry.register(
    "enquiry.created",
    "broker.lead_intelligence.qualify",
    handle_enquiry_created,
)
```

---

## 6. Monitoring APIs & Safe Manual Retries

All endpoints require strict `Role.broker` JWT authentication (`require_broker_user`) and active `BrokerAssignment(status='active')`:

- `POST /api/v1/broker/automation/events` — Validate & enqueue a broker event
- `GET /api/v1/broker/automation/events` — Paginated broker-scoped event list (`status`, `event_type`, `property_id`)
- `GET /api/v1/broker/automation/runs` — Paginated broker-scoped handler runs (`status`, `handler_name`, `property_id`, `event_id`)
- `GET /api/v1/broker/automation/runs/{run_id}` — Detailed run + parent event inspection
- `POST /api/v1/broker/automation/runs/{run_id}/retry` — Safely reschedule a `failed`, `retry_scheduled`, or `dead_letter` run (rejects `completed`/`processing` with `409`)

### Inspecting Failures & Retrying Safely

1. Filter failed/dead-letter runs: `GET /api/v1/broker/automation/runs?status=failed` or `status=dead_letter`.
2. Inspect `error_code`, sanitized `error_message`, and `attempt_number`.
3. Once the underlying cause (e.g., transient AI Engine outage) is resolved, trigger `POST /api/v1/broker/automation/runs/{run_id}/retry`.
4. Note: previously succeeded handlers for the same `event_id` are automatically skipped via per-handler completion checks so partial failures do not duplicate completed work.
