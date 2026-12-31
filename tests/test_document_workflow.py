"""Core compiled LangGraph workflow execution & Final Report tests."""

from __future__ import annotations

from datetime import date
from unittest.mock import MagicMock

import fitz
import pytest

from schemas.document_schema import DocumentClassificationLLMOutput
from workflows.document_verification import (
    FinalVerificationReport,
    WorkflowRuntimeServices,
    WorkflowSubmissionDocument,
    compile_document_verification_graph,
    run_document_verification_workflow,
    run_document_verification_workflow_sync,
)

EVAL_DATE = date(2026, 12, 30)


def _digital_pdf(lines: list[str]) -> bytes:
    doc = fitz.open()
    page = doc.new_page(width=595, height=842)
    page.insert_text((72, 90), "\n".join(lines), fontsize=12)
    raw = doc.tobytes()
    doc.close()
    return raw


def _mock_clf(doc_type: str, category: str, *, conf: float = 0.95) -> MagicMock:
    client = MagicMock()
    s = MagicMock()
    s.invoke.return_value = DocumentClassificationLLMOutput(
        document_type=doc_type,  # type: ignore[arg-type]
        document_category=category,  # type: ignore[arg-type]
        jurisdiction="dubai_uae",
        confidence_score=conf,
        detected_indicators=["Dubai Land Department"],
        issuing_authority_indicators=["Dubai Land Department"],
        document_source_format="text_based",
        document_quality="readable",
        classification_reason="Workflow test classification.",
    )
    client.with_structured_output.return_value = s
    return client


def test_single_document_workflow_sync_insufficient_evidence_triggers_review() -> None:
    pdf = _digital_pdf(["Dubai Land Department Electronic Title Deed Title Deed No: TD-1001"])
    graph = compile_document_verification_graph()
    svc = WorkflowRuntimeServices(classification_llm=_mock_clf("dld_electronic_title_deed", "property_ownership"))

    res = run_document_verification_workflow_sync(
        documents=[
            WorkflowSubmissionDocument(
                document_id="WF-DOC-1",
                original_filename="title_deed.pdf",
                file_extension=".pdf",
                mime_type="application/pdf",
                file_size_bytes=len(pdf),
                file_bytes=pdf,
            )
        ],
        verification_id="VER-WF-1",
        verification_scenario="general_property_review",
        evaluation_date=EVAL_DATE,
        compiled_graph=graph,
        runtime_services=svc,
    )
    # Single doc satisfies general ownership doc, but lacks cross-doc comparison -> risk insufficient_evidence -> paused for review
    assert res.interrupted_for_human_review is True
    assert res.workflow_status == "waiting_for_human_review"
    assert res.selected_action == "WAIT_FOR_HUMAN_REVIEW"


@pytest.mark.anyio
async def test_async_complete_package_generates_final_report_directly() -> None:
    deed_pdf = _digital_pdf(
        [
            "Dubai Land Department Electronic Title Deed",
            "Title Deed No: TD-5555",
            "Owner Name: Ali Hassan",
            "Plot No: 77-A",
        ]
    )
    id_pdf = _digital_pdf(
        [
            "United Arab Emirates Federal Authority for Identity",
            "Emirates Identity Card",
            "Full Name: Ali Hassan",
            "Expiry Date: 2029-05-01",
        ]
    )
    # Per-doc mock classifier based on text
    mock_clf = MagicMock()
    def _route_clf(msgs):
        txt = str(msgs[-1].content)
        is_eid = "Emirates Identity" in txt or "Expiry Date" in txt
        return DocumentClassificationLLMOutput(
            document_type="uae_emirates_id" if is_eid else "dld_electronic_title_deed",
            document_category="identity" if is_eid else "property_ownership",
            jurisdiction="dubai_uae",
            confidence_score=0.95,
            detected_indicators=["synthetic"],
            issuing_authority_indicators=["Authority"],
            document_source_format="text_based",
            document_quality="readable",
            classification_reason="Async complete workflow test.",
        )

    mock_s = MagicMock()
    mock_s.invoke.side_effect = _route_clf
    mock_clf.with_structured_output.return_value = mock_s

    svc = WorkflowRuntimeServices(classification_llm=mock_clf)
    res = await run_document_verification_workflow(
        documents=[
            WorkflowSubmissionDocument(
                document_id="DOC-DEED",
                original_filename="deed.pdf",
                file_extension=".pdf",
                mime_type="application/pdf",
                file_size_bytes=len(deed_pdf),
                file_bytes=deed_pdf,
            ),
            WorkflowSubmissionDocument(
                document_id="DOC-EID",
                original_filename="eid.pdf",
                file_extension=".pdf",
                mime_type="application/pdf",
                file_size_bytes=len(id_pdf),
                file_bytes=id_pdf,
            ),
        ],
        verification_id="VER-ASYNC-OK",
        verification_scenario="property_ownership_verification",
        evaluation_date=EVAL_DATE,
        property_reference="PROP-77A",
        runtime_services=svc,
    )
    assert res.interrupted_for_human_review is False
    assert res.workflow_status == "completed"
    assert res.selected_action == "GENERATE_FINAL_REPORT"
    assert isinstance(res.final_report, FinalVerificationReport)
    assert res.final_report.uploaded_document_count == 2
    assert res.final_report.risk_level == "informational"
    assert res.final_report.authenticity_verified is False
    assert res.final_report.legal_ownership_verified is False
    assert res.final_report.government_verified is False
    assert res.final_report.fraud_declared is False
