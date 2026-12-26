"""Tests for Phase 1-7 In-Memory Technician Operations and Workflow Integration."""

from concurrent.futures import ThreadPoolExecutor

import pytest

from agents.technician_agent import match_technicians
from schemas.complaint_schema import ComplaintAnalysis
from services import (
    AvailabilityService,
    DuplicateTechnicianError,
    InMemoryNotificationProvider,
    NotificationService,
    OfferStateError,
    OfferValidationError,
    TechnicianAvailabilityError,
    TechnicianDirectoryService,
    TechnicianDispatchService,
    TechnicianNotFoundError,
    reset_in_memory_operations_state,
)
from tests.conftest import make_mock_complaint_llm, make_mock_emergency_llm
from workflows.approval_workflow import run_owner_approval_workflow
from workflows.complaint_workflow import run_complaint_workflow
from workflows.property_maintenance_workflow import run_property_maintenance_workflow
from workflows.property_memory_workflow import create_property_passport
from workflows.repair_job_workflow import RepairJob, create_repair_job, transition_repair_job


@pytest.fixture(autouse=True)
def _reset_shared_store():
    """Ensure every test starts and ends with clean shared in-memory state."""
    reset_in_memory_operations_state()
    yield
    reset_in_memory_operations_state()


def _make_approved_job(
    directory: TechnicianDirectoryService,
    *,
    complaint_id: str = "CMP-OP-1",
    property_id: str = "PROP-OP-1",
    complaint_text: str = "Water is leaking from the bathroom ceiling.",
    service_area: str | None = None,
) -> RepairJob:
    wf_state = run_complaint_workflow(
        complaint_text,
        complaint_id=complaint_id,
        property_id=property_id,
        complaint_llm=make_mock_complaint_llm(),
        emergency_llm=make_mock_emergency_llm(),
    )
    recs = match_technicians(
        wf_state["complaint_analysis"],  # type: ignore[arg-type]
        None,
        emergency_assessment=wf_state["emergency_assessment"],
        service_area=service_area,
        technician_directory=directory,
    )
    approval = run_owner_approval_workflow(
        wf_state,
        recs,
        owner_contact={"name": "Owner", "email": "owner@example.invalid"},
        approval_decision="approved",
    )
    return create_repair_job(
        wf_state,
        approval_result=approval,
        technician_recommendations=recs,
    )


class TestTechnicianDirectoryAndAvailability:
    """Scenarios 1-7: Directory CRUD, search, availability locks, and double booking."""

    def test_1_technician_registration_and_retrieval(self) -> None:
        directory = TechnicianDirectoryService()
        profile = directory.register_technician(
            technician_id="TECH-1",
            name="Alex Rivera",
            skills=["plumbing", "leak_detection"],
            qualifications=["licensed_plumber"],
            service_areas=["Downtown", "Midtown"],
            estimated_arrival_minutes=20,
            rating=4.9,
        )

        assert profile.technician_id == "TECH-1"
        assert profile.active is True
        assert profile.in_memory_only is True
        fetched = directory.get_technician("TECH-1")
        assert fetched == profile
        assert len(directory.list_technicians()) == 1

    def test_2_duplicate_technician_registration_rejected(self) -> None:
        directory = TechnicianDirectoryService()
        directory.register_technician(
            technician_id="TECH-DUP",
            name="First Tech",
            skills=["plumbing"],
            estimated_arrival_minutes=15,
            rating=4.5,
        )
        with pytest.raises(DuplicateTechnicianError, match="already registered"):
            directory.register_technician(
                technician_id="TECH-DUP",
                name="Duplicate Tech",
                skills=["electrical"],
                estimated_arrival_minutes=10,
                rating=4.8,
            )

    def test_3_technician_profile_update_and_deactivation_removal(self) -> None:
        directory = TechnicianDirectoryService()
        directory.register_technician(
            technician_id="TECH-UPD",
            name="Morgan Lee",
            skills=["hvac"],
            service_areas=["North"],
            estimated_arrival_minutes=30,
            rating=4.5,
        )
        updated = directory.update_technician(
            "TECH-UPD",
            name="Morgan K. Lee",
            skills=["hvac", "ventilation"],
            service_areas=["North", "Downtown"],
            estimated_arrival_minutes=18,
            rating=4.8,
        )
        assert updated.name == "Morgan K. Lee"
        assert updated.skills == ["hvac", "ventilation"]
        assert updated.estimated_arrival_minutes == 18

        deactivated = directory.deactivate_technician("TECH-UPD")
        assert deactivated.active is False
        assert deactivated.availability == "unavailable"
        assert directory.list_technicians(active_only=True) == []

        directory.remove_technician("TECH-UPD")
        with pytest.raises(TechnicianNotFoundError):
            directory.get_technician("TECH-UPD")

    def test_4_technician_search_by_skill_and_service_area_and_match_integration(
        self,
    ) -> None:
        directory = TechnicianDirectoryService()
        directory.register_technician(
            technician_id="TECH-P1",
            name="Plumb Downtown",
            skills=["plumbing"],
            service_areas=["Downtown"],
            estimated_arrival_minutes=15,
            rating=4.8,
        )
        directory.register_technician(
            technician_id="TECH-P2",
            name="Plumb Uptown",
            skills=["plumbing"],
            service_areas=["Uptown"],
            estimated_arrival_minutes=10,
            rating=5.0,
        )
        directory.register_technician(
            technician_id="TECH-E1",
            name="Elec Downtown",
            skills=["electrical"],
            service_areas=["Downtown"],
            estimated_arrival_minutes=12,
            rating=4.9,
        )

        assert [p.technician_id for p in directory.search_by_skill("plumber")] == [
            "TECH-P1",
            "TECH-P2",
        ]
        assert [
            p.technician_id for p in directory.search_by_service_area("Downtown")
        ] == ["TECH-P1", "TECH-E1"]

        analysis = ComplaintAnalysis(
            issue_type="plumbing",
            severity="urgent",
            required_skill="plumber",
            safety_risk=False,
            confidence=0.9,
            recommended_action="Dispatch plumber.",
        )
        recs = match_technicians(
            analysis,
            None,
            service_area="Downtown",
            technician_directory=directory,
        )
        assert [r.technician_id for r in recs] == ["TECH-P1"]

    def test_5_availability_updates_shared_across_services(self) -> None:
        directory = TechnicianDirectoryService()
        availability = AvailabilityService()

        directory.register_technician(
            technician_id="TECH-AV",
            name="Shared Tech",
            skills=["plumbing"],
            estimated_arrival_minutes=20,
            rating=4.7,
        )
        assert availability.get_availability("TECH-AV") == "available"

        availability.set_availability("TECH-AV", "on_call")
        assert directory.get_technician("TECH-AV").availability == "on_call"

        directory.update_technician("TECH-AV", availability="unavailable")
        assert availability.get_availability("TECH-AV") == "unavailable"

    def test_6_unavailable_technician_rejected_for_offers_and_reservation(self) -> None:
        directory = TechnicianDirectoryService()
        availability = AvailabilityService()
        dispatch = TechnicianDispatchService()

        directory.register_technician(
            technician_id="TECH-UNAV",
            name="Off Duty",
            skills=["plumbing"],
            availability="unavailable",
            estimated_arrival_minutes=10,
            rating=4.9,
        )
        # Create approved job directly
        wf_state = run_complaint_workflow(
            "Tap is dripping.",
            complaint_id="CMP-UNAV",
            property_id="PROP-UNAV",
            complaint_llm=make_mock_complaint_llm(),
            emergency_llm=make_mock_emergency_llm(),
        )
        approval = run_owner_approval_workflow(
            wf_state,
            [],
            owner_contact={"email": "owner@example.invalid"},
            approval_decision="approved",
        )
        job = create_repair_job(wf_state, approval_result=approval)

        with pytest.raises(TechnicianAvailabilityError, match="not eligible"):
            dispatch.send_job_offer(job, "TECH-UNAV")

        with pytest.raises(TechnicianAvailabilityError, match="unavailable"):
            availability.reserve_for_job("TECH-UNAV", job.job_id)

    def test_7_double_booking_prevented_sequentially_and_concurrently(self) -> None:
        directory = TechnicianDirectoryService()
        availability = AvailabilityService()
        directory.register_technician(
            technician_id="TECH-LOCK",
            name="Solo Plumber",
            skills=["plumbing"],
            availability="available",
            estimated_arrival_minutes=15,
            rating=4.9,
        )

        # Sequential second booking rejected
        availability.reserve_for_job("TECH-LOCK", "JOB-1")
        assert availability.get_availability("TECH-LOCK") == "busy"
        with pytest.raises(TechnicianAvailabilityError, match="Double-booking prevented"):
            availability.reserve_for_job("TECH-LOCK", "JOB-2")

        availability.release_from_job("TECH-LOCK", "JOB-1")
        assert availability.get_availability("TECH-LOCK") == "available"

        # Concurrent threads competing for the same technician: exactly one wins
        def _attempt(idx: int) -> str:
            try:
                availability.reserve_for_job("TECH-LOCK", f"JOB-CONC-{idx}")
                return "booked"
            except TechnicianAvailabilityError:
                return "blocked"

        with ThreadPoolExecutor(max_workers=6) as pool:
            outcomes = list(pool.map(_attempt, range(6)))

        assert outcomes.count("booked") == 1
        assert outcomes.count("blocked") == 5


class TestOffersReassignmentAndDispatch:
    """Scenarios 8-17: Offers, accept/reject/expiry, reassignment, notifications, dispatch, release."""

    def test_8_and_9_job_offer_creation_and_acceptance_updates_availability(
        self,
    ) -> None:
        directory = TechnicianDirectoryService()
        availability = AvailabilityService()
        provider = InMemoryNotificationProvider()
        dispatch = TechnicianDispatchService(
            notifications=NotificationService(provider=provider)
        )

        directory.register_technician(
            technician_id="TECH-A",
            name="Tech A",
            skills=["plumbing"],
            availability="available",
            estimated_arrival_minutes=15,
            rating=4.8,
        )
        job = _make_approved_job(directory, complaint_id="CMP-OFR-1")

        offer = dispatch.send_job_offer(
            job, "TECH-A", expires_at="2099-01-01T00:00:00+00:00"
        )
        assert offer.status == "offered"
        assert offer.technician_id == "TECH-A"
        assert len(provider.sent_payloads) == 1

        # Wrong recipient rejected
        with pytest.raises(OfferValidationError, match="belongs to technician"):
            dispatch.accept_job_offer(offer.offer_id, "TECH-WRONG")

        accepted = dispatch.accept_job_offer(
            offer.offer_id, "TECH-A", now="2026-12-11T10:00:00+00:00"
        )
        assert accepted.status == "accepted"
        assert availability.get_availability("TECH-A") == "busy"
        assert directory.get_technician("TECH-A").active_job_id == job.job_id

        # Duplicate acceptance rejected
        with pytest.raises(OfferStateError, match="already been accepted"):
            dispatch.accept_job_offer(offer.offer_id, "TECH-A")

    def test_10_and_12_job_rejection_triggers_automatic_reassignment(self) -> None:
        directory = TechnicianDirectoryService()
        dispatch = TechnicianDispatchService()

        directory.register_technician(
            technician_id="TECH-1ST",
            name="First Choice",
            skills=["plumbing"],
            estimated_arrival_minutes=10,
            rating=4.9,
        )
        directory.register_technician(
            technician_id="TECH-2ND",
            name="Backup Plumber",
            skills=["plumbing"],
            estimated_arrival_minutes=20,
            rating=4.7,
        )

        job = _make_approved_job(directory, complaint_id="CMP-REJ-1")
        assert [t.technician_id for t in job.recommended_technicians] == [
            "TECH-1ST",
            "TECH-2ND",
        ]

        offer_1 = dispatch.send_job_offer(job, "TECH-1ST")
        declined, reassign = dispatch.reject_job_offer(
            offer_1.offer_id, "TECH-1ST", reason="Stuck on emergency call."
        )

        assert declined.status == "declined"
        assert reassign is not None
        assert reassign.exhausted is False
        assert reassign.status == "offer_sent"
        assert reassign.previous_offer_id == offer_1.offer_id
        assert reassign.previous_offer_status == "declined"
        assert reassign.new_offer is not None
        assert reassign.new_offer.technician_id == "TECH-2ND"
        assert reassign.attempted_technician_ids == ["TECH-1ST", "TECH-2ND"]

        # Same declined technician cannot be re-offered on the same job (even after clearing active offer)
        dispatch.cancel_job_offer(reassign.new_offer.offer_id)
        with pytest.raises(OfferStateError, match="already offered"):
            dispatch.send_job_offer(job, "TECH-1ST")

    def test_11_expired_offer_rejected_and_auto_reassigned(self) -> None:
        directory = TechnicianDirectoryService()
        dispatch = TechnicianDispatchService()

        directory.register_technician(
            technician_id="TECH-EXP-1",
            name="Slow Responder",
            skills=["plumbing"],
            estimated_arrival_minutes=10,
            rating=4.9,
        )
        directory.register_technician(
            technician_id="TECH-EXP-2",
            name="Prompt Backup",
            skills=["plumbing"],
            estimated_arrival_minutes=25,
            rating=4.6,
        )

        job = _make_approved_job(directory, complaint_id="CMP-EXP-1")
        offer_1 = dispatch.send_job_offer(
            job,
            "TECH-EXP-1",
            now="2026-12-11T09:00:00+00:00",
            expires_at="2026-12-11T09:10:00+00:00",
        )

        # Accepting past expiration fails
        with pytest.raises(OfferStateError, match="expired"):
            dispatch.accept_job_offer(
                offer_1.offer_id, "TECH-EXP-1", now="2026-12-11T09:15:00+00:00"
            )

        # Explicitly expiring a fresh offer triggers reassignment
        job_2 = _make_approved_job(directory, complaint_id="CMP-EXP-2")
        offer_2 = dispatch.send_job_offer(job_2, "TECH-EXP-1")
        timed_out, reassign = dispatch.expire_job_offer(offer_2.offer_id)
        assert timed_out.status == "timed_out"
        assert reassign is not None
        assert reassign.new_offer is not None
        assert reassign.new_offer.technician_id == "TECH-EXP-2"

    def test_13_no_eligible_technician_scenario(self) -> None:
        directory = TechnicianDirectoryService()
        dispatch = TechnicianDispatchService()

        directory.register_technician(
            technician_id="TECH-ONLY",
            name="Sole Tech",
            skills=["plumbing"],
            estimated_arrival_minutes=15,
            rating=4.8,
        )
        job = _make_approved_job(directory, complaint_id="CMP-EXH-1")
        offer = dispatch.send_job_offer(job, "TECH-ONLY")
        _, reassign = dispatch.reject_job_offer(offer.offer_id, "TECH-ONLY")

        assert reassign is not None
        assert reassign.exhausted is True
        assert reassign.status == "no_technician_available"
        assert reassign.new_offer is None
        assignment = dispatch.get_assignment(job.job_id)
        assert assignment is not None
        assert assignment.status == "no_technician_available"
        assert dispatch.get_job(job.job_id).technician_dispatched is False

    def test_14_15_16_17_dispatch_notifications_failure_and_completion_release(
        self,
    ) -> None:
        directory = TechnicianDirectoryService()
        availability = AvailabilityService()
        provider = InMemoryNotificationProvider()
        notif_service = NotificationService(provider=provider)
        dispatch = TechnicianDispatchService(notifications=notif_service)

        directory.register_technician(
            technician_id="TECH-D1",
            name="Tech D1",
            skills=["plumbing"],
            estimated_arrival_minutes=10,
            rating=4.9,
        )
        directory.register_technician(
            technician_id="TECH-D2",
            name="Tech D2",
            skills=["plumbing"],
            estimated_arrival_minutes=20,
            rating=4.8,
        )

        job = _make_approved_job(directory, complaint_id="CMP-DSP-1")
        offer_1 = dispatch.send_job_offer(job, "TECH-D1")

        # Cannot confirm dispatch before technician acceptance
        with pytest.raises(Exception, match="before technician acceptance"):
            dispatch.confirm_dispatch(job, offer_1.offer_id)

        dispatch.accept_job_offer(offer_1.offer_id, "TECH-D1")
        dispatched_job, assignment_1 = dispatch.confirm_dispatch(job, offer_1.offer_id)
        assert dispatched_job.status == "scheduled"
        assert dispatched_job.technician_dispatched is True
        assert dispatched_job.assignment_status == "assigned_confirmed"
        assert dispatched_job.notification_dispatched is True
        assert assignment_1.status == "assigned_confirmed"
        assert assignment_1.dispatched_at is not None

        # Dispatch failure releases TECH-D1 and reassigns to TECH-D2
        failed_job, failed_asn, reassign = dispatch.fail_dispatch(
            dispatched_job.job_id, reason="Technician vehicle breakdown."
        )
        assert failed_asn.status == "dispatch_failed"
        assert availability.get_availability("TECH-D1") == "available"
        assert reassign is not None
        assert reassign.new_offer is not None
        assert reassign.new_offer.technician_id == "TECH-D2"

        # TECH-D2 accepts, confirms dispatch, progresses to completed, and releases availability
        dispatch.accept_job_offer(reassign.new_offer.offer_id, "TECH-D2")
        re_dispatched_job, _ = dispatch.confirm_dispatch(
            failed_job, reassign.new_offer.offer_id
        )
        in_prog_job = transition_repair_job(re_dispatched_job, "in_progress")
        dispatch.register_job(in_prog_job)
        completed_job, completed_asn = dispatch.complete_job(in_prog_job.job_id)

        assert completed_job.status == "completed"
        assert completed_job.assignment_status == "completed"
        assert completed_asn is not None
        assert completed_asn.status == "completed"
        assert completed_asn.completed_at is not None
        assert availability.get_availability("TECH-D2") == "available"
        assert directory.get_technician("TECH-D2").active_job_id is None
        assert len(provider.sent_payloads) >= 4

    def test_notification_without_provider_does_not_pretend_delivery(self) -> None:
        svc = NotificationService(provider=None)
        rec = svc.notify(
            recipient_id="TECH-NO-PROV",
            subject="Test",
            message="Hello",
        )
        assert rec.status == "skipped_no_provider"
        assert rec.sent_at is None


class TestWorkflowIntegrationWithTechnicianOperations:
    """Scenarios 18-20: Tier 1/2/3, RepairJob compatibility, and full orchestrator integration."""

    def test_18_tier1_matching_and_approval_safety_preserved_with_dispatch_enabled(
        self,
    ) -> None:
        directory = TechnicianDirectoryService()
        directory.register_technician(
            technician_id="TECH-ELEC-BUSY",
            name="Busy Elec",
            skills=["electrical"],
            availability="busy",
            estimated_arrival_minutes=5,
            rating=5.0,
        )
        directory.register_technician(
            technician_id="TECH-ELEC-AVAIL",
            name="Avail Elec",
            skills=["electrical"],
            availability="available",
            estimated_arrival_minutes=15,
            rating=4.8,
        )

        # Owner approval pending -> no offer/dispatch created, Tier 1 safety active
        pending_res = run_property_maintenance_workflow(
            "Exposed live electrical wire is sparking near water.",
            complaint_id="CMP-T1-PEND",
            property_id="PROP-T1-OP",
            complaint_llm=make_mock_complaint_llm(),
            emergency_llm=make_mock_emergency_llm(),
            technician_directory=directory,
            enable_technician_dispatch=True,
            approval_decision="pending",
        )
        assert pending_res.tier == "Tier 1 - Critical"
        assert pending_res.emergency_escalation_required is True
        assert [r.technician_id for r in pending_res.technician_recommendations] == [
            "TECH-ELEC-AVAIL"
        ]
        assert pending_res.repair_job is None
        assert pending_res.technician_offers == []
        assert pending_res.technician_dispatched is False

    def test_19_and_20_full_workflow_with_rejection_reassignment_dispatch_and_release(
        self,
    ) -> None:
        directory = TechnicianDirectoryService()
        availability = AvailabilityService()
        provider = InMemoryNotificationProvider()
        dispatch = TechnicianDispatchService(
            notifications=NotificationService(provider=provider)
        )
        passport = create_property_passport("PROP-FULL-OP")

        directory.register_technician(
            technician_id="TECH-FULL-1",
            name="Fast Tech",
            skills=["plumbing"],
            availability="available",
            estimated_arrival_minutes=10,
            rating=4.9,
        )
        directory.register_technician(
            technician_id="TECH-FULL-2",
            name="Second Tech",
            skills=["plumbing"],
            availability="available",
            estimated_arrival_minutes=20,
            rating=4.8,
        )

        result = run_property_maintenance_workflow(
            "The water heater stopped working and we have no hot water.",
            complaint_id="CMP-FULL-OP",
            property_id="PROP-FULL-OP",
            complaint_llm=make_mock_complaint_llm(),
            emergency_llm=make_mock_emergency_llm(),
            property_passport=passport,
            technician_directory=directory,
            dispatch_service=dispatch,
            enable_technician_dispatch=True,
            approval_decision="approved",
            technician_responses={
                "TECH-FULL-1": "rejected",
                "TECH-FULL-2": "accepted",
            },
            repair_transitions=["scheduled", "in_progress", "completed"],
            repair_evidence={
                "repair_description": "Replaced ceiling pipe fitting.",
                "submitted_by_technician_id": "TECH-FULL-2",
                "evidence_references": ["evidence/pipe_ok.jpg"],
            },
            tenant_confirmation="confirmed",
        )

        assert result.tier == "Tier 2 - Urgent"
        assert result.technician_dispatched is True
        assert result.notification_dispatched is True
        assert result.no_technician_available is False
        assert len(result.technician_offers) == 2
        assert [o.status for o in result.technician_offers] == ["declined", "accepted"]
        assert len(result.reassignment_history) == 1
        assert result.dispatch_assignment is not None
        assert result.dispatch_assignment.status == "completed"
        assert result.dispatch_assignment.technician_id == "TECH-FULL-2"
        assert result.repair_job is not None
        assert result.repair_job.status == "completed"
        assert result.repair_job.referenced_technician_id == "TECH-FULL-2"
        assert result.verification_result is not None
        assert result.verification_result.verified is True
        assert result.updated_property_passport is not None
        assert (
            result.updated_property_passport.records[0].referenced_technician_id
            == "TECH-FULL-2"
        )
        # Availability automatically released after job completion
        assert availability.get_availability("TECH-FULL-2") == "available"
        assert directory.get_technician("TECH-FULL-2").active_job_id is None
        assert result.persisted is False
