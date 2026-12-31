"""Unit tests for the Complaint Intelligence Agent."""

from unittest.mock import MagicMock

import pytest

from agents.complaint_agent import (
    ComplaintAnalysisError,
    ComplaintConfigurationError,
    analyze_complaint,
)
from schemas.complaint_schema import ComplaintAnalysis
from tests.conftest import make_mock_complaint_llm


class TestComplaintAgentValidation:
    """Input validation tests for analyze_complaint."""

    def test_empty_complaint_raises_value_error(self) -> None:
        with pytest.raises(ValueError, match="non-empty"):
            analyze_complaint("", llm=make_mock_complaint_llm())

    def test_whitespace_only_complaint_raises_value_error(self) -> None:
        with pytest.raises(ValueError, match="non-empty"):
            analyze_complaint("   \n\t  ", llm=make_mock_complaint_llm())


class TestComplaintAgentMockedLLMBehavior:
    """Deterministic complaint classification tests using injected mocked LLMs."""

    def test_bathroom_leakage(self) -> None:
        result = analyze_complaint(
            "There is water leakage from the bathroom pipe near the shower.",
            llm=make_mock_complaint_llm(),
        )
        assert isinstance(result, ComplaintAnalysis)
        assert result.issue_type == "plumbing"
        assert result.severity in ("urgent", "critical")
        assert "plumb" in result.required_skill.lower()
        assert 0.0 <= result.confidence <= 1.0
        assert result.recommended_action

    def test_ac_not_cooling(self) -> None:
        result = analyze_complaint(
            "My bedroom AC is running but not cooling at all.",
            llm=make_mock_complaint_llm(),
        )
        assert isinstance(result, ComplaintAnalysis)
        assert result.issue_type == "hvac"
        assert result.severity == "routine"
        assert result.safety_risk is False
        assert "hvac" in result.required_skill.lower()

    def test_electrical_issue(self) -> None:
        result = analyze_complaint(
            "The living room wall socket is not working.",
            llm=make_mock_complaint_llm(),
        )
        assert isinstance(result, ComplaintAnalysis)
        assert result.issue_type == "electrical"
        assert result.severity == "routine"
        assert result.safety_risk is False
        assert "electric" in result.required_skill.lower()

    def test_structural_crack(self) -> None:
        result = analyze_complaint(
            "There is a small crack on the bedroom wall plaster.",
            llm=make_mock_complaint_llm(),
        )
        assert isinstance(result, ComplaintAnalysis)
        assert result.issue_type == "structural"
        assert result.severity == "routine"
        assert result.safety_risk is False

    def test_unknown_or_unrelated_issue(self) -> None:
        result = analyze_complaint(
            "Can someone tell me the clubhouse Wi-Fi password?",
            llm=make_mock_complaint_llm(),
        )
        assert isinstance(result, ComplaintAnalysis)
        assert result.issue_type == "other"
        assert result.severity == "routine"
        assert result.safety_risk is False
        assert result.confidence <= 0.5

    @pytest.mark.parametrize(
        ("complaint_text", "expected_issue_type"),
        [
            ("Sparks are coming out of the kitchen outlet with a burning smell!", "electrical"),
            ("Water is leaking onto the main electrical breaker panel.", "electrical"),
            ("There is a strong gas smell in the kitchen.", "other"),
            ("Someone is stuck in the building lift between floors.", "other"),
            ("The living room ceiling is sagging and looks like it might collapse.", "structural"),
        ],
    )
    def test_emergency_like_complaints_flagged_as_safety_risks(
        self, complaint_text: str, expected_issue_type: str
    ) -> None:
        result = analyze_complaint(complaint_text, llm=make_mock_complaint_llm())
        assert isinstance(result, ComplaintAnalysis)
        assert result.issue_type == expected_issue_type
        assert result.severity == "critical"
        assert result.safety_risk is True
        assert result.confidence >= 0.8


class TestComplaintAgentGroqLLMHandling:
    """Tests for Groq configuration, structured output, and error handling via mocks."""

    def test_missing_configuration_raises_clear_error(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setattr("agents.complaint_agent.load_dotenv", lambda **_: False)
        monkeypatch.delenv("GROQ_API_KEY", raising=False)
        monkeypatch.delenv("GROQ_MODEL", raising=False)

        with pytest.raises(ComplaintConfigurationError, match="GROQ_API_KEY"):
            analyze_complaint("Bathroom tap is leaking.")

    def test_injected_llm_uses_structured_output(self) -> None:
        expected = ComplaintAnalysis(
            issue_type="hvac",
            severity="routine",
            required_skill="hvac_technician",
            safety_risk=False,
            confidence=0.94,
            recommended_action="Inspect refrigerant levels and clean filters.",
        )

        structured_mock = MagicMock()
        structured_mock.invoke.return_value = expected

        llm_mock = MagicMock()
        llm_mock.with_structured_output.return_value = structured_mock

        result = analyze_complaint("AC is blowing warm air.", llm=llm_mock)

        assert result == expected
        llm_mock.with_structured_output.assert_called_once_with(ComplaintAnalysis)
        structured_mock.invoke.assert_called_once()
        sent_messages = structured_mock.invoke.call_args[0][0]
        assert len(sent_messages) == 2
        assert "AC is blowing warm air." in sent_messages[1].content

    def test_llm_invocation_error_raises_clear_exception(self) -> None:
        structured_mock = MagicMock()
        structured_mock.invoke.side_effect = RuntimeError("Groq rate limit exceeded")

        llm_mock = MagicMock()
        llm_mock.with_structured_output.return_value = structured_mock

        with pytest.raises(
            ComplaintAnalysisError,
            match="Failed to analyze complaint with LLM",
        ):
            analyze_complaint("The toilet is overflowing.", llm=llm_mock)

    def test_unexpected_llm_output_type_raises_analysis_error(self) -> None:
        structured_mock = MagicMock()
        structured_mock.invoke.return_value = "not-a-structured-model"

        llm_mock = MagicMock()
        llm_mock.with_structured_output.return_value = structured_mock

        with pytest.raises(
            ComplaintAnalysisError,
            match="Unexpected structured output type",
        ):
            analyze_complaint("Window lock is jammed.", llm=llm_mock)


class TestComplaintAgentPropertyMemoryContext:
    """Tests ensuring analyze_complaint safely uses optional property_memory context."""

    def test_analyze_complaint_includes_property_memory_in_prompt(self) -> None:
        expected = ComplaintAnalysis(
            issue_type="plumbing",
            severity="urgent",
            required_skill="plumber",
            safety_risk=False,
            confidence=0.93,
            recommended_action="Inspect bathroom ceiling leak for recurring pipe or seal failure.",
        )

        structured_mock = MagicMock()
        structured_mock.invoke.return_value = expected
        llm_mock = MagicMock()
        llm_mock.with_structured_output.return_value = structured_mock

        property_memory = {
            "property_id": "PROP-501",
            "record_count": 2,
            "recent_complaints": [
                {
                    "complaint_id": "CMP-OLD-1",
                    "issue_type": "plumbing",
                    "severity": "urgent",
                    "repair_job_status": "completed",
                    "verification_status": "verified",
                    "recorded_at": "2026-11-28",
                }
            ],
            "recurring_issues": [
                {
                    "issue_type": "plumbing",
                    "required_skill": "plumber",
                    "occurrence_count": 2,
                    "root_cause_confirmed": False,
                }
            ],
        }

        result = analyze_complaint(
            "Bathroom ceiling water leakage.",
            property_memory=property_memory,
            llm=llm_mock,
        )

        assert result == expected
        sent_messages = structured_mock.invoke.call_args[0][0]
        system_prompt = sent_messages[0].content
        human_prompt = sent_messages[1].content
        assert "recurring issue" in system_prompt.lower()
        assert "failed" in system_prompt.lower()
        assert "Bathroom ceiling water leakage." in human_prompt
        assert "PROP-501" in human_prompt
        assert "CMP-OLD-1" in human_prompt
        assert "repair_job_status=completed" in human_prompt
        assert "recorded_at=2026-11-28" in human_prompt
        assert "possible_recurring_issue" in human_prompt

    def test_analyze_complaint_handles_empty_or_invalid_property_memory(self) -> None:
        expected = ComplaintAnalysis(
            issue_type="hvac",
            severity="routine",
            required_skill="hvac_technician",
            safety_risk=False,
            confidence=0.88,
            recommended_action="Schedule routine AC inspection.",
        )

        structured_mock = MagicMock()
        structured_mock.invoke.return_value = expected
        llm_mock = MagicMock()
        llm_mock.with_structured_output.return_value = structured_mock

        result = analyze_complaint(
            "Bedroom AC is slightly warm.",
            property_memory={"property_id": "PROP-EMPTY", "record_count": 0},
            llm=llm_mock,
        )
        assert result == expected
        sent_human = structured_mock.invoke.call_args[0][0][1].content
        assert "Bedroom AC is slightly warm." in sent_human
        assert "Supporting Property Maintenance History Context" not in sent_human

        with pytest.raises(ValueError, match="property_memory"):
            analyze_complaint(
                "Bedroom AC is slightly warm.",
                property_memory="invalid-memory",  # type: ignore[arg-type]
                llm=llm_mock,
            )
