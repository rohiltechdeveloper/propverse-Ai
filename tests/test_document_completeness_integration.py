"""Integration tests connecting Classification Agent + OCR Agent -> Document Completeness Agent."""

from __future__ import annotations

from datetime import date
import io
from unittest.mock import MagicMock

import fitz
import pytest

from agents.document_verification.classification_agent import classify_document
from agents.document_verification.completeness_agent import evaluate_document_completeness
from agents.document_verification.ocr_agent import (
    run_ocr_and_classify_document,
    run_ocr_and_extract,
)
from schemas.document_completeness_schema import (
    DocumentCompletenessInput,
    DocumentCompletenessInputError,
    PropertyVerificationContext,
    SubmittedDocumentInput,
)
from schemas.document_schema import (
    DocumentClassificationInput,
    DocumentClassificationLLMOutput,
)
from schemas.ocr_schema import OCRDocumentInput


def _make_digital_pdf(lines: list[str]) -> bytes:
    doc = fitz.open()
    page = doc.new_page(width=595, height=842)
    page.insert_text((72, 90), "\n".join(lines), fontsize=12)
    raw = doc.tobytes()
    doc.close()
    return raw


def _mock_clf_llm(doc_type: str, category: str, *, confidence: float = 0.94, status: str = "classified") -> MagicMock:
    client = MagicMock()
    structured = MagicMock()
    structured.invoke.return_value = DocumentClassificationLLMOutput(
        document_type=doc_type,  # type: ignore[arg-type]
        document_category=category,  # type: ignore[arg-type]
        jurisdiction="dubai_uae",
        confidence_score=confidence,
        detected_indicators=["synthetic indicator"],
        issuing_authority_indicators=["Dubai Land Department"],
        document_source_format="text_based",
        document_quality="readable",
        classification_reason="Integration test classification output.",
    )
    client.with_structured_output.return_value = structured
    return client


class TestDocumentCompletenessIntegration:
    """Tests Agent 1 (Classification) and Agent 2 (OCR) flowing into Agent 3 (Completeness)."""

    EVAL_DATE = date(2026, 12, 30)

    def test_01_classification_output_into_completeness_evaluation(self) -> None:
        raw_deed = b"%PDF-1.4\nDubai Land Department Electronic Title Deed No TD-9001"
        clf_deed = classify_document(
            DocumentClassificationInput(
                document_id="INT-DEED-1",
                original_filename="deed.pdf",
                file_extension=".pdf",
                mime_type="application/pdf",
                file_size_bytes=len(raw_deed),
                extracted_text="Government of Dubai Land Department Electronic Title Deed Title Deed No TD-9001 Plot No 44",
                header_bytes=raw_deed[:64],
                declared_jurisdiction="Dubai, UAE",
            ),
            llm=_mock_clf_llm("dld_electronic_title_deed", "property_ownership"),
        )
        res = evaluate_document_completeness(
            DocumentCompletenessInput(
                verification_id="INT-VER-1",
                verification_scenario="property_ownership_verification",
                evaluation_date=self.EVAL_DATE,
                submitted_documents=[
                    SubmittedDocumentInput(
                        document_id="INT-DEED-1",
                        classification_result=clf_deed,
                    )
                ],
            )
        )
        assert res.satisfied_requirements == 1
        assert res.missing_requirements == ["REQ-OWN-IDENTITY"]
        assert res.overall_status == "incomplete"

    def test_02_03_ocr_plus_classification_multiple_docs_complete_package_no_groq(self) -> None:
        deed_pdf = _make_digital_pdf(
            [
                "Government of Dubai",
                "Dubai Land Department",
                "Electronic Title Deed",
                "Title Deed No: TD-880011",
                "Plot No: 210-A",
                "Unit No: 1102",
            ]
        )
        id_pdf = _make_digital_pdf(
            [
                "United Arab Emirates Federal Authority for Identity",
                "Emirates Identity Card",
                "Full Name: Test Owner",
                "Expiry Date: 2029-08-20",
            ]
        )

        ocr_deed = run_ocr_and_classify_document(
            OCRDocumentInput(
                document_id="INT-OCR-DEED",
                original_filename="deed.pdf",
                file_extension=".pdf",
                mime_type="application/pdf",
                file_size_bytes=len(deed_pdf),
                file_bytes=deed_pdf,
            ),
            declared_jurisdiction="Dubai, UAE",
            classification_llm=_mock_clf_llm("dld_electronic_title_deed", "property_ownership"),
        )
        ocr_id = run_ocr_and_classify_document(
            OCRDocumentInput(
                document_id="INT-OCR-EID",
                original_filename="eid.pdf",
                file_extension=".pdf",
                mime_type="application/pdf",
                file_size_bytes=len(id_pdf),
                file_bytes=id_pdf,
            ),
            declared_jurisdiction="Dubai, UAE",
            classification_llm=_mock_clf_llm("uae_emirates_id", "identity"),
        )

        # Completeness evaluation runs strictly deterministically without Groq (`enable_llm_assistance=False`)
        res = evaluate_document_completeness(
            DocumentCompletenessInput(
                verification_id="INT-VER-23",
                verification_scenario="property_ownership_verification",
                evaluation_date=self.EVAL_DATE,
                submitted_documents=[
                    SubmittedDocumentInput(
                        document_id="INT-OCR-DEED",
                        ocr_result=ocr_deed,
                        classification_source="ocr_pipeline",
                    ),
                    SubmittedDocumentInput(
                        document_id="INT-OCR-EID",
                        ocr_result=ocr_id,
                        classification_source="ocr_pipeline",
                    ),
                ],
            )
        )
        assert res.overall_status == "complete"
        assert res.completeness_score == 1.0
        assert res.human_review_required is False
        assert res.assessment_summary.llm_assisted is False

    def test_04_partial_ocr_failure_preserves_extraction_and_flags_review(self) -> None:
        # Simulate OCR output from a mixed PDF where page 1 succeeded and page 2 failed (`partial_success`)
        from schemas.ocr_schema import (
            OCRDocumentMetadata,
            OCRDocumentOutput,
            OCRExtractedField,
            OCRPageResult,
            OCRQualityAssessment,
            OCRSecurityAssessment,
        )

        partial_ocr = OCRDocumentOutput(
            document_id="INT-PARTIAL-DOC",
            processing_status="partial_success",
            detected_format="pdf",
            total_pages=2,
            processed_pages=1,
            page_results=[
                OCRPageResult(
                    page_number=1,
                    extracted_text="Dubai Land Department Oqood Certificate Oqood Reference: OQD-112233",
                    extraction_method="native_pdf_text",
                    confidence_score=0.96,
                    detected_language="eng",
                    page_quality="readable",
                ),
                OCRPageResult(
                    page_number=2,
                    extracted_text="",
                    extraction_method="failed",
                    confidence_score=0.0,
                    detected_language="unknown",
                    page_quality="failed",
                ),
            ],
            extracted_fields=[
                OCRExtractedField(
                    field_name="oqood_reference",
                    field_value="OQD-112233",
                    source_page=1,
                    confidence_score=0.96,
                    extraction_method="deterministic_regex",
                )
            ],
            combined_text="Dubai Land Department Oqood Certificate Oqood Reference: OQD-112233",
            document_metadata=OCRDocumentMetadata(
                original_filename="oqood_partial.pdf",
                file_extension=".pdf",
                mime_type="application/pdf",
                file_size_bytes=2048,
                detected_format="pdf",
            ),
            quality_assessment=OCRQualityAssessment(
                overall_quality="partially_readable",
                average_confidence=0.96,
                failed_pages=[2],
            ),
            security_assessment=OCRSecurityAssessment(magic_bytes_verified=True),
            requires_human_review=True,
            processing_summary="1/2 pages extracted cleanly.",
            classification_result=classify_document(
                DocumentClassificationInput(
                    document_id="INT-PARTIAL-DOC",
                    original_filename="oqood_partial.pdf",
                    file_extension=".pdf",
                    mime_type="application/pdf",
                    file_size_bytes=2048,
                    extracted_text="Dubai Land Department Oqood Certificate Oqood Reference: OQD-112233",
                ),
                llm=_mock_clf_llm("oqood_certificate", "property_ownership", confidence=0.90),
            ),
        )

        res = evaluate_document_completeness(
            DocumentCompletenessInput(
                verification_id="INT-VER-PARTIAL",
                verification_scenario="off_plan_property_verification",
                evaluation_date=self.EVAL_DATE,
                submitted_documents=[
                    SubmittedDocumentInput(
                        document_id="INT-PARTIAL-DOC",
                        ocr_result=partial_ocr,
                        classification_source="ocr_pipeline",
                    )
                ],
            )
        )
        assert res.human_review_required is True
        assert res.satisfied_requirements == 1  # Oqood matched while identity missing
        assert res.overall_status == "incomplete"

    def test_05_low_confidence_classification_from_agent1_requires_review(self) -> None:
        pdf_bytes = _make_digital_pdf(["Unclear scanned property page without full header"])
        ocr_out = run_ocr_and_classify_document(
            OCRDocumentInput(
                document_id="INT-LOW-CLF",
                original_filename="unclear.pdf",
                file_extension=".pdf",
                mime_type="application/pdf",
                file_size_bytes=len(pdf_bytes),
                file_bytes=pdf_bytes,
            ),
            classification_llm=_mock_clf_llm("dld_electronic_title_deed", "property_ownership", confidence=0.45),
        )

        res = evaluate_document_completeness(
            DocumentCompletenessInput(
                verification_id="INT-VER-LOW",
                verification_scenario="property_ownership_verification",
                evaluation_date=self.EVAL_DATE,
                submitted_documents=[
                    SubmittedDocumentInput(
                        document_id="INT-LOW-CLF",
                        ocr_result=ocr_out,
                    )
                ],
            )
        )
        assert res.overall_status == "incomplete"
        assert res.uncertain_matches == ["INT-LOW-CLF"]
        assert res.human_review_required is True

    def test_06_deterministic_operation_without_groq_configured(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.delenv("GROQ_API_KEY", raising=False)
        monkeypatch.delenv("GROQ_MODEL", raising=False)

        deed_pdf = _make_digital_pdf(["Dubai Land Department Electronic Title Deed TD-55555"])
        ocr_only = run_ocr_and_extract(
            OCRDocumentInput(
                document_id="INT-NO-GROQ",
                original_filename="deed.pdf",
                file_extension=".pdf",
                mime_type="application/pdf",
                file_size_bytes=len(deed_pdf),
                file_bytes=deed_pdf,
            )
        )
        res = evaluate_document_completeness(
            DocumentCompletenessInput(
                verification_id="INT-VER-NOGROQ",
                verification_scenario="general_property_review",
                evaluation_date=self.EVAL_DATE,
                property_context=PropertyVerificationContext(is_off_plan=False),
                enable_llm_assistance=False,
                submitted_documents=[
                    SubmittedDocumentInput(
                        document_id="INT-NO-GROQ",
                        ocr_result=ocr_only,  # No classification attached -> safely flagged uncertain
                    )
                ],
            )
        )
        assert res.overall_status == "incomplete"
        assert res.human_review_required is True
        assert res.assessment_summary.llm_assisted is False

    def test_07_invalid_data_rejected_before_matching(self) -> None:
        with pytest.raises(DocumentCompletenessInputError):
            evaluate_document_completeness(
                {
                    "verification_id": "INT-BAD",
                    "verification_scenario": "property_ownership_verification",
                    "submitted_documents": [],
                    # missing evaluation_date
                }
            )
