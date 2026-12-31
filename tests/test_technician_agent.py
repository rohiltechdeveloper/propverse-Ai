"""Unit tests for the Technician Agent."""

from unittest.mock import MagicMock

import pytest

from agents.technician_agent import (
    TechnicianConfigurationError,
    TechnicianMatchingError,
    match_technicians,
)
from schemas.complaint_schema import ComplaintAnalysis
from schemas.emergency_schema import EmergencyAssessment
from schemas.technician_schema import TechnicianRecommendation


def _make_analysis(
    *,
    issue_type: str = "plumbing",
    severity: str = "urgent",
    required_skill: str = "plumber",
    safety_risk: bool = False,
) -> ComplaintAnalysis:
    return ComplaintAnalysis(
        issue_type=issue_type,  # type: ignore[arg-type]
        severity=severity,  # type: ignore[arg-type]
        required_skill=required_skill,
        safety_risk=safety_risk,
        confidence=0.9,
        recommended_action="Assign qualified technician for inspection.",
    )


class TestTechnicianAgentValidation:
    """Input validation tests for match_technicians."""

    def test_invalid_inputs_raise_value_error(self) -> None:
        analysis = _make_analysis()

        with pytest.raises(ValueError, match="ComplaintAnalysis"):
            match_technicians("not-an-analysis", [])  # type: ignore[arg-type]

        with pytest.raises(ValueError, match="sequence"):
            match_technicians(analysis, "not-a-list")  # type: ignore[arg-type]

        with pytest.raises(ValueError, match="max_results"):
            match_technicians(analysis, [], max_results=0)

    def test_incomplete_technician_record_raises_value_error(self) -> None:
        analysis = _make_analysis()
        incomplete = [
            {
                "technician_id": "TECH-BAD",
                "name": "Missing Fields",
                "skills": ["plumbing"],
            }
        ]
        with pytest.raises(ValueError, match="missing required fields"):
            match_technicians(analysis, incomplete)


class TestTechnicianAgentMatching:
    """Deterministic technician filtering, ranking, and schema validation tests."""

    def test_matches_suitable_technician_by_required_skill_and_validates_schema(
        self,
    ) -> None:
        analysis = _make_analysis(issue_type="plumbing", required_skill="plumber")
        technicians = [
            {
                "technician_id": "TECH-1",
                "name": "Alex Rivera",
                "skills": ["plumbing", "leak_detection"],
                "availability": "available",
                "estimated_arrival_minutes": 25,
                "rating": 4.8,
            },
            {
                "technician_id": "TECH-2",
                "name": "Sam Patel",
                "skills": ["hvac"],
                "availability": "available",
                "estimated_arrival_minutes": 15,
                "rating": 4.9,
            },
        ]

        results = match_technicians(analysis, technicians)

        assert len(results) == 1
        assert isinstance(results[0], TechnicianRecommendation)
        assert results[0].technician_id == "TECH-1"
        assert results[0].name == "Alex Rivera"
        assert "plumbing" in results[0].skills
        assert "not a confirmed dispatch" in results[0].recommendation_reason.lower()

    def test_unsuitable_skill_is_rejected(self) -> None:
        analysis = _make_analysis(issue_type="hvac", required_skill="hvac_technician")
        technicians = [
            {
                "technician_id": "TECH-10",
                "name": "Jordan Lee",
                "skills": ["carpentry", "painting"],
                "availability": "available",
                "estimated_arrival_minutes": 10,
                "rating": 5.0,
            }
        ]

        results = match_technicians(analysis, technicians)
        assert results == []

    def test_qualification_requirements_are_respected(self) -> None:
        analysis = _make_analysis(
            issue_type="electrical",
            severity="critical",
            required_skill="licensed_electrician",
            safety_risk=True,
        )
        technicians = [
            {
                "technician_id": "TECH-UNQUAL",
                "name": "Junior Helper",
                "skills": ["electrical"],
                "qualifications": ["apprentice"],
                "availability": "available",
                "estimated_arrival_minutes": 10,
                "rating": 4.9,
            },
            {
                "technician_id": "TECH-QUAL",
                "name": "Morgan Chen",
                "skills": ["electrical", "wiring"],
                "qualifications": ["licensed_electrician", "high_voltage_certified"],
                "availability": "available",
                "estimated_arrival_minutes": 20,
                "rating": 4.7,
            },
        ]

        results = match_technicians(
            analysis,
            technicians,
            required_qualifications=["licensed_electrician"],
        )

        assert [r.technician_id for r in results] == ["TECH-QUAL"]
        assert "licensed_electrician" in results[0].recommendation_reason

    def test_availability_is_considered_when_provided(self) -> None:
        analysis = _make_analysis(
            issue_type="hvac",
            severity="urgent",
            required_skill="hvac_technician",
        )
        technicians = [
            {
                "technician_id": "TECH-OFF",
                "name": "Off Duty",
                "skills": ["hvac"],
                "availability": "unavailable",
                "estimated_arrival_minutes": 5,
                "rating": 5.0,
            },
            {
                "technician_id": "TECH-BUSY",
                "name": "Busy Tech",
                "skills": ["hvac"],
                "availability": "busy",
                "estimated_arrival_minutes": 10,
                "rating": 4.9,
            },
            {
                "technician_id": "TECH-ONCALL",
                "name": "On Call Tech",
                "skills": ["hvac"],
                "availability": "on_call",
                "estimated_arrival_minutes": 15,
                "rating": 4.6,
            },
            {
                "technician_id": "TECH-AVAIL",
                "name": "Available Tech",
                "skills": ["hvac"],
                "availability": "available",
                "estimated_arrival_minutes": 20,
                "rating": 4.5,
            },
        ]

        results = match_technicians(analysis, technicians)
        ids = [r.technician_id for r in results]

        assert "TECH-OFF" not in ids
        assert ids == ["TECH-AVAIL", "TECH-ONCALL", "TECH-BUSY"]

    def test_service_area_is_considered_when_provided(self) -> None:
        analysis = _make_analysis(issue_type="plumbing", required_skill="plumber")
        technicians = [
            {
                "technician_id": "TECH-WEST",
                "name": "West Zone Tech",
                "skills": ["plumbing"],
                "availability": "available",
                "estimated_arrival_minutes": 10,
                "rating": 5.0,
                "service_area": "Westside",
            },
            {
                "technician_id": "TECH-DOWNTOWN",
                "name": "Downtown Tech",
                "skills": ["plumbing"],
                "availability": "available",
                "estimated_arrival_minutes": 18,
                "rating": 4.6,
                "service_areas": ["Downtown", "Midtown"],
            },
        ]

        results = match_technicians(
            analysis,
            technicians,
            service_area="Downtown",
        )

        assert [r.technician_id for r in results] == ["TECH-DOWNTOWN"]
        assert "Downtown" in results[0].recommendation_reason

    def test_no_technician_records_supplied_returns_empty_list(self) -> None:
        analysis = _make_analysis()
        results = match_technicians(analysis, [])
        assert results == []

    def test_no_suitable_technician_found_returns_empty_list(self) -> None:
        analysis = _make_analysis(
            issue_type="electrical",
            required_skill="licensed_electrician",
        )
        technicians = [
            {
                "technician_id": "TECH-PLUMB",
                "name": "Plumber Only",
                "skills": ["plumbing"],
                "availability": "available",
                "estimated_arrival_minutes": 15,
                "rating": 4.8,
            },
            {
                "technician_id": "TECH-UNAVAIL",
                "name": "Unavailable Electrician",
                "skills": ["electrical"],
                "availability": "unavailable",
                "estimated_arrival_minutes": 15,
                "rating": 4.9,
            },
        ]

        results = match_technicians(analysis, technicians)
        assert results == []

    def test_tier1_complaint_preserves_emergency_classification_and_prioritizes_speed(
        self,
    ) -> None:
        analysis = _make_analysis(
            issue_type="electrical",
            severity="critical",
            required_skill="licensed_electrician",
            safety_risk=True,
        )
        emergency = EmergencyAssessment(
            is_emergency=True,
            emergency_type="exposed_electrical_wiring",
            severity="critical",
            immediate_safety_guidance=(
                "Move to safety immediately, do not touch exposed wires, and contact local "
                "emergency services immediately."
            ),
            escalation_required=True,
            confidence=0.96,
        )
        technicians = [
            {
                "technician_id": "TECH-BUSY",
                "name": "Busy Electrician",
                "skills": ["electrical"],
                "availability": "busy",
                "estimated_arrival_minutes": 5,
                "rating": 5.0,
            },
            {
                "technician_id": "TECH-SLOW",
                "name": "Slower Electrician",
                "skills": ["electrical"],
                "availability": "available",
                "estimated_arrival_minutes": 40,
                "rating": 4.9,
            },
            {
                "technician_id": "TECH-FAST",
                "name": "Fast Electrician",
                "skills": ["electrical"],
                "availability": "available",
                "estimated_arrival_minutes": 12,
                "rating": 4.7,
            },
        ]

        results = match_technicians(
            analysis,
            technicians,
            emergency_assessment=emergency,
        )

        assert emergency.is_emergency is True
        assert emergency.severity == "critical"
        assert emergency.escalation_required is True
        assert [r.technician_id for r in results] == ["TECH-FAST", "TECH-SLOW"]
        assert "Tier 1 critical" in results[0].recommendation_reason
        assert "not replace immediate safety guidance" in results[0].recommendation_reason

    def test_deterministic_matching_does_not_require_api_key(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.delenv("GROQ_API_KEY", raising=False)
        monkeypatch.delenv("GROQ_MODEL", raising=False)

        analysis = _make_analysis(issue_type="structural", severity="routine", required_skill="carpenter")
        technicians = [
            TechnicianRecommendation(
                technician_id="TECH-CARP",
                name="Taylor Brooks",
                skills=["carpentry"],
                availability="available",
                estimated_arrival_minutes=30,
                rating=4.8,
                recommendation_reason="Existing candidate record.",
            )
        ]

        results = match_technicians(analysis, technicians)
        assert len(results) == 1
        assert isinstance(results[0], TechnicianRecommendation)
        assert results[0].technician_id == "TECH-CARP"


class TestTechnicianAgentGroqReranking:
    """Tests for Groq LLM reranking without fabricating records."""

    def test_missing_groq_config_raises_configuration_error_when_reranking_enabled(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setattr("agents.technician_agent.load_dotenv", lambda **_: False)
        monkeypatch.delenv("GROQ_API_KEY", raising=False)
        monkeypatch.delenv("GROQ_MODEL", raising=False)

        analysis = _make_analysis()
        technicians = [
            {
                "technician_id": "TECH-A",
                "name": "Tech A",
                "skills": ["plumbing"],
                "availability": "available",
                "estimated_arrival_minutes": 20,
                "rating": 4.5,
            }
        ]

        with pytest.raises(TechnicianConfigurationError, match="GROQ_API_KEY"):
            match_technicians(analysis, technicians, use_llm_reranking=True)

    def test_injected_llm_cannot_fabricate_unknown_technicians(self) -> None:
        analysis = _make_analysis(issue_type="plumbing", required_skill="plumber")
        technicians = [
            {
                "technician_id": "TECH-A",
                "name": "Tech A",
                "skills": ["plumbing"],
                "availability": "available",
                "estimated_arrival_minutes": 20,
                "rating": 4.5,
            },
            {
                "technician_id": "TECH-B",
                "name": "Tech B",
                "skills": ["plumbing"],
                "availability": "available",
                "estimated_arrival_minutes": 15,
                "rating": 4.9,
            },
        ]

        structured_mock = MagicMock()
        structured_mock.invoke.return_value = {
            "ranked_technician_ids": ["TECH-FAKE", "TECH-A", "TECH-B"]
        }
        llm_mock = MagicMock()
        llm_mock.with_structured_output.return_value = structured_mock

        results = match_technicians(analysis, technicians, llm=llm_mock)

        assert [r.technician_id for r in results] == ["TECH-A", "TECH-B"]
        assert "TECH-FAKE" not in [r.technician_id for r in results]

    def test_injected_llm_error_raises_matching_error(self) -> None:
        analysis = _make_analysis()
        technicians = [
            {
                "technician_id": "TECH-A",
                "name": "Tech A",
                "skills": ["plumbing"],
                "availability": "available",
                "estimated_arrival_minutes": 20,
                "rating": 4.5,
            }
        ]

        structured_mock = MagicMock()
        structured_mock.invoke.side_effect = RuntimeError("LLM error")
        llm_mock = MagicMock()
        llm_mock.with_structured_output.return_value = structured_mock

        with pytest.raises(TechnicianMatchingError, match="Failed to rank technicians"):
            match_technicians(analysis, technicians, llm=llm_mock)
