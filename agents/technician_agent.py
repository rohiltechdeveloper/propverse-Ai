"""Technician Agent for matching maintenance complaints to candidate technicians."""

from dataclasses import dataclass
import re
from typing import Any, Mapping, Optional, Sequence

from dotenv import load_dotenv
from langchain_openai import ChatOpenAI
from pydantic import BaseModel, Field

from agents.llm_config import create_groq_llm
from schemas.complaint_schema import ComplaintAnalysis
from schemas.emergency_schema import EmergencyAssessment
from schemas.technician_schema import AvailabilityStatus, TechnicianRecommendation


class TechnicianAgentError(Exception):
    """Base exception for errors raised by the Technician Agent."""


class TechnicianConfigurationError(TechnicianAgentError):
    """Raised when Groq configuration is missing for technician LLM reranking."""


class TechnicianMatchingError(TechnicianAgentError):
    """Raised when technician ranking via an LLM fails."""


_QUALIFIER_PREFIXES = ("licensed_", "certified_", "senior_", "master_")

_SKILL_GROUPS: tuple[frozenset[str], ...] = (
    frozenset({"plumbing", "plumber", "pipe", "piping", "drain", "drainage", "water_heater", "leak_detection"}),
    frozenset({"electrical", "electrician", "wiring", "circuit", "breaker"}),
    frozenset({"hvac", "hvac_technician", "air_conditioning", "ac", "cooling", "ventilation"}),
    frozenset({"structural", "civil", "masonry", "civil_masonry_technician", "structural_engineer", "structural_carpenter", "concrete"}),
    frozenset({"appliance", "appliance_technician", "appliance_repair"}),
    frozenset({"carpenter", "carpentry", "glazier", "glazier_carpenter", "locksmith"}),
    frozenset({"pest_control", "pest", "exterminator"}),
    frozenset({"elevator", "elevator_technician", "lift"}),
    frozenset({"gas_safety", "gas_safety_technician", "gas"}),
    frozenset({"hygiene_remediation", "hygiene", "sanitation", "mold_remediation"}),
    frozenset({"general_maintenance", "handyman", "building_maintenance", "maintenance"}),
    frozenset({"emergency_response", "fire_safety"}),
)

_AVAILABILITY_RANK: dict[AvailabilityStatus, int] = {
    "available": 0,
    "on_call": 1,
    "busy": 2,
    "unavailable": 3,
}


@dataclass(frozen=True)
class _NormalizedCandidate:
    """Normalized view of a supplied technician record without inventing fields."""

    technician_id: str
    name: str
    skills: list[str]
    availability: AvailabilityStatus
    estimated_arrival_minutes: int
    rating: float
    qualifications: tuple[str, ...]
    has_qualifications_field: bool
    service_areas: tuple[str, ...]
    has_service_area_field: bool


class _LLMRankingOutput(BaseModel):
    """Structured output used only when an LLM is explicitly injected."""

    ranked_technician_ids: list[str] = Field(default_factory=list)


def _normalize_token(value: str) -> str:
    """Normalize a skill, qualification, or service area string for comparison."""
    cleaned = re.sub(r"[\s\-/]+", "_", value.strip().lower())
    return re.sub(r"_+", "_", cleaned).strip("_")


def _strip_qualifier_prefix(token: str) -> str:
    """Strip common credential prefixes to expose the base trade token."""
    for prefix in _QUALIFIER_PREFIXES:
        if token.startswith(prefix):
            return token[len(prefix) :]
    return token


def _skill_matches(required_skill: str, candidate_skills: Sequence[str]) -> bool:
    """Return True if any candidate skill matches the required skill."""
    req_norm = _normalize_token(required_skill)
    req_base = _strip_qualifier_prefix(req_norm)
    req_variants = {req_norm, req_base}

    for group in _SKILL_GROUPS:
        if req_norm in group or req_base in group:
            req_variants.update(group)

    for skill in candidate_skills:
        cand_norm = _normalize_token(skill)
        cand_base = _strip_qualifier_prefix(cand_norm)
        if cand_norm in req_variants or cand_base in req_variants:
            return True
    return False


def _extract_qualifications(record: Mapping[str, Any]) -> tuple[tuple[str, ...], bool]:
    """Extract optional qualification strings if present on a technician record."""
    if "qualifications" not in record or record["qualifications"] is None:
        return (), False

    raw = record["qualifications"]
    if isinstance(raw, str):
        items = [raw.strip()] if raw.strip() else []
    elif isinstance(raw, Sequence):
        items = [str(item).strip() for item in raw if str(item).strip()]
    else:
        raise ValueError("Technician 'qualifications' must be a string or sequence of strings.")
    return tuple(items), True


def _extract_service_areas(record: Mapping[str, Any]) -> tuple[tuple[str, ...], bool]:
    """Extract optional location or service area values if present on a record."""
    areas: list[str] = []
    has_field = False

    for key in ("service_area", "location"):
        if key in record and record[key] is not None:
            has_field = True
            val = str(record[key]).strip()
            if val:
                areas.append(val)

    if "service_areas" in record and record["service_areas"] is not None:
        has_field = True
        raw_areas = record["service_areas"]
        if isinstance(raw_areas, str) or not isinstance(raw_areas, Sequence):
            raise ValueError("Technician 'service_areas' must be a sequence of strings.")
        for item in raw_areas:
            val = str(item).strip()
            if val:
                areas.append(val)

    return tuple(areas), has_field


def _normalize_candidate(
    item: Mapping[str, Any] | TechnicianRecommendation,
) -> _NormalizedCandidate:
    """Validate and normalize a supplied technician record without fabricating fields."""
    if isinstance(item, TechnicianRecommendation):
        return _NormalizedCandidate(
            technician_id=item.technician_id,
            name=item.name,
            skills=list(item.skills),
            availability=item.availability,
            estimated_arrival_minutes=item.estimated_arrival_minutes,
            rating=item.rating,
            qualifications=(),
            has_qualifications_field=False,
            service_areas=(),
            has_service_area_field=False,
        )

    if not isinstance(item, Mapping):
        raise ValueError("Each technician record must be a mapping or TechnicianRecommendation.")

    required_fields = (
        "technician_id",
        "name",
        "skills",
        "availability",
        "estimated_arrival_minutes",
        "rating",
    )
    missing = [field for field in required_fields if field not in item or item[field] is None]
    if missing:
        raise ValueError(
            f"Technician record is missing required fields: {', '.join(missing)}."
        )

    validated = TechnicianRecommendation(
        technician_id=item["technician_id"],
        name=item["name"],
        skills=item["skills"],
        availability=item["availability"],
        estimated_arrival_minutes=item["estimated_arrival_minutes"],
        rating=item["rating"],
        recommendation_reason="Preliminary candidate record validation.",
    )
    qualifications, has_qualifications = _extract_qualifications(item)
    service_areas, has_service_area = _extract_service_areas(item)

    return _NormalizedCandidate(
        technician_id=validated.technician_id,
        name=validated.name,
        skills=list(validated.skills),
        availability=validated.availability,
        estimated_arrival_minutes=validated.estimated_arrival_minutes,
        rating=validated.rating,
        qualifications=qualifications,
        has_qualifications_field=has_qualifications,
        service_areas=service_areas,
        has_service_area_field=has_service_area,
    )


def _meets_qualifications(
    candidate: _NormalizedCandidate,
    required_skill: str,
    required_qualifications: Optional[Sequence[str]],
) -> bool:
    """Check qualification requirements when explicit or credentialed criteria are provided."""
    cand_quals = {_normalize_token(q) for q in candidate.qualifications}

    if required_qualifications:
        needed = [_normalize_token(q) for q in required_qualifications if str(q).strip()]
        if not candidate.has_qualifications_field:
            return False
        return all(req in cand_quals for req in needed)

    req_norm = _normalize_token(required_skill)
    implies_credential = any(req_norm.startswith(prefix) for prefix in _QUALIFIER_PREFIXES)
    if implies_credential and candidate.has_qualifications_field:
        if req_norm in cand_quals:
            return True
        base_trade = _strip_qualifier_prefix(req_norm)
        return any(
            req_norm in q or ("licensed" in q and base_trade in q) or ("certified" in q and base_trade in q)
            for q in cand_quals
        )

    return True


def _matches_service_area(
    candidate: _NormalizedCandidate,
    target_area: Optional[str],
) -> tuple[bool, int]:
    """Return (is_eligible, area_rank) for optional service area filtering."""
    if not target_area or not target_area.strip():
        return True, 0

    if not candidate.has_service_area_field or not candidate.service_areas:
        return True, 1

    target_norm = _normalize_token(target_area)
    cand_norms = {_normalize_token(area) for area in candidate.service_areas}
    if target_norm in cand_norms:
        return True, 0
    return False, 2


def _determine_urgency_flags(
    complaint_analysis: ComplaintAnalysis,
    emergency_assessment: Optional[EmergencyAssessment],
) -> tuple[bool, bool]:
    """Return (is_critical, is_urgent) preserving EmergencyAssessment priority."""
    if emergency_assessment is not None:
        is_critical = emergency_assessment.is_emergency or emergency_assessment.severity == "critical"
        is_urgent = not is_critical and emergency_assessment.severity == "urgent"
        return is_critical, is_urgent

    is_critical = complaint_analysis.severity == "critical"
    is_urgent = complaint_analysis.severity == "urgent"
    return is_critical, is_urgent


def _build_grounded_reason(
    candidate: _NormalizedCandidate,
    complaint_analysis: ComplaintAnalysis,
    *,
    is_critical: bool,
    is_urgent: bool,
    matched_area: Optional[str],
) -> str:
    """Build a concise recommendation reason strictly from supplied inputs."""
    parts = [
        f"Matched skill(s) {', '.join(candidate.skills)} for required skill '{complaint_analysis.required_skill}'",
        f"availability: {candidate.availability}",
        f"ETA: {candidate.estimated_arrival_minutes} min",
        f"rating: {candidate.rating:.1f}/5.0",
    ]
    if candidate.has_qualifications_field and candidate.qualifications:
        parts.append(f"qualifications: {', '.join(candidate.qualifications)}")
    if matched_area and candidate.has_service_area_field and candidate.service_areas:
        parts.append(f"service area match: {matched_area.strip()}")

    if is_critical:
        tier_note = (
            "Recommendation only for Tier 1 critical issue; requires urgent escalation and does not "
            "replace immediate safety guidance or confirmed dispatch."
        )
    elif is_urgent:
        tier_note = (
            "Recommendation only for Tier 2 urgent issue; subject to owner/manager notification and "
            "not a confirmed dispatch."
        )
    else:
        tier_note = "Recommendation only for Tier 3 routine maintenance; not a confirmed dispatch."

    return f"{'; '.join(parts)}. {tier_note}"


def _rerank_with_injected_llm(
    candidates: list[_NormalizedCandidate],
    complaint_analysis: ComplaintAnalysis,
    llm: Any,
) -> list[_NormalizedCandidate]:
    """Optionally reorder already-eligible candidates using an injected LLM."""
    candidate_map = {cand.technician_id: cand for cand in candidates}
    candidate_lines = [
        (
            f"- id={c.technician_id}, name={c.name}, skills={c.skills}, "
            f"availability={c.availability}, eta_min={c.estimated_arrival_minutes}, "
            f"rating={c.rating}, qualifications={list(c.qualifications)}, "
            f"service_areas={list(c.service_areas)}"
        )
        for c in candidates
    ]
    prompt = (
        "Rank only the provided eligible technician IDs from best to least suitable for the "
        f"complaint (issue_type={complaint_analysis.issue_type}, "
        f"required_skill={complaint_analysis.required_skill}, "
        f"severity={complaint_analysis.severity}). "
        "Do not invent new technician IDs.\n\n"
        + "\n".join(candidate_lines)
    )

    try:
        structured = llm.with_structured_output(_LLMRankingOutput)
        response = structured.invoke(prompt)
        if isinstance(response, dict):
            parsed = _LLMRankingOutput.model_validate(response)
        elif isinstance(response, _LLMRankingOutput):
            parsed = response
        else:
            raise TechnicianMatchingError(
                f"Unexpected structured ranking output type: {type(response).__name__}"
            )
    except TechnicianAgentError:
        raise
    except Exception as exc:
        raise TechnicianMatchingError(
            f"Failed to rank technicians with LLM: {exc}"
        ) from exc

    ordered: list[_NormalizedCandidate] = []
    seen: set[str] = set()
    for tech_id in parsed.ranked_technician_ids:
        if tech_id in candidate_map and tech_id not in seen:
            ordered.append(candidate_map[tech_id])
            seen.add(tech_id)
    for cand in candidates:
        if cand.technician_id not in seen:
            ordered.append(cand)
    return ordered


def _create_groq_llm() -> Any:
    """Load Groq configuration from project-root .env and create a Groq LLM client."""
    return create_groq_llm(
        error_cls=TechnicianConfigurationError,
        dotenv_loader=load_dotenv,
        chat_openai_cls=ChatOpenAI,
    )


def match_technicians(
    complaint_analysis: ComplaintAnalysis,
    technicians: Optional[Sequence[Mapping[str, Any] | TechnicianRecommendation]] = None,
    *,
    emergency_assessment: Optional[EmergencyAssessment] = None,
    required_qualifications: Optional[Sequence[str]] = None,
    service_area: Optional[str] = None,
    max_results: int = 3,
    use_llm_reranking: bool = False,
    llm: Optional[Any] = None,
    technician_directory: Optional[Any] = None,
) -> list[TechnicianRecommendation]:
    """Match and rank supplied or directory technicians for an analyzed maintenance complaint.

    Args:
        complaint_analysis: Structured ComplaintAnalysis output from Step 3.
        technicians: Supplied technician records (dicts or TechnicianRecommendation objects).
            When None and technician_directory is supplied, pulls active records from the directory.
        emergency_assessment: Optional EmergencyAssessment from Step 4 to respect triage tiers.
        required_qualifications: Optional required certifications/qualifications filter.
        service_area: Optional target property location or service area.
        max_results: Maximum number of recommendations to return.
        use_llm_reranking: When True (or when llm is supplied), rerank eligible candidates with Groq.
        llm: Optional injected LLM client to rank already-eligible candidates.
        technician_directory: Optional in-memory directory providing get_matchable_records().

    Returns:
        Ranked list of TechnicianRecommendation instances, or an empty list when no records
        are supplied or no candidate satisfies the criteria.

    Raises:
        ValueError: If complaint_analysis, technicians, or max_results is invalid.
        TechnicianConfigurationError: If LLM reranking is enabled without valid Groq config.
        TechnicianMatchingError: If LLM reranking fails.
    """
    if not isinstance(complaint_analysis, ComplaintAnalysis):
        raise ValueError("complaint_analysis must be a ComplaintAnalysis instance.")
    if technicians is None and technician_directory is not None:
        if not hasattr(technician_directory, "get_matchable_records"):
            raise ValueError(
                "technician_directory must provide a get_matchable_records() method."
            )
        technicians = technician_directory.get_matchable_records(active_only=True)
    if (
        technicians is None
        or isinstance(technicians, (str, bytes, Mapping))
        or not isinstance(technicians, Sequence)
    ):
        raise ValueError("technicians must be a sequence of technician records.")
    if max_results < 1:
        raise ValueError("max_results must be at least 1.")

    if len(technicians) == 0:
        return []

    is_critical, is_urgent = _determine_urgency_flags(
        complaint_analysis, emergency_assessment
    )

    eligible: list[tuple[tuple[Any, ...], _NormalizedCandidate]] = []
    for raw_record in technicians:
        candidate = _normalize_candidate(raw_record)

        if candidate.availability == "unavailable":
            continue
        if is_critical and candidate.availability == "busy":
            continue
        if not _skill_matches(complaint_analysis.required_skill, candidate.skills):
            continue
        if not _meets_qualifications(
            candidate, complaint_analysis.required_skill, required_qualifications
        ):
            continue

        area_ok, area_rank = _matches_service_area(candidate, service_area)
        if not area_ok:
            continue

        avail_rank = _AVAILABILITY_RANK[candidate.availability]
        if is_critical or is_urgent:
            sort_key: tuple[Any, ...] = (
                area_rank,
                avail_rank,
                candidate.estimated_arrival_minutes,
                -candidate.rating,
                candidate.technician_id,
            )
        else:
            sort_key = (
                area_rank,
                avail_rank,
                -candidate.rating,
                candidate.estimated_arrival_minutes,
                candidate.technician_id,
            )

        eligible.append((sort_key, candidate))

    if not eligible:
        return []

    eligible.sort(key=lambda pair: pair[0])
    ranked_candidates = [candidate for _, candidate in eligible]

    if llm is not None or use_llm_reranking:
        rerank_client = llm if llm is not None else _create_groq_llm()
        ranked_candidates = _rerank_with_injected_llm(
            ranked_candidates, complaint_analysis, rerank_client
        )

    recommendations: list[TechnicianRecommendation] = []
    for candidate in ranked_candidates[:max_results]:
        reason = _build_grounded_reason(
            candidate,
            complaint_analysis,
            is_critical=is_critical,
            is_urgent=is_urgent,
            matched_area=service_area,
        )
        recommendations.append(
            TechnicianRecommendation(
                technician_id=candidate.technician_id,
                name=candidate.name,
                skills=candidate.skills,
                availability=candidate.availability,
                estimated_arrival_minutes=candidate.estimated_arrival_minutes,
                rating=candidate.rating,
                recommendation_reason=reason,
            )
        )

    return recommendations
