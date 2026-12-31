"""Controlled notification dispatch tool (staged outbox; never fabricates external delivery)."""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Any, Optional

from pydantic import BaseModel, ConfigDict, Field

from agents.document_verification.completeness_agent import _safe_redact
from tools import AllowlistedToolRegistry, ToolCallContext


class NotificationDispatchInput(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True, extra="forbid")

    verification_id: str = Field(..., min_length=1, max_length=128)
    recipient_role: str = Field(..., min_length=1, max_length=64)
    notification_type: str = Field(..., min_length=1, max_length=64)
    message_body: str = Field(..., min_length=1, max_length=600)


class NotificationDispatchOutput(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True)

    notification_id: str
    verification_id: str
    recipient_role: str
    staged_at: str
    safe_message: str
    delivery_mode: str = "development_outbox_mock"
    delivered_externally: bool = False


def register_notification_tools(
    registry: AllowlistedToolRegistry,
    *,
    outbox: Optional[list[dict[str, Any]]] = None,
) -> None:
    sink = outbox if outbox is not None else []

    def _dispatch(
        inp: NotificationDispatchInput, ctx: ToolCallContext
    ) -> NotificationDispatchOutput:
        redacted_body = _safe_redact(inp.message_body)
        nid = f"NTF-{inp.verification_id}-{len(sink) + 1:03d}"
        ts = datetime.now(timezone.utc).isoformat()
        record = {
            "notification_id": nid,
            "verification_id": inp.verification_id,
            "recipient_role": inp.recipient_role,
            "notification_type": inp.notification_type,
            "safe_message": redacted_body,
            "staged_at": ts,
            "delivered_externally": False,
        }
        sink.append(record)
        return NotificationDispatchOutput(
            notification_id=nid,
            verification_id=inp.verification_id,
            recipient_role=inp.recipient_role,
            staged_at=ts,
            safe_message=redacted_body,
            delivery_mode="development_outbox_mock",
            delivered_externally=False,
        )

    registry.register_tool(
        name="notification_dispatch",
        input_model=NotificationDispatchInput,
        output_model=NotificationDispatchOutput,
        allowed_roles=frozenset({"ai_orchestrator", "reviewer", "backend_service"}),
        handler=_dispatch,
        is_mock_adapter=True,
    )
