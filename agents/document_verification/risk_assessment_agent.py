"""PROPVERSE AI — Agent 5: Risk Assessment Agent.

Evaluates deterministic, evidence-based verification package risks across 8 domains
by consuming Agents 1–4 structured outputs cleanly without mutating source objects,
duplicating upstream agent execution, leaking PII, or claiming fraud/legal validity.
"""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor, TimeoutError as FutureTimeoutError
from dataclasses import dataclass, field
from datetime import datetime, timezone
import logging
from typing import Any, Mapping, Optional, Sequence

from pydantic import ValidationError

from agents.document_verification.classification_agent import detect_prompt_injection
from agents.document_verification.completeness_agent import _safe_redact
from agents.llm_config import (
    create_groq_llm,
    invoke_structured_with_json_mode_fallback,
)
from prompts.risk_assessment_prompt import build_risk_assistance_messages
from schemas.document_cross_verification_schema import (
    CrossVerificationFinding,
    DocumentCrossVerificationOutput,
)
from schemas.document_schema import DocumentClassificationOutput, DocumentType
from schemas.ocr_schema import OCRDocumentOutput
from schemas.risk_assessment_schema import (
    DEFAULT_RISK_CONFIGURATION_VERSION,
    HumanReviewItem,
    HumanReviewPriority,
    InvalidRiskEvidenceError,
    MAX_EVIDENCE_REFS_PER_FINDING,
    MAX_REVIEW_ITEMS,
    MAX_RISK_FINDINGS,
    MAX_RISK_RULES,
    OverallRiskLevel,
    RiskAssessmentConfiguration,
    RiskAssessmentError,
    RiskAssessmentErrorDetail,
    RiskAssessmentInput,
    RiskAssessmentInputError,
    RiskAssessmentInsufficientEvidenceError,
    RiskAssessmentLLMError,
    RiskAssessmentOutput,
    RiskAssessmentOutputValidationError,
    RiskAssessmentResourceLimitError,
    RiskAssessmentStatus,
    RiskAssessmentSummary,
    RiskAssessmentTimeoutError,
    RiskAssessmentWarning,
    RiskCategory,
    RiskCategoryAssessment,
    RiskConfigurationError,
    RiskEvidenceReference,
    RiskFinding,
    RiskLLMAssistanceOutput,
    RiskRecommendation,
    RiskRule,
    RiskRuleExecutionError,
    RiskScoreBreakdown,
    RiskSeverity,
    SourceTrustedClassification,
    SourceTrustedOCR,
    UnsupportedRiskCategoryError,
)

logger = logging.getLogger(__name__)

_SEVERITY_ORDER: dict[RiskSeverity, int] = {
    "informational": 0,
    "low": 1,
    "medium": 2,
    "high": 3,
    "critical": 4,
}


# ---------------------------------------------------------------------------
# Configurable Default Risk Ruleset
# ---------------------------------------------------------------------------

def get_default_risk_rules(
    configuration_version: str = DEFAULT_RISK_CONFIGURATION_VERSION,
) -> list[RiskRule]:
    """Return configurable baseline deterministic risk rules across all 8 categories."""
    ver = configuration_version
    return [
        # Identity Risks
        RiskRule(
            rule_id="RSK-ID-001",
            rule_name="Critical Identity Identifier Conflict",
            category="identity",
            description="Conflicting Emirates ID, Passport number, or Date of Birth across documents.",
            trigger_conditions={"signal": "cv_identity_mismatch"},
            severity="critical",
            weight=1.3,
            recommended_action="Escalate conflicting identity references for authoritative manual identity review.",
            rule_priority=10,
            configuration_version=ver,
        ),
        RiskRule(
            rule_id="RSK-ID-002",
            rule_name="Uncertain Identity Name or Nationality",
            category="identity",
            description="Uncertain name abbreviation, cross-script name variation, or conflicting nationality/gender.",
            trigger_conditions={"signal": "cv_identity_uncertain_or_non_id_mismatch"},
            severity="medium",
            weight=1.0,
            recommended_action="Request clarification or official supporting identification for name/nationality discrepancy.",
            rule_priority=30,
            configuration_version=ver,
        ),
        # Property Risks
        RiskRule(
            rule_id="RSK-PROP-001",
            rule_name="Critical Property Title / Oqood Contradiction",
            category="property",
            description="Direct conflict involving primary Title Deed number or Oqood reference.",
            trigger_conditions={"signal": "cv_property_critical_mismatch"},
            severity="critical",
            weight=1.3,
            recommended_action="Escalate primary title deed or Oqood conflict and verify property reference against an authoritative source.",
            rule_priority=10,
            configuration_version=ver,
        ),
        RiskRule(
            rule_id="RSK-PROP-002",
            rule_name="Property Reference, Location, or Area Discrepancy",
            category="property",
            description="Conflicting plot/unit/building/community identifier or property area outside configured tolerance.",
            trigger_conditions={"signal": "cv_property_mismatch"},
            severity="high",
            weight=1.1,
            recommended_action="Verify conflicting plot, unit, community, or area measurement against authoritative property plans.",
            rule_priority=20,
            configuration_version=ver,
        ),
        RiskRule(
            rule_id="RSK-PROP-003",
            rule_name="Uncertain Property Location Alias or Tolerance Variation",
            category="property",
            description="Unconfigured spelling variation in building/location or minor area tolerance difference.",
            trigger_conditions={"signal": "cv_property_uncertain"},
            severity="medium",
            weight=0.8,
            recommended_action="Confirm location spelling variation or area difference during manual review.",
            rule_priority=40,
            configuration_version=ver,
        ),
        # Ownership Risks
        RiskRule(
            rule_id="RSK-OWN-001",
            rule_name="Role-Aware Ownership Conflict",
            category="ownership",
            description="Conflicting registered owner name or ownership share percentage across ownership records.",
            trigger_conditions={"signal": "cv_ownership_mismatch"},
            severity="high",
            weight=1.2,
            recommended_action="Refer ownership name or share inconsistency to a qualified reviewer.",
            rule_priority=20,
            configuration_version=ver,
        ),
        RiskRule(
            rule_id="RSK-OWN-002",
            rule_name="Uncertain or Missing Ownership Attribution",
            category="ownership",
            description="Owner attribution uncertain or ownership requirement unsatisfied.",
            trigger_conditions={"signal": "cv_ownership_uncertain"},
            severity="medium",
            weight=0.9,
            recommended_action="Request clarification on owner name variation or supporting ownership proof.",
            rule_priority=40,
            configuration_version=ver,
        ),
        # Financial Risks
        RiskRule(
            rule_id="RSK-FIN-001",
            rule_name="Financial Amount or Currency Inconsistency",
            category="financial",
            description="Conflicting purchase price, mortgage liability, or mismatched currency without conversion policy.",
            trigger_conditions={"signal": "cv_financial_mismatch"},
            severity="high",
            weight=1.1,
            recommended_action="Obtain mortgage or purchase amount clarification and reconcile currency differences.",
            rule_priority=25,
            configuration_version=ver,
        ),
        RiskRule(
            rule_id="RSK-FIN-002",
            rule_name="Uncertain Financial Information",
            category="financial",
            description="Missing currency specification or uncertain numeric financial figure.",
            trigger_conditions={"signal": "cv_financial_uncertain"},
            severity="medium",
            weight=0.8,
            recommended_action="Confirm missing currency or unverified financial terms before proceeding.",
            rule_priority=45,
            configuration_version=ver,
        ),
        # Transaction Risks
        RiskRule(
            rule_id="RSK-TXN-001",
            rule_name="Conflicting Transaction or Validity Dates",
            category="transaction",
            description="Conflicting contract, registration, or validity dates across matching transaction document types.",
            trigger_conditions={"signal": "cv_date_mismatch"},
            severity="high",
            weight=1.0,
            recommended_action="Verify conflicting transaction dates against original signed agreements.",
            rule_priority=25,
            configuration_version=ver,
        ),
        RiskRule(
            rule_id="RSK-TXN-002",
            rule_name="Ambiguous Date or Unresolved Transaction Review",
            category="transaction",
            description="Ambiguous transaction/validity date format requiring explicit verification.",
            trigger_conditions={"signal": "cv_date_uncertain"},
            severity="medium",
            weight=0.8,
            recommended_action="Clarify ambiguous numeric date formatting with explicit calendar documentation.",
            rule_priority=50,
            configuration_version=ver,
        ),
        # Document Risks
        RiskRule(
            rule_id="RSK-DOC-001",
            rule_name="Expired Submitted Document",
            category="document",
            description="One or more identity or time-bound documents expired prior to evaluation_date.",
            trigger_conditions={"signal": "expired_documents"},
            severity="high",
            weight=1.1,
            recommended_action="Request an updated, currently valid identity or transfer document.",
            rule_priority=20,
            configuration_version=ver,
        ),
        RiskRule(
            rule_id="RSK-DOC-002",
            rule_name="Duplicate Document References",
            category="document",
            description="Repeated document submissions or duplicate reference fingerprints detected.",
            trigger_conditions={"signal": "duplicate_documents"},
            severity="medium",
            weight=0.9,
            recommended_action="Review duplicate document submissions and confirm authoritative document copy.",
            rule_priority=35,
            configuration_version=ver,
        ),
        RiskRule(
            rule_id="RSK-DOC-003",
            rule_name="Unreadable, Failed, Incomplete, or Unsupported Document",
            category="document",
            description="Submitted document is unreadable, failed OCR/processing, incomplete, or unsupported.",
            trigger_conditions={"signal": "unusable_documents"},
            severity="medium",
            weight=0.9,
            recommended_action="Request a clearer document scan or complete replacement submission.",
            rule_priority=30,
            configuration_version=ver,
        ),
        RiskRule(
            rule_id="RSK-DOC-004",
            rule_name="Untrusted Provenance or Security Flag Raised",
            category="document",
            description="Client-untrusted/external provenance or prompt-injection/filename/magic-byte security flag.",
            trigger_conditions={"signal": "provenance_or_security_flag"},
            severity="low",
            weight=0.8,
            recommended_action="Validate document provenance through trusted AI pipeline or manual inspection.",
            rule_priority=55,
            configuration_version=ver,
        ),
        # Compliance / Configured Requirement Risks
        RiskRule(
            rule_id="RSK-CMP-001",
            rule_name="Unsatisfied Mandatory Package Requirement",
            category="compliance_requirement",
            description="One or more configured mandatory requirements are missing or unsatisfied.",
            trigger_conditions={"signal": "missing_requirements"},
            severity="medium",
            weight=1.0,
            recommended_action="Request the missing configured supporting document(s) for package completion.",
            rule_priority=30,
            configuration_version=ver,
        ),
        RiskRule(
            rule_id="RSK-CMP-002",
            rule_name="Unresolved Configured Review Requirement",
            category="compliance_requirement",
            description="Configured completeness/cross-verification package requires unresolved human verification.",
            trigger_conditions={"signal": "unresolved_review_requirements"},
            severity="low",
            weight=0.7,
            recommended_action="Complete human review checklist items for unresolved requirements.",
            rule_priority=60,
            configuration_version=ver,
        ),
        # Data Quality Risks (kept clearly separate from high fraud-risk scoring)
        RiskRule(
            rule_id="RSK-DQ-001",
            rule_name="Low Extraction or Classification Confidence",
            category="data_quality",
            description="Low OCR confidence, partial extraction, or low-confidence document classification.",
            trigger_conditions={"signal": "low_confidence_or_quality"},
            severity="low",
            weight=0.8,
            recommended_action="Request a clearer higher-resolution document scan and verify extracted values.",
            rule_priority=65,
            configuration_version=ver,
        ),
    ]


# ---------------------------------------------------------------------------
# Internal Normalized Signal Extractor (Never Mutates Upstream Outputs)
# ---------------------------------------------------------------------------

@dataclass
class _ExtractedSignal:
    signal_code: str
    category: RiskCategory
    dedup_key: str
    title: str
    description: str
    affected_doc_ids: list[str]
    evidence: list[RiskEvidenceReference]
    evidence_confidence: float
    default_severity: RiskSeverity
    human_review: bool
    field_name: Optional[str] = None
    recommended_action_override: Optional[str] = None


@dataclass
class _NormalizedRiskContext:
    trusted_doc_count: int = 0
    untrusted_doc_count: int = 0
    total_doc_count: int = 0
    completeness_present: bool = False
    cross_verif_present: bool = False
    usable_evidence_coverage: float = 0.0
    assessment_confidence: float = 0.0
    signals: list[_ExtractedSignal] = field(default_factory=list)
    warnings: list[RiskAssessmentWarning] = field(default_factory=list)
    errors: list[RiskAssessmentErrorDetail] = field(default_factory=list)


def _map_risk_validation_error(exc: ValidationError) -> RiskAssessmentError:
    for err in exc.errors():
        loc = ".".join(str(p) for p in err.get("loc", ()))
        msg = str(err.get("msg", ""))
        low = msg.lower()
        if "category" in loc and "unsupported" in low:
            return UnsupportedRiskCategoryError(msg)
        if "risk_configuration" in loc or "rules" in loc or "thresholds" in loc:
            return RiskConfigurationError(f"Invalid risk configuration: {msg}")
        if any(tok in low for tok in ("exceeds", "max_length", "too_long", "ceiling")):
            return RiskAssessmentResourceLimitError(f"Resource limit exceeded: {msg}")
        if any(tok in low for tok in ("nan", "infinity", "finite")):
            return InvalidRiskEvidenceError(f"Invalid numeric value: {msg}")
    return RiskAssessmentInputError("Invalid RiskAssessmentInput payload.")


def _validate_and_coerce_risk_input(
    input_data: RiskAssessmentInput | Mapping[str, Any],
) -> RiskAssessmentInput:
    if isinstance(input_data, RiskAssessmentInput):
        return input_data
    if isinstance(input_data, Mapping):
        if "evaluation_date" not in input_data or input_data.get("evaluation_date") is None:
            raise RiskAssessmentInputError(
                "Missing required `evaluation_date` for deterministic risk assessment."
            )
        try:
            return RiskAssessmentInput.model_validate(input_data)
        except ValidationError as exc:
            raise _map_risk_validation_error(exc) from exc
    raise RiskAssessmentInputError("RiskAssessmentInput or mapping payload is required.")


def _build_ev_id(idx: int) -> str:
    return f"EV-{idx:04d}"


def _extract_signals_from_inputs(validated: RiskAssessmentInput) -> _NormalizedRiskContext:
    ctx = _NormalizedRiskContext()
    cfg = validated.risk_configuration
    ev_seq = 1
    doc_ids_seen: set[str] = set()
    confidences: list[float] = []

    def _next_ev(
        *,
        doc_id: Optional[str],
        doc_type: Optional[DocumentType],
        agent: str,
        status: str,
        conf: Optional[float],
        summary: str,
        finding_id: Optional[str] = None,
        field_name: Optional[str] = None,
        page_number: Optional[int] = None,
    ) -> RiskEvidenceReference:
        nonlocal ev_seq
        ev = RiskEvidenceReference(
            evidence_id=_build_ev_id(ev_seq),
            source_document_id=doc_id,
            source_document_type=doc_type,
            source_agent=agent,  # type: ignore[arg-type]
            source_finding_id=finding_id,
            source_field_name=field_name,
            evidence_status=status,
            source_confidence=conf,
            safe_summary=_safe_redact(summary)[:320],
            page_number=page_number,
        )
        ev_seq += 1
        return ev

    # 1. Process OCR results (Agent 2)
    for item in validated.ocr_results:
        if isinstance(item, SourceTrustedOCR):
            ocr = item.ocr_result
            trust = item.source_trust
        else:
            ocr = item
            trust = validated.source_trust_defaults.get(ocr.document_id, "pipeline_generated")

        doc_ids_seen.add(ocr.document_id)
        if trust in ("client_untrusted", "external_unverified"):
            ctx.untrusted_doc_count += 1
            ev = _next_ev(
                doc_id=ocr.document_id,
                doc_type=ocr.classification_result.document_type if ocr.classification_result else None,
                agent="ocr_agent",
                status="untrusted_source",
                conf=ocr.quality_assessment.average_confidence,
                summary=f"OCR result carries non-trusted designation '{trust}'.",
            )
            ctx.signals.append(
                _ExtractedSignal(
                    signal_code="provenance_or_security_flag",
                    category="document",
                    dedup_key=f"provenance:{ocr.document_id}",
                    title="Untrusted Document Provenance",
                    description=f"Document '{ocr.document_id}' source provenance '{trust}' requires independent verification.",
                    affected_doc_ids=[ocr.document_id],
                    evidence=[ev],
                    evidence_confidence=0.80,
                    default_severity="low",
                    human_review=True,
                )
            )
        else:
            ctx.trusted_doc_count += 1

        if ocr.combined_text and detect_prompt_injection(ocr.combined_text):
            ev = _next_ev(
                doc_id=ocr.document_id,
                doc_type=None,
                agent="ocr_agent",
                status="prompt_injection_flagged",
                conf=1.0,
                summary=f"Potential prompt-injection markers flagged in untrusted OCR text for '{ocr.document_id}'.",
            )
            ctx.signals.append(
                _ExtractedSignal(
                    signal_code="provenance_or_security_flag",
                    category="document",
                    dedup_key=f"sec_inj:{ocr.document_id}",
                    title="Untrusted Content Injection Marker Detected",
                    description=f"Suspicious directive pattern flagged inside extracted text of '{ocr.document_id}'.",
                    affected_doc_ids=[ocr.document_id],
                    evidence=[ev],
                    evidence_confidence=0.95,
                    default_severity="low",
                    human_review=True,
                )
            )

        if ocr.processing_status in ("failed", "unreadable", "unsupported") or ocr.quality_assessment.overall_quality == "unreadable":
            ev = _next_ev(
                doc_id=ocr.document_id,
                doc_type=None,
                agent="ocr_agent",
                status=ocr.processing_status,
                conf=ocr.quality_assessment.average_confidence,
                summary=f"OCR processing status '{ocr.processing_status}' ({ocr.quality_assessment.overall_quality}).",
            )
            ctx.signals.append(
                _ExtractedSignal(
                    signal_code="unusable_documents",
                    category="document",
                    dedup_key=f"unusable:{ocr.document_id}",
                    title="Unreadable or Failed OCR Extraction",
                    description=f"Document '{ocr.document_id}' returned OCR status '{ocr.processing_status}'.",
                    affected_doc_ids=[ocr.document_id],
                    evidence=[ev],
                    evidence_confidence=0.90,
                    default_severity="medium",
                    human_review=True,
                )
            )
        elif (
            ocr.quality_assessment.average_confidence < cfg.min_ocr_confidence
            or ocr.processing_status == "partial_success"
            or ocr.quality_assessment.overall_quality == "partially_readable"
        ):
            conf_val = ocr.quality_assessment.average_confidence
            confidences.append(conf_val)
            ev = _next_ev(
                doc_id=ocr.document_id,
                doc_type=None,
                agent="ocr_agent",
                status="low_ocr_quality",
                conf=conf_val,
                summary=f"OCR confidence {conf_val:.2f} / quality '{ocr.quality_assessment.overall_quality}'.",
            )
            ctx.signals.append(
                _ExtractedSignal(
                    signal_code="low_confidence_or_quality",
                    category="data_quality",
                    dedup_key=f"dq_ocr:{ocr.document_id}",
                    title="Degraded OCR Quality or Confidence",
                    description=f"Document '{ocr.document_id}' had reduced OCR confidence ({conf_val:.2f}) or partial page readability.",
                    affected_doc_ids=[ocr.document_id],
                    evidence=[ev],
                    evidence_confidence=max(0.4, 1.0 - conf_val),
                    default_severity="low",
                    human_review=True,
                )
            )
        else:
            confidences.append(ocr.quality_assessment.average_confidence)

    # 2. Process Classification results (Agent 1)
    for item in validated.classification_results:
        if isinstance(item, SourceTrustedClassification):
            clf = item.classification
            trust = item.source_trust
        else:
            clf = item
            trust = validated.source_trust_defaults.get(clf.document_id, "ai_engine_trusted")

        doc_ids_seen.add(clf.document_id)
        if trust in ("client_untrusted", "external_unverified"):
            ctx.untrusted_doc_count += 1
            ev = _next_ev(
                doc_id=clf.document_id,
                doc_type=clf.document_type,
                agent="classification_agent",
                status="untrusted_source",
                conf=clf.confidence_score,
                summary=f"Classification carries non-trusted source designation '{trust}'.",
            )
            ctx.signals.append(
                _ExtractedSignal(
                    signal_code="provenance_or_security_flag",
                    category="document",
                    dedup_key=f"provenance:{clf.document_id}",
                    title="Untrusted Classification Source",
                    description=f"Classification for '{clf.document_id}' was supplied by '{trust}'.",
                    affected_doc_ids=[clf.document_id],
                    evidence=[ev],
                    evidence_confidence=0.80,
                    default_severity="low",
                    human_review=True,
                )
            )
        else:
            ctx.trusted_doc_count += 1

        if clf.classification_status in ("unreadable", "unsupported") or clf.document_type in ("unreadable", "unsupported_file"):
            ev = _next_ev(
                doc_id=clf.document_id,
                doc_type=clf.document_type,
                agent="classification_agent",
                status=clf.classification_status,
                conf=clf.confidence_score,
                summary=f"Classification marked document '{clf.classification_status}' ({clf.document_type}).",
            )
            ctx.signals.append(
                _ExtractedSignal(
                    signal_code="unusable_documents",
                    category="document",
                    dedup_key=f"unusable:{clf.document_id}",
                    title="Unreadable or Unsupported Classified Document",
                    description=f"Document '{clf.document_id}' has status '{clf.classification_status}'.",
                    affected_doc_ids=[clf.document_id],
                    evidence=[ev],
                    evidence_confidence=0.90,
                    default_severity="medium",
                    human_review=True,
                )
            )
        elif clf.confidence_score < cfg.min_classification_confidence or clf.classification_status in ("uncertain", "unknown"):
            confidences.append(clf.confidence_score)
            ev = _next_ev(
                doc_id=clf.document_id,
                doc_type=clf.document_type,
                agent="classification_agent",
                status=clf.classification_status,
                conf=clf.confidence_score,
                summary=f"Low-confidence or uncertain classification ({clf.confidence_score:.2f}, type='{clf.document_type}').",
            )
            ctx.signals.append(
                _ExtractedSignal(
                    signal_code="low_confidence_or_quality",
                    category="data_quality",
                    dedup_key=f"dq_clf:{clf.document_id}",
                    title="Low-Confidence or Uncertain Classification",
                    description=f"Document '{clf.document_id}' classification '{clf.document_type}' had confidence {clf.confidence_score:.2f}.",
                    affected_doc_ids=[clf.document_id],
                    evidence=[ev],
                    evidence_confidence=0.80,
                    default_severity="low",
                    human_review=True,
                )
            )
        else:
            confidences.append(clf.confidence_score)

    # 3. Process Completeness Output (Agent 3)
    comp = validated.completeness_result
    if comp is not None:
        ctx.completeness_present = True
        for da in comp.document_assessments:
            doc_ids_seen.add(da.document_id)
            if da.classification_confidence > 0:
                confidences.append(da.classification_confidence)

        for req_id in comp.missing_requirements:
            ev = _next_ev(
                doc_id=None,
                doc_type=None,
                agent="completeness_agent",
                status="missing_requirement",
                conf=0.95,
                finding_id=req_id,
                summary=f"Configured mandatory requirement '{req_id}' is missing.",
            )
            ctx.signals.append(
                _ExtractedSignal(
                    signal_code="missing_requirements",
                    category="compliance_requirement",
                    dedup_key=f"missing_req:{req_id}",
                    title=f"Missing Required Document ({req_id})",
                    description=f"Configured requirement '{req_id}' was not satisfied by the submitted package.",
                    affected_doc_ids=[],
                    evidence=[ev],
                    evidence_confidence=0.95,
                    default_severity="medium",
                    human_review=True,
                )
            )

        for exp_id in comp.expired_documents:
            ev = _next_ev(
                doc_id=exp_id,
                doc_type=None,
                agent="completeness_agent",
                status="expired",
                conf=0.95,
                summary=f"Submitted document '{exp_id}' expired prior to evaluation_date.",
            )
            ctx.signals.append(
                _ExtractedSignal(
                    signal_code="expired_documents",
                    category="document",
                    dedup_key=f"expired:{exp_id}",
                    title="Expired Supporting Document",
                    description=f"Document '{exp_id}' is expired as of {validated.evaluation_date.isoformat()}.",
                    affected_doc_ids=[exp_id],
                    evidence=[ev],
                    evidence_confidence=0.95,
                    default_severity="high",
                    human_review=True,
                )
            )

        for dgrp in comp.duplicate_documents:
            ev = _next_ev(
                doc_id=dgrp.primary_document_id,
                doc_type=None,
                agent="completeness_agent",
                status="duplicate",
                conf=0.95,
                finding_id=dgrp.group_id,
                summary=dgrp.reason,
            )
            affected = sorted(set(dgrp.document_ids))
            ctx.signals.append(
                _ExtractedSignal(
                    signal_code="duplicate_documents",
                    category="document",
                    dedup_key=f"dup:{':'.join(affected)}",
                    title="Duplicate Document Submission",
                    description=dgrp.reason,
                    affected_doc_ids=affected,
                    evidence=[ev],
                    evidence_confidence=0.95,
                    default_severity="medium",
                    human_review=True,
                )
            )

        for u_id in comp.unreadable_documents:
            ev = _next_ev(
                doc_id=u_id,
                doc_type=None,
                agent="completeness_agent",
                status="unreadable",
                conf=0.90,
                summary=f"Completeness check marked document '{u_id}' unreadable or failed.",
            )
            ctx.signals.append(
                _ExtractedSignal(
                    signal_code="unusable_documents",
                    category="document",
                    dedup_key=f"unusable:{u_id}",
                    title="Unreadable Submitted Document",
                    description=f"Document '{u_id}' could not be reliably read.",
                    affected_doc_ids=[u_id],
                    evidence=[ev],
                    evidence_confidence=0.90,
                    default_severity="medium",
                    human_review=True,
                )
            )

        for inc_id in comp.incomplete_documents:
            ev = _next_ev(
                doc_id=inc_id,
                doc_type=None,
                agent="completeness_agent",
                status="incomplete",
                conf=0.85,
                summary=f"Document '{inc_id}' missing expected required fields.",
            )
            ctx.signals.append(
                _ExtractedSignal(
                    signal_code="unusable_documents",
                    category="document",
                    dedup_key=f"incomplete:{inc_id}",
                    title="Incomplete Document Extraction",
                    description=f"Document '{inc_id}' is missing expected fields for its requirement.",
                    affected_doc_ids=[inc_id],
                    evidence=[ev],
                    evidence_confidence=0.85,
                    default_severity="medium",
                    human_review=True,
                )
            )

        if comp.overall_status == "needs_review" and not (
            comp.missing_requirements or comp.expired_documents or comp.duplicate_documents or comp.unreadable_documents or comp.incomplete_documents
        ):
            ev = _next_ev(
                doc_id=None,
                doc_type=None,
                agent="completeness_agent",
                status="needs_review",
                conf=0.80,
                summary="Upstream completeness evaluation flagged human review.",
            )
            ctx.signals.append(
                _ExtractedSignal(
                    signal_code="unresolved_review_requirements",
                    category="compliance_requirement",
                    dedup_key="cmp_review",
                    title="Unresolved Completeness Review Flag",
                    description="Package completeness requires human verification.",
                    affected_doc_ids=[],
                    evidence=[ev],
                    evidence_confidence=0.80,
                    default_severity="low",
                    human_review=True,
                )
            )

    # 4. Process Cross-Verification Output (Agent 4)
    cv = validated.cross_verification_result
    if cv is not None:
        ctx.cross_verif_present = True
        for dgrp in cv.duplicate_references:
            affected = sorted(set(dgrp.document_ids))
            ev = _next_ev(
                doc_id=dgrp.primary_document_id,
                doc_type=None,
                agent="cross_verification_agent",
                status="duplicate",
                conf=0.95,
                finding_id=dgrp.group_id,
                summary=dgrp.reason,
            )
            ctx.signals.append(
                _ExtractedSignal(
                    signal_code="duplicate_documents",
                    category="document",
                    dedup_key=f"dup:{':'.join(affected)}",
                    title="Duplicate Reference Detected Across Documents",
                    description=dgrp.reason,
                    affected_doc_ids=affected,
                    evidence=[ev],
                    evidence_confidence=0.95,
                    default_severity="medium",
                    human_review=True,
                )
            )

        for finding in cv.findings:
            for d_id in finding.source_document_ids:
                doc_ids_seen.add(d_id)
            sig = _map_cv_finding_to_signal(finding, next_ev_fn=_next_ev)
            if sig is not None:
                ctx.signals.append(sig)
                confidences.append(finding.confidence)

    # Calculate evidence coverage cleanly
    ctx.total_doc_count = len(doc_ids_seen)
    usable_sources = 0
    if ctx.trusted_doc_count > 0:
        usable_sources += 1
    if ctx.completeness_present and (comp.total_requirements > 0 and len(comp.document_assessments) > 0):
        usable_sources += 1
    if ctx.cross_verif_present and not cv.score_details.insufficient_evidence:
        usable_sources += 1

    # Evidence coverage scales 0.0 -> 1.0 cleanly across supplied upstream evidence channels
    has_untrusted_only = (ctx.trusted_doc_count == 0 and not ctx.completeness_present and not ctx.cross_verif_present)
    if has_untrusted_only:
        ctx.usable_evidence_coverage = 0.0
    elif ctx.cross_verif_present and cv.score_details.insufficient_evidence and not ctx.completeness_present and ctx.trusted_doc_count < 2:
        ctx.usable_evidence_coverage = 0.15
    elif ctx.completeness_present and ctx.cross_verif_present and not cv.score_details.insufficient_evidence:
        ctx.usable_evidence_coverage = 1.0
    elif ctx.completeness_present and ctx.total_doc_count >= 1:
        ctx.usable_evidence_coverage = 0.75
    elif ctx.cross_verif_present and not cv.score_details.insufficient_evidence:
        ctx.usable_evidence_coverage = 0.80
    elif ctx.trusted_doc_count >= 1:
        ctx.usable_evidence_coverage = 0.50 if ctx.trusted_doc_count >= 2 else 0.25
    else:
        ctx.usable_evidence_coverage = 0.0

    ctx.assessment_confidence = (
        round(sum(confidences) / len(confidences), 4)
        if confidences
        else (0.85 if ctx.completeness_present and ctx.total_doc_count >= 1 else 0.0)
    )
    return ctx


def _map_cv_finding_to_signal(
    f: CrossVerificationFinding,
    *,
    next_ev_fn: Any,
) -> Optional[_ExtractedSignal]:
    if f.status in ("exact_match", "normalized_match", "not_comparable", "not_applicable"):
        return None

    ev_list: list[RiskEvidenceReference] = []
    for er in f.evidence_references[:MAX_EVIDENCE_REFS_PER_FINDING]:
        ev_list.append(
            next_ev_fn(
                doc_id=er.document_id,
                doc_type=er.document_type,
                agent="cross_verification_agent",
                status=f.status,
                conf=er.extraction_confidence or f.confidence,
                finding_id=f.finding_id,
                field_name=er.field_name,
                page_number=er.source_page,
                summary=f"{f.comparison_category}.{f.field_name} status={f.status} ({er.masked_value})",
            )
        )
    if not ev_list:
        ev_list.append(
            next_ev_fn(
                doc_id=f.source_document_ids[0] if f.source_document_ids else None,
                doc_type=f.source_document_types[0] if f.source_document_types else None,
                agent="cross_verification_agent",
                status=f.status,
                conf=f.confidence,
                finding_id=f.finding_id,
                field_name=f.field_name,
                summary=f.comparison_explanation,
            )
        )

    docs = sorted(set(f.source_document_ids))
    # Compute evidence-based confidence (invert disagreement confidence for mismatches so solid OCR conflict -> high evidence confidence!)
    min_src_conf = min(
        (er.extraction_confidence for er in f.evidence_references if er.extraction_confidence is not None),
        default=0.90,
    )
    ev_conf = round(max(0.20, min(1.0, min_src_conf)), 4)

    cat = f.comparison_category
    if cat == "identity":
        if f.status == "mismatch" and f.field_name in ("identity_number", "passport_number", "date_of_birth"):
            return _ExtractedSignal(
                signal_code="cv_identity_mismatch",
                category="identity",
                dedup_key=f"cv:id:{f.field_name}:{':'.join(docs)}",
                title=f"Critical Identity Inconsistency ({f.field_name})",
                description=f"Potential inconsistency detected in '{f.field_name}' across submitted documents.",
                affected_doc_ids=docs,
                evidence=ev_list,
                evidence_confidence=ev_conf,
                default_severity="critical",
                human_review=True,
                field_name=f.field_name,
                recommended_action_override=f.recommended_action,
            )
        return _ExtractedSignal(
            signal_code="cv_identity_uncertain_or_non_id_mismatch",
            category="identity",
            dedup_key=f"cv:id:{f.field_name}:{':'.join(docs)}",
            title=f"Identity Variation / Inconsistency ({f.field_name})",
            description=f.comparison_explanation,
            affected_doc_ids=docs,
            evidence=ev_list,
            evidence_confidence=ev_conf,
            default_severity="medium" if f.status != "mismatch" else "high",
            human_review=True,
            field_name=f.field_name,
            recommended_action_override=f.recommended_action,
        )

    if cat in ("property_identifier", "property_location", "property_area"):
        if f.status == "mismatch" and f.field_name in ("title_deed_number", "oqood_reference"):
            return _ExtractedSignal(
                signal_code="cv_property_critical_mismatch",
                category="property",
                dedup_key=f"cv:prop:{f.field_name}:{':'.join(docs)}",
                title=f"Critical Property Reference Inconsistency ({f.field_name})",
                description=f.comparison_explanation,
                affected_doc_ids=docs,
                evidence=ev_list,
                evidence_confidence=ev_conf,
                default_severity="critical",
                human_review=True,
                field_name=f.field_name,
                recommended_action_override=f.recommended_action,
            )
        if f.status == "mismatch":
            return _ExtractedSignal(
                signal_code="cv_property_mismatch",
                category="property",
                dedup_key=f"cv:prop:{f.field_name}:{':'.join(docs)}",
                title=f"Property Discrepancy ({f.field_name})",
                description=f.comparison_explanation,
                affected_doc_ids=docs,
                evidence=ev_list,
                evidence_confidence=ev_conf,
                default_severity="high",
                human_review=True,
                field_name=f.field_name,
                recommended_action_override=f.recommended_action,
            )
        if f.status == "formatting_variation":
            return _ExtractedSignal(
                signal_code="cv_property_uncertain",
                category="property",
                dedup_key=f"cv:prop:{f.field_name}:{':'.join(docs)}",
                title=f"Minor Property Variation ({f.field_name})",
                description=f.comparison_explanation,
                affected_doc_ids=docs,
                evidence=ev_list,
                evidence_confidence=ev_conf,
                default_severity="informational" if f.severity == "informational" else "low",
                human_review=f.human_review_required,
                field_name=f.field_name,
                recommended_action_override=f.recommended_action,
            )
        return _ExtractedSignal(
            signal_code="cv_property_uncertain",
            category="property",
            dedup_key=f"cv:prop:{f.field_name}:{':'.join(docs)}",
            title=f"Uncertain Property Field ({f.field_name})",
            description=f.comparison_explanation,
            affected_doc_ids=docs,
            evidence=ev_list,
            evidence_confidence=ev_conf,
            default_severity="medium",
            human_review=True,
            field_name=f.field_name,
            recommended_action_override=f.recommended_action,
        )

    if cat == "ownership":
        if f.status == "mismatch":
            return _ExtractedSignal(
                signal_code="cv_ownership_mismatch",
                category="ownership",
                dedup_key=f"cv:own:{f.field_name}:{':'.join(docs)}",
                title=f"Ownership Information Inconsistency ({f.field_name})",
                description=f.comparison_explanation,
                affected_doc_ids=docs,
                evidence=ev_list,
                evidence_confidence=ev_conf,
                default_severity="high",
                human_review=True,
                field_name=f.field_name,
                recommended_action_override=f.recommended_action,
            )
        return _ExtractedSignal(
            signal_code="cv_ownership_uncertain",
            category="ownership",
            dedup_key=f"cv:own:{f.field_name}:{':'.join(docs)}",
            title=f"Uncertain Ownership Field ({f.field_name})",
            description=f.comparison_explanation,
            affected_doc_ids=docs,
            evidence=ev_list,
            evidence_confidence=ev_conf,
            default_severity="medium",
            human_review=True,
            field_name=f.field_name,
            recommended_action_override=f.recommended_action,
        )

    if cat == "financial":
        if f.status == "mismatch":
            return _ExtractedSignal(
                signal_code="cv_financial_mismatch",
                category="financial",
                dedup_key=f"cv:fin:{f.field_name}:{':'.join(docs)}",
                title=f"Financial Inconsistency ({f.field_name})",
                description=f.comparison_explanation,
                affected_doc_ids=docs,
                evidence=ev_list,
                evidence_confidence=ev_conf,
                default_severity="high",
                human_review=True,
                field_name=f.field_name,
                recommended_action_override=f.recommended_action,
            )
        return _ExtractedSignal(
            signal_code="cv_financial_uncertain",
            category="financial",
            dedup_key=f"cv:fin:{f.field_name}:{':'.join(docs)}",
            title=f"Uncertain Financial Field ({f.field_name})",
            description=f.comparison_explanation,
            affected_doc_ids=docs,
            evidence=ev_list,
            evidence_confidence=ev_conf,
            default_severity="medium",
            human_review=True,
            field_name=f.field_name,
            recommended_action_override=f.recommended_action,
        )

    if cat == "date":
        if f.status == "mismatch":
            return _ExtractedSignal(
                signal_code="cv_date_mismatch",
                category="transaction",
                dedup_key=f"cv:date:{f.field_name}:{':'.join(docs)}",
                title=f"Transaction Date Inconsistency ({f.field_name})",
                description=f.comparison_explanation,
                affected_doc_ids=docs,
                evidence=ev_list,
                evidence_confidence=ev_conf,
                default_severity="high",
                human_review=True,
                field_name=f.field_name,
                recommended_action_override=f.recommended_action,
            )
        return _ExtractedSignal(
            signal_code="cv_date_uncertain",
            category="transaction",
            dedup_key=f"cv:date:{f.field_name}:{':'.join(docs)}",
            title=f"Ambiguous or Uncertain Date ({f.field_name})",
            description=f.comparison_explanation,
            affected_doc_ids=docs,
            evidence=ev_list,
            evidence_confidence=ev_conf,
            default_severity="medium",
            human_review=True,
            field_name=f.field_name,
            recommended_action_override=f.recommended_action,
        )

    return None


# ---------------------------------------------------------------------------
# Deterministic Rule Matcher & Scoring Engine
# ---------------------------------------------------------------------------

def _execute_risk_rules(
    *,
    scenario: str,
    rules: Sequence[RiskRule],
    signals: Sequence[_ExtractedSignal],
    config: RiskAssessmentConfiguration,
) -> tuple[list[RiskFinding], int]:
    """Match signals against enabled rules, deduplicating duplicate underlying issues."""
    sorted_rules = sorted(
        (r for r in rules if r.enabled and (not r.applicable_scenarios or scenario in r.applicable_scenarios)),
        key=lambda r: (r.rule_priority, r.rule_id),
    )

    findings: list[RiskFinding] = []
    seen_dedup_keys: set[str] = set()
    suppressed_dups = 0
    max_cat_weight = max(config.category_weights.values()) if config.category_weights else 1.0

    for sig in signals:
        if sig.dedup_key in seen_dedup_keys:
            suppressed_dups += 1
            continue

        matched_rule: Optional[RiskRule] = None
        for r in sorted_rules:
            cond_sig = r.trigger_conditions.get("signal")
            cond_field = r.trigger_conditions.get("field_name")
            if cond_sig == sig.signal_code and (cond_field is None or cond_field == sig.field_name):
                if sig.evidence_confidence >= r.confidence_requirement:
                    matched_rule = r
                    break

        if matched_rule is None:
            continue

        if len(findings) >= MAX_RISK_FINDINGS:
            raise RiskAssessmentResourceLimitError(
                f"Risk findings exceed maximum limit of {MAX_RISK_FINDINGS}."
            )

        seen_dedup_keys.add(sig.dedup_key)

        sev: RiskSeverity = matched_rule.severity
        # Preserve lower severity when a cross-verification formatting variation is informational/low
        if sig.signal_code == "cv_property_uncertain" and sig.default_severity == "informational":
            sev = "informational"

        sev_mult = config.severity_multipliers.get(sev, 35.0)
        cat_w = config.category_weights.get(matched_rule.category, 1.0)
        contrib = round(
            min(
                100.0,
                sev_mult * matched_rule.weight * (0.5 + 0.5 * sig.evidence_confidence) * (cat_w / max_cat_weight),
            ),
            2,
        )

        finding_id = f"RF-{len(findings) + 1:03d}"
        needs_rev = bool(matched_rule.human_review_required and (sig.human_review or sev in ("medium", "high", "critical")))
        action = matched_rule.recommended_action or sig.recommended_action_override or "Review finding details."

        findings.append(
            RiskFinding(
                finding_id=finding_id,
                rule_id=matched_rule.rule_id,
                category=matched_rule.category,  # type: ignore[arg-type]
                severity=sev,
                title=sig.title,
                description=sig.description,
                evidence_references=sig.evidence,
                affected_document_ids=sig.affected_doc_ids,
                evidence_confidence=sig.evidence_confidence,
                risk_contribution=contrib,
                human_review_required=needs_rev,
                recommended_action=action,
                finding_status="needs_review" if needs_rev else "detected",
                explanation=f"Rule {matched_rule.rule_id} triggered with {sev} severity and {sig.evidence_confidence:.2f} evidence confidence.",
            )
        )

    return findings, suppressed_dups


def _calculate_scores_and_categories(
    *,
    findings: Sequence[RiskFinding],
    suppressed_dups: int,
    config: RiskAssessmentConfiguration,
) -> tuple[list[RiskCategoryAssessment], RiskScoreBreakdown, dict[RiskSeverity, int], OverallRiskLevel, bool]:
    sev_summary: dict[RiskSeverity, int] = {
        "informational": 0,
        "low": 0,
        "medium": 0,
        "high": 0,
        "critical": 0,
    }
    for f in findings:
        sev_summary[f.severity] = sev_summary.get(f.severity, 0) + 1

    cat_assessments: list[RiskCategoryAssessment] = []
    cat_scores: dict[RiskCategory, float] = {}
    all_categories: list[RiskCategory] = [
        "identity",
        "document",
        "property",
        "ownership",
        "financial",
        "transaction",
        "compliance_requirement",
        "data_quality",
    ]

    for cat in all_categories:
        cat_findings = [f for f in findings if f.category == cat]
        if not cat_findings:
            cat_scores[cat] = 0.0
            cat_assessments.append(
                RiskCategoryAssessment(
                    category=cat,
                    category_score=0.0,
                    highest_severity="informational",
                    finding_count=0,
                    finding_ids=[],
                    human_review_required=False,
                )
            )
            continue

        contribs = sorted((f.risk_contribution for f in cat_findings), reverse=True)
        if config.score_aggregation_method == "capped_weighted_sum":
            raw_cat = sum(contribs)
        else:
            raw_cat = contribs[0] + 0.25 * sum(contribs[1:])
        cat_score = round(min(100.0, max(0.0, raw_cat)), 2)
        cat_scores[cat] = cat_score
        top_sev = max(cat_findings, key=lambda x: _SEVERITY_ORDER[x.severity]).severity
        cat_assessments.append(
            RiskCategoryAssessment(
                category=cat,
                category_score=cat_score,
                highest_severity=top_sev,
                finding_count=len(cat_findings),
                finding_ids=[f.finding_id for f in cat_findings],
                human_review_required=any(f.human_review_required for f in cat_findings),
            )
        )

    active_cats = [(c, s) for c, s in cat_scores.items() if s > 0]
    if not active_cats:
        overall_score = 0.0
    else:
        max_cat = max(s for _, s in active_cats)
        active_w = sum(config.category_weights.get(c, 1.0) for c, _ in active_cats)
        weighted_active_mean = (
            sum(config.category_weights.get(c, 1.0) * s for c, s in active_cats) / active_w
            if active_w > 0
            else 0.0
        )
        breadth_bonus = min(15.0, max(0, len(active_cats) - 1) * 5.0)
        overall_score = round(min(100.0, 0.70 * max_cat + 0.30 * weighted_active_mean + breadth_bonus), 2)

    crit_escalation = bool(config.allow_critical_escalation and sev_summary["critical"] > 0)

    if overall_score == 0.0 and not any(f.severity != "informational" for f in findings):
        risk_level: OverallRiskLevel = "informational"
    elif crit_escalation or overall_score >= config.high_max_score:
        risk_level = "critical"
    elif overall_score >= config.medium_max_score:
        risk_level = "high"
    elif overall_score >= config.low_max_score:
        risk_level = "medium"
    else:
        risk_level = "low"

    breakdown = RiskScoreBreakdown(
        overall_score=overall_score,
        aggregation_method=config.score_aggregation_method,
        formula_description=(
            "Category score = min(100, max_contrib + 0.25 * sum(other_contribs)); "
            "Overall score = min(100, 0.70 * max_active_cat + 0.30 * weighted_active_mean + breadth_bonus) "
            "with critical escalation override."
        ),
        category_scores=cat_scores,
        deduplicated_finding_count=len(findings),
        suppressed_duplicate_count=suppressed_dups,
        critical_escalation_triggered=crit_escalation,
    )
    return cat_assessments, breakdown, sev_summary, risk_level, crit_escalation


def _build_recommendations_and_review_items(
    *,
    findings: Sequence[RiskFinding],
    crit_escalation: bool,
    force_review: bool,
    insufficient_evidence: bool,
) -> tuple[list[RiskRecommendation], list[HumanReviewItem]]:
    recs: list[RiskRecommendation] = []
    reviews: list[HumanReviewItem] = []

    for f in findings:
        prio: HumanReviewPriority
        if f.severity == "critical":
            prio = "immediate_escalation"
        elif f.severity in ("high", "medium") and f.human_review_required:
            prio = "required"
        elif f.human_review_required:
            prio = "recommended"
        else:
            prio = "none"

        recs.append(
            RiskRecommendation(
                recommendation_id=f"REC-{len(recs) + 1:03d}",
                related_finding_ids=[f.finding_id],
                priority=prio,
                category=f.category,
                action=f.recommended_action,
                rationale=f.description,
            )
        )

        if f.human_review_required and len(reviews) < MAX_REVIEW_ITEMS:
            reviews.append(
                HumanReviewItem(
                    review_id=f"REV-{len(reviews) + 1:03d}",
                    finding_id=f.finding_id,
                    reason=f.title,
                    priority=prio,
                    requested_action=f.recommended_action,
                    affected_documents=list(f.affected_document_ids),
                    evidence_references=list(f.evidence_references),
                    review_status="pending",
                )
            )

    if not recs:
        if insufficient_evidence:
            recs.append(
                RiskRecommendation(
                    recommendation_id="REC-001",
                    related_finding_ids=[],
                    priority="required",
                    category="compliance_requirement",
                    action="Submit sufficient trusted classification/OCR or completeness results before concluding verification.",
                    rationale="Insufficient evidence coverage to calculate a definitive risk assessment.",
                )
            )
        else:
            recs.append(
                RiskRecommendation(
                    recommendation_id="REC-001",
                    related_finding_ids=[],
                    priority="recommended" if force_review else "none",
                    category="compliance_requirement",
                    action="Continue verification workflow based on available evidence.",
                    rationale="No material risk findings detected across submitted evidence.",
                )
            )

    if insufficient_evidence and not reviews:
        reviews.append(
            HumanReviewItem(
                review_id="REV-001",
                finding_id="INSUFFICIENT_EVIDENCE",
                reason="Insufficient trusted verification evidence to determine package risk level.",
                priority="required",
                requested_action="Obtain complete OCR, classification, or cross-verification inputs for review.",
                affected_documents=[],
                evidence_references=[],
                review_status="pending",
            )
        )

    return recs, reviews


# ---------------------------------------------------------------------------
# Optional Groq Narrative Assistance & Public Entry Point
# ---------------------------------------------------------------------------

def _run_optional_risk_llm(
    *,
    validated: RiskAssessmentInput,
    overall_status: RiskAssessmentStatus,
    overall_risk_level: OverallRiskLevel,
    overall_risk_score: float,
    category_assessments: Sequence[RiskCategoryAssessment],
    findings: Sequence[RiskFinding],
    recommendations: Sequence[RiskRecommendation],
    llm: Optional[Any],
) -> tuple[RiskAssessmentSummary, Optional[RiskAssessmentWarning], Optional[RiskAssessmentErrorDetail]]:
    sanitized_payload = {
        "categories": [
            {
                "category": ca.category,
                "score": ca.category_score,
                "highest_severity": ca.highest_severity,
                "finding_count": ca.finding_count,
            }
            for ca in category_assessments
            if ca.finding_count > 0
        ],
        "findings": [
            {
                "finding_id": f.finding_id,
                "category": f.category,
                "severity": f.severity,
                "title": _safe_redact(f.title),
                "description": _safe_redact(f.description),
            }
            for f in findings[:25]
        ],
        "recommendations": [_safe_redact(r.action) for r in recommendations[:15]],
    }
    messages = build_risk_assistance_messages(
        verification_id=validated.verification_id,
        scenario=validated.verification_scenario,
        overall_status=overall_status,
        overall_risk_level=overall_risk_level,
        overall_risk_score=overall_risk_score,
        sanitized_findings_payload=sanitized_payload,
    )

    try:
        client = llm if llm is not None else create_groq_llm(error_cls=RiskAssessmentLLMError)

        def _invoke():
            return invoke_structured_with_json_mode_fallback(
                client,
                RiskLLMAssistanceOutput,
                messages,
                logger=logger,
            )

        with ThreadPoolExecutor(max_workers=1) as pool:
            raw_res = pool.submit(_invoke).result(timeout=validated.llm_timeout_seconds)

        if isinstance(raw_res, RiskLLMAssistanceOutput):
            parsed = raw_res
        elif isinstance(raw_res, Mapping):
            parsed = RiskLLMAssistanceOutput.model_validate(raw_res)
        else:
            raise RiskAssessmentLLMError("Risk LLM assistance returned unexpected output type.")

        return (
            RiskAssessmentSummary(
                executive_summary=_safe_redact(parsed.executive_summary),
                category_highlights=[_safe_redact(x) for x in parsed.category_highlights],
                action_explanations=[_safe_redact(x) for x in parsed.action_explanations],
                llm_assisted=True,
            ),
            None,
            None,
        )
    except (FutureTimeoutError, TimeoutError) as exc:
        if validated.raise_on_llm_error:
            raise RiskAssessmentTimeoutError(
                f"Risk LLM narrative timed out after {validated.llm_timeout_seconds}s."
            ) from exc
        err = RiskAssessmentErrorDetail(
            code="LLM_TIMEOUT_FALLBACK",
            message="Optional LLM explanation timed out; deterministic assessment preserved.",
        )
    except RiskAssessmentError as exc:
        if validated.raise_on_llm_error:
            raise
        err = RiskAssessmentErrorDetail(
            code="LLM_UNAVAILABLE_OR_INVALID",
            message="Optional LLM explanation unavailable or invalid; deterministic assessment preserved.",
        )
    except ValidationError as exc:
        if validated.raise_on_llm_error:
            raise RiskAssessmentLLMError("Risk LLM output failed Pydantic validation.") from exc
        err = RiskAssessmentErrorDetail(
            code="LLM_OUTPUT_VALIDATION_FAILED",
            message="Optional LLM output failed schema validation; deterministic assessment preserved.",
        )
    except Exception as exc:
        msg = str(exc).lower()
        is_to = "timeout" in msg
        if validated.raise_on_llm_error:
            if is_to:
                raise RiskAssessmentTimeoutError("Optional LLM timed out.") from exc
            raise RiskAssessmentLLMError("Optional LLM request failed.") from exc
        err = RiskAssessmentErrorDetail(
            code="LLM_TIMEOUT_FALLBACK" if is_to else "LLM_FAILURE_FALLBACK",
            message="Optional LLM request failed; deterministic assessment preserved.",
        )

    warn = RiskAssessmentWarning(
        code="LLM_ASSISTANCE_FALLBACK",
        message=err.message,
    )
    fallback_summary = _build_deterministic_risk_summary(
        scenario=validated.verification_scenario,
        overall_status=overall_status,
        overall_risk_level=overall_risk_level,
        overall_risk_score=overall_risk_score,
        findings=findings,
        recommendations=recommendations,
    )
    return fallback_summary, warn, err


def _build_deterministic_risk_summary(
    *,
    scenario: str,
    overall_status: RiskAssessmentStatus,
    overall_risk_level: OverallRiskLevel,
    overall_risk_score: float,
    findings: Sequence[RiskFinding],
    recommendations: Sequence[RiskRecommendation],
) -> RiskAssessmentSummary:
    highlights = [
        f"[{f.category}:{f.severity}] {_safe_redact(f.title)}"
        for f in findings[:10]
    ]
    actions = [_safe_redact(r.action) for r in recommendations[:10]]
    summary_text = (
        f"Risk assessment for scenario '{scenario}' produced status '{overall_status}', "
        f"risk level '{overall_risk_level}', and score {overall_risk_score:.2f}/100. "
        f"Decision-support only; does not verify authenticity, fraud, or legal property status."
    )
    return RiskAssessmentSummary(
        executive_summary=summary_text,
        category_highlights=highlights,
        action_explanations=actions,
        llm_assisted=False,
    )


def _emit_safe_risk_log(output: RiskAssessmentOutput) -> None:
    logger.info(
        "Risk assessment completed: verification_id=%s scenario=%s status=%s level=%s "
        "score=%.2f findings=%d coverage=%.2f review=%s escalation=%s",
        output.verification_id,
        output.scenario,
        output.overall_status,
        output.overall_risk_level,
        output.overall_risk_score,
        len(output.risk_findings),
        output.evidence_coverage,
        output.human_review_required,
        output.immediate_escalation_required,
    )


def evaluate_risk_assessment(
    risk_input: RiskAssessmentInput | Mapping[str, Any],
    *,
    llm: Optional[Any] = None,
) -> RiskAssessmentOutput:
    """Evaluate package-level verification risks deterministically from Agents 1–4 outputs."""
    validated = _validate_and_coerce_risk_input(risk_input)
    cfg = validated.risk_configuration
    rules = (
        list(cfg.rules)
        if cfg.rules is not None
        else get_default_risk_rules(validated.configuration_version)
    )
    if len(rules) > MAX_RISK_RULES:
        raise RiskAssessmentResourceLimitError(
            f"Risk rules count ({len(rules)}) exceeds ceiling of {MAX_RISK_RULES}."
        )

    norm_ctx = _extract_signals_from_inputs(validated)
    warnings = list(norm_ctx.warnings)
    errors = list(norm_ctx.errors)

    insufficient_evidence = norm_ctx.usable_evidence_coverage < cfg.min_evidence_coverage_for_assessment
    if insufficient_evidence and validated.fail_on_insufficient_evidence:
        raise RiskAssessmentInsufficientEvidenceError(
            "Insufficient trusted evidence coverage to compute deterministic risk assessment."
        )

    try:
        findings, suppressed_dups = _execute_risk_rules(
            scenario=validated.verification_scenario,
            rules=rules,
            signals=norm_ctx.signals,
            config=cfg,
        )
    except RiskAssessmentError:
        raise
    except Exception as exc:
        raise RiskRuleExecutionError("Unexpected error while executing risk assessment rules.") from exc

    (
        cat_assessments,
        breakdown,
        sev_summary,
        computed_risk_level,
        crit_escalation,
    ) = _calculate_scores_and_categories(
        findings=findings,
        suppressed_dups=suppressed_dups,
        config=cfg,
    )

    if insufficient_evidence:
        overall_risk_level: OverallRiskLevel = "undetermined"
        overall_score = 0.0
        overall_status: RiskAssessmentStatus = "insufficient_evidence"
        warnings.append(
            RiskAssessmentWarning(
                code="INSUFFICIENT_EVIDENCE",
                message="Evidence coverage is below configured minimum; risk level marked 'undetermined'.",
            )
        )
    else:
        overall_risk_level = computed_risk_level
        overall_score = breakdown.overall_score
        if crit_escalation or any(f.human_review_required for f in findings) or validated.require_human_review:
            overall_status = "requires_review"
        elif warnings or errors:
            overall_status = "assessed_with_warnings"
        else:
            overall_status = "assessed"

    human_review_required = bool(
        insufficient_evidence
        or crit_escalation
        or validated.require_human_review
        or any(f.human_review_required for f in findings)
    )

    recommendations, review_items = _build_recommendations_and_review_items(
        findings=findings,
        crit_escalation=crit_escalation,
        force_review=validated.require_human_review,
        insufficient_evidence=insufficient_evidence,
    )

    if validated.enable_llm_assistance or llm is not None:
        summary, llm_warn, llm_err = _run_optional_risk_llm(
            validated=validated,
            overall_status=overall_status,
            overall_risk_level=overall_risk_level,
            overall_risk_score=overall_score,
            category_assessments=cat_assessments,
            findings=findings,
            recommendations=recommendations,
            llm=llm,
        )
        if llm_warn:
            warnings.append(llm_warn)
        if llm_err:
            errors.append(llm_err)
    else:
        summary = _build_deterministic_risk_summary(
            scenario=validated.verification_scenario,
            overall_status=overall_status,
            overall_risk_level=overall_risk_level,
            overall_risk_score=overall_score,
            findings=findings,
            recommendations=recommendations,
        )

    try:
        output = RiskAssessmentOutput(
            verification_id=validated.verification_id,
            scenario=validated.verification_scenario,
            overall_status=overall_status,
            overall_risk_level=overall_risk_level,
            overall_risk_score=overall_score,
            evidence_coverage=norm_ctx.usable_evidence_coverage,
            assessment_confidence=norm_ctx.assessment_confidence,
            category_assessments=cat_assessments,
            risk_findings=findings,
            risk_score_breakdown=breakdown,
            severity_summary=sev_summary,
            recommendations=recommendations,
            human_review_items=review_items,
            human_review_required=human_review_required,
            immediate_escalation_required=crit_escalation,
            warnings=warnings,
            errors=errors,
            configuration_version=validated.configuration_version,
            evaluation_date=validated.evaluation_date.isoformat(),
            evaluation_timestamp=datetime.now(timezone.utc).isoformat(),
            assessment_summary=summary,
        )
    except ValidationError as exc:
        raise RiskAssessmentOutputValidationError(
            "Generated RiskAssessmentOutput failed schema validation."
        ) from exc

    _emit_safe_risk_log(output)
    return output
