"""Thread-safe isolated property memory storage adapter."""

from __future__ import annotations

from threading import RLock
from typing import Protocol

from agents.document_verification.completeness_agent import _safe_redact
from memory.memory_schema import (
    MemoryAccessContext,
    PropertyIsolationViolationError,
    PropertyMemoryAccessError,
    PropertyMemoryRecord,
    PropertyMemoryStorageError,
)


def _norm_prop_key(prop_ref: str) -> str:
    return prop_ref.strip().upper()


class PropertyMemoryStorageProtocol(Protocol):
    """Storage abstraction enabling drop-in SQLAlchemy/Redis persistence in production."""

    backend_name: str

    def save_record(
        self,
        record: PropertyMemoryRecord,
        *,
        access_context: MemoryAccessContext,
    ) -> PropertyMemoryRecord:
        ...

    def get_records(
        self,
        property_reference: str,
        *,
        access_context: MemoryAccessContext,
    ) -> list[PropertyMemoryRecord]:
        ...


class InMemoryPropertyMemoryStore:
    """Thread-safe development storage adapter enforcing strict property_reference isolation."""

    backend_name: str = "in_memory_dev_adapter"

    def __init__(self) -> None:
        self._lock = RLock()
        self._records_by_property: dict[str, list[PropertyMemoryRecord]] = {}

    def _assert_access(self, property_reference: str, ctx: MemoryAccessContext) -> str:
        if not property_reference or not property_reference.strip():
            raise PropertyMemoryAccessError("property_reference is required for isolated memory access.")
        target_key = _norm_prop_key(property_reference)
        if ctx.allowed_property_reference is not None:
            allowed_key = _norm_prop_key(ctx.allowed_property_reference)
            if target_key != allowed_key:
                raise PropertyIsolationViolationError(
                    "Cross-property memory access denied: property_reference does not match allowed scope."
                )
        return target_key

    def save_record(
        self,
        record: PropertyMemoryRecord,
        *,
        access_context: MemoryAccessContext,
    ) -> PropertyMemoryRecord:
        target_key = self._assert_access(record.property_reference, access_context)
        sanitized_findings = [_safe_redact(s) for s in record.finding_summaries]
        sanitized_reviews = [
            rev.model_copy(update={"notes": _safe_redact(rev.notes)})
            for rev in record.reviewer_decisions
        ]
        safe_record = record.model_copy(
            update={
                "finding_summaries": sanitized_findings,
                "reviewer_decisions": sanitized_reviews,
                "ai_findings_human_verified": False,
            }
        )
        try:
            with self._lock:
                bucket = self._records_by_property.setdefault(target_key, [])
                # Idempotent replacement if exact verification_id+job_id updated on resume
                bucket[:] = [
                    existing
                    for existing in bucket
                    if not (
                        existing.verification_id == safe_record.verification_id
                        and existing.job_id == safe_record.job_id
                    )
                ]
                bucket.append(safe_record)
        except Exception as exc:
            raise PropertyMemoryStorageError("Failed to store property memory record.") from exc
        return safe_record

    def get_records(
        self,
        property_reference: str,
        *,
        access_context: MemoryAccessContext,
    ) -> list[PropertyMemoryRecord]:
        target_key = self._assert_access(property_reference, access_context)
        with self._lock:
            return [rec.model_copy(deep=True) for rec in self._records_by_property.get(target_key, [])]
