"""Thread-safe shared in-memory state container for PropVerse AI technician operations.

NOTE (In-Memory Persistence Limitation):
All data in this module resides strictly in Python process memory:
- Data is lost when the application restarts.
- Multiple application processes/instances do not share memory.
- Intended for single-process prototyping and testing only, NOT distributed production use.
"""

from threading import RLock
from typing import Any, Optional


class InMemoryOperationsState:
    """Centralized thread-safe in-memory state shared across directory, offers, and dispatch."""

    def __init__(self) -> None:
        self.lock = RLock()
        self.technicians: dict[str, Any] = {}
        self.offers: dict[str, Any] = {}
        self.job_offer_order: dict[str, list[str]] = {}
        self.assignments: dict[str, Any] = {}
        self.assignment_history: dict[str, list[Any]] = {}
        self.repair_jobs: dict[str, Any] = {}
        self.notifications: list[Any] = []
        self._offer_seq: int = 0
        self._assignment_seq: int = 0
        self._notification_seq: int = 0

    def next_offer_id(self, job_id: str) -> str:
        with self.lock:
            self._offer_seq += 1
            return f"OFR-{job_id}-{self._offer_seq:04d}"

    def next_assignment_id(self, job_id: str) -> str:
        with self.lock:
            self._assignment_seq += 1
            return f"ASN-{job_id}-{self._assignment_seq:04d}"

    def next_notification_id(self) -> str:
        with self.lock:
            self._notification_seq += 1
            return f"NTF-{self._notification_seq:04d}"

    def reset(self) -> None:
        """Clear all in-memory records cleanly (for test isolation)."""
        with self.lock:
            self.technicians.clear()
            self.offers.clear()
            self.job_offer_order.clear()
            self.assignments.clear()
            self.assignment_history.clear()
            self.repair_jobs.clear()
            self.notifications.clear()
            self._offer_seq = 0
            self._assignment_seq = 0
            self._notification_seq = 0


_SHARED_STORE: Optional[InMemoryOperationsState] = None
_STORE_INIT_LOCK = RLock()


def get_shared_operations_store() -> InMemoryOperationsState:
    """Return the process-wide shared InMemoryOperationsState singleton."""
    global _SHARED_STORE
    with _STORE_INIT_LOCK:
        if _SHARED_STORE is None:
            _SHARED_STORE = InMemoryOperationsState()
        return _SHARED_STORE


def reset_in_memory_operations_state() -> None:
    """Reset the shared in-memory operations store to an empty state."""
    get_shared_operations_store().reset()
