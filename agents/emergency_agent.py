"""Emergency Assessment Agent for evaluating residential safety hazards and triage tiers."""

from dataclasses import dataclass
import logging
import re
from typing import Any, Optional

from dotenv import load_dotenv
from langchain_core.messages import BaseMessage, HumanMessage, SystemMessage
from langchain_openai import ChatOpenAI

from agents.llm_config import (
    create_groq_llm,
    invoke_structured_with_json_mode_fallback,
)
from agents.semantic_validator import (
    BENIGN_DEVICE_PHRASES as _BENIGN_DEVICE_PHRASES,
    _strip_post_hypothetical,
    mask_benign_device_nouns as _mask_benign_device_nouns,
    matches_active_evidence,
    matches_positive_in_clause as _matches_positive_pattern,
    split_into_propositions,
    validate_complaint_evidence,
)
from schemas.emergency_schema import EmergencyAssessment

logger = logging.getLogger(__name__)


class EmergencyAgentError(Exception):
    """Base exception for errors raised by the Emergency Agent."""

    def __init__(
        self,
        message: str,
        *,
        deterministic_fallback: Optional[EmergencyAssessment] = None,
    ) -> None:
        super().__init__(message)
        self.deterministic_fallback = deterministic_fallback

    @property
    def immediate_safety_guidance(self) -> Optional[str]:
        """Return deterministic Tier 1 safety guidance when a Tier 1 hazard matched."""
        if self.deterministic_fallback is None:
            return None
        return self.deterministic_fallback.immediate_safety_guidance


class EmergencyConfigurationError(EmergencyAgentError):
    """Raised when required Groq environment configuration is missing."""


class EmergencyAssessmentError(EmergencyAgentError):
    """Raised when the LLM fails to produce a valid EmergencyAssessment."""


EMERGENCY_SYSTEM_PROMPT = """You are a senior residential property safety and emergency triage specialist for PROPVERSE AI.
Your job is to evaluate a tenant's maintenance complaint and return a structured assessment matching the EmergencyAssessment schema.

Emergency Classification Tiers:
1. Tier 1 - Critical (`severity = "critical"`, `is_emergency = true`, `escalation_required = true`):
   - Active dangerous flooding (water pouring/gushing, burst pipe, submerged floor reaching fixtures; NOT contained sink overflow, minor tap dripping with no flooding, historical resolved floods, or hypothetical fears)
   - Exposed live electrical wiring, visible electrical sparks, electric shock, electrical burning smell, or water directly contacting or entering live electrical equipment (e.g., water pouring onto outlets, entering a live panel, flooding reaching electrical fixtures)
   - Active fire or smoke
   - Confirmed active gas leak or sustained un-retracted gas smell
   - Dangerous sewage overflow
   - Serious active structural collapse danger (sagging ceiling, crumbling load-bearing wall, collapsing structure)
   - Lift or elevator entrapment
2. Tier 2 - Urgent (`severity = "urgent"`, `is_emergency = false`, `escalation_required = false`, `recommended_response_window = "within_24_hours"`):
   - Active water leakage near a switchboard or electrical panel WITHOUT confirmed direct contact, wetness on live parts, or sparks
   - Major, high, or continuous tap dripping causing water wastage (no heavy flooding or electrical danger)
   - Continuous ceiling leakage or significant active pipe leakage (without dangerous flooding)
   - AC failure (not cooling), water heater failure (no hot water), serious drain/toilet blockage, contained overflowing sink, or non-critical lock failure
   - Requires prompt maintenance attention, even though `is_emergency` is `false`.
3. Tier 3 - Routine (`severity = "routine"`, `is_emergency = false`, `escalation_required = false`, `recommended_response_window = "routine_schedule"`):
   - Minor occasional tap dripping, loose handles, paint damage, cosmetic tile cracks, dusty AC filter while AC cools normally, squeaky cabinet lock, or historical/resolved reports without urgent defects.

Safety and Semantic Accuracy Rules:
- Independently evaluate immediate life-safety risks from full complaint meaning (English, Tamil, or Tanglish). Do not copy another agent's labels or rely on isolated words ("major", "heavy", "unsafe", "flooding", "AC", "lock").
- Separate emergency detection (`is_emergency`) from urgent maintenance needs (`severity = "urgent"`): a major tap drip or significant plumbing leak without flooding/electrical contact is urgent maintenance (`is_emergency = false`, `severity = "urgent"`), NOT a life-safety emergency!
- A generic word such as "unsafe" or "dangerous" without specific physical hazard evidence is never enough for Tier 1. Explain concrete active facts in `supporting_evidence` and `reasoning`, and populate `hazard_status`, `electrical_exposure` (`direct_contact`, `nearby_wet_area`, `nearby_dry`, `unrelated`), `fluid_condition`, `severity_degree`, and `recommended_response_window`.
- Explicitly exclude negated ("no flooding", "no sparks"), retracted ("Gas smell? No, fresh paint"), historical/resolved ("happened last year", "replaced and works normally"), and hypothetical/preventive ("before flooding happens") statements from active Tier 1 classification—while preserving independent active hazards in multi-issue complaints ("No hot water, breaker tripping with sparks!").
- Water leakage merely near a dry electrical switchboard without direct wetting, entry, or sparks is Tier 2 - Urgent, NOT Tier 1.
- For confirmed Tier 1 emergencies, provide clear, safety-first protective guidance immediately without waiting for owner or manager approval, instructing occupants to move to safety and contact local emergency services immediately.
- Never instruct anyone to touch exposed wiring, enter flooded areas, operate wet electrical panels, or attempt hazardous repairs. Never invent phone numbers or claim emergency services were already contacted.
- Set `emergency_type` to a concise snake_case label when `is_emergency` is `true`, and `null` when `is_emergency` is `false`.
- Keep `supporting_evidence`, `reasoning`, and `immediate_safety_guidance` concise (1-2 short factual sentences without duplication) and return only valid structured output matching the EmergencyAssessment schema."""


@dataclass(frozen=True)
class _Tier1SafetyRule:
    """Deterministic Tier 1 safety floor guard that an LLM response cannot override."""

    patterns: tuple[str, ...]
    emergency_type: str
    immediate_safety_guidance: str
    confidence: float
    require_all_groups: tuple[tuple[str, ...], ...] = ()


_TIER1_CRITICAL_RULES: tuple[_Tier1SafetyRule, ...] = (
    _Tier1SafetyRule(
        patterns=("electric shock", "electrical shock"),
        require_all_groups=(
            (
                "water",
                "leak",
                "leaking",
                "dripping",
                "drip",
                "flood",
                "flooding",
                "wet",
                "seepage",
                "pouring",
                "soaked",
            ),
            (
                "electric",
                "electrical",
                "outlet",
                "socket",
                "switch",
                "switchboard",
                "breaker",
                "panel",
                "wiring",
                "wire",
            ),
            (
                "onto",
                "into",
                "inside",
                "through",
                "entering",
                "touching",
                "contact",
                "contacting",
                "wet switch",
                "wet switchboard",
                "wet outlet",
                "wet socket",
                "wet panel",
                "wet breaker",
                "wet wiring",
                "is wet",
                "got wet",
                "soaked",
                "flooding",
                "flooded",
                "pouring",
                "live",
                "spark",
                "sparks",
                "sparking",
                "short circuit",
                "shock",
            ),
        ),
        emergency_type="water_near_electrical_hazard",
        immediate_safety_guidance=(
            "Move away from the wet area immediately, do not enter standing water or touch electrical "
            "switches, outlets, or breaker panels, and contact local emergency services and building "
            "support right away."
        ),
        confidence=0.96,
    ),
    _Tier1SafetyRule(
        patterns=(
            "exposed live wiring",
            "exposed wiring",
            "live wiring",
            "exposed wire",
            "live wire",
            "spark",
            "sparks",
            "sparking",
            "short circuit",
            "burning smell",
        ),
        require_all_groups=(
            ("exposed", "live", "bare"),
            ("wire", "wires", "wiring", "cable"),
        ),
        emergency_type="exposed_electrical_wiring",
        immediate_safety_guidance=(
            "Stay clear of the affected area immediately, do not touch exposed wires or attempt any "
            "repair, move to safety, and contact local emergency services immediately."
        ),
        confidence=0.96,
    ),
    _Tier1SafetyRule(
        patterns=("fire", "smoke", "flames"),
        emergency_type="fire_or_smoke",
        immediate_safety_guidance=(
            "Evacuate the building immediately using stairs rather than elevators, move to a safe "
            "outdoor location, and contact local emergency services immediately."
        ),
        confidence=0.97,
    ),
    _Tier1SafetyRule(
        patterns=("gas leak", "gas smell", "smell gas", "lpg leak", "natural gas"),
        emergency_type="gas_leak",
        immediate_safety_guidance=(
            "Evacuate the unit immediately without operating electrical switches or open flames, "
            "move to fresh air, and contact local emergency services from a safe location."
        ),
        confidence=0.97,
    ),
    _Tier1SafetyRule(
        patterns=("sewage overflow", "sewage backup", "raw sewage"),
        require_all_groups=(("sewage",), ("overflow", "overflowing", "flood", "flooding", "backup", "backing up")),
        emergency_type="sewage_overflow",
        immediate_safety_guidance=(
            "Keep occupants and pets away from the contaminated area, avoid skin contact or entering "
            "standing sewage, vacate the affected space if needed, and escalate immediately."
        ),
        confidence=0.94,
    ),
    _Tier1SafetyRule(
        patterns=(
            "structural danger",
            "structural instability",
            "collapsing",
            "building shaking",
            "ceiling sagging",
        ),
        require_all_groups=(
            ("collapse", "cave in", "sagging", "crumbling"),
            ("ceiling", "wall", "roof", "balcony", "floor", "structure"),
        ),
        emergency_type="structural_danger",
        immediate_safety_guidance=(
            "Move all occupants out of the affected area to safety immediately, do not re-enter or "
            "disturb the structure, and contact local emergency services right away."
        ),
        confidence=0.95,
    ),
    _Tier1SafetyRule(
        patterns=("lift entrapment", "elevator entrapment"),
        require_all_groups=(("stuck", "trapped"), ("lift", "elevator")),
        emergency_type="lift_entrapment",
        immediate_safety_guidance=(
            "Stay calm inside the elevator cabin, do not attempt to force the doors open, use the "
            "cabin emergency intercom if available, and contact local emergency services immediately."
        ),
        confidence=0.96,
    ),
    _Tier1SafetyRule(
        patterns=(
            "flooding",
            "flooded",
            "burst pipe",
            "water pouring",
            "water gushing",
            "serious water leak",
            "serious water leakage",
            "major water leak",
            "severe water leak",
        ),
        emergency_type="flooding",
        immediate_safety_guidance=(
            "Move to a safe dry area immediately, do not enter flooded areas or touch electrical "
            "fixtures near standing water, and contact local emergency services if safety is threatened."
        ),
        confidence=0.94,
    ),
)


_CONTEXT_MARKER = "\n\nComplaint Analysis Context:\n"

_CREDIBLE_HAZARD_CUES: tuple[str, ...] = (
    "shock",
    "electrocut",
    "arcing",
    "spark",
    "sparks",
    "sparking",
    "short circuit",
    "live wire",
    "exposed wire",
    "exposed wiring",
    "burning smell",
    "electrical burning",
    "smoke",
    "fire",
    "flames",
    "scorched",
    "melted",
    "gas leak",
    "gas smell",
    "smell gas",
    "lpg",
    "cng",
    "fumes",
    "chemical leak",
    "toxic fumes",
    "carbon monoxide",
    "dizzy",
    "dizziness",
    "suffocat",
    "unconscious",
    "structural vibration",
    "structural collapse",
    "collaps",
    "sagging",
    "crumbling",
    "cave in",
    "falling debris",
    "falling concrete",
    "building shaking",
    "flooding",
    "flooded",
    "burst pipe",
    "water pouring",
    "gushing",
    "sewage",
    "trapped",
    "entrap",
    "shattered glass",
)


def _extract_raw_complaint_text(complaint_text: str) -> str:
    """Return only the original resident complaint, excluding appended AI metadata."""
    if _CONTEXT_MARKER in complaint_text:
        return complaint_text.split(_CONTEXT_MARKER, 1)[0].strip()
    idx = complaint_text.find("Complaint Analysis Context:")
    if idx != -1:
        return complaint_text[:idx].strip()
    return complaint_text.strip()


def _clause_matches_rule(clause: str, rule: _Tier1SafetyRule) -> bool:
    """Evaluate a single Tier 1 rule within one non-negated active clause slice."""
    cleaned_clause = _mask_benign_device_nouns(_strip_post_hypothetical(clause))
    if not cleaned_clause:
        return False
    if rule.emergency_type == "flooding" and "contained" in cleaned_clause:
        return False

    pattern_hit = bool(rule.patterns) and any(
        _matches_positive_pattern(cleaned_clause, pattern) for pattern in rule.patterns
    )
    group_hit = bool(rule.require_all_groups) and all(
        any(_matches_positive_pattern(cleaned_clause, kw) for kw in group)
        for group in rule.require_all_groups
    )
    return pattern_hit or group_hit


def _match_tier1_safety_rule(complaint_text: str) -> Optional[_Tier1SafetyRule]:
    """Return a matching Tier 1 safety rule when active (non-negated/historical/hypothetical/retracted) life-safety hazard is present."""
    raw_text = _extract_raw_complaint_text(complaint_text)
    propositions = split_into_propositions(raw_text)
    for rule in _TIER1_CRITICAL_RULES:
        for prop in propositions:
            if prop.is_retracted or prop.is_historical_or_resolved or prop.is_hypothetical_clause:
                continue
            if _clause_matches_rule(prop.text, rule):
                return rule
    return None


_PROTECTIVE_ACTION_PATTERN = re.compile(
    r"\b("
    r"evacuate(?:\s+(?:the\s+\w+|immediately))?|"
    r"move\s+(?:away|to\s+safety|to\s+a\s+safe|to\s+fresh\s+air|(?:all\s+)?occupants\s+out|out\s+of)|"
    r"stay\s+clear|"
    r"keep\s+(?:occupants(?:\s+and\s+pets)?\s+away|away|clear)|"
    r"stay\s+calm\s+inside\s+the\s+(?:elevator|lift)\s+cabin|"
    r"vacate(?:\s+the\s+\w+)?|"
    r"leave\s+(?:the\s+\w+\s+)?immediately"
    r")\b"
)

_NEGATED_PROTECTIVE_ACTION_PATTERN = re.compile(
    r"\b(?:do\s+not|don't|never|avoid|no\s+need\s+to|need\s+not|stop)\s+"
    r"(?:evacuat\w*|leav\w*|mov\w*\s+(?:away|to\s+safety|to\s+a\s+safe|to\s+fresh\s+air|out)|"
    r"stay\w*\s+clear|keep\w*\s+(?:away|clear|occupants\s+away)|"
    r"contact\w*\s+(?:local\s+)?emergency\s+services|call\w*\s+(?:local\s+)?emergency\s+services|"
    r"escalat\w*)\b"
)

_DEFERRAL_OR_MINIMIZATION_PATTERN = re.compile(
    r"\b("
    r"wait(?:\s+for|\s+until)?|"
    r"scheduled\s+maintenance|"
    r"schedule\s+(?:a|an|the)?\s*(?:repair|visit|inspection|maintenance|technician)|"
    r"tomorrow|later|next\s+business\s+day|normal\s+(?:business\s+)?hours|"
    r"safety\s+(?:visit|check|inspection)|"
    r"not\s+an\s+emergency|no\s+emergency|no\s+safety\s+(?:issue|risk|concern|hazard)|"
    r"no\s+immediate\s+(?:danger|hazard|risk)|"
    r"routine(?:\s+maintenance|\s+visit|\s+check)?|"
    r"continue\s+using|keep\s+using|"
    r"stay\s+inside|remain\s+inside"
    r")\b"
)

_ESCALATION_SERVICES_PATTERN = re.compile(
    r"\b(?:contact|call|alert|notify)\s+(?:local\s+)?emergency\s+services\b"
)

_ESCALATION_ANY_PATTERN = re.compile(
    r"\b(?:escalate\s+immediately|(?:contact|call|alert|notify)\s+(?:local\s+)?emergency\s+services)\b"
)


def _build_deterministic_tier1_assessment(rule: _Tier1SafetyRule) -> EmergencyAssessment:
    """Build the authoritative deterministic EmergencyAssessment for a matched Tier 1 rule."""
    return EmergencyAssessment(
        is_emergency=True,
        emergency_type=rule.emergency_type,
        severity="critical",
        immediate_safety_guidance=rule.immediate_safety_guidance,
        escalation_required=True,
        confidence=rule.confidence,
        recommended_response_window="immediate",
        reasoning=f"Deterministic Tier 1 safety rule matched ({rule.emergency_type}).",
    )


def _is_adequate_tier1_guidance(
    guidance: str,
    llm_assessment: EmergencyAssessment,
    rule: _Tier1SafetyRule,
) -> bool:
    """Conservatively check whether LLM guidance satisfies Tier 1 action and escalation rules."""
    if (
        not llm_assessment.is_emergency
        or llm_assessment.severity != "critical"
        or not llm_assessment.escalation_required
    ):
        return False

    if not isinstance(guidance, str):
        return False
    cleaned = guidance.strip()
    if not cleaned:
        return False

    lowered = " ".join(cleaned.lower().split())

    if _NEGATED_PROTECTIVE_ACTION_PATTERN.search(lowered):
        return False
    if _DEFERRAL_OR_MINIMIZATION_PATTERN.search(lowered):
        return False
    if not _PROTECTIVE_ACTION_PATTERN.search(lowered):
        return False

    if "emergency services" in rule.immediate_safety_guidance.lower():
        return bool(_ESCALATION_SERVICES_PATTERN.search(lowered))
    return bool(_ESCALATION_ANY_PATTERN.search(lowered))


def _has_credible_emergency_evidence(raw_text: str) -> bool:
    """Check whether raw complaint text contains active (non-negated/historical/hypothetical) credible emergency evidence."""
    propositions = split_into_propositions(raw_text)
    return any(
        matches_active_evidence(propositions, cue, mask_devices=True)
        for cue in _CREDIBLE_HAZARD_CUES
    )


def _infer_urgent_maintenance_signal(raw_text: str) -> bool:
    """Return True when raw text contains validated active urgent maintenance evidence."""
    return validate_complaint_evidence(raw_text).has_active_urgent_evidence


def _infer_non_emergency_severity(raw_text: str) -> str:
    """Select 'urgent' vs 'routine' when an unsupported LLM critical label is downgraded."""
    ev = validate_complaint_evidence(raw_text)
    return "urgent" if ev.has_active_urgent_evidence else "routine"


def _normalize_unmatched_assessment(
    raw_text: str,
    llm_assessment: EmergencyAssessment,
) -> EmergencyAssessment:
    """Validate unmatched LLM critical/emergency classifications against contextual evidence."""
    credible_hit = _has_credible_emergency_evidence(raw_text)
    ev = validate_complaint_evidence(
        raw_text,
        assessment=llm_assessment,
        credible_emergency_hit=credible_hit,
    )
    if llm_assessment.severity == "critical" or llm_assessment.is_emergency:
        if credible_hit and not ev.has_contained_overflow:
            fallback_type = llm_assessment.emergency_type or "unclassified_critical_emergency"
            return EmergencyAssessment(
                is_emergency=True,
                emergency_type=fallback_type,
                severity="critical",
                immediate_safety_guidance=llm_assessment.immediate_safety_guidance,
                escalation_required=True,
                confidence=llm_assessment.confidence,
                supporting_evidence=llm_assessment.supporting_evidence,
                hazard_status=ev.hazard_status,
                severity_degree=ev.severity_degree,
                electrical_exposure=ev.electrical_exposure,
                fluid_condition=ev.fluid_condition,
                recommended_response_window="immediate",
                reasoning=llm_assessment.reasoning
                or "Active critical hazard confirmed by credible emergency evidence.",
            )

        downgraded_severity = "urgent" if (ev.has_active_urgent_evidence or ev.has_contained_overflow) else "routine"
        guidance = (
            "No immediate life-safety emergency was confirmed, but urgent maintenance inspection "
            "is required; keep electrical areas dry and avoid direct contact until serviced."
            if downgraded_severity == "urgent"
            else (
                "No immediate life-safety hazard was confirmed from the complaint; "
                "schedule appropriate maintenance inspection and escalate if hazardous conditions develop."
            )
        )
        return EmergencyAssessment(
            is_emergency=False,
            emergency_type=None,
            severity=downgraded_severity,  # type: ignore[arg-type]
            immediate_safety_guidance=guidance,
            escalation_required=False,
            confidence=llm_assessment.confidence,
            supporting_evidence=llm_assessment.supporting_evidence,
            hazard_status=ev.hazard_status,
            severity_degree=ev.severity_degree,
            electrical_exposure=ev.electrical_exposure,
            fluid_condition=ev.fluid_condition,
            recommended_response_window=(
                "within_24_hours" if downgraded_severity == "urgent" else "routine_schedule"
            ),
            reasoning=llm_assessment.reasoning
            or (
                "Unsupported emergency label downgraded; active urgent maintenance preserved."
                if downgraded_severity == "urgent"
                else "Unsupported emergency label downgraded; no confirmed safety emergency or urgent defect found."
            ),
        )
    if llm_assessment.severity == "routine" and ev.has_active_urgent_evidence and not ev.is_minor_or_cosmetic_only:
        return EmergencyAssessment(
            is_emergency=False,
            emergency_type=None,
            severity="urgent",
            immediate_safety_guidance=(
                "No immediate life-safety emergency was confirmed, but urgent maintenance inspection "
                "is required; isolate affected utilities if safe and keep electrical fixtures dry until serviced."
            ),
            escalation_required=False,
            confidence=llm_assessment.confidence,
            supporting_evidence=llm_assessment.supporting_evidence,
            hazard_status=ev.hazard_status,
            severity_degree=ev.severity_degree,
            electrical_exposure=ev.electrical_exposure,
            fluid_condition=ev.fluid_condition,
            recommended_response_window="within_24_hours",
            reasoning=llm_assessment.reasoning
            or "Validated active urgent maintenance condition without safety emergency.",
        )
    return llm_assessment


def _enforce_tier1_safety_floor(
    raw_text: str,
    llm_assessment: EmergencyAssessment,
) -> EmergencyAssessment:
    """Prevent an LLM response from downgrading deterministic Tier 1 critical safety rules."""
    rule = _match_tier1_safety_rule(raw_text)
    if rule is None:
        return _normalize_unmatched_assessment(raw_text, llm_assessment)

    guidance = llm_assessment.immediate_safety_guidance
    safe_guidance = (
        guidance.strip()
        if _is_adequate_tier1_guidance(guidance, llm_assessment, rule)
        else rule.immediate_safety_guidance
    )

    resolved_type = (
        llm_assessment.emergency_type
        if (
            llm_assessment.is_emergency
            and llm_assessment.severity == "critical"
            and llm_assessment.emergency_type
        )
        else rule.emergency_type
    )

    return EmergencyAssessment(
        is_emergency=True,
        emergency_type=resolved_type,
        severity="critical",
        immediate_safety_guidance=safe_guidance,
        escalation_required=True,
        confidence=max(llm_assessment.confidence, rule.confidence),
        recommended_response_window="immediate",
        reasoning=llm_assessment.reasoning
        or f"Tier 1 safety floor enforced ({rule.emergency_type}).",
    )


def _build_emergency_messages(complaint_text: str) -> list[BaseMessage]:
    """Build system and human messages for emergency assessment."""
    return [
        SystemMessage(content=EMERGENCY_SYSTEM_PROMPT),
        HumanMessage(content=f"Tenant maintenance complaint:\n{complaint_text}"),
    ]


def _create_groq_llm() -> Any:
    """Load Groq configuration from project-root .env and create a Groq LLM client."""
    return create_groq_llm(
        error_cls=EmergencyConfigurationError,
        dotenv_loader=load_dotenv,
        chat_openai_cls=ChatOpenAI,
    )


def assess_emergency(
    complaint_text: str,
    *,
    raw_complaint_text: Optional[str] = None,
    llm: Optional[Any] = None,
) -> EmergencyAssessment:
    """Assess whether a tenant complaint is an emergency and provide safety guidance.

    Args:
        complaint_text: Natural-language maintenance complaint (optionally enriched with context).
        raw_complaint_text: Optional original resident complaint without appended AI metadata;
            used for deterministic Tier 1 safety matching when provided.
        llm: Optional ChatOpenAI-compatible client supporting `.with_structured_output()`.

    Returns:
        Validated EmergencyAssessment instance.

    Raises:
        ValueError: If complaint_text is empty, whitespace-only, or not a string.
        EmergencyConfigurationError: If Groq configuration is missing or invalid.
        EmergencyAssessmentError: If LLM invocation or structured output validation fails.
    """
    if not isinstance(complaint_text, str) or not complaint_text.strip():
        raise ValueError("complaint_text must be a non-empty string.")

    cleaned_text = complaint_text.strip()
    raw_text = (
        raw_complaint_text.strip()
        if isinstance(raw_complaint_text, str) and raw_complaint_text.strip()
        else _extract_raw_complaint_text(cleaned_text)
    )
    matched_rule = _match_tier1_safety_rule(raw_text)
    deterministic_fallback = (
        _build_deterministic_tier1_assessment(matched_rule)
        if matched_rule is not None
        else None
    )
    messages = _build_emergency_messages(cleaned_text)

    try:
        client = llm if llm is not None else _create_groq_llm()
        result = invoke_structured_with_json_mode_fallback(
            client,
            EmergencyAssessment,
            messages,
            logger=logger,
        )
        if isinstance(result, EmergencyAssessment):
            validated = result
        elif isinstance(result, dict):
            payload = dict(result)
            raw_guidance = payload.get("immediate_safety_guidance")
            if matched_rule is not None and (
                raw_guidance is None
                or (isinstance(raw_guidance, str) and not raw_guidance.strip())
            ):
                payload["immediate_safety_guidance"] = matched_rule.immediate_safety_guidance
            validated = EmergencyAssessment.model_validate(payload)
        else:
            raise EmergencyAssessmentError(
                f"Unexpected structured output type returned by LLM: {type(result).__name__}",
                deterministic_fallback=deterministic_fallback,
            )
        return _enforce_tier1_safety_floor(raw_text, validated)
    except EmergencyConfigurationError as exc:
        raise EmergencyConfigurationError(
            str(exc),
            deterministic_fallback=deterministic_fallback,
        ) from exc
    except EmergencyAssessmentError as exc:
        raise EmergencyAssessmentError(
            str(exc),
            deterministic_fallback=deterministic_fallback,
        ) from exc
    except Exception as exc:
        raise EmergencyAssessmentError(
            f"Failed to assess emergency with LLM: {exc}",
            deterministic_fallback=deterministic_fallback,
        ) from exc
