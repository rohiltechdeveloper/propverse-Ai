"""Unit tests for Step 7: Owner/Manager Alert + Approval Workflow."""

import pytest

from agents.technician_agent import match_technicians
from schemas.technician_schema import TechnicianRecommendation
from tests.conftest import make_mock_complaint_llm, make_mock_emergency_llm
from workflows.approval_workflow import (
    OwnerAlert,
    OwnerApprovalWorkflowResult,
    prepare_owner_alert,
    run_owner_approval_workflow,
)
from workflows.complaint_workflow import run_complaint_workflow


def _sample_technicians() -> list[dict[str, object]]:
    return [
        {
            "technician_id": "TECH-001",
            "name": "Alex Rivera",
            "skills": ["plumbing", "hvac", "electrical"],
            "availability": "available",
            "estimated_arrival_minutes": 20,
            "rating": 4.9,
        }
    ]


def _run_mocked_complaint_workflow(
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


class TestOwnerAlertPreparation:
    """Tests for preparing grounded owner/manager alert records."""

    def test_alert_record_created_from_valid_workflow_data(self) -> None:
        workflow_state = _run_mocked_complaint_workflow(
            "The bedroom AC failed and is not cooling at all.",
            complaint_id="CMP-701",
            property_id="PROP-12",
        )
        recommendations = match_technicians(
            workflow_state["complaint_analysis"],  # type: ignore[arg-type]
            _sample_technicians(),
            emergency_assessment=workflow_state["emergency_assessment"],
        )

        alert = prepare_owner_alert(
            workflow_state,
            recommendations,
            owner_contact={
                "name": "Jordan Blake",
                "role": "manager",
                "email": "manager@example.com",
            },
        )

        assert isinstance(alert, OwnerAlert)
        assert alert.complaint_id == "CMP-701"
        assert alert.property_id == "PROP-12"
        assert alert.tier == "Tier 2 - Urgent"
        assert alert.issue_type == "hvac"
        assert alert.severity == "urgent"
        assert alert.alert_status == "alert_prepared"
        assert alert.contact_channel_available is True
        assert alert.recipient_name == "Jordan Blake"
        assert alert.recipient_role == "manager"
        assert alert.supplied_channels == ["email"]
        assert len(alert.recommended_technicians) == 1
        assert isinstance(alert.recommended_technicians[0], TechnicianRecommendation)
        assert alert.notification_dispatched is False

    @pytest.mark.parametrize(
        "owner_contact",
        [
            None,
            {},
            {"name": "Jordan Blake", "role": "owner"},
            {"email": "   ", "phone": ""},
        ],
    )
    def test_missing_owner_contact_returns_unaddressable_alert_without_invention(
        self, owner_contact: object
    ) -> None:
        workflow_state = _run_mocked_complaint_workflow(
            "The water heater stopped working and we have no hot water.",
            complaint_id="CMP-702",
            property_id="PROP-14",
        )

        result = run_owner_approval_workflow(
            workflow_state,
            owner_contact=owner_contact,  # type: ignore[arg-type]
        )

        assert result.alert_status == "missing_contact"
        assert result.alert.contact_channel_available is False
        assert result.alert.supplied_channels == []
        assert "not supplied" in result.alert.alert_note.lower()
        assert result.notification_dispatched is False
        assert result.technician_dispatched is False


class TestApprovalDecisionsAndStates:
    """Tests for explicit approval state transitions and invalid input handling."""

    def test_approval_pending_by_default_and_explicit_pending(self) -> None:
        workflow_state = _run_mocked_complaint_workflow(
            "The bedroom AC failed and is not cooling at all.",
            complaint_id="CMP-703",
            property_id="PROP-21",
        )
        contact = {"name": "Owner One", "role": "owner", "phone": "+1-555-0101"}

        default_result = run_owner_approval_workflow(
            workflow_state,
            owner_contact=contact,
        )
        explicit_pending = run_owner_approval_workflow(
            workflow_state,
            owner_contact=contact,
            approval_decision="pending",
        )

        for res in (default_result, explicit_pending):
            assert isinstance(res, OwnerApprovalWorkflowResult)
            assert res.alert_status == "alert_prepared"
            assert res.approval_decision == "pending"
            assert res.approval_status == "approval_pending"
            assert res.auto_approved is False
            assert res.notification_dispatched is False
            assert res.technician_dispatched is False

    def test_approved_decision_records_grant_without_dispatching(self) -> None:
        workflow_state = _run_mocked_complaint_workflow(
            "The kitchen cabinet has a loose handle.",
            complaint_id="CMP-704",
            property_id="PROP-22",
        )
        recommendations = match_technicians(
            workflow_state["complaint_analysis"],  # type: ignore[arg-type]
            [
                {
                    "technician_id": "TECH-CARP",
                    "name": "Casey Carp",
                    "skills": ["carpentry"],
                    "availability": "available",
                    "estimated_arrival_minutes": 30,
                    "rating": 4.7,
                }
            ],
        )

        result = run_owner_approval_workflow(
            workflow_state,
            recommendations,
            owner_contact={"name": "Owner Two", "email": "owner2@example.com"},
            approval_decision="approved",
        )

        assert result.alert_status == "alert_prepared"
        assert result.approval_decision == "approved"
        assert result.approval_status == "approval_granted"
        assert result.auto_approved is False
        assert result.notification_dispatched is False
        assert result.technician_dispatched is False
        assert len(result.recommended_technicians) == 1

    def test_rejected_decision_records_rejection_without_dispatching(self) -> None:
        workflow_state = _run_mocked_complaint_workflow(
            "The bedroom AC failed and is not cooling at all.",
            complaint_id="CMP-705",
            property_id="PROP-23",
        )

        result = run_owner_approval_workflow(
            workflow_state,
            owner_contact={"name": "Manager", "email": "mgr@example.com"},
            approval_decision="REJECTED",
        )

        assert result.alert_status == "alert_prepared"
        assert result.approval_decision == "rejected"
        assert result.approval_status == "approval_rejected"
        assert result.notification_dispatched is False
        assert result.technician_dispatched is False
        assert "do not proceed" in result.next_step_summary.lower()

    @pytest.mark.parametrize("bad_decision", ["", "   ", "auto", "yes", True, 123])
    def test_invalid_approval_input_raises_value_error(
        self, bad_decision: object
    ) -> None:
        workflow_state = _run_mocked_complaint_workflow(
            "Paint is peeling on the bedroom wall.",
            complaint_id="CMP-706",
            property_id="PROP-24",
        )

        with pytest.raises(ValueError, match="approval_decision"):
            run_owner_approval_workflow(
                workflow_state,
                owner_contact={"email": "owner@example.com"},
                approval_decision=bad_decision,  # type: ignore[arg-type]
            )


class TestTier1EmergencyPreservation:
    """Tests ensuring Tier 1 safety guidance and escalation never wait for approval."""

    @pytest.mark.parametrize(
        ("approval_decision", "expected_status"),
        [
            (None, "approval_pending"),
            ("pending", "approval_pending"),
            ("approved", "approval_granted"),
            ("rejected", "approval_rejected"),
        ],
    )
    def test_tier1_safety_guidance_preserved_regardless_of_approval_state(
        self,
        approval_decision: str | None,
        expected_status: str,
    ) -> None:
        workflow_state = _run_mocked_complaint_workflow(
            "Water is flooding the living room floor from a burst pipe.",
            complaint_id="CMP-707",
            property_id="PROP-99",
        )

        result = run_owner_approval_workflow(
            workflow_state,
            owner_contact=None,
            approval_decision=approval_decision,
        )

        assert result.tier == "Tier 1 - Critical"
        assert result.alert_status == "missing_contact"
        assert result.approval_status == expected_status
        assert result.emergency_escalation_required is True
        assert result.safety_guidance_delayed is False
        assert "local emergency services" in result.immediate_safety_guidance.lower()
        assert (
            result.alert.immediate_safety_guidance
            == result.immediate_safety_guidance
        )
        assert result.notification_dispatched is False
        assert result.technician_dispatched is False
