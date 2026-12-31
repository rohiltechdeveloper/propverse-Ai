"""Basic LangGraph complaint workflow orchestrator for PROPVERSE AI."""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING, Any, Mapping, Optional

from langgraph.graph import END, START, StateGraph

from agents.complaint_agent import ComplaintAgentError, analyze_complaint
from agents.emergency_agent import (
    EmergencyAgentError,
    _has_credible_emergency_evidence,
    _match_tier1_safety_rule,
    assess_emergency,
)
from agents.semantic_validator import validate_complaint_evidence
from prompts.complaint_prompt import build_complaint_input_with_history
from schemas.complaint_schema import ComplaintAnalysis, ResponseWindow
from schemas.emergency_schema import EmergencyAssessment
from schemas.workflow_schema import (
    PropertyIsolationError,
    PropertyMemoryError,
    WorkflowState,
)

if TYPE_CHECKING:
    from workflows.property_memory_workflow import PropertyPassport


class ComplaintWorkflowError(Exception):
    """Raised when a workflow step fails during complaint orchestration."""


_build_complaint_input_with_history = build_complaint_input_with_history


def _build_emergency_context(
    complaint_text: str,
    complaint_analysis: ComplaintAnalysis,
) -> str:
    """Format complaint text with neutral non-anchoring domain context for the Emergency Agent."""
    lines = [
        complaint_text,
        "",
        "Complaint Analysis Context:",
        f"- issue_type: {complaint_analysis.issue_type}",
        f"- required_skill: {complaint_analysis.required_skill}",
    ]
    if complaint_analysis.affected_component:
        lines.append(f"- affected_component: {complaint_analysis.affected_component}")
    if complaint_analysis.electrical_exposure != "unknown":
        lines.append(f"- electrical_exposure: {complaint_analysis.electrical_exposure}")
    if complaint_analysis.fluid_condition != "unknown":
        lines.append(f"- fluid_condition: {complaint_analysis.fluid_condition}")
    return "\n".join(lines)


@dataclass(frozen=True)
class ResponseWindowPolicy:
    """Configurable mapping from final classification tier to operational response window."""

    tier1_window: ResponseWindow = "immediate"
    tier2_window: ResponseWindow = "within_24_hours"
    tier3_window: ResponseWindow = "routine_schedule"
    uncertainty_requires_human_review: bool = True
    min_confidence_threshold: float = 0.65


DEFAULT_RESPONSE_WINDOWS = ResponseWindowPolicy()


def resolve_response_window(
    tier: str,
    policy: Optional[ResponseWindowPolicy] = None,
) -> ResponseWindow:
    """Resolve the configured response window for a classified tier without hardcoding schedules."""
    active_policy = policy or DEFAULT_RESPONSE_WINDOWS
    if tier == "Tier 1 - Critical":
        return active_policy.tier1_window
    if tier == "Tier 2 - Urgent":
        return active_policy.tier2_window
    return active_policy.tier3_window


def _derive_tier_outcome(
    assessment: EmergencyAssessment,
    *,
    analysis: Optional[ComplaintAnalysis] = None,
    complaint_text: Optional[str] = None,
    response_window_policy: Optional[ResponseWindowPolicy] = None,
) -> dict[str, Any]:
    """Unified final classification policy combining deterministic Tier 1 rules, EmergencyAssessment, and validated ComplaintAnalysis evidence."""
    active_policy = response_window_policy or DEFAULT_RESPONSE_WINDOWS
    cleaned_text = complaint_text.strip() if isinstance(complaint_text, str) and complaint_text.strip() else ""
    tier1_rule_hit = _match_tier1_safety_rule(cleaned_text) if cleaned_text else None
    credible_emergency = _has_credible_emergency_evidence(cleaned_text) if cleaned_text else False
    ev = (
        validate_complaint_evidence(
            cleaned_text,
            analysis=analysis,
            assessment=assessment,
            credible_emergency_hit=(tier1_rule_hit is not None or credible_emergency),
        )
        if cleaned_text
        else None
    )

    contradiction_detected = bool(
        (ev.contradiction_detected if ev is not None else False)
        or (
            isinstance(assessment.reasoning, str)
            and "unsupported emergency label downgraded" in assessment.reasoning.lower()
        )
    )
    low_confidence = assessment.confidence < active_policy.min_confidence_threshold or (
        analysis is not None and analysis.confidence < active_policy.min_confidence_threshold
    )
    uncertainty_detected = bool((ev.uncertainty_detected if ev is not None else False) or low_confidence)

    # 1. Tier 1 precedence: confirmed safety rule OR supported critical emergency assessment.
    # Critical claims unsupported by active context when complaint_text is known are blocked cleanly.
    tier1_from_assessment = bool(assessment.is_emergency or assessment.severity == "critical")
    if tier1_from_assessment and ev is not None and tier1_rule_hit is None and not credible_emergency:
        tier1_from_assessment = False
        contradiction_detected = True

    if tier1_rule_hit is not None or tier1_from_assessment:
        tier = "Tier 1 - Critical"
        return {
            "tier": tier,
            "is_emergency": True,
            "maintenance_urgency": "critical",
            "recommended_response_window": resolve_response_window(tier, active_policy),
            "contradiction_detected": contradiction_detected,
            "uncertainty_detected": uncertainty_detected,
            "emergency_escalation_required": True,
            "owner_manager_notification_required": True,
            "technician_response_required": "immediate_emergency_response",
            "recommended_next_step": (
                "Deliver immediate safety guidance without waiting for approval and escalate urgently."
            ),
        }

    # 2. Tier 2 precedence: active urgent maintenance without confirmed Tier 1 danger.
    # Neither ComplaintAnalysis.critical nor safety_risk=True promotes to Tier 1 without emergency confirmation;
    # nor does EmergencyAssessment.routine suppress a well-supported urgent complaint (e.g., major tap dripping).
    preserve_urgent_from_analysis = False
    if analysis is not None and analysis.severity in ("urgent", "critical"):
        if ev is not None:
            preserve_urgent_from_analysis = (
                ev.has_active_urgent_evidence
                or (
                    not ev.is_minor_or_cosmetic_only
                    and ev.hazard_status == "active"
                    and ev.fluid_condition
                    in (
                        "significant_dripping",
                        "active_leak",
                        "continuous_leak",
                        "overflowing",
                        "accumulated_water",
                    )
                )
            )
        else:
            preserve_urgent_from_analysis = bool(analysis.safety_risk)

    is_urgent = (
        assessment.severity == "urgent"
        or (ev is not None and (ev.has_active_urgent_evidence or ev.maintenance_urgency == "urgent"))
        or preserve_urgent_from_analysis
    )
    if is_urgent:
        tier = "Tier 2 - Urgent"
        return {
            "tier": tier,
            "is_emergency": False,
            "maintenance_urgency": "urgent",
            "recommended_response_window": resolve_response_window(tier, active_policy),
            "contradiction_detected": contradiction_detected,
            "uncertainty_detected": uncertainty_detected,
            "emergency_escalation_required": False,
            "owner_manager_notification_required": True,
            "technician_response_required": "urgent",
            "recommended_next_step": (
                "Require owner or manager notification and schedule an urgent technician response."
            ),
        }

    # 3. Tier 3: routine maintenance without supported urgent or critical evidence.
    tier = "Tier 3 - Routine"
    return {
        "tier": tier,
        "is_emergency": False,
        "maintenance_urgency": "routine",
        "recommended_response_window": resolve_response_window(tier, active_policy),
        "contradiction_detected": contradiction_detected,
        "uncertainty_detected": uncertainty_detected,
        "emergency_escalation_required": False,
        "owner_manager_notification_required": True,
        "technician_response_required": "routine",
        "recommended_next_step": "Notify the owner or manager, record the issue, and schedule routine maintenance.",
    }


def build_complaint_workflow(
    *,
    complaint_llm: Optional[Any] = None,
    emergency_llm: Optional[Any] = None,
    property_passport: Optional[PropertyPassport] = None,
    enable_predictive_maintenance: bool = False,
    predictive_llm: Optional[Any] = None,
    response_window_policy: Optional[ResponseWindowPolicy] = None,
) -> Any:
    """Build and compile the LangGraph StateGraph connecting memory, Complaint, Emergency, and optional Predictive agents."""

    def retrieve_property_memory_node(state: WorkflowState) -> dict[str, Any]:
        current_property_id = state["property_id"]
        if property_passport is not None:
            from workflows.property_memory_workflow import build_property_history_context

            context = build_property_history_context(
                property_passport,
                property_id=current_property_id,
            )
            return {"property_memory": context}

        existing_memory = state.get("property_memory")
        if existing_memory is not None:
            if not isinstance(existing_memory, Mapping):
                raise ValueError("property_memory must be a mapping when provided.")
            mem_property_id = existing_memory.get("property_id")
            if mem_property_id is not None and str(mem_property_id).strip() != current_property_id:
                raise PropertyIsolationError(
                    f"Property isolation violation: workflow property_id is '{current_property_id}' "
                    f"but property_memory is for '{mem_property_id}'."
                )
            return {"property_memory": dict(existing_memory)}

        return {"property_memory": None}

    def analyze_complaint_node(state: WorkflowState) -> dict[str, Any]:
        try:
            analysis = analyze_complaint(
                state["complaint_text"],
                property_memory=state.get("property_memory"),
                llm=complaint_llm,
            )
        except ComplaintAgentError as exc:
            raise ComplaintWorkflowError(
                f"Complaint analysis failed: {exc}"
            ) from exc
        except Exception as exc:
            raise ComplaintWorkflowError(
                f"Unexpected error during complaint analysis: {exc}"
            ) from exc
        return {"complaint_analysis": analysis}

    def assess_emergency_node(state: WorkflowState) -> dict[str, Any]:
        analysis = state.get("complaint_analysis")
        if analysis is None:
            raise ComplaintWorkflowError(
                "Emergency assessment requires complaint_analysis in workflow state."
            )

        emergency_input = _build_emergency_context(state["complaint_text"], analysis)
        try:
            assessment = assess_emergency(
                emergency_input,
                raw_complaint_text=state["complaint_text"],
                llm=emergency_llm,
            )
        except EmergencyAgentError as exc:
            raise ComplaintWorkflowError(
                f"Emergency assessment failed: {exc}"
            ) from exc
        except Exception as exc:
            raise ComplaintWorkflowError(
                f"Unexpected error during emergency assessment: {exc}"
            ) from exc

        escalation_required = bool(
            assessment.is_emergency
            or assessment.escalation_required
            or assessment.severity == "critical"
        )
        return {
            "emergency_assessment": assessment,
            "emergency_escalation_required": escalation_required,
        }

    def finalize_result_node(state: WorkflowState) -> dict[str, Any]:
        analysis = state.get("complaint_analysis")
        assessment = state.get("emergency_assessment")
        if analysis is None or assessment is None:
            raise ComplaintWorkflowError(
                "Cannot finalize workflow without both complaint_analysis and emergency_assessment."
            )

        tier_outcome = _derive_tier_outcome(
            assessment,
            analysis=analysis,
            complaint_text=state.get("complaint_text"),
            response_window_policy=response_window_policy,
        )
        property_memory = state.get("property_memory")
        final_result: dict[str, Any] = {
            "complaint_id": state["complaint_id"],
            "property_id": state["property_id"],
            "complaint_analysis": analysis.model_dump(),
            "emergency_assessment": assessment.model_dump(),
            "immediate_safety_guidance": assessment.immediate_safety_guidance,
            "property_memory": property_memory,
            **tier_outcome,
        }
        return {
            "emergency_escalation_required": tier_outcome["emergency_escalation_required"],
            "final_result": final_result,
        }

    def run_predictive_maintenance_node(state: WorkflowState) -> dict[str, Any]:
        updated_final = dict(state.get("final_result") or {})
        if not enable_predictive_maintenance or property_passport is None:
            updated_final["predictive_maintenance_status"] = "skipped"
            updated_final["predictive_maintenance"] = None
            updated_final["predictive_maintenance_error"] = None
            return {"final_result": updated_final}

        try:
            from agents.predictive_agent import analyze_predictive_maintenance

            report = analyze_predictive_maintenance(
                property_passport,
                property_id=state["property_id"],
                llm=predictive_llm,
            )
        except PropertyIsolationError:
            raise
        except Exception as exc:
            error_msg = f"Predictive maintenance analysis failed: {exc}"
            updated_final["predictive_maintenance_status"] = "failed"
            updated_final["predictive_maintenance"] = None
            updated_final["predictive_maintenance_error"] = str(exc)
            return {"final_result": updated_final, "errors": [error_msg]}

        updated_final["predictive_maintenance_status"] = "completed"
        updated_final["predictive_maintenance"] = report.model_dump()
        updated_final["predictive_maintenance_error"] = None
        return {"final_result": updated_final}

    graph = StateGraph(WorkflowState)
    graph.add_node("retrieve_property_memory", retrieve_property_memory_node)
    graph.add_node("analyze_complaint", analyze_complaint_node)
    graph.add_node("assess_emergency", assess_emergency_node)
    graph.add_node("finalize_result", finalize_result_node)
    graph.add_node("run_predictive_maintenance", run_predictive_maintenance_node)

    graph.add_edge(START, "retrieve_property_memory")
    graph.add_edge("retrieve_property_memory", "analyze_complaint")
    graph.add_edge("analyze_complaint", "assess_emergency")
    graph.add_edge("assess_emergency", "finalize_result")
    graph.add_edge("finalize_result", "run_predictive_maintenance")
    graph.add_edge("run_predictive_maintenance", END)

    return graph.compile()


def run_complaint_workflow(
    complaint_text: str,
    complaint_id: str = "CMP-001",
    property_id: str = "PROP-001",
    *,
    complaint_llm: Optional[Any] = None,
    emergency_llm: Optional[Any] = None,
    property_passport: Optional[PropertyPassport] = None,
    property_memory: Optional[Mapping[str, Any]] = None,
    enable_predictive_maintenance: bool = False,
    predictive_llm: Optional[Any] = None,
    response_window_policy: Optional[ResponseWindowPolicy] = None,
) -> WorkflowState:
    """Run a tenant complaint through Property Memory, Complaint, Emergency, and optional Predictive agents.

    Args:
        complaint_text: Natural-language maintenance complaint from a tenant.
        complaint_id: Identifier for the complaint record.
        property_id: Identifier for the associated property.
        complaint_llm: Optional injected LLM client for Complaint Intelligence Agent.
        emergency_llm: Optional injected LLM client for Emergency Agent.
        property_passport: Optional PropertyPassport to retrieve isolated history context from.
        property_memory: Optional pre-built property history dict when passport is not passed.
        enable_predictive_maintenance: When True and property_passport is supplied, run
            advisory predictive maintenance analysis without altering emergency assessment.
        predictive_llm: Optional injected LLM client for Predictive Maintenance Agent.

    Returns:
        Populated WorkflowState containing property_memory, complaint_analysis,
        emergency_assessment, emergency_escalation_required, final_result, and errors.

    Raises:
        ValueError: If complaint_text, complaint_id, or property_id is empty/invalid.
        PropertyIsolationError: If property_passport or property_memory belongs to another property.
        PropertyMemoryError: If property_passport is invalid.
        ComplaintWorkflowError: If complaint or emergency agent fails during execution.
    """
    if not isinstance(complaint_text, str) or not complaint_text.strip():
        raise ValueError("complaint_text must be a non-empty string.")
    if not isinstance(complaint_id, str) or not complaint_id.strip():
        raise ValueError("complaint_id must be a non-empty string.")
    if not isinstance(property_id, str) or not property_id.strip():
        raise ValueError("property_id must be a non-empty string.")

    if property_passport is not None:
        from workflows.property_memory_workflow import PropertyPassport

        if not isinstance(property_passport, PropertyPassport):
            raise PropertyMemoryError("property_passport must be a PropertyPassport instance.")

    cleaned_property_id = property_id.strip()
    initial_state: WorkflowState = {
        "complaint_id": complaint_id.strip(),
        "property_id": cleaned_property_id,
        "complaint_text": complaint_text.strip(),
        "property_memory": dict(property_memory) if isinstance(property_memory, Mapping) else property_memory,  # type: ignore[typeddict-item]
        "errors": [],
    }

    compiled_workflow = build_complaint_workflow(
        complaint_llm=complaint_llm,
        emergency_llm=emergency_llm,
        property_passport=property_passport,
        enable_predictive_maintenance=enable_predictive_maintenance,
        predictive_llm=predictive_llm,
        response_window_policy=response_window_policy,
    )
    return compiled_workflow.invoke(initial_state)
