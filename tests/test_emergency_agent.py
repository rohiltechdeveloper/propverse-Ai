"""Unit tests for the Emergency Agent."""

from unittest.mock import MagicMock

import pytest

from agents.emergency_agent import (
    _TIER1_CRITICAL_RULES,
    _match_tier1_safety_rule,
    EmergencyAssessmentError,
    EmergencyConfigurationError,
    assess_emergency,
)
from schemas.complaint_schema import ComplaintAnalysis
from schemas.emergency_schema import EmergencyAssessment
from tests.conftest import make_mock_complaint_llm, make_mock_emergency_llm
from workflows.complaint_workflow import _build_emergency_context, run_complaint_workflow


class TestEmergencyAgentValidation:
    """Input validation tests for assess_emergency."""

    @pytest.mark.parametrize("bad_input", ["", "   \n\t  ", None, 123])
    def test_empty_or_invalid_complaint_raises_value_error(
        self, bad_input: object
    ) -> None:
        with pytest.raises(ValueError, match="non-empty"):
            assess_emergency(bad_input, llm=make_mock_emergency_llm())  # type: ignore[arg-type]


class TestEmergencyAgentMockedLLMBehavior:
    """Emergency classification and Tier 1 safety floor tests using mocked LLMs."""

    def test_tier1_critical_exposed_live_wiring(self) -> None:
        result = assess_emergency(
            "There is exposed live electrical wiring hanging near the hallway door.",
            llm=make_mock_emergency_llm(),
        )
        assert isinstance(result, EmergencyAssessment)
        assert result.is_emergency is True
        assert result.severity == "critical"
        assert result.escalation_required is True
        assert result.emergency_type
        assert 0.0 <= result.confidence <= 1.0

        guidance = result.immediate_safety_guidance.lower()
        assert "do not touch" in guidance
        assert "safety" in guidance
        assert "local emergency services" in guidance
        assert "911" not in guidance

    def test_tier1_critical_serious_flooding(self) -> None:
        result = assess_emergency(
            "Water is flooding the living room floor from a burst pipe.",
            llm=make_mock_emergency_llm(),
        )
        assert isinstance(result, EmergencyAssessment)
        assert result.is_emergency is True
        assert result.severity == "critical"
        assert result.escalation_required is True
        assert result.emergency_type == "flooding"

        guidance = result.immediate_safety_guidance.lower()
        assert "do not enter flooded" in guidance
        assert "local emergency services" in guidance

    @pytest.mark.parametrize(
        ("complaint_text", "expected_type"),
        [
            ("Heavy smoke and fire coming from the kitchen!", "fire_or_smoke"),
            ("Raw sewage overflow is backing up into the bathroom.", "sewage_overflow"),
            ("The living room ceiling is sagging and looks close to collapse.", "structural_danger"),
        ],
    )
    def test_tier1_critical_other_life_safety_hazards(
        self, complaint_text: str, expected_type: str
    ) -> None:
        result = assess_emergency(complaint_text, llm=make_mock_emergency_llm())
        assert isinstance(result, EmergencyAssessment)
        assert result.is_emergency is True
        assert result.severity == "critical"
        assert result.escalation_required is True
        assert result.emergency_type == expected_type
        assert len(result.immediate_safety_guidance.strip()) > 0

    @pytest.mark.parametrize(
        "complaint_text",
        [
            "The bedroom AC failed and is not cooling at all.",
            "The water heater stopped working and we have no hot water.",
            "The main kitchen drain has a significant blockage.",
            "The front door has a jammed lock issue and sticks when turning.",
        ],
    )
    def test_tier2_urgent_complaints(self, complaint_text: str) -> None:
        result = assess_emergency(complaint_text, llm=make_mock_emergency_llm())
        assert isinstance(result, EmergencyAssessment)
        assert result.is_emergency is False
        assert result.emergency_type is None
        assert result.severity == "urgent"
        assert result.escalation_required is False
        assert len(result.immediate_safety_guidance.strip()) > 0

    @pytest.mark.parametrize(
        "complaint_text",
        [
            "There is minor paint damage near the bedroom window.",
            "The kitchen cabinet has a loose handle.",
        ],
    )
    def test_tier3_routine_complaints(self, complaint_text: str) -> None:
        result = assess_emergency(complaint_text, llm=make_mock_emergency_llm())
        assert isinstance(result, EmergencyAssessment)
        assert result.is_emergency is False
        assert result.emergency_type is None
        assert result.severity == "routine"
        assert result.escalation_required is False
        assert len(result.immediate_safety_guidance.strip()) > 0

    def test_ambiguous_complaint_with_mocked_llm(self) -> None:
        result = assess_emergency(
            "Something feels off in my apartment, please check when possible.",
            llm=make_mock_emergency_llm(),
        )
        assert isinstance(result, EmergencyAssessment)
        assert result.is_emergency is False
        assert result.severity == "routine"
        assert result.escalation_required is False
        assert result.confidence <= 0.5
        assert len(result.immediate_safety_guidance.strip()) > 0


class TestEmergencyAgentGroqLLMHandling:
    """Tests for Groq configuration, structured output, schema enforcement, and error handling."""

    def test_missing_configuration_raises_clear_error(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setattr("agents.emergency_agent.load_dotenv", lambda **_: False)
        monkeypatch.delenv("GROQ_API_KEY", raising=False)
        monkeypatch.delenv("GROQ_MODEL", raising=False)

        with pytest.raises(EmergencyConfigurationError, match="GROQ_API_KEY"):
            assess_emergency("Water is flooding the hallway.")

    def test_injected_llm_ambiguous_complaint_uses_structured_output(self) -> None:
        expected = EmergencyAssessment(
            is_emergency=False,
            emergency_type=None,
            severity="routine",
            immediate_safety_guidance=(
                "Unclear report; if you see smoke, sparks, gas odor, or flooding, move to safety "
                "and contact local emergency services immediately."
            ),
            escalation_required=False,
            confidence=0.45,
        )

        structured_mock = MagicMock()
        structured_mock.invoke.return_value = expected

        llm_mock = MagicMock()
        llm_mock.with_structured_output.return_value = structured_mock

        result = assess_emergency("Something looks strange in unit 4B.", llm=llm_mock)

        assert result == expected
        llm_mock.with_structured_output.assert_called_once_with(EmergencyAssessment)
        structured_mock.invoke.assert_called_once()
        sent_messages = structured_mock.invoke.call_args[0][0]
        assert len(sent_messages) == 2
        assert "Something looks strange in unit 4B." in sent_messages[1].content

    def test_existing_schema_validation_is_respected_for_dict_output(self) -> None:
        structured_mock = MagicMock()
        structured_mock.invoke.return_value = {
            "is_emergency": True,
            "emergency_type": None,
            "severity": "critical",
            "immediate_safety_guidance": "Evacuate immediately.",
            "escalation_required": True,
            "confidence": 0.9,
        }

        llm_mock = MagicMock()
        llm_mock.with_structured_output.return_value = structured_mock

        with pytest.raises(
            EmergencyAssessmentError,
            match="Failed to assess emergency with LLM",
        ):
            assess_emergency("Heavy smoke in corridor.", llm=llm_mock)

    def test_llm_invocation_error_raises_clear_exception(self) -> None:
        structured_mock = MagicMock()
        structured_mock.invoke.side_effect = RuntimeError("Groq timeout")

        llm_mock = MagicMock()
        llm_mock.with_structured_output.return_value = structured_mock

        with pytest.raises(
            EmergencyAssessmentError,
            match="Failed to assess emergency with LLM",
        ):
            assess_emergency("Exposed wires sparking in kitchen.", llm=llm_mock)


def _llm_returning(payload: object) -> MagicMock:
    structured_mock = MagicMock()
    structured_mock.invoke.return_value = payload
    llm_mock = MagicMock()
    llm_mock.with_structured_output.return_value = structured_mock
    return llm_mock


class TestTier1SafetyFloorRegression:
    """Regression suite for P0 Tier 1 safety enforcement and fallback consistency."""

    def test_1_generic_safety_keyword_cannot_bypass_tier1_guidance(self) -> None:
        llm = _llm_returning(
            EmergencyAssessment(
                is_emergency=True,
                emergency_type="exposed_electrical_wiring",
                severity="critical",
                immediate_safety_guidance="Wait for a safety visit.",
                escalation_required=True,
                confidence=0.8,
            )
        )
        result = assess_emergency(
            "Exposed live electrical wiring in the hallway.",
            llm=llm,
        )

        assert result.is_emergency is True
        assert result.severity == "critical"
        assert result.escalation_required is True
        assert "wait for a safety visit" not in result.immediate_safety_guidance.lower()
        assert "do not touch" in result.immediate_safety_guidance.lower()
        assert "local emergency services" in result.immediate_safety_guidance.lower()

    def test_2_downgraded_llm_classification_overridden_by_tier1_rule(self) -> None:
        llm = _llm_returning(
            EmergencyAssessment(
                is_emergency=False,
                emergency_type="minor_issue",
                severity="routine",
                immediate_safety_guidance="Move to safety and contact local emergency services.",
                escalation_required=False,
                confidence=0.4,
            )
        )
        result = assess_emergency(
            "Exposed live electrical wiring in my house.",
            llm=llm,
        )

        assert result.is_emergency is True
        assert result.severity == "critical"
        assert result.escalation_required is True
        assert result.emergency_type == "exposed_electrical_wiring"
        assert "do not touch" in result.immediate_safety_guidance.lower()
        assert "local emergency services" in result.immediate_safety_guidance.lower()

    def test_3_missing_protective_action_falls_back_to_deterministic_guidance(self) -> None:
        llm = _llm_returning(
            EmergencyAssessment(
                is_emergency=True,
                emergency_type="exposed_electrical_wiring",
                severity="critical",
                immediate_safety_guidance="Contact local emergency services.",
                escalation_required=True,
                confidence=0.9,
            )
        )
        result = assess_emergency(
            "Exposed live electrical wiring in the hallway.",
            llm=llm,
        )

        assert "stay clear" in result.immediate_safety_guidance.lower()
        assert "local emergency services" in result.immediate_safety_guidance.lower()

    def test_4_missing_escalation_falls_back_to_deterministic_guidance(self) -> None:
        llm = _llm_returning(
            EmergencyAssessment(
                is_emergency=True,
                emergency_type="fire_or_smoke",
                severity="critical",
                immediate_safety_guidance="Evacuate the affected area.",
                escalation_required=True,
                confidence=0.9,
            )
        )
        result = assess_emergency(
            "Thick black smoke and fire in the stairwell.",
            llm=llm,
        )

        assert "evacuate" in result.immediate_safety_guidance.lower()
        assert "local emergency services" in result.immediate_safety_guidance.lower()

    @pytest.mark.parametrize(
        "unsafe_guidance",
        [
            "Do not evacuate.",
            "Do not evacuate. Contact local emergency services.",
        ],
    )
    def test_5_negated_protective_action_is_rejected(self, unsafe_guidance: str) -> None:
        llm = _llm_returning(
            EmergencyAssessment(
                is_emergency=True,
                emergency_type="fire_or_smoke",
                severity="critical",
                immediate_safety_guidance=unsafe_guidance,
                escalation_required=True,
                confidence=0.9,
            )
        )
        result = assess_emergency("Heavy smoke coming from the utility room.", llm=llm)

        assert "do not evacuate" not in result.immediate_safety_guidance.lower()
        assert "evacuate the building immediately" in result.immediate_safety_guidance.lower()
        assert "local emergency services" in result.immediate_safety_guidance.lower()

    def test_6_contradictory_guidance_is_rejected(self) -> None:
        contradictory = "Evacuate the area, but wait for the technician before leaving."
        llm = _llm_returning(
            EmergencyAssessment(
                is_emergency=True,
                emergency_type="gas_leak",
                severity="critical",
                immediate_safety_guidance=contradictory,
                escalation_required=True,
                confidence=0.9,
            )
        )
        result = assess_emergency("Strong gas leak smell in the kitchen.", llm=llm)

        assert "wait for the technician" not in result.immediate_safety_guidance.lower()
        assert "evacuate the unit immediately" in result.immediate_safety_guidance.lower()
        assert "local emergency services" in result.immediate_safety_guidance.lower()

    def test_7_complete_valid_llm_guidance_is_preserved_without_duplication(self) -> None:
        valid_guidance = (
            "Evacuate the affected area immediately, keep away from sparks, "
            "and contact local emergency services right away."
        )
        llm = _llm_returning(
            EmergencyAssessment(
                is_emergency=True,
                emergency_type="exposed_electrical_wiring",
                severity="critical",
                immediate_safety_guidance=valid_guidance,
                escalation_required=True,
                confidence=0.97,
            )
        )
        result = assess_emergency(
            "Exposed live electrical wiring sparking in corridor.",
            llm=llm,
        )

        assert result.immediate_safety_guidance == valid_guidance

    def test_8_unmatched_critical_assessment_normalizes_contradictory_flags(self) -> None:
        llm = _llm_returning(
            {
                "is_emergency": False,
                "emergency_type": None,
                "severity": "critical",
                "immediate_safety_guidance": "Move occupants out of the room and contact local emergency services.",
                "escalation_required": False,
                "confidence": 0.85,
            }
        )
        result = assess_emergency(
            "Loud unexplained structural vibration across unit 9 floor.",
            llm=llm,
        )

        assert result.severity == "critical"
        assert result.is_emergency is True
        assert result.escalation_required is True
        assert result.emergency_type == "unclassified_critical_emergency"

    @pytest.mark.parametrize(
        ("rule_index", "sample_complaint"),
        [
            (0, "Water is leaking onto the main electrical breaker panel."),
            (1, "There is exposed live wiring hanging in the hallway."),
            (2, "There is fire and heavy smoke in the kitchen."),
            (3, "There is a strong gas smell inside the apartment."),
            (4, "Raw sewage overflow is flooding the bathroom."),
            (5, "The living room ceiling is sagging and looks like it might collapse."),
            (6, "Someone is stuck inside the elevator between floors."),
            (7, "A burst pipe is flooding the living room floor."),
        ],
    )
    def test_9_every_existing_tier1_rule_enforces_classification_and_guidance(
        self, rule_index: int, sample_complaint: str
    ) -> None:
        assert len(_TIER1_CRITICAL_RULES) == 8
        expected_rule = _TIER1_CRITICAL_RULES[rule_index]
        llm = _llm_returning(
            EmergencyAssessment(
                is_emergency=False,
                emergency_type=None,
                severity="routine",
                immediate_safety_guidance="Wait for a safety visit.",
                escalation_required=False,
                confidence=0.5,
            )
        )

        result = assess_emergency(sample_complaint, llm=llm)

        assert result.is_emergency is True
        assert result.severity == "critical"
        assert result.escalation_required is True
        assert result.emergency_type == expected_rule.emergency_type
        assert result.immediate_safety_guidance == expected_rule.immediate_safety_guidance

    def test_10_llm_failure_preserves_deterministic_tier1_guidance_without_unknown_conversion(
        self,
    ) -> None:
        structured_mock = MagicMock()
        structured_mock.invoke.side_effect = RuntimeError("Groq outage 503")
        llm_mock = MagicMock()
        llm_mock.with_structured_output.return_value = structured_mock

        with pytest.raises(EmergencyAssessmentError) as tier1_exc:
            assess_emergency("Exposed live electrical wiring in the hallway.", llm=llm_mock)

        fallback = tier1_exc.value.deterministic_fallback
        assert fallback is not None
        assert fallback.is_emergency is True
        assert fallback.severity == "critical"
        assert fallback.escalation_required is True
        assert tier1_exc.value.immediate_safety_guidance is not None
        assert "local emergency services" in tier1_exc.value.immediate_safety_guidance.lower()

        with pytest.raises(EmergencyAssessmentError) as unknown_exc:
            assess_emergency("Something feels weird in bedroom.", llm=llm_mock)

        assert unknown_exc.value.deterministic_fallback is None
        assert unknown_exc.value.immediate_safety_guidance is None

    @pytest.mark.parametrize("blank_guidance", ["", "   \t\n "])
    def test_11_empty_guidance_uses_deterministic_tier1_guidance(
        self, blank_guidance: str
    ) -> None:
        llm_dict = _llm_returning(
            {
                "is_emergency": True,
                "emergency_type": "exposed_electrical_wiring",
                "severity": "critical",
                "immediate_safety_guidance": blank_guidance,
                "escalation_required": True,
                "confidence": 0.9,
            }
        )
        res_dict = assess_emergency(
            "Exposed live electrical wiring in the hallway.",
            llm=llm_dict,
        )
        assert "do not touch" in res_dict.immediate_safety_guidance.lower()
        assert "local emergency services" in res_dict.immediate_safety_guidance.lower()

        unvalidated_obj = EmergencyAssessment.model_construct(
            is_emergency=True,
            emergency_type="exposed_electrical_wiring",
            severity="critical",
            immediate_safety_guidance=blank_guidance,
            escalation_required=True,
            confidence=0.9,
        )
        res_obj = assess_emergency(
            "Exposed live electrical wiring in the hallway.",
            llm=_llm_returning(unvalidated_obj),
        )
        assert "do not touch" in res_obj.immediate_safety_guidance.lower()
        assert "local emergency services" in res_obj.immediate_safety_guidance.lower()

    @pytest.mark.parametrize(
        "deferral_text",
        [
            "Please wait for a technician.",
            "A technician will visit tomorrow.",
            "Schedule an inspection.",
            "Wait until the next business day.",
        ],
    )
    def test_12_deferral_phrase_variations_rejected_for_tier1(
        self, deferral_text: str
    ) -> None:
        llm = _llm_returning(
            EmergencyAssessment(
                is_emergency=True,
                emergency_type="gas_leak",
                severity="critical",
                immediate_safety_guidance=deferral_text,
                escalation_required=True,
                confidence=0.85,
            )
        )
        result = assess_emergency("Strong gas smell in the kitchen.", llm=llm)

        assert deferral_text.lower() not in result.immediate_safety_guidance.lower()
        assert "evacuate the unit immediately" in result.immediate_safety_guidance.lower()
        assert "local emergency services" in result.immediate_safety_guidance.lower()

    def test_13_valid_guidance_with_safe_prohibition_is_preserved(self) -> None:
        safe_guidance = (
            "Evacuate the area. Do not touch the exposed wiring. "
            "Contact local emergency services."
        )
        llm = _llm_returning(
            EmergencyAssessment(
                is_emergency=True,
                emergency_type="exposed_electrical_wiring",
                severity="critical",
                immediate_safety_guidance=safe_guidance,
                escalation_required=True,
                confidence=0.95,
            )
        )
        result = assess_emergency(
            "Exposed live electrical wiring in the hallway.",
            llm=llm,
        )

        assert result.immediate_safety_guidance == safe_guidance


class TestTier1FalsePositiveAndNegationRegression:
    """Regression suite for negation, clause isolation, metadata separation, and LLM normalization."""

    @pytest.mark.parametrize(
        ("case_no", "complaint_text", "llm_assessment", "expected_severity"),
        [
            (
                1,
                "Kitchen pipe leaking. No electrical danger nearby.",
                EmergencyAssessment(
                    is_emergency=False,
                    emergency_type=None,
                    severity="urgent",
                    immediate_safety_guidance="Shut off the kitchen isolation valve until a plumber arrives.",
                    escalation_required=False,
                    confidence=0.90,
                ),
                "urgent",
            ),
            (
                2,
                "Bedroom wall paint faded. No water leakage or electrical issue.",
                EmergencyAssessment(
                    is_emergency=False,
                    emergency_type=None,
                    severity="routine",
                    immediate_safety_guidance="Schedule routine painting maintenance.",
                    escalation_required=False,
                    confidence=0.92,
                ),
                "routine",
            ),
            (
                3,
                "AC is not cooling.",
                EmergencyAssessment(
                    is_emergency=False,
                    emergency_type=None,
                    severity="urgent",
                    immediate_safety_guidance="Inspect thermostat settings and schedule HVAC service.",
                    escalation_required=False,
                    confidence=0.88,
                ),
                "urgent",
            ),
            (
                4,
                "Bedroom switch is not working.",
                EmergencyAssessment(
                    is_emergency=False,
                    emergency_type=None,
                    severity="urgent",
                    immediate_safety_guidance="Avoid forcing the switch and schedule an electrician.",
                    escalation_required=False,
                    confidence=0.89,
                ),
                "urgent",
            ),
            (
                5,
                "Smoke detector battery is beeping.",
                EmergencyAssessment(
                    is_emergency=False,
                    emergency_type=None,
                    severity="routine",
                    immediate_safety_guidance="Replace the smoke detector backup battery promptly.",
                    escalation_required=False,
                    confidence=0.91,
                ),
                "routine",
            ),
            (
                6,
                "There is no smoke or fire in the building.",
                EmergencyAssessment(
                    is_emergency=False,
                    emergency_type=None,
                    severity="routine",
                    immediate_safety_guidance="No emergency detected; log inquiry for routine check.",
                    escalation_required=False,
                    confidence=0.93,
                ),
                "routine",
            ),
            (
                7,
                "Water heater switch is loose.",
                EmergencyAssessment(
                    is_emergency=False,
                    emergency_type=None,
                    severity="urgent",
                    immediate_safety_guidance="Avoid toggling the loose switch and schedule an electrician.",
                    escalation_required=False,
                    confidence=0.87,
                ),
                "urgent",
            ),
            (
                8,
                "Minor tap leak, no other safety concern.",
                EmergencyAssessment(
                    is_emergency=False,
                    emergency_type=None,
                    severity="routine",
                    immediate_safety_guidance="Place a container under the tap and schedule a plumber.",
                    escalation_required=False,
                    confidence=0.91,
                ),
                "routine",
            ),
            (
                9,
                "Water leak in kitchen. Electrical switch in another room is faulty.",
                EmergencyAssessment(
                    is_emergency=False,
                    emergency_type=None,
                    severity="urgent",
                    immediate_safety_guidance="Turn off the kitchen valve and avoid using the faulty switch until serviced.",
                    escalation_required=False,
                    confidence=0.86,
                ),
                "urgent",
            ),
        ],
    )
    def test_false_tier1_cases_remain_non_critical(
        self,
        case_no: int,
        complaint_text: str,
        llm_assessment: EmergencyAssessment,
        expected_severity: str,
    ) -> None:
        assert _match_tier1_safety_rule(complaint_text) is None, f"Case {case_no} unexpectedly matched Tier 1 rule"
        result = assess_emergency(complaint_text, llm=_llm_returning(llm_assessment))
        assert result.is_emergency is False, f"Case {case_no} must not be classified as emergency"
        assert result.severity == expected_severity
        assert result.severity != "critical"
        assert result.escalation_required is False

    @pytest.mark.parametrize(
        ("case_no", "complaint_text", "expected_rule_type"),
        [
            (10, "Water is leaking directly onto a live electrical socket.", "water_near_electrical_hazard"),
            (11, "Exposed live electrical wire is sparking.", "exposed_electrical_wiring"),
            (12, "Sewage is overflowing into an occupied bathroom.", "sewage_overflow"),
            (13, "Fire and smoke are present in the building.", "fire_or_smoke"),
            (14, "Strong gas smell indicating a possible gas leak.", "gas_leak"),
            (15, "Ceiling is sagging and may collapse.", "structural_danger"),
            (16, "A person is trapped inside a lift.", "lift_entrapment"),
            (17, "Water is pouring heavily from a burst pipe.", "flooding"),
        ],
    )
    def test_genuine_tier1_cases_trigger_tier1_even_if_llm_downgrades(
        self,
        case_no: int,
        complaint_text: str,
        expected_rule_type: str,
    ) -> None:
        matched = _match_tier1_safety_rule(complaint_text)
        assert matched is not None, f"Case {case_no} failed to match expected Tier 1 rule"
        assert matched.emergency_type == expected_rule_type

        routine_llm = _llm_returning(
            EmergencyAssessment(
                is_emergency=False,
                emergency_type=None,
                severity="routine",
                immediate_safety_guidance="Schedule a routine visit.",
                escalation_required=False,
                confidence=0.40,
            )
        )
        result = assess_emergency(complaint_text, llm=routine_llm)
        assert result.is_emergency is True
        assert result.severity == "critical"
        assert result.escalation_required is True
        assert result.emergency_type == expected_rule_type

    def test_negated_hazard_followed_by_genuine_hazard_triggers_tier1(self) -> None:
        complaint = "There is no fire. Water is leaking directly onto a live electrical socket."
        matched = _match_tier1_safety_rule(complaint)
        assert matched is not None
        assert matched.emergency_type == "water_near_electrical_hazard"

        result = assess_emergency(complaint, llm=make_mock_emergency_llm())
        assert result.is_emergency is True
        assert result.severity == "critical"
        assert result.escalation_required is True

    def test_genuine_hazard_followed_by_unrelated_negated_statement_triggers_tier1(self) -> None:
        complaint = "Water is leaking directly onto a live electrical socket. There is no fire."
        matched = _match_tier1_safety_rule(complaint)
        assert matched is not None
        assert matched.emergency_type == "water_near_electrical_hazard"

        result = assess_emergency(complaint, llm=make_mock_emergency_llm())
        assert result.is_emergency is True
        assert result.severity == "critical"
        assert result.escalation_required is True

    @pytest.mark.parametrize(
        "complaint_text",
        [
            "Kitchen pipe leak, no electrical hazard nearby.",
            "Pipe leaking, not near any electrical wiring.",
            "Wall paint issue; sparks have never occurred.",
            "Minor tap drip without any electrical danger.",
            "Bathroom outlet isn't sparking and there is no water leak.",
            "Sparks aren't present near the switch.",
            "Smoke is no longer present after ventilation.",
            "The gas smell is absent now.",
            "Electrical danger: none. Only tap dripping.",
            "Gas leak has been ruled out by inspection.",
        ],
    )
    def test_negation_expressions_prevent_false_deterministic_tier1(self, complaint_text: str) -> None:
        assert _match_tier1_safety_rule(complaint_text) is None

    def test_metadata_containing_electrical_does_not_trigger_water_near_electrical_tier1(self) -> None:
        raw_complaint = "Water pipe in utility area is leaking slowly."
        analysis = ComplaintAnalysis(
            issue_type="electrical",
            severity="urgent",
            required_skill="electrician",
            safety_risk=False,
            confidence=0.80,
            recommended_action="Inspect electrical proximity and plumbing leak.",
        )
        enriched = _build_emergency_context(raw_complaint, analysis)
        assert "issue_type: electrical" in enriched
        assert _match_tier1_safety_rule(enriched) is None

        workflow_result = run_complaint_workflow(
            raw_complaint,
            property_id="prop-iso-1",
            complaint_llm=_llm_returning(analysis),
            emergency_llm=_llm_returning(
                EmergencyAssessment(
                    is_emergency=False,
                    emergency_type=None,
                    severity="urgent",
                    immediate_safety_guidance="Shut off the utility valve and schedule service.",
                    escalation_required=False,
                    confidence=0.85,
                )
            ),
        )
        assert workflow_result["final_result"]["tier"] == "Tier 2 - Urgent"
        assert workflow_result["emergency_escalation_required"] is False
        assert workflow_result["emergency_assessment"].is_emergency is False

    def test_llm_critical_for_minor_paint_complaint_is_downgraded(self) -> None:
        complaint = "Bedroom wall paint is slightly faded and peeling at one corner."
        over_critical_llm = _llm_returning(
            EmergencyAssessment(
                is_emergency=True,
                emergency_type="structural_danger",
                severity="critical",
                immediate_safety_guidance="Evacuate immediately.",
                escalation_required=True,
                confidence=0.91,
            )
        )
        result = assess_emergency(complaint, llm=over_critical_llm)
        assert result.is_emergency is False
        assert result.severity == "routine"
        assert result.emergency_type is None
        assert result.escalation_required is False

    def test_llm_is_emergency_true_without_credible_evidence_is_downgraded(self) -> None:
        complaint = "The kitchen cabinet hinge is loose and needs tightening."
        unsupported_llm = _llm_returning(
            EmergencyAssessment(
                is_emergency=True,
                emergency_type="other_emergency",
                severity="urgent",
                immediate_safety_guidance="Evacuate immediately.",
                escalation_required=True,
                confidence=0.75,
            )
        )
        result = assess_emergency(complaint, llm=unsupported_llm)
        assert result.is_emergency is False
        assert result.severity == "routine"
        assert result.emergency_type is None
        assert result.escalation_required is False

    def test_llm_routine_with_raw_tier1_hazard_is_promoted_by_safety_floor(self) -> None:
        complaint = "Water is leaking directly onto a live electrical socket."
        routine_llm = _llm_returning(
            EmergencyAssessment(
                is_emergency=False,
                emergency_type=None,
                severity="routine",
                immediate_safety_guidance="Schedule a routine electrician visit next week.",
                escalation_required=False,
                confidence=0.35,
            )
        )
        result = assess_emergency(complaint, llm=routine_llm)
        assert result.is_emergency is True
        assert result.severity == "critical"
        assert result.emergency_type == "water_near_electrical_hazard"
        assert result.escalation_required is True

    def test_real_world_failure_case_a_kitchen_pipe_no_electrical_danger(self) -> None:
        case_a = (
            "Main water supply pipe in my kitchen has been leaking. "
            "There is no electrical equipment or immediate electrical danger nearby."
        )
        assert _match_tier1_safety_rule(case_a) is None

        analysis = ComplaintAnalysis(
            issue_type="plumbing",
            severity="urgent",
            required_skill="plumber",
            safety_risk=False,
            confidence=0.92,
            recommended_action="Shut off main water valve and dispatch a plumber.",
        )
        over_eager_emergency_llm = _llm_returning(
            EmergencyAssessment(
                is_emergency=True,
                emergency_type="water_near_electrical_hazard",
                severity="critical",
                immediate_safety_guidance="Evacuate and contact emergency services.",
                escalation_required=True,
                confidence=0.65,
            )
        )
        workflow_result = run_complaint_workflow(
            case_a,
            property_id="prop-case-a",
            complaint_llm=make_mock_complaint_llm(),
            emergency_llm=over_eager_emergency_llm,
        )
        # Even if emergency LLM over-classifies, no deterministic Tier 1 match + no credible hazard evidence -> Tier 2 Urgent
        assert workflow_result["emergency_escalation_required"] is False
        assert workflow_result["final_result"]["tier"] == "Tier 2 - Urgent"
        assert workflow_result["emergency_assessment"].is_emergency is False
        assert workflow_result["emergency_assessment"].severity == "urgent"

        # With normal non-emergency LLM + plumbing complaint -> still non-emergency Tier 2
        normal_workflow = run_complaint_workflow(
            case_a,
            property_id="prop-case-a",
            complaint_llm=_llm_returning(analysis),
            emergency_llm=_llm_returning(
                EmergencyAssessment(
                    is_emergency=False,
                    emergency_type=None,
                    severity="urgent",
                    immediate_safety_guidance="Turn off the isolation valve until a plumber arrives.",
                    escalation_required=False,
                    confidence=0.90,
                )
            ),
        )
        assert normal_workflow["final_result"]["tier"] == "Tier 2 - Urgent"
        assert normal_workflow["emergency_escalation_required"] is False

    def test_real_world_failure_case_b_bedroom_paint_routine(self) -> None:
        case_b = (
            "The paint on the bedroom wall is slightly faded. "
            "There is no water leakage, electrical issue, structural damage, or immediate safety concern."
        )
        assert _match_tier1_safety_rule(case_b) is None

        routine_analysis = ComplaintAnalysis(
            issue_type="other",
            severity="routine",
            required_skill="painter",
            safety_risk=False,
            confidence=0.95,
            recommended_action="Schedule routine repainting.",
        )
        over_eager_emergency_llm = _llm_returning(
            EmergencyAssessment(
                is_emergency=True,
                emergency_type="structural_danger",
                severity="critical",
                immediate_safety_guidance="Evacuate immediately.",
                escalation_required=True,
                confidence=0.55,
            )
        )
        workflow_over_eager = run_complaint_workflow(
            case_b,
            property_id="prop-case-b",
            complaint_llm=_llm_returning(routine_analysis),
            emergency_llm=over_eager_emergency_llm,
        )
        assert workflow_over_eager["emergency_escalation_required"] is False
        assert workflow_over_eager["final_result"]["tier"] == "Tier 3 - Routine"
        assert workflow_over_eager["emergency_assessment"].is_emergency is False
        assert workflow_over_eager["emergency_assessment"].severity == "routine"

        workflow_normal = run_complaint_workflow(
            case_b,
            property_id="prop-case-b",
            complaint_llm=_llm_returning(routine_analysis),
            emergency_llm=_llm_returning(
                EmergencyAssessment(
                    is_emergency=False,
                    emergency_type=None,
                    severity="routine",
                    immediate_safety_guidance="No immediate safety hazard; schedule painting during normal hours.",
                    escalation_required=False,
                    confidence=0.96,
                )
            ),
        )
        assert workflow_normal["final_result"]["tier"] == "Tier 3 - Routine"
        assert workflow_normal["emergency_escalation_required"] is False


class TestWaterElectricalAndDegreeNegationClassification:
    """Tests covering total absence vs. severity attenuation, water-electrical separation, and unmatched critical normalization."""

    @pytest.mark.parametrize(
        "complaint_text",
        [
            "There is no water leakage near the switchboard.",
            "Water is not leaking.",
            "No leak was found near the outlet.",
        ],
    )
    def test_scenario_a_total_absence_does_not_trigger_tier1_or_urgent_leak(
        self, complaint_text: str
    ) -> None:
        assert _match_tier1_safety_rule(complaint_text) is None
        res = assess_emergency(
            complaint_text,
            llm=_llm_returning(
                EmergencyAssessment(
                    is_emergency=False,
                    emergency_type=None,
                    severity="routine",
                    immediate_safety_guidance="No active leak detected.",
                    escalation_required=False,
                    confidence=0.90,
                )
            ),
        )
        assert res.is_emergency is False
        assert res.severity == "routine"

    @pytest.mark.parametrize(
        "complaint_text",
        [
            "Water is not leaking heavily from the ceiling near the electrical switchboard.",
            "It is not dripping fast from the ceiling.",
            "The ceiling leakage is not severe near the panel.",
        ],
    )
    def test_scenario_b_severity_attenuation_preserves_urgent_without_false_tier1(
        self, complaint_text: str
    ) -> None:
        assert _match_tier1_safety_rule(complaint_text) is None
        over_eager_critical = _llm_returning(
            EmergencyAssessment(
                is_emergency=True,
                emergency_type="water_near_electrical_hazard",
                severity="critical",
                immediate_safety_guidance="Evacuate immediately.",
                escalation_required=True,
                confidence=0.72,
            )
        )
        res_from_critical = assess_emergency(complaint_text, llm=over_eager_critical)
        assert res_from_critical.is_emergency is False
        assert res_from_critical.severity == "urgent"
        assert res_from_critical.escalation_required is False

        routine_llm = _llm_returning(
            EmergencyAssessment(
                is_emergency=False,
                emergency_type=None,
                severity="routine",
                immediate_safety_guidance="Routine check.",
                escalation_required=False,
                confidence=0.80,
            )
        )
        res_from_routine = assess_emergency(complaint_text, llm=routine_llm)
        assert res_from_routine.is_emergency is False
        assert res_from_routine.severity == "urgent"

    def test_scenario_c_d_minor_dripping_stays_routine_while_continuous_pipe_leak_is_urgent(self) -> None:
        minor = "A tap is dripping slowly in the bathroom."
        assert _match_tier1_safety_rule(minor) is None
        res_minor = assess_emergency(
            minor,
            llm=_llm_returning(
                EmergencyAssessment(
                    is_emergency=False,
                    emergency_type=None,
                    severity="routine",
                    immediate_safety_guidance="Schedule routine plumber visit.",
                    escalation_required=False,
                    confidence=0.92,
                )
            ),
        )
        assert res_minor.severity == "routine"

        sig = "Kitchen pipe is leaking continuously."
        assert _match_tier1_safety_rule(sig) is None
        res_sig = assess_emergency(
            sig,
            llm=_llm_returning(
                EmergencyAssessment(
                    is_emergency=True,
                    emergency_type="flooding",
                    severity="critical",
                    immediate_safety_guidance="Evacuate.",
                    escalation_required=True,
                    confidence=0.65,
                )
            ),
        )
        assert res_sig.is_emergency is False
        assert res_sig.severity == "urgent"

    @pytest.mark.parametrize(
        "complaint_text",
        [
            "Water is leaking directly onto a live electrical socket.",
            "Water is dripping into the switchboard and sparks are visible.",
        ],
    )
    def test_scenario_e_f_confirmed_electrical_contact_or_sparks_remain_tier1(
        self, complaint_text: str
    ) -> None:
        matched = _match_tier1_safety_rule(complaint_text)
        assert matched is not None
        res = assess_emergency(
            complaint_text,
            llm=_llm_returning(
                EmergencyAssessment(
                    is_emergency=False,
                    emergency_type=None,
                    severity="routine",
                    immediate_safety_guidance="Routine visit.",
                    escalation_required=False,
                    confidence=0.40,
                )
            ),
        )
        assert res.is_emergency is True
        assert res.severity == "critical"
        assert res.escalation_required is True


