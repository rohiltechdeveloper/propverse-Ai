"""In-memory Technician Job Offer, Automatic Reassignment, and Dispatch services.

NOTE: All offers, assignments, assignment history, and job copies are stored strictly
in single-process Python memory (InMemoryOperationsState) with no database persistence.
"""

from __future__ import annotations

from datetime import datetime, timezone
from typing import TYPE_CHECKING, Any, Literal, Optional

from pydantic import BaseModel, ConfigDict, Field

from services.in_memory_store import (
    InMemoryOperationsState,
    get_shared_operations_store,
)
from services.notification_service import NotificationDeliveryRecord, NotificationService
from services.technician_directory import (
    AvailabilityService,
    TechnicianAvailabilityError,
    TechnicianDirectoryService,
)

if TYPE_CHECKING:
    from workflows.repair_job_workflow import RepairJob


def _get_repair_job_tools() -> tuple[type[Any], frozenset[str], Any]:
    """Lazy import of RepairJob workflow symbols to keep services free of import cycles."""
    from workflows.repair_job_workflow import (
        TERMINAL_STATUSES,
        RepairJob,
        transition_repair_job,
    )

    return RepairJob, TERMINAL_STATUSES, transition_repair_job

OfferStatus = Literal["offered", "accepted", "declined", "timed_out", "cancelled"]
DispatchStatus = Literal[
    "pending_acceptance",
    "assigned_confirmed",
    "dispatch_failed",
    "reassigned",
    "cancelled",
    "completed",
    "no_technician_available",
]


def _utc_iso_now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _is_expired(expires_at: Optional[str], now: Optional[str]) -> bool:
    if not expires_at:
        return False
    try:
        exp_dt = datetime.fromisoformat(expires_at)
        now_dt = (
            datetime.fromisoformat(now)
            if now
            else datetime.now(timezone.utc)
        )
        if exp_dt.tzinfo is None:
            exp_dt = exp_dt.replace(tzinfo=timezone.utc)
        if now_dt.tzinfo is None:
            now_dt = now_dt.replace(tzinfo=timezone.utc)
        return now_dt >= exp_dt
    except ValueError:
        return False


class TechnicianDispatchError(Exception):
    """Base error for technician offer, reassignment, and dispatch workflows."""


class OfferValidationError(TechnicianDispatchError, ValueError):
    """Raised when an offer input, recipient, or repair job prerequisite is invalid."""


class OfferStateError(TechnicianDispatchError, ValueError):
    """Raised when an offer action is invalid for its current status or expiration."""


class DispatchExecutionError(TechnicianDispatchError, ValueError):
    """Raised when dispatch confirmation, failure handling, or release cannot proceed."""


class TechnicianJobOffer(BaseModel):
    """In-memory offer sent to a single recommended technician for a RepairJob."""

    model_config = ConfigDict(str_strip_whitespace=True)

    offer_id: str = Field(..., min_length=1)
    job_id: str = Field(..., min_length=1)
    complaint_id: str = Field(..., min_length=1)
    property_id: str = Field(..., min_length=1)
    technician_id: str = Field(..., min_length=1)
    status: OfferStatus
    tier: str = Field(..., min_length=1)
    offered_at: str = Field(..., min_length=1)
    expires_at: Optional[str] = None
    responded_at: Optional[str] = None
    response_note: Optional[str] = None
    notification_id: Optional[str] = None
    in_memory_only: Literal[True] = True


class DispatchAssignment(BaseModel):
    """In-memory assignment record produced only after technician acceptance."""

    model_config = ConfigDict(str_strip_whitespace=True)

    assignment_id: str = Field(..., min_length=1)
    job_id: str = Field(..., min_length=1)
    complaint_id: str = Field(..., min_length=1)
    property_id: str = Field(..., min_length=1)
    technician_id: Optional[str] = None
    offer_id: Optional[str] = None
    status: DispatchStatus
    dispatched_at: Optional[str] = None
    completed_at: Optional[str] = None
    cancelled_at: Optional[str] = None
    failure_reason: Optional[str] = None
    notification_id: Optional[str] = None
    in_memory_only: Literal[True] = True


class ReassignmentResult(BaseModel):
    """Outcome of automatic reassignment over RepairJob.recommended_technicians."""

    model_config = ConfigDict(str_strip_whitespace=True)

    job_id: str = Field(..., min_length=1)
    previous_offer_id: Optional[str] = None
    previous_offer_status: Optional[OfferStatus] = None
    new_offer: Optional[TechnicianJobOffer] = None
    exhausted: bool
    status: Literal["offer_sent", "no_technician_available"]
    attempted_technician_ids: list[str] = Field(default_factory=list)
    reason: str = Field(..., min_length=1)


class TechnicianDispatchService:
    """In-memory coordinator for technician offers, reassignment, dispatch, and release."""

    def __init__(
        self,
        *,
        store: Optional[InMemoryOperationsState] = None,
        directory: Optional[TechnicianDirectoryService] = None,
        availability: Optional[AvailabilityService] = None,
        notifications: Optional[NotificationService] = None,
    ) -> None:
        self._store = store if store is not None else get_shared_operations_store()
        self._directory = directory if directory is not None else TechnicianDirectoryService(store=self._store)
        self._availability = (
            availability if availability is not None else AvailabilityService(store=self._store)
        )
        self._notifications = (
            notifications if notifications is not None else NotificationService(store=self._store)
        )

    def _get_offer_locked(self, offer_id: str) -> TechnicianJobOffer:
        key = offer_id.strip() if isinstance(offer_id, str) else ""
        offer = self._store.offers.get(key)
        if offer is None:
            raise OfferValidationError(f"Job offer '{offer_id}' was not found.")
        return offer

    def get_offer(self, offer_id: str) -> TechnicianJobOffer:
        with self._store.lock:
            return self._get_offer_locked(offer_id).model_copy(deep=True)

    def list_job_offers(self, job_id: str) -> list[TechnicianJobOffer]:
        with self._store.lock:
            ids = list(self._store.job_offer_order.get(job_id, []))
            return [self._store.offers[oid].model_copy(deep=True) for oid in ids]

    def get_job(self, job_id: str) -> RepairJob:
        with self._store.lock:
            job = self._store.repair_jobs.get(job_id)
            if job is None:
                raise DispatchExecutionError(f"RepairJob '{job_id}' is not registered in memory.")
            return job.model_copy(deep=True)

    def get_assignment(self, job_id: str) -> Optional[DispatchAssignment]:
        with self._store.lock:
            item = self._store.assignments.get(job_id)
            return item.model_copy(deep=True) if item is not None else None

    def get_assignment_history(self, job_id: str) -> list[DispatchAssignment]:
        with self._store.lock:
            return [a.model_copy(deep=True) for a in self._store.assignment_history.get(job_id, [])]

    def _record_assignment_locked(self, assignment: DispatchAssignment) -> None:
        self._store.assignments[assignment.job_id] = assignment
        self._store.assignment_history.setdefault(assignment.job_id, []).append(assignment)

    def send_job_offer(
        self,
        job: RepairJob,
        technician_id: str,
        *,
        expires_at: Optional[str] = None,
        now: Optional[str] = None,
    ) -> TechnicianJobOffer:
        """Create and send a job offer to a technician for an owner-approved RepairJob."""
        repair_job_cls, terminal_statuses, _ = _get_repair_job_tools()
        if not isinstance(job, repair_job_cls):
            raise OfferValidationError("job must be a RepairJob instance.")
        if not isinstance(technician_id, str) or not technician_id.strip():
            raise OfferValidationError("technician_id must be a non-empty string.")
        if job.approval_status != "approval_granted":
            raise OfferValidationError(
                f"Cannot send offer for job '{job.job_id}': approval_status is "
                f"'{job.approval_status}', expected 'approval_granted'."
            )
        if job.status in terminal_statuses:
            raise OfferStateError(
                f"Cannot send offer for job '{job.job_id}' in terminal status '{job.status}'."
            )

        clean_tech = technician_id.strip()
        timestamp = now or _utc_iso_now()

        with self._store.lock:
            stored_job = self._store.repair_jobs.get(job.job_id)
            current_job = stored_job if stored_job is not None else job

            prior_ids = list(self._store.job_offer_order.get(current_job.job_id, []))
            for oid in prior_ids:
                existing = self._store.offers[oid]
                if existing.status in ("offered", "accepted"):
                    raise OfferStateError(
                        f"Job '{current_job.job_id}' already has an active offer "
                        f"'{existing.offer_id}' with status '{existing.status}'."
                    )
                if existing.technician_id == clean_tech:
                    raise OfferStateError(
                        f"Technician '{clean_tech}' was already offered job '{current_job.job_id}'."
                    )

            profile = self._directory.get_technician(clean_tech)
            if not self._availability.can_accept_job(clean_tech):
                raise TechnicianAvailabilityError(
                    f"Technician '{clean_tech}' is not eligible to receive offers "
                    f"(active={profile.active}, availability={profile.availability}, "
                    f"active_job_id={profile.active_job_id})."
                )

            offer_id = self._store.next_offer_id(current_job.job_id)
            notif = self._notifications.notify(
                recipient_id=clean_tech,
                subject=f"[{current_job.tier}] Maintenance Offer {current_job.job_id}",
                message=(
                    f"New repair job offer {offer_id} for property {current_job.property_id} "
                    f"({current_job.issue_type}, skill={current_job.required_skill})."
                ),
                metadata={
                    "job_id": current_job.job_id,
                    "offer_id": offer_id,
                    "complaint_id": current_job.complaint_id,
                    "property_id": current_job.property_id,
                    "tier": current_job.tier,
                },
                timestamp=timestamp,
            )

            offer = TechnicianJobOffer(
                offer_id=offer_id,
                job_id=current_job.job_id,
                complaint_id=current_job.complaint_id,
                property_id=current_job.property_id,
                technician_id=clean_tech,
                status="offered",
                tier=current_job.tier,
                offered_at=timestamp,
                expires_at=expires_at,
                notification_id=notif.notification_id,
            )
            self._store.offers[offer_id] = offer
            self._store.job_offer_order.setdefault(current_job.job_id, []).append(offer_id)

            updated_job = current_job.model_copy(
                update={
                    "assignment_status": "offer_pending",
                    "notification_dispatched": current_job.notification_dispatched or (notif.status == "sent"),
                }
            )
            self._store.repair_jobs[current_job.job_id] = updated_job
            return offer.model_copy(deep=True)

    def accept_job_offer(
        self,
        offer_id: str,
        technician_id: str,
        *,
        now: Optional[str] = None,
    ) -> TechnicianJobOffer:
        """Accept an active offer, verifying recipient, expiry, and atomic availability booking."""
        if not isinstance(technician_id, str) or not technician_id.strip():
            raise OfferValidationError("technician_id must be a non-empty string.")
        clean_tech = technician_id.strip()
        timestamp = now or _utc_iso_now()

        with self._store.lock:
            offer = self._get_offer_locked(offer_id)
            if offer.technician_id != clean_tech:
                raise OfferValidationError(
                    f"Offer '{offer.offer_id}' belongs to technician '{offer.technician_id}', "
                    f"not '{clean_tech}'."
                )
            if offer.status == "accepted":
                raise OfferStateError(f"Offer '{offer.offer_id}' has already been accepted.")
            if offer.status in ("declined", "cancelled", "timed_out"):
                raise OfferStateError(
                    f"Cannot accept offer '{offer.offer_id}' with status '{offer.status}'."
                )
            if _is_expired(offer.expires_at, now):
                expired_offer = offer.model_copy(
                    update={
                        "status": "timed_out",
                        "responded_at": timestamp,
                        "response_note": "Offer expired prior to acceptance.",
                    }
                )
                self._store.offers[offer.offer_id] = expired_offer
                raise OfferStateError(f"Offer '{offer.offer_id}' has expired.")

            self._availability.reserve_for_job(clean_tech, offer.job_id)

            accepted = offer.model_copy(
                update={
                    "status": "accepted",
                    "responded_at": timestamp,
                }
            )
            self._store.offers[offer.offer_id] = accepted

            current_job = self._store.repair_jobs.get(offer.job_id)
            if current_job is not None:
                self._store.repair_jobs[offer.job_id] = current_job.model_copy(
                    update={"referenced_technician_id": clean_tech}
                )
            return accepted.model_copy(deep=True)

    def reject_job_offer(
        self,
        offer_id: str,
        technician_id: str,
        *,
        reason: Optional[str] = None,
        now: Optional[str] = None,
        auto_reassign: bool = True,
        expires_at: Optional[str] = None,
    ) -> tuple[TechnicianJobOffer, Optional[ReassignmentResult]]:
        """Reject an active offer and optionally trigger automatic reassignment."""
        if not isinstance(technician_id, str) or not technician_id.strip():
            raise OfferValidationError("technician_id must be a non-empty string.")
        clean_tech = technician_id.strip()
        timestamp = now or _utc_iso_now()

        with self._store.lock:
            offer = self._get_offer_locked(offer_id)
            if offer.technician_id != clean_tech:
                raise OfferValidationError(
                    f"Offer '{offer.offer_id}' belongs to technician '{offer.technician_id}', "
                    f"not '{clean_tech}'."
                )
            if offer.status != "offered":
                raise OfferStateError(
                    f"Cannot reject offer '{offer.offer_id}' with status '{offer.status}'."
                )

            declined = offer.model_copy(
                update={
                    "status": "declined",
                    "responded_at": timestamp,
                    "response_note": reason.strip() if isinstance(reason, str) and reason.strip() else "Declined by technician.",
                }
            )
            self._store.offers[offer.offer_id] = declined

            reassignment: Optional[ReassignmentResult] = None
            if auto_reassign:
                reassignment = self.reassign_job(
                    offer.job_id,
                    previous_offer_id=offer.offer_id,
                    previous_offer_status="declined",
                    reason=declined.response_note or "Technician declined offer.",
                    expires_at=expires_at,
                    now=timestamp,
                )
            return declined.model_copy(deep=True), reassignment

    def expire_job_offer(
        self,
        offer_id: str,
        *,
        now: Optional[str] = None,
        auto_reassign: bool = True,
        expires_at: Optional[str] = None,
    ) -> tuple[TechnicianJobOffer, Optional[ReassignmentResult]]:
        """Mark an active offer as timed_out and optionally trigger automatic reassignment."""
        timestamp = now or _utc_iso_now()
        with self._store.lock:
            offer = self._get_offer_locked(offer_id)
            if offer.status != "offered":
                raise OfferStateError(
                    f"Cannot expire offer '{offer.offer_id}' with status '{offer.status}'."
                )

            timed_out = offer.model_copy(
                update={
                    "status": "timed_out",
                    "responded_at": timestamp,
                    "response_note": "Offer timed out awaiting technician response.",
                }
            )
            self._store.offers[offer.offer_id] = timed_out

            reassignment: Optional[ReassignmentResult] = None
            if auto_reassign:
                reassignment = self.reassign_job(
                    offer.job_id,
                    previous_offer_id=offer.offer_id,
                    previous_offer_status="timed_out",
                    reason="Previous offer expired.",
                    expires_at=expires_at,
                    now=timestamp,
                )
            return timed_out.model_copy(deep=True), reassignment

    def cancel_job_offer(
        self,
        offer_id: str,
        *,
        reason: Optional[str] = None,
        now: Optional[str] = None,
    ) -> TechnicianJobOffer:
        """Cancel an open job offer without auto-reassignment."""
        timestamp = now or _utc_iso_now()
        with self._store.lock:
            offer = self._get_offer_locked(offer_id)
            if offer.status != "offered":
                raise OfferStateError(
                    f"Cannot cancel offer '{offer.offer_id}' with status '{offer.status}'."
                )
            cancelled = offer.model_copy(
                update={
                    "status": "cancelled",
                    "responded_at": timestamp,
                    "response_note": reason.strip() if isinstance(reason, str) and reason.strip() else "Offer cancelled.",
                }
            )
            self._store.offers[offer.offer_id] = cancelled
            return cancelled.model_copy(deep=True)

    def reassign_job(
        self,
        job_id: str,
        *,
        previous_offer_id: Optional[str] = None,
        previous_offer_status: Optional[OfferStatus] = None,
        reason: str = "Automatic reassignment requested.",
        expires_at: Optional[str] = None,
        now: Optional[str] = None,
    ) -> ReassignmentResult:
        """Offer the job to the next eligible un-attempted candidate in recommended_technicians."""
        timestamp = now or _utc_iso_now()
        with self._store.lock:
            job = self._store.repair_jobs.get(job_id)
            if job is None:
                raise DispatchExecutionError(f"RepairJob '{job_id}' is not registered in memory.")

            prior_ids = list(self._store.job_offer_order.get(job_id, []))
            attempted_ids: list[str] = []
            attempted_set: set[str] = set()
            for oid in prior_ids:
                o = self._store.offers[oid]
                if o.technician_id not in attempted_set:
                    attempted_set.add(o.technician_id)
                    attempted_ids.append(o.technician_id)

            # Handle any open 'offered' item whose technician became unavailable before accepting.
            for oid in prior_ids:
                o = self._store.offers[oid]
                if o.status == "offered" and not self._availability.can_accept_job(o.technician_id):
                    cancelled = o.model_copy(
                        update={
                            "status": "cancelled",
                            "responded_at": timestamp,
                            "response_note": "Technician became unavailable before accepting.",
                        }
                    )
                    self._store.offers[oid] = cancelled
                    previous_offer_id = previous_offer_id or oid
                    previous_offer_status = previous_offer_status or "cancelled"

            for candidate in job.recommended_technicians:
                if candidate.technician_id in attempted_set:
                    continue
                if not self._availability.can_accept_job(candidate.technician_id):
                    continue

                new_offer = self.send_job_offer(
                    job,
                    candidate.technician_id,
                    expires_at=expires_at,
                    now=timestamp,
                )
                return ReassignmentResult(
                    job_id=job_id,
                    previous_offer_id=previous_offer_id,
                    previous_offer_status=previous_offer_status,
                    new_offer=new_offer,
                    exhausted=False,
                    status="offer_sent",
                    attempted_technician_ids=[*attempted_ids, candidate.technician_id],
                    reason=reason,
                )

            exhausted_assignment = DispatchAssignment(
                assignment_id=self._store.next_assignment_id(job_id),
                job_id=job.job_id,
                complaint_id=job.complaint_id,
                property_id=job.property_id,
                technician_id=None,
                offer_id=previous_offer_id,
                status="no_technician_available",
                failure_reason="All recommended technicians were unavailable or declined/timed out.",
            )
            self._record_assignment_locked(exhausted_assignment)
            self._store.repair_jobs[job_id] = job.model_copy(
                update={
                    "referenced_technician_id": None,
                    "assignment_status": "no_technician_available",
                    "technician_dispatched": False,
                }
            )
            return ReassignmentResult(
                job_id=job_id,
                previous_offer_id=previous_offer_id,
                previous_offer_status=previous_offer_status,
                new_offer=None,
                exhausted=True,
                status="no_technician_available",
                attempted_technician_ids=attempted_ids,
                reason=reason,
            )

    def confirm_dispatch(
        self,
        job: RepairJob,
        offer_id: str,
        *,
        transition_to_scheduled: bool = True,
        now: Optional[str] = None,
    ) -> tuple[RepairJob, DispatchAssignment]:
        """Confirm dispatch ONLY after an offer has been accepted by the technician."""
        repair_job_cls, _, transition_fn = _get_repair_job_tools()
        if not isinstance(job, repair_job_cls):
            raise DispatchExecutionError("job must be a RepairJob instance.")
        timestamp = now or _utc_iso_now()

        with self._store.lock:
            current_job = self._store.repair_jobs.get(job.job_id, job)
            offer = self._get_offer_locked(offer_id)
            if offer.job_id != current_job.job_id:
                raise DispatchExecutionError(
                    f"Offer '{offer.offer_id}' is for job '{offer.job_id}', not '{current_job.job_id}'."
                )
            if offer.status != "accepted":
                raise DispatchExecutionError(
                    f"Cannot confirm dispatch before technician acceptance: offer '{offer.offer_id}' "
                    f"status is '{offer.status}'."
                )

            profile = self._directory.get_technician(offer.technician_id)
            if profile.active_job_id != current_job.job_id or profile.availability != "busy":
                raise TechnicianAvailabilityError(
                    f"Technician '{offer.technician_id}' is not validly reserved for '{current_job.job_id}'."
                )

            updated_job = current_job
            if transition_to_scheduled and updated_job.status == "approved":
                updated_job = transition_fn(
                    updated_job,
                    "scheduled",
                    status_note=f"Confirmed dispatch for accepted offer '{offer.offer_id}' to '{offer.technician_id}'.",
                )

            notif = self._notifications.notify(
                recipient_id=offer.technician_id,
                subject=f"[{updated_job.tier}] Dispatch Confirmed {updated_job.job_id}",
                message=(
                    f"Dispatch confirmed for job {updated_job.job_id} at property "
                    f"{updated_job.property_id}."
                ),
                metadata={
                    "job_id": updated_job.job_id,
                    "offer_id": offer.offer_id,
                    "technician_id": offer.technician_id,
                },
                timestamp=timestamp,
            )

            assignment = DispatchAssignment(
                assignment_id=self._store.next_assignment_id(updated_job.job_id),
                job_id=updated_job.job_id,
                complaint_id=updated_job.complaint_id,
                property_id=updated_job.property_id,
                technician_id=offer.technician_id,
                offer_id=offer.offer_id,
                status="assigned_confirmed",
                dispatched_at=timestamp,
                notification_id=notif.notification_id,
            )
            self._record_assignment_locked(assignment)

            updated_job = updated_job.model_copy(
                update={
                    "referenced_technician_id": offer.technician_id,
                    "assignment_status": "assigned_confirmed",
                    "technician_dispatched": True,
                    "notification_dispatched": updated_job.notification_dispatched or (notif.status == "sent"),
                }
            )
            self._store.repair_jobs[updated_job.job_id] = updated_job
            return updated_job.model_copy(deep=True), assignment.model_copy(deep=True)

    def fail_dispatch(
        self,
        job_id: str,
        *,
        reason: str,
        auto_reassign: bool = True,
        mark_technician_unavailable: bool = False,
        now: Optional[str] = None,
    ) -> tuple[RepairJob, DispatchAssignment, Optional[ReassignmentResult]]:
        """Handle a dispatch failure, release technician reservation, and optionally reassign."""
        if not isinstance(reason, str) or not reason.strip():
            raise DispatchExecutionError("reason must be a non-empty string.")
        timestamp = now or _utc_iso_now()

        with self._store.lock:
            job = self._store.repair_jobs.get(job_id)
            if job is None:
                raise DispatchExecutionError(f"RepairJob '{job_id}' is not registered in memory.")

            current_assignment = self._store.assignments.get(job_id)
            booked_tech_id = (
                current_assignment.technician_id
                if current_assignment is not None and current_assignment.technician_id
                else job.referenced_technician_id
            )
            offer_id = current_assignment.offer_id if current_assignment is not None else None

            if offer_id and offer_id in self._store.offers:
                failed_offer = self._store.offers[offer_id]
                if failed_offer.status in ("offered", "accepted"):
                    self._store.offers[offer_id] = failed_offer.model_copy(
                        update={
                            "status": "cancelled",
                            "responded_at": timestamp,
                            "response_note": f"Cancelled after dispatch failure: {reason.strip()}",
                        }
                    )

            if booked_tech_id:
                restore = "unavailable" if mark_technician_unavailable else "available"
                try:
                    self._availability.release_from_job(
                        booked_tech_id, job_id, restore_status=restore
                    )
                except TechnicianAvailabilityError:
                    pass

            failed_assignment = DispatchAssignment(
                assignment_id=self._store.next_assignment_id(job_id),
                job_id=job.job_id,
                complaint_id=job.complaint_id,
                property_id=job.property_id,
                technician_id=booked_tech_id,
                offer_id=offer_id,
                status="dispatch_failed",
                failure_reason=reason.strip(),
            )
            self._record_assignment_locked(failed_assignment)

            updated_job = job.model_copy(
                update={
                    "referenced_technician_id": None,
                    "assignment_status": "dispatch_failed",
                    "technician_dispatched": False,
                }
            )
            self._store.repair_jobs[job_id] = updated_job

            reassignment: Optional[ReassignmentResult] = None
            if auto_reassign:
                reassignment = self.reassign_job(
                    job_id,
                    previous_offer_id=offer_id,
                    reason=f"Dispatch failure: {reason.strip()}",
                    now=timestamp,
                )
            return (
                self._store.repair_jobs[job_id].model_copy(deep=True),
                failed_assignment.model_copy(deep=True),
                reassignment,
            )

    def complete_job(
        self,
        job_id: str,
        *,
        job: Optional[RepairJob] = None,
        now: Optional[str] = None,
    ) -> tuple[RepairJob, Optional[DispatchAssignment]]:
        """Mark job completed (if not already completed) and release technician availability."""
        timestamp = now or _utc_iso_now()
        with self._store.lock:
            current_job = self._store.repair_jobs.get(job_id, job)
            if current_job is None:
                raise DispatchExecutionError(f"RepairJob '{job_id}' is not registered in memory.")

            updated_job = current_job
            if updated_job.status != "completed":
                _, _, transition_fn = _get_repair_job_tools()
                updated_job = transition_fn(
                    updated_job,
                    "completed",
                    status_note="Repair completed and technician availability released.",
                )

            current_assignment = self._store.assignments.get(job_id)
            tech_id = (
                current_assignment.technician_id
                if current_assignment is not None and current_assignment.technician_id
                else updated_job.referenced_technician_id
            )
            if tech_id:
                try:
                    self._availability.release_from_job(
                        tech_id, job_id, restore_status="available"
                    )
                except TechnicianAvailabilityError:
                    pass

            completed_assignment: Optional[DispatchAssignment] = None
            if current_assignment is not None:
                completed_assignment = DispatchAssignment(
                    assignment_id=self._store.next_assignment_id(job_id),
                    job_id=updated_job.job_id,
                    complaint_id=updated_job.complaint_id,
                    property_id=updated_job.property_id,
                    technician_id=tech_id,
                    offer_id=current_assignment.offer_id,
                    status="completed",
                    dispatched_at=current_assignment.dispatched_at,
                    completed_at=timestamp,
                    notification_id=current_assignment.notification_id,
                )
                self._record_assignment_locked(completed_assignment)

            updated_job = updated_job.model_copy(update={"assignment_status": "completed"})
            self._store.repair_jobs[job_id] = updated_job
            return (
                updated_job.model_copy(deep=True),
                completed_assignment.model_copy(deep=True) if completed_assignment else None,
            )

    def cancel_job(
        self,
        job_id: str,
        *,
        job: Optional[RepairJob] = None,
        reason: Optional[str] = None,
        auto_reassign: bool = False,
        now: Optional[str] = None,
    ) -> tuple[RepairJob, Optional[DispatchAssignment], Optional[ReassignmentResult]]:
        """Cancel a job (or cancel current assignment) and release any booked technician."""
        timestamp = now or _utc_iso_now()
        with self._store.lock:
            current_job = self._store.repair_jobs.get(job_id, job)
            if current_job is None:
                raise DispatchExecutionError(f"RepairJob '{job_id}' is not registered in memory.")

            # Cancel any open or currently accepted offer for this job
            for oid in self._store.job_offer_order.get(job_id, []):
                offer = self._store.offers[oid]
                if offer.status in ("offered", "accepted"):
                    self._store.offers[oid] = offer.model_copy(
                        update={
                            "status": "cancelled",
                            "responded_at": timestamp,
                            "response_note": reason or "Job cancelled.",
                        }
                    )

            current_assignment = self._store.assignments.get(job_id)
            tech_id = (
                current_assignment.technician_id
                if current_assignment is not None and current_assignment.technician_id
                else current_job.referenced_technician_id
            )
            if tech_id:
                try:
                    self._availability.release_from_job(
                        tech_id, job_id, restore_status="available"
                    )
                except TechnicianAvailabilityError:
                    pass

            if auto_reassign:
                cancelled_assignment = DispatchAssignment(
                    assignment_id=self._store.next_assignment_id(job_id),
                    job_id=current_job.job_id,
                    complaint_id=current_job.complaint_id,
                    property_id=current_job.property_id,
                    technician_id=tech_id,
                    offer_id=current_assignment.offer_id if current_assignment else None,
                    status="reassigned",
                    cancelled_at=timestamp,
                    failure_reason=reason or "Assignment cancelled; initiating reassignment.",
                )
                self._record_assignment_locked(cancelled_assignment)
                self._store.repair_jobs[job_id] = current_job.model_copy(
                    update={
                        "referenced_technician_id": None,
                        "assignment_status": "unassigned",
                        "technician_dispatched": False,
                    }
                )
                reassignment = self.reassign_job(
                    job_id,
                    previous_offer_id=current_assignment.offer_id if current_assignment else None,
                    reason=reason or "Assignment cancelled.",
                    now=timestamp,
                )
                return (
                    self._store.repair_jobs[job_id].model_copy(deep=True),
                    cancelled_assignment.model_copy(deep=True),
                    reassignment,
                )

            updated_job = current_job
            if updated_job.status != "cancelled":
                _, _, transition_fn = _get_repair_job_tools()
                updated_job = transition_fn(
                    updated_job,
                    "cancelled",
                    status_note=reason or "Repair job cancelled and technician released.",
                )

            cancelled_assignment = DispatchAssignment(
                assignment_id=self._store.next_assignment_id(job_id),
                job_id=updated_job.job_id,
                complaint_id=updated_job.complaint_id,
                property_id=updated_job.property_id,
                technician_id=tech_id,
                offer_id=current_assignment.offer_id if current_assignment else None,
                status="cancelled",
                cancelled_at=timestamp,
                failure_reason=reason,
            )
            self._record_assignment_locked(cancelled_assignment)
            updated_job = updated_job.model_copy(
                update={
                    "assignment_status": "cancelled",
                    "technician_dispatched": False,
                }
            )
            self._store.repair_jobs[job_id] = updated_job
            return (
                updated_job.model_copy(deep=True),
                cancelled_assignment.model_copy(deep=True),
                None,
            )

    def register_job(self, job: RepairJob) -> RepairJob:
        """Register/store an in-memory RepairJob cleanly inside shared state."""
        repair_job_cls, _, _ = _get_repair_job_tools()
        if not isinstance(job, repair_job_cls):
            raise DispatchExecutionError("job must be a RepairJob instance.")
        with self._store.lock:
            self._store.repair_jobs[job.job_id] = job
            return job.model_copy(deep=True)
