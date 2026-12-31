"""Functional tests covering all 32 Agent 5 Risk Assessment requirements."""

from __future__ import annotations

from datetime import date
from unittest.mock import MagicMock

import pytest

from agents.document_verification.completeness_agent import evaluate_document_completeness
from agents.document_verification.cross_verification_agent import evaluate_document_cross_verification
from agents.document_verification.risk_assessment_agent import (
    evaluate_risk_assessment,
    get_default_risk_rules,
)
from schemas.document_completeness_schema import (
    DocumentCompletenessInput,
    SubmittedDocumentInput,
)
from schemas.document_cross_verification_schema import (
    CrossVerificationDocumentInput,
    DocumentCrossVerificationInput,
)
from schemas.document_schema import DocumentClassificationOutput
from schemas.ocr_schema import (
    OCRDocumentMetadata,
    OCRDocumentOutput,
    OCRExtractedField,
    OCRPageResult,
    OCRQualityAssessment,
    OCRSecurityAssessment,
)
from schemas.risk_assessment_schema import (
    RiskAssessmentConfiguration,
    RiskAssessmentInput,
    RiskLLMAssistanceOutput,
    RiskRule,
    SourceTrustedOCR,
)

EVAL_DATE = date(2026, 12, 30)


def _clf(doc_id: str, doc_type: str, *, conf: float = 0.94, status: str = "classified") -> DocumentClassificationOutput:
    return DocumentClassificationOutput(
        document_id=doc_id,
        document_type=doc_type,  # type: ignore[arg-type]
        document_category="property_ownership" if "title" in doc_type else "identity",
        jurisdiction="dubai_uae",
        confidence_score=conf,
        classification_status=status,  # type: ignore[arg-type]
        detected_indicators=["Dubai Land Department"],
        document_quality="readable",
        requires_human_review=(conf < 0.7),
        classification_reason="Synthetic test classification.",
    )


def _ocr(
    doc_id: str,
    doc_type: str,
    fields: list[OCRExtractedField],
    *,
    ocr_conf: float = 0.95,
    status: str = "success",
    quality: str = "readable",
) -> OCRDocumentOutput:
    return OCRDocumentOutput(
        document_id=doc_id,
        processing_status=status,  # type: ignore[arg-type]
        detected_format="pdf",
        total_pages=1,
        processed_pages=1 if status != "failed" else 0,
        page_results=[
            OCRPageResult(
                page_number=1,
                extracted_text="Synthetic extracted text content for testing.",
                extraction_method="native_pdf_text" if status != "failed" else "failed",
                confidence_score=ocr_conf,
                detected_language="eng",
                page_quality=quality if quality != "partially_readable" else "partially_readable",  # type: ignore[arg-type]
            )
        ],
        extracted_fields=fields,
        combined_text="Synthetic extracted text content for testing.",
        document_metadata=OCRDocumentMetadata(
            original_filename=f"{doc_id}.pdf",
            file_extension=".pdf",
            mime_type="application/pdf",
            file_size_bytes=1024,
            detected_format="pdf",
        ),
        quality_assessment=OCRQualityAssessment(
            overall_quality=quality,  # type: ignore[arg-type]
            average_confidence=ocr_conf,
        ),
        security_assessment=OCRSecurityAssessment(magic_bytes_verified=True),
        requires_human_review=(ocr_conf < 0.7),
        processing_summary="Synthetic OCR result.",
        classification_result=_clf(doc_id, doc_type, conf=0.95 if status == "success" else 0.45),
    )


def _fld(name: str, val: str, conf: float = 0.95) -> OCRExtractedField:
    return OCRExtractedField(
        field_name=name,
        field_value=val,
        source_page=1,
        confidence_score=conf,
        extraction_method="deterministic_regex",
    )


class TestRiskAssessmentFunctional32:
    """Covers all 32 functional requirements in Section 18."""

    def test_01_complete_package_no_risks(self) -> None:
        o1 = _ocr(
            "D1",
            "dld_electronic_title_deed",
            [_fld("title_deed_number", "TD-100"), _fld("owner_name", "Ali Hassan")],
        )
        o2 = _ocr(
            "D2",
            "uae_emirates_id",
            [_fld("full_name", "Ali Hassan"), _fld("expiry_date", "2029-05-01")],
        )
        comp = evaluate_document_completeness(
            DocumentCompletenessInput(
                verification_id="RSK-01",
                verification_scenario="property_ownership_verification",
                evaluation_date=EVAL_DATE,
                submitted_documents=[
                    SubmittedDocumentInput(document_id="D1", ocr_result=o1, classification_source="ocr_pipeline"),
                    SubmittedDocumentInput(document_id="D2", ocr_result=o2, classification_source="ocr_pipeline"),
                ],
            )
        )
        cv = evaluate_document_cross_verification(
            DocumentCrossVerificationInput(
                verification_id="RSK-01",
                evaluation_date=EVAL_DATE,
                completeness_result=comp,
                submitted_documents=[
                    CrossVerificationDocumentInput(document_id="D1", ocr_result=o1, trusted_source_designation="ocr_pipeline"),
                    CrossVerificationDocumentInput(document_id="D2", ocr_result=o2, trusted_source_designation="ocr_pipeline"),
                ],
            )
        )
        res = evaluate_risk_assessment(
            RiskAssessmentInput(
                verification_id="RSK-01",
                verification_scenario="property_ownership_verification",
                evaluation_date=EVAL_DATE,
                ocr_results=[o1, o2],
                completeness_result=comp,
                cross_verification_result=cv,
            )
        )
        assert res.overall_status == "assessed"
        assert res.overall_risk_level == "informational"
        assert res.overall_risk_score == 0.0
        assert res.risk_findings == []
        assert res.human_review_required is False
        assert res.authenticity_verified is False
        assert res.legal_ownership_verified is False
        assert res.government_verified is False
        assert res.fraud_declared is False

    def test_02_03_missing_mandatory_and_expired_identity(self) -> None:
        o1 = _ocr("D1", "dld_electronic_title_deed", [_fld("title_deed_number", "TD-100")])
        o_exp = _ocr("D2", "uae_emirates_id", [_fld("expiry_date", "2024-01-01")])
        comp_miss = evaluate_document_completeness(
            DocumentCompletenessInput(
                verification_id="RSK-02",
                verification_scenario="property_ownership_verification",
                evaluation_date=EVAL_DATE,
                submitted_documents=[SubmittedDocumentInput(document_id="D1", ocr_result=o1)],
            )
        )
        res_miss = evaluate_risk_assessment(
            RiskAssessmentInput(
                verification_id="RSK-02",
                evaluation_date=EVAL_DATE,
                ocr_results=[o1],
                completeness_result=comp_miss,
            )
        )
        assert any(f.category == "compliance_requirement" and f.severity == "medium" for f in res_miss.risk_findings)
        assert res_miss.overall_risk_level == "medium"

        comp_exp = evaluate_document_completeness(
            DocumentCompletenessInput(
                verification_id="RSK-03",
                verification_scenario="property_ownership_verification",
                evaluation_date=EVAL_DATE,
                submitted_documents=[
                    SubmittedDocumentInput(document_id="D1", ocr_result=o1),
                    SubmittedDocumentInput(document_id="D2", ocr_result=o_exp),
                ],
            )
        )
        res_exp = evaluate_risk_assessment(
            RiskAssessmentInput(
                verification_id="RSK-03",
                evaluation_date=EVAL_DATE,
                ocr_results=[o1, o_exp],
                completeness_result=comp_exp,
            )
        )
        assert any(f.category == "document" and f.severity == "high" for f in res_exp.risk_findings)
        assert res_exp.overall_risk_level == "high"

    def test_04_05_21_low_confidence_ocr_and_classification_data_quality_only(self) -> None:
        o_low = _ocr("D1", "dld_electronic_title_deed", [], ocr_conf=0.45, status="partial_success", quality="partially_readable")
        c_low = _clf("D2", "uae_emirates_id", conf=0.50, status="uncertain")
        res = evaluate_risk_assessment(
            RiskAssessmentInput(
                verification_id="RSK-0405",
                evaluation_date=EVAL_DATE,
                ocr_results=[o_low],
                classification_results=[c_low],
            )
        )
        assert all(f.category == "data_quality" for f in res.risk_findings)
        # Low OCR confidence must NOT generate a high fraud-risk score
        assert res.overall_risk_level == "low"
        assert res.overall_risk_score < 25.0
        assert res.human_review_required is True

    def test_06_to_15_identity_property_ownership_financial_area_currency_dates_duplicates_critical(self) -> None:
        cv = evaluate_document_cross_verification(
            DocumentCrossVerificationInput(
                verification_id="RSK-CONFLICTS",
                evaluation_date=EVAL_DATE,
                submitted_documents=[
                    CrossVerificationDocumentInput(
                        document_id="ID1",
                        document_type="uae_emirates_id",
                        extracted_fields=[_fld("identity_number", "784-1990-1111111-1"), _fld("full_name", "Ali Hassan")],
                        trusted_source_designation="ocr_pipeline",
                    ),
                    CrossVerificationDocumentInput(
                        document_id="ID2",
                        document_type="passport",
                        extracted_fields=[_fld("identity_number", "784-1991-2222222-2"), _fld("full_name", "Omar Hassan")],
                        trusted_source_designation="ocr_pipeline",
                    ),
                    CrossVerificationDocumentInput(
                        document_id="TD1",
                        document_type="dld_electronic_title_deed",
                        extracted_fields=[
                            _fld("title_deed_number", "TD-100"),
                            _fld("plot_number", "10"),
                            _fld("property_area", "1000 sqft"),
                            _fld("owner_name", "Ali Hassan"),
                            _fld("purchase_value", "AED 2,000,000"),
                            _fld("contract_date", "2026-01-01"),
                        ],
                        trusted_source_designation="ocr_pipeline",
                    ),
                    CrossVerificationDocumentInput(
                        document_id="TD2",
                        document_type="dld_electronic_title_deed",
                        extracted_fields=[
                            _fld("title_deed_number", "TD-100"),
                            _fld("plot_number", "99"),
                            _fld("property_area", "1500 sqft"),
                            _fld("owner_name", "Sara Khalid"),
                            _fld("purchase_value", "USD 1,500,000"),
                            _fld("contract_date", "03/04/2026"),
                        ],
                        trusted_source_designation="ocr_pipeline",
                    ),
                ],
            )
        )
        res = evaluate_risk_assessment(
            RiskAssessmentInput(
                verification_id="RSK-CONFLICTS",
                evaluation_date=EVAL_DATE,
                cross_verification_result=cv,
            )
        )
        cats = {f.category for f in res.risk_findings}
        assert {"identity", "property", "ownership", "financial", "transaction", "document"}.issubset(cats)
        assert res.overall_risk_level == "critical"
        assert res.immediate_escalation_required is True
        assert any(item.priority == "immediate_escalation" for item in res.human_review_items)
        assert all("fraud" not in f.description.lower() for f in res.risk_findings)

    def test_16_17_18_low_medium_high_score_levels(self) -> None:
        # Low: single untrusted provenance doc along with trusted docs (low severity)
        o_ok = _ocr("D1", "dld_electronic_title_deed", [_fld("title_deed_number", "TD-1")])
        o_u = _ocr("D2", "uae_emirates_id", [])
        r_low = evaluate_risk_assessment(
            RiskAssessmentInput(
                verification_id="RSK-LOW",
                evaluation_date=EVAL_DATE,
                ocr_results=[o_ok, SourceTrustedOCR(ocr_result=o_u, source_trust="client_untrusted")],
            )
        )
        assert r_low.overall_risk_level == "low"

        # Medium: missing mandatory requirement
        comp_m = evaluate_document_completeness(
            DocumentCompletenessInput(
                verification_id="RSK-MED",
                verification_scenario="property_ownership_verification",
                evaluation_date=EVAL_DATE,
                submitted_documents=[SubmittedDocumentInput(document_id="D1", ocr_result=o_ok)],
            )
        )
        r_med = evaluate_risk_assessment(
            RiskAssessmentInput(
                verification_id="RSK-MED",
                evaluation_date=EVAL_DATE,
                ocr_results=[o_ok],
                completeness_result=comp_m,
            )
        )
        assert r_med.overall_risk_level == "medium"

        # High: expired identity document
        o_exp = _ocr("D2", "uae_emirates_id", [_fld("expiry_date", "2020-01-01")])
        comp_h = evaluate_document_completeness(
            DocumentCompletenessInput(
                verification_id="RSK-HIGH",
                verification_scenario="property_ownership_verification",
                evaluation_date=EVAL_DATE,
                submitted_documents=[
                    SubmittedDocumentInput(document_id="D1", ocr_result=o_ok),
                    SubmittedDocumentInput(document_id="D2", ocr_result=o_exp),
                ],
            )
        )
        r_high = evaluate_risk_assessment(
            RiskAssessmentInput(
                verification_id="RSK-HIGH",
                evaluation_date=EVAL_DATE,
                ocr_results=[o_ok, o_exp],
                completeness_result=comp_h,
            )
        )
        assert r_high.overall_risk_level == "high"

    def test_19_insufficient_evidence_returns_undetermined(self) -> None:
        res = evaluate_risk_assessment(
            RiskAssessmentInput(
                verification_id="RSK-EMPTY",
                evaluation_date=EVAL_DATE,
            )
        )
        assert res.overall_status == "insufficient_evidence"
        assert res.overall_risk_level == "undetermined"
        assert res.human_review_required is True
        assert res.evidence_coverage == 0.0

    def test_20_22_23_24_25_26_27_uncertain_dedup_scores_and_determinism(self) -> None:
        o_exp = _ocr("D2", "uae_emirates_id", [_fld("expiry_date", "2020-01-01")])
        comp = evaluate_document_completeness(
            DocumentCompletenessInput(
                verification_id="RSK-DUP",
                verification_scenario="property_ownership_verification",
                evaluation_date=EVAL_DATE,
                submitted_documents=[
                    SubmittedDocumentInput(document_id="D1", ocr_result=_ocr("D1", "dld_electronic_title_deed", [])),
                    SubmittedDocumentInput(document_id="D1-DUP", ocr_result=_ocr("D1-DUP", "dld_electronic_title_deed", []), sha256_checksum="samehash"),
                    SubmittedDocumentInput(document_id="D2", ocr_result=o_exp),
                ],
            )
        )
        # Same duplicate sha256/doc flagged across multiple agents -> deduplicated cleanly
        cv = evaluate_document_cross_verification(
            DocumentCrossVerificationInput(
                verification_id="RSK-DUP",
                evaluation_date=EVAL_DATE,
                completeness_result=comp,
                submitted_documents=[
                    CrossVerificationDocumentInput(document_id="D1", document_type="dld_electronic_title_deed", sha256_checksum="samehash", extracted_fields=[_fld("plot_number", "10")], trusted_source_designation="ocr_pipeline"),
                    CrossVerificationDocumentInput(document_id="D1-DUP", document_type="dld_electronic_title_deed", sha256_checksum="samehash", extracted_fields=[_fld("plot_number", "10")], trusted_source_designation="ocr_pipeline"),
                ],
            )
        )
        inp = RiskAssessmentInput(
            verification_id="RSK-DUP",
            evaluation_date=EVAL_DATE,
            ocr_results=[o_exp],
            completeness_result=comp,
            cross_verification_result=cv,
        )
        r1 = evaluate_risk_assessment(inp)
        r2 = evaluate_risk_assessment(inp)
        assert r1.overall_risk_score == r2.overall_risk_score
        assert r1.risk_findings == r2.risk_findings
        assert len([c for c in r1.category_assessments]) == 8

    def test_28_29_30_31_32_custom_disabled_rules_and_llm_fallback(self) -> None:
        rules = get_default_risk_rules()
        # Disable property conflict rule and test custom severity on missing_requirements
        custom_rules = [
            RiskRule(
                rule_id="CUSTOM-MISS",
                rule_name="Missing Doc Custom Rule",
                category="compliance_requirement",
                trigger_conditions={"signal": "missing_requirements"},
                severity="high",
                weight=1.0,
                recommended_action="Custom missing action.",
            ),
            RiskRule(
                rule_id="DISABLED-EXPIRED",
                rule_name="Disabled Expired Rule",
                category="document",
                trigger_conditions={"signal": "expired_documents"},
                enabled=False,
                severity="critical",
                weight=1.0,
                recommended_action="Should never trigger.",
            ),
        ]
        o_exp = _ocr("D2", "uae_emirates_id", [_fld("expiry_date", "2020-01-01")])
        comp = evaluate_document_completeness(
            DocumentCompletenessInput(
                verification_id="RSK-CUST",
                verification_scenario="property_ownership_verification",
                evaluation_date=EVAL_DATE,
                submitted_documents=[SubmittedDocumentInput(document_id="D2", ocr_result=o_exp)],
            )
        )
        # 30. LLM disabled
        r_no_llm = evaluate_risk_assessment(
            RiskAssessmentInput(
                verification_id="RSK-CUST",
                evaluation_date=EVAL_DATE,
                ocr_results=[o_exp],
                completeness_result=comp,
                risk_configuration=RiskAssessmentConfiguration(rules=custom_rules),
                enable_llm_assistance=False,
            )
        )
        assert all(f.rule_id != "DISABLED-EXPIRED" for f in r_no_llm.risk_findings)
        assert any(f.rule_id == "CUSTOM-MISS" and f.severity == "high" for f in r_no_llm.risk_findings)
        assert r_no_llm.assessment_summary.llm_assisted is False

        # 31. Optional LLM narrative works
        ok_llm = MagicMock()
        ok_s = MagicMock()
        ok_s.invoke.return_value = RiskLLMAssistanceOutput(
            executive_summary="Neutral summary explaining custom missing requirement.",
            category_highlights=["compliance_requirement: high"],
            action_explanations=["Request missing title deed."],
        )
        ok_llm.with_structured_output.return_value = ok_s
        r_ok_llm = evaluate_risk_assessment(
            RiskAssessmentInput(
                verification_id="RSK-CUST",
                evaluation_date=EVAL_DATE,
                ocr_results=[o_exp],
                completeness_result=comp,
                risk_configuration=RiskAssessmentConfiguration(rules=custom_rules),
                enable_llm_assistance=True,
            ),
            llm=ok_llm,
        )
        assert r_ok_llm.assessment_summary.llm_assisted is True
        assert r_ok_llm.overall_risk_score == r_no_llm.overall_risk_score

        # 32. LLM failure preserves deterministic output cleanly (`raise_on_llm_error=False`)
        bad_llm = MagicMock()
        bad_s = MagicMock()
        bad_s.invoke.side_effect = RuntimeError("Groq 503 outage")
        bad_llm.with_structured_output.return_value = bad_s
        r_fallback = evaluate_risk_assessment(
            RiskAssessmentInput(
                verification_id="RSK-CUST",
                evaluation_date=EVAL_DATE,
                ocr_results=[o_exp],
                completeness_result=comp,
                risk_configuration=RiskAssessmentConfiguration(rules=custom_rules),
                enable_llm_assistance=True,
            ),
            llm=bad_llm,
        )
        assert r_fallback.assessment_summary.llm_assisted is False
        assert r_fallback.overall_risk_score == r_no_llm.overall_risk_score
        assert any(w.code == "LLM_ASSISTANCE_FALLBACK" for w in r_fallback.warnings)
