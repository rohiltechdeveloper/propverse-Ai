"""End-to-end integration tests: Agents 1, 2, 3, 4 -> Agent 5 Risk Assessment."""

from __future__ import annotations

from datetime import date
from unittest.mock import MagicMock

import fitz
import pytest

from agents.document_verification.completeness_agent import evaluate_document_completeness
from agents.document_verification.cross_verification_agent import evaluate_document_cross_verification
from agents.document_verification.ocr_agent import run_ocr_and_classify_document
from agents.document_verification.risk_assessment_agent import evaluate_risk_assessment
from schemas.document_completeness_schema import DocumentCompletenessInput, SubmittedDocumentInput
from schemas.document_cross_verification_schema import (
    CrossVerificationDocumentInput,
    DocumentCrossVerificationInput,
)
from schemas.document_schema import DocumentClassificationLLMOutput
from schemas.ocr_schema import OCRDocumentInput
from schemas.risk_assessment_schema import (
    RiskAssessmentInput,
    RiskAssessmentInsufficientEvidenceError,
    RiskAssessmentOutput,
)

EVAL_DATE = date(2026, 12, 30)


def _digital_pdf(lines: list[str]) -> bytes:
    doc = fitz.open()
    page = doc.new_page(width=595, height=842)
    page.insert_text((72, 90), "\n".join(lines), fontsize=12)
    raw = doc.tobytes()
    doc.close()
    return raw


def _mock_clf(doc_type: str, category: str, *, confidence: float = 0.94) -> MagicMock:
    client = MagicMock()
    structured = MagicMock()
    structured.invoke.return_value = DocumentClassificationLLMOutput(
        document_type=doc_type,  # type: ignore[arg-type]
        document_category=category,  # type: ignore[arg-type]
        jurisdiction="dubai_uae",
        confidence_score=confidence,
        detected_indicators=["Dubai Land Department"],
        issuing_authority_indicators=["Dubai Land Department"],
        document_source_format="text_based",
        document_quality="readable",
        classification_reason="Integration test classification.",
    )
    client.with_structured_output.return_value = structured
    return client


class TestRiskAssessmentIntegration14:
    """Tests Agents 1–4 full pipeline integration into Agent 5 without Groq."""

    def test_01_to_11_full_agents_1_to_5_pipeline_with_conflict_and_no_groq(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.delenv("GROQ_API_KEY", raising=False)
        monkeypatch.delenv("GROQ_MODEL", raising=False)

        deed_pdf = _digital_pdf(
            [
                "Dubai Land Department",
                "Electronic Title Deed",
                "Title Deed No: TD-990077",
                "Owner Name: Ali Hassan Al Mansoor",
                "Plot No: 412-B",
                "Unit No: 1204",
            ]
        )
        map_pdf = _digital_pdf(
            [
                "Dubai Municipality Planning Department",
                "Property Site Map",
                "Title Deed No: TD-990077",
                "Plot No: 999-Z",  # Conflicting plot number!
                "Unit No: 1204",
            ]
        )
        id_pdf = _digital_pdf(
            [
                "United Arab Emirates Federal Authority for Identity",
                "Emirates Identity Card",
                "Full Name: Ali Hassan Al Mansoor",
                "Expiry Date: 2029-05-01",
            ]
        )

        # Agent 2 + Agent 1
        ocr_deed = run_ocr_and_classify_document(
            OCRDocumentInput(document_id="INT5-DEED", original_filename="deed.pdf", file_extension=".pdf", mime_type="application/pdf", file_size_bytes=len(deed_pdf), file_bytes=deed_pdf),
            declared_jurisdiction="Dubai, UAE",
            classification_llm=_mock_clf("dld_electronic_title_deed", "property_ownership"),
        )
        ocr_map = run_ocr_and_classify_document(
            OCRDocumentInput(document_id="INT5-MAP", original_filename="map.pdf", file_extension=".pdf", mime_type="application/pdf", file_size_bytes=len(map_pdf), file_bytes=map_pdf),
            declared_jurisdiction="Dubai, UAE",
            classification_llm=_mock_clf("dubai_property_map", "property_information"),
        )
        ocr_id = run_ocr_and_classify_document(
            OCRDocumentInput(document_id="INT5-EID", original_filename="eid.pdf", file_extension=".pdf", mime_type="application/pdf", file_size_bytes=len(id_pdf), file_bytes=id_pdf),
            declared_jurisdiction="Dubai, UAE",
            classification_llm=_mock_clf("uae_emirates_id", "identity"),
        )

        # Agent 3
        comp = evaluate_document_completeness(
            DocumentCompletenessInput(
                verification_id="INT5-PKG",
                verification_scenario="property_ownership_verification",
                evaluation_date=EVAL_DATE,
                submitted_documents=[
                    SubmittedDocumentInput(document_id="INT5-DEED", ocr_result=ocr_deed, classification_source="ocr_pipeline"),
                    SubmittedDocumentInput(document_id="INT5-MAP", ocr_result=ocr_map, classification_source="ocr_pipeline"),
                    SubmittedDocumentInput(document_id="INT5-EID", ocr_result=ocr_id, classification_source="ocr_pipeline"),
                ],
            )
        )

        # Agent 4
        cv = evaluate_document_cross_verification(
            DocumentCrossVerificationInput(
                verification_id="INT5-PKG",
                verification_scenario="property_ownership_verification",
                evaluation_date=EVAL_DATE,
                completeness_result=comp,
                submitted_documents=[
                    CrossVerificationDocumentInput(document_id="INT5-DEED", ocr_result=ocr_deed, trusted_source_designation="ocr_pipeline"),
                    CrossVerificationDocumentInput(document_id="INT5-MAP", ocr_result=ocr_map, trusted_source_designation="ocr_pipeline"),
                    CrossVerificationDocumentInput(document_id="INT5-EID", ocr_result=ocr_id, trusted_source_designation="ocr_pipeline"),
                ],
            )
        )

        # Agent 5
        risk = evaluate_risk_assessment(
            RiskAssessmentInput(
                verification_id="INT5-PKG",
                verification_scenario="property_ownership_verification",
                evaluation_date=EVAL_DATE,
                classification_results=[
                    ocr_deed.classification_result,  # type: ignore[list-item]
                    ocr_map.classification_result,   # type: ignore[list-item]
                    ocr_id.classification_result,    # type: ignore[list-item]
                ],
                ocr_results=[ocr_deed, ocr_map, ocr_id],
                completeness_result=comp,
                cross_verification_result=cv,
                enable_llm_assistance=False,
            )
        )
        assert isinstance(risk, RiskAssessmentOutput)
        assert risk.overall_status == "requires_review"
        assert risk.overall_risk_level == "high"
        assert risk.evidence_coverage == 1.0
        assert risk.assessment_summary.llm_assisted is False
        assert risk.human_review_required is True
        assert any(f.category == "property" and f.evidence_references for f in risk.risk_findings)
        assert all(ref.source_agent in ("cross_verification_agent", "ocr_agent", "classification_agent", "completeness_agent") for f in risk.risk_findings for ref in f.evidence_references)

    def test_12_13_14_insufficient_evidence_and_error_propagation(self) -> None:
        with pytest.raises(RiskAssessmentInsufficientEvidenceError):
            evaluate_risk_assessment(
                RiskAssessmentInput(
                    verification_id="INT5-ERR",
                    evaluation_date=EVAL_DATE,
                    fail_on_insufficient_evidence=True,
                )
            )
