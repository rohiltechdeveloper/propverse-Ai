"""Unit tests for Decision Engine, Controlled Tools, Property Memory, and Monitoring."""

from __future__ import annotations

from datetime import date

import pytest

from agents.decision_engine import DecisionEngineInput, evaluate_decision
from memory import (
    InMemoryPropertyMemoryStore,
    MemoryAccessContext,
    PropertyIsolationViolationError,
    record_verification_outcome_to_memory,
    retrieve_property_memory,
)
from monitoring import (
    LabelledVerificationCase,
    WorkflowExecutionTracker,
    compute_metrics_snapshot,
    evaluate_labelled_dataset,
)
from tools import (
    ToolCallContext,
    ToolPermissionError,
    UnauthorizedToolError,
    create_default_tool_registry,
)


def test_decision_engine_rules_cover_core_actions() -> None:
    d_stop = evaluate_decision(
        DecisionEngineInput(verification_id="VER-1", fatal_error_messages=["Invalid verification_id"])
    )
    assert d_stop.selected_action == "STOP_WITH_ERROR"

    d_retry = evaluate_decision(
        DecisionEngineInput(verification_id="VER-2", transient_ocr_error_doc_ids=["D1"], ocr_retry_count=0)
    )
    assert d_retry.selected_action == "RETRY_OCR"


def test_controlled_tool_registry_allowlist_permissions_and_idempotency() -> None:
    outbox: list[dict] = []
    reg = create_default_tool_registry(notification_outbox=outbox)

    # Disallowed tool rejected
    with pytest.raises(UnauthorizedToolError):
        reg.execute("exec_shell", {}, ToolCallContext(job_id="J1"))

    # Unauthorized role rejected
    with pytest.raises(ToolPermissionError):
        reg.execute(
            "notification_dispatch",
            {
                "verification_id": "VER-1",
                "recipient_role": "owner",
                "notification_type": "ALERT",
                "message_body": "msg",
            },
            ToolCallContext(job_id="J1", actor_role="untrusted_client"),
        )

    # Valid call + idempotent replay
    ctx = ToolCallContext(job_id="J1", actor_role="ai_orchestrator", idempotency_key="KEY-1")
    out1, aud1 = reg.execute(
        "notification_dispatch",
        {
            "verification_id": "VER-1",
            "recipient_role": "reviewer",
            "notification_type": "REVIEW",
            "message_body": "Review required",
        },
        ctx,
    )
    out2, aud2 = reg.execute(
        "notification_dispatch",
        {
            "verification_id": "VER-1",
            "recipient_role": "reviewer",
            "notification_type": "REVIEW",
            "message_body": "Review required",
        },
        ctx,
    )
    assert out1.delivered_externally is False
    assert aud1.status == "success"
    assert aud2.status == "cached_idempotent"
    assert len(outbox) == 1  # Executed only once due to idempotency key!


def test_property_memory_isolation_and_provenance() -> None:
    store = InMemoryPropertyMemoryStore()
    record_verification_outcome_to_memory(
        store=store,
        property_reference="PROP-A",
        verification_id="VER-OLD",
        job_id="JOB-OLD",
        scenario="property_ownership_verification",
        evaluation_date=date(2026, 1, 1),
        document_ids=["DOC-1"],
        document_types=["dld_electronic_title_deed"],
        finding_summaries=["Missing identity doc"],
        overall_risk_level="medium",
        overall_risk_score=35.0,
        selected_decision_action="REQUEST_MISSING_DOCUMENT",
    )

    hist = retrieve_property_memory(
        store=store,
        property_reference="PROP-A",
        access_context=MemoryAccessContext(actor_id="JOB-NEW", allowed_property_reference="PROP-A"),
        evaluation_date=date(2026, 12, 30),
    )
    assert hist.record_count == 1
    assert hist.historical_ai_findings_unverified is True
    assert hist.old_documents_require_fresh_validation is True
    assert hist.records[0].ai_findings_human_verified is False

    # Cross-property isolation enforced
    with pytest.raises(PropertyIsolationViolationError):
        retrieve_property_memory(
            store=store,
            property_reference="PROP-B",
            access_context=MemoryAccessContext(actor_id="JOB-NEW", allowed_property_reference="PROP-A"),
        )


def test_monitoring_tracker_and_dataset_evaluation() -> None:
    tracker = WorkflowExecutionTracker()
    tracker.start_job(job_id="J1", verification_id="V1")
    tracker.record_node_span(job_id="J1", node_name="decision_engine", status="success", duration_ms=12.4)
    tracker.record_job_signals(
        job_id="J1",
        ocr_confidences=[0.92],
        classification_confidences=[0.95],
        risk_score=10.0,
        selected_decision_action="GENERATE_FINAL_REPORT",
        human_review_required=False,
    )
    tracker.finish_job(job_id="J1", status="completed")

    snap = compute_metrics_snapshot(tracker)
    assert snap.total_jobs == 1
    assert snap.successful_jobs == 1
    assert snap.average_risk_score == 10.0

    eval_rpt = evaluate_labelled_dataset(
        [
            LabelledVerificationCase(case_id="C1", expected_positive=True, predicted_positive=True),
            LabelledVerificationCase(case_id="C2", expected_positive=True, predicted_positive=False),
            LabelledVerificationCase(case_id="C3", expected_positive=False, predicted_positive=True),
            LabelledVerificationCase(case_id="C4", expected_positive=False, predicted_positive=False),
        ]
    )
    assert eval_rpt.precision == 0.5
    assert eval_rpt.recall == 0.5
    assert eval_rpt.false_positives == 1
    assert eval_rpt.false_negatives == 1
