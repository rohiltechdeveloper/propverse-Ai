"""Property lookup and authorized publication tools."""

from __future__ import annotations

from typing import Any, Callable, Literal, Optional

from pydantic import BaseModel, ConfigDict, Field

from tools import AllowlistedToolRegistry, ToolCallContext


class PropertyLookupInput(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True, extra="forbid")

    property_reference: str = Field(..., min_length=1, max_length=128)
    actor_property_scope: Optional[str] = Field(default=None, max_length=128)


class PropertyLookupOutput(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True)

    property_reference: str
    found_in_local_memory: bool
    prior_verification_count: int = 0
    prior_verification_ids: list[str] = Field(default_factory=list)
    mock_adapter: bool = True
    dld_api_connected: bool = False
    government_verified: bool = False
    adapter_note: str = (
        "Development property memory lookup only; live DLD/government registry is not connected."
    )


class PropertyPublicationInput(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True, extra="forbid")

    property_id: int = Field(..., ge=1)
    verification_id: str = Field(..., min_length=1, max_length=128)
    job_id: str = Field(..., min_length=1, max_length=128)
    publication_decision: Literal["auto_publish"] = "auto_publish"
    risk_level: str = Field(..., min_length=1, max_length=32)
    risk_score: float = Field(..., ge=0.0, le=100.0)
    actor_user_id: Optional[int] = Field(default=None, ge=1)
    reason_summary: str = Field(..., min_length=1, max_length=600)
    evidence: dict[str, Any] = Field(default_factory=dict)


class PropertyPublicationOutput(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True)

    property_id: int
    published: bool = False
    verified_db_state: bool = False
    status: Literal["published", "already_published", "skipped", "failed"] = "skipped"
    duplicate_prevented: bool = False
    mock_adapter: bool = True
    audit_note: str = ""
    error_code: Optional[str] = None
    error_message: Optional[str] = None


def register_property_tools(
    registry: AllowlistedToolRegistry,
    *,
    memory_store: Optional[Any] = None,
    publication_executor: Optional[Callable[[PropertyPublicationInput, ToolCallContext], Any]] = None,
) -> None:
    def _lookup(inp: PropertyLookupInput, ctx: ToolCallContext) -> PropertyLookupOutput:
        if memory_store is None:
            return PropertyLookupOutput(
                property_reference=inp.property_reference,
                found_in_local_memory=False,
            )
        from memory.memory_retrieval import retrieve_property_memory
        from memory.memory_schema import MemoryAccessContext

        hist = retrieve_property_memory(
            store=memory_store,
            property_reference=inp.property_reference,
            access_context=MemoryAccessContext(
                actor_id=ctx.job_id,
                actor_role=ctx.actor_role,
                allowed_property_reference=inp.actor_property_scope or inp.property_reference,
            ),
        )
        return PropertyLookupOutput(
            property_reference=inp.property_reference,
            found_in_local_memory=hist.record_count > 0,
            prior_verification_count=hist.record_count,
            prior_verification_ids=list(hist.previous_verification_ids),
            mock_adapter=True,
            dld_api_connected=False,
            government_verified=False,
        )

    def _publish(inp: PropertyPublicationInput, ctx: ToolCallContext) -> PropertyPublicationOutput:
        if publication_executor is None:
            return PropertyPublicationOutput(
                property_id=inp.property_id,
                published=False,
                verified_db_state=False,
                status="skipped",
                mock_adapter=True,
                audit_note=(
                    "No backend publication executor configured; property remains unpublished "
                    "pending authorized backend commit."
                ),
            )
        raw = publication_executor(inp, ctx)
        if isinstance(raw, PropertyPublicationOutput):
            return raw
        return PropertyPublicationOutput.model_validate(raw)

    registry.register_tool(
        name="property_lookup",
        input_model=PropertyLookupInput,
        output_model=PropertyLookupOutput,
        allowed_roles=frozenset({"ai_orchestrator", "reviewer", "backend_service"}),
        handler=_lookup,
        is_mock_adapter=True,
    )
    registry.register_tool(
        name="property_publication",
        input_model=PropertyPublicationInput,
        output_model=PropertyPublicationOutput,
        allowed_roles=frozenset({"ai_orchestrator", "reviewer", "backend_service"}),
        handler=_publish,
        is_mock_adapter=publication_executor is None,
    )
