"""Integration service connecting FastAPI with Propverse AI Complaint & Emergency agents."""

from dataclasses import dataclass
import logging
import os
from pathlib import Path
import sys
from typing import Any, Mapping, Optional

from app.config import settings
from app.constants import SERVICE_TYPES

logger = logging.getLogger(__name__)


def _ensure_propverse_ai_on_path() -> Path:
    """Resolve and add the Propverse AI project root to sys.path if needed."""
    env_override = (os.getenv("PROPVERSE_AI_PATH") or settings.PROPVERSE_AI_PATH or "").strip()
    ai_root = (
        Path(env_override).resolve()
        if env_override
        else Path(__file__).resolve().parents[4] / "Propverse AI"
    )
    if str(ai_root) not in sys.path:
        sys.path.insert(0, str(ai_root))
    return ai_root


_ensure_propverse_ai_on_path()

# Import workflows before any Propverse AI `services.*` module to avoid circular imports.
from workflows.complaint_workflow import (  # noqa: E402
    _build_emergency_context,
    _derive_tier_outcome,
)
from agents.complaint_agent import (  # noqa: E402
    ComplaintAgentError,
    analyze_complaint,
)
from agents.emergency_agent import (  # noqa: E402
    EmergencyAgentError,
    _build_deterministic_tier1_assessment,
    _match_tier1_safety_rule,
    assess_emergency,
)
from schemas.complaint_schema import ComplaintAnalysis  # noqa: E402
from schemas.emergency_schema import EmergencyAssessment  # noqa: E402

_SKILL_TO_SERVICE_TYPE: dict[str, str] = {
    "plumber": "plumber",
    "plumbing": "plumber",
    "pipe": "plumber",
    "drain": "plumber",
    "drainage": "plumber",
    "water_heater": "plumber",
    "leak_detection": "plumber",
    "electrician": "electrician",
    "electrical": "electrician",
    "wiring": "electrician",
    "hvac": "ac_technician",
    "hvac_technician": "ac_technician",
    "ac": "ac_technician",
    "ac_repair": "ac_technician",
    "ac_technician": "ac_technician",
    "air_conditioning": "ac_technician",
    "carpenter": "carpenter",
    "carpentry": "carpenter",
    "structural": "carpenter",
    "civil_masonry_technician": "carpenter",
    "painter": "painter",
    "painting": "painter",
    "cleaner": "cleaner",
    "cleaning": "cleaner",
    "hygiene_remediation": "cleaner",
    "pest_control": "pest_control",
    "pest": "pest_control",
    "gardener": "gardener",
    "gardening": "gardener",
    "appliance": "appliance_repair",
    "appliance_repair": "appliance_repair",
    "appliance_technician": "appliance_repair",
    "acting_driver": "acting_driver",
}

_ISSUE_TYPE_TO_SERVICE_TYPE: dict[str, str] = {
    "plumbing": "plumber",
    "electrical": "electrician",
    "hvac": "ac_technician",
    "structural": "carpenter",
    "appliance": "appliance_repair",
    "other": "general",
}

_SEVERITY_TO_PRIORITY: dict[str, str] = {
    "critical": "urgent",
    "urgent": "urgent",
    "routine": "low",
}

_TIER_TO_PRIORITY: dict[str, str] = {
    "Tier 1 - Critical": "urgent",
    "Tier 2 - Urgent": "urgent",
    "Tier 3 - Routine": "low",
}


@dataclass(frozen=True)
class ComplaintTriageResult:
    """Combined output from Complaint Intelligence and Emergency Assessment agents."""

    processing_status: str  # "completed" | "degraded_tier1" | "ai_failed"
    complaint_analysis: Optional[ComplaintAnalysis]
    emergency_assessment: Optional[EmergencyAssessment]
    tier: Optional[str]
    emergency_escalation_required: bool
    owner_manager_notification_required: bool
    technician_response_required: Optional[str]
    immediate_safety_guidance: Optional[str]
    recommended_next_step: Optional[str]
    safety_floor_applied: bool
    is_emergency: bool = False
    maintenance_urgency: Optional[str] = None
    recommended_response_window: Optional[str] = None
    contradiction_detected: bool = False
    uncertainty_detected: bool = False
    error: Optional[str] = None


def map_ai_to_backend_service_type(analysis: Optional[ComplaintAnalysis]) -> str:
    """Map AI required_skill / issue_type onto backend SERVICE_TYPES keys."""
    if analysis is None:
        return "general"

    skill_key = analysis.required_skill.strip().lower().replace(" ", "_").replace("-", "_")
    for prefix in ("licensed_", "certified_", "senior_", "master_"):
        if skill_key.startswith(prefix):
            skill_key = skill_key[len(prefix) :]
            break

    mapped = _SKILL_TO_SERVICE_TYPE.get(skill_key)
    if mapped and mapped in SERVICE_TYPES:
        return mapped

    issue_mapped = _ISSUE_TYPE_TO_SERVICE_TYPE.get(analysis.issue_type, "general")
    if issue_mapped in SERVICE_TYPES:
        return issue_mapped
    return "general"


def map_ai_severity_to_priority(
    assessment: Optional[EmergencyAssessment] = None,
    analysis: Optional[ComplaintAnalysis] = None,
    *,
    tier: Optional[str] = None,
    maintenance_urgency: Optional[str] = None,
) -> str:
    """Map authoritative AI final tier (and fallback urgency/severity) onto backend priority ('low'|'normal'|'urgent')."""
    if tier is not None:
        if tier in _TIER_TO_PRIORITY:
            return _TIER_TO_PRIORITY[tier]
        logger.warning("Invalid AI tier received for priority mapping: %r", tier)
    if maintenance_urgency is not None and maintenance_urgency in _SEVERITY_TO_PRIORITY:
        return _SEVERITY_TO_PRIORITY[maintenance_urgency]
    if assessment is not None:
        return _SEVERITY_TO_PRIORITY.get(assessment.severity, "normal")
    if analysis is not None:
        if analysis.maintenance_urgency and analysis.maintenance_urgency in _SEVERITY_TO_PRIORITY:
            return _SEVERITY_TO_PRIORITY[analysis.maintenance_urgency]
        return _SEVERITY_TO_PRIORITY.get(analysis.severity, "normal")
    return "normal"


def _sanitize_error_message(exc: Exception) -> str:
    """Return a concise, secret-safe error summary suitable for API responses and logs."""
    name = type(exc).__name__
    raw = str(exc).strip()
    if "GROQ_API_KEY" in raw or "api_key" in raw.lower():
        return f"{name}: AI provider configuration is missing or invalid."
    return f"{name}: {raw[:300]}" if raw else name


def compute_ai_validation_flags(
    processing_status: str,
    contradiction_detected: bool,
    uncertainty_detected: bool,
) -> tuple[bool, str]:
    """Derive human-review and validation state for completed, degraded Tier 1, or failed triage."""
    if processing_status == "degraded_tier1":
        return True, "needs_review"
    if processing_status != "completed":
        return True, "failed"
    if contradiction_detected or uncertainty_detected:
        return True, "needs_review"
    return False, "validated"


def _build_degraded_tier1_result(
    fallback_assessment: EmergencyAssessment,
    tier_outcome: Mapping[str, Any],
    *,
    analysis: Optional[ComplaintAnalysis],
    safe_error: str,
) -> ComplaintTriageResult:
    """Build degraded Tier 1 triage result when LLM enrichment fails but safety floor succeeds."""
    resolved_tier = tier_outcome.get("tier")
    status = "degraded_tier1" if resolved_tier == "Tier 1 - Critical" else "ai_failed"
    return ComplaintTriageResult(
        processing_status=status,
        complaint_analysis=analysis,
        emergency_assessment=fallback_assessment,
        tier=resolved_tier,
        emergency_escalation_required=bool(tier_outcome.get("emergency_escalation_required", True)),
        owner_manager_notification_required=bool(
            tier_outcome.get("owner_manager_notification_required", True)
        ),
        technician_response_required=tier_outcome.get(
            "technician_response_required", "immediate_emergency_response"
        ),
        immediate_safety_guidance=fallback_assessment.immediate_safety_guidance,
        recommended_next_step=tier_outcome.get("recommended_next_step"),
        safety_floor_applied=True,
        is_emergency=bool(tier_outcome.get("is_emergency", True)),
        maintenance_urgency=tier_outcome.get("maintenance_urgency", "critical"),
        recommended_response_window=tier_outcome.get("recommended_response_window", "immediate"),
        contradiction_detected=bool(tier_outcome.get("contradiction_detected", False)),
        uncertainty_detected=bool(tier_outcome.get("uncertainty_detected", False)),
        error=safe_error,
    )


def _deterministic_tier1_fallback(
    complaint_text: str,
    exc: Optional[Exception] = None,
) -> Optional[EmergencyAssessment]:
    """Extract deterministic Tier 1 emergency assessment when an agent fails."""
    if isinstance(exc, EmergencyAgentError) and exc.deterministic_fallback is not None:
        return exc.deterministic_fallback
    matched_rule = _match_tier1_safety_rule(complaint_text)
    if matched_rule is not None:
        return _build_deterministic_tier1_assessment(matched_rule)
    return None


def run_complaint_triage(
    complaint_text: str,
    *,
    property_memory: Optional[Mapping[str, Any]] = None,
    complaint_llm: Optional[Any] = None,
    emergency_llm: Optional[Any] = None,
) -> ComplaintTriageResult:
    """Run Complaint Intelligence and Emergency Assessment agents and combine outputs.

    Preserves deterministic Tier 1 safety floor behavior even if either LLM call fails.
    """
    if not isinstance(complaint_text, str) or not complaint_text.strip():
        raise ValueError("complaint_text must be a non-empty string.")

    cleaned_text = complaint_text.strip()
    matched_tier1_rule = _match_tier1_safety_rule(cleaned_text)

    try:
        analysis = analyze_complaint(
            cleaned_text,
            property_memory=property_memory,
            llm=complaint_llm,
        )
    except (ComplaintAgentError, Exception) as exc:
        safe_error = _sanitize_error_message(exc)
        logger.warning("Complaint Intelligence Agent failed: %s", safe_error)
        fallback_assessment = _deterministic_tier1_fallback(cleaned_text)
        if fallback_assessment is not None:
            tier_outcome = _derive_tier_outcome(
                fallback_assessment,
                analysis=None,
                complaint_text=cleaned_text,
            )
            return _build_degraded_tier1_result(
                fallback_assessment,
                tier_outcome,
                analysis=None,
                safe_error=safe_error,
            )
        return ComplaintTriageResult(
            processing_status="ai_failed",
            complaint_analysis=None,
            emergency_assessment=None,
            tier=None,
            emergency_escalation_required=False,
            owner_manager_notification_required=False,
            technician_response_required=None,
            immediate_safety_guidance=None,
            recommended_next_step=None,
            safety_floor_applied=False,
            is_emergency=False,
            maintenance_urgency=None,
            recommended_response_window=None,
            contradiction_detected=False,
            uncertainty_detected=True,
            error=safe_error,
        )

    emergency_input = _build_emergency_context(cleaned_text, analysis)
    try:
        assessment = assess_emergency(
            emergency_input,
            raw_complaint_text=cleaned_text,
            llm=emergency_llm,
        )
    except (EmergencyAgentError, Exception) as exc:
        safe_error = _sanitize_error_message(exc)
        logger.warning("Emergency Assessment Agent failed: %s", safe_error)
        fallback_assessment = _deterministic_tier1_fallback(cleaned_text, exc)
        if fallback_assessment is not None:
            tier_outcome = _derive_tier_outcome(
                fallback_assessment,
                analysis=analysis,
                complaint_text=cleaned_text,
            )
            return _build_degraded_tier1_result(
                fallback_assessment,
                tier_outcome,
                analysis=analysis,
                safe_error=safe_error,
            )
        return ComplaintTriageResult(
            processing_status="ai_failed",
            complaint_analysis=analysis,
            emergency_assessment=None,
            tier=None,
            emergency_escalation_required=False,
            owner_manager_notification_required=False,
            technician_response_required=None,
            immediate_safety_guidance=None,
            recommended_next_step=None,
            safety_floor_applied=False,
            is_emergency=False,
            maintenance_urgency=None,
            recommended_response_window=None,
            contradiction_detected=False,
            uncertainty_detected=True,
            error=safe_error,
        )

    tier_outcome = _derive_tier_outcome(
        assessment,
        analysis=analysis,
        complaint_text=cleaned_text,
    )
    resolved_tier = tier_outcome.get("tier") if isinstance(tier_outcome, Mapping) else None
    if resolved_tier not in _TIER_TO_PRIORITY:
        invalid_msg = f"Invalid or missing AI Engine classification tier: {resolved_tier!r}"
        logger.error(invalid_msg)
        return ComplaintTriageResult(
            processing_status="ai_failed",
            complaint_analysis=analysis,
            emergency_assessment=assessment,
            tier=None,
            emergency_escalation_required=False,
            owner_manager_notification_required=False,
            technician_response_required=None,
            immediate_safety_guidance=assessment.immediate_safety_guidance,
            recommended_next_step=None,
            safety_floor_applied=matched_tier1_rule is not None,
            is_emergency=False,
            maintenance_urgency=None,
            recommended_response_window=None,
            contradiction_detected=(
                bool(tier_outcome.get("contradiction_detected", False))
                if isinstance(tier_outcome, Mapping)
                else False
            ),
            uncertainty_detected=True,
            error=invalid_msg,
        )

    resolved_is_emergency = bool(
        tier_outcome.get(
            "is_emergency",
            resolved_tier == "Tier 1 - Critical" or assessment.is_emergency,
        )
    )
    default_urgency = (
        "critical"
        if resolved_tier == "Tier 1 - Critical"
        else ("urgent" if resolved_tier == "Tier 2 - Urgent" else "routine")
    )
    default_window = (
        "immediate"
        if resolved_tier == "Tier 1 - Critical"
        else ("within_24_hours" if resolved_tier == "Tier 2 - Urgent" else "routine_schedule")
    )
    return ComplaintTriageResult(
        processing_status="completed",
        complaint_analysis=analysis,
        emergency_assessment=assessment,
        tier=resolved_tier,
        emergency_escalation_required=tier_outcome["emergency_escalation_required"],
        owner_manager_notification_required=tier_outcome["owner_manager_notification_required"],
        technician_response_required=tier_outcome["technician_response_required"],
        immediate_safety_guidance=assessment.immediate_safety_guidance,
        recommended_next_step=tier_outcome["recommended_next_step"],
        safety_floor_applied=matched_tier1_rule is not None,
        is_emergency=resolved_is_emergency,
        maintenance_urgency=tier_outcome.get("maintenance_urgency", default_urgency),
        recommended_response_window=tier_outcome.get("recommended_response_window", default_window),
        contradiction_detected=bool(tier_outcome.get("contradiction_detected", False)),
        uncertainty_detected=bool(tier_outcome.get("uncertainty_detected", False)),
        error=None,
    )
