"""FastAPI service connecting Five-Agent LangGraph Document Verification & Publication to MySQL."""

from __future__ import annotations

from datetime import date
import logging
from pathlib import Path
from typing import Any, Mapping, Optional, Sequence
import uuid

from fastapi import HTTPException
from sqlalchemy import inspect as sa_inspect
from sqlalchemy.exc import IntegrityError, SQLAlchemyError
from sqlalchemy.orm import Session

from app.models import ManagementAuthority, Property, PropertyStatus, Role, Unit, User
from app.owner_manager_deps import (
    assert_property_access,
    authorize_management_authority_actor,
    create_notification,
    get_active_manager_for_property,
    lock_property_row,
    property_mutex,
)
from app.owner_manager_models import (
    PropertyDetailMeta,
    PropertyDocument,
    PropertyVerificationRun,
    UnitDetailMeta,
)
from app.schemas_ai import (
    PropertyDocumentUploadOut,
    PropertyVerificationEvaluateIn,
    PropertyVerificationPublicationOut,
    PropertyVerificationResumeIn,
)
from app.services.ai_discovery_service import _ensure_propverse_ai_on_path, _resolve_candidate_category
from app.services.langgraph_checkpointer import SQLAlchemyCheckpointSaver
from app.services.property_document_storage import (
    DEFAULT_MAX_PROPERTY_DOC_BYTES,
    PropertyDocumentNotFoundError,
    PropertyDocumentStorageError,
    read_stored_property_document_bytes,
    store_property_document_bytes,
    validate_property_document_bytes,
)

logger = logging.getLogger(__name__)

_ensure_propverse_ai_on_path()

from workflows.document_verification import (  # noqa: E402
    DuplicateJobError,
    HumanReviewValidationError,
    JobRegistry,
    WorkflowRecoveryError,
    WorkflowRuntimeServices,
    WorkflowSubmissionDocument,
    compile_document_verification_graph,
    resume_document_verification_workflow_sync,
    run_document_verification_workflow_sync,
)

_REQUIRED_CHECKPOINT_TABLES: tuple[str, ...] = (
    "lg_checkpoints",
    "lg_checkpoint_blobs",
    "lg_checkpoint_writes",
    "property_verification_runs",
)


def ensure_durable_checkpoint_schema(db: Session) -> None:
    """Verify durable LangGraph SQL tables exist (never silently fall back to InMemorySaver)."""
    inspector = sa_inspect(db.get_bind())
    missing = [t for t in _REQUIRED_CHECKPOINT_TABLES if not inspector.has_table(t)]
    if missing:
        raise HTTPException(
            503,
            "Durable LangGraph checkpoint tables are missing ("
            + ", ".join(missing)
            + "). Apply migration 012_durable_verification_checkpoints_mysql.sql before running verification.",
        )


def build_durable_verification_graph(db: Session) -> Any:
    """Compile the existing Five-Agent LangGraph workflow with SQLAlchemy durable persistence."""
    ensure_durable_checkpoint_schema(db)
    saver = SQLAlchemyCheckpointSaver(db.get_bind())
    return compile_document_verification_graph(checkpointer=saver)


def _authorize_property_publication_actor(db: Session, property_id: int, user: User) -> Property:
    """Enforce Owner / active Manager / Admin authorization without bypassing management_authority."""
    prop = assert_property_access(db, user, property_id)
    if user.role in (Role.owner, Role.manager):
        authorize_management_authority_actor(db, property_id, user, prop=prop)
    elif user.role not in (Role.super_admin, Role.admin):
        raise HTTPException(403, "Insufficient permissions for property verification publication")
    return prop


def evaluate_property_publication_prerequisites(
    db: Session,
    prop: Property,
    *,
    detail: Optional[PropertyDetailMeta] = None,
) -> dict[str, Any]:
    """Validate existing Property listing prerequisites required before auto-publication."""
    detail_row = detail or (
        db.query(PropertyDetailMeta)
        .filter(PropertyDetailMeta.property_id == prop.id)
        .first()
    )
    unit_types = [
        ut
        for (ut,) in (
            db.query(UnitDetailMeta.unit_type)
            .join(Unit, Unit.id == UnitDetailMeta.unit_id)
            .filter(Unit.property_id == prop.id)
            .all()
        )
        if ut
    ]

    missing: list[str] = []
    status_val = prop.status.value if hasattr(prop.status, "value") else str(prop.status or "")
    if status_val.strip().lower() != PropertyStatus.available.value:
        missing.append(f"property_status_must_be_available (current='{status_val}')")

    listing_type = str(prop.listing_type or "").strip().lower()
    if listing_type not in ("sale", "rent"):
        missing.append("listing_type ('sale' or 'rent')")
    elif listing_type == "sale":
        if prop.sale_price is None or float(prop.sale_price) <= 0.0:
            missing.append("positive sale_price")
    else:
        if prop.rent_amount is None or float(prop.rent_amount) <= 0.0:
            missing.append("positive rent_amount")

    currency = str(prop.currency or "").strip().upper()
    if len(currency) != 3 or not currency.isalpha():
        missing.append("valid 3-letter currency")

    location = (prop.area or "").strip() or ((detail_row.district or "").strip() if detail_row else "")
    if not location:
        missing.append("property location / district")

    resolved_cat = _resolve_candidate_category(prop.property_type, unit_types)
    if resolved_cat == "unknown":
        missing.append(f"supported property_type (current='{prop.property_type}')")

    return {
        "property_id": prop.id,
        "prerequisites_satisfied": len(missing) == 0,
        "missing_prerequisites": missing,
        "status": status_val,
        "listing_type": listing_type or None,
        "currency": currency or None,
        "location": location or None,
        "resolved_category": resolved_cat,
    }


def _notify_publication_outcome(
    db: Session,
    *,
    prop: Property,
    actor_user_id: int,
    verification_id: str,
    title: str,
    message: str,
    notif_type: str,
    event_key: str,
    metadata: Mapping[str, Any],
) -> None:
    recipients: set[int] = set()
    if prop.owner_id:
        recipients.add(prop.owner_id)
    manager = get_active_manager_for_property(db, prop.id)
    if manager is not None and prop.management_authority == ManagementAuthority.manager:
        recipients.add(manager.id)
    if not recipients:
        recipients.add(actor_user_id)

    for uid in sorted(recipients):
        create_notification(
            db,
            user_id=uid,
            title=title,
            message=message,
            notif_type=notif_type,
            category="property_verification",
            event_key=event_key,
            event_identifier=f"{event_key}:{prop.id}:{verification_id}:u{uid}",
            property_id=prop.id,
            entity_type="property",
            entity_id=prop.id,
            metadata=dict(metadata),
        )


def create_authorized_property_publisher(
    db: Session,
    *,
    property_id: int,
    actor_user: User,
):
    """Build transactional MySQL publisher callback verifying authorization, prereqs, and DB write."""

    def _publish_executor(inp: Any, ctx: Any) -> dict[str, Any]:
        target_prop_id = int(getattr(inp, "property_id", property_id))
        if target_prop_id != property_id:
            return {
                "property_id": target_prop_id,
                "published": False,
                "verified_db_state": False,
                "status": "failed",
                "mock_adapter": False,
                "error_code": "PROPERTY_ID_MISMATCH",
                "error_message": "Publication payload property_id does not match authorized property.",
            }

        try:
            _authorize_property_publication_actor(db, property_id, actor_user)
            with property_mutex(property_id):
                locked = lock_property_row(db, property_id)

                if bool(locked.is_published):
                    return {
                        "property_id": property_id,
                        "published": True,
                        "verified_db_state": True,
                        "status": "already_published",
                        "duplicate_prevented": True,
                        "mock_adapter": False,
                        "audit_note": (
                            f"Property {property_id} is already published; duplicate update prevented."
                        ),
                    }

                prereqs = evaluate_property_publication_prerequisites(db, locked)
                if not prereqs["prerequisites_satisfied"]:
                    return {
                        "property_id": property_id,
                        "published": False,
                        "verified_db_state": False,
                        "status": "failed",
                        "mock_adapter": False,
                        "error_code": "PREREQUISITES_UNMET",
                        "error_message": (
                            "Cannot publish: missing prerequisites "
                            + ", ".join(prereqs["missing_prerequisites"])
                        ),
                    }

                locked.is_published = True
                db.flush()

                verified_flag = (
                    db.query(Property.is_published)
                    .filter(Property.id == property_id)
                    .scalar()
                )
                if not bool(verified_flag):
                    db.rollback()
                    return {
                        "property_id": property_id,
                        "published": False,
                        "verified_db_state": False,
                        "status": "failed",
                        "mock_adapter": False,
                        "error_code": "DB_VERIFICATION_FAILED",
                        "error_message": "Database update verification failed: is_published remained 0.",
                    }

                _notify_publication_outcome(
                    db,
                    prop=locked,
                    actor_user_id=actor_user.id,
                    verification_id=str(inp.verification_id),
                    title="Property Automatically Published",
                    message=(
                        f"Property '{locked.title}' passed Five-Agent document verification "
                        f"(risk={inp.risk_level}, score={inp.risk_score}) and is now published."
                    ),
                    notif_type="success",
                    event_key="property_auto_published",
                    metadata={
                        "verification_id": inp.verification_id,
                        "job_id": inp.job_id,
                        "publication_decision": inp.publication_decision,
                        "risk_level": inp.risk_level,
                        "risk_score": inp.risk_score,
                        "evidence": dict(inp.evidence or {}),
                    },
                )
                db.commit()
                db.refresh(locked)
                if not bool(locked.is_published):
                    return {
                        "property_id": property_id,
                        "published": False,
                        "verified_db_state": False,
                        "status": "failed",
                        "mock_adapter": False,
                        "error_code": "DB_COMMIT_VERIFICATION_FAILED",
                        "error_message": "Post-commit verification showed is_published=0.",
                    }

                return {
                    "property_id": property_id,
                    "published": True,
                    "verified_db_state": True,
                    "status": "published",
                    "duplicate_prevented": False,
                    "mock_adapter": False,
                    "audit_note": f"Property {property_id} published and verified in database.",
                }
        except HTTPException as exc:
            db.rollback()
            return {
                "property_id": property_id,
                "published": False,
                "verified_db_state": False,
                "status": "failed",
                "mock_adapter": False,
                "error_code": f"HTTP_{exc.status_code}",
                "error_message": str(exc.detail),
            }
        except SQLAlchemyError as exc:
            db.rollback()
            logger.exception("Database error during property %s publication", property_id)
            return {
                "property_id": property_id,
                "published": False,
                "verified_db_state": False,
                "status": "failed",
                "mock_adapter": False,
                "error_code": type(exc).__name__,
                "error_message": "Database update failed cleanly; property kept unpublished.",
            }
        except Exception as exc:
            db.rollback()
            logger.exception("Unexpected error during property %s publication", property_id)
            return {
                "property_id": property_id,
                "published": False,
                "verified_db_state": False,
                "status": "failed",
                "mock_adapter": False,
                "error_code": type(exc).__name__,
                "error_message": f"Publication aborted safely: {type(exc).__name__}",
            }

    return _publish_executor


def _stored_row_to_submission_doc(
    row: PropertyDocument,
    *,
    document_type_hint: Optional[str] = None,
    owner_role: Optional[str] = None,
    uploads_dir: Optional[Path | str] = None,
) -> WorkflowSubmissionDocument:
    ext = Path(row.filename).suffix.lower() if "." in row.filename else ".pdf"
    if len(ext) < 2:
        ext = ".pdf"
    mime = row.mime_type or "application/pdf"

    if row.storage_key:
        raw_bytes = read_stored_property_document_bytes(row.storage_key, uploads_dir=uploads_dir)
        return WorkflowSubmissionDocument(
            document_id=f"PDOC-{row.id}",
            original_filename=row.filename,
            file_extension=ext,
            mime_type=mime,
            file_size_bytes=len(raw_bytes),
            file_bytes=raw_bytes,
            document_type_hint=document_type_hint,  # type: ignore[arg-type]
            owner_role=owner_role,  # type: ignore[arg-type]
        )

    return WorkflowSubmissionDocument(
        document_id=f"PDOC-{row.id}",
        original_filename=row.filename,
        file_extension=ext,
        mime_type=mime,
        file_size_bytes=row.size_bytes or 0,
        document_type_hint=document_type_hint,  # type: ignore[arg-type]
        extracted_text=f"{row.title} ({row.doc_type})",
        owner_role=owner_role,  # type: ignore[arg-type]
    )


def _build_submission_docs(
    db: Session,
    *,
    property_id: int,
    docs_in: Sequence[Any],
    document_ids: Sequence[int] = (),
    uploads_dir: Optional[Path | str] = None,
) -> list[WorkflowSubmissionDocument]:
    if document_ids:
        rows = (
            db.query(PropertyDocument)
            .filter(
                PropertyDocument.property_id == property_id,
                PropertyDocument.id.in_(list(document_ids)),
            )
            .order_by(PropertyDocument.id.asc())
            .all()
        )
        found_ids = {r.id for r in rows}
        missing = [did for did in document_ids if did not in found_ids]
        if missing:
            raise HTTPException(
                404,
                f"Stored document(s) {missing} not found for property {property_id}.",
            )
        return [_stored_row_to_submission_doc(r, uploads_dir=uploads_dir) for r in rows]

    if docs_in:
        out: list[WorkflowSubmissionDocument] = []
        for d in docs_in:
            if getattr(d, "property_document_id", None) is not None:
                row = (
                    db.query(PropertyDocument)
                    .filter(
                        PropertyDocument.id == int(d.property_document_id),
                        PropertyDocument.property_id == property_id,
                    )
                    .first()
                )
                if not row:
                    raise HTTPException(
                        404,
                        f"Stored document {d.property_document_id} not found for property {property_id}.",
                    )
                out.append(
                    _stored_row_to_submission_doc(
                        row,
                        document_type_hint=d.document_type_hint,
                        owner_role=d.owner_role,
                        uploads_dir=uploads_dir,
                    )
                )
            else:
                out.append(
                    WorkflowSubmissionDocument(
                        document_id=d.document_id,
                        original_filename=d.filename,
                        file_extension=d.file_extension,
                        mime_type=d.mime_type,
                        file_size_bytes=len((d.extracted_text or "").encode("utf-8")) or 1,
                        document_type_hint=d.document_type_hint,
                        extracted_text=d.extracted_text,
                        owner_role=d.owner_role,
                    )
                )
        return out

    rows = (
        db.query(PropertyDocument)
        .filter(PropertyDocument.property_id == property_id)
        .order_by(PropertyDocument.id.asc())
        .all()
    )
    return [_stored_row_to_submission_doc(r, uploads_dir=uploads_dir) for r in rows]


def _workflow_result_to_out(
    res: Any,
    *,
    property_id: int,
    db_is_published: bool,
) -> PropertyVerificationPublicationOut:
    report_dict = res.final_report.model_dump(mode="json") if res.final_report is not None else None
    return PropertyVerificationPublicationOut(
        property_id=property_id,
        verification_id=res.verification_id,
        job_id=res.job_id,
        thread_id=res.thread_id,
        workflow_status=res.workflow_status,
        selected_action=res.selected_action,
        publication_decision=res.publication_decision,
        publication_status=res.publication_status,
        is_published=bool(db_is_published),
        interrupted_for_human_review=bool(res.interrupted_for_human_review),
        risk_summary=res.risk_summary,
        publication_evidence=res.publication_evidence,
        final_report=report_dict,
        errors=list(res.errors or []),
        warnings=list(res.warnings or []),
    )


def _persist_verification_run_state(
    db: Session,
    run_row: PropertyVerificationRun,
    res: Any,
) -> None:
    rs = res.risk_summary if isinstance(res.risk_summary, Mapping) else {}
    run_row.workflow_status = str(res.workflow_status)
    run_row.selected_action = res.selected_action
    run_row.publication_decision = str(res.publication_decision or "not_evaluated")
    run_row.publication_status = str(res.publication_status or "unpublished")
    run_row.risk_level = str(rs.get("overall_risk_level")) if rs.get("overall_risk_level") is not None else None
    run_row.risk_score = float(rs["risk_score"]) if rs.get("risk_score") is not None else None
    run_row.risk_summary_json = dict(rs) if rs else None
    run_row.publication_evidence_json = (
        dict(res.publication_evidence) if isinstance(res.publication_evidence, Mapping) else None
    )
    run_row.final_report_json = (
        res.final_report.model_dump(mode="json") if res.final_report is not None else None
    )
    run_row.is_resuming = False
    db.commit()

    # Emit legal_verification.updated (and property_listing.updated if active listing exists)
    try:
        from app.owner_manager_models import PropertyListing
        from app.services.broker_events import BrokerEventDispatcher

        BrokerEventDispatcher.dispatch(
            db,
            {
                "event_type": "legal_verification.updated",
                "idempotency_key": (
                    f"legal-verif:{run_row.property_id}:{run_row.verification_id}:"
                    f"{run_row.workflow_status}:{uuid.uuid4().hex[:8]}"
                ),
                "property_id": run_row.property_id,
                "source": "document_verification",
                "payload": {
                    "property_id": run_row.property_id,
                    "verification_run_id": run_row.verification_id,
                    "workflow_status": run_row.workflow_status,
                    "publication_decision": run_row.publication_decision,
                    "publication_status": run_row.publication_status,
                },
            },
            actor_user=None,
            commit=True,
        )
        if run_row.publication_decision == "auto_publish" or run_row.publication_status == "published":
            active_listing = (
                db.query(PropertyListing)
                .filter(
                    PropertyListing.property_id == run_row.property_id,
                    PropertyListing.status == "active",
                )
                .order_by(PropertyListing.id.desc())
                .first()
            )
            if active_listing is not None:
                BrokerEventDispatcher.dispatch(
                    db,
                    {
                        "event_type": "property_listing.updated",
                        "idempotency_key": (
                            f"pub-listing-upd:{active_listing.id}:{uuid.uuid4().hex[:8]}"
                        ),
                        "property_id": run_row.property_id,
                        "listing_id": active_listing.id,
                        "source": "document_verification",
                        "payload": {
                            "property_id": run_row.property_id,
                            "listing_id": active_listing.id,
                            "publication_status": run_row.publication_status,
                        },
                    },
                    actor_user=None,
                    commit=True,
                )
    except Exception as exc:
        logger.warning(
            "Verification automation event dispatch failed property_id=%s err=%s",
            run_row.property_id,
            exc,
        )


def evaluate_property_verification_and_publication(
    db: Session,
    *,
    property_id: int,
    actor_user: User,
    request_in: PropertyVerificationEvaluateIn,
    runtime_services: Optional[WorkflowRuntimeServices] = None,
    compiled_graph: Optional[Any] = None,
    job_registry: Optional[JobRegistry] = None,
    uploads_dir: Optional[Path | str] = None,
) -> PropertyVerificationPublicationOut:
    """Run Agents 1–5 + Final Publication Decision Checkpoint using durable SQL persistence."""
    prop = _authorize_property_publication_actor(db, property_id, actor_user)
    graph = compiled_graph or build_durable_verification_graph(db)

    detail = (
        db.query(PropertyDetailMeta)
        .filter(PropertyDetailMeta.property_id == prop.id)
        .first()
    )
    prereqs = evaluate_property_publication_prerequisites(db, prop, detail=detail)
    docs = _build_submission_docs(
        db,
        property_id=prop.id,
        docs_in=request_in.documents,
        document_ids=request_in.document_ids,
        uploads_dir=uploads_dir,
    )

    verif_id = request_in.verification_id or f"PROP-{prop.id}-{uuid.uuid4().hex[:8]}"
    resolved_job_id = request_in.job_id or f"JOB-{verif_id}-{uuid.uuid4().hex[:8]}"
    resolved_thread_id = request_in.thread_id or f"THR-{resolved_job_id}"
    eval_dt = request_in.evaluation_date or date.today()

    # Enforce durable multi-worker duplicate job/thread/verification protection in SQL
    existing_conflict = (
        db.query(PropertyVerificationRun)
        .filter(
            (PropertyVerificationRun.verification_id == verif_id)
            | (PropertyVerificationRun.job_id == resolved_job_id)
            | (PropertyVerificationRun.thread_id == resolved_thread_id)
        )
        .first()
    )
    if existing_conflict is not None:
        raise HTTPException(
            409,
            f"Verification run conflict for verification_id='{verif_id}' / job_id='{resolved_job_id}' / thread_id='{resolved_thread_id}'.",
        )

    run_row = PropertyVerificationRun(
        property_id=prop.id,
        owner_user_id=prop.owner_id,
        initiated_by_user_id=actor_user.id,
        verification_id=verif_id,
        job_id=resolved_job_id,
        thread_id=resolved_thread_id,
        verification_scenario=request_in.verification_scenario,
        workflow_status="running",
    )
    db.add(run_row)
    try:
        db.commit()
    except IntegrityError as exc:
        db.rollback()
        raise HTTPException(409, "Concurrent or duplicate verification run detected.") from exc

    prop_ctx: dict[str, Any] = {
        "declared_jurisdiction": "Dubai, UAE",
        "metadata": {
            "property_id": prop.id,
            "property_reference": f"PROP-{prop.id}",
            "declared_location": prop.area,
            "declared_title_deed_number": detail.title_deed_number if detail else None,
            "declared_plot_number": detail.makani_number if detail else None,
            "declared_area_sqft": float(prop.area_sqft) if prop.area_sqft else (float(detail.total_area_sqft) if detail and detail.total_area_sqft else None),
        },
    }

    svc = runtime_services or WorkflowRuntimeServices()
    svc.actor_user_id = actor_user.id
    svc.actor_role = "backend_service"
    if svc.publication_executor is None:
        svc.publication_executor = create_authorized_property_publisher(
            db, property_id=prop.id, actor_user=actor_user
        )

    try:
        res = run_document_verification_workflow_sync(
            documents=docs,
            verification_id=verif_id,
            verification_scenario=request_in.verification_scenario,
            evaluation_date=eval_dt,
            job_id=resolved_job_id,
            thread_id=resolved_thread_id,
            property_reference=str(prop.id),
            property_context=prop_ctx,
            property_publication_prerequisites=prereqs,
            compiled_graph=graph,
            runtime_services=svc,
            job_registry=job_registry,
        )
    except DuplicateJobError as exc:
        run_row.workflow_status = "failed"
        db.commit()
        raise HTTPException(409, str(exc)) from exc
    except Exception:
        run_row.workflow_status = "failed"
        db.commit()
        raise

    _persist_verification_run_state(db, run_row, res)
    db.refresh(prop)
    return _workflow_result_to_out(
        res, property_id=prop.id, db_is_published=bool(prop.is_published)
    )


def resume_property_verification_and_publication(
    db: Session,
    *,
    property_id: int,
    actor_user: User,
    request_in: PropertyVerificationResumeIn,
    runtime_services: Optional[WorkflowRuntimeServices] = None,
    compiled_graph: Optional[Any] = None,
    uploads_dir: Optional[Path | str] = None,
) -> PropertyVerificationPublicationOut:
    """Resume a durable SQL-checkpointed verification thread with strict concurrency & ownership locks."""
    prop = _authorize_property_publication_actor(db, property_id, actor_user)
    graph = compiled_graph or build_durable_verification_graph(db)

    with property_mutex(property_id):
        lock_property_row(db, property_id)
        run_row = (
            db.query(PropertyVerificationRun)
            .filter(
                PropertyVerificationRun.thread_id == request_in.thread_id,
                PropertyVerificationRun.job_id == request_in.job_id,
            )
            .populate_existing()
            .with_for_update()
            .first()
        )
        if run_row is None:
            raise HTTPException(
                404,
                f"No durable verification run found for thread '{request_in.thread_id}' (job '{request_in.job_id}').",
            )
        if run_row.property_id != property_id or (
            prop.owner_id is not None and run_row.owner_user_id is not None and run_row.owner_user_id != prop.owner_id
        ):
            raise HTTPException(403, "Verification thread does not belong to this property/owner scope.")
        if bool(run_row.is_resuming):
            raise HTTPException(
                409,
                "Concurrent resume prevented: verification thread is already being resumed.",
            )
        if run_row.workflow_status != "waiting_for_human_review":
            raise HTTPException(
                409,
                f"Verification thread cannot be resumed from status '{run_row.workflow_status}'.",
            )
        run_row.is_resuming = True
        db.commit()

    try:
        prereqs = evaluate_property_publication_prerequisites(db, prop)
        svc = runtime_services or WorkflowRuntimeServices()
        svc.actor_user_id = actor_user.id
        svc.actor_role = "backend_service"
        if svc.publication_executor is None:
            svc.publication_executor = create_authorized_property_publisher(
                db, property_id=prop.id, actor_user=actor_user
            )

        rev_payload: dict[str, Any] = {
            "action": request_in.action,
            "reviewer_id": f"USER-{actor_user.id}",
            "decision_notes": request_in.decision_notes,
            "finding_ids": list(request_in.finding_ids),
            "updated_publication_prerequisites": prereqs,
        }

        updated_docs_list: list[dict[str, Any]] = []
        if request_in.updated_document_ids:
            stored_rows = (
                db.query(PropertyDocument)
                .filter(
                    PropertyDocument.property_id == property_id,
                    PropertyDocument.id.in_(list(request_in.updated_document_ids)),
                )
                .order_by(PropertyDocument.id.asc())
                .all()
            )
            found_ids = {r.id for r in stored_rows}
            missing = [did for did in request_in.updated_document_ids if did not in found_ids]
            if missing:
                raise HTTPException(404, f"Updated document(s) {missing} not found for property {property_id}.")
            for row in stored_rows:
                sub = _stored_row_to_submission_doc(row, uploads_dir=uploads_dir)
                updated_docs_list.append(sub.model_dump())

        for d in request_in.updated_documents:
            if d.property_document_id is not None:
                row = (
                    db.query(PropertyDocument)
                    .filter(
                        PropertyDocument.id == int(d.property_document_id),
                        PropertyDocument.property_id == property_id,
                    )
                    .first()
                )
                if not row:
                    raise HTTPException(404, f"Updated document {d.property_document_id} not found for property {property_id}.")
                sub = _stored_row_to_submission_doc(
                    row,
                    document_type_hint=d.document_type_hint,
                    owner_role=d.owner_role,
                    uploads_dir=uploads_dir,
                )
                updated_docs_list.append(sub.model_dump())
            else:
                updated_docs_list.append(
                    {
                        "document_id": d.document_id,
                        "original_filename": d.filename,
                        "file_extension": d.file_extension,
                        "mime_type": d.mime_type,
                        "file_size_bytes": len((d.extracted_text or "").encode("utf-8")) or 1,
                        "document_type_hint": d.document_type_hint,
                        "extracted_text": d.extracted_text,
                        "owner_role": d.owner_role,
                    }
                )
        if updated_docs_list:
            rev_payload["updated_documents"] = updated_docs_list

        try:
            res = resume_document_verification_workflow_sync(
                compiled_graph=graph,
                thread_id=request_in.thread_id,
                job_id=request_in.job_id,
                reviewer_decision=rev_payload,
                runtime_services=svc,
            )
        except WorkflowRecoveryError as exc:
            raise HTTPException(404, str(exc)) from exc
        except HumanReviewValidationError as exc:
            raise HTTPException(422, str(exc)) from exc

        _persist_verification_run_state(db, run_row, res)
        db.refresh(prop)
        return _workflow_result_to_out(
            res, property_id=prop.id, db_is_published=bool(prop.is_published)
        )
    except Exception:
        db.rollback()
        locked_run = (
            db.query(PropertyVerificationRun)
            .filter(PropertyVerificationRun.id == run_row.id)
            .first()
        )
        if locked_run is not None and locked_run.is_resuming:
            locked_run.is_resuming = False
            db.commit()
        raise


def get_property_verification_run_status(
    db: Session,
    *,
    property_id: int,
    thread_id: str,
    actor_user: User,
) -> PropertyVerificationPublicationOut:
    """Recover verification state & checkpoint metadata for an authorized property actor."""
    prop = _authorize_property_publication_actor(db, property_id, actor_user)
    ensure_durable_checkpoint_schema(db)

    run_row = (
        db.query(PropertyVerificationRun)
        .filter(PropertyVerificationRun.thread_id == thread_id)
        .first()
    )
    if run_row is None:
        raise HTTPException(404, f"Verification run '{thread_id}' not found.")
    if run_row.property_id != property_id or (
        prop.owner_id is not None and run_row.owner_user_id is not None and run_row.owner_user_id != prop.owner_id
    ):
        raise HTTPException(403, "Verification thread does not belong to this property/owner scope.")

    saver = SQLAlchemyCheckpointSaver(db.get_bind())
    ckpt = saver.get_tuple({"configurable": {"thread_id": thread_id, "checkpoint_ns": ""}})
    if ckpt is None and run_row.workflow_status == "waiting_for_human_review":
        raise HTTPException(404, "Durable checkpoint state missing for verification thread.")

    return PropertyVerificationPublicationOut(
        property_id=prop.id,
        verification_id=run_row.verification_id,
        job_id=run_row.job_id,
        thread_id=run_row.thread_id,
        workflow_status=run_row.workflow_status,
        selected_action=run_row.selected_action,
        publication_decision=run_row.publication_decision,
        publication_status=run_row.publication_status,
        is_published=bool(prop.is_published),
        interrupted_for_human_review=(run_row.workflow_status == "waiting_for_human_review"),
        risk_summary=run_row.risk_summary_json,
        publication_evidence=run_row.publication_evidence_json,
        final_report=run_row.final_report_json,
        errors=[],
        warnings=[],
    )


def upload_and_store_property_document(
    db: Session,
    *,
    property_id: int,
    actor_user: User,
    filename: str,
    declared_mime_type: Optional[str],
    raw_bytes: bytes,
    title: str,
    doc_type: str = "Title Deed",
    document_type_hint: Optional[str] = None,
    expires_at: Optional[date] = None,
    run_verification: bool = False,
    verification_scenario: str = "property_ownership_verification",
    evaluation_date: Optional[date] = None,
    thread_id: Optional[str] = None,
    job_id: Optional[str] = None,
    uploads_dir: Optional[Path | str] = None,
    max_bytes: int = DEFAULT_MAX_PROPERTY_DOC_BYTES,
    runtime_services: Optional[WorkflowRuntimeServices] = None,
) -> PropertyDocumentUploadOut:
    """Validate, store securely, persist PropertyDocument metadata, and optionally run OCR + verification."""
    prop = _authorize_property_publication_actor(db, property_id, actor_user)

    try:
        safe_name, ext, clean_mime, page_count = validate_property_document_bytes(
            filename=filename,
            declared_mime_type=declared_mime_type,
            raw_bytes=raw_bytes,
            max_bytes=max_bytes,
        )
        storage_key = store_property_document_bytes(
            property_id=prop.id,
            raw_bytes=raw_bytes,
            extension=ext,
            uploads_dir=uploads_dir,
        )
    except PropertyDocumentStorageError as exc:
        raise HTTPException(exc.status_code, exc.detail) from exc

    doc = PropertyDocument(
        property_id=prop.id,
        title=(title or safe_name).strip(),
        doc_type=(doc_type or "Other").strip(),
        filename=safe_name,
        storage_key=storage_key,
        mime_type=clean_mime,
        size_bytes=len(raw_bytes),
        uploaded_by_user_id=actor_user.id,
        expires_at=expires_at,
    )
    db.add(doc)
    db.commit()
    db.refresh(doc)

    verif_out: Optional[PropertyVerificationPublicationOut] = None
    if run_verification:
        if thread_id and job_id:
            verif_out = resume_property_verification_and_publication(
                db,
                property_id=prop.id,
                actor_user=actor_user,
                request_in=PropertyVerificationResumeIn(
                    thread_id=thread_id,
                    job_id=job_id,
                    action="resubmit_documents",
                    decision_notes=f"Uploaded document #{doc.id} ({safe_name}) for verification.",
                    updated_document_ids=[doc.id],
                ),
                runtime_services=runtime_services,
                uploads_dir=uploads_dir,
            )
        else:
            verif_out = evaluate_property_verification_and_publication(
                db,
                property_id=prop.id,
                actor_user=actor_user,
                request_in=PropertyVerificationEvaluateIn(
                    verification_scenario=verification_scenario,
                    evaluation_date=evaluation_date,
                ),
                runtime_services=runtime_services,
                uploads_dir=uploads_dir,
            )

    return PropertyDocumentUploadOut(
        id=doc.id,
        property_id=prop.id,
        title=doc.title,
        doc_type=doc.doc_type,
        filename=doc.filename,
        mime_type=clean_mime,
        size_bytes=len(raw_bytes),
        page_count=page_count,
        verification=verif_out,
    )


def retrieve_stored_property_document(
    db: Session,
    *,
    property_id: int,
    document_id: int,
    actor_user: User,
    uploads_dir: Optional[Path | str] = None,
) -> tuple[PropertyDocument, bytes]:
    """Authenticate, enforce property access, and return stored document bytes via server storage_key."""
    assert_property_access(db, actor_user, property_id)
    doc = (
        db.query(PropertyDocument)
        .filter(
            PropertyDocument.id == document_id,
            PropertyDocument.property_id == property_id,
        )
        .first()
    )
    if doc is None or not doc.storage_key:
        raise HTTPException(404, "Stored property document not found.")
    try:
        raw_bytes = read_stored_property_document_bytes(doc.storage_key, uploads_dir=uploads_dir)
    except PropertyDocumentNotFoundError as exc:
        raise HTTPException(404, exc.detail) from exc
    except PropertyDocumentStorageError as exc:
        raise HTTPException(exc.status_code, exc.detail) from exc
    return doc, raw_bytes
