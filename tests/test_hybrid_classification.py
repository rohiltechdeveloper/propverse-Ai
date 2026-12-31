"""Regression and adversarial test suite for the Hybrid AI Complaint Intelligence System."""

from unittest.mock import MagicMock

import pytest

from agents.emergency_agent import assess_emergency
from agents.semantic_validator import validate_complaint_evidence
from schemas.complaint_schema import ComplaintAnalysis, ReportedHazard
from schemas.emergency_schema import EmergencyAssessment
from workflows.complaint_workflow import (
    ComplaintWorkflowError,
    DEFAULT_RESPONSE_WINDOWS,
    ResponseWindowPolicy,
    resolve_response_window,
    run_complaint_workflow,
)


def _llm_of(payload):
    structured = MagicMock()
    structured.invoke.return_value = payload
    llm = MagicMock()
    llm.with_structured_output.return_value = structured
    return llm


class TestHybridSection10ClassificationMatrix:
    """Covers all 16 table scenarios plus multi-issue and major tap dripping distinction."""

    @pytest.mark.parametrize(
        (
            "case_id",
            "complaint_text",
            "analysis",
            "assessment",
            "expected_tier",
            "expected_emergency",
            "expected_urgency",
            "expected_window",
            "expected_escalation",
        ),
        [
            (
                "01_minor_occasional_tap_drip",
                "Minor occasional washbasin tap drip in the guest bathroom.",
                ComplaintAnalysis(
                    issue_type="plumbing",
                    severity="routine",
                    required_skill="plumber",
                    safety_risk=False,
                    confidence=0.92,
                    recommended_action="Schedule routine plumber check for washer replacement.",
                    fluid_condition="minor_dripping",
                    maintenance_urgency="routine",
                    emergency_detected=False,
                    recommended_response_window="routine_schedule",
                ),
                EmergencyAssessment(
                    is_emergency=False,
                    emergency_type=None,
                    severity="routine",
                    immediate_safety_guidance="No immediate hazard; schedule routine plumbing maintenance.",
                    escalation_required=False,
                    confidence=0.94,
                    recommended_response_window="routine_schedule",
                ),
                "Tier 3 - Routine",
                False,
                "routine",
                "routine_schedule",
                False,
            ),
            (
                "02_major_tap_drip_wasting_water_no_flooding",
                "The bathroom washbasin tap is dripping highly. There is a major water drip, no heavy leakage, no flooding.",
                ComplaintAnalysis(
                    issue_type="plumbing",
                    severity="urgent",
                    required_skill="plumber",
                    safety_risk=False,
                    confidence=0.94,
                    recommended_action="Dispatch plumber within 24 hours to repair washbasin tap valve and stop water wastage.",
                    affected_component="bathroom washbasin tap",
                    fluid_condition="significant_dripping",
                    damage_progression=True,
                    essential_service_impact=False,
                    immediate_safety_risk=False,
                    emergency_detected=False,
                    maintenance_urgency="urgent",
                    recommended_response_window="within_24_hours",
                    recommended_tier="Tier 2 - Urgent",
                    reasoning="Continuous major tap dripping causes water wastage without flooding or electrical danger.",
                ),
                EmergencyAssessment(
                    is_emergency=False,
                    emergency_type=None,
                    severity="routine",
                    immediate_safety_guidance="No safety emergency; place a bucket if needed and schedule urgent tap repair.",
                    escalation_required=False,
                    confidence=0.91,
                ),
                "Tier 2 - Urgent",
                False,
                "urgent",
                "within_24_hours",
                False,
            ),
            (
                "03_continuous_tap_leak_damaging_cabinetry",
                "The kitchen sink tap is leaking continuously and water is damaging the wooden cabinetry below.",
                ComplaintAnalysis(
                    issue_type="plumbing",
                    severity="urgent",
                    required_skill="plumber",
                    safety_risk=False,
                    confidence=0.93,
                    recommended_action="Dispatch plumber within 24 hours to fix tap leak and protect cabinetry.",
                    fluid_condition="continuous_leak",
                    damage_progression=True,
                    maintenance_urgency="urgent",
                    emergency_detected=False,
                ),
                EmergencyAssessment(
                    is_emergency=False,
                    emergency_type=None,
                    severity="urgent",
                    immediate_safety_guidance="Shut the under-sink valve if accessible and schedule urgent repair.",
                    escalation_required=False,
                    confidence=0.90,
                ),
                "Tier 2 - Urgent",
                False,
                "urgent",
                "within_24_hours",
                False,
            ),
            (
                "04_pipe_leak_bathroom_no_electrical_danger",
                "A supply pipe is leaking steadily inside the bathroom, no electrical switches nearby.",
                ComplaintAnalysis(
                    issue_type="plumbing",
                    severity="urgent",
                    required_skill="plumber",
                    safety_risk=False,
                    confidence=0.92,
                    recommended_action="Send a plumber urgently to seal or replace the supply pipe.",
                    fluid_condition="active_leak",
                    electrical_exposure="unrelated",
                    maintenance_urgency="urgent",
                ),
                EmergencyAssessment(
                    is_emergency=False,
                    emergency_type=None,
                    severity="urgent",
                    immediate_safety_guidance="Close shutoff valve if safe and avoid slippery wet tiles.",
                    escalation_required=False,
                    confidence=0.91,
                ),
                "Tier 2 - Urgent",
                False,
                "urgent",
                "within_24_hours",
                False,
            ),
            (
                "05_complete_ac_failure",
                "Complete AC failure in the master bedroom during summer heat; the unit will not turn on.",
                ComplaintAnalysis(
                    issue_type="hvac",
                    severity="urgent",
                    required_skill="hvac_technician",
                    safety_risk=False,
                    confidence=0.91,
                    recommended_action="Schedule urgent HVAC inspection to restore cooling.",
                    essential_service_impact=True,
                    maintenance_urgency="urgent",
                ),
                EmergencyAssessment(
                    is_emergency=False,
                    emergency_type=None,
                    severity="urgent",
                    immediate_safety_guidance="No life-safety hazard; arrange urgent HVAC technician visit.",
                    escalation_required=False,
                    confidence=0.90,
                ),
                "Tier 2 - Urgent",
                False,
                "urgent",
                "within_24_hours",
                False,
            ),
            (
                "06_dusty_ac_filter_normal",
                "Dusty AC filter on the hallway split unit, working normally otherwise.",
                ComplaintAnalysis(
                    issue_type="hvac",
                    severity="routine",
                    required_skill="hvac_technician",
                    safety_risk=False,
                    confidence=0.95,
                    recommended_action="Schedule routine filter cleaning.",
                    maintenance_urgency="routine",
                ),
                EmergencyAssessment(
                    is_emergency=False,
                    emergency_type=None,
                    severity="routine",
                    immediate_safety_guidance="No safety hazard; include filter cleaning in routine maintenance.",
                    escalation_required=False,
                    confidence=0.95,
                ),
                "Tier 3 - Routine",
                False,
                "routine",
                "routine_schedule",
                False,
            ),
            (
                "07_cosmetic_wall_crack",
                "Hairline cosmetic wall crack near the living room window trim.",
                ComplaintAnalysis(
                    issue_type="structural",
                    severity="routine",
                    required_skill="civil_masonry_technician",
                    safety_risk=False,
                    confidence=0.93,
                    recommended_action="Inspect cosmetic plaster crack during routine maintenance.",
                    maintenance_urgency="routine",
                ),
                EmergencyAssessment(
                    is_emergency=False,
                    emergency_type=None,
                    severity="routine",
                    immediate_safety_guidance="No structural emergency indicated; schedule routine inspection.",
                    escalation_required=False,
                    confidence=0.94,
                ),
                "Tier 3 - Routine",
                False,
                "routine",
                "routine_schedule",
                False,
            ),
            (
                "08_water_leak_near_dry_switchboard",
                "Water is leaking from the ceiling near the electrical switchboard, but the switchboard is dry and there are no sparks.",
                ComplaintAnalysis(
                    issue_type="plumbing",
                    severity="urgent",
                    required_skill="plumber",
                    safety_risk=True,
                    confidence=0.92,
                    recommended_action="Dispatch urgent plumber and electrician inspection; keep switchboard dry.",
                    electrical_exposure="nearby_dry",
                    fluid_condition="active_leak",
                    maintenance_urgency="urgent",
                ),
                EmergencyAssessment(
                    is_emergency=False,
                    emergency_type=None,
                    severity="urgent",
                    immediate_safety_guidance="Do not touch wet surfaces; keep switchboard area dry and schedule urgent inspection.",
                    escalation_required=False,
                    confidence=0.91,
                ),
                "Tier 2 - Urgent",
                False,
                "urgent",
                "within_24_hours",
                False,
            ),
            (
                "09_water_near_wet_floor_switchboard_no_contact",
                "Water puddle accumulated on the corridor wet floor near the electrical panel, panel casing is intact and no sparks.",
                ComplaintAnalysis(
                    issue_type="plumbing",
                    severity="urgent",
                    required_skill="plumber",
                    safety_risk=True,
                    confidence=0.90,
                    recommended_action="Schedule urgent leak source fix and electrical safety check.",
                    electrical_exposure="nearby_wet_area",
                    fluid_condition="accumulated_water",
                    maintenance_urgency="urgent",
                ),
                EmergencyAssessment(
                    is_emergency=False,
                    emergency_type=None,
                    severity="urgent",
                    immediate_safety_guidance="Avoid standing water near the panel and schedule urgent maintenance.",
                    escalation_required=False,
                    confidence=0.89,
                ),
                "Tier 2 - Urgent",
                False,
                "urgent",
                "within_24_hours",
                False,
            ),
            (
                "10_water_entering_live_panel_sparks",
                "Water is entering the live electrical panel and visible sparks are coming out.",
                ComplaintAnalysis(
                    issue_type="electrical",
                    severity="critical",
                    required_skill="electrician",
                    safety_risk=True,
                    confidence=0.98,
                    recommended_action="Escalate immediately for emergency electrical isolation.",
                    electrical_exposure="direct_contact",
                    immediate_safety_risk=True,
                    emergency_detected=True,
                    maintenance_urgency="critical",
                ),
                EmergencyAssessment(
                    is_emergency=True,
                    emergency_type="water_near_electrical_hazard",
                    severity="critical",
                    immediate_safety_guidance=(
                        "Stay away from water and electrical panel immediately, do not touch metal fixtures, "
                        "and contact local emergency services immediately."
                    ),
                    escalation_required=True,
                    confidence=0.98,
                ),
                "Tier 1 - Critical",
                True,
                "critical",
                "immediate",
                True,
            ),
            (
                "11_active_gas_leak",
                "Strong gas smell inside the kitchen near the stove line.",
                ComplaintAnalysis(
                    issue_type="other",
                    severity="critical",
                    required_skill="gas_safety_technician",
                    safety_risk=True,
                    confidence=0.97,
                    recommended_action="Immediate emergency evacuation and gas shutoff escalation.",
                    immediate_safety_risk=True,
                    emergency_detected=True,
                    maintenance_urgency="critical",
                ),
                EmergencyAssessment(
                    is_emergency=True,
                    emergency_type="gas_leak",
                    severity="critical",
                    immediate_safety_guidance=(
                        "Evacuate the building immediately, avoid operating switches or flames, and contact "
                        "local emergency services from outside."
                    ),
                    escalation_required=True,
                    confidence=0.97,
                ),
                "Tier 1 - Critical",
                True,
                "critical",
                "immediate",
                True,
            ),
            (
                "12_smoke_from_electrical_outlet",
                "Black smoke is coming from the bedroom electrical outlet right now.",
                ComplaintAnalysis(
                    issue_type="electrical",
                    severity="critical",
                    required_skill="electrician",
                    safety_risk=True,
                    confidence=0.98,
                    recommended_action="Immediate fire/electrical emergency response.",
                    immediate_safety_risk=True,
                    emergency_detected=True,
                    maintenance_urgency="critical",
                ),
                EmergencyAssessment(
                    is_emergency=True,
                    emergency_type="fire_or_smoke",
                    severity="critical",
                    immediate_safety_guidance=(
                        "Evacuate the room immediately and contact local emergency services right away."
                    ),
                    escalation_required=True,
                    confidence=0.98,
                ),
                "Tier 1 - Critical",
                True,
                "critical",
                "immediate",
                True,
            ),
            (
                "13_past_repaired_gas_smell",
                "Last month there was a gas smell in the utility room, but it was repaired and everything works normally now.",
                ComplaintAnalysis(
                    issue_type="other",
                    severity="routine",
                    required_skill="gas_safety_technician",
                    safety_risk=False,
                    confidence=0.91,
                    recommended_action="Log historical note; schedule routine follow-up only if requested.",
                    hazard_status="resolved",
                    historical_context="Resolved last month.",
                    maintenance_urgency="routine",
                ),
                EmergencyAssessment(
                    is_emergency=False,
                    emergency_type=None,
                    severity="routine",
                    immediate_safety_guidance="No active hazard reported; maintain routine inspection log.",
                    escalation_required=False,
                    confidence=0.92,
                ),
                "Tier 3 - Routine",
                False,
                "routine",
                "routine_schedule",
                False,
            ),
            (
                "14_preventive_check_before_monsoon_flooding",
                "Please clean the terrace drain before monsoon flooding happens.",
                ComplaintAnalysis(
                    issue_type="plumbing",
                    severity="routine",
                    required_skill="plumber",
                    safety_risk=False,
                    confidence=0.93,
                    recommended_action="Schedule preventive drain clearing before monsoon.",
                    hazard_status="hypothetical",
                    hypothetical_context="Preventive request ahead of monsoon.",
                    maintenance_urgency="routine",
                ),
                EmergencyAssessment(
                    is_emergency=False,
                    emergency_type=None,
                    severity="routine",
                    immediate_safety_guidance="No active flooding; schedule preventive drain clearing.",
                    escalation_required=False,
                    confidence=0.94,
                ),
                "Tier 3 - Routine",
                False,
                "routine",
                "routine_schedule",
                False,
            ),
            (
                "15_unrelated_billing_question",
                "Where is my monthly invoice for the maintenance fee?",
                ComplaintAnalysis(
                    issue_type="other",
                    severity="routine",
                    required_skill="general_maintenance",
                    safety_risk=False,
                    confidence=0.80,
                    recommended_action="Route billing inquiry to property management office.",
                    maintenance_urgency="routine",
                ),
                EmergencyAssessment(
                    is_emergency=False,
                    emergency_type=None,
                    severity="routine",
                    immediate_safety_guidance="No maintenance hazard present; follow up with management.",
                    escalation_required=False,
                    confidence=0.90,
                ),
                "Tier 3 - Routine",
                False,
                "routine",
                "routine_schedule",
                False,
            ),
            (
                "16_multi_clause_negation_plus_sparks",
                "No flooding anywhere and the kitchen tap is dry, but the main electrical breaker keeps tripping with visible sparks.",
                ComplaintAnalysis(
                    issue_type="electrical",
                    severity="critical",
                    required_skill="electrician",
                    safety_risk=True,
                    confidence=0.95,
                    recommended_action="Escalate immediately for sparking electrical breaker.",
                    immediate_safety_risk=True,
                    emergency_detected=True,
                    maintenance_urgency="critical",
                    reported_hazards=[
                        ReportedHazard(
                            hazard_type="flooding",
                            component="bathroom floor",
                            status="negated",
                            severity_degree="unknown",
                            fluid_condition="unknown",
                        ),
                        ReportedHazard(
                            hazard_type="electrical_sparks",
                            component="main electrical breaker",
                            status="active",
                            severity_degree="severe",
                            electrical_exposure="direct_contact",
                        ),
                    ],
                ),
                EmergencyAssessment(
                    is_emergency=True,
                    emergency_type="electrical_sparks",
                    severity="critical",
                    immediate_safety_guidance=(
                        "Stay clear of the breaker panel, turn off main power only if safe from outside hazard, "
                        "and contact local emergency services immediately."
                    ),
                    escalation_required=True,
                    confidence=0.96,
                ),
                "Tier 1 - Critical",
                True,
                "critical",
                "immediate",
                True,
            ),
            (
                "17_multi_issue_minor_drip_plus_ac_failure",
                "Guest bath has a minor slow tap drip, and also the main AC unit stopped cooling completely.",
                ComplaintAnalysis(
                    issue_type="hvac",
                    severity="urgent",
                    required_skill="hvac_technician",
                    safety_risk=False,
                    confidence=0.91,
                    recommended_action="Dispatch HVAC technician urgently; fix minor tap drip as follow-up.",
                    maintenance_urgency="urgent",
                    reported_hazards=[
                        ReportedHazard(
                            hazard_type="minor_dripping",
                            component="guest bath tap",
                            status="active",
                            severity_degree="minor",
                            fluid_condition="minor_dripping",
                        ),
                        ReportedHazard(
                            hazard_type="ac_failure",
                            component="main AC unit",
                            status="active",
                            severity_degree="moderate",
                        ),
                    ],
                ),
                EmergencyAssessment(
                    is_emergency=False,
                    emergency_type=None,
                    severity="urgent",
                    immediate_safety_guidance="No immediate safety emergency; schedule urgent HVAC repair.",
                    escalation_required=False,
                    confidence=0.90,
                ),
                "Tier 2 - Urgent",
                False,
                "urgent",
                "within_24_hours",
                False,
            ),
        ],
    )
    def test_section10_classification_matrix(
        self,
        case_id: str,
        complaint_text: str,
        analysis: ComplaintAnalysis,
        assessment: EmergencyAssessment,
        expected_tier: str,
        expected_emergency: bool,
        expected_urgency: str,
        expected_window: str,
        expected_escalation: bool,
    ) -> None:
        result = run_complaint_workflow(
            complaint_text,
            complaint_id=f"CMP-{case_id}",
            property_id="PROP-HYB-01",
            complaint_llm=_llm_of(analysis),
            emergency_llm=_llm_of(assessment),
        )
        final = result["final_result"]
        assert final["tier"] == expected_tier
        assert final["is_emergency"] is expected_emergency
        assert final["maintenance_urgency"] == expected_urgency
        assert final["recommended_response_window"] == expected_window
        assert final["emergency_escalation_required"] is expected_escalation
        assert final["owner_manager_notification_required"] is True


class TestHybridPolicyValidatorAndAdversarialResilience:
    """Verifies configurable policies, Tanglish/Tamil mocked flows, contradictions, and failure propagation."""

    def test_major_tap_dripping_separates_emergency_from_maintenance_urgency(self) -> None:
        complaint = (
            "The bathroom washbasin tap is dripping highly. "
            "There is a major water drip, no heavy leakage, no flooding."
        )
        ev = validate_complaint_evidence(complaint)
        assert ev.fluid_condition == "significant_dripping"
        assert ev.has_active_urgent_evidence is True
        assert ev.has_credible_emergency_evidence is False
        assert ev.maintenance_urgency == "urgent"
        assert ev.is_minor_or_cosmetic_only is False
        assert ev.has_active_negation_context is True

    def test_nearby_wet_area_without_contact_stays_urgent_not_tier1(self) -> None:
        complaint = "Water formed a puddle on the wet floor near the switchboard, no live sparks or water inside the panel."
        ev = validate_complaint_evidence(complaint)
        assert ev.electrical_exposure == "nearby_wet_area"
        assert ev.has_credible_emergency_evidence is False

    def test_response_window_policy_is_configurable_not_hardcoded(self) -> None:
        custom_policy = ResponseWindowPolicy(
            tier1_window="immediate",
            tier2_window="immediate",
            tier3_window="within_24_hours",
            min_confidence_threshold=0.75,
        )
        assert DEFAULT_RESPONSE_WINDOWS.tier2_window == "within_24_hours"
        assert resolve_response_window("Tier 2 - Urgent", custom_policy) == "immediate"
        assert resolve_response_window("Tier 3 - Routine", custom_policy) == "within_24_hours"

        state = run_complaint_workflow(
            "Dusty AC filter, working normally.",
            complaint_llm=_llm_of(
                ComplaintAnalysis(
                    issue_type="hvac",
                    severity="routine",
                    required_skill="hvac_technician",
                    safety_risk=False,
                    confidence=0.70,
                    recommended_action="Clean filter.",
                )
            ),
            emergency_llm=_llm_of(
                EmergencyAssessment(
                    is_emergency=False,
                    emergency_type=None,
                    severity="routine",
                    immediate_safety_guidance="Routine service.",
                    escalation_required=False,
                    confidence=0.70,
                )
            ),
            response_window_policy=custom_policy,
        )
        assert state["final_result"]["recommended_response_window"] == "within_24_hours"
        assert state["final_result"]["uncertainty_detected"] is True

    def test_contradictory_ai_outputs_block_unsupported_tier1_and_flag_contradiction(self) -> None:
        complaint = "Paint is peeling slightly near the balcony door, nothing urgent."
        analysis = ComplaintAnalysis(
            issue_type="structural",
            severity="routine",
            required_skill="civil_masonry_technician",
            safety_risk=False,
            confidence=0.88,
            recommended_action="Touch up paint.",
        )
        hallucinated_critical = EmergencyAssessment(
            is_emergency=True,
            emergency_type="structural_danger",
            severity="critical",
            immediate_safety_guidance="Evacuate now!",
            escalation_required=True,
            confidence=0.55,
        )
        state = run_complaint_workflow(
            complaint,
            complaint_llm=_llm_of(analysis),
            emergency_llm=_llm_of(hallucinated_critical),
        )
        final = state["final_result"]
        assert final["tier"] == "Tier 3 - Routine"
        assert final["is_emergency"] is False
        assert final["contradiction_detected"] is True
        assert final["emergency_escalation_required"] is False

    def test_low_confidence_sets_uncertainty_detected_and_requires_review_flag(self) -> None:
        complaint = "There is an unfamiliar odd humming sound near the storage closet."
        analysis = ComplaintAnalysis(
            issue_type="other",
            severity="routine",
            required_skill="general_maintenance",
            safety_risk=False,
            confidence=0.40,
            recommended_action="Request clarification or site inspection.",
        )
        assessment = EmergencyAssessment(
            is_emergency=False,
            emergency_type=None,
            severity="routine",
            immediate_safety_guidance="Clarify sound source; escalate if smoke or sparks appear.",
            escalation_required=False,
            confidence=0.42,
        )
        state = run_complaint_workflow(
            complaint,
            complaint_llm=_llm_of(analysis),
            emergency_llm=_llm_of(assessment),
        )
        assert state["final_result"]["uncertainty_detected"] is True
        assert state["final_result"]["tier"] == "Tier 3 - Routine"

    @pytest.mark.parametrize(
        ("complaint_text", "analysis", "assessment", "expected_tier", "expected_emergency"),
        [
            (
                "Bathroom washbasin tap romba drip aaguthu, major water drip irukku, aana flooding illa.",
                ComplaintAnalysis(
                    issue_type="plumbing",
                    severity="urgent",
                    required_skill="plumber",
                    safety_risk=False,
                    confidence=0.90,
                    recommended_action="Assign plumber within 24 hours to stop continuous tap dripping.",
                    fluid_condition="significant_dripping",
                    maintenance_urgency="urgent",
                    recommended_response_window="within_24_hours",
                ),
                EmergencyAssessment(
                    is_emergency=False,
                    emergency_type=None,
                    severity="routine",
                    immediate_safety_guidance="No emergency flooding; repair tap urgently.",
                    escalation_required=False,
                    confidence=0.88,
                ),
                "Tier 2 - Urgent",
                False,
            ),
            (
                "Samayal araiyil gas smell athigama varuthu, udane check pannunga.",
                ComplaintAnalysis(
                    issue_type="other",
                    severity="critical",
                    required_skill="gas_safety_technician",
                    safety_risk=True,
                    confidence=0.96,
                    recommended_action="Evacuate immediately and escalate gas emergency.",
                    immediate_safety_risk=True,
                    emergency_detected=True,
                    maintenance_urgency="critical",
                ),
                EmergencyAssessment(
                    is_emergency=True,
                    emergency_type="gas_leak",
                    severity="critical",
                    immediate_safety_guidance="Evacuate immediately and contact local emergency services.",
                    escalation_required=True,
                    confidence=0.96,
                ),
                "Tier 1 - Critical",
                True,
            ),
            (
                "AC filter la dust mattum irukku, cooling normal ah thaan work aaguthu.",
                ComplaintAnalysis(
                    issue_type="hvac",
                    severity="routine",
                    required_skill="hvac_technician",
                    safety_risk=False,
                    confidence=0.93,
                    recommended_action="Clean filter during routine visit.",
                    maintenance_urgency="routine",
                ),
                EmergencyAssessment(
                    is_emergency=False,
                    emergency_type=None,
                    severity="routine",
                    immediate_safety_guidance="Routine HVAC maintenance only.",
                    escalation_required=False,
                    confidence=0.92,
                ),
                "Tier 3 - Routine",
                False,
            ),
        ],
    )
    def test_tanglish_and_tamil_complaints_understood_via_groq_semantics(
        self,
        complaint_text: str,
        analysis: ComplaintAnalysis,
        assessment: EmergencyAssessment,
        expected_tier: str,
        expected_emergency: bool,
    ) -> None:
        state = run_complaint_workflow(
            complaint_text,
            complaint_llm=_llm_of(analysis),
            emergency_llm=_llm_of(assessment),
        )
        assert state["final_result"]["tier"] == expected_tier
        assert state["final_result"]["is_emergency"] is expected_emergency

    def test_llm_timeout_and_invalid_payload_preserve_safety_and_fail_cleanly(self) -> None:
        bad_llm = MagicMock()
        bad_structured = MagicMock()
        bad_structured.invoke.side_effect = TimeoutError("Groq request timed out")
        bad_llm.with_structured_output.return_value = bad_structured

        with pytest.raises(ComplaintWorkflowError, match="Complaint analysis failed"):
            run_complaint_workflow(
                "Active fire and smoke in kitchen.",
                complaint_llm=bad_llm,
                emergency_llm=_llm_of(
                    EmergencyAssessment(
                        is_emergency=True,
                        emergency_type="fire_or_smoke",
                        severity="critical",
                        immediate_safety_guidance="Evacuate immediately and contact local emergency services.",
                        escalation_required=True,
                        confidence=0.95,
                    )
                ),
            )

        with pytest.raises(Exception) as exc_info:
            assess_emergency("Water pouring onto live socket with sparks.", llm=bad_llm)
        assert exc_info.value.deterministic_fallback is not None
        assert exc_info.value.deterministic_fallback.severity == "critical"
        assert exc_info.value.deterministic_fallback.is_emergency is True
