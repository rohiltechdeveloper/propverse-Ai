"""Isolated FastAPI + SQLAlchemy tests for Document Verification Auto-Publication (zero live MySQL writes)."""

from __future__ import annotations

from datetime import date
from unittest.mock import MagicMock

from app.models import ManagementAuthority, Property, PropertyStatus, Role, User
from app.owner_manager_deps import sync_property_manager_assignment
from app.owner_manager_models import Notification, PropertyDetailMeta
from app.schemas_ai import PropertyVerificationDocIn, PropertyVerificationEvaluateIn
from app.security import create_token, hash_password
from app.services import ai_document_verification_service as doc_pub_svc
from schemas.document_schema import DocumentClassificationLLMOutput
from schemas.ocr_schema import (
    OCRDocumentMetadata,
    OCRDocumentOutput,
    OCRExtractedField,
    OCRPageResult,
    OCRQualityAssessment,
    OCRSecurityAssessment,
)
from agents.document_verification.classification_agent import classify_document
from schemas.document_schema import DocumentClassificationInput
from workflows.document_verification import WorkflowRuntimeServices, compile_document_verification_graph, create_workflow_checkpointer


def _auth(user: User) -> dict[str, str]:
    return {"Authorization": f"Bearer {create_token(user.id, user.role.value)}"}


def _seed_property(db_session, *, sale_price: float | None = 1_500_000.0, is_published: bool = False):
    owner = User(
        name="Owner User",
        email="pub.owner@example.com",
        password_hash=hash_password("pass1234"),
        role=Role.owner,
    )
    manager = User(
        name="Manager User",
        email="pub.manager@example.com",
        password_hash=hash_password("pass1234"),
        role=Role.manager,
    )
    db_session.add_all([owner, manager])
    db_session.flush()

    prop = Property(
        title="Marina Verified Residence",
        property_type="Apartment",
        area="Dubai Marina",
        bedrooms=2,
        bathrooms=2,
        rent_amount=0,
        sale_price=sale_price,
        currency="AED",
        listing_type="sale",
        budget_period="total_price",
        area_sqft=1250,
        status=PropertyStatus.available,
        is_published=is_published,
        owner_id=owner.id,
        management_authority=ManagementAuthority.owner,
    )
    db_session.add(prop)
    db_session.flush()

    detail = PropertyDetailMeta(
        property_id=prop.id,
        district="Dubai Marina",
        master_community="Dubai Marina",
        ownership_scope="single_unit",
        total_area_sqft=1250,
    )
    db_session.add(detail)
    db_session.commit()
    return owner, manager, prop


def _mock_runtime_for_clean_docs() -> WorkflowRuntimeServices:
    def _clf(doc_id: str, dtype: str, cat: str):
        m = MagicMock()
        s = MagicMock()
        s.invoke.return_value = DocumentClassificationLLMOutput(
            document_type=dtype,  # type: ignore[arg-type]
            document_category=cat,  # type: ignore[arg-type]
            jurisdiction="dubai_uae",
            confidence_score=0.96,
            detected_indicators=["DLD"],
            issuing_authority_indicators=["DLD"],
            document_source_format="text_based",
            document_quality="readable",
            classification_reason="Backend verification test.",
        )
        m.with_structured_output.return_value = s
        return classify_document(
            DocumentClassificationInput(
                document_id=doc_id,
                original_filename=f"{doc_id}.pdf",
                file_extension=".pdf",
                mime_type="application/pdf",
                file_size_bytes=500,
                extracted_text="Government of Dubai Land Department Electronic Title Deed",
            ),
            llm=m,
        )

    def _ocr(doc_id: str, dtype: str, cat: str, fields: list[OCRExtractedField]):
        return OCRDocumentOutput(
            document_id=doc_id,
            processing_status="success",
            detected_format="pdf",
            total_pages=1,
            processed_pages=1,
            page_results=[OCRPageResult(page_number=1, extracted_text="OK", extraction_method="native_pdf_text", confidence_score=0.96, detected_language="eng")],
            extracted_fields=fields,
            combined_text="OK",
            document_metadata=OCRDocumentMetadata(original_filename=f"{doc_id}.pdf", file_extension=".pdf", mime_type="application/pdf", file_size_bytes=500, detected_format="pdf"),
            quality_assessment=OCRQualityAssessment(overall_quality="readable", average_confidence=0.96),
            security_assessment=OCRSecurityAssessment(magic_bytes_verified=True),
            processing_summary="OK",
            classification_result=_clf(doc_id, dtype, cat),
        )

    deed_ocr = _ocr(
        "TD-1",
        "dld_electronic_title_deed",
        "property_ownership",
        [
            OCRExtractedField(field_name="title_deed_number", field_value="TD-999", source_page=1, confidence_score=0.96, extraction_method="deterministic_regex"),
            OCRExtractedField(field_name="owner_name", field_value="Ali Hassan", source_page=1, confidence_score=0.96, extraction_method="deterministic_regex"),
        ],
    )
    eid_ocr = _ocr(
        "EID-1",
        "uae_emirates_id",
        "identity",
        [
            OCRExtractedField(field_name="full_name", field_value="Ali Hassan", source_page=1, confidence_score=0.96, extraction_method="deterministic_regex"),
            OCRExtractedField(field_name="identity_number", field_value="784-1990-1234567-1", source_page=1, confidence_score=0.96, extraction_method="deterministic_regex"),
            OCRExtractedField(field_name="expiry_date", field_value="2029-10-10", source_page=1, confidence_score=0.96, extraction_method="deterministic_regex"),
        ],
    )
    return WorkflowRuntimeServices(
        pre_supplied_ocr_by_id={"TD-1": deed_ocr, "EID-1": eid_ocr},
    )


def test_backend_auto_publishes_verified_low_risk_property_and_records_notification(db_session) -> None:
    owner, _, prop = _seed_property(db_session, is_published=False)
    req = PropertyVerificationEvaluateIn(
        verification_id="BK-LOW-1",
        evaluation_date=date(2026, 12, 30),
        documents=[
            PropertyVerificationDocIn(document_id="TD-1", filename="deed.pdf"),
            PropertyVerificationDocIn(document_id="EID-1", filename="eid.pdf"),
        ],
    )
    out = doc_pub_svc.evaluate_property_verification_and_publication(
        db_session,
        property_id=prop.id,
        actor_user=owner,
        request_in=req,
        runtime_services=_mock_runtime_for_clean_docs(),
        compiled_graph=compile_document_verification_graph(checkpointer=create_workflow_checkpointer()),
    )
    db_session.refresh(prop)
    assert out.publication_decision == "auto_publish"
    assert out.publication_status == "published"
    assert out.is_published is True
    assert bool(prop.is_published) is True
    notifs = db_session.query(Notification).filter(Notification.property_id == prop.id).all()
    assert len(notifs) == 1
    assert notifs[0].event_key == "property_auto_published"


def test_backend_missing_price_prerequisite_prevents_publication(db_session) -> None:
    owner, _, prop = _seed_property(db_session, sale_price=None, is_published=False)
    req = PropertyVerificationEvaluateIn(
        verification_id="BK-NOPRICE-2",
        evaluation_date=date(2026, 12, 30),
        documents=[
            PropertyVerificationDocIn(document_id="TD-1", filename="deed.pdf"),
            PropertyVerificationDocIn(document_id="EID-1", filename="eid.pdf"),
        ],
    )
    out = doc_pub_svc.evaluate_property_verification_and_publication(
        db_session,
        property_id=prop.id,
        actor_user=owner,
        request_in=req,
        runtime_services=_mock_runtime_for_clean_docs(),
        compiled_graph=compile_document_verification_graph(checkpointer=create_workflow_checkpointer()),
    )
    db_session.refresh(prop)
    assert out.publication_decision == "hold_for_review"
    assert out.is_published is False
    assert bool(prop.is_published) is False
    assert out.risk_summary is not None
    assert "property_publication_prerequisites_unmet" in out.risk_summary["failed_checks"]


def test_backend_duplicate_publication_prevented_and_manager_authority_enforced(client, db_session) -> None:
    owner, manager, prop = _seed_property(db_session, is_published=True)
    prop.manager_id = manager.id
    sync_property_manager_assignment(
        db_session,
        prop,
        new_manager_id=manager.id,
        actor_user_id=owner.id,
        reason="Test Type B active manager assignment",
    )
    prop.management_authority = ManagementAuthority.manager
    db_session.commit()

    # Type B read-only Owner cannot trigger verification/publication mutation (403)
    owner_resp = client.post(
        f"/api/v1/properties/{prop.id}/verification/evaluate",
        headers=_auth(owner),
        json={"documents": [{"document_id": "TD-1", "filename": "deed.pdf", "extracted_text": "Title Deed TD-999"}]},
    )
    assert owner_resp.status_code == 403

    # Duplicate already-published check via active Manager stays idempotent
    req = PropertyVerificationEvaluateIn(
        verification_id="BK-DUP-3",
        evaluation_date=date(2026, 12, 30),
        documents=[
            PropertyVerificationDocIn(document_id="TD-1", filename="deed.pdf"),
            PropertyVerificationDocIn(document_id="EID-1", filename="eid.pdf"),
        ],
    )
    out = doc_pub_svc.evaluate_property_verification_and_publication(
        db_session,
        property_id=prop.id,
        actor_user=manager,
        request_in=req,
        runtime_services=_mock_runtime_for_clean_docs(),
        compiled_graph=compile_document_verification_graph(checkpointer=create_workflow_checkpointer()),
    )
    assert out.publication_status == "already_published"
    assert out.is_published is True
    assert out.publication_evidence["duplicate_prevented"] is True


def test_backend_db_commit_failure_rolls_back_and_keeps_unpublished(db_session, monkeypatch) -> None:
    owner, _, prop = _seed_property(db_session, is_published=False)

    orig_flush = db_session.flush

    def _boom_flush(*args, **kwargs):
        if prop.is_published:
            from sqlalchemy.exc import OperationalError
            raise OperationalError("UPDATE properties", {}, Exception("Deadlock"))
        return orig_flush(*args, **kwargs)

    monkeypatch.setattr(db_session, "flush", _boom_flush)
    req = PropertyVerificationEvaluateIn(
        verification_id="BK-DBERR-4",
        evaluation_date=date(2026, 12, 30),
        documents=[
            PropertyVerificationDocIn(document_id="TD-1", filename="deed.pdf"),
            PropertyVerificationDocIn(document_id="EID-1", filename="eid.pdf"),
        ],
    )
    out = doc_pub_svc.evaluate_property_verification_and_publication(
        db_session,
        property_id=prop.id,
        actor_user=owner,
        request_in=req,
        runtime_services=_mock_runtime_for_clean_docs(),
        compiled_graph=compile_document_verification_graph(checkpointer=create_workflow_checkpointer()),
    )
    db_session.refresh(prop)
    assert out.publication_decision == "auto_publish"
    assert out.publication_status == "publish_failed"
    assert out.is_published is False
    assert bool(prop.is_published) is False


def test_backend_checkpoint_pause_and_resume_after_correction_publishes(db_session) -> None:
    from app.schemas_ai import PropertyVerificationResumeIn

    owner, _, prop = _seed_property(db_session, is_published=False)
    shared_graph = compile_document_verification_graph(checkpointer=create_workflow_checkpointer())
    svc = _mock_runtime_for_clean_docs()
    eid_ocr = svc.pre_supplied_ocr_by_id["EID-1"]

    # First run with missing EID -> holds & pauses checkpoint cleanly
    paused = doc_pub_svc.evaluate_property_verification_and_publication(
        db_session,
        property_id=prop.id,
        actor_user=owner,
        request_in=PropertyVerificationEvaluateIn(
            verification_id="BK-RES-5",
            job_id="BK-JOB-RES-5",
            thread_id="BK-THR-RES-5",
            evaluation_date=date(2026, 12, 30),
            documents=[PropertyVerificationDocIn(document_id="TD-1", filename="deed.pdf")],
        ),
        runtime_services=svc,
        compiled_graph=shared_graph,
    )
    db_session.refresh(prop)
    assert paused.interrupted_for_human_review is True
    assert paused.is_published is False
    assert bool(prop.is_published) is False

    # Resume same checkpointed thread with missing document uploaded -> publishes in DB!
    resume_svc = WorkflowRuntimeServices(pre_supplied_ocr_by_id={"EID-1": eid_ocr})
    resumed = doc_pub_svc.resume_property_verification_and_publication(
        db_session,
        property_id=prop.id,
        actor_user=owner,
        request_in=PropertyVerificationResumeIn(
            thread_id="BK-THR-RES-5",
            job_id="BK-JOB-RES-5",
            action="resubmit_documents",
            decision_notes="Uploaded Emirates ID after review.",
            updated_documents=[PropertyVerificationDocIn(document_id="EID-1", filename="eid.pdf")],
        ),
        runtime_services=resume_svc,
        compiled_graph=shared_graph,
    )
    db_session.refresh(prop)
    assert resumed.workflow_status == "completed"
    assert resumed.publication_decision == "auto_publish"
    assert resumed.publication_status == "published"
    assert resumed.is_published is True
    assert bool(prop.is_published) is True
