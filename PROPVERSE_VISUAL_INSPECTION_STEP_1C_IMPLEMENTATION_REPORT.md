# PROPVERSE AI — Step 1C: Complete FastAPI Visual Inspection API Integration Report

**Date:** 2026-12-21  
**Backend Project Root:** `C:\Users\Vishvapriya\Downloads\PROPVERSE AI\propverse-ai-backend\propverse-ai-backend`  
**AI Engine (Untouched):** `C:\Users\Vishvapriya\Downloads\PROPVERSE AI\Propverse AI`  

---

## A. Implementation Summary

### What Was Implemented
Step 1C integrated all **five** public FastAPI endpoints under `/api/ai` in [ai.py](file:///C:/Users/Vishvapriya/Downloads/PROPVERSE%20AI/propverse-ai-backend/propverse-ai-backend/app/routers/ai.py), connecting FastAPI authentication and strict four-role RBAC directly to the existing Step 1B visual inspection, Pillow WebP compression, MySQL `JobExtra` persistence, and Groq Vision services.

### Existing Services Reused
- [ai_visual_service.py](file:///C:/Users/Vishvapriya/Downloads/PROPVERSE%20AI/propverse-ai-backend/propverse-ai-backend/app/services/ai_visual_service.py): `read_validated_image_stream`, `validate_image_bytes`, `compress_and_optimize_image_to_webp`, `store_booking_repair_image`, `list_booking_repair_images`, `delete_booking_repair_image`, `enforce_visual_rate_limit`, `run_booking_visual_inspection`, `get_booking_visual_inspection_history`.
- [schemas_ai.py](file:///C:/Users/Vishvapriya/Downloads/PROPVERSE%20AI/propverse-ai-backend/propverse-ai-backend/app/schemas_ai.py): `RepairImageMetaOut`, `RepairImageListOut`, `RepairImageDeleteOut`, `VisualInspectionIn`, `VisualInspectionOut`, `VisualInspectionHistoryOut`.
- [deps.py](file:///C:/Users/Vishvapriya/Downloads/PROPVERSE%20AI/propverse-ai-backend/propverse-ai-backend/app/deps.py): `get_current_user` JWT Bearer authentication.
- `Propverse AI/services/visual_inspection_service.py` & `Propverse AI/services/image_storage.py` (unmodified AI Engine).

### Architectural Notes & Documented Contract Alignment
- **Conflict/Evolution Documented (Step 1A vs. Step 1C):** Step 1A Section 5 originally proposed allowing `tenant`, `owner`, `manager`, and `STAFF` to upload `"before"` images and delete their own uploads. Step 1C Section 5 & Section 7 explicitly restrict visual uploads and deletions strictly to the **assigned technician** (`Role.service_provider` with `booking.assigned_to == user.id`, and original uploader for deletions) within the four application roles (`tenant`, `service_provider`, `owner`, `manager`). Implementation follows Step 1C Section 5 & Section 7 verbatim, and denies legacy/non-application roles (`403`) on visual endpoints without introducing or modifying auth models.
- Zero AI Engine files, `.env` files, DB models/migrations, `requirements.txt`, or Tier 1/2/3 workflow logic were altered for Step 1C.

---

## B. File Changes

| Relative Path | Action | Reason |
|---|---|---|
| `app/services/ai_visual_service.py` | Modified | Added `VisualPermissionError` (`403`), `VisualUnsupportedMediaError` (`415`, subclassing `VisualValidationError`), `application/octet-stream` generic binary stream handling in `_parse_optional_declared_content_type`, and atomic `expected_uploader_user_id` ownership verification inside `delete_booking_repair_image()`. |
| `app/routers/ai.py` | Modified | Added `_authorize_visual_booking_access`, `_raise_visual_http_error`, and the 5 public Step 1C endpoints under `/api/ai/bookings/{booking_id}/repair-images*` and `/visual-inspection` with OpenAPI binary schemas and documented error codes. |
| `tests/test_ai_visual_inspection.py` | Modified | Updated `test_step1c_public_api_routes_mounted_and_openapi_documented` and added full HTTP integration tests (`test_step1c_four_role_authorization_matrix_and_offered_isolation`, `test_step1c_http_upload_compression_errors_and_status_lifecycle`, `test_step1c_http_inspection_rate_limit_errors_and_tier_preservation`). |
| `tests/test_mysql_concurrency.py` | Modified | Added `test_mysql_innodb_step1c_http_concurrent_uploads_inspect_and_cancellation_race` testing concurrent HTTP uploads, concurrent inspections, and HTTP cancellation 409 races on MySQL 8.0 InnoDB. |
| `PROPVERSE_VISUAL_INSPECTION_STEP_1C_IMPLEMENTATION_REPORT.md` | Created | This Step 1C implementation & verification report in the Backend project root. |

---

## C. API Documentation

### 1. `POST /api/ai/bookings/{booking_id}/repair-images`
- **Purpose:** Stream technician `"before"` or `"after"` image, validate (`<= 5 MB`), convert to optimized WebP (`<= 2 MB`), deduplicate, and store privately.
- **Request Format:** Query params `role: Literal["before", "after"]` (required) and `filename: Optional[str]` (max 200 chars); raw binary request body (`application/octet-stream`, `image/jpeg`, `image/png`, `image/webp`).
- **Response Format (`200 OK`):** `RepairImageMetaOut` (`image_id`, `booking_id`, `property_id`, `role`, `image_format="webp"`, `content_type="image/webp"`, `size_bytes`, `original_filename`, `sha256_checksum`, `uploaded_by_user_id`, `uploaded_by_role`, `uploaded_at`, `deduplicated`, `is_deleted`, `deleted_at`; never exposes `storage_key`).
- **Authentication / Authorization:** JWT Bearer (`get_current_user`); allowed strictly for `Role.service_provider` where `booking.assigned_to == user.id` (`403` for tenant, owner, manager, unassigned/offered-only tech).
- **Booking Status Restrictions:** `completed` / `cancelled` -> `409`; `role="after"` while `open` -> `409`.
- **Errors:** `400` corrupt/spoofed/empty/unsafe filename, `401` unauthenticated, `403` denied, `404` booking missing, `409` status/cap conflict, `413` >5 MB input or >2 MB output, `415` unsupported media type, `422` invalid query param.

### 2. `GET /api/ai/bookings/{booking_id}/repair-images`
- **Purpose:** Retrieve sanitized repair image metadata for an authorized booking.
- **Request Format:** Query params `role: Optional[Literal["before", "after"]] = None`, `include_deleted: bool = False`.
- **Response Format (`200 OK`):** `RepairImageListOut` (`booking_id`, `count`, `images: list[RepairImageMetaOut]`).
- **Authentication / Authorization:** JWT Bearer; allowed for booking `tenant` (`raised_by == user.id`), assigned `service_provider` (`assigned_to == user.id`), property `owner`, and property `manager` (requires non-null `booking.property_id`).
- **Booking Status Restrictions:** Allowed across all booking statuses (read-only).
- **Errors:** `401`, `403`, `404`, `422`.

### 3. `DELETE /api/ai/bookings/{booking_id}/repair-images/{image_id}`
- **Purpose:** Physically delete unreferenced evidence or soft-delete inspection-referenced evidence while preserving audit history.
- **Request Format:** Path params `booking_id: int`, `image_id: str`.
- **Response Format (`200 OK`):** `RepairImageDeleteOut` (`booking_id`, `image_id`, `deletion_mode: "physical" | "soft_deleted"`, `deleted_at`).
- **Authentication / Authorization:** JWT Bearer; allowed strictly for assigned `Role.service_provider` (`booking.assigned_to == user.id`) **and** original uploader (`uploaded_by_user_id == user.id`; otherwise `403`).
- **Booking Status Restrictions:** Denied on `completed` or `cancelled` bookings (`409`).
- **Errors:** `401`, `403`, `404` (cross-booking image isolation), `409`.

### 4. `POST /api/ai/bookings/{booking_id}/visual-inspection`
- **Purpose:** Validate booking/evidence checksums, invoke AI Engine `VisualInspectionService` outside DB locks, apply Backend normalization, and persist history under InnoDB `FOR UPDATE` locks.
- **Request Format:** Optional JSON body `VisualInspectionIn` (`repair_description: Optional[str]` max 2000 chars, `image_ids: Optional[list[str]]` rejecting `[]` and duplicates with `422`).
- **Response Format (`200 OK`):** `VisualInspectionOut` (`inspection_id`, `booking_id`, `property_id`, `issue_type`, `inspection_context`, `evidence_completeness`, `inspected_image_ids`, `inspected_image_checksums`, `inspected_image_roles`, `visual_observations`, `before_image_quality`, `after_image_quality`, `visible_damage`, `apparent_repair_improvement`, `evidence_sufficiency`, `confidence_score`, `limitations`, `recommended_action`, `safety_cleared_by_image: False`, `model_used`, `inspected_at`, `scope_note`).
- **Authentication / Authorization:** JWT Bearer; same 4-role matrix (`tenant`, assigned `service_provider`, property `owner`, property `manager`; offered-only and null-property owners/managers denied `403`).
- **Booking Status Restrictions:** Allowed on `open`, `assigned`, `in_progress`, and `completed` (over existing uploaded evidence); denied on `cancelled` (`409`).
- **Errors:** `400`, `401`, `403`, `404`, `409` (no active images / missing file / checksum mismatch / cancelled or deleted mid-run), `422`, `429` rate limit, `502` sanitized AI failure/timeout, `503` concurrency overload.

### 5. `GET /api/ai/bookings/{booking_id}/visual-inspection`
- **Purpose:** Return latest inspection, capped inspection history (max `20`), truncation flags, and per-image availability (`active`, `soft_deleted`, `missing_file`).
- **Request Format:** Path param `booking_id: int`.
- **Response Format (`200 OK`):** `VisualInspectionHistoryOut`.
- **Authentication / Authorization:** Same 4-role view matrix (`tenant`, assigned `service_provider`, linked `owner`, linked `manager`).
- **Booking Status Restrictions:** Allowed across all statuses (read-only audit view).
- **Errors:** `401`, `403`, `404`.

---

## D. Four-Role RBAC

Actual `Role` enum strings verified in [models.py](file:///C:/Users/Vishvapriya/Downloads/PROPVERSE%20AI/propverse-ai-backend/propverse-ai-backend/app/models.py#L9-L17):
- **Tenant:** `Role.tenant` (`"tenant"`) → checked via `booking.raised_by == user.id`. Allowed: view/trigger inspection. Denied (`403`): upload/delete.
- **Technician:** `Role.service_provider` (`"service_provider"`) → checked via `booking.assigned_to == user.id` (never trusts unaccepted offers in `JobExtra.data["workflow"]`). Allowed: upload, view, trigger inspection, delete own uploads (`uploaded_by_user_id == user.id`).
- **Owner:** `Role.owner` (`"owner"`) → loads `booking.property_id` from DB and verifies `Property.owner_id == user.id`. Denied (`403`) when `booking.property_id is None`. Allowed: view/trigger inspection. Denied (`403`): upload/delete.
- **Manager:** `Role.manager` (`"manager"`) → loads `booking.property_id` from DB and verifies `Property.manager_id == user.id`. Denied (`403`) when `booking.property_id is None`. Allowed: view/trigger inspection. Denied (`403`): upload/delete.
- Client-supplied `property_id` is never used; non-application roles receive `403`.

---

## E. Image Handling

- **Validation & Compression:** Raw stream (`await request.stream()`) checks `<= 5 MB` without `python-multipart`; `detect_and_validate_image_format()` checks signature/MIME; `compress_and_optimize_image_to_webp()` applies Pillow structural/pixel decoding, EXIF orientation correction, `<= 1920px` aspect-preserving downscaling (no enlargement), quality `85 -> 70` stepping, and `<= 2 MB` WebP enforcement.
- **Storage & Metadata:** Only optimized `.webp` bytes are written atomically to `uploads/bookings/{booking_id}/{role}/{image_id}.webp` (not publicly served). `JobExtra.data["repair_images"]` stores `image_format="webp"`, `content_type="image/webp"`, final `size_bytes`, and final WebP `sha256_checksum` (cap: `10` active images per booking).
- **Deduplication & Deletion:** Duplicate uploads match `(booking_id, role, sha256_checksum)` over final WebP bytes (`deduplicated=True`). Unreferenced images delete physically; inspection-referenced images soft-delete (`is_deleted=True`, preserving checksums/history).

---

## F. AI Integration

- Configured model: **`qwen/qwen3.8-27b`** (`DEFAULT_GROQ_VISION_MODEL`, loaded via `DEFAULT_ENV_PATH`).
- Existing AI Engine bridge `VisualInspectionService.inspect_images()` (`GroqVisionProvider` + `build_vision_inspection_messages()`) receives verified WebP bytes (`VisionImageInput(image_format="webp", content_type="image/webp", ...)` capped at 3 images) cleanly outside DB locks (`db.rollback()` prior to HTTP call).
- `_normalize_visual_inspection_result()` always runs before DB persistence (`before_only` / `after_only` -> `apparent_repair_improvement="indeterminate"`, `before_only` `"sufficient"` clamped to `"partial"`, `"poor"`/`"unusable"` clamping, `confidence_score` preserved, `safety_cleared_by_image=False`).

---

## G. Safety

Confirmed across automated tests and live runs:
- Zero mutation of complaint severity, emergency tier, `repair_authorized`, owner/tenant approvals, technician acceptance, assignment, `MaintenanceRequest.status`, or Tier 1/2/3 workflow state.
- `safety_cleared_by_image` is always `False`.
- Visual Inspection performs zero automatic repair verification or job completion.

---

## H. MySQL Testing

- **MySQL Version:** `8.0.46` (`root@localhost`, connection port **`3306`** per `settings.DB_URL`)
- **Storage Engine / Isolation:** `InnoDB` / `REPEATABLE-READ`
- **Dedicated Test Database:** `propverse_ai_test` (created and dropped around execution)
- **Test Command:** `TEST_MYSQL_DB_URL=... pytest tests/test_ai_visual_inspection.py tests/test_mysql_concurrency.py -v`
- **Results:** **31 passed, 0 failed, 0 skipped** (`15` in `tests/test_ai_visual_inspection.py` + `16` in `tests/test_mysql_concurrency.py`).

---

## I. Concurrency Testing

All InnoDB & multi-process concurrency scenarios passed against `propverse_ai_test`:
- Multi-process Windows `spawn` identical uploads (`_mp_visual_upload_worker`) and concurrent inspections (`_mp_visual_inspect_worker`) preserved exact keys and WebP deduplication.
- Concurrent HTTP `TestClient` uploads (`[False, True]` deduplicated, `1` `.webp` disk file) and 3-role parallel HTTP inspections (`3` persisted history records, zero lost entries).
- Concurrent deletion during inspection & HTTP booking cancellation during inspection cleanly aborted persistence with HTTP **`409`**.
- Interleaved Tier 1, Tier 2, and Tier 3 concurrent workflows preserved exact workflow/emergency/approval invariants with zero deadlocks.

---

## J. Regression Testing

Executed full Backend suite (`.\venv\Scripts\python.exe -m pytest tests -v`):
- **Passed:** **95** *(SQLite-backed unit & integration tests across predictive AI, technician matching, triage, visual compression + Step 1C HTTP/RBAC/error tests, provisioning/roles, RBAC/hardening, Step 2/3 sync & concurrency, and Tier 1/2/3 workflows)*
- **Skipped:** **16** *(`TEST_MYSQL_DB_URL`-gated tests in `tests/test_mysql_concurrency.py`, all 16 verified passing in Section H against MySQL 8.0.46)*
- **Failed:** **0**

---

## K. Swagger Verification

Started real Uvicorn server (`uvicorn app.main:app --host 127.0.0.1 --port 8000`) and probed live HTTP endpoints (`verify_step1c_swagger_and_e2e.py`):
- `GET http://127.0.0.1:8000/docs` → **`200 OK`** (`Swagger UI` rendered).
- `GET http://127.0.0.1:8000/openapi.json` → **`200 OK`**.
- All **5** endpoints verified in live OpenAPI spec with Bearer auth (`security: true`), binary upload `requestBody` (`application/octet-stream`, `image/jpeg`, `image/png`, `image/webp`), descriptions, and error responses (`400`, `401`, `403`, `404`, `409`, `413`, `415`, `422`, `429`, `502`, `503`).

---

## L. Live Groq Integration

1. **Pre-Step 1C Service-Level Live Smoke Test (documented in `PROPVERSE_GROQ_VISION_LIVE_SMOKE_TEST_REPORT.md`):** Real external call to Groq `qwen/qwen3.8-27b` (`1.70s`, `35,394 B` JPEG -> `6,630 B` WebP).
2. **New Step 1C End-to-End API Route Live Smoke Test (`verify_step1c_swagger_and_e2e.py` on isolated `propverse_ai_test`):**
   - `POST /api/ai/bookings/{bid}/repair-images?role=before&filename=e2e_leak.jpg` → **`200 OK`**, compressed `35,394 B` JPEG → `6,630 B` WebP (`sha256: e108eebd...`).
   - `POST /api/ai/bookings/{bid}/visual-inspection` → **`200 OK`**, executed live Groq Vision **`qwen/qwen3.8-27b`** (`VIS-1-...`), persisted normalized `"before_only"` result (`apparent_repair_improvement="indeterminate"`, `confidence_score=0.95`, `safety_cleared_by_image=False`).
   - `GET /api/ai/bookings/{bid}/visual-inspection` → **`200 OK`**, `total_inspections_count=1`.
3. **Automated CI/Regression & Concurrency Suites (`tests/test_ai_visual_inspection.py`, `tests/test_mysql_concurrency.py`):** Explicitly classified as **mocked vision provider / stub LLM** tests (`VisionProvider` / `_invoke_vision_service_bounded` doubles), not counted as live Groq API runs.

---

## M. Production Safety

Confirmed directly before and after MySQL concurrency tests and live E2E route verification:
- Live **`propverse_ai`** untouched (`maintenance_requests=34->34`, `users=6->6`, `job_extras=34->34`).
- `Propverse AI/`, `app/models.py`, `requirements.txt`, and `.env` files unmodified during Step 1C.
- Temporary `propverse_ai_test` database and temp upload folders removed cleanly after execution.

---

## N. Remaining Limitations

1. **Process-local rate limiter & bounded semaphore:** `enforce_visual_rate_limit` (`10` req / `60s` per `(user_id, booking_id)`) and `VISION_MAX_CONCURRENT_CALLS` (`4`) are process-local (`threading.Lock` / counter) and do not synchronize across multiple Uvicorn worker processes.
2. **File-serving / thumbnail download route:** Per Step 1C contract, `GET /repair-images` returns sanitized metadata without exposing disk paths (`storage_key`); no raw image download/presigned URL endpoint was requested or added.
3. **Later verification & closure phases:** Tenant repair verification approval/rejection, booking closure, and owner closure notifications remain intentionally unimplemented (deferred past Step 1C).

**STOPPED AT STEP 1C COMPLETION. Awaiting explicit review before any Step 1D or next phase.**
