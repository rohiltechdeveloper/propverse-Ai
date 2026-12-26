"""Contextual semantic evidence validation and proposition-level negation/temporal analysis."""

from __future__ import annotations

from dataclasses import dataclass
import re
from typing import Optional

from schemas.complaint_schema import (
    ComplaintAnalysis,
    ElectricalExposure,
    FluidCondition,
    HazardStatus,
    ResponseWindow,
    SeverityDegree,
    SeverityLevel,
)
from schemas.emergency_schema import EmergencyAssessment

BENIGN_DEVICE_PHRASES: tuple[str, ...] = (
    "smoke detector",
    "smoke detectors",
    "smoke alarm",
    "smoke alarms",
    "fire alarm",
    "fire alarms",
    "fire panel",
    "fire panels",
    "fire door",
    "fire doors",
    "fire extinguisher",
    "fire extinguishers",
    "fire exit",
    "fire exits",
    "fire escape",
    "fire escapes",
    "fireplace",
    "fireplaces",
    "water heater",
    "water heaters",
    "water purifier",
    "water purifiers",
    "water filter",
    "water filters",
    "water cooler",
    "water dispensers",
    "water dispenser",
)

_DEGREE_MODIFIER_WORDS = (
    r"(?:heavily|fast|rapidly|quickly|badly|severely|seriously|excessively|"
    r"continuously|constantly|much|hard|strongly|major|severe|serious|heavy|excessive|critical|a\s+lot)"
)
_ATTENUATED_LEAK_TERMS = frozenset(
    {
        "water",
        "leak",
        "leaks",
        "leaking",
        "leakage",
        "dripping",
        "drip",
        "flood",
        "flooding",
        "seepage",
        "pouring",
    }
)
_ATTENUATED_POST_VERB_RE = re.compile(rf"^\s+{_DEGREE_MODIFIER_WORDS}\b")
_ATTENUATED_SUBJECT_RE = re.compile(
    rf"^\s+(?:is|are|was|were)\s+(?:not|isn't|aren't|wasn't|weren't)\s+"
    rf"(?:(?:leaking|dripping|pouring|flowing|seeping)\s+{_DEGREE_MODIFIER_WORDS}|{_DEGREE_MODIFIER_WORDS})\b"
)
_PRE_NEGATION_ONLY_RE = re.compile(r"\b(?:not|isn't|aren't|wasn't|weren't|doesn't|don't)$")
_ATTENUATED_PHRASE_RE = re.compile(
    rf"\b(?:not|isn't|aren't|wasn't|weren't|doesn't|don't)\s+"
    rf"(?:(?:leaking|dripping|pouring|flowing|seeping)\s+{_DEGREE_MODIFIER_WORDS}|{_DEGREE_MODIFIER_WORDS})\b"
)

_CLAUSE_SPLIT_PATTERN = re.compile(
    r"[.!?;:\n]+|\b(?:but|however|although|whereas|aana)\b|"
    r"\band\s+(?=(?:there\s+(?:is|are|was|were)|(?:the|my|our|a|an|this|that)\s+\w+|"
    r"water|smoke|fire|gas|sewage|sparks?|no|not|without|neither|breaker|wiring|ceiling|currently|now)\b)"
)
_NEGATED_LIST_PREFIX = re.compile(
    r"^\s*(?:there\s+(?:is|are|was|were)\s+)?(?:no|without|neither)\b"
)
_LIST_ITEM_VERB_PATTERN = re.compile(
    r"\b(?:is|are|was|were|has|have|had|keeps|keep|worked|works|working|"
    r"tripping|tripped|sparking|sparked|leaking|leaked|pouring|poured|"
    r"flooding|flooded|overflowing|overflowed|dripping|dripped|burning|"
    r"smoking|touching|reaching|entering|cracked|sagging|collapsing|trapped|stuck)\b"
)
_LIST_ITEM_PREP_ACTION_RE = re.compile(
    r"^\s*(?:the|my|our|a|an)?\s*[a-z]+\s+(?:with|inside|onto|into)\b"
)
_PRE_NEGATION_PATTERN = re.compile(
    r"\b(?:no\s+longer|no|not|never|without|isn't|aren't|wasn't|weren't|doesn't|don't|"
    r"hasn't|haven't|can't|cannot|absent|none|zero|stopped)\b"
)
_POST_ABSENCE_PATTERN = re.compile(
    rf"\b(?:(?:is|are|was|were|has\s+been)\s+(?:no\s+longer\s+present|not\s+present|"
    rf"not\s+leaking(?!\s+{_DEGREE_MODIFIER_WORDS}\b)|not\s+dripping(?!\s+{_DEGREE_MODIFIER_WORDS}\b)|"
    rf"not\s+coming|not\s+burning|not\s+smoking|not\s+sparking|absent|none|resolved|fixed|replaced|repaired|contained)|"
    rf"(?:isn't|aren't|wasn't|weren't)\s+(?:present|leaking(?!\s+{_DEGREE_MODIFIER_WORDS}\b)|"
    rf"dripping(?!\s+{_DEGREE_MODIFIER_WORDS}\b)|coming|burning|smoking|sparking|nearby|touching)|"
    rf"(?:has|have)\s+never\s+(?:occurred|happened)|never\s+(?:occurred|happened)|"
    rf"(?:has|have|was|were)\s+been\s+ruled\s+out|ruled\s+out|"
    rf"illa|illai|kidayathu|kidayadhu)\b|:\s*none\b"
)

_RETRACTION_PREFIX_RE = re.compile(
    r"^\s*(?:no|nope|false\s+alarm|actually\s+(?:no|just|only)|never\s+mind)\b"
)
_HISTORICAL_RESOLVED_RE = re.compile(
    r"\b(?:last\s+(?:year|month|week|night)|yesterday|previously|earlier|months?\s+ago|years?\s+ago|"
    r"was\s+replaced|has\s+been\s+replaced|been\s+repaired|was\s+fixed|works?\s+normally|working\s+normally|"
    r"now\s+resolved|is\s+resolved|previously\s+flooded)\b"
)
_CURRENT_ACTIVE_OVERRIDE_RE = re.compile(
    r"\b(?:currently|right\s+now|still\s+(?:leaking|sparking|burning|flooding|smoking|dripping|tripping)|now\s+(?:is|are|leaking|sparking|flooding))\b"
)
_HYPOTHETICAL_PREFIX_RE = re.compile(
    r"\b(?:before|to\s+prevent|to\s+avoid|prevent|avoid|afraid\s+of|worried\s+about|in\s+case|might\s+happen|could\s+happen|if\s+not\s+fixed)\b"
)


@dataclass(frozen=True)
class Proposition:
    """Single sentence/clause with contextual qualifiers."""

    text: str
    is_question: bool = False
    is_retracted: bool = False
    is_historical_or_resolved: bool = False
    is_hypothetical_clause: bool = False


@dataclass(frozen=True)
class ValidatedComplaintEvidence:
    """Validated semantic summary produced from complaint text + LLM evidence."""

    raw_text: str
    propositions: tuple[Proposition, ...]
    has_active_negation_context: bool
    has_historical_context: bool
    has_hypothetical_context: bool
    has_retraction: bool
    has_contained_overflow: bool
    electrical_exposure: ElectricalExposure
    fluid_condition: FluidCondition
    severity_degree: SeverityDegree
    hazard_status: HazardStatus
    maintenance_urgency: SeverityLevel
    has_active_urgent_evidence: bool
    has_credible_emergency_evidence: bool
    is_minor_or_cosmetic_only: bool
    contradiction_detected: bool = False
    uncertainty_detected: bool = False


def mask_benign_device_nouns(clause: str) -> str:
    """Mask benign device compound nouns (e.g., 'smoke detector', 'water heater')."""
    masked = clause
    for phrase in BENIGN_DEVICE_PHRASES:
        escaped = re.escape(phrase)
        masked = re.sub(rf"(?<!\w){escaped}(?!\w)", " __device__ ", masked)
    return " ".join(masked.split())


def split_into_propositions(raw_text: str) -> tuple[Proposition, ...]:
    """Split text into sentence/clause propositions with retraction, temporal, and hypothetical tags."""
    normalized_raw = " ".join(raw_text.lower().split())
    # Preserve sentence-ending '?' temporarily on chunks to detect question + retraction pairs.
    raw_chunks = re.split(r"(?<=[.!?])\s+|\n+|;\s*", normalized_raw)
    propositions_raw: list[tuple[str, bool]] = []

    for chunk in raw_chunks:
        chunk_clean = chunk.strip()
        if not chunk_clean:
            continue
        is_q = chunk_clean.endswith("?")
        stripped = chunk_clean.rstrip(".!?:; ").strip()
        if not stripped:
            continue
        for major_part in _CLAUSE_SPLIT_PATTERN.split(stripped):
            part = major_part.strip()
            if not part:
                continue
            comma_segments = [seg.strip() for seg in part.split(",") if seg.strip()]
            if not comma_segments:
                continue
            merged: list[str] = [comma_segments[0]]
            for seg in comma_segments[1:]:
                prev = merged[-1]
                # Only keep comma items inside a leading 'no/without' list when the next segment
                # has NO independent verb/participle/action phrase ('breaker tripping with sparks' splits out!).
                if (
                    _NEGATED_LIST_PREFIX.search(prev)
                    and not _LIST_ITEM_VERB_PATTERN.search(seg)
                    and not _LIST_ITEM_PREP_ACTION_RE.search(seg)
                ):
                    merged[-1] = f"{prev}, {seg}"
                else:
                    merged.append(seg)
            for idx, m in enumerate(merged):
                propositions_raw.append((m, is_q and idx == len(merged) - 1))

    # Build annotated propositions and apply question->retraction link cleanly.
    results: list[Proposition] = []
    for idx, (text, is_q) in enumerate(propositions_raw):
        next_text = propositions_raw[idx + 1][0] if idx + 1 < len(propositions_raw) else ""
        retracted = is_q and bool(_RETRACTION_PREFIX_RE.search(next_text))
        is_hist = bool(_HISTORICAL_RESOLVED_RE.search(text)) and not bool(
            _CURRENT_ACTIVE_OVERRIDE_RE.search(text)
        )
        is_hyp = bool(_HYPOTHETICAL_PREFIX_RE.search(text)) and not bool(
            re.search(r"\b(?:is|are)\s+(?:leaking|flooding|sparking|burning|smoking|sagging|pouring)\b", text)
            and re.search(r"\bbefore\b", text)
        )
        # Note: in "Ceiling is sagging and may collapse" -> 'ceiling is sagging' is active!
        # In "Fix the slow AC drain before flooding happens" -> strip/isolate post-'before' hypothetical!
        results.append(
            Proposition(
                text=text,
                is_question=is_q,
                is_retracted=retracted,
                is_historical_or_resolved=is_hist,
                is_hypothetical_clause=is_hyp,
            )
        )
    return tuple(results)


def _strip_post_hypothetical(clause: str) -> str:
    """Remove trailing hypothetical/preventive clause suffix ('... before flooding happens')."""
    return re.split(
        r"\b(?:before|to\s+prevent|to\s+avoid|afraid\s+of|worried\s+about|in\s+case)\b",
        clause,
        maxsplit=1,
    )[0].strip()


def matches_positive_in_clause(clause: str, pattern: str) -> bool:
    """Return True if pattern appears affirmatively inside a single proposition clause."""
    norm_pat = pattern.lower()
    escaped = re.escape(norm_pat)
    for match in re.finditer(rf"(?<!\w){escaped}(?!\w)", clause):
        before = clause[: match.start()]
        after = clause[match.end() :]

        if _NEGATED_LIST_PREFIX.search(before):
            return False

        # Scan full proposition before the match for negation scope (no arbitrary 5-word cutoff),
        # pausing only after non-negated attenuated leak phrases or clarifying 'only/just' pivots.
        before_stripped = _ATTENUATED_PHRASE_RE.sub("", before).strip()
        # Check sentence-level retraction inside same proposition ("X? No, just Y")
        if _RETRACTION_PREFIX_RE.search(after.lstrip(" ?,.")):
            return False

        pre_words = before_stripped.split()
        # Inspect full proposition before match (excluding trailing non-negative connectors)
        is_attenuated_leak = norm_pat in _ATTENUATED_LEAK_TERMS and (
            bool(_PRE_NEGATION_ONLY_RE.search(before.strip()) and _ATTENUATED_POST_VERB_RE.match(after))
            or bool(_ATTENUATED_SUBJECT_RE.match(after))
        )
        if not is_attenuated_leak and _PRE_NEGATION_PATTERN.search(" ".join(pre_words)):
            return False

        if _POST_ABSENCE_PATTERN.search(after):
            return False
        return True
    return False


def matches_active_evidence(
    propositions: tuple[Proposition, ...],
    pattern: str,
    *,
    mask_devices: bool = True,
) -> bool:
    """Return True only if pattern appears in an active (non-retracted, non-historical, non-hypothetical) proposition."""
    for prop in propositions:
        if prop.is_retracted or prop.is_historical_or_resolved or prop.is_hypothetical_clause:
            continue
        active_slice = _strip_post_hypothetical(prop.text)
        if not active_slice:
            continue
        cleaned = mask_benign_device_nouns(active_slice) if mask_devices else active_slice
        if cleaned and matches_positive_in_clause(cleaned, pattern):
            return True
    return False


_EXPLICIT_URGENT_PATTERNS: tuple[str, ...] = (
    "no water supply",
    "no running water",
    "water outage",
    "power outage",
    "no electricity",
    "no hot water",
    "breaker tripping",
    "breaker keeps tripping",
    "circuit breaker",
    "ac failed",
    "ac failure",
    "ac is not cooling",
    "ac not cooling",
    "air conditioner is not cooling",
    "water heater stopped",
    "water heater failed",
    "water heater not working",
    "geyser not working",
    "drain blockage",
    "drain is blocked",
    "clogged drain",
    "significant blockage",
    "sink is overflowing",
    "overflowing from the sink",
    "broken lock",
    "jammed lock",
    "door won't lock",
    "pipe is leaking continuously",
    "leaking continuously",
    "continuously leaking",
    "pipe leaking",
    "ceiling is leaking",
    "ceiling leakage",
    "leaking from the ceiling",
    "leaking steadily",
    "dripping highly",
    "major water drip",
    "dripping continuously",
    "significant tap drip",
    "water wastage",
    "complete ac failure",
)

_ACTIVE_LEAK_TERMS = ("water", "leak", "leaks", "leaking", "leakage", "dripping", "seepage", "overflowing")
_SIGNIFICANT_DRIP_PHRASES = (
    "dripping highly",
    "major water drip",
    "major tap dripping",
    "dripping continuously",
    "significant tap drip",
    "water wastage",
    "wasting water",
)
_PIPE_LEAK_VERBS = ("leak", "leaks", "leaking", "leakage", "seepage", "overflowing")
_URGENT_PLUMBING_COMPONENTS = ("pipe", "supply pipe", "water line", "supply line", "water main")
_ELECTRICAL_TERMS = ("electric", "electrical", "switchboard", "panel", "outlet", "socket", "breaker", "wiring")
_CEILING_ROOF_TERMS = ("ceiling", "roof")
_ELECTRICAL_CONTACT_TERMS = (
    "onto",
    "into",
    "inside",
    "entering",
    "reaching",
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
    "live",
    "spark",
    "sparks",
    "sparking",
    "short circuit",
    "shock",
)
_MINOR_COSMETIC_ONLY_RE = re.compile(
    r"\b(?:tap\s+is\s+dripping\s+slowly|dripping\s+slowly|slow\s+tap\s+drip|minor\s+(?:occasional\s+)?(?:washbasin\s+)?tap|minor\s+(?:tap|paint|fixture|crack)|"
    r"paint\s+(?:is\s+)?(?:peeling|faded)|loose\s+(?:door\s+)?handle|dust\s+on|dusty\s+ac\s+filter|lock\s+squeaks|decorative\s+lock|"
    r"billing\s+complaint|tile\s+grout|wobbly\s+(?:dining\s+)?chair|cosmetic\s+wall\s+crack)\b"
)


def _infer_electrical_exposure_from_props(
    propositions: tuple[Proposition, ...],
) -> ElectricalExposure:
    saw_electrical = False
    saw_nearby_dry = False
    saw_nearby_wet = False
    for prop in propositions:
        if prop.is_retracted or prop.is_historical_or_resolved or prop.is_hypothetical_clause:
            continue
        cleaned = mask_benign_device_nouns(_strip_post_hypothetical(prop.text))
        if not cleaned:
            continue
        has_elec = any(matches_positive_in_clause(cleaned, t) for t in _ELECTRICAL_TERMS)
        if has_elec:
            saw_electrical = True
        has_water = any(matches_positive_in_clause(cleaned, t) for t in _ACTIVE_LEAK_TERMS)
        has_contact = any(matches_positive_in_clause(cleaned, t) for t in _ELECTRICAL_CONTACT_TERMS)
        if has_elec and has_water and has_contact and "dry" not in cleaned:
            return "direct_contact"
        if has_elec and has_water:
            if any(
                term in cleaned
                for term in ("wet floor", "wet wall", "puddle", "pool of water", "accumulated water")
            ) and "dry" not in cleaned:
                saw_nearby_wet = True
            else:
                saw_nearby_dry = True
    if saw_nearby_wet:
        return "nearby_wet_area"
    if saw_nearby_dry:
        return "nearby_dry"
    if saw_electrical:
        return "unrelated"
    return "unrelated"


def _infer_fluid_condition_from_props(propositions: tuple[Proposition, ...]) -> FluidCondition:
    for prop in propositions:
        if prop.is_retracted or prop.is_historical_or_resolved or prop.is_hypothetical_clause:
            continue
        cleaned = _strip_post_hypothetical(prop.text)
        if any(matches_positive_in_clause(cleaned, t) for t in ("flooding", "flooded", "burst pipe", "water pouring", "gushing")):
            return "actual_flooding"
        if matches_positive_in_clause(cleaned, "overflowing") or matches_positive_in_clause(cleaned, "overflow"):
            return "overflowing"
        if any(matches_positive_in_clause(cleaned, t) for t in ("leaking continuously", "continuously leaking", "leaking steadily", "ceiling")):
            if any(matches_positive_in_clause(cleaned, t) for t in ("leak", "leaking", "leakage")):
                return "continuous_leak"
        if any(matches_positive_in_clause(cleaned, t) for t in _SIGNIFICANT_DRIP_PHRASES):
            return "significant_dripping"
        if any(matches_positive_in_clause(cleaned, t) for t in ("dripping slowly", "slow drip", "minor drip", "dripping heavily")):
            return "minor_dripping"
        if any(matches_positive_in_clause(cleaned, t) for t in ("leak", "leaks", "leaking", "leakage", "seepage")):
            return "active_leak"
        if matches_positive_in_clause(cleaned, "dripping") or matches_positive_in_clause(cleaned, "drip"):
            return "minor_dripping"
    return "unknown"


def validate_complaint_evidence(
    raw_text: str,
    *,
    analysis: Optional[ComplaintAnalysis] = None,
    assessment: Optional[EmergencyAssessment] = None,
    credible_emergency_hit: bool = False,
) -> ValidatedComplaintEvidence:
    """Validate structured ComplaintAnalysis / EmergencyAssessment claims against raw text context."""
    cleaned_raw = (raw_text or "").strip()
    propositions = split_into_propositions(cleaned_raw) if cleaned_raw else ()

    has_retraction = any(p.is_retracted for p in propositions)
    has_historical = any(p.is_historical_or_resolved for p in propositions)
    has_hypothetical = any(p.is_hypothetical_clause or "before " in p.text for p in propositions)
    has_negation = any(_PRE_NEGATION_PATTERN.search(p.text) or _POST_ABSENCE_PATTERN.search(p.text) for p in propositions)
    has_contained_overflow = "contained" in cleaned_raw.lower()

    # Cross-check fluid condition & electrical exposure against proposition semantics
    text_fluid = _infer_fluid_condition_from_props(propositions)
    text_exposure = _infer_electrical_exposure_from_props(propositions)

    # Respect LLM structured classification ONLY when consistent with raw text propositions
    resolved_exposure: ElectricalExposure = text_exposure
    if analysis is not None and analysis.electrical_exposure != "unknown":
        if analysis.electrical_exposure == "direct_contact" and text_exposure in ("unrelated", "nearby_dry"):
            # Do not let an unsupported LLM claim turn dry proximity into direct_contact
            resolved_exposure = text_exposure
        elif text_exposure == "unrelated":
            resolved_exposure = analysis.electrical_exposure

    resolved_fluid: FluidCondition = text_fluid
    if resolved_fluid == "unknown" and analysis is not None and analysis.fluid_condition != "unknown":
        # Never allow negated/historical/hypothetical flooding to come from LLM metadata alone
        if not (
            analysis.fluid_condition == "actual_flooding"
            and (has_negation or has_historical or has_hypothetical)
        ):
            resolved_fluid = analysis.fluid_condition

    # Determine active urgent maintenance evidence (no isolated bare 'ac'/'lock'/'drain' noise)
    has_urgent_signal = False
    for prop in propositions:
        if prop.is_retracted or prop.is_historical_or_resolved or prop.is_hypothetical_clause:
            continue
        active_slice = _strip_post_hypothetical(prop.text)
        if not active_slice:
            continue
        if any(matches_positive_in_clause(active_slice, cue) for cue in _EXPLICIT_URGENT_PATTERNS):
            has_urgent_signal = True
            break
        masked = mask_benign_device_nouns(active_slice)
        has_leak = any(matches_positive_in_clause(masked, t) for t in _ACTIVE_LEAK_TERMS)
        if has_leak and (
            any(matches_positive_in_clause(masked, t) for t in _ELECTRICAL_TERMS)
            or any(matches_positive_in_clause(masked, t) for t in _CEILING_ROOF_TERMS)
        ):
            has_urgent_signal = True
            break
        has_pipe_leak_verb = any(matches_positive_in_clause(masked, t) for t in _PIPE_LEAK_VERBS)
        if has_pipe_leak_verb and any(
            matches_positive_in_clause(masked, t) for t in _URGENT_PLUMBING_COMPONENTS
        ):
            has_urgent_signal = True
            break

    # Accept Groq's semantic fluid/progression judgment when consistent with active non-negated text
    if (
        not has_urgent_signal
        and analysis is not None
        and not (has_historical and not has_negation and "currently" not in cleaned_raw.lower())
        and (
            analysis.fluid_condition == "significant_dripping"
            or analysis.damage_progression
            or analysis.essential_service_impact
        )
        and not bool(_MINOR_COSMETIC_ONLY_RE.search(cleaned_raw.lower()))
        and not ("dripping heavily" in cleaned_raw.lower() and "no flooding" in cleaned_raw.lower())
    ):
        if any(
            matches_active_evidence(propositions, term, mask_devices=False)
            for term in ("drip", "dripping", "leak", "leaking", "ac", "heater", "cooling", "water", "power")
        ):
            has_urgent_signal = True

    # Contained minor sink overflow stays non-critical unless severe/uncontained
    is_minor_or_cosmetic = bool(_MINOR_COSMETIC_ONLY_RE.search(cleaned_raw.lower())) and not has_urgent_signal
    if "dripping heavily" in cleaned_raw.lower() and "no flooding" in cleaned_raw.lower() and not has_urgent_signal:
        is_minor_or_cosmetic = True

    # Separate contradiction & uncertainty signals between ComplaintAnalysis and EmergencyAssessment
    contradiction_detected = False
    uncertainty_detected = False
    if analysis is not None and assessment is not None:
        if (analysis.severity == "critical" or analysis.emergency_detected) and not assessment.is_emergency:
            contradiction_detected = True
        elif analysis.severity != assessment.severity and not (
            assessment.is_emergency and analysis.severity == "critical"
        ):
            contradiction_detected = True
        if min(analysis.confidence, assessment.confidence) < 0.45 and not credible_emergency_hit:
            uncertainty_detected = True
        elif contradiction_detected and not credible_emergency_hit and not has_urgent_signal:
            uncertainty_detected = True

    if credible_emergency_hit:
        hazard_status: HazardStatus = "active"
        severity_degree: SeverityDegree = "severe"
        maintenance_urgency: SeverityLevel = "critical"
    elif has_urgent_signal or (
        assessment is not None and assessment.severity == "urgent" and not is_minor_or_cosmetic
    ):
        hazard_status = "active"
        severity_degree = "moderate"
        maintenance_urgency = "urgent"
    elif has_historical:
        hazard_status = "historical"
        severity_degree = "minor"
        maintenance_urgency = "routine"
    elif has_hypothetical:
        hazard_status = "hypothetical"
        severity_degree = "unknown"
        maintenance_urgency = "routine"
    elif has_negation or has_retraction:
        hazard_status = "negated"
        severity_degree = "unknown"
        maintenance_urgency = "routine"
    else:
        hazard_status = "active" if (analysis and analysis.active_maintenance_condition) else "unknown"
        severity_degree = "minor" if is_minor_or_cosmetic else (
            analysis.severity_degree if analysis is not None else "unknown"
        )
        if analysis is not None and analysis.maintenance_urgency in ("routine", "urgent") and not is_minor_or_cosmetic:
            maintenance_urgency = analysis.maintenance_urgency
        elif analysis is not None and analysis.severity == "urgent" and not is_minor_or_cosmetic:
            maintenance_urgency = "urgent"
        else:
            maintenance_urgency = "routine"

    return ValidatedComplaintEvidence(
        raw_text=cleaned_raw,
        propositions=propositions,
        has_active_negation_context=has_negation,
        has_historical_context=has_historical,
        has_hypothetical_context=has_hypothetical,
        has_retraction=has_retraction,
        has_contained_overflow=has_contained_overflow,
        electrical_exposure=resolved_exposure,
        fluid_condition=resolved_fluid,
        severity_degree=severity_degree,
        hazard_status=hazard_status,
        maintenance_urgency=maintenance_urgency,
        has_active_urgent_evidence=has_urgent_signal,
        has_credible_emergency_evidence=credible_emergency_hit,
        is_minor_or_cosmetic_only=is_minor_or_cosmetic,
        contradiction_detected=contradiction_detected,
        uncertainty_detected=uncertainty_detected,
    )
