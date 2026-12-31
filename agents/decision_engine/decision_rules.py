"""Pure deterministic priority-ordered rules for PROPVERSE AI Decision Engine."""

from __future__ import annotations

from dataclasses import dataclass

from agents.decision_engine.decision_schema import (
    DecisionAction,
    DecisionEngineInput,
)


@dataclass(frozen=True)
class DeterministicDecisionMatch:
    selected_action: DecisionAction
    reason_code: str
    safe_explanation: str
    supporting_finding_ids: list[str]
    supporting_document_ids: list[str]
    recommended_tools: list[str]
    requires_human_review: bool
    escalation_required: bool


def evaluate_deterministic_decision_rules(inp: DecisionEngineInput) -> DeterministicDecisionMatch:
    """Apply authoritative priority rules over Agents 1–5 results without mutating inputs."""
    cfg = inp.policy_config
    comp = inp.completeness_result
    cv = inp.cross_verification_result
    risk = inp.risk_assessment_result

    # 1. Fatal unrecoverable workflow error
    if inp.fatal_error_messages:
        return DeterministicDecisionMatch(
            selected_action="STOP_WITH_ERROR",
            reason_code="FATAL_WORKFLOW_ERROR",
            safe_explanation="Workflow stopped cleanly due to an unrecoverable validation or processing error.",
            supporting_finding_ids=[],
            supporting_document_ids=[],
            recommended_tools=[],
            requires_human_review=True,
            escalation_required=False,
        )

    # 2. Recoverable transient OCR failures / low OCR retries before final completeness/risk halt
    non_rec = set(inp.non_recoverable_ocr_doc_ids)
    recoverable_ocr_docs = [d for d in inp.transient_ocr_error_doc_ids if d not in non_rec]
    for o in inp.ocr_results:
        if o.document_id in non_rec:
            continue
        if (
            o.processing_status == "failed"
            or (
                o.processing_status == "partial_success"
                and o.quality_assessment.average_confidence < cfg.min_ocr_confidence_threshold
                and not o.document_metadata.ocr_engine == "pymupdf_native"
            )
        ) and o.document_id not in recoverable_ocr_docs:
            # Pure unreadable scans with 0 confidence aren't retried endlessly unless transient
            if o.processing_status == "failed" or o.quality_assessment.average_confidence > 0.0:
                recoverable_ocr_docs.append(o.document_id)

    if recoverable_ocr_docs and inp.ocr_retry_count < cfg.max_ocr_retries:
        return DeterministicDecisionMatch(
            selected_action="RETRY_OCR",
            reason_code="RECOVERABLE_OCR_RETRY",
            safe_explanation=(
                f"Retrying OCR extraction for {len(recoverable_ocr_docs)} recoverable document(s) "
                f"(attempt {inp.ocr_retry_count + 1} of {cfg.max_ocr_retries})."
            ),
            supporting_finding_ids=[],
            supporting_document_ids=sorted(set(recoverable_ocr_docs)),
            recommended_tools=[],
            requires_human_review=False,
            escalation_required=False,
        )

    # 3. Critical Risk Escalation (Agent 5)
    if risk is not None and (
        risk.immediate_escalation_required
        or (cfg.escalate_on_critical_risk and risk.overall_risk_level == "critical")
    ):
        crit_findings = [f for f in risk.risk_findings if f.severity == "critical"]
        if not crit_findings:
            crit_findings = list(risk.risk_findings)
        docs = sorted({d for f in crit_findings for d in f.affected_document_ids})
        return DeterministicDecisionMatch(
            selected_action="ESCALATE_CRITICAL_RISK",
            reason_code="CRITICAL_RISK_ESCALATION",
            safe_explanation=(
                f"Critical risk escalation triggered across {len(crit_findings)} finding(s); "
                "requires immediate specialist human review."
            ),
            supporting_finding_ids=[f.finding_id for f in crit_findings],
            supporting_document_ids=docs,
            recommended_tools=["notification_dispatch", "report_generation"],
            requires_human_review=True,
            escalation_required=True,
        )

    # 4. Important Identity / Ownership / Property Cross-Verification Mismatch (Agent 4)
    if cv is not None and cv.mismatches > 0:
        mismatches = [f for f in cv.findings if f.status == "mismatch"]
        id_or_own = [f for f in mismatches if f.comparison_category in ("identity", "ownership")]
        docs = sorted({d for f in mismatches for d in f.source_document_ids})
        if id_or_own:
            return DeterministicDecisionMatch(
                selected_action="REQUEST_MANUAL_VERIFICATION",
                reason_code="IDENTITY_OR_OWNERSHIP_CONFLICT",
                safe_explanation=(
                    "Important identity or ownership inconsistency detected across documents; "
                    "manual verification required."
                ),
                supporting_finding_ids=[f.finding_id for f in mismatches],
                supporting_document_ids=docs,
                recommended_tools=["notification_dispatch", "report_generation"],
                requires_human_review=True,
                escalation_required=False,
            )
        return DeterministicDecisionMatch(
            selected_action="FLAG_CROSS_VERIFICATION_MISMATCH",
            reason_code="CROSS_VERIFICATION_MISMATCH",
            safe_explanation=(
                f"Cross-verification detected {len(mismatches)} field inconsistency(ies) requiring review."
            ),
            supporting_finding_ids=[f.finding_id for f in mismatches],
            supporting_document_ids=docs,
            recommended_tools=["notification_dispatch", "report_generation"],
            requires_human_review=True,
            escalation_required=False,
        )

    # 5. Unreadable / Exhausted-Retry Low-Quality Documents -> Request Clearer Scan
    unreadable_or_low_ocr = [
        o.document_id
        for o in inp.ocr_results
        if o.processing_status in ("unreadable", "failed")
        or o.quality_assessment.overall_quality == "unreadable"
        or (o.quality_assessment.average_confidence < cfg.min_ocr_confidence_threshold and o.quality_assessment.overall_quality != "readable")
    ]
    if comp is not None:
        for uid in comp.unreadable_documents:
            if uid not in unreadable_or_low_ocr:
                unreadable_or_low_ocr.append(uid)

    if unreadable_or_low_ocr:
        return DeterministicDecisionMatch(
            selected_action="REQUEST_CLEARER_DOCUMENT",
            reason_code="UNREADABLE_OR_LOW_QUALITY_SCAN",
            safe_explanation=(
                f"{len(unreadable_or_low_ocr)} document(s) remained unreadable or low-confidence after OCR; "
                "request clearer scan and manual review."
            ),
            supporting_finding_ids=[],
            supporting_document_ids=sorted(set(unreadable_or_low_ocr)),
            recommended_tools=["missing_document_request", "notification_dispatch", "report_generation"],
            requires_human_review=True,
            escalation_required=False,
        )

    # 6. Missing Required Documents or Expired Documents (Agent 3)
    if comp is not None and (comp.missing_requirements or comp.expired_documents or comp.incomplete_documents):
        return DeterministicDecisionMatch(
            selected_action="REQUEST_MISSING_DOCUMENT",
            reason_code="MISSING_OR_EXPIRED_REQUIREMENTS",
            safe_explanation=(
                f"Package incomplete: missing={len(comp.missing_requirements)}, "
                f"expired={len(comp.expired_documents)}, incomplete={len(comp.incomplete_documents)}."
            ),
            supporting_finding_ids=list(comp.missing_requirements),
            supporting_document_ids=sorted(set(comp.expired_documents + comp.incomplete_documents)),
            recommended_tools=["missing_document_request", "notification_dispatch", "report_generation"],
            requires_human_review=True,
            escalation_required=False,
        )

    # 7. Insufficient Evidence to Assess Risk Safely
    if (
        (risk is not None and risk.overall_status == "insufficient_evidence")
        or (cv is not None and cv.overall_status == "insufficient_evidence" and (comp is None or not comp.satisfied_requirements))
        or (not inp.ocr_results and not inp.classification_results and comp is None and cv is None and risk is None)
    ):
        return DeterministicDecisionMatch(
            selected_action="WAIT_FOR_HUMAN_REVIEW",
            reason_code="INSUFFICIENT_EVIDENCE",
            safe_explanation=(
                "Evidence coverage is insufficient for automated clearance; requesting additional evidence or human review."
            ),
            supporting_finding_ids=[f.finding_id for f in risk.risk_findings] if risk else [],
            supporting_document_ids=[],
            recommended_tools=["notification_dispatch", "report_generation"],
            requires_human_review=True,
            escalation_required=False,
        )

    # 8. Remaining Uncertainty / Medium-High Risk / Review Signals from Agents 1–5
    needs_review = bool(
        (risk is not None and (risk.human_review_required or risk.overall_risk_level in ("medium", "high", "critical", "undetermined")))
        or (cv is not None and cv.human_review_required)
        or (comp is not None and comp.human_review_required)
        or any(
            c.requires_human_review or c.confidence_score < cfg.min_classification_confidence_threshold
            for c in inp.classification_results
        )
    )
    if needs_review:
        finding_ids = [f.finding_id for f in risk.risk_findings] if risk else []
        docs = sorted({c.document_id for c in inp.classification_results if c.requires_human_review})
        return DeterministicDecisionMatch(
            selected_action="WAIT_FOR_HUMAN_REVIEW",
            reason_code="UNCERTAIN_EVIDENCE_REVIEW",
            safe_explanation="Verification findings require human review confirmation before final closure.",
            supporting_finding_ids=finding_ids,
            supporting_document_ids=docs,
            recommended_tools=["notification_dispatch", "report_generation"],
            requires_human_review=True,
            escalation_required=False,
        )

    # 9. Clean Package -> Generate Final Report
    return DeterministicDecisionMatch(
        selected_action="GENERATE_FINAL_REPORT",
        reason_code="VERIFICATION_READY_FOR_REPORT",
        safe_explanation=(
            "All configured checks completed with consistent evidence and no blocking review flags; "
            "generating final consolidated report."
        ),
        supporting_finding_ids=[],
        supporting_document_ids=sorted(
            {o.document_id for o in inp.ocr_results} | {c.document_id for c in inp.classification_results}
        ),
        recommended_tools=["report_generation"],
        requires_human_review=False,
        escalation_required=False,
    )
