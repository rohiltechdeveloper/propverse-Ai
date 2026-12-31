"""Tests for DocumentVerificationState reducers, transient byte vault, and report invariants."""

from __future__ import annotations

from workflows.document_verification.checkpointing import assert_checkpoint_contains_no_raw_bytes
from workflows.document_verification.report_builder import build_final_verification_report
from workflows.document_verification.state import (
    TransientDocumentVault,
    _append_dicts,
    _merge_by_doc_id,
)


def test_state_reducers_merge_and_deduplicate_by_document_id() -> None:
    merged = _merge_by_doc_id(
        [{"document_id": "D1", "status": "failed"}, {"document_id": "D2", "status": "ok"}],
        [{"document_id": "D1", "status": "success"}],
    )
    assert merged == [{"document_id": "D1", "status": "success"}, {"document_id": "D2", "status": "ok"}]
    assert _append_dicts([{"a": 1}], [{"b": 2}]) == [{"a": 1}, {"b": 2}]


def test_transient_vault_isolates_and_purges_bytes() -> None:
    vault = TransientDocumentVault()
    vault.put(job_id="J1", document_id="D1", file_bytes=b"%PDF-1.4 payload")
    assert vault.get_header(job_id="J1", document_id="D1") == b"%PDF-1.4 payload"
    assert vault.get_bytes(job_id="J1", document_id="D1") == b"%PDF-1.4 payload"
    vault.purge_job(job_id="J1")
    assert vault.get_bytes(job_id="J1", document_id="D1") is None


def test_report_builder_and_no_raw_bytes_guard() -> None:
    clean_state = {
        "verification_id": "VER-ST-1",
        "job_id": "JOB-1",
        "thread_id": "THR-1",
        "verification_scenario": "property_ownership_verification",
        "evaluation_date": "2026-12-30",
        "document_metadata": [{"document_id": "D1"}],
        "classification_results": [],
        "ocr_results": [],
        "started_at": "2026-12-30T00:00:00+00:00",
    }
    assert_checkpoint_contains_no_raw_bytes(clean_state)
    rpt = build_final_verification_report(clean_state)
    assert rpt.authenticity_verified is False
    assert rpt.legal_ownership_verified is False
    assert rpt.government_verified is False
    assert rpt.fraud_declared is False
