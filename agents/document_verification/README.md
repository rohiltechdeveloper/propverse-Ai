# Dubai Document Verification Module (Classification + OCR & Data Extraction + Completeness)

> **Important Legal & Security Disclaimer:** None of the agents in this module (Classification, OCR Extraction, or Document Completeness) verify document authenticity, detect forgery, integrate with DLD government APIs, or confirm legal property ownership (`authenticity_verified=False`, `legal_ownership_verified=False`, `government_verified=False`).

---

## 1. End-to-End Architecture Overview

```text
Uploaded File (raw bytes + metadata)
       │
       ▼
services/document_file_validation.py       # Magic bytes, MIME, size, page/pixel bounds, encryption/JS guard
       │
       ▼
agents/document_verification/ocr_agent.py  # Agent 2: PyMuPDF native extraction + Pillow preprocessing + Tesseract OCR (eng/ara)
       │
       ▼
agents/document_verification/classification_agent.py  # Agent 1: Untrusted delimiter + PII redaction + 26-type Groq/schema classification
       │
       ▼
agents/document_verification/completeness_agent.py    # Agent 3: Configurable scenarios, deterministic matching, duplicate/expiry checks
       │
       ▼
agents/document_verification/cross_verification_agent.py  # Agent 4: Deterministic cross-document normalization, agreement, severity & score
       │
       ▼
agents/document_verification/risk_assessment_agent.py     # Agent 5: Deterministic risk rule engine, scoring, human review & escalation
```

### Modules
- **Risk Assessment Agent (`agents/document_verification/risk_assessment_agent.py`):** Evaluates package-level risk across 8 categories (`identity`, `document`, `property`, `ownership`, `financial`, `transaction`, `compliance_requirement`, `data_quality`), deduplicates multi-agent signals, computes deterministic risk scores `[0..100]`, builds human review queues, and optionally summarizes findings with Groq (`authenticity_verified=False`, `legal_ownership_verified=False`, `government_verified=False`, `fraud_declared=False`).
- **Document Cross-Verification Agent (`agents/document_verification/cross_verification_agent.py`):** Compares structured outputs across submitted documents across 7 categories (`identity`, `property_identifier`, `property_location`, `property_area`, `date`, `financial`, `ownership`) without claiming authenticity or fraud.
- **Document Completeness Agent (`agents/document_verification/completeness_agent.py`):** Evaluates a package of submitted documents against configurable scenario rules without hardcoding legal mandates or requiring Groq.
- **Document Classification Agent (`agents/document_verification/classification_agent.py`):** Classifies extracted text into 26 `DocumentType` values across 6 categories without trusting filenames or leaking PII.
- **OCR & Data Extraction Agent (`agents/document_verification/ocr_agent.py`):** Runs byte validation, page-level PDF/image extraction (`eng` / `ara`), deterministic Dubai field extraction, and optional Groq extraction fallback.
- **Pre-OCR File Validation (`services/document_file_validation.py`) & OCR Service (`services/document_ocr_service.py`):** Magic-byte enforcement, Pillow preprocessing, and `TesseractOCRBackend` subprocess execution.

---

## 2. Agent 3: Document Completeness Agent

### Public API & Signature
```python
from agents.document_verification import (
    evaluate_document_completeness,
    get_default_requirement_template,
)
```
`evaluate_document_completeness(completeness_input: DocumentCompletenessInput | Mapping[str, Any], *, llm: Optional[Any] = None) -> DocumentCompletenessOutput`

### Supported Configurable Scenarios (`VerificationScenario`)
> These are customizable starting categories, **not authoritative Dubai/DLD legal checklists**. Callers may pass custom `requirement_configuration` rules.

1. `property_ownership_verification`
2. `property_purchase_verification`
3. `property_sale_transfer_verification`
4. `off_plan_property_verification`
5. `mortgage_related_verification`
6. `rental_tenancy_verification`
7. `general_property_review`

### Configurable `DocumentRequirement` Fields
- `requirement_id`, `document_type`, `display_name`, `description`
- `required`, `applicable_conditions` (`RequirementCondition`: `eq`, `ne`, `in`, `not_in`, `is_true`, `is_false`, `exists`)
- `accepted_document_types`, `minimum_quantity`, `maximum_quantity`
- `expiry_check_required`, `allow_alternative_document`, `alternative_document_types`
- `allow_shared_document` (default `False` so one document cannot satisfy multiple unrelated mandatory requirements unless opted in)
- `confidence_threshold`, `required_fields`, `verification_notes`, `configuration_version`

### Deterministic Matching, Duplicates & Expiry Rules
- **Matching:** Mandatory requirements match before optional ones; primary `accepted_document_types` match before explicit `alternative_document_types`. Low-confidence classifications, `unknown`/`uncertain` statuses, `client_untrusted` unverified classifications, and OCR failures/unreadable docs **never** satisfy mandatory requirements. Failed/unreadable OCR docs are reported under `unreadable_documents` and `human_review_required=True` rather than falsely treated as "never uploaded".
- **Duplicate Detection:** Checks (1) exact `document_id`, (2) `sha256_checksum`, (3) `(document_type, hashed_reference_fingerprint)` for normalized Deed/Oqood/DLD/Emirates ID/Passport/Mortgage/NOC/Permit references, and (4) identical full extracted text hashes when documents do not carry distinct references. All duplicate reasons store masked/hashed identifiers only—never raw PII.
- **Expiry Assessment:** Checked against explicit `evaluation_date` ONLY on expiry-applicable document types or `expiry_check_required=True` requirements. Ignores `issue_date`/`date_of_birth`. Under default `date_format_preference="strict_unambiguous"`, ambiguous numeric dates (`03/04/2028`) return `expiry_requires_review` rather than guessing `DD/MM` vs `MM/DD`.
- **Completeness Score Formula:**
  $$\text{completeness\_score} = \text{round}\left(\frac{\sum_{r \in R_{\text{req,app}}} \min(r.\text{satisfied\_count}, r.\text{required\_count}) / r.\text{required\_count}}{|R_{\text{req,app}}|}, 4\right)$$
  - `not_applicable` requirements are excluded from the denominator.
  - Optional requirements (`required=False`) do not reduce the score.
  - Unreadable, expired, incomplete, uncertain, and missing documents contribute `0`.
  - A package with missing requirements, unreadable/expired/incomplete/duplicate/uncertain flags, or `human_review_required=True` never reports `overall_status="complete"`.

### Optional LLM Assistance (`enable_llm_assistance=True`)
- Deterministic matching is primary and independent of Groq.
- Optional LLM assistance uses `agents/llm_config.py` (`create_groq_llm` + `invoke_structured_with_json_mode_fallback`) strictly for `narrative_summary`, `unsatisfied_explanations`, and `suggested_alternatives` using PII-redacted deterministic findings isolated in `<<<UNTRUSTED_SUBMISSION_SUMMARY_START>>>` delimiters. LLM output can never override deterministic status or scores.

### Error Hierarchy (`schemas/document_completeness_schema.py`)
`DocumentCompletenessError` base class with controlled subclasses: `DocumentCompletenessInputError`, `InvalidRequirementConfigurationError`, `UnsupportedVerificationScenarioError`, `InvalidDocumentAssessmentError`, `DocumentMatchingError`, `DocumentCompletenessResourceLimitError`, `DocumentCompletenessTimeoutError`, `DocumentCompletenessLLMError`, `DocumentCompletenessOutputValidationError`.

### Future FastAPI Backend Integration Contract
Future FastAPI endpoints should:
1. Run uploaded bytes through `validate_ocr_document_bytes` -> `run_ocr_and_classify_document` -> `evaluate_document_completeness`.
2. Supply server-owned `verification_id`, server-side UTC `evaluation_date`, DB-resolved `property_context`, and scenario/custom `requirement_configuration`.
3. Persist structured `DocumentCompletenessOutput` metadata without storing raw binary bytes inside completeness records or exposing unmasked PII in notifications/logs.

### Synthetic Usage Example
```python
from datetime import date
from agents.document_verification import evaluate_document_completeness
from schemas.document_completeness_schema import (
    DocumentCompletenessInput,
    PropertyVerificationContext,
    SubmittedDocumentInput,
)

result = evaluate_document_completeness(
    DocumentCompletenessInput(
        verification_id="VER-SYNTH-100",
        verification_scenario="property_ownership_verification",
        evaluation_date=date(2026, 12, 30),
        property_context=PropertyVerificationContext(is_off_plan=False, has_mortgage=False),
        submitted_documents=[
            SubmittedDocumentInput(document_id="DOC-1", ocr_result=title_deed_ocr_output),
            SubmittedDocumentInput(document_id="DOC-2", ocr_result=emirates_id_ocr_output),
        ],
    )
)
```

---

## 3. Agent 4: Document Cross-Verification Agent

### Purpose & Disclaimers
Compares extracted values across multiple classified property, identity, financial, developer, and utility documents (`evaluate_document_cross_verification`) to detect matches, harmless formatting variations, uncertain comparisons, and potential inconsistencies. Does **not** verify document authenticity, claim fraud, verify legal ownership, or call DLD/ICP APIs (`authenticity_verified=False`, `legal_ownership_verified=False`, `government_verified=False`, `fraud_declared=False`).

### Public API & Contracts
- Entry point: `evaluate_document_cross_verification(cross_verif_input: DocumentCrossVerificationInput | Mapping[str, Any], *, llm: Optional[Any] = None) -> DocumentCrossVerificationOutput`
- Reuses `DocumentType` (`schemas/document_schema.py`), `OCRDocumentOutput` / `OCRExtractedField` (`schemas/ocr_schema.py`), and `DocumentCompletenessOutput` (`schemas/document_completeness_schema.py`). Never accepts raw uploaded `file_bytes`.

### Comparison Categories & Normalizers
1. **Identity:** `identity_number`, `passport_number` (masked PII + separator-normalized), `full_name` (Unicode NFKC, punctuation, optional Arabic letter normalization via `enable_arabic_letter_normalization=True`; abbreviated/cross-script names flagged `uncertain`), `nationality`, `date_of_birth`, `gender`.
2. **Property Identifiers:** `title_deed_number`, `oqood_reference`, `dld_reference`, `plot_number`, `land_number`, `unit_number`, `property_number` (preserving meaningful prefixes).
3. **Property Location:** `community`, `building_name`, `project_name`, `developer_name`, `municipality_reference` supporting explicitly configured `location_aliases` (unconfigured variations stay `uncertain` for human review).
4. **Property Area:** `property_area`, `plot_area`, `built_up_area` kept separate; exact `Decimal` conversion (`1 sqm = 10.763910416709722 sqft`) when `unit_conversion_policy="sqft_sqm_enabled"`, configurable `area_tolerance_ratio` (`0.02` default), rejects `NaN`/`Infinity` and unsupported units.
5. **Dates:** `issue_date`, `expiry_date`, `registration_date`, `contract_date` compared only within matching document types (`same_document_type_only=True`) using strict unambiguous date parsing; ambiguous numeric dates (`03/04/2028`) flag `uncertain`.
6. **Financial:** `purchase_value`, `outstanding_liability` via `Decimal`; missing currencies trigger `uncertain`; differing currencies without explicit dated `CurrencyConversionRate` trigger currency `mismatch`.
7. **Ownership (Role-Aware):** `owner_name` vs `full_name` skips distinct transaction roles (`owner_role` in `buyer`, `seller`, `borrower`, `tenant`); `ownership_share` normalized via `Decimal`.

### Scoring Formula & Severity
- Deterministic score (`0.0` to `1.0`) over comparable weighted findings:
  `exact_match = 1.0`, `normalized_match = 1.0`, `formatting_variation = 0.90`, `uncertain = 0.35`, `requires_human_review = 0.25`, `mismatch = 0.0`.
- Missing/not-applicable/not-comparable findings do not earn false match credit. When `applicable_comparable_fields == 0`, returns `overall_status="insufficient_evidence"`.
- Deterministic severities: `informational`, `low`, `medium`, `high`, `critical`. Neutral wording (*"Potential inconsistency detected"*).

### Security, PII Protection & Error Handling
- Rejects raw `bytes`, `NaN`/`Infinity`, nested payloads, traversal filenames, oversized lists/text (`100` docs, `12,000` chars/doc).
- Full PII (Emirates IDs, Passport numbers, IBANs, DOBs) masked in `original_values` and `evidence_references`, SHA-256 hashed in `normalized_values`, and stripped from logs, exceptions, warnings, and optional Groq prompts.
- Controlled exceptions (`schemas/document_cross_verification_schema.py`): `DocumentCrossVerificationError` base with `CrossVerificationInputError`, `CrossVerificationConfigurationError`, `UnsupportedComparisonFieldError`, `InvalidComparisonValueError`, `CrossVerificationResourceLimitError`, `CrossVerificationTimeoutError`, `CrossVerificationLLMError`, `CrossVerificationOutputValidationError`, `CrossVerificationInsufficientEvidenceError`.

### Synthetic Usage Example
```python
from datetime import date
from agents.document_verification import evaluate_document_cross_verification
from schemas.document_cross_verification_schema import (
    CrossVerificationDocumentInput,
    DocumentCrossVerificationInput,
)

res = evaluate_document_cross_verification(
    DocumentCrossVerificationInput(
        verification_id="VER-CV-100",
        verification_scenario="property_ownership_verification",
        evaluation_date=date(2026, 12, 30),
        submitted_documents=[
            CrossVerificationDocumentInput(
                document_id="DOC-DEED",
                ocr_result=title_deed_ocr_output,
                trusted_source_designation="ocr_pipeline",
            ),
            CrossVerificationDocumentInput(
                document_id="DOC-EID",
                ocr_result=emirates_id_ocr_output,
                trusted_source_designation="ocr_pipeline",
            ),
        ],
    )
)
```

---

## 4. Agent 5: Risk Assessment Agent

### Purpose & Governance Disclaimers
Consumes structured outputs from Agents 1–4 (`evaluate_risk_assessment`) and generates deterministic, evidence-backed risk assessments across 8 risk domains (`identity`, `document`, `property`, `ownership`, `financial`, `transaction`, `compliance_requirement`, `data_quality`). It is a **decision-support engine**, NOT a legal, fraud, DLD, or ICP verification service (`authenticity_verified=False`, `legal_ownership_verified=False`, `government_verified=False`, `fraud_declared=False`).

### Public Function Signature & Contracts
```python
evaluate_risk_assessment(
    risk_input: RiskAssessmentInput | Mapping[str, Any],
    *,
    llm: Optional[Any] = None,
) -> RiskAssessmentOutput
```
- **Input (`RiskAssessmentInput`):** `verification_id`, `verification_scenario`, `classification_results`, `ocr_results`, `completeness_result`, `cross_verification_result`, `source_trust_defaults`, `property_context`, required `evaluation_date`, `risk_configuration` (`RiskAssessmentConfiguration`), `enable_llm_assistance`, `raise_on_llm_error`, `require_human_review`, `fail_on_insufficient_evidence`, `configuration_version`, `assessment_timeout_seconds`, `llm_timeout_seconds`.
- **Source Trust Designations (`RiskSourceTrustDesignation`):** `ai_engine_trusted`, `pipeline_generated`, `human_verified`, `client_untrusted`, `external_unverified`. Untrusted sources never qualify as authoritative evidence.
- **Output (`RiskAssessmentOutput`):** `overall_status` (`assessed`, `assessed_with_warnings`, `requires_review`, `insufficient_evidence`, `failed`), `overall_risk_level` (`informational`, `low`, `medium`, `high`, `critical`, `undetermined`), `overall_risk_score` (`0..100`), `evidence_coverage`, `assessment_confidence`, `category_assessments`, `risk_findings`, `risk_score_breakdown`, `severity_summary`, `recommendations`, `human_review_items`, `human_review_required`, `immediate_escalation_required`, `warnings`, `errors`, and `assessment_summary`.

### Risk Scoring Formula (`0–100`) & Human Review Workflow
- Deduplicates multi-agent signals per `(category, dedup_key)` to prevent double counting across Agents 1–4.
- Per finding contribution:
  $$\text{contrib}_f = \min\left(100,\; M_{\text{sev}(f)} \cdot w_r \cdot (0.5 + 0.5 \cdot c_{\text{ev}}) \cdot \frac{w_{\text{cat}}}{\max_c w_c}\right)$$
- Per category score (`weighted_max_blend`): $\min(100, \max(\text{contrib}) + 0.25 \cdot \sum_{\text{other}} \text{contrib})$.
- Overall risk score: $\min(100, 0.70 \cdot \max_{\text{active}} + 0.30 \cdot \text{mean}_{\text{active}} + \text{breadth\_bonus})$ with critical escalation override (`immediate_escalation_required=True`).
- Thresholds: `< 25` (`low`), `25..50` (`medium`), `50..75` (`high`), `>= 75` or any `critical` finding (`critical`). Insufficient coverage (`evidence_coverage < min_evidence_coverage_for_assessment`) produces `overall_status="insufficient_evidence"` and `overall_risk_level="undetermined"`.
- **Human Review Queue:** Generates `HumanReviewItem`s (`pending`) with priority (`none`, `recommended`, `required`, `immediate_escalation`). AI never marks items approved (`approved_by_reviewer`).

### Security, Error Handling & Optional Groq Assistance
- Rejects raw `bytes`, traversal filenames, `NaN`/`Infinity`, nested abuse, oversized lists (`100` docs, `80` rules, `200` findings), and masks PII via `_safe_redact()`.
- Optional Groq narrative uses `agents/llm_config.py` strictly on PII-redacted deterministic findings in untrusted delimiters. By default (`raise_on_llm_error=False`), LLM timeout/unavailability/invalid JSON preserves full deterministic assessment cleanly (`llm_assisted=False`, structured warning + error detail); setting `raise_on_llm_error=True` raises controlled `RiskAssessmentTimeoutError` / `RiskAssessmentLLMError`.
- Exceptions (`schemas/risk_assessment_schema.py`): `RiskAssessmentError`, `RiskAssessmentInputError`, `RiskConfigurationError`, `UnsupportedRiskCategoryError`, `InvalidRiskEvidenceError`, `RiskAssessmentResourceLimitError`, `RiskAssessmentTimeoutError`, `RiskAssessmentLLMError`, `RiskAssessmentOutputValidationError`, `RiskAssessmentInsufficientEvidenceError`, `RiskRuleExecutionError`.

### Usage & Custom Rule Configuration Example
```python
from datetime import date
from agents.document_verification import evaluate_risk_assessment
from schemas.risk_assessment_schema import (
    RiskAssessmentConfiguration,
    RiskAssessmentInput,
    RiskRule,
)

custom_cfg = RiskAssessmentConfiguration(
    rules=[
        RiskRule(
            rule_id="CUSTOM-ID-01",
            rule_name="Strict Identity Check",
            category="identity",
            trigger_conditions={"signal": "cv_identity_mismatch"},
            severity="critical",
            weight=1.5,
            recommended_action="Escalate identity discrepancy to compliance team.",
        )
    ]
)

risk_out = evaluate_risk_assessment(
    RiskAssessmentInput(
        verification_id="VER-RISK-100",
        verification_scenario="property_ownership_verification",
        evaluation_date=date(2026, 12, 30),
        completeness_result=completeness_output,
        cross_verification_result=cross_verif_output,
        risk_configuration=custom_cfg,
    )
)
```

### Backend Integration Contract
Future FastAPI integration should invoke Agents 2 → 1 → 3 → 4 → `evaluate_risk_assessment()`, persist `RiskAssessmentOutput` and `human_review_items` tied to server-authenticated reviewer workflows, and supply server-side UTC `evaluation_date` + explicit `source_trust_defaults`.

---

## 5. Supported Formats, Tesseract Setup & Running Tests

- **OCR Input Formats:** `.pdf` (`application/pdf`), `.png` (`image/png`), `.jpg`/`.jpeg` (`image/jpeg`), `.tif`/`.tiff` (`image/tiff`). Default bounds: `25 MB`, `50` pages, `10,000 px` / `40,000,000` pixels, `200 DPI`.
- **Windows Tesseract:** Installed `C:\Program Files\Tesseract-OCR\tesseract.exe` (`eng`, `ara`, `osd`) for scanned PDFs and images; pure digital PDFs use PyMuPDF natively.

```powershell
cd "C:\Users\Vishvapriya\Downloads\PROPVERSE AI\Propverse AI"
.\.venv\Scripts\python.exe -m pytest tests/test_risk_assessment.py tests/test_risk_assessment_security.py tests/test_risk_assessment_integration.py -v
.\.venv\Scripts\python.exe -m pytest tests/test_document_cross_verification.py tests/test_document_cross_verification_security.py tests/test_document_cross_verification_integration.py -v
.\.venv\Scripts\python.exe -m pytest tests/test_document_completeness.py tests/test_document_completeness_security.py tests/test_document_completeness_integration.py -v
.\.venv\Scripts\python.exe -m pytest tests/test_document_ocr_real_tesseract.py tests/test_document_ocr.py tests/test_document_ocr_security.py tests/test_document_ocr_integration.py tests/test_document_classification.py -v
.\.venv\Scripts\python.exe -m pytest tests -q
```

---

## 4. Known Limitations
- Does not verify document authenticity, watermarks/QR codes, signatures, or DLD APIs (`authenticity_verified=False`, `legal_ownership_verified=False`, `government_verified=False`).
- Default requirement templates are customizable starting examples, not legal advice.
- Date strings in numeric `NN/NN/YYYY` format where both day/month are `<= 12` require explicit `date_format_preference` (`dd_mm_yyyy` or `mm_dd_yyyy`), otherwise flagging `expiry_requires_review`.
- OCR depends on Windows Tesseract for scanned PDFs/images and PyMuPDF HarfBuzz rendering when creating RTL Arabic synthetic images (`libraqm` is absent in Pillow).
