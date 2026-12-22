# PROPVERSE AI — Live Groq Vision API Smoke Test Report (Pre-Step 1C)

## 1. Test Date and Time

- **Executed (UTC):** `2026-12-21T07:16:06.785836+00:00`
- **Local Time (IST):** `2026-12-21 12:46:06 +05:30`
- **Inference Duration:** `1.70s`

---

## 2. Backend Project Path

```text
C:\Users\Vishvapriya\Downloads\PROPVERSE AI\propverse-ai-backend\propverse-ai-backend
```

- **Bridge Service Inspected (Unmodified):** [ai_visual_service.py](file:///C:/Users/Vishvapriya/Downloads/PROPVERSE%20AI/propverse-ai-backend/propverse-ai-backend/app/services/ai_visual_service.py)

---

## 3. AI Engine Integration Path

```text
C:\Users\Vishvapriya\Downloads\PROPVERSE AI\Propverse AI
```

- **AI Engine Service Inspected (Unmodified):** [visual_inspection_service.py](file:///C:/Users/Vishvapriya/Downloads/PROPVERSE%20AI/Propverse%20AI/services/visual_inspection_service.py) (`VisualInspectionService.inspect_images`, `GroqVisionProvider`, `build_vision_inspection_messages`, `create_groq_vision_llm`, `VisualInspectionResult`)

---

## 4. Configured Model Identifier

- **Configured Model:** `qwen/qwen3.8-27b` (`DEFAULT_GROQ_VISION_MODEL`, with `GROQ_VISION_MODEL` env override = `None`)
- **Returned `result.model_used`:** `qwen/qwen3.8-27b` (exact match)

---

## 5. API Key Availability

- **`GROQ_API_KEY` Status:** **Present** (loaded from `Propverse AI\.env` via `DEFAULT_ENV_PATH`; `OS` env = absent, Backend `.env` = absent; value never printed, logged, or exposed)

---

## 6. Actual Live API Request Executed

- **Live External API Request Executed:** **Yes** — 1 controlled live inference call to `https://api.groq.com/openai/v1` using real `ChatOpenAI` (`request_timeout=30.0`, `max_retries=0`) wrapped with `_JsonModeFallbackStructuredProxy` and `GroqVisionProvider` (zero mocks/fakes used for this live test).
- *(Note: Earlier unit/MySQL tests in `tests/test_ai_visual_inspection.py` and `tests/test_mysql_concurrency.py` used stub/mock providers; this smoke test is a live external provider check.)*

---

## 7. Image Input Format and Dimensions

- **Input Type:** Synthetic, non-sensitive plumbing leak scene (horizontal pipe + brass T-coupling + active blue water drips + puddle on tiled floor; zero customer/property data)
- **Raw Generated Format & Size:** JPEG (`image/jpeg`), `35,394` bytes, `800 x 600` pixels
- **Converted Transport Payload:** WebP (`image/webp`), `800 x 600` pixels, `VisionImageInput(image_id="SMOKE-PLUMB-001", role="before", image_format="webp", content_type="image/webp")`

---

## 8. Image Compression Result

Processed through `ai_visual_service.validate_image_bytes()` and `ai_visual_service.compress_and_optimize_image_to_webp()`:
- **Raw JPEG:** `35,394` bytes → **Optimized WebP:** `6,630` bytes (**81.3% reduction**)
- **Quality Used:** `85`
- **Original Dimensions:** `[800, 600]` → **Final Dimensions:** `[800, 600]` (no enlargement)
- **WebP Signature Verified (`RIFF....WEBP`):** `True` (`PIL.Image.format == "WEBP"`)
- **SHA-256 Checksum:** `e108eebd3ff692945830a8099718ea5e49b1f2b88a9efeb6526b5d9b93a36d13`

---

## 9. Actual Provider Response Status

- **Status:** **SUCCESS** (`LIVE_INFERENCE_STATUS: SUCCESS`, `elapsed_sec=1.70`, exit code `0`)
- Groq Vision accepted the base64 `data:image/webp;base64,...` multimodal message payload on the configured model `qwen/qwen3.8-27b` and returned structured output directly.

---

## 10. Structured Response Validation

- Validated cleanly against AI Engine Pydantic model `VisualInspectionResult`:
  - `job_id`: `"999999"`
  - `issue_type`: `"plumbing"`
  - `inspected_image_ids`: `["SMOKE-PLUMB-001"]`
  - `before_image_quality`: `"good"`
  - `after_image_quality`: `"not_provided"`
  - `apparent_repair_improvement`: `"indeterminate"`
  - `evidence_sufficiency`: `"sufficient"`
  - `confidence_score`: `0.95`
  - `safety_cleared_by_image`: `false`
  - `model_used`: `"qwen/qwen3.8-27b"`
- *(Note: When executed through the full `run_booking_visual_inspection()` booking persistence flow, Backend `_normalize_visual_inspection_result()` will clamp `"before_only"` `"sufficient"` down to `"partial"`, preserving `confidence_score=0.95`, `apparent_repair_improvement="indeterminate"`, and `safety_cleared_by_image=False`.)*

---

## 11. Visual Observations Returned

Returned by live `qwen/qwen3.8-27b`:
- `"The image shows a horizontal pipe intersecting with a vertical pipe via a T-coupling."`
- `"A distinct stream of blue water is visible exiting the bottom of the T-coupling."`
- `"A large, circular pool of water is present on the floor, indicating a sustained leak."`
- `"The surrounding area consists of white tiled walls and a grey floor."`

`visible_damage`:
- `"Active water leak visible at the T-coupling joint."`
- `"A significant pool of water has accumulated on the floor directly beneath the leak."`
- `"Water is actively flowing from the vertical pipe section into the floor pool."`

`recommended_action`:
- `"Obtain and upload after-repair photos of the T-coupling to confirm the leak has been stopped. Perform a pressure test on the plumbing line to ensure the repair is watertight."`

---

## 12. Evidence Sufficiency and Confidence

- **Raw AI `evidence_sufficiency`:** `"sufficient"`
- **`before_image_quality` / `after_image_quality`:** `"good"` / `"not_provided"`
- **`apparent_repair_improvement`:** `"indeterminate"`
- **`confidence_score`:** `0.95` (`0.0 <= confidence <= 1.0`)
- **`limitations`:**
  - `"No after-repair images were provided to verify if the leak has been resolved."`
  - `"The image is a digital illustration rather than a photograph, which limits the ability to assess real-world material degradation or corrosion."`
  - `"Internal pipe pressure and the exact source of the leak (e.g., joint vs. pipe body) cannot be determined from the visual alone."`
  - `"No after-repair image provided to verify repair completion."`

---

## 13. Safety Invariant Verification

- **`safety_cleared_by_image`:** `False` (verified both in model output and invariant enforcement).
- Model explicitly avoided safety/pressure clearance claims (`limitations` and `recommended_action` state internal pipe pressure cannot be verified visually).

---

## 14. Timeout and Retry Configuration

Verified via Backend `_invoke_vision_service_bounded()` and `_create_timed_vision_client()`:
- **`request_timeout`:** `30.0` seconds (`_resolve_timeout_seconds(None)`)
- **`max_retries`:** `0`
- **Client Cleanup:** Owned `ChatOpenAI.root_client.close()` invoked in `finally:` block
- **Bounded Concurrency Counter After Call:** `_IN_FLIGHT_VISION_CALLS == 0`
- **Secret Handling:** Zero API keys or sensitive environment values logged or returned.

---

## 15. Any Errors or Limitations

- **Errors Encountered:** None.
- **Scope Notes / Limitations:**
  - Live test evaluated a single synthetic `"before"` WebP plumbing illustration (`"before_only"`); `"before_and_after"` pair comparison with real field photographs was not executed in this single-call smoke test.
  - Because `_invoke_vision_service_bounded()` returns the raw AI Engine `VisualInspectionResult`, Backend `_normalize_visual_inspection_result()` clamping was not invoked in this no-DB bridge test (already verified separately in `tests/test_ai_visual_inspection.py`).

---

## 16. Cleanup Confirmation

- **Temporary Test Artifacts (`propverse_groq_vision_smoke_*`):** Cleaned up automatically on `TemporaryDirectory` exit (`LEFTOVER_TEMP: []`).
- **Live MySQL Database (`propverse_ai`):** Untouched (`maintenance_requests=34`, `users=6`, `job_extras=34`).
- **Source Code & Configuration:** Zero modifications to `Propverse AI/`, `app/services/ai_visual_service.py`, `app/models.py`, `app/routers/ai.py`, or `.env` files (`VISUAL_ROUTES_MOUNTED` remains unimplemented for Step 1C).

**Pre-Step 1C Live Groq Vision Smoke Test: PASSED. Ready for Step 1C upon explicit user approval.**
