"""Typed shared LangGraph state, submission contracts, transient byte vault, and report schemas."""

from __future__ import annotations

from datetime import date
from threading import RLock
from typing import Annotated, Any, Literal, Optional, TypedDict

from pydantic import BaseModel, ConfigDict, Field, field_validator

from schemas.document_completeness_schema import VerificationScenario
from schemas.document_schema import DocumentClassificationOutput, DocumentType
from schemas.ocr_schema import OCRDocumentOutput, OCRExtractedField, OCRLanguageCode


def _merge_by_doc_id(existing: list[dict[str, Any]], incoming: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Reducer preserving parallel worker updates cleanly without stale duplicate entries."""
    by_id: dict[str, dict[str, Any]] = {}
    order: list[str] = []
    for item in list(existing or []) + list(incoming or []):
        did = str(item.get("document_id") or len(order))
        if did not in by_id:
            order.append(did)
        by_id[did] = item
    return [by_id[k] for k in order]


def _append_dicts(existing: list[dict[str, Any]], incoming: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Append reducer preserving execution sequence across parallel branches."""
    return list(existing or []) + list(incoming or [])


class TransientDocumentVault:
    """Strictly non-persistent process-local store holding raw upload bytes only during OCR/classification.

    Raw `file_bytes` never enter `DocumentVerificationState` or LangGraph checkpoints.
    """

    def __init__(self) -> None:
        self._lock = RLock()
        self._payloads: dict[tuple[str, str], dict[str, bytes]] = {}

    def put(self, *, job_id: str, document_id: str, file_bytes: bytes) -> None:
        with self._lock:
            self._payloads[(job_id, document_id)] = {
                "file_bytes": bytes(file_bytes),
                "header_bytes": bytes(file_bytes[:64]),
            }

    def get_bytes(self, *, job_id: str, document_id: str) -> Optional[bytes]:
        with self._lock:
            entry = self._payloads.get((job_id, document_id))
            return entry["file_bytes"] if entry is not None else None

    def get_header(self, *, job_id: str, document_id: str) -> Optional[bytes]:
        with self._lock:
            entry = self._payloads.get((job_id, document_id))
            return entry["header_bytes"] if entry is not None else None

    def drop_document(self, *, job_id: str, document_id: str) -> None:
        with self._lock:
            self._payloads.pop((job_id, document_id), None)

    def purge_job(self, *, job_id: str) -> None:
        with self._lock:
            keys = [k for k in self._payloads if k[0] == job_id]
            for k in keys:
                self._payloads.pop(k, None)


class WorkflowSubmissionDocument(BaseModel):
    """Caller input representing one document entering the multi-agent workflow."""

    model_config = ConfigDict(str_strip_whitespace=True, extra="forbid")

    document_id: str = Field(..., min_length=1, max_length=128)
    original_filename: str = Field(default="document.pdf", min_length=1, max_length=255)
    file_extension: str = Field(default=".pdf", min_length=2, max_length=20)
    mime_type: str = Field(default="application/pdf", min_length=3, max_length=192)
    file_size_bytes: int = Field(default=0, ge=0)
    file_bytes: Optional[bytes] = None
    requested_languages: list[OCRLanguageCode] = Field(default_factory=lambda: ["eng"])
    document_type_hint: Optional[DocumentType] = None
    extracted_text: Optional[str] = None
    pre_supplied_ocr: Optional[OCRDocumentOutput] = None
    pre_supplied_classification: Optional[DocumentClassificationOutput] = None
    extracted_fields: list[OCRExtractedField] = Field(default_factory=list)
    owner_role: Optional[Literal["owner", "buyer", "seller", "borrower", "developer", "tenant", "other"]] = None


class HumanReviewDecisionInput(BaseModel):
    """Validated human reviewer decision submitted when resuming an interrupted job."""

    model_config = ConfigDict(str_strip_whitespace=True, extra="forbid")

    action: Literal[
        "approve",
        "reject",
        "request_more_documents",
        "request_manual_verification",
        "dismiss_finding",
        "resubmit_documents",
    ]
    reviewer_id: str = Field(..., min_length=1, max_length=128)
    decision_notes: str = Field(default="", max_length=1000)
    finding_ids: list[str] = Field(default_factory=list, max_length=100)
    updated_property_context: Optional[dict[str, Any]] = None
    updated_publication_prerequisites: Optional[dict[str, Any]] = None
    updated_documents: Optional[list[dict[str, Any]]] = None


class FinalVerificationReport(BaseModel):
    """Consolidated Pydantic-validated output report generated at END of workflow."""

    model_config = ConfigDict(str_strip_whitespace=True)

    report_id: str
    verification_id: str
    job_id: str
    thread_id: str
    verification_scenario: str
    evaluation_date: str
    uploaded_document_count: int = Field(..., ge=0)
    classification_results: list[dict[str, Any]] = Field(default_factory=list)
    ocr_extraction_statuses: dict[str, str] = Field(default_factory=dict)
    completeness_findings: Optional[dict[str, Any]] = None
    missing_documents: list[str] = Field(default_factory=list)
    cross_verification_findings: Optional[dict[str, Any]] = None
    risk_score: float = Field(default=0.0, ge=0.0, le=100.0)
    risk_level: str = "undetermined"
    evidence_coverage: float = Field(default=0.0, ge=0.0, le=1.0)
    recommendations: list[dict[str, Any]] = Field(default_factory=list)
    decision_outcome: Optional[dict[str, Any]] = None
    tool_execution_results: list[dict[str, Any]] = Field(default_factory=list)
    human_review_status: str = "not_required"
    reviewer_decisions: list[dict[str, Any]] = Field(default_factory=list)
    publication_decision: str = "not_evaluated"
    publication_status: str = "unpublished"
    is_published: bool = False
    publication_evidence: Optional[dict[str, Any]] = None
    risk_summary: Optional[dict[str, Any]] = None
    errors: list[dict[str, Any]] = Field(default_factory=list)
    warnings: list[dict[str, Any]] = Field(default_factory=list)
    started_at: str
    completed_at: str
    authenticity_verified: Literal[False] = False
    legal_ownership_verified: Literal[False] = False
    government_verified: Literal[False] = False
    fraud_declared: Literal[False] = False


class WorkflowRunResult(BaseModel):
    """Public return structure from run_document_verification_workflow / resume."""

    model_config = ConfigDict(str_strip_whitespace=True)

    verification_id: str
    job_id: str
    thread_id: str
    workflow_status: str
    current_stage: str
    interrupted_for_human_review: bool = False
    interrupt_payload: Optional[dict[str, Any]] = None
    selected_action: Optional[str] = None
    decision_result: Optional[dict[str, Any]] = None
    publication_decision: str = "not_evaluated"
    publication_status: str = "unpublished"
    is_published: bool = False
    publication_evidence: Optional[dict[str, Any]] = None
    risk_summary: Optional[dict[str, Any]] = None
    final_report: Optional[FinalVerificationReport] = None
    errors: list[dict[str, Any]] = Field(default_factory=list)
    warnings: list[dict[str, Any]] = Field(default_factory=list)


class DocumentVerificationState(TypedDict, total=False):
    """Shared checkpoint-safe typed LangGraph state (zero raw document bytes)."""

    verification_id: str
    job_id: str
    thread_id: str
    verification_scenario: VerificationScenario
    evaluation_date: str
    property_reference: Optional[str]
    property_context: dict[str, Any]
    property_publication_prerequisites: Optional[dict[str, Any]]
    document_metadata: list[dict[str, Any]]
    classification_results: Annotated[list[dict[str, Any]], _merge_by_doc_id]
    ocr_results: Annotated[list[dict[str, Any]], _merge_by_doc_id]
    completeness_result: Optional[dict[str, Any]]
    cross_verification_result: Optional[dict[str, Any]]
    risk_assessment_result: Optional[dict[str, Any]]
    property_memory: Optional[dict[str, Any]]
    decision_result: Optional[dict[str, Any]]
    selected_action: Optional[str]
    publication_decision: Optional[str]
    publication_status: Optional[str]
    publication_evidence: Optional[dict[str, Any]]
    risk_summary: Optional[dict[str, Any]]
    resubmit_requested: Optional[bool]
    action_results: Annotated[list[dict[str, Any]], _append_dicts]
    human_review_items: list[dict[str, Any]]
    reviewer_decisions: Annotated[list[dict[str, Any]], _append_dicts]
    current_stage: str
    workflow_status: str
    retry_counts: dict[str, int]
    transient_ocr_failed_ids: list[str]
    errors: Annotated[list[dict[str, Any]], _append_dicts]
    warnings: Annotated[list[dict[str, Any]], _append_dicts]
    final_report: Optional[dict[str, Any]]
    started_at: str
    completed_at: Optional[str]
    configuration_version: str
