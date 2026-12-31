"""End-to-end integration tests: Agents 1–5 + Decision + Tools + Property Memory + Monitoring."""

from __future__ import annotations

from datetime import date
from unittest.mock import MagicMock

import fitz

from memory import InMemoryPropertyMemoryStore, MemoryAccessContext, retrieve_property_memory
from monitoring import compute_metrics_snapshot
from schemas.document_schema import DocumentClassificationLLMOutput
from workflows.document_verification import (
    WorkflowRuntimeServices,
    WorkflowSubmissionDocument,
    compile_document_verification_graph,
    resume_document_verification_workflow_sync,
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


def test_full_agents_1_to_5_with_memory_tools_and_monitoring_no_groq() -> None:
    mock_clf = MagicMock()
    def _route_clf(msgs):
        txt = str(msgs[-1].content)
        if "eid.pdf" in txt or "Expiry Date" in txt or "Emirates Identity" in txt:
            dtype, cat = "uae_emirates_id", "identity"
        elif "map.pdf" in txt or "Site Map" in txt:
            dtype, cat = "dubai_property_map", "property_information"
        else:
            dtype, cat = "dld_electronic_title_deed", "property_ownership"
        return DocumentClassificationLLMOutput(
            document_type=dtype,
            document_category=cat,
            jurisdiction="dubai_uae",
            confidence_score=0.95,
            detected_indicators=["Dubai Land Department"],
            issuing_authority_indicators=["DLD"],
            document_source_format="text_based",
            document_quality="readable",
            classification_reason="Full pipeline integration test.",
        )

    s = MagicMock()
    s.invoke.side_effect = _route_clf
    mock_clf.with_structured_output.return_value = s

    shared_mem = InMemoryPropertyMemoryStore()
    outbox: list[dict] = []
    svc = WorkflowRuntimeServices(
        classification_llm=mock_clf,
        memory_store=shared_mem,
        notification_outbox=outbox,
    )
    graph = compile_document_verification_graph()

    deed_pdf = _digital_pdf(
        [
            "Dubai Land Department Electronic Title Deed",
            "Title Deed No: TD-777000",
            "Owner Name: Ali Hassan",
            "Plot No: 12-B",
            "Property Area: 100 sqm",
        ]
    )
    map_pdf = _digital_pdf(
        [
            "Dubai Municipality Property Site Map",
            "Title Deed No: TD-777000",
            "Plot No: 12-B",
            "Property Area: 1076.39 sqft",
        ]
    )
    id_pdf = _digital_pdf(
        [
            "United Arab Emirates Emirates Identity Card",
            "Full Name: Ali Hassan",
            "Expiry Date: 2029-10-10",
        ]
    )

    r1 = run_document_verification_workflow_sync(
        documents=[
            WorkflowSubmissionDocument(document_id="DEED-1", original_filename="deed.pdf", file_bytes=deed_pdf, file_size_bytes=len(deed_pdf)),
            WorkflowSubmissionDocument(document_id="MAP-1", original_filename="map.pdf", file_bytes=map_pdf, file_size_bytes=len(map_pdf)),
            WorkflowSubmissionDocument(document_id="EID-1", original_filename="eid.pdf", file_bytes=id_pdf, file_size_bytes=len(id_pdf)),
        ],
        verification_id="INT-FULL-1",
        verification_scenario="property_ownership_verification",
        evaluation_date=EVAL_DATE,
        property_reference="PROP-777000",
        job_id="JOB-FULL-1",
        thread_id="THR-FULL-1",
        compiled_graph=graph,
        runtime_services=svc,
    )
    assert r1.workflow_status == "completed"
    assert r1.final_report is not None
    assert r1.final_report.risk_score == 0.0
    assert r1.final_report.risk_level == "informational"
    assert len(r1.final_report.tool_execution_results) >= 1

    # Verify Property Memory recorded first run cleanly with historical_ai_findings_unverified=True
    hist = retrieve_property_memory(
        store=shared_mem,
        property_reference="PROP-777000",
        access_context=MemoryAccessContext(actor_id="TEST", allowed_property_reference="PROP-777000"),
    )
    assert hist.record_count == 1
    assert hist.previous_verification_ids == ["INT-FULL-1"]
    assert hist.historical_ai_findings_unverified is True

    # Run second verification with a Plot conflict referencing same property memory -> pauses for human review!
    bad_map_pdf = _digital_pdf(
        [
            "Dubai Municipality Property Site Map",
            "Title Deed No: TD-777000",
            "Plot No: 999-CONFLICT",
        ]
    )
    r2 = run_document_verification_workflow_sync(
        documents=[
            WorkflowSubmissionDocument(document_id="DEED-2", original_filename="deed.pdf", file_bytes=deed_pdf, file_size_bytes=len(deed_pdf)),
            WorkflowSubmissionDocument(document_id="MAP-2", original_filename="map.pdf", file_bytes=bad_map_pdf, file_size_bytes=len(bad_map_pdf)),
            WorkflowSubmissionDocument(document_id="EID-2", original_filename="eid.pdf", file_bytes=id_pdf, file_size_bytes=len(id_pdf)),
        ],
        verification_id="INT-FULL-2",
        verification_scenario="property_ownership_verification",
        evaluation_date=EVAL_DATE,
        property_reference="PROP-777000",
        job_id="JOB-FULL-2",
        thread_id="THR-FULL-2",
        compiled_graph=graph,
        runtime_services=svc,
    )
    assert r2.interrupted_for_human_review is True
    assert len(outbox) >= 1  # Notification staged in outbox (mock adapter)
    r2_done = resume_document_verification_workflow_sync(
        compiled_graph=graph,
        thread_id="THR-FULL-2",
        job_id="JOB-FULL-2",
        reviewer_decision={"action": "request_manual_verification", "reviewer_id": "REV-1"},
        runtime_services=svc,
    )
    assert r2_done.workflow_status == "completed"

    metrics = compute_metrics_snapshot(svc.tracker)
    assert metrics.total_jobs == 2
    assert metrics.successful_jobs == 2
