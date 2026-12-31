"""Tests for conditional routing edges across compiled LangGraph workflow."""

from __future__ import annotations

from datetime import date

from agents.document_verification.classification_agent import classify_document
from schemas.document_schema import DocumentClassificationInput, DocumentClassificationLLMOutput
from schemas.ocr_schema import (
    OCRDocumentMetadata,
    OCRDocumentOutput,
    OCRExtractedField,
    OCRPageResult,
    OCRQualityAssessment,
    OCRSecurityAssessment,
)
from unittest.mock import MagicMock
from workflows.document_verification import (
    WorkflowRuntimeServices,
    WorkflowSubmissionDocument,
    run_document_verification_workflow_sync,
)
from workflows.document_verification.routing import (
    fan_out_documents,
    route_after_action_execution,
    route_after_decision,
    route_after_validation,
)

EVAL_DATE = date(2026, 12, 30)


def _clf(doc_id: str, doc_type: str, cat: str, conf: float = 0.95):
    m = MagicMock()
    s = MagicMock()
    s.invoke.return_value = DocumentClassificationLLMOutput(
        document_type=doc_type,  # type: ignore[arg-type]
        document_category=cat,  # type: ignore[arg-type]
        jurisdiction="dubai_uae",
        confidence_score=conf,
        detected_indicators=["indicator"],
        issuing_authority_indicators=["DLD"],
        document_source_format="text_based",
        document_quality="readable",
        classification_reason="Routing test.",
    )
    m.with_structured_output.return_value = s
    return classify_document(
        DocumentClassificationInput(
            document_id=doc_id,
            original_filename=f"{doc_id}.pdf",
            file_extension=".pdf",
            mime_type="application/pdf",
            file_size_bytes=500,
            extracted_text="Government of Dubai Land Department Document",
        ),
        llm=m,
    )


def _ocr(doc_id: str, doc_type: str, cat: str, fields: list[OCRExtractedField]):
    return OCRDocumentOutput(
        document_id=doc_id,
        processing_status="success",
        detected_format="pdf",
        total_pages=1,
        processed_pages=1,
        page_results=[OCRPageResult(page_number=1, extracted_text="Extracted text", extraction_method="native_pdf_text", confidence_score=0.95, detected_language="eng")],
        extracted_fields=fields,
        combined_text="Extracted text",
        document_metadata=OCRDocumentMetadata(original_filename=f"{doc_id}.pdf", file_extension=".pdf", mime_type="application/pdf", file_size_bytes=500, detected_format="pdf"),
        quality_assessment=OCRQualityAssessment(overall_quality="readable", average_confidence=0.95),
        security_assessment=OCRSecurityAssessment(magic_bytes_verified=True),
        processing_summary="OK",
        classification_result=_clf(doc_id, doc_type, cat),
    )


def _fld(k: str, v: str) -> OCRExtractedField:
    return OCRExtractedField(field_name=k, field_value=v, source_page=1, confidence_score=0.95, extraction_method="deterministic_regex")


def test_pure_routing_functions() -> None:
    assert route_after_validation({"workflow_status": "failed"}) == "final_report"
    assert route_after_validation({"workflow_status": "running"}) == "retrieve_property_memory"
    assert fan_out_documents({"document_metadata": []}) == "aggregate_results"
    assert len(fan_out_documents({"verification_id": "V", "job_id": "J", "document_metadata": [{"document_id": "1"}, {"document_id": "2"}]})) == 2
    assert route_after_decision({"selected_action": "RETRY_OCR"}) == "retry_ocr_documents"
    assert route_after_decision({"selected_action": "STOP_WITH_ERROR"}) == "final_report"
    assert route_after_decision({"selected_action": "GENERATE_FINAL_REPORT"}) == "action_execution"
    assert route_after_action_execution({"selected_action": "ESCALATE_CRITICAL_RISK"}) == "human_review"
    assert route_after_action_execution({"selected_action": "GENERATE_FINAL_REPORT", "decision_result": {"requires_human_review": False}}) == "final_report"


def test_compiled_graph_routes_missing_mismatch_and_critical_risk() -> None:
    # 1. Missing documents (empty submission) -> REQUEST_MISSING_DOCUMENT + interrupted for review
    r_miss = run_document_verification_workflow_sync(
        documents=[],
        verification_id="RT-MISS",
        verification_scenario="property_ownership_verification",
        evaluation_date=EVAL_DATE,
    )
    assert r_miss.selected_action == "REQUEST_MISSING_DOCUMENT"
    assert r_miss.interrupted_for_human_review is True

    # 2. Cross-verification identity conflict -> ESCALATE_CRITICAL_RISK (Agent 5 critical severity overrides to critical escalation!)
    id1 = _ocr("ID1", "uae_emirates_id", "identity", [_fld("identity_number", "784-1990-1111111-1"), _fld("expiry_date", "2029-01-01")])
    id2 = _ocr("ID2", "passport", "identity", [_fld("identity_number", "784-1992-2222222-2"), _fld("expiry_date", "2029-01-01")])
    deed = _ocr("TD1", "dld_electronic_title_deed", "property_ownership", [_fld("title_deed_number", "TD-1")])
    r_crit = run_document_verification_workflow_sync(
        documents=[
            WorkflowSubmissionDocument(document_id="ID1", pre_supplied_ocr=id1),
            WorkflowSubmissionDocument(document_id="ID2", pre_supplied_ocr=id2),
            WorkflowSubmissionDocument(document_id="TD1", pre_supplied_ocr=deed),
        ],
        verification_id="RT-CRIT",
        verification_scenario="property_ownership_verification",
        evaluation_date=EVAL_DATE,
    )
    assert r_crit.selected_action == "ESCALATE_CRITICAL_RISK"
    assert r_crit.decision_result["escalation_required"] is True
    assert r_crit.interrupted_for_human_review is True

    # 3. Non-critical property plot mismatch -> FLAG_CROSS_VERIFICATION_MISMATCH
    deed2 = _ocr("TD1", "dld_electronic_title_deed", "property_ownership", [_fld("title_deed_number", "TD-1"), _fld("plot_number", "10"), _fld("owner_name", "Ali Hassan")])
    map1 = _ocr("MAP1", "dubai_property_map", "property_information", [_fld("title_deed_number", "TD-1"), _fld("plot_number", "99")])
    eid1 = _ocr("EID1", "uae_emirates_id", "identity", [_fld("full_name", "Ali Hassan"), _fld("expiry_date", "2029-01-01")])
    r_mis = run_document_verification_workflow_sync(
        documents=[
            WorkflowSubmissionDocument(document_id="TD1", pre_supplied_ocr=deed2),
            WorkflowSubmissionDocument(document_id="MAP1", pre_supplied_ocr=map1),
            WorkflowSubmissionDocument(document_id="EID1", pre_supplied_ocr=eid1),
        ],
        verification_id="RT-MISMATCH",
        verification_scenario="property_ownership_verification",
        evaluation_date=EVAL_DATE,
    )
    assert r_mis.selected_action == "FLAG_CROSS_VERIFICATION_MISMATCH"
    assert r_mis.interrupted_for_human_review is True
