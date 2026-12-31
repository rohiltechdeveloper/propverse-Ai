"""End-to-end integration tests connecting OCR & Data Extraction Agent to Document Classification Agent."""

from __future__ import annotations

from unittest.mock import MagicMock

import pytest

from agents.document_verification.ocr_agent import run_ocr_and_classify_document
from schemas.document_schema import DocumentClassificationLLMOutput
from schemas.ocr_schema import OCRDocumentInput, OCRUnsupportedFormatError
from services.document_ocr_service import PageOCRResponse
from tests.test_document_ocr import _FakeOCRBackend, _make_image_bytes, _make_pdf_bytes


def _mock_clf_llm(doc_type: str, category: str, jurisdiction: str) -> tuple[MagicMock, MagicMock]:
    structured = MagicMock()
    structured.invoke.return_value = DocumentClassificationLLMOutput(
        document_type=doc_type,  # type: ignore[arg-type]
        document_category=category,  # type: ignore[arg-type]
        jurisdiction=jurisdiction,  # type: ignore[arg-type]
        confidence_score=0.94,
        detected_indicators=["Dubai Land Department", "Plot No"],
        issuing_authority_indicators=["Dubai Land Department"],
        document_source_format="text_based",
        document_quality="readable",
        classification_reason=f"Classified from OCR output as {doc_type}.",
        limitations=[],
    )
    client = MagicMock()
    client.model_name = "mock-groq-classifier"
    client.with_structured_output.return_value = structured
    return client, structured


class TestOCRToClassificationIntegration:
    """Verify full byte -> magic-byte -> OCR -> DocumentClassificationInput -> classify_document pipeline."""

    def test_digital_multipage_pdf_ocr_to_classification_preserves_order_and_header_bytes(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        pdf_bytes = _make_pdf_bytes(
            [
                ("Dubai Land Department Electronic Title Deed\nTitle Deed No: 2025-1100", 0),
                ("Page 2 Details\nPlot No: 707-22\nUnit No: 1205\nProperty Area: 1,450 sq.ft", 0),
            ]
        )
        clf_llm, clf_structured = _mock_clf_llm(
            "dld_electronic_title_deed", "property_ownership", "dubai_uae"
        )

        captured_headers: list[bytes] = []
        import agents.document_verification.classification_agent as clf_mod

        orig_validate = clf_mod.validate_file_magic_bytes

        def _spy_validate(ext: str, hdr: bytes) -> bool:
            captured_headers.append(hdr)
            return orig_validate(ext, hdr)

        monkeypatch.setattr(clf_mod, "validate_file_magic_bytes", _spy_validate)

        out = run_ocr_and_classify_document(
            OCRDocumentInput(
                document_id="INT-PDF-1",
                original_filename="title_deed.pdf",
                file_extension=".pdf",
                mime_type="application/pdf",
                file_size_bytes=len(pdf_bytes),
                file_bytes=pdf_bytes,
            ),
            declared_jurisdiction="Dubai, UAE",
            classification_llm=clf_llm,
        )

        assert out.processing_status == "success"
        assert out.total_pages == 2
        assert len(out.page_results) == 2
        assert out.combined_text.index("2025-1100") < out.combined_text.index("707-22")
        assert captured_headers and captured_headers[0] == pdf_bytes[:64]
        assert out.classification_result is not None
        assert out.classification_result.document_type == "dld_electronic_title_deed"
        assert out.classification_result.classification_status == "classified"
        assert clf_structured.invoke.call_count == 1

    def test_scanned_image_ocr_to_classification(self) -> None:
        png_bytes = _make_image_bytes("PNG")
        backend = _FakeOCRBackend(
            [
                PageOCRResponse(
                    text="Emaar Properties Dubai\nDeveloper NOC Reference: NOC-4421\nUnit No: 808",
                    confidence_score=0.91,
                )
            ]
        )
        clf_llm, _ = _mock_clf_llm("developer_noc", "financial_and_transaction", "dubai_uae")

        out = run_ocr_and_classify_document(
            OCRDocumentInput(
                document_id="INT-PNG-1",
                original_filename="noc.png",
                file_extension=".png",
                mime_type="image/png",
                file_size_bytes=len(png_bytes),
                file_bytes=png_bytes,
            ),
            declared_jurisdiction="Dubai, UAE",
            ocr_backend=backend,
            classification_llm=clf_llm,
        )
        assert out.processing_status == "success"
        assert out.document_metadata.is_scanned is True
        assert out.classification_result is not None
        assert out.classification_result.document_type == "developer_noc"
        fields = {f.field_name: f.field_value for f in out.extracted_fields}
        assert fields["noc_reference"] == "NOC-4421"

    def test_invalid_spoofed_file_never_reaches_ocr_or_classification_llm(self) -> None:
        backend = _FakeOCRBackend([])
        clf_llm, clf_structured = _mock_clf_llm("unknown", "other", "unknown")
        spoofed = b"MZ\x90\x00NotReallyAPDF"

        with pytest.raises(OCRUnsupportedFormatError):
            run_ocr_and_classify_document(
                OCRDocumentInput(
                    document_id="INT-SPOOF",
                    original_filename="fake.pdf",
                    file_extension=".pdf",
                    mime_type="application/pdf",
                    file_size_bytes=len(spoofed),
                    file_bytes=spoofed,
                ),
                ocr_backend=backend,
                classification_llm=clf_llm,
            )
        assert backend.calls == []
        clf_structured.invoke.assert_not_called()
