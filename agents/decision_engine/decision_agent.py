"""Deterministic Decision Engine agent coordinating next actions from Agents 1–5 outputs."""

from __future__ import annotations

import logging
from typing import Any, Mapping, Optional

from langchain_core.messages import HumanMessage, SystemMessage
from pydantic import ValidationError

from agents.decision_engine.decision_rules import evaluate_deterministic_decision_rules
from agents.decision_engine.decision_schema import (
    DecisionConfigurationError,
    DecisionEngineError,
    DecisionEngineInput,
    DecisionInputError,
    DecisionLLMExplanationOutput,
    DecisionOutput,
)
from agents.document_verification.completeness_agent import _safe_redact
from agents.llm_config import create_groq_llm, invoke_structured_with_json_mode_fallback

logger = logging.getLogger(__name__)

_DECISION_SYSTEM_PROMPT = """You provide concise neutral explanations for already-selected PROPVERSE AI workflow decisions.
Do NOT invent evidence, change `selected_action`, approve legal ownership, or mention fraud/raw PII.
Return ONLY valid JSON matching `DecisionLLMExplanationOutput`."""


def evaluate_decision(
    decision_input: DecisionEngineInput | Mapping[str, Any],
    *,
    llm: Optional[Any] = None,
) -> DecisionOutput:
    """Select the next workflow action deterministically from Agents 1–5 outputs."""
    if isinstance(decision_input, DecisionEngineInput):
        validated = decision_input
    elif isinstance(decision_input, Mapping):
        try:
            validated = DecisionEngineInput.model_validate(decision_input)
        except ValidationError as exc:
            raise DecisionInputError("Invalid DecisionEngineInput payload.") from exc
    else:
        raise DecisionInputError("DecisionEngineInput or mapping payload is required.")

    match = evaluate_deterministic_decision_rules(validated)

    llm_note: Optional[str] = None
    if (validated.enable_llm_explanation or llm is not None) and validated.policy_config.allow_optional_llm_explanation:
        try:
            client = llm if llm is not None else create_groq_llm(error_cls=DecisionConfigurationError)
            res = invoke_structured_with_json_mode_fallback(
                client,
                DecisionLLMExplanationOutput,
                [
                    SystemMessage(content=_DECISION_SYSTEM_PROMPT),
                    HumanMessage(
                        content=(
                            f"Verification: {validated.verification_id}\n"
                            f"Selected Action: {match.selected_action}\n"
                            f"Reason Code: {match.reason_code}\n"
                            f"Explanation: {_safe_redact(match.safe_explanation)}"
                        )
                    ),
                ],
                logger=logger,
            )
            if isinstance(res, DecisionLLMExplanationOutput):
                llm_note = _safe_redact(res.narrative_explanation)
            elif isinstance(res, Mapping):
                llm_note = _safe_redact(DecisionLLMExplanationOutput.model_validate(res).narrative_explanation)
        except Exception:
            logger.warning("Optional Decision LLM explanation failed cleanly; deterministic decision preserved.")

    out = DecisionOutput(
        decision_id=f"DEC-{validated.verification_id}-{match.reason_code[:20]}",
        verification_id=validated.verification_id,
        selected_action=match.selected_action,
        reason_code=match.reason_code,
        safe_explanation=_safe_redact(match.safe_explanation),
        supporting_finding_ids=match.supporting_finding_ids,
        supporting_document_ids=match.supporting_document_ids,
        recommended_tools=match.recommended_tools,
        requires_human_review=match.requires_human_review,
        escalation_required=match.escalation_required,
        llm_assisted_explanation=llm_note,
        configuration_version=validated.policy_config.configuration_version,
    )
    logger.info(
        "Decision evaluated: verification_id=%s action=%s reason=%s review=%s escalation=%s",
        out.verification_id,
        out.selected_action,
        out.reason_code,
        out.requires_human_review,
        out.escalation_required,
    )
    return out
