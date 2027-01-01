"""AI Communication & Calendar Content Drafting Agent (Email, SMS, WhatsApp, Calendar Invites).

Runs strictly on sanitized, PII-free metadata inside Propverse AI Engine. External delivery via
SMTP / Twilio SMS / WhatsApp / Google Calendar is executed exclusively by the FastAPI backend.
"""

from __future__ import annotations

import logging
import os
from typing import Any, Mapping, Optional, Union

from agents.broker.security import inspect_broker_prompt_injection, redact_broker_pii, sanitize_broker_error
from agents.llm_config import create_groq_llm, invoke_structured_with_json_mode_fallback
from prompts.broker_communication_prompt import build_communication_draft_messages
from schemas.broker_schema import (
    BrokerAIConfigurationError,
    BrokerAIValidationError,
    CommunicationDraftInput,
    CommunicationDraftResult,
    CommunicationLLMOutput,
)

logger = logging.getLogger(__name__)


def _deterministic_channel_draft(inp: CommunicationDraftInput) -> CommunicationDraftResult:
    prop_label = inp.property_title or (f"Property #{inp.property_id}" if inp.property_id else "the property")
    loc_note = f" in {inp.location}" if inp.location else ""
    sender_label = "Property Owner" if inp.handler_role == "owner" else "Broker"
    slot_note = (
        f" on {inp.scheduled_date} at {inp.scheduled_time} ({inp.timezone_name})"
        if inp.scheduled_date and inp.scheduled_time
        else ""
    )

    if inp.channel == "sms":
        subject = f"Propverse Update: {prop_label}"[:180]
        if inp.scheduled_date:
            body = f"Propverse ({sender_label}): Viewing update for {prop_label}{slot_note}. Reply to confirm."
        else:
            body = f"Propverse ({sender_label}): Following up on your enquiry for {prop_label}{loc_note}. Reply with your availability."
        return CommunicationDraftResult(
            channel=inp.channel,
            category=inp.category,
            handler_role=inp.handler_role,
            subject=subject,
            message_body=body[:300],
            processing_status="completed",
            model_metadata={"mode": "deterministic_mock"},
        )

    if inp.channel == "calendar_invite":
        cal_title = f"Property Viewing: {prop_label}"[:200]
        mode_label = (inp.viewing_mode or "IN_PERSON").replace("_", " ").title()
        cal_desc = (
            f"{mode_label} property viewing arranged by {sender_label} for {prop_label}{loc_note}"
            f"{slot_note}."
        )
        return CommunicationDraftResult(
            channel=inp.channel,
            category=inp.category,
            handler_role=inp.handler_role,
            subject=cal_title,
            message_body=cal_desc,
            calendar_summary=cal_title,
            calendar_description=cal_desc,
            processing_status="completed",
            model_metadata={"mode": "deterministic_mock"},
        )

    if inp.channel == "whatsapp":
        subject = f"WhatsApp Update — {prop_label}"[:180]
        body = (
            f"Hello! This is the {sender_label} via Propverse regarding {prop_label}{loc_note}."
            + (f" Your viewing is scheduled{slot_note}." if slot_note else "")
            + " Let us know how you'd like to proceed."
        )
        return CommunicationDraftResult(
            channel=inp.channel,
            category=inp.category,
            handler_role=inp.handler_role,
            subject=subject,
            message_body=body,
            processing_status="completed",
            model_metadata={"mode": "deterministic_mock"},
        )

    # email
    subject = f"Propverse Update Regarding {prop_label}"[:180]
    body = (
        f"Hello,\n\n"
        f"I am reaching out as the {sender_label} regarding {prop_label}{loc_note}.\n"
        + (f"Viewing details: {slot_note.strip()}.\n" if slot_note else "")
        + "Please let us know your preferred budget, requirements, or availability for next steps.\n\n"
        "Best regards,\nPropverse AI Marketplace"
    )
    return CommunicationDraftResult(
        channel=inp.channel,
        category=inp.category,
        handler_role=inp.handler_role,
        subject=subject,
        message_body=body,
        processing_status="completed",
        model_metadata={"mode": "deterministic_mock"},
    )


def draft_channel_communication(
    payload: Union[CommunicationDraftInput, Mapping[str, Any]],
    *,
    use_mock: bool = False,
    llm: Optional[Any] = None,
) -> CommunicationDraftResult:
    """Draft channel-formatted communication copy without exposing or storing PII."""
    try:
        inp = payload if isinstance(payload, CommunicationDraftInput) else CommunicationDraftInput.model_validate(payload)
    except Exception as exc:
        raise BrokerAIValidationError(sanitize_broker_error(str(exc))) from exc

    if use_mock:
        return _deterministic_channel_draft(inp)

    warnings: list[str] = []
    safe_ctx_text = None
    if inp.enquiry_context:
        redacted, changed = redact_broker_pii(inp.enquiry_context)
        if changed:
            warnings.append("PII redacted from communication draft context.")
        if inspect_broker_prompt_injection(inp.enquiry_context):
            warnings.append("Prompt-injection phrasing neutralized inside context.")
        safe_ctx_text = redacted[:1200]

    context = {
        "property_title": inp.property_title,
        "location": inp.location,
        "purpose": inp.purpose,
        "viewing_mode": inp.viewing_mode,
        "scheduled_date": inp.scheduled_date,
        "scheduled_time": inp.scheduled_time,
        "timezone_name": inp.timezone_name,
        "enquiry_context": safe_ctx_text,
    }
    context = {k: v for k, v in context.items() if v is not None}

    try:
        client = llm if llm is not None else create_groq_llm(error_cls=BrokerAIConfigurationError)
        messages = build_communication_draft_messages(
            channel=inp.channel,
            category=inp.category,
            handler_role=inp.handler_role,
            context=context,
        )
        llm_out = invoke_structured_with_json_mode_fallback(
            client,
            CommunicationLLMOutput,
            messages,
            logger=logger,
        )
        if not isinstance(llm_out, CommunicationLLMOutput):
            llm_out = CommunicationLLMOutput.model_validate(llm_out)

        subject = (llm_out.subject or f"Propverse Update: {inp.property_title or 'Property'}")[:200]
        body = llm_out.message_body[:320] if inp.channel == "sms" else llm_out.message_body[:2000]
        return CommunicationDraftResult(
            channel=inp.channel,
            category=inp.category,
            handler_role=inp.handler_role,
            subject=subject,
            message_body=body,
            calendar_summary=llm_out.calendar_summary,
            calendar_description=llm_out.calendar_description,
            warnings=warnings,
            processing_status="completed",
            model_metadata={"model": os.getenv("GROQ_MODEL", "groq"), "channel": inp.channel},
        )
    except Exception as exc:
        logger.warning("Communication draft fallback due to LLM error: %s", sanitize_broker_error(str(exc)))
        fallback = _deterministic_channel_draft(inp)
        return CommunicationDraftResult(
            channel=fallback.channel,
            category=fallback.category,
            handler_role=fallback.handler_role,
            subject=fallback.subject,
            message_body=fallback.message_body,
            calendar_summary=fallback.calendar_summary,
            calendar_description=fallback.calendar_description,
            warnings=[*warnings, f"Fallback template used: {sanitize_broker_error(str(exc))}"],
            processing_status="fallback_template",
            model_metadata={"mode": "fallback_template"},
        )
