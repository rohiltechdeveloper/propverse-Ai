"""Unit tests for the PROPVERSE AI complaint workflow orchestrator."""

from unittest.mock import MagicMock

import pytest

from agents.complaint_agent import ComplaintConfigurationError
from schemas.complaint_schema import ComplaintAnalysis
from schemas.emergency_schema import EmergencyAssessment
from tests.conftest import (
    make_mock_complaint_llm,
    make_mock_emergency_llm,
    make_mock_predictive_llm,
)
from workflows import ComplaintWorkflowError, run_complaint_workflow
from workflows.property_memory_workflow import (
    PropertyIsolationError,
    add_maintenance_record,
    create_property_passport,
)


class TestComplaintWorkflowValidation:
    """Input validation tests for run_complaint_workflow."""

    @pytest.mark.parametrize("bad_text", ["", "   \n\t ", None])
    def test_invalid_complaint_text_raises_value_error(
        self, bad_text: object
    ) -> None:
        with pytest.raises(ValueError, match="complaint_text"):
            run_complaint_workflow(
                bad_text,  # type: ignore[arg-type]
                complaint_llm=make_mock_complaint_llm(),
                emergency_llm=make_mock_emergency_llm(),
            )

    def test_empty_identifiers_raise_value_error(self) -> None:
        with pytest.raises(ValueError, match="complaint_id"):
            run_complaint_workflow(
                "Tap is leaking.",
                complaint_id="   ",
                complaint_llm=make_mock_complaint_llm(),
                emergency_llm=make_mock_emergency_llm(),
            )

        with pytest.raises(ValueError, match="property_id"):
            run_complaint_workflow(
                "Tap is leaking.",
                property_id="",
                complaint_llm=make_mock_complaint_llm(),
                emergency_llm=make_mock_emergency_llm(),
            )


class TestComplaintWorkflowWithMockedLLMs:
    """End-to-end offline workflow tests using test-only mocked LLM clients."""

    def test_workflow_produces_expected_state_and_final_result(self) -> None:
        result = run_complaint_workflow(
            "Paint is peeling on the bedroom wall.",
            complaint_id="CMP-100",
            property_id="PROP-200",
            complaint_llm=make_mock_complaint_llm(),
            emergency_llm=make_mock_emergency_llm(),
        )

        assert result["complaint_id"] == "CMP-100"
        assert result["property_id"] == "PROP-200"
        assert isinstance(result["complaint_analysis"], ComplaintAnalysis)
        assert isinstance(result["emergency_assessment"], EmergencyAssessment)
        assert isinstance(result["final_result"], dict)

    @pytest.mark.parametrize(
        ("complaint_text", "expected_issue_type"),
        [
            ("Sparks are coming out of the kitchen outlet with a burning smell!", "electrical"),
            ("Water is flooding the living room floor from a burst pipe.", "plumbing"),
        ],
    )
    def test_tier1_critical_complaint_returns_safety_guidance_and_escalation(
        self,
        complaint_text: str,
        expected_issue_type: str,
    ) -> None:
        result = run_complaint_workflow(
            complaint_text,
            complaint_id="CMP-T1",
            property_id="PROP-01",
            complaint_llm=make_mock_complaint_llm(),
            emergency_llm=make_mock_emergency_llm(),
        )

        analysis = result["complaint_analysis"]
        assessment = result["emergency_assessment"]
        final_result = result["final_result"]

        assert analysis is not None
        assert analysis.issue_type == expected_issue_type
        assert analysis.safety_risk is True

        assert assessment is not None
        assert assessment.is_emergency is True
        assert assessment.severity == "critical"
        assert assessment.escalation_required is True
        assert "local emergency services" in assessment.immediate_safety_guidance.lower()

        assert result["emergency_escalation_required"] is True
        assert final_result is not None
        assert final_result["tier"] == "Tier 1 - Critical"
        assert final_result["emergency_escalation_required"] is True
        assert final_result["owner_manager_notification_required"] is True
        assert final_result["technician_response_required"] == "immediate_emergency_response"
        assert (
            final_result["immediate_safety_guidance"]
            == assessment.immediate_safety_guidance
        )

    def test_tier2_urgent_complaint_avoids_tier1_escalation(self) -> None:
        result = run_complaint_workflow(
            "The bedroom AC failed and is not cooling at all.",
            complaint_id="CMP-T2",
            property_id="PROP-02",
            complaint_llm=make_mock_complaint_llm(),
            emergency_llm=make_mock_emergency_llm(),
        )

        analysis = result["complaint_analysis"]
        assessment = result["emergency_assessment"]
        final_result = result["final_result"]

        assert analysis is not None
        assert analysis.issue_type == "hvac"

        assert assessment is not None
        assert assessment.is_emergency is False
        assert assessment.severity == "urgent"
        assert assessment.escalation_required is False

        assert result["emergency_escalation_required"] is False
        assert final_result is not None
        assert final_result["tier"] == "Tier 2 - Urgent"
        assert final_result["emergency_escalation_required"] is False
        assert final_result["owner_manager_notification_required"] is True
        assert final_result["technician_response_required"] == "urgent"

    def test_tier3_routine_complaint_returns_routine_assessment(self) -> None:
        result = run_complaint_workflow(
            "The kitchen cabinet has a loose handle.",
            complaint_id="CMP-T3",
            property_id="PROP-03",
            complaint_llm=make_mock_complaint_llm(),
            emergency_llm=make_mock_emergency_llm(),
        )

        analysis = result["complaint_analysis"]
        assessment = result["emergency_assessment"]
        final_result = result["final_result"]

        assert analysis is not None
        assert analysis.severity == "routine"

        assert assessment is not None
        assert assessment.is_emergency is False
        assert assessment.severity == "routine"
        assert assessment.escalation_required is False

        assert result["emergency_escalation_required"] is False
        assert final_result is not None
        assert final_result["tier"] == "Tier 3 - Routine"
        assert final_result["emergency_escalation_required"] is False
        assert final_result["owner_manager_notification_required"] is True
        assert final_result["technician_response_required"] == "routine"


class TestComplaintWorkflowAgentConnectionAndErrors:
    """Tests verifying data flow between agents and structured error handling."""

    def test_complaint_flows_through_both_agents_with_context(self) -> None:
        expected_analysis = ComplaintAnalysis(
            issue_type="plumbing",
            severity="urgent",
            required_skill="plumber",
            safety_risk=False,
            confidence=0.91,
            recommended_action="Schedule urgent plumber inspection.",
        )
        expected_assessment = EmergencyAssessment(
            is_emergency=False,
            emergency_type=None,
            severity="urgent",
            immediate_safety_guidance="Keep area dry and schedule urgent plumbing repair.",
            escalation_required=False,
            confidence=0.89,
        )

        complaint_structured = MagicMock()
        complaint_structured.invoke.return_value = expected_analysis
        complaint_llm = MagicMock()
        complaint_llm.with_structured_output.return_value = complaint_structured

        emergency_structured = MagicMock()
        emergency_structured.invoke.return_value = expected_assessment
        emergency_llm = MagicMock()
        emergency_llm.with_structured_output.return_value = emergency_structured

        result = run_complaint_workflow(
            "Water heater is not producing hot water.",
            complaint_id="CMP-CTX",
            property_id="PROP-99",
            complaint_llm=complaint_llm,
            emergency_llm=emergency_llm,
        )

        complaint_llm.with_structured_output.assert_called_once_with(ComplaintAnalysis)
        emergency_llm.with_structured_output.assert_called_once_with(EmergencyAssessment)

        emergency_messages = emergency_structured.invoke.call_args[0][0]
        emergency_prompt_text = emergency_messages[1].content
        assert "Water heater is not producing hot water." in emergency_prompt_text
        assert "issue_type: plumbing" in emergency_prompt_text
        assert "required_skill: plumber" in emergency_prompt_text

        assert result["complaint_analysis"] == expected_analysis
        assert result["emergency_assessment"] == expected_assessment
        assert result["final_result"]["complaint_analysis"]["issue_type"] == "plumbing"
        assert result["final_result"]["emergency_assessment"]["severity"] == "urgent"
        assert result["errors"] == []

    def test_missing_config_raises_clear_workflow_error(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setattr("agents.complaint_agent.load_dotenv", lambda **_: False)
        monkeypatch.delenv("GROQ_API_KEY", raising=False)
        monkeypatch.delenv("GROQ_MODEL", raising=False)

        with pytest.raises(ComplaintWorkflowError, match="Complaint analysis failed") as exc_info:
            run_complaint_workflow("Bathroom pipe is leaking.")

        assert isinstance(exc_info.value.__cause__, ComplaintConfigurationError)

    def test_complaint_agent_error_raises_workflow_error(self) -> None:
        complaint_structured = MagicMock()
        complaint_structured.invoke.side_effect = RuntimeError("Groq service unavailable")
        complaint_llm = MagicMock()
        complaint_llm.with_structured_output.return_value = complaint_structured

        emergency_llm = MagicMock()

        with pytest.raises(ComplaintWorkflowError, match="Complaint analysis failed"):
            run_complaint_workflow(
                "AC is not cooling.",
                complaint_llm=complaint_llm,
                emergency_llm=emergency_llm,
            )

        emergency_llm.with_structured_output.assert_not_called()

    def test_emergency_agent_error_raises_workflow_error(self) -> None:
        complaint_structured = MagicMock()
        complaint_structured.invoke.return_value = ComplaintAnalysis(
            issue_type="electrical",
            severity="critical",
            required_skill="licensed_electrician",
            safety_risk=True,
            confidence=0.95,
            recommended_action="Evacuate hazard area and contact emergency support.",
        )
        complaint_llm = MagicMock()
        complaint_llm.with_structured_output.return_value = complaint_structured

        emergency_structured = MagicMock()
        emergency_structured.invoke.side_effect = RuntimeError("Emergency Groq timeout")
        emergency_llm = MagicMock()
        emergency_llm.with_structured_output.return_value = emergency_structured

        with pytest.raises(ComplaintWorkflowError, match="Emergency assessment failed"):
            run_complaint_workflow(
                "Sparks coming from breaker box.",
                complaint_llm=complaint_llm,
                emergency_llm=emergency_llm,
            )


class TestComplaintWorkflowPropertyMemoryIntegration:
    """Tests for Step 11 Property Memory integration into the complaint workflow."""

    def test_workflow_without_property_memory_sets_none_and_works_unchanged(
        self,
    ) -> None:
        result = run_complaint_workflow(
            "The bedroom AC failed and is not cooling at all.",
            complaint_id="CMP-NO-MEM",
            property_id="PROP-10",
            complaint_llm=make_mock_complaint_llm(),
            emergency_llm=make_mock_emergency_llm(),
        )

        assert result["property_memory"] is None
        assert result["final_result"] is not None
        assert result["final_result"]["property_memory"] is None
        assert result["final_result"]["tier"] == "Tier 2 - Urgent"

    def test_relevant_same_property_history_added_to_workflow_and_llm_context(
        self,
    ) -> None:
        passport = create_property_passport("PROP-50")
        prior_wf = run_complaint_workflow(
            "The bedroom AC failed and is not cooling at all.",
            complaint_id="CMP-OLD-1",
            property_id="PROP-50",
            complaint_llm=make_mock_complaint_llm(),
            emergency_llm=make_mock_emergency_llm(),
        )
        passport = add_maintenance_record(passport, prior_wf)

        complaint_structured = MagicMock()
        complaint_structured.invoke.return_value = ComplaintAnalysis(
            issue_type="hvac",
            severity="urgent",
            required_skill="hvac_technician",
            safety_risk=False,
            confidence=0.9,
            recommended_action="Inspect AC unit.",
        )
        complaint_llm = MagicMock()
        complaint_llm.with_structured_output.return_value = complaint_structured

        result = run_complaint_workflow(
            "Living room AC is blowing warm air again.",
            complaint_id="CMP-NEW-1",
            property_id="PROP-50",
            complaint_llm=complaint_llm,
            emergency_llm=make_mock_emergency_llm(),
            property_passport=passport,
        )

        memory = result["property_memory"]
        assert memory is not None
        assert memory["property_id"] == "PROP-50"
        assert memory["record_count"] == 1
        assert memory["recent_complaints"][0]["complaint_id"] == "CMP-OLD-1"
        assert result["final_result"]["property_memory"] == memory

        sent_prompt = complaint_structured.invoke.call_args[0][0][1].content
        assert "CMP-OLD-1" in sent_prompt
        assert "PROP-50" in sent_prompt
        assert "do not treat history as a confirmed root cause" in sent_prompt.lower()

    def test_history_from_different_property_is_never_included(self) -> None:
        other_passport = create_property_passport("PROP-OTHER")
        other_wf = run_complaint_workflow(
            "Paint is peeling on the bedroom wall.",
            complaint_id="CMP-OTHER-1",
            property_id="PROP-OTHER",
            complaint_llm=make_mock_complaint_llm(),
            emergency_llm=make_mock_emergency_llm(),
        )
        other_passport = add_maintenance_record(other_passport, other_wf)

        with pytest.raises(PropertyIsolationError, match="Property isolation violation"):
            run_complaint_workflow(
                "The bedroom AC failed and is not cooling at all.",
                complaint_id="CMP-CUR-1",
                property_id="PROP-TARGET",
                complaint_llm=make_mock_complaint_llm(),
                emergency_llm=make_mock_emergency_llm(),
                property_passport=other_passport,
            )

        with pytest.raises(PropertyIsolationError, match="Property isolation violation"):
            run_complaint_workflow(
                "The bedroom AC failed and is not cooling at all.",
                complaint_id="CMP-CUR-2",
                property_id="PROP-TARGET",
                complaint_llm=make_mock_complaint_llm(),
                emergency_llm=make_mock_emergency_llm(),
                property_memory={"property_id": "PROP-OTHER", "record_count": 1},
            )

    def test_possible_recurring_issue_passed_as_unconfirmed_context_only(
        self,
    ) -> None:
        passport = create_property_passport("PROP-75")
        wf_1 = run_complaint_workflow(
            "The bedroom AC failed and is not cooling at all.",
            complaint_id="CMP-75-1",
            property_id="PROP-75",
            complaint_llm=make_mock_complaint_llm(),
            emergency_llm=make_mock_emergency_llm(),
        )
        wf_2 = run_complaint_workflow(
            "The living room AC is not cooling properly.",
            complaint_id="CMP-75-2",
            property_id="PROP-75",
            complaint_llm=make_mock_complaint_llm(),
            emergency_llm=make_mock_emergency_llm(),
        )
        passport = add_maintenance_record(passport, wf_1)
        passport = add_maintenance_record(passport, wf_2)

        complaint_structured = MagicMock()
        complaint_structured.invoke.return_value = ComplaintAnalysis(
            issue_type="hvac",
            severity="urgent",
            required_skill="hvac_technician",
            safety_risk=False,
            confidence=0.92,
            recommended_action="Schedule HVAC diagnostic.",
        )
        complaint_llm = MagicMock()
        complaint_llm.with_structured_output.return_value = complaint_structured

        result = run_complaint_workflow(
            "AC is making noise and not cooling.",
            complaint_id="CMP-75-3",
            property_id="PROP-75",
            complaint_llm=complaint_llm,
            emergency_llm=make_mock_emergency_llm(),
            property_passport=passport,
        )

        memory = result["property_memory"]
        assert memory is not None
        assert len(memory["recurring_issues"]) == 1
        assert memory["recurring_issues"][0]["root_cause_confirmed"] is False
        assert memory["emergency_resolved_by_history"] is False

        sent_prompt = complaint_structured.invoke.call_args[0][0][1].content
        assert "possible_recurring_issue" in sent_prompt
        assert "root_cause_confirmed=False" in sent_prompt

    def test_tier1_emergency_preserved_despite_routine_property_history(self) -> None:
        passport = create_property_passport("PROP-88")
        routine_1 = run_complaint_workflow(
            "Paint is peeling on the bedroom wall.",
            complaint_id="CMP-88-1",
            property_id="PROP-88",
            complaint_llm=make_mock_complaint_llm(),
            emergency_llm=make_mock_emergency_llm(),
        )
        routine_2 = run_complaint_workflow(
            "The kitchen cabinet has a loose handle.",
            complaint_id="CMP-88-2",
            property_id="PROP-88",
            complaint_llm=make_mock_complaint_llm(),
            emergency_llm=make_mock_emergency_llm(),
        )
        passport = add_maintenance_record(passport, routine_1)
        passport = add_maintenance_record(passport, routine_2)

        result = run_complaint_workflow(
            "Water is flooding the living room floor from a burst pipe.",
            complaint_id="CMP-88-3",
            property_id="PROP-88",
            complaint_llm=make_mock_complaint_llm(),
            emergency_llm=make_mock_emergency_llm(),
            property_passport=passport,
        )

        assert result["property_memory"] is not None
        assert result["property_memory"]["record_count"] == 2
        assert result["emergency_assessment"] is not None
        assert result["emergency_assessment"].is_emergency is True
        assert result["emergency_assessment"].severity == "critical"
        assert result["emergency_escalation_required"] is True
        assert result["final_result"]["tier"] == "Tier 1 - Critical"
        assert "local emergency services" in result["final_result"]["immediate_safety_guidance"].lower()


class TestComplaintWorkflowPredictiveMaintenanceIntegration:
    """Tests for Step 13 optional Predictive Maintenance integration."""

    @staticmethod
    def _build_recurring_hvac_passport(property_id: str = "PROP-PM-1"):
        passport = create_property_passport(property_id)
        wf_1 = run_complaint_workflow(
            "The bedroom AC failed and is not cooling at all.",
            complaint_id="CMP-PM-1",
            property_id=property_id,
            complaint_llm=make_mock_complaint_llm(),
            emergency_llm=make_mock_emergency_llm(),
        )
        wf_2 = run_complaint_workflow(
            "The living room AC is not cooling properly.",
            complaint_id="CMP-PM-2",
            property_id=property_id,
            complaint_llm=make_mock_complaint_llm(),
            emergency_llm=make_mock_emergency_llm(),
        )
        passport = add_maintenance_record(passport, wf_1)
        passport = add_maintenance_record(passport, wf_2)
        return passport

    def test_predictive_analysis_skipped_when_no_passport_supplied(self) -> None:
        result = run_complaint_workflow(
            "The bedroom AC failed and is not cooling at all.",
            complaint_id="CMP-SKIP-1",
            property_id="PROP-SKIP-1",
            complaint_llm=make_mock_complaint_llm(),
            emergency_llm=make_mock_emergency_llm(),
            enable_predictive_maintenance=True,
        )

        final_result = result["final_result"]
        assert final_result is not None
        assert final_result["predictive_maintenance_status"] == "skipped"
        assert final_result["predictive_maintenance"] is None
        assert final_result["predictive_maintenance_error"] is None
        assert result["errors"] == []

    def test_predictive_analysis_skipped_when_disabled_by_default(self) -> None:
        passport = self._build_recurring_hvac_passport("PROP-PM-DEF")

        result = run_complaint_workflow(
            "AC is making noise again.",
            complaint_id="CMP-SKIP-2",
            property_id="PROP-PM-DEF",
            complaint_llm=make_mock_complaint_llm(),
            emergency_llm=make_mock_emergency_llm(),
            property_passport=passport,
        )

        final_result = result["final_result"]
        assert final_result is not None
        assert final_result["property_memory"]["record_count"] == 2
        assert final_result["predictive_maintenance_status"] == "skipped"
        assert final_result["predictive_maintenance"] is None
        assert final_result["predictive_maintenance_error"] is None

    def test_predictive_analysis_runs_when_enabled_with_matching_passport(self) -> None:
        passport = self._build_recurring_hvac_passport("PROP-PM-ON")
        passport_snapshot = passport.model_copy(deep=True)

        result = run_complaint_workflow(
            "AC is blowing warm air again.",
            complaint_id="CMP-PM-3",
            property_id="PROP-PM-ON",
            complaint_llm=make_mock_complaint_llm(),
            emergency_llm=make_mock_emergency_llm(),
            property_passport=passport,
            enable_predictive_maintenance=True,
            predictive_llm=make_mock_predictive_llm(),
        )

        assert passport == passport_snapshot

        final_result = result["final_result"]
        assert final_result is not None
        assert final_result["predictive_maintenance_status"] == "completed"
        assert final_result["predictive_maintenance_error"] is None

        pm_report = final_result["predictive_maintenance"]
        assert pm_report is not None
        assert pm_report["property_id"] == "PROP-PM-ON"
        assert pm_report["analyzed_record_count"] == 2
        assert pm_report["repair_job_created"] is False
        assert pm_report["technician_dispatched"] is False
        assert pm_report["approval_granted"] is False
        assert pm_report["passport_mutated"] is False
        assert len(pm_report["recommendations"]) == 1
        rec = pm_report["recommendations"][0]
        assert rec["issue_type"] == "hvac"
        assert rec["is_cause_confirmed"] is False
        assert rec["supporting_complaint_ids"] == ["CMP-PM-1", "CMP-PM-2"]

    def test_property_id_mismatch_raises_isolation_error_when_predictive_enabled(
        self,
    ) -> None:
        other_passport = self._build_recurring_hvac_passport("PROP-OTHER-PM")

        with pytest.raises(PropertyIsolationError, match="Property isolation violation"):
            run_complaint_workflow(
                "The bedroom AC failed and is not cooling at all.",
                complaint_id="CMP-PM-ISO",
                property_id="PROP-TARGET-PM",
                complaint_llm=make_mock_complaint_llm(),
                emergency_llm=make_mock_emergency_llm(),
                property_passport=other_passport,
                enable_predictive_maintenance=True,
                predictive_llm=make_mock_predictive_llm(),
            )

    def test_predictive_failure_does_not_suppress_complaint_or_emergency_assessment(
        self,
    ) -> None:
        passport = self._build_recurring_hvac_passport("PROP-PM-FAIL")

        predictive_structured = MagicMock()
        predictive_structured.invoke.side_effect = RuntimeError("Predictive Groq down")
        predictive_llm = MagicMock()
        predictive_llm.with_structured_output.return_value = predictive_structured

        result = run_complaint_workflow(
            "Water is flooding the living room floor from a burst pipe.",
            complaint_id="CMP-PM-FAIL-1",
            property_id="PROP-PM-FAIL",
            complaint_llm=make_mock_complaint_llm(),
            emergency_llm=make_mock_emergency_llm(),
            property_passport=passport,
            enable_predictive_maintenance=True,
            predictive_llm=predictive_llm,
        )

        assert result["complaint_analysis"] is not None
        assert result["complaint_analysis"].issue_type == "plumbing"
        assert result["emergency_assessment"] is not None
        assert result["emergency_assessment"].is_emergency is True
        assert result["emergency_escalation_required"] is True

        final_result = result["final_result"]
        assert final_result is not None
        assert final_result["tier"] == "Tier 1 - Critical"
        assert "local emergency services" in final_result["immediate_safety_guidance"].lower()
        assert final_result["predictive_maintenance_status"] == "failed"
        assert final_result["predictive_maintenance"] is None
        assert "Predictive Groq down" in final_result["predictive_maintenance_error"]
        assert len(result["errors"]) == 1
        assert "Predictive maintenance analysis failed" in result["errors"][0]

    def test_tier1_complaint_remains_tier1_when_predictive_maintenance_enabled(
        self,
    ) -> None:
        passport = create_property_passport("PROP-PM-T1")
        routine_wf = run_complaint_workflow(
            "Paint is peeling on the bedroom wall.",
            complaint_id="CMP-PM-R1",
            property_id="PROP-PM-T1",
            complaint_llm=make_mock_complaint_llm(),
            emergency_llm=make_mock_emergency_llm(),
        )
        passport = add_maintenance_record(passport, routine_wf)

        result = run_complaint_workflow(
            "Sparks are coming out of the kitchen outlet with a burning smell!",
            complaint_id="CMP-PM-T1-CUR",
            property_id="PROP-PM-T1",
            complaint_llm=make_mock_complaint_llm(),
            emergency_llm=make_mock_emergency_llm(),
            property_passport=passport,
            enable_predictive_maintenance=True,
            predictive_llm=make_mock_predictive_llm(),
        )

        assert result["emergency_assessment"] is not None
        assert result["emergency_assessment"].is_emergency is True
        assert result["emergency_assessment"].severity == "critical"
        assert result["emergency_escalation_required"] is True
        assert result["final_result"]["tier"] == "Tier 1 - Critical"
        assert result["final_result"]["predictive_maintenance_status"] == "completed"
        assert result["final_result"]["predictive_maintenance"]["active_emergencies_unaffected"] is True


class _FixedLLM:
    def __init__(self, payload):
        self._payload = payload

    def with_structured_output(self, _schema):
        return self

    def invoke(self, _messages):
        return self._payload


class TestTierClassificationScenariosAtoH:
    """Workflow integration tests covering Booking 12 mismatch, water-electrical boundaries, and agent disagreement."""

    def test_scenario_a_to_f_workflow_classification_boundaries(self) -> None:
        # Scenario A: Total absence -> Tier 3 Routine
        res_a = run_complaint_workflow(
            "There is no water leakage near the switchboard.",
            complaint_id="CMP-A",
            property_id="PROP-A",
            complaint_llm=_FixedLLM(
                ComplaintAnalysis(
                    issue_type="plumbing",
                    severity="routine",
                    required_skill="plumber",
                    safety_risk=False,
                    confidence=0.90,
                    recommended_action="Log inspection if needed.",
                )
            ),
            emergency_llm=_FixedLLM(
                EmergencyAssessment(
                    is_emergency=False,
                    emergency_type=None,
                    severity="routine",
                    immediate_safety_guidance="No leakage present.",
                    escalation_required=False,
                    confidence=0.92,
                )
            ),
        )
        assert res_a["final_result"]["tier"] == "Tier 3 - Routine"
        assert res_a["emergency_escalation_required"] is False

        # Scenario B (Booking 12): Severity attenuation near electrical switchboard -> Tier 2 Urgent
        res_b = run_complaint_workflow(
            "Water is not leaking heavily from the ceiling near the electrical switchboard.",
            complaint_id="CMP-B",
            property_id="PROP-B",
            complaint_llm=_FixedLLM(
                ComplaintAnalysis(
                    issue_type="plumbing",
                    severity="urgent",
                    required_skill="plumber",
                    safety_risk=True,
                    confidence=0.70,
                    recommended_action="Inspect ceiling leak near switchboard urgently.",
                )
            ),
            emergency_llm=_FixedLLM(
                EmergencyAssessment(
                    is_emergency=True,
                    emergency_type="water_near_electrical_hazard",
                    severity="critical",
                    immediate_safety_guidance="Evacuate.",
                    escalation_required=True,
                    confidence=0.70,
                )
            ),
        )
        assert res_b["final_result"]["tier"] == "Tier 2 - Urgent"
        assert res_b["emergency_assessment"].severity == "urgent"
        assert res_b["emergency_escalation_required"] is False

        # Scenario C: Minor dripping tap -> Tier 3 Routine
        res_c = run_complaint_workflow(
            "A tap is dripping slowly in the bathroom.",
            complaint_id="CMP-C",
            property_id="PROP-C",
            complaint_llm=_FixedLLM(
                ComplaintAnalysis(
                    issue_type="plumbing",
                    severity="routine",
                    required_skill="plumber",
                    safety_risk=False,
                    confidence=0.92,
                    recommended_action="Schedule routine tap washer replacement.",
                )
            ),
            emergency_llm=_FixedLLM(
                EmergencyAssessment(
                    is_emergency=False,
                    emergency_type=None,
                    severity="routine",
                    immediate_safety_guidance="Schedule routine plumbing repair.",
                    escalation_required=False,
                    confidence=0.92,
                )
            ),
        )
        assert res_c["final_result"]["tier"] == "Tier 3 - Routine"

        # Scenario D: Significant continuous kitchen pipe leak -> Tier 2 Urgent
        res_d = run_complaint_workflow(
            "Kitchen pipe is leaking continuously.",
            complaint_id="CMP-D",
            property_id="PROP-D",
            complaint_llm=_FixedLLM(
                ComplaintAnalysis(
                    issue_type="plumbing",
                    severity="urgent",
                    required_skill="plumber",
                    safety_risk=False,
                    confidence=0.90,
                    recommended_action="Shut isolation valve and dispatch plumber urgently.",
                )
            ),
            emergency_llm=_FixedLLM(
                EmergencyAssessment(
                    is_emergency=False,
                    emergency_type=None,
                    severity="urgent",
                    immediate_safety_guidance="Shut off kitchen valve and schedule urgent repair.",
                    escalation_required=False,
                    confidence=0.88,
                )
            ),
        )
        assert res_d["final_result"]["tier"] == "Tier 2 - Urgent"

        # Scenarios E & F: Direct live socket contact / visible sparks -> Tier 1 Critical
        for text in (
            "Water is leaking directly onto a live electrical socket.",
            "Water is dripping into the switchboard and sparks are visible.",
        ):
            res_t1 = run_complaint_workflow(
                text,
                complaint_id="CMP-EF",
                property_id="PROP-EF",
                complaint_llm=_FixedLLM(
                    ComplaintAnalysis(
                        issue_type="electrical",
                        severity="routine",
                        required_skill="electrician",
                        safety_risk=False,
                        confidence=0.50,
                        recommended_action="Check fixture.",
                    )
                ),
                emergency_llm=_FixedLLM(
                    EmergencyAssessment(
                        is_emergency=False,
                        emergency_type=None,
                        severity="routine",
                        immediate_safety_guidance="Routine visit.",
                        escalation_required=False,
                        confidence=0.50,
                    )
                ),
            )
            assert res_t1["final_result"]["tier"] == "Tier 1 - Critical"
            assert res_t1["emergency_escalation_required"] is True

    def test_scenario_g_and_h_agent_disagreement_and_critical_overclassification_preserve_tier2(
        self,
    ) -> None:
        # Scenario G: ComplaintAnalysis urgent + safety_risk=True, EmergencyAssessment routine -> Tier 2 preserved
        disagreement = run_complaint_workflow(
            "Kitchen sink drain is leaking steadily into the lower cabinet.",
            complaint_id="CMP-G",
            property_id="PROP-G",
            complaint_llm=_FixedLLM(
                ComplaintAnalysis(
                    issue_type="plumbing",
                    severity="urgent",
                    required_skill="plumber",
                    safety_risk=True,
                    confidence=0.84,
                    recommended_action="Dispatch plumber promptly to prevent cabinet water damage.",
                )
            ),
            emergency_llm=_FixedLLM(
                EmergencyAssessment(
                    is_emergency=False,
                    emergency_type=None,
                    severity="routine",
                    immediate_safety_guidance="Schedule routine inspection.",
                    escalation_required=False,
                    confidence=0.80,
                )
            ),
        )
        assert disagreement["final_result"]["tier"] == "Tier 2 - Urgent"
        assert disagreement["emergency_escalation_required"] is False

        # Negated complaint does NOT falsely promote to Tier 2 even if ComplaintAnalysis says urgent
        negated_a = run_complaint_workflow(
            "There is no water leakage near the switchboard.",
            complaint_id="CMP-A-NEG",
            property_id="PROP-A-NEG",
            complaint_llm=_FixedLLM(
                ComplaintAnalysis(
                    issue_type="plumbing",
                    severity="urgent",
                    required_skill="plumber",
                    safety_risk=True,
                    confidence=0.60,
                    recommended_action="Check if needed.",
                )
            ),
            emergency_llm=_FixedLLM(
                EmergencyAssessment(
                    is_emergency=False,
                    emergency_type=None,
                    severity="routine",
                    immediate_safety_guidance="No active leak.",
                    escalation_required=False,
                    confidence=0.90,
                )
            ),
        )
        assert negated_a["final_result"]["tier"] == "Tier 3 - Routine"

        # Scenario H: Unmatched critical LLM overclassification on active urgent plumbing -> Tier 2 (not routine, not Tier 1)
        over_critical = run_complaint_workflow(
            "Water pipe in kitchen is leaking continuously with spreading moisture.",
            complaint_id="CMP-H",
            property_id="PROP-H",
            complaint_llm=_FixedLLM(
                ComplaintAnalysis(
                    issue_type="plumbing",
                    severity="critical",
                    required_skill="plumber",
                    safety_risk=True,
                    confidence=0.75,
                    recommended_action="Shut valve and dispatch plumber urgently.",
                )
            ),
            emergency_llm=_FixedLLM(
                EmergencyAssessment(
                    is_emergency=True,
                    emergency_type="water_near_electrical_hazard",
                    severity="critical",
                    immediate_safety_guidance="Evacuate building.",
                    escalation_required=True,
                    confidence=0.60,
                )
            ),
        )
        assert over_critical["final_result"]["tier"] == "Tier 2 - Urgent"
        assert over_critical["emergency_escalation_required"] is False

