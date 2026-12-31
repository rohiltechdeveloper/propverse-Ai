"""Human-in-the-loop (LangGraph interrupt & Command resume) tests."""

from __future__ import annotations

from datetime import date
from unittest.mock import MagicMock

import pytest

from schemas.document_schema import DocumentClassificationLLMOutput
from workflows.document_verification import (
    HumanReviewValidationError,
    WorkflowRuntimeServices,
    WorkflowSubmissionDocument,
    compile_document_verification_graph,
    resume_document_verification_workflow,
    resume_document_verification_workflow_sync,
    run_document_verification_workflow,
    run_document_verification_workflow_sync,
)

EVAL_DATE = date(2026, 12, 30)


@pytest.mark.parametrize(
    ("action", "expected_hr_status"),
    [
        ("approve", "reviewed:approve"),
        ("reject", "reviewed:reject"),
        ("request_more_documents", "reviewed:request_more_documents"),
    ],
)
@pytest.mark.anyio
async def test_hil_pause_and_resume_actions_preserved_in_report(
    action: str, expected_hr_status: str
) -> None:
    mock_clf = MagicMock()
    s = MagicMock()
    s.invoke.return_value = DocumentClassificationLLMOutput(
        document_type="dld_electronic_title_deed",
        document_category="property_ownership",
        jurisdiction="dubai_uae",
        confidence_score=0.55,  # Low confidence -> triggers human review pause!
        detected_indicators=["partial"],
        issuing_authority_indicators=[],
        document_source_format="scanned_ocr",
        document_quality="partially_readable",
        classification_reason="Uncertain low-confidence classification.",
    )
    mock_clf.with_structured_output.return_value = s

    graph = compile_document_verification_graph()
    svc = WorkflowRuntimeServices(classification_llm=mock_clf)

    paused = await run_document_verification_workflow(
        documents=[
            WorkflowSubmissionDocument(
                document_id="HIL-DOC-1",
                extracted_text="Title Deed No: TD-321",
            )
        ],
        verification_id=f"VER-HIL-{action}",
        verification_scenario="property_ownership_verification",
        evaluation_date=EVAL_DATE,
        job_id=f"JOB-HIL-{action}",
        thread_id=f"THR-HIL-{action}",
        compiled_graph=graph,
        runtime_services=svc,
    )
    assert paused.interrupted_for_human_review is True
    assert paused.final_report is None

    resumed = await resume_document_verification_workflow(
        compiled_graph=graph,
        thread_id=f"THR-HIL-{action}",
        job_id=f"JOB-HIL-{action}",
        reviewer_decision={
            "action": action,
            "reviewer_id": "HUMAN-REV-99",
            "decision_notes": f"Decision {action} verified manually.",
        },
        runtime_services=svc,
    )
    assert resumed.workflow_status == "completed"
    assert resumed.final_report is not None
    assert resumed.final_report.human_review_status == expected_hr_status
    assert len(resumed.final_report.reviewer_decisions) == 1
    assert resumed.final_report.reviewer_decisions[0]["provenance"] == "human_reviewer"
    assert resumed.final_report.authenticity_verified is False


def test_invalid_human_review_decision_rejected_cleanly() -> None:
    graph = compile_document_verification_graph()
    paused = run_document_verification_workflow_sync(
        documents=[],
        verification_id="VER-HIL-BAD",
        verification_scenario="property_ownership_verification",
        evaluation_date=EVAL_DATE,
        job_id="JOB-HIL-BAD",
        thread_id="THR-HIL-BAD",
        compiled_graph=graph,
    )
    assert paused.interrupted_for_human_review is True

    with pytest.raises(HumanReviewValidationError):
        resume_document_verification_workflow_sync(
            compiled_graph=graph,
            thread_id="THR-HIL-BAD",
            job_id="JOB-HIL-BAD",
            reviewer_decision={"action": "magic_auto_approve_everything"},
        )
