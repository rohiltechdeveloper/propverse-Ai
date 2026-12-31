"""Isolated tests for Five-Agent LangGraph Final Publication Decision & Risk Routing."""

from __future__ import annotations

from datetime import date
from unittest.mock import MagicMock

from agents.document_verification.classification_agent import classify_document
from schemas.document_schema import DocumentClassificationInput, DocumentClassificationLLMOutput
from schemas.ocr_schema import (
    OCRDocumentMetadata,
    OCRDocumentOutput,
    OCRExtractedField,
    OCRPageResult,
    OCRQualityAssessment,
    OCRSecurityAssessment,
)
from schemas.risk_assessment_schema import (
    RiskAssessmentConfiguration,
    RiskFinding,
    RiskRecommendation,
    RiskRule,
)
from workflows.document_verification import (
    WorkflowRuntimeServices,
    WorkflowSubmissionDocument,
    assert_checkpoint_contains_no_raw_bytes,
    compile_document_verification_graph,
    get_workflow_state,
    get_workflow_status,
    resume_document_verification_workflow_sync,
    run_document_verification_workflow_sync,
)

EVAL_DATE = date(2026, 12, 30)


def _clf(doc_id: str, doc_type: str, cat: str, conf: float = 0.96):
    client = MagicMock()
    s = MagicMock()
    s.invoke.return_value = DocumentClassificationLLMOutput(
        document_type=doc_type,  # type: ignore[arg-type]
        document_category=cat,  # type: ignore[arg-type]
        jurisdiction="dubai_uae",
        confidence_score=conf,
        detected_indicators=["Dubai Land Department"],
        issuing_authority_indicators=["DLD"],
        document_source_format="text_based",
        document_quality="readable",
        classification_reason="Controlled publication workflow test.",
    )
    client.with_structured_output.return_value = s
    return classify_document(
        DocumentClassificationInput(
            document_id=doc_id,
            original_filename=f"{doc_id}.pdf",
            file_extension=".pdf",
            mime_type="application/pdf",
            file_size_bytes=500,
            extracted_text="Government of Dubai Land Department Electronic Document",
        ),
        llm=client,
    )


def _ocr(doc_id: str, doc_type: str, cat: str, fields: list[OCRExtractedField]):
    return OCRDocumentOutput(
        document_id=doc_id,
        processing_status="success",
        detected_format="pdf",
        total_pages=1,
        processed_pages=1,
        page_results=[
            OCRPageResult(
                page_number=1,
                extracted_text="Verified Dubai real estate document text.",
                extraction_method="native_pdf_text",
                confidence_score=0.96,
                detected_language="eng",
            )
        ],
        extracted_fields=fields,
        combined_text="Verified Dubai real estate document text.",
        document_metadata=OCRDocumentMetadata(
            original_filename=f"{doc_id}.pdf",
            file_extension=".pdf",
            mime_type="application/pdf",
            file_size_bytes=500,
            detected_format="pdf",
        ),
        quality_assessment=OCRQualityAssessment(overall_quality="readable", average_confidence=0.96),
        security_assessment=OCRSecurityAssessment(magic_bytes_verified=True),
        processing_summary="OK",
        classification_result=_clf(doc_id, doc_type, cat),
    )


def _fld(k: str, v: str) -> OCRExtractedField:
    return OCRExtractedField(
        field_name=k,
        field_value=v,
        source_page=1,
        confidence_score=0.96,
        extraction_method="deterministic_regex",
    )


def _clean_ownership_docs() -> list[WorkflowSubmissionDocument]:
    deed = _ocr(
        "TD-1",
        "dld_electronic_title_deed",
        "property_ownership",
        [
            _fld("title_deed_number", "TD-555001"),
            _fld("owner_name", "Ali Hassan"),
            _fld("plot_number", "44-A"),
            _fld("area_sqft", "1250"),
        ],
    )
    eid = _ocr(
        "EID-1",
        "uae_emirates_id",
        "identity",
        [
            _fld("full_name", "Ali Hassan"),
            _fld("identity_number", "784-1990-1234567-1"),
            _fld("expiry_date", "2029-10-10"),
        ],
    )
    return [
        WorkflowSubmissionDocument(document_id="TD-1", pre_supplied_ocr=deed),
        WorkflowSubmissionDocument(document_id="EID-1", pre_supplied_ocr=eid),
    ]


def test_1_all_verified_low_risk_auto_publishes_and_verifies_db() -> None:
    db_state = {"is_published": False, "calls": 0}

    def _pub_exec(inp, ctx):
        db_state["calls"] += 1
        db_state["is_published"] = True
        return {
            "property_id": inp.property_id,
            "published": True,
            "verified_db_state": bool(db_state["is_published"]),
            "status": "published",
            "duplicate_prevented": False,
            "mock_adapter": False,
            "audit_note": "DB flag updated and verified.",
        }

    svc = WorkflowRuntimeServices(publication_executor=_pub_exec, actor_role="backend_service")
    res = run_document_verification_workflow_sync(
        documents=_clean_ownership_docs(),
        verification_id="PUB-LOW-1",
        verification_scenario="property_ownership_verification",
        evaluation_date=EVAL_DATE,
        property_reference="501",
        property_publication_prerequisites={"property_id": 501, "prerequisites_satisfied": True},
        runtime_services=svc,
    )
    assert res.workflow_status == "completed"
    assert res.publication_decision == "auto_publish"
    assert res.publication_status == "published"
    assert res.is_published is True
    assert db_state["is_published"] is True
    assert db_state["calls"] == 1
    assert res.final_report is not None
    assert res.final_report.is_published is True
    assert res.final_report.publication_decision == "auto_publish"
    assert res.final_report.publication_evidence is not None
    assert res.final_report.publication_evidence["verified_db_state"] is True
    assert res.final_report.risk_summary is not None
    assert res.final_report.risk_summary["current_publication_status"] == "published"


def test_2_medium_risk_holds_publication_and_emits_risk_summary(monkeypatch) -> None:
    import workflows.document_verification.nodes as nodes_mod
    from schemas.risk_assessment_schema import (
        RiskAssessmentOutput,
        RiskAssessmentSummary,
        RiskCategoryAssessment,
        RiskScoreBreakdown,
    )

    def _fake_medium_risk(inp, llm=None):
        return RiskAssessmentOutput(
            verification_id=inp.verification_id,
            scenario=inp.verification_scenario,
            overall_status="requires_review",
            overall_risk_level="medium",
            overall_risk_score=38.0,
            evidence_coverage=1.0,
            assessment_confidence=0.90,
            category_assessments=[
                RiskCategoryAssessment(
                    category="property",
                    category_score=38.0,
                    highest_severity="medium",
                    finding_count=1,
                    finding_ids=["RF-MED-1"],
                    human_review_required=True,
                )
            ],
            risk_findings=[],
            risk_score_breakdown=RiskScoreBreakdown(
                overall_score=38.0,
                aggregation_method="weighted_max_blend",
                formula_description="Injected medium risk score.",
                deduplicated_finding_count=1,
                suppressed_duplicate_count=0,
            ),
            severity_summary={"informational": 0, "low": 0, "medium": 1, "high": 0, "critical": 0},
            recommendations=[
                RiskRecommendation(
                    recommendation_id="REC-MED-1",
                    priority="required",
                    category="property",
                    action="Confirm minor property variation during manual review before publishing.",
                    rationale="Medium risk threshold reached (score 38.0).",
                )
            ],
            human_review_items=[],
            human_review_required=True,
            immediate_escalation_required=False,
            configuration_version="2026.1.0-risk-template",
            evaluation_date=inp.evaluation_date.isoformat(),
            evaluation_timestamp="2026-12-30T10:00:00+00:00",
            assessment_summary=RiskAssessmentSummary(
                executive_summary="Medium risk verification assessment.",
                category_highlights=["Medium property risk"],
                action_explanations=["Hold publication for human review"],
            ),
        )

    monkeypatch.setattr(nodes_mod, "evaluate_risk_assessment", _fake_medium_risk)
    pub_calls = 0

    def _pub_exec(inp, ctx):
        nonlocal pub_calls
        pub_calls += 1
        return {"property_id": inp.property_id, "published": True, "verified_db_state": True, "status": "published"}

    svc = WorkflowRuntimeServices(publication_executor=_pub_exec)
    paused = run_document_verification_workflow_sync(
        documents=_clean_ownership_docs(),
        verification_id="PUB-MED-2",
        verification_scenario="property_ownership_verification",
        evaluation_date=EVAL_DATE,
        property_reference="502",
        property_publication_prerequisites={"property_id": 502, "prerequisites_satisfied": True},
        runtime_services=svc,
    )
    assert paused.interrupted_for_human_review is True
    assert paused.is_published is False
    assert paused.publication_decision == "hold_for_review"
    assert paused.risk_summary is not None
    assert paused.risk_summary["overall_risk_level"] == "medium"
    assert paused.risk_summary["risk_score"] == 38.0
    assert paused.risk_summary["requires_human_review"] is True
    assert len(paused.risk_summary["recommended_actions"]) >= 1
    assert pub_calls == 0


def test_3_high_risk_blocks_publication(monkeypatch) -> None:
    import workflows.document_verification.nodes as nodes_mod
    from schemas.risk_assessment_schema import (
        RiskAssessmentOutput,
        RiskAssessmentSummary,
        RiskCategoryAssessment,
        RiskScoreBreakdown,
    )

    def _fake_high_risk(inp, llm=None):
        return RiskAssessmentOutput(
            verification_id=inp.verification_id,
            scenario=inp.verification_scenario,
            overall_status="requires_review",
            overall_risk_level="high",
            overall_risk_score=68.0,
            evidence_coverage=1.0,
            assessment_confidence=0.92,
            category_assessments=[
                RiskCategoryAssessment(
                    category="document",
                    category_score=68.0,
                    highest_severity="high",
                    finding_count=1,
                    finding_ids=["RF-HIGH-1"],
                    human_review_required=True,
                )
            ],
            risk_findings=[],
            risk_score_breakdown=RiskScoreBreakdown(
                overall_score=68.0,
                aggregation_method="weighted_max_blend",
                formula_description="Injected high risk score.",
                deduplicated_finding_count=1,
                suppressed_duplicate_count=0,
            ),
            severity_summary={"informational": 0, "low": 0, "medium": 0, "high": 1, "critical": 0},
            recommendations=[
                RiskRecommendation(
                    recommendation_id="REC-1",
                    priority="required",
                    category="document",
                    action="Verify original title deed physically.",
                    rationale="High risk indicator detected.",
                )
            ],
            human_review_items=[],
            human_review_required=True,
            immediate_escalation_required=False,
            configuration_version="2026.1.0-risk-template",
            evaluation_date=inp.evaluation_date.isoformat(),
            evaluation_timestamp="2026-12-30T10:00:00+00:00",
            assessment_summary=RiskAssessmentSummary(
                executive_summary="High risk verification assessment.",
                category_highlights=["High document risk"],
                action_explanations=["Manual verification required"],
            ),
        )

    monkeypatch.setattr(nodes_mod, "evaluate_risk_assessment", _fake_high_risk)
    res = run_document_verification_workflow_sync(
        documents=_clean_ownership_docs(),
        verification_id="PUB-HIGH-3",
        verification_scenario="property_ownership_verification",
        evaluation_date=EVAL_DATE,
        property_reference="503",
        property_publication_prerequisites={"property_id": 503, "prerequisites_satisfied": True},
    )
    assert res.interrupted_for_human_review is True
    assert res.publication_decision == "block_publication"
    assert res.publication_status == "blocked"
    assert res.is_published is False
    assert res.risk_summary is not None
    assert res.risk_summary["overall_risk_level"] == "high"
    assert res.risk_summary["risk_score"] == 68.0


def test_4_missing_mandatory_document_with_low_risk_score_never_publishes(monkeypatch) -> None:
    import workflows.document_verification.nodes as nodes_mod
    from schemas.risk_assessment_schema import (
        RiskAssessmentOutput,
        RiskAssessmentSummary,
        RiskScoreBreakdown,
    )

    # Force a synthetic LOW risk output despite missing EID mandatory doc
    def _fake_low_risk(inp, llm=None):
        return RiskAssessmentOutput(
            verification_id=inp.verification_id,
            scenario=inp.verification_scenario,
            overall_status="assessed",
            overall_risk_level="low",
            overall_risk_score=10.0,
            evidence_coverage=0.75,
            assessment_confidence=0.85,
            category_assessments=[],
            risk_findings=[],
            risk_score_breakdown=RiskScoreBreakdown(
                overall_score=10.0,
                aggregation_method="weighted_max_blend",
                formula_description="Low risk score only.",
                deduplicated_finding_count=0,
                suppressed_duplicate_count=0,
            ),
            severity_summary={"informational": 0, "low": 1, "medium": 0, "high": 0, "critical": 0},
            recommendations=[],
            human_review_items=[],
            human_review_required=False,
            immediate_escalation_required=False,
            configuration_version="2026.1.0-risk-template",
            evaluation_date=inp.evaluation_date.isoformat(),
            evaluation_timestamp="2026-12-30T10:00:00+00:00",
            assessment_summary=RiskAssessmentSummary(
                executive_summary="Synthetic low risk score.",
                category_highlights=[],
                action_explanations=[],
            ),
        )

    monkeypatch.setattr(nodes_mod, "evaluate_risk_assessment", _fake_low_risk)
    # Submit ONLY Title Deed, missing Emirates ID for ownership scenario
    res = run_document_verification_workflow_sync(
        documents=[_clean_ownership_docs()[0]],
        verification_id="PUB-MISS-4",
        verification_scenario="property_ownership_verification",
        evaluation_date=EVAL_DATE,
        property_reference="504",
        property_publication_prerequisites={"property_id": 504, "prerequisites_satisfied": True},
    )
    assert res.interrupted_for_human_review is True
    assert res.publication_decision == "hold_for_review"
    assert res.is_published is False
    assert res.risk_summary is not None
    assert len(res.risk_summary["missing_documents"]) >= 1
    assert any("missing_mandatory_documents" in fc for fc in res.risk_summary["failed_checks"])


def test_5_and_6_cross_verification_failure_and_critical_discrepancy_block_publication() -> None:
    id1 = _ocr(
        "EID-A",
        "uae_emirates_id",
        "identity",
        [_fld("identity_number", "784-1990-1111111-1"), _fld("expiry_date", "2029-10-10")],
    )
    id2 = _ocr(
        "PAS-B",
        "passport",
        "identity",
        [_fld("identity_number", "784-1992-2222222-2"), _fld("expiry_date", "2029-10-10")],
    )
    deed = _ocr(
        "TD-1",
        "dld_electronic_title_deed",
        "property_ownership",
        [_fld("title_deed_number", "TD-555005")],
    )
    res = run_document_verification_workflow_sync(
        documents=[
            WorkflowSubmissionDocument(document_id="EID-A", pre_supplied_ocr=id1),
            WorkflowSubmissionDocument(document_id="PAS-B", pre_supplied_ocr=id2),
            WorkflowSubmissionDocument(document_id="TD-1", pre_supplied_ocr=deed),
        ],
        verification_id="PUB-CRIT-6",
        verification_scenario="property_ownership_verification",
        evaluation_date=EVAL_DATE,
        property_reference="505",
        property_publication_prerequisites={"property_id": 505, "prerequisites_satisfied": True},
    )
    assert res.selected_action == "ESCALATE_CRITICAL_RISK"
    assert res.publication_decision == "block_publication"
    assert res.is_published is False
    assert res.risk_summary is not None
    assert len(res.risk_summary["cross_verification_discrepancies"]) >= 1


def test_7_and_8_checkpoint_recovery_and_resume_after_document_correction() -> None:
    graph = compile_document_verification_graph()
    db_state = {"is_published": False}

    def _pub_exec(inp, ctx):
        db_state["is_published"] = True
        return {
            "property_id": inp.property_id,
            "published": True,
            "verified_db_state": True,
            "status": "published",
            "mock_adapter": False,
        }

    svc = WorkflowRuntimeServices(publication_executor=_pub_exec)
    deed_doc, eid_doc = _clean_ownership_docs()

    # Step 1: Missing Emirates ID -> paused at human_review with preserved checkpoint
    paused = run_document_verification_workflow_sync(
        documents=[deed_doc],
        verification_id="PUB-RES-7",
        verification_scenario="property_ownership_verification",
        evaluation_date=EVAL_DATE,
        job_id="JOB-RES-7",
        thread_id="THR-RES-7",
        property_reference="507",
        property_publication_prerequisites={"property_id": 507, "prerequisites_satisfied": True},
        compiled_graph=graph,
        runtime_services=svc,
    )
    assert paused.interrupted_for_human_review is True
    assert paused.is_published is False
    assert db_state["is_published"] is False

    # Test 8: Verify persisted checkpoint state & status cleanly without raw bytes
    state_snap = get_workflow_state(graph, thread_id="THR-RES-7", job_id="JOB-RES-7")
    assert_checkpoint_contains_no_raw_bytes(state_snap)
    status_snap = get_workflow_status(graph, thread_id="THR-RES-7", job_id="JOB-RES-7")
    assert status_snap["workflow_status"] == "waiting_for_human_review"

    # Step 2 (Test 7): Submit missing Emirates ID via resume -> re-runs Agents 1-5 -> auto-publishes!
    resumed = resume_document_verification_workflow_sync(
        compiled_graph=graph,
        thread_id="THR-RES-7",
        job_id="JOB-RES-7",
        reviewer_decision={
            "action": "resubmit_documents",
            "reviewer_id": "OWNER-507",
            "decision_notes": "Uploaded missing Emirates ID.",
            "updated_documents": [
                {
                    "document_id": "EID-1",
                    "original_filename": "eid.pdf",
                    "file_extension": ".pdf",
                    "mime_type": "application/pdf",
                    "file_size_bytes": 500,
                    "pre_supplied_ocr": eid_doc.pre_supplied_ocr,
                }
            ],
        },
        runtime_services=svc,
    )
    assert resumed.workflow_status == "completed"
    assert resumed.publication_decision == "auto_publish"
    assert resumed.publication_status == "published"
    assert resumed.is_published is True
    assert db_state["is_published"] is True


def test_9_duplicate_publication_prevention_is_idempotent() -> None:
    calls = {"exec": 0}

    def _pub_exec(inp, ctx):
        calls["exec"] += 1
        return {
            "property_id": inp.property_id,
            "published": True,
            "verified_db_state": True,
            "status": "already_published",
            "duplicate_prevented": True,
            "mock_adapter": False,
        }

    from tools import ToolCallContext, create_default_tool_registry

    registry = create_default_tool_registry(publication_executor=_pub_exec)
    ctx = ToolCallContext(job_id="JOB-DUP-9", actor_role="backend_service", idempotency_key="publish:509:V1")
    payload = {
        "property_id": 509,
        "verification_id": "V1",
        "job_id": "JOB-DUP-9",
        "publication_decision": "auto_publish",
        "risk_level": "low",
        "risk_score": 0.0,
        "reason_summary": "Verified.",
        "evidence": {},
    }
    out1, aud1 = registry.execute("property_publication", payload, ctx)
    out2, aud2 = registry.execute("property_publication", payload, ctx)
    assert out1.status == "already_published"
    assert out2.status == "already_published"
    assert aud1.status == "success"
    assert aud2.status == "cached_idempotent"
    assert calls["exec"] == 1


def test_10_database_publication_failure_keeps_unpublished_and_reports_error() -> None:
    def _failing_db(inp, ctx):
        raise RuntimeError("Simulated MySQL deadlock during UPDATE properties")

    svc = WorkflowRuntimeServices(publication_executor=_failing_db, actor_role="backend_service")
    res = run_document_verification_workflow_sync(
        documents=_clean_ownership_docs(),
        verification_id="PUB-DBFAIL-10",
        verification_scenario="property_ownership_verification",
        evaluation_date=EVAL_DATE,
        property_reference="510",
        property_publication_prerequisites={"property_id": 510, "prerequisites_satisfied": True},
        runtime_services=svc,
    )
    assert res.publication_decision == "auto_publish"
    assert res.publication_status == "publish_failed"
    assert res.is_published is False
    assert len(res.errors) >= 1
    assert res.final_report is not None
    assert res.final_report.is_published is False
    assert res.final_report.publication_status == "publish_failed"


def test_real_pymupdf_pdf_and_tesseract_image_ocr_end_to_end_publication() -> None:
    """Process real digital PDF + real synthetic PNG image through Agent 2 OCR -> Five Agents -> Auto-Publish."""
    import io
    from pathlib import Path
    import fitz
    from PIL import Image, ImageDraw, ImageFont
    import pytesseract

    # 1. Real digital PDF Title Deed bytes
    pdf_doc = fitz.open()
    page = pdf_doc.new_page(width=595, height=842)
    page.insert_text(
        (60, 80),
        "\n".join(
            [
                "Dubai Land Department Electronic Title Deed",
                "Title Deed No: TD-888999",
                "Owner Name: Ali Hassan",
                "Plot No: 77-M",
                "Property Area: 1250 sqft",
            ]
        ),
        fontsize=12,
    )
    deed_pdf_bytes = pdf_doc.tobytes()
    pdf_doc.close()

    # 2. Real high-contrast synthetic PNG Emirates ID image for Tesseract OCR
    arial_ttf = Path(r"C:\Windows\Fonts\arial.ttf")
    font = ImageFont.truetype(str(arial_ttf), 34) if arial_ttf.is_file() else ImageFont.load_default()
    img = Image.new("RGB", (1500, 600), color=(255, 255, 255))
    draw = ImageDraw.Draw(img)
    draw.multiline_text(
        (70, 60),
        "\n".join(
            [
                "United Arab Emirates Emirates Identity Card",
                "Full Name: Ali Hassan",
                "784-1990-1234567-1",
                "Expiry Date: 2029-10-10",
            ]
        ),
        fill=(0, 0, 0),
        font=font,
        spacing=18,
    )
    img_buf = io.BytesIO()
    img.save(img_buf, format="PNG")
    eid_png_bytes = img_buf.getvalue()
    img.close()

    # Confirm real Tesseract binary works cleanly on synthetic image
    try:
        _ = pytesseract.get_tesseract_version()
    except Exception:
        return  # Guard if run on machine without Tesseract installed

    mock_clf = MagicMock()

    def _route_clf(msgs):
        body = str(msgs[-1].content)
        if "emirates identity" in body.lower() or "eid.png" in body.lower():
            return DocumentClassificationLLMOutput(
                document_type="uae_emirates_id",
                document_category="identity",
                jurisdiction="dubai_uae",
                confidence_score=0.95,
                detected_indicators=["Federal Authority for Identity"],
                issuing_authority_indicators=["ICP"],
                document_source_format="scanned_ocr",
                document_quality="readable",
                classification_reason="Real Tesseract OCR text matched Emirates ID.",
            )
        return DocumentClassificationLLMOutput(
            document_type="dld_electronic_title_deed",
            document_category="property_ownership",
            jurisdiction="dubai_uae",
            confidence_score=0.96,
            detected_indicators=["Dubai Land Department"],
            issuing_authority_indicators=["DLD"],
            document_source_format="text_based",
            document_quality="readable",
            classification_reason="Real PyMuPDF text matched Title Deed.",
        )

    s = MagicMock()
    s.invoke.side_effect = _route_clf
    mock_clf.with_structured_output.return_value = s

    db_state = {"is_published": False}

    def _pub_exec(inp, ctx):
        db_state["is_published"] = True
        return {
            "property_id": inp.property_id,
            "published": True,
            "verified_db_state": True,
            "status": "published",
            "mock_adapter": False,
        }

    svc = WorkflowRuntimeServices(
        classification_llm=mock_clf,
        publication_executor=_pub_exec,
    )
    res = run_document_verification_workflow_sync(
        documents=[
            WorkflowSubmissionDocument(
                document_id="REAL-DEED-PDF",
                original_filename="deed.pdf",
                file_extension=".pdf",
                mime_type="application/pdf",
                file_size_bytes=len(deed_pdf_bytes),
                file_bytes=deed_pdf_bytes,
            ),
            WorkflowSubmissionDocument(
                document_id="REAL-EID-PNG",
                original_filename="eid.png",
                file_extension=".png",
                mime_type="image/png",
                file_size_bytes=len(eid_png_bytes),
                file_bytes=eid_png_bytes,
            ),
        ],
        verification_id="REAL-OCR-E2E-1",
        verification_scenario="property_ownership_verification",
        evaluation_date=EVAL_DATE,
        property_reference="601",
        property_publication_prerequisites={"property_id": 601, "prerequisites_satisfied": True},
        runtime_services=svc,
    )
    assert res.workflow_status == "completed"
    assert res.publication_decision == "auto_publish"
    assert res.publication_status == "published"
    assert res.is_published is True
    assert db_state["is_published"] is True
    assert res.final_report is not None
    assert res.final_report.ocr_extraction_statuses["REAL-DEED-PDF"] == "success"
    assert res.final_report.ocr_extraction_statuses["REAL-EID-PNG"] == "success"

