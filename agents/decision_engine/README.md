# PROPVERSE AI — Decision Engine (`agents/decision_engine/`)

Deterministic orchestration policy engine consuming outputs from Agents 1–5 (`classification_agent`, `ocr_agent`, `completeness_agent`, `cross_verification_agent`, `risk_assessment_agent`) to select the next authorized action:

- `RETRY_OCR` (when transient/recoverable OCR failure occurs below `max_ocr_retries`)
- `ESCALATE_CRITICAL_RISK`
- `REQUEST_MANUAL_VERIFICATION`
- `FLAG_CROSS_VERIFICATION_MISMATCH`
- `REQUEST_CLEARER_DOCUMENT`
- `REQUEST_MISSING_DOCUMENT`
- `WAIT_FOR_HUMAN_REVIEW`
- `GENERATE_FINAL_REPORT`
- `STOP_WITH_ERROR`

Optional LLM text explanations cannot override `selected_action`, alter severities, or fabricate evidence.
