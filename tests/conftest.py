"""Deterministic test-only LLM mocks for offline pytest execution.

Production code no longer includes mock mode; these helpers exist strictly inside `tests/`.
"""

import re
from typing import Any
from unittest.mock import MagicMock

from agents.predictive_agent import (
    PredictiveMaintenanceRecommendation,
    PredictiveMaintenanceReport,
)
from schemas.complaint_schema import ComplaintAnalysis
from schemas.emergency_schema import EmergencyAssessment


def _extract_human_text(messages: Any) -> str:
    if isinstance(messages, str):
        return messages
    if isinstance(messages, list) and messages:
        return str(getattr(messages[-1], "content", messages[-1]))
    return str(messages)


def _classify_complaint_for_test(text: str) -> ComplaintAnalysis:
    lower = text.lower()
    if "spark" in lower or ("water" in lower and ("electrical" in lower or "breaker" in lower)):
        return ComplaintAnalysis(
            issue_type="electrical",
            severity="critical",
            required_skill="licensed_electrician",
            safety_risk=True,
            confidence=0.95,
            recommended_action="Move away from the electrical hazard and contact emergency support.",
        )
    if "gas smell" in lower or "stuck" in lower and "lift" in lower or "fire" in lower or "smoke" in lower:
        return ComplaintAnalysis(
            issue_type="other",
            severity="critical",
            required_skill="emergency_response",
            safety_risk=True,
            confidence=0.96,
            recommended_action="Move to safety immediately and alert emergency services.",
        )
    if "collapse" in lower and "ceiling" in lower:
        return ComplaintAnalysis(
            issue_type="structural",
            severity="critical",
            required_skill="structural_engineer",
            safety_risk=True,
            confidence=0.93,
            recommended_action="Vacate the affected area immediately and contact building support.",
        )
    if "flood" in lower or "burst pipe" in lower:
        return ComplaintAnalysis(
            issue_type="plumbing",
            severity="critical",
            required_skill="plumber",
            safety_risk=True,
            confidence=0.94,
            recommended_action="Move away from flooded areas near power and contact emergency plumbing support.",
        )
    if any(w in lower for w in ("leak", "leakage", "leaking", "water heater", "geyser", "hot water", "faucet", "tap", "drain", "toilet")):
        return ComplaintAnalysis(
            issue_type="plumbing",
            severity="urgent" if any(w in lower for w in ("bathroom", "pipe", "leakage", "leaking", "heater")) else "routine",
            required_skill="plumber",
            safety_risk=False,
            confidence=0.89,
            recommended_action="Schedule a plumber to inspect and resolve the plumbing issue.",
        )
    if any(re.search(rf"\b{re.escape(w)}\b", lower) for w in ("ac", "air conditioning", "cooling", "hvac")):
        return ComplaintAnalysis(
            issue_type="hvac",
            severity="routine",
            required_skill="hvac_technician",
            safety_risk=False,
            confidence=0.88,
            recommended_action="Assign an HVAC technician to inspect the cooling system.",
        )
    if any(w in lower for w in ("socket", "switch", "electrical", "wiring")):
        return ComplaintAnalysis(
            issue_type="electrical",
            severity="routine",
            required_skill="electrician",
            safety_risk=False,
            confidence=0.86,
            recommended_action="Schedule an electrician to inspect the electrical fixture.",
        )
    if any(w in lower for w in ("crack", "paint", "wall", "plaster")):
        return ComplaintAnalysis(
            issue_type="structural",
            severity="routine",
            required_skill="civil_masonry_technician",
            safety_risk=False,
            confidence=0.84,
            recommended_action="Schedule a civil technician for inspection.",
        )
    if any(w in lower for w in ("handle", "cabinet", "door", "lock")):
        return ComplaintAnalysis(
            issue_type="other",
            severity="routine",
            required_skill="carpenter",
            safety_risk=False,
            confidence=0.82,
            recommended_action="Schedule a carpenter for fixture repair.",
        )
    return ComplaintAnalysis(
        issue_type="other",
        severity="routine",
        required_skill="general_maintenance",
        safety_risk=False,
        confidence=0.35,
        recommended_action="Request clarification from the tenant.",
    )


def _assess_emergency_for_test(text: str) -> EmergencyAssessment:
    lower = text.lower()
    if any(w in lower for w in ("exposed live", "exposed wiring", "spark", "sparks")):
        return EmergencyAssessment(
            is_emergency=True,
            emergency_type="exposed_electrical_wiring",
            severity="critical",
            immediate_safety_guidance=(
                "Stay clear immediately, do not touch exposed wires, move to safety, "
                "and contact local emergency services immediately."
            ),
            escalation_required=True,
            confidence=0.96,
        )
    if any(w in lower for w in ("flooding", "flooded", "burst pipe")):
        return EmergencyAssessment(
            is_emergency=True,
            emergency_type="flooding",
            severity="critical",
            immediate_safety_guidance=(
                "Move to a safe dry area immediately, do not enter flooded areas, "
                "and contact local emergency services if safety is threatened."
            ),
            escalation_required=True,
            confidence=0.95,
        )
    if "fire" in lower or "smoke" in lower:
        return EmergencyAssessment(
            is_emergency=True,
            emergency_type="fire_or_smoke",
            severity="critical",
            immediate_safety_guidance="Evacuate immediately and contact local emergency services.",
            escalation_required=True,
            confidence=0.97,
        )
    if "sewage" in lower:
        return EmergencyAssessment(
            is_emergency=True,
            emergency_type="sewage_overflow",
            severity="critical",
            immediate_safety_guidance="Keep away from contaminated area and escalate immediately.",
            escalation_required=True,
            confidence=0.94,
        )
    if "collapse" in lower or "sagging" in lower:
        return EmergencyAssessment(
            is_emergency=True,
            emergency_type="structural_danger",
            severity="critical",
            immediate_safety_guidance="Move occupants out to safety and contact local emergency services.",
            escalation_required=True,
            confidence=0.95,
        )
    if any(w in lower for w in ("ac failed", "not cooling", "water heater", "blockage", "lock issue", "jammed lock")):
        return EmergencyAssessment(
            is_emergency=False,
            emergency_type=None,
            severity="urgent",
            immediate_safety_guidance="Not life-threatening; schedule urgent maintenance.",
            escalation_required=False,
            confidence=0.88,
        )
    return EmergencyAssessment(
        is_emergency=False,
        emergency_type=None,
        severity="routine",
        immediate_safety_guidance="No immediate hazard identified; record for routine maintenance.",
        escalation_required=False,
        confidence=0.45 if "something" in lower else 0.9,
    )


def _predict_for_test(text: str) -> PredictiveMaintenanceReport:
    lines = text.splitlines()
    prop_id = "PROP-001"
    complaint_ids: list[str] = []
    issue_types: list[str] = []
    has_high = False
    for line in lines:
        if line.startswith("Target property_id:"):
            prop_id = line.split(":", 1)[1].strip()
        elif line.startswith("Complaint "):
            cid = line.split(":", 1)[0].replace("Complaint ", "").strip()
            complaint_ids.append(cid)
            if "issue_type=hvac" in line:
                issue_types.append("hvac")
            elif "issue_type=plumbing" in line:
                issue_types.append("plumbing")
            else:
                issue_types.append("other")
            if "severity=critical" in line or "verification_rejected" in line:
                has_high = True

    recs: list[PredictiveMaintenanceRecommendation] = []
    if len(complaint_ids) >= 2 and len(set(issue_types)) == 1:
        itype = issue_types[0]
        recs.append(
            PredictiveMaintenanceRecommendation(
                property_id=prop_id,
                issue_type=itype,  # type: ignore[arg-type]
                maintenance_pattern=f"possible_recurring_{itype}_issue",
                supporting_evidence=[f"Complaint {cid}: recorded {itype} issue" for cid in complaint_ids],
                supporting_complaint_ids=complaint_ids,
                risk_level="high" if has_high else "medium",
                suggested_preventive_action=f"Schedule preventive {itype} inspection; cause unconfirmed.",
            )
        )
    elif has_high and complaint_ids:
        itype = issue_types[0]
        recs.append(
            PredictiveMaintenanceRecommendation(
                property_id=prop_id,
                issue_type=itype,  # type: ignore[arg-type]
                maintenance_pattern=f"unresolved_{itype}_follow_up",
                supporting_evidence=[f"Complaint {complaint_ids[0]}: critical or rejected verification"],
                supporting_complaint_ids=[complaint_ids[0]],
                risk_level="high",
                suggested_preventive_action=f"Follow up on prior {itype} incident; cause unconfirmed.",
            )
        )

    return PredictiveMaintenanceReport(
        property_id=prop_id,
        analyzed_record_count=len(complaint_ids),
        recommendations=recs,
    )


def make_mock_complaint_llm() -> MagicMock:
    """Create a test-only mock LLM returning ComplaintAnalysis."""
    structured = MagicMock()
    structured.invoke.side_effect = lambda msgs: _classify_complaint_for_test(
        _extract_human_text(msgs)
    )
    llm = MagicMock()
    llm.with_structured_output.return_value = structured
    return llm


def make_mock_emergency_llm() -> MagicMock:
    """Create a test-only mock LLM returning EmergencyAssessment."""
    structured = MagicMock()
    structured.invoke.side_effect = lambda msgs: _assess_emergency_for_test(
        _extract_human_text(msgs)
    )
    llm = MagicMock()
    llm.with_structured_output.return_value = structured
    return llm


def make_mock_predictive_llm() -> MagicMock:
    """Create a test-only mock LLM returning PredictiveMaintenanceReport."""
    structured = MagicMock()
    structured.invoke.side_effect = lambda msgs: _predict_for_test(
        _extract_human_text(msgs)
    )
    llm = MagicMock()
    llm.with_structured_output.return_value = structured
    return llm
