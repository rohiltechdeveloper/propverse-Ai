"""Compiled LangGraph StateGraph orchestration & public async/sync workflow API."""

from __future__ import annotations

import asyncio
from datetime import date, datetime, timezone
from typing import Any, Mapping, Optional, Sequence
import uuid

from langchain_core.runnables import RunnableConfig
from langgraph.graph import END, START, StateGraph
from langgraph.types import Command

from schemas.document_completeness_schema import PropertyVerificationContext, VerificationScenario
from workflows.document_verification.checkpointing import (
    DuplicateJobError,
    JobRegistry,
    assert_checkpoint_contains_no_raw_bytes,
    build_thread_config,
    create_workflow_checkpointer,
)
from workflows.document_verification.error_handler import (
    HumanReviewValidationError,
    WorkflowRecoveryError,
    WorkflowValidationError,
)
from workflows.document_verification.nodes import (
    WorkflowRuntimeServices,
    action_execution_node,
    aggregate_results,
    auto_publish_property_node,
    decision_engine_node,
    evaluate_publication_decision_node,
    final_report_node,
    human_review_node,
    initialize_workflow,
    process_single_document,
    retrieve_property_memory_node,
    retry_ocr_documents_node,
    risk_summary_node,
    run_completeness_node,
    run_cross_verification_node,
    run_risk_assessment_node,
    validate_inputs,
)
from workflows.document_verification.publication_decision import evaluate_publication_decision
from workflows.document_verification.routing import (
    fan_out_documents,
    route_after_action_execution,
    route_after_decision,
    route_after_human_review,
    route_after_publication_decision,
    route_after_validation,
)
from workflows.document_verification.state import (
    DocumentVerificationState,
    FinalVerificationReport,
    WorkflowRunResult,
    WorkflowSubmissionDocument,
)


def compile_document_verification_graph(*, checkpointer: Optional[Any] = None) -> Any:
    """Compile the decision-driven LangGraph StateGraph uniting Agents 1–5."""
    saver = checkpointer if checkpointer is not None else create_workflow_checkpointer()
    builder = StateGraph(DocumentVerificationState)

    builder.add_node("initialize_workflow", initialize_workflow)
    builder.add_node("validate_inputs", validate_inputs)
    builder.add_node("retrieve_property_memory", retrieve_property_memory_node)
    builder.add_node("process_single_document", process_single_document)
    builder.add_node("aggregate_results", aggregate_results)
    builder.add_node("run_completeness", run_completeness_node)
    builder.add_node("run_cross_verification", run_cross_verification_node)
    builder.add_node("run_risk_assessment", run_risk_assessment_node)
    builder.add_node("decision_engine", decision_engine_node)
    builder.add_node("retry_ocr_documents", retry_ocr_documents_node)
    builder.add_node("action_execution", action_execution_node)
    builder.add_node("human_review", human_review_node)
    builder.add_node("evaluate_publication_decision", evaluate_publication_decision_node)
    builder.add_node("auto_publish_property", auto_publish_property_node)
    builder.add_node("risk_summary", risk_summary_node)
    builder.add_node("final_report", final_report_node)

    builder.add_edge(START, "initialize_workflow")
    builder.add_edge("initialize_workflow", "validate_inputs")
    builder.add_conditional_edges(
        "validate_inputs",
        route_after_validation,
        {
            "retrieve_property_memory": "retrieve_property_memory",
            "final_report": "final_report",
        },
    )
    builder.add_conditional_edges(
        "retrieve_property_memory",
        fan_out_documents,
        ["process_single_document", "aggregate_results"],
    )
    builder.add_edge("process_single_document", "aggregate_results")
    builder.add_edge("aggregate_results", "run_completeness")
    builder.add_edge("run_completeness", "run_cross_verification")
    builder.add_edge("run_cross_verification", "run_risk_assessment")
    builder.add_edge("run_risk_assessment", "decision_engine")
    builder.add_conditional_edges(
        "decision_engine",
        route_after_decision,
        {
            "retry_ocr_documents": "retry_ocr_documents",
            "action_execution": "action_execution",
            "final_report": "evaluate_publication_decision",
        },
    )
    builder.add_edge("retry_ocr_documents", "aggregate_results")
    builder.add_conditional_edges(
        "action_execution",
        route_after_action_execution,
        {
            "human_review": "human_review",
            "final_report": "evaluate_publication_decision",
        },
    )
    builder.add_conditional_edges(
        "human_review",
        route_after_human_review,
        {
            "retrieve_property_memory": "retrieve_property_memory",
            "evaluate_publication_decision": "evaluate_publication_decision",
        },
    )
    builder.add_conditional_edges(
        "evaluate_publication_decision",
        route_after_publication_decision,
        {
            "auto_publish_property": "auto_publish_property",
            "risk_summary": "risk_summary",
        },
    )
    builder.add_edge("auto_publish_property", "final_report")
    builder.add_edge("risk_summary", "final_report")
    builder.add_edge("final_report", END)

    return builder.compile(checkpointer=saver)


def _extract_result_from_snapshot(
    compiled_graph: Any,
    config: RunnableConfig,
    invoke_res: Mapping[str, Any],
) -> WorkflowRunResult:
    snapshot = compiled_graph.get_state(config)
    values = snapshot.values or {}
    assert_checkpoint_contains_no_raw_bytes(values)

    raw_interrupts = invoke_res.get("__interrupt__") if isinstance(invoke_res, Mapping) else None
    snapshot_interrupts = getattr(snapshot, "interrupts", None) or ()
    interrupted = bool(raw_interrupts or snapshot_interrupts)

    interrupt_payload: Optional[dict[str, Any]] = None
    if raw_interrupts:
        first = raw_interrupts[0]
        interrupt_payload = getattr(first, "value", first)
    elif snapshot_interrupts:
        first = snapshot_interrupts[0]
        interrupt_payload = getattr(first, "value", None)

    report_dict = values.get("final_report")
    report_obj = FinalVerificationReport.model_validate(report_dict) if report_dict else None

    pub_decision = values.get("publication_decision")
    pub_status = values.get("publication_status")
    pub_evidence = values.get("publication_evidence")
    risk_summary = values.get("risk_summary")
    if not pub_decision or not isinstance(risk_summary, Mapping):
        if isinstance(interrupt_payload, Mapping) and interrupt_payload.get("publication_decision"):
            pub_decision = interrupt_payload.get("publication_decision")
            risk_summary = interrupt_payload.get("risk_summary")
            pub_status = (risk_summary or {}).get("current_publication_status", "held")
            pub_evidence = evaluate_publication_decision(values).publication_evidence
        else:
            pub_eval = evaluate_publication_decision(values)
            pub_decision = pub_eval.publication_decision
            pub_status = pub_eval.current_publication_status
            pub_evidence = pub_eval.publication_evidence
            risk_summary = pub_eval.risk_summary

    pub_status_str = str(pub_status or "unpublished")
    is_published = pub_status_str in ("published", "already_published")

    return WorkflowRunResult(
        verification_id=str(values.get("verification_id", "")),
        job_id=str(values.get("job_id", "")),
        thread_id=str(values.get("thread_id", "")),
        workflow_status="waiting_for_human_review" if interrupted else str(values.get("workflow_status", "unknown")),
        current_stage="human_review" if interrupted else str(values.get("current_stage", "unknown")),
        interrupted_for_human_review=interrupted,
        interrupt_payload=interrupt_payload if isinstance(interrupt_payload, dict) else None,
        selected_action=values.get("selected_action"),
        decision_result=values.get("decision_result"),
        publication_decision=str(pub_decision or "not_evaluated"),
        publication_status=pub_status_str,
        is_published=is_published,
        publication_evidence=dict(pub_evidence) if isinstance(pub_evidence, Mapping) else None,
        risk_summary=dict(risk_summary) if isinstance(risk_summary, Mapping) else None,
        final_report=report_obj,
        errors=list(values.get("errors") or []),
        warnings=list(values.get("warnings") or []),
    )


def run_document_verification_workflow_sync(
    *,
    documents: Sequence[WorkflowSubmissionDocument | Mapping[str, Any]],
    verification_id: str,
    verification_scenario: VerificationScenario = "general_property_review",
    evaluation_date: date,
    job_id: Optional[str] = None,
    thread_id: Optional[str] = None,
    property_reference: Optional[str] = None,
    property_context: Optional[PropertyVerificationContext | Mapping[str, Any]] = None,
    property_publication_prerequisites: Optional[Mapping[str, Any]] = None,
    configuration_version: str = "2026.1.0-workflow",
    compiled_graph: Optional[Any] = None,
    runtime_services: Optional[WorkflowRuntimeServices] = None,
    job_registry: Optional[JobRegistry] = None,
) -> WorkflowRunResult:
    """Synchronous runner executing compiled LangGraph multi-agent verification."""
    resolved_job_id = job_id or f"JOB-{verification_id}-{uuid.uuid4().hex[:8]}"
    resolved_thread_id = thread_id or f"THR-{resolved_job_id}"

    if job_registry is not None:
        job_registry.register_job(job_id=resolved_job_id, thread_id=resolved_thread_id)

    svc = runtime_services or WorkflowRuntimeServices()
    graph = compiled_graph if compiled_graph is not None else compile_document_verification_graph()

    docs_meta: list[dict[str, Any]] = []
    for raw_doc in documents:
        doc = (
            raw_doc
            if isinstance(raw_doc, WorkflowSubmissionDocument)
            else WorkflowSubmissionDocument.model_validate(raw_doc)
        )
        if doc.file_bytes is not None:
            svc.vault.put(
                job_id=resolved_job_id,
                document_id=doc.document_id,
                file_bytes=doc.file_bytes,
            )
        if doc.pre_supplied_ocr is not None:
            svc.pre_supplied_ocr_by_id[doc.document_id] = doc.pre_supplied_ocr
        if doc.pre_supplied_classification is not None:
            svc.pre_supplied_clf_by_id[doc.document_id] = doc.pre_supplied_classification
        if doc.extracted_fields:
            svc.pre_supplied_fields_by_id[doc.document_id] = list(doc.extracted_fields)

        docs_meta.append(
            {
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
        )

    ctx_dict = (
        property_context.model_dump(mode="json")
        if isinstance(property_context, PropertyVerificationContext)
        else (dict(property_context) if isinstance(property_context, Mapping) else {})
    )

    initial_state: DocumentVerificationState = {
        "verification_id": verification_id,
        "job_id": resolved_job_id,
        "thread_id": resolved_thread_id,
        "verification_scenario": verification_scenario,
        "evaluation_date": evaluation_date.isoformat() if isinstance(evaluation_date, date) else str(evaluation_date),
        "property_reference": property_reference,
        "property_context": ctx_dict,
        "property_publication_prerequisites": (
            dict(property_publication_prerequisites)
            if isinstance(property_publication_prerequisites, Mapping)
            else None
        ),
        "document_metadata": docs_meta,
        "classification_results": [],
        "ocr_results": [],
        "action_results": [],
        "human_review_items": [],
        "reviewer_decisions": [],
        "retry_counts": {"ocr": 0},
        "transient_ocr_failed_ids": [],
        "errors": [],
        "warnings": [],
        "started_at": datetime.now(timezone.utc).isoformat(),
        "configuration_version": configuration_version,
    }

    run_config = build_thread_config(
        thread_id=resolved_thread_id,
        job_id=resolved_job_id,
        runtime_services=svc,
    )
    res = graph.invoke(initial_state, run_config)
    return _extract_result_from_snapshot(graph, run_config, res)


async def run_document_verification_workflow(
    *,
    documents: Sequence[WorkflowSubmissionDocument | Mapping[str, Any]],
    verification_id: str,
    verification_scenario: VerificationScenario = "general_property_review",
    evaluation_date: date,
    job_id: Optional[str] = None,
    thread_id: Optional[str] = None,
    property_reference: Optional[str] = None,
    property_context: Optional[PropertyVerificationContext | Mapping[str, Any]] = None,
    property_publication_prerequisites: Optional[Mapping[str, Any]] = None,
    configuration_version: str = "2026.1.0-workflow",
    compiled_graph: Optional[Any] = None,
    runtime_services: Optional[WorkflowRuntimeServices] = None,
    job_registry: Optional[JobRegistry] = None,
) -> WorkflowRunResult:
    """Async public API safely wrapping Agents 1–5 LangGraph workflow without blocking event loops."""
    return await asyncio.to_thread(
        run_document_verification_workflow_sync,
        documents=documents,
        verification_id=verification_id,
        verification_scenario=verification_scenario,
        evaluation_date=evaluation_date,
        job_id=job_id,
        thread_id=thread_id,
        property_reference=property_reference,
        property_context=property_context,
        property_publication_prerequisites=property_publication_prerequisites,
        configuration_version=configuration_version,
        compiled_graph=compiled_graph,
        runtime_services=runtime_services,
        job_registry=job_registry,
    )


def resume_document_verification_workflow_sync(
    *,
    compiled_graph: Any,
    thread_id: str,
    job_id: str,
    reviewer_decision: Mapping[str, Any],
    runtime_services: Optional[WorkflowRuntimeServices] = None,
) -> WorkflowRunResult:
    """Resume a paused human-in-the-loop verification thread via LangGraph Command(resume=...)."""
    svc = runtime_services or WorkflowRuntimeServices()
    run_config = build_thread_config(
        thread_id=thread_id,
        job_id=job_id,
        runtime_services=svc,
    )
    snap = compiled_graph.get_state(run_config)
    if not snap or not snap.values:
        raise WorkflowRecoveryError(
            f"No checkpoint state found for thread '{thread_id}' (job '{job_id}')."
        )

    # Strip any raw upload binary payloads or non-serializable objects before writing resume command to checkpoint
    resume_payload = dict(reviewer_decision)
    updated_docs_raw = resume_payload.get("updated_documents")
    if isinstance(updated_docs_raw, list):
        sanitized_docs: list[dict[str, Any]] = []
        for item in updated_docs_raw:
            if not isinstance(item, Mapping):
                continue
            cleaned_doc = dict(item)
            raw_bytes = cleaned_doc.pop("file_bytes", None)
            did = str(cleaned_doc.get("document_id") or "")
            if raw_bytes is not None and did:
                svc.vault.put(job_id=job_id, document_id=did, file_bytes=raw_bytes)
                cleaned_doc["file_size_bytes"] = len(raw_bytes)
            pre_ocr = cleaned_doc.pop("pre_supplied_ocr", None)
            if pre_ocr is not None and did:
                svc.pre_supplied_ocr_by_id[did] = pre_ocr
            pre_clf = cleaned_doc.pop("pre_supplied_classification", None)
            if pre_clf is not None and did:
                svc.pre_supplied_clf_by_id[did] = pre_clf
            ext_fields = cleaned_doc.pop("extracted_fields", None)
            if ext_fields and did:
                svc.pre_supplied_fields_by_id[did] = list(ext_fields)
            sanitized_docs.append(cleaned_doc)
        resume_payload["updated_documents"] = sanitized_docs

    res = compiled_graph.invoke(Command(resume=resume_payload), run_config)
    return _extract_result_from_snapshot(compiled_graph, run_config, res)


async def resume_document_verification_workflow(
    *,
    compiled_graph: Any,
    thread_id: str,
    job_id: str,
    reviewer_decision: Mapping[str, Any],
    runtime_services: Optional[WorkflowRuntimeServices] = None,
) -> WorkflowRunResult:
    """Async human-review resume wrapper using Command(resume=...)."""
    return await asyncio.to_thread(
        resume_document_verification_workflow_sync,
        compiled_graph=compiled_graph,
        thread_id=thread_id,
        job_id=job_id,
        reviewer_decision=reviewer_decision,
        runtime_services=runtime_services,
    )


def get_workflow_state(
    compiled_graph: Any,
    *,
    thread_id: str,
    job_id: str,
) -> dict[str, Any]:
    run_config = build_thread_config(thread_id=thread_id, job_id=job_id)
    snap = compiled_graph.get_state(run_config)
    if not snap or not snap.values:
        raise WorkflowRecoveryError(f"Checkpoint not found for thread '{thread_id}'.")
    return dict(snap.values)


def get_workflow_status(
    compiled_graph: Any,
    *,
    thread_id: str,
    job_id: str,
) -> dict[str, Any]:
    values = get_workflow_state(compiled_graph, thread_id=thread_id, job_id=job_id)
    snap = compiled_graph.get_state(build_thread_config(thread_id=thread_id, job_id=job_id))
    interrupted = bool(getattr(snap, "interrupts", None))
    return {
        "verification_id": values.get("verification_id"),
        "job_id": values.get("job_id"),
        "thread_id": values.get("thread_id"),
        "workflow_status": "waiting_for_human_review" if interrupted else values.get("workflow_status"),
        "current_stage": "human_review" if interrupted else values.get("current_stage"),
        "selected_action": values.get("selected_action"),
    }


def get_final_verification_report(
    compiled_graph: Any,
    *,
    thread_id: str,
    job_id: str,
) -> Optional[FinalVerificationReport]:
    values = get_workflow_state(compiled_graph, thread_id=thread_id, job_id=job_id)
    raw = values.get("final_report")
    return FinalVerificationReport.model_validate(raw) if raw else None
