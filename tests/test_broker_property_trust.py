"""Comprehensive Phase 4 tests for Broker Property Trust Intelligence Agent."""

from __future__ import annotations

import json
from typing import Any
from unittest.mock import MagicMock

import pytest
from langchain_core.messages import AIMessage

from agents.broker.property_trust_agent import (
    analyze_property_trust,
    select_latest_verification_run,
)
from schemas.broker_schema import BrokerAIExecutionError, BrokerAIValidationError
from schemas.property_trust_schema import (
    PROPERTY_TRUST_DISCLAIMER,
    PropertyTrustLLMOutput,
    PropertyTrustResult,
)


def _mock_trust_llm(payload: PropertyTrustLLMOutput | Any):
    llm = MagicMock()

    def _with_structured(schema_cls, **kwargs):
        runner = MagicMock()

        def _invoke(messages):
            if isinstance(payload, Exception):
                raise payload
            return payload

        runner.invoke.side_effect = _invoke
        return runner

    llm.with_structured_output.side_effect = _with_structured
    return llm


def _completed_run(**overrides: Any) -> dict[str, Any]:
    base: dict[str, Any] = {
        "property_id": 501,
        "verification_run_id": "VER-2026-NEW",
        "verification_status": "completed",
        "verification_timestamp": "2026-12-30T12:00:00Z",
        "document_verification_results": [
            {"document_id": "DOC-1", "document_type": "dld_electronic_title_deed", "status": "verified"},
            {"document_id": "DOC-2", "document_type": "uae_emirates_id", "status": "verified"},
        ],
        "pending_documents": [],
        "failed_verifications": [],
        "identified_issues": [],
        "existing_risk_indicators": {"overall_risk_level": "low", "human_review_required": False},
        "human_review_required": False,
    }
    base.update(overrides)
    return base


# 1 & 11 & 19. Completed verification -> READY_FOR_REVIEW + exact disclaimer
def test_completed_verification_returns_ready_for_review_and_disclaimer():
    res = analyze_property_trust(_completed_run(), use_mock=True)
    assert isinstance(res, PropertyTrustResult)
    assert res.property_id == 501
    assert res.verification_run_id == "VER-2026-NEW"
    assert res.source_verification_status == "completed"
    assert res.marketing_readiness == "READY_FOR_REVIEW"
    assert res.human_review_required is False
    assert len(res.verified_items) == 2
    assert res.disclaimer == PROPERTY_TRUST_DISCLAIMER
    assert res.legal_title_verified is False
    assert res.ownership_legally_established is False


# 2 & 7 & 8. Pending verification, missing documents, & incomplete verification
def test_pending_and_incomplete_verification_and_missing_documents():
    res = analyze_property_trust(
        _completed_run(
            verification_run_id="VER-PENDING-1",
            verification_status="pending",
            pending_documents=[
                "developer_noc",
                {"document_id": "DOC-3", "document_type": "passport", "status": "pending_upload"},
            ],
            existing_risk_indicators={"missing_documents": ["floor_plan"]},
        ),
        use_mock=True,
    )
    assert res.source_verification_status == "pending"
    assert res.marketing_readiness == "PENDING_VERIFICATION"
    assert len(res.pending_verifications) == 3
    assert "VER-PENDING-1" == res.verification_run_id
    assert len(res.risk_summary.missing_information) >= 3


# 3. Failed verification -> NOT_READY
def test_failed_verification_returns_not_ready():
    res = analyze_property_trust(
        _completed_run(
            verification_run_id="VER-FAIL-1",
            verification_status="failed",
            failed_verifications=[
                {"document_id": "DOC-1", "document_type": "dld_electronic_title_deed", "reason": "OCR extraction failed"}
            ],
        ),
        use_mock=True,
    )
    assert res.source_verification_status == "failed"
    assert res.marketing_readiness == "NOT_READY"
    assert res.human_review_required is True
    assert len(res.failed_items) == 1


# 4. Missing verification records -> VERIFICATION_UNAVAILABLE
def test_missing_verification_records_returns_unavailable():
    res = analyze_property_trust({"property_id": 777}, use_mock=True)
    assert res.property_id == 777
    assert res.verification_run_id is None
    assert res.source_verification_status == "unavailable"
    assert res.marketing_readiness == "VERIFICATION_UNAVAILABLE"
    assert res.human_review_required is True
    assert res.disclaimer == PROPERTY_TRUST_DISCLAIMER


# 5 & 6. Multiple verification runs & latest-run authoritative selection
def test_multiple_verification_runs_selects_newest_authoritative_run():
    old_failed_run = _completed_run(
        verification_run_id="VER-OLD-01",
        verification_status="failed",
        verification_timestamp="2026-12-01T08:00:00Z",
        failed_verifications=["title_deed"],
    )
    newer_completed_run = _completed_run(
        verification_run_id="VER-NEW-02",
        verification_status="completed",
        verification_timestamp="2026-12-30T15:30:00Z",
    )

    latest, _ = select_latest_verification_run([old_failed_run, newer_completed_run])
    assert latest.verification_run_id == "VER-NEW-02"

    # Even if older run wrongly sets is_latest=True, newer timestamp wins
    old_stale_flagged = _completed_run(
        verification_run_id="VER-OLD-FLAGGED",
        verification_status="pending",
        verification_timestamp="2026-11-15T10:00:00Z",
        is_latest=True,
    )
    res = analyze_property_trust([old_stale_flagged, newer_completed_run], use_mock=True)
    assert res.verification_run_id == "VER-NEW-02"
    assert res.marketing_readiness == "READY_FOR_REVIEW"


# 9, 10 & 12. Multiple identified issues, risk categorization, human review & discrepancies
def test_multiple_issues_risk_categorisation_and_human_review():
    res = analyze_property_trust(
        _completed_run(
            verification_status="hold_for_review",
            identified_issues=[
                {"title": "Owner name mismatch", "severity": "HIGH", "description": "Deed and Emirates ID differ"},
                {"title": "Minor OCR blur", "severity": "LOW", "description": "Stamp faintly legible"},
                {"title": "Missing DLD page 2", "severity": "MEDIUM", "missing_information": "Page 2 required"},
            ],
            existing_risk_indicators={
                "overall_risk_level": "high",
                "human_review_required": True,
                "cross_verification_discrepancies": [{"field": "area_sqft", "severity": "MEDIUM"}],
            },
            human_review_required=True,
        ),
        use_mock=True,
    )
    assert res.marketing_readiness == "REQUIRES_HUMAN_REVIEW"
    assert res.human_review_required is True
    assert res.risk_summary.highest_severity == "HIGH"
    assert res.risk_summary.severity_counts["HIGH"] == 1
    assert res.risk_summary.severity_counts["MEDIUM"] == 2
    assert res.risk_summary.severity_counts["LOW"] == 1
    assert len(res.identified_issues) == 4


# 13, 14, 15, 16. Invalid input, invalid LLM output, LLM failure, mock & JSON recovery
def test_invalid_input_llm_errors_and_json_recovery():
    with pytest.raises(BrokerAIValidationError):
        analyze_property_trust({"property_id": -5}, use_mock=True)

    with pytest.raises(BrokerAIValidationError):
        analyze_property_trust({"property_id": 1, "verification_timestamp": "not-a-date"}, use_mock=True)

    # JSON recovery on AIMessage with markdown code fence
    valid_json = json.dumps(
        {
            "narrative_summary": "Verification completed with zero reported blockers.",
            "readiness_explanation": "Ready for broker marketing review.",
            "broker_guidance_notes": ["Proceed with standard broker marketing checklist."],
        }
    )
    recovered = analyze_property_trust(
        _completed_run(),
        llm=_mock_trust_llm(AIMessage(content=f"```json\n{valid_json}\n```")),
    )
    assert recovered.marketing_readiness == "READY_FOR_REVIEW"
    assert "Verification completed" in recovered.risk_summary.ai_generated_explanation

    # Invalid LLM output raises BrokerAIExecutionError cleanly
    with pytest.raises(BrokerAIExecutionError):
        analyze_property_trust(_completed_run(), llm=_mock_trust_llm(ValueError("Malformed JSON")), max_retries=1)

    # Connection error raises sanitized BrokerAIExecutionError without secret leaks
    with pytest.raises(BrokerAIExecutionError) as exc_info:
        analyze_property_trust(
            _completed_run(),
            llm=_mock_trust_llm(ConnectionError("Network down gsk_secret_987654")),
            max_retries=1,
        )
    assert "gsk_" not in str(exc_info.value)


# 17 & 18. No fabricated risk scores & no unsupported legal claims
def test_no_fabricated_risk_scores_and_unsupported_legal_claims_blocked():
    bad_claim_llm = _mock_trust_llm(
        PropertyTrustLLMOutput(
            narrative_summary="Ownership is legally established and title is guaranteed valid for buyer transfer.",
            readiness_explanation="DLD officially approved this sale with 99% confidence.",
            broker_guidance_notes=["Tell buyers title is guaranteed."],
        )
    )
    res = analyze_property_trust(_completed_run(), llm=bad_claim_llm)
    assert any("unsupported legal ownership guarantee" in w.lower() for w in res.warnings)
    assert "ownership is legally established" not in res.risk_summary.ai_generated_explanation.lower()
    assert res.disclaimer == PROPERTY_TRUST_DISCLAIMER

    # Ensure no fabricated risk_score or confidence_score fields exist in Trust output
    dumped = json.dumps(res.model_dump()).lower()
    assert "risk_score" not in dumped
    assert "confidence" not in dumped


# 20. Owner workflow output shape compatibility (PublicationEvaluationResult / RiskAssessmentOutput)
def test_owner_publication_and_risk_output_compatibility():
    owner_payload = {
        "property_id": 600,
        "verification_run_id": "VER-OWNER-SYNTH-600",
        "verification_status": "hold_for_review",
        "verification_timestamp": "2026-12-31T01:00:00Z",
        "document_verification_results": [
            {"document_id": "DOC-OWNER-1", "document_type": "oqood_certificate", "status": "verified"},
            {"document_id": "DOC-OWNER-2", "document_type": "passport", "status": "requires_manual_review"},
        ],
        "pending_documents": ["developer_noc"],
        "identified_issues": [
            {
                "finding_id": "RISK-F1",
                "title": "Expiry requires manual review",
                "severity": "MEDIUM",
                "description": "Ambiguous numeric expiry date format on passport.",
                "human_review_required": True,
            }
        ],
        "existing_risk_indicators": {
            "overall_risk_level": "medium",
            "human_review_required": True,
            "missing_documents": ["developer_noc"],
        },
        "human_review_required": True,
    }
    res = analyze_property_trust(owner_payload, use_mock=True)
    assert res.marketing_readiness == "REQUIRES_HUMAN_REVIEW"
    assert res.human_review_required is True
    assert res.disclaimer == PROPERTY_TRUST_DISCLAIMER
    assert len(res.verified_items) == 1
    assert len(res.pending_verifications) >= 2
