"""LangGraph node implementations orchestrating Agents 1–5, Decision, Tools, Memory & HIL."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date, datetime, timezone
import re
import time
from typing import Any, Mapping, Optional, Sequence

from langchain_core.runnables import RunnableConfig
from langgraph.types import interrupt
from pydantic import ValidationError

from agents.decision_engine import (
    DecisionEngineInput,
    DecisionPolicyConfig,
    evaluate_decision,
)
from agents.document_verification.classification_agent import (
    classify_document,
    detect_prompt_injection,
)
from agents.document_verification.completeness_agent import (
    _safe_redact,
    evaluate_document_completeness,
)
from agents.document_verification.cross_verification_agent import (
    evaluate_document_cross_verification,
)
from agents.document_verification.ocr_agent import (
    extract_structured_fields_deterministic,
    run_ocr_and_extract,
)
from agents.document_verification.risk_assessment_agent import (
    evaluate_risk_assessment,
)
from memory import (
    InMemoryPropertyMemoryStore,
    MemoryAccessContext,
    PropertyMemoryStorageProtocol,
    ReviewerMemoryDecision,
    record_verification_outcome_to_memory,
    retrieve_property_memory,
)
from monitoring import WorkflowExecutionTracker
from schemas.document_completeness_schema import (
    DateFormatPreference,
    DocumentCompletenessInput,
    DocumentCompletenessOutput,
    DocumentRequirement,
    PropertyVerificationContext,
    SubmittedDocumentInput,
)
from schemas.document_cross_verification_schema import (
    CrossVerificationConfiguration,
    CrossVerificationDocumentInput,
    DocumentCrossVerificationInput,
    DocumentCrossVerificationOutput,
)
from schemas.document_schema import (
    DocumentClassificationInput,
    DocumentClassificationOutput,
    OCRMetadata,
)
from schemas.ocr_schema import (
    OCRDocumentInput,
    OCRDocumentMetadata,
    OCRDocumentOutput,
    OCRExtractedField,
    OCRPageResult,
    OCRQualityAssessment,
    OCRSecurityAssessment,
)
from schemas.risk_assessment_schema import (
    RiskAssessmentConfiguration,
    RiskAssessmentInput,
    RiskAssessmentOutput,
)
from tools import AllowlistedToolRegistry, ToolCallContext, create_default_tool_registry
from workflows.document_verification.error_handler import (
    HumanReviewValidationError,
    RetryPolicyConfig,
    execute_with_bounded_retry,
    is_permanent_failure,
    make_safe_error_record,
)
from workflows.document_verification.publication_decision import evaluate_publication_decision
from workflows.document_verification.report_builder import build_final_verification_report
from workflows.document_verification.state import (
    DocumentVerificationState,
    HumanReviewDecisionInput,
    TransientDocumentVault,
    WorkflowSubmissionDocument,
)

_SAFE_ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_\-:.]{0,127}$")
_CONTROL_CHAR_RE = re.compile(r"[\x00-\x1f\x7f]")


@dataclass
class WorkflowRuntimeServices:
    """Non-serialized runtime dependencies injected via RunnableConfig['configurable']['services']."""

    ocr_backend: Optional[Any] = None
    ocr_retry_backend_override: Optional[Any] = None
    classification_llm: Optional[Any] = None
    ocr_llm: Optional[Any] = None
    completeness_llm: Optional[Any] = None
    cross_verification_llm: Optional[Any] = None
    risk_llm: Optional[Any] = None
    decision_llm: Optional[Any] = None
    vault: TransientDocumentVault = field(default_factory=TransientDocumentVault)
    memory_store: PropertyMemoryStorageProtocol = field(default_factory=InMemoryPropertyMemoryStore)
    tool_registry: Optional[AllowlistedToolRegistry] = None
    publication_executor: Optional[Any] = None
    actor_user_id: Optional[int] = None
    tracker: WorkflowExecutionTracker = field(default_factory=WorkflowExecutionTracker)
    notification_outbox: list[dict[str, Any]] = field(default_factory=list)
    decision_policy: DecisionPolicyConfig = field(default_factory=DecisionPolicyConfig)
    retry_policy: RetryPolicyConfig = field(default_factory=RetryPolicyConfig)
    requirement_configuration: Optional[list[DocumentRequirement]] = None
    cross_verification_config: Optional[CrossVerificationConfiguration] = None
    risk_configuration: Optional[RiskAssessmentConfiguration] = None
    date_format_preference: DateFormatPreference = "strict_unambiguous"
    enable_llm_assistance: bool = False
    actor_role: str = "ai_orchestrator"
    pre_supplied_ocr_by_id: dict[str, OCRDocumentOutput] = field(default_factory=dict)
    pre_supplied_clf_by_id: dict[str, DocumentClassificationOutput] = field(default_factory=dict)
    pre_supplied_fields_by_id: dict[str, list[OCRExtractedField]] = field(default_factory=dict)


def _get_services(config: Optional[RunnableConfig]) -> WorkflowRuntimeServices:
    if config and isinstance(config, Mapping):
        cfg = config.get("configurable") or {}
        svc = cfg.get("services")
        if isinstance(svc, WorkflowRuntimeServices):
            return svc
    return WorkflowRuntimeServices()


def _record_span(
    svc: WorkflowRuntimeServices,
    job_id: str,
    node_name: str,
    start_perf: float,
    status: str = "success",
    detail: Optional[str] = None,
) -> None:
    svc.tracker.record_node_span(
        job_id=job_id,
        node_name=node_name,
        status=status,
        duration_ms=(time.perf_counter() - start_perf) * 1000.0,
        detail=detail,
    )


def initialize_workflow(
    state: DocumentVerificationState,
    config: RunnableConfig,
) -> dict[str, Any]:
    t0 = time.perf_counter()
    svc = _get_services(config)
    verif_id = state.get("verification_id", "UNKNOWN")
    job_id = state.get("job_id", "UNKNOWN")
    svc.tracker.start_job(job_id=job_id, verification_id=verif_id)
    _record_span(svc, job_id, "initialize_workflow", t0)
    return {
        "current_stage": "initialize_workflow",
        "workflow_status": "running",
        "retry_counts": state.get("retry_counts") or {"ocr": 0},
    }


def validate_inputs(
    state: DocumentVerificationState,
    config: RunnableConfig,
) -> dict[str, Any]:
    t0 = time.perf_counter()
    svc = _get_services(config)
    job_id = state.get("job_id", "UNKNOWN")
    errs: list[dict[str, Any]] = []
    warns: list[dict[str, Any]] = []

    verif_id = str(state.get("verification_id") or "")
    if not verif_id or _CONTROL_CHAR_RE.search(verif_id) or not _SAFE_ID_RE.match(verif_id):
        errs.append(
            make_safe_error_record(
                stage="validate_inputs",
                code="INVALID_VERIFICATION_ID",
                message="Invalid verification_id formatting.",
            )
        )

    eval_date_str = str(state.get("evaluation_date") or "")
    try:
        date.fromisoformat(eval_date_str)
    except ValueError:
        errs.append(
            make_safe_error_record(
                stage="validate_inputs",
                code="INVALID_EVALUATION_DATE",
                message="Missing or invalid evaluation_date (expected ISO YYYY-MM-DD).",
            )
        )

    docs_meta = state.get("document_metadata") or []
    if len(docs_meta) > 100:
        errs.append(
            make_safe_error_record(
                stage="validate_inputs",
                code="RESOURCE_LIMIT_EXCEEDED",
                message="Submitted document count exceeds maximum limit of 100.",
            )
        )

    for dm in docs_meta:
        did = str(dm.get("document_id") or "")
        fn = str(dm.get("original_filename") or "")
        if not did or not _SAFE_ID_RE.match(did):
            errs.append(
                make_safe_error_record(
                    stage="validate_inputs",
                    code="INVALID_DOCUMENT_ID",
                    message="Malformed document_id detected.",
                    document_id=did or None,
                )
            )
        if "/" in fn or "\\" in fn or ".." in fn or _CONTROL_CHAR_RE.search(fn):
            errs.append(
                make_safe_error_record(
                    stage="validate_inputs",
                    code="UNSAFE_FILENAME",
                    message="Unsafe filename with traversal/control characters rejected.",
                    document_id=did or None,
                )
            )

    status = "failed" if errs else "running"
    _record_span(svc, job_id, "validate_inputs", t0, status="failed" if errs else "success")
    return {
        "current_stage": "validate_inputs",
        "workflow_status": status,
        "errors": errs,
        "warnings": warns,
    }


def retrieve_property_memory_node(
    state: DocumentVerificationState,
    config: RunnableConfig,
) -> dict[str, Any]:
    t0 = time.perf_counter()
    svc = _get_services(config)
    job_id = state.get("job_id", "UNKNOWN")
    prop_ref = state.get("property_reference")
    mem_dict: Optional[dict[str, Any]] = None
    warns: list[dict[str, Any]] = []

    if prop_ref:
        eval_dt = date.fromisoformat(str(state["evaluation_date"]))
        ctx = MemoryAccessContext(
            actor_id=job_id,
            actor_role=svc.actor_role,
            allowed_property_reference=prop_ref,
        )
        hist = retrieve_property_memory(
            store=svc.memory_store,
            property_reference=prop_ref,
            access_context=ctx,
            evaluation_date=eval_dt,
        )
        mem_dict = hist.model_dump(mode="json")
        if hist.has_stale_history:
            warns.append(
                {
                    "stage": "retrieve_property_memory",
                    "code": "STALE_PROPERTY_HISTORY",
                    "message": "Historical property records exceed freshness window; fresh document verification required.",
                }
            )

    _record_span(svc, job_id, "retrieve_property_memory", t0)
    return {
        "current_stage": "retrieve_property_memory",
        "property_memory": mem_dict,
        "warnings": warns,
    }


def _process_single_doc_impl(
    *,
    doc_meta: Mapping[str, Any],
    job_id: str,
    verification_id: str,
    prop_ctx: Mapping[str, Any],
    svc: WorkflowRuntimeServices,
    backend_override: Optional[Any] = None,
) -> tuple[Optional[dict[str, Any]], Optional[dict[str, Any]], list[dict[str, Any]], list[dict[str, Any]]]:
    """Run Agent 2 (OCR) then Agent 1 (Classification) on one document without persisting raw bytes."""
    did = str(doc_meta["document_id"])
    filename = str(doc_meta.get("original_filename", f"{did}.pdf"))
    ext = str(doc_meta.get("file_extension", ".pdf"))
    mime = str(doc_meta.get("mime_type", "application/pdf"))
    langs = list(doc_meta.get("requested_languages") or ["eng"])
    doc_hint = doc_meta.get("document_type_hint")
    declared_jurisdiction = prop_ctx.get("declared_jurisdiction") or "Dubai, UAE"

    errs: list[dict[str, Any]] = []
    warns: list[dict[str, Any]] = []

    raw_bytes = svc.vault.get_bytes(job_id=job_id, document_id=did)
    header_bytes = svc.vault.get_header(job_id=job_id, document_id=did)
    text_override = doc_meta.get("extracted_text")

    # Stage A: Agent 2 OCR
    ocr_obj: Optional[OCRDocumentOutput] = svc.pre_supplied_ocr_by_id.get(did)
    if ocr_obj is None:
        if raw_bytes is not None:
            ocr_in = OCRDocumentInput(
                document_id=did,
                original_filename=filename,
                file_extension=ext,
                mime_type=mime,
                file_size_bytes=len(raw_bytes),
                file_bytes=raw_bytes,
                requested_languages=langs,
                document_type_hint=doc_hint,
            )
            ocr_obj = run_ocr_and_extract(
                ocr_in,
                ocr_backend=backend_override or svc.ocr_backend,
                llm=svc.ocr_llm,
            )
            # Clear raw bytes only when OCR succeeded cleanly without failed pages so bounded
            # OCR retry can still access them; final_report_node always purges leftover job bytes.
            if ocr_obj.processing_status != "failed" and not ocr_obj.quality_assessment.failed_pages:
                svc.vault.drop_document(job_id=job_id, document_id=did)
        elif isinstance(text_override, str):
            pr = OCRPageResult(
                page_number=1,
                extracted_text=text_override,
                extraction_method="native_pdf_text",
                confidence_score=0.95 if text_override.strip() else 0.0,
                detected_language="eng",
                page_quality="readable" if text_override.strip() else "blank",
            )
            ext_fields = list(svc.pre_supplied_fields_by_id.get(did) or [])
            if not ext_fields and text_override.strip():
                ext_fields = extract_structured_fields_deterministic([pr])
            ocr_obj = OCRDocumentOutput(
                document_id=did,
                processing_status="success" if text_override.strip() else "unreadable",
                detected_format="pdf",
                total_pages=1,
                processed_pages=1 if text_override.strip() else 0,
                page_results=[pr],
                extracted_fields=ext_fields,
                combined_text=text_override,
                document_metadata=OCRDocumentMetadata(
                    original_filename=filename,
                    file_extension=ext,
                    mime_type=mime,
                    file_size_bytes=len(text_override.encode("utf-8")),
                    detected_format="pdf",
                ),
                quality_assessment=OCRQualityAssessment(
                    overall_quality="readable" if text_override.strip() else "unreadable",
                    average_confidence=0.95 if text_override.strip() else 0.0,
                ),
                security_assessment=OCRSecurityAssessment(
                    magic_bytes_verified=True,
                    prompt_injection_detected=detect_prompt_injection(text_override),
                ),
                requires_human_review=detect_prompt_injection(text_override),
                processing_summary="Text-only OCR wrapper generated safely without raw bytes.",
            )

    # Stage B: Agent 1 Classification
    clf_obj: Optional[DocumentClassificationOutput] = svc.pre_supplied_clf_by_id.get(did)
    if clf_obj is None and ocr_obj is not None and ocr_obj.classification_result is not None:
        clf_obj = ocr_obj.classification_result
    if clf_obj is None and ocr_obj is not None:
        ocr_meta = OCRMetadata(
            is_scanned=ocr_obj.document_metadata.is_scanned,
            ocr_engine=ocr_obj.document_metadata.ocr_engine,
            ocr_confidence=ocr_obj.quality_assessment.average_confidence,
            page_count=max(1, ocr_obj.total_pages),
            language="+".join(ocr_obj.document_metadata.requested_languages) or None,
        )
        clf_in = DocumentClassificationInput(
            document_id=did,
            original_filename=filename,
            file_extension=ext,
            mime_type=mime,
            file_size_bytes=ocr_obj.document_metadata.file_size_bytes or 1,
            extracted_text=ocr_obj.combined_text,
            header_bytes=header_bytes,
            ocr_metadata=ocr_meta,
            declared_jurisdiction=declared_jurisdiction,
        )
        clf_obj = classify_document(clf_in, llm=svc.classification_llm)

    if ocr_obj is not None and clf_obj is not None and ocr_obj.classification_result is None:
        ocr_obj = ocr_obj.model_copy(update={"classification_result": clf_obj})

    return (
        ocr_obj.model_dump(mode="json") if ocr_obj is not None else None,
        clf_obj.model_dump(mode="json") if clf_obj is not None else None,
        errs,
        warns,
    )


def process_single_document(
    worker_input: dict[str, Any],
    config: RunnableConfig,
) -> dict[str, Any]:
    """Parallel map worker invoked via LangGraph Send for each submitted document."""
    t0 = time.perf_counter()
    svc = _get_services(config)
    doc_meta = worker_input["doc_meta"]
    did = str(doc_meta["document_id"])
    job_id = str(worker_input["job_id"])
    verif_id = str(worker_input["verification_id"])
    prop_ctx = worker_input.get("property_context") or {}

    try:
        ocr_dict, clf_dict, errs, warns = _process_single_doc_impl(
            doc_meta=doc_meta,
            job_id=job_id,
            verification_id=verif_id,
            prop_ctx=prop_ctx,
            svc=svc,
        )
        _record_span(svc, job_id, f"process_single_document:{did}", t0)
        out: dict[str, Any] = {"errors": errs, "warnings": warns}
        if ocr_dict is not None:
            out["ocr_results"] = [ocr_dict]
        if clf_dict is not None:
            out["classification_results"] = [clf_dict]
        return out
    except Exception as exc:
        # Capture per-document failure cleanly without crashing parallel sibling workers!
        _record_span(svc, job_id, f"process_single_document:{did}", t0, status="failed", detail=type(exc).__name__)
        fallback_ocr = OCRDocumentOutput(
            document_id=did,
            processing_status="failed",
            detected_format="unknown",
            total_pages=1,
            processed_pages=0,
            page_results=[],
            extracted_fields=[],
            combined_text="",
            document_metadata=OCRDocumentMetadata(
                original_filename=str(doc_meta.get("original_filename", f"{did}.pdf")),
                file_extension=str(doc_meta.get("file_extension", ".pdf")),
                mime_type=str(doc_meta.get("mime_type", "application/pdf")),
                file_size_bytes=int(doc_meta.get("file_size_bytes", 0)),
                detected_format="unknown",
            ),
            quality_assessment=OCRQualityAssessment(
                overall_quality="unreadable",
                average_confidence=0.0,
                failed_pages=[1],
            ),
            security_assessment=OCRSecurityAssessment(),
            errors=[f"{type(exc).__name__}: {_safe_redact(str(exc))[:200]}"],
            requires_human_review=True,
            processing_summary=f"Document '{did}' OCR failed cleanly ({type(exc).__name__}).",
        )
        return {
            "ocr_results": [fallback_ocr.model_dump(mode="json")],
            "errors": [
                make_safe_error_record(
                    stage="process_single_document",
                    code=type(exc).__name__,
                    message=str(exc),
                    document_id=did,
                    recoverable=not is_permanent_failure(exc),
                )
            ],
        }


def aggregate_results(
    state: DocumentVerificationState,
    config: RunnableConfig,
) -> dict[str, Any]:
    t0 = time.perf_counter()
    svc = _get_services(config)
    job_id = state.get("job_id", "UNKNOWN")

    ocr_dicts = state.get("ocr_results") or []
    clf_dicts = state.get("classification_results") or []

    permanent_err_docs = {
        str(e["document_id"])
        for e in (state.get("errors") or [])
        if e.get("document_id") and not e.get("recoverable")
    }
    failed_ocr_docs = [
        str(o["document_id"])
        for o in ocr_dicts
        if (
            o.get("processing_status") == "failed"
            or bool((o.get("quality_assessment") or {}).get("failed_pages"))
        )
        and str(o["document_id"]) not in permanent_err_docs
    ]

    ocr_confs = [
        float((o.get("quality_assessment") or {}).get("average_confidence", 0.0))
        for o in ocr_dicts
    ]
    clf_confs = [float(c.get("confidence_score", 0.0)) for c in clf_dicts]
    svc.tracker.record_job_signals(
        job_id=job_id,
        retry_counts=state.get("retry_counts") or {"ocr": 0},
        ocr_confidences=ocr_confs,
        classification_confidences=clf_confs,
    )
    _record_span(svc, job_id, "aggregate_results", t0)
    return {
        "current_stage": "aggregate_results",
        "transient_ocr_failed_ids": sorted(set(failed_ocr_docs)),
    }


def run_completeness_node(
    state: DocumentVerificationState,
    config: RunnableConfig,
) -> dict[str, Any]:
    t0 = time.perf_counter()
    svc = _get_services(config)
    job_id = state.get("job_id", "UNKNOWN")

    ocr_by_id = {
        str(o["document_id"]): OCRDocumentOutput.model_validate(o)
        for o in (state.get("ocr_results") or [])
    }
    clf_by_id = {
        str(c["document_id"]): DocumentClassificationOutput.model_validate(c)
        for c in (state.get("classification_results") or [])
    }

    submitted: list[SubmittedDocumentInput] = []
    for dm in state.get("document_metadata") or []:
        did = str(dm["document_id"])
        ocr_obj = ocr_by_id.get(did)
        clf_obj = clf_by_id.get(did) or (ocr_obj.classification_result if ocr_obj else None)
        src = "ocr_pipeline" if ocr_obj else ("ai_engine_trusted" if clf_obj else "client_untrusted")
        submitted.append(
            SubmittedDocumentInput(
                document_id=did,
                original_filename=dm.get("original_filename"),
                ocr_result=ocr_obj,
                classification_result=clf_obj,
                classification_source=src,  # type: ignore[arg-type]
                extracted_fields=list(svc.pre_supplied_fields_by_id.get(did) or []),
            )
        )

    comp_out: DocumentCompletenessOutput = evaluate_document_completeness(
        DocumentCompletenessInput(
            verification_id=str(state["verification_id"]),
            verification_scenario=state["verification_scenario"],
            evaluation_date=date.fromisoformat(str(state["evaluation_date"])),
            date_format_preference=svc.date_format_preference,
            property_context=PropertyVerificationContext.model_validate(state.get("property_context") or {}),
            requirement_configuration=svc.requirement_configuration,
            submitted_documents=submitted,
            enable_llm_assistance=svc.enable_llm_assistance,
            configuration_version=str(state.get("configuration_version") or "2026.1.0"),
        ),
        llm=svc.completeness_llm,
    )
    _record_span(svc, job_id, "run_completeness", t0)
    return {
        "current_stage": "run_completeness",
        "completeness_result": comp_out.model_dump(mode="json"),
    }


def run_cross_verification_node(
    state: DocumentVerificationState,
    config: RunnableConfig,
) -> dict[str, Any]:
    t0 = time.perf_counter()
    svc = _get_services(config)
    job_id = state.get("job_id", "UNKNOWN")

    ocr_by_id = {
        str(o["document_id"]): OCRDocumentOutput.model_validate(o)
        for o in (state.get("ocr_results") or [])
    }
    clf_by_id = {
        str(c["document_id"]): DocumentClassificationOutput.model_validate(c)
        for c in (state.get("classification_results") or [])
    }
    comp_raw = state.get("completeness_result")
    comp_obj = DocumentCompletenessOutput.model_validate(comp_raw) if comp_raw else None

    cv_docs: list[CrossVerificationDocumentInput] = []
    for dm in state.get("document_metadata") or []:
        did = str(dm["document_id"])
        ocr_obj = ocr_by_id.get(did)
        clf_obj = clf_by_id.get(did) or (ocr_obj.classification_result if ocr_obj else None)
        trust = "ocr_pipeline" if ocr_obj else ("ai_engine_trusted" if clf_obj else "client_untrusted")
        cv_docs.append(
            CrossVerificationDocumentInput(
                document_id=did,
                original_filename=dm.get("original_filename"),
                ocr_result=ocr_obj,
                classification_result=clf_obj,
                extracted_fields=list(svc.pre_supplied_fields_by_id.get(did) or []),
                trusted_source_designation=trust,  # type: ignore[arg-type]
                owner_role=dm.get("owner_role"),
            )
        )

    cv_cfg = svc.cross_verification_config or CrossVerificationConfiguration(
        date_format_preference=svc.date_format_preference
    )
    cv_out: DocumentCrossVerificationOutput = evaluate_document_cross_verification(
        DocumentCrossVerificationInput(
            verification_id=str(state["verification_id"]),
            verification_scenario=state["verification_scenario"],
            evaluation_date=date.fromisoformat(str(state["evaluation_date"])),
            property_context=PropertyVerificationContext.model_validate(state.get("property_context") or {}),
            completeness_result=comp_obj,
            comparison_configuration=cv_cfg,
            submitted_documents=cv_docs,
            enable_llm_assistance=svc.enable_llm_assistance,
        ),
        llm=svc.cross_verification_llm,
    )
    _record_span(svc, job_id, "run_cross_verification", t0)
    return {
        "current_stage": "run_cross_verification",
        "cross_verification_result": cv_out.model_dump(mode="json"),
    }


def run_risk_assessment_node(
    state: DocumentVerificationState,
    config: RunnableConfig,
) -> dict[str, Any]:
    t0 = time.perf_counter()
    svc = _get_services(config)
    job_id = state.get("job_id", "UNKNOWN")

    ocr_objs = [OCRDocumentOutput.model_validate(o) for o in (state.get("ocr_results") or [])]
    clf_objs = [DocumentClassificationOutput.model_validate(c) for c in (state.get("classification_results") or [])]
    comp_raw = state.get("completeness_result")
    cv_raw = state.get("cross_verification_result")

    risk_in = RiskAssessmentInput(
        verification_id=str(state["verification_id"]),
        verification_scenario=state["verification_scenario"],
        evaluation_date=date.fromisoformat(str(state["evaluation_date"])),
        classification_results=clf_objs,
        ocr_results=ocr_objs,
        completeness_result=DocumentCompletenessOutput.model_validate(comp_raw) if comp_raw else None,
        cross_verification_result=DocumentCrossVerificationOutput.model_validate(cv_raw) if cv_raw else None,
        property_context=PropertyVerificationContext.model_validate(state.get("property_context") or {}),
        risk_configuration=svc.risk_configuration or RiskAssessmentConfiguration(),
        enable_llm_assistance=svc.enable_llm_assistance,
    )
    risk_out: RiskAssessmentOutput = evaluate_risk_assessment(risk_in, llm=svc.risk_llm)

    svc.tracker.record_job_signals(
        job_id=job_id,
        risk_score=risk_out.overall_risk_score,
        human_review_required=risk_out.human_review_required,
    )
    _record_span(svc, job_id, "run_risk_assessment", t0)
    return {
        "current_stage": "run_risk_assessment",
        "risk_assessment_result": risk_out.model_dump(mode="json"),
        "human_review_items": [item.model_dump(mode="json") for item in risk_out.human_review_items],
    }


def decision_engine_node(
    state: DocumentVerificationState,
    config: RunnableConfig,
) -> dict[str, Any]:
    t0 = time.perf_counter()
    svc = _get_services(config)
    job_id = state.get("job_id", "UNKNOWN")

    ocr_objs = [OCRDocumentOutput.model_validate(o) for o in (state.get("ocr_results") or [])]
    clf_objs = [DocumentClassificationOutput.model_validate(c) for c in (state.get("classification_results") or [])]
    comp_raw = state.get("completeness_result")
    cv_raw = state.get("cross_verification_result")
    risk_raw = state.get("risk_assessment_result")
    retries = dict(state.get("retry_counts") or {})

    fatal_errs = [
        str(e.get("message", "Fatal error"))
        for e in (state.get("errors") or [])
        if e.get("stage") in ("validate_inputs", "initialize_workflow") and not e.get("recoverable")
    ]

    non_recoverable_docs = sorted(
        {
            str(e["document_id"])
            for e in (state.get("errors") or [])
            if e.get("document_id") and not e.get("recoverable")
        }
    )

    dec_out = evaluate_decision(
        DecisionEngineInput(
            verification_id=str(state["verification_id"]),
            verification_scenario=state["verification_scenario"],
            classification_results=clf_objs,
            ocr_results=ocr_objs,
            completeness_result=DocumentCompletenessOutput.model_validate(comp_raw) if comp_raw else None,
            cross_verification_result=DocumentCrossVerificationOutput.model_validate(cv_raw) if cv_raw else None,
            risk_assessment_result=RiskAssessmentOutput.model_validate(risk_raw) if risk_raw else None,
            ocr_retry_count=int(retries.get("ocr", 0)),
            transient_ocr_error_doc_ids=list(state.get("transient_ocr_failed_ids") or []),
            non_recoverable_ocr_doc_ids=non_recoverable_docs,
            fatal_error_messages=fatal_errs,
            policy_config=svc.decision_policy,
            enable_llm_explanation=svc.enable_llm_assistance,
        ),
        llm=svc.decision_llm,
    )

    svc.tracker.record_job_signals(
        job_id=job_id,
        selected_decision_action=dec_out.selected_action,
        human_review_required=dec_out.requires_human_review,
    )
    _record_span(svc, job_id, "decision_engine", t0)
    return {
        "current_stage": "decision_engine",
        "decision_result": dec_out.model_dump(mode="json"),
        "selected_action": dec_out.selected_action,
    }


def retry_ocr_documents_node(
    state: DocumentVerificationState,
    config: RunnableConfig,
) -> dict[str, Any]:
    t0 = time.perf_counter()
    svc = _get_services(config)
    job_id = str(state.get("job_id", "UNKNOWN"))
    verif_id = str(state["verification_id"])
    retry_ids = set(state.get("transient_ocr_failed_ids") or [])
    docs_by_id = {str(d["document_id"]): d for d in (state.get("document_metadata") or [])}
    prop_ctx = state.get("property_context") or {}

    new_ocrs: list[dict[str, Any]] = []
    new_clfs: list[dict[str, Any]] = []
    errs: list[dict[str, Any]] = []
    retries = dict(state.get("retry_counts") or {})
    retries["ocr"] = int(retries.get("ocr", 0)) + 1

    for did in sorted(retry_ids):
        dm = docs_by_id.get(did)
        if dm is None:
            continue
        try:
            (ocr_dict, clf_dict, d_errs, _), _attempts = execute_with_bounded_retry(
                lambda: _process_single_doc_impl(
                    doc_meta=dm,
                    job_id=job_id,
                    verification_id=verif_id,
                    prop_ctx=prop_ctx,
                    svc=svc,
                    backend_override=svc.ocr_retry_backend_override or svc.ocr_backend,
                ),
                policy=svc.retry_policy,
            )
            if ocr_dict is not None:
                new_ocrs.append(ocr_dict)
            if clf_dict is not None:
                new_clfs.append(clf_dict)
            errs.extend(d_errs)
        except Exception as exc:
            errs.append(
                make_safe_error_record(
                    stage="retry_ocr_documents",
                    code=type(exc).__name__,
                    message=str(exc),
                    document_id=did,
                    recoverable=False,
                )
            )

    svc.tracker.record_job_signals(job_id=job_id, retry_counts=retries)
    _record_span(svc, job_id, "retry_ocr_documents", t0)
    return {
        "current_stage": "retry_ocr_documents",
        "retry_counts": retries,
        "transient_ocr_failed_ids": [],
        "ocr_results": new_ocrs,
        "classification_results": new_clfs,
        "errors": errs,
    }


def action_execution_node(
    state: DocumentVerificationState,
    config: RunnableConfig,
) -> dict[str, Any]:
    t0 = time.perf_counter()
    svc = _get_services(config)
    job_id = str(state.get("job_id", "UNKNOWN"))
    verif_id = str(state["verification_id"])
    dec = state.get("decision_result") or {}
    comp = state.get("completeness_result") or {}
    risk = state.get("risk_assessment_result") or {}

    registry = svc.tool_registry
    if registry is None:
        meta_store = {
            str(d["document_id"]): dict(d)
            for d in (state.get("document_metadata") or [])
        }
        registry = create_default_tool_registry(
            document_store=meta_store,
            property_memory_store=svc.memory_store,
            notification_outbox=svc.notification_outbox,
            publication_executor=svc.publication_executor,
        )

    tool_results: list[dict[str, Any]] = []
    tool_errors: list[dict[str, Any]] = []
    tool_failures_delta = 0

    selected_action = str(dec.get("selected_action", "GENERATE_FINAL_REPORT"))
    recommended_tools = list(dec.get("recommended_tools") or [])

    for tool_name in recommended_tools:
        call_ctx = ToolCallContext(
            job_id=job_id,
            actor_role=svc.actor_role,
            idempotency_key=f"{job_id}:{tool_name}:{selected_action}",
        )
        try:
            if tool_name == "missing_document_request":
                payload: dict[str, Any] = {
                    "verification_id": verif_id,
                    "missing_requirement_ids": list(comp.get("missing_requirements") or []),
                    "unreadable_document_ids": list(dec.get("supporting_document_ids") or []),
                    "reason_summary": str(dec.get("safe_explanation", "Missing or unreadable documents.")),
                }
            elif tool_name == "notification_dispatch":
                payload = {
                    "verification_id": verif_id,
                    "recipient_role": "reviewer" if dec.get("requires_human_review") else "property_owner",
                    "notification_type": selected_action,
                    "message_body": str(dec.get("safe_explanation", "Verification update ready.")),
                }
            elif tool_name == "report_generation":
                payload = {
                    "verification_id": verif_id,
                    "job_id": job_id,
                    "selected_action": selected_action,
                    "overall_risk_level": str(risk.get("overall_risk_level", "undetermined")),
                    "overall_risk_score": float(risk.get("overall_risk_score", 0.0)),
                    "summary_text": str(dec.get("safe_explanation", "Report prepared.")),
                }
            else:
                continue

            out_model, audit = registry.execute(tool_name, payload, call_ctx)
            tool_results.append(
                {
                    "tool_name": tool_name,
                    "status": audit.status,
                    "audit": audit.model_dump(mode="json"),
                    "output": out_model.model_dump(mode="json"),
                }
            )
        except Exception as exc:
            tool_failures_delta += 1
            tool_errors.append(
                make_safe_error_record(
                    stage="action_execution",
                    code=type(exc).__name__,
                    message=f"Tool '{tool_name}' failed: {exc}",
                    recoverable=False,
                )
            )
            tool_results.append(
                {
                    "tool_name": tool_name,
                    "status": "failed",
                    "error_code": type(exc).__name__,
                }
            )

    if tool_failures_delta:
        svc.tracker.record_job_signals(job_id=job_id, tool_failures_delta=tool_failures_delta)
    _record_span(svc, job_id, "action_execution", t0)
    return {
        "current_stage": "action_execution",
        "action_results": tool_results,
        "errors": tool_errors,
    }


def human_review_node(
    state: DocumentVerificationState,
    config: RunnableConfig,
) -> dict[str, Any]:
    """Pause LangGraph execution via interrupt() and record validated reviewer decisions on resume."""
    t0 = time.perf_counter()
    svc = _get_services(config)
    job_id = str(state.get("job_id", "UNKNOWN"))
    svc.tracker.finish_job(job_id=job_id, status="paused_for_review")
    _record_span(svc, job_id, "human_review", t0, status="interrupted")

    dec = state.get("decision_result") or {}
    pre_pub_eval = evaluate_publication_decision(state)
    payload = {
        "verification_id": state.get("verification_id"),
        "job_id": job_id,
        "selected_action": state.get("selected_action"),
        "reason": dec.get("safe_explanation"),
        "human_review_items": state.get("human_review_items") or [],
        "publication_decision": pre_pub_eval.publication_decision,
        "risk_summary": pre_pub_eval.risk_summary,
    }
    reviewer_raw = interrupt(payload)

    try:
        validated_rev = HumanReviewDecisionInput.model_validate(reviewer_raw)
    except ValidationError as exc:
        raise HumanReviewValidationError(
            "Invalid human reviewer decision payload supplied during workflow resume."
        ) from exc

    rev_ts = datetime.now(timezone.utc).isoformat()
    rev_record = {
        "review_id": f"HRDEC-{len(state.get('reviewer_decisions') or []) + 1:03d}",
        "action": validated_rev.action,
        "reviewer_id": validated_rev.reviewer_id,
        "decision_notes": _safe_redact(validated_rev.decision_notes),
        "finding_ids": list(validated_rev.finding_ids),
        "decided_at": rev_ts,
        "provenance": "human_reviewer",
    }

    # Update copy of human_review_items cleanly according to human decision
    status_map = {
        "approve": "approved_by_reviewer",
        "reject": "rejected_by_reviewer",
        "request_more_documents": "needs_more_information",
        "request_manual_verification": "in_review",
        "dismiss_finding": "resolved",
        "resubmit_documents": "in_review",
    }
    updated_items: list[dict[str, Any]] = []
    target_findings = set(validated_rev.finding_ids)
    for item in state.get("human_review_items") or []:
        cloned = dict(item)
        if not target_findings or cloned.get("finding_id") in target_findings:
            cloned["review_status"] = status_map[validated_rev.action]
        updated_items.append(cloned)

    updates: dict[str, Any] = {
        "current_stage": "human_review",
        "workflow_status": "running",
        "human_review_items": updated_items,
        "reviewer_decisions": [rev_record],
        "resubmit_requested": False,
    }

    if validated_rev.updated_property_context:
        merged_ctx = dict(state.get("property_context") or {})
        merged_ctx.update(validated_rev.updated_property_context)
        updates["property_context"] = merged_ctx

    if validated_rev.updated_publication_prerequisites is not None:
        updates["property_publication_prerequisites"] = dict(validated_rev.updated_publication_prerequisites)

    if validated_rev.updated_documents:
        by_id: dict[str, dict[str, Any]] = {
            str(d["document_id"]): dict(d)
            for d in (state.get("document_metadata") or [])
        }
        order: list[str] = list(by_id.keys())
        for raw_doc in validated_rev.updated_documents:
            doc = WorkflowSubmissionDocument.model_validate(raw_doc)
            if doc.file_bytes is not None:
                svc.vault.put(
                    job_id=job_id,
                    document_id=doc.document_id,
                    file_bytes=doc.file_bytes,
                )
            if doc.pre_supplied_ocr is not None:
                svc.pre_supplied_ocr_by_id[doc.document_id] = doc.pre_supplied_ocr
            if doc.pre_supplied_classification is not None:
                svc.pre_supplied_clf_by_id[doc.document_id] = doc.pre_supplied_classification
            if doc.extracted_fields:
                svc.pre_supplied_fields_by_id[doc.document_id] = list(doc.extracted_fields)

            if doc.document_id not in by_id:
                order.append(doc.document_id)
            by_id[doc.document_id] = {
                "document_id": doc.document_id,
                "original_filename": doc.original_filename,
                "file_extension": doc.file_extension,
                "mime_type": doc.mime_type,
                "file_size_bytes": len(doc.file_bytes) if doc.file_bytes is not None else doc.file_size_bytes,
                "requested_languages": list(doc.requested_languages),
                "document_type_hint": doc.document_type_hint,
                "extracted_text": doc.extracted_text,
                "owner_role": doc.owner_role,
            }
        updates["document_metadata"] = [by_id[k] for k in order]
        updates["resubmit_requested"] = True

    return updates


def _resolve_numeric_property_id(state: Mapping[str, Any]) -> Optional[int]:
    prereqs = state.get("property_publication_prerequisites")
    if isinstance(prereqs, Mapping) and prereqs.get("property_id") is not None:
        try:
            pid = int(prereqs["property_id"])
            if pid >= 1:
                return pid
        except (TypeError, ValueError):
            pass
    ctx = state.get("property_context")
    if isinstance(ctx, Mapping) and ctx.get("property_id") is not None:
        try:
            pid = int(ctx["property_id"])
            if pid >= 1:
                return pid
        except (TypeError, ValueError):
            pass
    prop_ref = state.get("property_reference")
    if isinstance(prop_ref, str) and prop_ref.isdigit():
        pid = int(prop_ref)
        if pid >= 1:
            return pid
    return None


def evaluate_publication_decision_node(
    state: DocumentVerificationState,
    config: RunnableConfig,
) -> dict[str, Any]:
    """Final decision checkpoint node evaluating Agents 1–5 + prerequisites."""
    t0 = time.perf_counter()
    svc = _get_services(config)
    job_id = str(state.get("job_id", "UNKNOWN"))
    pub_eval = evaluate_publication_decision(state)
    _record_span(svc, job_id, "evaluate_publication_decision", t0)
    return {
        "current_stage": "evaluate_publication_decision",
        "resubmit_requested": False,
        "publication_decision": pub_eval.publication_decision,
        "publication_status": pub_eval.current_publication_status,
        "publication_evidence": pub_eval.publication_evidence,
        "risk_summary": pub_eval.risk_summary,
    }


def auto_publish_property_node(
    state: DocumentVerificationState,
    config: RunnableConfig,
) -> dict[str, Any]:
    """Branch A: Authorized idempotent property publication & DB verification."""
    t0 = time.perf_counter()
    svc = _get_services(config)
    job_id = str(state.get("job_id", "UNKNOWN"))
    verif_id = str(state.get("verification_id", "UNKNOWN"))

    # Defense in depth: re-verify eligibility before calling publication action
    pub_eval = evaluate_publication_decision(state)
    if not pub_eval.eligible_for_auto_publish or pub_eval.publication_decision != "auto_publish":
        _record_span(svc, job_id, "auto_publish_property", t0, status="blocked")
        return {
            "current_stage": "auto_publish_property",
            "publication_decision": pub_eval.publication_decision,
            "publication_status": pub_eval.current_publication_status,
            "publication_evidence": pub_eval.publication_evidence,
            "risk_summary": pub_eval.risk_summary,
        }

    prop_id = _resolve_numeric_property_id(state)
    evidence = dict(state.get("publication_evidence") or pub_eval.publication_evidence)
    risk_summary = dict(state.get("risk_summary") or pub_eval.risk_summary)

    if prop_id is None:
        evidence["verified_db_state"] = False
        evidence["publication_note"] = "Auto-publish eligible, but numeric property_id was not supplied."
        risk_summary["current_publication_status"] = "eligible_pending_backend_commit"
        _record_span(svc, job_id, "auto_publish_property", t0, status="skipped")
        return {
            "current_stage": "auto_publish_property",
            "publication_decision": "auto_publish",
            "publication_status": "eligible_pending_backend_commit",
            "publication_evidence": evidence,
            "risk_summary": risk_summary,
        }

    registry = svc.tool_registry
    if registry is None:
        meta_store = {
            str(d["document_id"]): dict(d)
            for d in (state.get("document_metadata") or [])
        }
        registry = create_default_tool_registry(
            document_store=meta_store,
            property_memory_store=svc.memory_store,
            notification_outbox=svc.notification_outbox,
            publication_executor=svc.publication_executor,
        )

    risk = state.get("risk_assessment_result") or {}
    call_ctx = ToolCallContext(
        job_id=job_id,
        actor_role=svc.actor_role,
        idempotency_key=f"publish:{prop_id}:{verif_id}",
    )
    payload = {
        "property_id": prop_id,
        "verification_id": verif_id,
        "job_id": job_id,
        "publication_decision": "auto_publish",
        "risk_level": str(risk.get("overall_risk_level", "low")),
        "risk_score": float(risk.get("overall_risk_score", 0.0)),
        "actor_user_id": svc.actor_user_id,
        "reason_summary": pub_eval.decision_reasons[0] if pub_eval.decision_reasons else "Verified LOW-risk auto-publish.",
        "evidence": evidence,
    }

    try:
        out_model, audit = registry.execute("property_publication", payload, call_ctx)
        out_dict = out_model.model_dump(mode="json")
        action_entry = {
            "tool_name": "property_publication",
            "status": audit.status,
            "audit": audit.model_dump(mode="json"),
            "output": out_dict,
        }
        if out_dict.get("published") and out_dict.get("verified_db_state"):
            final_pub_status = str(out_dict.get("status") or "published")
            evidence["verified_db_state"] = True
            evidence["duplicate_prevented"] = bool(out_dict.get("duplicate_prevented"))
            evidence["property_id"] = prop_id
            risk_summary["current_publication_status"] = final_pub_status
            _record_span(svc, job_id, "auto_publish_property", t0, status="success")
            return {
                "current_stage": "auto_publish_property",
                "publication_decision": "auto_publish",
                "publication_status": final_pub_status,
                "publication_evidence": evidence,
                "risk_summary": risk_summary,
                "action_results": [action_entry],
            }
        if out_dict.get("status") == "skipped":
            evidence["verified_db_state"] = False
            risk_summary["current_publication_status"] = "eligible_pending_backend_commit"
            _record_span(svc, job_id, "auto_publish_property", t0, status="skipped")
            return {
                "current_stage": "auto_publish_property",
                "publication_decision": "auto_publish",
                "publication_status": "eligible_pending_backend_commit",
                "publication_evidence": evidence,
                "risk_summary": risk_summary,
                "action_results": [action_entry],
            }

        # Failed DB update or unverified DB state
        err_msg = str(out_dict.get("error_message") or out_dict.get("audit_note") or "Database publication verification failed.")
        evidence["verified_db_state"] = False
        evidence["error_message"] = err_msg
        risk_summary["current_publication_status"] = "publish_failed"
        _record_span(svc, job_id, "auto_publish_property", t0, status="failed")
        return {
            "current_stage": "auto_publish_property",
            "publication_decision": "auto_publish",
            "publication_status": "publish_failed",
            "publication_evidence": evidence,
            "risk_summary": risk_summary,
            "action_results": [action_entry],
            "errors": [
                make_safe_error_record(
                    stage="auto_publish_property",
                    code=str(out_dict.get("error_code") or "DB_PUBLICATION_FAILED"),
                    message=err_msg,
                    recoverable=False,
                )
            ],
        }
    except Exception as exc:
        evidence["verified_db_state"] = False
        evidence["error_code"] = type(exc).__name__
        risk_summary["current_publication_status"] = "publish_failed"
        _record_span(svc, job_id, "auto_publish_property", t0, status="failed", detail=type(exc).__name__)
        return {
            "current_stage": "auto_publish_property",
            "publication_decision": "auto_publish",
            "publication_status": "publish_failed",
            "publication_evidence": evidence,
            "risk_summary": risk_summary,
            "action_results": [
                {
                    "tool_name": "property_publication",
                    "status": "failed",
                    "error_code": type(exc).__name__,
                }
            ],
            "errors": [
                make_safe_error_record(
                    stage="auto_publish_property",
                    code=type(exc).__name__,
                    message=f"Property publication failed safely: {exc}",
                    recoverable=False,
                )
            ],
        }


def risk_summary_node(
    state: DocumentVerificationState,
    config: RunnableConfig,
) -> dict[str, Any]:
    """Branch B: Keep property unpublished and emit complete risk summary + recommendations."""
    t0 = time.perf_counter()
    svc = _get_services(config)
    job_id = str(state.get("job_id", "UNKNOWN"))
    pub_eval = evaluate_publication_decision(state)
    pub_status = "blocked" if pub_eval.publication_decision == "block_publication" else "held"
    risk_summary = dict(pub_eval.risk_summary)
    risk_summary["current_publication_status"] = pub_status
    evidence = dict(pub_eval.publication_evidence)
    evidence["verified_db_state"] = False
    _record_span(svc, job_id, "risk_summary", t0, status=pub_status)
    return {
        "current_stage": "risk_summary",
        "publication_decision": pub_eval.publication_decision,
        "publication_status": pub_status,
        "publication_evidence": evidence,
        "risk_summary": risk_summary,
    }


def final_report_node(
    state: DocumentVerificationState,
    config: RunnableConfig,
) -> dict[str, Any]:
    t0 = time.perf_counter()
    svc = _get_services(config)
    job_id = str(state.get("job_id", "UNKNOWN"))
    completed_iso = datetime.now(timezone.utc).isoformat()

    merged_state = dict(state)
    merged_state["completed_at"] = completed_iso
    report = build_final_verification_report(merged_state)

    # Persist summary into isolated property memory when property_reference is supplied
    prop_ref = state.get("property_reference")
    if prop_ref:
        risk = state.get("risk_assessment_result") or {}
        rev_objs = [
            ReviewerMemoryDecision(
                review_id=str(rd.get("review_id", "HRDEC")),
                action=str(rd.get("action", "reviewed")),
                reviewer_id=rd.get("reviewer_id"),
                notes=str(rd.get("decision_notes", "")),
                decided_at=str(rd.get("decided_at", completed_iso)),
            )
            for rd in (state.get("reviewer_decisions") or [])
        ]
        record_verification_outcome_to_memory(
            store=svc.memory_store,
            property_reference=prop_ref,
            verification_id=str(state["verification_id"]),
            job_id=job_id,
            scenario=str(state["verification_scenario"]),
            evaluation_date=date.fromisoformat(str(state["evaluation_date"])),
            document_ids=[str(d["document_id"]) for d in (state.get("document_metadata") or [])],
            document_types=[str(c.get("document_type", "unknown")) for c in (state.get("classification_results") or [])],
            finding_summaries=[str(f.get("title", "")) for f in (risk.get("risk_findings") or [])],
            overall_risk_level=risk.get("overall_risk_level"),
            overall_risk_score=risk.get("overall_risk_score"),
            selected_decision_action=state.get("selected_action"),
            reviewer_decisions=rev_objs,
        )

    # Ensure transient vault has zero leftover bytes for this finished job
    svc.vault.purge_job(job_id=job_id)

    has_fatal = state.get("workflow_status") == "failed" or state.get("selected_action") == "STOP_WITH_ERROR"
    final_status = "failed" if has_fatal else "completed"
    svc.tracker.record_job_signals(
        job_id=job_id,
        selected_decision_action=state.get("selected_action") or ("STOP_WITH_ERROR" if has_fatal else "GENERATE_FINAL_REPORT"),
    )
    svc.tracker.finish_job(job_id=job_id, status=final_status)
    _record_span(svc, job_id, "final_report", t0)
    return {
        "current_stage": "final_report",
        "workflow_status": final_status,
        "completed_at": completed_iso,
        "final_report": report.model_dump(mode="json"),
    }
