"""Tests for LangGraph checkpointing, state retrieval, zero raw bytes, and duplicate jobs."""

from __future__ import annotations

from datetime import date
from unittest.mock import MagicMock

import fitz
import pytest

from schemas.document_schema import DocumentClassificationLLMOutput
from workflows.document_verification import (
    DuplicateJobError,
    JobRegistry,
    WorkflowRuntimeServices,
    WorkflowSubmissionDocument,
    assert_checkpoint_contains_no_raw_bytes,
    compile_document_verification_graph,
    get_final_verification_report,
    get_workflow_state,
    get_workflow_status,
    resume_document_verification_workflow_sync,
    run_document_verification_workflow_sync,
)

EVAL_DATE = date(2026, 12, 30)


def _digital_pdf(text: str) -> bytes:
    doc = fitz.open()
    p = doc.new_page(width=595, height=842)
    p.insert_text((72, 90), text, fontsize=12)
    raw = doc.tobytes()
    doc.close()
    return raw


def test_checkpoint_persists_state_without_raw_bytes_and_recovers() -> None:
    pdf = _digital_pdf("Dubai Land Department Title Deed TD-909")
    mock_clf = MagicMock()
    s = MagicMock()
    s.invoke.return_value = DocumentClassificationLLMOutput(
        document_type="dld_electronic_title_deed",
        document_category="property_ownership",
        jurisdiction="dubai_uae",
        confidence_score=0.94,
        detected_indicators=["DLD"],
        issuing_authority_indicators=["DLD"],
        document_source_format="text_based",
        document_quality="readable",
        classification_reason="Checkpoint test.",
    )
    mock_clf.with_structured_output.return_value = s

    graph = compile_document_verification_graph()
    svc = WorkflowRuntimeServices(classification_llm=mock_clf)

    res1 = run_document_verification_workflow_sync(
        documents=[
            WorkflowSubmissionDocument(
                document_id="CHK-DOC-1",
                original_filename="deed.pdf",
                file_extension=".pdf",
                mime_type="application/pdf",
                file_size_bytes=len(pdf),
                file_bytes=pdf,
            )
        ],
        verification_id="VER-CHK",
        verification_scenario="general_property_review",
        evaluation_date=EVAL_DATE,
        job_id="JOB-CHK-1",
        thread_id="THR-CHK-1",
        compiled_graph=graph,
        runtime_services=svc,
    )
    assert res1.interrupted_for_human_review is True

    # Inspect persisted checkpoint state -> ZERO raw binary bytes
    state_vals = get_workflow_state(graph, thread_id="THR-CHK-1", job_id="JOB-CHK-1")
    assert_checkpoint_contains_no_raw_bytes(state_vals)
    status = get_workflow_status(graph, thread_id="THR-CHK-1", job_id="JOB-CHK-1")
    assert status["workflow_status"] == "waiting_for_human_review"

    resumed = resume_document_verification_workflow_sync(
        compiled_graph=graph,
        thread_id="THR-CHK-1",
        job_id="JOB-CHK-1",
        reviewer_decision={
            "action": "approve",
            "reviewer_id": "REV-USER-1",
            "decision_notes": "Confirmed after checkpoint restore.",
        },
        runtime_services=svc,
    )
    assert resumed.workflow_status == "completed"
    rpt = get_final_verification_report(graph, thread_id="THR-CHK-1", job_id="JOB-CHK-1")
    assert rpt is not None and rpt.verification_id == "VER-CHK"


def test_duplicate_job_id_protection() -> None:
    reg = JobRegistry()
    run_document_verification_workflow_sync(
        documents=[],
        verification_id="VER-DUPJ",
        evaluation_date=EVAL_DATE,
        job_id="JOB-FIXED-1",
        thread_id="THR-1",
        job_registry=reg,
    )
    with pytest.raises(DuplicateJobError):
        run_document_verification_workflow_sync(
            documents=[],
            verification_id="VER-DUPJ",
            evaluation_date=EVAL_DATE,
            job_id="JOB-FIXED-1",
            thread_id="THR-2",
            job_registry=reg,
        )
