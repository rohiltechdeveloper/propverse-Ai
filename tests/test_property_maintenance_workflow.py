"""Unit tests for Step 14: Unified End-to-End Property Maintenance Workflow Orchestrator."""

from unittest.mock import MagicMock

import pytest

from schemas.complaint_schema import ComplaintAnalysis
from schemas.emergency_schema import EmergencyAssessment
from tests.conftest import (
    make_mock_complaint_llm,
    make_mock_emergency_llm,
    make_mock_predictive_llm,
)
from workflows.complaint_workflow import run_complaint_workflow
from workflows.property_maintenance_workflow import (
    PropertyMaintenanceWorkflowResult,
    run_property_maintenance_workflow,
)
from workflows.property_memory_workflow import (
    PropertyIsolationError,
    add_maintenance_record,
    build_property_history_context,
    create_property_passport,
)
from workflows.repair_job_workflow import (
    RepairJobTransitionError,
    create_repair_job,
    transition_repair_job,
)


def _sample_technicians() -> list[dict[str, object]]:
    return [
        {
            "technician_id": "TECH-1401",
            "name": "Morgan Lee",
            "skills": ["plumbing", "hvac", "electrical"],
            "availability": "available",
            "estimated_arrival_minutes": 15,
            "rating": 4.9,
        }
    ]


class TestStageOrderAndTier1Safety:
    """Tests for stage execution order and Tier 1 safety preservation."""

    def test_complaint_analysis_and_emergency_assessment_execute_in_order(
        self,
    ) -> None:
        call_order: list[str] = []

        complaint_structured = MagicMock()

        def _complaint_invoke(messages):
            call_order.append("complaint_analysis")
            return ComplaintAnalysis(
                issue_type="hvac",
                severity="urgent",
                required_skill="hvac_technician",
                safety_risk=False,
                confidence=0.91,
                recommended_action="Schedule HVAC technician.",
            )

        complaint_structured.invoke.side_effect = _complaint_invoke
        complaint_llm = MagicMock()
        complaint_llm.with_structured_output.return_value = complaint_structured

        emergency_structured = MagicMock()

        def _emergency_invoke(messages):
            call_order.append("emergency_assessment")
            return EmergencyAssessment(
                is_emergency=False,
                emergency_type=None,
                severity="urgent",
                immediate_safety_guidance="Keep area ventilated and schedule urgent HVAC service.",
                escalation_required=False,
                confidence=0.89,
            )

        emergency_structured.invoke.side_effect = _emergency_invoke
        emergency_llm = MagicMock()
        emergency_llm.with_structured_output.return_value = emergency_structured

        result = run_property_maintenance_workflow(
            "Bedroom AC failed and is not cooling.",
            complaint_id="CMP-1401",
            property_id="PROP-1401",
            complaint_llm=complaint_llm,
            emergency_llm=emergency_llm,
        )

        assert isinstance(result, PropertyMaintenanceWorkflowResult)
        assert call_order == ["complaint_analysis", "emergency_assessment"]
        assert result.completed_stages[:2] == [
            "complaint_analysis",
            "emergency_assessment",
        ]
        assert result.auto_approved is False
        assert result.notification_dispatched is False
        assert result.technician_dispatched is False
        assert result.persisted is False

    @pytest.mark.parametrize("approval_decision", [None, "pending", "rejected"])
    def test_tier1_safety_guidance_preserved_regardless_of_approval(
        self, approval_decision: str | None
    ) -> None:
        result = run_property_maintenance_workflow(
            "Water is flooding the living room floor from a burst pipe.",
            complaint_id="CMP-1402",
            property_id="PROP-1402",
            complaint_llm=make_mock_complaint_llm(),
            emergency_llm=make_mock_emergency_llm(),
            technicians=_sample_technicians(),
            owner_contact=None,
            approval_decision=approval_decision,
        )

        assert result.tier == "Tier 1 - Critical"
        assert result.emergency_escalation_required is True
        assert result.safety_guidance_delayed is False
        assert result.emergency_cleared is False
        assert result.immediate_safety_guidance is not None
        assert "local emergency services" in result.immediate_safety_guidance.lower()
        assert result.repair_job is None


class TestApprovalAndRepairLifecycle:
    """Tests for technician matching, explicit approval, repair lifecycle, and verification."""

    def test_pending_and_rejected_approvals_prevent_repair_job_creation(self) -> None:
        pending_res = run_property_maintenance_workflow(
            "The bedroom AC failed and is not cooling at all.",
            complaint_id="CMP-1403",
            property_id="PROP-1403",
            complaint_llm=make_mock_complaint_llm(),
            emergency_llm=make_mock_emergency_llm(),
            technicians=_sample_technicians(),
            owner_contact={"name": "Owner", "email": "owner@example.com"},
            approval_decision=None,
        )
        assert len(pending_res.technician_recommendations) == 1
        assert pending_res.approval_result is not None
        assert pending_res.approval_result.approval_status == "approval_pending"
        assert pending_res.repair_job is None
        assert pending_res.verification_result is None
        assert pending_res.pending_stage == "owner_approval"
        assert "repair_job_lifecycle" in pending_res.skipped_stages

        rejected_res = run_property_maintenance_workflow(
            "The bedroom AC failed and is not cooling at all.",
            complaint_id="CMP-1404",
            property_id="PROP-1404",
            complaint_llm=make_mock_complaint_llm(),
            emergency_llm=make_mock_emergency_llm(),
            technicians=_sample_technicians(),
            owner_contact={"name": "Owner", "email": "owner@example.com"},
            approval_decision="rejected",
        )
        assert rejected_res.approval_result is not None
        assert rejected_res.approval_result.approval_status == "approval_rejected"
        assert rejected_res.repair_job is None
        assert rejected_res.verification_result is None
        assert "repair_job_lifecycle" in rejected_res.skipped_stages

    def test_explicit_approval_full_lifecycle_verification_and_passport_update(
        self,
    ) -> None:
        passport = create_property_passport("PROP-1405")
        prior_wf = run_complaint_workflow(
            "The living room AC is not cooling properly.",
            complaint_id="CMP-1405-OLD",
            property_id="PROP-1405",
            complaint_llm=make_mock_complaint_llm(),
            emergency_llm=make_mock_emergency_llm(),
        )
        passport = add_maintenance_record(passport, prior_wf)
        passport_snapshot = passport.model_copy(deep=True)

        result = run_property_maintenance_workflow(
            "The bedroom AC failed and is not cooling at all.",
            complaint_id="CMP-1405-NEW",
            property_id="PROP-1405",
            complaint_llm=make_mock_complaint_llm(),
            emergency_llm=make_mock_emergency_llm(),
            predictive_llm=make_mock_predictive_llm(),
            property_passport=passport,
            technicians=_sample_technicians(),
            owner_contact={"name": "Manager", "email": "mgr@example.com"},
            approval_decision="approved",
            repair_transitions=["scheduled", "in_progress", "completed"],
            repair_evidence={
                "repair_description": "Replaced faulty capacitor and tested airflow.",
                "evidence_references": ["evidence/ac_1405.jpg"],
            },
            tenant_confirmation="confirmed",
            enable_predictive_maintenance=True,
        )

        assert passport == passport_snapshot
        assert result.repair_job is not None
        assert result.repair_job.status == "completed"
        assert result.repair_job.referenced_technician_id == "TECH-1401"
        assert result.verification_result is not None
        assert result.verification_result.verification_status == "verified"
        assert result.verification_result.verified is True

        assert result.updated_property_passport is not None
        assert result.updated_property_passport.record_count == 2
        assert [r.complaint_id for r in result.updated_property_passport.records] == [
            "CMP-1405-OLD",
            "CMP-1405-NEW",
        ]

        assert result.predictive_maintenance_status == "completed"
        assert result.predictive_maintenance_report is not None
        assert len(result.predictive_maintenance_report.recommendations) == 1
        assert result.predictive_maintenance_report.recommendations[0].is_cause_confirmed is False
        assert result.last_completed_stage == "predictive_maintenance"
        assert result.technician_dispatched is False
        assert result.notification_dispatched is False
        assert result.persisted is False

    def test_verification_cannot_succeed_without_evidence_and_tenant_confirmation(
        self,
    ) -> None:
        res_no_evidence = run_property_maintenance_workflow(
            "The bedroom AC failed and is not cooling at all.",
            complaint_id="CMP-1406",
            property_id="PROP-1406",
            complaint_llm=make_mock_complaint_llm(),
            emergency_llm=make_mock_emergency_llm(),
            technicians=_sample_technicians(),
            owner_contact={"email": "owner@example.com"},
            approval_decision="approved",
            repair_transitions=["scheduled", "in_progress", "completed"],
            repair_evidence=None,
            tenant_confirmation="confirmed",
        )
        assert res_no_evidence.verification_result is not None
        assert res_no_evidence.verification_result.verification_status == "evidence_pending"
        assert res_no_evidence.verification_result.verified is False
        assert res_no_evidence.pending_stage == "repair_verification"

        res_rejected = run_property_maintenance_workflow(
            "The bedroom AC failed and is not cooling at all.",
            complaint_id="CMP-1407",
            property_id="PROP-1407",
            complaint_llm=make_mock_complaint_llm(),
            emergency_llm=make_mock_emergency_llm(),
            technicians=_sample_technicians(),
            owner_contact={"email": "owner@example.com"},
            approval_decision="approved",
            repair_transitions=["scheduled", "in_progress", "completed"],
            repair_evidence={"repair_description": "Cleaned vents."},
            tenant_confirmation="rejected",
        )
        assert res_rejected.verification_result is not None
        assert res_rejected.verification_result.verification_status == "verification_rejected"
        assert res_rejected.verification_result.follow_up_required is True
        assert res_rejected.verification_result.verified is False

    def test_invalid_repair_transition_is_rejected(self) -> None:
        with pytest.raises(RepairJobTransitionError, match="Invalid transition"):
            run_property_maintenance_workflow(
                "The bedroom AC failed and is not cooling at all.",
                complaint_id="CMP-1408",
                property_id="PROP-1408",
                complaint_llm=make_mock_complaint_llm(),
                emergency_llm=make_mock_emergency_llm(),
                owner_contact={"email": "owner@example.com"},
                approval_decision="approved",
                repair_transitions=["completed"],
            )


class TestIsolationPredictiveAndFailureHandling:
    """Tests for property isolation, predictive defaults, and intermediate failure handling."""

    def test_property_isolation_preserved_throughout_lifecycle(self) -> None:
        other_passport = create_property_passport("PROP-OTHER")

        with pytest.raises(PropertyIsolationError, match="Property isolation violation"):
            run_property_maintenance_workflow(
                "The bedroom AC failed and is not cooling at all.",
                complaint_id="CMP-ISO",
                property_id="PROP-CURRENT",
                complaint_llm=make_mock_complaint_llm(),
                emergency_llm=make_mock_emergency_llm(),
                property_passport=other_passport,
            )

    def test_predictive_maintenance_disabled_by_default(self) -> None:
        passport = create_property_passport("PROP-1409")
        wf_1 = run_complaint_workflow(
            "The bedroom AC failed and is not cooling at all.",
            complaint_id="CMP-1409-1",
            property_id="PROP-1409",
            complaint_llm=make_mock_complaint_llm(),
            emergency_llm=make_mock_emergency_llm(),
        )
        passport = add_maintenance_record(passport, wf_1)

        result = run_property_maintenance_workflow(
            "Living room AC is not cooling.",
            complaint_id="CMP-1409-2",
            property_id="PROP-1409",
            complaint_llm=make_mock_complaint_llm(),
            emergency_llm=make_mock_emergency_llm(),
            property_passport=passport,
        )

        assert result.predictive_maintenance_status == "skipped"
        assert result.predictive_maintenance_report is None
        assert "predictive_maintenance" in result.skipped_stages

    def test_intermediate_stage_failure_does_not_fabricate_later_stages(self) -> None:
        passport = create_property_passport("PROP-1410")

        complaint_structured = MagicMock()
        complaint_structured.invoke.return_value = ComplaintAnalysis(
            issue_type="plumbing",
            severity="urgent",
            required_skill="plumber",
            safety_risk=False,
            confidence=0.9,
            recommended_action="Inspect pipe.",
        )
        complaint_llm = MagicMock()
        complaint_llm.with_structured_output.return_value = complaint_structured

        emergency_structured = MagicMock()
        emergency_structured.invoke.side_effect = RuntimeError("Emergency Groq unavailable")
        emergency_llm = MagicMock()
        emergency_llm.with_structured_output.return_value = emergency_structured

        result = run_property_maintenance_workflow(
            "Bathroom pipe is leaking.",
            complaint_id="CMP-1410",
            property_id="PROP-1410",
            complaint_llm=complaint_llm,
            emergency_llm=emergency_llm,
            property_passport=passport,
            technicians=_sample_technicians(),
            owner_contact={"email": "owner@example.com"},
            approval_decision="approved",
            enable_predictive_maintenance=True,
        )

        assert result.complaint_analysis is not None
        assert result.last_completed_stage == "complaint_analysis"
        assert result.failed_stage == "emergency_assessment"
        assert len(result.errors) == 1
        assert "Emergency assessment failed" in result.errors[0]

        assert result.emergency_assessment is None
        assert result.technician_recommendations == []
        assert result.approval_result is None
        assert result.repair_job is None
        assert result.verification_result is None
        assert result.updated_property_passport is None
        assert result.predictive_maintenance_report is None


class TestUnifiedPropertyHistoryIntegration:
    """Tests verifying pre-analysis property history retrieval and usage in unified workflow."""

    def test_property_history_retrieved_before_complaint_analysis_and_passed_to_agent(
        self,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        passport = create_property_passport("PROP-HIST-1")
        wf_1 = run_complaint_workflow(
            "Water is leaking from the bathroom ceiling.",
            complaint_id="CMP-HIST-1",
            property_id="PROP-HIST-1",
            complaint_llm=make_mock_complaint_llm(),
            emergency_llm=make_mock_emergency_llm(),
        )
        job_1 = create_repair_job(wf_1)
        job_1 = transition_repair_job(
            job_1,
            "approved",
            approval_result=run_property_maintenance_workflow(
                "Water is leaking from the bathroom ceiling.",
                complaint_id="CMP-HIST-1",
                property_id="PROP-HIST-1",
                complaint_llm=make_mock_complaint_llm(),
                emergency_llm=make_mock_emergency_llm(),
                approval_decision="approved",
            ).approval_result,
        )
        job_1 = transition_repair_job(job_1, "scheduled")
        job_1 = transition_repair_job(job_1, "in_progress")
        job_1 = transition_repair_job(job_1, "completed")
        passport = add_maintenance_record(
            passport,
            wf_1,
            repair_job=job_1,
            recorded_at="2026-11-28",
        )

        wf_2 = run_complaint_workflow(
            "Water leaking near bathroom pipe again.",
            complaint_id="CMP-HIST-2",
            property_id="PROP-HIST-1",
            complaint_llm=make_mock_complaint_llm(),
            emergency_llm=make_mock_emergency_llm(),
        )
        passport = add_maintenance_record(passport, wf_2, recorded_at="2026-12-01")

        call_order: list[str] = []
        captured_property_ids: list[str | None] = []

        def _wrapped_build_context(target_passport, *, property_id=None):
            call_order.append("property_history_retrieval")
            captured_property_ids.append(property_id)
            return build_property_history_context(
                target_passport, property_id=property_id
            )

        monkeypatch.setattr(
            "workflows.property_maintenance_workflow.build_property_history_context",
            _wrapped_build_context,
        )

        complaint_structured = MagicMock()

        def _complaint_invoke(messages):
            call_order.append("complaint_analysis")
            return ComplaintAnalysis(
                issue_type="plumbing",
                severity="urgent",
                required_skill="plumber",
                safety_risk=False,
                confidence=0.94,
                recommended_action=(
                    "Dispatch plumber to inspect recurring bathroom ceiling water leak "
                    "and check prior completed repair."
                ),
            )

        complaint_structured.invoke.side_effect = _complaint_invoke
        complaint_llm = MagicMock()
        complaint_llm.with_structured_output.return_value = complaint_structured

        emergency_structured = MagicMock()

        def _emergency_invoke(messages):
            call_order.append("emergency_assessment")
            return EmergencyAssessment(
                is_emergency=False,
                emergency_type=None,
                severity="urgent",
                immediate_safety_guidance="Contain water leak and schedule urgent plumber inspection.",
                escalation_required=False,
                confidence=0.9,
            )

        emergency_structured.invoke.side_effect = _emergency_invoke
        emergency_llm = MagicMock()
        emergency_llm.with_structured_output.return_value = emergency_structured

        result = run_property_maintenance_workflow(
            "Bathroom ceiling water leakage.",
            complaint_id="CMP-HIST-3",
            property_id="PROP-HIST-1",
            complaint_llm=complaint_llm,
            emergency_llm=emergency_llm,
            property_passport=passport,
        )

        assert call_order == [
            "property_history_retrieval",
            "complaint_analysis",
            "emergency_assessment",
        ]
        assert captured_property_ids == ["PROP-HIST-1"]
        assert result.completed_stages[:3] == [
            "property_history_retrieval",
            "complaint_analysis",
            "emergency_assessment",
        ]
        assert result.property_memory is not None
        assert result.property_memory["property_id"] == "PROP-HIST-1"
        assert result.property_memory["record_count"] == 2
        assert len(result.property_memory["recurring_issues"]) == 1
        assert result.property_memory["recurring_issues"][0]["issue_type"] == "plumbing"
        assert (
            result.property_memory["recurring_issues"][0]["root_cause_confirmed"]
            is False
        )

        sent_messages = complaint_structured.invoke.call_args[0][0]
        sent_human = sent_messages[1].content
        assert "Bathroom ceiling water leakage." in sent_human
        assert "PROP-HIST-1" in sent_human
        assert "CMP-HIST-1" in sent_human
        assert "CMP-HIST-2" in sent_human
        assert "repair_job_status=completed" in sent_human
        assert "recorded_at=2026-11-28" in sent_human
        assert "possible_recurring_issue" in sent_human
        assert "root_cause_confirmed=False" in sent_human

    def test_cross_property_history_isolation_blocks_before_complaint_llm_runs(
        self,
    ) -> None:
        other_passport = create_property_passport("PROP-OTHER")
        complaint_llm = MagicMock()
        emergency_llm = MagicMock()

        with pytest.raises(PropertyIsolationError, match="Property isolation violation"):
            run_property_maintenance_workflow(
                "Bathroom tap is dripping.",
                complaint_id="CMP-ISO-2",
                property_id="PROP-TARGET",
                complaint_llm=complaint_llm,
                emergency_llm=emergency_llm,
                property_passport=other_passport,
            )

        complaint_llm.with_structured_output.assert_not_called()
        emergency_llm.with_structured_output.assert_not_called()

        with pytest.raises(PropertyIsolationError, match="Property isolation violation"):
            run_property_maintenance_workflow(
                "Bathroom tap is dripping.",
                complaint_id="CMP-ISO-3",
                property_id="PROP-TARGET",
                complaint_llm=complaint_llm,
                emergency_llm=emergency_llm,
                property_memory={"property_id": "PROP-OTHER", "record_count": 1},
            )

        complaint_llm.with_structured_output.assert_not_called()

    def test_empty_and_unavailable_history_still_complete_complaint_analysis(
        self,
    ) -> None:
        empty_passport = create_property_passport("PROP-EMPTY")

        empty_structured = MagicMock()
        empty_structured.invoke.return_value = ComplaintAnalysis(
            issue_type="hvac",
            severity="urgent",
            required_skill="hvac_technician",
            safety_risk=False,
            confidence=0.9,
            recommended_action="Schedule AC service.",
        )
        empty_llm = MagicMock()
        empty_llm.with_structured_output.return_value = empty_structured

        res_empty = run_property_maintenance_workflow(
            "The bedroom AC failed and is not cooling at all.",
            complaint_id="CMP-EMPTY-1",
            property_id="PROP-EMPTY",
            complaint_llm=empty_llm,
            emergency_llm=make_mock_emergency_llm(),
            property_passport=empty_passport,
        )
        assert res_empty.property_memory is not None
        assert res_empty.property_memory["record_count"] == 0
        assert res_empty.completed_stages[:3] == [
            "property_history_retrieval",
            "complaint_analysis",
            "emergency_assessment",
        ]
        assert res_empty.tier == "Tier 2 - Urgent"
        sent_empty_human = empty_structured.invoke.call_args[0][0][1].content
        assert "Supporting Property Maintenance History Context" not in sent_empty_human

        res_unavailable = run_property_maintenance_workflow(
            "One bedroom wall cabinet handle is loose.",
            complaint_id="CMP-UNAVAIL-1",
            property_id="PROP-UNAVAIL",
            complaint_llm=make_mock_complaint_llm(),
            emergency_llm=make_mock_emergency_llm(),
            property_passport=None,
            property_memory=None,
        )
        assert res_unavailable.property_memory is None
        assert "property_history_retrieval" in res_unavailable.skipped_stages
        assert res_unavailable.complaint_analysis is not None
        assert res_unavailable.tier == "Tier 3 - Routine"

    def test_tier1_emergency_rules_never_downgraded_by_routine_property_history(
        self,
    ) -> None:
        passport = create_property_passport("PROP-T1-HIST")
        routine_1 = run_complaint_workflow(
            "The kitchen cabinet has a loose handle.",
            complaint_id="CMP-ROU-1",
            property_id="PROP-T1-HIST",
            complaint_llm=make_mock_complaint_llm(),
            emergency_llm=make_mock_emergency_llm(),
        )
        passport = add_maintenance_record(passport, routine_1, recorded_at="2026-12-01")

        result = run_property_maintenance_workflow(
            "There is exposed live electrical wiring in the hallway.",
            complaint_id="CMP-T1-NOW",
            property_id="PROP-T1-HIST",
            complaint_llm=make_mock_complaint_llm(),
            emergency_llm=make_mock_emergency_llm(),
            property_passport=passport,
            technicians=_sample_technicians(),
        )

        assert result.property_memory is not None
        assert result.property_memory["record_count"] == 1
        assert result.tier == "Tier 1 - Critical"
        assert result.emergency_assessment is not None
        assert result.emergency_assessment.is_emergency is True
        assert result.emergency_assessment.severity == "critical"
        assert result.emergency_escalation_required is True
        assert result.safety_guidance_delayed is False
        assert "emergency services" in (result.immediate_safety_guidance or "").lower()
