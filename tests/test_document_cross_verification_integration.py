"""Integration tests connecting Agents 1, 2 & 3 -> Agent 4 Document Cross-Verification."""

from __future__ import annotations

from datetime import date
from unittest.mock import MagicMock

import fitz
import pytest

from agents.document_verification.classification_agent import classify_document
from agents.document_verification.completeness_agent import evaluate_document_completeness
from agents.document_verification.cross_verification_agent import evaluate_document_cross_verification
from agents.document_verification.ocr_agent import run_ocr_and_classify_document
from schemas.document_completeness_schema import DocumentCompletenessInput, SubmittedDocumentInput
from schemas.document_cross_verification_schema import (
    CrossVerificationDocumentInput,
    CrossVerificationInsufficientEvidenceError,
    DocumentCrossVerificationInput,
    DocumentCrossVerificationOutput,
)
from schemas.document_schema import DocumentClassificationInput, DocumentClassificationLLMOutput
from schemas.ocr_schema import (
    OCRDocumentInput,
    OCRDocumentMetadata,
    OCRDocumentOutput,
    OCRExtractedField,
    OCRPageResult,
    OCRQualityAssessment,
    OCRSecurityAssessment,
)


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


class TestDocumentCrossVerificationIntegration10:
    """Tests Agent 1 -> Agent 2 -> Agent 3 -> Agent 4 end-to-end integration."""

    EVAL_DATE = date(2026, 12, 30)

    def test_01_to_05_agents_1_2_3_into_agent_4_end_to_end(self, monkeypatch: pytest.MonkeyPatch) -> None:
        # Remove Groq keys to verify completely deterministic Agent 3 + Agent 4 execution (Test 08 too)
        monkeypatch.delenv("GROQ_API_KEY", raising=False)
        monkeypatch.delenv("GROQ_MODEL", raising=False)

        deed_pdf = _digital_pdf(
            [
                "Government of Dubai",
                "Dubai Land Department",
                "Electronic Title Deed",
                "Title Deed No: TD-990077",
                "Owner Name: Ali Hassan Al Mansoor",
                "Plot No: 412-B",
                "Unit No: 1204",
                "Property Area: 100 sqm",
            ]
        )
        map_pdf = _digital_pdf(
            [
                "Dubai Municipality Planning Department",
                "Property Site Map",
                "Title Deed No: TD-990077",
                "Plot No: 412-B",
                "Unit No: 1204",
                "Property Area: 1076.39 sqft",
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

        ocr_deed = run_ocr_and_classify_document(
            OCRDocumentInput(
                document_id="INT4-DEED",
                original_filename="deed.pdf",
                file_extension=".pdf",
                mime_type="application/pdf",
                file_size_bytes=len(deed_pdf),
                file_bytes=deed_pdf,
            ),
            declared_jurisdiction="Dubai, UAE",
            classification_llm=_mock_clf("dld_electronic_title_deed", "property_ownership"),
        )
        ocr_map = run_ocr_and_classify_document(
            OCRDocumentInput(
                document_id="INT4-MAP",
                original_filename="map.pdf",
                file_extension=".pdf",
                mime_type="application/pdf",
                file_size_bytes=len(map_pdf),
                file_bytes=map_pdf,
            ),
            declared_jurisdiction="Dubai, UAE",
            classification_llm=_mock_clf("dubai_property_map", "property_information"),
        )
        ocr_id = run_ocr_and_classify_document(
            OCRDocumentInput(
                document_id="INT4-EID",
                original_filename="eid.pdf",
                file_extension=".pdf",
                mime_type="application/pdf",
                file_size_bytes=len(id_pdf),
                file_bytes=id_pdf,
            ),
            declared_jurisdiction="Dubai, UAE",
            classification_llm=_mock_clf("uae_emirates_id", "identity"),
        )

        completeness = evaluate_document_completeness(
            DocumentCompletenessInput(
                verification_id="INT4-PKG",
                verification_scenario="property_ownership_verification",
                evaluation_date=self.EVAL_DATE,
                submitted_documents=[
                    SubmittedDocumentInput(document_id="INT4-DEED", ocr_result=ocr_deed, classification_source="ocr_pipeline"),
                    SubmittedDocumentInput(document_id="INT4-MAP", ocr_result=ocr_map, classification_source="ocr_pipeline"),
                    SubmittedDocumentInput(document_id="INT4-EID", ocr_result=ocr_id, classification_source="ocr_pipeline"),
                ],
            )
        )
        assert completeness.overall_status == "complete"

        cv = evaluate_document_cross_verification(
            DocumentCrossVerificationInput(
                verification_id="INT4-PKG",
                verification_scenario="property_ownership_verification",
                evaluation_date=self.EVAL_DATE,
                completeness_result=completeness,
                submitted_documents=[
                    CrossVerificationDocumentInput(document_id="INT4-DEED", ocr_result=ocr_deed, trusted_source_designation="ocr_pipeline"),
                    CrossVerificationDocumentInput(document_id="INT4-MAP", ocr_result=ocr_map, trusted_source_designation="ocr_pipeline"),
                    CrossVerificationDocumentInput(document_id="INT4-EID", ocr_result=ocr_id, trusted_source_designation="ocr_pipeline"),
                ],
            )
        )
        assert isinstance(cv, DocumentCrossVerificationOutput)
        assert cv.overall_status == "consistent"
        assert cv.cross_verification_score == 1.0
        assert cv.mismatches == 0
        assert cv.exact_matches >= 3  # deed, plot, unit, owner_name
        assert cv.normalized_matches >= 1  # sqm <-> sqft conversion
        assert cv.authenticity_verified is False
        assert cv.legal_ownership_verified is False
        assert cv.fraud_declared is False
        assert cv.assessment_summary.llm_assisted is False

    def test_06_07_partial_ocr_and_low_confidence_classification_handled_safely(self) -> None:
        partial_ocr = OCRDocumentOutput(
            document_id="INT4-PARTIAL",
            processing_status="partial_success",
            detected_format="pdf",
            total_pages=2,
            processed_pages=1,
            page_results=[
                OCRPageResult(
                    page_number=1,
                    extracted_text="Title Deed No: TD-111222",
                    extraction_method="native_pdf_text",
                    confidence_score=0.92,
                    detected_language="eng",
                )
            ],
            extracted_fields=[
                OCRExtractedField(
                    field_name="title_deed_number",
                    field_value="TD-111222",
                    source_page=1,
                    confidence_score=0.50,
                    extraction_method="deterministic_regex",
                )
            ],
            combined_text="Title Deed No: TD-111222",
            document_metadata=OCRDocumentMetadata(
                original_filename="partial.pdf",
                file_extension=".pdf",
                mime_type="application/pdf",
                file_size_bytes=1024,
                detected_format="pdf",
            ),
            quality_assessment=OCRQualityAssessment(
                overall_quality="partially_readable",
                average_confidence=0.55,
                failed_pages=[2],
            ),
            security_assessment=OCRSecurityAssessment(magic_bytes_verified=True),
            requires_human_review=True,
            processing_summary="Partial OCR",
            classification_result=classify_document(
                DocumentClassificationInput(
                    document_id="INT4-PARTIAL",
                    original_filename="partial.pdf",
                    file_extension=".pdf",
                    mime_type="application/pdf",
                    file_size_bytes=1024,
                    extracted_text="Title Deed No: TD-111222 Plot No 10",
                ),
                llm=_mock_clf("dld_electronic_title_deed", "property_ownership", confidence=0.55),
            ),
        )
        good_clf = classify_document(
            DocumentClassificationInput(
                document_id="INT4-GOOD",
                original_filename="noc.pdf",
                file_extension=".pdf",
                mime_type="application/pdf",
                file_size_bytes=1024,
                extracted_text="Developer NOC Title Deed No: TD-111222",
            ),
            llm=_mock_clf("developer_noc", "financial_and_transaction", confidence=0.94),
        )

        cv = evaluate_document_cross_verification(
            DocumentCrossVerificationInput(
                verification_id="INT4-PARTIAL-CV",
                evaluation_date=self.EVAL_DATE,
                submitted_documents=[
                    CrossVerificationDocumentInput(
                        document_id="INT4-PARTIAL",
                        ocr_result=partial_ocr,
                        trusted_source_designation="ocr_pipeline",
                    ),
                    CrossVerificationDocumentInput(
                        document_id="INT4-GOOD",
                        classification_result=good_clf,
                        extracted_fields=[
                            OCRExtractedField(
                                field_name="title_deed_number",
                                field_value="TD-111222",
                                source_page=1,
                                confidence_score=0.94,
                                extraction_method="deterministic_regex",
                            )
                        ],
                        trusted_source_designation="ai_engine_trusted",
                    ),
                ],
            )
        )
        assert cv.overall_status == "requires_review"
        assert cv.uncertain_comparisons >= 1
        assert cv.human_review_required is True

    def test_09_10_deterministic_repeatability_and_failure_propagation(self) -> None:
        payload = DocumentCrossVerificationInput(
            verification_id="INT4-DET",
            evaluation_date=self.EVAL_DATE,
            submitted_documents=[
                CrossVerificationDocumentInput(
                    document_id="D1",
                    document_type="dld_electronic_title_deed",
                    extracted_fields=[
                        OCRExtractedField(
                            field_name="unit_number",
                            field_value="505",
                            source_page=1,
                            confidence_score=0.95,
                            extraction_method="deterministic_regex",
                        )
                    ],
                    trusted_source_designation="ocr_pipeline",
                ),
                CrossVerificationDocumentInput(
                    document_id="D2",
                    document_type="developer_noc",
                    extracted_fields=[
                        OCRExtractedField(
                            field_name="unit_number",
                            field_value="505",
                            source_page=1,
                            confidence_score=0.95,
                            extraction_method="deterministic_regex",
                        )
                    ],
                    trusted_source_designation="ocr_pipeline",
                ),
            ],
        )
        r1 = evaluate_document_cross_verification(payload)
        r2 = evaluate_document_cross_verification(payload)
        assert r1.cross_verification_score == r2.cross_verification_score == 1.0
        assert r1.overall_status == r2.overall_status == "consistent"
        assert r1.findings == r2.findings

        with pytest.raises(CrossVerificationInsufficientEvidenceError):
            evaluate_document_cross_verification(
                DocumentCrossVerificationInput(
                    verification_id="INT4-FAIL-INSUFF",
                    evaluation_date=self.EVAL_DATE,
                    fail_on_insufficient_evidence=True,
                    submitted_documents=[],
                )
            )
