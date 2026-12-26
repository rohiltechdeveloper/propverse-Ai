"""Mocked Groq integration tests verifying configuration, error handling, and safety guards."""

from unittest.mock import MagicMock

import pytest

from agents.complaint_agent import (
    ComplaintAnalysisError,
    ComplaintConfigurationError,
    analyze_complaint,
)
from agents.emergency_agent import (
    EmergencyAssessmentError,
    EmergencyConfigurationError,
    assess_emergency,
)
from agents.llm_config import (
    DEFAULT_MAX_COMPLETION_TOKENS,
    GROQ_BASE_URL,
    create_groq_llm,
)
from agents.predictive_agent import (
    PredictiveConfigurationError,
    PredictiveMaintenanceAnalysisError,
    PredictiveMaintenanceReport,
    analyze_predictive_maintenance,
)
from agents.technician_agent import (
    TechnicianConfigurationError,
    TechnicianMatchingError,
    match_technicians,
)
from schemas.complaint_schema import ComplaintAnalysis
from schemas.emergency_schema import EmergencyAssessment
from tests.conftest import (
    make_mock_complaint_llm,
    make_mock_emergency_llm,
    make_mock_predictive_llm,
)
from workflows.complaint_workflow import run_complaint_workflow
from workflows.property_maintenance_workflow import run_property_maintenance_workflow
from workflows.property_memory_workflow import add_maintenance_record, create_property_passport


def _make_mock_chat_openai_factory(
    return_value: object, *, side_effect: Exception | None = None
):
    structured = MagicMock()
    if side_effect is not None:
        structured.invoke.side_effect = side_effect
    else:
        structured.invoke.return_value = return_value

    instance = MagicMock()
    instance.with_structured_output.return_value = structured
    cls_mock = MagicMock(return_value=instance)
    return cls_mock, instance, structured


class TestGroqConfigurationAndCalling:
    """Verify all LLM-based agents connect to Groq via the centralized factory."""

    def test_all_agents_use_groq_base_url_and_env_config(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setenv("GROQ_API_KEY", "gsk_test_fake_key")
        monkeypatch.setenv("GROQ_MODEL", "openai/gpt-oss-20b")
        monkeypatch.delenv("GROQ_MAX_COMPLETION_TOKENS", raising=False)

        expected_analysis = ComplaintAnalysis(
            issue_type="plumbing",
            severity="urgent",
            required_skill="plumber",
            safety_risk=False,
            confidence=0.92,
            recommended_action="Dispatch plumber.",
        )
        c_cls, _, c_structured = _make_mock_chat_openai_factory(expected_analysis)
        monkeypatch.setattr("agents.complaint_agent.ChatOpenAI", c_cls)

        analysis = analyze_complaint("Kitchen sink pipe is leaking.")
        assert analysis == expected_analysis
        c_cls.assert_called_once_with(
            model="openai/gpt-oss-20b",
            api_key="gsk_test_fake_key",
            base_url=GROQ_BASE_URL,
            temperature=0,
            max_completion_tokens=DEFAULT_MAX_COMPLETION_TOKENS,
        )
        c_structured.invoke.assert_called_once()

        expected_emergency = EmergencyAssessment(
            is_emergency=False,
            emergency_type=None,
            severity="urgent",
            immediate_safety_guidance="Place a bucket under the sink and schedule urgent repair.",
            escalation_required=False,
            confidence=0.9,
        )
        e_cls, _, e_structured = _make_mock_chat_openai_factory(expected_emergency)
        monkeypatch.setattr("agents.emergency_agent.ChatOpenAI", e_cls)

        assessment = assess_emergency("Kitchen sink pipe is leaking.")
        assert assessment == expected_emergency
        e_cls.assert_called_once_with(
            model="openai/gpt-oss-20b",
            api_key="gsk_test_fake_key",
            base_url=GROQ_BASE_URL,
            temperature=0,
            max_completion_tokens=DEFAULT_MAX_COMPLETION_TOKENS,
        )
        e_structured.invoke.assert_called_once()

        t_cls, _, t_structured = _make_mock_chat_openai_factory(
            {"ranked_technician_ids": ["T2", "T1"]}
        )
        monkeypatch.setattr("agents.technician_agent.ChatOpenAI", t_cls)
        ranked = match_technicians(
            analysis,
            [
                {
                    "technician_id": "T1",
                    "name": "Tech One",
                    "skills": ["plumbing"],
                    "availability": "available",
                    "estimated_arrival_minutes": 10,
                    "rating": 4.5,
                },
                {
                    "technician_id": "T2",
                    "name": "Tech Two",
                    "skills": ["plumbing"],
                    "availability": "available",
                    "estimated_arrival_minutes": 15,
                    "rating": 4.9,
                },
            ],
            use_llm_reranking=True,
        )
        assert [t.technician_id for t in ranked] == ["T2", "T1"]
        t_cls.assert_called_once_with(
            model="openai/gpt-oss-20b",
            api_key="gsk_test_fake_key",
            base_url=GROQ_BASE_URL,
            temperature=0,
            max_completion_tokens=DEFAULT_MAX_COMPLETION_TOKENS,
        )
        t_structured.invoke.assert_called_once()

        passport = create_property_passport("PROP-GROQ")
        wf_state = run_complaint_workflow(
            "AC failed.",
            complaint_id="CMP-G1",
            property_id="PROP-GROQ",
            complaint_llm=make_mock_complaint_llm(),
            emergency_llm=make_mock_emergency_llm(),
        )
        passport = add_maintenance_record(passport, wf_state)
        expected_report = PredictiveMaintenanceReport(
            property_id="PROP-GROQ",
            analyzed_record_count=1,
            recommendations=[],
        )
        p_cls, _, p_structured = _make_mock_chat_openai_factory(expected_report)
        monkeypatch.setattr("agents.predictive_agent.ChatOpenAI", p_cls)

        report = analyze_predictive_maintenance(passport)
        assert report == expected_report
        p_cls.assert_called_once_with(
            model="openai/gpt-oss-20b",
            api_key="gsk_test_fake_key",
            base_url=GROQ_BASE_URL,
            temperature=0,
            max_completion_tokens=DEFAULT_MAX_COMPLETION_TOKENS,
        )
        p_structured.invoke.assert_called_once()

    @pytest.mark.parametrize("bad_key", ["", "   ", "your_groq_api_key_here"])
    def test_missing_or_placeholder_groq_key_raises_clear_error(
        self, monkeypatch: pytest.MonkeyPatch, bad_key: str
    ) -> None:
        monkeypatch.setattr("agents.complaint_agent.load_dotenv", lambda **_: False)
        monkeypatch.setattr("agents.emergency_agent.load_dotenv", lambda **_: False)
        monkeypatch.setattr("agents.technician_agent.load_dotenv", lambda **_: False)
        monkeypatch.setattr("agents.predictive_agent.load_dotenv", lambda **_: False)

        monkeypatch.setenv("GROQ_API_KEY", bad_key)
        monkeypatch.setenv("GROQ_MODEL", "openai/gpt-oss-20b")

        with pytest.raises(ComplaintConfigurationError, match="GROQ_API_KEY"):
            analyze_complaint("Tap is leaking.")

        with pytest.raises(EmergencyConfigurationError, match="GROQ_API_KEY"):
            assess_emergency("Tap is leaking.")

        sample_analysis = analyze_complaint(
            "Tap is leaking.", llm=make_mock_complaint_llm()
        )
        with pytest.raises(TechnicianConfigurationError, match="GROQ_API_KEY"):
            match_technicians(
                sample_analysis,
                [
                    {
                        "technician_id": "T1",
                        "name": "Alex",
                        "skills": ["plumbing"],
                        "availability": "available",
                        "estimated_arrival_minutes": 15,
                        "rating": 4.8,
                    }
                ],
                use_llm_reranking=True,
            )

        passport = add_maintenance_record(
            create_property_passport("PROP-CFG"),
            run_complaint_workflow(
                "AC failed.",
                property_id="PROP-CFG",
                complaint_llm=make_mock_complaint_llm(),
                emergency_llm=make_mock_emergency_llm(),
            ),
        )
        with pytest.raises(PredictiveConfigurationError, match="GROQ_API_KEY"):
            analyze_predictive_maintenance(passport)

    def test_missing_groq_model_raises_clear_configuration_error(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setattr("agents.complaint_agent.load_dotenv", lambda **_: False)
        monkeypatch.setattr("agents.emergency_agent.load_dotenv", lambda **_: False)
        monkeypatch.setattr("agents.technician_agent.load_dotenv", lambda **_: False)
        monkeypatch.setattr("agents.predictive_agent.load_dotenv", lambda **_: False)

        monkeypatch.setenv("GROQ_API_KEY", "gsk_test_fake_key")
        monkeypatch.setenv("GROQ_MODEL", "   ")

        with pytest.raises(ComplaintConfigurationError, match="GROQ_MODEL"):
            analyze_complaint("Tap is leaking.")

        with pytest.raises(EmergencyConfigurationError, match="GROQ_MODEL"):
            assess_emergency("Tap is leaking.")

        sample_analysis = analyze_complaint(
            "Tap is leaking.", llm=make_mock_complaint_llm()
        )
        with pytest.raises(TechnicianConfigurationError, match="GROQ_MODEL"):
            match_technicians(
                sample_analysis,
                [
                    {
                        "technician_id": "T1",
                        "name": "Alex",
                        "skills": ["plumbing"],
                        "availability": "available",
                        "estimated_arrival_minutes": 15,
                        "rating": 4.8,
                    }
                ],
                use_llm_reranking=True,
            )

        passport = add_maintenance_record(
            create_property_passport("PROP-MOD"),
            run_complaint_workflow(
                "AC failed.",
                property_id="PROP-MOD",
                complaint_llm=make_mock_complaint_llm(),
                emergency_llm=make_mock_emergency_llm(),
            ),
        )
        with pytest.raises(PredictiveConfigurationError, match="GROQ_MODEL"):
            analyze_predictive_maintenance(passport)

    def test_invalid_structured_output_raises_clear_error_across_agents(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setenv("GROQ_API_KEY", "gsk_test_fake_key")
        monkeypatch.setenv("GROQ_MODEL", "openai/gpt-oss-20b")

        c_cls, _, _ = _make_mock_chat_openai_factory(None)
        e_cls, _, _ = _make_mock_chat_openai_factory("invalid-string")
        t_cls, _, _ = _make_mock_chat_openai_factory(12345)
        p_cls, _, _ = _make_mock_chat_openai_factory({"unexpected": "schema"})

        monkeypatch.setattr("agents.complaint_agent.ChatOpenAI", c_cls)
        monkeypatch.setattr("agents.emergency_agent.ChatOpenAI", e_cls)
        monkeypatch.setattr("agents.technician_agent.ChatOpenAI", t_cls)
        monkeypatch.setattr("agents.predictive_agent.ChatOpenAI", p_cls)

        with pytest.raises(ComplaintAnalysisError, match="Unexpected structured output"):
            analyze_complaint("Bathroom pipe is leaking.")

        with pytest.raises(EmergencyAssessmentError, match="Unexpected structured output"):
            assess_emergency("Bathroom pipe is leaking.")

        sample_analysis = analyze_complaint(
            "Bathroom pipe is leaking.", llm=make_mock_complaint_llm()
        )
        with pytest.raises(TechnicianMatchingError, match="Unexpected structured ranking"):
            match_technicians(
                sample_analysis,
                [
                    {
                        "technician_id": "T1",
                        "name": "Alex",
                        "skills": ["plumbing"],
                        "availability": "available",
                        "estimated_arrival_minutes": 15,
                        "rating": 4.8,
                    }
                ],
                use_llm_reranking=True,
            )

        passport = add_maintenance_record(
            create_property_passport("PROP-BAD-OUT"),
            run_complaint_workflow(
                "AC failed.",
                property_id="PROP-BAD-OUT",
                complaint_llm=make_mock_complaint_llm(),
                emergency_llm=make_mock_emergency_llm(),
            ),
        )
        with pytest.raises(PredictiveMaintenanceAnalysisError, match="Failed to generate"):
            analyze_predictive_maintenance(passport)

    def test_groq_api_errors_surface_without_mock_fallback(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setenv("GROQ_API_KEY", "gsk_test_fake_key")
        monkeypatch.setenv("GROQ_MODEL", "openai/gpt-oss-20b")

        err = RuntimeError("Groq 401 unauthorized or rate limit")
        c_cls, _, _ = _make_mock_chat_openai_factory(None, side_effect=err)
        e_cls, _, _ = _make_mock_chat_openai_factory(None, side_effect=err)
        t_cls, _, _ = _make_mock_chat_openai_factory(None, side_effect=err)
        p_cls, _, _ = _make_mock_chat_openai_factory(None, side_effect=err)

        monkeypatch.setattr("agents.complaint_agent.ChatOpenAI", c_cls)
        monkeypatch.setattr("agents.emergency_agent.ChatOpenAI", e_cls)
        monkeypatch.setattr("agents.technician_agent.ChatOpenAI", t_cls)
        monkeypatch.setattr("agents.predictive_agent.ChatOpenAI", p_cls)

        with pytest.raises(ComplaintAnalysisError, match="Groq 401"):
            analyze_complaint("Bathroom pipe is leaking.")

        with pytest.raises(EmergencyAssessmentError, match="Groq 401"):
            assess_emergency("Bathroom pipe is leaking.")

        sample_analysis = analyze_complaint(
            "Bathroom pipe is leaking.", llm=make_mock_complaint_llm()
        )
        with pytest.raises(TechnicianMatchingError, match="Groq 401"):
            match_technicians(
                sample_analysis,
                [
                    {
                        "technician_id": "T1",
                        "name": "Alex",
                        "skills": ["plumbing"],
                        "availability": "available",
                        "estimated_arrival_minutes": 15,
                        "rating": 4.8,
                    }
                ],
                use_llm_reranking=True,
            )

        passport = add_maintenance_record(
            create_property_passport("PROP-ERR"),
            run_complaint_workflow(
                "AC failed.",
                property_id="PROP-ERR",
                complaint_llm=make_mock_complaint_llm(),
                emergency_llm=make_mock_emergency_llm(),
            ),
        )
        with pytest.raises(PredictiveMaintenanceAnalysisError, match="Groq 401"):
            analyze_predictive_maintenance(passport)


class TestTier1SafetyAndEndToEndWorkflowWithGroqMocks:
    """Verify Tier 1 safety floor and full workflow without production mock mode."""

    def test_groq_llm_cannot_downgrade_tier1_critical_hazard(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setenv("GROQ_API_KEY", "gsk_test_fake_key")
        monkeypatch.setenv("GROQ_MODEL", "openai/gpt-oss-20b")

        unsafe_llm_output = EmergencyAssessment(
            is_emergency=False,
            emergency_type=None,
            severity="routine",
            immediate_safety_guidance="Wait for scheduled maintenance.",
            escalation_required=False,
            confidence=0.6,
        )
        e_cls, _, _ = _make_mock_chat_openai_factory(unsafe_llm_output)
        monkeypatch.setattr("agents.emergency_agent.ChatOpenAI", e_cls)

        result = assess_emergency(
            "There is exposed live electrical wiring hanging near the hallway door."
        )

        assert result.is_emergency is True
        assert result.severity == "critical"
        assert result.escalation_required is True
        assert result.emergency_type == "exposed_electrical_wiring"
        assert "local emergency services" in result.immediate_safety_guidance.lower()

    def test_full_workflow_executes_with_injected_groq_mocks(self) -> None:
        passport = create_property_passport("PROP-E2E")
        result = run_property_maintenance_workflow(
            "The bedroom AC failed and is not cooling at all.",
            complaint_id="CMP-E2E",
            property_id="PROP-E2E",
            complaint_llm=make_mock_complaint_llm(),
            emergency_llm=make_mock_emergency_llm(),
            predictive_llm=make_mock_predictive_llm(),
            property_passport=passport,
            technicians=[
                {
                    "technician_id": "TECH-1",
                    "name": "Alex",
                    "skills": ["hvac"],
                    "availability": "available",
                    "estimated_arrival_minutes": 15,
                    "rating": 4.9,
                }
            ],
            owner_contact={"name": "Owner", "email": "owner@example.com"},
            approval_decision="approved",
            repair_transitions=["scheduled", "in_progress", "completed"],
            repair_evidence={"repair_description": "Replaced capacitor."},
            tenant_confirmation="confirmed",
            enable_predictive_maintenance=True,
        )

        assert result.repair_job is not None
        assert result.repair_job.status == "completed"
        assert result.verification_result is not None
        assert result.verification_result.verified is True
        assert result.updated_property_passport is not None
        assert result.updated_property_passport.record_count == 1
        assert result.predictive_maintenance_status == "completed"


class TestGroqCompletionTokenConfiguration:
    """Verify configurable max_completion_tokens handling and truncation error behavior."""

    def test_custom_max_completion_tokens_passed_to_both_agents_and_wire_payload(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        from langchain_openai import ChatOpenAI

        monkeypatch.setenv("GROQ_API_KEY", "gsk_test_fake_key")
        monkeypatch.setenv("GROQ_MODEL", "openai/gpt-oss-20b")
        monkeypatch.setenv("GROQ_MAX_COMPLETION_TOKENS", "8192")

        real_client = create_groq_llm(error_cls=RuntimeError, chat_openai_cls=ChatOpenAI)
        payload = real_client._get_request_payload([{"role": "user", "content": "hi"}])
        assert payload["max_completion_tokens"] == 8192

        expected_analysis = ComplaintAnalysis(
            issue_type="plumbing",
            severity="urgent",
            required_skill="plumber",
            safety_risk=False,
            confidence=0.95,
            recommended_action="Repair washbasin tap.",
            fluid_condition="significant_dripping",
            maintenance_urgency="urgent",
            recommended_response_window="within_24_hours",
        )
        c_cls, _, _ = _make_mock_chat_openai_factory(expected_analysis)
        monkeypatch.setattr("agents.complaint_agent.ChatOpenAI", c_cls)
        analyze_complaint(
            "The bathroom washbasin tap is dripping highly. There is a major water drip, no heavy leakage, no flooding."
        )
        c_cls.assert_called_once_with(
            model="openai/gpt-oss-20b",
            api_key="gsk_test_fake_key",
            base_url=GROQ_BASE_URL,
            temperature=0,
            max_completion_tokens=8192,
        )

        expected_emergency = EmergencyAssessment(
            is_emergency=False,
            emergency_type=None,
            severity="urgent",
            immediate_safety_guidance="Schedule urgent tap repair.",
            escalation_required=False,
            confidence=0.91,
            recommended_response_window="within_24_hours",
        )
        e_cls, _, _ = _make_mock_chat_openai_factory(expected_emergency)
        monkeypatch.setattr("agents.emergency_agent.ChatOpenAI", e_cls)
        assess_emergency("Bathroom washbasin tap is dripping highly.")
        e_cls.assert_called_once_with(
            model="openai/gpt-oss-20b",
            api_key="gsk_test_fake_key",
            base_url=GROQ_BASE_URL,
            temperature=0,
            max_completion_tokens=8192,
        )

    @pytest.mark.parametrize("bad_tokens", ["0", "-100", "abc", "999999"])
    def test_invalid_max_completion_tokens_raises_configuration_error(
        self, monkeypatch: pytest.MonkeyPatch, bad_tokens: str
    ) -> None:
        monkeypatch.setenv("GROQ_API_KEY", "gsk_test_fake_key")
        monkeypatch.setenv("GROQ_MODEL", "openai/gpt-oss-20b")
        monkeypatch.setenv("GROQ_MAX_COMPLETION_TOKENS", bad_tokens)

        with pytest.raises(ComplaintConfigurationError, match="GROQ_MAX_COMPLETION_TOKENS"):
            analyze_complaint("Bathroom tap dripping.")

        with pytest.raises(EmergencyConfigurationError, match="GROQ_MAX_COMPLETION_TOKENS"):
            assess_emergency("Bathroom tap dripping.")

    def test_token_limit_400_error_fails_explicitly_without_silent_tier3_downgrade(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setenv("GROQ_API_KEY", "gsk_test_fake_key")
        monkeypatch.setenv("GROQ_MODEL", "openai/gpt-oss-20b")
        monkeypatch.delenv("GROQ_MAX_COMPLETION_TOKENS", raising=False)

        token_err = RuntimeError(
            "Error code: 400 - max completion tokens reached before generating a valid document"
        )
        c_cls, _, _ = _make_mock_chat_openai_factory(None, side_effect=token_err)
        monkeypatch.setattr("agents.complaint_agent.ChatOpenAI", c_cls)

        with pytest.raises(ComplaintAnalysisError, match="max completion tokens reached"):
            analyze_complaint("Bathroom washbasin tap is dripping highly.")

        e_cls, _, _ = _make_mock_chat_openai_factory(None, side_effect=token_err)
        monkeypatch.setattr("agents.emergency_agent.ChatOpenAI", e_cls)

        with pytest.raises(EmergencyAssessmentError) as non_tier1_exc:
            assess_emergency("Bathroom washbasin tap is dripping highly.")
        assert non_tier1_exc.value.deterministic_fallback is None

        with pytest.raises(EmergencyAssessmentError) as tier1_exc:
            assess_emergency("Water entering live electrical panel with visible sparks.")
        assert tier1_exc.value.deterministic_fallback is not None
        assert tier1_exc.value.deterministic_fallback.is_emergency is True
        assert tier1_exc.value.deterministic_fallback.severity == "critical"

    def test_two_call_structured_output_parses_hybrid_schema_cleanly(self) -> None:
        complaint_llm = _make_mock_chat_openai_factory(
            ComplaintAnalysis(
                issue_type="plumbing",
                severity="urgent",
                required_skill="plumber",
                safety_risk=False,
                confidence=0.95,
                recommended_action="Dispatch plumber within 24 hours.",
                fluid_condition="significant_dripping",
                maintenance_urgency="urgent",
                recommended_response_window="within_24_hours",
                reasoning="Continuous major tap drip causes water wastage without flooding.",
            )
        )[1]
        emergency_llm = _make_mock_chat_openai_factory(
            EmergencyAssessment(
                is_emergency=False,
                emergency_type=None,
                severity="urgent",
                immediate_safety_guidance="Schedule urgent tap valve replacement.",
                escalation_required=False,
                confidence=0.92,
                recommended_response_window="within_24_hours",
            )
        )[1]

        state = run_complaint_workflow(
            "The bathroom washbasin tap is dripping highly. There is a major water drip, no heavy leakage, no flooding.",
            complaint_llm=complaint_llm,
            emergency_llm=emergency_llm,
        )
        assert complaint_llm.with_structured_output.call_count == 1
        assert emergency_llm.with_structured_output.call_count == 1
        final = state["final_result"]
        assert final["tier"] == "Tier 2 - Urgent"
        assert final["is_emergency"] is False
        assert final["maintenance_urgency"] == "urgent"
        assert final["recommended_response_window"] == "within_24_hours"


class _FakeJsonValidateFailedError(Exception):
    """Simulates Groq HTTP 400 json_validate_failed error without network calls."""

    def __init__(self, message: str = "Error code: 400 - Failed to validate JSON.") -> None:
        super().__init__(message)
        self.status_code = 400
        self.body = {
            "message": "Failed to validate JSON. Please adjust your prompt. See 'failed_generation' for more details.",
            "type": "invalid_request_error",
            "code": "json_validate_failed",
            "failed_generation": "",
        }


class _FakeAuth401Error(Exception):
    """Simulates unrelated permanent HTTP 401 error."""

    def __init__(self) -> None:
        super().__init__("Error code: 401 - Invalid API key.")
        self.status_code = 401


class TestGroqJsonValidateFailedFallbackAndShortEmergencies:
    """Verifies controlled single json_mode fallback and short emergency regression cases."""

    def test_complaint_agent_recovers_via_single_json_mode_fallback(self) -> None:
        expected = ComplaintAnalysis(
            issue_type="other",
            severity="critical",
            required_skill="gas_safety_technician",
            safety_risk=True,
            confidence=0.95,
            recommended_action="Evacuate unit and contact gas emergency services immediately.",
            affected_component=None,
            reported_hazards=[],
            maintenance_urgency="critical",
            recommended_response_window="immediate",
            emergency_detected=True,
        )
        calls: list[dict] = []

        class _FallbackClient:
            def with_structured_output(self, schema_cls, **kwargs):
                calls.append({"schema": schema_cls.__name__, **kwargs})
                runner = MagicMock()
                if kwargs.get("method") == "json_mode":
                    runner.invoke.return_value = expected
                else:
                    runner.invoke.side_effect = _FakeJsonValidateFailedError()
                return runner

        result = analyze_complaint(
            "major gas leak is in the kitchen.",
            llm=_FallbackClient(),
        )
        assert result == expected
        assert len(calls) == 2
        assert calls[0] == {"schema": "ComplaintAnalysis"}
        assert calls[1] == {"schema": "ComplaintAnalysis", "method": "json_mode"}

    def test_fallback_preserves_original_error_when_json_mode_also_fails(self) -> None:
        class _BothFailClient:
            def with_structured_output(self, schema_cls, **kwargs):
                runner = MagicMock()
                if kwargs.get("method") == "json_mode":
                    runner.invoke.side_effect = RuntimeError("Secondary json_mode parse failure")
                else:
                    runner.invoke.side_effect = _FakeJsonValidateFailedError(
                        "Error code: 400 - Failed to validate JSON original."
                    )
                return runner

        with pytest.raises(ComplaintAnalysisError, match="Failed to validate JSON original"):
            analyze_complaint("major gas leak is in the kitchen.", llm=_BothFailClient())

    def test_unrelated_401_error_does_not_trigger_json_mode_fallback(self) -> None:
        calls: list[dict] = []

        class _AuthFailClient:
            def with_structured_output(self, schema_cls, **kwargs):
                calls.append({"schema": schema_cls.__name__, **kwargs})
                runner = MagicMock()
                runner.invoke.side_effect = _FakeAuth401Error()
                return runner

        with pytest.raises(ComplaintAnalysisError, match="401"):
            analyze_complaint("major gas leak is in the kitchen.", llm=_AuthFailClient())
        assert len(calls) == 1

    @pytest.mark.parametrize(
        ("complaint_text", "analysis", "assessment", "expected_tier", "expected_emergency"),
        [
            (
                "major gas leak is in the kitchen.",
                ComplaintAnalysis(
                    issue_type="other",
                    severity="critical",
                    required_skill="gas_safety_technician",
                    safety_risk=True,
                    confidence=0.95,
                    recommended_action="Evacuate and isolate gas.",
                ),
                EmergencyAssessment(
                    is_emergency=True,
                    emergency_type="gas_leak",
                    severity="critical",
                    immediate_safety_guidance="Evacuate immediately and contact local emergency services.",
                    escalation_required=True,
                    confidence=0.97,
                ),
                "Tier 1 - Critical",
                True,
            ),
            (
                "Exposed live wire sparking in bedroom.",
                ComplaintAnalysis(
                    issue_type="electrical",
                    severity="critical",
                    required_skill="electrician",
                    safety_risk=True,
                    confidence=0.96,
                    recommended_action="Isolate breaker and call emergency electrician.",
                ),
                EmergencyAssessment(
                    is_emergency=True,
                    emergency_type="exposed_electrical_wiring",
                    severity="critical",
                    immediate_safety_guidance="Stay clear of exposed wires and contact local emergency services.",
                    escalation_required=True,
                    confidence=0.96,
                ),
                "Tier 1 - Critical",
                True,
            ),
            (
                "Burst pipe flooding living room.",
                ComplaintAnalysis(
                    issue_type="plumbing",
                    severity="critical",
                    required_skill="plumber",
                    safety_risk=True,
                    confidence=0.95,
                    recommended_action="Shut main water valve and evacuate flooded electrical zones.",
                ),
                EmergencyAssessment(
                    is_emergency=True,
                    emergency_type="flooding",
                    severity="critical",
                    immediate_safety_guidance="Move to a safe dry area and contact local emergency services if threatened.",
                    escalation_required=True,
                    confidence=0.95,
                ),
                "Tier 1 - Critical",
                True,
            ),
            (
                "Gas leak happened last month and was repaired, works normally now.",
                ComplaintAnalysis(
                    issue_type="other",
                    severity="routine",
                    required_skill="gas_safety_technician",
                    safety_risk=False,
                    confidence=0.92,
                    recommended_action="Record resolved historical report.",
                    hazard_status="resolved",
                ),
                EmergencyAssessment(
                    is_emergency=False,
                    emergency_type=None,
                    severity="routine",
                    immediate_safety_guidance="Historical gas issue resolved; no active hazard.",
                    escalation_required=False,
                    confidence=0.93,
                ),
                "Tier 3 - Routine",
                False,
            ),
            (
                "Checked kitchen stove, there is no gas leak or gas smell.",
                ComplaintAnalysis(
                    issue_type="other",
                    severity="routine",
                    required_skill="general_maintenance",
                    safety_risk=False,
                    confidence=0.94,
                    recommended_action="No repair action required.",
                    hazard_status="negated",
                ),
                EmergencyAssessment(
                    is_emergency=False,
                    emergency_type=None,
                    severity="routine",
                    immediate_safety_guidance="Explicitly negated hazard; routine check only if requested.",
                    escalation_required=False,
                    confidence=0.95,
                ),
                "Tier 3 - Routine",
                False,
            ),
        ],
    )
    def test_short_emergencies_historical_and_negated_gas_cases(
        self,
        complaint_text: str,
        analysis: ComplaintAnalysis,
        assessment: EmergencyAssessment,
        expected_tier: str,
        expected_emergency: bool,
    ) -> None:
        state = run_complaint_workflow(
            complaint_text,
            complaint_llm=_make_mock_chat_openai_factory(analysis)[1],
            emergency_llm=_make_mock_chat_openai_factory(assessment)[1],
        )
        assert state["final_result"]["tier"] == expected_tier
        assert state["final_result"]["is_emergency"] is expected_emergency
