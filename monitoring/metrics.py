"""Metrics aggregation from real WorkflowExecutionTracker records."""

from __future__ import annotations

from typing import Optional

from pydantic import BaseModel, ConfigDict, Field

from monitoring.execution_tracker import WorkflowExecutionTracker


class VerificationMetricsSnapshot(BaseModel):
    """Aggregate operational metrics observed across executed jobs (never fabricated)."""

    model_config = ConfigDict(str_strip_whitespace=True)

    total_jobs: int = 0
    successful_jobs: int = 0
    failed_jobs: int = 0
    paused_for_review_jobs: int = 0
    total_retries: int = 0
    tool_failures: int = 0
    human_review_frequency: float = Field(default=0.0, ge=0.0, le=1.0)
    average_duration_ms: Optional[float] = None
    average_classification_confidence: Optional[float] = None
    average_ocr_confidence: Optional[float] = None
    average_risk_score: Optional[float] = None
    decision_action_distribution: dict[str, int] = Field(default_factory=dict)


def compute_metrics_snapshot(tracker: WorkflowExecutionTracker) -> VerificationMetricsSnapshot:
    """Compute aggregate operational metrics strictly from observed jobs."""
    jobs = tracker.list_jobs()
    if not jobs:
        return VerificationMetricsSnapshot()

    total = len(jobs)
    succ = sum(1 for j in jobs if j.status == "completed")
    fail = sum(1 for j in jobs if j.status == "failed")
    paused = sum(1 for j in jobs if j.status == "paused_for_review")
    retries = sum(sum(j.retry_counts.values()) for j in jobs)
    tool_fail = sum(j.tool_failures for j in jobs)
    rev_cnt = sum(1 for j in jobs if j.human_review_required)

    durs = [j.total_duration_ms for j in jobs if j.total_duration_ms is not None]
    clf_confs = [c for j in jobs for c in j.classification_confidences]
    ocr_confs = [c for j in jobs for c in j.ocr_confidences]
    r_scores = [j.risk_score for j in jobs if j.risk_score is not None]

    return VerificationMetricsSnapshot(
        total_jobs=total,
        successful_jobs=succ,
        failed_jobs=fail,
        paused_for_review_jobs=paused,
        total_retries=retries,
        tool_failures=tool_fail,
        human_review_frequency=round(rev_cnt / total, 4),
        average_duration_ms=round(sum(durs) / len(durs), 3) if durs else None,
        average_classification_confidence=(
            round(sum(clf_confs) / len(clf_confs), 4) if clf_confs else None
        ),
        average_ocr_confidence=(
            round(sum(ocr_confs) / len(ocr_confs), 4) if ocr_confs else None
        ),
        average_risk_score=(round(sum(r_scores) / len(r_scores), 3) if r_scores else None),
        decision_action_distribution=tracker.decision_action_counts(),
    )
