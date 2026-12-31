"""Authorized final report tool validating consolidated output."""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

from agents.document_verification.completeness_agent import _safe_redact
from tools import AllowlistedToolRegistry, ToolCallContext


class ReportGenerationInput(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True, extra="forbid")

    verification_id: str = Field(..., min_length=1, max_length=128)
    job_id: str = Field(..., min_length=1, max_length=128)
    selected_action: str = Field(..., min_length=1, max_length=64)
    overall_risk_level: str = Field(default="undetermined", max_length=32)
    overall_risk_score: float = Field(default=0.0, ge=0.0, le=100.0)
    summary_text: str = Field(..., min_length=1, max_length=1000)


class ReportGenerationOutput(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True)

    report_id: str
    verification_id: str
    job_id: str
    generated_at: str
    selected_action: str
    overall_risk_level: str
    overall_risk_score: float
    safe_summary: str
    authenticity_verified: Literal[False] = False
    legal_ownership_verified: Literal[False] = False
    government_verified: Literal[False] = False
    fraud_declared: Literal[False] = False


def register_report_tools(registry: AllowlistedToolRegistry) -> None:
    def _generate(inp: ReportGenerationInput, ctx: ToolCallContext) -> ReportGenerationOutput:
        return ReportGenerationOutput(
            report_id=f"RPT-{inp.verification_id}",
            verification_id=inp.verification_id,
            job_id=inp.job_id,
            generated_at=datetime.now(timezone.utc).isoformat(),
            selected_action=inp.selected_action,
            overall_risk_level=inp.overall_risk_level,
            overall_risk_score=inp.overall_risk_score,
            safe_summary=_safe_redact(inp.summary_text),
        )

    registry.register_tool(
        name="report_generation",
        input_model=ReportGenerationInput,
        output_model=ReportGenerationOutput,
        allowed_roles=frozenset({"ai_orchestrator", "reviewer", "backend_service"}),
        handler=_generate,
        is_mock_adapter=False,
    )
