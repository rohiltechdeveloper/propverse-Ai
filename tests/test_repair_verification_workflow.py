"""Unit tests for Step 9: Repair Verification Workflow."""

import pytest

from agents.technician_agent import match_technicians
from tests.conftest import make_mock_complaint_llm, make_mock_emergency_llm
from workflows.approval_workflow import run_owner_approval_workflow
from workflows.complaint_workflow import run_complaint_workflow
from workflows.repair_job_workflow import (
    RepairJob,
    create_repair_job,
    transition_repair_job,
)
from workflows.repair_verification_workflow import (
    RepairEvidence,
    RepairVerificationDataError,
    RepairVerificationInputError,
    RepairVerificationResult,
    TenantConfirmation,
    verify_repair,
)


def _build_completed_job(
    complaint_text: str = "The bedroom AC failed and is not cooling at all.",
    *,
    complaint_id: str = "CMP-901",
    property_id: str = "PROP-90",
) -> tuple[dict[str, object], RepairJob]:
    workflow_state = run_complaint_workflow(
        complaint_text,
        complaint_id=complaint_id,
        property_id=property_id,
        complaint_llm=make_mock_complaint_llm(),
        emergency_llm=make_mock_emergency_llm(),
    )
    recommendations = match_technicians(
        workflow_state["complaint_analysis"],  # type: ignore[arg-type]
        [
            {
                "technician_id": "TECH-901",
                "name": "Morgan Lee",
                "skills": ["plumbing", "hvac", "electrical"],
                "availability": "available",
                "estimated_arrival_minutes": 15,
                "rating": 4.9,
            }
        ],
        emergency_assessment=workflow_state["emergency_assessment"],
    )
    approval = run_owner_approval_workflow(
        workflow_state,
        recommendations,
        owner_contact={"name": "Owner", "email": "owner@example.com"},
        approval_decision="approved",
    )
    job = create_repair_job(
        workflow_state,
        approval_result=approval,
        technician_recommendations=recommendations,
    )
    job = transition_repair_job(job, "scheduled")
    job = transition_repair_job(job, "in_progress")
    job = transition_repair_job(job, "completed")
    return workflow_state, job


class TestRepairVerificationStatuses:
    """Tests for evidence, tenant confirmation, and deterministic verification states."""

    def test_missing_evidence_returns_evidence_pending_even_when_job_completed(
        self,
    ) -> None:
        workflow_state, completed_job = _build_completed_job()
        assert completed_job.status == "completed"

        result = verify_repair(completed_job, workflow_state=workflow_state)

        assert isinstance(result, RepairVerificationResult)
        assert result.verification_status == "evidence_pending"
        assert result.verified is False
        assert result.evidence_provided is False
        assert result.tenant_confirmation.status == "pending"
        assert result.follow_up_required is False
        assert result.repair_job_status == "completed"
        assert result.repair_job_status_unchanged is True
        assert result.visual_inspection_performed is False
        assert result.notification_dispatched is False
        assert result.technician_dispatched is False
        assert result.persisted is False

    def test_technician_completed_and_tenant_confirm_without_evidence_cannot_verify(
        self,
    ) -> None:
        _, completed_job = _build_completed_job()

        result = verify_repair(
            completed_job,
            repair_evidence=None,
            tenant_confirmation="confirmed",
        )

        assert result.verification_status == "evidence_pending"
        assert result.verified is False
        assert result.evidence_provided is False

    def test_evidence_supplied_with_pending_confirmation(self) -> None:
        workflow_state, job = _build_completed_job()
        evidence = RepairEvidence(
            repair_description="Replaced faulty AC capacitor and tested cooling output.",
            evidence_references=["evidence/cmp-901/compressor_after.jpg"],
            submitted_at="2026-12-05T16:00:00+05:30",
        )

        result = verify_repair(
            job,
            repair_evidence=evidence,
            tenant_confirmation=None,
            workflow_state=workflow_state,
        )

        assert result.verification_status == "tenant_confirmation_pending"
        assert result.verified is False
        assert result.evidence_provided is True
        assert result.tenant_confirmation.status == "pending"
        assert result.visual_inspection_performed is False
        assert result.repair_evidence is not None
        assert result.repair_evidence.visual_inspection_performed is False

    def test_evidence_and_explicit_tenant_confirmation_verifies_repair(self) -> None:
        workflow_state, _ = _build_completed_job()
        approval = run_owner_approval_workflow(
            workflow_state,
            owner_contact={"email": "owner@example.com"},
            approval_decision="approved",
        )
        in_progress_job = create_repair_job(
            workflow_state,
            approval_result=approval,
            technician_recommendations=[
                {
                    "technician_id": "TECH-901",
                    "name": "Morgan Lee",
                    "skills": ["hvac"],
                    "availability": "available",
                    "estimated_arrival_minutes": 15,
                    "rating": 4.9,
                    "recommendation_reason": "Grounded candidate.",
                }
            ],
        )
        in_progress_job = transition_repair_job(in_progress_job, "scheduled")
        in_progress_job = transition_repair_job(in_progress_job, "in_progress")

        result = verify_repair(
            in_progress_job,
            repair_evidence={
                "repair_description": "Cleared blocked AC drain and verified airflow.",
                "evidence_references": ["logs/ac_check.txt"],
            },
            tenant_confirmation=TenantConfirmation(
                status="confirmed",
                comments="Room is cooling properly now.",
                confirmed_at="2026-12-05T16:10:00+05:30",
            ),
            workflow_state=workflow_state,
        )

        assert result.verification_status == "verified"
        assert result.verified is True
        assert result.follow_up_required is False
        assert result.job_id == "JOB-CMP-901"
        assert result.complaint_id == "CMP-901"
        assert result.property_id == "PROP-90"
        assert result.referenced_technician_id == "TECH-901"
        assert in_progress_job.status == "in_progress"
        assert result.repair_job_status == "in_progress"
        assert result.repair_job_status_unchanged is True
        assert result.notification_dispatched is False
        assert result.technician_dispatched is False
        assert result.persisted is False

    def test_tenant_rejection_with_evidence_returns_verification_rejected_and_follow_up(
        self,
    ) -> None:
        _, job = _build_completed_job()

        result = verify_repair(
            job,
            repair_evidence={"repair_description": "Reset thermostat."},
            tenant_confirmation={
                "status": "rejected",
                "comments": "AC is still blowing warm air.",
            },
        )

        assert result.verification_status == "verification_rejected"
        assert result.verified is False
        assert result.follow_up_required is True
        assert result.tenant_confirmation.comments == "AC is still blowing warm air."

    def test_tenant_rejection_without_evidence_returns_follow_up_required(self) -> None:
        _, job = _build_completed_job()

        result = verify_repair(
            job,
            repair_evidence=None,
            tenant_confirmation="rejected",
        )

        assert result.verification_status == "follow_up_required"
        assert result.verified is False
        assert result.follow_up_required is True


class TestRepairVerificationValidationAndSafety:
    """Tests for input validation, source consistency, and Tier 1 safety preservation."""

    @pytest.mark.parametrize("bad_confirmation", ["", "   ", "approved", "yes", True, 123, {"status": "ok"}])
    def test_invalid_tenant_confirmation_raises_input_error(
        self, bad_confirmation: object
    ) -> None:
        _, job = _build_completed_job()

        with pytest.raises(RepairVerificationInputError):
            verify_repair(
                job,
                repair_evidence={"repair_description": "Checked unit."},
                tenant_confirmation=bad_confirmation,  # type: ignore[arg-type]
            )

    def test_empty_evidence_mapping_raises_input_error(self) -> None:
        _, job = _build_completed_job()

        with pytest.raises(RepairVerificationInputError):
            verify_repair(job, repair_evidence={"repair_description": "   "})

    def test_missing_or_inconsistent_source_data_raises_data_error(self) -> None:
        with pytest.raises(RepairVerificationDataError, match="RepairJob"):
            verify_repair("not-a-job")  # type: ignore[arg-type]

        workflow_state, job = _build_completed_job()

        with pytest.raises(RepairVerificationDataError, match="Inconsistent technician"):
            verify_repair(
                job,
                repair_evidence={
                    "repair_description": "Fixed pipe.",
                    "submitted_by_technician_id": "TECH-OTHER",
                },
            )

        bad_wf = dict(workflow_state)
        bad_wf["property_id"] = "PROP-WRONG"
        with pytest.raises(RepairVerificationDataError, match="Inconsistent property_id"):
            verify_repair(job, workflow_state=bad_wf)

        approval = run_owner_approval_workflow(
            workflow_state,
            owner_contact={"email": "owner@example.com"},
            approval_decision="approved",
        )
        cancelled_job = create_repair_job(workflow_state, approval_result=approval)
        cancelled_job = transition_repair_job(cancelled_job, "cancelled")
        with pytest.raises(RepairVerificationDataError, match="cancelled"):
            verify_repair(cancelled_job)

    def test_tier1_emergency_safety_guidance_preserved_and_not_cleared(self) -> None:
        workflow_state, critical_job = _build_completed_job(
            "Water is flooding the living room floor from a burst pipe.",
            complaint_id="CMP-999",
            property_id="PROP-999",
        )

        result = verify_repair(
            critical_job,
            repair_evidence={"repair_description": "Shut off valve and extracted standing water."},
            tenant_confirmation="confirmed",
            workflow_state=workflow_state,
        )

        assert result.verification_status == "verified"
        assert result.verified is True
        assert result.tier == "Tier 1 - Critical"
        assert result.is_emergency is True
        assert result.emergency_escalation_required is True
        assert result.safety_guidance_delayed is False
        assert result.emergency_cleared is False
        assert "local emergency services" in result.immediate_safety_guidance.lower()
        assert "does not constitute emergency safety clearance" in result.verification_summary.lower()
        assert result.repair_job_status_unchanged is True
        assert result.notification_dispatched is False
        assert result.technician_dispatched is False
        assert result.persisted is False
