"""Authorized document metadata lookup and missing-document request tools."""

from __future__ import annotations

from typing import Any, Mapping, Optional

from pydantic import BaseModel, ConfigDict, Field

from agents.document_verification.completeness_agent import _safe_redact
from tools import AllowlistedToolRegistry, ToolCallContext


class DocumentRetrievalInput(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True, extra="forbid")

    verification_id: str = Field(..., min_length=1, max_length=128)
    document_id: str = Field(..., min_length=1, max_length=128)


class DocumentRetrievalOutput(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True)

    document_id: str
    found: bool
    metadata: dict[str, str | int | float | bool | None] = Field(default_factory=dict)
    raw_bytes_returned: bool = False
    adapter_mode: str = "in_memory_metadata_store"


class MissingDocumentRequestInput(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True, extra="forbid")

    verification_id: str = Field(..., min_length=1, max_length=128)
    missing_requirement_ids: list[str] = Field(default_factory=list, max_length=60)
    unreadable_document_ids: list[str] = Field(default_factory=list, max_length=60)
    reason_summary: str = Field(..., min_length=1, max_length=500)


class MissingDocumentRequestOutput(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True)

    request_id: str
    verification_id: str
    requested_requirement_ids: list[str] = Field(default_factory=list)
    requested_clearer_document_ids: list[str] = Field(default_factory=list)
    safe_message: str
    delivered_externally: bool = False


def register_document_tools(
    registry: AllowlistedToolRegistry,
    *,
    metadata_store: Optional[Mapping[str, dict[str, Any]]] = None,
) -> None:
    store = metadata_store if metadata_store is not None else {}

    def _retrieve_doc(inp: DocumentRetrievalInput, ctx: ToolCallContext) -> DocumentRetrievalOutput:
        rec = store.get(inp.document_id)
        if not rec:
            return DocumentRetrievalOutput(document_id=inp.document_id, found=False)
        safe_meta = {
            k: v
            for k, v in rec.items()
            if not isinstance(v, (bytes, bytearray, dict, list)) and k not in ("file_bytes", "raw_bytes")
        }
        return DocumentRetrievalOutput(
            document_id=inp.document_id,
            found=True,
            metadata=safe_meta,
            raw_bytes_returned=False,
        )

    def _missing_doc_request(
        inp: MissingDocumentRequestInput, ctx: ToolCallContext
    ) -> MissingDocumentRequestOutput:
        return MissingDocumentRequestOutput(
            request_id=f"REQDOC-{inp.verification_id}",
            verification_id=inp.verification_id,
            requested_requirement_ids=list(inp.missing_requirement_ids),
            requested_clearer_document_ids=list(inp.unreadable_document_ids),
            safe_message=_safe_redact(inp.reason_summary),
            delivered_externally=False,
        )

    registry.register_tool(
        name="document_retrieval",
        input_model=DocumentRetrievalInput,
        output_model=DocumentRetrievalOutput,
        allowed_roles=frozenset({"ai_orchestrator", "reviewer", "backend_service"}),
        handler=_retrieve_doc,
        is_mock_adapter=True,
    )
    registry.register_tool(
        name="missing_document_request",
        input_model=MissingDocumentRequestInput,
        output_model=MissingDocumentRequestOutput,
        allowed_roles=frozenset({"ai_orchestrator", "reviewer", "backend_service"}),
        handler=_missing_doc_request,
        is_mock_adapter=True,
    )
