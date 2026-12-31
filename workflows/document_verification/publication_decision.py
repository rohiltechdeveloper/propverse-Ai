"""Deterministic Final Property Publication Decision & Risk Summary Evaluator.

Reuses outputs from Agents 1–5 (Classification, OCR, Completeness, Cross-Verification,
and Risk Assessment) plus property publication prerequisites without inventing thresholds
or mutating upstream models.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Mapping

from pydantic import BaseModel, ConfigDict, Field


class PublicationEvaluationResult(BaseModel):
    """Structured final decision checkpoint output controlling Branch A vs Branch B routing."""

    model_config = ConfigDict(str_strip_whitespace=True)

    publication_decision: str  # "auto_publish" | "hold_for_review" | "block_publication"
    eligible_for_auto_publish: bool
    requires_human_review: bool
    current_publication_status: str  # "unpublished" | "held" | "blocked" | "published" | "already_published" | "publish_failed"
    decision_reasons: list[str] = Field(default_factory=list)
    failed_checks: list[str] = Field(default_factory=list)
    missing_documents: list[str] = Field(default_factory=list)
    cross_verification_discrepancies: list[dict[str, Any]] = Field(default_factory=list)
    recommended_actions: list[str] = Field(default_factory=list)
    risk_summary: dict[str, Any] = Field(default_factory=dict)
    publication_evidence: dict[str, Any] = Field(default_factory=dict)


@dataclass(frozen=True)
class _AgentChecks:
    doc_results: list[dict[str, Any]]
    failed_checks: list[str]
    block_reasons: list[str]
    hold_reasons: list[str]
    recommendations: list[str]
    missing_documents: list[str]
    cv_discrepancies: list[dict[str, Any]]
    has_critical_discrepancy: bool
    has_mandatory_failure: bool
    requires_human_review: bool


def _append_unique(target: list[str], item: str) -> None:
    cleaned = item.strip()
    if cleaned and cleaned not in target:
        target.append(cleaned)


def _collect_agent_signals(state: Mapping[str, Any]) -> _AgentChecks:
    docs_meta = state.get("document_metadata") or []
    clf_by_id = {
        str(c.get("document_id")): c
        for c in (state.get("classification_results") or [])
        if isinstance(c, Mapping)
    }
    ocr_by_id = {
        str(o.get("document_id")): o
        for o in (state.get("ocr_results") or [])
        if isinstance(o, Mapping)
    }
    comp = state.get("completeness_result")
    cv = state.get("cross_verification_result")
    risk = state.get("risk_assessment_result")
    dec = state.get("decision_result")
    rev_decisions = state.get("reviewer_decisions") or []
    prereqs = state.get("property_publication_prerequisites")

    doc_results: list[dict[str, Any]] = []
    failed_checks: list[str] = []
    block_reasons: list[str] = []
    hold_reasons: list[str] = []
    recommendations: list[str] = []
    missing_docs: list[str] = []
    cv_discrepancies: list[dict[str, Any]] = []
    has_critical_discrepancy = False
    has_mandatory_failure = False
    needs_review = False

    if not docs_meta:
        has_mandatory_failure = True
        _append_unique(failed_checks, "no_documents_submitted")
        _append_unique(hold_reasons, "No property verification documents were submitted.")
        _append_unique(recommendations, "Upload all mandatory ownership and identity documents.")

    # 1 & 2. Classification + OCR checks per document
    for dm in docs_meta:
        did = str(dm.get("document_id", "unknown"))
        clf = clf_by_id.get(did) or {}
        ocr = ocr_by_id.get(did) or {}

        clf_status = str(clf.get("classification_status") or "missing")
        ocr_status = str(ocr.get("processing_status") or "missing")
        doc_type = str(clf.get("document_type") or dm.get("document_type_hint") or "unknown")
        sec_flags = list(clf.get("security_flags") or [])
        ocr_sec = ocr.get("security_assessment") or {}
        clf_review = bool(clf.get("requires_human_review"))
        ocr_review = bool(ocr.get("requires_human_review"))

        doc_ok = True
        if clf_status in ("rejected", "unreadable", "unsupported_file", "missing"):
            doc_ok = False
            has_mandatory_failure = True
            _append_unique(failed_checks, f"classification_failed:{did}:{clf_status}")
            _append_unique(block_reasons if sec_flags else hold_reasons, f"Document '{did}' failed classification ({clf_status}).")
        if ocr_status in ("failed", "unreadable", "missing"):
            doc_ok = False
            has_mandatory_failure = True
            _append_unique(failed_checks, f"ocr_failed:{did}:{ocr_status}")
            _append_unique(hold_reasons, f"Document '{did}' OCR extraction did not succeed ({ocr_status}).")
            _append_unique(recommendations, f"Upload a clearer scan for document '{did}'.")
        if sec_flags or (isinstance(ocr_sec, Mapping) and ocr_sec.get("prompt_injection_detected")):
            doc_ok = False
            has_mandatory_failure = True
            has_critical_discrepancy = True
            _append_unique(failed_checks, f"document_security_flag:{did}")
            _append_unique(block_reasons, f"Security or integrity check failed on document '{did}'.")
        if clf_review or ocr_review:
            needs_review = True

        doc_results.append(
            {
                "document_id": did,
                "document_type": doc_type,
                "classification_status": clf_status,
                "ocr_status": ocr_status,
                "verified": doc_ok,
                "requires_human_review": clf_review or ocr_review,
            }
        )

    # 3. Document Completeness (Agent 3)
    if not isinstance(comp, Mapping):
        has_mandatory_failure = True
        _append_unique(failed_checks, "completeness_missing")
        _append_unique(hold_reasons, "Document completeness evaluation did not complete.")
    else:
        comp_status = str(comp.get("overall_status") or "failed")
        missing_docs.extend(str(m) for m in (comp.get("missing_requirements") or []))
        expired_docs = [str(d) for d in (comp.get("expired_documents") or [])]
        incomplete_docs = [str(d) for d in (comp.get("incomplete_documents") or [])]
        unreadable_docs = [str(d) for d in (comp.get("unreadable_documents") or [])]
        if missing_docs:
            has_mandatory_failure = True
            _append_unique(failed_checks, f"missing_mandatory_documents:{','.join(missing_docs)}")
            _append_unique(hold_reasons, f"Missing mandatory document(s): {', '.join(missing_docs)}.")
            _append_unique(recommendations, f"Upload missing mandatory document(s): {', '.join(missing_docs)}.")
        if expired_docs:
            has_mandatory_failure = True
            _append_unique(failed_checks, f"expired_documents:{','.join(expired_docs)}")
            _append_unique(hold_reasons, f"Expired document(s) detected: {', '.join(expired_docs)}.")
            _append_unique(recommendations, "Replace expired documents with valid renewed copies.")
        if incomplete_docs or unreadable_docs or comp_status != "complete":
            has_mandatory_failure = True
            _append_unique(failed_checks, f"completeness_status:{comp_status}")
            _append_unique(hold_reasons, f"Document completeness status is '{comp_status}'.")
        if comp.get("human_review_required"):
            needs_review = True

    # 4. Cross-Verification (Agent 4)
    if not isinstance(cv, Mapping):
        has_mandatory_failure = True
        _append_unique(failed_checks, "cross_verification_missing")
        _append_unique(hold_reasons, "Document cross-verification evaluation did not complete.")
    else:
        cv_status = str(cv.get("overall_status") or "failed")
        mismatches_cnt = int(cv.get("mismatches") or 0)
        for finding in cv.get("findings") or []:
            if not isinstance(finding, Mapping):
                continue
            f_status = str(finding.get("status") or "")
            if f_status in ("mismatch", "uncertain", "needs_review"):
                cat = str(finding.get("comparison_category") or "")
                field_name = str(finding.get("field_name") or "")
                cv_discrepancies.append(
                    {
                        "finding_id": finding.get("finding_id"),
                        "category": cat,
                        "field_name": field_name,
                        "status": f_status,
                        "severity": finding.get("severity"),
                        "explanation": finding.get("comparison_explanation"),
                        "source_document_ids": list(finding.get("source_document_ids") or []),
                    }
                )
                if f_status == "mismatch" and cat in ("identity", "ownership"):
                    has_critical_discrepancy = True
                elif f_status == "mismatch" and field_name in ("title_deed_number", "oqood_reference"):
                    has_critical_discrepancy = True

        if mismatches_cnt > 0 or cv_status in ("inconsistent", "mismatch_detected", "critical_mismatch", "failed"):
            has_mandatory_failure = True
            _append_unique(failed_checks, f"cross_verification_failed:{cv_status}")
            _append_unique(
                block_reasons if has_critical_discrepancy else hold_reasons,
                f"Cross-verification detected {mismatches_cnt} mismatch(es) (status='{cv_status}').",
            )
            _append_unique(recommendations, "Resolve document data discrepancies across property and identity records.")
        elif cv_status not in ("consistent", "consistent_with_variations"):
            # Strictly block auto-publish on insufficient_evidence or unresolved review status
            has_mandatory_failure = True
            _append_unique(failed_checks, f"cross_verification_status:{cv_status}")
            _append_unique(hold_reasons, f"Cross-verification did not pass cleanly (status='{cv_status}').")
        if cv.get("human_review_required"):
            needs_review = True

    # 5. Risk Assessment (Agent 5 — reuses documented overall_risk_level and risk score!)
    risk_level = "undetermined"
    if not isinstance(risk, Mapping):
        has_mandatory_failure = True
        _append_unique(failed_checks, "risk_assessment_missing")
        _append_unique(hold_reasons, "Risk assessment output is unavailable.")
    else:
        risk_level = str(risk.get("overall_risk_level") or "undetermined")
        risk_status = str(risk.get("overall_status") or "failed")
        for r_rec in risk.get("recommendations") or []:
            if isinstance(r_rec, Mapping) and r_rec.get("action"):
                _append_unique(recommendations, str(r_rec["action"]))

        for rf in risk.get("risk_findings") or []:
            if isinstance(rf, Mapping) and rf.get("severity") == "critical":
                has_critical_discrepancy = True
                _append_unique(failed_checks, f"critical_risk_finding:{rf.get('finding_id')}")
                _append_unique(block_reasons, f"Critical risk finding: {rf.get('title') or rf.get('finding_id')}.")

        if risk.get("immediate_escalation_required") or risk_level in ("high", "critical"):
            has_critical_discrepancy = True
            needs_review = True
            _append_unique(failed_checks, f"risk_level:{risk_level}")
            _append_unique(block_reasons, f"Overall risk level is '{risk_level}', blocking automatic publication.")
        elif risk_level == "medium":
            needs_review = True
            _append_unique(failed_checks, "risk_level:medium")
            _append_unique(hold_reasons, "Overall risk level is 'medium'; property held for human review.")
        elif risk_level == "undetermined":
            has_mandatory_failure = True
            needs_review = True
            _append_unique(failed_checks, "risk_level:undetermined")
            _append_unique(hold_reasons, "Overall risk level is 'undetermined'; insufficient verified evidence.")

        if risk_status in ("insufficient_evidence", "failed"):
            has_mandatory_failure = True
            _append_unique(failed_checks, f"risk_status:{risk_status}")
            _append_unique(hold_reasons, f"Risk assessment status is '{risk_status}'.")
        if risk.get("human_review_required"):
            needs_review = True

    # 6. Decision Engine & Errors
    if state.get("errors"):
        has_mandatory_failure = True
        _append_unique(failed_checks, "workflow_errors_present")
        _append_unique(block_reasons, "Unresolved workflow errors prevent automatic property publication.")

    if isinstance(dec, Mapping):
        sel_action = str(dec.get("selected_action") or "")
        if sel_action == "STOP_WITH_ERROR":
            has_mandatory_failure = True
            _append_unique(failed_checks, f"decision_action:{sel_action}")
            _append_unique(block_reasons, str(dec.get("safe_explanation") or "Workflow stopped with error."))
        elif sel_action in ("ESCALATE_CRITICAL_RISK", "REQUEST_MANUAL_VERIFICATION", "FLAG_CROSS_VERIFICATION_MISMATCH"):
            needs_review = True
            has_mandatory_failure = True
            _append_unique(failed_checks, f"decision_action:{sel_action}")
        elif sel_action in ("REQUEST_MISSING_DOCUMENT", "REQUEST_CLEARER_DOCUMENT"):
            needs_review = True
            has_mandatory_failure = True
            _append_unique(failed_checks, f"decision_action:{sel_action}")
        elif sel_action == "WAIT_FOR_HUMAN_REVIEW":
            needs_review = True

    # 7. Reviewer Decision Overrides / Rejections
    if rev_decisions:
        last_action = str(rev_decisions[-1].get("action") or "")
        if last_action == "reject":
            needs_review = True
            _append_unique(failed_checks, "human_reviewer_rejected")
            _append_unique(block_reasons, "Human reviewer rejected property publication.")
        elif last_action in ("request_more_documents", "request_manual_verification"):
            needs_review = True
            _append_unique(failed_checks, f"human_reviewer:{last_action}")
            _append_unique(hold_reasons, f"Human reviewer requested action '{last_action}'.")

    # 8. Property Publication Prerequisites (Backend DB readiness: available status, valid price, Dubai location, category)
    if isinstance(prereqs, Mapping):
        if not bool(prereqs.get("prerequisites_satisfied")):
            _append_unique(failed_checks, "property_publication_prerequisites_unmet")
            missing_pr = list(prereqs.get("missing_prerequisites") or [])
            if missing_pr:
                _append_unique(
                    hold_reasons,
                    f"Property publication prerequisites not satisfied: {', '.join(str(x) for x in missing_pr)}.",
                )
                _append_unique(
                    recommendations,
                    f"Complete property listing details: {', '.join(str(x) for x in missing_pr)}.",
                )
            else:
                _append_unique(hold_reasons, "Property publication prerequisites not satisfied.")
    else:
        _append_unique(failed_checks, "property_publication_prerequisites_unverified")
        _append_unique(
            hold_reasons,
            "Property publication prerequisites were not supplied for publication eligibility check.",
        )

    return _AgentChecks(
        doc_results=doc_results,
        failed_checks=failed_checks,
        block_reasons=block_reasons,
        hold_reasons=hold_reasons,
        recommendations=recommendations,
        missing_documents=missing_docs,
        cv_discrepancies=cv_discrepancies,
        has_critical_discrepancy=has_critical_discrepancy,
        has_mandatory_failure=has_mandatory_failure,
        requires_human_review=needs_review,
    )


def evaluate_publication_decision(state: Mapping[str, Any]) -> PublicationEvaluationResult:
    """Evaluate final property publication decision AFTER Agents 1–5 + Decision Engine complete."""
    checks = _collect_agent_signals(state)
    risk = state.get("risk_assessment_result")
    comp = state.get("completeness_result")
    cv = state.get("cross_verification_result")
    dec = state.get("decision_result")

    risk_level = str(risk.get("overall_risk_level") or "undetermined") if isinstance(risk, Mapping) else "undetermined"
    risk_score = float(risk.get("overall_risk_score", 0.0)) if isinstance(risk, Mapping) else 0.0
    is_low_risk = risk_level in ("informational", "low")

    rev_decisions = state.get("reviewer_decisions") or []
    last_rev_action = str(rev_decisions[-1].get("action") or "") if rev_decisions else None

    if checks.block_reasons or checks.has_critical_discrepancy or risk_level in ("high", "critical"):
        pub_decision = "block_publication"
        pub_status = "blocked"
        eligible = False
        reasons = list(checks.block_reasons) or ["Blocked due to high/critical risk or critical discrepancy."]
        reasons.extend(r for r in checks.hold_reasons if r not in reasons)
        requires_hr = True
    elif checks.has_mandatory_failure or checks.hold_reasons or not is_low_risk:
        pub_decision = "hold_for_review"
        pub_status = "held"
        eligible = False
        reasons = list(checks.hold_reasons) or ["Held pending resolution of verification or listing prerequisites."]
        requires_hr = bool(checks.requires_human_review or risk_level == "medium" or checks.missing_documents or checks.cv_discrepancies)
    else:
        # Strict check for ALL auto_publish invariants:
        # 1. All mandatory docs verified & completeness passed
        # 2. Cross-verification passed with zero mismatches
        # 3. Zero critical discrepancies
        # 4. Overall risk is LOW (informational or low)
        # 5. All property publication prerequisites satisfied
        # 6. Decision Engine or approved human review allows progression
        pub_decision = "auto_publish"
        pub_status = "unpublished"
        eligible = True
        reasons = [
            f"All mandatory documents verified, completeness='{comp.get('overall_status') if isinstance(comp, Mapping) else 'unknown'}', "
            f"cross-verification='{cv.get('overall_status') if isinstance(cv, Mapping) else 'unknown'}', "
            f"overall risk='{risk_level}' (score={risk_score}), and property publication prerequisites satisfied."
        ]
        requires_hr = False if last_rev_action != "reject" else True

    evidence = {
        "verification_id": state.get("verification_id"),
        "job_id": state.get("job_id"),
        "thread_id": state.get("thread_id"),
        "classification_count": len(state.get("classification_results") or []),
        "ocr_count": len(state.get("ocr_results") or []),
        "completeness_status": comp.get("overall_status") if isinstance(comp, Mapping) else None,
        "cross_verification_status": cv.get("overall_status") if isinstance(cv, Mapping) else None,
        "cross_verification_mismatches": cv.get("mismatches") if isinstance(cv, Mapping) else None,
        "risk_level": risk_level,
        "risk_score": risk_score,
        "decision_action": dec.get("selected_action") if isinstance(dec, Mapping) else None,
        "reviewer_action": last_rev_action,
        "prerequisites_satisfied": bool(
            isinstance(state.get("property_publication_prerequisites"), Mapping)
            and state["property_publication_prerequisites"].get("prerequisites_satisfied")
        ),
        "failed_checks": list(checks.failed_checks),
    }

    risk_summary = {
        "overall_risk_level": risk_level,
        "risk_score": risk_score if isinstance(risk, Mapping) else None,
        "document_verification_results": checks.doc_results,
        "missing_documents": checks.missing_documents,
        "failed_checks": checks.failed_checks,
        "cross_verification_discrepancies": checks.cv_discrepancies,
        "publication_decision": pub_decision,
        "decision_reasons": reasons,
        "recommended_actions": checks.recommendations,
        "requires_human_review": requires_hr,
        "current_publication_status": pub_status,
    }

    return PublicationEvaluationResult(
        publication_decision=pub_decision,
        eligible_for_auto_publish=eligible,
        requires_human_review=requires_hr,
        current_publication_status=pub_status,
        decision_reasons=reasons,
        failed_checks=checks.failed_checks,
        missing_documents=checks.missing_documents,
        cross_verification_discrepancies=checks.cv_discrepancies,
        recommended_actions=checks.recommendations,
        risk_summary=risk_summary,
        publication_evidence=evidence,
    )
