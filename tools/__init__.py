"""Controlled, allowlisted, permission-checked tool-calling framework for PROPVERSE AI."""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor, TimeoutError as FutureTimeoutError
from datetime import datetime, timezone
import logging
from typing import Any, Callable, Mapping, Optional

from pydantic import BaseModel, ConfigDict, Field, ValidationError

from agents.document_verification.completeness_agent import _safe_redact

logger = logging.getLogger(__name__)

ALLOWLISTED_TOOL_NAMES: frozenset[str] = frozenset(
    {
        "document_retrieval",
        "missing_document_request",
        "property_lookup",
        "property_publication",
        "notification_dispatch",
        "report_generation",
    }
)


class ToolExecutionError(Exception):
    """Base controlled exception for all tool execution failures."""


class UnauthorizedToolError(ToolExecutionError):
    """Raised when an unallowlisted or unregistered tool is requested."""


class ToolPermissionError(ToolExecutionError):
    """Raised when the calling actor/workflow role is not permitted to invoke a tool."""


class ToolInputValidationError(ToolExecutionError):
    """Raised when tool arguments fail strict Pydantic schema validation."""


class ToolTimeoutError(ToolExecutionError):
    """Raised when a tool execution exceeds its configured timeout."""


class ToolExecutionAudit(BaseModel):
    """PII-safe audit trail entry for one authorized tool invocation."""

    model_config = ConfigDict(str_strip_whitespace=True)

    audit_id: str
    tool_name: str
    job_id: str
    actor_role: str
    status: str  # "success" | "cached_idempotent" | "failed"
    executed_at: str
    idempotency_key: Optional[str] = None
    mock_adapter: bool = True
    summary: str
    error_code: Optional[str] = None


class ToolCallContext(BaseModel):
    """Validated security context passed on every tool execution."""

    model_config = ConfigDict(str_strip_whitespace=True, extra="forbid")

    job_id: str = Field(..., min_length=1, max_length=128)
    actor_role: str = Field(default="ai_orchestrator", min_length=1, max_length=64)
    timeout_seconds: float = Field(default=10.0, gt=0.05, le=60.0)
    idempotency_key: Optional[str] = Field(default=None, max_length=160)


class _RegisteredToolSpec:
    def __init__(
        self,
        *,
        name: str,
        input_model: type[BaseModel],
        output_model: type[BaseModel],
        allowed_roles: frozenset[str],
        handler: Callable[[BaseModel, ToolCallContext], BaseModel],
        is_mock_adapter: bool = True,
    ) -> None:
        self.name = name
        self.input_model = input_model
        self.output_model = output_model
        self.allowed_roles = allowed_roles
        self.handler = handler
        self.is_mock_adapter = is_mock_adapter


class AllowlistedToolRegistry:
    """Strict allowlist registry blocking arbitrary execution, with permissions & idempotency."""

    def __init__(self) -> None:
        self._tools: dict[str, _RegisteredToolSpec] = {}
        self._idempotency_cache: dict[str, tuple[BaseModel, ToolExecutionAudit]] = {}
        self._audit_counter = 0

    def register_tool(
        self,
        *,
        name: str,
        input_model: type[BaseModel],
        output_model: type[BaseModel],
        allowed_roles: frozenset[str],
        handler: Callable[[Any, ToolCallContext], Any],
        is_mock_adapter: bool = True,
    ) -> None:
        if name not in ALLOWLISTED_TOOL_NAMES:
            raise UnauthorizedToolError(
                f"Cannot register '{name}': tool name is not in static ALLOWLISTED_TOOL_NAMES."
            )
        self._tools[name] = _RegisteredToolSpec(
            name=name,
            input_model=input_model,
            output_model=output_model,
            allowed_roles=allowed_roles,
            handler=handler,
            is_mock_adapter=is_mock_adapter,
        )

    def execute(
        self,
        tool_name: str,
        payload: BaseModel | Mapping[str, Any],
        context: ToolCallContext,
    ) -> tuple[BaseModel, ToolExecutionAudit]:
        if tool_name not in ALLOWLISTED_TOOL_NAMES or tool_name not in self._tools:
            raise UnauthorizedToolError(
                f"Tool '{tool_name}' is not authorized in AllowlistedToolRegistry."
            )

        spec = self._tools[tool_name]
        if context.actor_role not in spec.allowed_roles:
            raise ToolPermissionError(
                f"Role '{context.actor_role}' is not permitted to invoke tool '{tool_name}'."
            )

        if context.idempotency_key:
            cache_k = f"{tool_name}:{context.idempotency_key}"
            if cache_k in self._idempotency_cache:
                cached_out, cached_audit = self._idempotency_cache[cache_k]
                self._audit_counter += 1
                replay_audit = cached_audit.model_copy(
                    update={
                        "audit_id": f"AUD-{self._audit_counter:05d}",
                        "status": "cached_idempotent",
                        "executed_at": datetime.now(timezone.utc).isoformat(),
                    }
                )
                return cached_out, replay_audit

        try:
            validated_in = (
                payload
                if isinstance(payload, spec.input_model)
                else spec.input_model.model_validate(payload)
            )
        except ValidationError as exc:
            raise ToolInputValidationError(f"Invalid inputs for tool '{tool_name}'.") from exc

        try:
            with ThreadPoolExecutor(max_workers=1) as pool:
                raw_out = pool.submit(spec.handler, validated_in, context).result(
                    timeout=context.timeout_seconds
                )
            validated_out = (
                raw_out
                if isinstance(raw_out, spec.output_model)
                else spec.output_model.model_validate(raw_out)
            )
        except (FutureTimeoutError, TimeoutError) as exc:
            raise ToolTimeoutError(
                f"Tool '{tool_name}' timed out after {context.timeout_seconds}s."
            ) from exc
        except ToolExecutionError:
            raise
        except Exception as exc:
            raise ToolExecutionError(f"Tool '{tool_name}' execution failed cleanly.") from exc

        self._audit_counter += 1
        audit = ToolExecutionAudit(
            audit_id=f"AUD-{self._audit_counter:05d}",
            tool_name=tool_name,
            job_id=context.job_id,
            actor_role=context.actor_role,
            status="success",
            executed_at=datetime.now(timezone.utc).isoformat(),
            idempotency_key=context.idempotency_key,
            mock_adapter=spec.is_mock_adapter,
            summary=_safe_redact(f"Executed {tool_name} cleanly for job {context.job_id}."),
        )
        if context.idempotency_key:
            self._idempotency_cache[f"{tool_name}:{context.idempotency_key}"] = (validated_out, audit)

        logger.info(
            "Authorized tool executed: tool=%s job_id=%s status=%s mock_adapter=%s",
            tool_name,
            context.job_id,
            audit.status,
            spec.is_mock_adapter,
        )
        return validated_out, audit


def create_default_tool_registry(
    *,
    document_store: Optional[Mapping[str, dict[str, Any]]] = None,
    property_memory_store: Optional[Any] = None,
    notification_outbox: Optional[list[dict[str, Any]]] = None,
    publication_executor: Optional[Callable[[Any, ToolCallContext], Any]] = None,
) -> AllowlistedToolRegistry:
    """Assemble standard allowlisted tools with explicit adapters (non-destructive)."""
    from tools.document_tools import register_document_tools
    from tools.notification_tools import register_notification_tools
    from tools.property_tools import register_property_tools
    from tools.report_tools import register_report_tools

    registry = AllowlistedToolRegistry()
    register_document_tools(registry, metadata_store=document_store)
    register_property_tools(
        registry,
        memory_store=property_memory_store,
        publication_executor=publication_executor,
    )
    register_notification_tools(registry, outbox=notification_outbox)
    register_report_tools(registry)
    return registry
