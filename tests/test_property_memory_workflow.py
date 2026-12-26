"""Unit tests for Step 10: Digital Property Passport / Property Memory."""

import copy

import pytest

from agents.technician_agent import match_technicians
from tests.conftest import make_mock_complaint_llm, make_mock_emergency_llm
from workflows.approval_workflow import run_owner_approval_workflow
from workflows.complaint_workflow import run_complaint_workflow
from workflows.property_memory_workflow import (
    PropertyIsolationError,
    PropertyMaintenanceRecord,
    PropertyMemoryDataError,
    PropertyPassport,
    RecurringIssueSummary,
    add_maintenance_record,
    build_property_history_context,
    create_property_passport,
    find_recurring_issues,
    get_property_history,
)
from workflows.repair_job_workflow import create_repair_job, transition_repair_job
from workflows.repair_verification_workflow import verify_repair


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


class TestPropertyPassportCreationAndHistory:
    """Tests for passport creation, grounded record addition, and retrieval."""

    def test_create_empty_property_passport(self) -> None:
        passport = create_property_passport("  PROP-100  ")

        assert isinstance(passport, PropertyPassport)
        assert passport.property_id == "PROP-100"
        assert passport.records == []
        assert passport.record_count == 0
        assert passport.recurring_issues == []
        assert passport.in_memory_only is True
        assert passport.persisted is False
        assert passport.emergency_resolved_by_history is False

    def test_invalid_property_id_rejected(self) -> None:
        with pytest.raises(PropertyMemoryDataError, match="property_id"):
            create_property_passport("   ")

    def test_add_full_grounded_maintenance_record_without_mutating_workflows(
        self,
    ) -> None:
        workflow_state = _run_mocked_complaint(
            "The bedroom AC failed and is not cooling at all.",
            complaint_id="CMP-1001",
            property_id="PROP-101",
        )
        recommendations = match_technicians(
            workflow_state["complaint_analysis"],  # type: ignore[arg-type]
            [
                {
                    "technician_id": "TECH-101",
                    "name": "Morgan Lee",
                    "skills": ["hvac"],
                    "availability": "available",
                    "estimated_arrival_minutes": 20,
                    "rating": 4.8,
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
        verification = verify_repair(
            job,
            repair_evidence={
                "repair_description": "Replaced AC capacitor.",
                "evidence_references": ["photos/ac_after.jpg"],
            },
            tenant_confirmation="confirmed",
            workflow_state=workflow_state,
        )

        wf_snapshot = copy.deepcopy(workflow_state)
        job_snapshot = job.model_copy(deep=True)

        passport = create_property_passport("PROP-101")
        updated = add_maintenance_record(
            passport,
            workflow_state,
            approval_result=approval,
            repair_job=job,
            verification_result=verification,
            recorded_at="2026-12-05T16:20:00+05:30",
        )

        assert passport.record_count == 0
        assert workflow_state == wf_snapshot
        assert job == job_snapshot

        assert updated.record_count == 1
        assert updated.in_memory_only is True
        assert updated.persisted is False

        history = get_property_history(updated)
        assert len(history) == 1
        record = history[0]
        assert isinstance(record, PropertyMaintenanceRecord)
        assert record.complaint_id == "CMP-1001"
        assert record.property_id == "PROP-101"
        assert record.tier == "Tier 2 - Urgent"
        assert record.issue_type == "hvac"
        assert record.approval_status == "approval_granted"
        assert record.repair_job_id == "JOB-CMP-1001"
        assert record.repair_job_status == "completed"
        assert record.referenced_technician_id == "TECH-101"
        assert record.verification_status == "verified"
        assert record.evidence_references == ["photos/ac_after.jpg"]
        assert record.tenant_confirmation_status == "confirmed"
        assert record.recorded_at == "2026-12-05T16:20:00+05:30"

    def test_missing_optional_source_data_does_not_fabricate_values(self) -> None:
        workflow_state = _run_mocked_complaint(
            "Paint is peeling on the bedroom wall.",
            complaint_id="CMP-1002",
            property_id="PROP-102",
        )
        passport = create_property_passport("PROP-102")
        updated = add_maintenance_record(passport, workflow_state)

        record = get_property_history(updated)[0]
        assert record.complaint_id == "CMP-1002"
        assert record.property_id == "PROP-102"
        assert record.approval_status is None
        assert record.repair_job_id is None
        assert record.repair_job_status is None
        assert record.referenced_technician_id is None
        assert record.verification_status is None
        assert record.evidence_references == []
        assert record.tenant_confirmation_status is None
        assert record.recorded_at is None


class TestPropertyIsolationAndConsistency:
    """Tests ensuring strict per-property isolation and ID consistency."""

    def test_property_id_isolation_across_passports_and_queries(self) -> None:
        wf_a = _run_mocked_complaint(
            "The bedroom AC failed and is not cooling at all.",
            complaint_id="CMP-A1",
            property_id="PROP-A",
        )
        wf_b = _run_mocked_complaint(
            "The kitchen cabinet has a loose handle.",
            complaint_id="CMP-B1",
            property_id="PROP-B",
        )

        passport_a = add_maintenance_record(create_property_passport("PROP-A"), wf_a)
        passport_b = add_maintenance_record(create_property_passport("PROP-B"), wf_b)

        history_a = get_property_history(passport_a, property_id="PROP-A")
        history_b = get_property_history(passport_b, property_id="PROP-B")

        assert [r.complaint_id for r in history_a] == ["CMP-A1"]
        assert [r.complaint_id for r in history_b] == ["CMP-B1"]

        with pytest.raises(PropertyIsolationError, match="Property isolation violation"):
            get_property_history(passport_a, property_id="PROP-B")

    def test_mismatched_property_id_and_inconsistent_ids_rejected(self) -> None:
        passport_a = create_property_passport("PROP-A")
        wf_b = _run_mocked_complaint(
            "The bedroom AC failed and is not cooling at all.",
            complaint_id="CMP-B2",
            property_id="PROP-B",
        )

        with pytest.raises(PropertyIsolationError, match="Property isolation violation"):
            add_maintenance_record(passport_a, wf_b)

        wf_a = _run_mocked_complaint(
            "The bedroom AC failed and is not cooling at all.",
            complaint_id="CMP-A2",
            property_id="PROP-A",
        )
        wf_a_other = _run_mocked_complaint(
            "The bedroom AC failed and is not cooling at all.",
            complaint_id="CMP-A3",
            property_id="PROP-A",
        )
        other_job = create_repair_job(wf_a_other)

        with pytest.raises(PropertyMemoryDataError, match="Inconsistent complaint_id"):
            add_maintenance_record(passport_a, wf_a, repair_job=other_job)


class TestRecurringIssuesAndTier1Safety:
    """Tests for deterministic recurring issue detection and Tier 1 emergency preservation."""

    def test_insufficient_history_returns_no_recurring_issues(self) -> None:
        passport = create_property_passport("PROP-200")
        assert find_recurring_issues(passport) == []

        wf_hvac = _run_mocked_complaint(
            "The bedroom AC failed and is not cooling at all.",
            complaint_id="CMP-201",
            property_id="PROP-200",
        )
        wf_paint = _run_mocked_complaint(
            "Paint is peeling on the bedroom wall.",
            complaint_id="CMP-202",
            property_id="PROP-200",
        )

        passport = add_maintenance_record(passport, wf_hvac)
        assert find_recurring_issues(passport) == []

        passport = add_maintenance_record(passport, wf_paint)
        assert find_recurring_issues(passport) == []

    def test_recurring_issue_detection_distinguishes_possible_from_confirmed_root_cause(
        self,
    ) -> None:
        passport = create_property_passport("PROP-201")
        wf_1 = _run_mocked_complaint(
            "The bedroom AC failed and is not cooling at all.",
            complaint_id="CMP-301",
            property_id="PROP-201",
        )
        wf_2 = _run_mocked_complaint(
            "The living room AC is not cooling properly.",
            complaint_id="CMP-302",
            property_id="PROP-201",
        )

        passport = add_maintenance_record(passport, wf_1)
        passport = add_maintenance_record(passport, wf_2)

        recurring = find_recurring_issues(passport)
        assert len(recurring) == 1
        item = recurring[0]
        assert isinstance(item, RecurringIssueSummary)
        assert item.issue_type == "hvac"
        assert item.occurrence_count == 2
        assert item.complaint_ids == ["CMP-301", "CMP-302"]
        assert item.root_cause_confirmed is False
        assert "not confirmed" in item.summary.lower()
        assert "possible recurring" in item.summary.lower()

        context = build_property_history_context(passport, property_id="PROP-201")
        assert context["record_count"] == 2
        assert len(context["recurring_issues"]) == 1
        assert context["in_memory_only"] is True
        assert context["emergency_resolved_by_history"] is False

    def test_tier1_emergency_information_preserved_in_property_memory(self) -> None:
        wf_critical = _run_mocked_complaint(
            "Water is flooding the living room floor from a burst pipe.",
            complaint_id="CMP-999",
            property_id="PROP-999",
        )
        passport = create_property_passport("PROP-999")
        passport = add_maintenance_record(passport, wf_critical)

        record = get_property_history(passport)[0]
        assert record.tier == "Tier 1 - Critical"
        assert record.is_emergency is True
        assert record.emergency_escalation_required is True
        assert record.safety_guidance_delayed is False
        assert "local emergency services" in record.immediate_safety_guidance.lower()
        assert passport.emergency_resolved_by_history is False

        context = build_property_history_context(passport)
        assert context["has_prior_emergencies"] is True
        assert context["emergency_resolved_by_history"] is False
