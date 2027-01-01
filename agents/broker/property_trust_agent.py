"""Broker Phase 4: Read-Only Property Trust Intelligence Agent & LangGraph Workflow."""

from __future__ import annotations

from datetime import datetime, timezone
import json
import logging
import re
from typing import Any, Literal, Mapping, NotRequired, Optional, Sequence, TypedDict

from dotenv import load_dotenv
from langchain_openai import ChatOpenAI
from langgraph.graph import END, START, StateGraph
from pydantic import ValidationError

from agents.broker.security import (
    inspect_broker_prompt_injection,
    redact_broker_pii,
    sanitize_broker_error,
)
from agents.llm_config import (
    create_groq_llm,
    invoke_structured_with_json_mode_fallback,
)
from prompts.broker_property_trust_prompt import (
    BROKER_PROPERTY_TRUST_PROMPT_VERSION,
    build_property_trust_messages,
)
from schemas.broker_schema import (
    BrokerAIConfigurationError,
    BrokerAIError,
    BrokerAIExecutionError,
    BrokerAIValidationError,
)
from schemas.property_trust_schema import (
    PROPERTY_TRUST_DISCLAIMER,
    MarketingReadinessStatus,
    PropertyTrustInput,
    PropertyTrustLLMOutput,
    PropertyTrustResult,
    TrustIssueDetail,
    TrustRiskSeverity,
    TrustRiskSummary,
    TrustVerificationItem,
)

logger = logging.getLogger(__name__)

_SEVERITY_RANK: dict[TrustRiskSeverity, int] = {
    "CRITICAL": 5,
    "HIGH": 4,
    "MEDIUM": 3,
    "LOW": 2,
    "INFORMATIONAL": 1,
}

_JSON_FENCE_RE = re.compile(r"```(?:json)?\s*(\{.*?\})\s*```", re.DOTALL | re.IGNORECASE)
_UNSUPPORTED_LEGAL_CLAIM_RE = re.compile(
    r"\b(?:legally\s+(?:verified|guaranteed|established|approved|safe)|"
    r"title\s+is\s+(?:guaranteed|confirmed\s+valid)|"
    r"ownership\s+is\s+(?:legally\s+)?(?:guaranteed|proven|established)|"
    r"dld\s+officially\s+approved)\b",
    re.I,
)


def _create_groq_llm() -> Any:
    """Reuse centralized PropVerse Groq LLM factory."""
    return create_groq_llm(
        error_cls=BrokerAIConfigurationError,
        dotenv_loader=load_dotenv,
        chat_openai_cls=ChatOpenAI,
    )


def _parse_sort_dt(ts: Optional[str]) -> datetime:
    if not ts:
        return datetime.min.replace(tzinfo=timezone.utc)
    return datetime.fromisoformat(ts.replace("Z", "+00:00"))


def select_latest_verification_run(
    verification_data: PropertyTrustInput | Mapping[str, Any] | Sequence[PropertyTrustInput | Mapping[str, Any]],
) -> tuple[PropertyTrustInput, list[str]]:
    """Select the newest authoritative verification run from one or multiple runs."""
    warnings: list[str] = []

    if isinstance(verification_data, Mapping) and "verification_runs" in verification_data:
        runs_raw = verification_data.get("verification_runs")
        if not isinstance(runs_raw, Sequence) or isinstance(runs_raw, (str, bytes)):
            raise BrokerAIValidationError("`verification_runs` must be a list of verification run records.")
        verification_data = runs_raw  # type: ignore[assignment]

    if isinstance(verification_data, Sequence) and not isinstance(verification_data, (str, bytes, bytearray)):
        if len(verification_data) == 0:
            raise BrokerAIValidationError("Verification runs sequence cannot be empty.")
        validated_runs = [
            item if isinstance(item, PropertyTrustInput) else PropertyTrustInput.model_validate(item)
            for item in verification_data
        ]
        prop_ids = {r.property_id for r in validated_runs}
        if len(prop_ids) > 1:
            raise BrokerAIValidationError(
                "All verification runs in a batch must reference the same property_id."
            )
        if len(validated_runs) == 1:
            return validated_runs[0], warnings

        def _sort_key(indexed_run: tuple[int, PropertyTrustInput]) -> tuple[int, datetime, int, int]:
            idx, run = indexed_run
            not_superseded = 0 if run.superseded_by_run_id else 1
            has_ts = 1 if run.verification_timestamp else 0
            ts_val = _parse_sort_dt(run.verification_timestamp)
            explicit_latest = 1 if run.is_latest is True else (-1 if run.is_latest is False else 0)
            # Timestamp priority strictly dominates manual flags when a newer timestamp exists
            return (has_ts, ts_val, not_superseded + explicit_latest, idx)

        ranked = sorted(enumerate(validated_runs), key=_sort_key, reverse=True)
        chosen = ranked[0][1]
        warnings.append(
            f"Evaluated {len(validated_runs)} verification runs; selected latest authoritative run "
            f"'{chosen.verification_run_id or 'unnumbered'}'."
        )
        return chosen, warnings

    if isinstance(verification_data, PropertyTrustInput):
        return verification_data, warnings
    if isinstance(verification_data, Mapping):
        return PropertyTrustInput.model_validate(verification_data), warnings
    raise BrokerAIValidationError("verification_data must be a mapping, PropertyTrustInput, or list of runs.")


def _normalize_source_status(src: PropertyTrustInput) -> Literal[
    "completed", "pending", "failed", "requires_review", "unavailable"
]:
    raw = (src.verification_status or "").strip().lower()
    if not raw:
        if (
            not src.verification_run_id
            and not src.document_verification_results
            and not src.pending_documents
            and not src.failed_verifications
            and not src.identified_issues
        ):
            return "unavailable"
        return "pending"

    if raw in {"unavailable", "missing", "none", "not_found", "not_started"}:
        return "unavailable"
    if raw in {"failed", "error", "rejected", "blocked", "block_publication"}:
        return "failed"
    if raw in {
        "hold_for_review",
        "held",
        "awaiting_human_review",
        "requires_review",
        "manual_review_required",
        "needs_review",
    }:
        return "requires_review"
    if raw in {"pending", "running", "in_progress", "queued", "processing", "incomplete", "partial"}:
        return "pending"
    if raw in {"completed", "verified", "passed", "approved", "auto_publish", "published"}:
        return "completed"
    return "requires_review"


def _normalize_severity(raw: Optional[str], text_hint: str = "") -> TrustRiskSeverity:
    val = (raw or "").strip().upper()
    if val in _SEVERITY_RANK:
        return val  # type: ignore[return-value]
    if val in {"WARN", "WARNING"}:
        return "MEDIUM"
    if val in {"INFO"}:
        return "INFORMATIONAL"

    low = text_hint.lower()
    if any(k in low for k in ("critical", "forged", "tamper", "expired deed", "ownership mismatch", "blocked")):
        return "CRITICAL"
    if any(k in low for k in ("mismatch", "discrepancy", "failed", "missing mandatory", "high risk", "expired")):
        return "HIGH"
    if any(k in low for k in ("unreadable", "incomplete", "uncertain", "warning", "review", "partial")):
        return "MEDIUM"
    if any(k in low for k in ("minor", "low risk", "optional")):
        return "LOW"
    return "INFORMATIONAL"


def _to_item_model(raw: Any, *, idx: int, default_status: str, prefix: str) -> TrustVerificationItem:
    if isinstance(raw, str):
        clean_text, _ = redact_broker_pii(raw)
        return TrustVerificationItem(
            item_id=None,
            document_type=clean_text[:120],
            status=default_status,
            reason=clean_text,
            source_reference=f"{prefix}[{idx}]",
            requires_human_review=default_status in {"requires_human_review", "failed", "incomplete"},
        )
    doc_id = raw.get("document_id") or raw.get("item_id") or raw.get("id")
    doc_type = raw.get("document_type") or raw.get("type") or raw.get("name")
    status = str(raw.get("status") or default_status)
    reason_raw = raw.get("reason") or raw.get("message") or raw.get("detail")
    reason, _ = redact_broker_pii(str(reason_raw)) if reason_raw else (None, False)
    req_review = bool(
        raw.get("requires_human_review")
        or raw.get("human_review_required")
        or status.lower() in {"requires_human_review", "hold_for_review", "uncertain", "unreadable", "failed"}
    )
    return TrustVerificationItem(
        item_id=str(doc_id) if doc_id is not None else None,
        document_type=str(doc_type) if doc_type is not None else None,
        status=status,
        reason=reason,
        source_reference=f"{prefix}:{doc_id}" if doc_id is not None else f"{prefix}[{idx}]",
        requires_human_review=req_review,
    )


def _recover_trust_llm_output(raw: Any) -> Optional[PropertyTrustLLMOutput]:
    if isinstance(raw, PropertyTrustLLMOutput):
        return raw
    if isinstance(raw, dict):
        return PropertyTrustLLMOutput.model_validate(raw)
    content = getattr(raw, "content", None)
    if isinstance(content, str) and content.strip():
        text = content.strip()
        fence = _JSON_FENCE_RE.search(text)
        if fence:
            text = fence.group(1).strip()
        parsed = json.loads(text)
        return PropertyTrustLLMOutput.model_validate(parsed)
    return None


def _invoke_trust_llm_with_retries(
    *,
    llm: Optional[Any],
    summary_payload: Mapping[str, Any],
    sanitized_notes: str,
    max_retries: int = 2,
) -> tuple[PropertyTrustLLMOutput, int]:
    messages = build_property_trust_messages(
        authoritative_summary_payload=summary_payload,
        sanitized_source_notes=sanitized_notes,
    )
    client = llm if llm is not None else _create_groq_llm()

    last_exc: Optional[Exception] = None
    attempts = 0
    for attempt in range(1, max_retries + 2):
        attempts = attempt
        try:
            raw = invoke_structured_with_json_mode_fallback(
                client,
                PropertyTrustLLMOutput,
                messages,
                logger=logger,
            )
            recovered = _recover_trust_llm_output(raw)
            if recovered is not None:
                return recovered, attempts
            raise BrokerAIExecutionError("LLM returned unexpected empty structured output.")
        except BrokerAIConfigurationError:
            raise
        except Exception as exc:
            last_exc = exc
            if attempt <= max_retries:
                continue
    raise BrokerAIExecutionError(
        f"Property Trust LLM summarization failed after {attempts} attempt(s): "
        f"{sanitize_broker_error(str(last_exc or 'unknown error'))}"
    ) from last_exc


class _PropertyTrustWorkflowState(TypedDict):
    source_input: PropertyTrustInput
    use_mock: bool
    llm: Optional[Any]
    max_retries: int
    warnings: list[str]
    normalized_state: NotRequired[Literal["completed", "pending", "failed", "requires_review", "unavailable"]]
    pending_verifications: NotRequired[list[TrustVerificationItem]]
    verified_items: NotRequired[list[TrustVerificationItem]]
    failed_items: NotRequired[list[TrustVerificationItem]]
    identified_issues: NotRequired[list[TrustIssueDetail]]
    risk_summary: NotRequired[TrustRiskSummary]
    marketing_readiness: NotRequired[MarketingReadinessStatus]
    readiness_reason: NotRequired[str]
    recommended_broker_actions: NotRequired[list[str]]
    human_review_required: NotRequired[bool]
    llm_attempts: NotRequired[int]
    visited_nodes: NotRequired[list[str]]
    result: NotRequired[PropertyTrustResult]


def _node_validate_input(state: _PropertyTrustWorkflowState) -> dict[str, Any]:
    src = state["source_input"]
    warnings = list(state.get("warnings", []))

    raw_dump = json.dumps(src.model_dump(), default=str)
    if inspect_broker_prompt_injection(raw_dump):
        warnings.append("Untrusted instruction-like content detected and isolated in source payload.")

    return {
        "warnings": warnings,
        "visited_nodes": ["validate_input"],
    }


def _node_validate_source_status(state: _PropertyTrustWorkflowState) -> dict[str, Any]:
    src = state["source_input"]
    warnings = list(state.get("warnings", []))
    norm = _normalize_source_status(src)

    if norm == "unavailable":
        warnings.append("No authoritative verification record is available for this property.")

    return {
        "normalized_state": norm,
        "warnings": warnings,
        "visited_nodes": [*state.get("visited_nodes", []), "validate_source_status"],
    }


def _node_identify_pending_verifications(state: _PropertyTrustWorkflowState) -> dict[str, Any]:
    src = state["source_input"]
    pending: list[TrustVerificationItem] = []
    verified: list[TrustVerificationItem] = []
    failed: list[TrustVerificationItem] = []

    for idx, raw_p in enumerate(src.pending_documents):
        pending.append(
            _to_item_model(raw_p, idx=idx, default_status="pending_verification", prefix="pending_documents")
        )

    for idx, raw_f in enumerate(src.failed_verifications):
        failed.append(
            _to_item_model(raw_f, idx=idx, default_status="failed", prefix="failed_verifications")
        )

    for idx, doc in enumerate(src.document_verification_results):
        doc_status = str(
            doc.get("status")
            or doc.get("classification_status")
            or doc.get("ocr_status")
            or "unknown"
        ).strip().lower()
        item = _to_item_model(
            doc,
            idx=idx,
            default_status=doc_status,
            prefix="document_verification_results",
        )
        sec_flags = doc.get("security_flags") or []
        if doc_status in {"failed", "error", "rejected", "unreadable", "invalid"} or sec_flags:
            item.requires_human_review = True
            failed.append(item)
        elif doc_status in {
            "pending",
            "pending_upload",
            "missing",
            "incomplete",
            "running",
            "uncertain",
            "requires_manual_review",
            "needs_review",
            "unknown",
        } or item.requires_human_review:
            pending.append(item)
        elif doc_status in {"verified", "completed", "passed", "matched", "classified"}:
            verified.append(item)
        else:
            pending.append(item)

    if isinstance(src.existing_risk_indicators, Mapping):
        for idx, mdoc in enumerate(src.existing_risk_indicators.get("missing_documents") or []):
            pending.append(
                _to_item_model(
                    mdoc,
                    idx=idx,
                    default_status="missing_document",
                    prefix="existing_risk_indicators.missing_documents",
                )
            )

    return {
        "pending_verifications": pending,
        "verified_items": verified,
        "failed_items": failed,
        "visited_nodes": [*state.get("visited_nodes", []), "identify_pending_verifications"],
    }


def _node_summarise_existing_issues(state: _PropertyTrustWorkflowState) -> dict[str, Any]:
    src = state["source_input"]
    issues: list[TrustIssueDetail] = []

    for idx, raw_issue in enumerate(src.identified_issues):
        if isinstance(raw_issue, str):
            clean, _ = redact_broker_pii(raw_issue)
            sev = _normalize_severity(None, clean)
            issues.append(
                TrustIssueDetail(
                    issue_id=f"issue-{idx + 1}",
                    title=clean[:200],
                    severity=sev,
                    source_reported_risk=clean,
                    explanation=f"Source verification reported: {clean}",
                    human_review_required=sev in {"CRITICAL", "HIGH", "MEDIUM"},
                    source_reference=f"identified_issues[{idx}]",
                )
            )
        else:
            title_raw = raw_issue.get("title") or raw_issue.get("issue") or raw_issue.get("description") or f"Verification Issue #{idx + 1}"
            title, _ = redact_broker_pii(str(title_raw))
            desc_raw = raw_issue.get("description") or raw_issue.get("reason") or title
            desc, _ = redact_broker_pii(str(desc_raw))
            sev = _normalize_severity(raw_issue.get("severity"), f"{title} {desc}")
            missing_note_raw = raw_issue.get("missing_information")
            missing_note, _ = redact_broker_pii(str(missing_note_raw)) if missing_note_raw else (None, False)
            issues.append(
                TrustIssueDetail(
                    issue_id=str(raw_issue.get("issue_id") or raw_issue.get("finding_id") or f"issue-{idx + 1}"),
                    title=title[:240],
                    severity=sev,
                    source_reported_risk=desc[:500],
                    explanation=f"Reported by Owner verification run: {desc[:500]}",
                    missing_information_note=missing_note,
                    human_review_required=bool(
                        raw_issue.get("human_review_required") or sev in {"CRITICAL", "HIGH", "MEDIUM"}
                    ),
                    source_reference=str(raw_issue.get("source_reference") or f"identified_issues[{idx}]"),
                )
            )

    # Include discrepancies / findings inside existing_risk_indicators if not already listed
    indicators = src.existing_risk_indicators
    if isinstance(indicators, Mapping):
        for idx, finding in enumerate(indicators.get("risk_findings") or []):
            if isinstance(finding, Mapping):
                title, _ = redact_broker_pii(str(finding.get("title") or finding.get("rule_id") or f"Risk Finding #{idx + 1}"))
                desc, _ = redact_broker_pii(str(finding.get("description") or finding.get("explanation") or title))
                sev = _normalize_severity(finding.get("severity"), f"{title} {desc}")
                issues.append(
                    TrustIssueDetail(
                        issue_id=str(finding.get("finding_id") or f"risk-finding-{idx + 1}"),
                        title=title[:240],
                        severity=sev,
                        source_reported_risk=desc[:500],
                        explanation=f"Source risk indicator: {desc[:500]}",
                        human_review_required=bool(
                            finding.get("human_review_required") or sev in {"CRITICAL", "HIGH", "MEDIUM"}
                        ),
                        source_reference=f"existing_risk_indicators.risk_findings[{idx}]",
                    )
                )
        for idx, disc in enumerate(indicators.get("cross_verification_discrepancies") or []):
            desc_str = json.dumps(disc, default=str) if isinstance(disc, Mapping) else str(disc)
            clean_d, _ = redact_broker_pii(desc_str)
            issues.append(
                TrustIssueDetail(
                    issue_id=f"cv-discrepancy-{idx + 1}",
                    title="Cross-verification discrepancy detected",
                    severity=_normalize_severity(
                        disc.get("severity") if isinstance(disc, Mapping) else None,
                        clean_d,
                    ),
                    source_reported_risk=clean_d[:500],
                    explanation="Cross-document verification reported a discrepancy requiring review.",
                    human_review_required=True,
                    source_reference=f"existing_risk_indicators.cross_verification_discrepancies[{idx}]",
                )
            )
    elif isinstance(indicators, list):
        for idx, ind in enumerate(indicators):
            clean_i, _ = redact_broker_pii(str(ind))
            sev = _normalize_severity(None, clean_i)
            issues.append(
                TrustIssueDetail(
                    issue_id=f"risk-ind-{idx + 1}",
                    title=clean_i[:200],
                    severity=sev,
                    source_reported_risk=clean_i,
                    explanation=f"Source risk indicator: {clean_i}",
                    human_review_required=sev in {"CRITICAL", "HIGH", "MEDIUM"},
                    source_reference=f"existing_risk_indicators[{idx}]",
                )
            )

    return {
        "identified_issues": issues,
        "visited_nodes": [*state.get("visited_nodes", []), "summarise_existing_issues"],
    }


def _node_categorise_source_reported_risks(state: _PropertyTrustWorkflowState) -> dict[str, Any]:
    src = state["source_input"]
    issues = state["identified_issues"]
    pending = state["pending_verifications"]
    failed = state["failed_items"]
    norm_state = state["normalized_state"]

    counts: dict[TrustRiskSeverity, int] = {
        "CRITICAL": 0,
        "HIGH": 0,
        "MEDIUM": 0,
        "LOW": 0,
        "INFORMATIONAL": 0,
    }
    for iss in issues:
        counts[iss.severity] += 1

    highest: Optional[TrustRiskSeverity] = None
    best_rank = 0
    for sev, cnt in counts.items():
        if cnt > 0 and _SEVERITY_RANK[sev] > best_rank:
            best_rank = _SEVERITY_RANK[sev]
            highest = sev

    source_reported_risks = [iss.source_reported_risk for iss in issues]
    if isinstance(src.existing_risk_indicators, Mapping):
        lvl = src.existing_risk_indicators.get("overall_risk_level") or src.existing_risk_indicators.get("risk_level")
        if isinstance(lvl, str) and lvl.strip():
            norm_lvl = _normalize_severity(lvl, lvl)
            if _SEVERITY_RANK[norm_lvl] > best_rank:
                best_rank = _SEVERITY_RANK[norm_lvl]
                highest = norm_lvl
            lvl_note = f"Source overall risk level: {lvl.strip().upper()}"
            if lvl_note not in source_reported_risks:
                source_reported_risks.insert(0, lvl_note)

    missing_info: list[str] = []
    if norm_state == "unavailable":
        missing_info.append("No authoritative verification run or document status available.")
    for p in pending:
        label = p.document_type or p.item_id or p.source_reference
        missing_info.append(f"Pending/incomplete verification: {label} ({p.status})")

    human_review_req = bool(
        src.human_review_required
        or norm_state in {"requires_review", "failed", "unavailable"}
        or failed
        or any(p.requires_human_review for p in pending)
        or any(i.human_review_required for i in issues)
        or (
            isinstance(src.existing_risk_indicators, Mapping)
            and bool(src.existing_risk_indicators.get("human_review_required"))
        )
    )

    if norm_state == "unavailable":
        ai_expl = "Verification records are unavailable; broker cannot assume legal readiness until Owner verification runs."
    elif failed or issues:
        ai_expl = (
            f"Source verification reported {len(failed)} failed check(s), {len(pending)} pending item(s), "
            f"and {len(issues)} issue(s) (highest severity: {highest or 'INFORMATIONAL'})."
        )
    elif pending:
        ai_expl = f"Verification is still in progress or awaiting {len(pending)} pending item(s)."
    else:
        ai_expl = "Latest Owner verification run completed without reported failures, pending items, or risk blockers."

    summary = TrustRiskSummary(
        source_reported_risks=source_reported_risks,
        severity_counts=counts,
        highest_severity=highest,
        ai_generated_explanation=ai_expl,
        missing_information=missing_info,
        human_review_required=human_review_req,
    )
    return {
        "risk_summary": summary,
        "human_review_required": human_review_req,
        "visited_nodes": [*state.get("visited_nodes", []), "categorise_source_reported_risks"],
    }


def _node_evaluate_marketing_readiness(state: _PropertyTrustWorkflowState) -> dict[str, Any]:
    src = state["source_input"]
    norm_state = state["normalized_state"]
    pending = state["pending_verifications"]
    failed = state["failed_items"]
    issues = state["identified_issues"]
    summary = state["risk_summary"]
    warnings = list(state.get("warnings", []))
    visited = [*state.get("visited_nodes", []), "evaluate_marketing_readiness"]

    has_critical = summary.severity_counts.get("CRITICAL", 0) > 0
    has_review_issues = (
        summary.severity_counts.get("HIGH", 0) > 0
        or summary.severity_counts.get("MEDIUM", 0) > 0
        or any(i.human_review_required for i in issues)
    )

    # Strict precedence rules: never treat unavailable/pending/failed as completed
    if norm_state == "unavailable":
        readiness: MarketingReadinessStatus = "VERIFICATION_UNAVAILABLE"
        reason = "No completed or in-progress verification records were supplied for this property."
        actions = [
            "Request the Property Owner to initiate document verification before marketing.",
            "Do not represent verification or title status as cleared to prospective clients.",
        ]
    elif norm_state == "failed" or failed or has_critical:
        readiness = "NOT_READY"
        reason = (
            f"Verification has {len(failed)} failed check(s)"
            + (" and critical source-reported issue(s)." if has_critical else " preventing marketing readiness.")
        )
        actions = [
            "Pause marketing promotion until Owner resolves failed checks and re-runs verification.",
            "Escalate critical/failed findings for Owner correction and human review.",
        ]
    elif norm_state == "requires_review" or summary.human_review_required or has_review_issues:
        readiness = "REQUIRES_HUMAN_REVIEW"
        reason = "Source verification flagged items requiring human/compliance review before clearing marketing."
        actions = [
            "Review flagged discrepancies or open issues with Owner and compliance team.",
            "Wait for an updated completed verification run before marketing as verified.",
        ]
    elif norm_state == "pending" or pending:
        readiness = "PENDING_VERIFICATION"
        reason = f"Owner verification is incomplete with {len(pending)} pending document/verification item(s)."
        actions = [
            "Monitor pending verification items until all mandatory checks complete.",
            "Inform prospective clients that document verification is still pending if enquiring.",
        ]
    else:
        readiness = "READY_FOR_REVIEW"
        reason = "Latest Owner verification run finished cleanly with no reported failures or pending items; ready for broker review."
        actions = [
            "Proceed with broker marketing review in accordance with Owner instructions and local regulations.",
            "Ensure independent legal/DLD conveyancing verification accompanies any formal offer or transaction.",
        ]

    # Optional LLM narrative summarization ONLY (never overrides readiness, statuses, or disclaimer)
    llm_attempts = 0
    if not state["use_mock"]:
        payload = {
            "property_id": src.property_id,
            "verification_run_id": src.verification_run_id,
            "source_verification_status": src.verification_status or "unavailable",
            "marketing_readiness": readiness,
            "deterministic_reason": reason,
            "pending_count": len(pending),
            "failed_count": len(failed),
            "issues": [{"title": i.title, "severity": i.severity} for i in issues[:20]],
            "human_review_required": summary.human_review_required,
        }
        notes = " | ".join(summary.source_reported_risks[:10])
        llm_out, llm_attempts = _invoke_trust_llm_with_retries(
            llm=state.get("llm"),
            summary_payload=payload,
            sanitized_notes=notes,
            max_retries=state.get("max_retries", 2),
        )
        narrative, _ = redact_broker_pii(llm_out.narrative_summary)
        expl, _ = (
            redact_broker_pii(llm_out.readiness_explanation)
            if llm_out.readiness_explanation
            else (None, False)
        )
        if _UNSUPPORTED_LEGAL_CLAIM_RE.search(narrative) or (
            expl and _UNSUPPORTED_LEGAL_CLAIM_RE.search(expl)
        ):
            warnings.append(
                "LLM narrative contained unsupported legal ownership guarantee wording and was replaced with grounded summary."
            )
        else:
            summary = TrustRiskSummary(
                source_reported_risks=summary.source_reported_risks,
                severity_counts=summary.severity_counts,
                highest_severity=summary.highest_severity,
                ai_generated_explanation=narrative,
                missing_information=summary.missing_information,
                human_review_required=summary.human_review_required,
            )
            if expl:
                reason = expl[:600]
            if llm_out.broker_guidance_notes:
                cleaned_notes = [redact_broker_pii(n)[0] for n in llm_out.broker_guidance_notes if n.strip()]
                if cleaned_notes:
                    actions = cleaned_notes[:8]

    return {
        "risk_summary": summary,
        "marketing_readiness": readiness,
        "readiness_reason": reason,
        "recommended_broker_actions": actions,
        "human_review_required": summary.human_review_required or readiness in {
            "NOT_READY",
            "REQUIRES_HUMAN_REVIEW",
            "VERIFICATION_UNAVAILABLE",
        },
        "llm_attempts": llm_attempts,
        "warnings": warnings,
        "visited_nodes": visited,
    }


def _node_validate_output(state: _PropertyTrustWorkflowState) -> dict[str, Any]:
    src = state["source_input"]
    visited = [*state.get("visited_nodes", []), "validate_output"]
    proc_status: Literal["completed", "partial_failure", "failed"] = "completed"

    result = PropertyTrustResult(
        property_id=src.property_id,
        verification_run_id=src.verification_run_id,
        source_verification_status=src.verification_status or "unavailable",
        verification_timestamp=src.verification_timestamp,
        pending_verifications=state["pending_verifications"],
        verified_items=state["verified_items"],
        failed_items=state["failed_items"],
        identified_issues=state["identified_issues"],
        risk_summary=state["risk_summary"],
        marketing_readiness=state["marketing_readiness"],
        readiness_reason=state["readiness_reason"],
        recommended_broker_actions=state["recommended_broker_actions"],
        human_review_required=state["human_review_required"],
        disclaimer=PROPERTY_TRUST_DISCLAIMER,
        legal_title_verified=False,
        ownership_legally_established=False,
        processing_status=proc_status,
        warnings=list(state.get("warnings", [])),
        model_metadata={
            "mode": "mock" if state["use_mock"] else "llm",
            "prompt_version": BROKER_PROPERTY_TRUST_PROMPT_VERSION,
            "llm_attempts": state.get("llm_attempts", 0),
            "read_only": True,
            "workflow_nodes": visited,
        },
    )
    return {"result": result, "visited_nodes": visited}


def build_property_trust_graph():
    """Compile the Phase 4 LangGraph StateGraph for Read-Only Property Trust Intelligence."""
    graph = StateGraph(_PropertyTrustWorkflowState)
    graph.add_node("validate_input", _node_validate_input)
    graph.add_node("validate_source_status", _node_validate_source_status)
    graph.add_node("identify_pending_verifications", _node_identify_pending_verifications)
    graph.add_node("summarise_existing_issues", _node_summarise_existing_issues)
    graph.add_node("categorise_source_reported_risks", _node_categorise_source_reported_risks)
    graph.add_node("evaluate_marketing_readiness", _node_evaluate_marketing_readiness)
    graph.add_node("validate_output", _node_validate_output)

    graph.add_edge(START, "validate_input")
    graph.add_edge("validate_input", "validate_source_status")
    graph.add_edge("validate_source_status", "identify_pending_verifications")
    graph.add_edge("identify_pending_verifications", "summarise_existing_issues")
    graph.add_edge("summarise_existing_issues", "categorise_source_reported_risks")
    graph.add_edge("categorise_source_reported_risks", "evaluate_marketing_readiness")
    graph.add_edge("evaluate_marketing_readiness", "validate_output")
    graph.add_edge("validate_output", END)
    return graph.compile()


_TRUST_GRAPH = build_property_trust_graph()


def analyze_property_trust(
    verification_data: PropertyTrustInput | Mapping[str, Any] | Sequence[PropertyTrustInput | Mapping[str, Any]],
    *,
    use_mock: bool = False,
    llm: Optional[Any] = None,
    max_retries: int = 2,
) -> PropertyTrustResult:
    """Summarize Owner legal verification readiness for a broker strictly in READ-ONLY mode.

    Accepts either the latest authoritative verification run or a sequence of runs
    (automatically selecting the newest authoritative run by timestamp).
    """
    try:
        latest_run, selection_warnings = select_latest_verification_run(verification_data)
    except ValidationError as exc:
        raise BrokerAIValidationError(
            f"Invalid PropertyTrustInput: {sanitize_broker_error(str(exc))}"
        ) from exc
    except BrokerAIValidationError:
        raise

    try:
        final_state = _TRUST_GRAPH.invoke(
            {
                "source_input": latest_run,
                "use_mock": bool(use_mock),
                "llm": llm,
                "max_retries": max(0, min(int(max_retries), 4)),
                "warnings": selection_warnings,
            }
        )
    except BrokerAIError:
        raise
    except Exception as exc:
        raise BrokerAIExecutionError(
            f"Property Trust workflow failed: {sanitize_broker_error(str(exc))}"
        ) from exc

    return final_state["result"]
