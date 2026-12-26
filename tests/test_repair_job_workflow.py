"""Unit tests for Step 8: Repair Job Status Workflow."""

import pytest

from agents.technician_agent import match_technicians
from tests.conftest import make_mock_complaint_llm, make_mock_emergency_llm
from workflows.approval_workflow import run_owner_approval_workflow
from workflows.complaint_workflow import run_complaint_workflow
from workflows.repair_job_workflow import (
    RepairJob,
    RepairJobDataError,
    RepairJobTransitionError,
    create_repair_job,
    transition_repair_job,
)


def _sample_technicians() -> list[dict[str, object]]:
    return [
        {
            "technician_id": "TECH-801",
            "name": "Alex Rivera",
            "skills": ["plumbing", "hvac", "electrical"],
            "availability": "available",
            "estimated_arrival_minutes": 15,
            "rating": 4.9,
        }
    ]


def _run_mocked_complaint(
    complaint_text: str,
    *,
    complaint_id: str,
    property_id: str,
):
    return run_complaint_workflow(
        complaint_text,
        complaint_id=complaint_id,
        property_id=property_id,
        complaint_llm=make_mock_complaint_llm(),
        emergency_llm=make_mock_emergency_llm(),
    )


class TestRepairJobCreationAndInitialStatus:
    """Tests for RepairJob creation and Step 7 approval-driven initial status."""

    def test_create_repair_job_from_valid_workflow_and_approval_data(self) -> None:
        workflow_state = _run_mocked_complaint(
            "The bedroom AC failed and is not cooling at all.",
            complaint_id="CMP-801",
            property_id="PROP-10",
        )
        recommendations = match_technicians(
            workflow_state["complaint_analysis"],  # type: ignore[arg-type]
            _sample_technicians(),
            emergency_assessment=workflow_state["emergency_assessment"],
        )
        approval_result = run_owner_approval_workflow(
            workflow_state,
            recommendations,
            owner_contact={"name": "Owner", "email": "owner@example.com"},
            approval_decision="approved",
        )

        job = create_repair_job(
            workflow_state,
            approval_result=approval_result,
            technician_recommendations=recommendations,
        )

        assert isinstance(job, RepairJob)
        assert job.job_id == "JOB-CMP-801"
        assert job.complaint_id == "CMP-801"
        assert job.property_id == "PROP-10"
        assert job.tier == "Tier 2 - Urgent"
        assert job.issue_type == "hvac"
        assert job.severity == "urgent"
        assert job.approval_status == "approval_granted"
        assert job.status == "approved"
        assert job.referenced_technician_id == "TECH-801"
        assert len(job.recommended_technicians) == 1
        assert job.technician_dispatched is False
        assert job.notification_dispatched is False
        assert job.persisted is False
        assert len(job.status_history) == 1

    @pytest.mark.parametrize(
        ("approval_decision", "expected_job_status"),
        [
            (None, "approval_pending"),
            ("pending", "approval_pending"),
            ("approved", "approved"),
            ("rejected", "approval_rejected"),
        ],
    )
    def test_initial_status_matches_step7_approval_result(
        self,
        approval_decision: str | None,
        expected_job_status: str,
    ) -> None:
        workflow_state = _run_mocked_complaint(
            "The water heater stopped working and we have no hot water.",
            complaint_id="CMP-802",
            property_id="PROP-11",
        )
        approval_result = run_owner_approval_workflow(
            workflow_state,
            owner_contact={"name": "Manager", "email": "mgr@example.com"},
            approval_decision=approval_decision,
        )

        job = create_repair_job(workflow_state, approval_result=approval_result)
        assert job.status == expected_job_status
        assert job.technician_dispatched is False
        assert job.notification_dispatched is False

    def test_missing_approval_result_defaults_to_approval_pending_never_auto_approved(
        self,
    ) -> None:
        workflow_state = _run_mocked_complaint(
            "The kitchen cabinet has a loose handle.",
            complaint_id="CMP-803",
            property_id="PROP-12",
        )

        job = create_repair_job(workflow_state)
        assert job.approval_status == "approval_pending"
        assert job.status == "approval_pending"
        assert job.referenced_technician_id is None
        assert job.recommended_technicians == []


class TestRepairJobTransitions:
    """Tests for explicit single-step status transitions and state machine rules."""

    def test_explicit_approval_required_before_approved_or_scheduled(self) -> None:
        workflow_state = _run_mocked_complaint(
            "The bedroom AC failed and is not cooling at all.",
            complaint_id="CMP-804",
            property_id="PROP-13",
        )
        pending_approval = run_owner_approval_workflow(
            workflow_state,
            owner_contact={"name": "Owner", "email": "owner@example.com"},
            approval_decision="pending",
        )
        job = create_repair_job(workflow_state, approval_result=pending_approval)

        with pytest.raises(RepairJobTransitionError, match="explicit Step 7"):
            transition_repair_job(job, "approved")

        with pytest.raises(RepairJobTransitionError, match="expected 'approval_granted'"):
            transition_repair_job(job, "approved", approval_result=pending_approval)

        with pytest.raises(RepairJobTransitionError, match="Invalid transition"):
            transition_repair_job(job, "scheduled")

    def test_valid_status_transitions_to_completion(self) -> None:
        workflow_state = _run_mocked_complaint(
            "The bedroom AC failed and is not cooling at all.",
            complaint_id="CMP-805",
            property_id="PROP-14",
        )
        recommendations = match_technicians(
            workflow_state["complaint_analysis"],  # type: ignore[arg-type]
            _sample_technicians(),
        )
        pending_approval = run_owner_approval_workflow(
            workflow_state,
            recommendations,
            owner_contact={"name": "Owner", "email": "owner@example.com"},
            approval_decision="pending",
        )
        granted_approval = run_owner_approval_workflow(
            workflow_state,
            recommendations,
            owner_contact={"name": "Owner", "email": "owner@example.com"},
            approval_decision="approved",
        )

        job = create_repair_job(
            workflow_state,
            approval_result=pending_approval,
            technician_recommendations=recommendations,
        )
        assert job.status == "approval_pending"

        job = transition_repair_job(job, "approved", approval_result=granted_approval)
        assert job.status == "approved"
        assert job.approval_status == "approval_granted"

        job = transition_repair_job(job, "scheduled")
        assert job.status == "scheduled"

        job = transition_repair_job(job, "in_progress")
        assert job.status == "in_progress"

        job = transition_repair_job(job, "completed")
        assert job.status == "completed"
        assert [event.status for event in job.status_history] == [
            "approval_pending",
            "approved",
            "scheduled",
            "in_progress",
            "completed",
        ]
        assert job.technician_dispatched is False
        assert job.notification_dispatched is False
        assert job.persisted is False

    @pytest.mark.parametrize("cancel_from", ["approved", "scheduled", "in_progress"])
    def test_valid_cancellation_from_active_states(self, cancel_from: str) -> None:
        workflow_state = _run_mocked_complaint(
            "The bedroom AC failed and is not cooling at all.",
            complaint_id=f"CMP-CANCEL-{cancel_from}",
            property_id="PROP-15",
        )
        granted_approval = run_owner_approval_workflow(
            workflow_state,
            owner_contact={"email": "owner@example.com"},
            approval_decision="approved",
        )
        job = create_repair_job(workflow_state, approval_result=granted_approval)

        if cancel_from in ("scheduled", "in_progress"):
            job = transition_repair_job(job, "scheduled")
        if cancel_from == "in_progress":
            job = transition_repair_job(job, "in_progress")

        cancelled = transition_repair_job(job, "cancelled")
        assert cancelled.status == "cancelled"

        with pytest.raises(RepairJobTransitionError, match="terminal status"):
            transition_repair_job(cancelled, "scheduled")

    def test_invalid_transitions_and_unknown_status_rejected(self) -> None:
        workflow_state = _run_mocked_complaint(
            "The bedroom AC failed and is not cooling at all.",
            complaint_id="CMP-806",
            property_id="PROP-16",
        )
        granted_approval = run_owner_approval_workflow(
            workflow_state,
            owner_contact={"email": "owner@example.com"},
            approval_decision="approved",
        )
        job = create_repair_job(workflow_state, approval_result=granted_approval)

        with pytest.raises(RepairJobTransitionError, match="Invalid transition"):
            transition_repair_job(job, "completed")

        with pytest.raises(RepairJobTransitionError, match="Invalid transition"):
            transition_repair_job(job, "in_progress")

        with pytest.raises(RepairJobTransitionError, match="Unknown repair job status"):
            transition_repair_job(job, "dispatched")

        scheduled = transition_repair_job(job, "scheduled")
        with pytest.raises(RepairJobTransitionError, match="Invalid transition"):
            transition_repair_job(scheduled, "approved")

    def test_rejected_and_completed_are_terminal_states(self) -> None:
        workflow_state = _run_mocked_complaint(
            "Paint is peeling on the bedroom wall.",
            complaint_id="CMP-807",
            property_id="PROP-17",
        )
        rejected_approval = run_owner_approval_workflow(
            workflow_state,
            owner_contact={"email": "owner@example.com"},
            approval_decision="rejected",
        )
        rejected_job = create_repair_job(workflow_state, approval_result=rejected_approval)
        assert rejected_job.status == "approval_rejected"

        with pytest.raises(RepairJobTransitionError, match="terminal status"):
            transition_repair_job(rejected_job, "approved")

        granted_approval = run_owner_approval_workflow(
            workflow_state,
            owner_contact={"email": "owner@example.com"},
            approval_decision="approved",
        )
        completed_job = create_repair_job(workflow_state, approval_result=granted_approval)
        completed_job = transition_repair_job(completed_job, "scheduled")
        completed_job = transition_repair_job(completed_job, "in_progress")
        completed_job = transition_repair_job(completed_job, "completed")

        with pytest.raises(RepairJobTransitionError, match="terminal status"):
            transition_repair_job(completed_job, "cancelled")


class TestRepairJobDataConsistencyAndTier1Safety:
    """Tests for missing/inconsistent data handling and Tier 1 safety preservation."""

    def test_missing_or_inconsistent_source_data_raises_data_error(self) -> None:
        with pytest.raises(RepairJobDataError, match="complaint_id"):
            create_repair_job({"property_id": "PROP-1"})

        workflow_state = _run_mocked_complaint(
            "The bedroom AC failed and is not cooling at all.",
            complaint_id="CMP-808",
            property_id="PROP-18",
        )
        other_workflow = _run_mocked_complaint(
            "The bedroom AC failed and is not cooling at all.",
            complaint_id="CMP-OTHER",
            property_id="PROP-18",
        )
        mismatched_approval = run_owner_approval_workflow(
            other_workflow,
            owner_contact={"email": "owner@example.com"},
            approval_decision="approved",
        )

        with pytest.raises(RepairJobDataError, match="Inconsistent complaint_id"):
            create_repair_job(workflow_state, approval_result=mismatched_approval)

        with pytest.raises(RepairJobDataError, match="selected_technician_id"):
            create_repair_job(
                workflow_state,
                technician_recommendations=[],
                selected_technician_id="TECH-INVENTED",
            )

    def test_tier1_safety_guidance_preserved_across_all_job_statuses(self) -> None:
        workflow_state = _run_mocked_complaint(
            "Water is flooding the living room floor from a burst pipe.",
            complaint_id="CMP-809",
            property_id="PROP-99",
        )
        recommendations = match_technicians(
            workflow_state["complaint_analysis"],  # type: ignore[arg-type]
            _sample_technicians(),
            emergency_assessment=workflow_state["emergency_assessment"],
        )
        pending_approval = run_owner_approval_workflow(
            workflow_state,
            recommendations,
            owner_contact=None,
            approval_decision="pending",
        )
        granted_approval = run_owner_approval_workflow(
            workflow_state,
            recommendations,
            owner_contact={"email": "owner@example.com"},
            approval_decision="approved",
        )

        job = create_repair_job(
            workflow_state,
            approval_result=pending_approval,
            technician_recommendations=recommendations,
        )

        states = [job]
        job = transition_repair_job(job, "approved", approval_result=granted_approval)
        states.append(job)
        job = transition_repair_job(job, "scheduled")
        states.append(job)
        job = transition_repair_job(job, "in_progress")
        states.append(job)
        job = transition_repair_job(job, "completed")
        states.append(job)

        for snapshot in states:
            assert snapshot.tier == "Tier 1 - Critical"
            assert snapshot.is_emergency is True
            assert snapshot.emergency_escalation_required is True
            assert snapshot.safety_guidance_delayed is False
            assert "local emergency services" in snapshot.immediate_safety_guidance.lower()
            assert snapshot.technician_dispatched is False
            assert snapshot.notification_dispatched is False
            assert snapshot.persisted is False
