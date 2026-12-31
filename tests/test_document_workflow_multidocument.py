"""Multi-document parallel Send map-reduce orchestration tests."""

from __future__ import annotations

from datetime import date
from unittest.mock import MagicMock

import fitz

from schemas.document_schema import DocumentClassificationLLMOutput
from workflows.document_verification import (
    WorkflowRuntimeServices,
    WorkflowSubmissionDocument,
    run_document_verification_workflow_sync,
)

EVAL_DATE = date(2026, 12, 30)


def _digital_pdf(lines: list[str]) -> bytes:
    doc = fitz.open()
    p = doc.new_page(width=595, height=842)
    p.insert_text((72, 90), "\n".join(lines), fontsize=12)
    raw = doc.tobytes()
    doc.close()
    return raw


def test_parallel_send_processes_four_documents_without_dropping_or_colliding() -> None:
    mock_clf = MagicMock()
    def _route(msgs):
        txt = str(msgs[-1].content)
        if "eid.pdf" in txt or "Expiry Date" in txt or "Emirates Identity" in txt:
            dt, cat = "uae_emirates_id", "identity"
        elif "map.pdf" in txt or "Site Map" in txt:
            dt, cat = "dubai_property_map", "property_information"
        elif "mortgage.pdf" in txt or "Mortgage" in txt:
            dt, cat = "mortgage_liability_letter", "financial_and_transaction"
        else:
            dt, cat = "dld_electronic_title_deed", "property_ownership"
        return DocumentClassificationLLMOutput(
            document_type=dt,
            document_category=cat,
            jurisdiction="dubai_uae",
            confidence_score=0.95,
            detected_indicators=["DLD"],
            issuing_authority_indicators=["DLD"],
            document_source_format="text_based",
            document_quality="readable",
            classification_reason="Parallel fan-out test.",
        )

    s = MagicMock()
    s.invoke.side_effect = _route
    mock_clf.with_structured_output.return_value = s

    svc = WorkflowRuntimeServices(classification_llm=mock_clf)
    docs = [
        WorkflowSubmissionDocument(
            document_id="M-DEED",
            original_filename="deed.pdf",
            file_bytes=_digital_pdf(["Dubai Land Department Title Deed No: TD-100 Plot No: 50 Owner Name: Zayed Ali"]),
            file_size_bytes=1,
        ),
        WorkflowSubmissionDocument(
            document_id="M-MAP",
            original_filename="map.pdf",
            file_bytes=_digital_pdf(["Dubai Municipality Property Site Map Title Deed No: TD-100 Plot No: 50"]),
            file_size_bytes=1,
        ),
        WorkflowSubmissionDocument(
            document_id="M-MTG",
            original_filename="mortgage.pdf",
            file_bytes=_digital_pdf(["Emirates Islamic Bank Mortgage Liability Letter Title Deed No: TD-100"]),
            file_size_bytes=1,
        ),
        WorkflowSubmissionDocument(
            document_id="M-ID",
            original_filename="eid.pdf",
            file_bytes=_digital_pdf(["United Arab Emirates Emirates Identity Card Full Name: Zayed Ali Expiry Date: 2029-12-01"]),
            file_size_bytes=1,
        ),
    ]
    res = run_document_verification_workflow_sync(
        documents=docs,
        verification_id="VER-MULTI-4",
        verification_scenario="property_ownership_verification",
        property_context={"has_mortgage": True},
        evaluation_date=EVAL_DATE,
        runtime_services=svc,
    )
    assert res.workflow_status == "completed"
    assert res.final_report is not None
    assert res.final_report.uploaded_document_count == 4
    assert len(res.final_report.classification_results) == 4
    assert len(res.final_report.ocr_extraction_statuses) == 4
