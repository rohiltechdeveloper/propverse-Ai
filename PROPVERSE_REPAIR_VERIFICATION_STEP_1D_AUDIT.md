# PROPVERSE AI — STEP 1D PHASE 1 MANDATORY REPOSITORY AUDIT & PROPOSED DESIGN

**Status:** READ-ONLY AUDIT COMPLETE — Awaiting User Approval Before Implementation  
**Date:** 2026-12-21  
**Primary Workspace:** `C:\Users\Vishvapriya\Downloads\PROPVERSE AI\propverse-ai-backend\propverse-ai-backend`  
**Secondary Inspection:** `C:\Users\Vishvapriya\Downloads\PROPVERSE AI\Propverse AI` (Read-Only Reference)

---

## 1. Executive Summary

This Phase 1 audit inspected the current FastAPI Backend and AI Engine repositories to design **Step 1D (Complete Repair Verification, Tenant Approval & Booking Closure)** on top of Step 1C without breaking existing Tier 1/2/3 workflows, Step 1C visual inspection contracts, or MySQL concurrency guarantees.

### Key Findings at a Glance
1. **No MySQL Schema Migration Needed:** `JobExtra.data` (JSON, `job_extras.booking_id` PK/FK to `maintenance_requests.id`) already stores `ai_triage`, `workflow`, `notifications`, `technician_recommendations`, `repair_images`, `visual_inspection`, and `visual_inspection_history` under strict `_booking_mutex(booking_id)` + InnoDB `SELECT ... FOR UPDATE` row locks. Step 1D can store `repair_verification` and `repair_verification_history` in `JobExtra.data` while preserving `MaintenanceRequest.status` values (`"open"`, `"assigned"`, `"in_progress"`, `"completed"`, `"cancelled"`).
2. **After-Image Timing Gap (Must Tighten):** Currently `app/routers/ai.py` (`POST /api/ai/bookings/{booking_id}/repair-images`) and `app/services/ai_visual_service.py` (`store_booking_repair_image()`) only block `"after"` uploads when `booking.status == "open"` (or `assigned_to is None`), allowing `"after"` uploads while `booking.status == "assigned"` before `/start`. Step 1D requires blocking `"after"` uploads until the repair has started (`booking.status == "in_progress"`). *(Note: any Step 1C test seeding `status="assigned"` directly for `"after"` upload must be updated to `"in_progress"` upon approval.)*
3. **Unchecked Completion Endpoints (Closure Bypass Risk):** Both `POST /api/services/bookings/{mid}/complete` (`app/routers/services.py`) and `PUT /api/maintenance/{mid}/status?status=completed` (`app/routers/operations.py`) currently allow setting `MaintenanceRequest.status = "completed"` without checking before/after images, tenant verification, or sending owner closure notifications. Meanwhile, `tests/test_rbac_and_hardening.py` tests the legacy non-workflow `accept -> arrived -> start -> complete` sequence without Step 1C/1D visual evidence.
4. **AI Vision Schema Difference (`VisualInspectionResult`):** `Propverse AI/services/visual_inspection_service.py` returns combined `visual_observations` and `visible_damage` lists rather than separate `before_image_observations`, `after_image_observations`, `visible_damage_before`, and `visible_remaining_damage_after`. This can be solved cleanly in the Backend advisory normalization layer using the existing role metadata (`inspected_image_roles`) or via an optional backward-compatible extension if approved.
5. **AI Engine Offline Prototypes:** `Propverse AI/workflows/repair_verification_workflow.py` and `repair_job_workflow.py` are offline prototypes (`persisted: Literal[False] = False`) that operate on in-memory `RepairJob` / `RepairEvidence` objects and explicitly defer persistence, status mutation, and notifications to the FastAPI Backend. Their deterministic verification outcome safeguards (requiring active before/after evidence and explicit tenant confirmation, rejecting premature completion when AI shows `"none"`/`"worsened"`/`"indeterminate"` unless reworked/resolved) can guide Backend verification rules without routing production traffic into offline prototypes.
6. **Notification Infrastructure Ready:** `app/services/tier_workflow_service.py` already provides `_append_notification`, `_append_owner_notification`, `_resolve_owner_contact`, `_resolve_user_contact`, `_EXTERNAL_NOTIFICATION_PROVIDER`, `dedup_key` idempotency, `retry_if_undelivered`, and `missing_property_owner` handling for bookings with `property_id = NULL`.
7. **Predictive Maintenance Hook Note:** `app/services/ai_predictive_service.py` currently sets `"verification_status": None` (`# Do not fabricate verification_status from booking completion or ratings.`). Once `JobExtra.data["repair_verification"]` exists, it should remain decoupled in Step 1D unless explicitly requested later.

---

## 2. Current Implementation Audit Findings

### 2.1 Database Models & JSON Persistence (`app/models.py`, `app/pro_models.py`)
- **`Role` enum (`app/models.py`):** `super_admin`, `admin`, `manager`, `owner`, `tenant`, `agent`, `service_provider`. Step 1D must enforce strict 4-role access (`tenant`, `service_provider`, `owner`, `manager`), matching `_authorize_visual_booking_access`.
- **`MaintenanceRequest` (`app/models.py`):** `id`, `property_id` (nullable), `raised_by`, `status` (default `"open"`), `assigned_to`, `rating`, `review`.
- **`JobExtra` (`app/pro_models.py`):** `booking_id` (PK, FK -> `maintenance_requests.id`), `data` (JSON dict).
- **Existing `ALL_STATUSES` (`app/routers/operations.py`):** `("open", "assigned", "in_progress", "completed", "cancelled")`. Keeping these exact five DB status values avoids schema/enum churn and preserves `services.py` `STATUS = {"open": "pending", "assigned": "accepted"}` display mapping and `_STAFF_TRANSITIONS`.

### 2.2 Existing Booking Lifecycle & Status Transitions
| Surface | Current Behavior | Step 1D Audit Finding |
| :--- | :--- | :--- |
| `POST /api/services/bookings/{mid}/accept` (`services.py`) | Moves `open` -> `assigned` and sets `assigned_to` | Existing workflow entry point; keep unchanged. |
| `POST /api/services/bookings/{mid}/arrived` (`services.py`) | Records `JobExtra.data["arrived_at"]` while `assigned` (blocks duplicates) | Keep unchanged. |
| `POST /api/services/bookings/{mid}/start` (`services.py`) | Calls `assert_repair_start_authorized(db, m)`, moves `assigned` -> `in_progress` | Existing Tier 1/2/3 start gate; must precede `"after"` evidence upload. |
| `POST /api/services/bookings/{mid}/complete` (`services.py`) | When `in_progress` & `price is not None`: sets `status="completed"`, stores `price`, `completed_at`, `payment_status="unpaid"` | **Gap:** No check for before/after images or tenant approval; no owner closure alert. Requires careful compatibility vs gated workflow closure design. |
| `PUT /api/maintenance/{mid}/status` (`operations.py`) | Checks `assert_repair_start_authorized` on -> `in_progress`; allows `PROVIDER` or `STAFF` to set `in_progress` -> `completed` | **Gap:** Sets `"completed"` without verification checks or owner closure notification. Must reject direct completion when verification gates apply. |
| `POST /api/services/bookings/{mid}/release` & `PUT /api/maintenance/{mid}/cancel` | Synchronizes booking status & workflow state (`release_workflow_booking`, cancel handling) | Must remain intact; cancelled/released/completed bookings cannot accept new uploads, inspections, verifications, or closures. |

### 2.3 Step 1C Visual Evidence & Inspection (`app/routers/ai.py`, `app/services/ai_visual_service.py`, `app/schemas_ai.py`)
- **`_authorize_visual_booking_access` (`app/routers/ai.py`):**
  - `upload`/`delete`: `Role.service_provider` with `booking.assigned_to == user.id` only (`403` otherwise).
  - `view`/`inspect`: Assigned `service_provider`, booking `tenant` (`booking.raised_by == user.id`), linked `owner` (`prop.owner_id == user.id`), or linked `manager` (`prop.manager_id == user.id`). Bookings with `property_id = None` deny `owner`/`manager` with `403`.
- **Upload Lifecycle Rule Conflict:**
  - `app/routers/ai.py` (`upload_booking_repair_image`) blocks `role == "after"` only if `booking.status == "open"`.
  - `app/services/ai_visual_service.py` (`store_booking_repair_image`) checks `if role == "after" and (booking.status == "open" or booking.assigned_to is None):`.
  - **Required Adjustment:** Enforce `booking.status == "in_progress"` (and `assigned_to is not None`) for `role == "after"` so post-repair photos cannot be submitted before repair execution begins. Before-repair photos remain uploadable during `"assigned"` or `"in_progress"`.
- **Advisory Inspection Semantics:** `VisualInspectionOut` enforces `safety_cleared_by_image: Literal[False] = False` and `VISUAL_INSPECTION_SCOPE_NOTE` (advisory only, never certifies safety/completion).

### 2.4 Existing Notification & Authorization Helpers (`app/services/tier_workflow_service.py`)
- `_append_notification` and `_append_owner_notification` write deduplicated entries (via `dedup_key`) into `JobExtra.data["notifications"]`, support `retry_if_undelivered=True`, invoke `_EXTERNAL_NOTIFICATION_PROVIDER`, and mark `external_delivery_sent=True` only on confirmed provider return.
- `_resolve_owner_contact(db, booking)` safely handles missing `property_id` or missing `owner_id` (`delivery_status="missing_property_owner"`, does not crash).
- `_resolve_user_contact(db, user_id)` resolves tenant and technician notification targets (`recipient_user_id`, `recipient_destination`).

### 2.5 AI Engine Offline Prototypes (`Propverse AI/workflows/`)
- **`repair_verification_workflow.py` (`verify_repair`, `_determine_verification_outcome`):**
  - Offline prototype (`persisted: Literal[False] = False`).
  - Deterministic rules verify input consistency, never allow `visual_inspection` or tenant confirmation to clear safety/emergencies, require explicit tenant confirmation (`"confirmed"` vs `"rejected"` vs `"pending"`), and prevent auto-verification when visual inspection shows `"none"`, `"worsened"`, or `"indeterminate"` without resolution.
- **`repair_job_workflow.py` (`RepairJobStatus`, `ALLOWED_TRANSITIONS`):**
  - Offline prototype (`persisted: Literal[False] = False`); documents lifecycle concepts without MySQL/FastAPI state.
- **Vision Schema (`Propverse AI/services/visual_inspection_service.py`):**
  - Uses `DEFAULT_GROQ_VISION_MODEL = "qwen/qwen3.8-27b"` and `MAX_GROQ_VISION_IMAGES = 3`.
  - `VisualInspectionResult` fields: `job_id`, `issue_type`, `visual_observations`, `before_image_quality`, `after_image_quality`, `visible_damage`, `apparent_repair_improvement`, `evidence_sufficiency`, `confidence_score`, `limitations`, `recommended_action`, `safety_cleared_by_image: Literal[False] = False`, `inspected_image_ids`, `model_used`.
  - Note: Does not have separate `before_image_observations`, `after_image_observations`, `visible_damage_before`, `visible_remaining_damage_after`.

---

## 3. Identified Conflicts & Design Decisions Requiring Approval

### Decision 1: Separating AI-Verified Workflow Closure vs Legacy `/complete` Compatibility
`POST /api/services/bookings/{mid}/complete` is currently exercised by `tests/test_rbac_and_hardening.py` (which creates a non-AI `MaintenanceRequest` directly in DB, then runs `accept -> arrived -> start -> complete` with `{"price": 120}` and no uploaded photos or tenant verification).
- **Recommended Safe Rule:**
  1. Introduce dedicated verification & closure endpoints (`POST /api/maintenance/{booking_id}/submit-repair`, `POST /api/maintenance/{booking_id}/verify`, `GET /api/maintenance/{booking_id}/verification`, and `POST /api/maintenance/{booking_id}/close` — see Section 4).
  2. Enforce verification gates on **both** `POST /api/services/bookings/{mid}/complete` and `PUT /api/maintenance/{mid}/status?status=completed` whenever the booking participates in the AI/verification workflow (i.e., has `JobExtra.data["ai_triage"]`, `JobExtra.data["workflow"]`, `JobExtra.data["repair_images"]`, `JobExtra.data["visual_inspection"]`, or `JobExtra.data["repair_verification"]`).
  3. Preserve backward compatibility ONLY for plain legacy bookings that have zero AI triage, zero workflow state, and zero Step 1C/1D visual/verification records — OR require a query/migration update if you prefer strict mandatory before/after + tenant approval on **every** booking globally (we recommend keeping non-AI legacy `test_rbac_and_hardening` compatible while gating all workflow/AI bookings + all `close` calls, and gating `/complete` strictly for workflow bookings).

### Decision 2: `VisualInspectionResult` Before/After Observation Breakdown
- **Option A (Backend-Only — Recommended, Zero AI Engine Changes):** Preserve `Propverse AI` untouched (`388` passing tests baseline). In Backend `ai_visual_service.py` / `repair_verification_service.py`, enrich Step 1C/1D normalized outputs (`before_evidence_present`, `after_evidence_present`, `comparison_basis`, `before_image_count`, `after_image_count`, `safety_cleared_by_image=False`, plus optional structured summary of inspected `before` vs `after` image roles & existing `visual_observations` / `visible_damage`).
- **Option B (Optional AI Engine Extension):** Add optional `before_image_observations`, `after_image_observations`, `visible_damage_before`, `visible_remaining_damage_after` to `VisualInspectionResult` in `Propverse AI` (only if you explicitly want LLM-split per-role lists).

### Decision 3: Updating One Step 1C Test for Tightened `"after"` Upload Rule
Tightening `role="after"` uploads from `assigned | in_progress` to strictly `in_progress` will require updating existing Step 1C test(s) that previously uploaded an `"after"` image directly while `booking.status == "assigned"` so they call `/start` (or transition to `in_progress`) first.

---

## 4. Proposed Step 1D Architecture & State Transitions

### 4.1 Booking & Repair Verification State Machine

`MaintenanceRequest.status` stays strictly within `("open", "assigned", "in_progress", "completed", "cancelled")`, while `JobExtra.data["repair_verification"]` tracks the granular verification lifecycle:

```text
[open]
  └─ technician accepts ─▶ [assigned]
                              │  (Before-repair photos allowed)
                              ▼
                  /start (assert_repair_start_authorized passes)
                              │
                              ▼
                        [in_progress]
                              │
         ┌────────────────────┴────────────────────────────────────────┐
         │ 1. Technician uploads >=1 active "before" image             │
         │ 2. Technician uploads >=1 active "after" image              │
         │ 3. Advisory Visual Inspection run over before + after       │
         │ 4. Technician calls submit-repair                           │
         │    -> status = "awaiting_tenant_verification"               │
         │    -> notifies Tenant (in-app + external provider)          │
         ▼                                                             │
  Tenant Decision (POST /api/maintenance/{id}/verify)                  │
         │                                                             │
         ├── action="reject" (or "rework_required")                    │
         │     -> verification_status = "rework_required"              │
         │     -> Booking STAYS "in_progress" (assigned_to unchanged)  │
         │     -> closure_blocked_reason set                           │
         │     -> Rework round incremented (rework_round += 1)         │
         │     -> Technician notified (dedup per rework_round)         │
         │     -> Tenant notified of rework request confirmation       │
         │     └──── Technician fixes & uploads NEW "after" image ─────┘
         │           + runs NEW visual inspection + re-submits repair!
         │
         └── action="approve"
               -> verification_status = "tenant_approved"
               -> Booking eligible for final closure
               ▼
         Final Closure (POST /api/maintenance/{id}/close, or gated complete)
               -> Re-verifies no cancellation, active before+after exist,
                  inspection covers current evidence, tenant approved
               -> MaintenanceRequest.status = "completed"
               -> verification_status = "closed" (closed_at timestamp)
               -> Notifies Owner (independently, dedup_key per booking)
               -> Notifies Tenant & Technician of closure
```

### 4.2 Guardrails Inside the State Machine
1. **Before/After Sequencing:**
   - `"before"` upload: allowed in `"assigned"` or `"in_progress"`.
   - `"after"` upload: allowed **only** in `"in_progress"` with `assigned_to is not None`.
2. **Evidence Integrity Before Submission & Approval:**
   - At least 1 active (`is_deleted == False`) `"before"` image and 1 active `"after"` image are required to submit for verification or approve/close.
   - Deleting an active `"before"` or `"after"` image resets pending verification readiness if active coverage drops below requirement (never deletes soft-deleted audit history referenced by an inspection).
   - **Fresh Rework Evidence Rule:** After a tenant rejection (`rework_required`), re-submission for tenant verification requires **at least one new `"after"` image uploaded after `rejected_at` (or distinct from prior rejected inspection's `"after"` image set) AND a fresh visual inspection covering the updated evidence**. The technician cannot simply re-click submit on rejected `"after"` photos without fresh work/evidence.
3. **Advisory Inspection Guardrails:**
   - `safety_cleared_by_image` is always `False`.
   - Visual inspection failure/unavailability does not silently fabricate approval: explicit tenant approval is still mandatory, and if the latest inspection indicates `apparent_repair_improvement in ("none", "worsened")` or `evidence_sufficiency in ("insufficient", "unclear")`, the verification state highlights `advisory_warning` / `visual_inspection_flagged: True` clearly to the tenant/owner/manager before tenant confirms or rejects.
4. **Preventing Premature Closure:**
   - Reject (`409 Conflict`) closure or `/complete` on workflow bookings if:
     - Booking is not `"in_progress"`;
     - Active `"before"` or `"after"` evidence is missing;
     - Latest visual inspection is missing or stale relative to current rework/after photos;
     - Tenant has not explicitly approved (`verification_status != "tenant_approved"`).
   - Reject any new upload, verification, rework submission, or closure (`409 Conflict`) if booking is `"completed"` or `"cancelled"`.

### 4.3 Proposed `JobExtra.data["repair_verification"]` Structure

Stored inside `JobExtra.data` alongside existing keys (preserving all unrelated keys during locked merges):
```json
{
  "repair_verification": {
    "verification_id": "VER-12-abcdef1234",
    "booking_id": 12,
    "status": "not_submitted | awaiting_tenant_verification | rework_required | tenant_approved | closed",
    "rework_round": 0,
    "repair_notes": "Replaced leaking P-trap and tightened compression nut.",
    "submitted_by_user_id": 3,
    "submitted_at": "2026-12-21T10:00:00Z",
    "before_image_ids": ["IMG-..."],
    "after_image_ids": ["IMG-..."],
    "latest_inspection_id": "VIS-12-...",
    "advisory_inspection_summary": {
      "apparent_repair_improvement": "significant",
      "evidence_sufficiency": "sufficient",
      "safety_cleared_by_image": false,
      "visual_inspection_flagged": false,
      "flag_reason": null
    },
    "tenant_decision": "pending | approved | rejected",
    "tenant_decision_by_user_id": null,
    "tenant_decision_at": null,
    "tenant_comment": null,
    "rejection_reason": null,
    "closure": {
      "closed": false,
      "closed_by_user_id": null,
      "closed_by_role": null,
      "closed_at": null,
      "closure_notes": null,
      "final_price": null,
      "owner_notified": false,
      "owner_delivery_status": null
    }
  },
  "repair_verification_history": [
    {
      "event_id": "VEV-...",
      "event_type": "submitted | tenant_approved | tenant_rejected | rework_resubmitted | closed",
      "rework_round": 0,
      "actor_user_id": 6,
      "actor_role": "tenant",
      "timestamp": "2026-12-21T10:15:00Z",
      "inspection_id": "VIS-12-...",
      "comment": "...",
      "reason": "..."
    }
  ]
}
```

### 4.4 Proposed API Endpoints & Four-Role Authorization Matrix

| Endpoint | Purpose | `tenant` (booking `raised_by`) | `service_provider` (booking `assigned_to`) | `owner` (linked `prop.owner_id`) | `manager` (linked `prop.manager_id`) | Other / Unrelated / Admin Bypass |
| :--- | :--- | :--- | :--- | :--- | :--- | :--- |
| `POST /api/maintenance/{booking_id}/submit-repair` | Technician submits repair + triggers/links inspection, notifies Tenant (`awaiting_tenant_verification`) | `403` | Allowed (assigned only) | `403` | `403` | `403` |
| `POST /api/maintenance/{booking_id}/verify` | Tenant submits `decision="approve"` or `"reject"` (`reason` required on reject) | Allowed (booking tenant only) | `403` | `403` | `403` | `403` |
| `GET /api/maintenance/{booking_id}/verification` | View current verification state, advisory summary & bounded history | Allowed | Allowed | Allowed (`403` if `property_id` is None) | Allowed (`403` if `property_id` is None) | `403` |
| `POST /api/maintenance/{booking_id}/close` | Finalizes verified booking (`status="completed"`), optional final `price`, notifies Owner independently | Allowed (own verified booking) | Allowed (assigned verified booking) | Allowed (linked property verified booking) | Allowed (linked property verified booking) | `403` |
| `POST /api/services/bookings/{mid}/complete` | Existing technician completion: auto-checks verification gate for workflow/evidence bookings & triggers owner closure notification | Existing (`403`) | Existing (assigned only, gated if workflow booking) | Existing (`403`) | Existing (`403`) | Existing (`403`) |
| `PUT /api/maintenance/{mid}/status` | Blocks direct `"completed"` transition if booking has AI/workflow/verification gate pending | Existing | Gated when AI/workflow booking | Existing | Gated when AI/workflow booking | Existing (`403` unless role permits) |

*(Note: Strict four-role authorization on the new Step 1D verification endpoints means unrelated users and non-linked owners/managers receive `403`, and `property_id = NULL` bookings safely allow `tenant` + assigned `service_provider` to verify and close while handling `missing_property_owner` gracefully in notifications.)*

### 4.5 Notification Events & Idempotent `dedup_key` Plan (Reusing `tier_workflow_service.py`)

| Event | Recipient(s) | `dedup_key` Format | Behavior Notes |
| :--- | :--- | :--- | :--- |
| Technician submits repair | Tenant (`raised_by`) | `repair_verification_submitted:{booking_id}:round:{round}` | Alerts tenant to review before/after images + advisory inspection & approve/reject. |
| Tenant requests rework (`reject`) | Technician (`assigned_to`) | `repair_rework_requested:{booking_id}:round:{round}` | Alerts technician with `rejection_reason` to perform rework & upload new `"after"` photos. |
| Booking closed (`completed`) | Property Owner (via `_append_owner_notification`) | `repair_closed_owner:{booking_id}` | Handles missing owner cleanly (`missing_property_owner`); `retry_if_undelivered=True`. |
| Booking closed (`completed`) | Tenant & Assigned Technician | `repair_closed_tenant:{booking_id}`, `repair_closed_technician:{booking_id}` | Confirms verified repair closure across parties. |

### 4.6 MySQL Concurrency Plan
- All writes under `with _booking_mutex(booking_id):` acquiring InnoDB row locks in canonical order: `MaintenanceRequest` (`SELECT ... FOR UPDATE`) -> `JobExtra` (`SELECT ... FOR UPDATE`) -> commit/rollback clean read snapshot before calling any external Groq Vision API.
- Dedicated multi-process MySQL 8.0 concurrency tests (`propverse_ai_test`):
  1. Concurrent `/verify` (`approve` vs `reject`) -> deterministic conflict / single winner, zero corrupt JSON.
  2. Concurrent `/close` calls -> single `closed` state transition and deduplicated owner notification.
  3. Concurrent `verify(approve)` vs `cancel` -> cancellation wins or blocks closure cleanly (`409`).

---

## 5. Stop & Await Approval

Per Step 1D Phase 1 instructions, **no production code, tests, AI Engine files, or MySQL records have been modified**.

Please review the audit findings and decisions in **Section 3** and the proposed state machine / endpoints in **Section 4**, and confirm approval (especially Decisions 1–3) before implementation of Phases 2–10 begins.
