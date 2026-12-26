# PROPVERSE AI — Deep Implementation Gap, Quality & Reliability Audit

> **Audit Classification:** Strict Read-Only Deep Implementation Audit (`CONFIRMED` / `LIKELY` / `NOT VERIFIED` evidence tags; `P0`–`P3` defect severity).
> **Baseline:** Inspected actual source code across `agents/`, `prompts/`, `schemas/`, `services/`, `workflows/`, `scripts/`, and `tests/`. Offline `pytest` suite (`251 passed`) relies entirely on mocked LLMs/transports and in-memory state; live Groq text connectivity (`scripts/test_groq_connection_live.py`) is **CONFIRMED** (`0.813s`), whereas live multi-agent runs and live multimodal Groq vision (`qwen/qwen3.8-27b`) remain **NOT VERIFIED**.

---

## 1. Executive Summary

While PropVerse AI's **251 offline tests** give the impression of a mature Module B maintenance engine, deep source-level inspection reveals **critical hidden defects and incomplete business safeguards inside already-implemented modules**:

1. **Silent Safety Guidance Bypass (`P0`, CONFIRMED):** In [emergency_agent.py](file:///c:/Users/Vishvapriya/OneDrive/ドキュメント/PROPVERSE%20AI/agents/emergency_agent.py#L221-L229), `_enforce_tier1_safety_floor` skips prepending critical rule guidance whenever an LLM's downgraded response merely contains the word `"safety"` (e.g., `"Wait for safety check tomorrow"`).
2. **Tier 1 Keyword False Positives & Negatives (`P1`, CONFIRMED):** `_TIER1_CRITICAL_RULES` lacks `"electric shock"`, `"electrocution"`, `"carbon monoxide"`, and `"shortcircuit"` (without space), while matching `"water" + "switch"` or `"smoke"` without negation awareness (causing `"No water leak, just switch loose"` to escalate to Tier 1 Critical).
3. **Uncaught Lifecycle Crash & Unstored Synthetic IDs (`P0`, CONFIRMED):** `repair_job_lifecycle_node` ([property_maintenance_workflow.py](file:///c:/Users/Vishvapriya/OneDrive/ドキュメント/PROPVERSE%20AI/workflows/property_maintenance_workflow.py#L371-L529)) does not catch `RepairJobTransitionError`, `OfferStateError`, or `TechnicianAvailabilityError`, crashing LangGraph instead of populating `failed_stage` / `errors`; on `"pending"` technician response (`lines 474-482`), it fabricates a `DispatchAssignment` ID without storing it in `_store.assignments`.
4. **Notification Failure Blindness (`P0`, CONFIRMED):** `send_job_offer` and `confirm_dispatch` ([technician_dispatch_service.py](file:///c:/Users/Vishvapriya/OneDrive/ドキュメント/PROPVERSE%20AI/services/technician_dispatch_service.py#L242-L280, #L582-L618)) mark offers sent and `technician_dispatched=True` even when `NotificationService.notify()` returns `status="failed"`.
5. **Unbounded Groq HTTP Timeout & Split Vision Config (`P0`, CONFIRMED):** `create_groq_llm` ([llm_config.py](file:///c:/Users/Vishvapriya/OneDrive/ドキュメント/PROPVERSE%20AI/agents/llm_config.py#L49-L54)) leaves `request_timeout=None` (`httpx2.Timeout(timeout=None)`), and `create_groq_vision_llm` duplicates client initialization separately.
6. **Circular Import Trap (`P0`, CONFIRMED):** Importing `services` before `workflows` raises `ImportError` (`services/image_storage.py:25` <-> `workflows/repair_verification_workflow.py:7`).
7. **Verification Before Repair Completion & Weak Magic-Byte Checks (`P1`, CONFIRMED):** `verify_repair` accepts `"approved"` / `"scheduled"` / `"in_progress"` jobs (`repair_verification_workflow.py:232`) and verifies `"partial"` AI sufficiency as `verified=True`; `detect_and_validate_image_format` accepts corrupt 20-byte headers without full image decoding (`image_storage.py:289-297`).
8. **Duplicate Passport Records & Missing Temporal Context (`P1`, CONFIRMED):** `add_maintenance_record` ([property_memory_workflow.py](file:///c:/Users/Vishvapriya/OneDrive/ドキュメント/PROPVERSE%20AI/workflows/property_memory_workflow.py#L427)) allows duplicate `complaint_id` entries; `agents/predictive_agent.py:95-102` omits `recorded_at`, `complaint_text`, and `tenant_confirmation_status` from LLM evidence lines.
9. **Workflow Bypass & Stalled Offers (`P1`, CONFIRMED):** Default `enable_technician_dispatch=False` lets repairs complete without technician reservation; expired offers detected during `accept_job_offer` never trigger `reassign_job`; invalid `expires_at` silently never expires; zero observability (`0` `logging` calls across the repo).

---

## 2. Deep Audit Scope

- **Core Python Modules:** `agents/{complaint_agent,emergency_agent,technician_agent,predictive_agent,llm_config}.py`, `prompts/complaint_prompt.py`, `schemas/{complaint_schema,emergency_schema,technician_schema,workflow_schema}.py`, `services/{in_memory_store,technician_directory,technician_dispatch_service,notification_service,image_storage,visual_inspection_service}.py`, `workflows/{complaint_workflow,approval_workflow,repair_job_workflow,repair_verification_workflow,property_memory_workflow,property_maintenance_workflow}.py`.
- **Tests & Live Scripts:** All 15 `tests/test_*.py` suites (`251` test cases), `tests/conftest.py`, `scripts/{test_groq_connection_live,test_groq_vision_live}.py`, `live_groq_property_history_test.py`, `test_groq.py`.

---

## 3. Existing Implementations Inspected

| Layer | Modules Inspected | Persisted? | Production Telemetry / Logging? |
|---|---|---|---|
| Config & Prompts | `agents/llm_config.py`, `prompts/complaint_prompt.py`, `.env.example`, `pytest.ini` | `.env` file only | None (`0` logger calls) |
| Schemas | `schemas/{complaint,emergency,technician,workflow}_schema.py` | Stateless Pydantic v2 / TypedDict | None |
| Agents | `agents/{complaint,emergency,technician,predictive}_agent.py` | Stateless | None |
| Services | `services/{in_memory_store,technician_directory,technician_dispatch_service,notification_service,image_storage,visual_inspection_service}.py` | In-memory dicts + `tempfile.mkdtemp()` | None |
| Workflows | `workflows/{complaint,approval,repair_job,repair_verification,property_memory,property_maintenance}_workflow.py` | In-memory `PropertyPassport` / `RepairJob` (`persisted=False`) | None |

---

## 4. Agent-by-Agent Quality Assessment

### 4.1 Complaint Intelligence Agent (`agents/complaint_agent.py:analyze_complaint`, `prompts/complaint_prompt.py`)
- **A. Input Handling:** Checks `isinstance(complaint_text, str) and complaint_text.strip()` and `isinstance(property_memory, Mapping)` (`lines 55-58`). **Gaps:** No maximum character/token length guard (very long inputs hit Groq context limits unhandled until 400 error); `property_memory` internal dict structure is not schema-validated (malformed `recent_complaints` entries other than `Mapping` or non-list cause `AttributeError`/`TypeError` inside `build_complaint_input_with_history`, `lines 46-73`); raw tenant text is interpolated unescaped after history (`HumanMessage` at `line 104`), creating prompt-injection exposure.
- **B. AI Reasoning Quality:** Calls `create_groq_llm().with_structured_output(ComplaintAnalysis)`. **Gaps:** No deterministic post-validation of `required_skill` against `TechnicianAgent`'s `_SKILL_GROUPS` (LLM could output `"roofing_specialist"` which matches zero skills in `_SKILL_GROUPS`); `confidence` is purely LLM self-reported (uncalibrated); `issue_type` is single-value `Literal[...]`, forcing multi-issue complaints to drop secondary issues.
- **C. Output Correctness:** Pydantic enforces enums (`IssueType`, `SeverityLevel`), `confidence in [0, 1]`, non-empty `required_skill`/`recommended_action`. **Gaps:** Contradiction possible (e.g., `severity="critical"` with `safety_risk=False`, or `issue_type="plumbing"` with `required_skill="electrician"`). No `clarification_needed` or `missing_details` field exists for vague complaints.
- **D. Failure Handling:** Wraps exceptions cleanly into `ComplaintConfigurationError` or `ComplaintAnalysisError` without mock fallback (`lines 64-79`). **Gap:** Underlying `create_groq_llm()` has `request_timeout=None`; live `analyze_complaint()` inference was **NOT VERIFIED** in this audit.

### 4.2 Emergency Assessment Agent (`agents/emergency_agent.py:assess_emergency`)
- **A. Input Handling:** Rejects non-string/empty `complaint_text` (`lines 277-278`). No length limit or injection isolation.
- **B. AI Reasoning Quality:** Uses `create_groq_llm().with_structured_output(EmergencyAssessment)` followed by `_enforce_tier1_safety_floor(cleaned_text, validated)` (`lines 210-238`). **Gaps:**
  1. `_enforce_tier1_safety_floor` (`lines 221-229`) checks `any(phrase in lowered for phrase in ("evacuate", "move to", "safety", "stay clear", "emergency services"))` — matching `"safety"` alone prevents prepending mandatory urgent guidance when an LLM outputs weak advice like `"Wait for safety inspection next week"`.
  2. `_TIER1_CRITICAL_RULES` uses literal regex word-boundary hits with **no negation handling** and **missing hazard terms** (`"electric shock"`, `"electrocution"`, `"carbon monoxide"`, `"shortcircuit"` without space, `"ceiling fell"`).
  3. Downstream `complaint_workflow._build_emergency_context` passes `ComplaintAnalysis` summary inside `complaint_text` to `assess_emergency`, meaning `_match_tier1_safety_rule(cleaned_text)` actually scans **the appended ComplaintAnalysis text too** (harmless here since `ComplaintAnalysis` has fixed fields, except `recommended_action` is NOT appended).
- **C. Output Correctness:** `EmergencyAssessment` validates `emergency_type` required when `is_emergency=True` (`emergency_schema.py:44-50`). **Contradiction risk:** LLM can return `severity="critical"` with `is_emergency=False, escalation_required=False` when no `_TIER1_CRITICAL_RULES` pattern matches (`_derive_tier_outcome` in `complaint_workflow.py:46` catches `severity == "critical"` and forces `"Tier 1 - Critical"`, **but** the `EmergencyAssessment` object itself still keeps `is_emergency=False` and `escalation_required=False`!).
- **D. Failure Handling:** Raises `EmergencyConfigurationError` / `EmergencyAssessmentError`. Live `assess_emergency()` call: **NOT VERIFIED** in this audit.

### 4.3 Technician Recommendation Agent (`agents/technician_agent.py:match_technicians`)
- **A. Input Handling:** Validates `ComplaintAnalysis`, sequence of technicians, `max_results >= 1`, and required candidate dict fields (`lines 169-181`). **Gaps:** `_normalize_candidate` silently ignores extra keys (no GPS coordinate validation); `_extract_qualifications` coerces non-string list items via `str(item)`.
- **B. AI Reasoning Quality:** Deterministic filtering (`_skill_matches`, `_meets_qualifications`, `_matches_service_area`, availability ranking) runs first; optional LLM reranking (`use_llm_reranking=False` default) strips unknown IDs and appends omitted eligible candidates (`lines 349-358`). **Gaps:** `_rerank_with_injected_llm` does **not** receive `emergency_assessment` or Tier urgency context (`lines 306-329`), so if `use_llm_reranking=True`, Groq can demote a fast 5-min Tier 1 responder behind a slower 60-min higher-rated technician! Also `recommendation_reason` is built solely from deterministic stats after reranking, never explaining why the LLM reordered them.
- **C. Output Correctness:** Always grounded in supplied/directory records; never fabricates IDs. However, `estimated_arrival_minutes` is static self-reported metadata with zero GPS/distance grounding.
- **D. Failure Handling:** Raises `TechnicianConfigurationError` or `TechnicianMatchingError`. Live Groq reranking: **NOT VERIFIED**.

### 4.4 Predictive Maintenance Agent (`agents/predictive_agent.py:analyze_predictive_maintenance`)
- **A. Input Handling:** Validates `PropertyPassport` and enforces `PropertyIsolationError` across every record (`lines 194-203`). Short-circuits cleanly on empty history (`lines 205-210`).
- **B. AI Reasoning Quality:** LLM prompt receives `_format_record_evidence` lines (`lines 95-102`) + `RecurringIssueSummary`. **Gaps:** `_format_record_evidence` omits `recorded_at`, `complaint_text`, `tenant_confirmation_status`, `uploaded_image_ids`, and `visual_inspection_sufficiency` — depriving Groq of timestamps and repair outcomes! Also `_validate_report_grounding` checks `property_id` and `supporting_complaint_ids`, but allows duplicate recommendations for the same `(issue_type, maintenance_pattern)` and unverified prose in `supporting_evidence`.
- **C. Output Correctness:** Schema locks `cause_status="suspected"`, `is_cause_confirmed=False`, `is_future_failure_certain=False`, `repair_job_created=False`.
- **D. Failure Handling:** Raises `PredictiveConfigurationError` / `PredictiveMaintenanceAnalysisError`; `property_maintenance_workflow.py:653` isolates non-isolation failures into `predictive_maintenance_status="failed"`. Live predictive call: **NOT VERIFIED**.

### 4.5 Visual Inspection Service (`services/visual_inspection_service.py:GroqVisionProvider`, `VisualInspectionService`)
- **A. Input Handling:** Validates non-empty `job_id`, non-empty `images`, `VisionImageInput` instances, and non-empty `data_bytes` (`lines 347-361`). **Gaps:** Does not verify `data_bytes` actually decodes as a valid image if `inspect_images()` is called directly (bypassing `RepairImageService`); silently drops images beyond `MAX_GROQ_VISION_IMAGES = 3` (`_select_representative_images`, keeping at most 1 before + 1 after + 1 extra).
- **B. AI Reasoning Quality:** Rejects 4 hardcoded text-only models (`_TEXT_ONLY_GROQ_MODELS`, `lines 33-40`) — **brittle blocklist**: any newly released text-only Groq model not in those 4 names bypasses the pre-check and fails at runtime with HTTP 400! Defaults to `qwen/qwen3.8-27b`.
- **C. Output Correctness:** Forces `safety_cleared_by_image = False`, overrides `job_id`, `issue_type`, `inspected_image_ids`, and `before/after_image_quality="not_provided"` if absent (`lines 315-326`). **Gap:** `confidence_score` is uncalibrated LLM output; hallucinations within `visual_observations` / `visible_damage` cannot be deterministically caught.
- **D. Failure Handling:** `create_groq_vision_llm` omits `request_timeout` and `max_retries` alignment with `llm_config.py`. Live Groq multimodal inference: **NOT VERIFIED** (`tests/sample_images/{before,after}_repair.jpg` exist on disk, but live script has not been executed with them).

---

## 5. Complaint Intelligence Gaps (10 Scenarios + Mechanisms)

| # | Conceptual Scenario | Actual Code Behavior (`agents/complaint_agent.py`, `prompts/complaint_prompt.py`, `schemas/complaint_schema.py`) | Status / Gap |
|---|---|---|---|
| 1 | Clear: *"Water leakage in bathroom."* | Properly formatted into prompt; LLM outputs `plumbing`, `urgent`/`routine`, `plumber`. | **Implemented** (live untested in this session) |
| 2 | Ambiguous: *"Something is wrong in my room."* | Prompt Guideline 9 tells LLM to use `other`, `routine`, lower `confidence`, recommend clarification. | **Partial Gap:** No dedicated `needs_clarification: bool` or `clarifying_questions: list[str]` schema field. |
| 3 | Multiple issues in one complaint | `ComplaintAnalysis.issue_type` is scalar `IssueType` and `required_skill` is single `str`. | **Confirmed Gap:** Cannot emit secondary issues/skills; second trade is dropped. |
| 4 | Missing property details | `analyze_complaint` works without `property_memory`; `run_property_maintenance_workflow` requires non-empty `property_id`. | **Implemented** (defaults to `PROP-001` in workflow signature if omitted). |
| 5 | Contradictory info (*"No leak, water pouring"*) | Prompt gives no explicit tie-break rule for negated vs affirmative hazards; `_TIER1_CRITICAL_RULES` triggers false-positive Tier 1 on `"water pouring"`. | **Confirmed Gap:** No negation parsing or contradiction detection. |
| 6 | Duplicate complaint submission | Zero duplicate/idempotency check in `complaint_agent.py`, `complaint_workflow.py`, or `add_maintenance_record`. | **Confirmed Gap:** Same complaint text/ID creates duplicate `RepairJob`s and duplicate `PropertyMaintenanceRecord`s. |
| 7 | Irrelevant or malicious instructions | Raw `complaint_text` placed directly inside `HumanMessage` (`complaint_prompt.py:104`) with no delimiter isolation or max length. | **Confirmed Risk:** Vulnerable to prompt injection overriding `recommended_action` or severity (except Tier 1 rules). |
| 8 | Tamil or Tanglish complaint | `COMPLAINT_SYSTEM_PROMPT` mentions *"informal phrasing... minor spelling errors"* (`line 11`), zero multilingual/Tamil/Tanglish examples; `_TIER1_CRITICAL_RULES` is English-only! | **Confirmed Gap:** Tanglish emergencies (e.g., *"current shock"*, *"thee pidichiruchu"*, *"wire spark aaguthu"*) bypass deterministic Tier 1 rules! |
| 9 | Complaint with previous history | `build_complaint_input_with_history` injects up to last 5 records + `recurring_issues` before `complaint_analysis`. | **Partial Gap:** Truncates >5 prior records (`recent_items[-5:]`) and omits `complaint_text` & `emergency_escalation_required`. |
| 10 | Complaint with no history | `build_complaint_input_with_history` returns raw `complaint_text` when `record_count == 0` or `None`. | **Implemented**. |

---

## 6. Emergency Safety Gaps (Tier 1 / Tier 2 / Tier 3)

Tier definitions (`workflows/complaint_workflow.py:44-74`, `agents/emergency_agent.py:30-42`) are **preserved**:
- **Tier 1 - Critical:** `is_emergency=True` or `severity="critical"` -> `emergency_escalation_required=True`, immediate safety guidance, `busy` technicians excluded.
- **Tier 2 - Urgent:** `severity="urgent"` (`is_emergency=False`) -> `owner_manager_notification_required=True`, `escalation_required=False`.
- **Tier 3 - Routine:** `severity="routine"` (`is_emergency=False`) -> `owner_manager_notification_required=False`.

**Confirmed Safety Defects & Weaknesses:**
1. **`_enforce_tier1_safety_floor` Guidance Bypass (`P0`, CONFIRMED — `agents/emergency_agent.py:221-229`):** Because `has_safety_instruction` returns `True` if the single word `"safety"` appears anywhere in the LLM's `immediate_safety_guidance`, a downgraded LLM guidance like `"Wait for routine safety visit"` passes unmodified and omits emergency evacuation/contact instructions!
2. **State Inconsistency on Unmatched Critical (`P1`, CONFIRMED — `agents/emergency_agent.py:215-217` + `complaint_workflow.py:46`):** If no `_TIER1_CRITICAL_RULES` keyword hits and the LLM outputs `severity="critical", is_emergency=False, escalation_required=False`, `_derive_tier_outcome` labels it `"Tier 1 - Critical"`, yet `EmergencyAssessment.is_emergency` and `escalation_required` remain `False`! (Downstream `RepairJob` and `PropertyMaintenanceRecord` use `or` checks, masking it partially, while `assessment.is_emergency` stays `False`.)
3. **Tier 1 False Negatives (`P1`, CONFIRMED):** Missing English hazard terms (`"electric shock"`, `"electrocution"`, `"carbon monoxide"`, `"co leak"`, `"shortcircuit"`, `"roof caved"`, `"ceiling fell"`, `"shattered glass"`) and zero Tamil/Tanglish life-safety terms in `_TIER1_CRITICAL_RULES`.
4. **Tier 1 False Positives (`P2`, CONFIRMED):** Keyword-pair rule 1 (`"water"` + `"switch"`/`"wire"`) and `"smoke"`/`"fire"` fire even under negation (`"no active fire"`, `"no water leak on switch"`).
5. **Emergency Clearance Guard:** **PROPERLY ENFORCED** (`safety_cleared_by_image=False`, `emergency_cleared=False`, `safety_guidance_delayed=False` locked as `Literal` constants across `VisualInspectionResult`, `RepairVerificationResult`, `RepairJob`, `OwnerApprovalWorkflowResult`, `PropertyPassport`, and `PropertyMaintenanceWorkflowResult`).

---

## 7. Technician Matching and Operations Gaps

- **Matching:** Skill (`_SKILL_GROUPS`), qualification (`_meets_qualifications`), area (`_matches_service_area`), and availability filtering work deterministically. **Defects:**
  - `use_llm_reranking=True` omits `emergency_assessment`/Tier priority from `_rerank_with_injected_llm` (`technician_agent.py:306-329`), risking slow ETA ordering on Tier 1 jobs.
  - `_matches_service_area` ([lines 245-246](file:///c:/Users/Vishvapriya/OneDrive/ドキュメント/PROPVERSE%20AI/agents/technician_agent.py#L245-L246)): technicians with **no `service_areas` defined** are treated as eligible (`return True, 1`) even when `service_area` is explicitly filtered!
  - `TechnicianDirectoryService.register_technician` rejects duplicate IDs (`DuplicateTechnicianError`), **but** does not prevent duplicate names/profiles under different IDs or stale profiles.
- **Availability:** Stored independently on `TechnicianProfile.availability` + `active_job_id` (not derived from `assignments`). **Defects:**
  - `register_technician(..., availability="busy")` or `set_availability(..., "busy")` succeeds with `active_job_id=None` (`technician_directory.py:105, 270`).
  - `complete_job`, `cancel_job`, `fail_dispatch` swallow `TechnicianAvailabilityError` with `pass` (`technician_dispatch_service.py:665, 736, 801`), risking stuck `"busy"` technicians if job IDs diverge.
- **Offers & Reassignment:**
  - Multiple jobs CAN hold simultaneous `"offered"` offers for one `"available"` technician; first to accept wins `reserve_for_job`, second fails in `accept_job_offer` without auto-reassignment for the losing job.
  - `_is_expired` (`lines 44-60`) silently returns `False` on invalid ISO timestamps; `accept_job_offer` detects expiry (`lines 309-318`) and raises `OfferStateError` without calling `reassign_job`; no background expiry timer exists; `reassign_job` never notifies owners and never re-queries directory beyond initial `recommended_technicians`.
- **Dispatch & Concurrency:**
  - `confirm_dispatch` strictly requires `offer.status == "accepted"` (`line 562`). **Defect:** `send_job_offer` and `confirm_dispatch` ignore `NotificationDeliveryRecord(status="failed")`, reporting `technician_dispatched=True` even when technician notification failed!
  - Single-process `RLock` prevents thread races within one worker (`test_7`), **NOT multi-worker or distributed concurrency** across multiple backend processes.
  - Jobs with `"pending"` technician response stay `"offer_pending"` indefinitely with unstored synthetic `DispatchAssignment` (`property_maintenance_workflow.py:474`).
- **GPS Readiness:** `NOT IMPLEMENTED` (`0` matches for `latitude`, `longitude`, `location_updated_at`, `location_source`, `haversine`, or road ETA).

---

## 8. Owner Approval and Repair Lifecycle Gaps

- **Approval (`workflows/approval_workflow.py`):** Defaults strictly to `"pending"` (`auto_approved=False`), preserves Tier 1 safety guidance across all states. **Gaps:** No `approved_by` actor authorization check, no approval timestamp/timeout, no duplicate-approval idempotency guard, and `OwnerApprovalWorkflowResult` cannot block approval on a cancelled/already-closed complaint (stateless function).
- **Repair Lifecycle (`workflows/repair_job_workflow.py`):**
  - `ALLOWED_TRANSITIONS` enforces valid single-step transitions (`approval_pending` -> `approved`/`approval_rejected` -> `scheduled` -> `in_progress` -> `completed`/`cancelled`).
  - **Bypass Paths:**
    1. When `enable_technician_dispatch=False` (default in `run_property_maintenance_workflow`), `repair_job_lifecycle_node` advances `RepairJob` to `completed` with `referenced_technician_id` set and `technician_dispatched=False` — bypassing offers, acceptance, and availability locking (`lines 388-397`).
    2. Duplicate `repair_transitions=["scheduled", "scheduled"]` succeeds silently without error if handled via `if target_status == "scheduled" and job.status == "scheduled": continue` (`line 488`), whereas `["in_progress", "in_progress"]` raises unhandled `RepairJobTransitionError`.
    3. `verify_repair()` permits verification on `"approved"`, `"scheduled"`, or `"in_progress"` jobs (`_NON_VERIFIABLE_JOB_STATUSES` only excludes `approval_rejected` and `cancelled`, `repair_verification_workflow.py:37-39`), allowing premature `"verified"` outcomes before `RepairJob.status == "completed"`.
    4. `RepairJob` lacks a `"verified"` or `"closed"` status (verification intentionally keeps `repair_job_status_unchanged=True`, leaving closure unmodeled).

---

## 9. Image Upload and Vision AI Gaps

- **Upload & Storage (`services/image_storage.py`):**
  - Enforces 5 MB cap, MIME match, job/property/technician ID match, SHA-256 checksum, and path-traversal guard (`_resolve_safe_path`).
  - **Defects:**
    1. Signature-only check (`detect_and_validate_image_format`, `lines 289-297`) accepts malformed/truncated files as long as the first 16–24 header bytes match JPEG/PNG/WebP magic bytes (no image parser decode check).
    2. Duplicate image uploads (identical SHA-256 bytes uploaded repeatedly for the same job) are not deduplicated.
    3. Default `RepairImageService()` spawns an unmanaged `tempfile.mkdtemp()` directory per instance (`line 135`) that is never auto-cleaned unless `cleanup_all()` is explicitly called; two instances created without sharing a `LocalTemporaryImageStorage` cannot see each other's files.
- **Vision & Verification (`services/visual_inspection_service.py`, `workflows/repair_verification_workflow.py`):**
  - Properly prevents `safety_cleared_by_image`, catches vision failures (`manual_review_required=True`), and rejects verification when tenant rejects or AI conflicts with tenant confirmation.
  - **Defects:**
    1. **False-positive risk on partial evidence (`lines 398-441`):** `low_quality` only rejects `evidence_sufficiency in ("insufficient", "unclear")`. When Vision AI reports `evidence_sufficiency="partial"` and `apparent_repair_improvement="partial"` (`visible_damage=[]`), and tenant confirms, `verify_repair` marks the repair **`verified=True`** (`test_15_and_16` explicitly exercises `sufficiency="partial"` -> `verified=True`)!
    2. **Silent Vision Skip:** Passing `repair_images` to `run_property_maintenance_workflow` with default `run_visual_inspection=False` (and `visual_inspection_service=None`) skips Vision AI completely while still counting `has_after_image=True` (`repair_verification_workflow.py:534-535`) as sufficient evidence for `"verified"`!
    3. **3-Image Cap:** `_select_representative_images` silently drops uploaded images beyond 3 (`MAX_GROQ_VISION_IMAGES=3`).
    4. **No live multimodal proof:** `qwen/qwen3.8-27b` real HTTPS call has not been executed (`NOT VERIFIED`).

---

## 10. Property Memory and Passport Gaps

- **Confirmed Ephemerality:** Strictly in-memory (`in_memory_only=True`, `persisted=False`); no locking around concurrent updates (`add_maintenance_record` returns a copied `PropertyPassport`, so two concurrent workflows reading the same `PropertyPassport` overwrite each other's updates — classic lost-update race).
- **Duplicate Maintenance Records (`P1`, CONFIRMED):** `add_maintenance_record` (`property_memory_workflow.py:427`) never checks whether `complaint_id` is already in `passport.records`. Re-running or retrying a workflow appends duplicate records and inflates `passport.record_count`.
- **Timestamp & Ordering Gaps:** `recorded_at` is an unvalidated free-form string (`Optional[str]`), never validated as ISO-8601 and never sorted chronologically (`recent_items[-5:]` assumes insertion order equals time order).
- **Incomplete Record Writes:** `property_passport_update_node` (`property_maintenance_workflow.py:610-633`) writes a maintenance record even when approval is `pending`/`rejected`, `repair_job` is `None`, or `verification_result` is `None`/unverified.

---

## 11. Predictive Maintenance Gaps

- **Nature of Logic:** Rule-assisted LLM summarization, **NOT** statistical/ML forecasting (`agents/predictive_agent.py`). Deterministic `_compute_recurring_issues` groups `(issue_type, normalized required_skill)` for `occurrence_count >= 2`; Groq generates `PredictiveMaintenanceRecommendation` text over those records.
- **Confirmed Gaps:**
  1. **Missing Temporal & Text Signals (`lines 95-102`):** `_format_record_evidence` omits `recorded_at`, `complaint_text`, `tenant_confirmation_status`, and `visual_inspection_sufficiency`, making time-decay or repeat failure severity impossible for the LLM to assess accurately.
  2. **Weak Grounding Checks (`lines 146-169`):** Validates `property_id` and `supporting_complaint_ids`, but does not block duplicate recommendations for the same `issue_type`, uncalibrated `risk_level` inflation, or hallucinated `supporting_evidence` claims.
  3. **Live Groq Call:** `NOT VERIFIED` in this session.

---

## 12. LangGraph Orchestration Gaps & 12-Scenario Execution Trace

### Architecture Mechanics
- `build_property_maintenance_workflow` compiles `StateGraph(_OrchestratorState)` with **no checkpointer**, **no `interrupt()`**, and **no `RetryPolicy`**.
- **Unreachable / Dead Nodes:** None — all 9 nodes are reachable from `START`.
- **Conditional Edges:** Only `_route_unless_halted` after `complaint_analysis`, `emergency_assessment`, and `technician_recommendations`; downstream nodes (`owner_approval` -> `repair_job_lifecycle` -> `repair_verification` -> `property_passport_update` -> `predictive_maintenance`) execute unconditionally, using internal `if` checks to emit `skipped_stages`.

### Trace of All 12 Scenarios (`workflows/property_maintenance_workflow.py`)

| # | Scenario | Actual Execution Path & Outcome | Verdict |
|---|---|---|---|
| 1 | Normal complaint -> verified repair | Runs all stages synchronously when all future args (`approval_decision="approved"`, `technician_responses`, `repair_transitions`, `repair_evidence`, `tenant_confirmation="confirmed"`) are pre-supplied. | **Incomplete in real async life** (requires synchronous inputs; no pause/resume). |
| 2 | Tier 1 emergency complaint | `property_history_retrieval` -> `complaint_analysis` -> `emergency_assessment` (`_TIER1_CRITICAL_RULES` unless bypassed by weak `"safety"` wording) -> `technician_recommendations` (filters out `busy`) -> `owner_approval` preserves guidance even if pending/rejected. | **Mostly Working**, except `_enforce_tier1_safety_floor` `"safety"` substring bug & English-only keywords. |
| 3 | Owner approval rejected | `owner_approval` returns `approval_rejected`; `repair_job_lifecycle` skips; `repair_verification` skips; `property_passport_update` **still appends record** if `property_passport` passed! | **Working**, though passport records rejected/unrepaired complaint. |
| 4 | No technician available | `technician_recommendations=[]`; if `approval_decision="approved"` and `enable_technician_dispatch=True`, `repair_job_lifecycle_node` calls `svc.reassign_job` -> sets `no_technician_available=True`; `repair_verification` skips. **If `enable_technician_dispatch=False`**, `repair_job` is created with `referenced_technician_id=None` and advances via `repair_transitions`! | **Partial Defect** when dispatch flag is False. |
| 5 | Technician rejects offer | In `enable_technician_dispatch=True` with `technician_responses={"T1": "rejected", "T2": "accepted"}`, `reject_job_offer` triggers `reassign_job` -> `T2` accepts -> `confirm_dispatch` -> completes & releases `T2`. No owner alert emitted. | **Works in batch test**, missing owner notification & async callback. |
| 6 | Technician offer expires | Only works if caller passes `technician_responses={"T1": "expired"}` (calls `expire_job_offer`). Real `expires_at` clock expiration is **never checked automatically**. | **Incomplete** (no timer/sweeper). |
| 7 | Technician accepts | Calls `accept_job_offer` (atomic `RLock` reserve) -> `confirm_dispatch` -> `technician_dispatched=True`. Fails if multi-worker or `RepairImageService` uses wrong tech ID mismatch? Match preserved via `referenced_technician_id`. | **Single-process only**. |
| 8 | Notification provider fails | `NotificationService.notify` catches exception -> returns `status="failed"`. `send_job_offer` and `confirm_dispatch` **ignore failure**, setting `technician_dispatched=True` and `notification_dispatched=False`. | **Confirmed P0 Defect**. |
| 9 | Repair image upload fails | `active_image_service.upload_image(...)` raises `ImageValidationError` uncaught inside `repair_verification_node` (`line 570`), **crashing the entire LangGraph run**! | **Confirmed P1 Defect** (no graceful `failed_stage="repair_verification"`). |
| 10 | Vision provider fails | `verify_repair` catches `VisualInspectionError` (`repair_verification_workflow.py:525`), sets `manual_review_required=True`, `verification_status="follow_up_required"`, `verified=False`. | **Works Properly**. |
| 11 | Tenant rejects repair | `verify_repair` sets `verification_status="verification_rejected"`, `follow_up_required=True`, `verified=False`. Does **not** re-open `RepairJob` (stays `"completed"`, `repair_job_status_unchanged=True`). | **Works per design**, though follow-up job creation is unimplemented. |
| 12 | Failure during passport update | `add_maintenance_record` raises `PropertyIsolationError` / `PropertyMemoryDataError` uncaught at `line 620` -> graph crashes after already dispatching/mutating `InMemoryOperationsState`! | **Confirmed P1 Defect** (side-effects precede crash). |

---

## 13. Architecture and Code Quality Gaps

- **Circular Import (`P0`, CONFIRMED):** `services/__init__.py` -> `services/image_storage.py:25` (`from workflows.repair_job_workflow import RepairJob`) -> `workflows/__init__.py` -> `workflows/complaint_workflow.py` -> `workflows/property_memory_workflow.py` -> `workflows/repair_verification_workflow.py:7` -> `from services.image_storage import ImageStorageError`.
- **Protocols vs. Hardcoded In-Memory Coupling:**
  - `ImageStorage`, `ImageMetadataRepository`, `NotificationProvider`, and `VisionProvider` have clean `Protocol` abstractions.
  - **HOWEVER**, `TechnicianDirectoryService`, `AvailabilityService`, `NotificationService`, and `TechnicianDispatchService` have **no Repository Protocol** — all 4 are directly hardcoded to the concrete `InMemoryOperationsState` dict container and `get_shared_operations_store()` singleton! Swapping to PostgreSQL requires rewriting or refactoring those 4 service internals.
- **Duplicate Logic:** `create_groq_vision_llm` (`visual_inspection_service.py:126-161`) duplicates `create_groq_llm` (`agents/llm_config.py:24-54`); `_derive_tier_label` is duplicated in `approval_workflow.py:111`, `repair_job_workflow.py:151`, and `property_memory_workflow.py:126`.
- **Zero Logging:** `0` logging statements across all production modules.
- **Legacy Unused File:** `test_groq.py` (root) duplicates connectivity testing without using `create_groq_llm()`.

---

## 14. Test Coverage Gaps (Quality Audit)

Tests are fast and disciplined (0 real API leaks in `tests/`), **but exhibit major blind spots**:

| Area | What Existing Tests Actually Prove | Confirmed Test Quality Gap |
|---|---|---|
| Agents (`complaint`, `emergency`, `predictive`) | `tests/conftest.py` keyword mocks match fixture test strings; `test_groq_integration.py` asserts constructor kwargs + simple `RuntimeError`. | No tests for multi-issue complaints, prompt injection, Tamil/Tanglish, negation (`"no active fire"`), weak `"safety"` bypass in `_enforce_tier1_safety_floor`, or live multi-agent Groq outputs. |
| Groq Reliability (`test_groq_reliability.py`) | Offline `MockTransport` proves `openai` SDK retry/backoff/jitter/`Retry-After`/`401/403`/`5xx`. | Passes because explicit `request_timeout` was injected via subclass wrapper in test, masking that `agents/llm_config.py` still defaults to `request_timeout=None`! |
| Technician Operations (`test_technician_operations.py`) | Sequential CRUD, `AvailabilityService.reserve_for_job` 6-thread race (`test_7`), sequential offer rejection/timeout/reassignment, happy dispatch. | **Missing:** Concurrent `dispatch.accept_job_offer` racing across two jobs; `InMemoryNotificationProvider(fail_on_recipient=...)` failure during dispatch; `cancel_job` releasing availability; `accept_job_offer` expired offer reassignment. |
| Image Upload & Vision (`test_visual_repair_verification.py`) | Magic header checks with 22-byte synthetic `_JPEG_BYTES`; mocked `_FakeVisionProvider`. | **Missing:** Corrupt payload after valid magic header; duplicate image upload handling; >3 images truncation impact; **live `qwen/qwen3.8-27b` inference** (`NOT VERIFIED`). |
| Orchestrator (`test_property_maintenance_workflow.py`) | Happy path + `complaint`/`emergency` node failure handling. | `test_invalid_repair_transition_is_rejected` (`line 266`) asserts raw exception crash rather than `failed_stage` recovery; missing tests for image upload crash inside `repair_verification_node` and partial passport update rollback. |
| Property Memory (`test_property_memory_workflow.py`) | Cross-property isolation and deterministic grouping. | **Missing:** Duplicate `complaint_id` append check, chronological out-of-order `recorded_at`, concurrent passport mutation race. |

---

## 15. Real-World Scenario Results

| Scenario | Readiness | Notes |
|---|---|---|
| Multiple properties / tenants / owners | **Partially Supported** | `property_id` isolation works in memory; no owner/tenant ownership auth or persistent DB. |
| Multiple technicians & simultaneous complaints | **Partially Supported (Single Process Only)** | `RLock` protects threads in one Python process; breaks across multiple workers; `PropertyPassport` updates can race. |
| Emergency escalation & failed/repeated repairs | **Partially Supported** | Tier 1 safety rules work with noted keyword/bypass bugs; verification rejects failed repairs; auto-reopening new `RepairJob` on rejection is unimplemented. |
| Delayed repairs / async technician/owner responses | **Unsupported** | Synchronous one-shot LangGraph only; no checkpointer, pause/resume, or expiry timer. |
| Application restart | **Unsupported** | All `InMemoryOperationsState`, `PropertyPassport`, and `InMemoryImageMetadataRepository` data is lost. |
| External provider outage | **Partially Supported** | Text agents wrap failures cleanly; `NotificationService` failure is silently ignored by dispatch; Groq `request_timeout=None` risks hanging calls. |

---

## 16. Critical Hidden Defects & Findings Registry (P0–P3)

| ID | Sev | Conf | Feature & Location | Evidence & Actual Behavior | Expected Behavior & Reproduction |
|---|---|---|---|---|---|
| **F-01** | **P0** | `CONFIRMED` | Emergency safety floor (`agents/emergency_agent.py:_enforce_tier1_safety_floor` L221-229) | Checks `if "safety" in lowered`; weak LLM advice containing `"safety"` suppresses mandatory emergency guidance. | Always ensure evacuation + `"do not touch"`/`"emergency services"` guidance for Tier 1 hits. *Repro:* Tier 1 input + LLM returning `"Wait for safety visit."` |
| **F-02** | **P0** | `CONFIRMED` | Circular import (`services/image_storage.py:25` <-> `workflows/repair_verification_workflow.py:7`) | `import services` before `workflows` raises `ImportError` on `ImageStorageError`. | `import services` succeeds regardless of import order. *Repro:* `python -c "import services"` fails immediately. |
| **F-03** | **P0** | `CONFIRMED` | Notification failure ignored (`services/technician_dispatch_service.py` L242-280, L582-618) | `send_job_offer` and `confirm_dispatch` never check `notif.status == "failed"`; dispatch reports `technician_dispatched=True`. | Reject/escalate or flag dispatch failure when technician notification fails. *Repro:* `InMemoryNotificationProvider(fail_on_recipient="T1")` -> `confirm_dispatch` still succeeds. |
| **F-04** | **P0** | `CONFIRMED` | Uncaught exceptions & unstored assignment (`workflows/property_maintenance_workflow.py` L371-529) | `repair_job_lifecycle_node` lets transition/dispatch errors crash the graph; `"pending"` tech response mints unstored `DispatchAssignment` ID (L474-482). | Catch lifecycle errors -> `failed_stage`/`errors`; persist or omit synthetic assignment IDs. *Repro:* Invalid `repair_transitions=["completed"]` crashes graph. |
| **F-05** | **P0** | `CONFIRMED` | Unbounded Groq timeout (`agents/llm_config.py:49-54`, `services/visual_inspection_service.py:155-160`) | `create_groq_llm` and `create_groq_vision_llm` set no `request_timeout` (`Timeout(None)`), risking hung threads. | Configure explicit `GROQ_TIMEOUT_SECONDS` & `GROQ_MAX_RETRIES` centrally in `llm_config.py`. |
| **F-06** | **P1** | `CONFIRMED` | Expired offer stall & silent `expires_at` (`services/technician_dispatch_service.py` L44-60, L309-318) | Invalid `expires_at` returns `False`; expired offer detected in `accept_job_offer` does not call `reassign_job`. | Raise `OfferValidationError` on invalid ISO expiry; trigger/support reassignment on expiry and add expiry sweeper. |
| **F-07** | **P1** | `CONFIRMED` | Silent availability release swallow (`services/technician_dispatch_service.py` L665, L736, L801) | `except TechnicianAvailabilityError: pass` hides release failures during `complete_job`/`cancel_job`/`fail_dispatch`. | Surface inconsistency errors or derive availability directly from active assignments. |
| **F-08** | **P1** | `CONFIRMED` | Verification premature / partial-evidence pass (`workflows/repair_verification_workflow.py` L232, L401, L425, L534) | Allows verifying non-completed jobs (`"approved"`/`"scheduled"`/`"in_progress"`), verifies `sufficiency="partial"` as `verified=True`, skips Vision AI when `run_visual_inspection=False`. | Require `job.status == "completed"` (or explicit override) and `"sufficient"` evidence when visual inspection runs. |
| **F-09** | **P1** | `CONFIRMED` | Duplicate passport records & weak predictive evidence (`workflows/property_memory_workflow.py:427`, `agents/predictive_agent.py:95-102`) | `add_maintenance_record` appends duplicate `complaint_id` entries; predictive prompt lacks `recorded_at` & `complaint_text`. | Deduplicate/upserting by `complaint_id` and include `recorded_at` + summary text in predictive records. |
| **F-10** | **P1** | `CONFIRMED` | Image validation header-only & temp dir leaks (`services/image_storage.py:289-297`, `property_maintenance_workflow.py:568`) | Corrupt payloads with valid 16-byte headers pass; `RepairImageService()` leaks temp dirs when instantiated per call. | Decode/verify image headers/structure properly; inject managed storage service. |
| **F-11** | **P1** | `CONFIRMED` | Tier 1 keyword false negatives/positives & English-only (`agents/emergency_agent.py:66-207`) | Misses `"electric shock"`, `"carbon monoxide"`, Tanglish hazards; triggers false Tier 1 on negated phrases (`"no water leak"` + `"switch"`). | Expand hazard patterns/negation checks and align `EmergencyAssessment.is_emergency` with `severity == "critical"`. |
| **F-12** | **P1** | `CONFIRMED` | Dispatch/Orchestrator sync-only & default bypass (`workflows/property_maintenance_workflow.py` L388-397, L707) | Default `enable_technician_dispatch=False` skips booking; no LangGraph checkpointer/interrupt; uncaught `upload_image`/`add_maintenance_record` crashes. | Add checkpointer/interrupt hooks, catch verification/memory node errors, enforce dispatch when assigning technicians. |
| **F-13** | **P1** | `CONFIRMED` | Single-process concurrency & missing repository interfaces (`services/in_memory_store.py`, `technician_*.py`) | Services hardcode `InMemoryOperationsState` + `RLock`; breaks across multiple backend workers/restarts. | Extract repository/lock protocols for DB/Redis injection by Backend/DB teams. |
| **F-14** | **P1** | `NOT VERIFIED` | Live Groq Vision (`qwen/qwen3.8-27b`) & live agent flows (`scripts/test_groq_vision_live.py`, `live_groq_property_history_test.py`) | Not executed live in this audit; blocklist `_TEXT_ONLY_GROQ_MODELS` only lists 4 models. | Run opt-in live tests and replace hardcoded blocklist with positive vision capability check/error handling. |
| **F-15** | **P2** | `CONFIRMED` | Missing owner reassignment alerts, arrival state, GPS, & zero logging | No owner alert on reassignment/exhaustion; no `arrived` status; `0` GPS fields; `0` `logging` calls; `service_area` empty techs match filtered zones (`technician_agent.py:245`). | Add structured logging, owner alerts, GPS/Haversine `DistanceService`, and fix empty `service_areas` eligibility when filtering by zone. |

---

## 17. Production Blockers

1. **Multi-worker race & data loss:** `InMemoryOperationsState`, `PropertyPassport`, and `LocalTemporaryImageStorage` lose all data on restart and cannot share locks across workers.
2. **No async pause/resume:** LangGraph has no checkpointer or `interrupt()` boundaries for owner approval, technician offer acceptance, or tenant confirmation.
3. **No HTTP API, Auth/RBAC, Real Notifications, or UI:** Zero FastAPI routes, zero user/panel interfaces, mock-only `NotificationService`.
4. **Safety & Reliability defects (F-01..F-05):** Guidance bypass on `"safety"` keyword, unbounded Groq socket timeout, notification-failure dispatch acceptance, uncaught workflow node crashes, and circular `services`/`workflows` import.
5. **Unverified Live Vision & Missing Marketplace (Module A):** Live `qwen/qwen3.8-27b` vision is unverified, and 100% of Property Marketplace is missing.

---

## 18. Recommended Fixes & Acceptance Criteria (Targeted, No Rebuilds)

- **Fix F-01 (`emergency_agent.py`):** Replace weak `"safety"` check in `_enforce_tier1_safety_floor` with mandatory safety-action tokens (`"evacuate"`, `"move away"`, `"move to safety"`, `"stay clear"`, `"do not touch"`, `"local emergency services"`), sync `is_emergency=True`/`escalation_required=True` whenever `severity == "critical"`, expand `_TIER1_CRITICAL_RULES` (electric shock, carbon monoxide, negation guard). *Acceptance:* Weak LLM guidance is always augmented; zero false negatives on critical test cases.
- **Fix F-02 (`image_storage.py` / `workflows`):** Move `RepairJob` schema (or interface) into `schemas/` or use `TYPE_CHECKING` in `image_storage.py`. *Acceptance:* `python -c "import services"` exits `0`.
- **Fix F-03 / F-06 / F-07 (`technician_dispatch_service.py`):** Check `notif.status == "failed"` on dispatch/offer, trigger/expose reassignment when `accept_job_offer` expires an offer, validate ISO `expires_at`, stop swallowing `TechnicianAvailabilityError`, notify owners on reassignment/exhaustion. *Acceptance:* New unit tests cover `fail_on_recipient`, concurrent multi-job `accept_job_offer`, and `cancel_job` release.
- **Fix F-04 / F-12 (`property_maintenance_workflow.py`):** Wrap `repair_job_lifecycle_node`, `repair_verification_node`, and `property_passport_update_node` error paths cleanly into `failed_stage` / `errors`; persist `"pending_acceptance"` cleanly or omit fake assignment IDs; add LangGraph `MemorySaver`/checkpointer & `interrupt()` hooks cleanly.
- **Fix F-05 (`llm_config.py` / `visual_inspection_service.py`):** Support `GROQ_TIMEOUT_SECONDS` (e.g., default `30.0`) & `GROQ_MAX_RETRIES` centrally in `create_groq_llm` and share it with `create_groq_vision_llm` (updating `test_groq_integration.py` assertions accordingly).
- **Fix F-08 / F-09 / F-10:** Guard `verify_repair` against uncompleted jobs (`status != "completed"`), treat `sufficiency="partial"` conservatively (`follow_up_required`), deduplicate `complaint_id` in `add_maintenance_record`, include `recorded_at` + complaint summary in `predictive_agent.py`, validate actual image integrity cleanly.

---

## 19. Team Responsibility Separation & AI Contracts

### Team Split
- **A. AI Agent / Orchestration (Your Responsibility):** Fixes **F-01, F-02, F-04, F-05, F-08, F-09, F-11, F-14**, LangGraph `interrupt()`/checkpointer interface, deterministic `DistanceService` + optional GPS inputs in `match_technicians`, `predictive_agent` temporal inputs, and future **Module A Marketplace AI Agents** (Discovery, Recommendation, Comparison, Enquiry/Lead).
- **B. Backend / API (Backend Team):** FastAPI server, JWT/RBAC, async job/offer callbacks resuming LangGraph threads, background offer-expiry worker, real SMS/WhatsApp/email `NotificationProvider`, owner reassignment alerting, complaint intake/closure endpoints, API rate limiting, and structured server logging.
- **C. Database / Persistence (Database Team):** PostgreSQL (+ PostGIS) schemas, atomic DB row/Redis distributed locks replacing `InMemoryOperationsState`, `langgraph-checkpoint-postgres`, S3 `ImageStorage`, and persistent `ImageMetadataRepository` & `PropertyPassport` adapters.
- **D. Frontend / UX (Frontend Team):** Tenant, Technician, Owner/Manager, and Super Admin UI panels consuming FastAPI APIs, photo uploads, live GPS updates, and Tier 1 emergency alert banners.
- **E. Shared Integration (Team Coordination):** Freeze Pydantic API contracts, LangGraph `thread_id` lifecycle/resume contract, repository protocols (`TechnicianRepository`, `DispatchRepository`, `PropertyMemoryRepository`) so Backend/DB swap into existing services without rewriting AI logic, plus GPS coordinate TTLs.

### AI Module Contracts Provided to Other Teams
1. **Inputs:** `complaint_text`, `complaint_id`, `property_id`, optional `property_memory`/`PropertyPassport`, optional `property_location` (upcoming), explicit `approval_decision`, `technician_responses`, `repair_images`/`RepairEvidence`, `tenant_confirmation`.
2. **Outputs (Strict Pydantic v2):** `ComplaintAnalysis`, `EmergencyAssessment`, `list[TechnicianRecommendation]`, `OwnerApprovalWorkflowResult`, `RepairJob`, `RepairVerificationResult` (`VisualInspectionResult`), `PropertyPassport`, `PredictiveMaintenanceReport`, and `PropertyMaintenanceWorkflowResult`.

---

## 20. Prioritized Implementation Roadmap

- **P0 (Immediate):** Fix `F-01` (Tier 1 guidance bypass), `F-02` (circular import), `F-03` (notification failure blindness), `F-04` (orchestrator uncaught errors & unstored assignment ID), `F-05` (central Groq `request_timeout` + vision factory unification), and run `F-14` (live Groq Vision & live history validation).
- **P1 (MVP End-to-End Maintenance):** Fix `F-06..F-12` (verification completion gating, passport deduplication, predictive timestamps, offer expiry handling, `interrupt()`/checkpointer pause-resume, repository protocol extraction); Backend/DB implement PostgreSQL, S3, FastAPI endpoints, real notifications, expiry scheduler, complaint closure; Frontend builds the 4 panels.
- **P2 (Production Hardening & GPS):** Distributed locks (`SELECT ... FOR UPDATE`/Redis), structured logging & observability, Technician `en_route`/`arrived` states, GPS coordinate ingestion + deterministic `DistanceService` in `match_technicians`.
- **P3 (Module A — Property Marketplace):** DB/Backend listing & viewing infrastructure -> AI Discovery, Recommendation, Comparison, Enquiry, and Lead Qualification agents.
