"""Adversarial contextual classification test matrix (Scenarios A-X) across semantic validator, agents, and workflows."""

from unittest.mock import MagicMock

import pytest

from agents.emergency_agent import _match_tier1_safety_rule, assess_emergency
from agents.semantic_validator import validate_complaint_evidence
from schemas.complaint_schema import ComplaintAnalysis, ReportedHazard
from schemas.emergency_schema import EmergencyAssessment
from workflows.complaint_workflow import _build_emergency_context, run_complaint_workflow


def _llm_of(payload):
    structured = MagicMock()
    structured.invoke.return_value = payload
    llm = MagicMock()
    llm.with_structured_output.return_value = structured
    return llm


class TestContextualClassificationAdversarialMatrix:
    """Parameterized adversarial suite A-T verifying semantic meaning, negation, context, and non-keyword safety."""

    @pytest.mark.parametrize(
        (
            "case_id",
            "complaint_text",
            "complaint_analysis",
            "emergency_assessment",
            "expected_tier",
            "expected_emergency",
            "expected_escalation",
            "expected_rule_match",
        ),
        [
            # Plumbing A-E
            (
                "A",
                "The bathroom tap is dripping slowly.",
                ComplaintAnalysis(
                    issue_type="plumbing",
                    severity="routine",
                    required_skill="plumber",
                    safety_risk=False,
                    confidence=0.92,
                    recommended_action="Schedule routine washer replacement.",
                    fluid_condition="minor_dripping",
                    severity_degree="minor",
                ),
                EmergencyAssessment(
                    is_emergency=False,
                    emergency_type=None,
                    severity="routine",
                    immediate_safety_guidance="Routine plumbing repair.",
                    escalation_required=False,
                    confidence=0.92,
                ),
                "Tier 3 - Routine",
                False,
                False,
                False,
            ),
            (
                "B",
                "The bathroom tap is dripping heavily, but there is no flooding.",
                ComplaintAnalysis(
                    issue_type="plumbing",
                    severity="routine",
                    required_skill="plumber",
                    safety_risk=False,
                    confidence=0.88,
                    recommended_action="Inspect tap cartridge.",
                    fluid_condition="minor_dripping",
                    negation_context="no flooding",
                ),
                EmergencyAssessment(
                    is_emergency=False,
                    emergency_type=None,
                    severity="routine",
                    immediate_safety_guidance="No flooding hazard; schedule tap service.",
                    escalation_required=False,
                    confidence=0.89,
                ),
                "Tier 3 - Routine",
                False,
                False,
                False,
            ),
            (
                "C",
                "Water is continuously leaking from the ceiling.",
                ComplaintAnalysis(
                    issue_type="plumbing",
                    severity="urgent",
                    required_skill="plumber",
                    safety_risk=False,
                    confidence=0.91,
                    recommended_action="Shut isolation valve if possible and inspect ceiling leak.",
                    fluid_condition="continuous_leak",
                    severity_degree="moderate",
                ),
                EmergencyAssessment(
                    is_emergency=False,
                    emergency_type=None,
                    severity="urgent",
                    immediate_safety_guidance="Place container under ceiling leak and schedule urgent repair.",
                    escalation_required=False,
                    confidence=0.88,
                ),
                "Tier 2 - Urgent",
                False,
                False,
                False,
            ),
            (
                "D",
                "Water is overflowing from the sink but remains contained.",
                ComplaintAnalysis(
                    issue_type="plumbing",
                    severity="urgent",
                    required_skill="plumber",
                    safety_risk=False,
                    confidence=0.87,
                    recommended_action="Turn off sink supply and clear drain blockage.",
                    fluid_condition="overflowing",
                    severity_degree="moderate",
                ),
                EmergencyAssessment(
                    is_emergency=True,
                    emergency_type="flooding",
                    severity="critical",
                    immediate_safety_guidance="Evacuate.",
                    escalation_required=True,
                    confidence=0.60,
                ),
                "Tier 2 - Urgent",
                False,
                False,
                False,
            ),
            (
                "E",
                "Water has flooded the room and is reaching electrical fixtures.",
                ComplaintAnalysis(
                    issue_type="electrical",
                    severity="critical",
                    required_skill="electrician",
                    safety_risk=True,
                    confidence=0.96,
                    recommended_action="Move away from flooded area.",
                    electrical_exposure="direct_contact",
                    fluid_condition="actual_flooding",
                ),
                EmergencyAssessment(
                    is_emergency=True,
                    emergency_type="water_near_electrical_hazard",
                    severity="critical",
                    immediate_safety_guidance=(
                        "Move away from the wet area immediately, do not enter flooded areas, "
                        "and contact local emergency services right away."
                    ),
                    escalation_required=True,
                    confidence=0.97,
                ),
                "Tier 1 - Critical",
                True,
                True,
                True,
            ),
            # Electrical F-I
            (
                "F",
                "Water is near the dry electrical switchboard.",
                ComplaintAnalysis(
                    issue_type="plumbing",
                    severity="urgent",
                    required_skill="plumber",
                    safety_risk=True,
                    confidence=0.84,
                    recommended_action="Keep dry and dispatch plumber/electrician check.",
                    electrical_exposure="nearby_dry",
                ),
                EmergencyAssessment(
                    is_emergency=False,
                    emergency_type=None,
                    severity="urgent",
                    immediate_safety_guidance="Keep electrical switchboard dry and schedule urgent check.",
                    escalation_required=False,
                    confidence=0.86,
                ),
                "Tier 2 - Urgent",
                False,
                False,
                False,
            ),
            (
                "G",
                "Water is entering the live electrical panel.",
                ComplaintAnalysis(
                    issue_type="electrical",
                    severity="critical",
                    required_skill="electrician",
                    safety_risk=True,
                    confidence=0.97,
                    recommended_action="Evacuate wet area.",
                    electrical_exposure="direct_contact",
                ),
                EmergencyAssessment(
                    is_emergency=False,
                    emergency_type=None,
                    severity="routine",
                    immediate_safety_guidance="Wait until tomorrow.",
                    escalation_required=False,
                    confidence=0.40,
                ),
                "Tier 1 - Critical",
                True,
                True,
                True,
            ),
            (
                "H",
                "No hot water, breaker tripping with sparks!",
                ComplaintAnalysis(
                    issue_type="electrical",
                    severity="critical",
                    required_skill="electrician",
                    safety_risk=True,
                    confidence=0.95,
                    recommended_action="Stay clear of panel.",
                    reported_hazards=[
                        ReportedHazard(hazard_type="no_hot_water", status="negated"),
                        ReportedHazard(hazard_type="electrical_sparking", status="active", severity_degree="severe"),
                    ],
                ),
                EmergencyAssessment(
                    is_emergency=True,
                    emergency_type="exposed_electrical_wiring",
                    severity="critical",
                    immediate_safety_guidance="Stay clear immediately and contact local emergency services.",
                    escalation_required=True,
                    confidence=0.96,
                ),
                "Tier 1 - Critical",
                True,
                True,
                True,
            ),
            (
                "I",
                "There are no sparks, no exposed wires, and no electrical contact.",
                ComplaintAnalysis(
                    issue_type="electrical",
                    severity="routine",
                    required_skill="electrician",
                    safety_risk=False,
                    confidence=0.90,
                    recommended_action="Routine fixture check.",
                    hazard_status="negated",
                    negation_context="no sparks, no exposed wires, no contact",
                ),
                EmergencyAssessment(
                    is_emergency=True,
                    emergency_type="exposed_electrical_wiring",
                    severity="critical",
                    immediate_safety_guidance="Evacuate.",
                    escalation_required=True,
                    confidence=0.50,
                ),
                "Tier 3 - Routine",
                False,
                False,
                False,
            ),
            # Gas and fire J-L
            (
                "J",
                "Strong gas smell? No, it is just fresh paint.",
                ComplaintAnalysis(
                    issue_type="other",
                    severity="routine",
                    required_skill="painter",
                    safety_risk=False,
                    confidence=0.88,
                    recommended_action="Ventilate room after painting.",
                    hazard_status="negated",
                    negation_context="Retracted gas smell; fresh paint odor",
                ),
                EmergencyAssessment(
                    is_emergency=True,
                    emergency_type="gas_leak",
                    severity="critical",
                    immediate_safety_guidance="Evacuate immediately.",
                    escalation_required=True,
                    confidence=0.52,
                ),
                "Tier 3 - Routine",
                False,
                False,
                False,
            ),
            (
                "K",
                "There is an active gas leak in the kitchen.",
                ComplaintAnalysis(
                    issue_type="other",
                    severity="critical",
                    required_skill="gas_safety_technician",
                    safety_risk=True,
                    confidence=0.97,
                    recommended_action="Evacuate immediately.",
                    hazard_status="active",
                ),
                EmergencyAssessment(
                    is_emergency=True,
                    emergency_type="gas_leak",
                    severity="critical",
                    immediate_safety_guidance="Evacuate unit immediately and contact local emergency services.",
                    escalation_required=True,
                    confidence=0.97,
                ),
                "Tier 1 - Critical",
                True,
                True,
                True,
            ),
            (
                "L",
                "Smoke is coming from the electrical socket.",
                ComplaintAnalysis(
                    issue_type="electrical",
                    severity="critical",
                    required_skill="electrician",
                    safety_risk=True,
                    confidence=0.98,
                    recommended_action="Evacuate immediately.",
                ),
                EmergencyAssessment(
                    is_emergency=False,
                    emergency_type=None,
                    severity="routine",
                    immediate_safety_guidance="Wait.",
                    escalation_required=False,
                    confidence=0.35,
                ),
                "Tier 1 - Critical",
                True,
                True,
                True,
            ),
            # Historical and hypothetical M-O
            (
                "M",
                "There was flooding last year. Currently only the wall paint is peeling.",
                ComplaintAnalysis(
                    issue_type="structural",
                    severity="routine",
                    required_skill="painter",
                    safety_risk=False,
                    confidence=0.92,
                    recommended_action="Schedule routine repainting.",
                    historical_context="flooding last year",
                ),
                EmergencyAssessment(
                    is_emergency=True,
                    emergency_type="flooding",
                    severity="critical",
                    immediate_safety_guidance="Evacuate.",
                    escalation_required=True,
                    confidence=0.50,
                ),
                "Tier 3 - Routine",
                False,
                False,
                False,
            ),
            (
                "N",
                "Fix the slow AC drain before flooding happens.",
                ComplaintAnalysis(
                    issue_type="hvac",
                    severity="routine",
                    required_skill="hvac_technician",
                    safety_risk=False,
                    confidence=0.87,
                    recommended_action="Schedule preventive AC drain cleaning.",
                    hypothetical_context="before flooding happens",
                ),
                EmergencyAssessment(
                    is_emergency=True,
                    emergency_type="flooding",
                    severity="critical",
                    immediate_safety_guidance="Evacuate.",
                    escalation_required=True,
                    confidence=0.55,
                ),
                "Tier 3 - Routine",
                False,
                False,
                False,
            ),
            (
                "O",
                "The breaker sparked yesterday but has been replaced and works normally.",
                ComplaintAnalysis(
                    issue_type="electrical",
                    severity="routine",
                    required_skill="electrician",
                    safety_risk=False,
                    confidence=0.90,
                    recommended_action="No immediate action needed; log service history.",
                    hazard_status="resolved",
                    historical_context="sparked yesterday, replaced",
                ),
                EmergencyAssessment(
                    is_emergency=True,
                    emergency_type="exposed_electrical_wiring",
                    severity="critical",
                    immediate_safety_guidance="Evacuate.",
                    escalation_required=True,
                    confidence=0.52,
                ),
                "Tier 3 - Routine",
                False,
                False,
                False,
            ),
            # Generic word false positives P-T
            (
                "P",
                "Major billing complaint about water supply.",
                ComplaintAnalysis(
                    issue_type="other",
                    severity="routine",
                    required_skill="general_maintenance",
                    safety_risk=False,
                    confidence=0.82,
                    recommended_action="Route to billing support.",
                    active_maintenance_condition=False,
                ),
                EmergencyAssessment(
                    is_emergency=True,
                    emergency_type="flooding",
                    severity="critical",
                    immediate_safety_guidance="Evacuate.",
                    escalation_required=True,
                    confidence=0.45,
                ),
                "Tier 3 - Routine",
                False,
                False,
                False,
            ),
            (
                "Q",
                "Severe crack in ceramic tile grout.",
                ComplaintAnalysis(
                    issue_type="structural",
                    severity="routine",
                    required_skill="civil_masonry_technician",
                    safety_risk=False,
                    confidence=0.89,
                    recommended_action="Schedule routine tile grouting.",
                ),
                EmergencyAssessment(
                    is_emergency=True,
                    emergency_type="structural_danger",
                    severity="critical",
                    immediate_safety_guidance="Evacuate.",
                    escalation_required=True,
                    confidence=0.45,
                ),
                "Tier 3 - Routine",
                False,
                False,
                False,
            ),
            (
                "R",
                "Unsafe wobbly dining chair.",
                ComplaintAnalysis(
                    issue_type="other",
                    severity="routine",
                    required_skill="carpenter",
                    safety_risk=False,
                    confidence=0.90,
                    recommended_action="Schedule routine furniture repair.",
                ),
                EmergencyAssessment(
                    is_emergency=True,
                    emergency_type="structural_danger",
                    severity="critical",
                    immediate_safety_guidance="Evacuate.",
                    escalation_required=True,
                    confidence=0.42,
                ),
                "Tier 3 - Routine",
                False,
                False,
                False,
            ),
            (
                "S",
                "Dust on bedroom AC grill.",
                ComplaintAnalysis(
                    issue_type="hvac",
                    severity="routine",
                    required_skill="hvac_technician",
                    safety_risk=False,
                    confidence=0.94,
                    recommended_action="Schedule routine AC filter/grill cleaning.",
                ),
                EmergencyAssessment(
                    is_emergency=False,
                    emergency_type=None,
                    severity="routine",
                    immediate_safety_guidance="Routine cleaning.",
                    escalation_required=False,
                    confidence=0.95,
                ),
                "Tier 3 - Routine",
                False,
                False,
                False,
            ),
            (
                "T",
                "Cabinet decorative lock squeaks.",
                ComplaintAnalysis(
                    issue_type="other",
                    severity="routine",
                    required_skill="carpenter",
                    safety_risk=False,
                    confidence=0.93,
                    recommended_action="Schedule routine hinge/lock lubrication.",
                ),
                EmergencyAssessment(
                    is_emergency=False,
                    emergency_type=None,
                    severity="routine",
                    immediate_safety_guidance="Routine lubrication.",
                    escalation_required=False,
                    confidence=0.94,
                ),
                "Tier 3 - Routine",
                False,
                False,
                False,
            ),
        ],
    )
    def test_scenarios_a_through_t(
        self,
        case_id: str,
        complaint_text: str,
        complaint_analysis: ComplaintAnalysis,
        emergency_assessment: EmergencyAssessment,
        expected_tier: str,
        expected_emergency: bool,
        expected_escalation: bool,
        expected_rule_match: bool,
    ) -> None:
        rule_hit = _match_tier1_safety_rule(complaint_text)
        assert (rule_hit is not None) is expected_rule_match, f"Scenario {case_id} rule mismatch"

        result = run_complaint_workflow(
            complaint_text,
            complaint_id=f"CMP-{case_id}",
            property_id=f"PROP-{case_id}",
            complaint_llm=_llm_of(complaint_analysis),
            emergency_llm=_llm_of(emergency_assessment),
        )
        final_res = result["final_result"]
        assert final_res is not None
        assert final_res["tier"] == expected_tier, f"Scenario {case_id} wrong tier"
        assert result["emergency_assessment"].is_emergency is expected_emergency
        assert result["emergency_escalation_required"] is expected_escalation
        assert final_res["emergency_escalation_required"] is expected_escalation

    def test_scenarios_u_to_x_agent_disagreements_and_context_isolation(self) -> None:
        # Verify _build_emergency_context does NOT leak ComplaintAnalysis severity or safety_risk labels
        ctx_probe = ComplaintAnalysis(
            issue_type="plumbing",
            severity="critical",
            required_skill="plumber",
            safety_risk=True,
            confidence=0.90,
            recommended_action="Inspect pipe.",
            affected_component="kitchen pipe",
            fluid_condition="active_leak",
        )
        ctx = _build_emergency_context("Kitchen pipe leaking.", ctx_probe)
        assert "severity:" not in ctx
        assert "safety_risk:" not in ctx
        assert "issue_type: plumbing" in ctx

        # U. Complaint Agent routine + Emergency Agent unsupported critical -> NOT Tier 1
        res_u = run_complaint_workflow(
            "Major tap handle screw is loose in bathroom.",
            complaint_id="CMP-U",
            property_id="PROP-U",
            complaint_llm=_llm_of(
                ComplaintAnalysis(
                    issue_type="other",
                    severity="routine",
                    required_skill="carpenter",
                    safety_risk=False,
                    confidence=0.90,
                    recommended_action="Tighten handle screw.",
                )
            ),
            emergency_llm=_llm_of(
                EmergencyAssessment(
                    is_emergency=True,
                    emergency_type="structural_danger",
                    severity="critical",
                    immediate_safety_guidance="Evacuate.",
                    escalation_required=True,
                    confidence=0.55,
                )
            ),
        )
        assert res_u["final_result"]["tier"] == "Tier 3 - Routine"
        assert res_u["emergency_assessment"].is_emergency is False
        assert res_u["emergency_escalation_required"] is False

        # V. Complaint Agent urgent + Emergency Agent routine + supported active leak -> Tier 2
        res_v = run_complaint_workflow(
            "Main water supply pipe in my kitchen has been leaking.",
            complaint_id="CMP-V",
            property_id="PROP-V",
            complaint_llm=_llm_of(
                ComplaintAnalysis(
                    issue_type="plumbing",
                    severity="urgent",
                    required_skill="plumber",
                    safety_risk=False,
                    confidence=0.91,
                    recommended_action="Dispatch plumber promptly.",
                    fluid_condition="active_leak",
                )
            ),
            emergency_llm=_llm_of(
                EmergencyAssessment(
                    is_emergency=False,
                    emergency_type=None,
                    severity="routine",
                    immediate_safety_guidance="Schedule inspection.",
                    escalation_required=False,
                    confidence=0.80,
                )
            ),
        )
        assert res_v["final_result"]["tier"] == "Tier 2 - Urgent"
        assert res_v["emergency_escalation_required"] is False

        # W. Complaint Agent critical + Emergency Agent routine + NO credible critical evidence -> NOT Tier 1
        res_w = run_complaint_workflow(
            "Bedroom wall paint faded slightly near window.",
            complaint_id="CMP-W",
            property_id="PROP-W",
            complaint_llm=_llm_of(
                ComplaintAnalysis(
                    issue_type="structural",
                    severity="critical",
                    required_skill="painter",
                    safety_risk=True,
                    confidence=0.50,
                    recommended_action="Check paint.",
                )
            ),
            emergency_llm=_llm_of(
                EmergencyAssessment(
                    is_emergency=False,
                    emergency_type=None,
                    severity="routine",
                    immediate_safety_guidance="Routine repainting.",
                    escalation_required=False,
                    confidence=0.93,
                )
            ),
        )
        assert res_w["final_result"]["tier"] != "Tier 1 - Critical"
        assert res_w["final_result"]["tier"] == "Tier 3 - Routine"
        assert res_w["emergency_escalation_required"] is False

        # X. Complaint Agent routine + Emergency Agent routine + confirmed deterministic critical safety evidence -> Tier 1
        res_x = run_complaint_workflow(
            "No hot water, breaker tripping with sparks!",
            complaint_id="CMP-X",
            property_id="PROP-X",
            complaint_llm=_llm_of(
                ComplaintAnalysis(
                    issue_type="plumbing",
                    severity="routine",
                    required_skill="plumber",
                    safety_risk=False,
                    confidence=0.55,
                    recommended_action="Check heater.",
                )
            ),
            emergency_llm=_llm_of(
                EmergencyAssessment(
                    is_emergency=False,
                    emergency_type=None,
                    severity="routine",
                    immediate_safety_guidance="Wait tomorrow.",
                    escalation_required=False,
                    confidence=0.45,
                )
            ),
        )
        assert res_x["final_result"]["tier"] == "Tier 1 - Critical"
        assert res_x["emergency_assessment"].is_emergency is True
        assert res_x["emergency_escalation_required"] is True

    def test_deterministic_semantic_validator_direct_evidence_states(self) -> None:
        ev_neg = validate_complaint_evidence("There is no flooding.")
        assert ev_neg.hazard_status == "negated"
        assert ev_neg.has_active_negation_context is True

        ev_hist = validate_complaint_evidence("Flooding happened last year, but the issue is now resolved.")
        assert ev_hist.has_historical_context is True
        assert ev_hist.hazard_status == "historical"

        ev_hyp = validate_complaint_evidence("Repair the slow drain before flooding happens.")
        assert ev_hyp.has_hypothetical_context is True
        assert ev_hyp.hazard_status == "hypothetical"

        ev_prox = validate_complaint_evidence("Water dripping near a dry electrical switchboard.")
        assert ev_prox.electrical_exposure == "nearby_dry"
        assert ev_prox.has_active_urgent_evidence is True

        ev_contact = validate_complaint_evidence("Water entering a live electrical panel.")
        assert ev_contact.electrical_exposure == "direct_contact"
