"""LangGraph checkpointing, job isolation, and duplicate-job protection."""

from __future__ import annotations

from threading import RLock
from typing import Any, Mapping

from langgraph.checkpoint.memory import InMemorySaver


class DuplicateJobError(Exception):
    """Raised when an active or already-registered duplicate job_id conflicts cleanly."""


class JobRegistry:
    """Thread-safe active/completed job tracker preventing accidental duplicate job execution."""

    def __init__(self) -> None:
        self._lock = RLock()
        self._jobs: dict[str, str] = {}  # job_id -> thread_id

    def register_job(self, *, job_id: str, thread_id: str) -> None:
        with self._lock:
            existing_thread = self._jobs.get(job_id)
            if existing_thread is not None and existing_thread != thread_id:
                raise DuplicateJobError(
                    f"Duplicate job_id '{job_id}' already bound to thread '{existing_thread}'."
                )
            if existing_thread == thread_id:
                raise DuplicateJobError(
                    f"Duplicate job_id '{job_id}' has already been submitted on thread '{thread_id}'."
                )
            self._jobs[job_id] = thread_id

    def is_registered(self, job_id: str) -> bool:
        with self._lock:
            return job_id in self._jobs


def create_workflow_checkpointer() -> InMemorySaver:
    """Return a LangGraph checkpointer for development and testing.

    Production Requirement:
        Replace `InMemorySaver` with a durable encrypted PostgreSQL or MySQL-backed
        LangGraph checkpointer (e.g., `PostgresSaver`) with periodic TTL cleanup and
        zero raw binary payload storage.
    """
    return InMemorySaver()


def build_thread_config(
    *,
    thread_id: str,
    job_id: str,
    runtime_services: Optional[Any] = None,
) -> dict[str, Any]:
    configurable: dict[str, Any] = {
        "thread_id": thread_id,
        "job_id": job_id,
    }
    if runtime_services is not None:
        configurable["services"] = runtime_services
    return {"configurable": configurable}


def _scan_for_binary(obj: Any, path: str = "root") -> None:
    if isinstance(obj, (bytes, bytearray)):
        raise AssertionError(f"Raw binary payload leaked into persistent graph state at '{path}'.")
    if isinstance(obj, Mapping):
        for k, v in obj.items():
            if k in ("file_bytes", "raw_bytes") and v is not None:
                raise AssertionError(f"Restricted byte field '{k}' present in state at '{path}'.")
            _scan_for_binary(v, f"{path}.{k}")
    elif isinstance(obj, list):
        for idx, elem in enumerate(obj):
            _scan_for_binary(elem, f"{path}[{idx}]")


def assert_checkpoint_contains_no_raw_bytes(state_values: Mapping[str, Any]) -> None:
    """Verify strictly that checkpointed graph state carries zero raw binary document payloads."""
    _scan_for_binary(state_values)
