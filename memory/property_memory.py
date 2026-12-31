"""High-level coordinator facade for property verification memory operations."""

from __future__ import annotations

from datetime import date, datetime, timezone
from typing import Optional, Sequence

from memory.memory_retrieval import retrieve_property_memory
from memory.memory_schema import (
    MemoryAccessContext,
    PropertyHistoricalContext,
    PropertyMemoryRecord,
    ReviewerMemoryDecision,
)
from memory.memory_storage import InMemoryPropertyMemoryStore, PropertyMemoryStorageProtocol


def record_verification_outcome_to_memory(
    *,
    store: PropertyMemoryStorageProtocol,
    property_reference: str,
    verification_id: str,
    job_id: str,
    scenario: str,
    evaluation_date: date,
    document_ids: Sequence[str],
    document_types: Sequence[str],
    finding_summaries: Sequence[str],
    overall_risk_level: Optional[str],
    overall_risk_score: Optional[float],
    selected_decision_action: Optional[str],
    reviewer_decisions: Sequence[ReviewerMemoryDecision] = (),
    access_context: Optional[MemoryAccessContext] = None,
) -> PropertyMemoryRecord:
    ctx = access_context or MemoryAccessContext(
        actor_id=job_id,
        actor_role="ai_orchestrator",
        allowed_property_reference=property_reference,
    )
    rec = PropertyMemoryRecord(
        property_reference=property_reference,
        verification_id=verification_id,
        job_id=job_id,
        scenario=scenario,
        evaluation_date=evaluation_date.isoformat(),
        recorded_at=datetime.now(timezone.utc).isoformat(),
        document_ids=list(document_ids),
        document_types=list(document_types),
        finding_summaries=list(finding_summaries),
        overall_risk_level=overall_risk_level,
        overall_risk_score=overall_risk_score,
        selected_decision_action=selected_decision_action,
        reviewer_decisions=list(reviewer_decisions),
    )
    return store.save_record(rec, access_context=ctx)


__all__ = [
    "InMemoryPropertyMemoryStore",
    "record_verification_outcome_to_memory",
    "retrieve_property_memory",
]
