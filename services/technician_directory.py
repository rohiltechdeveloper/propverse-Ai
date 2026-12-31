"""In-memory Technician Directory and Live Availability services for PropVerse AI.

NOTE: Both services read and mutate the same thread-safe InMemoryOperationsState store.
All state lives strictly in single-process Python memory without database persistence.
"""

from typing import Any, Literal, Optional, Sequence

from pydantic import BaseModel, ConfigDict, Field, field_validator

from agents.technician_agent import _matches_service_area, _normalize_candidate, _skill_matches
from schemas.technician_schema import AvailabilityStatus
from services.in_memory_store import (
    InMemoryOperationsState,
    get_shared_operations_store,
)


class TechnicianDirectoryError(Exception):
    """Base error for in-memory technician directory operations."""


class DuplicateTechnicianError(TechnicianDirectoryError, ValueError):
    """Raised when attempting to register a technician_id that already exists."""


class TechnicianNotFoundError(TechnicianDirectoryError, KeyError):
    """Raised when a requested technician_id is not found in the directory."""


class TechnicianAvailabilityError(TechnicianDirectoryError, ValueError):
    """Raised when an availability transition or reservation violates booking rules."""


class TechnicianProfile(BaseModel):
    """In-memory technician profile managed by directory and availability services."""

    model_config = ConfigDict(str_strip_whitespace=True)

    technician_id: str = Field(..., min_length=1)
    name: str = Field(..., min_length=1)
    skills: list[str] = Field(..., min_length=1)
    qualifications: list[str] = Field(default_factory=list)
    service_areas: list[str] = Field(default_factory=list)
    availability: AvailabilityStatus = "available"
    estimated_arrival_minutes: int = Field(..., ge=0)
    rating: float = Field(..., ge=0.0, le=5.0)
    active: bool = True
    active_job_id: Optional[str] = None
    in_memory_only: Literal[True] = True

    @field_validator("skills")
    @classmethod
    def _validate_skills(cls, values: list[str]) -> list[str]:
        cleaned = [item.strip() for item in values if item.strip()]
        if not cleaned or len(cleaned) != len(values):
            raise ValueError("skills must contain non-empty strings.")
        return cleaned

    @field_validator("qualifications", "service_areas")
    @classmethod
    def _validate_optional_lists(cls, values: list[str]) -> list[str]:
        cleaned = [item.strip() for item in values if item.strip()]
        if len(cleaned) != len(values):
            raise ValueError("list entries must be non-empty strings.")
        return cleaned

    def to_match_record(self) -> dict[str, Any]:
        """Convert to a record dict preserving qualifications and service_areas for match_technicians."""
        record: dict[str, Any] = {
            "technician_id": self.technician_id,
            "name": self.name,
            "skills": list(self.skills),
            "availability": self.availability,
            "estimated_arrival_minutes": self.estimated_arrival_minutes,
            "rating": self.rating,
        }
        if self.qualifications:
            record["qualifications"] = list(self.qualifications)
        if self.service_areas:
            record["service_areas"] = list(self.service_areas)
        return record


class TechnicianDirectoryService:
    """Thread-safe in-memory technician directory using shared operations state."""

    def __init__(self, *, store: Optional[InMemoryOperationsState] = None) -> None:
        self._store = store if store is not None else get_shared_operations_store()

    def register_technician(
        self,
        *,
        technician_id: str,
        name: str,
        skills: Sequence[str],
        estimated_arrival_minutes: int,
        rating: float,
        qualifications: Optional[Sequence[str]] = None,
        service_areas: Optional[Sequence[str]] = None,
        availability: AvailabilityStatus = "available",
        active: bool = True,
    ) -> TechnicianProfile:
        """Register a new technician profile, rejecting duplicate technician_id."""
        profile = TechnicianProfile(
            technician_id=technician_id,
            name=name,
            skills=list(skills),
            qualifications=list(qualifications or []),
            service_areas=list(service_areas or []),
            availability=availability,
            estimated_arrival_minutes=estimated_arrival_minutes,
            rating=rating,
            active=active,
        )
        with self._store.lock:
            if profile.technician_id in self._store.technicians:
                raise DuplicateTechnicianError(
                    f"Technician '{profile.technician_id}' is already registered."
                )
            self._store.technicians[profile.technician_id] = profile
            return profile.model_copy(deep=True)

    def get_technician(self, technician_id: str) -> TechnicianProfile:
        """Retrieve a technician profile by ID."""
        if not isinstance(technician_id, str) or not technician_id.strip():
            raise TechnicianNotFoundError("technician_id must be a non-empty string.")
        key = technician_id.strip()
        with self._store.lock:
            profile = self._store.technicians.get(key)
            if profile is None:
                raise TechnicianNotFoundError(f"Technician '{key}' not found.")
            return profile.model_copy(deep=True)

    def list_technicians(self, *, active_only: bool = False) -> list[TechnicianProfile]:
        """Return all registered technicians (optionally filtered to active=True)."""
        with self._store.lock:
            profiles = list(self._store.technicians.values())
            if active_only:
                profiles = [p for p in profiles if p.active]
            return [p.model_copy(deep=True) for p in profiles]

    def update_technician(
        self,
        technician_id: str,
        *,
        name: Optional[str] = None,
        skills: Optional[Sequence[str]] = None,
        qualifications: Optional[Sequence[str]] = None,
        service_areas: Optional[Sequence[str]] = None,
        availability: Optional[AvailabilityStatus] = None,
        estimated_arrival_minutes: Optional[int] = None,
        rating: Optional[float] = None,
        active: Optional[bool] = None,
    ) -> TechnicianProfile:
        """Update mutable fields of an existing technician profile."""
        key = technician_id.strip() if isinstance(technician_id, str) else ""
        with self._store.lock:
            current = self._store.technicians.get(key)
            if current is None:
                raise TechnicianNotFoundError(f"Technician '{key}' not found.")

            updates: dict[str, Any] = {}
            if name is not None:
                updates["name"] = name
            if skills is not None:
                updates["skills"] = list(skills)
            if qualifications is not None:
                updates["qualifications"] = list(qualifications)
            if service_areas is not None:
                updates["service_areas"] = list(service_areas)
            if availability is not None:
                if current.active_job_id is not None and availability != "busy":
                    raise TechnicianAvailabilityError(
                        f"Technician '{key}' is currently booked on job '{current.active_job_id}'; "
                        "release the job before changing availability."
                    )
                updates["availability"] = availability
            if estimated_arrival_minutes is not None:
                updates["estimated_arrival_minutes"] = estimated_arrival_minutes
            if rating is not None:
                updates["rating"] = rating
            if active is not None:
                if not active and current.active_job_id is not None:
                    raise TechnicianAvailabilityError(
                        f"Cannot deactivate technician '{key}' while assigned to '{current.active_job_id}'."
                    )
                updates["active"] = active
                if not active and availability is None:
                    updates["availability"] = "unavailable"

            updated = TechnicianProfile.model_validate(
                {**current.model_dump(), **updates}
            )
            self._store.technicians[key] = updated
            return updated.model_copy(deep=True)

    def deactivate_technician(self, technician_id: str) -> TechnicianProfile:
        """Soft-deactivate a technician and mark availability as unavailable."""
        return self.update_technician(
            technician_id,
            active=False,
            availability="unavailable",
        )

    def remove_technician(self, technician_id: str) -> None:
        """Remove a technician profile completely if not assigned to an active job."""
        key = technician_id.strip() if isinstance(technician_id, str) else ""
        with self._store.lock:
            current = self._store.technicians.get(key)
            if current is None:
                raise TechnicianNotFoundError(f"Technician '{key}' not found.")
            if current.active_job_id is not None:
                raise TechnicianAvailabilityError(
                    f"Cannot remove technician '{key}' while booked on job '{current.active_job_id}'."
                )
            del self._store.technicians[key]

    def search_by_skill(
        self,
        required_skill: str,
        *,
        active_only: bool = True,
    ) -> list[TechnicianProfile]:
        """Search technicians using existing _skill_matches logic from agents.technician_agent."""
        if not isinstance(required_skill, str) or not required_skill.strip():
            raise ValueError("required_skill must be a non-empty string.")
        profiles = self.list_technicians(active_only=active_only)
        return [p for p in profiles if _skill_matches(required_skill, p.skills)]

    def search_by_service_area(
        self,
        service_area: str,
        *,
        active_only: bool = True,
    ) -> list[TechnicianProfile]:
        """Search technicians serving the specified area using _matches_service_area."""
        if not isinstance(service_area, str) or not service_area.strip():
            raise ValueError("service_area must be a non-empty string.")
        profiles = self.list_technicians(active_only=active_only)
        matched: list[TechnicianProfile] = []
        for profile in profiles:
            if not profile.service_areas:
                continue
            cand = _normalize_candidate(profile.to_match_record())
            eligible, area_rank = _matches_service_area(cand, service_area)
            if eligible and area_rank == 0:
                matched.append(profile)
        return matched

    def get_matchable_records(self, *, active_only: bool = True) -> list[dict[str, Any]]:
        """Export current technician profiles as match_technicians-compatible dicts."""
        return [p.to_match_record() for p in self.list_technicians(active_only=active_only)]


class AvailabilityService:
    """Thread-safe live availability & double-booking lock service sharing store state."""

    def __init__(self, *, store: Optional[InMemoryOperationsState] = None) -> None:
        self._store = store if store is not None else get_shared_operations_store()

    def get_availability(self, technician_id: str) -> AvailabilityStatus:
        key = technician_id.strip() if isinstance(technician_id, str) else ""
        with self._store.lock:
            profile = self._store.technicians.get(key)
            if profile is None:
                raise TechnicianNotFoundError(f"Technician '{key}' not found.")
            return profile.availability

    def set_availability(
        self,
        technician_id: str,
        status: AvailabilityStatus,
    ) -> TechnicianProfile:
        """Update a technician's live availability unless currently booked on an active job."""
        key = technician_id.strip() if isinstance(technician_id, str) else ""
        with self._store.lock:
            current = self._store.technicians.get(key)
            if current is None:
                raise TechnicianNotFoundError(f"Technician '{key}' not found.")
            if current.active_job_id is not None and status != "busy":
                raise TechnicianAvailabilityError(
                    f"Technician '{key}' has active booking '{current.active_job_id}' and cannot "
                    f"transition to '{status}' before release."
                )
            updated = current.model_copy(update={"availability": status})
            self._store.technicians[key] = updated
            return updated.model_copy(deep=True)

    def can_accept_job(self, technician_id: str) -> bool:
        """Return True iff technician exists, is active, unbooked, and available/on_call."""
        key = technician_id.strip() if isinstance(technician_id, str) else ""
        with self._store.lock:
            profile = self._store.technicians.get(key)
            if profile is None or not profile.active:
                return False
            if profile.active_job_id is not None:
                return False
            return profile.availability in ("available", "on_call")

    def reserve_for_job(self, technician_id: str, job_id: str) -> TechnicianProfile:
        """Atomically book a technician for job_id, preventing double-booking."""
        key = technician_id.strip() if isinstance(technician_id, str) else ""
        clean_job = job_id.strip() if isinstance(job_id, str) else ""
        if not clean_job:
            raise TechnicianAvailabilityError("job_id must be a non-empty string.")

        with self._store.lock:
            current = self._store.technicians.get(key)
            if current is None:
                raise TechnicianNotFoundError(f"Technician '{key}' not found.")
            if not current.active:
                raise TechnicianAvailabilityError(
                    f"Technician '{key}' is inactive and cannot accept job '{clean_job}'."
                )
            if current.active_job_id is not None:
                raise TechnicianAvailabilityError(
                    f"Double-booking prevented: technician '{key}' is already assigned to "
                    f"job '{current.active_job_id}'."
                )
            if current.availability in ("unavailable", "busy"):
                raise TechnicianAvailabilityError(
                    f"Technician '{key}' has availability '{current.availability}' and cannot "
                    f"accept job '{clean_job}'."
                )

            updated = current.model_copy(
                update={"availability": "busy", "active_job_id": clean_job}
            )
            self._store.technicians[key] = updated
            return updated.model_copy(deep=True)

    def release_from_job(
        self,
        technician_id: str,
        job_id: str,
        *,
        restore_status: AvailabilityStatus = "available",
    ) -> TechnicianProfile:
        """Release technician's booking after job completion or cancellation."""
        key = technician_id.strip() if isinstance(technician_id, str) else ""
        clean_job = job_id.strip() if isinstance(job_id, str) else ""
        if restore_status == "busy":
            raise TechnicianAvailabilityError("restore_status cannot be 'busy' on release.")

        with self._store.lock:
            current = self._store.technicians.get(key)
            if current is None:
                raise TechnicianNotFoundError(f"Technician '{key}' not found.")
            if current.active_job_id not in (None, clean_job):
                raise TechnicianAvailabilityError(
                    f"Technician '{key}' is booked on '{current.active_job_id}', not '{clean_job}'."
                )

            target_status: AvailabilityStatus = (
                "unavailable" if not current.active else restore_status
            )
            updated = current.model_copy(
                update={"availability": target_status, "active_job_id": None}
            )
            self._store.technicians[key] = updated
            return updated.model_copy(deep=True)
