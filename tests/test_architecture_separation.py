"""Tests for Phase 1 AI Engine architecture separation, Tier 3 notifications, and import safety."""

import subprocess
import sys
from pathlib import Path

import pytest

from agents.predictive_agent import (
    PredictiveMaintenanceReport,
    analyze_predictive_history,
)
from schemas.workflow_schema import PropertyIsolationError
from tests.conftest import (
    make_mock_complaint_llm,
    make_mock_emergency_llm,
    make_mock_predictive_llm,
)
from workflows.approval_workflow import run_owner_approval_workflow
from workflows.complaint_workflow import _derive_tier_outcome, run_complaint_workflow

PROJECT_ROOT = Path(__file__).resolve().parent.parent


class TestTier3OwnerNotificationRequirement:
    """Verify Tier 1, Tier 2, and Tier 3 all require owner/manager notification."""

    def test_derive_tier_outcome_requires_owner_notification_for_all_tiers(self) -> None:
        from schemas.emergency_schema import EmergencyAssessment

        tier1 = EmergencyAssessment(
            is_emergency=True,
            emergency_type="fire_or_smoke",
            severity="critical",
            immediate_safety_guidance="Evacuate immediately.",
            escalation_required=True,
            confidence=0.95,
        )
        tier2 = EmergencyAssessment(
            is_emergency=False,
            emergency_type=None,
            severity="urgent",
            immediate_safety_guidance="Schedule urgent repair.",
            escalation_required=False,
            confidence=0.9,
        )
        tier3 = EmergencyAssessment(
            is_emergency=False,
            emergency_type=None,
            severity="routine",
            immediate_safety_guidance="Schedule routine maintenance.",
            escalation_required=False,
            confidence=0.9,
        )

        for assessment in (tier1, tier2, tier3):
            outcome = _derive_tier_outcome(assessment)
            assert outcome["owner_manager_notification_required"] is True

    def test_approval_workflow_marks_tier3_owner_notification_required(self) -> None:
        wf = run_complaint_workflow(
            "Bedroom wall paint faded with minor scratches.",
            complaint_id="CMP-ARCH-T3",
            property_id="PROP-ARCH-3",
            complaint_llm=make_mock_complaint_llm(),
            emergency_llm=make_mock_emergency_llm(),
        )
        approval = run_owner_approval_workflow(
            wf,
            owner_contact={"name": "Owner Three", "email": "owner3@example.com"},
        )
        assert approval.tier == "Tier 3 - Routine"
        assert approval.owner_manager_notification_required is True


class TestCircularImportsAndModuleSeparation:
    """Verify all service/workflow import orders succeed and AI modules avoid operational prototypes."""

    @pytest.mark.parametrize(
        "module_name",
        [
            "services",
            "services.image_storage",
            "services.visual_inspection_service",
            "services.technician_dispatch_service",
            "services.technician_directory",
            "services.notification_service",
            "services.in_memory_store",
            "workflows",
            "workflows.complaint_workflow",
            "workflows.repair_job_workflow",
            "workflows.repair_verification_workflow",
            "workflows.property_memory_workflow",
            "workflows.property_maintenance_workflow",
        ],
    )
    def test_individual_module_import_in_fresh_interpreter_has_no_circular_error(
        self, module_name: str
    ) -> None:
        proc = subprocess.run(
            [sys.executable, "-c", f"import {module_name}"],
            cwd=PROJECT_ROOT,
            capture_output=True,
            text=True,
            timeout=15,
            check=False,
        )
        assert proc.returncode == 0, f"Importing {module_name} failed:\n{proc.stderr}"

    def test_core_ai_modules_do_not_require_offline_operational_prototypes(self) -> None:
        code = (
            "import sys\n"
            "import agents.complaint_agent\n"
            "import agents.emergency_agent\n"
            "import agents.technician_agent\n"
            "import agents.predictive_agent\n"
            "import workflows.complaint_workflow\n"
            "import services.visual_inspection_service\n"
            "forbidden = [\n"
            "    'services.in_memory_store',\n"
            "    'services.technician_directory',\n"
            "    'services.technician_dispatch_service',\n"
            "    'services.notification_service',\n"
            "    'services.image_storage',\n"
            "    'workflows.approval_workflow',\n"
            "    'workflows.repair_job_workflow',\n"
            "    'workflows.repair_verification_workflow',\n"
            "    'workflows.property_memory_workflow',\n"
            "]\n"
            "loaded = [m for m in forbidden if m in sys.modules]\n"
            "assert not loaded, f'Unexpected operational prototype modules loaded: {loaded}'\n"
        )
        proc = subprocess.run(
            [sys.executable, "-c", code],
            cwd=PROJECT_ROOT,
            capture_output=True,
            text=True,
            timeout=15,
            check=False,
        )
        assert proc.returncode == 0, proc.stderr or proc.stdout

    def test_structured_predictive_history_entry_point_works_without_passport(self) -> None:
        report = analyze_predictive_history(
            "PROP-500",
            [
                {
                    "complaint_id": "CMP-1",
                    "property_id": "PROP-500",
                    "issue_type": "hvac",
                    "severity": "urgent",
                    "tier": "Tier 2 - Urgent",
                    "required_skill": "hvac_technician",
                },
                {
                    "complaint_id": "CMP-2",
                    "property_id": "PROP-500",
                    "issue_type": "hvac",
                    "severity": "urgent",
                    "tier": "Tier 2 - Urgent",
                    "required_skill": "hvac_technician",
                },
            ],
            llm=make_mock_predictive_llm(),
        )
        assert isinstance(report, PredictiveMaintenanceReport)
        assert report.property_id == "PROP-500"
        assert report.analyzed_record_count == 2
        assert len(report.recommendations) >= 1

    def test_structured_predictive_history_rejects_cross_property_record(self) -> None:
        with pytest.raises(PropertyIsolationError, match="Property isolation violation"):
            analyze_predictive_history(
                "PROP-A",
                [
                    {
                        "complaint_id": "CMP-X",
                        "property_id": "PROP-B",
                        "issue_type": "plumbing",
                        "severity": "urgent",
                        "tier": "Tier 2 - Urgent",
                    }
                ],
                llm=make_mock_predictive_llm(),
            )
