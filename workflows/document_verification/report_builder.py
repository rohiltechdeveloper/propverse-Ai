"""Consolidated Pydantic-validated Final Verification Report builder."""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Any, Mapping

from workflows.document_verification.publication_decision import evaluate_publication_decision
from workflows.document_verification.state import FinalVerificationReport


def build_final_verification_report(state: Mapping[str, Any]) -> FinalVerificationReport:
    """Assemble and validate FinalVerificationReport from converged DocumentVerificationState."""
    docs_meta = state.get("document_metadata") or []
    clf_results = state.get("classification_results") or []
    ocr_results = state.get("ocr_results") or []
    comp = state.get("completeness_result")
    cv = state.get("cross_verification_result")
    risk = state.get("risk_assessment_result")
    dec = state.get("decision_result")
    actions = state.get("action_results") or []
    rev_items = state.get("human_review_items") or []
    rev_decisions = state.get("reviewer_decisions") or []
    errors = state.get("errors") or []
    warnings = state.get("warnings") or []

    ocr_statuses = {
        str(o.get("document_id", "unknown")): str(o.get("processing_status", "unknown"))
        for o in ocr_results
    }

    missing_docs: list[str] = []
    if isinstance(comp, Mapping):
        missing_docs = list(comp.get("missing_requirements") or [])

    risk_score = 0.0
    risk_level = "undetermined"
    ev_cov = 0.0
    recs: list[dict[str, Any]] = []
    if isinstance(risk, Mapping):
        risk_score = float(risk.get("overall_risk_score", 0.0))
        risk_level = str(risk.get("overall_risk_level", "undetermined"))
        ev_cov = float(risk.get("evidence_coverage", 0.0))
        recs = list(risk.get("recommendations") or [])

    if rev_decisions:
        last_action = str(rev_decisions[-1].get("action", "reviewed"))
        hr_status = f"reviewed:{last_action}"
    elif rev_items or (isinstance(dec, Mapping) and dec.get("requires_human_review")):
        hr_status = "pending"
    else:
        hr_status = "not_required"

    pub_decision = state.get("publication_decision")
    pub_status = state.get("publication_status")
    pub_evidence = state.get("publication_evidence")
    risk_summary = state.get("risk_summary")
    if not pub_decision or not isinstance(risk_summary, Mapping):
        pub_eval = evaluate_publication_decision(state)
        pub_decision = pub_eval.publication_decision
        pub_status = pub_eval.current_publication_status
        pub_evidence = pub_eval.publication_evidence
        risk_summary = pub_eval.risk_summary

    pub_status_str = str(pub_status or "unpublished")
    is_published = pub_status_str in ("published", "already_published")

    now_iso = datetime.now(timezone.utc).isoformat()
    verif_id = str(state.get("verification_id", "UNKNOWN"))
    return FinalVerificationReport(
        report_id=f"RPT-{verif_id}",
        verification_id=verif_id,
        job_id=str(state.get("job_id", "UNKNOWN")),
        thread_id=str(state.get("thread_id", "UNKNOWN")),
        verification_scenario=str(state.get("verification_scenario", "general_property_review")),
        evaluation_date=str(state.get("evaluation_date", "")),
        uploaded_document_count=len(docs_meta),
        classification_results=list(clf_results),
        ocr_extraction_statuses=ocr_statuses,
        completeness_findings=dict(comp) if isinstance(comp, Mapping) else None,
        missing_documents=missing_docs,
        cross_verification_findings=dict(cv) if isinstance(cv, Mapping) else None,
        risk_score=risk_score,
        risk_level=risk_level,
        evidence_coverage=ev_cov,
        recommendations=recs,
        decision_outcome=dict(dec) if isinstance(dec, Mapping) else None,
        tool_execution_results=list(actions),
        human_review_status=hr_status,
        reviewer_decisions=list(rev_decisions),
        publication_decision=str(pub_decision or "not_evaluated"),
        publication_status=pub_status_str,
        is_published=is_published,
        publication_evidence=dict(pub_evidence) if isinstance(pub_evidence, Mapping) else None,
        risk_summary=dict(risk_summary) if isinstance(risk_summary, Mapping) else None,
        errors=list(errors),
        warnings=list(warnings),
        started_at=str(state.get("started_at", now_iso)),
        completed_at=str(state.get("completed_at") or now_iso),
    )
