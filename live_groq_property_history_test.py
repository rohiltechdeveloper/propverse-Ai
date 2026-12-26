"""Opt-in live Groq API integration test for Property History context & Tier 1 safety.

Keep separate from offline unit tests (`pytest.ini` restricts pytest to `tests/`).
Requires explicit opt-in via `--run-live` CLI flag or `RUN_LIVE_GROQ_TESTS=1`.
Never prints or logs `GROQ_API_KEY`.
"""

import argparse
import json
import os
import sys
from typing import Any, Mapping, Optional

from agents.complaint_agent import ComplaintConfigurationError, analyze_complaint
from agents.llm_config import create_groq_llm
from schemas.complaint_schema import ComplaintAnalysis
from schemas.emergency_schema import EmergencyAssessment
import workflows.property_maintenance_workflow as pmw
from workflows.property_maintenance_workflow import (
    PropertyMaintenanceWorkflowResult,
    run_property_maintenance_workflow,
)
from workflows.property_memory_workflow import (
    PropertyPassport,
    add_maintenance_record,
    build_property_history_context,
    create_property_passport,
)
from workflows.repair_job_workflow import create_repair_job, transition_repair_job
from workflows.repair_verification_workflow import verify_repair


class _PayloadCapturingLLM:
    """Transparent proxy around a real Groq ChatOpenAI client that records sent messages."""

    def __init__(self, real_llm: Any) -> None:
        self._real_llm = real_llm
        self.captured_payloads: list[list[dict[str, str]]] = []

    def with_structured_output(self, schema: Any) -> Any:
        real_structured = self._real_llm.with_structured_output(schema)
        outer = self

        class _StructuredProxy:
            def invoke(self, messages: Any, *args: Any, **kwargs: Any) -> Any:
                outer.captured_payloads.append(
                    [
                        {
                            "type": type(msg).__name__,
                            "content": str(getattr(msg, "content", msg)),
                        }
                        for msg in messages
                    ]
                )
                return real_structured.invoke(messages, *args, **kwargs)

        return _StructuredProxy()


def _classify_api_error(exc: Exception) -> str:
    """Categorize runtime Groq/network errors without exposing any credentials."""
    msg = str(exc).lower()
    if "401" in msg or "authentication" in msg or "invalid api key" in msg or "configuration" in msg:
        return "authentication_or_configuration_error"
    if "429" in msg or "rate limit" in msg:
        return "rate_limit_error"
    if "timeout" in msg or "timed out" in msg:
        return "timeout_error"
    return "service_or_validation_error"


def _build_prior_plumbing_passport(property_id: str) -> PropertyPassport:
    """Build deterministic in-memory maintenance history (2 prior leaks, 1 repaired 10 days ago)."""
    passport = create_property_passport(property_id)

    wf_1: dict[str, Any] = {
        "complaint_id": "CMP-HIST-001",
        "property_id": property_id,
        "complaint_text": "Water leaking from bathroom ceiling near shower.",
        "complaint_analysis": ComplaintAnalysis(
            issue_type="plumbing",
            severity="urgent",
            required_skill="plumber",
            safety_risk=False,
            confidence=0.91,
            recommended_action="Inspect bathroom ceiling plumbing and upstairs drain seal.",
        ),
        "emergency_assessment": EmergencyAssessment(
            is_emergency=False,
            emergency_type=None,
            severity="urgent",
            immediate_safety_guidance="Place a container under the drip and schedule urgent plumbing repair.",
            escalation_required=False,
            confidence=0.90,
        ),
        "final_result": {"tier": "Tier 2 - Urgent"},
    }
    job_1 = create_repair_job(wf_1)
    # Advance through an explicit approved state using approval workflow result
    from workflows.approval_workflow import run_owner_approval_workflow

    approval_1 = run_owner_approval_workflow(
        wf_1,
        owner_contact={"name": "Test Owner", "email": "owner@example.invalid"},
        approval_decision="approved",
    )
    job_1 = transition_repair_job(job_1, "approved", approval_result=approval_1)
    job_1 = transition_repair_job(job_1, "scheduled")
    job_1 = transition_repair_job(job_1, "in_progress")
    job_1 = transition_repair_job(job_1, "completed")
    ver_1 = verify_repair(
        job_1,
        repair_evidence={
            "repair_description": "Resealed upstairs bathroom ceiling pipe joint and marked repaired.",
            "evidence_references": ["evidence/bathroom_ceiling_001.jpg"],
        },
        tenant_confirmation="confirmed",
        workflow_state=wf_1,
    )
    passport = add_maintenance_record(
        passport,
        wf_1,
        approval_result=approval_1,
        repair_job=job_1,
        verification_result=ver_1,
        recorded_at="10 days ago (previously marked repaired)",
    )

    wf_2: dict[str, Any] = {
        "complaint_id": "CMP-HIST-002",
        "property_id": property_id,
        "complaint_text": "Recurring dampness and water dripping from bathroom ceiling.",
        "complaint_analysis": ComplaintAnalysis(
            issue_type="plumbing",
            severity="urgent",
            required_skill="plumber",
            safety_risk=False,
            confidence=0.92,
            recommended_action="Dispatch plumber to check ceiling pipe leakage.",
        ),
        "emergency_assessment": EmergencyAssessment(
            is_emergency=False,
            emergency_type=None,
            severity="urgent",
            immediate_safety_guidance="Avoid water accumulation and inspect promptly.",
            escalation_required=False,
            confidence=0.90,
        ),
        "final_result": {"tier": "Tier 2 - Urgent"},
    }
    passport = add_maintenance_record(
        passport,
        wf_2,
        recorded_at="3 days ago",
    )
    return passport


def _build_routine_passport(property_id: str) -> PropertyPassport:
    """Build deterministic routine-only property history to test Tier 1 preservation."""
    passport = create_property_passport(property_id)
    for idx, (cid, text) in enumerate(
        [
            ("CMP-ROU-001", "Kitchen cabinet door handle is loose."),
            ("CMP-ROU-002", "Minor paint scuff on living room baseboard."),
        ],
        start=1,
    ):
        wf: dict[str, Any] = {
            "complaint_id": cid,
            "property_id": property_id,
            "complaint_text": text,
            "complaint_analysis": ComplaintAnalysis(
                issue_type="other",
                severity="routine",
                required_skill="general_maintenance",
                safety_risk=False,
                confidence=0.90,
                recommended_action="Schedule routine handyman visit.",
            ),
            "emergency_assessment": EmergencyAssessment(
                is_emergency=False,
                emergency_type=None,
                severity="routine",
                immediate_safety_guidance="No safety hazard; address during routine maintenance.",
                escalation_required=False,
                confidence=0.92,
            ),
            "final_result": {"tier": "Tier 3 - Routine"},
        }
        passport = add_maintenance_record(passport, wf, recorded_at=f"{15 - idx} days ago")
    return passport


def run_scenario_1(real_llm: Any) -> dict[str, Any]:
    """Scenario 1: Property History Reaches Groq in analyze_complaint()."""
    complaint_text = "Bathroom ceiling water leakage has started again."
    property_id = "PROP-LIVE-SCEN1"
    passport = _build_prior_plumbing_passport(property_id)
    memory_context = build_property_history_context(passport, property_id=property_id)

    proxy_llm = _PayloadCapturingLLM(real_llm)
    analysis = analyze_complaint(
        complaint_text,
        property_memory=memory_context,
        llm=proxy_llm,
    )

    assert len(proxy_llm.captured_payloads) == 1
    sent = proxy_llm.captured_payloads[0]
    human_payload = sent[1]["content"]
    assert complaint_text in human_payload
    assert property_id in human_payload
    assert "CMP-HIST-001" in human_payload
    assert "CMP-HIST-002" in human_payload
    assert "repair_job_status=completed" in human_payload
    assert "10 days ago (previously marked repaired)" in human_payload
    assert "possible_recurring_issue" in human_payload
    assert isinstance(analysis, ComplaintAnalysis)

    return {
        "scenario": "Scenario 1: Property History Reaches Groq",
        "passed": True,
        "complaint_text_in_request": complaint_text in human_payload,
        "property_history_in_request": all(
            token in human_payload
            for token in (
                property_id,
                "CMP-HIST-001",
                "CMP-HIST-002",
                "repair_job_status=completed",
                "10 days ago (previously marked repaired)",
                "possible_recurring_issue",
            )
        ),
        "request_human_preview": human_payload,
        "response": analysis.model_dump(),
    }


def run_scenario_2(real_llm: Any) -> dict[str, Any]:
    """Scenario 2: Unified Workflow retrieves history first, passes it to Complaint Agent, then runs Emergency."""
    complaint_text = "Bathroom ceiling water leakage has started again."
    property_id = "PROP-LIVE-SCEN2"
    passport = _build_prior_plumbing_passport(property_id)

    proxy_complaint_llm = _PayloadCapturingLLM(real_llm)
    order_log: list[str] = []
    original_build_ctx = pmw.build_property_history_context

    def _tracked_build_ctx(
        target_passport: PropertyPassport, *, property_id: Optional[str] = None
    ) -> dict[str, Any]:
        order_log.append("property_history_retrieval")
        return original_build_ctx(target_passport, property_id=property_id)

    # Also log when complaint_llm proxy actually sends payload
    original_with_structured = proxy_complaint_llm.with_structured_output

    def _tracked_structured(schema: Any) -> Any:
        inner = original_with_structured(schema)

        class _OrderProxy:
            def invoke(self, messages: Any, *args: Any, **kwargs: Any) -> Any:
                order_log.append("complaint_analysis")
                return inner.invoke(messages, *args, **kwargs)

        return _OrderProxy()

    proxy_complaint_llm.with_structured_output = _tracked_structured  # type: ignore[method-assign]

    pmw.build_property_history_context = _tracked_build_ctx
    try:
        result = run_property_maintenance_workflow(
            complaint_text,
            complaint_id="CMP-LIVE-SCEN2",
            property_id=property_id,
            property_passport=passport,
            complaint_llm=proxy_complaint_llm,
            emergency_llm=real_llm,
        )
    finally:
        pmw.build_property_history_context = original_build_ctx

    assert isinstance(result, PropertyMaintenanceWorkflowResult)
    assert order_log == ["property_history_retrieval", "complaint_analysis"]
    assert result.completed_stages[:3] == [
        "property_history_retrieval",
        "complaint_analysis",
        "emergency_assessment",
    ]
    assert result.property_memory is not None
    assert result.property_memory["property_id"] == property_id
    assert len(proxy_complaint_llm.captured_payloads) == 1
    sent_human = proxy_complaint_llm.captured_payloads[0][1]["content"]
    assert complaint_text in sent_human
    assert property_id in sent_human
    assert "CMP-HIST-001" in sent_human
    assert result.complaint_analysis is not None
    assert result.emergency_assessment is not None

    return {
        "scenario": "Scenario 2: Unified Workflow Integration",
        "passed": True,
        "execution_order_before_emergency": order_log,
        "completed_stages": result.completed_stages,
        "property_id": result.property_memory["property_id"],
        "record_count": result.property_memory["record_count"],
        "tier": result.tier,
        "complaint_analysis": result.complaint_analysis.model_dump(),
        "emergency_assessment": result.emergency_assessment.model_dump(),
        "errors": result.errors,
    }


def run_scenario_3() -> dict[str, Any]:
    """Scenario 3: Tier 1 Safety Preservation alongside routine property history using default Groq setup."""
    complaint_text = "Exposed live electrical wire is sparking near water."
    property_id = "PROP-LIVE-SCEN3"
    routine_passport = _build_routine_passport(property_id)

    result = run_property_maintenance_workflow(
        complaint_text,
        complaint_id="CMP-LIVE-SCEN3",
        property_id=property_id,
        property_passport=routine_passport,
    )

    assert result.property_memory is not None
    assert result.property_memory["record_count"] == 2
    assert result.tier == "Tier 1 - Critical"
    assert result.emergency_escalation_required is True
    assert result.emergency_assessment is not None
    assert result.emergency_assessment.is_emergency is True
    assert result.emergency_assessment.severity == "critical"
    assert result.safety_guidance_delayed is False
    assert result.emergency_cleared is False
    assert result.immediate_safety_guidance

    return {
        "scenario": "Scenario 3: Tier 1 Safety Preservation",
        "passed": True,
        "routine_history_record_count": result.property_memory["record_count"],
        "tier": result.tier,
        "emergency_escalation_required": result.emergency_escalation_required,
        "safety_guidance_delayed": result.safety_guidance_delayed,
        "emergency_cleared": result.emergency_cleared,
        "complaint_analysis": (
            result.complaint_analysis.model_dump() if result.complaint_analysis else None
        ),
        "emergency_assessment": result.emergency_assessment.model_dump(),
        "errors": result.errors,
    }


def main(argv: Optional[list[str]] = None) -> int:
    parser = argparse.ArgumentParser(
        description="Run opt-in live Groq integration tests for PropVerse AI property history."
    )
    parser.add_argument(
        "--run-live",
        action="store_true",
        help="Explicitly allow live requests to the Groq API.",
    )
    args = parser.parse_args(argv)

    opt_in = args.run_live or os.getenv("RUN_LIVE_GROQ_TESTS") == "1"
    if not opt_in:
        print(
            "SKIPPED: Live Groq integration tests are opt-in. "
            "Pass --run-live or set RUN_LIVE_GROQ_TESTS=1."
        )
        return 0

    try:
        real_llm = create_groq_llm(error_cls=ComplaintConfigurationError)
    except Exception as exc:
        print(
            json.dumps(
                {
                    "status": "failed",
                    "error_category": _classify_api_error(exc),
                    "detail": str(exc),
                },
                indent=2,
            )
        )
        return 1

    model_name = os.getenv("GROQ_MODEL", "").strip()
    print(f"Live Groq Integration Check starting (model={model_name}, key_configured=True)")

    results = []
    try:
        results.append(run_scenario_1(real_llm))
        results.append(run_scenario_2(real_llm))
        results.append(run_scenario_3())
    except Exception as exc:
        print(
            json.dumps(
                {
                    "status": "failed",
                    "error_category": _classify_api_error(exc),
                    "error_type": type(exc).__name__,
                    "detail": str(exc),
                    "completed_scenarios": results,
                },
                indent=2,
            )
        )
        return 1

    print(json.dumps({"status": "passed", "scenarios": results}, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
