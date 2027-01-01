# PROPVERSE AI — Phase 5 & Phase 6: Viewing Scheduler & Follow-up Manager Automation

This guide documents **Phase 5 (Viewing Scheduler Automation)** and **Phase 6 (Follow-up Manager Automation)** implemented inside the existing PROPVERSE AI FastAPI backend (`propverse-ai-backend/propverse-ai-backend`).

---

## 1. Architecture Summary

```text
FastAPI Viewing / Follow-up APIs (/api/v1/broker/viewings/*, /api/v1/broker/followups/*)
   │
   ├──▶ [property_viewings, viewing_confirmations, viewing_calendar_events, viewing_reminders]
   │        └── Reuses PropertyEnquiry, Property, BrokerAssignment, Notification, lock_property_row()
   │
   ├──▶ [broker_followup_tasks, broker_followup_reminders]
   │        └── Scoped strictly by Role.broker + active BrokerAssignment
   │
   ▼
Phase 1 BrokerAutomationWorker (python -m app.workers.broker_automation_worker)
   ├── Event Handlers:
   │     ├── viewing.requested  -> viewing_scheduler.handle_viewing_requested
   │     └── lead.followup.due  -> followup_manager.handle_lead_followup_due
   └── Durable Housekeeping:
         ├── process_due_viewing_reminders()
         ├── process_due_followup_reminders()
         └── scan_pending_and_overdue_activities()
```

---

## 2. Files Created & Modified

### Created
- `app/services/calendar_service.py` — Pluggable calendar adapter abstraction (`InternalCalendarAdapter`, `UnconfiguredExternalCalendarAdapter`, idempotent upsert/cancel)
- `app/services/viewing_scheduler.py` — Timezone-aware slot validation, availability/buffer checking, Broker/Owner confirmation flow, reminder scheduling, `viewing.requested` handler
- `app/services/followup_manager.py` — Unanswered enquiry / pending viewing / overdue detection, task lifecycle, durable reminders, AI draft integration via `AIEngineClient`, `lead.followup.due` handler
- `app/routers/broker_viewings.py` — Viewing request, availability, confirm/reject/cancel/reschedule & calendar endpoints
- `app/routers/broker_followups.py` — Follow-up tasks CRUD, summary metrics, complete/dismiss, AI draft & send-status endpoints
- `migrations/015_viewing_and_followup_automation_mysql.sql` — Additive MySQL 8.0 DDL for 6 tables
- `tests/test_broker_viewing_scheduler.py` & `tests/test_broker_followup_manager.py`
- `BROKER_VIEWING_AND_FOLLOWUP_AUTOMATION.md`

### Modified
- `app/config.py` — Viewing duration/buffer/business hours, reminder toggles, follow-up SLA delays, calendar/notification provider config
- `app/owner_manager_models.py` — Added `PropertyViewing`, `ViewingConfirmation`, `ViewingCalendarEvent`, `ViewingReminder`, `BrokerFollowupTask`, `BrokerFollowupReminder`
- `app/services/broker_worker.py` — Registers Phase 5/6 handlers on initialization and runs due reminder delivery + overdue activity scan
- `app/main.py` — Mounted `broker_viewings.router` and `broker_followups.router`

---

## 3. Database Migration (`015_viewing_and_followup_automation_mysql.sql`)

Creates 6 additive tables (`property_viewings`, `viewing_confirmations`, `viewing_calendar_events`, `viewing_reminders`, `broker_followup_tasks`, `broker_followup_reminders`) while reusing existing `property_enquiries`, `properties`, `broker_assignments`, `notifications`, and `notification_preferences`.

Apply manually only after backup:

```sql
SOURCE migrations/015_viewing_and_followup_automation_mysql.sql;
```

---

## 4. Configuration Settings (`app/config.py`)

| Setting | Default | Description |
|---|---|---|
| `VIEWING_DEFAULT_DURATION_MINUTES` | `30` | Default viewing slot duration |
| `VIEWING_BOOKING_BUFFER_MINUTES` | `15` | Pre/post viewing buffer preventing back-to-back clashes |
| `VIEWING_BUSINESS_START_HOUR` / `END_HOUR` | `9` / `19` | Local business hour boundaries |
| `VIEWING_REMINDER_24H_ENABLED` / `2H_ENABLED` | `True` / `True` | Toggle 24h & 2h pre-viewing reminders |
| `FOLLOWUP_NEW_ENQUIRY_DELAY_MINUTES` | `30` | SLA before unanswered `new` enquiry triggers follow-up |
| `FOLLOWUP_QUALIFIED_LEAD_DELAY_HOURS` | `24` | SLA for idle `contacted`/`qualified` leads |
| `FOLLOWUP_CLIENT_RESPONSE_DELAY_HOURS` | `48` | SLA for waiting-on-client follow-up |
| `FOLLOWUP_SCAN_INTERVAL_SECONDS` | `60` | Minimum interval between worker overdue scans |
| `CALENDAR_PROVIDER` / `CALENDAR_INTEGRATION_ENABLED` | `"internal"` / `False` | `internal`, `google`, or `outlook` |
| `NOTIFICATION_PROVIDER` | `"in_app"` | `in_app`, `email`, `sms`, or `disabled` |

---

## 5. API Endpoints & Examples

### Viewing Endpoints (`/api/v1/broker/viewings`)
- `POST /api/v1/broker/viewings` — Create viewing request (or omit date/time for `REQUESTED`)
- `POST /api/v1/broker/viewings/availability` — Check `AVAILABLE` / `UNAVAILABLE` / `NEEDS_CONFIRMATION` / `AVAILABILITY_UNKNOWN`
- `GET /api/v1/broker/viewings` — List filtered viewings (`status`, `property_id`, `client_reference`, `date_from`, `date_to`, `upcoming`)
- `GET /api/v1/broker/viewings/{viewing_id}`
- `PATCH /api/v1/broker/viewings/{viewing_id}`
- `POST /api/v1/broker/viewings/{viewing_id}/confirm` — Role-scoped Broker or Owner confirmation
- `POST /api/v1/broker/viewings/{viewing_id}/reject` — Decline with reason
- `POST /api/v1/broker/viewings/{viewing_id}/cancel` — Broker cancel (cancels calendar + pending reminders)
- `POST /api/v1/broker/viewings/{viewing_id}/reschedule` — Re-check availability & reset approvals
- `GET /api/v1/broker/viewings/{viewing_id}/calendar` — Calendar integration status

```json
// POST /api/v1/broker/viewings
{
  "property_id": 10,
  "client_reference": "user-44",
  "preferred_date": "2027-02-15",
  "preferred_time": "14:00",
  "viewing_mode": "IN_PERSON",
  "timezone_name": "Asia/Dubai"
}
```

### Follow-up Endpoints (`/api/v1/broker/followups`)
- `GET /api/v1/broker/followups/summary` — Real DB metrics (`pending_tasks`, `overdue_tasks`, `due_today`, `new_enquiries_awaiting_response`, `pending_viewing_confirmations`, `completed_followups`)
- `GET /api/v1/broker/followups` — List filtered tasks (`status`, `priority`, `task_type`, `client_reference`, `enquiry_id`, `viewing_id`, `due_from`, `due_to`, `overdue`)
- `POST /api/v1/broker/followups` — Create manual follow-up task
- `GET /api/v1/broker/followups/{task_id}` / `PATCH /api/v1/broker/followups/{task_id}`
- `POST /api/v1/broker/followups/{task_id}/complete`
- `POST /api/v1/broker/followups/{task_id}/dismiss`
- `POST /api/v1/broker/followups/{task_id}/suggest-message` — Calls `AIEngineClient` (`POST /api/broker-agents/lead-intelligence`) with safe template fallback (`status: "ai_generated" | "fallback_template"`, `"sent": false`)
- `POST /api/v1/broker/followups/{task_id}/send-message` — Returns HTTP `501` exposing the stored draft when no outbound email/SMS/WhatsApp sender is configured

---

## 6. External Integration Gaps & Security Rules

- **Security:** Strictly enforces `require_broker_user` (`Role.broker`) + active `BrokerAssignment`; Owner confirmation routes require `Role.owner` matching `viewing.owner_id`. Cross-broker access returns `403`.
- **External Calendar Providers (`google` / `outlook`):** OAuth client credentials are not bundled; if enabled without external credentials, availability reports `AVAILABILITY_UNKNOWN` and calendar sync records `pending_provider_config` without claiming external creation.
- **External Notification Providers (`email` / `sms` / `whatsapp`):** In-app `Notification` delivery works out-of-the-box; unconfigured external channels remain in `retry_scheduled` / `failed` rather than faking delivery, and `/send-message` returns HTTP `501` until an outbound provider is integrated.
- **AI Engine HTTP Endpoint:** Backend `suggest-message` posts to `/api/broker-agents/lead-intelligence`; when `Propverse AI` HTTP server is not running/exposed yet, backend falls back cleanly to safe grounded templates.

---

## 7. Running Tests & Services (PowerShell)

```powershell
Set-Location "C:\Users\Vishvapriya\Downloads\PROPVERSE AI\propverse-ai-backend\propverse-ai-backend"
.\venv\Scripts\Activate.ps1
$env:DB_URL="sqlite:///:memory:"

# Phase 5 & Phase 6 tests
python -m pytest tests/test_broker_viewing_scheduler.py tests/test_broker_followup_manager.py -v

# Start FastAPI
uvicorn app.main:app --host 0.0.0.0 --port 8000

# Start durable Broker Automation Worker
python -m app.workers.broker_automation_worker
```
