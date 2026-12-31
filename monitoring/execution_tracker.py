"""Execution telemetry tracker for multi-agent document verification workflows."""

from __future__ import annotations

from collections import Counter
from datetime import datetime, timezone
import logging
from threading import RLock
import time
from typing import Optional

from pydantic import BaseModel, ConfigDict, Field

from agents.document_verification.completeness_agent import _safe_redact

logger = logging.getLogger(__name__)


class NodeExecutionSpan(BaseModel):
    """Timed trace span for a single workflow node or agent execution."""

    model_config = ConfigDict(str_strip_whitespace=True)

    node_name: str
    job_id: str
    status: str  # "success" | "failed" | "interrupted"
    duration_ms: float = Field(..., ge=0.0)
    recorded_at: str
    detail: Optional[str] = None


class JobExecutionRecord(BaseModel):
    """Aggregated telemetry record for a single verification job."""

    model_config = ConfigDict(str_strip_whitespace=True)

    job_id: str
    verification_id: str
    status: str = "running"  # "running" | "completed" | "paused_for_review" | "failed"
    started_at: str
    completed_at: Optional[str] = None
    total_duration_ms: Optional[float] = Field(default=None, ge=0.0)
    retry_counts: dict[str, int] = Field(default_factory=dict)
    agent_statuses: dict[str, str] = Field(default_factory=dict)
    classification_confidences: list[float] = Field(default_factory=list)
    ocr_confidences: list[float] = Field(default_factory=list)
    risk_score: Optional[float] = None
    selected_decision_action: Optional[str] = None
    human_review_required: bool = False
    tool_failures: int = 0
    node_spans: list[NodeExecutionSpan] = Field(default_factory=list)


class WorkflowExecutionTracker:
    """Thread-safe PII-free execution tracker across multi-agent runs."""

    def __init__(self) -> None:
        self._lock = RLock()
        self._jobs: dict[str, JobExecutionRecord] = {}
        self._job_start_perf: dict[str, float] = {}

    def start_job(self, *, job_id: str, verification_id: str) -> None:
        now_iso = datetime.now(timezone.utc).isoformat()
        with self._lock:
            if job_id not in self._jobs:
                self._jobs[job_id] = JobExecutionRecord(
                    job_id=job_id,
                    verification_id=verification_id,
                    started_at=now_iso,
                )
                self._job_start_perf[job_id] = time.perf_counter()
        logger.info("Monitoring started job=%s verification_id=%s", job_id, verification_id)

    def record_node_span(
        self,
        *,
        job_id: str,
        node_name: str,
        status: str,
        duration_ms: float,
        detail: Optional[str] = None,
    ) -> None:
        span = NodeExecutionSpan(
            node_name=node_name,
            job_id=job_id,
            status=status,
            duration_ms=round(max(0.0, duration_ms), 3),
            recorded_at=datetime.now(timezone.utc).isoformat(),
            detail=_safe_redact(detail)[:240] if detail else None,
        )
        with self._lock:
            job = self._jobs.get(job_id)
            if job is not None:
                job.node_spans.append(span)
                job.agent_statuses[node_name] = status

    def record_job_signals(
        self,
        *,
        job_id: str,
        retry_counts: Optional[dict[str, int]] = None,
        classification_confidences: Optional[list[float]] = None,
        ocr_confidences: Optional[list[float]] = None,
        risk_score: Optional[float] = None,
        selected_decision_action: Optional[str] = None,
        human_review_required: Optional[bool] = None,
        tool_failures_delta: int = 0,
    ) -> None:
        with self._lock:
            job = self._jobs.get(job_id)
            if job is None:
                return
            if retry_counts is not None:
                job.retry_counts.update(retry_counts)
            if classification_confidences is not None:
                job.classification_confidences = list(classification_confidences)
            if ocr_confidences is not None:
                job.ocr_confidences = list(ocr_confidences)
            if risk_score is not None:
                job.risk_score = float(risk_score)
            if selected_decision_action is not None:
                job.selected_decision_action = selected_decision_action
            if human_review_required is not None:
                job.human_review_required = human_review_required
            job.tool_failures += max(0, int(tool_failures_delta))

    def finish_job(self, *, job_id: str, status: str) -> None:
        now_iso = datetime.now(timezone.utc).isoformat()
        with self._lock:
            job = self._jobs.get(job_id)
            if job is not None:
                job.status = status
                job.completed_at = now_iso
                start_t = self._job_start_perf.get(job_id)
                if start_t is not None:
                    job.total_duration_ms = round((time.perf_counter() - start_t) * 1000.0, 3)
        logger.info("Monitoring finished job=%s status=%s", job_id, status)

    def get_job(self, job_id: str) -> Optional[JobExecutionRecord]:
        with self._lock:
            rec = self._jobs.get(job_id)
            return rec.model_copy(deep=True) if rec is not None else None

    def list_jobs(self) -> list[JobExecutionRecord]:
        with self._lock:
            return [r.model_copy(deep=True) for r in self._jobs.values()]

    def decision_action_counts(self) -> dict[str, int]:
        with self._lock:
            ctr = Counter(
                j.selected_decision_action for j in self._jobs.values() if j.selected_decision_action
            )
            return dict(ctr)
