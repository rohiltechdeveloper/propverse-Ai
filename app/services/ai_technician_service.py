"""Integration service connecting FastAPI/MySQL bookings with Propverse AI Technician Agent."""

from dataclasses import dataclass
from datetime import datetime, timezone
import re
from typing import Any, Mapping, Optional, Sequence

from sqlalchemy import func
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session
from sqlalchemy.orm.attributes import flag_modified

from app.constants import BACKEND_SKILL_ALIASES, normalize_skill_token
from app.models import MaintenanceRequest, Property, Role, User
from app.pro_models import JobExtra, ProProfile
from app.services.ai_triage_service import _ensure_propverse_ai_on_path

_ensure_propverse_ai_on_path()

from agents.technician_agent import (  # noqa: E402
    TechnicianAgentError,
    match_technicians,
)
from schemas.complaint_schema import ComplaintAnalysis, IssueType, SeverityLevel  # noqa: E402
from schemas.emergency_schema import EmergencyAssessment  # noqa: E402
from schemas.technician_schema import AvailabilityStatus  # noqa: E402

_BACKEND_SKILL_ALIASES = BACKEND_SKILL_ALIASES

_BOOKING_SERVICE_TO_COMPLAINT: dict[str, tuple[IssueType, str]] = {
    "plumber": ("plumbing", "plumber"),
    "plumbing": ("plumbing", "plumber"),
    "electrician": ("electrical", "electrician"),
    "electrical": ("electrical", "electrician"),
    "ac_technician": ("hvac", "hvac_technician"),
    "ac_repair": ("hvac", "hvac_technician"),
    "hvac": ("hvac", "hvac_technician"),
    "appliance_repair": ("appliance", "appliance_repair"),
    "appliance": ("appliance", "appliance_repair"),
    "carpenter": ("other", "carpenter"),
    "carpentry": ("other", "carpenter"),
    "painter": ("other", "painter"),
    "painting": ("other", "painter"),
    "cleaner": ("other", "cleaner"),
    "cleaning": ("other", "cleaner"),
    "pest_control": ("other", "pest_control"),
    "gardener": ("other", "gardener"),
    "acting_driver": ("other", "acting_driver"),
    "general": ("other", "general_maintenance"),
}

_ETA_PLACEHOLDER_RE = re.compile(r";\s*ETA:\s*0\s*min\b")


@dataclass(frozen=True)
class MatchedTechnicianItem:
    """Backend-enriched technician recommendation preserving DB metadata."""

    technician_id: int
    name: str
    skills: list[str]
    availability: AvailabilityStatus
    rating: float
    review_count: int
    is_rated: bool
    service_area: Optional[str]
    qualifications: list[str]
    estimated_arrival_minutes: Optional[int]
    recommendation_reason: str


@dataclass(frozen=True)
class TechnicianMatchServiceResult:
    """Combined structured output for technician recommendation endpoints."""

    booking_id: int
    property_id: Optional[int]
    required_skill: str
    tier: Optional[str]
    triage_source: str  # "ai_triage" | "booking_fallback"
    eta_available: bool
    recommendations: list[MatchedTechnicianItem]


_normalize_skill_token = normalize_skill_token


def expand_skill_aliases(raw_skills: Sequence[str]) -> tuple[list[str], list[str]]:
    """Return (stored_skills, expanded_agent_skills) deduplicated in order."""
    stored: list[str] = []
    seen_stored: set[str] = set()
    expanded: list[str] = []
    seen_expanded: set[str] = set()

    for raw in raw_skills:
        if not isinstance(raw, str) or not raw.strip():
            continue
        norm = _normalize_skill_token(raw)
        if not norm:
            continue
        if norm not in seen_stored:
            seen_stored.add(norm)
            stored.append(norm)
        for alias in _BACKEND_SKILL_ALIASES.get(norm, (norm,)):
            if alias not in seen_expanded:
                seen_expanded.add(alias)
                expanded.append(alias)

    return stored, expanded


def _extract_qualifications_from_profile(pro_data: Mapping[str, Any]) -> list[str]:
    """Extract grounded licence/qualification tokens from ProProfile.data without invention."""
    quals: list[str] = []
    seen: set[str] = set()

    raw_quals = pro_data.get("qualifications")
    if isinstance(raw_quals, str) and raw_quals.strip():
        token = _normalize_skill_token(raw_quals)
        if token and token not in seen:
            seen.add(token)
            quals.append(token)
    elif isinstance(raw_quals, list):
        for item in raw_quals:
            if isinstance(item, str) and item.strip():
                token = _normalize_skill_token(item)
                if token and token not in seen:
                    seen.add(token)
                    quals.append(token)

    skill_details = pro_data.get("skill_details")
    if isinstance(skill_details, Mapping):
        for skill_key, details in skill_details.items():
            if not isinstance(details, Mapping):
                continue
            licence_val = details.get("licence")
            if isinstance(licence_val, str) and licence_val.strip():
                base = _normalize_skill_token(str(skill_key))
                for alias in _BACKEND_SKILL_ALIASES.get(base, (base,)):
                    cred = f"licensed_{alias}"
                    if cred not in seen:
                        seen.add(cred)
                        quals.append(cred)

    return quals


def _build_fallback_complaint_analysis(booking: MaintenanceRequest) -> tuple[ComplaintAnalysis, str]:
    """Construct a deterministic ComplaintAnalysis from an untriaged MaintenanceRequest."""
    service_key = _normalize_skill_token(booking.service_type or "general")
    issue_type, required_skill = _BOOKING_SERVICE_TO_COMPLAINT.get(
        service_key,
        ("other", service_key or "general_maintenance"),
    )

    priority_raw = (booking.priority or "normal").strip().lower()
    if priority_raw == "urgent":
        severity: SeverityLevel = "urgent"
        tier = "Tier 2 - Urgent"
    else:
        severity = "routine"
        tier = "Tier 3 - Routine"

    analysis = ComplaintAnalysis(
        issue_type=issue_type,
        severity=severity,
        required_skill=required_skill,
        safety_risk=False,
        confidence=0.5,
        recommended_action=f"Assign a qualified technician for {required_skill} maintenance.",
    )
    return analysis, tier


def load_triage_inputs_for_booking(
    booking: MaintenanceRequest,
    extra_row: Optional[JobExtra],
) -> tuple[ComplaintAnalysis, Optional[EmergencyAssessment], Optional[str], str]:
    """Load ComplaintAnalysis & EmergencyAssessment from JobExtra.data['ai_triage'] or fallback."""
    extra_data = extra_row.data if (extra_row is not None and isinstance(extra_row.data, Mapping)) else {}
    ai_triage = extra_data.get("ai_triage")

    if isinstance(ai_triage, Mapping) and isinstance(ai_triage.get("complaint_analysis"), Mapping):
        try:
            analysis = ComplaintAnalysis.model_validate(ai_triage["complaint_analysis"])
            assessment: Optional[EmergencyAssessment] = None
            raw_assessment = ai_triage.get("emergency_assessment")
            if isinstance(raw_assessment, Mapping):
                assessment = EmergencyAssessment.model_validate(raw_assessment)

            raw_tier = ai_triage.get("tier")
            if isinstance(raw_tier, str) and raw_tier.strip():
                tier: Optional[str] = raw_tier.strip()
            elif assessment is not None:
                if assessment.is_emergency or assessment.severity == "critical":
                    tier = "Tier 1 - Critical"
                elif assessment.severity == "urgent":
                    tier = "Tier 2 - Urgent"
                else:
                    tier = "Tier 3 - Routine"
            else:
                tier = (
                    "Tier 1 - Critical"
                    if analysis.severity == "critical"
                    else "Tier 2 - Urgent"
                    if analysis.severity == "urgent"
                    else "Tier 3 - Routine"
                )
            return analysis, assessment, tier, "ai_triage"
        except Exception:
            pass

    fallback_analysis, fallback_tier = _build_fallback_complaint_analysis(booking)
    return fallback_analysis, None, fallback_tier, "booking_fallback"


def _sanitize_recommendation_reason(reason: str) -> str:
    """Replace internal neutral ETA=0 placeholder text so it is never shown as a real ETA."""
    return _ETA_PLACEHOLDER_RE.sub(
        "; ETA: unavailable (no location telemetry)",
        reason,
    )


def build_technician_candidates_from_db(
    db: Session,
    booking_id: int,
    *,
    include_qualifications_field: bool = False,
) -> tuple[list[dict[str, Any]], dict[str, dict[str, Any]]]:
    """Query active service providers from MySQL/SQLAlchemy and format records for match_technicians()."""
    providers = (
        db.query(User)
        .filter(User.role == Role.service_provider)
        .order_by(User.id)
        .all()
    )
    if not providers:
        return [], {}

    profiles_by_uid: dict[int, Mapping[str, Any]] = {
        row.user_id: (row.data if isinstance(row.data, Mapping) else {})
        for row in db.query(ProProfile).all()
    }

    busy_provider_ids: set[int] = {
        row[0]
        for row in db.query(MaintenanceRequest.assigned_to)
        .filter(
            MaintenanceRequest.assigned_to.isnot(None),
            MaintenanceRequest.status.in_(("assigned", "in_progress")),
        )
        .distinct()
        .all()
        if row[0] is not None
    }

    rating_rows = (
        db.query(
            MaintenanceRequest.assigned_to,
            func.avg(MaintenanceRequest.rating),
            func.count(MaintenanceRequest.rating),
        )
        .filter(
            MaintenanceRequest.assigned_to.isnot(None),
            MaintenanceRequest.rating.isnot(None),
        )
        .group_by(MaintenanceRequest.assigned_to)
        .all()
    )
    ratings_by_uid: dict[int, tuple[float, int]] = {
        int(uid): (round(float(avg_val), 2), int(cnt))
        for uid, avg_val, cnt in rating_rows
        if uid is not None and avg_val is not None
    }

    candidate_records: list[dict[str, Any]] = []
    metadata_by_id: dict[str, dict[str, Any]] = {}

    for user in providers:
        pro_data = profiles_by_uid.get(user.id, {})

        declined_ids = pro_data.get("declined") or []
        if isinstance(declined_ids, list) and booking_id in declined_ids:
            continue

        raw_skills: list[str] = []
        profile_skills = pro_data.get("skills")
        if isinstance(profile_skills, list):
            raw_skills.extend(str(item) for item in profile_skills if item is not None)
        if user.service_type:
            raw_skills.extend(part for part in user.service_type.split(",") if part.strip())

        stored_skills, expanded_skills = expand_skill_aliases(raw_skills)
        if not expanded_skills:
            continue

        is_profile_available = pro_data.get("available", True)
        if not user.is_active or is_profile_available is False:
            availability: AvailabilityStatus = "unavailable"
        elif user.id in busy_provider_ids:
            availability = "busy"
        else:
            availability = "available"

        avg_rating, review_count = ratings_by_uid.get(user.id, (0.0, 0))
        service_area_raw = pro_data.get("service_area")
        service_area = (
            str(service_area_raw).strip()
            if isinstance(service_area_raw, str) and service_area_raw.strip()
            else None
        )
        qualifications = _extract_qualifications_from_profile(pro_data)

        tech_key = str(user.id)
        candidate: dict[str, Any] = {
            "technician_id": tech_key,
            "name": user.name.strip() or f"Technician {user.id}",
            "skills": expanded_skills,
            "availability": availability,
            # Neutral internal ETA value required by TechnicianRecommendation schema when GPS is absent.
            "estimated_arrival_minutes": 0,
            "rating": avg_rating,
        }
        if service_area is not None:
            candidate["service_area"] = service_area
        if qualifications or include_qualifications_field:
            candidate["qualifications"] = qualifications

        candidate_records.append(candidate)
        metadata_by_id[tech_key] = {
            "user_id": user.id,
            "stored_skills": stored_skills,
            "review_count": review_count,
            "is_rated": review_count > 0,
            "service_area": service_area,
            "qualifications": qualifications,
        }

    return candidate_records, metadata_by_id


def recommend_technicians_for_booking(
    db: Session,
    booking: MaintenanceRequest,
    *,
    extra_row: Optional[JobExtra] = None,
    property_obj: Optional[Property] = None,
    max_results: int = 3,
    service_area_override: Optional[str] = None,
    required_qualifications: Optional[Sequence[str]] = None,
    use_llm_reranking: bool = False,
    llm: Optional[Any] = None,
) -> TechnicianMatchServiceResult:
    """Run existing Propverse AI match_technicians() against database booking & provider records."""
    analysis, assessment, tier, triage_source = load_triage_inputs_for_booking(booking, extra_row)

    target_service_area: Optional[str] = None
    if isinstance(service_area_override, str) and service_area_override.strip():
        target_service_area = service_area_override.strip()
    elif property_obj is not None and isinstance(property_obj.area, str) and property_obj.area.strip():
        target_service_area = property_obj.area.strip()

    include_quals = bool(required_qualifications) or any(
        analysis.required_skill.strip().lower().startswith(prefix)
        for prefix in ("licensed_", "certified_", "senior_", "master_")
    )
    candidates, meta_map = build_technician_candidates_from_db(
        db,
        booking.id,
        include_qualifications_field=include_quals,
    )

    # Normalize required_skill alias if needed (e.g., ac_technician / painting / general)
    _, req_aliases = expand_skill_aliases([analysis.required_skill])
    effective_analysis = analysis
    if req_aliases and analysis.required_skill not in req_aliases:
        effective_analysis = analysis.model_copy(update={"required_skill": req_aliases[0]})

    raw_recs = match_technicians(
        effective_analysis,
        candidates,
        emergency_assessment=assessment,
        required_qualifications=required_qualifications,
        service_area=target_service_area,
        max_results=max_results,
        use_llm_reranking=use_llm_reranking,
        llm=llm,
    )

    items: list[MatchedTechnicianItem] = []
    for rec in raw_recs:
        meta = meta_map[rec.technician_id]
        items.append(
            MatchedTechnicianItem(
                technician_id=meta["user_id"],
                name=rec.name,
                skills=list(meta["stored_skills"]),
                availability=rec.availability,
                rating=rec.rating,
                review_count=meta["review_count"],
                is_rated=meta["is_rated"],
                service_area=meta["service_area"],
                qualifications=list(meta["qualifications"]),
                estimated_arrival_minutes=None,
                recommendation_reason=_sanitize_recommendation_reason(rec.recommendation_reason),
            )
        )

    return TechnicianMatchServiceResult(
        booking_id=booking.id,
        property_id=booking.property_id,
        required_skill=analysis.required_skill,
        tier=tier,
        triage_source=triage_source,
        eta_available=False,
        recommendations=items,
    )


def build_recommendation_storage_payload(result: TechnicianMatchServiceResult) -> dict[str, Any]:
    """Serialize technician recommendations for merging into JobExtra.data['technician_recommendations']."""
    return {
        "booking_id": result.booking_id,
        "property_id": result.property_id,
        "required_skill": result.required_skill,
        "tier": result.tier,
        "triage_source": result.triage_source,
        "eta_available": result.eta_available,
        "recommendation_count": len(result.recommendations),
        "no_eligible_technician": len(result.recommendations) == 0,
        "recommendations": [
            {
                "technician_id": item.technician_id,
                "name": item.name,
                "skills": item.skills,
                "availability": item.availability,
                "rating": item.rating,
                "review_count": item.review_count,
                "is_rated": item.is_rated,
                "service_area": item.service_area,
                "qualifications": item.qualifications,
                "estimated_arrival_minutes": item.estimated_arrival_minutes,
                "recommendation_reason": item.recommendation_reason,
            }
            for item in result.recommendations
        ],
        "recommended_at": datetime.now(timezone.utc).isoformat(),
    }


def persist_technician_recommendations(
    db: Session,
    booking_id: int,
    payload: dict[str, Any],
) -> None:
    """Merge technician_recommendations into JobExtra.data atomically under MaintenanceRequest -> JobExtra lock."""
    from copy import deepcopy

    (
        db.query(MaintenanceRequest)
        .filter(MaintenanceRequest.id == booking_id)
        .with_for_update()
        .first()
    )
    extra_row = (
        db.query(JobExtra)
        .filter(JobExtra.booking_id == booking_id)
        .with_for_update()
        .first()
    )
    if extra_row is None:
        try:
            with db.begin_nested():
                extra_row = JobExtra(
                    booking_id=booking_id,
                    data={"technician_recommendations": payload},
                )
                db.add(extra_row)
                db.flush()
            db.commit()
            return
        except IntegrityError:
            extra_row = (
                db.query(JobExtra)
                .filter(JobExtra.booking_id == booking_id)
                .with_for_update()
                .first()
            )
            if extra_row is None:
                raise

    merged = deepcopy(extra_row.data) if isinstance(extra_row.data, dict) else {}
    merged["technician_recommendations"] = payload
    extra_row.data = merged
    flag_modified(extra_row, "data")
    db.commit()


__all__ = [
    "MatchedTechnicianItem",
    "TechnicianAgentError",
    "TechnicianMatchServiceResult",
    "build_recommendation_storage_payload",
    "build_technician_candidates_from_db",
    "expand_skill_aliases",
    "load_triage_inputs_for_booking",
    "recommend_technicians_for_booking",
]
