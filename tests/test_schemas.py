"""Unit tests for PROPVERSE AI MVP schemas."""

from typing import get_type_hints

import pytest
from pydantic import ValidationError

import schemas
from schemas import (
    ComplaintAnalysis,
    EmergencyAssessment,
    TechnicianRecommendation,
    WorkflowState,
)


class TestComplaintAnalysis:
    """Validation tests for ComplaintAnalysis."""

    @pytest.mark.parametrize(
        "issue_type",
        ["plumbing", "electrical", "hvac", "structural", "appliance", "other"],
    )
    @pytest.mark.parametrize("severity", ["routine", "urgent", "critical"])
    def test_valid_complaint_analysis(self, issue_type: str, severity: str) -> None:
        analysis = ComplaintAnalysis(
            issue_type=issue_type,
            severity=severity,
            required_skill="  licensed_plumber  ",
            safety_risk=False,
            confidence=0.85,
            recommended_action="  Inspect pipe joint and shutoff valve.  ",
        )
        assert analysis.issue_type == issue_type
        assert analysis.severity == severity
        assert analysis.required_skill == "licensed_plumber"
        assert analysis.recommended_action == "Inspect pipe joint and shutoff valve."
        assert analysis.confidence == 0.85

    @pytest.mark.parametrize("bad_confidence", [-0.01, 1.01])
    def test_invalid_confidence_rejected(self, bad_confidence: float) -> None:
        with pytest.raises(ValidationError):
            ComplaintAnalysis(
                issue_type="plumbing",
                severity="urgent",
                required_skill="plumbing",
                safety_risk=True,
                confidence=bad_confidence,
                recommended_action="Dispatch plumber",
            )

    def test_invalid_issue_type_and_severity_rejected(self) -> None:
        with pytest.raises(ValidationError):
            ComplaintAnalysis(
                issue_type="roofing",
                severity="urgent",
                required_skill="roofer",
                safety_risk=False,
                confidence=0.9,
                recommended_action="Inspect roof",
            )

        with pytest.raises(ValidationError):
            ComplaintAnalysis(
                issue_type="electrical",
                severity="high",
                required_skill="electrician",
                safety_risk=True,
                confidence=0.9,
                recommended_action="Shut off breaker",
            )

    def test_blank_required_strings_rejected(self) -> None:
        with pytest.raises(ValidationError):
            ComplaintAnalysis(
                issue_type="hvac",
                severity="routine",
                required_skill="   ",
                safety_risk=False,
                confidence=0.5,
                recommended_action="Clean filter",
            )


class TestEmergencyAssessment:
    """Validation tests for EmergencyAssessment."""

    def test_valid_emergency_assessment(self) -> None:
        assessment = EmergencyAssessment(
            is_emergency=True,
            emergency_type="gas_leak",
            severity="critical",
            immediate_safety_guidance="Evacuate building immediately and call gas utility.",
            escalation_required=True,
            confidence=0.97,
        )
        assert assessment.is_emergency is True
        assert assessment.emergency_type == "gas_leak"
        assert assessment.escalation_required is True

    def test_valid_non_emergency_allows_none_or_blank_type(self) -> None:
        assessment_none = EmergencyAssessment(
            is_emergency=False,
            emergency_type=None,
            severity="routine",
            immediate_safety_guidance="No immediate hazard reported; monitor area.",
            escalation_required=False,
            confidence=0.92,
        )
        assert assessment_none.emergency_type is None

        assessment_blank = EmergencyAssessment(
            is_emergency=False,
            emergency_type="   ",
            severity="routine",
            immediate_safety_guidance="No immediate hazard reported.",
            escalation_required=False,
            confidence=0.88,
        )
        assert assessment_blank.emergency_type is None

    def test_emergency_without_type_rejected(self) -> None:
        with pytest.raises(ValidationError):
            EmergencyAssessment(
                is_emergency=True,
                emergency_type=None,
                severity="critical",
                immediate_safety_guidance="Evacuate immediately.",
                escalation_required=True,
                confidence=0.95,
            )

        with pytest.raises(ValidationError):
            EmergencyAssessment(
                is_emergency=True,
                emergency_type="  ",
                severity="critical",
                immediate_safety_guidance="Evacuate immediately.",
                escalation_required=True,
                confidence=0.95,
            )

    @pytest.mark.parametrize("bad_confidence", [-0.1, 1.5])
    def test_invalid_confidence_rejected(self, bad_confidence: float) -> None:
        with pytest.raises(ValidationError):
            EmergencyAssessment(
                is_emergency=False,
                severity="routine",
                immediate_safety_guidance="No action needed.",
                escalation_required=False,
                confidence=bad_confidence,
            )


class TestTechnicianRecommendation:
    """Validation tests for TechnicianRecommendation."""

    @pytest.mark.parametrize(
        "availability", ["available", "on_call", "busy", "unavailable"]
    )
    def test_valid_technician_recommendation(self, availability: str) -> None:
        tech = TechnicianRecommendation(
            technician_id="TECH-042",
            name="Alex Rivera",
            skills=[" plumbing ", "leak_detection"],
            availability=availability,
            estimated_arrival_minutes=25,
            rating=4.8,
            recommendation_reason="Closest certified plumber with top rating.",
        )
        assert tech.technician_id == "TECH-042"
        assert tech.skills == ["plumbing", "leak_detection"]
        assert tech.availability == availability
        assert tech.estimated_arrival_minutes == 25
        assert tech.rating == 4.8

    def test_empty_or_blank_skills_rejected(self) -> None:
        with pytest.raises(ValidationError):
            TechnicianRecommendation(
                technician_id="TECH-001",
                name="Alex Rivera",
                skills=[],
                availability="available",
                estimated_arrival_minutes=15,
                rating=4.5,
                recommendation_reason="Fast response.",
            )

        with pytest.raises(ValidationError):
            TechnicianRecommendation(
                technician_id="TECH-001",
                name="Alex Rivera",
                skills=["plumbing", "   "],
                availability="available",
                estimated_arrival_minutes=15,
                rating=4.5,
                recommendation_reason="Fast response.",
            )

    @pytest.mark.parametrize("bad_rating", [-0.1, 5.1])
    def test_invalid_rating_rejected(self, bad_rating: float) -> None:
        with pytest.raises(ValidationError):
            TechnicianRecommendation(
                technician_id="TECH-001",
                name="Alex Rivera",
                skills=["electrical"],
                availability="available",
                estimated_arrival_minutes=10,
                rating=bad_rating,
                recommendation_reason="Nearby technician.",
            )

    def test_negative_eta_rejected(self) -> None:
        with pytest.raises(ValidationError):
            TechnicianRecommendation(
                technician_id="TECH-001",
                name="Alex Rivera",
                skills=["hvac"],
                availability="on_call",
                estimated_arrival_minutes=-5,
                rating=4.2,
                recommendation_reason="On-call HVAC specialist.",
            )


class TestWorkflowStateAndExports:
    """Tests for WorkflowState TypedDict keys and package exports."""

    def test_workflow_state_has_expected_fields(self) -> None:
        hints = get_type_hints(WorkflowState, include_extras=True)
        expected_fields = {
            "complaint_id",
            "property_id",
            "complaint_text",
            "complaint_analysis",
            "emergency_assessment",
            "property_memory",
            "technician_recommendations",
            "emergency_escalation_required",
            "final_result",
            "errors",
        }
        assert set(hints.keys()) == expected_fields

    def test_workflow_state_construction(self) -> None:
        analysis = ComplaintAnalysis(
            issue_type="plumbing",
            severity="urgent",
            required_skill="plumbing",
            safety_risk=True,
            confidence=0.91,
            recommended_action="Shut off main water valve and dispatch plumber.",
        )
        emergency = EmergencyAssessment(
            is_emergency=True,
            emergency_type="active_water_leak",
            severity="urgent",
            immediate_safety_guidance="Turn off the water shutoff valve and move electronics.",
            escalation_required=True,
            confidence=0.9,
        )
        tech = TechnicianRecommendation(
            technician_id="TECH-101",
            name="Jordan Lee",
            skills=["plumbing", "emergency_shutoff"],
            availability="available",
            estimated_arrival_minutes=20,
            rating=4.9,
            recommendation_reason="Available immediately and experienced with active leaks.",
        )

        state: WorkflowState = {
            "complaint_id": "CMP-2026-001",
            "property_id": "PROP-12",
            "complaint_text": "Water is pouring from the bathroom ceiling.",
            "complaint_analysis": analysis,
            "emergency_assessment": emergency,
            "property_memory": {"recent_issues": []},
            "technician_recommendations": [tech],
            "emergency_escalation_required": True,
            "final_result": {"status": "escalated"},
            "errors": [],
        }

        assert state["complaint_id"] == "CMP-2026-001"
        assert state["complaint_analysis"].issue_type == "plumbing"
        assert state["emergency_assessment"].is_emergency is True
        assert len(state["technician_recommendations"]) == 1
        assert state["emergency_escalation_required"] is True

    def test_package_exports(self) -> None:
        for symbol in (
            "ComplaintAnalysis",
            "EmergencyAssessment",
            "TechnicianRecommendation",
            "WorkflowState",
            "IssueType",
            "SeverityLevel",
            "AvailabilityStatus",
        ):
            assert symbol in schemas.__all__
            assert hasattr(schemas, symbol)
