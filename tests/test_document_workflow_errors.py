"""Error handling, transient OCR retry recovery, permanent error blocking, and tool failures."""

from __future__ import annotations

from datetime import date
import io
from unittest.mock import MagicMock

import fitz
from PIL import Image, ImageDraw
import pytest

from schemas.document_schema import DocumentClassificationLLMOutput
from services.document_ocr_service import OCREnvironmentStatus, PageOCRResponse
from tools import ToolCallContext, ToolExecutionError, create_default_tool_registry
from workflows.document_verification import (
    WorkflowRuntimeServices,
    WorkflowSubmissionDocument,
    run_document_verification_workflow_sync,
)

EVAL_DATE = date(2026, 12, 30)


def _scanned_pdf() -> bytes:
    im = Image.new("RGB", (700, 700), (255, 255, 255))
    d = ImageDraw.Draw(im)
    d.rectangle((40, 40, 620, 120), fill=(15, 15, 15))
    buf = io.BytesIO()
    im.save(buf, format="PNG")
    im.close()
    doc = fitz.open()
    p = doc.new_page(width=595, height=842)
    p.insert_image(fitz.Rect(30, 30, 560, 560), stream=buf.getvalue())
    raw = doc.tobytes()
    doc.close()
    return raw


class _FlakyThenSuccessBackend:
    def __init__(self, succeed_after_attempt: int) -> None:
        self.attempts = 0
        self.succeed_after = succeed_after_attempt

    def get_environment_status(self) -> OCREnvironmentStatus:
        return OCREnvironmentStatus(
            tesseract_available=True,
            tesseract_cmd="mock",
            available_languages=("eng",),
            english_available=True,
            arabic_available=False,
        )

    def ocr_image(self, image, *, languages, timeout_seconds):
        self.attempts += 1
        if self.attempts < self.succeed_after:
            raise RuntimeError("Transient OCR subprocess blip")
        return PageOCRResponse(
            text="Dubai Land Department Electronic Title Deed No: TD-400 Plot No: 11",
            confidence_score=0.92,
        )


def test_transient_ocr_failure_triggers_retry_and_recovers() -> None:
    backend = _FlakyThenSuccessBackend(succeed_after_attempt=2)
    mock_clf = MagicMock()
    s = MagicMock()
    s.invoke.return_value = DocumentClassificationLLMOutput(
        document_type="dld_electronic_title_deed",
        document_category="property_ownership",
        jurisdiction="dubai_uae",
        confidence_score=0.95,
        detected_indicators=["DLD"],
        issuing_authority_indicators=["DLD"],
        document_source_format="scanned_ocr",
        document_quality="readable",
        classification_reason="Recovered OCR test.",
    )
    mock_clf.with_structured_output.return_value = s

    svc = WorkflowRuntimeServices(ocr_backend=backend, classification_llm=mock_clf)
    res = run_document_verification_workflow_sync(
        documents=[
            WorkflowSubmissionDocument(
                document_id="DOC-RETRY",
                original_filename="scan.pdf",
                file_extension=".pdf",
                mime_type="application/pdf",
                file_size_bytes=len(_scanned_pdf()),
                file_bytes=_scanned_pdf(),
            )
        ],
        verification_id="ERR-RETRY-OK",
        verification_scenario="general_property_review",
        evaluation_date=EVAL_DATE,
        runtime_services=svc,
    )
    # Initial fail -> decision RETRY_OCR -> retry_ocr_documents -> recovered cleanly!
    assert backend.attempts >= 2
    job_rec = svc.tracker.get_job(res.job_id)
    assert job_rec is not None and job_rec.retry_counts.get("ocr", 0) == 1


def test_invalid_inputs_stop_with_error_without_fake_success() -> None:
    res = run_document_verification_workflow_sync(
        documents=[],
        verification_id="bad/../id",
        verification_scenario="general_property_review",
        evaluation_date=EVAL_DATE,
    )
    assert res.workflow_status == "failed"
    assert res.final_report is not None
    assert len(res.errors) >= 1


def test_tool_failure_does_not_fabricate_delivery() -> None:
    reg = create_default_tool_registry()

    def _broken_handler(inp, ctx):
        raise RuntimeError("Downstream notification queue offline")

    reg.register_tool(
        name="notification_dispatch",
        input_model=reg._tools["notification_dispatch"].input_model,
        output_model=reg._tools["notification_dispatch"].output_model,
        allowed_roles=frozenset({"ai_orchestrator"}),
        handler=_broken_handler,
    )
    with pytest.raises(ToolExecutionError):
        reg.execute(
            "notification_dispatch",
            {
                "verification_id": "V1",
                "recipient_role": "reviewer",
                "notification_type": "TEST",
                "message_body": "hello",
            },
            ToolCallContext(job_id="J1"),
        )
