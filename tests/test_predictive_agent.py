"""Unit tests for Step 12: Predictive Maintenance Agent."""

from unittest.mock import MagicMock

import pytest

from agents.predictive_agent import (
    PredictiveConfigurationError,
    PredictiveMaintenanceAnalysisError,
    PredictiveMaintenanceDataError,
    PredictiveMaintenanceRecommendation,
    PredictiveMaintenanceReport,
    analyze_predictive_maintenance,
)
from tests.conftest import (
    make_mock_complaint_llm,
    make_mock_emergency_llm,
    make_mock_predictive_llm,
)
from workflows.approval_workflow import run_owner_approval_workflow
from workflows.complaint_workflow import run_complaint_workflow
from workflows.property_memory_workflow import (
    PropertyIsolationError,
    add_maintenance_record,
    create_property_passport,
)
from workflows.repair_job_workflow import create_repair_job, transition_repair_job
from workflows.repair_verification_workflow import verify_repair


def _build_hvac_passport(property_id: str = "PROP-300"):
    passport = create_property_passport(property_id)
    wf_1 = run_complaint_workflow(
        "The bedroom AC failed and is not cooling at all.",
        complaint_id="CMP-301",
        property_id=property_id,
        complaint_llm=make_mock_complaint_llm(),
        emergency_llm=make_mock_emergency_llm(),
    )
    wf_2 = run_complaint_workflow(
        "The living room AC is not cooling properly.",
        complaint_id="CMP-302",
        property_id=property_id,
        complaint_llm=make_mock_complaint_llm(),
        emergency_llm=make_mock_emergency_llm(),
    )
    passport = add_maintenance_record(passport, wf_1)
    passport = add_maintenance_record(passport, wf_2)
    return passport


class TestPredictiveMaintenanceValidationAndIsolation:
    """Tests for empty history, validation, and strict property isolation."""

    def test_invalid_passport_raises_data_error(self) -> None:
        with pytest.raises(PredictiveMaintenanceDataError, match="PropertyPassport"):
            analyze_predictive_maintenance("not-a-passport", llm=make_mock_predictive_llm())  # type: ignore[arg-type]

    def test_empty_property_history_produces_no_unsupported_predictions(self) -> None:
        passport = create_property_passport("PROP-EMPTY")
        llm_mock = MagicMock()

        report = analyze_predictive_maintenance(passport, llm=llm_mock)

        assert isinstance(report, PredictiveMaintenanceReport)
        assert report.property_id == "PROP-EMPTY"
        assert report.analyzed_record_count == 0
        assert report.recommendations == []
        assert report.repair_job_created is False
        assert report.technician_dispatched is False
        assert report.approval_granted is False
        assert report.passport_mutated is False
        llm_mock.with_structured_output.assert_not_called()

    def test_property_id_mismatch_is_rejected(self) -> None:
        passport = _build_hvac_passport("PROP-A")

        with pytest.raises(PropertyIsolationError, match="Property isolation violation"):
            analyze_predictive_maintenance(
                passport,
                property_id="PROP-B",
                llm=make_mock_predictive_llm(),
            )

    def test_different_properties_histories_are_never_combined(self) -> None:
        passport_a = _build_hvac_passport("PROP-A")

        passport_b = create_property_passport("PROP-B")
        wf_b = run_complaint_workflow(
            "Paint is peeling on the bedroom wall.",
            complaint_id="CMP-B1",
            property_id="PROP-B",
            complaint_llm=make_mock_complaint_llm(),
            emergency_llm=make_mock_emergency_llm(),
        )
        passport_b = add_maintenance_record(passport_b, wf_b)

        report_a = analyze_predictive_maintenance(
            passport_a, property_id="PROP-A", llm=make_mock_predictive_llm()
        )
        report_b = analyze_predictive_maintenance(
            passport_b, property_id="PROP-B", llm=make_mock_predictive_llm()
        )

        assert len(report_a.recommendations) == 1
        assert report_a.recommendations[0].property_id == "PROP-A"
        assert report_a.recommendations[0].supporting_complaint_ids == ["CMP-301", "CMP-302"]
        assert report_b.recommendations == []


class TestPredictiveMaintenanceMockedLLMBehavior:
    """Tests for deterministic mocked-LLM predictive analysis and grounding."""

    def test_repeated_records_produce_grounded_unconfirmed_recommendation(self) -> None:
        passport = _build_hvac_passport("PROP-301")
        passport_snapshot = passport.model_copy(deep=True)

        report_1 = analyze_predictive_maintenance(
            passport, llm=make_mock_predictive_llm()
        )
        report_2 = analyze_predictive_maintenance(
            passport, llm=make_mock_predictive_llm()
        )

        assert report_1 == report_2
        assert passport == passport_snapshot
        assert report_1.analyzed_record_count == 2
        assert len(report_1.recommendations) == 1

        rec = report_1.recommendations[0]
        assert isinstance(rec, PredictiveMaintenanceRecommendation)
        assert rec.property_id == "PROP-301"
        assert rec.issue_type == "hvac"
        assert rec.risk_level == "medium"
        assert rec.cause_status == "suspected"
        assert rec.is_cause_confirmed is False
        assert rec.is_future_failure_certain is False
        assert rec.supporting_complaint_ids == ["CMP-301", "CMP-302"]
        assert any("CMP-301" in ev for ev in rec.supporting_evidence)
        assert any("CMP-302" in ev for ev in rec.supporting_evidence)
        assert "unconfirmed" in rec.suggested_preventive_action.lower()

        assert report_1.active_emergencies_unaffected is True
        assert report_1.repair_job_created is False
        assert report_1.technician_dispatched is False
        assert report_1.approval_granted is False
        assert report_1.passport_mutated is False

    def test_rejected_verification_and_critical_history_raise_high_risk_recommendation(
        self,
    ) -> None:
        passport = create_property_passport("PROP-302")
        wf_critical = run_complaint_workflow(
            "Water is flooding the living room floor from a burst pipe.",
            complaint_id="CMP-CRIT-1",
            property_id="PROP-302",
            complaint_llm=make_mock_complaint_llm(),
            emergency_llm=make_mock_emergency_llm(),
        )
        approval = run_owner_approval_workflow(
            wf_critical,
            owner_contact={"email": "owner@example.com"},
            approval_decision="approved",
        )
        job = create_repair_job(wf_critical, approval_result=approval)
        job = transition_repair_job(job, "scheduled")
        job = transition_repair_job(job, "in_progress")
        job = transition_repair_job(job, "completed")
        verification = verify_repair(
            job,
            repair_evidence={"repair_description": "Temporary clamp applied."},
            tenant_confirmation="rejected",
        )
        passport = add_maintenance_record(
            passport,
            wf_critical,
            approval_result=approval,
            repair_job=job,
            verification_result=verification,
        )

        report = analyze_predictive_maintenance(
            passport, llm=make_mock_predictive_llm()
        )
        assert len(report.recommendations) == 1
        rec = report.recommendations[0]
        assert rec.risk_level == "high"
        assert rec.issue_type == "plumbing"
        assert rec.is_cause_confirmed is False
        assert rec.supporting_complaint_ids == ["CMP-CRIT-1"]


class TestPredictiveMaintenanceGroqHandling:
    """Tests for Groq configuration, structured output validation, grounding, and errors."""

    def test_missing_config_raises_clear_error(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setattr("agents.predictive_agent.load_dotenv", lambda **_: False)
        monkeypatch.delenv("GROQ_API_KEY", raising=False)
        monkeypatch.delenv("GROQ_MODEL", raising=False)

        passport = _build_hvac_passport("PROP-400")

        with pytest.raises(PredictiveConfigurationError, match="GROQ_API_KEY"):
            analyze_predictive_maintenance(passport)

    def test_injected_llm_validated_against_schema(self) -> None:
        passport = _build_hvac_passport("PROP-401")
        expected = PredictiveMaintenanceReport(
            property_id="PROP-401",
            analyzed_record_count=2,
            recommendations=[
                PredictiveMaintenanceRecommendation(
                    property_id="PROP-401",
                    issue_type="hvac",
                    maintenance_pattern="recurring_hvac_complaints",
                    supporting_evidence=[
                        "Complaint CMP-301: AC not cooling",
                        "Complaint CMP-302: AC not cooling",
                    ],
                    supporting_complaint_ids=["CMP-301", "CMP-302"],
                    risk_level="medium",
                    suggested_preventive_action="Schedule preventive HVAC check; cause unconfirmed.",
                )
            ],
        )

        structured_mock = MagicMock()
        structured_mock.invoke.return_value = expected
        llm_mock = MagicMock()
        llm_mock.with_structured_output.return_value = structured_mock

        report = analyze_predictive_maintenance(passport, llm=llm_mock)

        assert report == expected
        llm_mock.with_structured_output.assert_called_once_with(
            PredictiveMaintenanceReport
        )

    def test_llm_hallucinated_complaint_id_is_rejected(self) -> None:
        passport = _build_hvac_passport("PROP-402")
        hallucinated = PredictiveMaintenanceReport(
            property_id="PROP-402",
            analyzed_record_count=2,
            recommendations=[
                PredictiveMaintenanceRecommendation(
                    property_id="PROP-402",
                    issue_type="hvac",
                    maintenance_pattern="recurring_hvac_complaints",
                    supporting_evidence=["Complaint CMP-FAKE: invented record"],
                    supporting_complaint_ids=["CMP-FAKE"],
                    risk_level="medium",
                    suggested_preventive_action="Check HVAC.",
                )
            ],
        )

        structured_mock = MagicMock()
        structured_mock.invoke.return_value = hallucinated
        llm_mock = MagicMock()
        llm_mock.with_structured_output.return_value = structured_mock

        with pytest.raises(
            PredictiveMaintenanceAnalysisError,
            match="ungrounded complaint_ids",
        ):
            analyze_predictive_maintenance(passport, llm=llm_mock)

    def test_llm_invocation_error_raises_analysis_error(self) -> None:
        passport = _build_hvac_passport("PROP-403")

        structured_mock = MagicMock()
        structured_mock.invoke.side_effect = RuntimeError("Groq connection error")
        llm_mock = MagicMock()
        llm_mock.with_structured_output.return_value = structured_mock

        with pytest.raises(
            PredictiveMaintenanceAnalysisError,
            match="Failed to generate predictive maintenance report",
        ):
            analyze_predictive_maintenance(passport, llm=llm_mock)
