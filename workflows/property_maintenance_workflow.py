"""Offline prototype orchestrating an in-memory end-to-end property maintenance run.

NOTE: Production multi-actor state transitions (notifications, approvals, job offers,
acceptance/decline, and repair execution) belong to the FastAPI backend (`propverse-ai-backend`).
"""

import operator
from typing import (
    Annotated,
    Any,
    Literal,
    Mapping,
    NotRequired,
    Optional,
    Sequence,
    TypedDict,
)

from langgraph.graph import END, START, StateGraph
from pydantic import BaseModel, ConfigDict, Field

from agents.complaint_agent import ComplaintAgentError, analyze_complaint
from agents.emergency_agent import EmergencyAgentError, assess_emergency
from agents.predictive_agent import PredictiveMaintenanceReport, analyze_predictive_maintenance
from agents.technician_agent import TechnicianAgentError, match_technicians
from schemas.complaint_schema import ComplaintAnalysis
from schemas.emergency_schema import EmergencyAssessment
from schemas.technician_schema import TechnicianRecommendation
from schemas.workflow_schema import WorkflowState
from services.image_storage import ImageUploadMetadata, RepairImageService
from services.notification_service import NotificationDeliveryRecord
from services.technician_directory import TechnicianDirectoryService
from services.technician_dispatch_service import (
    DispatchAssignment,
    ReassignmentResult,
    TechnicianDispatchService,
    TechnicianJobOffer,
)
from services.visual_inspection_service import (
    VisualInspectionResult,
    VisualInspectionService,
)
from workflows.approval_workflow import (
    OwnerApprovalWorkflowResult,
    run_owner_approval_workflow,
)
from workflows.complaint_workflow import (
    _build_emergency_context,
    _derive_tier_outcome,
)
from workflows.property_memory_workflow import (
    PropertyIsolationError,
    PropertyMemoryError,
    PropertyPassport,
    add_maintenance_record,
    build_property_history_context,
)
from workflows.repair_job_workflow import (
    RepairJob,
    create_repair_job,
    transition_repair_job,
)
from workflows.repair_verification_workflow import (
    RepairEvidence,
    RepairVerificationResult,
    TenantConfirmation,
    verify_repair,
)

WorkflowStage = Literal[
    "complaint_analysis",
    "emergency_assessment",
    "property_history_retrieval",
    "technician_recommendations",
    "owner_approval",
    "repair_job_lifecycle",
    "repair_verification",
    "property_passport_update",
    "predictive_maintenance",
]

PredictiveStatus = Literal["skipped", "completed", "failed"]


class _OrchestratorState(TypedDict):
    """Internal LangGraph state for the unified maintenance lifecycle."""

    complaint_id: str
    property_id: str
    complaint_text: str
    complaint_analysis: NotRequired[Optional[ComplaintAnalysis]]
    emergency_assessment: NotRequired[Optional[EmergencyAssessment]]
    tier: NotRequired[Optional[str]]
    emergency_escalation_required: NotRequired[bool]
    immediate_safety_guidance: NotRequired[Optional[str]]
    property_memory: NotRequired[Optional[dict[str, Any]]]
    technician_recommendations: NotRequired[list[TechnicianRecommendation]]
    approval_result: NotRequired[Optional[OwnerApprovalWorkflowResult]]
    repair_job: NotRequired[Optional[RepairJob]]
    technician_offers: NotRequired[list[TechnicianJobOffer]]
    dispatch_assignment: NotRequired[Optional[DispatchAssignment]]
    assignment_history: NotRequired[list[DispatchAssignment]]
    reassignment_history: NotRequired[list[ReassignmentResult]]
    dispatch_notifications: NotRequired[list[NotificationDeliveryRecord]]
    no_technician_available: NotRequired[bool]
    notification_dispatched: NotRequired[bool]
    technician_dispatched: NotRequired[bool]
    verification_result: NotRequired[Optional[RepairVerificationResult]]
    updated_property_passport: NotRequired[Optional[PropertyPassport]]
    predictive_maintenance_status: NotRequired[PredictiveStatus]
    predictive_maintenance_report: NotRequired[Optional[PredictiveMaintenanceReport]]
    predictive_maintenance_error: NotRequired[Optional[str]]
    completed_stages: NotRequired[Annotated[list[WorkflowStage], operator.add]]
    skipped_stages: NotRequired[Annotated[list[WorkflowStage], operator.add]]
    last_completed_stage: NotRequired[Optional[WorkflowStage]]
    pending_stage: NotRequired[Optional[WorkflowStage]]
    failed_stage: NotRequired[Optional[WorkflowStage]]
    halted: NotRequired[bool]
    errors: NotRequired[Annotated[list[str], operator.add]]


class PropertyMaintenanceWorkflowResult(BaseModel):
    """Structured end-to-end result across all PROPVERSE AI lifecycle stages."""

    model_config = ConfigDict(str_strip_whitespace=True)

    complaint_id: str = Field(..., min_length=1)
    property_id: str = Field(..., min_length=1)
    complaint_text: str = Field(..., min_length=1)
    complaint_analysis: Optional[ComplaintAnalysis] = None
    emergency_assessment: Optional[EmergencyAssessment] = None
    tier: Optional[str] = None
    emergency_escalation_required: bool = False
    immediate_safety_guidance: Optional[str] = None
    safety_guidance_delayed: Literal[False] = False
    emergency_cleared: Literal[False] = False
    property_memory: Optional[dict[str, Any]] = None
    technician_recommendations: list[TechnicianRecommendation] = Field(default_factory=list)
    approval_result: Optional[OwnerApprovalWorkflowResult] = None
    repair_job: Optional[RepairJob] = None
    technician_offers: list[TechnicianJobOffer] = Field(default_factory=list)
    dispatch_assignment: Optional[DispatchAssignment] = None
    assignment_history: list[DispatchAssignment] = Field(default_factory=list)
    reassignment_history: list[ReassignmentResult] = Field(default_factory=list)
    dispatch_notifications: list[NotificationDeliveryRecord] = Field(default_factory=list)
    no_technician_available: bool = False
    verification_result: Optional[RepairVerificationResult] = None
    updated_property_passport: Optional[PropertyPassport] = None
    predictive_maintenance_status: PredictiveStatus = "skipped"
    predictive_maintenance_report: Optional[PredictiveMaintenanceReport] = None
    predictive_maintenance_error: Optional[str] = None
    completed_stages: list[WorkflowStage] = Field(default_factory=list)
    skipped_stages: list[WorkflowStage] = Field(default_factory=list)
    last_completed_stage: Optional[WorkflowStage] = None
    pending_stage: Optional[WorkflowStage] = None
    failed_stage: Optional[WorkflowStage] = None
    errors: list[str] = Field(default_factory=list)
    auto_approved: Literal[False] = False
    notification_dispatched: bool = False
    technician_dispatched: bool = False
    persisted: Literal[False] = False


def _build_workflow_snapshot(state: _OrchestratorState) -> WorkflowState:
    """Build a WorkflowState-compatible mapping from orchestrator state."""
    analysis = state.get("complaint_analysis")
    assessment = state.get("emergency_assessment")
    final_result: Optional[dict[str, Any]] = None

    if analysis is not None and assessment is not None:
        tier_outcome = _derive_tier_outcome(
            assessment,
            analysis=analysis,
            complaint_text=state.get("complaint_text"),
        )
        final_result = {
            "complaint_id": state["complaint_id"],
            "property_id": state["property_id"],
            "complaint_analysis": analysis.model_dump(),
            "emergency_assessment": assessment.model_dump(),
            "immediate_safety_guidance": assessment.immediate_safety_guidance,
            "property_memory": state.get("property_memory"),
            **tier_outcome,
        }

    return {
        "complaint_id": state["complaint_id"],
        "property_id": state["property_id"],
        "complaint_text": state["complaint_text"],
        "complaint_analysis": analysis,
        "emergency_assessment": assessment,
        "property_memory": state.get("property_memory"),
        "technician_recommendations": list(state.get("technician_recommendations") or []),
        "emergency_escalation_required": bool(state.get("emergency_escalation_required", False)),
        "final_result": final_result,
        "errors": list(state.get("errors") or []),
    }


def build_property_maintenance_workflow(
    *,
    complaint_llm: Optional[Any] = None,
    emergency_llm: Optional[Any] = None,
    technician_llm: Optional[Any] = None,
    predictive_llm: Optional[Any] = None,
    property_passport: Optional[PropertyPassport] = None,
    technicians: Optional[Sequence[Mapping[str, Any] | TechnicianRecommendation]] = None,
    required_qualifications: Optional[Sequence[str]] = None,
    service_area: Optional[str] = None,
    max_technicians: int = 3,
    use_llm_reranking: bool = False,
    owner_contact: Optional[Mapping[str, Any]] = None,
    approval_decision: Optional[str] = None,
    selected_technician_id: Optional[str] = None,
    job_id: Optional[str] = None,
    repair_transitions: Optional[Sequence[str]] = None,
    repair_evidence: Optional[RepairEvidence | Mapping[str, Any]] = None,
    tenant_confirmation: Optional[TenantConfirmation | Mapping[str, Any] | str] = None,
    recorded_at: Optional[str] = None,
    enable_predictive_maintenance: bool = False,
    technician_directory: Optional[TechnicianDirectoryService] = None,
    dispatch_service: Optional[TechnicianDispatchService] = None,
    enable_technician_dispatch: bool = False,
    technician_responses: Optional[Mapping[str, str]] = None,
    repair_images: Optional[Sequence[Mapping[str, Any] | ImageUploadMetadata]] = None,
    image_service: Optional[RepairImageService] = None,
    visual_inspection: Optional[VisualInspectionResult] = None,
    visual_inspection_service: Optional[VisualInspectionService] = None,
    run_visual_inspection: bool = False,
) -> Any:
    """Build and compile the unified LangGraph StateGraph for PROPVERSE AI."""

    def complaint_analysis_node(state: _OrchestratorState) -> dict[str, Any]:
        try:
            analysis = analyze_complaint(
                state["complaint_text"],
                property_memory=state.get("property_memory"),
                llm=complaint_llm,
            )
        except ComplaintAgentError as exc:
            return {
                "failed_stage": "complaint_analysis",
                "halted": True,
                "errors": [f"Complaint analysis failed: {exc}"],
            }
        except Exception as exc:
            return {
                "failed_stage": "complaint_analysis",
                "halted": True,
                "errors": [f"Unexpected complaint analysis error: {exc}"],
            }

        return {
            "complaint_analysis": analysis,
            "completed_stages": ["complaint_analysis"],
            "last_completed_stage": "complaint_analysis",
        }

    def emergency_assessment_node(state: _OrchestratorState) -> dict[str, Any]:
        analysis = state.get("complaint_analysis")
        if analysis is None:
            return {"halted": True}

        emergency_input = _build_emergency_context(state["complaint_text"], analysis)
        try:
            assessment = assess_emergency(
                emergency_input,
                raw_complaint_text=state["complaint_text"],
                llm=emergency_llm,
            )
        except EmergencyAgentError as exc:
            return {
                "failed_stage": "emergency_assessment",
                "halted": True,
                "errors": [f"Emergency assessment failed: {exc}"],
            }
        except Exception as exc:
            return {
                "failed_stage": "emergency_assessment",
                "halted": True,
                "errors": [f"Unexpected emergency assessment error: {exc}"],
            }

        tier_outcome = _derive_tier_outcome(
            assessment,
            analysis=analysis,
            complaint_text=state.get("complaint_text"),
        )
        return {
            "emergency_assessment": assessment,
            "tier": tier_outcome["tier"],
            "emergency_escalation_required": tier_outcome["emergency_escalation_required"],
            "immediate_safety_guidance": assessment.immediate_safety_guidance,
            "completed_stages": ["emergency_assessment"],
            "last_completed_stage": "emergency_assessment",
        }

    def property_history_node(state: _OrchestratorState) -> dict[str, Any]:
        current_property_id = state["property_id"]
        if property_passport is not None:
            context = build_property_history_context(
                property_passport,
                property_id=current_property_id,
            )
            return {
                "property_memory": context,
                "completed_stages": ["property_history_retrieval"],
                "last_completed_stage": "property_history_retrieval",
            }

        existing_memory = state.get("property_memory")
        if existing_memory is not None:
            if not isinstance(existing_memory, Mapping):
                raise ValueError("property_memory must be a mapping when provided.")
            mem_property_id = existing_memory.get("property_id")
            if mem_property_id is not None and str(mem_property_id).strip() != current_property_id:
                raise PropertyIsolationError(
                    f"Property isolation violation: workflow property_id is '{current_property_id}' "
                    f"but property_memory is for '{mem_property_id}'."
                )
            return {
                "property_memory": dict(existing_memory),
                "completed_stages": ["property_history_retrieval"],
                "last_completed_stage": "property_history_retrieval",
            }

        return {
            "property_memory": None,
            "skipped_stages": ["property_history_retrieval"],
        }

    def technician_recommendations_node(state: _OrchestratorState) -> dict[str, Any]:
        analysis = state.get("complaint_analysis")
        assessment = state.get("emergency_assessment")
        if analysis is None or assessment is None:
            return {"halted": True}

        effective_directory = technician_directory
        if effective_directory is None and enable_technician_dispatch and technicians is None:
            effective_directory = TechnicianDirectoryService()

        try:
            recommendations = match_technicians(
                analysis,
                list(technicians) if technicians is not None else (None if effective_directory is not None else []),
                emergency_assessment=assessment,
                required_qualifications=required_qualifications,
                service_area=service_area,
                max_results=max_technicians,
                use_llm_reranking=use_llm_reranking,
                llm=technician_llm,
                technician_directory=effective_directory,
            )
        except TechnicianAgentError as exc:
            return {
                "failed_stage": "technician_recommendations",
                "halted": True,
                "errors": [f"Technician matching failed: {exc}"],
            }

        return {
            "technician_recommendations": recommendations,
            "completed_stages": ["technician_recommendations"],
            "last_completed_stage": "technician_recommendations",
        }

    def owner_approval_node(state: _OrchestratorState) -> dict[str, Any]:
        snapshot = _build_workflow_snapshot(state)
        approval = run_owner_approval_workflow(
            snapshot,
            state.get("technician_recommendations"),
            owner_contact=owner_contact,
            approval_decision=approval_decision,
        )
        updates: dict[str, Any] = {
            "approval_result": approval,
            "completed_stages": ["owner_approval"],
            "last_completed_stage": "owner_approval",
        }
        if approval.approval_status == "approval_pending":
            updates["pending_stage"] = "owner_approval"
        return updates

    def repair_job_lifecycle_node(state: _OrchestratorState) -> dict[str, Any]:
        approval = state.get("approval_result")
        if approval is None or approval.approval_status != "approval_granted":
            return {
                "repair_job": None,
                "skipped_stages": ["repair_job_lifecycle"],
            }

        snapshot = _build_workflow_snapshot(state)
        job = create_repair_job(
            snapshot,
            approval_result=approval,
            technician_recommendations=state.get("technician_recommendations"),
            selected_technician_id=selected_technician_id,
            job_id=job_id,
        )

        if not enable_technician_dispatch and dispatch_service is None:
            if repair_transitions:
                for target_status in repair_transitions:
                    job = transition_repair_job(job, target_status)

            return {
                "repair_job": job,
                "completed_stages": ["repair_job_lifecycle"],
                "last_completed_stage": "repair_job_lifecycle",
            }

        svc = dispatch_service if dispatch_service is not None else TechnicianDispatchService()
        svc.register_job(job)

        reassignment_history: list[ReassignmentResult] = []
        assignment: Optional[DispatchAssignment] = None
        dispatched = False
        no_tech = False
        pending_acceptance = False

        if not job.recommended_technicians:
            reassigned = svc.reassign_job(
                job.job_id,
                reason="No eligible technicians matched.",
            )
            reassignment_history.append(reassigned)
            assignment = svc.get_assignment(job.job_id)
            job = svc.get_job(job.job_id)
            no_tech = True
        else:
            initial_tech_id = (
                job.referenced_technician_id
                or job.recommended_technicians[0].technician_id
            )
            current_offer: Optional[TechnicianJobOffer] = svc.send_job_offer(
                job, initial_tech_id
            )
            responses = {
                str(k).strip(): str(v).strip().lower()
                for k, v in (technician_responses or {}).items()
            }

            while current_offer is not None:
                action = responses.get(current_offer.technician_id, "pending")
                if action == "accepted":
                    svc.accept_job_offer(
                        current_offer.offer_id, current_offer.technician_id
                    )
                    job, assignment = svc.confirm_dispatch(
                        job, current_offer.offer_id
                    )
                    dispatched = True
                    break
                if action in ("rejected", "declined"):
                    _, reassign = svc.reject_job_offer(
                        current_offer.offer_id,
                        current_offer.technician_id,
                        auto_reassign=True,
                    )
                    if reassign is not None:
                        reassignment_history.append(reassign)
                        current_offer = reassign.new_offer
                        if reassign.exhausted:
                            assignment = svc.get_assignment(job.job_id)
                            job = svc.get_job(job.job_id)
                            no_tech = True
                            break
                    else:
                        current_offer = None
                elif action in ("expired", "timed_out"):
                    _, reassign = svc.expire_job_offer(
                        current_offer.offer_id,
                        auto_reassign=True,
                    )
                    if reassign is not None:
                        reassignment_history.append(reassign)
                        current_offer = reassign.new_offer
                        if reassign.exhausted:
                            assignment = svc.get_assignment(job.job_id)
                            job = svc.get_job(job.job_id)
                            no_tech = True
                            break
                    else:
                        current_offer = None
                else:
                    pending_acceptance = True
                    assignment = DispatchAssignment(
                        assignment_id=svc._store.next_assignment_id(job.job_id),
                        job_id=job.job_id,
                        complaint_id=job.complaint_id,
                        property_id=job.property_id,
                        technician_id=current_offer.technician_id,
                        offer_id=current_offer.offer_id,
                        status="pending_acceptance",
                    )
                    job = svc.get_job(job.job_id)
                    break

        if dispatched and repair_transitions:
            for target_status in repair_transitions:
                if target_status.strip().lower() == "scheduled" and job.status == "scheduled":
                    continue
                if target_status.strip().lower() == "completed":
                    job, completed_assignment = svc.complete_job(job.job_id, job=job)
                    if completed_assignment is not None:
                        assignment = completed_assignment
                elif target_status.strip().lower() == "cancelled":
                    job, cancelled_assignment, _ = svc.cancel_job(job.job_id, job=job)
                    if cancelled_assignment is not None:
                        assignment = cancelled_assignment
                    dispatched = False
                else:
                    job = transition_repair_job(job, target_status)
                    svc.register_job(job)

        all_offers = svc.list_job_offers(job.job_id)
        all_history = svc.get_assignment_history(job.job_id)
        offer_notif_ids = {
            o.notification_id for o in all_offers if o.notification_id
        } | {a.notification_id for a in all_history if a.notification_id}
        related_notifs = [
            n
            for n in svc._notifications.list_notifications()
            if n.notification_id in offer_notif_ids
        ]

        updates: dict[str, Any] = {
            "repair_job": job,
            "technician_offers": all_offers,
            "dispatch_assignment": assignment,
            "assignment_history": all_history,
            "reassignment_history": reassignment_history,
            "dispatch_notifications": related_notifs,
            "no_technician_available": no_tech,
            "notification_dispatched": bool(job.notification_dispatched),
            "technician_dispatched": dispatched,
            "completed_stages": ["repair_job_lifecycle"],
            "last_completed_stage": "repair_job_lifecycle",
        }
        if pending_acceptance:
            updates["pending_stage"] = "repair_job_lifecycle"
        return updates

    def repair_verification_node(state: _OrchestratorState) -> dict[str, Any]:
        job = state.get("repair_job")
        if (
            job is None
            or state.get("no_technician_available")
            or (
                state.get("pending_stage") == "repair_job_lifecycle"
                and repair_evidence is None
                and not repair_images
                and tenant_confirmation is None
            )
        ):
            return {
                "verification_result": None,
                "skipped_stages": ["repair_verification"],
            }

        if (
            job.status == "cancelled"
            and repair_evidence is None
            and not repair_images
            and tenant_confirmation is None
        ):
            return {
                "verification_result": None,
                "skipped_stages": ["repair_verification"],
            }

        active_image_service = image_service
        uploaded_meta: Optional[list[ImageUploadMetadata]] = None
        if repair_images:
            uploaded_meta = []
            for item in repair_images:
                if isinstance(item, ImageUploadMetadata):
                    uploaded_meta.append(item)
                elif isinstance(item, Mapping) and "data" in item:
                    if active_image_service is None:
                        active_image_service = RepairImageService()
                    uploaded_meta.append(
                        active_image_service.upload_image(
                            job=job,
                            role=item["role"],
                            data=item["data"],
                            technician_id=item.get("technician_id"),
                            content_type=item.get("content_type"),
                            filename=item.get("filename"),
                            uploaded_at=item.get("uploaded_at"),
                        )
                    )
                elif isinstance(item, Mapping):
                    uploaded_meta.append(ImageUploadMetadata.model_validate(item))
        elif active_image_service is not None:
            uploaded_meta = active_image_service.get_job_images(job.job_id)

        snapshot = _build_workflow_snapshot(state)
        verification = verify_repair(
            job,
            repair_evidence=repair_evidence,
            tenant_confirmation=tenant_confirmation,
            workflow_state=snapshot,
            uploaded_images=uploaded_meta,
            image_service=active_image_service,
            visual_inspection=visual_inspection,
            visual_inspection_service=visual_inspection_service,
            complaint_text=state["complaint_text"],
            run_visual_inspection=run_visual_inspection,
        )
        updates: dict[str, Any] = {
            "verification_result": verification,
            "completed_stages": ["repair_verification"],
            "last_completed_stage": "repair_verification",
        }
        if verification.verification_status in (
            "evidence_pending",
            "tenant_confirmation_pending",
        ):
            updates["pending_stage"] = "repair_verification"
        return updates

    def property_passport_update_node(state: _OrchestratorState) -> dict[str, Any]:
        analysis = state.get("complaint_analysis")
        assessment = state.get("emergency_assessment")
        if property_passport is None or analysis is None or assessment is None:
            return {
                "updated_property_passport": None,
                "skipped_stages": ["property_passport_update"],
            }

        snapshot = _build_workflow_snapshot(state)
        updated_passport = add_maintenance_record(
            property_passport,
            snapshot,
            approval_result=state.get("approval_result"),
            repair_job=state.get("repair_job"),
            verification_result=state.get("verification_result"),
            technician_recommendations=state.get("technician_recommendations"),
            recorded_at=recorded_at,
        )
        return {
            "updated_property_passport": updated_passport,
            "completed_stages": ["property_passport_update"],
            "last_completed_stage": "property_passport_update",
        }

    def predictive_maintenance_node(state: _OrchestratorState) -> dict[str, Any]:
        target_passport = state.get("updated_property_passport") or property_passport
        if not enable_predictive_maintenance or target_passport is None:
            return {
                "predictive_maintenance_status": "skipped",
                "predictive_maintenance_report": None,
                "predictive_maintenance_error": None,
                "skipped_stages": ["predictive_maintenance"],
            }

        try:
            report = analyze_predictive_maintenance(
                target_passport,
                property_id=state["property_id"],
                llm=predictive_llm,
            )
        except PropertyIsolationError:
            raise
        except Exception as exc:
            return {
                "predictive_maintenance_status": "failed",
                "predictive_maintenance_report": None,
                "predictive_maintenance_error": str(exc),
                "failed_stage": "predictive_maintenance",
                "errors": [f"Predictive maintenance analysis failed: {exc}"],
            }

        return {
            "predictive_maintenance_status": "completed",
            "predictive_maintenance_report": report,
            "predictive_maintenance_error": None,
            "completed_stages": ["predictive_maintenance"],
            "last_completed_stage": "predictive_maintenance",
        }

    def _route_unless_halted(next_node: str):
        def _router(state: _OrchestratorState) -> str:
            return END if state.get("halted") else next_node

        return _router

    graph = StateGraph(_OrchestratorState)
    graph.add_node("complaint_analysis", complaint_analysis_node)
    graph.add_node("emergency_assessment", emergency_assessment_node)
    graph.add_node("property_history_retrieval", property_history_node)
    graph.add_node("technician_recommendations", technician_recommendations_node)
    graph.add_node("owner_approval", owner_approval_node)
    graph.add_node("repair_job_lifecycle", repair_job_lifecycle_node)
    graph.add_node("repair_verification", repair_verification_node)
    graph.add_node("property_passport_update", property_passport_update_node)
    graph.add_node("predictive_maintenance", predictive_maintenance_node)

    graph.add_edge(START, "property_history_retrieval")
    graph.add_edge("property_history_retrieval", "complaint_analysis")
    graph.add_conditional_edges(
        "complaint_analysis",
        _route_unless_halted("emergency_assessment"),
    )
    graph.add_conditional_edges(
        "emergency_assessment",
        _route_unless_halted("technician_recommendations"),
    )
    graph.add_conditional_edges(
        "technician_recommendations",
        _route_unless_halted("owner_approval"),
    )
    graph.add_edge("owner_approval", "repair_job_lifecycle")
    graph.add_edge("repair_job_lifecycle", "repair_verification")
    graph.add_edge("repair_verification", "property_passport_update")
    graph.add_edge("property_passport_update", "predictive_maintenance")
    graph.add_edge("predictive_maintenance", END)

    return graph.compile()


def run_property_maintenance_workflow(
    complaint_text: str,
    complaint_id: str = "CMP-001",
    property_id: str = "PROP-001",
    *,
    complaint_llm: Optional[Any] = None,
    emergency_llm: Optional[Any] = None,
    technician_llm: Optional[Any] = None,
    predictive_llm: Optional[Any] = None,
    property_passport: Optional[PropertyPassport] = None,
    property_memory: Optional[Mapping[str, Any]] = None,
    technicians: Optional[Sequence[Mapping[str, Any] | TechnicianRecommendation]] = None,
    required_qualifications: Optional[Sequence[str]] = None,
    service_area: Optional[str] = None,
    max_technicians: int = 3,
    use_llm_reranking: bool = False,
    owner_contact: Optional[Mapping[str, Any]] = None,
    approval_decision: Optional[str] = None,
    selected_technician_id: Optional[str] = None,
    job_id: Optional[str] = None,
    repair_transitions: Optional[Sequence[str]] = None,
    repair_evidence: Optional[RepairEvidence | Mapping[str, Any]] = None,
    tenant_confirmation: Optional[TenantConfirmation | Mapping[str, Any] | str] = None,
    recorded_at: Optional[str] = None,
    enable_predictive_maintenance: bool = False,
    technician_directory: Optional[TechnicianDirectoryService] = None,
    dispatch_service: Optional[TechnicianDispatchService] = None,
    enable_technician_dispatch: bool = False,
    technician_responses: Optional[Mapping[str, str]] = None,
    repair_images: Optional[Sequence[Mapping[str, Any] | ImageUploadMetadata]] = None,
    image_service: Optional[RepairImageService] = None,
    visual_inspection: Optional[VisualInspectionResult] = None,
    visual_inspection_service: Optional[VisualInspectionService] = None,
    run_visual_inspection: bool = False,
) -> PropertyMaintenanceWorkflowResult:
    """Execute the unified end-to-end PROPVERSE AI maintenance lifecycle workflow."""
    if not isinstance(complaint_text, str) or not complaint_text.strip():
        raise ValueError("complaint_text must be a non-empty string.")
    if not isinstance(complaint_id, str) or not complaint_id.strip():
        raise ValueError("complaint_id must be a non-empty string.")
    if not isinstance(property_id, str) or not property_id.strip():
        raise ValueError("property_id must be a non-empty string.")
    if property_passport is not None and not isinstance(property_passport, PropertyPassport):
        raise PropertyMemoryError("property_passport must be a PropertyPassport instance.")

    cleaned_complaint_id = complaint_id.strip()
    cleaned_property_id = property_id.strip()
    cleaned_complaint_text = complaint_text.strip()

    initial_state: _OrchestratorState = {
        "complaint_id": cleaned_complaint_id,
        "property_id": cleaned_property_id,
        "complaint_text": cleaned_complaint_text,
        "property_memory": dict(property_memory) if isinstance(property_memory, Mapping) else property_memory,  # type: ignore[typeddict-item]
        "technician_recommendations": [],
        "emergency_escalation_required": False,
        "predictive_maintenance_status": "skipped",
        "completed_stages": [],
        "skipped_stages": [],
        "halted": False,
        "errors": [],
    }

    compiled = build_property_maintenance_workflow(
        complaint_llm=complaint_llm,
        emergency_llm=emergency_llm,
        technician_llm=technician_llm,
        predictive_llm=predictive_llm,
        property_passport=property_passport,
        technicians=technicians,
        required_qualifications=required_qualifications,
        service_area=service_area,
        max_technicians=max_technicians,
        use_llm_reranking=use_llm_reranking,
        owner_contact=owner_contact,
        approval_decision=approval_decision,
        selected_technician_id=selected_technician_id,
        job_id=job_id,
        repair_transitions=repair_transitions,
        repair_evidence=repair_evidence,
        tenant_confirmation=tenant_confirmation,
        recorded_at=recorded_at,
        enable_predictive_maintenance=enable_predictive_maintenance,
        technician_directory=technician_directory,
        dispatch_service=dispatch_service,
        enable_technician_dispatch=enable_technician_dispatch,
        technician_responses=technician_responses,
        repair_images=repair_images,
        image_service=image_service,
        visual_inspection=visual_inspection,
        visual_inspection_service=visual_inspection_service,
        run_visual_inspection=run_visual_inspection,
    )
    final_state = compiled.invoke(initial_state)

    return PropertyMaintenanceWorkflowResult(
        complaint_id=final_state["complaint_id"],
        property_id=final_state["property_id"],
        complaint_text=final_state["complaint_text"],
        complaint_analysis=final_state.get("complaint_analysis"),
        emergency_assessment=final_state.get("emergency_assessment"),
        tier=final_state.get("tier"),
        emergency_escalation_required=bool(
            final_state.get("emergency_escalation_required", False)
        ),
        immediate_safety_guidance=final_state.get("immediate_safety_guidance"),
        property_memory=final_state.get("property_memory"),
        technician_recommendations=list(
            final_state.get("technician_recommendations") or []
        ),
        approval_result=final_state.get("approval_result"),
        repair_job=final_state.get("repair_job"),
        technician_offers=list(final_state.get("technician_offers") or []),
        dispatch_assignment=final_state.get("dispatch_assignment"),
        assignment_history=list(final_state.get("assignment_history") or []),
        reassignment_history=list(final_state.get("reassignment_history") or []),
        dispatch_notifications=list(
            final_state.get("dispatch_notifications") or []
        ),
        no_technician_available=bool(final_state.get("no_technician_available", False)),
        notification_dispatched=bool(final_state.get("notification_dispatched", False)),
        technician_dispatched=bool(final_state.get("technician_dispatched", False)),
        verification_result=final_state.get("verification_result"),
        updated_property_passport=final_state.get("updated_property_passport"),
        predictive_maintenance_status=final_state.get(
            "predictive_maintenance_status", "skipped"
        ),
        predictive_maintenance_report=final_state.get("predictive_maintenance_report"),
        predictive_maintenance_error=final_state.get("predictive_maintenance_error"),
        completed_stages=list(final_state.get("completed_stages") or []),
        skipped_stages=list(final_state.get("skipped_stages") or []),
        last_completed_stage=final_state.get("last_completed_stage"),
        pending_stage=final_state.get("pending_stage"),
        failed_stage=final_state.get("failed_stage"),
        errors=list(final_state.get("errors") or []),
    )
