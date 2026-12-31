"""Conditional routing and LangGraph Send fan-out functions."""

from __future__ import annotations

from typing import Literal, Union

from langgraph.types import Send

from workflows.document_verification.state import DocumentVerificationState


def route_after_validation(
    state: DocumentVerificationState,
) -> Literal["retrieve_property_memory", "final_report"]:
    if state.get("workflow_status") == "failed" or state.get("errors"):
        return "final_report"
    return "retrieve_property_memory"


def fan_out_documents(
    state: DocumentVerificationState,
) -> Union[list[Send], Literal["aggregate_results"]]:
    """Dispatch parallel per-document map workers via LangGraph Send."""
    docs_meta = state.get("document_metadata") or []
    if not docs_meta:
        return "aggregate_results"

    return [
        Send(
            "process_single_document",
            {
                "verification_id": state["verification_id"],
                "job_id": state["job_id"],
                "doc_meta": dm,
                "property_context": state.get("property_context") or {},
            },
        )
        for dm in docs_meta
    ]


def route_after_decision(
    state: DocumentVerificationState,
) -> Literal["retry_ocr_documents", "action_execution", "final_report"]:
    action = state.get("selected_action")
    if action == "RETRY_OCR":
        return "retry_ocr_documents"
    if action == "STOP_WITH_ERROR":
        return "final_report"
    return "action_execution"


def route_after_action_execution(
    state: DocumentVerificationState,
) -> Literal["human_review", "final_report"]:
    dec = state.get("decision_result") or {}
    action = state.get("selected_action")
    if dec.get("requires_human_review") or action in (
        "WAIT_FOR_HUMAN_REVIEW",
        "ESCALATE_CRITICAL_RISK",
        "REQUEST_MANUAL_VERIFICATION",
        "FLAG_CROSS_VERIFICATION_MISMATCH",
        "REQUEST_CLEARER_DOCUMENT",
        "REQUEST_MISSING_DOCUMENT",
    ):
        return "human_review"
    return "final_report"


def route_after_human_review(
    state: DocumentVerificationState,
) -> Literal["retrieve_property_memory", "evaluate_publication_decision"]:
    if state.get("resubmit_requested"):
        return "retrieve_property_memory"
    return "evaluate_publication_decision"


def route_after_publication_decision(
    state: DocumentVerificationState,
) -> Literal["auto_publish_property", "risk_summary"]:
    if state.get("publication_decision") == "auto_publish":
        return "auto_publish_property"
    return "risk_summary"
