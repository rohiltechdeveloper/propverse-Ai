"""Property-isolated historical memory retrieval with provenance and freshness checks."""

from __future__ import annotations

from datetime import date, datetime
from typing import Optional

from memory.memory_schema import (
    MemoryAccessContext,
    PropertyHistoricalContext,
    ReviewerMemoryDecision,
)
from memory.memory_storage import PropertyMemoryStorageProtocol


def _is_record_stale(recorded_at_iso: str, evaluation_date: Optional[date], stale_days: int) -> bool:
    if evaluation_date is None:
        return False
    try:
        dt = datetime.fromisoformat(recorded_at_iso.replace("Z", "+00:00")).date()
        return (evaluation_date - dt).days > stale_days
    except Exception:
        return True


def retrieve_property_memory(
    *,
    store: PropertyMemoryStorageProtocol,
    property_reference: str,
    access_context: MemoryAccessContext,
    evaluation_date: Optional[date] = None,
    stale_threshold_days: int = 180,
) -> PropertyHistoricalContext:
    """Retrieve historical context strictly isolated to `property_reference`."""
    records = store.get_records(property_reference, access_context=access_context)

    prev_verifs = [r.verification_id for r in records]
    prev_docs: list[str] = []
    prev_findings: list[str] = []
    prev_risks: list[str] = []
    prev_reviews: list[ReviewerMemoryDecision] = []
    has_stale = False

    for r in records:
        prev_docs.extend(r.document_ids)
        prev_findings.extend(r.finding_summaries)
        if r.overall_risk_level:
            prev_risks.append(f"{r.verification_id}:{r.overall_risk_level}")
        prev_reviews.extend(r.reviewer_decisions)
        if _is_record_stale(r.recorded_at, evaluation_date, stale_threshold_days):
            has_stale = True

    latest_ts = records[-1].recorded_at if records else None
    return PropertyHistoricalContext(
        property_reference=property_reference,
        record_count=len(records),
        previous_verification_ids=list(dict.fromkeys(prev_verifs)),
        previous_document_references=list(dict.fromkeys(prev_docs)),
        previous_finding_summaries=prev_findings[-50:],
        previous_risk_levels=prev_risks,
        reviewer_decisions=prev_reviews,
        records=records,
        latest_recorded_at=latest_ts,
        has_stale_history=has_stale,
        stale_threshold_days=stale_threshold_days,
        storage_backend=getattr(store, "backend_name", "in_memory_dev_adapter"),
    )
